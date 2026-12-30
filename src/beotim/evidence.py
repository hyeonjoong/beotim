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
MAX_OUTPUT = 100_000_000
MIN_QUOTE = 8
KINDS = {"file": {"file", "quote"}, "command": {"command", "expect"}, "url": {"url", "quote", "good_for_days"}, "claim": {"claim"}}


class EvidenceError(ValueError):
    """This evidence cannot be used. The message says why."""


def squeeze(s: str) -> str:
    return " ".join(s.split())


def find(text: str, quote: str) -> int:
    """Where the quote is, or -1. Both must be squeezed. "limit is 50" is not found in "limit is 500", "50.5" or "50,000"."""
    i = text.find(quote)
    while i >= 0 and _cuts_a_number(text, quote, i):
        i = text.find(quote, i + 1)
    return i


def _cuts_a_number(text: str, quote: str, i: int) -> bool:
    before, after = text[max(0, i - 2) : i], text[i + len(quote) : i + len(quote) + 5]
    if quote[-1].isdigit() and (re.match(r"\.?\d", after) or re.match(r",\d{3}(?!\d)", after) and re.search(r"(?<!\d)\d{1,3}$", quote)):
        return True
    return quote[0].isdigit() and bool(re.search(r"\d\.?$", before) or re.search(r"\d,$", before) and re.match(r"\d{3}(?!\d)", quote))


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


def check_file(root: Path, d: dict, texts: dict[str, str] | None = None) -> str | None:
    """None when the quote is still in the file, otherwise what is wrong. ``texts`` keeps files that were already read."""
    texts = {} if texts is None else texts
    try:
        if d["file"] not in texts:
            p = inside(root, d["file"])
            if p.stat().st_size > MAX_FILE:
                return f"{d['file']} is too large to read"
            texts[d["file"]] = squeeze(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return f"{d['file']} no longer exists"
    except (OSError, EvidenceError):
        return f"{d['file']} cannot be read"
    except UnicodeDecodeError:
        return f"{d['file']} is not a UTF-8 text file"
    quote, text = squeeze(d["quote"]), texts[d["file"]]
    if find(text, quote) < 0:
        return f"{d['file']} no longer says: {quote[:120]}" + (" (only as part of a longer number)" if quote in text else "")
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
        if squeeze(lines[i]) and find(squeeze("\n".join(lines[i : i + span])), want) >= 0:
            return i + 1
    for i in range(len(lines)):
        if squeeze(lines[i]) and find(squeeze("\n".join(lines[i : i + 40])), want) in range(len(squeeze(lines[i]))):
            return i + 1
    return None


def check_command(root: Path, d: dict, timeout: int = 120) -> str | None:
    """Run the command and look for the expected text."""
    start = time.monotonic()
    group = {} if os.name == "nt" else {"start_new_session": True}
    with tempfile.TemporaryFile() as out:
        p = subprocess.Popen(d["command"], shell=True, cwd=root, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, **group)
        code = wrong = None
        try:
            while code is None and wrong is None:
                left = start + timeout - time.monotonic()
                try:
                    code = p.wait(max(0.0, min(0.2, left)))
                except subprocess.TimeoutExpired:
                    if os.fstat(out.fileno()).st_size > MAX_OUTPUT:
                        wrong = f"the command printed more than {MAX_OUTPUT // 1_000_000} MB and was stopped"
                    elif left <= 0.2:
                        wrong = f"the command did not finish in {timeout} s"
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
    if wrong:
        return wrong
    if find(squeeze(text), squeeze(d["expect"])) < 0:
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
