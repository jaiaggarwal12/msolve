"""
Differential stress testing — the real lever for hidden-test correctness.

Idea: ask a model for (a) a SIMPLE brute-force solution that is obviously correct
for small inputs, and (b) a random test generator that emits small valid inputs.
Then run the fast candidate and the brute force on many random inputs and compare.
A divergence is a concrete counterexample the candidate is WRONG on — which we
feed back to the repair step. This catches wrong algorithms that pass the sample.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from typing import Optional

from app import config, providers
from .runner import Compiled, _normalize

STRESS_SYS = (
    "For the given competitive-programming problem, output EXACTLY two Python "
    "programs in this marker format:\n"
    "===BRUTE===\n"
    "<Python: read the SAME stdin format, solve CORRECTLY with a simple brute "
    "force (may be slow); print the answer in the SAME output format>\n"
    "===GEN===\n"
    "<Python: read one integer seed from sys.argv[1], seed random, and print ONE "
    "random VALID test to stdout using the SAME input format but with SMALL bounds "
    "(tiny N, small coordinate ranges) so the brute force is fast>\n"
    "No comments, no explanation."
)


def _split_two(raw: str):
    brute = gen = ""
    if "===GEN===" in raw and "===BRUTE===" in raw:
        after = raw.split("===BRUTE===", 1)[1]
        b, g = after.split("===GEN===", 1)
        brute, gen = _code(b), _code(g)
    return brute, gen


def _code(text: str) -> str:
    if "```" in text:
        parts = text.split("```")
        blocks = []
        for i in range(1, len(parts), 2):
            b = parts[i]
            nl = b.find("\n")
            if nl != -1 and b[:nl].strip().isalpha():
                b = b[nl + 1:]
            blocks.append(b)
        if blocks:
            return max(blocks, key=len).strip()
    return text.strip()


async def make_brute_and_gen(problem_text: str, images=None):
    content = [{"type": "text", "text": f"Problem:\n{problem_text}"}]
    for img in images or []:
        content.append({"type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{providers._b64(img)}"}})
    payload = {
        "model": os.getenv("STRESS_MODEL", "openai/gpt-5.1-codex"),
        "messages": [{"role": "system", "content": STRESS_SYS},
                     {"role": "user", "content": content}],
        "temperature": 0, "max_tokens": 3000,
    }
    headers = {"Authorization": f"Bearer {config.OPENROUTER_API_KEY}",
               "Content-Type": "application/json",
               "HTTP-Referer": "https://mcq-voter.app", "X-Title": "OA Stress"}
    r = await providers.get_client().post(
        f"{config.OPENROUTER_BASE}/chat/completions", headers=headers, json=payload)
    r.raise_for_status()
    return _split_two(r.json()["choices"][0]["message"]["content"])


def _run_py(path: str, args: list[str], stdin_data: str, timeout: float):
    try:
        p = subprocess.run([sys.executable, path, *args], input=stdin_data,
                           capture_output=True, text=True, timeout=timeout, shell=False)
        return p.stdout, p.stderr, False
    except subprocess.TimeoutExpired:
        return "", "timeout", True
    except Exception as e:
        return "", str(e), False


def stress_diff(language: str, candidate_code: str, brute_code: str, gen_code: str,
                rounds: int = 120, time_budget: float = 8.0, per_run_timeout: float = 2.0):
    """Returns (ran_ok, counterexample_or_None, stats). counterexample is
    {input, expected, got} on the first divergence found."""
    if not brute_code or not gen_code:
        return False, None, {"reason": "no_brute_or_gen", "checked": 0}

    tmp = tempfile.mkdtemp(prefix="oa_stress_")
    brute_path = os.path.join(tmp, "brute.py")
    gen_path = os.path.join(tmp, "gen.py")
    with open(brute_path, "w", encoding="utf-8") as f:
        f.write(brute_code)
    with open(gen_path, "w", encoding="utf-8") as f:
        f.write(gen_code)

    prog = Compiled(language, candidate_code)
    deadline = time.monotonic() + time_budget
    checked = 0
    try:
        if prog.compile_error:
            return False, None, {"reason": "candidate_compile_error", "checked": 0}
        for seed in range(rounds):
            if time.monotonic() > deadline:
                break
            inp, gerr, gto = _run_py(gen_path, [str(seed)], "", per_run_timeout)
            if gto or not inp.strip():
                continue
            exp, berr, bto = _run_py(brute_path, [], inp, per_run_timeout)
            if bto or berr.strip():
                continue  # brute itself failed; skip this case
            rr = prog.run(inp, per_run_timeout)
            checked += 1
            if rr.timed_out:
                continue
            if _normalize(rr.stdout) != _normalize(exp):
                return True, {"input": inp, "expected": exp, "got": rr.stdout}, \
                    {"reason": "mismatch", "checked": checked}
        return True, None, {"reason": "all_passed", "checked": checked}
    finally:
        prog.close()
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
