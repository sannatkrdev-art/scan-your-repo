"""The fixed rubric for repo-scan. references/rubric.md is the human copy of this
table; tests/run_tests.py checks that the two agree.

kind:   "det" = decided by scan.py; "judg" = answered by the model (bounded).
weight: how much the check counts inside its area (and in SECURITY / SCALABILITY
        when tagged "sec" / "scale").
"""

AREAS = [
    ("auth", "Auth & secrets"),
    ("structure", "Code structure"),
    ("errors", "Errors & logs"),
    ("tests", "Tests & CI"),
    ("data", "Database & speed"),
]
CROSS = [("security", "Security"), ("scalability", "Scalability")]

# Result values. unknown counts as half credit (neutral), n/a is left out.
VALUE = {"pass": 1.0, "partial": 0.5, "fail": 0.0, "unknown": 0.5}

# Judgment can move a score by at most this share of 10 points.
JUDGMENT_SHARE = 0.30

# Hard caps (applied after the weighted score). id -> list of (score, max, why)
CAPS = {
    "A7_high": [("security", 4.0), ("auth", 5.0)],
    "A9": [("security", 5.0)],
    "D6": [("security", 5.0)],
}


def C(id, area, kind, weight, tags, title, why, fix):
    return dict(id=id, area=area, kind=kind, weight=weight, tags=tags,
                title=title, why=why, fix=fix)


CHECKS = [
    # ---------------- Auth & secrets ----------------
    C("A1", "auth", "det", 3, ["sec"], "Write routes sit behind auth",
      "If no route checks who is calling, anyone who finds the URL can change data or spend money.",
      "Add an auth dependency or middleware (user token, API key or signed request) to every write route."),
    C("A2", "auth", "det", 3, ["sec"], "Tokens expire",
      "A token with no expiry works forever, so one leaked token is a permanent key.",
      "Set a short expiry when you sign (expiresIn / exp claim), e.g. 15 min for access tokens."),
    C("A3", "auth", "det", 3, ["sec"], "Tokens are verified, not just decoded",
      "Decoding without checking the signature (or allowing alg none) lets anyone forge a token.",
      "Use the library's verify call with a fixed algorithm list; never trust decode() alone."),
    C("A4", "auth", "det", 1, ["sec"], "Refresh flow exists",
      "Without refresh, teams make access tokens long-lived, which widens the damage of a leak.",
      "Issue short access tokens plus a rotating refresh token stored server-side or in an httpOnly cookie."),
    C("A5", "auth", "det", 2, ["sec"], "Logout can revoke access",
      "If logout only deletes the token in the browser, a stolen token keeps working.",
      "Keep a server-side session, a token version, or a deny-list (jti) that logout updates."),
    C("A6", "auth", "det", 3, ["sec"], "Passwords are hashed properly",
      "Plain or fast-hashed passwords (MD5/SHA) are cracked in minutes once the database leaks.",
      "Hash with bcrypt, argon2 or scrypt and compare with the library's verify function."),
    C("A7", "auth", "det", 3, ["sec"], "No secrets in code",
      "A key in the repo is readable by everyone with access to the code or its history.",
      "Move it to an environment variable or secret manager, rotate the key, and purge it from git history."),
    C("A8", "auth", "det", 2, ["sec"], ".env files stay out of git",
      "A committed .env file publishes every secret in it to anyone who can clone the repo.",
      "Add .env* (except .env.example) to .gitignore and untrack it with git rm --cached."),
    C("A9", "auth", "det", 3, ["sec"], "Roles are checked on the server",
      "A role check that only lives in the frontend is bypassed by calling the API directly.",
      "Enforce roles in server middleware or decorators on every protected route."),
    C("A10", "auth", "det", 1, ["sec"], "Login is rate-limited",
      "An unlimited login endpoint lets attackers guess passwords at full speed.",
      "Add a rate limiter (per IP and per account) on login and token endpoints."),
    C("AJ1", "auth", "judg", 3, ["sec"], "Data-changing routes need auth",
      "A write or admin route without an auth check is open to the internet.",
      "Put the auth dependency or middleware on the router, then opt public routes out explicitly."),
    C("AJ2", "auth", "judg", 2, ["sec"], "Token handling is sound",
      "JWT is fine; weak secrets, tokens in localStorage or missing audience checks are not.",
      "Use a long random secret from env, httpOnly secure cookies or short bearer tokens, and check iss/aud."),

    # ---------------- Code structure ----------------
    C("S1", "structure", "det", 2, [], "Clear folders",
      "Many code files at the repo root make it hard to find where things live.",
      "Group code under src/ or app/ by feature or layer (routes, services, db)."),
    C("S2", "structure", "det", 2, [], "Config read in one place",
      "Env vars read all over the code make settings hard to audit and easy to break.",
      "Read env once in a config module, validate it at startup, and import settings from there."),
    C("S3", "structure", "det", 1, [], "Env vars are documented",
      "New developers and servers cannot start the app without knowing which env vars it needs.",
      "Commit a .env.example with every variable name and a dummy value."),
    C("S4", "structure", "det", 2, [], "No giant files",
      "Files over 500 lines usually mix several jobs and are hard to review and test.",
      "Split the file by responsibility into smaller modules."),
    C("S5", "structure", "det", 1, [], "No dead duplicates",
      "Copied files (x_old, x copy, identical twins) drift apart and hide which one is live.",
      "Delete the unused copy or extract the shared code into one module."),
    C("S6", "structure", "det", 1, [], "Linter or formatter configured",
      "Without a linter, style and simple bugs depend on each person's habits.",
      "Add ESLint/Biome, Ruff, golangci-lint, RuboCop or PHPCS with a config file in the repo."),
    C("S7", "structure", "det", 1, [], "Type checking",
      "Without types or a type checker, many mistakes only show up in production.",
      "Use TypeScript strict mode, or mypy/pyright for Python, and run it in CI."),
    C("S8", "structure", "det", 1, [], "README says how to run it",
      "A project nobody can start from the README depends on one person's memory.",
      "Add install, configure and run steps to the README."),
    C("SJ1", "structure", "judg", 3, [], "Clear module boundaries",
      "When routes, business logic and database code are mixed, every change touches everything.",
      "Keep handlers thin; move logic into services and database access into one layer."),

    # ---------------- Errors & logs ----------------
    C("E1", "errors", "det", 3, [], "No empty catch blocks",
      "An empty catch hides the failure, so bugs turn into silent wrong data.",
      "Log the error with context and either handle it or re-throw it."),
    C("E2", "errors", "det", 2, [], "A real logger is used",
      "Without a logger you cannot filter by level or search logs in production.",
      "Use pino/winston, Python logging/structlog, zap/slog, SLF4J or Monolog."),
    C("E3", "errors", "det", 1, [], "Few print-style logs",
      "print/console.log output has no level or context and is easy to leave with secrets in it.",
      "Replace print/console.log in server code with the logger."),
    C("E4", "errors", "det", 2, [], "Error tracking is set up",
      "Without error tracking you learn about crashes from users, not alerts.",
      "Add Sentry (or a similar service) to the server entry point."),
    C("E5", "errors", "det", 2, [], "One central error handler",
      "Without a central handler, each route formats errors differently and some crash the process.",
      "Register one framework error handler that logs and returns a safe error shape."),
    C("E6", "errors", "det", 1, [], "Crash handlers in Node",
      "An unhandled promise rejection can kill a Node server without a useful log.",
      "Add process.on('unhandledRejection') and ('uncaughtException') handlers that log and exit cleanly."),
    C("E7", "errors", "det", 2, ["sec"], "Errors don't leak internals",
      "Sending raw exception text or stack traces to clients reveals code paths and sometimes data.",
      "Log the full error server-side; return a generic message and an error id to the client."),
    C("EJ1", "errors", "judg", 3, [], "Failures are handled, not swallowed",
      "Calls to other services fail; unhandled or swallowed failures leave jobs half-done.",
      "Wrap external calls with timeouts, retries where safe, and clear error states."),

    # ---------------- Tests & CI ----------------
    C("T1", "tests", "det", 3, [], "Tests exist",
      "Without tests, every change is checked by hand or not at all.",
      "Start with tests for auth and the main money/data paths."),
    C("T2", "tests", "det", 1, [], "Test runner configured",
      "If the test command is not set up, tests are not run.",
      "Configure jest/vitest, pytest, go test, JUnit, RSpec or PHPUnit with one command."),
    C("T3", "tests", "det", 2, [], "CI pipeline exists",
      "Without CI nothing stops broken code from reaching main.",
      "Add a GitHub Actions (or similar) workflow that runs on every push and PR."),
    C("T4", "tests", "det", 2, [], "CI runs the tests",
      "A pipeline that only builds or deploys does not catch broken behaviour.",
      "Add the test command as a required CI step."),
    C("T5", "tests", "det", 1, ["sec"], "Auth is tested",
      "Auth bugs are the costliest bugs and the easiest to break silently.",
      "Add tests for login, expired tokens and forbidden roles (401/403)."),
    C("T6", "tests", "det", 1, ["sec"], "Dependencies are locked",
      "Without a lockfile or pinned versions, CI and production can install different code.",
      "Commit the lockfile (package-lock, poetry/uv lock, go.sum...) or pin exact versions."),
    C("TJ1", "tests", "judg", 3, [], "Tests check real behaviour",
      "Tests that only check that code runs give false confidence.",
      "Assert on outputs and side effects of the core flows, including failure cases."),

    # ---------------- Database & speed ----------------
    C("D1", "data", "det", 3, ["scale"], "No query inside a loop",
      "One query per item (N+1) turns one page view into hundreds of database round trips.",
      "Fetch all rows in one query (IN list, join, eager load) or batch the writes."),
    C("D2", "data", "det", 3, ["scale"], "Looked-up columns are indexed",
      "A lookup on a column with no index scans the whole table and slows down as data grows.",
      "Add an index (or unique constraint) on every column you filter or join by."),
    C("D3", "data", "det", 2, ["scale"], "Lists are paginated",
      "Unbounded list queries load every row into memory once the table grows.",
      "Add limit/offset or cursor pagination with a maximum page size."),
    C("D4", "data", "det", 2, ["scale"], "Connections are reused",
      "Opening a database connection per request exhausts the database under load.",
      "Create one pool/client at startup and reuse it; hand out sessions from that pool."),
    C("D5", "data", "det", 1, [], "Schema is defined in code",
      "Without schema files or migrations, environments drift and nobody knows the real shape.",
      "Keep models plus migrations (Alembic, Prisma, Django, Rails...) in the repo."),
    C("D6", "data", "det", 3, ["sec"], "SQL uses parameters",
      "Building SQL with string formatting allows SQL injection.",
      "Use parameter placeholders or the ORM's query builder, never f-strings or concatenation."),
    C("DJ1", "data", "judg", 2, ["scale"], "Right data structures",
      "Looping a list to find items, or unbounded arrays in records, gets slow as data grows.",
      "Use maps/sets for lookups, and move growing lists into their own table or collection."),
    C("DJ2", "data", "judg", 2, ["scale"], "Multi-step writes are safe",
      "Read-then-write steps without a transaction or unique constraint double-apply under load.",
      "Wrap related writes in a transaction and use atomic updates or unique constraints."),

    # ---------------- Security only ----------------
    C("X1", "security", "det", 2, ["sec"], "CORS is not wide open",
      "Allowing every origin (especially with credentials) lets any site call your API as the user.",
      "List the exact frontend origins allowed."),
    C("X2", "security", "det", 1, ["sec"], "Security headers set",
      "Missing headers (HSTS, nosniff, frame options) leave browsers less protected.",
      "Use helmet / Talisman / Django SecurityMiddleware or set the headers in a middleware."),
    C("X3", "security", "det", 2, ["sec"], "No risky eval or shell calls",
      "eval, shell=True or pickle on outside input can run an attacker's code on your server.",
      "Use argument lists for subprocesses, safe loaders, and never eval outside input."),
    C("X4", "security", "det", 1, ["sec"], "Debug mode off",
      "Debug mode in production shows stack traces and sometimes an interactive console.",
      "Read DEBUG from env and default it to off."),
    C("XJ1", "security", "judg", 2, ["sec"], "Input is validated",
      "Unvalidated request bodies reach the database and other services as-is.",
      "Validate every request body with a schema (Pydantic, zod, Joi, Bean Validation)."),

    # ---------------- Scalability only ----------------
    C("Y1", "scalability", "det", 2, ["scale"], "No blocking calls in request paths",
      "A blocking call inside an async handler stalls every other request on that worker.",
      "Use async clients (httpx.AsyncClient, aiofiles) or run blocking work in a thread or job queue."),
    C("Y2", "scalability", "det", 2, ["scale"], "Web process is stateless",
      "In-memory sessions, caches or timers break as soon as you run two copies of the server.",
      "Keep sessions and shared state in Redis or the database; run timers in a worker."),
    C("Y3", "scalability", "det", 2, ["scale"], "Outbound calls have timeouts",
      "A call with no timeout can hang a worker forever when the other service is slow.",
      "Set a timeout on every HTTP client call (requests timeout=, axios timeout, AbortSignal)."),
    C("YJ1", "scalability", "judg", 2, ["scale"], "No obvious bottleneck",
      "Heavy work done inline in a request (media, AI calls, big loops) limits throughput.",
      "Move long work to a background queue and return a job id."),
]

BY_ID = {c["id"]: c for c in CHECKS}
