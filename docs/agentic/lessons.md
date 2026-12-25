# Lessons

Rules:
1. At the end of every workflow run the reviewer adds one or two dated lines here: what
   failed, why, and the rule that prevents it next time. Nothing to add if nothing failed.
2. Format: `YYYY-MM-DD | run id | what failed | why | rule`. One line each.
3. When a lesson repeats twice, promote the rule into the relevant verify-* rubric or
   CLAUDE.md, then delete the lines here and note the promotion in the commit message.
4. After any run that changed code, the main session runs `graphify update .` (no tokens).
5. Keep this file under 40 lines. Older single lessons that never repeated can be deleted
   after 60 days.

## Open lessons

2026-12-02 | setup | the reviewer hook let `ruff check --fix` through | a quoted bash heredoc turned `\b` in a Python regex into a 0x08 byte | edit Python with the Edit tool, not a heredoc; `grep -c $'\x08'` after any scripted edit
2026-12-02 | setup | pytest looked stalled, and the log size predicted 2-3 h for a 20 min run | stdout redirected to a file is block-buffered | judge progress with `py-spy dump --pid` or `pytest -q -p no:cacheprovider -o console_output_style=count`, not the log size
2026-12-02 | setup | baseline pytest ran with `ANTHROPIC_API_KEY` set in the shell | this PC exports it; live tests are double-gated so nothing was spent | strip model keys in the same Bash call as every check (verify-* skills say how)
