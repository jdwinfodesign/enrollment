#!/usr/bin/env python3
"""
verify_against_server.py  (2026-11-25)

Checks that a local HAPI FHIR server gives the same report for Tom Brennan
as the report built from the proposed bundle file.

Steps (each prints OK / PROBLEM):
  0. (only with --load) POST a bundle file to the server as a transaction.
  1. Round trip: read InsurancePlan/coastal-hmo-bronze back from the server and
     count the new elements. HAPI can silently drop elements it doesn't accept
     (it dropped `currency` on a Quantity earlier), so a missing count means
     the server lost something.
  2. Build Tom's report from the server with the report-builder.
  3. Compare that report to the expected one (ignoring generated_at and generated_from).

Usage (from the repo's top-level folder):
  python scripts/verify_against_server.py --report reports/sbc-report-tom-brennan.json --builder scripts/build_sbc_report.py
  python scripts/verify_against_server.py --load scripts/hapi-fhir-transaction-bundle.json \
        --report reports/sbc-report-tom-brennan.json --builder scripts/build_sbc_report.py
  Optional: --base http://localhost:8080/fhir

To undo a --load, run it again with --load pointing at the original (pre-Tom) bundle,
which is the master branch's hapi-fhir-transaction-bundle.json (git show master:hapi-fhir-transaction-bundle.json).
(A PUT replaces a resource with the same id, so Tom's plan returns to its original form.)
"""
import argparse
import json
import subprocess
import sys
import tempfile
import urllib.request
from collections import Counter
from pathlib import Path

PLAN_ID = "coastal-hmo-bronze"
EXPECTED_QUALIFIERS = {
    "deductible-overall": 28,
    "deductible-none": 1,
    "deductible-prescription": 0,
    "deductible-applies": 0,
    "deductible-waived": 0,
    "individual": 2,
    "family": 2,
}
EXPECTED_EXTENSIONS = {
    "specialist-referral-required": 1,
    "out-of-network-coverage": 1,
    "out-of-pocket-exclusion": 3,
}
META_DROP = ("generated_at", "generated_from")
problems = []


def say(ok, text):
    print(("OK       " if ok else "PROBLEM  ") + text)
    if not ok:
        problems.append(text)


def http_json(url, data=None):
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/fhir+json",
                                                         "Accept": "application/fhir+json"})
    with urllib.request.urlopen(req) as resp:
        return json.load(resp)


def load_bundle(base, path):
    with open(path, "rb") as f:
        data = f.read()
    result = http_json(base, data)
    statuses = Counter(e.get("response", {}).get("status", "?").split(" ")[0] for e in result.get("entry", []))
    bad = {s: n for s, n in statuses.items() if not s.startswith("2")}
    say(not bad, f"load {Path(path).name}: {dict(statuses)}")


def round_trip(base):
    plan = http_json(f"{base}/InsurancePlan/{PLAN_ID}")
    quals = Counter()
    for p in plan.get("plan", []):
        for sc in p.get("specificCost", []):
            for b in sc.get("benefit", []):
                for c in b.get("cost", []):
                    for q in c.get("qualifiers", []):
                        quals[q["coding"][0]["code"]] += 1
    for code, want in EXPECTED_QUALIFIERS.items():
        say(quals[code] == want, f"qualifier {code}: server has {quals[code]}, expected {want}")
    exts = Counter(e["url"].rsplit(":", 1)[-1] for e in plan.get("extension", []))
    for name, want in EXPECTED_EXTENSIONS.items():
        say(exts[name] == want, f"extension {name}: server has {exts[name]}, expected {want}")
    overall = [b for cov in plan.get("coverage", []) for b in cov.get("benefit", [])
               if b["type"]["coding"][0]["code"] == "overall"]
    say(bool(overall) and "requirement" not in overall[0],
        "overall benefit no longer carries the prose requirement")


def walk(a, b, path=""):
    out = []
    if type(a) != type(b):
        return [(path, a, b)]
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a:
                out.append((f"{path}/{k}", "<absent>", b[k]))
            elif k not in b:
                out.append((f"{path}/{k}", a[k], "<absent>"))
            else:
                out += walk(a[k], b[k], f"{path}/{k}")
    elif isinstance(a, list):
        if len(a) != len(b):
            return [(path, f"list[{len(a)}]", f"list[{len(b)}]")]
        for i, (x, y) in enumerate(zip(a, b)):
            out += walk(x, y, f"{path}[{i}]")
    elif a != b:
        out.append((path, a, b))
    return out


def strip(report):
    report = json.loads(json.dumps(report))
    for k in META_DROP:
        report["_report_meta"].pop(k, None)
    return report


def build_and_compare(base, builder, expected_path):
    with tempfile.TemporaryDirectory() as tmp:
        cmd = [sys.executable, "-I", builder, "--base", base, "--only", "tom-brennan", "--out", tmp]
        run = subprocess.run(cmd, capture_output=True, text=True)
        say(run.returncode == 0, "report-builder ran against the server" +
            ("" if run.returncode == 0 else f": {run.stderr.strip()[-300:]}"))
        if run.returncode != 0:
            return
        got = json.load(open(Path(tmp) / "sbc-report-tom-brennan.json", encoding="utf-8"))
    want = json.load(open(expected_path, encoding="utf-8"))
    diffs = walk(strip(want), strip(got))
    say(not diffs, "server report is identical to the expected report" if not diffs
        else f"server report differs from the expected report in {len(diffs)} places")
    for path, a, b in diffs[:15]:
        print(f"           {path}: expected {str(a)[:70]} | server {str(b)[:70]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8080/fhir")
    ap.add_argument("--load", help="bundle file to load into the server first")
    ap.add_argument("--report", required=True, help="expected sbc-report-tom-brennan.json")
    ap.add_argument("--builder", required=True, help="path to build_sbc_report_v3.py")
    args = ap.parse_args()
    if args.load:
        load_bundle(args.base, args.load)
    round_trip(args.base)
    build_and_compare(args.base, args.builder, args.report)
    print("\nALL CHECKS PASSED" if not problems else f"\n{len(problems)} PROBLEM(S)")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
