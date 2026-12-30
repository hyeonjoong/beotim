"""Evidence a program can check again later."""

from __future__ import annotations

import os
import re
import signal
import subprocess
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path

MAX_FILE = 20_000_000
MIN_QUOTE = 8
KINDS = {"file": {"file", "quote"}, "command": {"command", "expect"}, "url": {"url", "quote", "good_for_days"}, "claim": {"claim"}}


class EvidenceError(ValueError):
    """This evidence cannot be used. The message says why."""


def squeeze(s: str) -> str:
    return " ".join(s.split())


def _text(d: dict, key: str, least: int = 1) -> str:
    v = d.get(key)
    if not isinstance(v, str) or len(squeeze(v)) < least:
        raise EvidenceError(f"{key} must be text of at least {least} characters.")
    return v.strip()


def normalize(d) -> tuple[str, dict]:
    """Return the kind and a clean copy."""
    if not isinstance(d, dict):
        raise EvidenceError("Each piece of evidence is an object.")
    kind = next((k for k in KINDS if k in d), None)
    if kind is None:
        raise EvidenceError("Evidence needs one of: file and quote, command and expect, url and quote, or claim.")
    if set(d) - KINDS[kind]:
        raise EvidenceError(f"{kind} evidence can have: {', '.join(sorted(KINDS[kind]))}.")
    if kind == "claim":
        m = re.fullmatch(r"[Cc]?(\d{1,9})", str(d["claim"]).strip())
        if not m:
            raise EvidenceError(f"{d['claim']!r} is not a claim. Claims look like C12.")
        return kind, {"claim": int(m[1])}
    if kind == "file":
        return kind, {"file": _text(d, "file").replace("\\", "/"), "quote": _text(d, "quote", MIN_QUOTE)}
    if kind == "command":
        return kind, {"command": _text(d, "command"), "expect": _text(d, "expect")}
    days = d.get("good_for_days", 30)
    if type(days) is not int or not 1 <= days <= 3650:
        raise EvidenceError("good_for_days must be a whole number from 1 to 3650.")
    url = _text(d, "url")
    if not re.match(r"https?://\S+$", url):
        raise EvidenceError("url must start with http:// or https://.")
    return kind, {"url": url, "quote": _text(d, "quote", MIN_QUOTE), "until": (date.today() + timedelta(days=days)).isoformat()}


def inside(root: Path, name: str) -> Path:
    p = (root / name).resolve()
    if not p.is_relative_to(root.resolve()):
        raise EvidenceError(f"{name} is outside this project.")
    return p


def check_file(root: Path, d: dict) -> str | None:
    """None when the quote is still in the file, otherwise what is wrong."""
    try:
        p = inside(root, d["file"])
        if p.stat().st_size > MAX_FILE:
            return f"{d['file']} is too large to read"
        text = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return f"{d['file']} no longer exists"
    except (OSError, EvidenceError):
        return f"{d['file']} cannot be read"
    except UnicodeDecodeError:
        return f"{d['file']} is not a UTF-8 text file"
    if squeeze(d["quote"]) not in squeeze(text):
        return f"{d['file']} no longer says: {squeeze(d['quote'])[:120]}"
    return None


def line_of(root: Path, d: dict) -> int | None:
    """The line where a quote starts, for people who want to look."""
    try:
        lines = inside(root, d["file"]).read_text(encoding="utf-8").split("\n")
    except (OSError, UnicodeDecodeError, EvidenceError):
        return None
    want = squeeze(d["quote"])
    span = d["quote"].count("\n") + 1
    for i in range(len(lines)):
        if squeeze(lines[i]) and want in squeeze("\n".join(lines[i : i + span])):
            return i + 1
    for i in range(len(lines)):
        if squeeze(lines[i]) and squeeze("\n".join(lines[i : i + 40])).find(want) in range(len(squeeze(lines[i]))):
            return i + 1
    return None


def check_command(root: Path, d: dict, timeout: int = 120) -> str | None:
    """Run the command and look for the expected text."""
    start = time.monotonic()
    group = {} if os.name == "nt" else {"start_new_session": True}
    with tempfile.TemporaryFile() as out:
        p = subprocess.Popen(d["command"], shell=True, cwd=root, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, **group)
        try:
            code = p.wait(timeout)
        except subprocess.TimeoutExpired:
            code = None
        finally:
            if os.name == "nt":
                if p.poll() is None:
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
            else:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            p.wait()
        out.seek(0)
        text = out.read(MAX_FILE).decode("utf-8", "replace")
    if code is None:
        return f"the command did not finish in {timeout} s"
    if squeeze(d["expect"]) not in squeeze(text):
        return f"the command now prints: {squeeze(text)[-160:] or 'nothing'} (exit {code}, {time.monotonic() - start:.1f} s)"
    return None


def show(kind: str, d: dict, root: Path | None = None) -> str:
    if kind == "claim":
        return f"C{d['claim']}"
    if kind == "command":
        return f"`{d['command']}` prints {squeeze(d['expect'])!r}"
    if kind == "url":
        return f"{d['url']} says {squeeze(d['quote'])!r}, not checked by machine, good until {d['until']}"
    n = line_of(root, d) if root else None
    return f"{d['file']}{f':{n}' if n else ''} says {squeeze(d['quote'])!r}"
