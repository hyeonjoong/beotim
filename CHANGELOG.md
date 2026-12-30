# Changelog

## 0.1.1 (2026-12-30)

- Wrong status: a quote or an expected output that ends or starts with a number was found inside a longer number. "The limit is 50" still held after the file changed to 500, and `expect: "5000"` accepted 15000. Numbers now have to match whole. Quotes from files are judged anew on the next read. For commands, run `beotim recheck --run`.
- Settling a dispute a second time the other way left both claims fallen. The latest decision now counts.
- `beotim check` skipped `[C1; C2]` without a word. It now reads both.
- `beotim list --all` and `beotim recheck` showed at most 100 claims.
- A search could fail while another agent was posting.
- A file quoted by many claims is read once per look, not once per claim.
- A command that prints without end is stopped after 100 MB. A document that is not UTF-8 gives a clear message.

## 0.1.0 (2026-12-30)

First release: claims with checked evidence, falling and recovery through chains, disputes, news for agents that relied on a claim, a citation check for documents, an MCP server and a command line.
