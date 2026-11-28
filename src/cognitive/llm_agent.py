import copy
import json
import re
import time
import asyncio
import httpx
import logging
from src.config import (
    GROQ_API_KEY, 
    GEMINI_API_KEY, 
    GROQ_MODEL, 
    GEMINI_MODEL, 
    LLM_MIN_INTERVAL_SEC,
    LLM_REQUEST_TIMEOUT_SEC
)

logger = logging.getLogger(__name__)

DEFAULT_ERROR_REPORT = {
    "Threat_Analysis": "Cognitive engine unavailable. Model flagged a potential anomaly.",
    "Confidence_Validation": "N/A - LLM offline.",
    "Recommended_Mitigation": ["Block IP immediately", "Investigate manually"],
    "MITRE_Techniques": ["T0000 Unknown"]
}

SYSTEM_PROMPT = """
You are AegisNet's Cognitive Engine, an expert in ATM network fraud and security. Analyze the given network flow data and provide a threat analysis from an ATM banking perspective (e.g., suspecting card skimming, jackpotting, or malware C2).
If the flow looks benign, say so explicitly using the word "NORMAL" or "SAFE".
Respond ONLY with a valid JSON object strictly adhering to this schema:
{
  "Threat_Analysis": "A brief explanation of the likely attack.",
  "Confidence_Validation": "Your confidence in the threat assessment.",
  "Recommended_Mitigation": ["Concrete mitigation step 1", "Concrete mitigation step 2"],
  "MITRE_Techniques": ["T1059.001 PowerShell", "T1046 Network Service Scanning"]
}
"""

class CognitiveEngine:
    def __init__(self):
        self.last_call_time = 0.0
        self._lock = asyncio.Lock()
        
    async def analyze_threat(self, flow_data: dict) -> dict:
        """
        Main entry point for threat analysis. Honors rate limits and handles fallbacks.
        """
        # Hold the lock while waiting so concurrent threats are queued one per
        # LLM_MIN_INTERVAL_SEC instead of being answered with a fake "engine unavailable" report.
        async with self._lock:
            elapsed = time.time() - self.last_call_time
            if elapsed < LLM_MIN_INTERVAL_SEC:
                await asyncio.sleep(LLM_MIN_INTERVAL_SEC - elapsed)
            self.last_call_time = time.time()

        try:
            return await self._call_with_fallback(flow_data)
        except Exception as e:
            logger.error(f"Cognitive Engine critical failure: {e}")
            return copy.deepcopy(DEFAULT_ERROR_REPORT)

    async def _call_with_fallback(self, flow_data: dict) -> dict:
        prompt = f"Analyze this network flow:\n{json.dumps(flow_data)}"
        
        # Try Groq with 1 retry
        for attempt in range(2):
            try:
                result = await self._call_groq(prompt)
                if result:
                    return result
            except Exception as e:
                logger.warning(f"Groq attempt {attempt + 1} failed: {e}")
                
            if attempt == 0:
                # Basic backoff/jitter between retries
                await asyncio.sleep(1.0)
                
        # Fallback to Gemini
        try:
            logger.info("Falling back to Gemini...")
            result = await self._call_gemini(prompt)
            if result:
                return result
        except Exception as e:
            logger.error(f"Gemini fallback failed: {e}")
            
        return copy.deepcopy(DEFAULT_ERROR_REPORT)
            
    async def _call_groq(self, prompt: str) -> dict:
        if not GROQ_API_KEY:
            raise ValueError("Missing GROQ_API_KEY")
            
        url = "https://api.groq.com/openai/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {GROQ_API_KEY}",
            "Content-Type": "application/json"
        }
        
        payload = {
            "model": GROQ_MODEL,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt}
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.1
        }
        
        async with httpx.AsyncClient(timeout=LLM_REQUEST_TIMEOUT_SEC) as client:
            resp = await client.post(url, headers=headers, json=payload)
            
            if resp.status_code == 429:
                try:
                    delay = float(resp.headers.get("retry-after", 2.0))
                except ValueError:
                    delay = 2.0
                await asyncio.sleep(min(delay, 5.0))  # cap so a huge Retry-After can't stall the pipeline
                raise Exception("429 Too Many Requests from Groq")
                
            resp.raise_for_status()
            data = resp.json()
            
            content = data["choices"][0]["message"]["content"]
            try:
                parsed = json.loads(content)
                self._validate_schema(parsed)
                return parsed
            except Exception as e:
                logger.error(f"Failed to parse Groq response as valid schema JSON: {content} - Error: {e}")
                return None
                
    async def _call_gemini(self, prompt: str) -> dict:
        if not GEMINI_API_KEY:
            raise ValueError("Missing GEMINI_API_KEY")
            
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": GEMINI_API_KEY
        }
        
        payload = {
            "system_instruction": {
                "parts": [{"text": SYSTEM_PROMPT}]
            },
            "contents": [
                {
                    "parts": [{"text": prompt}]
                }
            ],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.1
            }
        }
        
        async with httpx.AsyncClient(timeout=LLM_REQUEST_TIMEOUT_SEC) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            
            try:
                content = data["candidates"][0]["content"]["parts"][0]["text"]
                parsed = json.loads(content)
                self._validate_schema(parsed)
                return parsed
            except Exception as e:
                logger.error(f"Failed to parse Gemini response as valid schema JSON: Error: {e}")
                return None

    def _validate_schema(self, data: dict):
        required_keys = {"Threat_Analysis", "Confidence_Validation", "Recommended_Mitigation", "MITRE_Techniques"}
        if not required_keys.issubset(data.keys()):
            raise ValueError(f"Missing required keys in JSON. Found keys: {list(data.keys())}")
        if not isinstance(data["Recommended_Mitigation"], list) or len(data["Recommended_Mitigation"]) == 0:
            raise ValueError("Recommended_Mitigation must be a non-empty list of strings.")
        if not isinstance(data.get("MITRE_Techniques"), list):
            raise ValueError("MITRE_Techniques must be a list of strings.")

engine = CognitiveEngine()

COPILOT_SYSTEM_PROMPT = """You are the AegisNet SOC copilot. If the user asks to isolate or reconnect an ATM, you must return a JSON object with this exact schema: {"response": "your text", "action": {"type": "isolate_host" | "reconnect_host", "target": "ATM-XX"}}. If no action is needed, return {"response": "your text", "action": null}. Respond with JSON only."""

_ALLOWED_ACTIONS = {"isolate_host", "reconnect_host"}
_ENDPOINT_ID_RE = re.compile(r"^ATM-[A-Z0-9-]{2,20}$")
_COPILOT_ERROR = {"response": "Error processing request.", "action": None}


def _sanitize_copilot_result(parsed) -> dict:
    """LLM output is untrusted: only well-formed, allow-listed actions may reach the SOAR layer."""
    if not isinstance(parsed, dict):
        return dict(_COPILOT_ERROR)
    response = parsed.get("response")
    if not isinstance(response, str) or not response:
        response = "Done."
    action = parsed.get("action")
    if isinstance(action, dict):
        a_type = action.get("type")
        target = str(action.get("target", "")).strip().upper()
        if a_type in _ALLOWED_ACTIONS and _ENDPOINT_ID_RE.match(target):
            action = {"type": a_type, "target": target}
        else:
            action = None
    else:
        action = None
    return {"response": response, "action": action}


async def chat_with_copilot(message: str):
    if not GROQ_API_KEY and not GEMINI_API_KEY:
        return {"response": "Copilot unavailable: set GROQ_API_KEY or GEMINI_API_KEY.", "action": None}

    if not GROQ_API_KEY:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
        headers = {"Content-Type": "application/json", "x-goog-api-key": GEMINI_API_KEY}
        payload = {
            "system_instruction": {"parts": [{"text": COPILOT_SYSTEM_PROMPT}]},
            "contents": [{"parts": [{"text": message}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1}
        }
        async with httpx.AsyncClient(timeout=LLM_REQUEST_TIMEOUT_SEC) as client:
            try:
                resp = await client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
                content = data["candidates"][0]["content"]["parts"][0]["text"]
                return _sanitize_copilot_result(json.loads(content))
            except Exception as e:
                logger.error(f"Copilot Gemini failed: {e}")
                return dict(_COPILOT_ERROR)

    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json"
    }
    payload = {
        "model": GROQ_MODEL,
        "messages": [
            {"role": "system", "content": COPILOT_SYSTEM_PROMPT},
            {"role": "user", "content": message}
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.1
    }
    async with httpx.AsyncClient(timeout=LLM_REQUEST_TIMEOUT_SEC) as client:
        try:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            return _sanitize_copilot_result(json.loads(content))
        except Exception as e:
            logger.error(f"Copilot Groq failed: {e}")
            return dict(_COPILOT_ERROR)
