"""Record results from the dedicated loopback ingestion API and its test database."""

import csv
import hashlib
import json
import sys
import tempfile
from pathlib import Path

import fitz
import psycopg2
import requests
from minio import Minio
from psycopg2.extras import RealDictCursor

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
BATCH = ROOT / "data/batches/batch_03"
IDS = [f"APP_{i:03}" for i in range(21, 41)]
API = "http://127.0.0.1:8000"


def save(name, body):
    (OUT / name).write_text(json.dumps(body, indent=2, default=str) + "\n", encoding="utf-8")


def request(method, path):
    response = requests.request(method, API + path, timeout=120)
    return {"method": method, "path": path, "http_status": response.status_code, "body": response.json()}


def api_probe():
    cases = [
        ("GET", "/", 200),
        ("GET", "/health", 200),
        ("GET", "/ingestion/batch/status", 200),
        ("POST", "/ingestion/batch/trigger?max_packets=1", 400),
        ("POST", "/ingestion/packet/invalid", 400),
        ("POST", "/ingestion/packet/APP_9999", 404),
        ("POST", "/ingestion/packet/APP_021", 200),
        ("POST", "/ingestion/batch/trigger", 200),
        ("GET", "/ingestion/batch/status", 200),
    ]
    evidence = []
    for method, path, expected in cases:
        actual = request(method, path)
        actual["expected_status"] = expected
        evidence.append(actual)
        save("api-ingestion-checks.json", evidence)
        assert actual["http_status"] == expected, actual
    assert evidence[2]["body"]["status"] == "NO_PREVIOUS_RUN"
    assert evidence[6]["body"]["affected_ids"] == ["APP_021"]
    batch = evidence[7]["body"]
    assert batch["status"] == "COMPLETED" and batch["handoff_ready"] and batch["hard_stop"]
    assert batch["affected_ids"] == IDS and evidence[8]["body"] == batch


def snapshot(stage):
    with psycopg2.connect(host="127.0.0.1", port=25432, dbname="rsu_live_test", user="postgres", connect_timeout=5) as connection:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            def rows(sql, values=()):
                cursor.execute(sql, values)
                return cursor.fetchall()

            applicants = rows("""SELECT app_id, status, reviewer_recommendation, final_decision,
                                          reviewer_recommended_at, documents FROM applicants
                                   WHERE app_id = ANY(%s) ORDER BY app_id""", (IDS,))
            evidence = {
                "environment": rows("SELECT version() AS postgres_version, current_database() AS database"),
                "policy": rows("SELECT extversion, (SELECT COUNT(*) FROM policy_chunks) AS chunks FROM pg_extension WHERE extname='vector'"),
                "applicants": applicants,
                "ingestion_and_review_audit": rows("SELECT applicant_id, action, actor, details, created_at FROM audit_logs WHERE applicant_id=ANY(%s) ORDER BY created_at, id", (IDS,)),
                "agent_runs": rows("SELECT * FROM dossier_generation_runs WHERE app_id=ANY(%s) ORDER BY created_at, id", (IDS,)),
                "agent_audit": rows("SELECT * FROM summary_audit_log WHERE app_id=ANY(%s) ORDER BY created_at, id", (IDS,)),
                "dossiers": rows("SELECT * FROM applicant_dossier WHERE app_id=ANY(%s) ORDER BY app_id", (IDS,)),
            }
    save(f"database-{stage}.json", evidence)
    assert [row["app_id"] for row in applicants] == IDS
    if stage != "intake":
        return
    import os
    store = Minio("127.0.0.1:29000", access_key=os.environ["MINIO_ACCESS_KEY"], secret_key=os.environ["MINIO_SECRET_KEY"], secure=False)
    bucket = "admissions-raw-docs"
    archive = {obj.object_name for obj in store.list_objects(bucket, recursive=True)}
    files = []
    for row in applicants:
        expected_names = {path.name for path in (BATCH / row["app_id"]).glob("*.pdf")}
        assert len(expected_names) == 5 and {doc["filename"] for doc in row["documents"]} == expected_names
        for doc in row["documents"]:
            source = BATCH / row["app_id"] / doc["filename"]
            raw = source.read_bytes()
            response = store.get_object(bucket, doc["minio_key"])
            try:
                stored = response.read()
            finally:
                response.close()
                response.release_conn()
            with fitz.open(stream=raw) as pdf:
                page_count = len(pdf)
            files.append({"app_id": row["app_id"], "filename": source.name, "minio_key": doc["minio_key"],
                          "size_bytes": len(raw), "pages": page_count, "sha256": hashlib.sha256(raw).hexdigest(),
                          "matches_source_bytes": stored == raw})
    actual = {item["minio_key"] for item in files}
    csv_path = next(BATCH.glob("*.csv"))
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        records = len(list(csv.DictReader(handle)))
    save("archive-integrity.json", {"source_csv": csv_path.name, "csv_records": records,
                                     "csv_sha256": hashlib.sha256(csv_path.read_bytes()).hexdigest(),
                                     "db_applicants": len(applicants), "archived_objects": len(archive),
                                     "extra_keys": sorted(archive - actual), "files": files})
    assert records == 20 and len(files) == len(actual) == len(archive) == 100
    assert archive == actual and all(file["matches_source_bytes"] for file in files)


def report_error():
    from ingestion.run_ingestion_check import run_pipeline
    from storage.storage_manager import StorageManager

    with tempfile.TemporaryDirectory(dir=ROOT / "tmp", prefix="batch03-report-error-") as working:
        work = Path(working)
        blocked_report = work / "report"
        blocked_report.mkdir()
        handoff = work / "affected_ids_report_error.json"
        try:
            run_pipeline(input_dir=str(BATCH), config_file=str(ROOT / "policy/ingestion_rules.yaml"),
                         report_file=str(blocked_report), affected_ids_file=str(handoff),
                         storage_manager=StorageManager(database_url=f"sqlite:///{work / 'data.db'}", minio_endpoint="127.0.0.1:1"),
                         applicant_ids={"APP_021"})
        except OSError as error:
            save("windows-report-error.json", {"exception": type(error).__name__, "winerror": getattr(error, "winerror", None),
                                               "report_still_a_directory": blocked_report.is_dir(),
                                               "handoff_published": handoff.exists(),
                                               "stray_temp_report": bool(list(work.glob(".report.*.tmp")))})
            assert blocked_report.is_dir() and not handoff.exists() and not list(work.glob(".report.*.tmp"))
        else:
            raise AssertionError("Expected the directory-as-report write to fail")


if __name__ == "__main__":
    if sys.argv[1] == "api":
        api_probe()
    elif sys.argv[1] == "report-error":
        report_error()
    else:
        snapshot(sys.argv[1])
