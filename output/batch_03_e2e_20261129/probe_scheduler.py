"""Exercise the scheduled job's real subprocess launch and checkpoint recovery."""

import csv
import json
import os
import shutil
import subprocess
import sys
import time

from probe_ingestion import BATCH, OUT, ROOT, save


def main():
    # A separate code tree gives the scheduled consumer its own hard-coded checkpoint path.
    mirror = ROOT / "tmp/batch03-e2e-scheduler"
    mirror.mkdir()
    for directory in ("ai_agent", "ingestion", "storage", "policy"):
        shutil.copytree(ROOT / directory, mirror / directory, ignore=shutil.ignore_patterns("__pycache__", ".env", "*.pyc"))
    fixture = mirror / "batch_03"
    fixture.mkdir()
    app_id = "APP_021"
    shutil.copytree(BATCH / app_id, fixture / app_id)
    with next(BATCH.glob("*.csv")).open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        with (fixture / "applicants.csv").open("w", encoding="utf-8", newline="") as target:
            writer = csv.DictWriter(target, fieldnames=reader.fieldnames)
            writer.writeheader()
            writer.writerows(row for row in reader if row["App_ID"] == app_id)
    env = dict(os.environ, PYTHONPATH=str(mirror), INGESTION_INPUT_DIR=str(fixture),
               INGESTION_CONFIG_PATH=str(mirror / "policy/ingestion_rules.yaml"),
               INGESTION_REPORT_PATH=str(OUT / "scheduler-positive-report.txt"),
               INGESTION_AFFECTED_IDS_PATH=str(OUT / "affected_ids_scheduler_positive.json"))
    expression = (
        "import logging; logging.basicConfig(level=logging.INFO); "
        "from ingestion.scheduler import run_overnight_batch; "
        "s=run_overnight_batch(); assert s['handoff_ready'] and s['affected_ids']==['APP_021']"
    )
    with (OUT / "scheduler-positive.txt").open("w", encoding="utf-8") as console:
        subprocess.run([sys.executable, "-c", expression], cwd=mirror, env=env, stdout=console,
                       stderr=subprocess.STDOUT, check=True)
    checkpoint = mirror / "output/ingestion/event_state.json"
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if checkpoint.exists():
            before = json.loads(checkpoint.read_text(encoding="utf-8"))
            if list(before.values())[0]["status"] == "COMPLETED":
                break
        time.sleep(0.25)
    else:
        raise RuntimeError("Scheduled consumer did not acknowledge its handoff")
    row = next(iter(before.values()))
    assert row["app_id"] == app_id and row["attempts"] == 0
    with (OUT / "scheduler-positive-replay.txt").open("w", encoding="utf-8") as console:
        subprocess.run([sys.executable, "ingestion/event_consumer.py", str(OUT / row["event_id"])], cwd=mirror,
                       env=env, stdout=console, stderr=subprocess.STDOUT, check=True)
    after = json.loads(checkpoint.read_text(encoding="utf-8"))
    assert before == after
    save("scheduler-positive-checkpoint.json", {"checkpoint": row, "replay_unchanged": True})


if __name__ == "__main__":
    main()
