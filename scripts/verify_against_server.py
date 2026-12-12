#!/usr/bin/env python3
"""
verify_against_server.py  (2026-12-12; replaces the Tom-only version)

Checks a local HAPI FHIR server against the bundle file and the committed reports, for ALL plans
and ALL employees:

  0. (only with --load) POST the bundle to the server as a transaction.
  1. Round trip, every resource: read each resource of the bundle back from the server and compare
     it with the bundle's copy (ignoring `meta`). HAPI can silently drop elements it does not accept
     (it dropped `currency` on a Quantity earlier), so any difference names the path that was lost.
  2. Lint: no empty arrays or objects (invalid FHIR JSON; HAPI drops them), and no parsed text: no InsurancePlan carries free text. Forbidden anywhere in a plan: the keys
     text, requirement, note, description, comment, and any valueString / valueMarkdown.
     Every term is a code, a boolean, a number, a Quantity or a name.
  3. Reports, every employee: for each reports/sbc-report-<patient id>.json, build the report from
     the server and compare it with the committed file (ignoring generated_at and generated_from).

Usage (from the repo's top-level folder):
  python scripts/verify_against_server.py --load scripts/hapi-fhir-transaction-bundle.json --builder scripts/build_sbc_report.py
  python scripts/verify_against_server.py --builder scripts/build_sbc_report.py        # server already loaded
  python scripts/verify_against_server.py --lint-only                                   # step 2 only, no server
  Optional: --bundle <file> (default: the --load file, else scripts/hapi-fhir-transaction-bundle.json),
            --reports <folder> (default reports), --base http://localhost:8080/fhir
Ends with ALL CHECKS PASSED, or the number of problems.
"""
import argparse
import json
import subprocess
import sys
import tempfile
import urllib.request
from collections import Counter
from pathlib import Path

HTTP_TIMEOUT = 60      # seconds per server request
BUILD_TIMEOUT = 300    # seconds per report rebuild
META_DROP = ("generated_at", "generated_from")
FORBIDDEN_KEYS = {"text", "requirement", "note", "description", "comment", "valueString", "valueMarkdown"}
problems = []


def say(ok, text):
    print(("OK       " if ok else "PROBLEM  ") + text)
    if not ok:
        problems.append(text)


def http_json(url, data=None):
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/fhir+json",
                                                         "Accept": "application/fhir+json"})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
        return json.load(resp)


def builder_source_args(base):
    return ["--base", base]


def load_bundle(base, path):
    with open(path, "rb") as f:
        data = f.read()
    result = http_json(base, data)
    statuses = Counter(e.get("response", {}).get("status", "?").split(" ")[0] for e in result.get("entry", []))
    bad = {s: n for s, n in statuses.items() if not s.startswith("2")}
    say(not bad, f"load {Path(path).name}: {dict(statuses)}")


def walk(a, b, path=""):
    out = []
    if type(a) != type(b):
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and a == b:
            return []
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


def without_meta(resource):
    r = json.loads(json.dumps(resource))
    r.pop("meta", None)
    return r


def round_trip(base, bundle):
    counts = Counter()
    print(f"         reading {len(bundle['entry'])} resources back from {base} ...", flush=True)
    for e in bundle["entry"]:
        want = e["resource"]
        rtype, rid = want["resourceType"], want["id"]
        try:
            got = http_json(f"{base}/{rtype}/{rid}")
        except Exception as exc:  # noqa: BLE001 - report and carry on
            say(False, f"{rtype}/{rid}: could not be read from the server ({exc})")
            continue
        diffs = walk(without_meta(want), without_meta(got))
        counts[rtype] += 1
        label = f"{rtype}/{rid}"
        say(not diffs, f"{label}: server copy identical to the bundle" if not diffs
            else f"{label}: server copy differs from the bundle in {len(diffs)} places")
        for path, a, b in diffs[:10]:
            print(f"           {path}: bundle {str(a)[:60]} | server {str(b)[:60]}")
    print(f"         read back {sum(counts.values())} resources: {dict(counts)}")


def find_free_text(node, path=""):
    hits = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k in FORBIDDEN_KEYS:
                hits.append(f"{path}/{k}")
            hits += find_free_text(v, f"{path}/{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            hits += find_free_text(v, f"{path}[{i}]")
    return hits


def find_empty(node, path=""):
    """Empty arrays and objects are not valid FHIR JSON; HAPI accepts them and silently drops them."""
    hits = []
    if isinstance(node, dict):
        for k, v in node.items():
            if v == [] or v == {}:
                hits.append(f"{path}/{k}")
            hits += find_empty(v, f"{path}/{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            hits += find_empty(v, f"{path}[{i}]")
    return hits


def lint(bundle):
    for e in bundle["entry"]:
        r = e["resource"]
        if r["resourceType"] != "InsurancePlan":
            continue
        hits = find_free_text(r)
        say(not hits, f"InsurancePlan/{r['id']}: no free text" if not hits
            else f"InsurancePlan/{r['id']}: free text at {hits[:5]}")
        empty = find_empty(r)
        say(not empty, f"InsurancePlan/{r['id']}: no empty arrays or objects" if not empty
            else f"InsurancePlan/{r['id']}: empty arrays/objects (invalid FHIR JSON) at {empty[:5]}")


def strip(report):
    report = json.loads(json.dumps(report))
    for k in META_DROP:
        report["_report_meta"].pop(k, None)
    return report


def compare_reports(base, builder, reports_dir):
    files = sorted(Path(reports_dir).glob("sbc-report-*.json"))
    say(bool(files), f"{len(files)} committed reports found in {reports_dir}")
    for f in files:
        pid = f.stem[len("sbc-report-"):]
        print(f"         rebuilding {pid} from the server ...", flush=True)
        with tempfile.TemporaryDirectory() as tmp:
            cmd = [sys.executable, "-I", builder] + builder_source_args(base) + ["--only", pid, "--out", tmp]
            try:
                run = subprocess.run(cmd, capture_output=True, text=True, timeout=BUILD_TIMEOUT)
            except subprocess.TimeoutExpired:
                say(False, f"{pid}: report-builder did not finish within {BUILD_TIMEOUT} seconds")
                continue
            if run.returncode != 0:
                say(False, f"{pid}: report-builder failed: {run.stderr.strip()[-200:]}")
                continue
            got = json.load(open(Path(tmp) / f.name, encoding="utf-8"))
        want = json.load(open(f, encoding="utf-8"))
        diffs = walk(strip(want), strip(got))
        say(not diffs, f"{pid}: report from the server is identical to {f.name}" if not diffs
            else f"{pid}: report from the server differs from {f.name} in {len(diffs)} places")
        for path, a, b in diffs[:10]:
            print(f"           {path}: committed {str(a)[:60]} | server {str(b)[:60]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8080/fhir")
    ap.add_argument("--load", help="bundle file to load into the server first")
    ap.add_argument("--bundle", help="bundle file the server must match (default: --load file)")
    ap.add_argument("--reports", default="reports", help="folder of committed sbc-report-*.json")
    ap.add_argument("--builder", help="path to build_sbc_report.py")
    ap.add_argument("--lint-only", action="store_true", help="only check the bundle for free text")
    args = ap.parse_args()
    bundle_path = args.bundle or args.load or "scripts/hapi-fhir-transaction-bundle.json"
    with open(bundle_path, encoding="utf-8") as f:
        bundle = json.load(f)
    lint(bundle)
    if not args.lint_only:
        if not args.builder:
            ap.error("--builder is required unless --lint-only")
        if args.load:
            load_bundle(args.base, args.load)
        round_trip(args.base, bundle)
        compare_reports(args.base, args.builder, args.reports)
    print("\nALL CHECKS PASSED" if not problems else f"\n{len(problems)} PROBLEM(S)")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
