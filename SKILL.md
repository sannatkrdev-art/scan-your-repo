---
name: repo-scan
description: Scan a code repository and score it out of 10 on auth and secrets, code structure, errors and logs, tests and CI, and database and speed, plus separate Security and Scalability scores and one overall score, each with file:line findings, why it matters and the fix, and a top 5 fixes list. Saves a markdown report and an HTML score card. Read-only; built on gstack (cso, review checklist, health). Use when the user says "scan my repo", "score my codebase", "rate this project", "is my code production ready", "audit my code quality", "how good is this codebase", or types /repo-scan.
---

# repo-scan

You score a repository with a fixed rubric. Scripts do the counting and the maths; you do a short,
bounded judgment pass. The numbers always come from `scripts/score.py`, never from you.

## Ground rules (do not break these)

- **Read-only.** Never modify, commit, install, build or run anything in the scanned repo. Do not run its
  tests, linters or dev server. Output goes outside the repo.
- **Never open `.env` files** or print env values. The scanner only notes that they exist and whether git
  ignores them.
- **No source lines and no secret values** in anything you print or save: file paths, line numbers and
  your own short descriptions only. Secrets are shown as kind + "value masked".
- **Do not invoke /cso, /health or /review.** Their preambles ask questions, run telemetry and update
  checks, write to CLAUDE.md, run the project's tests and start sub-agents. Step 2 reads only the parts
  of gstack this scan needs.
- **Honest wording.** The score is a first check by reading code, not a security audit and not a
  guarantee. Never say "100% accurate" or "production ready guaranteed". Scalability: never invent
  user or traffic numbers; name bottlenecks only. JWT is not bad; misusing it is.

## Step 1: Set up

```bash
SKILL=~/.claude/skills/repo-scan
REPO="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
OUT="${OUT:-$HOME/repo-scan-reports/$(basename "$REPO")/$(date +%Y%m%d-%H%M%S)}"
mkdir -p "$OUT" && date +%s > "$OUT/.start"
echo "REPO=$REPO"; echo "OUT=$OUT"
```

If the user named another folder or an output folder, use those. Check `python3 --version` (3.8+).
Keep `$SKILL`, `$REPO` and `$OUT` for every later step (shell state may not persist: re-set them).

## Step 2: Load the gstack rules

```bash
python3 "$SKILL/scripts/gstack_context.py" --out "$OUT" --repo "$REPO"
```

- If it prints `gstack ... found`, read `$OUT/gstack-guide.md` once. It holds excerpts from the user's
  installed gstack (cso OWASP A01/A02/A03/A04/A07/A09, cso false-positive rules and confidence
  calibration, review checklist SQL & data safety, race conditions, async/sync mixing, completeness and
  suppressions, health's scoring rules). Use them as rules for Step 4 only. Do not run their bash blocks
  or follow their interactive steps.
- If it prints `gstack not found: reduced scan`, tell the user in one line, point to the install steps in
  README.md, and continue with the fallback in `references/rubric.md`. Add `"reduced": true` to
  judgment.json.

## Step 3: Run the scanner

```bash
python3 "$SKILL/scripts/scan.py" "$REPO" --out "$OUT"
```

This writes `$OUT/checks.json`: every scan check as pass / partial / fail / n/a / unknown with file:line
evidence, plus `facts` (languages, frameworks, database, auth style, route files, biggest files).
It takes seconds. Do not edit checks.json.

## Step 4: Judgment pass (bounded)

Read the judgment table in `references/rubric.md` ("Judgment checks"). There are nine questions:
AJ1, AJ2, SJ1, EJ1, TJ1, DJ1, DJ2, XJ1, YJ1. Together they can move an area by at most 3 points.

1. Open `$OUT/checks.json` and read `facts` and the failing checks.
2. Read code with the Read and Grep tools, at most about 25 files: `facts.route_files` first, then the
   files named in failing checks, the models, config and entry point. Skip lockfiles and vendored code.
3. For each question pick `pass`, `partial`, `fail` or `n/a` using the table's exact rules. Apply the
   gstack false-positive rules and confidence calibration: fail only on what you can point to at 8/10
   confidence; when unsure, partial. Every partial or fail needs 1-3 `file:line` evidence items.
4. Do not re-judge scan checks. If you believe a scan check is a false positive, say so in the chat
   summary under "Possible false positives"; do not change its result.
5. Write `$OUT/judgment.json` in the format shown in `references/rubric.md`: short notes in your own
   words, one-sentence `why` and `fix`, no source lines, no secret values.

Do not ask the user questions during the scan. If something is unclear, choose partial and move on.

## Step 5: Score and render

```bash
START=$(cat "$OUT/.start"); NOW=$(date +%s)
python3 "$SKILL/scripts/score.py" --out "$OUT" --seconds $((NOW-START))
python3 "$SKILL/scripts/render_card.py" --out "$OUT"
```

`score.py` prints the terminal score card and writes `scores.json` and `report.md`.
`render_card.py` writes `scorecard.html` (no network, works offline, light and dark).

## Step 6: Report in chat

Reply with, in this order:

1. The terminal score card exactly as `score.py` printed it, in a code block.
2. One line: "Full report: `$OUT/report.md`. Score card: `$OUT/scorecard.html`." (real paths).
3. "Possible false positives" (only if you saw any): check id, file:line, one sentence.
4. Any areas not scored and why (e.g. "Database & speed: not scored, no database found").
5. One closing line: "This is a first check by reading the code, not a security audit or a
   guarantee. For a deeper pass, run /cso (security) or /health (runs your own lint, type and test
   tools) from gstack."

Keep it short. Do not restate every finding; they are in the report.

## Options the user may ask for

- **"Quick scan" / "no judgment"**: skip Step 4. The card says "scan checks only".
- **Another folder**: set `REPO` to it. **Output folder**: set `OUT`.
- **Card shows the wrong project name** (e.g. a folder called `src`): add `--name <project>` to the scan.py call.
- **Open the card**: `open "$OUT/scorecard.html"` (macOS) or `xdg-open` (Linux).
- **Screenshot the card**: with Chrome, `--headless --screenshot=card.png --window-size=1440,900`
  (laptop) or `--window-size=1080,1920` (phone); add `#dark` or `#light` to the file URL to force a theme.

## Files

- `scripts/scan.py`: the scanner (Python 3 standard library only).
- `scripts/score.py`: merges scan + judgment, computes every score, writes report.md and scores.json.
- `scripts/render_card.py` + `assets/scorecard.html`: the HTML score card.
- `scripts/gstack_context.py`: copies the needed gstack sections into the run folder.
- `scripts/rubric.py` and `references/rubric.md`: the rubric (code and prose, kept in sync by tests).
- `tests/`: fixture repos (`leaky-api`, `tidy-api`) and `run_tests.py`.

Built on gstack by Garry Tan (MIT): https://github.com/garrytan/gstack
