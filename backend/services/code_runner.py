"""
COGNIQ - Multi-language Code Execution Service

Supports Python, JavaScript (Node), C, C++ and Java, each compiled/interpreted
with its real toolchain, run against hidden test cases with stdin piped in and
stdout compared to expected output.

Languages are DETECTED AT RUNTIME (`available_languages()`) rather than
hardcoded, so the exam UI only offers students a language the host machine can
actually run. This avoids the worst possible failure mode - a student selecting
a language mid-exam and discovering it doesn't execute.

SECURITY - READ THIS BEFORE YOUR VIVA:
    Each submission runs as a subprocess with a wall-clock timeout, a memory
    cap, and an output cap. That is enough to stop the common accidents
    (infinite loops, runaway allocation, print-in-a-loop) but it is NOT a
    secure sandbox: a determined student could still read the filesystem or
    open a network socket. Do not expose this to the internet as-is.

    The production path, which this module is structured to slot into, is to
    replace `_execute()` with a call to Judge0 or a per-submission Docker
    container with `--network=none`, a read-only root filesystem, a non-root
    user, and cgroup CPU/memory limits. Everything above `_execute()` -
    the language registry, test-case loop, and result shape - stays identical.
    Being able to say precisely this is worth more marks than pretending the
    subprocess approach is secure.
"""
import threading
import subprocess
import tempfile
import os
import shutil
from typing import List, Dict, Optional

# `resource` is POSIX-only (Linux/Mac). On Windows it doesn't exist, so we
# degrade gracefully: memory/CPU/process-count caps are skipped there and the
# wall-clock subprocess timeout in _execute() becomes the only backstop. This
# is materially weaker sandboxing on Windows - worth a one-line mention in
# your report if you demo on Windows rather than Linux/Mac.
try:
    import resource
    HAS_RESOURCE = True
except ImportError:
    HAS_RESOURCE = False

import config

# ---------------------------------------------------------------------------
# Windows-aware tool resolution
# ---------------------------------------------------------------------------
# On Windows, winget installs to known fixed paths that may not be on PATH
# in the current process yet (requires a new shell / login). We probe the
# common install locations so the server works immediately after installation
# without requiring a reboot.

def _resolve_tool(probe_name: str, windows_candidates: List[str] = None) -> str:
    """
    Returns the path to `probe_name` if it is on PATH, otherwise checks a list
    of Windows-specific candidate paths.  Returns the probe_name unchanged if
    nothing is found (so shutil.which() will return None and the language is
    marked unavailable).
    """
    if shutil.which(probe_name):
        return probe_name
    if os.name == "nt" and windows_candidates:
        for candidate in windows_candidates:
            expanded = os.path.expandvars(candidate)
            if os.path.isfile(expanded):
                return expanded
    return probe_name

# Java — Microsoft OpenJDK installs here by default
_JAVA_BIN  = _resolve_tool("java",  [
    r"C:\Program Files\Microsoft\jdk-21.0.13.102-hotspot\bin\java.exe",
    r"C:\Program Files\Microsoft\jdk-17*\bin\java.exe",
    r"C:\Program Files\Java\jdk-21\bin\java.exe",
    r"C:\Program Files\Eclipse Adoptium\jdk-21*\bin\java.exe",
])
_JAVAC_BIN = _resolve_tool("javac", [
    r"C:\Program Files\Microsoft\jdk-21.0.13.102-hotspot\bin\javac.exe",
    r"C:\Program Files\Microsoft\jdk-17*\bin\javac.exe",
    r"C:\Program Files\Java\jdk-21\bin\javac.exe",
    r"C:\Program Files\Eclipse Adoptium\jdk-21*\bin\javac.exe",
])

# GCC / G++ — MSYS2 installs MinGW-w64 here by default
_GCC_BIN   = _resolve_tool("gcc",   [
    r"C:\msys64\mingw64\bin\gcc.exe",
    r"C:\msys64\ucrt64\bin\gcc.exe",
    r"C:\msys2\mingw64\bin\gcc.exe",
    r"C:\ProgramData\mingw64\mingw64\bin\gcc.exe",
])
_GPP_BIN   = _resolve_tool("g++",   [
    r"C:\msys64\mingw64\bin\g++.exe",
    r"C:\msys64\ucrt64\bin\g++.exe",
    r"C:\msys2\mingw64\bin\g++.exe",
    r"C:\ProgramData\mingw64\mingw64\bin\g++.exe",
])

TIMEOUT_SECONDS = 6
COMPILE_TIMEOUT_SECONDS = 15
MEMORY_LIMIT_MB = 256
MAX_OUTPUT_CHARS = 10000


# ---------------------------------------------------------------------------
# Language registry
# ---------------------------------------------------------------------------
# Each entry describes how to turn source text into something runnable.
#   ext          : source file extension
#   probe        : executable whose presence means this language is usable
#   compile      : (optional) argv template to compile; {src} and {out} substituted
#   run          : argv template to run; {src}, {out}, {dir} substituted
#   main_name    : (optional) required source filename stem, e.g. Java's public class
#   rlimit_as    : whether RLIMIT_AS (virtual address space) may be applied.
#                  MUST be False for VM-backed runtimes: V8 and the JVM reserve
#                  a large virtual address range at startup and abort outright
#                  if RLIMIT_AS is capped, even when real usage is tiny. Those
#                  languages are capped with their own heap flags instead.
LANGUAGES = {
    "python": {
        "label": "Python 3",
        "ext": ".py",
        "probe": "python" if os.name == "nt" else "python3",
        "compile": None,
        "run": ["python" if os.name == "nt" else "python3", "{src}"],
        "rlimit_as": True,
    },
    "javascript": {
        "label": "JavaScript (Node)",
        "ext": ".js",
        "probe": "node",
        "compile": None,
        "run": ["node", f"--max-old-space-size={MEMORY_LIMIT_MB}", "{src}"],
        "rlimit_as": False,
    },
    "c": {
        "label": "C (gcc)",
        "ext": ".c",
        "probe": _GCC_BIN,
        "compile": [_GCC_BIN, "{src}", "-o", "{out}", "-O2", "-lm", "-static"],
        "run": ["{out}"],
        "rlimit_as": True,
    },
    "cpp": {
        "label": "C++ (g++)",
        "ext": ".cpp",
        "probe": _GPP_BIN,
        "compile": [_GPP_BIN, "{src}", "-o", "{out}", "-O2", "-std=c++17", "-static"],
        "run": ["{out}"],
        "rlimit_as": True,
    },
    "java": {
        "label": "Java",
        "ext": ".java",
        "probe": _JAVAC_BIN,
        "compile": [_JAVAC_BIN, "{src}", "-d", "{dir}"],
        "run": [_JAVA_BIN, f"-Xmx{MEMORY_LIMIT_MB}m", "-cp", "{dir}", "Main"],
        "rlimit_as": False,
        "main_name": "Main",
    },
}


def available_languages() -> List[Dict[str, str]]:
    """Languages whose toolchain is actually present on this machine."""
    out = []
    for key, spec in LANGUAGES.items():
        probe = spec["probe"]
        # shutil.which works for both names and full paths
        if shutil.which(probe) or (os.path.isfile(probe) if os.sep in probe else False):
            out.append({"key": key, "label": spec["label"]})
    return out


def all_languages_with_status() -> List[Dict]:
    """
    Every language this server KNOWS how to run, each marked available or not.
    """
    out = []
    for key, spec in LANGUAGES.items():
        probe = spec["probe"]
        present = bool(shutil.which(probe)) or (os.path.isfile(probe) if os.sep in probe else False)
        out.append({
            "key": key,
            "label": spec["label"],
            "available": present,
            "probe": probe,
        })
    return out


def is_available(language: str) -> bool:
    spec = LANGUAGES.get(language)
    if not spec:
        return False
    probe = spec["probe"]
    return bool(shutil.which(probe)) or (os.path.isfile(probe) if os.sep in probe else False)


def starter_template(language: str) -> str:
    """Boilerplate shown to the student so they aren't starting from a blank box."""
    return {
        "python": "# Read input with input(), print your answer\n",
        "javascript": (
            "const lines = require('fs').readFileSync(0, 'utf8').split('\\n');\n"
            "// lines[0] is the first input line\n"
        ),
        "c": "#include <stdio.h>\n\nint main(void) {\n    \n    return 0;\n}\n",
        "cpp": "#include <bits/stdc++.h>\nusing namespace std;\n\nint main() {\n    \n    return 0;\n}\n",
        "java": (
            "import java.util.*;\n\n"
            "public class Main {\n"
            "    public static void main(String[] args) {\n"
            "        Scanner sc = new Scanner(System.in);\n"
            "        \n"
            "    }\n"
            "}\n"
        ),
    }.get(language, "")


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------
def _make_limiter(apply_address_space: bool):
    """
    Builds the preexec_fn applied in the child just before exec.

    CPU time and process count are always capped. The address-space cap is
    conditional because VM-backed runtimes (Node, JVM) reserve far more
    virtual memory than they use and abort at startup if it is limited -
    those are capped with their own heap flags in the language registry.
    """
    def _limit():
        if not HAS_RESOURCE:
            return
        try:
            resource.setrlimit(resource.RLIMIT_CPU, (TIMEOUT_SECONDS, TIMEOUT_SECONDS))
            resource.setrlimit(resource.RLIMIT_NPROC, (256, 256))
            resource.setrlimit(resource.RLIMIT_FSIZE, (16 * 1024 * 1024, 16 * 1024 * 1024))
            if apply_address_space:
                mem = MEMORY_LIMIT_MB * 1024 * 1024
                resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
        except Exception:
            # Not fatal - the wall-clock timeout in _execute is the real backstop.
            pass
    return _limit


def _clip(text: str) -> str:
    if text and len(text) > MAX_OUTPUT_CHARS:
        return text[:MAX_OUTPUT_CHARS] + "\n...[output truncated]"
    return text or ""


def _execute(argv: List[str], stdin_data: str, cwd: str, apply_address_space: bool = True) -> Dict:
    try:
        # Use MSYS2 env so compiled executables find their runtime DLLs
        env = _get_msys2_env()

        proc = subprocess.run(
            argv,
            input=stdin_data,
            capture_output=True,
            text=True,
            timeout=TIMEOUT_SECONDS,
            cwd=cwd,
            env=env,
            preexec_fn=_make_limiter(apply_address_space) if HAS_RESOURCE else None,
        )
        return {
            "stdout": _clip(proc.stdout),
            "stderr": _clip(proc.stderr),
            "timed_out": False,
            "exit_code": proc.returncode,
        }
    except subprocess.TimeoutExpired:
        return {
            "stdout": "",
            "stderr": f"Execution exceeded the {TIMEOUT_SECONDS}s time limit "
                      f"(check for an infinite loop).",
            "timed_out": True,
            "exit_code": -1,
        }
    except MemoryError:
        return {"stdout": "", "stderr": "Memory limit exceeded.", "timed_out": False, "exit_code": -1}
    except Exception as e:
        return {"stdout": "", "stderr": f"Runner error: {e}", "timed_out": False, "exit_code": -1}


def _get_msys2_env():
    """Return an env dict with MSYS2 mingw64/bin prepended to PATH, or None."""
    if os.name != "nt":
        return None
    msys2_bin = r"C:\msys64\mingw64\bin"
    if not os.path.isdir(msys2_bin):
        return None
    env = os.environ.copy()
    if msys2_bin not in env.get("PATH", ""):
        env["PATH"] = msys2_bin + os.pathsep + env.get("PATH", "")
    return env


def _prepare(code: str, language: str, workdir: str) -> Dict:
    """Writes source to disk and compiles if needed. Returns run argv or a compile error."""
    spec = LANGUAGES[language]
    stem = spec.get("main_name", "solution")
    src = os.path.join(workdir, stem + spec["ext"])
    out = os.path.join(workdir, "program")

    with open(src, "w") as f:
        f.write(code)

    if spec["compile"]:
        compile_argv = [a.format(src=src, out=out, dir=workdir) for a in spec["compile"]]
        try:
            # Pass MSYS2 env so gcc/g++ can find ld, as, crtbegin.o etc.
            env = _get_msys2_env()
            proc = subprocess.run(
                compile_argv, capture_output=True, text=True,
                timeout=COMPILE_TIMEOUT_SECONDS, cwd=workdir,
                env=env,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "compile_error": "Compilation timed out."}
        if proc.returncode != 0:
            return {"ok": False, "compile_error": _clip(proc.stderr or proc.stdout)}

    run_argv = [a.format(src=src, out=out, dir=workdir) for a in spec["run"]]
    return {"ok": True, "run_argv": run_argv}


def _run_against_tests_unlocked(code: str, language: str, test_cases: List[Dict[str, str]]) -> Dict:
    """
    Compiles once, then runs the program against every test case.

    Returns:
      {
        "passed": int, "total": int,
        "results": [{input, expected, actual, stderr, passed}],
        "compile_error": str | None,
        "error": str | None,
      }
    """
    total = len(test_cases)

    if language not in LANGUAGES:
        return {"passed": 0, "total": total, "results": [], "compile_error": None,
                "error": f"Unknown language '{language}'."}

    if not is_available(language):
        return {"passed": 0, "total": total, "results": [], "compile_error": None,
                "error": f"{LANGUAGES[language]['label']} is not installed on this server. "
                         f"Available: {', '.join(l['label'] for l in available_languages())}."}

    if not (code or "").strip():
        return {"passed": 0, "total": total, "results": [], "compile_error": None,
                "error": "No code submitted."}

    workdir = tempfile.mkdtemp(prefix="cogniq_")
    try:
        prep = _prepare(code, language, workdir)
        if not prep["ok"]:
            # A compile error fails every test case, but we report it once and
            # clearly rather than repeating it per-case.
            return {"passed": 0, "total": total, "results": [],
                    "compile_error": prep["compile_error"], "error": None}

        results = []
        passed = 0
        for tc in test_cases:
            run = _execute(prep["run_argv"], tc.get("input", ""), workdir,
                           apply_address_space=LANGUAGES[language].get("rlimit_as", True))
            actual = (run["stdout"] or "").strip()
            expected = (tc.get("expected_output", "") or "").strip()
            # Normalise trailing whitespace per line so a stray space doesn't
            # fail an otherwise-correct answer.
            ok = ([l.rstrip() for l in actual.splitlines()]
                  == [l.rstrip() for l in expected.splitlines()]) and not run["timed_out"]
            if ok:
                passed += 1
            results.append({
                "input": tc.get("input", ""),
                "expected": expected,
                "actual": actual,
                "stderr": run["stderr"],
                "passed": ok,
            })

        return {"passed": passed, "total": total, "results": results,
                "compile_error": None, "error": None}
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Bounded concurrency
# ---------------------------------------------------------------------------
# Compiling and running student code is the heaviest thing this server does.
# Without a cap, 100 students pressing Run in the same minute would spawn 100
# compilers at once and starve everything else (including the live monitor).
# This semaphore makes excess requests queue instead.
_exec_slots = threading.BoundedSemaphore(config.CODE_EXEC_MAX_CONCURRENCY)


def run_against_tests(code: str, language: str, test_cases: List[Dict[str, str]],
                      wait_seconds: Optional[float] = None) -> Dict:
    """
    Queue-aware wrapper around the real runner.

    wait_seconds - how long to wait for a free slot. Interactive "Run" clicks
    pass a short value so the student gets a quick 'busy, retry' instead of a
    hung request. Grading passes None (the generous configured default),
    because silently scoring a correct answer as zero just because the runner
    was busy would be a correctness bug, not a performance trade-off.
    """
    wait = config.CODE_EXEC_QUEUE_WAIT_SECONDS if wait_seconds is None else wait_seconds
    if not _exec_slots.acquire(timeout=wait):
        return {"passed": 0, "total": len(test_cases), "results": [], "compile_error": None,
                "error": "The code runner is busy right now. Please try again in a few seconds."}
    try:
        return _run_against_tests_unlocked(code, language, test_cases)
    finally:
        _exec_slots.release()
