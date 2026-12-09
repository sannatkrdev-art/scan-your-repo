#!/usr/bin/env python3
"""repo-scan scorer. Python 3 standard library only.

Reads <out>/checks.json (from scan.py), optional <out>/judgment.json (the model's
answers to the judgment checks) and <out>/gstack.json, then computes every
score from the fixed rubric. The model never types a score: this script does.

Writes <out>/scores.json and <out>/report.md and prints the terminal card.

Usage: score.py --out <dir> [--seconds <total run seconds>]
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rubric import AREAS, BY_ID, CAPS, CHECKS, CROSS, JUDGMENT_SHARE, NO_PARTIAL, OVERALL_CAP_BY_SECURITY, VALUE, problem_title  # noqa: E402

CREDIT = "Built on gstack by Garry Tan, MIT"
DISCLAIMER = ("This is repo-scan's reading of the code: a first check, not a security audit and "
              "not a guarantee. It reads code; it cannot measure real load or capacity.")
NA_TEXT = {
    "auth": "no auth or secrets code found",
    "structure": "no source code found",
    "errors": "no source code found",
    "tests": "no source code found",
    "data": "no database found",
    "security": "nothing security-relevant found",
    "scalability": "no server or database found",
}

SECRETISH = re.compile(r"(AKIA|ASIA)[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9_-]{16,}|sk_(live|test)_[0-9a-zA-Z]{10,}|"
                       r"xox[baprs]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{20,}|r8_[A-Za-z0-9]{20,}|hf_[A-Za-z]{20,}|"
                       r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_.-]{10,}|"
                       r"(?<![\w/.-])(?=[A-Za-z0-9+_-]*\d)(?=[A-Za-z0-9+_-]*[A-Z])(?=[A-Za-z0-9+_-]*[a-z])[A-Za-z0-9+_-]{32,}(?![\w/.])")


def clean(text, n=180):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    text = SECRETISH.sub("[masked]", text)
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def load(path, default=None):
    try:
        with open(path) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def merge_judgment(checks, judg):
    """Only judgment checks are taken from the model, each with file:line evidence."""
    out = {}
    answers = (judg or {}).get("checks", {})
    for c in CHECKS:
        if c["kind"] != "judg":
            continue
        a = answers.get(c["id"])
        if not isinstance(a, dict):
            out[c["id"]] = {"result": "not run", "evidence": [], "detail": "judgment pass not run"}
            continue
        res = str(a.get("result", "")).lower().strip()
        res = {"na": "n/a", "not applicable": "n/a"}.get(res, res)
        evid = []
        for e in (a.get("evidence") or [])[:4]:
            if isinstance(e, dict) and e.get("file"):
                try:
                    line = int(e.get("line") or 0)
                except (TypeError, ValueError):
                    line = 0
                f = re.sub(r"\s+", " ", str(e["file"])).strip()[:160]
                evid.append({"file": f if not SECRETISH.search(f.split("/")[-1]) else "[masked]", "line": line, "note": clean(e.get("note", ""))})
        detail = clean(a.get("why", ""), 220)
        if res not in ("pass", "partial", "fail", "n/a"):
            res, detail = "unknown", "invalid answer"
        elif res in ("partial", "fail") and not evid:
            res, detail = "unknown", "no file:line evidence given, so not counted"
        elif res == "partial" and c["id"] in NO_PARTIAL:
            res = "fail"
            detail = (detail + " " if detail else "") + "(rubric: any open write route is a fail)"
        out[c["id"]] = {"result": res, "evidence": evid, "detail": detail,
                        "fix": clean(a.get("fix", ""), 220), "evidence_total": len(evid)}
    return out


def frac(items):
    w = sum(c["weight"] for c, r in items)
    if not w:
        return None
    return sum(c["weight"] * VALUE[r["result"]] for c, r in items) / w


def score_group(pairs):
    det = [(c, r) for c, r in pairs if c["kind"] == "det" and r["result"] in VALUE]
    jud = [(c, r) for c, r in pairs if c["kind"] == "judg" and r["result"] in VALUE]
    D, J = frac(det), frac(jud)
    if D is None and J is None:
        return None, "n/a"
    if D is not None and J is not None:
        return 10 * ((1 - JUDGMENT_SHARE) * D + JUDGMENT_SHARE * J), "full"
    if D is not None:
        return 10 * D, "deterministic only"
    return 10 * J, "judgment only"


def label(s):
    if s is None:
        return "not scored"
    if s >= 8:
        return "strong"
    if s >= 6:
        return "solid base"
    if s >= 4:
        return "needs work"
    return "critical gaps"


def bar(s, width=20):
    if s is None:
        return "·" * width
    n = int(round(s / 10 * width))
    return "█" * n + "░" * (width - n)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--seconds", type=float, default=None)
    a = ap.parse_args()
    data = load(os.path.join(a.out, "checks.json"))
    if not data:
        sys.exit("no checks.json in %s: run scan.py first" % a.out)
    judg_raw = load(os.path.join(a.out, "judgment.json"), {})
    gs = load(os.path.join(a.out, "gstack.json"), {"found": False, "mode": "reduced"})
    results = dict(data["checks"])
    results.update(merge_judgment(results, judg_raw))
    judgment_run = any(r["result"] not in ("not run",) for k, r in results.items() if BY_ID[k]["kind"] == "judg")

    pairs = [(c, results[c["id"]]) for c in CHECKS]
    scores, modes = {}, {}
    for key, _ in AREAS:
        scores[key], modes[key] = score_group([(c, r) for c, r in pairs if c["area"] == key])
    scores["security"], modes["security"] = score_group([(c, r) for c, r in pairs if "sec" in c["tags"]])
    scores["scalability"], modes["scalability"] = score_group([(c, r) for c, r in pairs if "scale" in c["tags"]])

    caps_applied = []
    capkeys = []
    if results.get("A7", {}).get("high_confidence", 0) > 0:
        capkeys.append(("A7_high", "a high-confidence secret is in the code"))
    if results.get("A9", {}).get("result") == "fail":
        capkeys.append(("A9", "roles are not checked on the server"))
    if results.get("D6", {}).get("result") == "fail":
        capkeys.append(("D6", "SQL is built from formatted strings"))
    for key, why in capkeys:
        for area, mx in CAPS[key]:
            if scores.get(area) is not None and scores[area] > mx:
                scores[area] = mx
                caps_applied.append({"score": area, "max": mx, "because": why})

    scored = [scores[k] for k, _ in AREAS if scores[k] is not None]
    overall = sum(scored) / len(scored) if scored else None
    lo, mx = OVERALL_CAP_BY_SECURITY
    if overall is not None and scores["security"] is not None and scores["security"] < lo and overall > mx:
        overall = mx
        caps_applied.append({"score": "overall", "max": mx, "because": "security is below %.0f" % lo})
    R = lambda x: None if x is None else round(x, 1)  # noqa: E731

    # findings
    findings = []
    for c, r in pairs:
        if r["result"] not in ("fail", "partial"):
            continue
        v = VALUE[r["result"]]
        impact = c["weight"] * (1 - v) * (1.5 if "sec" in c["tags"] else 1.0)
        if c["id"] == "A7" and r.get("high_confidence"):
            impact *= 2
        evid = r.get("evidence") or []
        if not evid and c["kind"] == "det":
            evid = [{"file": "whole repo", "line": 0, "note": r.get("detail") or ""}]
        findings.append({
            "id": c["id"], "area": c["area"], "check": c["title"], "result": r["result"], "kind": c["kind"],
            "title": problem_title(c["id"], r["result"], max(1, r.get("evidence_total", len(evid))), r.get("detail", ""), evid),
            "why": c["why"], "fix": r.get("fix") or c["fix"], "detail": r.get("detail", ""),
            "evidence": evid, "evidence_total": max(1, r.get("evidence_total", len(evid))),
            "impact": round(impact, 2),
        })
    findings.sort(key=lambda f: (-f["impact"], f["id"]))
    top, used = [], set()
    for f in findings:
        if f["area"] not in used and f["evidence"]:
            top.append(f)
            used.add(f["area"])
    for f in findings:
        if len(top) >= 5:
            break
        if f not in top and f["evidence"]:
            top.append(f)
    top = sorted(top, key=lambda f: (-f["impact"], f["id"]))[:5]

    names = dict(AREAS + CROSS)
    out = {
        "repo": data["repo"], "commit": data.get("commit"), "branch": data.get("branch"),
        "scanned_at": data["scanned_at"], "scan_seconds": data["scan_seconds"], "total_seconds": a.seconds,
        "facts": data["facts"], "overall": R(overall), "overall_label": label(overall),
        "scores": {k: {"name": names[k], "score": R(scores[k]), "label": label(scores[k]), "mode": modes[k],
                       "not_scored": None if scores[k] is not None else NA_TEXT[k]} for k in names},
        "caps": caps_applied, "judgment_run": judgment_run,
        "gstack": {"found": gs.get("found"), "version": gs.get("version"), "mode": gs.get("mode", "reduced")},
        "top_fixes": top, "findings": findings,
        "checks": {k: dict(v, title=(problem_title(k, v["result"], v.get("evidence_total", 0), v.get("detail", ""), v.get("evidence"))
                                     if v["result"] in ("fail", "partial") else BY_ID[k]["title"]),
                           check=BY_ID[k]["title"], area=BY_ID[k]["area"], kind=BY_ID[k]["kind"], weight=BY_ID[k]["weight"])
                   for k, v in results.items()},
        "credit": CREDIT, "disclaimer": DISCLAIMER,
    }
    with open(os.path.join(a.out, "scores.json"), "w") as fh:
        json.dump(out, fh, indent=1)
    with open(os.path.join(a.out, "report.md"), "w") as fh:
        fh.write(markdown(out))
    print(terminal(out))


def where(e):
    if e.get("line"):
        return "%s:%s" % (e["file"], e["line"])
    return e["file"] + ((", " + e["note"]) if e.get("note") and len(e["note"]) <= 48 else "")


def terminal(o):
    W = 62
    L = ["┌" + "─" * W + "┐"]

    def row(t=""):
        L.append("│ " + t[: W - 2].ljust(W - 2) + " │")
    commit = (" @ " + o["commit"]) if o.get("commit") else ""
    row("REPO-SCAN  %s%s" % (o["repo"], commit))
    row("OVERALL  %s / 10   %s" % ("—" if o["overall"] is None else "%.1f" % o["overall"], o["overall_label"]))
    row()
    for k in ["auth", "structure", "errors", "tests", "data", "security", "scalability"]:
        s = o["scores"][k]
        if k == "security":
            row("─" * (W - 2))
        val = "  —  " if s["score"] is None else "%4.1f " % s["score"]
        extra = ("  not scored: " + s["not_scored"]) if s["score"] is None else ""
        row("%-17s %s %s%s" % (s["name"], val, bar(s["score"], 18), extra))
    row()
    row("TOP FIXES")
    def wrap(text, indent="   "):
        cur = indent
        for w in text.split():
            while len(indent + w) > W - 2:  # very long path: hard-wrap
                if cur.strip():
                    row(cur)
                row(indent + w[: W - 2 - len(indent)])
                w, cur = w[W - 2 - len(indent):], indent
            if len(cur) + len(w) + 1 > W - 2:
                row(cur)
                cur = indent
            cur += w + " "
        if cur.strip():
            row(cur)
    for i, f in enumerate(o["top_fixes"], 1):
        wrap("%d. %s (%s)" % (i, f["title"], f["result"]), "")
        wrap(("at " if f["evidence"][0].get("line") else "scope: ") + where(f["evidence"][0]) + ("  +%d more" % (f["evidence_total"] - 1) if f["evidence_total"] > 1 else ""))
        wrap("Fix: " + f["fix"])
    row()
    gsl = ("gstack %s rules" % o["gstack"]["version"]) if o["gstack"]["mode"] == "gstack" else "gstack not found: reduced scan"
    row("%s | judgment %s" % (gsl, "included" if o["judgment_run"] else "not run"))
    row("A first check by reading code. Not an audit, not a guarantee.")
    row(CREDIT)
    L.append("└" + "─" * W + "┘")
    return "\n".join(L)


def markdown(o):
    m = []
    m.append("# repo-scan report: %s" % o["repo"])
    m.append("")
    m.append("Commit `%s` on `%s`, scanned %s. Stack: %s; %s; database: %s." % (
        o.get("commit") or "n/a", o.get("branch") or "n/a", o["scanned_at"], o["facts"]["primary_language"],
        ", ".join(o["facts"]["frameworks"]) or "no web framework", ", ".join(o["facts"]["databases"]) or "none"))
    m.append("")
    m.append("> " + o["disclaimer"])
    m.append("")
    m.append("## Scores")
    m.append("")
    m.append("| Area | Score | Reading | Basis |")
    m.append("|---|---|---|---|")
    m.append("| **Overall** | **%s** | %s | mean of the scored areas |" % ("—" if o["overall"] is None else o["overall"], o["overall_label"]))
    for k in ["auth", "structure", "errors", "tests", "data", "security", "scalability"]:
        s = o["scores"][k]
        m.append("| %s | %s | %s | %s |" % (s["name"], "—" if s["score"] is None else s["score"],
                                           ("not scored: " + s["not_scored"]) if s["score"] is None else s["label"], s["mode"]))
    for c in o["caps"]:
        m.append("")
        m.append("Cap: %s limited to %s because %s." % (c["score"], c["max"], c["because"]))
    m.append("")
    m.append("Scalability is read from the code only. No user or traffic numbers are estimated.")
    m.append("")
    m.append("## Top 5 fixes")
    m.append("")
    for i, f in enumerate(o["top_fixes"], 1):
        m.append("%d. **%s** (%s, %s) at `%s`  " % (i, f["title"], dict(AREAS + CROSS)[f["area"]], f["result"], where(f["evidence"][0])))
        m.append("   Why: %s  " % f["why"])
        m.append("   Fix: %s" % f["fix"])
    m.append("")
    m.append("## All checks")
    names = dict(AREAS + CROSS)
    for key in [k for k, _ in AREAS + CROSS]:
        m.append("")
        m.append("### %s" % names[key])
        m.append("")
        for cid, r in o["checks"].items():
            if r["area"] != key:
                continue
            tag = "judgment" if r["kind"] == "judg" else "scan"
            name = r["title"] if r["title"] == r["check"] else "%s (check: %s)" % (r["title"], r["check"])
            line = "- `%s` %s: **%s** (%s, weight %d)" % (cid, name, r["result"], tag, r["weight"])
            if r.get("detail"):
                line += ". " + r["detail"]
            m.append(line)
            for e in r.get("evidence", [])[:8]:
                m.append("  - `%s` %s" % (where(e), e.get("note", "")))
            more = r.get("evidence_total", 0) - min(8, len(r.get("evidence", [])))
            if more > 0:
                m.append("  - and %d more" % more)
    m.append("")
    m.append("## How this was made")
    m.append("")
    gsl = ("Judgment rules read from gstack %s (cso, review checklist, health)." % o["gstack"]["version"]) if o["gstack"]["mode"] == "gstack" \
        else "gstack not found: reduced scan. Judgment used repo-scan's short fallback questions."
    m.append("Deterministic checks by scripts/scan.py; judgment checks %s, each capped at %d%% of an area; all numbers computed by scripts/score.py from references/rubric.md. %s" % (
        "answered by the model with file:line evidence" if o["judgment_run"] else "were not run", int(JUDGMENT_SHARE * 100), gsl))
    m.append("No source lines and no secret values are printed. .env files were detected, never opened.")
    t = o.get("total_seconds")
    m.append("Scan time: %.1fs for the scanner%s." % (o["scan_seconds"], (", %.0fs for the whole run" % t) if t else ""))
    m.append("")
    m.append(o["credit"] + ".")
    m.append("")
    return "\n".join(m)


if __name__ == "__main__":
    main()
