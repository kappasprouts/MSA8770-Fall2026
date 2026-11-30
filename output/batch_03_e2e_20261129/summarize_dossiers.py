"""Turn the evidence monitor's checkpoints into a reviewable applicant ledger."""

import csv
import json
import re
import statistics
from collections import Counter
from decimal import Decimal
from pathlib import Path

OUT = Path(__file__).resolve().parent


def issue_types(result):
    categories = set()
    for section_errors in result.get("failed_sections", {}).values():
        for error in section_errors:
            if "which was not provided" in error:
                categories.add("unknown citation file or page")
            elif "quote" in error and "is not on" in error:
                categories.add("citation quote missing from stated page")
            elif "Restricted applicant data" in error or "Personal statement text" in error:
                categories.add("restricted output")
            elif error.startswith("Model call failed:"):
                categories.add("model service failure")
            else:
                categories.add("other validation finding")
    return sorted(categories)


def compare_gpa(app_id):
    source_check = OUT / "dossiers" / f"{app_id}-source-checks.json"
    checked = {"gpa_fields_compared": 0, "gpa_numeric_mismatches": 0}
    sources = json.loads(source_check.read_text(encoding="utf-8")) if source_check.exists() else {}
    facts = sources.get("dossier_academic_facts") or {}
    for weighted in ("unweighted", "weighted"):
        key = f"{weighted}_gpa"
        label = f"{weighted} GPA"
        value = facts.get(key)
        candidates = set()
        for row in sources.get("gpa_source_snippets", []):
            match = re.fullmatch(rf"{label}\s+([0-9]+(?:\.[0-9]+)?)", row["source"], re.IGNORECASE)
            if match:
                candidates.add(Decimal(match[1]))
        source = candidates.pop() if len(candidates) == 1 else None
        checked[key] = value
        checked[f"source_{key}"] = str(source) if source is not None else None
        if source is not None:
            checked["gpa_fields_compared"] += 1
            checked["gpa_numeric_mismatches"] += int(not isinstance(value, (int, float)) or Decimal(str(value)) != source)
    return checked


def main():
    checkpoints = json.loads((OUT / "event-state-by-applicant.json").read_text(encoding="utf-8"))
    results = json.loads((OUT / "agent-progress.json").read_text(encoding="utf-8"))
    rows = []
    for i in range(21, 41):
        app_id = f"APP_{i:03}"
        checkpoint = checkpoints.get(app_id, {})
        result = results["applicants"].get(app_id, {})
        rows.append({
            "applicant": app_id, "checkpoint": checkpoint.get("status", "NOT_STARTED"),
            "consumer_attempts": checkpoint.get("attempts", 0), "agent_status": result.get("run_status"),
            "validation_passed": result.get("validation_passed"), "seconds": result.get("runtime_seconds"),
            "citations": result.get("citations"), "quote_matches_original": result.get("quote_matches_original"),
            "missing_source_pages": result.get("missing_source_pages"),
            "text_verified_quotes_missing_from_original": result.get("text_verified_quotes_missing_from_original"),
            "failed_sections": ", ".join(result.get("failed_sections", {})),
            "failure_categories": ", ".join(issue_types(result)),
            "snapshot": f"dossiers/{result['snapshot']}" if result.get("snapshot") else "",
            **compare_gpa(app_id),
        })
    with (OUT / "applicant-results.csv").open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    counts = dict(Counter(row["checkpoint"] for row in rows))
    elapsed = [float(row["seconds"]) for row in rows if row["seconds"] is not None]
    successes = [float(row["seconds"]) for row in rows if row["checkpoint"] == "COMPLETED" and row["seconds"] is not None]
    summary = {"timestamp_utc": results["timestamp_utc"], "counts": counts,
               "dossier_ready": counts.get("COMPLETED", 0), "validation_failures": sum(row["agent_status"] == "AI_VALIDATION_FAILED" for row in rows),
               "observed_runtime_seconds": sum(elapsed), "median_success_seconds": statistics.median(successes) if successes else None,
               "longest_success_seconds": max(successes, default=None), "failed_sections": dict(Counter(
                   section for entry in results["applicants"].values() for section in entry.get("failed_sections", {}))),
               "applicants_by_failure_category": dict(Counter(
                   category for entry in results["applicants"].values() for category in issue_types(entry))),
               "source_checks": {"citations": sum(row["citations"] or 0 for row in rows),
                                  "original_quote_matches": sum(row["quote_matches_original"] or 0 for row in rows),
                                  "missing_source_pages": sum(row["missing_source_pages"] or 0 for row in rows),
                                  "text_verified_quotes_missing_from_original": sum(row["text_verified_quotes_missing_from_original"] or 0 for row in rows),
                                  "gpa_fields_compared": sum(row["gpa_fields_compared"] for row in rows),
                                  "gpa_numeric_mismatches": sum(row["gpa_numeric_mismatches"] for row in rows)}}
    (OUT / "dossier-run-summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
