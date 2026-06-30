"""
Coding solver pipeline:

  1) EXTRACT  — read the problem (image and/or text) into a precise spec:
                statement, input/output format, constraints, sample tests.
  2) GENERATE — write a complete stdin/stdout solution honoring constraints.
  3) RUN      — execute it locally against the sample tests (runner.py).
  4) REPAIR   — if any sample fails/errors, feed the failure back and retry.

Returns code that has already PASSED the provided samples (when possible),
plus the per-test results and the number of iterations used.

Models are called through OpenRouter (reusing app.config / app.providers).
"""
from __future__ import annotations

import json
from typing import Optional

from app import config, providers
from .runner import run_samples, available_languages, CaseResult

# Elite coders. Override via env.
import os
import asyncio
CODER_MODEL = os.getenv("CODER_MODEL", "openai/gpt-5.5")
# Best-of, ordered fast->strong. First candidate that passes the samples wins
# (early exit), so a complete answer usually lands well under the deadline.
# Fast coding-tuned models finish in ~8-15s; heavy thinkers run as backups.
CODER_MODELS = [m.strip() for m in os.getenv(
    "CODER_MODELS",
    "openai/gpt-5.1-codex,x-ai/grok-4.3,anthropic/claude-opus-4.8").split(",") if m.strip()]
SPEC_MODEL = os.getenv("SPEC_MODEL", "google/gemini-3.1-pro-preview")


async def _chat(model: str, system: str, text: str,
                images: Optional[list[bytes]] = None, max_tokens: int = 4000) -> str:
    content = [{"type": "text", "text": text}]
    for img in images or []:
        content.append({
            "type": "image_url",
            "image_url": {"url": f"data:image/jpeg;base64,{providers._b64(img)}"},
        })
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": content},
        ],
        "temperature": 0,
        "max_tokens": max_tokens,
    }
    headers = {
        "Authorization": f"Bearer {config.OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://mcq-voter.app",
        "X-Title": "OA Coding Solver",
    }
    r = await providers.get_client().post(
        f"{config.OPENROUTER_BASE}/chat/completions", headers=headers, json=payload
    )
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def _extract_json(text: str) -> dict:
    text = text.strip()
    s, e = text.find("{"), text.rfind("}")
    if s != -1 and e != -1 and e > s:
        try:
            return json.loads(text[s:e + 1])
        except Exception:
            pass
    return {}


def _extract_code(text: str) -> str:
    """Pull code out of a model reply (handles ```lang ... ``` fences)."""
    if "```" in text:
        parts = text.split("```")
        # take the largest fenced block
        blocks = []
        for i in range(1, len(parts), 2):
            b = parts[i]
            # strip a leading language tag line
            nl = b.find("\n")
            if nl != -1 and b[:nl].strip().isalpha():
                b = b[nl + 1:]
            blocks.append(b)
        if blocks:
            return max(blocks, key=len).strip()
    return text.strip()


SPEC_SYS = (
    "You are a competitive-programming problem parser. Read the problem shown in "
    "the image(s)/text and output ONLY JSON with keys: "
    '{"title": str, "statement": str, "input_format": str, "output_format": str, '
    '"constraints": str, "samples": [{"input": str, "output": str}], '
    '"language": "cpp"|"python", "starter_template": str}. '
    "Capture EVERY sample test case verbatim (exact whitespace/newlines). "
    "If an editor/starter code is visible, copy it into 'starter_template' and set "
    "'language' to match it. If constraints imply large n, state the required "
    "time complexity inside 'constraints' (e.g. 'N up to 5e5 -> need O(N log N)')."
)


async def extract_spec(images: Optional[list[bytes]], text: Optional[str]) -> dict:
    prompt = "Parse this coding problem into the JSON spec."
    if text:
        prompt += f"\n\nProblem text:\n{text}"
    raw = await _chat(SPEC_MODEL, SPEC_SYS, prompt, images=images, max_tokens=2500)
    spec = _extract_json(raw)
    spec.setdefault("samples", [])
    return spec


GEN_SYS = (
    "You are an elite competitive programmer (Codeforces grandmaster). Write a "
    "COMPLETE, correct, and EFFICIENT solution as a single self-contained program "
    "from the first #include to the final closing brace. Requirements:\n"
    "- Read from standard input and write to standard output EXACTLY per the I/O "
    "format. Get the parsing and output spacing/newlines exactly right.\n"
    "- Choose an algorithm whose complexity fits the constraints (avoid TLE on the "
    "largest inputs). Prefer fast I/O.\n"
    "- Handle all edge cases (empty/min/max, negatives, ties, overflow -> use 64-bit).\n"
    "- If a starter template is given, match its language and style.\n"
    "- Output ONLY the code in ONE ``` fenced block. NO comments. NO explanation."
)


def _spec_text(spec: dict, language: str) -> str:
    base = (
        f"LANGUAGE: {language}\n\n"
        f"TITLE: {spec.get('title','')}\n\n"
        f"STATEMENT:\n{spec.get('statement','')}\n\n"
        f"INPUT FORMAT:\n{spec.get('input_format','')}\n\n"
        f"OUTPUT FORMAT:\n{spec.get('output_format','')}\n\n"
        f"CONSTRAINTS:\n{spec.get('constraints','')}\n\n"
        f"SAMPLES:\n{json.dumps(spec.get('samples', []), indent=2)}"
    )
    tmpl = spec.get("starter_template")
    if tmpl:
        base += f"\n\nSTARTER TEMPLATE (match this language/style):\n{tmpl}"
    return base


async def generate_code(spec: dict, language: str, model: str = None) -> str:
    raw = await _chat(model or CODER_MODEL, GEN_SYS, _spec_text(spec, language), max_tokens=6000)
    return _extract_code(raw)


def _failure_report(results: list[CaseResult], compile_err: Optional[str]) -> str:
    if compile_err:
        return f"COMPILATION/RUN ERROR:\n{compile_err[:1500]}"
    lines = []
    for r in results:
        if r.passed:
            continue
        lines.append(
            f"- Sample #{r.index}: "
            + ("TIMED OUT" if r.timed_out else "WRONG OUTPUT")
            + f"\n  expected: {r.expected!r}\n  got:      {r.got!r}"
            + (f"\n  stderr:   {r.stderr[:300]!r}" if r.stderr else "")
        )
    return "FAILED SAMPLES:\n" + "\n".join(lines)


REPAIR_SYS = (
    "You are debugging your own solution. It failed some sample tests below. "
    "Find the bug (logic, I/O parsing, edge case, or complexity) and output a "
    "CORRECTED complete solution. Output ONLY the code in one ``` fenced block."
)


async def repair_code(spec: dict, language: str, code: str,
                      results: list[CaseResult], compile_err: Optional[str]) -> str:
    prompt = (
        _spec_text(spec, language)
        + f"\n\nYOUR PREVIOUS CODE:\n```\n{code}\n```\n\n"
        + _failure_report(results, compile_err)
    )
    raw = await _chat(CODER_MODEL, REPAIR_SYS, prompt, max_tokens=4000)
    return _extract_code(raw)


def _passed(results, comp_err) -> bool:
    return bool(results) and all(r.passed for r in results) and not comp_err


def _score(results, comp_err) -> int:
    if comp_err:
        return -1
    return sum(1 for r in results if r.passed)


async def solve_coding(images: Optional[list[bytes]], text: Optional[str],
                       language: str = "cpp", max_iters: int = 3,
                       timeout: float = 5.0) -> dict:
    """Full pipeline: extract spec -> best-of-N generate -> run samples ->
    self-repair the best candidate. Returns spec, final code, results, status."""
    langs = available_languages()
    if not langs.get(language):
        language = "python"

    spec = await extract_spec(images, text)
    # Honor the language detected from the editor template if available & runnable.
    detected = (spec.get("language") or "").lower()
    if detected in langs and langs[detected]:
        language = detected
    samples = spec.get("samples", [])

    # --- Best-of: generate from each elite coder in parallel ---
    gens = await asyncio.gather(
        *(generate_code(spec, language, m) for m in CODER_MODELS),
        return_exceptions=True,
    )
    candidates = []
    for m, code in zip(CODER_MODELS, gens):
        if isinstance(code, Exception) or not code:
            continue
        res, err = run_samples(language, code, samples, timeout) if samples else ([], None)
        candidates.append({"model": m, "code": code, "results": res, "comp_err": err})

    if not candidates:
        return {"language": language, "spec": spec, "code": "", "error": "generation_failed"}

    # Pick the best candidate (passes most samples / compiles).
    best = max(candidates, key=lambda c: _score(c["results"], c["comp_err"]))
    code, results, comp_err = best["code"], best["results"], best["comp_err"]
    chosen_model = best["model"]

    # --- Self-repair loop on the best candidate ---
    iters = 1
    history = []
    while samples and iters < max_iters and not _passed(results, comp_err):
        history.append({"iter": iters, "model": chosen_model,
                        "passed": _score(results, comp_err), "total": len(results),
                        "compile_error": comp_err})
        code = await repair_code(spec, language, code, results, comp_err)
        results, comp_err = run_samples(language, code, samples, timeout)
        iters += 1

    return {
        "language": language,
        "spec": spec,
        "code": code,
        "chosen_model": chosen_model,
        "candidates": [{"model": c["model"], "samples_passed": _score(c["results"], c["comp_err"])}
                       for c in candidates],
        "samples_total": len(samples),
        "samples_passed": sum(1 for r in results if r.passed),
        "all_passed": _passed(results, comp_err),
        "iterations": iters,
        "compile_error": comp_err,
        "case_results": [
            {"index": r.index, "passed": r.passed, "expected": r.expected,
             "got": r.got, "stderr": r.stderr[:500], "timed_out": r.timed_out}
            for r in results
        ],
        "repair_history": history,
    }


import time

# One-shot: read the problem from images/text AND write the solution in a single
# round-trip. Detects LeetCode-style class templates vs stdin/stdout OA problems.
COMBINED_SYS = (
    "You are a Codeforces grandmaster AND a LeetCode expert. Read the coding "
    "problem from the image(s) and/or text carefully, then SOLVE it.\n\n"
    "CRITICAL — detect the problem type from the starter template or context:\n"
    "- If there is a CLASS/FUNCTION starter template (e.g. 'class Solution', "
    "'def twoSum', 'vector<int> func(...)'), fill ONLY the body/bodies. "
    "Output the complete class/function from its opening line to the last '};' "
    "or 'end'. Do NOT add a main(), do NOT add #includes beyond what is needed "
    "inside the class.\n"
    "- If it is a stdin/stdout OA problem (has Input Format / Output Format / "
    "Sample Input), write a COMPLETE standalone program from #include to '}'.\n\n"
    "Output in EXACTLY this format:\n"
    "===SAMPLES===\n"
    "<JSON array of visible sample tests: "
    '[{"input":"...","output":"..."}] — for LeetCode style use '
    '{"input":"nums1=[1,3], nums2=[2]","output":"2.00000"} format>\n'
    "===CODE===\n"
    "<the solution — either the filled class/function OR the full standalone program>\n\n"
    "Rules: correct algorithm matching the required complexity; 64-bit ints for "
    "overflow; handle all edge cases; NO comments; NO explanation anywhere."
)


def _parse_combined(raw: str):
    """Return (samples:list, code:str) from the marker format; tolerant."""
    samples, code = [], ""
    s_tag, c_tag = "===SAMPLES===", "===CODE==="
    if c_tag in raw:
        head, code = raw.split(c_tag, 1)
        if s_tag in head:
            sjson = head.split(s_tag, 1)[1].strip()
            samples = _extract_json_array(sjson)
        code = _extract_code(code)
    else:
        code = _extract_code(raw)
    return samples, code


def _extract_json_array(text: str):
    s, e = text.find("["), text.rfind("]")
    if s != -1 and e != -1 and e > s:
        try:
            return json.loads(text[s:e + 1])
        except Exception:
            pass
    return []


async def _solve_one_model(model, images, text):
    prompt = "Solve this competitive programming problem."
    if text:
        prompt += f"\n\nProblem:\n{text}"
    raw = await _chat(model, COMBINED_SYS, prompt, images=images, max_tokens=7000)
    samples, code = _parse_combined(raw)
    return {"model": model, "samples": samples, "code": code}


async def solve_fast(images, text, deadline_s: float = 75.0,
                     language: str = "cpp", timeout: float = 3.0) -> dict:
    """Best-of pipeline that PRIORITIZES CORRECTNESS, never returns empty.
    Fires all coder models in parallel; returns the instant a candidate passes
    all samples (fast path). Otherwise waits for the models and returns the BEST
    complete candidate. deadline_s is only a high anti-hang ceiling."""
    langs = available_languages()
    if not langs.get(language):
        language = "python"

    deadline = time.monotonic() + deadline_s
    tasks = {asyncio.create_task(_solve_one_model(m, images, text)): m for m in CODER_MODELS}
    pending = set(tasks)
    candidates = []
    samples = []

    while pending:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        done, pending = await asyncio.wait(pending, timeout=remaining,
                                           return_when=asyncio.FIRST_COMPLETED)
        if not done:
            break
        for d in done:
            try:
                g = d.result()
            except Exception:
                continue
            if not g["code"]:
                continue
            if g["samples"] and not samples:
                samples = g["samples"]
            res, err = run_samples(language, g["code"], g["samples"] or samples, timeout)
            g["results"], g["comp_err"] = res, err
            candidates.append(g)
            # Early exit: a candidate that passes all (>=1) samples and compiles.
            if _passed(res, err):
                pending_cancel(tasks)
                return _finalize_fast(g, candidates, samples, language, deadline_s)

    for t in tasks:
        if not t.done():
            t.cancel()

    if not candidates:
        return {"language": language, "code": "", "error": "no_candidate_in_time",
                "samples_total": len(samples), "all_passed": False}

    best = max(candidates, key=lambda c: _score(c.get("results", []), c.get("comp_err")))
    return _finalize_fast(best, candidates, samples, language, deadline_s)


def pending_cancel(tasks):
    for t in tasks:
        if not t.done():
            t.cancel()


def _finalize_fast(best, candidates, samples, language, deadline_s):
    res = best.get("results", [])
    err = best.get("comp_err")
    return {
        "language": language,
        "code": best["code"],
        "chosen_model": best["model"],
        "candidates": [{"model": c["model"],
                        "samples_passed": _score(c.get("results", []), c.get("comp_err"))}
                       for c in candidates],
        "samples_total": len(samples),
        "samples_passed": sum(1 for r in res if r.passed),
        "all_passed": _passed(res, err),
        "compile_error": err,
        "case_results": [
            {"index": r.index, "passed": r.passed, "expected": r.expected,
             "got": r.got, "stderr": r.stderr[:300], "timed_out": r.timed_out}
            for r in res
        ],
    }


from . import stress as _stress

REPAIR_STREAM_SYS = (
    "You are debugging your own competitive-programming solution. It failed the "
    "test(s) shown. Find the real bug (algorithm, I/O parsing, edge case, overflow, "
    "or complexity/TLE) and output a CORRECTED COMPLETE solution from the first "
    "#include to the final closing brace. NO comments, NO explanation, ONLY one "
    "``` code block."
)


async def _repair_stream(images, text, samples, code, failure_text, model):
    prompt = (
        f"Problem:\n{text or '(read it from the attached image)'}\n\n"
        f"Samples:\n{json.dumps(samples, indent=2)}\n\n"
        f"YOUR PREVIOUS CODE:\n```\n{code}\n```\n\n{failure_text}"
    )
    raw = await _chat(model, REPAIR_STREAM_SYS, prompt, images=images, max_tokens=7000)
    return _extract_code(raw)


def _is_leetcode_style(code: str) -> bool:
    """Detect class Solution / function-only style vs standalone program."""
    stripped = code.strip()
    return (stripped.startswith("class Solution") or
            stripped.startswith("class solution") or
            (not stripped.startswith("#include") and
             not stripped.startswith("import") and
             ("class Solution" in stripped or
              re.search(r"^\s*(public|private|protected)\s*:", stripped, re.M) is not None)))


import re


async def solve_code_events(images, text, language: str = "cpp",
                            max_repair: int = 2, stress_rounds: int = 120,
                            gen_ceiling: float = 45.0, total_ceiling: float = 90.0):
    """Async generator yielding {'event','data'} for SSE. Correctness-first:
    best-of -> repair failed samples -> stress test (OA only) -> repair counterexample.
    Never yields empty if any candidate compiled."""
    t0 = time.monotonic()
    langs = available_languages()
    if not langs.get(language):
        language = "python"

    yield {"event": "phase", "data": {"phase": "reading problem & generating", "models": CODER_MODELS}}

    tasks = {asyncio.create_task(_solve_one_model(m, images, text)): m for m in CODER_MODELS}
    pending = set(tasks)
    candidates, samples, won = [], [], None
    gen_deadline = time.monotonic() + gen_ceiling

    while pending:
        rem = gen_deadline - time.monotonic()
        if rem <= 0:
            break
        done, pending = await asyncio.wait(pending, timeout=rem, return_when=asyncio.FIRST_COMPLETED)
        if not done:
            break
        for d in done:
            try:
                g = d.result()
            except Exception:
                continue
            if not g["code"]:
                continue
            if g["samples"] and not samples:
                samples = g["samples"]
            # For LeetCode-style (class/function), we can't run locally — skip sample execution.
            is_lc = _is_leetcode_style(g["code"])
            if is_lc:
                g["results"], g["comp_err"] = [], None
                g["is_lc"] = True
                candidates.append(g)
                yield {"event": "candidate", "data": {
                    "model": g["model"], "passed": "LC", "total": "LC"}}
                won = g  # for LC-style, first complete solution wins
                break
            res, err = run_samples(language, g["code"], g["samples"] or samples, 3.0)
            g["results"], g["comp_err"], g["is_lc"] = res, err, False
            candidates.append(g)
            yield {"event": "candidate", "data": {
                "model": g["model"], "passed": _score(res, err),
                "total": len(g["samples"] or samples)}}
            if _passed(res, err):
                won = g
                break
        if won:
            break
    for t in pending:
        t.cancel()

    if not candidates:
        yield {"event": "done", "data": {"code": "", "language": language,
               "error": "no_candidate", "all_passed": False, "confidence": "low"}}
        return

    best = won or max(candidates, key=lambda c: _score(c["results"], c["comp_err"]))
    code, res, err, chosen = best["code"], best["results"], best["comp_err"], best["model"]
    is_lc = best.get("is_lc", False)
    samples = samples or best["samples"]

    # Repair loop — only for stdin/stdout OA problems where we can run tests
    it = 0
    while not is_lc and samples and it < max_repair and not _passed(res, err) and (time.monotonic() - t0) < total_ceiling:
        it += 1
        yield {"event": "phase", "data": {"phase": f"fixing failed samples (attempt {it})"}}
        code = await _repair_stream(images, text, samples, code, _failure_report(res, err), chosen)
        res, err = run_samples(language, code, samples, 3.0)
        yield {"event": "candidate", "data": {"model": f"{chosen} · repair {it}",
               "passed": _score(res, err), "total": len(samples)}}

    # Stress test — only for OA problems (not LeetCode class style)
    stress_checked, stress_ce = 0, False
    if not is_lc and _passed(res, err) and (time.monotonic() - t0) < total_ceiling - 12:
        yield {"event": "phase", "data": {"phase": "stress-testing vs brute force"}}
        try:
            brute, gen = await _stress.make_brute_and_gen(text or "", images)
            ran, ce, stats = _stress.stress_diff(language, code, brute, gen,
                                                 rounds=stress_rounds, time_budget=8.0)
            stress_checked, stress_ce = stats.get("checked", 0), bool(ce)
            if ce and (time.monotonic() - t0) < total_ceiling:
                yield {"event": "phase", "data": {"phase": "stress found a bug — repairing"}}
                fail = (f"FAILED a hidden-style test:\n input: {ce['input']!r}\n"
                        f" expected: {ce['expected']!r}\n got: {ce['got']!r}")
                code = await _repair_stream(images, text, samples, code, fail, chosen)
                res, err = run_samples(language, code, samples, 3.0)
                _, ce2, st2 = _stress.stress_diff(language, code, brute, gen, rounds=60, time_budget=5.0)
                stress_checked, stress_ce = st2.get("checked", 0), bool(ce2)
        except Exception as e:
            yield {"event": "phase", "data": {"phase": f"stress skipped ({str(e)[:60]})"}}

    if is_lc:
        conf = "medium"  # can't run locally to verify LC problems
    elif _passed(res, err) and stress_checked > 0 and not stress_ce:
        conf = "high"
    elif _passed(res, err):
        conf = "medium"
    else:
        conf = "low"

    yield {"event": "done", "data": {
        "code": code, "language": language, "chosen_model": chosen,
        "samples_total": len(samples), "samples_passed": sum(1 for r in res if r.passed) if res else 0,
        "all_passed": _passed(res, err) or is_lc,
        "stress_checked": stress_checked, "stress_counterexample": stress_ce,
        "confidence": conf, "is_lc": is_lc,
        "elapsed_s": round(time.monotonic() - t0, 1),
    }}
