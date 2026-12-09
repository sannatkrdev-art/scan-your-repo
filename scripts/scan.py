#!/usr/bin/env python3
"""repo-scan deterministic scanner. Python 3.8+ standard library only.

Reads a repository (read-only) and writes checks.json: every deterministic check
from rubric.py as pass / partial / fail / n/a / unknown with file:line evidence.

It never stores source lines, and never opens .env files (only notes that they
exist and whether git ignores them). Secret values are never stored: only the
kind and the length.

Usage: scan.py <repo> --out <dir>
"""
import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rubric import CHECKS  # noqa: E402

VERSION = "1.0.0"

SKIP_DIRS = {
    ".git", "node_modules", "vendor", "dist", "build", "out", "target", ".next",
    ".nuxt", ".svelte-kit", "coverage", ".venv", "venv", "env", "__pycache__",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox", ".idea", ".gradle",
    "bower_components", ".turbo", ".cache", ".serverless", "site-packages",
    ".terraform", "Pods", ".expo", ".parcel-cache", ".repo-scan",
}
CODE_EXT = {
    ".js": "js", ".jsx": "js", ".mjs": "js", ".cjs": "js", ".ts": "js", ".tsx": "js",
    ".vue": "js", ".svelte": "js", ".py": "py", ".go": "go", ".java": "java",
    ".kt": "java", ".php": "php", ".rb": "rb", ".cs": "java",
}
CLIENT_EXT = {".jsx", ".tsx", ".vue", ".svelte"}
CLIENT_DIRS = {"client", "frontend", "web", "public", "static", "components", "assets",
               "ui", "views", "pages", "www", "src-client"}
TEST_DIRS = {"test", "tests", "__tests__", "spec", "specs", "e2e", "fixtures",
             "__mocks__", "testdata", "cypress", "playwright"}
SCRIPT_DIRS = {"scripts", "script", "bin", "tools", "seed", "seeds", "seeders",
               "migrations", "migrate", "versions", "alembic", "examples", "docs"}
MAX_BYTES = 1_000_000
BLOCK_COMMENT = re.compile(r"(?<![\w\"'`*/\\])/\*.*?\*/", re.S)
TEMPLATE_EXT = (".html", ".htm", ".ejs", ".hbs", ".handlebars", ".pug", ".jinja", ".jinja2", ".j2", ".erb", ".blade.php", ".njk", ".twig")
USER_INPUT = r"req\.(query|body|params)|request\.(args|form|values|GET|POST|query_params|json)|params\[:|\$_(GET|POST|REQUEST)"

# ----------------------------------------------------------------------------
# file inventory


class F:
    __slots__ = ("rel", "ext", "lang", "lines", "is_test", "is_client",
                 "is_script", "is_server", "parts", "name")


def is_test_path(parts, name):
    if any(p.lower() in TEST_DIRS for p in parts[:-1]):
        return True
    n = name.lower()
    return bool(re.search(r"(\.test\.|\.spec\.|_test\.go$|^test_.*\.py$|_test\.py$|"
                          r"test\.java$|tests?\.kt$|_spec\.rb$|test\.php$|^conftest\.py$)", n))


def walk(root):
    files, envfiles, allnames = [], [], []
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in SKIP_DIRS and not d.startswith(".venv")]
        for fn in fns:
            full = os.path.join(dp, fn)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            allnames.append(rel)
            low = fn.lower()
            if low == ".env" or low.startswith(".env.") or low.endswith(".env"):
                envfiles.append(rel)
                continue  # never open env files
            ext = os.path.splitext(fn)[1].lower()
            if ext not in CODE_EXT:
                continue
            if fn.endswith((".min.js", ".bundle.js", ".d.ts")):
                continue
            try:
                if os.path.getsize(full) > MAX_BYTES:
                    continue
                with open(full, "r", encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
            except OSError:
                continue
            if CODE_EXT[ext] in ("js", "java", "go", "php") and "/*" in text:
                text = BLOCK_COMMENT.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)
            lines = text.split("\n")
            if lines and max((len(l) for l in lines[:20]), default=0) > 2000:
                continue  # minified / generated
            f = F()
            f.rel, f.ext, f.lang, f.lines, f.name = rel, ext, CODE_EXT[ext], lines, fn
            f.parts = rel.split("/")
            f.is_test = is_test_path(f.parts, fn)
            lowparts = [p.lower() for p in f.parts[:-1]]
            api_path = "/api/" in ("/" + rel + "/") or "server" in lowparts
            f.is_client = (not api_path) and (ext in CLIENT_EXT or any(p in CLIENT_DIRS for p in lowparts))
            f.is_script = any(p in SCRIPT_DIRS for p in lowparts) or bool(re.match(
                r"(gruntfile|gulpfile|webpack|rollup|vite|babel|jest|karma|vitest|eslint|prettier|tailwind|postcss|next)\b.*\.(c|m)?[jt]s$", fn, re.I))
            f.is_server = not f.is_test and not f.is_client
            files.append(f)
    return files, envfiles, allnames


def read_text(root, rel, limit=400_000):
    try:
        with open(os.path.join(root, rel), "r", encoding="utf-8", errors="replace") as fh:
            return fh.read(limit)
    except OSError:
        return ""


def is_comment(line, lang):
    s = line.strip()
    if not s:
        return True
    if lang == "py" or lang == "rb":
        return s.startswith("#")
    return s.startswith("//") or s.startswith("*") or s.startswith("/*")


def grep(files, pattern, flags=0, where=None, skip_comments=True, limit=None):
    rx = re.compile(pattern, flags)
    out = []
    for f in files:
        if where and not where(f):
            continue
        for i, line in enumerate(f.lines):
            if len(line) > 600:
                continue
            if skip_comments and is_comment(line, f.lang):
                continue
            if rx.search(line):
                out.append((f, i))
                if limit and len(out) >= limit:
                    return out
    return out


def ev(f, i, note):
    return {"file": f.rel, "line": i + 1, "note": note}


def server(f):
    return f.is_server


def server_app(f):
    return f.is_server and not f.is_script


# ----------------------------------------------------------------------------
# manifests / stack


def load_manifests(root, allnames):
    text = {}
    for name in ["package.json", "requirements.txt", "pyproject.toml", "Pipfile",
                 "setup.py", "setup.cfg", "go.mod", "pom.xml", "build.gradle",
                 "build.gradle.kts", "composer.json", "Gemfile"]:
        hits = [n for n in allnames if n.split("/")[-1] == name and n.count("/") <= 2]
        text[name] = "\n".join(read_text(root, h) for h in hits).lower()
    return text


def dep(man, *names):
    blob = "\n".join(man.values())
    for n in names:
        if re.search(r"(^|[\"'\s/=<>~\[,])" + re.escape(n.lower()) + r"([\"'\s=<>~\[\],:;@]|$)", blob, re.M):
            return True
    return False


# ----------------------------------------------------------------------------
# results


class Results:
    def __init__(self):
        self.r = {}

    def set(self, cid, result, evidence=None, detail=""):
        assert result in ("pass", "partial", "fail", "n/a", "unknown"), result
        evidence = evidence or []
        self.r[cid] = {"result": result, "detail": detail,
                       "evidence": evidence[:12], "evidence_total": len(evidence)}


def tiered(n, partial_max, pass_max=0):
    if n <= pass_max:
        return "pass"
    if n <= partial_max:
        return "partial"
    return "fail"


# ----------------------------------------------------------------------------
# secrets

KNOWN_SECRETS = [
    ("AWS access key id", r"\b(AKIA|ASIA)[0-9A-Z]{16}\b", True),
    ("GitHub token", r"\b(gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{40,})\b", True),
    ("Slack token", r"\bxox[baprs]-[A-Za-z0-9-]{10,}", True),
    ("Stripe live key", r"\b(sk|rk)_live_[0-9a-zA-Z]{16,}", True),
    ("Stripe test key", r"\bsk_test_[0-9a-zA-Z]{16,}", False),
    ("Anthropic API key", r"\bsk-ant-[A-Za-z0-9_-]{20,}", True),
    ("OpenAI API key", r"\bsk-(proj-)?[A-Za-z0-9_-]{32,}", True),
    ("Google API key", r"\bAIza[0-9A-Za-z_-]{35}\b", True),
    ("Replicate API token", r"\br8_[A-Za-z0-9]{30,}", True),
    ("Hugging Face token", r"\bhf_[A-Za-z]{30,}", True),
    ("Private key", r"-----BEGIN (RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY", True),
    ("JWT literal", r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}", False),
]
DB_URL = re.compile(r"\b(postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqp)://([^:\s/'\"]+):([^@\s'\"]+)@([^/\s'\":]+)")
PLACEHOLDER = re.compile(r"^(x+|\*+|\.+|<.*>|\{.*\}|\$\{.*\}|your[_-].*|change[_-]?me.*|example.*|"
                         r"placeholder|dummy|test|testing|secret|password|pass|postgres|root|admin|"
                         r"user|todo|none|null|undefined|xxx.*|sample.*|fake.*|demo)$", re.I)
GENERIC_ASSIGN = re.compile(
    r"\b([A-Za-z_]*(secret|api[_-]?key|apikey|access[_-]?key|auth[_-]?token|private[_-]?key|"
    r"client[_-]?secret|passw(or)?d|signing[_-]?key)[A-Za-z_]*)\b[\"']?\s*(:\s*str\s*)?[:=]\s*[\"']([^\"'\s]{8,})[\"']",
    re.I)
ENV_FALLBACK = re.compile(
    r"(process\.env\.(\w+)\s*(\|\||\?\?)\s*[\"'`]([^\"'`]+)[\"'`]|"
    r"(getenv|environ\.get)\(\s*[\"'](\w+)[\"']\s*,\s*[\"']([^\"']+)[\"']|"
    r"Field\(\s*(default=)?[\"']([^\"']{6,})[\"'][^)]*env=[\"'](\w+))")
SECRET_NAME = re.compile(r"secret|key|token|passw|private|signing", re.I)


def entropy(s):
    c = Counter(s)
    return -sum(v / len(s) * math.log2(v / len(s)) for v in c.values())


def mask(kind, value):
    return "%s (%d chars, value masked)" % (kind, len(value))


def scan_secrets(root, files, allnames):
    findings = []  # (file, line, kind, high)
    targets = [f for f in files if not f.is_test]
    # also config-ish non-code files
    keyfiles = [n for n in allnames if re.search(r"\.(pem|key|p8)$", n) and not any(p.lower() in TEST_DIRS for p in n.split("/")[:-1])]
    extra = [n for n in allnames if re.search(r"\.(ya?ml|json|toml|ini|cfg|conf|properties|xml|tf|sh)$", n)
             and not re.search(r"(package-lock|yarn\.lock|pnpm-lock|composer\.lock|\.lock$|tsconfig)", n)
             and not any(p.lower() in TEST_DIRS for p in n.split("/")[:-1])]
    examples = [n for n in allnames if re.search(r"(^|/)\.env\.(example|sample|template|dist)$", n)]

    def check_line(rel, i, line, known_only=False):
        if len(line) > 2000:
            return
        for kind, pat, high in KNOWN_SECRETS:
            m = re.search(pat, line)
            if m:
                findings.append({"file": rel, "line": i + 1, "note": mask(kind, m.group(0)), "high": high})
                return
        m = DB_URL.search(line)
        if m:
            pw, host = m.group(3), m.group(4)
            local = host in ("localhost", "127.0.0.1", "db", "postgres", "mysql", "mongo", "redis", "0.0.0.0")
            if not PLACEHOLDER.match(pw) and not pw.startswith("$") and not (local and len(pw) < 10):
                findings.append({"file": rel, "line": i + 1, "note": mask("Database URL with password", pw), "high": not local})
                return
        if known_only:
            return
        m = ENV_FALLBACK.search(line)
        if m:
            name = m.group(2) or m.group(6) or m.group(10) or ""
            val = m.group(4) or m.group(7) or m.group(9) or ""
            if SECRET_NAME.search(name) and val and not val.startswith("http"):
                findings.append({"file": rel, "line": i + 1,
                                 "note": mask("Hard-coded fallback for %s" % name, val), "high": False})
                return
        m = GENERIC_ASSIGN.search(line)
        if m:
            name, val = m.group(1), m.group(5)
            if (not PLACEHOLDER.match(val) and entropy(val) >= 3.0 and not re.search(r"(_url|_name|_header|_field|_file|_path|_id|_env|_var|_key_name)$", name, re.I)
                    and not re.search(r"(process\.env|os\.environ|getenv|settings\.|config\.|\$\{|%s|\{\})", line)
                    and not re.search(r"^[a-z_.-]+$", val) and " " not in val):
                findings.append({"file": rel, "line": i + 1, "note": mask("Hard-coded %s" % name, val), "high": False})

    for f in targets:
        for i, line in enumerate(f.lines):
            check_line(f.rel, i, line)
    for rel in extra:
        for i, line in enumerate(read_text(root, rel).split("\n")):
            check_line(rel, i, line)
    for rel in keyfiles:  # committed key files: only real key formats
        for i, line in enumerate(read_text(root, rel, 20000).split("\n")[:5]):
            check_line(rel, i, line, known_only=True)
    for rel in examples:  # committed example env files: only real key formats
        for i, line in enumerate(read_text(root, rel).split("\n")):
            check_line(rel, i, line, known_only=True)
    return findings


# ----------------------------------------------------------------------------
# git helpers (read-only)


def git(root, *args):
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
    try:
        p = subprocess.run(["git", "-C", root] + list(args), capture_output=True, text=True,
                           timeout=20, env=env)
        return p.returncode, p.stdout
    except Exception:
        return 1, ""


# ----------------------------------------------------------------------------
# block helpers


def brace_block(f, i, cap=80):
    """Line range of a C-like block starting at line i (header line)."""
    depth, opened = 0, False
    for j in range(i, min(len(f.lines), i + cap)):
        s = re.sub(r"([\"'`]).*?\1", "", f.lines[j])
        for ch in s:
            if ch in "{(":
                depth += 1
                opened = True
            elif ch in "})":
                depth -= 1
        if opened and depth <= 0:
            return i, j
    return i, min(len(f.lines) - 1, i + cap)


def indent_of(s):
    return len(s) - len(s.lstrip(" \t"))


def indent_block(f, i, cap=80):
    base = indent_of(f.lines[i])
    end = i
    for j in range(i + 1, min(len(f.lines), i + cap)):
        s = f.lines[j]
        if not s.strip():
            continue
        if indent_of(s) <= base:
            break
        end = j
    return i, end


def enclosing_py_def(f, i):
    ind = indent_of(f.lines[i])
    for j in range(i - 1, -1, -1):
        s = f.lines[j]
        if s.strip() and indent_of(s) < ind:
            m = re.match(r"\s*(async\s+)?def\s+(\w+)\s*\((.*)", s)
            if m:
                return j, m
            ind = indent_of(s)
            if ind == 0:
                return None, None
    return None, None


# ----------------------------------------------------------------------------
# main scan


def scan(root):
    t0 = time.time()
    files, envfiles, allnames = walk(root)
    man = load_manifests(root, allnames)
    R = Results()
    code = [f for f in files]
    srv = [f for f in files if f.is_server]
    tests = [f for f in files if f.is_test and not any(p.lower() == "fixtures" for p in f.parts)]
    langs = Counter(f.lang for f in files if not f.is_test)
    primary = langs.most_common(1)[0][0] if langs else None
    names_low = [n.lower() for n in allnames]

    def exists(rx):
        r = re.compile(rx)
        return [n for n in allnames if r.search(n)]

    # ---------- stack facts
    frameworks = []
    for fw, names in [("Express", ["express"]), ("Fastify", ["fastify"]), ("Koa", ["koa"]),
                      ("Hono", ["hono"]), ("NestJS", ["@nestjs/core"]), ("Next.js", ["next"]),
                      ("FastAPI", ["fastapi"]), ("Flask", ["flask"]), ("Django", ["django"]),
                      ("Gin", ["github.com/gin-gonic/gin"]), ("Echo", ["github.com/labstack/echo"]),
                      ("Chi", ["github.com/go-chi/chi"]), ("Fiber", ["github.com/gofiber/fiber"]),
                      ("Spring Boot", ["spring-boot-starter-web", "spring-boot"]),
                      ("Laravel", ["laravel/framework"]), ("Rails", ["rails"]), ("Sinatra", ["sinatra"])]:
        if dep(man, *names):
            frameworks.append(fw)
    if not frameworks and grep(srv, r"http\.createServer\(|net/http|http\.HandleFunc|HttpServer\.create", limit=1):
        frameworks.append("plain HTTP")
    web = bool(frameworks)
    node_server = any(fw in frameworks for fw in ["Express", "Fastify", "Koa", "Hono", "NestJS", "plain HTTP"]) and langs.get("js")

    db_libs = [n for n in ["mongoose", "mongodb", "pg", "mysql", "mysql2", "sqlite3", "better-sqlite3",
                           "@prisma/client", "prisma", "sequelize", "typeorm", "knex", "drizzle-orm",
                           "@supabase/supabase-js", "sqlalchemy", "sqlmodel", "psycopg2", "psycopg2-binary",
                           "psycopg", "asyncpg", "pymongo", "motor", "peewee", "tortoise-orm", "mysqlclient",
                           "pymysql", "aiosqlite", "databases", "gorm.io/gorm", "github.com/jackc/pgx",
                           "go.mongodb.org/mongo-driver", "github.com/jmoiron/sqlx", "spring-boot-starter-data-jpa",
                           "hibernate-core", "doctrine/orm", "activerecord", "sequel", "pg_query"]
               if dep(man, n)]
    if "Django" in frameworks or "Rails" in frameworks or "Laravel" in frameworks:
        db_libs.append(frameworks[0] + " ORM")
    sql_hits = grep(srv, r"\bsqlite3\.connect\(|database/sql|DriverManager\.getConnection|new PDO\(", limit=3)
    if sql_hits and not db_libs:
        db_libs.append("raw SQL driver")
    has_db = bool(db_libs) or bool(exists(r"(^|/)(schema\.prisma|schema\.sql)$"))
    mongo_only = has_db and all(x in ("mongoose", "mongodb", "pymongo", "motor", "go.mongodb.org/mongo-driver") for x in db_libs)

    # ---------- auth facts
    jwt_libs = dep(man, "jsonwebtoken", "jose", "pyjwt", "python-jose", "flask-jwt-extended",
                   "djangorestframework-simplejwt", "github.com/golang-jwt/jwt", "github.com/golang-jwt/jwt/v5",
                   "jjwt", "jjwt-api", "firebase/php-jwt", "jwt", "fastapi-jwt-auth", "authlib", "@nestjs/jwt")
    sign_rx = (r"\bjwt\.sign\(|\bsign\(\s*\{|new\s+SignJWT\(|\bjwt\.encode\(|\bjose\.jwt\.encode\(|"
               r"create_access_token\(|jwt\.NewWithClaims\(|Jwts\.builder\(\)|JWT::encode\(|JWT\.encode\(|jwtService\.sign")
    signs = [(f, i) for f, i in grep(srv, sign_rx) if not re.search(r"def\s+create_access_token", f.lines[i])]
    ext_auth = dep(man, "@clerk/nextjs", "@clerk/clerk-sdk-node", "@clerk/express", "next-auth", "@auth0/nextjs-auth0",
                   "firebase-admin", "@supabase/supabase-js", "auth0", "@kinde-oss/kinde-auth-nextjs", "clerk-backend-api")
    session_auth = dep(man, "express-session", "cookie-session", "passport", "flask-login", "devise",
                       "spring-boot-starter-security", "laravel/sanctum", "laravel/breeze", "iron-session",
                       "lucia", "better-auth") or "Django" in frameworks or "Rails" in frameworks
    verify_hits = grep(srv, r"jwt\.verify\(|jwtVerify\(|jwt\.decode\(|verify_jwt|jwt\.Parse|Jwts\.parser|JWT::decode|JWT\.decode|"
                            r"OAuth2PasswordBearer|HTTPBearer|APIKeyHeader|get_current_user|authenticate\(|"
                            r"Authorization|x-api-key|api_key_header|verifyIdToken|getAuth\(|currentUser\(")
    pw_hash_rx = (r"bcrypt\w*\.(hash|hashSync|compare|compareSync|genSalt\w*|hashpw|checkpw)\(|\bhashpw\(|\bcheckpw\(|argon2\w*\.(hash|verify)\(|"
                  r"\bscrypt(Sync)?\(|pbkdf2(Sync|_hmac)?\(|password_hash\(|password_verify\(|make_password\(|check_password\(|set_password\(|"
                  r"BCryptPasswordEncoder|Argon2PasswordEncoder|has_secure_password|Hash::make|Hash::check|generate_password_hash\(|check_password_hash\(|"
                  r"(pwd|password|pass)_?(context|ctx|hasher)\.(hash|verify)\(|CryptContext\(|PasswordHasher\(|bcrypt\.GenerateFromPassword|bcrypt\.CompareHashAndPassword")
    pw_hash = grep(srv, pw_hash_rx)
    auth_present = bool(signs or session_auth or ext_auth or verify_hits or pw_hash or jwt_libs)
    issues_tokens = bool(signs) or session_auth

    # A1 inbound auth exists when there are write routes
    write_routes = grep(srv, r"@(app|router|api|bp|blueprint|\w+_router)\.(post|put|patch|delete)\(|\b(app|router|server|api)\.(post|put|patch|delete)\(\s*[\"'`]|"
                             r"@(Post|Put|Patch|Delete)Mapping|@(Post|Put|Patch|Delete)\(|Route::(post|put|patch|delete)\(|\.(POST|PUT|PATCH|DELETE)\(\s*\"|"
                             r"export\s+(async\s+)?function\s+(POST|PUT|PATCH|DELETE)\b|methods\s*=\s*\[[^\]]*[\"'](POST|PUT|DELETE|PATCH)")
    inbound_rx = (r"Depends\(\s*\w*(auth|user|token|verify|api_?key|current|secur|jwt|bearer|secret|permission)\w*|HTTPBearer|APIKeyHeader|APIKeyQuery|"
                  r"OAuth2PasswordBearer|\bSecurity\(|requireAuth|require_auth|isAuthenticated|is_authenticated|passport\.authenticate|@login_required|"
                  r"permission_classes|IsAuthenticated|@PreAuthorize|@Secured|auth:sanctum|middleware\(\s*\[?[\"']auth|verifyToken|verify_token|"
                  r"jwt\.verify|jwtVerify|jwt\.decode\(|clerkMiddleware|withAuth|getServerSession|authMiddleware|auth_required|token_required|"
                  r"@jwt_required|current_user|getAuth\(|verifyIdToken|authenticate_request|check_api_key|verify_signature|hmac\.compare_digest|"
                  r"timingSafeEqual|isLoggedIn|ensureLoggedIn|ensureAuthenticated|requireLogin|loginRequired|isAuthenticated|request\.headers\.get\([\"'](authorization|x-api-key|x-[\w-]*(secret|token|key))")
    inbound = [(f, i) for f, i in grep(srv, inbound_rx, re.I) if not re.search(r"headers\s*[=:]\s*\{", f.lines[i])]
    if write_routes:
        R.set("A1", "pass" if inbound else "fail",
              [ev(f, i, "auth check on incoming requests") for f, i in inbound[:2]] if inbound
              else [ev(f, i, "write route; no auth check on incoming requests anywhere") for f, i in write_routes],
              "%d write route(s); %s" % (len(write_routes), "auth checks found" if inbound else "no inbound auth found"))
    else:
        R.set("A1", "n/a", detail="no write routes found")

    # A11 cookie sessions: renewed at login, secure cookie
    if dep(man, "express-session", "cookie-session"):
        blocks = grep(srv, r"\b(session|cookieSession)\(\s*\{")
        flags_ok, ev11 = True, []
        for f, i in blocks:
            a, b = brace_block(f, i, 30)
            blk = "\n".join(f.lines[a:b + 1])
            if not re.search(r"\bsecure\s*:", blk) or re.search(r"httpOnly\s*:\s*false", blk):
                flags_ok = False
                ev11.append(ev(f, i, "session cookie without secure flag (or httpOnly off)"))
        regen = grep(srv, r"\.regenerate\(", limit=1)
        if not regen:
            first = login[0] if (login := grep(srv, r"[\"'`]/(login|signin)[\"'`]|handleLoginRequest|def\s+login\b", re.I)) else (blocks[0] if blocks else None)
            if first:
                ev11.append(ev(first[0], first[1], "session id not renewed at login (no regenerate)"))
        if not blocks and not regen and not ev11:
            R.set("A11", "unknown", detail="cookie sessions used; settings not found")
        else:
            bad = (not flags_ok) + (not regen)
            R.set("A11", ["pass", "partial", "fail"][bad], ev11 or [ev(*regen[0], "session renewed at login")] if regen else ev11)
    else:
        R.set("A11", "n/a", detail="no cookie session library")

    # A2 expiry
    if signs:
        bad = []
        for f, i in signs:
            lo, hi = max(0, i - 12), min(len(f.lines), i + 8)
            win = "\n".join(f.lines[lo:hi])
            if re.search(r"create_access_token\(", f.lines[i]) and dep(man, "flask-jwt-extended"):
                continue
            if not re.search(r"expiresIn|expires_in|[\"']exp[\"']|\bexp\s*[:=]|ExpiresAt|setExpiration|expiration\(|"
                             r"expires_delta|setExpirationTime|ACCESS_TOKEN_EXPIRE|expire", win, re.I):
                bad.append(ev(f, i, "token signed without an expiry"))
        R.set("A2", "fail" if bad else "pass", bad or [ev(*signs[0], "token signed with an expiry")],
              "%d token signing call(s), %d without expiry" % (len(signs), len(bad)))
    else:
        R.set("A2", "n/a", detail="no token signing in this repo")

    # A3 verify
    if jwt_libs or signs or grep(srv, r"jwt\.", limit=1):
        bad = []
        for f, i in grep(srv, r"\bjwt\.decode\(|jsonwebtoken.*decode|verify_signature[\"']?\s*:\s*False|"
                              r"algorithms\s*[=:]\s*\[\s*[\"']none|ignoreExpiration\s*:\s*true|verify_exp[\"']?\s*:\s*False|"
                              r"\bverify\s*=\s*False", re.I):
            line = f.lines[i]
            if f.lang == "py" and "jwt.decode(" in line:
                win = "\n".join(f.lines[i:i + 4])
                if "algorithms" in win and not re.search(r"verify_signature[\"']?\s*:\s*False|none", win, re.I):
                    continue  # PyJWT/python-jose decode with algorithms verifies
            if "jwt.decode(" in line and f.lang == "js" and "complete" in line:
                continue
            if "requests." in line or "httpx" in line or "verify=False" in line and "jwt" not in "".join(f.lines[max(0, i - 3):i + 3]).lower():
                continue
            bad.append(ev(f, i, "token decoded or accepted without full verification"))
        R.set("A3", "fail" if bad else "pass", bad, "%d unsafe decode/verify call(s)" % len(bad))
    else:
        R.set("A3", "n/a", detail="no JWT use found")

    # A4 refresh
    if signs:
        hits = grep(srv, r"refresh[_-]?token|refreshToken|/refresh\b|rotate.*token", re.I, limit=3)
        R.set("A4", "pass" if hits else "fail", [ev(f, i, "refresh token handling") for f, i in hits] if hits
              else [ev(*signs[0], "tokens issued here; no refresh flow found")])
    else:
        R.set("A4", "n/a", detail="tokens are not issued by this repo")

    # A5 logout
    if issues_tokens:
        hits = grep(srv, r"logout|log_out|signout|sign_out|revoke|blacklist|blocklist|denylist|deny_list|token_?version|"
                         r"session\.destroy|req\.logout|\bjti\b|invalidate", re.I, limit=3)
        R.set("A5", "pass" if hits else "fail", [ev(f, i, "logout / revocation") for f, i in hits] if hits
              else ([ev(*signs[0], "tokens issued; no server-side logout or revocation found")] if signs else []))
    else:
        R.set("A5", "n/a", detail="sessions are not issued by this repo")

    # A6 passwords
    weak = []
    for f, i in grep(srv, r"createHash\(\s*[\"'](md5|sha1|sha256)|hashlib\.(md5|sha1|sha256)|md5\(|sha1\(|MessageDigest\.getInstance\(\s*\"(MD5|SHA-1)"):
        win = " ".join(f.lines[max(0, i - 3):i + 4]).lower()
        if "password" in win or "passwd" in win:
            weak.append(ev(f, i, "password hashed with a fast hash"))
    for f, i in grep(srv, r"password\s*(===|==|!==|!=)\s*\w|(===|==)\s*\w+(\.\w+)*\.password\b", re.I):
        if not re.search(r"bcrypt|compare|verify|hash|confirm|length|None|null|undefined|\"\"|''", f.lines[i], re.I):
            weak.append(ev(f, i, "password compared as plain text"))
    pw_fields = [(f, i) for f, i in grep(srv, r"\.password\b|\bpassword\s*[:=]|[\"']password[\"']|password_hash|hashed_password", re.I)
                 if not re.search(r"env|DB_|database|db_|smtp|mail|redis|postgres|mysql|mongo|placeholder|label|type=|input", f.lines[i], re.I)
                 and re.search(r"model|user|auth|account|route|controller|view|handler|api|schema|service|server|app", f.rel, re.I)]
    if weak:
        R.set("A6", "fail", weak)
    elif pw_hash:
        R.set("A6", "pass", [ev(*pw_hash[0], "password hashed with a slow hash")])
    elif pw_fields:
        R.set("A6", "fail", [ev(*pw_fields[0], "password stored or checked; no hashing library found")])
    else:
        R.set("A6", "n/a", detail="no password handling found")

    # A7 secrets
    sec = scan_secrets(root, files, allnames)
    high = [s for s in sec if s["high"]]
    evs = [{"file": s["file"], "line": s["line"], "note": s["note"]} for s in sorted(sec, key=lambda s: not s["high"])]
    R.set("A7", "fail" if sec else "pass", evs, "%d possible secret(s), %d high confidence" % (len(sec), len(high)))
    R.r["A7"]["high_confidence"] = len(high)

    # A8 env files
    tracked = set()
    in_git = os.path.isdir(os.path.join(root, ".git")) or git(root, "rev-parse", "--is-inside-work-tree")[0] == 0
    if in_git:
        rc, out = git(root, "ls-files")
        tracked = set(out.split("\n")) if rc == 0 else set()
    real_env = [e for e in envfiles if not re.search(r"\.(example|sample|template|dist|defaults)$", e)]
    gi = read_text(root, ".gitignore")
    env_rule = bool(re.search(r"^\s*(\*\*/)?\.env(\*|\.\*|\.local)?\s*$|^\s*\*\.env\s*$|^\s*\.env\*", gi, re.M))
    if real_env:
        bad = []
        for e in real_env:
            if e in tracked:
                bad.append({"file": e, "line": 0, "note": "env file is tracked by git (contents not read)"})
            elif in_git:
                rc, _ = git(root, "check-ignore", "-q", e)
                if rc != 0:
                    bad.append({"file": e, "line": 0, "note": "env file is not git-ignored (contents not read)"})
            elif not env_rule:
                bad.append({"file": e, "line": 0, "note": "no .env rule in .gitignore (contents not read)"})
        anytracked = any("tracked" in b["note"] for b in bad)
        R.set("A8", "fail" if anytracked else ("partial" if bad else "pass"),
              bad or [{"file": e, "line": 0, "note": "present and git-ignored (contents not read)"} for e in real_env[:3]],
              "%d env file(s) found" % len(real_env))
    else:
        R.set("A8", "pass" if env_rule else "n/a", detail="no .env files; .gitignore rule %s" % ("present" if env_rule else "absent"))

    # A9 roles on server
    role_words = r"\b(role|roles|user_role|userRole|isAdmin|is_admin|is_superuser|is_staff)\b"
    llm_role = re.compile(r"[\"']role[\"']\s*:\s*[\"']?(user|system|assistant|model|tool|developer|function)|role\s*=\s*[\"'](user|system|assistant|model|tool)[\"']|"
                          r"[\"']content[\"']|\.role\s*(==|===)\s*[\"'](user|system|assistant|model|tool)[\"']|message|messages|msg\b|chat", re.I)
    any_roles = [(f, i) for f, i in grep(code, role_words, where=lambda f: not f.is_test) if not llm_role.search(f.lines[i])]
    any_roles.sort(key=lambda x: (x[0].is_script or bool(re.search(r"artifact|seed|fixture|reset|migrat", x[0].rel, re.I)), not x[0].is_server))
    if any_roles:
        check_rx = (r"(role|roles|isAdmin|is_admin|is_superuser|is_staff)\b[^=\n]{0,40}(===|==|!==|!=|\bin\b|\.includes\(|\bnot\b)|"
                    r"(===|==)\s*[\"'](admin|superuser|owner|moderator)[\"']|hasRole|requireRole|checkRole|require_role|"
                    r"has_permission|permission_required|IsAdminUser|@PreAuthorize|@Secured|@RolesAllowed|authorize\(|"
                    r"RoleChecker|roles_required|admin_required|if\s+not\s+\w+\.(is_admin|is_superuser|is_staff)|"
                    r"if\s*\(\s*!?\s*\w+(\.\w+)*\.(isAdmin|is_admin)")
        srv_checks = [(f, i) for f, i in grep(srv, check_rx) if not llm_role.search(f.lines[i])]
        cli_checks = [(f, i) for f, i in grep([f for f in files if f.is_client and not f.is_test], check_rx) if not llm_role.search(f.lines[i])]
        if srv_checks:
            R.set("A9", "pass", [ev(f, i, "role checked in server code") for f, i in srv_checks[:3]])
        elif cli_checks:
            R.set("A9", "fail", [ev(f, i, "role checked only in frontend code") for f, i in cli_checks])
        else:
            R.set("A9", "fail", [ev(*any_roles[0], "roles exist but no server-side role check found")])
    else:
        R.set("A9", "n/a", detail="no user roles found")

    # A10 login rate limit
    login = grep(srv, r"[\"'`]/(api/)?(v\d/)?(auth/)?(login|signin|sign-in|token)[\"'`/]|def\s+login\b|function\s+login\b|login\s*[:=]\s*async", re.I)
    if login:
        rl = dep(man, "express-rate-limit", "rate-limiter-flexible", "@fastify/rate-limit", "slowapi", "fastapi-limiter",
                 "django-ratelimit", "flask-limiter", "rack-attack", "@nestjs/throttler", "bucket4j", "tollbooth",
                 "golang.org/x/time", "express-slow-down", "hono-rate-limiter") or grep(srv, r"throttle:|RateLimiter|rateLimit\(|limiter\.limit|@limiter", limit=1)
        R.set("A10", "pass" if rl else "fail", [ev(*login[0], "login route" + ("" if rl else " with no rate limiter found"))])
    else:
        R.set("A10", "n/a", detail="no login route found")

    # ---------- Structure
    root_code = [f for f in files if len(f.parts) == 1 and not f.is_test and f.name not in (
        "manage.py", "setup.py", "conftest.py", "next.config.js", "next.config.mjs", "vite.config.ts", "vite.config.js",
        "jest.config.js", "tailwind.config.js", "postcss.config.js", "eslint.config.js", "eslint.config.mjs", "babel.config.js",
        "webpack.config.js", "tailwind.config.ts", "vitest.config.ts", "drizzle.config.ts", "index.js", "server.js", "app.js", "main.go", "main.py")]
    R.set("S1", tiered(len(root_code), 8, 3), [{"file": f.rel, "line": 1, "note": "code file at repo root"} for f in root_code],
          "%d code files at the root" % len(root_code))

    env_rx = r"process\.env|import\.meta\.env|os\.environ|os\.getenv|\bgetenv\(|os\.Getenv|System\.getenv|ENV\[|\benv\([\"']|config\([\"']"
    env_files = sorted({f.rel: f for f, i in grep(srv, env_rx)}.values(), key=lambda f: f.rel)
    cfg_rx = re.compile(r"(^|/)(config|configs|settings|conf|env)(/|\.|_|$)|(^|/)(config|settings|env)\.\w+$", re.I)
    outside = [f for f in env_files if not cfg_rx.search(f.rel)]
    has_cfg = len(outside) < len(env_files) or bool([f for f in files if cfg_rx.search(f.rel)])
    if not env_files:
        R.set("S2", "n/a", detail="no environment reads found")
    else:
        n = len(outside)
        res = "pass" if (n <= 1 and has_cfg) or len(env_files) <= 2 else ("partial" if n <= 5 else "fail")
        R.set("S2", res, [{"file": f.rel, "line": next(i for i, l in enumerate(f.lines) if re.search(env_rx, l)) + 1,
                           "note": "reads env outside the config module"} for f in outside],
              "%d files read env, %d outside a config module" % (len(env_files), n))

    if env_files:
        ex = exists(r"(^|/)(\.env\.(example|sample|template|dist)|example\.env|env\.example|\.env-example)$")
        readme = read_text(root, next((n for n in allnames if n.lower() == "readme.md"), ""))
        R.set("S3", "pass" if ex else ("partial" if re.search(r"environment variable|\.env", readme, re.I) else "fail"),
              [{"file": ex[0], "line": 1, "note": "example env file"}] if ex else [])
    else:
        R.set("S3", "n/a", detail="no environment reads found")

    big = sorted([(len(f.lines), f) for f in files if not f.is_test and not f.is_script and len(f.lines) > 500
                  and not re.search(r"migrations?/|generated|\.pb\.|_pb2|schema\.graphql", f.rel)], key=lambda x: -x[0])
    huge = any(n > 1500 for n, _ in big)
    R.set("S4", "fail" if len(big) >= 3 or huge else ("partial" if big else "pass"),
          [{"file": f.rel, "line": 0, "note": "%d lines" % n} for n, f in big], "%d files over 500 lines" % len(big))

    hashes = defaultdict(list)
    for f in files:
        body = [l.strip() for l in f.lines if l.strip()]
        if len(body) >= 15 and not f.is_test:
            hashes[hashlib.sha1("\n".join(body).encode()).hexdigest()].append(f)
    dups = [g for g in hashes.values() if len(g) > 1]
    leftovers = [f for f in files if re.search(r"(\bcopy\b|[_ .-](old|bak|backup|orig|unused|deprecated)\b|\(\d\))", os.path.splitext(f.name)[0], re.I)]
    evd = [{"file": g[1].rel, "line": 1, "note": "identical to %s" % g[0].rel} for g in dups] + \
          [{"file": f.rel, "line": 1, "note": "looks like a leftover copy"} for f in leftovers]
    R.set("S5", "fail" if dups else ("partial" if leftovers else "pass"), evd)

    pyproj = man.get("pyproject.toml", "") + man.get("setup.cfg", "")
    lint = exists(r"(^|/)(eslint\.config\.\w+|\.eslintrc(\.\w+)?|biome\.jsonc?|\.prettierrc(\.\w+)?|ruff\.toml|\.ruff\.toml|"
                  r"\.flake8|\.pylintrc|\.golangci\.(ya?ml|toml)|\.rubocop\.yml|phpcs\.xml(\.dist)?|checkstyle\.xml|\.editorconfig|"
                  r"detekt\.yml|\.php-cs-fixer\.(dist\.)?php|pint\.json)$")
    lint = [n for n in lint if n.count("/") <= 2 and not n.endswith(".editorconfig")]
    if re.search(r"\[tool\.(ruff|black|flake8|pylint|isort)", pyproj) or re.search(r"\[flake8\]", pyproj):
        lint.append("pyproject.toml")
    if dep(man, "ruff", "black", "flake8", "pylint", "eslint", "@biomejs/biome", "prettier", "rubocop", "squizlabs/php_codesniffer") and not lint:
        lint.append("(linter in dependencies, no config file)")
        R.set("S6", "partial", [{"file": "manifest", "line": 0, "note": "linter installed but not configured"}])
    else:
        R.set("S6", "pass" if lint else ("partial" if primary == "go" else "fail"),
              [{"file": lint[0], "line": 1, "note": "lint/format config"}] if lint else [])

    if primary == "js":
        ts = [n for n in allnames if n.split("/")[-1] == "tsconfig.json" and n.count("/") <= 2]
        if ts:
            strict = re.search(r"\"strict\"\s*:\s*true", read_text(root, ts[0]))
            R.set("S7", "pass" if strict else "partial", [{"file": ts[0], "line": 1, "note": "TypeScript strict" if strict else "TypeScript without strict mode"}])
        else:
            R.set("S7", "fail", [], "JavaScript with no type checking")
    elif primary == "py":
        tc = exists(r"(^|/)(mypy\.ini|\.mypy\.ini|pyrightconfig\.json)$") or (["pyproject.toml"] if re.search(r"\[tool\.(mypy|pyright)", pyproj) else [])
        if tc:
            R.set("S7", "pass", [{"file": tc[0], "line": 1, "note": "type checker configured"}])
        else:
            defs = grep(srv, r"^\s*(async\s+)?def\s+\w+\(")
            typed = [1 for f, i in defs if "->" in " ".join(f.lines[i:i + 4])]
            ratio = len(typed) / max(1, len(defs))
            R.set("S7", "partial" if ratio >= 0.5 else "fail", [],
                  "no mypy/pyright config; %d%% of functions have return types" % round(ratio * 100))
    elif primary == "php":
        tc = exists(r"(^|/)(phpstan\.neon(\.dist)?|psalm\.xml)$")
        R.set("S7", "pass" if tc else "partial", [])
    else:
        R.set("S7", "n/a", detail="statically typed language" if primary in ("go", "java") else "no checker convention")

    readme_name = next((n for n in allnames if n.lower() in ("readme.md", "readme", "readme.rst", "readme.txt")), None)
    if readme_name:
        rt = read_text(root, readme_name)
        ok = re.search(r"install|npm (run|start)|yarn|pnpm|pip |uv |docker|make |go run|mvn|gradle|bundle|composer|getting started|usage|run", rt, re.I)
        R.set("S8", "pass" if ok else "partial", [{"file": readme_name, "line": 1, "note": "README"}])
    else:
        R.set("S8", "fail", [], "no README")

    # ---------- Errors
    empty = []
    for f in [f for f in files if not f.is_test]:
        L = f.lines
        for i, line in enumerate(L):
            s = line.strip()
            if f.lang == "py":
                if re.match(r"except\b.*:\s*(pass|\.\.\.)\s*(#.*)?$", s):
                    empty.append(ev(f, i, "exception swallowed (except: pass)"))
                elif re.match(r"except\b.*:\s*(#.*)?$", s):
                    nxt = next((L[j].strip() for j in range(i + 1, min(len(L), i + 4)) if L[j].strip() and not L[j].strip().startswith("#")), "")
                    if nxt in ("pass", "...", "continue"):
                        empty.append(ev(f, i, "exception swallowed (except: %s)" % nxt))
            elif f.lang == "rb":
                if re.match(r"rescue\b.*$", s):
                    nxt = next((L[j].strip() for j in range(i + 1, min(len(L), i + 3)) if L[j].strip()), "")
                    if nxt in ("end", "nil"):
                        empty.append(ev(f, i, "exception swallowed (empty rescue)"))
            else:
                if re.search(r"catch\s*(\([^)]*\))?\s*\{\s*\}|\.catch\(\s*(\(\s*\w*\s*\)|\w+|function\s*\(\s*\w*\s*\))\s*(=>)?\s*\{\s*\}\s*\)|\.catch\(\s*\(\s*\)\s*=>\s*(null|undefined)\s*\)", s):
                    empty.append(ev(f, i, "empty catch block"))
                elif re.search(r"catch\s*(\([^)]*\))?\s*\{\s*(//.*)?$", s):
                    nxt = next((L[j].strip() for j in range(i + 1, min(len(L), i + 6)) if L[j].strip() and not L[j].strip().startswith("//")), "")
                    if nxt.startswith("}"):
                        empty.append(ev(f, i, "empty catch block"))
                elif f.lang == "go" and re.match(r"if\s+err\s*!=\s*nil\s*\{\s*$", s):
                    nxt = next((L[j].strip() for j in range(i + 1, min(len(L), i + 3)) if L[j].strip()), "")
                    if nxt == "}":
                        empty.append(ev(f, i, "error ignored"))
    R.set("E1", tiered(len(empty), 2), empty, "%d swallowed error(s)" % len(empty))

    logger = dep(man, "winston", "pino", "bunyan", "log4js", "consola", "signale", "structlog", "loguru", "go.uber.org/zap",
                 "github.com/rs/zerolog", "github.com/sirupsen/logrus", "slf4j-api", "logback-classic", "log4j-core", "monolog/monolog", "@nestjs/common") \
        or grep(srv, r"import logging|logging\.getLogger|from logging|log/slog|Rails\.logger|Logger\.new|LoggerFactory|ILogger<|Log::(info|error)|new Logger\(", limit=1)
    lg = grep(srv, r"import logging|logging\.getLogger|winston|pino|bunyan|structlog|loguru|zap\.|zerolog|logrus|slog\.|LoggerFactory|Rails\.logger|Log::", limit=1)
    R.set("E2", "pass" if logger else "fail", [ev(*lg[0], "logger")] if lg else [])

    prints = grep([f for f in srv if not f.is_script and not f.name.startswith(("cli", "manage"))],
                  r"\bconsole\.(log|debug|info)\(|^\s*print\(|\bfmt\.Print(ln|f)?\(|System\.out\.print|\bvar_dump\(|\bprint_r\(")
    pc = Counter(f.rel for f, i in prints)
    R.set("E3", tiered(len(prints), 25, 5), [{"file": r, "line": next(i for f, i in prints if f.rel == r) + 1, "note": "%d print-style log calls" % n} for r, n in pc.most_common(8)],
          "%d print-style log calls in server code" % len(prints))

    tracker = dep(man, "@sentry/node", "@sentry/nextjs", "@sentry/nestjs", "@sentry/bun", "sentry-sdk", "sentry_sdk", "github.com/getsentry/sentry-go",
                  "sentry-spring-boot-starter", "sentry/sentry-laravel", "sentry-ruby", "sentry-rails", "rollbar", "@bugsnag/js", "bugsnag",
                  "honeybadger", "@honeybadger-io/js", "airbrake", "newrelic", "dd-trace", "ddtrace", "@opentelemetry/sdk-node",
                  "opentelemetry-sdk", "elastic-apm-node", "elastic-apm", "raygun", "appsignal", "@highlight-run/node", "logfire") \
        or grep(srv, r"sentry_sdk\.init|Sentry\.init|newrelic|ddtrace|opentelemetry", limit=1)
    R.set("E4", "pass" if tracker else "fail", [])

    if web:
        h = grep(srv, r"\(\s*err\w*\s*,\s*req\w*\s*,\s*res\w*\s*,\s*next\s*\)|setErrorHandler|ExceptionFilter|@Catch\(|app\.onError|"
                      r"exception_handler|add_exception_handler|errorhandler|register_error_handler|EXCEPTION_HANDLER|handler500|process_exception|"
                      r"@(Rest)?ControllerAdvice|rescue_from|withExceptions|gin\.Recovery|middleware\.Recover|HTTPErrorHandler|recover\(\)|app\.on\([\"']error", limit=3)
        h = h or [(f, 0) for f in files if re.search(r"(^|/)(app/)?(global-)?error\.(t|j)sx$|pages/_error\.|app/Exceptions/Handler\.php$", f.rel)]
        R.set("E5", "pass" if h else "fail", [ev(f, i, "central error handler") for f, i in h[:2]])
    else:
        R.set("E5", "n/a", detail="no web server found")

    if node_server and "Next.js" not in frameworks:
        h = grep(srv, r"process\.on\(\s*[\"'](unhandledRejection|uncaughtException)", limit=2)
        R.set("E6", "pass" if h or dep(man, "@sentry/node") else "fail", [ev(f, i, "process crash handler") for f, i in h])
    else:
        R.set("E6", "n/a", detail="not a Node server")

    leaks = grep(srv, r"res\.(status\(\s*\d+\s*\)\.)?(json|send)\(\s*(err|error|e)\s*\)|\.stack\b.*(res\.|json|send|return)|(res\.|json\(|send\().*\.stack\b|"
                      r"detail\s*=\s*(str|repr)\(\s*(e|err|exc|error|ex)\s*\)|detail\s*=\s*f[\"'][^\"']*\{(e|err|exc|error|ex|str\(e\))\}|"
                      r"[\"'](error|message|detail)[\"']\s*:\s*(str|repr)\(\s*(e|err|exc|error|ex)\s*\)|traceback\.format_exc\(\).*(return|json|detail)|"
                      r"(error|message)\s*:\s*(err|error|e)\.message\s*[,}]")
    R.set("E7", tiered(len(leaks), 2), [ev(f, i, "raw error text sent to the client") for f, i in leaks], "%d response(s) leak error details" % len(leaks))

    # ---------- Tests & CI
    srccount = len([f for f in files if not f.is_test])
    ratio = len(tests) / max(1, srccount)
    R.set("T1", "pass" if ratio >= 0.15 else ("partial" if tests else "fail"),
          [{"file": f.rel, "line": 1, "note": "test file"} for f in tests[:3]], "%d test files for %d source files" % (len(tests), srccount))

    pkg = man.get("package.json", "")
    runner = (re.search(r"\"test\"\s*:\s*\"(?!echo \\\"error: no test)", pkg) or dep(man, "jest", "vitest", "mocha", "ava", "pytest", "rspec",
              "phpunit/phpunit", "junit-jupiter", "junit", "minitest") or re.search(r"\[tool\.pytest", pyproj)
              or exists(r"(^|/)(pytest\.ini|conftest\.py|phpunit\.xml(\.dist)?|\.rspec|jest\.config\.\w+|vitest\.config\.\w+)$")
              or (primary == "go" and tests))
    if not tests:
        R.set("T2", "n/a", detail="no test files (T1 counts that); a runner alone proves nothing")
    else:
        R.set("T2", "pass" if runner else "fail", [])

    ci = exists(r"^(\.github/workflows/[^/]+\.ya?ml|\.gitlab-ci\.yml|\.circleci/config\.yml|azure-pipelines\.yml|Jenkinsfile|"
                r"bitbucket-pipelines\.yml|\.travis\.yml|\.buildkite/.*\.ya?ml|\.drone\.yml)$")
    R.set("T3", "pass" if ci else "fail", [{"file": c, "line": 1, "note": "CI config"} for c in ci[:3]])
    if ci:
        blob = "\n".join(read_text(root, c) for c in ci)
        ok = re.search(r"\b(npm|pnpm|yarn|bun)( run)? test|jest|vitest|mocha|pytest|python -m (pytest|unittest)|go test|mvn (test|verify)|gradle\w* (test|check|build)|"
                       r"rspec|rails test|phpunit|artisan test|tox|nox|make test|cargo test|dotnet test", blob)
        R.set("T4", "pass" if ok else "fail", [{"file": ci[0], "line": 1, "note": "CI runs tests" if ok else "CI does not run tests"}])
    else:
        R.set("T4", "n/a", detail="no CI config")

    if auth_present and tests:
        hit = grep(tests, r"auth|login|token|jwt|password|unauthori[sz]ed|forbidden|\b401\b|\b403\b", re.I, limit=1)
        R.set("T5", "pass" if hit else "fail", [ev(*hit[0], "auth test")] if hit else [])
    else:
        R.set("T5", "n/a", detail="no auth code" if not auth_present else "no tests (counted in T1)")

    manifests = [k for k, v in man.items() if v]
    if manifests:
        lock = exists(r"(^|/)(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|bun\.lockb?|poetry\.lock|Pipfile\.lock|uv\.lock|pdm\.lock|"
                      r"go\.sum|Gemfile\.lock|composer\.lock|gradle\.lockfile|Cargo\.lock)$")
        req = man.get("requirements.txt", "")
        pinned = req and all("==" in l or l.strip().startswith(("#", "-")) or not l.strip() for l in req.split("\n"))
        R.set("T6", "pass" if lock or pinned else ("n/a" if manifests == ["pom.xml"] else "fail"),
              [{"file": lock[0], "line": 1, "note": "lockfile"}] if lock else [])
    else:
        R.set("T6", "n/a", detail="no package manifest")

    # ---------- Database & speed
    q = {
        "js": r"\bawait\s+[\w.$\[\]]+\.(find\w*|query|execute|count\w*|aggregate|insertOne|updateOne|deleteOne|save|create|upsert|exists|get)\s*\(|"
              r"\b(pool|db|client|knex|prisma\.\w+|sql)\.(query|execute|find\w*)\(|supabase\.from\(|\bawait\s+sql`",
        "py": r"\b(session|db|self\.db|self\.session|conn|connection|cur|cursor)\.(execute|query|get|scalar|scalars|refresh|commit|fetch\w*)\(|"
              r"\.objects\.(get|filter|create|exclude|count)\(|\bawait\s+\w+\.(fetch|fetchrow|fetchval|execute)\(|"
              r"\b\w*collection\w*\.(find|find_one|insert_one|update_one|count_documents)\(|\.query\(\s*[A-Z]\w*",
        "go": r"\b(db|tx|conn|DB|pool)\.(Query|QueryRow|Exec|QueryContext|ExecContext|Find|First|Where|Create|Save)\w*\(",
        "java": r"[rR]epository\.\w+\(|\.executeQuery\(|jdbcTemplate\.\w+\(|\b(em|entityManager)\.(find|createQuery)\(",
        "php": r"::(where|find|findOrFail|first|create)\(|DB::(table|select)\(|\$\w+->(query|prepare)\(",
        "rb": r"\b[A-Z]\w+\.(find|find_by|where|create|exists\?)\b",
    }
    loopq = []
    if has_db:
        for f in srv:
            if f.is_script or re.search(r"seed|migrat|fixture", f.rel, re.I):
                continue
            qrx = re.compile(q.get(f.lang, q["js"]))
            seen = set()
            for i, line in enumerate(f.lines):
                if is_comment(line, f.lang) or re.search(r"retry|attempt|backoff|rows\.Next|cursor|stream", line, re.I):
                    continue
                if f.lang in ("py", "rb"):
                    hdr = re.match(r"\s*(async\s+)?(for|while)\s+.+:\s*$", line) if f.lang == "py" else re.search(r"\.(each|map|each_with_index)\s+do\b", line)
                    comp = f.lang == "py" and re.search(r"\[.+\bfor\b.+\bin\b.+\]", line) and qrx.search(line)
                    if comp:
                        loopq.append(ev(f, i, "query inside a list comprehension"))
                        continue
                    if not hdr:
                        continue
                    a, b = indent_block(f, i)
                else:
                    if not re.search(r"\bfor\s*\(|\bfor\s+\w.*\{\s*$|\bwhile\s*\(|\.(forEach|map|flatMap|reduce|filter|some|every)\(\s*(async\s*)?(\(|\w+\s*=>|function)", line):
                        continue
                    a, b = brace_block(f, i)
                for j in range(a + 1 if f.lang in ("py", "rb") else a, b + 1):
                    if j in seen:
                        continue
                    if qrx.search(f.lines[j]) and not is_comment(f.lines[j], f.lang):
                        seen.add(j)
                        loopq.append({"file": f.rel, "line": j + 1, "note": "database call inside the loop at line %d" % (i + 1)})
        R.set("D1", tiered(len(loopq), 1), loopq, "%d database call(s) inside loops" % len(loopq))

        # D2 indexes
        indexed = set(["id", "_id", "pk", "uuid"])
        idx_rx = [
            (r"(\w+)\s*:\s*\{[^}]*\b(index|unique)\s*:\s*true", 1),
            (r"\.index\(\s*\{\s*([^}]*)\}", "keys"),
            (r"^\s*(\w+)\s+\w+.*@(unique|id)\b", 1),
            (r"@@(index|unique)\(\s*\[([^\]]*)\]", 2),
            (r"CREATE\s+(UNIQUE\s+)?INDEX\s+(IF NOT EXISTS\s+)?\w*\s*ON\s+\w+\s*\(([^)]*)\)", 3),
            (r"^\s*[\"`]?(\w+)[\"`]?\s+\w+.*\b(UNIQUE|PRIMARY KEY)\b", 1),
            (r"UNIQUE\s*\(([^)]*)\)", 1),
            (r"(\w+)\s*(:\s*Mapped\[[^\]]*\])?\s*=\s*(sa\.|db\.)?(Column|mapped_column)\(.*\b(index|unique|primary_key)\s*=\s*True", 1),
            (r"(sa\.)?Column\(\s*[\"'](\w+)[\"'].*\b(index|unique|primary_key)\s*=\s*True", 2),
            (r"Index\(\s*[\"'][^\"']*[\"']\s*,\s*([^)]*)\)", "cols"),
            (r"create_index\([^\[]*\[([^\]]*)\]", 1),
            (r"(\w+)\s*=\s*models\.\w+\(.*\b(db_index|unique|primary_key)\s*=\s*True", 1),
            (r"(\w+)\s*=\s*models\.(ForeignKey|OneToOneField)\(", 1),
            (r"models\.(Index|UniqueConstraint)\(\s*fields\s*=\s*\[([^\]]*)\]", 2),
            (r"add_index\s+:\w+\s*,\s*\[?([^\]\n]*)", 1),
            (r"t\.index\s+\[?([^\]\n]*)", 1),
            (r"->(string|integer|uuid|foreignId|bigInteger)\(\s*['\"](\w+)['\"]\).*->(index|unique)\(", 2),
            (r"(\w+)\s+[\w.*\[\]]+\s+`[^`]*gorm:\"[^\"]*(index|uniqueIndex|primaryKey)", 1),
            (r"unique_together|index_together", None),
        ]
        schema_files = [f for f in files if not f.is_test]
        extra_schema = [n for n in allnames if re.search(r"\.(sql|prisma)$", n)]
        texts = [(f.rel, f.lines) for f in schema_files] + [(n, read_text(root, n).split("\n")) for n in extra_schema]
        any_index_decl = False
        for rel, lines in texts:
            for i, line in enumerate(lines):
                if len(line) > 600:
                    continue
                for rx, grp in idx_rx:
                    m = re.search(rx, line, re.I if "CREATE" in rx or "UNIQUE" in rx else 0)
                    if not m or grp is None:
                        continue
                    any_index_decl = True
                    if grp in ("keys",):
                        indexed.update(re.findall(r"(\w+)\s*:", m.group(1)))
                    elif grp == "cols":
                        indexed.update(re.findall(r"\.(\w+)|[\"'](\w+)[\"']", m.group(1)) and
                                       [a or b for a, b in re.findall(r"\.(\w+)|[\"'](\w+)[\"']", m.group(1))])
                    else:
                        indexed.update(w for w in re.findall(r"\w+", m.group(grp)) if w.lower() not in ("asc", "desc", "fields", "name", "sort"))
                if re.search(r"unique\s*:\s*true|index\s*:\s*true", line) and not re.search(r"(\w+)\s*:\s*\{", line):
                    for k in range(i - 1, max(-1, i - 5), -1):
                        m2 = re.search(r"^\s*(\w+)\s*:\s*\{", lines[k])
                        if m2:
                            indexed.add(m2.group(1))
                            any_index_decl = True
                            break
                if re.search(r"@Index\(|@Column\(\{[^}]*unique:\s*true|@PrimaryGeneratedColumn|@PrimaryColumn", line):
                    any_index_decl = True
                    for k in range(i + 1, min(len(lines), i + 4)):
                        m2 = re.search(r"^\s*(\w+)\s*[!?]?\s*:", lines[k])
                        if m2:
                            indexed.add(m2.group(1))
                            break
                        m3 = re.search(r"@Index\(\s*\[([^\]]*)\]", line)
                        if m3:
                            indexed.update(re.findall(r"\w+", m3.group(1)))
                            break
        lookups = []
        look_rx = [
            r"\.(findOne|find|findOneAndUpdate|findOneAndDelete|updateOne|updateMany|deleteOne|deleteMany|countDocuments|exists|find_one|count_documents)\(\s*\{\s*[\"']?(\w+)[\"']?\s*:",
            r"\bwhere\s*:\s*\{\s*(\w+)\s*:",
            r"\bWHERE\s+(\w+\.)?(\w+)\s*(=|IN\b|LIKE\b|>|<)",
            r"\.(filter|where)\(\s*\w+\.(\w+)\s*(==|\.in_|\.ilike|\.like|>|<|!=)",
            r"\.filter_by\(\s*(\w+)\s*=",
            r"\.objects\.(get|filter|exclude)\(\s*(\w+?)(__\w+)?\s*=",
            r"find_by\(\s*(\w+):|find_by_(\w+)|\.where\(\s*(\w+):",
            r"->where\(\s*['\"](\w+)['\"]",
            r"\.Where\(\s*\"(\w+)\s*(=|IN|LIKE)",
        ]
        for f in srv:
            if f.is_script:
                continue
            for i, line in enumerate(f.lines):
                if is_comment(line, f.lang) or len(line) > 600:
                    continue
                for rx in look_rx:
                    if "WHERE" in rx and not re.search(r"[\"'`]", line):
                        continue
                    m = re.search(rx, line)
                    if m:
                        field = [g for g in m.groups() if g and re.match(r"^\w+$", g) and g.lower() not in
                                 ("findone", "find", "where", "filter", "get", "exclude", "in", "like", "updateone", "deleteone",
                                  "countdocuments", "exists", "find_one", "count_documents", "findoneandupdate", "updatemany",
                                  "deletemany", "findoneanddelete")]
                        field = field[-1] if rx.startswith(r"\.(filter|where)") or "WHERE" in rx else (field[0] if field else None)
                        if "WHERE" in rx:
                            field = m.group(2)
                        if field and field not in ("and", "or", "not", "AND", "OR", "NOT", "true", "false", "null", "OR"):
                            lookups.append((field, f, i))
                        break
        if not lookups:
            R.set("D2", "n/a", detail="no filtered lookups found")
        elif not any_index_decl:
            fields = sorted({x[0] for x in lookups} - indexed)
            R.set("D2", "fail" if fields else "unknown",
                  [ev(f, i, "lookup by '%s'; no index declarations found anywhere" % fld) for fld, f, i in lookups if fld in fields][:12],
                  "no index declarations found in models or migrations")
        else:
            miss = {}
            for fld, f, i in lookups:
                if fld not in indexed and fld.lower() not in {x.lower() for x in indexed} and fld not in miss:
                    miss[fld] = ev(f, i, "lookup by '%s' but no index on that column name" % fld)
            R.set("D2", "pass" if not miss else ("partial" if len(miss) == 1 else "fail"), list(miss.values()),
                  "%d looked-up column(s) without a matching index" % len(miss))

        # D3 pagination
        unb = []
        for f in srv:
            if f.is_script:
                continue
            L = f.lines
            for i, line in enumerate(L):
                if is_comment(line, f.lang):
                    continue
                hit = None
                if re.search(r"\.find\(\s*(\{\s*\})?\s*\)(?!\.(limit|skip|paginate))|\.findAll\(\s*\)|\.findMany\(\s*\)|\.objects\.all\(\)(?!\[)", line):
                    hit = "list query with no limit"
                elif re.search(r"\.(findMany|findAll|find)\(\s*\{", line):
                    a, b = brace_block(f, i, 20)
                    blk = "\n".join(L[a:b + 1])
                    if re.search(r"\.(findMany|findAll)\(", line) and not re.search(r"\b(take|limit|first|cursor|skip|offset|where\s*:\s*\{\s*id)\b", blk):
                        hit = "findMany/findAll with no limit"
                elif re.search(r"\.all\(\)\s*$|\.scalars\(\)\.all\(\)|\.fetchall\(\)", line) and f.lang == "py":
                    win = "\n".join(L[max(0, i - 6):i + 1])
                    if not re.search(r"limit|offset|paginate|first|\.get\(|filter_by\(\s*id|==\s*\w*_?id\b|slice|\[:", win, re.I):
                        hit = "query returns all rows (.all()) with no limit"
                elif re.search(r"[\"'`]\s*SELECT\b[^\"'`]*\bFROM\b", line, re.I) and not re.search(r"LIMIT|WHERE|COUNT\(|FETCH FIRST|TOP \d|RETURNING", line, re.I):
                    hit = "SELECT with no LIMIT"
                if hit:
                    unb.append(ev(f, i, hit))
        R.set("D3", tiered(len(unb), 2), unb, "%d unbounded list quer%s" % (len(unb), "y" if len(unb) == 1 else "ies"))

        # D4 connections
        conn_rx = (r"mongoose\.connect\(|new\s+MongoClient\(|\bMongoClient\(|createConnection\(|createPool\(|new\s+Pool\(|new\s+Client\(|"
                   r"new\s+PrismaClient\(|new\s+Sequelize\(|create_engine\(|create_async_engine\(|psycopg2?\.connect\(|psycopg\.connect\(|"
                   r"asyncpg\.(connect|create_pool)\(|sqlite3\.connect\(|AsyncIOMotorClient\(|sql\.Open\(|gorm\.Open\(|pgxpool\.(New|Connect)|"
                   r"DriverManager\.getConnection\(|new\s+PDO\(|pymysql\.connect\(|aiosqlite\.connect\(|redis\.Redis\(|createClient\(")
        conns = grep(srv, conn_rx)
        bad = []
        prisma_files = {f.rel for f, i in conns if "PrismaClient" in f.lines[i]}
        for f, i in conns:
            line = f.lines[i]
            if f.lang == "py":
                if indent_of(line) == 0:
                    continue
                j, m = enclosing_py_def(f, i)
                if m is None:
                    continue
                params, fname = m.group(3), m.group(2)
                deco = "\n".join(f.lines[max(0, j - 3):j])
                handler = re.search(r"request|Request|Depends", params) or re.search(r"@\w+\.(get|post|put|delete|patch|route|api_route)\(", deco)
                if re.search(r"^(init|setup|startup|lifespan|connect|create_app|get_engine|_engine|main)", fname) and not handler:
                    continue
                raw = re.search(r"connect\(", line) and not re.search(r"pool|engine", line, re.I)
                if handler:
                    bad.append(ev(f, i, "new database connection opened inside a request handler"))
                elif raw:
                    bad.append(ev(f, i, "raw connection opened per call (no pool)"))
            else:
                if indent_of(line) == 0 or re.match(r"\s*(export\s+)?(const|let|var)\s+\w+\s*=", line) and indent_of(line) == 0:
                    continue
                prev = "\n".join(f.lines[max(0, i - 15):i])
                if re.search(r"\(\s*req\w*\s*,\s*res\w*|\bctx\b|\(c \*gin\.Context\)|http\.ResponseWriter|@(Get|Post|Put|Delete)\(", prev) and not re.search(r"globalThis|global\.|singleton|if\s*\(!?\s*\w*(client|pool|conn|db)", prev, re.I):
                    bad.append(ev(f, i, "new database connection opened inside a request handler"))
        if len(prisma_files) > 1:
            bad.append({"file": sorted(prisma_files)[1], "line": 1, "note": "more than one PrismaClient created (%d files)" % len(prisma_files)})
        if conns:
            R.set("D4", "fail" if any("handler" in b["note"] for b in bad) else ("partial" if bad else "pass"),
                  bad or [ev(*conns[0], "connection/pool created once at startup")])
        else:
            R.set("D4", "n/a", detail="connections managed by the framework or not found")

        # D5 schema
        mig = exists(r"(^|/)(migrations?|alembic|db/migrate|database/migrations|prisma/migrations|drizzle|flyway|liquibase)/")
        models = grep(code, r"mongoose\.Schema|new\s+Schema\(|declarative_base|DeclarativeBase|SQLModel|models\.Model\b|@Entity\b|sequelize\.define|"
                            r"Model\.init\(|gorm:\"|ActiveRecord::Base|ApplicationRecord|extends\s+Model\b|pgTable\(|Base\.metadata", limit=1) \
            or exists(r"(^|/)(schema\.prisma|schema\.sql)$") \
            or [n for n in allnames if n.endswith(".sql") and re.search(r"create\s+table", read_text(root, n, 200000), re.I)]
        if mongo_only:
            R.set("D5", "pass" if models else "fail", [])
        else:
            R.set("D5", "pass" if models and mig else ("partial" if models or mig else "fail"),
                  [{"file": mig[0], "line": 1, "note": "migrations"}] if mig else [], "models %s, migrations %s" % ("found" if models else "missing", "found" if mig else "missing"))

        # D6 SQL injection
        sqlkw = r"(select\s[^\"'`]*\sfrom|insert\s+into|update\s+\w+\s+set|delete\s+from)"
        inj = grep(srv, r"`[^`]*\b" + sqlkw + r"[^`]*\$\{|\"\s*" + sqlkw + r"[^\"]*\"\s*\+\s*\w|'\s*" + sqlkw + r"[^']*'\s*\+\s*\w|f[\"']\s*" + sqlkw + r"[^\"']*\{|"
                   r"[\"']" + sqlkw + r"[^\"']*[\"']\s*\.format\(|[\"']" + sqlkw + r"[^\"']*%s[^\"']*[\"']\s*%\s*[\w(]|Sprintf\(\s*\"" + sqlkw +
                   r"|\$(queryRawUnsafe|executeRawUnsafe)\(|text\(\s*f[\"']|\"" + sqlkw + r"[^\"]*\$[a-zA-Z_]\w*|where\(\s*\"[^\"]*#\{", re.I)
        inj += [(f, i) for f, i in grep(srv, r"\$where") if re.search(r"\$\{|[\"'`]\s*\+|\+\s*[\"'`]|\.format\(|f[\"']", f.lines[i])]
        if mongo_only and not inj:
            R.set("D6", "pass", detail="no $where built from strings")
        else:
            R.set("D6", "fail" if inj else "pass", [ev(f, i, "NoSQL $where built from a string" if "$where" in f.lines[i] else "SQL built from a formatted string") for f, i in inj],
                  "%d query string(s) built from input" % len(inj))
    else:
        for cid in ("D1", "D2", "D3", "D4", "D5", "D6"):
            R.set(cid, "n/a", detail="no database found")

    # ---------- Security only
    if web:
        wild = grep(srv, r"origin\s*:\s*[\"'`]\*[\"'`]|origin\s*:\s*true|allow_origins\s*=\s*\[\s*[\"']\*[\"']|Access-Control-Allow-Origin[\"']?\s*[,:]\s*[\"']\*|"
                         r"CORS_ALLOW_ALL_ORIGINS\s*=\s*True|CORS_ORIGIN_ALLOW_ALL\s*=\s*True|@CrossOrigin\(\s*\)|@CrossOrigin\(\s*(origins\s*=\s*)?\"\*\"|"
                         r"\bcors\(\s*\)|AllowAllOrigins\s*[:=]\s*true|AllowOrigins\s*:\s*\[\]string\{\s*\"\*\"|origins\s*=\s*[\"']\*[\"']|CORS\(\s*app\s*\)")
        cred = grep(srv, r"credentials\s*:\s*true|allow_credentials\s*=\s*True|CORS_ALLOW_CREDENTIALS\s*=\s*True|AllowCredentials\s*:\s*true|supports_credentials\s*=\s*True", limit=1)
        R.set("X1", ("fail" if cred else "partial") if wild else "pass",
              [ev(f, i, "CORS allows any origin" + (" with credentials" if cred else "")) for f, i in wild])
        hd = dep(man, "flask-talisman", "secure", "django", "spring-boot-starter-security", "rails") \
            or grep(srv, r"X-Content-Type-Options|Strict-Transport-Security|SecurityMiddleware|helmet\(|helmet\.\w+\(|secureHeaders\(|Talisman\(", limit=1)
        html = exists(r"\.(html|ejs|hbs|pug|jinja2?|erb|blade\.php)$")
        R.set("X2", "pass" if hd else ("fail" if html else "partial"), [], "" if hd else ("serves HTML" if html else "API only: lower impact"))
        dbg = grep(srv, r"^\s*DEBUG\s*=\s*True\b|app\.run\(.*debug\s*=\s*True|FastAPI\(.*debug\s*=\s*True|app\.debug\s*=\s*True|APP_DEBUG\s*=\s*true")
        R.set("X4", "fail" if dbg else "pass", [ev(f, i, "debug mode switched on in code") for f, i in dbg])
    else:
        for cid in ("X1", "X2", "X4"):
            R.set(cid, "n/a", detail="no web server found")
    risky = grep(srv, r"(?<![\w.])eval\(|new\s+Function\(|child_process|\bexecSync\(\s*`[^`]*\$\{|shell\s*=\s*True|os\.system\(|os\.popen\(|"
                      r"pickle\.loads?\(|yaml\.load\((?!.*Loader\s*=\s*yaml\.(Safe|Base)Loader)|marshal\.loads|\bshell_exec\(|\bpassthru\(|"
                      r"exec\.Command\(\s*\"(sh|bash)\"\s*,\s*\"-c\"|Runtime\.getRuntime\(\)\.exec|(?<![\w.])exec\(\s*[a-z_]\w*\s*\)")
    risky = [(f, i) for f, i in risky if not re.search(r"\.exec\(\)|regex|RegExp|re\.compile|\.exec\(\s*\w+\s*\)\s*;?\s*$", f.lines[i]) or "child_process" in f.lines[i]]
    risky.sort(key=lambda x: x[0].is_script)
    R.set("X3", "pass" if not risky else ("partial" if len(risky) <= 2 else "fail"),
          [ev(f, i, "eval / shell / unsafe deserialise call (check if outside input reaches it)") for f, i in risky])

    # X5 output escaping in templates
    tpl_files = [n for n in allnames if n.endswith(TEMPLATE_EXT) and not any(p.lower() in TEST_DIRS | {"assets", "vendor"} for p in n.split("/")[:-1])]
    esc_rx = re.compile(r"autoescape\s*[:=]\s*(false|False)|\{\{\{[^}]|<%-|dangerouslySetInnerHTML|v-html=|\|\s*safe\b|mark_safe\(|\.html_safe\b|\{!!|\bMarkup\(")
    unesc = [ev(f, i, "output not HTML-escaped") for f, i in grep([f for f in files if not f.is_test], esc_rx.pattern)]
    for n in tpl_files:
        for i, line in enumerate(read_text(root, n, 300000).split("\n")):
            if esc_rx.search(line):
                unesc.append({"file": n, "line": i + 1, "note": "template prints a value without escaping"})
    if web or tpl_files or [f for f in files if f.is_client]:
        R.set("X5", tiered(len(unesc), 2), unesc, "%d unescaped output(s)" % len(unesc))
    else:
        R.set("X5", "n/a", detail="no HTML output")

    # X6 CSRF on cookie-session apps that serve HTML forms
    cookie_sess = dep(man, "express-session", "cookie-session", "flask-login", "passport") or "Django" in frameworks or "Rails" in frameworks
    html_out = bool(tpl_files) or bool(grep(srv, r"res\.render\(|render_template\(|TemplateResponse\(", limit=1))
    if cookie_sess and html_out and write_routes:
        cs = "Django" in frameworks or "Rails" in frameworks or grep(srv, r"csrf\(|csurf|doubleCsrf|csrfSync|lusca|CSRFProtect|CsrfViewMiddleware|protect_from_forgery|sameSite\s*:\s*[\"'](strict|lax)", re.I, limit=1)
        R.set("X6", "pass" if cs else "fail", [] if cs else [ev(*write_routes[0], "form route on cookie sessions with no CSRF protection")])
    else:
        R.set("X6", "n/a", detail="no cookie-session HTML forms")

    # X7 open redirects / X8 user-controlled outbound URLs
    def from_input(f, i, arg_rx):
        line = f.lines[i]
        if re.search(USER_INPUT, line):
            return True
        m = re.search(arg_rx, line)
        if m and m.group(1):
            var = m.group(1)
            for j in range(max(0, i - 8), i):
                if re.search(r"\b%s\s*=[^=]" % re.escape(var), f.lines[j]) and re.search(USER_INPUT, f.lines[j]):
                    return True
        return False
    redir = [(f, i) for f, i in grep(srv, r"\bredirect\(|redirect_to\b|RedirectResponse\(")
             if from_input(f, i, r"redirect(?:_to)?\(?\s*(?:url\s*=\s*)?([A-Za-z_]\w*)\s*[,)]?")]
    R.set("X7", "fail" if redir else ("pass" if web else "n/a"), [ev(f, i, "redirect target taken from the request") for f, i in redir])
    out_rx = r"\b(needle|axios|got|request|superagent|requests|httpx|urllib\.request|http|https)\.(get|post|put|request|urlopen)\(|(?<![\w.])fetch\(|\burlopen\("
    ssrf = [(f, i) for f, i in grep(srv, out_rx) if from_input(f, i, r"(?:\.(?:get|post|put|request|urlopen)|fetch|urlopen)\(\s*([A-Za-z_]\w*)\s*[,)]")]
    R.set("X8", "fail" if ssrf else ("pass" if web else "n/a"), [ev(f, i, "outbound request URL built from request input") for f, i in ssrf])

    # X9 catastrophic regex (nested quantifiers)
    redos = [(f, i) for f, i in grep([f for f in files if not f.is_test], r"\((?:[^()\\]|\\.)*[+*]\)[+*{]")
             if re.search(r"RegExp\(|re\.(compile|match|search|fullmatch|findall|sub)\(|=\s*/|\(\s*/|regexp\.|Pattern\.compile|preg_", f.lines[i])]
    R.set("X9", "pass" if not redos else ("partial" if len(redos) == 1 else "fail"), [ev(f, i, "regex with nested quantifiers (ReDoS risk)") for f, i in redos])

    # ---------- Scalability only
    if web:
        block = []
        for f in srv:
            if f.is_script:
                continue
            if f.lang == "py":
                for i, line in enumerate(f.lines):
                    if re.match(r"\s*async\s+def\s", line):
                        a, b = indent_block(f, i, 400)
                        skip_to = -1
                        for j in range(a + 1, b + 1):
                            s = f.lines[j]
                            if j <= skip_to:
                                continue
                            if re.match(r"\s*def\s", s):  # nested sync helper: usually run in a thread
                                skip_to = indent_block(f, j, 400)[1]
                                continue
                            if re.search(r"\btime\.sleep\(|\brequests\.(get|post|put|delete|patch|head|request)\(|\burllib\.request\.urlopen\(|"
                                         r"\bsubprocess\.(run|call|check_output)\(|(?<![\w.])open\(|\.read_bytes\(|\.(upload_file|upload_fileobj|put_object|get_object|download_file|download_fileobj)\(", s) and not is_comment(s, "py") \
                                    and not re.search(r"to_thread|run_in_executor|run_in_threadpool|aiofiles", s):
                                block.append(ev(f, j, "blocking call inside async function"))
            elif f.lang == "js":
                for f2, i in grep([f], r"\b(readFileSync|writeFileSync|execSync|spawnSync|appendFileSync|readdirSync)\("):
                    if indent_of(f.lines[i]) > 0:
                        block.append(ev(f, i, "synchronous file/process call inside a function"))
        R.set("Y1", tiered(len(block), 2), block, "%d blocking call(s) in async/request code" % len(block))

        st = []
        for f, i in grep(srv, r"\bsession\(\s*\{"):
            a, b = brace_block(f, i, 20)
            if not re.search(r"\bstore\s*:", "\n".join(f.lines[a:b + 1])) and dep(man, "express-session"):
                st.append(ev(f, i, "express-session with the default in-memory store"))
        mem = grep([f for f in srv if not f.is_script], r"^(export\s+)?(const|let|var)\s+\w*(cache|sessions?|store|tokens|jobs|queue|users)\w*\s*=\s*(new\s+Map\(|\{\s*\}|\[\s*\])|"
                   r"^_?\w*(cache|sessions?|store|tokens|jobs|queue)\w*\s*(:\s*[\w\[\], ]+)?\s*=\s*(\{\s*\}|dict\(\)|\[\s*\]|defaultdict\()|"
                   r"\bsetInterval\(", re.I)
        R.set("Y2", "fail" if st else ("partial" if mem else "pass"),
              st + [ev(f, i, "in-process state or timer (lost or duplicated with 2+ servers)") for f, i in mem])
    else:
        R.set("Y1", "n/a", detail="no web server found")
        R.set("Y2", "n/a", detail="no web server found")

    calls, nto = [], []
    axios_default = grep(srv, r"axios\.create\(\s*\{[^}]*timeout|axios\.defaults\.timeout", limit=1)
    for f in [f for f in srv if not f.is_script]:
        L = f.lines
        for i, line in enumerate(L):
            if is_comment(line, f.lang):
                continue
            m = None
            if f.lang == "py":
                m = re.search(r"\brequests\.(get|post|put|delete|patch|head|request)\(|urllib\.request\.urlopen\(", line)
            elif f.lang == "js" and not f.is_client:
                m = re.search(r"(?<![\w.])fetch\(|\baxios\.(get|post|put|delete|patch|request)\(|\baxios\(", line)
                if m and "axios" in line and axios_default:
                    m = None
            elif f.lang == "go":
                m = re.search(r"\bhttp\.(Get|Post|PostForm|Head)\(|http\.DefaultClient", line)
            if not m:
                continue
            calls.append((f, i))
            a, b = brace_block(f, i, 12) if f.lang != "go" else (i, i)
            blk = "\n".join(L[a:b + 1])
            if not re.search(r"timeout|signal\s*:|AbortSignal|AbortController", blk, re.I) or f.lang == "go":
                nto.append(ev(f, i, "outbound HTTP call with no timeout"))
    if calls:
        R.set("Y3", tiered(len(nto), 2), nto, "%d of %d outbound calls without a timeout" % (len(nto), len(calls)))
    else:
        R.set("Y3", "n/a", detail="no outbound HTTP calls found")

    # ---------- judgment todo with candidate files
    route_files = sorted({f.rel for f, i in grep(srv, r"@(app|router|api|bp|blueprint)\.(get|post|put|delete|patch|route)\(|"
                                                     r"\b(app|router|server)\.(get|post|put|delete|patch|use)\(|@(Get|Post|Put|Delete|Patch)Mapping|"
                                                     r"@(Get|Post|Put|Delete|Patch)\(|Route::(get|post|put|delete)|HandleFunc\(", limit=400)})
    facts = {
        "languages": dict(langs), "primary_language": primary, "frameworks": frameworks,
        "databases": db_libs, "has_database": has_db, "web_server": web,
        "auth": {"present": auth_present, "issues_tokens": bool(signs), "session_auth": session_auth,
                 "external_provider": bool(ext_auth), "jwt": bool(jwt_libs or signs)},
        "files_scanned": len(files), "source_files": srccount, "test_files": len(tests),
        "route_files": route_files[:40], "env_files_found": len(envfiles),
        "biggest_files": [{"file": f.rel, "lines": n} for n, f in big[:5]],
    }
    return R.r, facts, round(time.time() - t0, 2)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("repo")
    ap.add_argument("--out", required=True)
    ap.add_argument("--name", help="project name for the card (default: folder name)")
    a = ap.parse_args()
    root = os.path.abspath(a.repo)
    os.makedirs(a.out, exist_ok=True)
    results, facts, secs = scan(root)
    for c in CHECKS:
        if c["kind"] == "det" and c["id"] not in results:
            results[c["id"]] = {"result": "unknown", "detail": "check did not run", "evidence": [], "evidence_total": 0}
    rc, sha = git(root, "rev-parse", "--short", "HEAD")
    rc2, br = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    out = {
        "tool": "repo-scan", "scanner_version": VERSION,
        "repo": a.name or os.path.basename(root.rstrip("/")),
        "commit": sha.strip() if rc == 0 else None, "branch": br.strip() if rc2 == 0 else None,
        "scanned_at": time.strftime("%Y-%m-%d %H:%M"), "scan_seconds": secs,
        "facts": facts, "checks": results,
        "judgment_todo": [c["id"] for c in CHECKS if c["kind"] == "judg"],
    }
    path = os.path.join(a.out, "checks.json")
    with open(path, "w") as fh:
        json.dump(out, fh, indent=1)
    counts = Counter(v["result"] for v in results.values())
    print("repo-scan: %d files in %.1fs -> %s" % (facts["files_scanned"], secs, path))
    print("  " + "  ".join("%s=%d" % (k, counts[k]) for k in ("pass", "partial", "fail", "unknown", "n/a")))
    print("  stack: %s | %s | db: %s" % (facts["primary_language"], ", ".join(facts["frameworks"]) or "no web framework",
                                         ", ".join(facts["databases"]) or "none"))


if __name__ == "__main__":
    main()
