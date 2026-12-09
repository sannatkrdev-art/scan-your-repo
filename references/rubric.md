# repo-scan rubric

This is the fixed rubric. `scripts/rubric.py` holds the same table in code and
`tests/run_tests.py` checks that the ids, weights and kinds here match it.

## How a score is computed

1. Every check ends as **pass** (1.0), **partial** (0.5), **fail** (0.0), **unknown** (0.5, neutral)
   or **n/a** (left out).
2. An area score is `10 x (0.7 x D + 0.3 x J)`, where D is the weighted mean of its scan checks and J the
   weighted mean of its judgment checks. So **judgment can move an area by at most 3.0 points**. If the
   judgment pass was not run, the area is `10 x D` and the card says "scan checks only".
3. **N/A re-weights, it never punishes or inflates.** A check that does not apply is removed from both the
   top and the bottom of the mean (the same rule gstack /health uses: "skipped is not failed"). If every
   check in an area is n/a, the area is not scored and the card says why, e.g. "not scored: no database
   found". The overall score is then the mean of the areas that were scored.
4. **SECURITY** uses every check tagged `sec` (from all areas plus the security-only checks) with the same
   70/30 formula. **SCALABILITY** uses every check tagged `scale` plus the scalability-only checks.
5. **OVERALL** is the plain mean of the five area scores. SECURITY and SCALABILITY are shown next to it,
   not mixed into it (they reuse the same checks).
6. **Caps**, applied after the mean:
   - a high-confidence secret in code (known key format or private key): Security at most 4.0, Auth at most 5.0;
   - roles not checked on the server (A9 fail): Security at most 5.0;
   - SQL or $where built from strings (D6 fail): Security at most 5.0;
   - Security under 4.0: Overall at most 5.0, so a codebase cannot look healthy while security fails.
7. Titles: a passing check shows its positive name ("Tokens expire"); a failing or partial one shows
   a problem title with the count from its evidence ("3 tokens never expire"). Both are fixed in
   `scripts/rubric.py` (`PROBLEM`).
8. Labels: 8-10 strong, 6-7.9 solid base, 4-5.9 needs work, under 4 critical gaps.
9. Top 5 fixes: each failing or partial check gets `impact = weight x (1 - value)`, times 1.5 for `sec`
   checks (times 2 more for a high-confidence secret). The best finding of each area is taken first, then
   the list is filled by impact. Only findings with a file:line make the list.

Scalability is read from code. repo-scan never estimates users or requests per second; it names bottlenecks.

## Checks

All scan checks ignore comment lines and `/* ... */` blocks, so a fix that is commented out does not count.

### Auth & secrets

| id | check | kind | weight | tags | how it is detected and scored |
|---|---|---|---|---|---|
| A1 | Write routes sit behind auth | scan | 3 | sec | If POST/PUT/PATCH/DELETE routes exist: pass if any inbound auth check exists (auth dependency, guard, middleware, API-key or signature check on incoming headers); fail if none at all. Which routes are covered is judged in AJ1. N/A without write routes. |
| A11 | Session cookies are safe | scan | 2 | sec | With express-session or cookie-session: pass if the session is regenerated at login and the cookie sets `secure` (httpOnly not switched off); partial if one is missing; fail if both. N/A without cookie sessions. |
| A2 | Tokens expire | scan | 3 | sec | Each JWT sign/encode call (jsonwebtoken, jose, PyJWT, python-jose, golang-jwt, jjwt, php-jwt, ruby-jwt) must have expiresIn / exp / ExpiresAt within the call or the 12 lines before it. Fail if any lacks one. N/A if the repo signs no tokens. |
| A3 | Tokens are verified, not just decoded | scan | 3 | sec | Fail on jwt.decode used as verification in Node, verify_signature False, alg none, ignoreExpiration true, verify_exp False. PyJWT decode with algorithms= counts as verified. N/A if no JWT. |
| A4 | Refresh flow exists | scan | 1 | sec | Only when this repo signs tokens: pass if refresh-token handling exists (refreshToken, refresh_token, /refresh, rotation). |
| A5 | Logout can revoke access | scan | 2 | sec | When the repo issues tokens or sessions: pass if logout / revoke / deny-list / token version / session destroy / jti exists. |
| A6 | Passwords are hashed properly | scan | 3 | sec | Fail on MD5/SHA used near password, or a plain password comparison. Pass if bcrypt/argon2/scrypt/pbkdf2/passlib/Django/Rails/Laravel hashers are used. Fail if passwords are stored or checked with none of these. N/A if no password handling. |
| A7 | No secrets in code | scan | 3 | sec | Known key formats (AWS, GitHub, Slack, Stripe, OpenAI, Anthropic, Google, Replicate, Hugging Face, private keys, JWTs), DB URLs with a real password, secret-named variables assigned a high-entropy literal, and hard-coded fallbacks like env.X or 'literal'. Test files skipped. Values are never stored: kind and length only. |
| A8 | .env files stay out of git | scan | 2 | sec | .env files found by name only (never opened). Fail if tracked by git, partial if not git-ignored, pass if ignored. |
| A9 | Roles are checked on the server | scan | 3 | sec | If roles exist (role, isAdmin, is_superuser...): pass if a server file compares roles or uses a role guard/decorator; fail if role checks appear only in frontend files, or roles exist but are never checked. |
| A10 | Login is rate-limited | scan | 1 | sec | If a login/token route exists: pass if a rate limiter library or throttle middleware is present. |
| AJ1 | Data-changing routes need auth | judgment | 3 | sec | Judgment. |
| AJ2 | Token handling is sound | judgment | 2 | sec | Judgment. |

### Code structure

| id | check | kind | weight | tags | how it is detected and scored |
|---|---|---|---|---|---|
| S1 | Clear folders | scan | 2 | - | Code files at the repo root (common entry files excluded): 0-3 pass, 4-8 partial, more fail. |
| S2 | Config read in one place | scan | 2 | - | Files reading env vars outside a config/settings module: 0-1 (with a config module) pass, up to 5 partial, more fail. N/A if no env reads. |
| S3 | Env vars are documented | scan | 1 | - | If env vars are read: pass if .env.example (or similar) exists; partial if only the README mentions env vars. |
| S4 | No giant files | scan | 2 | - | Non-test source files over 500 lines (migrations and generated code excluded): none pass, 1-2 partial, 3+ or any over 1500 fail. |
| S5 | No dead duplicates | scan | 1 | - | Fail on byte-identical source files (15+ lines); partial on leftover names (copy, old, bak, backup, orig). |
| S6 | Linter or formatter configured | scan | 1 | - | Pass if an ESLint/Biome/Prettier/Ruff/Black/Flake8/Pylint/golangci/RuboCop/PHPCS config exists; partial if the linter is installed but not configured (or Go with gofmt only). |
| S7 | Type checking | scan | 1 | - | TypeScript strict pass, non-strict partial, plain JS fail; Python with mypy/pyright pass, 50%+ functions typed partial, else fail; Go/Java N/A. |
| S8 | README says how to run it | scan | 1 | - | README with install or run steps pass, README without them partial, no README fail. |
| SJ1 | Clear module boundaries | judgment | 3 | - | Judgment. |

### Errors & logs

| id | check | kind | weight | tags | how it is detected and scored |
|---|---|---|---|---|---|
| E1 | No empty catch blocks | scan | 3 | - | Empty catch {}, .catch(() => {}), except: pass / ..., empty rescue, empty if err != nil. 0 pass, 1-2 partial, 3+ fail. |
| E2 | A real logger is used | scan | 2 | - | Pass if a logging library (pino, winston, logging, structlog, loguru, zap, slog, SLF4J, Monolog...) is used. |
| E3 | Few print-style logs | scan | 1 | - | console.log / print / fmt.Println / System.out in server code (scripts excluded): up to 5 pass, up to 25 partial, more fail. |
| E4 | Error tracking is set up | scan | 2 | - | Pass if Sentry, Rollbar, Bugsnag, Honeybadger, Datadog, New Relic, OpenTelemetry or similar is installed. |
| E5 | One central error handler | scan | 2 | - | Web apps only: pass if a framework-level error handler exists (Express 4-arg middleware, exception_handler, errorhandler, ControllerAdvice, rescue_from...). |
| E6 | Crash handlers in Node | scan | 1 | - | Node servers only: pass if unhandledRejection/uncaughtException handlers exist (or Sentry for Node). |
| E7 | Errors don't leak internals | scan | 2 | sec | Responses that send err, err.stack, str(e), repr(e) or traceback text: 0 pass, 1-2 partial, 3+ fail. |
| EJ1 | Failures are handled, not swallowed | judgment | 3 | - | Judgment. |

### Tests & CI

| id | check | kind | weight | tags | how it is detected and scored |
|---|---|---|---|---|---|
| T1 | Tests exist | scan | 3 | - | Test files / source files: 15%+ pass, any tests partial, none fail. |
| T2 | Test runner configured | scan | 1 | - | Only when test files exist (otherwise n/a, T1 already counts it): pass if a real test command or runner config exists. |
| T3 | CI pipeline exists | scan | 2 | - | Pass if a CI config exists (GitHub Actions, GitLab, CircleCI, Azure, Jenkins, Bitbucket, Travis, Buildkite, Drone). |
| T4 | CI runs the tests | scan | 2 | - | If CI exists: pass if it runs a test command. N/A without CI (T3 already counts it). |
| T5 | Auth is tested | scan | 1 | sec | If auth code and tests exist: pass if any test mentions auth, login, token, 401 or 403. |
| T6 | Dependencies are locked | scan | 1 | sec | Pass if a lockfile exists or every requirements.txt line is pinned with ==. |
| TJ1 | Tests check real behaviour | judgment | 3 | - | Judgment. |

### Database & speed

| id | check | kind | weight | tags | how it is detected and scored |
|---|---|---|---|---|---|
| D1 | No query inside a loop | scan | 3 | scale | Database calls inside for/while/forEach/map bodies (brace or indent scoped; seeds, migrations and retry loops skipped): 0 pass, 1 partial, 2+ fail. |
| D2 | Looked-up columns are indexed | scan | 3 | scale | Columns used in lookups (findOne({x}), where: {x}, WHERE x =, filter(M.x ==), filter_by(x=), objects.get(x=), find_by...) compared by name with declared indexes, unique constraints and primary keys in models, migrations and SQL files. 0 missing pass, 1 partial, 2+ fail. |
| D3 | Lists are paginated | scan | 2 | scale | Unbounded list queries: find()/findAll()/findMany() with no take/limit, .all() with no limit nearby, SELECT with no WHERE or LIMIT. 0 pass, 1-2 partial, 3+ fail. |
| D4 | Connections are reused | scan | 2 | scale | Fail if a connection, pool, engine or client is created inside a request handler; partial if raw connections are opened per call or several Prisma clients exist; pass if created once. |
| D5 | Schema is defined in code | scan | 1 | - | Pass with models plus migrations (or SQL schema files, or Mongo schemas); partial with only one of them. |
| D6 | Queries use parameters | scan | 3 | sec | Mongo `$where` built from strings, or SQL built with template literals, concatenation, f-strings, .format, % formatting, Sprintf, queryRawUnsafe or text(f"..."). Any hit fails. |
| DJ1 | Right data structures | judgment | 2 | scale | Judgment. |
| DJ2 | Multi-step writes are safe | judgment | 2 | scale | Judgment. |

### Security

| id | check | kind | weight | tags | how it is detected and scored |
|---|---|---|---|---|---|
| X1 | CORS is not wide open | scan | 2 | sec | Wildcard CORS origin: partial alone, fail together with credentials. |
| X2 | Security headers set | scan | 1 | sec | Pass with helmet/Talisman/SecurityMiddleware or framework defaults (Django, Rails, Spring Security); otherwise fail if HTML is served, partial for API-only servers. |
| X3 | No risky eval or shell calls | scan | 2 | sec | eval, new Function, child_process, shell=True, os.system, pickle/marshal loads, unsafe yaml.load, sh -c: 0 pass, 1-2 partial, 3+ fail. |
| X4 | Debug mode off | scan | 1 | sec | Fail if debug mode is switched on in code (DEBUG = True, app.run(debug=True), FastAPI(debug=True)). |
| X5 | Output is HTML-escaped | scan | 2 | sec | Code and template files: autoescape off, `{{{ }}}`, `<%-`, `|safe`, `mark_safe`, `html_safe`, `{!! !!}`, `Markup(`, `dangerouslySetInnerHTML`, `v-html`. 0 pass, 1-2 partial, 3+ fail. N/A without HTML output. |
| X6 | Forms are CSRF-protected | scan | 2 | sec | Cookie-session apps that render HTML and have write routes: pass if CSRF middleware (csurf, csrf-csrf, lusca, Flask-WTF, Django/Rails defaults) or SameSite strict/lax cookies are set in code; else fail. Otherwise n/a. |
| X7 | No open redirects | scan | 1 | sec | Fail if a redirect target comes from request input (directly or via a variable set from it in the 8 lines before). |
| X8 | Request input does not pick outbound URLs | scan | 2 | sec | Fail if an outbound HTTP call's URL comes from request input (directly or via a variable set from it in the 8 lines before). |
| X9 | No catastrophic regexes | scan | 1 | sec, scale | Regex literals or compiled patterns with nested quantifiers like `(a+)+`: 0 pass, 1 partial, 2+ fail. |
| XJ1 | Input is validated | judgment | 2 | sec | Judgment. |

### Scalability

| id | check | kind | weight | tags | how it is detected and scored |
|---|---|---|---|---|---|
| Y1 | No blocking calls in request paths | scan | 2 | scale | Inside async def: time.sleep, requests, urlopen, subprocess, open; in Node functions: readFileSync/execSync and similar. 0 pass, 1-2 partial, 3+ fail. |
| Y2 | Web process is stateless | scan | 2 | scale | Fail on express-session with the default memory store; partial on module-level cache/session/store/jobs objects or setInterval in server code. |
| Y3 | Outbound calls have timeouts | scan | 2 | scale | Outbound requests/axios/fetch/http.Get with no timeout or abort signal (axios with a default timeout passes): 0 pass, 1-2 partial, 3+ fail. |
| YJ1 | No obvious bottleneck | judgment | 2 | scale | Judgment. |

## Judgment checks: the questions and how to answer

Answer each with `pass`, `partial`, `fail` or `n/a`, with 1 to 3 `file:line` pieces of evidence (a
partial or fail with no file:line is not counted). Use the rules below so two runs agree. When the
gstack excerpts are available (`gstack-guide.md`), also apply their false-positive rules, precedents and
confidence calibration: only fail on something you can point to at 8/10 confidence or higher; below that,
use partial.

Shared rules for every judgment question:

- **Scope** is the code reachable from the app's routes, jobs and entry points. Code that nothing calls
  does not count (mention it under possible false positives instead).
- **n/a** only when the thing asked about does not exist in reachable code: no routes (AJ1, XJ1, YJ1),
  no tokens or sessions issued or checked (AJ2), no tests (TJ1), no reachable database writes (DJ2), no
  external calls or background work (EJ1). Otherwise answer pass, partial or fail.
- **Evidence** for a whole-module problem: use the file with line 1.
- **No double counting**: EJ1 is about what happens when a call fails (errors surfaced, retries, state);
  YJ1 is about where long work runs (inline in the request or in a queue). Timeouts belong to EJ1.

Read at most about 25 files in total (Grep calls do not count), starting with `facts.route_files`, the files named in failing scan
checks, models, config and the main entry point.

| id | question | pass | partial | fail |
|---|---|---|---|---|
| AJ1 | Do routes that change data or expose admin/user data require auth on the server, and act only on the caller's own records (no user id taken from the URL or body without an ownership check)? | every such route has an auth dependency/middleware, or is meant to be public (login, signup, health, signed webhook) | never (any open write route is a fail) | any write or admin route reachable without a server-side auth check, or any route that reads/writes another user's records by an id from the request |
| AJ2 | Is token/session handling sound? (secret from env and long, fixed algorithm, httpOnly+secure cookies or short bearer tokens, no tokens in URLs or logs) | all hold | one weak point | secret guessable, tokens in URLs/logs, or algorithm not fixed |
| SJ1 | Are module boundaries clear? (thin handlers, logic in services, data access in one layer) | clear layers | some handlers hold logic or SQL | handlers, logic and DB code mixed throughout |
| EJ1 | When external calls and background work fail, is it handled? (timeout set, failure logged and surfaced as a clear state, retries where safe) | every external call on the main path has a timeout and its failure is logged and surfaced | most do; some calls lack a timeout or swallow the failure | most calls lack timeouts, or failures are swallowed on the main path |
| TJ1 | Do the tests check real behaviour of the core flows (outputs, side effects, failure cases)? | core flows asserted | only happy paths or shallow asserts | tests do not exercise core flows (n/a if no tests: T1 counts it) |
| DJ1 | Are data structures right? (maps/sets for lookups, no list scans inside loops, no unbounded arrays inside records) | no list scan inside a loop on the main path | one list-scan-in-loop hotspot | several, or an unbounded array in a hot record |
| DJ2 | Are multi-step writes safe? (transactions, atomic updates, unique constraints for find-or-create) | yes | one risky sequence | money/credit/status updates done read-then-write without a transaction or lock |
| XJ1 | Is request input validated with a schema before use? | all write endpoints | most | few or none |
| YJ1 | Is there an obvious bottleneck in request paths? (heavy CPU, media, AI or long external work done inline) | no | some inline long work with timeouts | long work inline with no queue or timeout |

### Fallback (gstack not found: reduced scan)

Without gstack, answer the same questions with the table above only, and add `"reduced": true` to
judgment.json. The card then shows "gstack not found: reduced scan". Scan checks are identical in both modes.

## judgment.json format

```json
{
  "rules": "gstack 1.58.1.0" ,
  "checks": {
    "AJ1": {"result": "partial",
            "evidence": [{"file": "app/api/router.py", "line": 42, "note": "POST /jobs has no auth dependency"}],
            "why": "One write route is open.",
            "fix": "Add the auth dependency to the router."}
  }
}
```

Notes are short descriptions in your own words. Never paste source lines or secret values; the scorer
also masks anything that looks like a key.
