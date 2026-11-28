"""
API / WebSocket tests. They run the FastAPI app in-process (no separate server, no network),
using a throw-away copy of the database so the committed data/aegis.db is never touched.
"""
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import src.backend.db as db
import src.backend.main as main
import src.cognitive.llm_agent as llm
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


@pytest.fixture()
def client(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path/'test.db'}", connect_args={"check_same_thread": False})
    monkeypatch.setattr(db, "engine", engine)
    monkeypatch.setattr(db, "SessionLocal", sessionmaker(autocommit=False, autoflush=False, bind=engine))
    import src.backend.auth as auth
    monkeypatch.setattr(auth, "SessionLocal", db.SessionLocal)
    # Keep tests offline & fast: no real LLM calls, no firewall/blocklist file writes
    async def fake_analyze(_flow):
        return {"Threat_Analysis": "test", "Confidence_Validation": "High",
                "Recommended_Mitigation": ["a", "b"], "MITRE_Techniques": ["T1046 Network Service Scanning"]}
    monkeypatch.setattr(llm.engine, "analyze_threat", fake_analyze)
    monkeypatch.setattr(main.cognitive_engine, "analyze_threat", fake_analyze)
    monkeypatch.setattr(main.blocker, "block_ip", lambda ip, *a, **k: True)
    monkeypatch.setattr(main, "run_pipeline_loop", lambda: asyncio_noop())
    monkeypatch.setattr(main, "run_endpoint_simulator", lambda: asyncio_noop())
    with TestClient(main.app) as c:
        yield c


async def asyncio_noop():
    return None


def _login(client, user="admin", pw="admin123"):
    r = client.post("/api/auth/login", data={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


ATTACK = {"attack_type": "Test Attack", "src_ip": "10.0.0.51",
          "features": {"destination_port": 80, "total_fwd_packets": 5000, "syn_flag_count": 5000}}


def test_inject_requires_auth(client):
    assert client.post("/api/inject", json=ATTACK).status_code == 401


def test_inject_reports_real_model_prediction(client):
    r = client.post("/api/inject", json=ATTACK, headers=_login(client))
    assert r.status_code == 200
    body = r.json()
    assert body["prediction"] == 1
    assert body["model_prediction"] in (0, 1, None)


def test_inject_bad_features_do_not_crash(client):
    bad = {"attack_type": "x", "features": {"destination_port": "not-a-number", "flow_duration": None}}
    assert client.post("/api/inject", json=bad, headers=_login(client)).status_code == 200
    assert client.post("/api/inject", json={"features": [1, 2]}, headers=_login(client)).status_code == 422


def test_history_is_chronological_and_keeps_mitre(client):
    h = _login(client)
    for name in ("first", "second"):
        client.post("/api/inject", json={**ATTACK, "attack_type": name}, headers=h)
    threats = client.get("/api/history", headers=h).json()["threats"]
    assert [t["attack_type"] for t in threats] == ["first", "second"]  # newest last
    assert threats[-1]["cognitive_report"]["MITRE_Techniques"] == ["T1046 Network Service Scanning"]
    assert threats[-1]["features"]["destination_port"] == 80


def test_websocket_rejects_missing_or_bad_token(client):
    for url in ("/ws/live-feed", "/ws/live-feed?token=garbage"):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(url):
                pass


def test_websocket_receives_injected_events(client):
    h = _login(client)
    token = h["Authorization"].split()[1]
    with client.websocket_connect(f"/ws/live-feed?token={token}") as ws:
        client.post("/api/inject", json=ATTACK, headers=h)
        types = {ws.receive_json()["type"] for _ in range(3)}
    assert types == {"flow", "threat", "block"}


def test_settings_require_admin_and_validate_webhook(client):
    assert client.get("/api/settings", headers=_login(client, "analyst", "analyst123")).status_code == 403
    admin = _login(client)
    assert client.post("/api/settings", json={"webhook_url": "javascript:alert(1)"}, headers=admin).status_code == 422
    assert client.post("/api/settings", json={"webhook_url": "https://example.com/hook"}, headers=admin).status_code == 200


def test_copilot_actions_are_admin_only(client, monkeypatch):
    async def fake_chat(_msg):
        return {"response": "isolating", "action": {"type": "isolate_host", "target": "ATM-01"}}
    monkeypatch.setattr(main, "chat_with_copilot", fake_chat)
    sent = []
    async def fake_broadcast(msg): sent.append(msg)
    monkeypatch.setattr(main.manager, "broadcast", fake_broadcast)
    client.post("/api/chat", json={"message": "isolate ATM-01"}, headers=_login(client, "analyst", "analyst123"))
    assert sent == []
    client.post("/api/chat", json={"message": "isolate ATM-01"}, headers=_login(client))
    assert sent and sent[0]["endpointId"] == "ATM-01"


def test_model_validation_reads_metrics_file(client):
    m = client.get("/api/model/validation").json()["metrics"]
    assert set(m) == {"accuracy", "precision", "recall", "f1"}
