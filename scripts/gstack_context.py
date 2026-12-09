#!/usr/bin/env python3
"""Pull the judgment rules repo-scan needs out of the user's installed gstack.

repo-scan does NOT invoke /cso, /health or /review: their preambles run update
checks and telemetry prompts, ask questions, write to CLAUDE.md and ~/.gstack,
run the project's own test suite, and spawn verifier agents. A scan must stay
read-only and non-interactive. Instead this script copies a fixed list of
sections (by heading) from the user's own gstack files into
<out>/gstack-guide.md, and writes <out>/gstack.json saying what was found.

If gstack is missing, or a heading moved in a newer gstack version, it says so;
the skill then uses the short fallback questions in references/rubric.md and
the card shows "gstack not found: reduced scan".

Usage: gstack_context.py --out <dir> [--repo <repo>]
"""
import argparse
import json
import os
import re

# (file inside gstack, exact heading, stop marker or None, which judgment checks use it)
SECTIONS = [
    ("cso/sections/audit-phases.md", "#### A01: Broken Access Control", None, ["AJ1"]),
    ("cso/sections/audit-phases.md", "#### A02: Cryptographic Failures", None, ["AJ2"]),
    ("cso/sections/audit-phases.md", "#### A03: Injection", None, ["XJ1"]),
    ("cso/sections/audit-phases.md", "#### A04: Insecure Design", None, ["XJ1"]),
    ("cso/sections/audit-phases.md", "#### A07: Identification and Authentication Failures", None, ["AJ2"]),
    ("cso/sections/audit-phases.md", "#### A09: Security Logging and Monitoring Failures", None, ["EJ1"]),
    ("cso/SKILL.md", "### Phase 12: False Positive Filtering + Active Verification", "**Active Verification:**", ["AJ1", "AJ2", "XJ1"]),
    ("cso/SKILL.md", "## Confidence Calibration", "### Pre-emit verification gate", ["*"]),
    ("review/checklist.md", "#### SQL & Data Safety", None, ["DJ1", "DJ2", "YJ1"]),
    ("review/checklist.md", "#### Race Conditions & Concurrency", None, ["DJ2"]),
    ("review/checklist.md", "#### Async/Sync Mixing (Python-specific)", None, ["YJ1", "EJ1"]),
    ("review/checklist.md", "#### View/Frontend", None, ["DJ1"]),
    ("review/checklist.md", "#### Completeness Gaps", None, ["TJ1", "EJ1"]),
    ("review/checklist.md", "## Suppressions — DO NOT flag these", None, ["*"]),
    ("health/SKILL.md", "## Important Rules", None, ["SJ1", "TJ1"]),
]


def find_gstack(repo):
    cands = [os.environ.get("GSTACK_DIR", ""),
             os.path.expanduser("~/.claude/skills/gstack"),
             os.path.join(repo or "", ".claude/skills/gstack")]
    for c in cands:
        if c and os.path.isfile(os.path.join(c, "cso", "SKILL.md")):
            return c
    return None


def level(h):
    return len(h) - len(h.lstrip("#"))


def extract(text, heading, stop):
    lines = text.split("\n")
    try:
        start = next(i for i, l in enumerate(lines) if l.strip() == heading)
    except StopIteration:
        return None
    lv = level(heading)
    out = [lines[start]]
    in_code = False
    for l in lines[start + 1:]:
        if l.strip().startswith("```"):
            in_code = not in_code
        if stop and l.strip().startswith(stop):
            break
        if not in_code and re.match(r"^#{1,%d}\s" % lv, l):
            break
        out.append(l)
    return "\n".join(out).strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--repo", default="")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    g = find_gstack(a.repo)
    info = {"found": bool(g), "version": None, "sections": [], "missing": []}
    parts = []
    if g:
        try:
            info["version"] = open(os.path.join(g, "VERSION")).read().strip()
        except OSError:
            pass
        cache = {}
        for rel, heading, stop, used_by in SECTIONS:
            p = os.path.join(g, rel)
            if rel not in cache:
                try:
                    cache[rel] = open(p, encoding="utf-8").read()
                except OSError:
                    cache[rel] = ""
            body = extract(cache[rel], heading, stop)
            if body:
                info["sections"].append({"file": rel, "heading": heading, "used_by": used_by})
                parts.append("<!-- gstack/%s :: %s :: used by %s -->\n%s" % (rel, heading, ", ".join(used_by), body))
            else:
                info["missing"].append({"file": rel, "heading": heading})
    info["mode"] = "gstack" if g and len(info["sections"]) >= len(SECTIONS) // 2 else "reduced"
    head = ("# Judgment rules from gstack %s (Garry Tan, MIT)\n\n"
            "Excerpts only. Use them as rules for the repo-scan judgment checks.\n"
            "Do NOT run their bash blocks, preambles, telemetry, AskUserQuestion steps or sub-agents,\n"
            "and do not write to CLAUDE.md or ~/.gstack. Severity labels inside them do not change\n"
            "repo-scan's pass / partial / fail scale.\n\n" % (info["version"] or "")) if g else ""
    with open(os.path.join(a.out, "gstack-guide.md"), "w") as fh:
        fh.write(head + "\n\n".join(parts) if g else "gstack not found: use the fallback questions in references/rubric.md\n")
    with open(os.path.join(a.out, "gstack.json"), "w") as fh:
        json.dump(info, fh, indent=1)
    if info["mode"] == "gstack":
        print("gstack %s found: %d rule sections -> %s" % (info["version"], len(info["sections"]),
                                                            os.path.join(a.out, "gstack-guide.md")))
        for m in info["missing"]:
            print("  missing in this gstack version: %s :: %s" % (m["file"], m["heading"]))
    else:
        print("gstack not found: reduced scan (fallback questions in references/rubric.md)")


if __name__ == "__main__":
    main()
