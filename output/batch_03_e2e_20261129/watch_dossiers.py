"""Capture real consumer checkpoints and audit dossier evidence against source PDFs."""

import json
import re
import shutil
import time
from collections import Counter
from datetime import datetime, timezone

import pymupdf

from ai_agent.summarizing_agent import quote_on_page
from probe_ingestion import BATCH, IDS, OUT, ROOT, save, snapshot

CHECKPOINT = ROOT / "output/ingestion/event_state.json"
EVENT_NAME = "affected_ids_batch03_loopback.json"
TERMINAL_STATES = {"COMPLETED", "ESCALATED", "WAITING_FOR_MATERIALS"}
SOURCE_SNAPSHOTS = ROOT / "output/ai_agent"
EVIDENCE_SNAPSHOTS = OUT / "dossiers"


def check_source(app_id, dossier):
    pages = {}
    for path in sorted((BATCH / app_id).glob("*.pdf")):
        with pymupdf.open(path) as pdf:
            pages[path.name] = [page.get_text() for page in pdf]
    results = []
    for citation in dossier["evidence_map"]:
        file = citation.get("document")
        page = citation.get("page")
        quote = citation.get("quote")
        page_found = file in pages and isinstance(page, int) and 1 <= page <= len(pages[file])
        results.append({**citation, "source_page_exists": page_found,
                        "quote_matches_original": bool(page_found and quote and quote_on_page(quote, pages[file][page - 1]))})
    gpa_snippets = []
    for name in ("CommonApp.pdf", "transcript.pdf"):
        for i, page in enumerate(pages.get(name, []), start=1):
            lines = [re.sub(r"\s+", " ", line.strip()) for line in page.splitlines()]
            for j, line in enumerate(lines):
                if re.search(r"\b(unweighted|weighted|cumulative)?\s*GPA\b", line, re.IGNORECASE):
                    gpa_snippets.append({"file": name, "page": i, "source": " ".join(lines[j:j + 2])})
    save(f"dossiers/{app_id}-source-checks.json", {"app_id": app_id, "citations": results, "gpa_source_snippets": gpa_snippets,
                                                  "dossier_academic_facts": dossier["academic_profile"].get("document_facts")})
    return {"citations": len(results), "missing_source_pages": sum(not r["source_page_exists"] for r in results),
            "text_verified_quotes_missing_from_original": sum(r.get("verification_status") == "TEXT_VERIFIED" and not r["quote_matches_original"] for r in results),
            "quote_matches_original": sum(r["quote_matches_original"] for r in results)}


def sync(checkpoints, captured):
    for app_id in IDS:
        if checkpoints.get(app_id, {}).get("status") not in TERMINAL_STATES or app_id in captured:
            continue
        candidate = SOURCE_SNAPSHOTS / f"{app_id}_dossier.json"
        if not candidate.exists():
            captured[app_id] = {"snapshot": None}
            continue
        shutil.copyfile(candidate, EVIDENCE_SNAPSHOTS / candidate.name)
        payload = json.loads(candidate.read_text(encoding="utf-8"))
        run = payload["run"]
        dossier = payload.get("applicant_dossier")
        captured[app_id] = {"snapshot": candidate.name, "run_status": run["run_status"], "runtime_seconds": run.get("runtime_seconds"),
                            "validation_passed": run.get("validation", {}).get("passed"),
                            "failed_sections": run.get("validation", {}).get("failed_sections", {}),
                            "inputs": {"sent": run.get("documents_sent"), "withheld": run.get("documents_withheld")},
                            **(check_source(app_id, dossier) if dossier else {})}


def main():
    EVIDENCE_SNAPSHOTS.mkdir(exist_ok=True)
    last = None
    captured = {}
    while True:
        state = json.loads(CHECKPOINT.read_text(encoding="utf-8"))
        checkpoints = {row["app_id"]: row for row in state.values() if row["event_id"] == EVENT_NAME}
        counts = Counter(row["status"] for row in checkpoints.values())
        if state != last:
            sync(checkpoints, captured)
            save("event-state-by-applicant.json", checkpoints)
            save("agent-progress.json", {"timestamp_utc": datetime.now(timezone.utc).isoformat(), "event": EVENT_NAME,
                                         "counts": dict(counts), "not_started": len(IDS) - len(checkpoints), "applicants": captured})
            print(datetime.now(timezone.utc).isoformat(), dict(counts), "not started", len(IDS) - len(checkpoints), flush=True)
            last = state
        if sum(count for status, count in counts.items() if status in TERMINAL_STATES) == len(IDS):
            snapshot("final")
            break
        time.sleep(12)


if __name__ == "__main__":
    main()
