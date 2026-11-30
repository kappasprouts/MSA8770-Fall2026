"""Reconcile terminal checkpoints, generated runs, persisted dossiers and replay behavior."""

import json
import subprocess
import sys
from collections import Counter

from probe_ingestion import IDS, OUT, ROOT, save, snapshot
from summarize_dossiers import main as summarize


def main():
    summarize()
    event = OUT / "affected_ids_batch03_loopback.json"
    live_state = ROOT / "output/ingestion/event_state.json"
    checkpoints = json.loads(live_state.read_text(encoding="utf-8"))
    rows = {row["app_id"]: row for row in checkpoints.values() if row["event_id"] == event.name}
    assert set(rows) == set(IDS)
    assert all(row["status"] in {"COMPLETED", "ESCALATED", "WAITING_FOR_MATERIALS"} for row in rows.values())

    snapshot("final-before-replay")
    with (OUT / "event-consumer-replay.txt").open("w", encoding="utf-8") as output:
        subprocess.run([sys.executable, "ingestion/event_consumer.py", str(event)], cwd=ROOT, stdout=output, stderr=subprocess.STDOUT, check=True)
    unchanged = checkpoints == json.loads(live_state.read_text(encoding="utf-8"))
    snapshot("final")
    before = json.loads((OUT / "database-final-before-replay.json").read_text(encoding="utf-8"))
    after = json.loads((OUT / "database-final.json").read_text(encoding="utf-8"))
    stored = {row["app_id"] for row in after["dossiers"]}
    ready = {app_id for app_id, row in rows.items() if row["status"] == "COMPLETED"}
    db_ready = {record["app_id"] for record in after["applicants"] if record["status"] == "DOSSIER_READY"}
    db_statuses = Counter(record["status"] for record in after["applicants"])
    run_statuses = Counter(run["run_status"] for run in after["agent_runs"])
    result = {"checkpoint_counts": dict(Counter(row["status"] for row in rows.values())), "db_applicant_statuses": dict(db_statuses),
              "db_run_statuses": dict(run_statuses), "persisted_dossiers": len(stored), "replay_unchanged_checkpoints": unchanged,
              "replay_unchanged_database": before == after, "checkpoint_and_db_dossiers_agree": ready == stored == db_ready}
    save("final-reconciliation.json", result)
    assert unchanged and before == after and ready == stored == db_ready, result


if __name__ == "__main__":
    main()
