"""Exercise consumer failure and retry states without starting another model run."""

import os
from pathlib import Path

from ingestion import event_consumer as consumer
from probe_ingestion import OUT, save


def run_event(label, database, ids):
    os.environ["POSTGRES_DB"] = database
    state_path = OUT / f"checkpoint-{label}-raw.json"
    if state_path.exists():
        raise FileExistsError(state_path)
    consumer.STATE_FILE = state_path
    event = OUT / f"affected_ids_checkpoint_{label}.json"
    save(event.name, ids)
    consumer.process_event(event)
    return event, consumer.load_state()


def main():
    _, state = run_event("routing", "rsu_batch03_negative", ["APP_024", "APP_025", "APP_026", "APP_024", "APP_099"])
    routed = {value["app_id"]: value["status"] for value in state.values()}
    assert routed == {"APP_024": "WAITING_FOR_MATERIALS", "APP_025": "WAITING_FOR_MATERIALS", "APP_026": "ESCALATED", "APP_099": "ESCALATED"}
    assert all(value["attempts"] == 0 for value in state.values())

    # Simulate a failed child launch with an intentionally absent script in the evidence folder.
    consumer.AGENT = Path(OUT / "does-not-exist-agent.py")
    event, state = run_event("retry", "rsu_batch03_supplemental", ["APP_021", "APP_021"])
    history = [list(state.values())[0]]
    for _ in range(2):
        consumer.process_event(event)
        history.append(list(consumer.load_state().values())[0])
    save("checkpoint-failure-results.json", {"routing": routed, "failed_child_replay": history})
    assert [(row["status"], row["attempts"]) for row in history] == [("RETRY_PENDING", 1), ("RETRY_PENDING", 2), ("ESCALATED", 2)]


if __name__ == "__main__":
    main()
