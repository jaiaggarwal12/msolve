"""
FastAPI entrypoint.

Endpoints:
  POST /solve        -> ONE question, 1+ images. Hard 15s-budget, early consensus.
  POST /solve_batch  -> MANY questions at once (e.g. 20). Each question is a group
                        of image indices; every question is voted independently and
                        all questions run concurrently.
  GET  /health
  GET  /             -> serves the mobile PWA.

Guarantee: each question resolves within its deadline no matter what. Whatever
votes arrived (or early consensus) are tallied; stragglers are cancelled.
"""
import asyncio
import json
import time
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, File, Form, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import config, providers
from .voting import ModelResult, VoteOutcome, tally


@asynccontextmanager
async def lifespan(app: FastAPI):
    providers.get_client()
    yield
    await providers.aclose()


app = FastAPI(title="MCQ Ensemble Voter", lifespan=lifespan)


def _best_model_id() -> Optional[str]:
    models = config.enabled_models()
    return max(models, key=lambda m: m["weight"])["id"] if models else None


async def _run_tier(models, images, hint_text, deadline, best,
                    prior: list[ModelResult], hint_future=None) -> list[ModelResult]:
    """Run one set of models against a shared wall-clock deadline, with
    early-exit once enough models agree. Returns this tier's results."""
    tasks = {asyncio.create_task(
                providers.call_model(m, images, hint_text, hint_future)): m
             for m in models}
    results: list[ModelResult] = []
    pending = set(tasks.keys())

    while pending:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        done, pending = await asyncio.wait(
            pending, timeout=remaining, return_when=asyncio.FIRST_COMPLETED
        )
        if not done:
            break
        for d in done:
            try:
                results.append(d.result())
            except Exception:
                pass
        outcome = tally(prior + results, best_model_id=best)
        if outcome.answer and outcome.voters >= config.EARLY_EXIT_MIN_VOTERS:
            break

    for t, m in tasks.items():
        if not t.done():
            t.cancel()
            results.append(ModelResult(m["id"], m["weight"], error="deadline", answer=None))
    return results


async def run_ensemble(images: list[bytes], hint_text: Optional[str],
                       deadline_s: float) -> tuple[VoteOutcome, list[ModelResult]]:
    """Two-pass: run cheap+strong CORE models first. Escalate to frontier
    reasoning models only if the core pass disagrees or is low-confidence.
    Everything shares ONE wall-clock deadline."""
    if not config.enabled_models():
        return VoteOutcome(answer=None, decided_reason="no_models_configured"), []

    best = _best_model_id()
    deadline = time.monotonic() + deadline_s

    core = config.core_models()
    escalate = config.escalate_models()

    # If any enabled model is text-only (e.g. DeepSeek) and we have images but no
    # text yet, OCR the images first so that model can vote too.
    needs_text = any(not m["vision"] for m in (core + escalate))
    if needs_text and images and not hint_text:
        hint_text = await providers.transcribe(images)

    results: list[ModelResult] = []
    if core:
        results += await _run_tier(core, images, hint_text, deadline, best, results)

    core_outcome = tally(results, best_model_id=best)
    need_escalation = (
        escalate
        and (core_outcome.answer is None
             or core_outcome.voters < 2                         # need >=2 real votes
             or core_outcome.agreement < config.ESCALATE_AGREEMENT_BELOW)
        and time.monotonic() < deadline
    )
    # If there were no core models at all, escalate models are the whole ensemble.
    if escalate and not core:
        need_escalation = True

    if need_escalation:
        results += await _run_tier(escalate, images, hint_text, deadline, best, results)

    final = tally(results, best_model_id=best)
    final.decided_reason += "+escalated" if need_escalation else "+core_only"
    return final, results


def _result_payload(outcome: VoteOutcome, results: list[ModelResult]) -> dict:
    return {
        "answer": outcome.answer,
        "answer_text": outcome.answer_text,
        "confidence": outcome.agreement,
        "voters": outcome.voters,
        "scores": {k: round(v, 3) for k, v in outcome.scores.items()},
        "reason": outcome.decided_reason,
        "models": [
            {
                "id": r.model_id,
                "answer": r.answer,
                "confidence": round(r.confidence, 2),
                "latency_ms": r.latency_ms,
                "error": r.error,
            }
            for r in sorted(results, key=lambda x: x.model_id)
        ],
    }


@app.post("/solve")
async def solve(
    images: list[UploadFile] = File(default=[]),
    text: Optional[str] = Form(default=None),
    deadline_s: Optional[float] = Form(default=None),
):
    t0 = time.monotonic()
    img_bytes = [await f.read() for f in images] if images else []
    budget = deadline_s or config.SERVER_DEADLINE_S
    outcome, results = await run_ensemble(img_bytes, text, budget)
    payload = _result_payload(outcome, results)
    payload["server_elapsed_ms"] = int((time.monotonic() - t0) * 1000)
    return JSONResponse(payload)


@app.post("/solve_batch")
async def solve_batch(
    images: list[UploadFile] = File(default=[]),
    groups: str = Form(...),              # JSON: [[0,1],[2],[3,4]] -> file indices per question
    deadline_s: Optional[float] = Form(default=None),
):
    """Solve many questions concurrently. Each question votes independently."""
    t0 = time.monotonic()
    all_bytes = [await f.read() for f in images] if images else []
    try:
        grouping: list[list[int]] = json.loads(groups)
    except Exception:
        return JSONResponse({"error": "groups must be JSON like [[0,1],[2]]"}, status_code=400)

    budget = deadline_s or config.SERVER_DEADLINE_S

    async def solve_question(idx_list):
        imgs = [all_bytes[i] for i in idx_list if 0 <= i < len(all_bytes)]
        outcome, results = await run_ensemble(imgs, None, budget)
        return _result_payload(outcome, results)

    # All questions run concurrently; each is internally deadline-bounded.
    answers = await asyncio.gather(*(solve_question(g) for g in grouping))
    for i, a in enumerate(answers):
        a["question_index"] = i

    return JSONResponse({
        "questions": answers,
        "count": len(answers),
        "server_elapsed_ms": int((time.monotonic() - t0) * 1000),
    })


@app.post("/solve_stream")
async def solve_stream(
    images: list[UploadFile] = File(default=[]),
    text: Optional[str] = Form(default=None),
):
    """Server-Sent Events for ONE question. Emits each model's vote as it
    arrives, then a final 'done' event. Hard deadline guarantees a 'done' within
    STREAM_DEADLINE_S even if models hang."""
    img_bytes = [await f.read() for f in images] if images else []
    models = config.enabled_models()
    best = _best_model_id()

    def sse(event: str, data: dict) -> str:
        return f"event: {event}\ndata: {json.dumps(data)}\n\n"

    async def gen():
        if not models:
            yield sse("done", {"answer": None, "answer_text": "No models configured",
                               "confidence": 0, "voters": 0, "scores": {}, "models": []})
            return

        deadline = time.monotonic() + config.STREAM_DEADLINE_S
        yield sse("start", {
            "models": [m["id"] for m in models],
            "deadline_s": config.STREAM_DEADLINE_S,
        })

        tasks = {asyncio.create_task(providers.call_model(m, img_bytes, text)): m
                 for m in models}
        results: list[ModelResult] = []
        pending = set(tasks.keys())

        while pending:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            done, pending = await asyncio.wait(
                pending, timeout=remaining, return_when=asyncio.FIRST_COMPLETED
            )
            if not done:
                break
            for d in done:
                try:
                    r = d.result()
                except Exception:
                    continue
                results.append(r)
                yield sse("model", {
                    "id": r.model_id, "answer": r.answer,
                    "answer_text": r.answer_text, "confidence": round(r.confidence, 2),
                    "latency_ms": r.latency_ms, "error": r.error,
                })
            interim = tally(results, best_model_id=best)
            if interim.answer and interim.voters >= config.EARLY_EXIT_MIN_VOTERS:
                break

        # Cancel stragglers; they abstain.
        for t, m in tasks.items():
            if not t.done():
                t.cancel()
                results.append(ModelResult(m["id"], m["weight"], error="deadline", answer=None))
                yield sse("model", {"id": m["id"], "answer": None, "answer_text": "",
                                    "confidence": 0, "latency_ms": None, "error": "deadline"})

        final = tally(results, best_model_id=best)
        yield sse("done", {
            "answer": final.answer, "answer_text": final.answer_text,
            "confidence": final.agreement, "voters": final.voters,
            "scores": {k: round(v, 3) for k, v in final.scores.items()},
        })

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/code_stream")
async def code_stream(
    images: list[UploadFile] = File(default=[]),
    text: Optional[str] = Form(default=None),
):
    """SSE for ONE coding problem: best-of generation + self-repair + stress
    testing. Code execution runs LOCALLY on this server — keep it private."""
    img_bytes = [await f.read() for f in images] if images else []
    from coding.solver import solve_code_events  # lazy import (keeps MCQ startup clean)

    def sse(event: str, data: dict) -> str:
        return f"event: {event}\ndata: {json.dumps(data)}\n\n"

    async def gen():
        try:
            async for item in solve_code_events(img_bytes, text):
                yield sse(item["event"], item["data"])
        except Exception as e:
            yield sse("done", {"code": "", "error": str(e)[:300], "all_passed": False,
                               "confidence": "low"})

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/health")
async def health():
    return {
        "ok": True,
        "openrouter_key_set": bool(config.OPENROUTER_API_KEY),
        "core_models": [m["id"] for m in config.core_models()],
        "escalate_models": [m["id"] for m in config.escalate_models()],
        "server_deadline_s": config.SERVER_DEADLINE_S,
    }


# Serve the PWA (index.html, manifest, sw, icons) from /  ---- keep this LAST.
app.mount("/", StaticFiles(directory="web", html=True), name="web")
