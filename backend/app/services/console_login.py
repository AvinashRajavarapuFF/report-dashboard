"""'Sign in with Claude Console' from the Settings page.

Runs `ant auth login --no-browser` on the server machine. ant prints a platform.claude.com
authorize URL and waits for the browser to come back to a localhost callback (no code to paste).
The app hands that URL to the user's browser; after approval ant writes its credentials to
its own store (%APPDATA%\\Anthropic or ~/.config/anthropic), which the zero-arg SDK client reads.
The app never sees or stores the token.

Because the callback is on the server's localhost, this works only when the browser runs on the
same machine as the backend; the router enforces that.

Uses subprocess.Popen + a reader thread (not asyncio subprocesses), so it works on any event loop,
including the selector loop uvicorn may use on Windows. Call start()/cancel() from a threadpool.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

from app.services import claude

ROOT = Path(__file__).resolve().parents[3]          # report-dashboard/
URL_RE = re.compile(r"https://\S+/oauth/authorize\?\S+")
LOGIN_TIMEOUT = "5m"
URL_WAIT_S = 20.0

_lock = threading.Lock()
_state: dict[str, Any] = {"state": "idle", "url": None, "error": None}
_proc: subprocess.Popen | None = None
_ant_cache: dict[str, str | None] = {}


# ---------------------------------------------------------------- locating ant

def _is_anthropic_ant(path: str) -> bool:
    """Apache Ant is also called `ant`; Anthropic's prints 'ant version X'."""
    try:
        out = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=10,
                             stdin=subprocess.DEVNULL)
        return out.stdout.strip().startswith("ant version")
    except (OSError, subprocess.SubprocessError):
        return False


def find_ant() -> str | None:
    """ANT_PATH, then a portable copy in report-dashboard/.tools/ant-*/, then PATH."""
    candidates: list[str] = []
    if os.environ.get("ANT_PATH"):
        candidates.append(os.environ["ANT_PATH"])
    exe = "ant.exe" if os.name == "nt" else "ant"
    candidates += [str(p) for p in sorted((ROOT / ".tools").glob(f"ant-*/{exe}"), reverse=True)]
    if found := shutil.which("ant"):
        candidates.append(found)
    for c in candidates:
        if Path(c).is_file() and _is_anthropic_ant(c):
            return c
    return None


def ant_path() -> str | None:
    if "path" not in _ant_cache:
        _ant_cache["path"] = find_ant()
    return _ant_cache["path"]


# ---------------------------------------------------------------- state

def snapshot() -> dict[str, Any]:
    with _lock:
        return {**_state, "available": ant_path() is not None}


def _last_message(lines: list[str]) -> str | None:
    """Last meaningful line, never a URL (it carries the PKCE state)."""
    for line in reversed(lines):
        if line and "http" not in line:
            return line[:300]
    return None


def _reader(proc: subprocess.Popen, url_ready: threading.Event) -> None:
    lines: list[str] = []
    assert proc.stdout is not None
    for raw in proc.stdout:
        line = raw.strip()
        lines.append(line)
        if not url_ready.is_set() and (m := URL_RE.search(line)):
            with _lock:
                if proc is _proc:
                    _state.update(state="waiting", url=m.group(0), error=None)
            url_ready.set()
    code = proc.wait()
    url_ready.set()
    with _lock:
        if proc is not _proc or _state["state"] == "cancelled":
            return
        if code == 0:
            _state.update(state="done", url=None, error=None)
        else:
            _state.update(state="failed", url=None,
                          error=_last_message(lines) or f"ant exited with code {code}.")
    if code == 0:
        claude.evict_clients()   # next status check builds a client with the new credentials


# ---------------------------------------------------------------- actions (blocking: run in a threadpool)

def login_command(ant: str) -> list[str]:
    """Tests replace this with a fake ant."""
    return [ant, "auth", "login", "--no-browser", "--callback-port", "0", "--timeout", LOGIN_TIMEOUT]


def start() -> dict[str, Any]:
    """Start a login, or return the one already waiting. The snapshot carries the authorize URL."""
    global _proc
    with _lock:
        if _state["state"] in ("starting", "waiting") and _proc and _proc.poll() is None:
            return {**_state, "available": True}
    ant = ant_path()
    if not ant:
        with _lock:
            _state.update(state="failed", url=None, error="The ant CLI is not installed on the server machine.")
        return snapshot()
    # A stored or exported key would not be touched by the login; keep it out of ant's environment.
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.Popen(
        login_command(ant),
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", env=env, creationflags=flags,
    )
    url_ready = threading.Event()
    with _lock:
        _cancel_locked()
        _proc = proc
        _state.update(state="starting", url=None, error=None)
    threading.Thread(target=_reader, args=(proc, url_ready), daemon=True, name="ant-login").start()
    if not url_ready.wait(URL_WAIT_S):
        with _lock:
            if proc is _proc:
                _state.update(state="failed", error="ant did not print a sign-in URL in time.")
                _kill(proc)
    return snapshot()


def _kill(proc: subprocess.Popen | None) -> None:
    if proc and proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass


def _cancel_locked() -> None:
    if _proc and _proc.poll() is None:
        _state.update(state="cancelled", url=None, error=None)
        _kill(_proc)


def cancel() -> dict[str, Any]:
    with _lock:
        if _state["state"] in ("starting", "waiting"):
            _cancel_locked()
    return snapshot()
