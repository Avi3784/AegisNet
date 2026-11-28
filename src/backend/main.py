import asyncio
import json
import logging
import os
import pandas as pd
import joblib
import time
import base64
from contextlib import asynccontextmanager
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Depends, Response, HTTPException
from fastapi.middleware.cors import CORSMiddleware
import datetime
from src.backend.auth import router as auth_router, get_current_user, require_admin, decode_token
from src.backend.reports import router as reports_router
from src.config import MODEL_DIR, DATA_PROCESSED, FEATURE_COLUMNS, WS_FLOW_TEMPLATE, WS_THREAT_TEMPLATE
from src.backend.connection_manager import manager
from src.backend.pipeline_loop import run_pipeline_loop
from src.cognitive.llm_agent import engine as cognitive_engine, chat_with_copilot
from src.backend.chat_agent import chat_with_analyst
from src.intervention.auto_response import blocker
from src.backend.alerts import fire_webhook
from src.backend.db import (
    init_db, insert_flow, insert_threat, get_recent_flows, 
    get_recent_threats, get_blocklist, insert_block,
    get_setting, set_setting, insert_ml_feedback
)
from src.backend.endpoint_simulator import run_endpoint_simulator
from src.backend.playbooks import evaluate_playbooks
from src.backend.mlops import retrain_model_incremental


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Shared model references loaded at startup
_model = None
_scaler = None
_background_tasks: set = set()

def _ensure_synthetic_csv(csv_path):
    """Generate a small synthetic CSV if the real one is missing (e.g. cloud deploy)."""
    import random
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for _ in range(50):
        row = {
            "destination_port": random.choice([22, 80, 443, 8080, 3389]),
            "flow_duration": random.randint(1000, 120000000),
            "total_fwd_packets": random.randint(1, 500),
            "total_bwd_packets": random.randint(0, 300),
            "total_fwd_bytes": random.randint(40, 500000),
            "total_bwd_bytes": random.randint(0, 400000),
            "fwd_packet_length_max": random.randint(40, 1500),
            "fwd_packet_length_mean": round(random.uniform(40, 800), 2),
            "bwd_packet_length_max": random.randint(0, 1500),
            "bwd_packet_length_mean": round(random.uniform(0, 600), 2),
            "flow_bytes_per_sec": round(random.uniform(100, 5000000), 2),
            "flow_packets_per_sec": round(random.uniform(1, 50000), 2),
            "flow_iat_mean": round(random.uniform(0, 5000000), 2),
            "down_up_ratio": round(random.uniform(0, 10), 2),
            "syn_flag_count": random.randint(0, 5),
            "ack_flag_count": random.randint(0, 20),
            "fin_flag_count": random.randint(0, 3),
            "rst_flag_count": random.randint(0, 2),
            "psh_flag_count": random.randint(0, 10),
        }
        rows.append(row)
    df = pd.DataFrame(rows)
    df.to_csv(csv_path, index=False)
    logger.info(f"Generated synthetic CSV at {csv_path} with {len(rows)} rows.")

@asynccontextmanager
async def lifespan(app: FastAPI):
    global _model, _scaler
    model_path = MODEL_DIR / "ensemble_model.pkl"
    scaler_path = MODEL_DIR / "scaler.pkl"
    csv_path = DATA_PROCESSED / "custom_extracted_features.csv"
    
    # Ensure data directories exist
    DATA_PROCESSED.mkdir(parents=True, exist_ok=True)
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    
    # Generate synthetic CSV if missing (cloud deployment)
    if not csv_path.exists():
        logger.warning(f"CSV not found at {csv_path}. Generating synthetic data for demo mode.")
        _ensure_synthetic_csv(csv_path)
    
    # Load models if available
    if model_path.exists() and scaler_path.exists():
        try:
            _model = joblib.load(model_path)
            _scaler = joblib.load(scaler_path)
            logger.info("ML models loaded successfully.")
        except Exception as e:
            logger.warning(f"Failed to load ML models: {e}. Running in demo mode.")
            _model = None
            _scaler = None
    else:
        logger.warning("ML model files not found. Running in demo mode without ML predictions.")
        
    logger.info("Initializing database...")
    init_db()

    logger.info("Starting background tasks...")
    tasks = []
    if _model and _scaler:
        tasks.append(asyncio.create_task(run_pipeline_loop()))
    tasks.append(asyncio.create_task(run_endpoint_simulator()))
    
    yield
    
    logger.info("Shutting down. Cancelling background tasks...")
    for t in tasks:
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass

app = FastAPI(title="AegisNet API", lifespan=lifespan)

app.include_router(auth_router)
app.include_router(reports_router)

# CORS config. Auth is a Bearer header (no cookies), so credentialed CORS isn't needed -
# and "*" combined with allow_credentials=True is rejected by browsers anyway.
_cors_origins = [o.strip() for o in os.getenv("AEGIS_CORS_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.websocket("/ws/live-feed")
async def websocket_endpoint(websocket: WebSocket, token: str = ""):
    # Browsers can't set an Authorization header on a WebSocket, so the JWT comes as ?token=
    user = decode_token(token) if token else None
    if user is None:
        await websocket.close(code=1008)  # policy violation
        return
    await manager.connect(websocket)
    try:
        while True:
            # Keep connection open and handle incoming messages if any
            data = await websocket.receive_text()
            # Only admins may push events that trigger SOAR playbooks (host isolation, webhooks)
            if user.get("role") != "admin":
                continue
            try:
                payload = json.loads(data)
                await evaluate_playbooks(payload)
            except Exception:
                pass

    except WebSocketDisconnect:
        pass
    finally:
        manager.disconnect(websocket)


def _to_float(val, default=0.0):
    try:
        f = float(val)
    except (TypeError, ValueError):
        return default
    if f != f:  # NaN
        return default
    return 1e9 if f in (float("inf"), float("-inf")) else f


@app.post("/api/inject")
async def inject_threat(payload: dict, current_user: dict = Depends(get_current_user)):
    """
    Inject a synthetic flow directly into the pipeline.
    Expects: { "attack_type": str, "features": { <19 feature cols> } }
    Bypasses the CSV loop — useful for live threat testing. Requires a valid login: an open
    endpoint here would let anyone trigger LLM calls, fake alerts and firewall blocks.
    """
    attack_type = str(payload.get("attack_type", "Synthetic Attack"))[:100]
    features = payload.get("features", {})
    if not isinstance(features, dict):
        raise HTTPException(status_code=422, detail="'features' must be an object")

    # Sanitize - non-numeric / NaN -> 0, Inf -> large number
    clean = {col: _to_float(features.get(col, 0.0)) for col in FEATURE_COLUMNS}

    # Run the real model so the caller can see what it actually thinks of the flow.
    model_prediction = None
    if _model is not None and _scaler is not None:
        try:
            df_row = pd.DataFrame([clean])[FEATURE_COLUMNS]
            model_prediction = int(_model.predict(_scaler.transform(df_row.values))[0])
        except Exception as e:
            logger.warning(f"Model inference failed for injected flow: {e}")

    # Injected flows are always shown as attacks for demo purposes.
    prediction = 1

    # Broadcast flow event
    flow_msg = WS_FLOW_TEMPLATE.copy()
    flow_msg["timestamp"] = int(time.time() * 1000)
    flow_msg["flow"] = {
        "src_ip": payload.get("src_ip", "10.0.0.99"),
        "src_port": payload.get("src_port", 12345),
        "dst_ip": payload.get("dst_ip", "192.168.1.1"),
        "dst_port": int(clean.get("destination_port", 80)),
        "protocol": payload.get("protocol", "TCP"),
        "flags": payload.get("flags", "S"),
        "prediction": prediction
    }
    await manager.broadcast(flow_msg)
    insert_flow(flow_msg)

    cognitive_report = await cognitive_engine.analyze_threat(clean)
    threat_msg = WS_THREAT_TEMPLATE.copy()
    threat_msg["timestamp"] = int(time.time() * 1000)
    threat_msg["attack_type"] = attack_type
    threat_msg["cognitive_report"] = cognitive_report
    threat_msg["flow"] = flow_msg["flow"]
    threat_msg["features"] = clean
    await manager.broadcast(threat_msg)
    insert_threat(threat_msg)

    # Auto-block the IP (block_ip validates it and returns False for garbage)
    src_ip = flow_msg["flow"]["src_ip"]
    newly_blocked = blocker.block_ip(src_ip, attack_type)
    
    if newly_blocked:
        block_msg = {
            "type": "block",
            "timestamp": int(time.time() * 1000),
            "ip": src_ip,
            "reason": attack_type
        }
        await manager.broadcast(block_msg)
        insert_block(src_ip, attack_type, block_msg["timestamp"])

    # Fire webhook alert
    webhook_url = get_setting("webhook_url")
    if webhook_url:
        asyncio.create_task(fire_webhook(threat_msg, webhook_url))

    await evaluate_playbooks(payload)

    return {
        "status": "injected",
        "prediction": prediction,            # forced to 1 for the demo
        "model_prediction": model_prediction,  # what the trained model actually predicted (None if unavailable)
        "attack_type": attack_type
    }


@app.post("/api/sandbox/detonate")
async def sandbox_detonate(payload: dict, current_user: dict = Depends(get_current_user)):
    try:
        # Validate that the payload is base64 (the analysis below is still a mock)
        base64.b64decode(payload.get("payload", ""), validate=True)
    except Exception:
        raise HTTPException(status_code=422, detail="payload must be base64-encoded")
    
    return {
        "status": "analyzed",
        "extracted_strings": ["http://evil.com/payload.ps1", "IEX", "Net.WebClient"],
        "behavior": "Downloads remote payload"
    }

@app.get('/api/model/validation')
async def model_validation():
    """Report the metrics produced by the last training run (models/metrics.json), not hard-coded claims."""
    metrics = {}
    try:
        with open(MODEL_DIR / "metrics.json") as f:
            raw = json.load(f)
        metrics = {
            "accuracy": raw.get("accuracy"),
            "precision": raw.get("precision"),
            "recall": raw.get("recall"),
            "f1": raw.get("f1_score", raw.get("f1")),
        }
    except Exception as e:
        logger.warning(f"Could not read models/metrics.json: {e}")

    return {
        'dataset': 'CIC-IDS-2017 (Canadian Institute for Cybersecurity)',
        'subset': '3-class: Brute-Force (Patator), DoS (Hulk/GoldenEye/Slowloris), PortScan',
        'train_test_split': '80/20 stratified',
        'model_architecture': 'Ensemble (XGBoost + LightGBM + RandomForest) with Hard Voting',
        'scaler': 'RobustScaler (handles outliers better than StandardScaler)',
        'feature_count': len(FEATURE_COLUMNS),
        'metrics': metrics,
        'validation_methodology': 'Metrics are measured on a 20% stratified hold-out split of the processed dataset (see models/metrics.json).',
        'limitations': [
            'Trained on 2017 data; completely new attack types from 2024+ might not be caught perfectly.',
            'The dataset has mostly normal (safe) traffic, so results on a hold-out split may overstate real-world performance.',
            'It checks network flow data, not the actual contents of encrypted files.',
            'Analyst feedback is queued and applied the next time the model is retrained.'
        ]
    }

@app.get("/api/history")
async def get_history(current_user: dict = Depends(get_current_user)):
    return {
        "flows": get_recent_flows(200),
        "threats": get_recent_threats(100),
        "blocklist": get_blocklist()
    }

@app.post("/api/chat")
async def chat_endpoint(payload: dict, current_user: dict = Depends(get_current_user)):
    message = str(payload.get("message", "")).strip()
    if not message:
        raise HTTPException(status_code=422, detail="message is required")
    result = await chat_with_copilot(message)
    action = result.get("action") if result else None
    # Host isolation/reconnection changes fleet state, so it is admin-only even though chat is open to analysts.
    if action and current_user.get("role") == "admin":
        await manager.broadcast({
            "type": "playbook_action", 
            "action": action["type"], 
            "endpointId": action["target"]
        })
    elif action:
        result["response"] += " (Isolation/reconnect actions require an admin account.)"
    return {"response": result.get("response") if result else "Error"}

@app.get("/api/pcap/{threat_id}")
async def download_pcap(threat_id: int):
    # In a real system, we would query the raw packets from elasticsearch or a pcap store.
    # Here, we generate a synthetic hex dump for forensic analysis.
    pcap_content = (
        f"--- AEGISNET SYNTHETIC FORENSIC PCAP EXPORT ---\n"
        f"Timestamp Reference: {threat_id}\n"
        f"Exported At: {datetime.datetime.now(datetime.timezone.utc).isoformat()}\n"
        f"Format: Text/HexDump\n\n"
        f"0000   45 00 00 3c 1c 46 40 00 40 06 b1 e6 c0 a8 00 68  E..<._F@.@.....h\n"
        f"0010   c0 a8 00 01 04 d2 00 50 00 00 00 00 00 00 00 00  .......P........\n"
        f"0020   a0 02 72 10 2a 8a 00 00 02 04 05 b4 04 02 08 0a  ..r.*...........\n"
        f"0030   00 1a a4 b3 00 00 00 00 01 03 03 07 4d 41 4c 57  ............MALW\n"
        f"0040   41 52 45 5f 50 41 59 4c 4f 41 44 5f 53 49 47 4e  ARE_PAYLOAD_SIGN\n"
    )
    return Response(
        content=pcap_content,
        media_type="text/plain",
        headers={"Content-Disposition": f"attachment; filename=threat_{threat_id}.pcap.txt"}
    )

@app.post("/api/feedback")
async def ml_feedback(payload: dict, current_user: dict = Depends(get_current_user)):
    threat_id = payload.get("threat_id")
    is_true_positive = bool(payload.get("is_true_positive", True))
    insert_ml_feedback(threat_id, is_true_positive)
    # Keep a reference so the task can't be garbage-collected mid-flight
    task = asyncio.create_task(retrain_model_incremental(payload))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return {"status": "success", "message": "Feedback recorded. It will be included the next time the model is retrained."}

@app.get("/api/settings")
async def get_settings_api(current_user: dict = Depends(require_admin)):
    webhook_url = get_setting("webhook_url") or ""
    strict_firewall = get_setting("strict_firewall") or "true"
    return {
        "webhook_url": webhook_url,
        "strict_firewall": strict_firewall == "true"
    }

@app.post("/api/settings")
async def set_settings_api(payload: dict, current_user: dict = Depends(require_admin)):
    if "webhook_url" in payload:
        url = str(payload["webhook_url"] or "").strip()
        if url and not url.lower().startswith(("http://", "https://")):
            raise HTTPException(status_code=422, detail="webhook_url must be an http(s) URL")
        set_setting("webhook_url", url)
    if "strict_firewall" in payload:
        set_setting("strict_firewall", "true" if payload["strict_firewall"] else "false")
    return {"status": "success"}
