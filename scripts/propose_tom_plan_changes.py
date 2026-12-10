#!/usr/bin/env python3
"""
propose_tom_plan_changes.py  (proposal, 2026-11-24)

Copies the transaction Bundle and changes ONE plan (Alderwood Coastal HMO Bronze,
Tom Brennan's plan) so the store can answer all seven SBC "Important Questions".

  1. Deductible flags: cost.qualifiers on each copay / coinsurance entry
     (preventive-care = deductible-waived, every other costed service = deductible-applies).
     The values are PROPOSED.
  2. Family amounts: the overall deductible and out-of-pocket maximum get an
     "individual" qualifier, plus a new "family" entry at double the amount
     (the plan already stated "family amounts are double"). Uses the existing
     local cost-qualifier CodeSystem.
  3. Plan-level extensions replace the prose in the overall benefit's `requirement`:
       specialist-referral-required = true
       out-of-network-coverage      = emergency-only
       out-of-pocket-exclusion      = premiums, balance-billing, non-covered-services (PROPOSED)
     The prose `requirement` on the overall benefit is then removed, because the
     data now carries all three facts it stated.

Usage: python3 -I propose_tom_plan_changes.py <in-bundle> <out-bundle>
"""
import copy
import json
import sys

PLAN_ID = "coastal-hmo-bronze"
DED_SYSTEM = "urn:fictive:alderwood-demo:deductible-applicability"
QUAL_SYSTEM = "urn:fictive:alderwood-demo:cost-qualifier"
EXT = "urn:fictive:alderwood-demo:ext:"
WAIVED_CATEGORIES = {"preventive-care"}
COST_CODES = {"copay", "copaypct"}
OOP_EXCLUSIONS = ["premiums", "balance-billing", "non-covered-services"]

DED_CODESYSTEM = {
    "fullUrl": "CodeSystem/alderwood-demo-deductible-applicability",
    "resource": {
        "resourceType": "CodeSystem",
        "id": "alderwood-demo-deductible-applicability",
        "url": DED_SYSTEM,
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


def qualifier(system, code, display):
    return [{"coding": [{"system": system, "code": code, "display": display}]}]


def cost_code(cost):
    return cost["type"]["coding"][0]["code"]


def main(src, dst):
    with open(src, encoding="utf-8") as f:
        bundle = json.load(f)

    plan = next(e["resource"] for e in bundle["entry"] if e["resource"].get("id") == PLAN_ID)
    counts = {"deductible-applies": 0, "deductible-waived": 0, "family entries added": 0}

    for p in plan["plan"]:
        for sc in p["specificCost"]:
            category = sc["category"]["coding"][0]["code"]
            for benefit in sc.get("benefit", []):
                new_costs = []
                for cost in benefit.get("cost", []):
                    code = cost_code(cost)
                    if code in COST_CODES:
                        q = "deductible-waived" if category in WAIVED_CATEGORIES else "deductible-applies"
                        disp = "Deductible does not apply" if q == "deductible-waived" else "Deductible applies"
                        cost["qualifiers"] = qualifier(DED_SYSTEM, q, disp)
                        counts[q] += 1
                    elif category == "overall" and code in ("deductible", "maxoutofpocket"):
                        cost["qualifiers"] = qualifier(QUAL_SYSTEM, "individual", "Individual")
                        family = copy.deepcopy(cost)
                        family["qualifiers"] = qualifier(QUAL_SYSTEM, "family", "Family")
                        family["value"]["value"] = cost["value"]["value"] * 2
                        new_costs.append(family)
                        counts["family entries added"] += 1
                benefit.setdefault("cost", []).extend(new_costs)

    # The overall benefit's prose is replaced by the plan-level extensions below.
    for cov in plan["coverage"]:
        for benefit in cov["benefit"]:
            if benefit["type"]["coding"][0]["code"] == "overall":
                benefit.pop("requirement", None)

    plan["extension"] = (
        [
            {"url": EXT + "specialist-referral-required", "valueBoolean": True},
            {"url": EXT + "out-of-network-coverage", "valueCode": "emergency-only"},
        ]
        + [{"url": EXT + "out-of-pocket-exclusion", "valueCode": c} for c in OOP_EXCLUSIONS]
    )

    ids = {e["resource"].get("id") for e in bundle["entry"]}
    if DED_CODESYSTEM["resource"]["id"] not in ids:
        bundle["entry"].append(DED_CODESYSTEM)

    # The reserved cost-qualifier CodeSystem is now used; say so.
    for e in bundle["entry"]:
        if e["resource"].get("id") == "alderwood-demo-cost-qualifier":
            e["resource"]["description"] = (
                "Individual/family qualifiers on cost-sharing amounts. Used (proposal 2026-11-24) on the "
                "overall deductible and out-of-pocket maximum of Alderwood Coastal HMO Bronze; other plans "
                "still state individual amounts only."
            )

    with open(dst, "w", encoding="utf-8") as f:
        json.dump(bundle, f, indent=2, ensure_ascii=False)
    print(counts)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
