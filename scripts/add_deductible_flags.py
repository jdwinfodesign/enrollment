#!/usr/bin/env python3
"""add_deductible_flags.py  (2026-12-10; replaces the earlier two-value version)

Add a coded deductible-scope qualifier to cost entries of chosen InsurancePlans.
Also retires the earlier two-value codes (deductible-applies / deductible-waived)
and their CodeSystem wherever they appear.

Usage (run with python3 -I, from the repo's top-level folder):
  python3 -I scripts/add_deductible_flags.py IN.json OUT.json PLAN_ID [PLAN_ID ...]   # patch
  python3 -I scripts/add_deductible_flags.py IN.json - PLAN_ID [PLAN_ID ...]          # dry run, table only

Tom's bundle is built in two steps from the baseline bundle:
  1. propose_tom_plan_changes.py  BASELINE.json STEP1.json
  2. add_deductible_flags.py      STEP1.json   OUT.json coastal-hmo-bronze

Switch values (cost.qualifiers, system SCOPE_SYSTEM):
  deductible-none          deductible does not apply to this cost
  deductible-overall       the overall (plan-level) deductible applies first
  deductible-prescription  the separate prescription-drug deductible applies first

Idempotent: any existing qualifier from SCOPE_SYSTEM is replaced.
Flat-copay and preventive-care rules approved 2026-12-11 (see rules below).
"""
import json
import sys

SCOPE_SYSTEM = "urn:fictive:alderwood-demo:deductible-scope"
CODES = {
    "deductible-none": "Deductible does not apply",
    "deductible-overall": "Overall deductible applies first",
    "deductible-prescription": "Prescription-drug deductible applies first",
}
# Flat copays (rule approved 2026-12-11): waived for routine care, applied for the rest.
# A benefit in neither set is reported as UNDECIDED.
COPAY_WAIVED = {"primary-care-visit", "specialist-visit", "urgent-care",
                "behavioral-health-outpatient", "diagnostic-test", "rx-generic",
                "rx-preferred-brand", "pediatric-vision-exam",
                "pediatric-vision-hardware", "pediatric-dental"}
COPAY_APPLIES = {"emergency-room", "imaging", "outpatient-surgery-facility"}
SKIP_BENEFITS = {"overall", "prescription-drug", "visits-per-year", "days-per-year"}


def code_of(cc):
    return cc["coding"][0]["code"]


def plan_deductible(plan, benefit_code):
    """In-network deductible amount for a plan-level benefit row, or None."""
    for sc in plan["plan"][0]["specificCost"]:
        for bn in sc["benefit"]:
            if code_of(bn["type"]) != benefit_code:
                continue
            for c in bn.get("cost", []):
                if code_of(c["type"]) == "deductible" and \
                        code_of(c.get("applicability", {"coding": [{"code": "in-network"}]})) == "in-network":
                    return c["value"]["value"]
    return None


def scope_for(benefit, cost_type, app, has_rx_ded):
    """Approved rule. Returns a code, or None when the row is undecided."""
    if benefit == "preventive-care":
        # The free-preventive-care rule is an in-network one.
        return "deductible-none" if app != "out-of-network" else "deductible-overall"
    if cost_type == "copaypct":
        if benefit.startswith("rx-") and has_rx_ded:
            return "deductible-prescription"
        return "deductible-overall"
    if cost_type == "copay":
        if benefit in COPAY_WAIVED:
            return "deductible-none"
        if benefit in COPAY_APPLIES:
            return "deductible-overall"
        return None
    return None


def main(argv):
    src, dst, ids = argv[1], argv[2], argv[3:]
    with open(src, encoding="utf-8") as f:
        bundle = json.load(f)
    # Retire the earlier two-value flag (deductible-applicability) wherever it appears.
    old_system = "urn:fictive:alderwood-demo:deductible-applicability"
    bundle["entry"] = [e for e in bundle["entry"]
                       if e["resource"].get("id") != "alderwood-demo-deductible-applicability"]
    for e in bundle["entry"]:
        if e["resource"]["resourceType"] != "InsurancePlan":
            continue
        for p in e["resource"].get("plan", []):
            for sc in p.get("specificCost", []):
                for bn in sc.get("benefit", []):
                    for c in bn.get("cost", []):
                        if "qualifiers" in c:
                            c["qualifiers"] = [q for q in c["qualifiers"]
                                               if q["coding"][0]["system"] != old_system]
                            if not c["qualifiers"]:
                                del c["qualifiers"]
    plans = {e["resource"]["id"]: e["resource"] for e in bundle["entry"]
             if e["resource"]["resourceType"] == "InsurancePlan"}
    report, undecided = [], []
    for pid in ids:
        plan = plans[pid]
        overall = plan_deductible(plan, "overall")
        rx_ded = plan_deductible(plan, "prescription-drug")
        if not overall:
            report.append((pid, "-", "-", "-", "SKIPPED: overall deductible is $0 or absent"))
            continue
        for sc in plan["plan"][0]["specificCost"]:
            for bn in sc["benefit"]:
                b = code_of(bn["type"])
                if b in SKIP_BENEFITS:
                    continue
                for c in bn.get("cost", []):
                    t = code_of(c["type"])
                    app = code_of(c["applicability"]) if "applicability" in c else "-"
                    s = scope_for(b, t, app, rx_ded is not None)
                    c["qualifiers"] = [q for q in c.get("qualifiers", [])
                                       if not any(cd.get("system") == SCOPE_SYSTEM for cd in q["coding"])]
                    if s is None:
                        undecided.append((pid, b, t, app))
                        report.append((pid, b, f"{t}/{app}", "?", "UNDECIDED"))
                        if not c["qualifiers"]:
                            del c["qualifiers"]
                        continue
                    c["qualifiers"].append({"coding": [{"system": SCOPE_SYSTEM, "code": s,
                                                        "display": CODES[s]}]})
                    report.append((pid, b, f"{t}/{app}", s, ""))
    if dst != "-":
        if not any(e["resource"].get("id") == "alderwood-demo-deductible-scope" for e in bundle["entry"]):
            cs = {"resourceType": "CodeSystem", "id": "alderwood-demo-deductible-scope",
                  "url": SCOPE_SYSTEM, "version": "1.0.0", "name": "AlderwoodDemoDeductibleScope",
                  "title": "Alderwood Demo Deductible Scope Codes (fictive)", "status": "active",
                  "experimental": True, "caseSensitive": True, "content": "complete", "count": 3,
                  "description": "Which deductible gates a cost-sharing amount (switch value in "
                                 "InsurancePlan.plan.specificCost.benefit.cost.qualifiers).",
                  "concept": [{"code": k, "display": v} for k, v in CODES.items()]}
            bundle["entry"].append({"fullUrl": "CodeSystem/alderwood-demo-deductible-scope", "resource": cs,
                                    "request": {"method": "PUT", "url": "CodeSystem/alderwood-demo-deductible-scope"}})
        with open(dst, "w", encoding="utf-8") as f:
            json.dump(bundle, f, indent=2, ensure_ascii=False)
    w = max(len(r[1]) for r in report)
    for r in report:
        print(f"{r[0]:20} {r[1]:{w}} {r[2]:22} {r[3]:25} {r[4]}")
    print(f"\n{len(report)} costs, {len(undecided)} undecided")


if __name__ == "__main__":
    main(sys.argv)
