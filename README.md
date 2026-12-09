# repo-scan

<p align="center"><img src="assets/example-card-laptop.png" alt="repo-scan card for the leaky-api test fixture" width="720"></p>

A free Claude Code skill. Type `/repo-scan` in a project and it reads the code and scores it out of 10:
auth and secrets, code structure, errors and logs, tests and CI, database and speed, plus separate
Security and Scalability scores, one overall score, and the top 5 fixes with file and line.

The card above is from `tests/fixtures/leaky-api`, a tiny API written badly on purpose.

## Honest notes first

- **It is a first check by reading the code.** Not a security audit, not a penetration test, not a
  guarantee. It will miss things and it can flag things that are fine. Every finding has a file and
  line so you can check it yourself.
- **Scalability is read, not measured.** It names bottlenecks (queries in loops, missing indexes, work
  done inside the request). It never says "handles N users".
- **The numbers come from a script, not from the model.** 50 fixed checks run as plain pattern
  matching; nine questions are answered by Claude with file:line evidence and can move a score by at
  most 3 points. On the same commit, the scan part gives the same result every time. Measured on one
  real repo: two independent full runs with the first rule set differed by 0.6 overall (up to 1.6 in
  one area, all from the judgment part); after tightening the judgment rules, two more independent runs
  gave identical scores in every area (spread 0.0). Two runs are a small sample: expect small
  differences on other repos. See `references/rubric.md`.
- **Read-only.** It never edits, installs, builds or runs anything in your project, never opens `.env`
  files, and never prints secret values (only the kind of secret and where it is).
- **You need Claude Code**, which is a paid product. The skill itself needs only Python 3 (standard
  library) and, for the gstack rules, gstack.

## Install

repo-scan is built on [gstack](https://github.com/garrytan/gstack) by Garry Tan. Install gstack first
(from its README; needs Git and Bun):

```bash
git clone --single-branch --depth 1 https://github.com/garrytan/gstack.git ~/.claude/skills/gstack && cd ~/.claude/skills/gstack && ./setup
```

Then install repo-scan:

```bash
git clone https://github.com/sannatkrdev-art/scan-your-repo.git ~/.claude/skills/repo-scan
```

Without gstack the skill still runs, with a visible "gstack not found: reduced scan" note: the scan
checks are the same, the judgment questions use a shorter rule set.

## Use

In Claude Code, inside your project, say one of these:

- `/repo-scan`
- "Scan my repo." / "Score my codebase." / "Is my code production ready?"

You get the score card in the chat, plus three files in `~/repo-scan-reports/<project>/<time>/`:
`report.md` (every check and finding), `scorecard.html` (the card, works offline, light and dark) and
`checks.json` (raw results). A run takes about a minute on a mid-size repo; the scanner itself takes
a few seconds.

## What each score means

| Score | What it looks at |
|---|---|
| Auth & secrets | Write routes behind auth, token expiry and verification, refresh, logout that really revokes, roles checked on the server, password hashing, no keys in code, `.env` kept out of git, login rate limits. JWT is fine; using it wrongly is not. |
| Code structure | Clear folders, config read in one place, env vars documented, no giant files, no copied duplicates, linter, type checking, a README that says how to run it. |
| Errors & logs | No empty catch blocks, a real logger, few print logs, error tracking (Sentry etc.), one central error handler, no stack traces sent to users. |
| Tests & CI | Tests exist, a test command, CI that runs the tests, auth tests, a lockfile. |
| Database & speed | No query inside a loop, indexes on looked-up columns, pagination, one connection pool, schema and migrations, parameterised SQL. "Not scored" if there is no database. |
| Security | All security-related checks above, plus CORS, security headers, eval/shell calls, debug mode, unescaped template output (XSS), CSRF on cookie sessions, open redirects, user-chosen outbound URLs (SSRF), nested-quantifier regexes (ReDoS), input validation. |
| Scalability | Database checks above, plus blocking calls in async code, in-memory state, timeouts on outbound calls, long work done inside requests. |
| Overall | The mean of the five areas. Areas with nothing to score are left out, not counted as zero. If Security is under 4, Overall is capped at 5.0. |

8-10 strong, 6-7.9 solid base, 4-5.9 needs work, under 4 critical gaps.

## How gstack is used

repo-scan does not run `/cso`, `/health` or `/review`. Their preambles ask questions, run update checks
and telemetry, write to `CLAUDE.md`, run your test suite and start sub-agents, and a scan has to stay
quiet and read-only. Instead `scripts/gstack_context.py` copies 15 named sections from **your installed
gstack** into the run folder: the OWASP checks (A01, A02, A03, A04, A07, A09), false-positive rules and
confidence calibration from `cso`, the SQL and data safety, race condition, async/sync and suppression
rules from `review/checklist.md`, and the scoring rules from `health` (its "skipped is not failed" rule is
how repo-scan treats n/a). Claude uses them as the rules for the judgment questions. Nothing from gstack is
copied into this repo. For a deeper pass afterwards, run `/cso` (security) or `/health` (runs your own
lint, type and test tools).

## Which stacks it reads well

- **Well covered:** Node/TypeScript (Express, Fastify, Nest, Next.js API routes; pg, Prisma, Mongoose,
  Sequelize, TypeORM) and Python (FastAPI, Flask, Django; SQLAlchemy, Django ORM, asyncpg, PyMongo).
- **Basic, by convention files and common patterns:** Go, Java/Kotlin (Spring), PHP (Laravel), Ruby (Rails).
  Expect more "n/a" and some misses there.
- **Not covered:** Rust, C#, mobile apps, infrastructure code. Frontend-only apps get only a few checks.

## Known limits

- Pattern matching cannot follow data across files. A role check in an unusual helper, or an index made
  outside the repo, can be missed; a database call inside a retry loop or in code nothing calls can be
  flagged.
- Index checks match column names, not tables.
- The judgment part can vary a little between runs (see above).
- Commented-out code is ignored, including `/* ... */` blocks. A fix that is commented out does not count.

## Tested on OWASP NodeGoat

NodeGoat is a deliberately vulnerable Node app from OWASP. We scanned it (read-only, never run) and
compared the result with the 19 weaknesses its own tutorial and source comments document. Counting
strictly (a low score alone does not count, only a finding that names the weakness):

- **Caught: 11.** Server-side JS injection via eval, NoSQL injection via `$where`, plain-text passwords,
  autoescape turned off (XSS), insecure direct object reference (judgment step), missing security
  headers, missing admin check on an admin page, no CSRF protection, open redirect, ReDoS regex, SSRF.
- **Caught partly: 3.** Session cookie flags (no timeout check), session fixation (the scan saw a
  regenerate call on signup and only gave partial; the judgment step caught the login case), the
  hard-coded cookie secret (judgment step only; the scan treats placeholder-looking strings as fine).
- **Missed: 5.** Log injection, weak password policy and username enumeration, output encoding in the
  wrong context, no HTTPS and unencrypted personal data at rest, and dependencies with known
  vulnerabilities.

Five checks were added after this test, each tried on the fixtures and on a real repo for false
positives. The misses are mostly things a code-reading scan should not claim to judge: known
vulnerable versions need an advisory database (use `npm audit`, `pip-audit` or gstack `/cso`), HTTPS and
encryption at rest depend on deployment, and output-encoding context needs a human or a browser test.
Scores: overall 5.0 (capped by Security 2.9), Auth 2.9, Structure 8.7, Errors 5.3, Tests 8.5,
Database 6.1, Scalability 7.5.

## Test it

```bash
python3 tests/run_tests.py
```

Scans both fixtures and checks that all 16 planted problems in `leaky-api` are found and fixed in
`tidy-api` (leaky 3.0, tidy 9.6), that the rubric doc matches the code, and that no secret value reaches
any output.

## Credit and licence

Built on gstack by Garry Tan, MIT: https://github.com/garrytan/gstack. repo-scan reads gstack's
files from your own install at run time and does not include them.

repo-scan is MIT, see [LICENSE](LICENSE).
