"""The board as MCP tools."""

from __future__ import annotations

from typing import Any

from . import __version__
from .board import Board, BoardError

GUIDE = """This board holds what the agents on this project have found out, with the evidence for each claim.
- Before you work something out, search_claims. If a claim holds, use it and cite it as [C12] in what you write.
- When you find something others will need, post_claim: one sentence, with evidence. Evidence is one or more of
  {"file": "path/in/project", "quote": "exact words from the file"}, {"claim": "C3"} if it follows from another claim,
  {"url": "https://...", "quote": "exact words"}, or {"command": "...", "expect": "text it prints"} if commands are allowed.
  All pieces in one list are needed together. The quote is checked. Copy it, do not retype it from memory.
- If you have separate proof for an existing claim, add_support. If two claims cannot both be true, dispute_claim.
- Never rely on a claim that is disputed, fallen or retracted.
- Call my_news now and then, and before you finish. It tells you which claims you used have changed."""


def build(start=".", run: bool = False):
    try:
        from mcp.server import MCPServer
    except ImportError as e:
        raise BoardError('MCP support is not installed. Run: pip install "beotim[mcp]"') from e
    board = Board(start, create=True, run=run)
    app = MCPServer("beotim", instructions=GUIDE, version=__version__, log_level="WARNING")

    def safe(f, *a, **k) -> dict[str, Any]:
        try:
            r = f(*a, **k)
            return r if isinstance(r, dict) else {"claims": r}
        except BoardError as e:
            return {"refused": str(e)}

    @app.tool()
    def search_claims(query: str, agent: str, only_holding: bool = False) -> dict[str, Any]:
        """Find claims by words. An empty query lists the newest. agent is your own name."""
        return safe(board.search, query, reader=agent, only_holding=only_holding)

    @app.tool()
    def read_claim(claim: str, agent: str) -> dict[str, Any]:
        """One claim with its evidence, what is broken about it, and what rests on it."""
        return safe(board.show, claim, reader=agent)

    @app.tool()
    def post_claim(claim: str, evidence: list[dict[str, Any]], agent: str) -> dict[str, Any]:
        """Post one sentence with evidence. Refused if a quoted file does not contain the quote.
        Look at "similar" in the answer: if one of them contradicts yours, call dispute_claim."""
        return safe(board.post, claim, evidence, agent)

    @app.tool()
    def add_support(claim: str, evidence: list[dict[str, Any]], agent: str) -> dict[str, Any]:
        """Add independent evidence. The claim then still stands if its other evidence breaks."""
        return safe(board.support, claim, evidence, agent)

    @app.tool()
    def dispute_claim(claim: str, other_claim: str, reason: str, agent: str) -> dict[str, Any]:
        """Mark two claims that cannot both be true. A person settles it."""
        return safe(board.dispute, claim, other_claim, reason, agent)

    @app.tool()
    def retract_claim(claim: str, reason: str, agent: str) -> dict[str, Any]:
        """Take back a claim you posted. Everything that rests only on it falls too."""
        return safe(board.retract, claim, reason, agent)

    @app.tool()
    def my_news(agent: str) -> dict[str, Any]:
        """Claims you read or used that changed since you last asked."""
        return safe(lambda: {"changed": board.news(agent)})

    return app
