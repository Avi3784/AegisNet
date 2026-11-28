import asyncio
import csv
import os
import time
import random
import logging
import pandas as pd
import xgboost as xgb
import joblib
from src.config import DATA_PROCESSED, MODEL_DIR, FEATURE_COLUMNS, WS_FLOW_TEMPLATE, WS_THREAT_TEMPLATE
from src.backend.connection_manager import manager
from src.cognitive.llm_agent import engine as cognitive_engine
from src.intervention.auto_response import blocker
from src.backend.db import insert_flow, insert_threat, insert_block, get_setting
from src.backend.alerts import fire_webhook

APT_IPS = {"192.168.1.50": "Lazarus Group", "10.0.0.99": "Cozy Bear"}

# The background CSV replay is synthetic traffic with random source IPs, so by default it is
# shown as benign (the live attacks come from /api/inject). Set AEGIS_BACKGROUND_USE_MODEL=1 to let
# the real model classify each replayed row and drive the threat/auto-block path.
BACKGROUND_USE_MODEL = os.getenv("AEGIS_BACKGROUND_USE_MODEL", "0").lower() in ("1", "true", "yes")

logger = logging.getLogger(__name__)

async def run_pipeline_loop():
    logger.info("Pipeline loop started.")
    
    csv_path = DATA_PROCESSED / "custom_extracted_features.csv"
    model_path = MODEL_DIR / "ensemble_model.pkl"
    scaler_path = MODEL_DIR / "scaler.pkl"
    
    # Load models
    try:
        model = joblib.load(model_path)
        scaler = joblib.load(scaler_path)
    except Exception as e:
        logger.error(f"Failed to load models in pipeline loop: {e}")
        return

    while True:
        try:
            with open(csv_path, 'r') as f:
                reader = csv.DictReader(f)
                for row in reader:
                    # Delay 5 seconds to simulate real-time traffic
                    await asyncio.sleep(5)
                    
                    # Ensure we have all columns and replace Inf
                    features = {}
                    for col in FEATURE_COLUMNS:
                        val = float(row[col])
                        if val == float('inf'):
                            val = 1e9
                        features[col] = val
                        
                    # Prepare for prediction
                    df_row = pd.DataFrame([features])[FEATURE_COLUMNS]
                    # .values: the scaler was fitted on a plain array (no feature names)
                    scaled_row = scaler.transform(df_row.values)
                    
                    prediction = int(model.predict(scaled_row)[0])
                    
                    # Prepare WS flow message
                    # Generate a plausible public IP, removing APT attacks from the auto-loop
                    random_ip = f"{random.randint(1,223)}.{random.randint(0,255)}.{random.randint(0,255)}.{random.randint(1,254)}"
                    
                    if random_ip in APT_IPS:
                        random_ip = "192.168.1.100" # Force to normal if randomly hit APT
                    
                    if not BACKGROUND_USE_MODEL:
                        # Default demo mode: auto-generated background traffic is shown as Normal
                        prediction = 0
                    
                    flow_msg = WS_FLOW_TEMPLATE.copy()
                    flow_msg["timestamp"] = int(time.time() * 1000)
                    flow_msg["flow"] = {
                        "src_ip": random_ip, 
                        "src_port": random.randint(1024, 65535),
                        "dst_ip": "10.0.0.2",
                        "dst_port": int(features.get("destination_port", 0)),
                        "protocol": "TCP",
                        "flags": "S" if features.get("syn_flag_count", 0) > 0 else "A",
                        "prediction": prediction
                    }
                    
                    await manager.broadcast(flow_msg)
                    insert_flow(flow_msg)
                    
                    if prediction == 1:
                        logger.warning("Threat detected! Engaging Cognitive Engine...")
                        # Run cognitive engine
                        report = await cognitive_engine.analyze_threat(features)
                        
                        attack_types = ["DDoS Amplification", "SYN Flood", "Port Scan", "Brute Force", "Data Exfiltration", "Zero-Day Anomaly"]
                        assigned_attack = random.choice(attack_types)
                        
                        if random_ip in APT_IPS:
                            assigned_attack += " [OSINT: APT DETECTED]"
                        
                        threat_msg = WS_THREAT_TEMPLATE.copy()
                        threat_msg["timestamp"] = int(time.time() * 1000)
                        threat_msg["attack_type"] = assigned_attack
                        threat_msg["cognitive_report"] = report
                        threat_msg["flow"] = flow_msg["flow"]
                        threat_msg["features"] = features
                        
                        await manager.broadcast(threat_msg)
                        insert_threat(threat_msg)
                        
                        # Auto-block the IP
                        src_ip = flow_msg["flow"]["src_ip"]
                        attack_type = threat_msg["attack_type"]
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

                        webhook_url = get_setting("webhook_url")
                        if webhook_url:
                            asyncio.create_task(fire_webhook(threat_msg, webhook_url))
                        
            # A header-only CSV never reaches the per-row sleep above; without this the
            # loop would spin forever and starve the event loop.
            await asyncio.sleep(1)
        except FileNotFoundError:
            logger.error(f"CSV not found at {csv_path}. Pipeline loop cannot continue.")
            break
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"Error in pipeline loop: {e}")
            await asyncio.sleep(5)
