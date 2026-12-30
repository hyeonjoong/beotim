"""Claims, what they stand on, and what falls with them."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

from .evidence import EvidenceError, check_command, check_file, normalize, show, squeeze

FOLDER = ".beotim"
HOLDS, DISPUTED, FALLEN, RETRACTED = "holds", "disputed", "fallen", "retracted"
CITE = re.compile(r"\[(C\d{1,9}(?:\s*[,;]\s*C\d{1,9})*)\]")


class BoardError(RuntimeError):
    """The board refused. The message says why."""


def cid(x) -> int:
    m = re.fullmatch(r"[Cc]?(\d{1,9})", str(x).strip())
    if not m:
        raise BoardError(f"{x!r} is not a claim. Claims look like C12.")
    return int(m[1])


def _when(t: float) -> str:
    return datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds")


COMMON = frozenset(
    "a an and are as at be been but by can do does for from has have if in into is it its no not of on only or so than that the their then"
    " there these they this to was we were what when where which who will with you".split()
)


def _words(s: str) -> set[str]:
    s = s.lower()
    return ({w.strip(".") for w in re.findall(r"[a-z0-9_.]{2,}", s)} - COMMON - {""}) | {w[i : i + 2] for w in re.findall(r"[^\W\d_a-z]{2,}", s) for i in range(len(w) - 1)}


class Board:
    def __init__(self, start=".", create: bool = False, run: bool = False):
        """``run`` allows this process to execute commands given as evidence."""
        here = Path(start).resolve()
        root = next((p for p in (here, *here.parents) if (p / FOLDER / "board.db").is_file()), None)
        if root is None:
            if not create:
                raise BoardError("There is no board here. Make one with: beotim init")
            root = here
            (root / FOLDER).mkdir(exist_ok=True)
            (root / FOLDER / ".gitignore").write_text("*\n", encoding="utf-8")
        self.root, self.run = root, run
        self.file = root / FOLDER / "board.db"
        with self._db() as db:
            db.executescript(
                """create table if not exists claim(id integer primary key, text text, by text, at real, retracted text);
                   create table if not exists support(id integer primary key, claim integer, by text, at real);
                   create table if not exists item(id integer primary key, support integer, kind text, data text, broken text, checked real);
                   create table if not exists dispute(id integer primary key, a integer, b integer, by text, at real, reason text, winner integer, settled text);
                   create table if not exists known(claim integer primary key, status text);
                   create table if not exists event(id integer primary key, at real, claim integer, status text, why text);
                   create table if not exists reader(agent text, claim integer, primary key(agent, claim));
                   create table if not exists mark(agent text primary key, event integer);"""
            )

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.file, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def _write(self):
        with self._db() as db:
            db.execute("begin immediate")
            try:
                yield db
                self._refresh(db)
                db.execute("commit")
            except BaseException:
                if db.in_transaction:
                    db.execute("rollback")
                raise

    # Working out what still stands

    def _statuses(self, db) -> dict[int, tuple[str, str]]:
        """Status and reason for every claim, worked out from the evidence as it is now."""
        claims = {r["id"]: r for r in db.execute("select * from claim")}
        supports: dict[int, list[list[sqlite3.Row]]] = {c: [] for c in claims}
        by_support: dict[int, list[sqlite3.Row]] = {}
        for i in db.execute("select * from item order by id"):
            by_support.setdefault(i["support"], []).append(i)
        for s in db.execute("select * from support order by id"):
            supports[s["claim"]].append(by_support.get(s["id"], []))
        out: dict[int, tuple[str, str]] = {}
        for c, r in claims.items():
            if r["retracted"] is not None:
                out[c] = (RETRACTED, r["retracted"])
        # Two claims can be disputed again later. Only the latest round counts.
        latest = {frozenset((d["a"], d["b"])): d for d in db.execute("select * from dispute order by id")}
        for d in sorted(latest.values(), key=lambda d: d["id"]):
            a, b = d["a"], d["b"]
            if d["winner"] is not None:
                loser = b if d["winner"] == a else a
                out.setdefault(loser, (FALLEN, f"settled in favour of C{d['winner']}: {d['settled']}"))
            elif RETRACTED not in (out.get(a, ("",))[0], out.get(b, ("",))[0]):
                out.setdefault(a, (DISPUTED, f"C{b} says otherwise: {d['reason']}"))
                out.setdefault(b, (DISPUTED, f"C{a} says otherwise: {d['reason']}"))
        # Rounds instead of recursion, so long chains are fine. A claim may only hold on claims already known to hold,
        # which also means that two claims cannot hold each other up.
        files: dict = {}
        left = [c for c in claims if c not in out]
        moved = True
        while moved:
            moved, rest = False, []
            for c in left:
                if any(all(self._stands(i, out, files) is None for i in s) for s in supports[c]):
                    out[c] = (HOLDS, "")
                    moved = True
                else:
                    rest.append(c)
            left = rest
        for c in left:
            whys = [next(w for i in s if (w := self._stands(i, out, files))) for s in supports[c] if s]
            out[c] = (FALLEN, "; ".join(dict.fromkeys(whys)) or "it has no evidence")
        return out

    def _stands(self, i: sqlite3.Row, out: dict, files: dict) -> str | None:
        d = json.loads(i["data"])
        if i["kind"] == "claim":
            s = out.get(d["claim"])
            return None if s and s[0] == HOLDS else f"it rests on C{d['claim']}, which {'is ' + s[0] if s and s[0] != FALLEN else 'has fallen'}"
        if i["kind"] == "file":
            if i["data"] not in files:
                files[i["data"]] = check_file(self.root, d, files.setdefault("texts", {}))
            return files[i["data"]]
        if i["kind"] == "url":
            return None if date.today().isoformat() <= d["until"] else f"{d['url']} was only good until {d['until']}"
        return i["broken"]

    def _refresh(self, db) -> dict[int, tuple[str, str]]:
        """Work out statuses and write down every change since the last look."""
        now = self._statuses(db)
        known = {r["claim"]: r["status"] for r in db.execute("select * from known")}
        for c in sorted(now):
            status, why = now[c]
            if known.get(c) != status:
                if c in known:
                    db.execute("insert into event(at, claim, status, why) values (?,?,?,?)", (time.time(), c, status, why))
                db.execute("insert or replace into known values (?,?)", (c, status))
        return now

    def statuses(self) -> dict[int, tuple[str, str]]:
        with self._db() as db:
            db.execute("begin immediate")
            now = self._refresh(db)
            db.execute("commit")
        return now

    # Writing

    def _claim(self, db, c) -> sqlite3.Row:
        r = db.execute("select * from claim where id = ?", (cid(c),)).fetchone()
        if r is None:
            raise BoardError(f"There is no claim C{cid(c)}.")
        return r

    @staticmethod
    def _name(by: str) -> str:
        by = squeeze(by or "")
        if not 1 <= len(by) <= 80:
            raise BoardError("Give your name, 1 to 80 characters. Use the same name every time.")
        return by

    def _check_new(self, evidence) -> list[tuple[str, dict]]:
        """Evidence must be true at the moment it is given."""
        if not isinstance(evidence, list) or not evidence:
            raise BoardError("A claim needs at least one piece of evidence.")
        if len(evidence) > 20:
            raise BoardError("At most 20 pieces of evidence at a time.")
        items = []
        try:
            for e in evidence:
                kind, d = normalize(e)
                if kind == "command" and not self.run:
                    raise BoardError("This board does not run commands. A person can allow it by starting it with --run. Quote a file instead.")
                wrong = check_file(self.root, d) if kind == "file" else check_command(self.root, d) if kind == "command" else None
                if wrong:
                    raise BoardError("The evidence does not say that. " + wrong.replace("no longer says", "does not say").replace("no longer exists", "does not exist").replace("now prints", "prints") + ".")
                items.append((kind, d))
        except EvidenceError as e:
            raise BoardError(str(e)) from e
        return items

    def _add_support(self, db, claim: int, by: str, items: list[tuple[str, dict]]) -> None:
        for kind, d in items:
            if kind == "claim":
                self._claim(db, d["claim"])
                if d["claim"] == claim:
                    raise BoardError("A claim cannot be its own evidence.")
        s = db.execute("insert into support(claim, by, at) values (?,?,?)", (claim, by, time.time())).lastrowid
        for kind, d in items:
            db.execute("insert into item(support, kind, data, broken, checked) values (?,?,?,null,?)", (s, kind, json.dumps(d, ensure_ascii=False, sort_keys=True), time.time()))

    def post(self, text: str, evidence: list[dict], by: str) -> dict:
        """Put a claim on the board. Similar claims are returned too, so disagreement comes out early."""
        by, text = self._name(by), squeeze(text or "")
        if not 10 <= len(text) <= 500:
            raise BoardError("Write one claim in one sentence, 10 to 500 characters.")
        items = self._check_new(evidence)
        similar = self.search(text, limit=3, least=0.45)
        with self._write() as db:
            same = next((r["id"] for r in db.execute("select * from claim where retracted is null") if r["text"].lower() == text.lower()), None)
            if same:
                raise BoardError(f"C{same} already says this. Use add_support to back it up with your evidence.")
            c = db.execute("insert into claim(text, by, at) values (?,?,?)", (text, by, time.time())).lastrowid
            self._add_support(db, c, by, items)
            self._read(db, by, [c, *(d["claim"] for k, d in items if k == "claim")])
        return self.show(c) | {"similar": similar}

    def support(self, claim, evidence: list[dict], by: str) -> dict:
        """Give a claim another, independent leg to stand on."""
        by, items = self._name(by), self._check_new(evidence)
        with self._write() as db:
            r = self._claim(db, claim)
            if r["retracted"] is not None:
                raise BoardError(f"C{r['id']} was retracted.")
            self._add_support(db, r["id"], by, items)
            self._read(db, by, [r["id"]])
        return self.show(claim)

    def retract(self, claim, reason: str, by: str, person: bool = False) -> dict:
        reason = self._reason(reason)
        with self._write() as db:
            r = self._claim(db, claim)
            if not person and r["by"] != self._name(by):
                raise BoardError(f"Only {r['by']} or a person can retract C{r['id']}. If you disagree, post your own claim and dispute this one.")
            db.execute("update claim set retracted = ? where id = ? and retracted is null", (reason, r["id"]))
        return self.show(claim)

    @staticmethod
    def _reason(s: str) -> str:
        if len(squeeze(s or "")) < 5:
            raise BoardError("Give a reason. Others will read it.")
        return squeeze(s)[:500]

    def dispute(self, claim, other, reason: str, by: str) -> dict:
        """Two claims that cannot both be true. Neither holds until a person settles it or one is retracted."""
        by, reason = self._name(by), self._reason(reason)
        with self._write() as db:
            a, b = self._claim(db, claim)["id"], self._claim(db, other)["id"]
            if a == b:
                raise BoardError("A dispute needs two different claims.")
            if db.execute("select 1 from dispute where winner is null and ((a=? and b=?) or (a=? and b=?))", (a, b, b, a)).fetchone():
                raise BoardError(f"C{a} and C{b} are already in dispute.")
            db.execute("insert into dispute(a, b, by, at, reason) values (?,?,?,?,?)", (a, b, by, time.time(), reason))
        return self.show(claim)

    def settle(self, winner, loser, reason: str) -> None:
        with self._write() as db:
            w, x = cid(winner), cid(loser)
            n = db.execute("update dispute set winner = ?, settled = ? where winner is null and ((a=? and b=?) or (a=? and b=?))", (w, self._reason(reason), w, x, x, w)).rowcount
            if not n:
                raise BoardError(f"There is no open dispute between C{w} and C{x}.")

    def recheck(self) -> int:
        """Run every command again. Files are looked at on every read and need no recheck."""
        if not self.run:
            raise BoardError("Rechecking runs commands. Allow it with --run.")
        with self._db() as db:
            rows = db.execute("select distinct data from item where kind = 'command'").fetchall()
        results = [(check_command(self.root, json.loads(r["data"])), r["data"]) for r in rows]
        with self._write() as db:
            for broken, data in results:
                db.execute("update item set broken = ?, checked = ? where kind = 'command' and data = ?", (broken, time.time(), data))
        return len(results)

    # Reading

    def _read(self, db, agent: str, claims) -> None:
        db.executemany("insert or ignore into reader values (?,?)", [(agent, c) for c in claims])
        db.execute("insert or ignore into mark values (?, (select coalesce(max(id), 0) from event))", (agent,))

    def show(self, claim, reader: str | None = None) -> dict:
        with self._db() as db:
            r = self._claim(db, claim)
            now = self.statuses()  # after the claim was found, so that it is in there
            c = r["id"]
            legs = []
            for s in db.execute("select * from support where claim = ? order by id", (c,)).fetchall():
                items = db.execute("select * from item where support = ? order by id", (s["id"],)).fetchall()
                files: dict = {}
                legs.append({"by": s["by"], "evidence": [
                    {"shows": show(i["kind"], json.loads(i["data"]), self.root)} | ({"broken": w} if (w := self._stands(i, now, files)) else {}) for i in items]})
            rests = db.execute(
                "select distinct s.claim from item i join support s on s.id = i.support where i.kind = 'claim' and json_extract(i.data, '$.claim') = ? order by 1", (c,)).fetchall()
            if reader:
                self._read(db, self._name(reader), [c])
        status, why = now[c]
        d = {"id": f"C{c}", "claim": r["text"], "status": status, "by": r["by"], "at": _when(r["at"]), "supports": legs, "rests_on_this": [f"C{x[0]}" for x in rests]}
        return d | ({"why": why} if why else {})

    def search(self, query: str = "", limit: int = 10, least: float = 0.0, reader: str | None = None, only_holding: bool = False) -> list[dict]:
        """Claims that share words with the query, best first. An empty query lists the newest."""
        want = _words(query)
        with self._db() as db:
            scored = []
            rows = db.execute("select * from claim order by id desc").fetchall()
            now = self.statuses()  # after reading the rows: another agent may post in between
            for r in rows:
                have = _words(r["text"])
                score = len(want & have) / len(want) if want else 1.0
                if (score > 0 and score >= least) and not (only_holding and now[r["id"]][0] != HOLDS):
                    scored.append((score, r))
            scored.sort(key=lambda x: -x[0])
            hits = [r for _, r in scored[: max(1, limit)]]
            if reader:
                self._read(db, self._name(reader), [r["id"] for r in hits])
        return [{"id": f"C{r['id']}", "claim": r["text"], "status": now[r["id"]][0], "by": r["by"]} | ({"why": now[r["id"]][1]} if now[r["id"]][1] else {}) for r in hits]

    def news(self, agent: str) -> list[dict]:
        """Changes, since the last call, to claims this agent has read or used."""
        agent = self._name(agent)
        self.statuses()
        with self._write() as db:
            m = db.execute("select event from mark where agent = ?", (agent,)).fetchone()
            rows = db.execute(
                "select e.*, c.text from event e join claim c on c.id = e.claim join reader r on r.claim = e.claim and r.agent = ? where e.id > ? order by e.id", (agent, m["event"] if m else 0)).fetchall()
            db.execute("insert or replace into mark values (?, (select coalesce(max(id), 0) from event))", (agent,))
        return [{"id": f"C{r['claim']}", "claim": r["text"], "now": r["status"], "why": r["why"], "at": _when(r["at"])} for r in rows]

    def cited(self, text: str) -> list[dict]:
        """Every [C12] mark in a document, with the line and what became of the claim."""
        now, out = self.statuses(), []
        with self._db() as db:
            names = {r["id"]: r["text"] for r in db.execute("select id, text from claim")}
        for n, line in enumerate(text.split("\n"), 1):
            for m in CITE.finditer(line):
                for x in re.findall(r"\d+", m[1]):
                    c = int(x)
                    status, why = now.get(c, ("unknown", "there is no such claim"))
                    out.append({"line": n, "id": f"C{c}", "status": status, "why": why, "claim": names.get(c, "")})
        return out
