#!/usr/bin/env python3
"""
add_deductible_flags.py  (proposal, 2026-11-24)

Copies the transaction Bundle and, for ONE plan (Alderwood Coastal HMO Bronze),
adds InsurancePlan.plan.specificCost.benefit.cost.qualifiers to each
copay / coinsurance entry saying whether the deductible applies.

  - preventive-care            -> deductible-waived   (its cost is $0)
  - every other costed service -> deductible-applies  (PROPOSED, needs approval)

Also adds the small local CodeSystem for the two codes. Nothing else changes.

Usage: python3 -I add_deductible_flags.py <in-bundle> <out-bundle>
"""
import json
import sys

PLAN_ID = "coastal-hmo-bronze"
SYSTEM = "urn:fictive:alderwood-demo:deductible-applicability"
WAIVED_CATEGORIES = {"preventive-care"}
COST_CODES = {"copay", "copaypct"}

CODESYSTEM = {
    "fullUrl": "CodeSystem/alderwood-demo-deductible-applicability",
    "resource": {
        "resourceType": "CodeSystem",
        "id": "alderwood-demo-deductible-applicability",
        "url": SYSTEM,
        "version": "1.0.0",
        "name": "AlderwoodDemoDeductibleApplicability",
        "title": "Alderwood Demo Deductible Applicability Codes (fictive)",
        "status": "active",
        "experimental": True,
        "publisher": "Fictive — enrollment/Certificate of Coverage demo project",
        "description": (
            "Local, fictive code system used as InsurancePlan.plan.specificCost.benefit.cost.qualifiers "
            "to say whether the deductible applies to a service's copay or coinsurance. Feeds the SBC "
            "'deductible applies / does not apply' text and the Important Questions row "
            "'Are there services covered before you meet your deductible?'."
        ),
        "caseSensitive": True,
        "content": "complete",
        "count": 2,
        "concept": [
            {"code": "deductible-applies", "display": "Deductible applies"},
            {"code": "deductible-waived", "display": "Deductible does not apply"},
        ],
    },
    "request": {"method": "PUT", "url": "CodeSystem/alderwood-demo-deductible-applicability"},
}


def main(src, dst):
    with open(src, encoding="utf-8") as f:
        bundle = json.load(f)

    plan = next(e["resource"] for e in bundle["entry"]
                if e["resource"].get("id") == PLAN_ID)
    tagged = {"deductible-applies": 0, "deductible-waived": 0}
    for p in plan["plan"]:
        for sc in p["specificCost"]:
            category = sc["category"]["coding"][0]["code"]
            for benefit in sc.get("benefit", []):
                for cost in benefit.get("cost", []):
                    if cost["type"]["coding"][0]["code"] not in COST_CODES:
                        continue
                    code = "deductible-waived" if category in WAIVED_CATEGORIES else "deductible-applies"
                    display = "Deductible does not apply" if code == "deductible-waived" else "Deductible applies"
                    cost["qualifiers"] = [{"coding": [{"system": SYSTEM, "code": code, "display": display}]}]
                    tagged[code] += 1

    if not any(e["resource"].get("id") == CODESYSTEM["resource"]["id"] for e in bundle["entry"]):
        bundle["entry"].append(CODESYSTEM)

    with open(dst, "w", encoding="utf-8") as f:
        json.dump(bundle, f, indent=2, ensure_ascii=False)
    print("tagged cost entries:", tagged)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
