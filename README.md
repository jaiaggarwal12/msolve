# MCQ Ensemble Voter

A mobile web app (PWA) for your ML "AI Usability" assessments. Snap MCQ photos,
the backend asks several LLMs in parallel, and a **confidence-weighted vote**
returns the answer with the **full option text**. Designed to stay inside a tight
time budget and to keep working even if some models are slow or fail.

> Built for the assessment that explicitly allows multiple AI tools and your own
> AI workflow/app. Use it where permitted.

## What it does

- **WhatsApp-style capture:** live camera + shutter. Keep shooting to add several
  photos to one question, or tap **Next Q** to start a new question.
- **Two modes, both supported:**
  - Several photos = **one long question** (read together, one voted answer).
  - Many separate questions (**20+**) batched → a **list of answers**, each voted
    independently.
- **Multi-LLM voting:** GPT-4o mini, Gemini 2.5 Flash, Claude 3.5 Haiku (+ optional
  Grok vision, DeepSeek text). Each returns `{answer, answer_text, confidence}`.
- **Reliability:** a slow/failed/garbled model **abstains** (never a wrong vote).
  Each question resolves within a hard deadline; stragglers are cancelled.
- **Speed:** parallel calls + early-exit once enough models agree + connection reuse.

## Architecture

```
iPhone PWA (Safari, Add to Home Screen)
   |  live camera, zoom, multi-capture, grouping
   v
FastAPI backend  /solve  /solve_batch
   |  fan out each question to all models in parallel (asyncio)
   |  single shared deadline; early consensus cutoff
   v
Confidence-weighted vote -> answer + full option text
```

## Project layout

```
app/
  config.py      # 15s budget, model roster, vote weights
  providers.py   # async calls to each LLM (multi-image), defensive parsing
  voting.py      # parsing + confidence-weighted tally + tie-break ladder
  main.py        # /solve, /solve_batch, /health, serves the PWA
web/
  index.html     # camera + results screens
  app.js         # capture, grouping, batch submit, render
  style.css      # mobile-first dark UI
  sw.js          # service worker (installable PWA)
  manifest.webmanifest
```

## Run locally (Windows)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# set the keys you have (any missing provider is auto-disabled)
$env:OPENAI_API_KEY="sk-..."
$env:GEMINI_API_KEY="..."
$env:ANTHROPIC_API_KEY="..."

uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open http://localhost:8000 on the PC to test the UI. **Note:** the iPhone camera
needs **HTTPS**, so for phone use deploy to a free host (below) — `localhost`
camera only works on the same machine.

## Deploy free (gets you HTTPS, which the camera requires)

### Render (recommended, free tier, Docker)
1. Push this folder to a GitHub repo.
2. Render → **New +** → **Blueprint** → select the repo (`render.yaml` is detected).
3. Add your API keys in the env vars panel.
4. Deploy → you get `https://mcq-voter.onrender.com`.

### Railway / Fly.io
- Railway: New Project → Deploy from repo → it uses the `Dockerfile`/`Procfile`.
  Add API keys in Variables.
- Fly.io: `fly launch` (uses the Dockerfile), `fly secrets set OPENAI_API_KEY=...`.

## Install on iPhone 15 Pro / 16

1. Open your deployed `https://...` URL in **Safari**.
2. Allow camera permission.
3. Share button → **Add to Home Screen**. It launches full-screen like an app.

## Tuning

In `app/config.py` (or as env vars):
- `SERVER_DEADLINE_S` — server's slice of your click-to-answer budget (default 11s;
  the phone keeps ~4s for capture/upload/render → ~15s total).
- `EARLY_EXIT_MIN_VOTERS` — answer as soon as this many models agree (default 3).
- `MODELS[*].weight` — **calibrate from your own practice papers**: run the tool on
  questions with known answers, measure each model's accuracy, raise/lower weights.

## Cost (rough)

- ~$0.003–0.01 per question across all models (small image + ~80 tokens out).
- 50 questions/day ≈ $0.15–0.50/day → ~$5–15/month.
- Hosting: free tier on Render/Railway/Fly. HTTPS included.

## Notes / honesty

- In-app camera uses **digital zoom** (1x–5x). True optical 0.5x needs the native
  camera — use the **"Add from native camera / gallery"** button for the sharpest
  shots when text is tiny.
- DeepSeek is **text-only**: it only votes if OCR/hint text is supplied; otherwise
  it abstains.
- Treat the agreement % as a confidence signal — low agreement means the models
  disagree and the question is worth a human look.
```
