"""Replay optional score feeds and benign Batch 03 exception cases in separate test databases."""

import csv
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import psycopg2
from psycopg2 import sql
from psycopg2.extras import RealDictCursor

from probe_ingestion import BATCH, OUT, ROOT, save


def connect(database):
    return psycopg2.connect(host="127.0.0.1", port=25432, dbname=database, user="postgres", connect_timeout=5)


def select(database, query, args=()):
    with connect(database) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(query, args)
        return cur.fetchall()


def environment(database, bucket):
    return dict(os.environ, POSTGRES_HOST="127.0.0.1", POSTGRES_DB=database,
                DATABASE_URL=f"postgresql://postgres:{os.environ['PGPASSWORD']}@127.0.0.1:25432/{database}?connect_timeout=5",
                MINIO_ENDPOINT="127.0.0.1:29000", MINIO_BUCKET=bucket)


def run(name, environment, *args, check=True):
    with (OUT / f"{name}.txt").open("w", encoding="utf-8") as handle:
        result = subprocess.run([sys.executable, *args], cwd=ROOT, env=environment, stdout=handle, stderr=subprocess.STDOUT)
    if check:
        result.check_returncode()
    return result.returncode


def score_probes():
    database = "rsu_batch03_supplemental"
    env = environment(database, "admissions-batch03-supplemental")
    query = "SELECT app_id, status, sat_math, sat_ebrw, superscored_sat_score, ap_test_scores, act_composite, act_english, act_math FROM applicants WHERE app_id IN ('APP_021','APP_022') ORDER BY app_id"
    before = select(database, query)
    rows = select(database, "SELECT email_address FROM applicants WHERE app_id IN ('APP_021','APP_022') ORDER BY app_id")
    with tempfile.TemporaryDirectory(dir=ROOT / "tmp", prefix="batch03-score-") as directory:
        scratch = Path(directory)
        cb = scratch / "college_board.csv"
        act = scratch / "act.csv"
        cb.write_text(f"Email,SAT_Math,SAT_EBRW,AP_Subject,AP_Score\n{rows[0]['email_address'].upper()},800,800,Physics C,5\n", encoding="utf-8")
        act.write_text(f"Student_Email,ACT_Composite,ACT_English,ACT_Math\n{rows[1]['email_address']},36,36,36\nbatch03-missing@example.invalid,33,34,32\n", encoding="utf-8")
        for label, source, filename in (("college-board", "college_board", cb), ("college-board-replay", "college_board", cb), ("act", "act", act)):
            run(f"score-{label}", env, "-m", "ingestion.run_score_ingest", "--source", source, "--file", str(filename),
                "--affected-ids", str(OUT / f"affected_ids_score_{label}.json"), "--require-postgresql", "--require-object-storage")
    after = select(database, query)
    orphans = select(database, "SELECT COUNT(*) AS count FROM orphan_test_scores")
    save("score-database-results.json", {"before": before, "after": after, "orphans": orphans,
                                        "fixture": {"SAT math": 800, "SAT EBRW": 800, "ACT composite": 36, "unmatched ACT rows": 1}})
    assert after[0]["superscored_sat_score"] == 1600 and after[1]["act_composite"] == 36
    assert orphans[0]["count"] == 1


def negative_probes():
    database = "rsu_batch03_negative"
    conn = connect("rsu_live_test")
    try:
        conn.autocommit = True
        with conn.cursor() as cursor:
            cursor.execute("SELECT 1 FROM pg_database WHERE datname=%s", (database,))
            if not cursor.fetchone():
                cursor.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
    finally:
        conn.close()
    env = environment(database, "admissions-batch03-negative")
    ids = {"APP_024", "APP_025", "APP_026"}
    with tempfile.TemporaryDirectory(dir=ROOT / "tmp", prefix="batch03-negative-") as directory:
        target = Path(directory)
        for identifier in ids:
            shutil.copytree(BATCH / identifier, target / identifier)
        (target / "APP_024" / "transcript.pdf").unlink()
        (target / "APP_026" / "transcript.pdf").write_bytes(b"Synthetic damaged document.\n" * 96)
        other = target / "APP_098"
        other.mkdir()
        shutil.copyfile(BATCH / "APP_026" / "transcript.pdf", other / "transcript.pdf")
        with next(BATCH.glob("*.csv")).open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            selected = [row for row in reader if row["App_ID"] in ids]
            fields = reader.fieldnames
        for row in selected:
            if row["App_ID"] == "APP_025":
                row["Email_Address"] = ""
        assert len(selected) == len(ids)
        with (target / "negative-fixture.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(selected)

        argv = ("-m", "ingestion.run_ingestion_check", "--input-dir", str(target), "--require-postgresql", "--require-object-storage")
        failed_report = OUT / "negative-unavailable-report.txt"
        failed_event = OUT / "affected_ids_negative_unavailable.json"
        fail_exit = run("negative-minio-unavailable", dict(env, MINIO_ENDPOINT="127.0.0.1:1"), *argv,
                        "--output", str(failed_report), "--affected-ids", str(failed_event), check=False)
        assert fail_exit == 1 and not failed_report.exists() and not failed_event.exists()
        run("negative-ingestion", env, *argv, "--output", str(OUT / "negative-ingestion-report.txt"),
            "--affected-ids", str(OUT / "affected_ids_negative.json"))
        scheduler_env = dict(env, INGESTION_INPUT_DIR=str(target), INGESTION_CONFIG_PATH=str(ROOT / "policy/ingestion_rules.yaml"),
                             INGESTION_REPORT_PATH=str(OUT / "negative-scheduler-report.txt"),
                             INGESTION_AFFECTED_IDS_PATH=str(OUT / "affected_ids_negative_scheduler.json"))
        run("negative-scheduler", scheduler_env, "-c", "import logging; logging.basicConfig(level=logging.INFO); from ingestion.scheduler import run_overnight_batch; s=run_overnight_batch(); assert s['handoff_ready'] and not s['affected_ids']")

    applicants = select(database, "SELECT app_id, status FROM applicants ORDER BY app_id")
    orphans = select(database, "SELECT detected_app_id, filename, minio_key FROM orphan_documents ORDER BY id")
    audits = select(database, "SELECT applicant_id, action, details FROM audit_logs ORDER BY id")
    save("negative-database-results.json", {"applicants": applicants, "orphans": orphans, "audit": audits,
                                             "unavailable_storage": {"exit": fail_exit, "report_published": False, "handoff_published": False}})
    assert {row["app_id"]: row["status"] for row in applicants} == {
        "APP_024": "AWAITING_MATERIALS", "APP_025": "INCOMPLETE", "APP_026": "ERROR"}
    assert len(orphans) == 1 and orphans[0]["detected_app_id"] == "APP_098"


if __name__ == "__main__":
    if sys.argv[1] == "score":
        score_probes()
    elif sys.argv[1] == "negative":
        negative_probes()
    else:
        raise SystemExit("Expected score or negative")
