"""
Central config: timing budget, model roster, vote weights.

Routing: ALL models go through OpenRouter (one OPENROUTER_API_KEY, one bill,
one OpenAI-compatible endpoint). To switch a model you just change its
OpenRouter id string below.

WEIGHTS: start roughly by capability, then tune from your own practice-paper
accuracy. Higher = more trusted in the vote.
"""
import os

# --- Tiny .env loader (no dependency): reads KEY=VALUE lines if a .env exists ---
def _load_dotenv(path=".env"):
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip().strip('"').strip("'")
                os.environ.setdefault(k, v)
    except FileNotFoundError:
        pass


_load_dotenv()

# ---- One key to rule them all ----
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
OPENROUTER_BASE = os.getenv("OPENROUTER_BASE", "https://openrouter.ai/api/v1")

# ---- Timing budget (seconds) ----
TOTAL_BUDGET_S = 15.0
CLIENT_OVERHEAD_S = 4.0            # phone: capture/upload/render
SERVER_DEADLINE_S = float(os.getenv("SERVER_DEADLINE_S", TOTAL_BUDGET_S - CLIENT_OVERHEAD_S))

# Answer as soon as this many models have voted on the leading option.
# Set to the model count so we wait for ALL of them (deadline still caps it).
EARLY_EXIT_MIN_VOTERS = int(os.getenv("EARLY_EXIT_MIN_VOTERS", "4"))

# Hard server-side deadline for the streaming endpoint (single question). The
# client adds a little for upload/render; keep total <= ~15s click-to-answer.
STREAM_DEADLINE_S = float(os.getenv("STREAM_DEADLINE_S", "13"))

# ---- Two-pass escalation ----
# "core"     = strong + cheap, run on EVERY question (first pass).
# "escalate" = frontier reasoning, run ONLY when core models disagree / are
#              low-confidence (the hard ~20%). Saves money on easy questions.
ESCALATE_AGREEMENT_BELOW = float(os.getenv("ESCALATE_AGREEMENT_BELOW", "0.7"))

# NOTE (June 2026): OpenRouter model ids change. If one 404s, check the list at
# https://openrouter.ai/models and override via the matching env var.
# Cheap vision model for optional OCR transcription (only used if a text-only
# model is ever added back to the roster). Harmless to keep defined.
TRANSCRIBER_MODEL = os.getenv("TRANSCRIBER_MODEL", "google/gemini-3-flash-preview")

# NOTE: model ids verified live on OpenRouter (June 2026). Override via env var.
# All four are VISION models and ALL vote on every question (no DeepSeek: it
# can't see images, is slow, and wasted money on a transcription step).
MODELS = [
    {
        "id": "gpt",
        "model": os.getenv("OPENAI_MODEL", "openai/gpt-5.5"),
        "weight": 1.4, "vision": True, "tier": "core",
    },
    {
        "id": "claude",
        "model": os.getenv("ANTHROPIC_MODEL", "anthropic/claude-opus-4.8"),
        "weight": 1.4, "vision": True, "tier": "core",
    },
    {
        "id": "gemini",
        "model": os.getenv("GEMINI_MODEL", "google/gemini-3.1-pro-preview"),
        "weight": 1.2, "vision": True, "tier": "core",
    },
    {
        "id": "grok",
        "model": os.getenv("GROK_MODEL", "x-ai/grok-4.3"),
        "weight": 1.1, "vision": True, "tier": "core",
    },
]

# A model is "enabled" purely by having the OpenRouter key set. Disable an
# individual model by listing its id in DISABLED_MODELS (comma-separated).
_DISABLED = {s.strip() for s in os.getenv("DISABLED_MODELS", "").split(",") if s.strip()}


def _live(m):
    return bool(OPENROUTER_API_KEY) and m["id"] not in _DISABLED


def core_models():
    return [m for m in MODELS if _live(m) and m["tier"] == "core"]


def escalate_models():
    return [m for m in MODELS if _live(m) and m["tier"] == "escalate"]


def enabled_models():
    return [m for m in MODELS if _live(m)]
