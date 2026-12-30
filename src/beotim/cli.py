from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .board import FOLDER, HOLDS, Board, BoardError


def _evidence(a) -> list[dict]:
    out = []
    for f, q in a.file or []:
        out.append({"file": f, "quote": q})
    for u, q in a.url or []:
        out.append({"url": u, "quote": q})
    for c, x in a.command or []:
        out.append({"command": c, "expect": x})
    return out + [{"claim": c} for c in a.claim_id or []]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="beotim", description="Shared claims for AI agents that fall when their evidence does.")
    ap.add_argument("--version", action="version", version=__version__)
    ap.add_argument("--dir", default=".", help="the project folder (default: here)")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    def cmd(name, text, claim=False):
        p = sub.add_parser(name, help=text, description=text)
        if claim:
            p.add_argument("claim", help="such as C12")
        return p

    def evidence(p):
        p.add_argument("--file", nargs=2, action="append", metavar=("PATH", "QUOTE"))
        p.add_argument("--url", nargs=2, action="append", metavar=("URL", "QUOTE"))
        p.add_argument("--command", nargs=2, action="append", metavar=("CMD", "EXPECT"), help="run a command now and look for this text in what it prints")
        p.add_argument("--from", dest="claim_id", action="append", metavar="CLAIM", help="another claim this follows from")
        p.add_argument("--as", dest="by", default="person", metavar="NAME")

    cmd("init", "make a board in this project")
    p = cmd("post", "post a claim")
    p.add_argument("text")
    evidence(p)
    evidence(cmd("support", "add independent evidence to a claim", True))
    p = cmd("list", "list claims, newest first")
    p.add_argument("query", nargs="?", default="")
    p.add_argument("--all", action="store_true", help="show all, not only the newest 30")
    cmd("show", "show one claim with its evidence", True)
    cmd("retract", "take a claim back", True).add_argument("--reason", required=True)
    p = cmd("dispute", "mark two claims that cannot both be true", True)
    p.add_argument("other")
    p.add_argument("--reason", required=True)
    p = cmd("settle", "decide a dispute")
    p.add_argument("winner")
    p.add_argument("loser")
    p.add_argument("--reason", required=True)
    cmd("recheck", "run all commands given as evidence again").add_argument("--run", action="store_true", help="yes, run them")
    cmd("check", "check the [C12] marks in documents").add_argument("files", nargs="+", type=Path)
    p = cmd("serve", "offer the board to agents over MCP")
    p.add_argument("--run", action="store_true", help="let agents give shell commands as evidence, which this process will run")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    try:
        return go(a)
    except (BoardError, OSError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def _line(c: dict) -> str:
    return f"{c['id']:>5}  {c['status']:<9}  {c['claim']}" + (f"\n{'':18}{c['why']}" if c.get("why") else "")


def go(a) -> int:
    if a.cmd == "init":
        b = Board(a.dir, create=True)
        print(f"The board is in {b.root / FOLDER}. Every agent working in this folder shares it. Git ignores it.")
        return 0
    if a.cmd == "serve":
        from .mcp_server import build

        build(a.dir, a.run).run()
        return 0
    b = Board(a.dir, run=a.cmd in ("post", "support") or getattr(a, "run", False))
    if a.cmd == "post":
        r = b.post(a.text, _evidence(a), a.by)
        print(_line(r))
        for s in r["similar"]:
            print(f"similar: {s['id']} ({s['status']}) {s['claim']}")
    elif a.cmd == "support":
        print(_line(b.support(a.claim, _evidence(a), a.by)))
    elif a.cmd == "list":
        for c in b.search(a.query, limit=sys.maxsize if a.all else 30):
            print(_line(c))
    elif a.cmd == "show":
        print(json.dumps(b.show(a.claim), indent=2, ensure_ascii=False))
    elif a.cmd == "retract":
        print(_line(b.retract(a.claim, a.reason, "person", person=True)))
    elif a.cmd == "dispute":
        print(_line(b.dispute(a.claim, a.other, a.reason, "person")))
    elif a.cmd == "settle":
        b.settle(a.winner, a.loser, a.reason)
        print(_line(b.show(a.winner)))
        print(_line(b.show(a.loser)))
    elif a.cmd == "recheck":
        print(f"Ran {b.recheck()} commands.")
        for c in b.search(limit=sys.maxsize):
            if c["status"] != HOLDS:
                print(_line(c))
    elif a.cmd == "check":
        bad = n = 0
        for f in a.files:
            try:
                text = f.read_text(encoding="utf-8")
            except UnicodeDecodeError as e:
                raise BoardError(f"{f} is not a UTF-8 text file.") from e
            for c in b.cited(text):
                n += 1
                if c["status"] != HOLDS:
                    bad += 1
                    print(f"{f}:{c['line']}: {c['id']} {c['status']}: {c['why']}")
        print(f"{n - bad} of {n} cited claims hold.")
        return 2 if bad else 0
    return 0
