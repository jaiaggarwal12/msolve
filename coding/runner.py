"""
Safe-ish local execution of candidate solutions against sample test cases.

SECURITY: this runs model-generated code. It uses a separate subprocess with a
wall-clock timeout and no shell, and writes code to a temp dir. This is fine for
LOCAL use. Do NOT expose this on a public server without a real sandbox
(container, seccomp, nsjail, etc.).

Supported languages: "python", "cpp", "java".
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import shutil
from dataclasses import dataclass
from typing import Optional


@dataclass
class RunResult:
    stdout: str
    stderr: str
    exit_code: Optional[int]
    timed_out: bool


@dataclass
class CaseResult:
    index: int
    passed: bool
    expected: str
    got: str
    stderr: str
    timed_out: bool


def _normalize(s: str) -> str:
    """Compare outputs leniently: trim trailing spaces per line and trailing
    blank lines, normalize newlines. (Most judges do token/line comparison.)"""
    lines = s.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    lines = [ln.rstrip() for ln in lines]
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines)


def _run_process(cmd: list[str], stdin_data: str, timeout: float,
                 cwd: Optional[str] = None) -> RunResult:
    try:
        p = subprocess.run(
            cmd,
            input=stdin_data,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=cwd,
            shell=False,
        )
        return RunResult(p.stdout, p.stderr, p.returncode, False)
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = e.stderr.decode() if isinstance(e.stderr, bytes) else (e.stderr or "")
        return RunResult(out, err, None, True)
    except Exception as e:
        return RunResult("", f"runner error: {e}", -1, False)


def _which(name: str) -> Optional[str]:
    return shutil.which(name)


def available_languages() -> dict[str, bool]:
    return {
        "python": True,
        "cpp": _which("g++") is not None,
        "java": _which("javac") is not None and _which("java") is not None,
    }


def _prepare_and_command(workdir: str, language: str, code: str):
    """Write code to workdir, compile if needed, return (run_cmd, compile_error)."""
    if language == "python":
        path = os.path.join(workdir, "sol.py")
        with open(path, "w", encoding="utf-8") as f:
            f.write(code)
        return [sys.executable, path], None

    if language == "cpp":
        src = os.path.join(workdir, "sol.cpp")
        exe = os.path.join(workdir, "sol.exe" if os.name == "nt" else "sol.out")
        with open(src, "w", encoding="utf-8") as f:
            f.write(code)
        comp = _run_process(["g++", "-O2", "-std=c++17", src, "-o", exe], "", 30, workdir)
        if comp.exit_code not in (0, None) and not os.path.exists(exe):
            return None, comp.stderr or "compilation failed"
        return [exe], None

    if language == "java":
        src = os.path.join(workdir, "Main.java")
        with open(src, "w", encoding="utf-8") as f:
            f.write(code)
        comp = _run_process(["javac", src], "", 30, workdir)
        if comp.exit_code not in (0, None):
            return None, comp.stderr or "compilation failed"
        return ["java", "-cp", workdir, "Main"], None

    return None, f"unsupported language: {language}"


def run_samples(language: str, code: str, samples: list[dict],
                timeout: float = 5.0) -> tuple[list[CaseResult], Optional[str]]:
    """Run code against each sample {input, output}. Returns (results, compile_error)."""
    prog = Compiled(language, code)
    try:
        if prog.compile_error:
            return [], prog.compile_error
        results: list[CaseResult] = []
        for i, s in enumerate(samples):
            rr = prog.run(s.get("input", ""), timeout)
            expected = s.get("output", "")
            passed = (not rr.timed_out and _normalize(rr.stdout) == _normalize(expected))
            results.append(CaseResult(
                index=i, passed=passed, expected=expected,
                got=rr.stdout, stderr=rr.stderr, timed_out=rr.timed_out,
            ))
        return results, None
    finally:
        prog.close()


class Compiled:
    """Compile a program once, then run it many times (used for stress testing).
    Always call .close() when done."""

    def __init__(self, language: str, code: str):
        self.workdir = tempfile.mkdtemp(prefix="oa_run_")
        self.run_cmd = None
        self.compile_error = None
        try:
            self.run_cmd, self.compile_error = _prepare_and_command(self.workdir, language, code)
        except Exception as e:
            self.compile_error = str(e)

    def run(self, stdin_data: str, timeout: float) -> RunResult:
        if not self.run_cmd:
            return RunResult("", self.compile_error or "not compiled", -1, False)
        return _run_process(self.run_cmd, stdin_data, timeout, self.workdir)

    def close(self):
        shutil.rmtree(self.workdir, ignore_errors=True)
