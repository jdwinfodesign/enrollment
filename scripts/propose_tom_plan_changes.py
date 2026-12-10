#!/usr/bin/env python3
"""
propose_tom_plan_changes.py  (proposal 2026-11-24; deductible flags moved out 2026-12-10)

Copies the transaction Bundle and changes ONE plan (Alderwood Coastal HMO Bronze,
Tom Brennan's plan) so the store can answer all seven SBC "Important Questions".

  The deductible scope codes are no longer set here. Run add_deductible_flags.py
  on this script's output (see its header) to add them.

  1. Family amounts: the overall deductible and out-of-pocket maximum get an
     "individual" qualifier, plus a new "family" entry at double the amount
     (the plan already stated "family amounts are double"). Uses the existing
     local cost-qualifier CodeSystem.
  2. Plan-level extensions replace the prose in the overall benefit's `requirement`:
       specialist-referral-required = true
       out-of-network-coverage      = emergency-only
       out-of-pocket-exclusion      = premiums, balance-billing, non-covered-services (PROPOSED)
     The prose `requirement` on the overall benefit is then removed, because the
     data now carries all three facts it stated.

Usage: python3 -I scripts/propose_tom_plan_changes.py <in-bundle> <out-bundle>
"""
import copy
import json
import sys

PLAN_ID = "coastal-hmo-bronze"
QUAL_SYSTEM = "urn:fictive:alderwood-demo:cost-qualifier"
EXT = "urn:fictive:alderwood-demo:ext:"
OOP_EXCLUSIONS = ["premiums", "balance-billing", "non-covered-services"]

def qualifier(system, code, display):
    return [{"coding": [{"system": system, "code": code, "display": display}]}]


def cost_code(cost):
    return cost["type"]["coding"][0]["code"]


def main(src, dst):
    with open(src, encoding="utf-8") as f:
        bundle = json.load(f)

    plan = next(e["resource"] for e in bundle["entry"] if e["resource"].get("id") == PLAN_ID)
    counts = {"family entries added": 0}

    for p in plan["plan"]:
        for sc in p["specificCost"]:
            category = sc["category"]["coding"][0]["code"]
            for benefit in sc.get("benefit", []):
                new_costs = []
                for cost in benefit.get("cost", []):
                    code = cost_code(cost)
                    if category == "overall" and code in ("deductible", "maxoutofpocket"):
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
