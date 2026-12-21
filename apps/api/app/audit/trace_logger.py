import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.db.models import AgentRun


def read_events(path: Path, after: int = 0) -> list[dict]:
    if not path.is_file():
        return []
    events = []
    with path.open("rb") as stream:
        for line in stream:
            if not line.endswith(b"\n"):
                break
            event = json.loads(line)
            if event["seq"] > after:
                events.append(event)
    return events


def append(run: AgentRun, kind: str, payload: dict[str, Any]) -> dict:
    # The caller holds the PostgreSQL advisory lock for this workspace.
    path = Path(run.trace_file_path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.open("a+b") as stream:
        stream.seek(0)
        seq, complete = 0, 0
        for line in stream:
            if not line.endswith(b"\n"):
                break
            seq = json.loads(line)["seq"]
            complete += len(line)
        stream.truncate(complete)
        seq += 1
        event = {
            "event_id": str(seq),
            "run_id": str(run.id),
            "seq": seq,
            "ts": datetime.now(UTC).isoformat(),
            "type": kind,
            "payload": payload,
        }
        stream.write((json.dumps(event, ensure_ascii=False, default=str) + "\n").encode())
        stream.flush()
        os.fsync(stream.fileno())
    return event
