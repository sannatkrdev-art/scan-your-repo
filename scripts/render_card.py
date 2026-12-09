#!/usr/bin/env python3
"""Render <out>/scores.json into <out>/scorecard.html using assets/scorecard.html.
Standard library only. Shows file paths and line numbers, never source lines or
secret values (those never reach scores.json).

Usage: render_card.py --out <dir>
"""
import argparse
import html
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "..", "assets", "scorecard.html")
ORDER = ["auth", "structure", "errors", "tests", "data"]
CROSS = ["security", "scalability"]
AREA_NAME = {"auth": "Auth & secrets", "structure": "Code structure", "errors": "Errors & logs", "tests": "Tests & CI",
             "data": "Database & speed", "security": "Security", "scalability": "Scalability"}
VERDICT = {"strong": "Strong", "solid base": "Solid base", "needs work": "Needs work",
           "critical gaps": "Critical gaps", "not scored": "Not scored"}
E = html.escape


def cls(s):
    if s is None:
        return "c-na"
    return "c-high" if s >= 7 else ("c-mid" if s >= 4 else "c-low")


def cells(s):
    out = []
    for i in range(10):
        f = 0 if s is None else max(0.0, min(1.0, s - i))
        out.append('<i style="--f:%.2f"></i>' % f)
    return '<span class="cells" aria-hidden="true">%s</span>' % "".join(out)


def row(k, s, note_extra=""):
    sc = s["score"]
    if sc is None:
        return ('      <div class="row na c-na"><span class="name">%s</span><span class="num">n/a</span>%s'
                '<span class="note">Not scored: %s</span></div>' % (E(s["name"]), cells(None), E(s["not_scored"])))
    note = ""
    if note_extra:
        note = '<span class="note">%s</span>' % E(note_extra)
    return ('      <div class="row %s"><span class="name">%s</span><span class="num">%.1f</span>%s%s</div>'
            % (cls(sc), E(s["name"]), sc, cells(sc), note))


def loc(e, total):
    where = "%s:%s" % (e["file"], e["line"]) if e.get("line") else e["file"]
    if not e.get("line") and e.get("note") and len(e["note"]) <= 48:
        where += ", " + e["note"]
    more = ' <em>+%d more</em>' % (total - 1) if total > 1 else ""
    return '<span class="loc">%s%s</span>' % (E(where), more)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    o = json.load(open(os.path.join(a.out, "scores.json")))
    t = open(TEMPLATE, encoding="utf-8").read()
    caps = {c["score"]: "Capped at %s: %s" % (c["max"], c["because"]) for c in o.get("caps", [])}

    fixes = []
    for f in o["top_fixes"]:
        sev = "c-low" if f["result"] == "fail" else "c-mid"
        fixes.append('      <li class="%s"><div class="t"><b>%s</b><span class="area">%s, %s</span></div>%s'
                     '<p class="why">%s</p><p class="fix">%s</p></li>'
                     % (sev, E(f["title"]), E(AREA_NAME[f["area"]]), E(f["result"]),
                        loc(f["evidence"][0], f.get("evidence_total", 1)), E(f["why"]), E(f["fix"])))
    if not fixes:
        fixes.append('      <li class="c-high"><b>No failing checks.</b><p class="why">Nothing to fix from the rubric. Read the report for partial results.</p></li>')

    detail = []
    for key in ORDER + CROSS:
        items = [(cid, r) for cid, r in o["checks"].items() if r["area"] == key]
        detail.append("  <h3>%s</h3>\n  <ul>" % E(AREA_NAME[key]))
        for cid, r in items:
            res = r["result"]
            rc = {"n/a": "na", "not run": "na"}.get(res, res)
            ev = "; ".join("<code>%s</code> %s" % (E("%s:%s" % (e["file"], e["line"]) if e.get("line") else e["file"]), E(e.get("note", "")))
                           for e in r.get("evidence", [])[:4])
            more = r.get("evidence_total", 0) - min(4, len(r.get("evidence", [])))
            if more > 0:
                ev += "; and %d more" % more
            detail.append('    <li><code>%s</code> %s: <span class="r %s">%s</span>%s%s</li>'
                          % (cid, E(r["title"]), rc, E(res), (". " + E(r["detail"])) if r.get("detail") else "",
                             ("<br>" + ev) if ev else ""))
        detail.append("  </ul>")

    gs = o["gstack"]
    mode = ("Judgment rules from gstack %s" % gs["version"]) if gs.get("mode") == "gstack" else '<span class="warn">gstack not found: reduced scan</span>'
    mode = mode if o.get("judgment_run") else mode + "; scan checks only"
    meta = []
    if o.get("commit"):
        meta.append("commit <code>%s</code>" % E(o["commit"]))
    meta.append(E(o["scanned_at"]))
    sc = o["overall"]
    rep = {
        "REPO": E(o["repo"]),
        "META": ", ".join(meta),
        "OVERALL": "n/a" if sc is None else "%.1f" % sc,
        "OVERALL_CLASS": cls(sc),
        "VERDICT": VERDICT.get(o["overall_label"], o["overall_label"]),
        "OVERALL_NOTE": E(caps["overall"].replace("Capped at", "Overall capped at")) if "overall" in caps else "Overall, mean of the five areas",
        "AREA_ROWS": "\n".join(row(k, o["scores"][k], caps.get(k, "")) for k in ORDER),
        "CROSS_ROWS": "\n".join(row(k, o["scores"][k], caps.get(k, "")) for k in CROSS),
        "FIXES": "\n".join(fixes),
        "DISCLAIMER": "A first check by reading the code. Not a security audit, not a guarantee, no load testing.",
        "MODE": mode,
        "CREDIT": E(o["credit"]),
        "DETAIL": "\n".join(detail),
    }
    for k, v in rep.items():
        t = t.replace("{{%s}}" % k, v)
    path = os.path.join(a.out, "scorecard.html")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(t)
    print("score card -> %s" % path)


if __name__ == "__main__":
    main()
