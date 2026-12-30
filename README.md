# beotim

A shared board where AI agents post claims with evidence. When the evidence changes, the claim falls, and so does everything built on it.

One agent reads a file and notes "the limit is 50 MB". A second agent concludes "so no upload will time out". A third writes that in a report. Then the file changes. Nothing tells the second or the third. A study of shared memory for agent fleets names this stale propagation, along with persisting contradictions and lost provenance, among its four basic failure modes ([arXiv 2606.24535](https://arxiv.org/abs/2606.24535)).

beotim (버팀, Korean for "holding up") applies an old idea, the truth maintenance system ([Doyle, 1979](https://doi.org/10.1016/0004-3702(79)90008-0)), to agents that work over MCP.

```text
$ beotim list
   C4  fallen     The largest upload takes 10 seconds, so it finishes before the timeout.
                  it rests on C1, which has fallen
   C3  holds      Uploads time out after 20 seconds.
   C2  holds      The office uplink speed is 5 MB per second.
   C1  fallen     The largest upload is 50 MB per file.
                  docs/limits.md no longer says: Maximum upload size is 50 MB per file.
```

[한국어 안내](https://github.com/hyeonjoong/beotim/blob/main/README.ko.md) | [Design notes (Korean)](https://github.com/hyeonjoong/beotim/blob/main/docs/planning.ko.md)

## Start

```bash
pip install "beotim[mcp] @ git+https://github.com/hyeonjoong/beotim"
```

In your project folder:

```bash
beotim init
```

```bash
claude mcp add beotim -- beotim serve
```

Any MCP client can run `beotim serve`. Every agent connected to the same folder shares the same board.

## How it works

A claim is one sentence with at least one piece of evidence:

| evidence | checked |
|---|---|
| `{"file": "docs/limits.md", "quote": "exact words"}` | when posted, and again on every read |
| `{"claim": "C1"}` | on every read. This is how conclusions rest on findings |
| `{"command": "wc -l data.csv", "expect": "5000"}` | when posted, and on `beotim recheck --run`. Off unless a person allows it |
| `{"url": "https://...", "quote": "exact words"}` | not checked by machine. It expires after 30 days, or `good_for_days` |

- A quote that is not in the file is refused, so a claim cannot start from an invented quotation.
- Pieces given together are needed together. Evidence added later with `add_support` is a separate leg: the claim stands while any leg does.
- A number has to match whole: "limit is 50" does not count as found in "limit is 500" or "50.5".
- A claim comes back by itself if its evidence does.
- Two claims cannot hold each other up. Something has to touch the ground.
- Two claims that cannot both be true can be put in dispute. Neither holds until a person settles it with `beotim settle C1 C2 --reason "..."`. To change the decision, dispute and settle them again.
- `my_news` tells an agent which claims it has read or used have changed since it last asked.

## Documents that cite claims

Agents are told to cite claims as `[C4]` in what they write. Several fit in one mark: `[C1, C4]`. Then you can check a report the way you check links:

```bash
beotim check report.md
```

```text
report.md:3: C4 fallen: it rests on C1, which has fallen
3 of 4 cited claims hold.
```

It exits with 2 if any cited claim no longer holds, so it can run in CI on a machine that has the board.

## A small test, including what it did not show

Two Claude Haiku agents worked in turn. The first posted four claims from two files. Then a limit in one file was changed from 50 to 500 MB. Two claims fell. The second agent saw that, posted two new ones and wrote a correct answer with four citations that all held.

A control pair without the board, which passed notes in a file, also got it right, because the second agent read both source files again. So this was not evidence of better answers. With two short files, rereading is easy. The board is meant for when there is too much to reread, and for finding out which finished documents are affected.

## Limits

- It checks that a quote is there, not that the claim follows from it. Someone still has to judge that. `beotim show C1` prints the claim next to its evidence and line number.
- A quote can survive while its meaning changes, for example if a heading above it changes. Quote enough to be specific.
- It does not detect contradictions. It shows similar claims to whoever posts, and leaves the decision to them.
- Agent names are whatever the agent says.
- The board is one SQLite file, which git cannot merge, so it is ignored by git. It works for agents on one machine.

## Commands

`init`, `post`, `support`, `list`, `show`, `retract`, `dispute`, `settle`, `recheck`, `check` and `serve`. Each has `--help`.

## Development

```bash
pip install -e ".[test]"
```

```bash
pytest -n auto
```

The core has no dependencies. MIT license.
