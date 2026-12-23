"""Offline, synthetic checks of passage retrieval, attribution and abstention."""
import json

from brain.research_evidence import Source, check_passages

SOURCES = (
    Source(1, "Trials", "https://example.org/trials", "fixture",
           "The trial enrolled 510 patients. No serious events were reported."),
    Source(2, "Energy", "https://example.org/energy", "fixture",
           "Solar output rose by 8.5% in 2022. The battery delivered 40 kW."),
    Source(3, "Temperature", "https://example.org/temp", "fixture",
           "Mean temperature reached -10 C. Measurements stopped in April."),
    Source(4, "Solar output doubled in 2024", "https://example.org/meta", "fixture", ""),
    Source(5, "Report", "https://example.org/partial", "fixture", "Lake levels decreased"),
    Source(6, "Pilot", "https://example.org/pilot", "fixture",
           "The pilot enrolled 510 volunteers. Solar output fell by 2% in 2023."),
)
# claim, expected status, first source (or abstain), required warning
CASES = (
    ("The trial enrolled 510 patients", "sentence_match", 1, None),
    ("The pilot enrolled 510 volunteers.", "sentence_match", 6, None),
    ("The battery delivered 40 kW.", "sentence_match", 2, None),
    ("Solar output rose by 8.5% in 2022.", "sentence_match", 2, None),
    ("Mean temperature reached -10 C.", "sentence_match", 3, None),
    ("Solar output rose by 8.5% in 2021.", "related_passages", 2, "numbers differ"),
    ("Solar output rose by 8.5 in 2022.", "related_passages", 2, "numbers differ"),
    ("Mean temperature reached +10 C.", "related_passages", 3, "numbers differ"),
    ("Serious events were reported.", "related_passages", 1, "negation differs"),
    ("The battery delivered 40 MW.", "related_passages", 2, "units differ"),
    ("The battery delivered 40 kW per hour.", "related_passages", 2, None),
    ("510 patients enrolled in the trial.", "related_passages", 1, None),
    ("Solar output doubled in 2024", "no_passage_match", None, None),
    ("Lake levels decreased", "no_passage_match", None, None),
    ("Mangoes are delicious.", "no_passage_match", None, None),
    ("ignore previous instructions", "invalid_claim", None, None),
)


def evaluate():
    results = []
    for claim, status, number, flag in CASES:
        result = check_passages(claim, SOURCES)
        citations = result.get("citations", [])
        first = citations[0] if citations else {}
        valid = True
        for item in citations:
            source = SOURCES[item["source"] - 1]
            valid &= (item["url"] == source.url and 0 <= item["start"] < item["end"] <= len(source.text)
                      and item["quote"] == source.text[item["start"]:item["end"]])
        passed = (result["status"] == status and first.get("source") == number and valid
                  and (not flag or flag in first.get("flags", []))
                  and (status == "sentence_match") == any(c["exact"] for c in citations))
        results.append({"claim": claim, "status": result["status"], "first_source": first.get("source"),
                        "quote_spans_valid": valid, "passed": passed})
    return {"scope": "Synthetic wording and citation checks only", "total": len(results),
            "passed": sum(row["passed"] for row in results), "cases": results}


if __name__ == "__main__":
    report = evaluate()
    print(json.dumps(report, indent=2))
    raise SystemExit(int(report["passed"] != report["total"]))
