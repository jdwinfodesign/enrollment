#!/usr/bin/env python3
"""convert_remaining_prose.py  (2026-12-12)

Replace the last free-text `requirement` strings on InsurancePlan.coverage.benefit with coded data.

  "Preauthorization required; benefits may be reduced by N% if not obtained."
      -> extension ext:preauthorization-required  valueBoolean true
         extension ext:preauthorization-penalty   valueQuantity N % (UCUM), the benefit reduction
  "Not covered under this plan."
      -> extension ext:covered                    valueBoolean false
         (the service row must carry no cost entries)
  "Applies before this plan begins to pay for prescription drug coverage."
      -> removed. The same fact is already data: the plan has a prescription-drug deductible row and
         its drug cost entries carry deductible-scope codes. Refused unless those codes are present.

Also (rule decided 2026-12-12): a plan with a preauthorization requirement lists
`preauthorization-penalty` among its out-of-pocket-exclusion extensions. Added where missing.

Also: InsurancePlan.type and InsurancePlan.plan[].type {"text": "PPO"} -> a coding from HL7 v3-ActCode (PPO or HMO); the text is removed.

Any other `requirement` text stops the run: nothing is guessed.
Usage (python3 -I, from the repo's top-level folder):
  python3 -I scripts/convert_remaining_prose.py IN.json OUT.json PLAN_ID [PLAN_ID ...]
  python3 -I scripts/convert_remaining_prose.py IN.json -        PLAN_ID [PLAN_ID ...]   # dry run
Idempotent.
"""
import json
import re
import sys

EXT = "urn:fictive:alderwood-demo:ext:"
SCOPE_SYS = "urn:fictive:alderwood-demo:deductible-scope"
PREAUTH = re.compile(r"^Preauthorization required; benefits may be reduced by (\d+)% if not obtained\.$")
NOT_COVERED = "Not covered under this plan."
RX_NOTE = "Applies before this plan begins to pay for prescription drug coverage."


def code_of(cc):
    return cc["coding"][0]["code"]


def spec_row(plan, code):
    return next((sc for sc in plan["plan"][0]["specificCost"] if code_of(sc["category"]) == code), None)


def has_rx_scope_codes(plan):
    for sc in plan["plan"][0]["specificCost"]:
        if code_of(sc["category"]).startswith("rx-"):
            for bn in sc["benefit"]:
                for c in bn.get("cost", []):
                    for q in c.get("qualifiers", []):
                        if q["coding"][0]["system"] == SCOPE_SYS and q["coding"][0]["code"] == "deductible-prescription":
                            return True
    return False


ACTCODE = "http://terminology.hl7.org/CodeSystem/v3-ActCode"
PLAN_TYPES = {"PPO": "preferred provider organization policy", "HMO": "health maintenance organization policy"}


def convert(plan):
    done, preauth = [], 0
    # InsurancePlan.type is a list of CodeableConcepts; InsurancePlan.plan[].type is a single one.
    for t in list(plan.get("type", [])) + [p["type"] for p in plan.get("plan", []) if "type" in p]:
        if "text" in t:
            if t["text"] not in PLAN_TYPES:
                raise SystemExit(f"{plan['id']}: unrecognised plan type text: {t['text']!r}")
            t["coding"] = [{"system": ACTCODE, "code": t["text"], "display": PLAN_TYPES[t["text"]]}]
            del t["text"]
            done.append(f"plan type: coded {t['coding'][0]['code']}")
    for bn in plan["coverage"][0]["benefit"]:
        text = bn.get("requirement")
        if text is None:
            continue
        cat = code_of(bn["type"])
        m = PREAUTH.match(text)
        if m:
            bn.setdefault("extension", []).extend([
                {"url": EXT + "preauthorization-required", "valueBoolean": True},
                {"url": EXT + "preauthorization-penalty",
                 "valueQuantity": {"value": int(m.group(1)), "unit": "%",
                                   "system": "http://unitsofmeasure.org", "code": "%"}}])
            preauth += 1
            done.append(f"{cat}: preauthorization, {m.group(1)}% reduction")
        elif text == NOT_COVERED:
            sc = spec_row(plan, cat)
            if sc and any(b.get("cost") for b in sc["benefit"]):
                raise SystemExit(f"{plan['id']}/{cat}: says not covered but has cost entries")
            bn.setdefault("extension", []).append({"url": EXT + "covered", "valueBoolean": False})
            done.append(f"{cat}: covered=false")
        elif text == RX_NOTE:
            if not has_rx_scope_codes(plan):
                raise SystemExit(f"{plan['id']}: drug deductible note, but no deductible-prescription codes to carry it")
            done.append(f"{cat}: prose dropped (already data)")
        else:
            raise SystemExit(f"{plan['id']}/{cat}: unrecognised requirement text: {text!r}")
        del bn["requirement"]
    have_preauth = any(e["url"] == EXT + "preauthorization-required"
                       for bn in plan["coverage"][0]["benefit"] for e in bn.get("extension", []))
    if have_preauth and "extension" in plan:
        if not any(e["url"] == EXT + "out-of-pocket-exclusion" and e["valueCode"] == "preauthorization-penalty"
                   for e in plan["extension"]):
            plan["extension"].append({"url": EXT + "out-of-pocket-exclusion", "valueCode": "preauthorization-penalty"})
            done.append("plan: added out-of-pocket-exclusion preauthorization-penalty")
    return done


def main(argv):
    src, dst, ids = argv[1], argv[2], argv[3:]
    with open(src, encoding="utf-8") as f:
        bundle = json.load(f)
    plans = {e["resource"]["id"]: e["resource"] for e in bundle["entry"]
             if e["resource"]["resourceType"] == "InsurancePlan"}
    for pid in ids:
        done = convert(plans[pid])
        print(f"{pid}: {len(done)} change(s)")
        for d in done:
            print("   ", d)
    if dst != "-":
        with open(dst, "w", encoding="utf-8") as f:
            json.dump(bundle, f, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main(sys.argv)
