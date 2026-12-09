#!/usr/bin/env python3
"""repo-scan self-test. Scans the two fixtures, checks every planted problem is
found, checks the rubric doc matches the code, and checks no secret value leaks
into any output. Writes to tests/out/ (git-ignored).

Usage: python3 tests/run_tests.py
"""
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from rubric import CHECKS  # noqa: E402

PLANTED = ["A2", "A9", "D1", "D2", "A7", "E1", "T1", "T3",  # the eight required problems
           "D6", "A6", "A5", "A4", "D3", "E7", "X1", "Y3"]  # extras listed in PLANTED.md
FAKE_SECRETS = ["AKIAIOSFODNN7EXAMPLE", "s3cr3t-Kj8#pQ2!vX9mZ"]
fails = []


def run(fx):
    out = os.path.join(HERE, "out", fx)
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    py = sys.executable
    subprocess.run([py, os.path.join(ROOT, "scripts/gstack_context.py"), "--out", out], check=True, capture_output=True)
    subprocess.run([py, os.path.join(ROOT, "scripts/scan.py"), os.path.join(HERE, "fixtures", fx), "--out", out], check=True, capture_output=True)
    shutil.copy(os.path.join(HERE, "judgments", fx + ".json"), os.path.join(out, "judgment.json"))
    subprocess.run([py, os.path.join(ROOT, "scripts/score.py"), "--out", out], check=True, capture_output=True)
    subprocess.run([py, os.path.join(ROOT, "scripts/render_card.py"), "--out", out], check=True, capture_output=True)
    return out, json.load(open(os.path.join(out, "scores.json")))


def main():
    leaky_out, leaky = run("leaky-api")
    tidy_out, tidy = run("tidy-api")

    for cid in PLANTED:
        r = leaky["checks"][cid]["result"]
        if r not in ("fail", "partial"):
            fails.append("leaky-api: planted problem %s not found (%s)" % (cid, r))
        t = tidy["checks"][cid]["result"]
        if t not in ("pass", "n/a"):
            fails.append("tidy-api: fixed problem %s still flagged (%s)" % (cid, t))
    if not (tidy["overall"] - leaky["overall"] >= 4):
        fails.append("tidy-api should score clearly higher than leaky-api")

    # T2 must not pass without test files
    if leaky["checks"]["T2"]["result"] == "pass":
        fails.append("T2 passed with zero test files")
    # AJ1: a partial answer is scored as fail
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import score
    m = score.merge_judgment({}, {"checks": {"AJ1": {"result": "partial", "evidence": [{"file": "a.py", "line": 1}]}}})
    if m["AJ1"]["result"] != "fail":
        fails.append("AJ1 partial should be scored as fail")
    # titles: failing checks use the problem title
    if leaky["checks"]["T3"]["title"] != "No CI pipeline" or tidy["checks"]["T3"]["title"] != "CI pipeline exists":
        fails.append("problem/positive titles not applied")

    doc = open(os.path.join(ROOT, "references/rubric.md")).read()
    for c in CHECKS:
        m = re.search(r"^\| %s \| [^|]+ \| (scan|judgment) \| (\d+) \|" % re.escape(c["id"]), doc, re.M)
        if not m:
            fails.append("rubric.md is missing %s" % c["id"])
        elif int(m.group(2)) != c["weight"] or (m.group(1) == "scan") != (c["kind"] == "det"):
            fails.append("rubric.md disagrees with rubric.py on %s" % c["id"])

    for out in (leaky_out, tidy_out):
        for fn in os.listdir(out):
            text = open(os.path.join(out, fn), errors="replace").read()
            for s in FAKE_SECRETS:
                if s in text:
                    fails.append("secret value leaked into %s" % os.path.join(out, fn))

    keys = ["overall", "auth", "structure", "errors", "tests", "data", "security", "scalability"]
    print("%-16s %s" % ("score", "  ".join("%-9s" % k for k in ("leaky-api", "tidy-api"))))
    for k in keys:
        a = leaky["overall"] if k == "overall" else leaky["scores"][k]["score"]
        b = tidy["overall"] if k == "overall" else tidy["scores"][k]["score"]
        print("%-16s %-9s  %-9s" % (k, a, b))
    found = sum(1 for c in PLANTED if leaky["checks"][c]["result"] in ("fail", "partial"))
    print("planted problems found in leaky-api: %d/%d" % (found, len(PLANTED)))
    if fails:
        print("\nFAILED:\n  " + "\n  ".join(fails))
        sys.exit(1)
    print("all tests passed")


if __name__ == "__main__":
    main()
