#!/usr/bin/env python3
"""add_family_and_extensions.py  (2026-12-12)

Turn the prose on a plan's 'overall' benefit into data, the way Tom's plan (coastal-hmo-bronze) has it:
  1. Family amounts. Every deductible and maxoutofpocket cost on the 'overall' and 'prescription-drug'
     rows gets an 'individual' qualifier, plus a 'family' twin at double the amount (the rule the
     prose stated: "family amounts are double"). In and out of network alike.
  2. Plan-level extensions (urn:fictive:alderwood-demo:ext:...):
       specialist-referral-required  boolean, read from the prose ("No referral required..." -> false)
       out-of-network-coverage       code: none | emergency-only | full, read from the prose
       out-of-pocket-exclusion       one per code (CodeSystem alderwood-demo-oop-exclusion)
  3. Removes the migrated prose from the 'overall' benefit's requirement.
  4. Adds CodeSystems for the exclusion and out-of-network-coverage codes.

Exclusions are NOT copied from Tom's plan. Per plan:
  premiums, balance-billing, non-covered-services   every plan (CMS's standard examples)
  preauthorization-penalty                          plan has a preauthorization requirement in its coverage.benefit
  out-of-network-cost-sharing                       plan has its own out-of-network out-of-pocket maximum
                                                    (separate limits, so out-of-network spending does not
                                                    count toward the in-network one)

Usage (python3 -I, from the repo's top-level folder):
  python3 -I scripts/add_family_and_extensions.py IN.json OUT.json PLAN_ID [PLAN_ID ...]
  python3 -I scripts/add_family_and_extensions.py IN.json -        PLAN_ID [PLAN_ID ...]   # dry run
Idempotent. Refuses a plan that already has extensions (Tom's), and stops if the prose is not what it expects.
"""
import copy
import json
import sys

EXT = "urn:fictive:alderwood-demo:ext:"
QSYS = "urn:fictive:alderwood-demo:cost-qualifier"
EXCL_SYS = "urn:fictive:alderwood-demo:oop-exclusion"
OON_SYS = "urn:fictive:alderwood-demo:oon-coverage"
EXCLUSIONS = {
    "premiums": "Premiums",
    "balance-billing": "Balance-billing charges",
    "non-covered-services": "Health care this plan does not cover",
    "preauthorization-penalty": "Benefit reduction for not obtaining preauthorization",
    "out-of-network-cost-sharing": "Out-of-network cost sharing (has its own out-of-pocket maximum)",
}
OON = {
    "none": "No out-of-network coverage",
    "emergency-only": "Out-of-network coverage for emergency services only",
    "full": "Out-of-network coverage for all covered services, at higher cost sharing",
}


def code_of(cc):
    return cc["coding"][0]["code"]


def qual(code):
    return {"coding": [{"system": QSYS, "code": code, "display": code.capitalize()}]}


def migrate(plan):
    if plan.get("extension"):
        raise SystemExit(f"{plan['id']}: already has plan-level extensions; not touched")
    cov = plan["coverage"][0]["benefit"]
    overall_b = next(b for b in cov if code_of(b["type"]) == "overall")
    prose = overall_b.get("requirement", "")
    if "family amounts are double" not in prose:
        raise SystemExit(f"{plan['id']}: overall prose lacks the 'family amounts are double' rule")
    if "No referral required" in prose:
        referral = False
    elif "Referral required" in prose:
        referral = True
    else:
        raise SystemExit(f"{plan['id']}: cannot read the referral rule from the prose")
    oon = "emergency-only" if "does not cover out-of-network care, except emergency" in prose else "full"
    has_preauth = any("Preauthorization required" in b.get("requirement", "") for b in cov)

    has_oon_max = False
    n_family = 0
    for sc in plan["plan"][0]["specificCost"]:
        if code_of(sc["category"]) not in ("overall", "prescription-drug"):
            continue
        for bn in sc["benefit"]:
            new = []
            for c in bn["cost"]:
                if code_of(c["type"]) not in ("deductible", "maxoutofpocket"):
                    new.append(c)
                    continue
                if code_of(c["applicability"]) == "out-of-network" and code_of(c["type"]) == "maxoutofpocket":
                    has_oon_max = True
                c.setdefault("qualifiers", []).append(qual("individual"))
                fam = copy.deepcopy(c)
                fam["qualifiers"] = [q for q in fam["qualifiers"] if code_of(q) != "individual"] + [qual("family")]
                fam["value"]["value"] = c["value"]["value"] * 2
                new.append(c)
                new.append((fam))
                n_family += 1
            # keep every individual entry ahead of every family entry (Tom's order)
            ind = [c for c in new if not any(code_of(q) == "family" for q in c.get("qualifiers", []))]
            fam = [c for c in new if any(code_of(q) == "family" for q in c.get("qualifiers", []))]
            bn["cost"] = ind + fam

    excl = ["premiums", "balance-billing", "non-covered-services"]
    if has_preauth:
        excl.append("preauthorization-penalty")
    if has_oon_max:
        excl.append("out-of-network-cost-sharing")
    plan["extension"] = (
        [{"url": EXT + "specialist-referral-required", "valueBoolean": referral},
         {"url": EXT + "out-of-network-coverage", "valueCode": oon}]
        + [{"url": EXT + "out-of-pocket-exclusion", "valueCode": x} for x in excl])
    del overall_b["requirement"]
    return referral, oon, excl, n_family


def codesystem(cid, url, name, title, concepts, desc):
    return {"resourceType": "CodeSystem", "id": cid, "url": url, "version": "1.0.0", "name": name,
            "title": title, "status": "active", "experimental": True, "caseSensitive": True,
            "content": "complete", "count": len(concepts), "description": desc,
            "concept": [{"code": k, "display": v} for k, v in concepts.items()]}


def main(argv):
    src, dst, ids = argv[1], argv[2], argv[3:]
    with open(src, encoding="utf-8") as f:
        bundle = json.load(f)
    plans = {e["resource"]["id"]: e["resource"] for e in bundle["entry"]
             if e["resource"]["resourceType"] == "InsurancePlan"}
    for pid in ids:
        referral, oon, excl, n = migrate(plans[pid])
        print(f"{pid:24} referral={referral!s:5} oon={oon:14} family entries added={n}  exclusions={excl}")
    if dst != "-":
        have = {e["resource"].get("id") for e in bundle["entry"]}
        for cid, url, name, title, concepts, desc in (
            ("alderwood-demo-oop-exclusion", EXCL_SYS, "AlderwoodDemoOopExclusion",
             "Alderwood Demo Out-of-Pocket Exclusion Codes (fictive)", EXCLUSIONS,
             "What is not included in a plan's out-of-pocket limit (SBC Important Questions row 5)."),
            ("alderwood-demo-oon-coverage", OON_SYS, "AlderwoodDemoOonCoverage",
             "Alderwood Demo Out-of-Network Coverage Codes (fictive)", OON,
             "How much out-of-network care a plan covers (SBC Important Questions rows 4 and 6).")):
            if cid not in have:
                bundle["entry"].append({"fullUrl": f"CodeSystem/{cid}",
                                        "resource": codesystem(cid, url, name, title, concepts, desc),
                                        "request": {"method": "PUT", "url": f"CodeSystem/{cid}"}})
        with open(dst, "w", encoding="utf-8") as f:
            json.dump(bundle, f, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main(sys.argv)
