import csv
import pytest
import src.intervention.auto_response as ar
import src.backend.mlops as mlops
import src.cognitive.llm_agent as llm
from src.config import FEATURE_COLUMNS


@pytest.fixture()
def blocker(tmp_path, monkeypatch):
    monkeypatch.setattr(ar, "BLOCKLIST_FILE", tmp_path / "blocklist.txt")
    ran = []
    monkeypatch.setattr(ar.subprocess, "run", lambda *a, **k: ran.append(a))
    b = ar.IPBlocker()
    b.ran = ran
    return b


@pytest.mark.parametrize("evil", ["1.1.1.1; calc.exe", "1.1.1.1 -x $(whoami)", "not-an-ip", "", "1.2.3.4\n5.6.7.8"])
def test_blocker_rejects_non_ip_input(blocker, evil):
    assert blocker.block_ip(evil, "x") is False
    assert blocker.ran == []
    assert (ar.BLOCKLIST_FILE.read_text()) == ""


def test_blocker_blocks_once_and_sanitises_reason(blocker):
    assert blocker.block_ip("8.8.4.4", "bad,\nreason") is True
    assert blocker.block_ip("8.8.4.4", "again") is False
    lines = ar.BLOCKLIST_FILE.read_text().splitlines()
    assert len(lines) == 1 and lines[0].startswith("8.8.4.4,bad; reason,")


def test_feedback_is_recorded_not_applied_to_the_model(tmp_path, monkeypatch):
    import asyncio
    monkeypatch.setattr(mlops, "FEEDBACK_CSV", tmp_path / "fb.csv")
    asyncio.run(mlops.retrain_model_incremental(
        {"threat_id": 7, "is_true_positive": False, "features": {"destination_port": 22, "x": 1}}))
    rows = list(csv.DictReader(open(tmp_path / "fb.csv")))
    assert len(rows) == 1 and rows[0]["binary_label"] == "0" and float(rows[0]["destination_port"]) == 22
    assert set(FEATURE_COLUMNS) <= set(rows[0])
    # no features -> nothing written, no crash
    asyncio.run(mlops.retrain_model_incremental({"threat_id": 8}))
    assert len(list(csv.DictReader(open(tmp_path / "fb.csv")))) == 1


def test_copilot_output_is_sanitised():
    f = llm._sanitize_copilot_result
    assert f({"response": "ok", "action": {"type": "isolate_host", "target": "atm-01"}})["action"] == {"type": "isolate_host", "target": "ATM-01"}
    assert f({"response": "ok", "action": {"type": "rm -rf", "target": "ATM-01"}})["action"] is None
    assert f({"response": "ok", "action": {"type": "isolate_host", "target": "10.0.0.1; x"}})["action"] is None
    assert f({"response": "ok", "action": {"type": "isolate_host"}})["action"] is None  # used to KeyError in /api/chat
    assert f("garbage")["action"] is None


async def test_cognitive_engine_queues_instead_of_dropping(monkeypatch):
    monkeypatch.setattr(llm, "LLM_MIN_INTERVAL_SEC", 0.2)
    calls = []
    async def fake(self, flow):
        calls.append(flow); return {"ok": True}
    monkeypatch.setattr(llm.CognitiveEngine, "_call_with_fallback", fake)
    e = llm.CognitiveEngine()
    import asyncio
    results = await asyncio.gather(e.analyze_threat({"n": 1}), e.analyze_threat({"n": 2}))
    assert results == [{"ok": True}, {"ok": True}]  # second call used to get DEFAULT_ERROR_REPORT
    assert len(calls) == 2


def test_default_report_is_not_shared_mutable_state(monkeypatch):
    import asyncio
    e = llm.CognitiveEngine()
    monkeypatch.setattr(llm, "GROQ_API_KEY", ""); monkeypatch.setattr(llm, "GEMINI_API_KEY", "")
    monkeypatch.setattr(llm, "LLM_MIN_INTERVAL_SEC", 0)
    r = asyncio.run(e.analyze_threat({}))
    r["Recommended_Mitigation"].append("mutated")
    assert "mutated" not in llm.DEFAULT_ERROR_REPORT["Recommended_Mitigation"]


def test_payload_length_matches_cicflowmeter_definition():
    from scapy.all import Ether, IP, TCP, Raw
    from src.dpi.flow_tracker import _payload_len
    assert _payload_len(Ether()/IP()/TCP(flags="S")) == 0
    assert _payload_len(Ether()/IP()/TCP()/Raw(b"hello")) == 5
