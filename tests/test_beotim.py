import asyncio
import sys
import threading

import pytest

from beotim import Board, BoardError
from beotim.board import DISPUTED, FALLEN, HOLDS, RETRACTED
from beotim.cli import main

PY = f'"{sys.executable}"'
PORT = {"file": "app.toml", "quote": "port = 8080"}


@pytest.fixture
def b(tmp_path):
    (tmp_path / "app.toml").write_text("# server\nport  =  8080\nhost = 'db.internal'\n", encoding="utf-8")
    (tmp_path / "notes.md").write_text("The firewall opens\nport 8080 only.\n한국어 문장도 그대로 찾습니다.\n", encoding="utf-8")
    return Board(tmp_path, create=True, run=True)


def st(b, c):
    return b.statuses()[c][0]


def test_quote_must_be_real(b):
    assert b.post("The server listens on port 8080.", [PORT], "ann")["status"] == HOLDS
    for e, words in [({"file": "app.toml", "quote": "port = 9090"}, "does not say"), ({"file": "none.toml", "quote": "port = 8080"}, "does not exist"),
                     ({"file": "../secret.txt", "quote": "port = 8080"}, "cannot be read"), ({"file": "app.toml", "quote": "port"}, "at least 8"),
                     ({"quote": "x"}, "needs one of"), ({"file": "app.toml", "quote": "port = 8080", "why": 1}, "can have"), ({"claim": "C99"}, "no claim C99"), ("x", "object")]:
        with pytest.raises(BoardError, match=words):
            b.post("Something that is long enough.", [e], "ann")
    with pytest.raises(BoardError, match="at least one"):
        b.post("Something that is long enough.", [], "ann")
    assert len(b.search()) == 1


def test_quote_may_span_lines_and_shows_its_line(b):
    r = b.post("Only port 8080 is open in the firewall.", [{"file": "notes.md", "quote": "The firewall opens port 8080 only."}], "ann")
    assert r["supports"][0]["evidence"][0]["shows"].startswith("notes.md:1 says")
    r = b.post("한국어 인용도 확인할 수 있습니다.", [{"file": "notes.md", "quote": "한국어 문장도 그대로"}], "ann")
    assert "notes.md:3" in r["supports"][0]["evidence"][0]["shows"]


def test_falls_and_recovers_through_a_chain(b):
    b.post("The server listens on port 8080.", [PORT], "ann")
    b.post("The firewall lets clients reach the server.", [{"claim": "C1"}, {"file": "notes.md", "quote": "port 8080 only"}], "bob")
    b.post("Clients need no configuration change.", [{"claim": "c2"}], "cho")
    assert [st(b, i) for i in (1, 2, 3)] == [HOLDS] * 3
    f = b.root / "app.toml"
    old = f.read_text(encoding="utf-8")
    f.write_text(old.replace("8080", "9090"), encoding="utf-8")
    s = b.statuses()
    assert [s[i][0] for i in (1, 2, 3)] == [FALLEN] * 3
    assert "no longer says" in s[1][1] and "C1, which has fallen" in s[2][1] and "C2, which has fallen" in s[3][1]
    f.write_text(old, encoding="utf-8")
    assert [st(b, i) for i in (1, 2, 3)] == [HOLDS] * 3


def test_a_second_leg_keeps_it_standing(b):
    b.post("The server listens on port 8080.", [PORT], "ann")
    b.support("C1", [{"file": "notes.md", "quote": "port 8080 only"}], "bob")
    (b.root / "app.toml").unlink()
    assert st(b, 1) == HOLDS
    shown = b.show("C1")["supports"]
    assert "no longer exists" in shown[0]["evidence"][0]["broken"] and "broken" not in shown[1]["evidence"][0]


def test_claims_cannot_hold_each_other_up(b):
    b.post("The server listens on port 8080.", [PORT], "ann")
    b.post("Clients should connect to port 8080.", [{"claim": "C1"}], "ann")
    b.support("C1", [{"claim": "C2"}], "ann")
    (b.root / "app.toml").unlink()
    assert st(b, 1) == st(b, 2) == FALLEN
    with pytest.raises(BoardError, match="own evidence"):
        b.support("C1", [{"claim": "C1"}], "ann")


def test_retract(b):
    b.post("The server listens on port 8080.", [PORT], "ann")
    b.post("Clients should connect to port 8080.", [{"claim": "C1"}], "bob")
    with pytest.raises(BoardError, match="Only ann"):
        b.retract("C1", "I do not like it", "bob")
    b.retract("C1", "read the wrong file", "ann")
    s = b.statuses()
    assert s[1] == (RETRACTED, "read the wrong file") and "is retracted" in s[2][1]
    with pytest.raises(BoardError, match="was retracted"):
        b.support("C1", [PORT], "ann")


def test_dispute_and_settle(b):
    b.post("The server listens on port 8080.", [PORT], "ann")
    b.post("The server listens on a random port.", [{"file": "app.toml", "quote": "host = 'db.internal'"}], "bob")
    b.post("Clients should connect to port 8080.", [{"claim": "C1"}], "cho")
    b.dispute("C2", "C1", "one port or many", "bob")
    assert (st(b, 1), st(b, 2), st(b, 3)) == (DISPUTED, DISPUTED, FALLEN)
    with pytest.raises(BoardError, match="already in dispute"):
        b.dispute("C1", "C2", "again and again", "ann")
    with pytest.raises(BoardError, match="no open dispute"):
        b.settle("C1", "C3", "not a real dispute")
    b.settle("C1", "C2", "checked on the machine")
    assert (st(b, 1), st(b, 2), st(b, 3)) == (HOLDS, FALLEN, HOLDS)


def test_dispute_ends_when_one_side_retracts(b):
    b.post("The server listens on port 8080.", [PORT], "ann")
    b.post("The server listens on a random port.", [{"file": "app.toml", "quote": "host = 'db.internal'"}], "bob")
    b.dispute("C1", "C2", "one port or many", "ann")
    b.retract("C2", "I was wrong", "bob")
    assert st(b, 1) == HOLDS


def test_news_reaches_those_who_relied_on_it(b):
    b.post("The server listens on port 8080.", [PORT], "ann")
    b.post("Clients should connect to port 8080.", [{"claim": "C1"}], "bob")
    b.search("host name of the database", reader="dan")
    assert b.news("ann") == b.news("bob") == []
    (b.root / "app.toml").write_text("port = 1", encoding="utf-8")
    assert [(n["id"], n["now"]) for n in b.news("bob")] == [("C1", FALLEN), ("C2", FALLEN)]
    assert [n["id"] for n in b.news("ann")] == ["C1"]
    assert b.news("bob") == [] and b.news("dan") == []


def test_commands(b):
    n = f"{PY} -c \"print('rows', len(open('app.toml').readlines()))\""
    b.post("The config file has three lines.", [{"command": n, "expect": "rows 3"}], "ann")
    with pytest.raises(BoardError, match="prints: rows 3"):
        b.post("The config file has four lines.", [{"command": n, "expect": "rows 4"}], "ann")
    (b.root / "app.toml").write_text("x\n", encoding="utf-8")
    assert st(b, 1) == HOLDS  # commands are only run again when asked
    assert b.recheck() == 1
    assert st(b, 1) == FALLEN and "rows 1" in b.statuses()[1][1]
    shy = Board(b.root)
    with pytest.raises(BoardError, match="does not run commands"):
        shy.post("Something that is long enough.", [{"command": "echo hi", "expect": "hi"}], "ann")
    with pytest.raises(BoardError, match="Allow it"):
        shy.recheck()


def test_web_evidence_expires(b, monkeypatch):
    b.post("The standard asks for three repeats.", [{"url": "https://example.com/a", "quote": "three repeats are needed", "good_for_days": 1}], "ann")
    assert st(b, 1) == HOLDS
    import datetime

    import beotim.board as m

    class Later(datetime.date):
        @classmethod
        def today(cls):
            return cls(2999, 1, 1)

    monkeypatch.setattr(m, "date", Later)
    assert st(b, 1) == FALLEN


def test_similar_and_duplicate(b):
    b.post("The server listens on port 8080.", [PORT], "ann")
    r = b.post("The server listens on port 9090.", [{"file": "app.toml", "quote": "host = 'db.internal'"}], "bob")
    assert [s["id"] for s in r["similar"]] == ["C1"]
    with pytest.raises(BoardError, match="C1 already says this"):
        b.post("the server  listens on port 8080.", [PORT], "bob")


def test_documents(b, capsys):
    b.post("The server listens on port 8080.", [PORT], "ann")
    b.post("Clients should connect to port 8080.", [{"claim": "C1"}], "ann")
    d = b.root / "report.md"
    d.write_text("Port 8080 is used [C1].\nNo change needed [C1, C2]. See [C9] and [Chapter 1].\n", encoding="utf-8")
    assert [(c["line"], c["id"], c["status"]) for c in b.cited(d.read_text(encoding="utf-8"))] == [(1, "C1", HOLDS), (2, "C1", HOLDS), (2, "C2", HOLDS), (2, "C9", "unknown")]
    assert main(["--dir", str(b.root), "check", str(d)]) == 2
    assert "report.md:2: C9 unknown" in capsys.readouterr().out


def test_long_chain_is_fast(b):
    import time

    b.post("The server listens on port 8080.", [PORT], "ann")
    with b._db() as db:
        db.execute("begin")
        for i in range(2, 2001):
            db.execute("insert into claim(id, text, by, at) values (?, ?, 'x', 0)", (i, f"Step number {i} follows."))
            db.execute("insert into support(id, claim, by, at) values (?, ?, 'x', 0)", (i, i))
            db.execute("insert into item(support, kind, data) values (?, 'claim', ?)", (i, f'{{"claim": {i - 1}}}'))
        db.execute("commit")
    t = time.monotonic()
    assert st(b, 2000) == HOLDS
    (b.root / "app.toml").unlink()
    assert st(b, 2000) == FALLEN
    assert time.monotonic() - t < 5


def test_reverse_chain_is_not_quadratic_in_practice(b):
    """Supports added later can point to newer claims, the worst order for working out statuses."""
    with b._db() as db:
        db.execute("begin")
        for i in range(1, 501):
            db.execute("insert into claim(id, text, by, at) values (?, ?, 'x', 0)", (i, f"Step number {i} follows."))
            db.execute("insert into support(id, claim, by, at) values (?, ?, 'x', 0)", (i, i))
            data = f'{{"claim": {i + 1}}}' if i < 500 else '{"file": "app.toml", "quote": "port = 8080"}'
            db.execute("insert into item(support, kind, data) values (?, ?, ?)", (i, "claim" if i < 500 else "file", data))
        db.execute("commit")
    assert st(b, 1) == HOLDS


def test_many_writers(b):
    def go(i):
        for k in range(5):
            Board(b.root).post(f"Agent {i} found thing number {k}.", [PORT], f"a{i}")

    ts = [threading.Thread(target=go, args=(i,)) for i in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(b.search(limit=100)) == 30


def test_cli(b, capsys):
    D = ["--dir", str(b.root)]
    assert main([*D, "post", "The server listens on port 8080.", "--file", "app.toml", "port = 8080"]) == 0
    assert main([*D, "post", "Clients should connect to port 8080.", "--from", "C1", "--as", "ann"]) == 0
    assert main([*D, "support", "C1", "--command", f"{PY} -c \"print('port 8080')\"", "port 8080"]) == 0
    assert main([*D, "post", "The server has no fixed port.", "--url", "https://example.com", "no fixed port"]) == 0
    assert main([*D, "dispute", "C1", "C3", "--reason", "cannot both be true"]) == 0
    assert main([*D, "settle", "C1", "C3", "--reason", "looked at it"]) == 0
    for c in (["list"], ["list", "port"], ["show", "C1"], ["recheck", "--run"], ["init"], ["retract", "C2", "--reason", "not needed"]):
        assert main([*D, *c]) == 0
    assert main([*D, "recheck"]) == main([*D, "show", "C77"]) == main([*D, "show", "x"]) == 1
    assert "no claim C77" in capsys.readouterr().err


def test_no_board(tmp_path):
    assert not (tmp_path / ".beotim").exists()
    with pytest.raises(BoardError, match="beotim init"):
        Board(tmp_path)


def test_mcp(b):
    pytest.importorskip("mcp")
    from mcp import Client, StdioServerParameters

    async def go():
        async with Client(StdioServerParameters(command=sys.executable, args=["-m", "beotim", "--dir", str(b.root), "serve"])) as c:
            async def call(name, **a):
                return (await c.call_tool(name, a)).structured_content

            assert (await call("post_claim", claim="The server listens on port 8080.", evidence=[PORT], agent="ann"))["status"] == HOLDS
            assert "does not say" in (await call("post_claim", claim="The server listens on port 1.", evidence=[{"file": "app.toml", "quote": "port = 1111"}], agent="ann"))["refused"]
            assert "does not run" in (await call("post_claim", claim="Anything that is long enough", evidence=[{"command": "id", "expect": "uid"}], agent="ann"))["refused"]
            assert (await call("search_claims", query="which port", agent="bob"))["claims"][0]["id"] == "C1"
            (b.root / "app.toml").write_text("", encoding="utf-8")
            assert (await call("my_news", agent="bob"))["changed"][0]["now"] == FALLEN

    asyncio.run(go())


@pytest.mark.parametrize("text, quote, there", [
    ("the limit is 50 MB", "the limit is 50", True), ("the limit is 500 MB", "the limit is 50", False), ("the limit is 50MB", "the limit is 50", True),
    ("the limit is 50.", "the limit is 50", True), ("the limit is 50.5 MB", "the limit is 50", False), ("the limit is 50,000 MB", "the limit is 50", False),
    ("the limit is 500, then the limit is 50", "the limit is 50", True), ("15000 data.csv", "5000", False), ("5000 data.csv", "5000", True),
    ("1,500 rows", "500 rows", False), ("1.5 seconds", "5 seconds", False), ("ann,5000,12", "ann,5000", True), ("ann,5000,120", "ann,5000", True),
    ("7,ann,5000", "ann,5000", True), ("host:8080", "8080", True)])
def test_a_quote_does_not_match_part_of_a_longer_number(text, quote, there):
    from beotim.evidence import find

    assert (find(text, quote) >= 0) is there


def test_a_number_that_grows_a_digit_breaks_the_claim(b):
    f = b.root / "limits.md"
    f.write_text("The limit is 50\n", encoding="utf-8")
    b.post("Uploads are limited to fifty.", [{"file": "limits.md", "quote": "The limit is 50"}], "ann")
    f.write_text("The limit is 500\n", encoding="utf-8")
    assert b.statuses()[1] == (FALLEN, "limits.md no longer says: The limit is 50 (only as part of a longer number)")
    with pytest.raises(BoardError, match="prints: rows 15000"):
        b.post("The table has 5000 rows.", [{"command": f"{PY} -c \"print('rows', 15000)\"", "expect": "5000"}], "ann")


def test_a_person_can_change_their_mind_about_a_dispute(b):
    b.post("The server listens on port 8080.", [PORT], "ann")
    b.post("The server listens on a random port.", [{"file": "app.toml", "quote": "host = 'db.internal'"}], "bob")
    b.dispute("C1", "C2", "one port or many", "ann")
    b.settle("C1", "C2", "checked on the machine")
    b.dispute("C2", "C1", "looked at the wrong machine", "bob")
    assert (st(b, 1), st(b, 2)) == (DISPUTED, DISPUTED)
    b.settle("C2", "C1", "checked on the right machine")
    assert (st(b, 1), st(b, 2)) == (FALLEN, HOLDS)


def test_list_all_shows_more_than_a_hundred(b, capsys):
    with b._db() as db:
        db.executemany("insert into claim(id, text, by, at) values (?, 'Something or other.', 'x', 0)", [(i,) for i in range(1, 131)])
    assert main(["--dir", str(b.root), "list", "--all"]) == 0
    assert capsys.readouterr().out.count("Something or other.") == 130


def test_check_reads_semicolons_and_refuses_other_encodings(b, capsys):
    d = b.root / "report.md"
    d.write_text("Both [C8; C9].\n", encoding="utf-8")
    assert [c["id"] for c in b.cited(d.read_text(encoding="utf-8"))] == ["C8", "C9"]
    d.write_bytes("한국어 [C1]".encode("cp949"))
    assert main(["--dir", str(b.root), "check", str(d)]) == 1
    assert "not a UTF-8 text file" in capsys.readouterr().err


def test_reading_while_another_agent_posts(b, monkeypatch):
    """A claim that arrives between the two steps of a search must not break the search."""
    b.post("The server listens on port 8080.", [PORT], "ann")
    other, real, done = Board(b.root), Board.statuses, []

    def statuses(self):
        first = real(self)
        if self is b and not done:
            done.append(1)
            other.post("The database host is internal.", [{"file": "app.toml", "quote": "host = 'db.internal'"}], "bob")
        return first

    monkeypatch.setattr(Board, "statuses", statuses)
    assert [c["id"] for c in b.search()] == ["C1"]


def test_endless_output_is_stopped(b, monkeypatch):
    from beotim import evidence

    monkeypatch.setattr(evidence, "MAX_OUTPUT", 1_000_000)
    wrong = evidence.check_command(b.root, {"command": f"{PY} -c \"while True: print('x' * 1000)\"", "expect": "y"}, timeout=60)
    assert wrong == "the command printed more than 1 MB and was stopped"
