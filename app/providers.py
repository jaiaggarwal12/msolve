"""
Single async provider: everything routes through OpenRouter's OpenAI-compatible
Chat Completions endpoint. One shared httpx client (connection reuse).

call_model() NEVER raises into the caller; any failure becomes an abstaining
ModelResult so one bad model can't sink the ensemble.

Each call may carry MULTIPLE images (one question across several photos) and is
asked for strict JSON:
  {"answer":"A","answer_text":"<full option>","confidence":0-100,"question":"<echo>"}
"""
import asyncio
import base64
import json
import time
from typing import Optional

import httpx

from . import config
from .voting import ModelResult, parse_answer

SYSTEM = (
    "You answer ONE multiple-choice question shown across the attached image(s) "
    "and/or text. Images may be blurry / tiny; combine everything to read the "
    "full question and every option, then reason carefully and pick the best one. "
    "Reply ONLY with compact JSON: "
    '{"answer":"A","answer_text":"<full text of the chosen option, verbatim>",'
    '"confidence":0-100,"question":"<=12 word echo of the question"}. '
    "Pick exactly one option even if unsure. No extra text."
)

_client: Optional[httpx.AsyncClient] = None


def get_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(40.0, connect=5.0),
            limits=httpx.Limits(max_keepalive_connections=50, max_connections=100),
        )
    return _client


async def aclose():
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def _extract_json(text: str) -> dict:
    text = text.strip()
    s, e = text.find("{"), text.rfind("}")
    if s != -1 and e != -1 and e > s:
        try:
            return json.loads(text[s : e + 1])
        except Exception:
            pass
    return {}


def _finalize(spec, raw: str, t0: float) -> ModelResult:
    data = _extract_json(raw)
    ans = data.get("answer")
    ans = parse_answer(ans) if ans else parse_answer(raw)
    try:
        conf = max(0.0, min(1.0, float(data.get("confidence", 60)) / 100.0))
    except Exception:
        conf = 0.6
    return ModelResult(
        model_id=spec["id"],
        weight=spec["weight"],
        raw=raw[:500],
        answer=ans,
        answer_text=str(data.get("answer_text", ""))[:300],
        confidence=conf,
        latency_ms=int((time.monotonic() - t0) * 1000),
        question_echo=str(data.get("question", ""))[:120],
    )


def _user_content(images: list[bytes], hint_text: Optional[str], vision: bool):
    text = "Solve the MCQ shown in the image(s)."
    if hint_text:
        text += f"\nOCR text (may be wrong, verify against image):\n{hint_text[:1500]}"
    content = [{"type": "text", "text": text}]
    if vision:
        for img in images:
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{_b64(img)}"},
            })
    return content


async def call_model(spec, images: Optional[list[bytes]], hint_text: Optional[str],
                     hint_future=None) -> ModelResult:
    """One OpenRouter call. Never raises; errors -> abstaining result.

    hint_future: an optional awaitable producing transcribed text. Vision models
    ignore it and start immediately; text-only models await it so they get OCR
    text without blocking the fast vision models."""
    t0 = time.monotonic()
    images = images or []

    # Text-only model: needs text. Await the transcription if one is in flight.
    if not spec["vision"]:
        if not hint_text and hint_future is not None:
            try:
                hint_text = await hint_future
            except Exception:
                hint_text = ""
        if not hint_text:
            return ModelResult(spec["id"], spec["weight"],
                               error="no_text_for_text_model", answer=None)

    payload = {
        "model": spec["model"],
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": _user_content(images, hint_text, spec["vision"])},
        ],
        "max_tokens": 1200,        # room for reasoning models to think on hard MCQs
        "temperature": 0,
    }
    headers = {
        "Authorization": f"Bearer {config.OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        # Optional attribution headers OpenRouter recommends:
        "HTTP-Referer": "https://mcq-voter.app",
        "X-Title": "MCQ Ensemble Voter",
    }
    try:
        r = await get_client().post(
            f"{config.OPENROUTER_BASE}/chat/completions", headers=headers, json=payload
        )
        r.raise_for_status()
        raw = r.json()["choices"][0]["message"]["content"]
        return _finalize(spec, raw, t0)
    except asyncio.CancelledError:
        return ModelResult(spec["id"], spec["weight"], error="cancelled",
                           latency_ms=int((time.monotonic() - t0) * 1000), answer=None)
    except Exception as e:
        return ModelResult(spec["id"], spec["weight"], error=str(e)[:200],
                           latency_ms=int((time.monotonic() - t0) * 1000), answer=None)


TRANSCRIBE_PROMPT = (
    "Transcribe ALL text in the image(s) exactly and completely: the full "
    "question and EVERY option with its letter (A, B, C, D...). Preserve code, "
    "symbols and math verbatim. Output plain text only, no commentary."
)


async def transcribe(images: list[bytes]) -> str:
    """Use a cheap vision model to OCR blurry images into text, so text-only
    reasoners (e.g. DeepSeek) can vote. Returns '' on any failure."""
    if not images or not config.OPENROUTER_API_KEY:
        return ""
    content = [{"type": "text", "text": TRANSCRIBE_PROMPT}]
    for img in images:
        content.append({
            "type": "image_url",
            "image_url": {"url": f"data:image/jpeg;base64,{_b64(img)}"},
        })
    payload = {
        "model": config.TRANSCRIBER_MODEL,
        "messages": [{"role": "user", "content": content}],
        "max_tokens": 700,
        "temperature": 0,
    }
    headers = {
        "Authorization": f"Bearer {config.OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://mcq-voter.app",
        "X-Title": "MCQ Ensemble Voter",
    }
    try:
        r = await get_client().post(
            f"{config.OPENROUTER_BASE}/chat/completions", headers=headers, json=payload
        )
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"][:2000]
    except Exception:
        return ""
