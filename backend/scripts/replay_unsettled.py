"""Replay settlements that exhausted their retries into the ledger.

Run from ``backend/`` with the real ``app.env`` loaded:

    python scripts/replay_unsettled.py [path-to-unsettled-log]

Every JSON line in the unsettled-usage log (``UNSETTLED_LOG_PATH``) is passed
to ``settle_usage`` under its original idempotent ``ref``, so replaying a
line that actually settled is a no-op. Lines that still cannot be applied
are written to ``<log path>.remaining`` for the next attempt; the original
log is left untouched.
"""

from __future__ import annotations

import asyncio
import json
import sys
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from core.config import settings  # noqa: E402
from db import AsyncSessionLocal  # noqa: E402
from services.credits import settle_usage  # noqa: E402


async def replay_unsettled_log(log_path: Path) -> dict[str, int]:
    """Apply every line of ``log_path``; return a lines/applied/failed summary."""
    summary = {"lines": 0, "applied": 0, "failed": 0}
    if not log_path.exists():
        return summary

    remaining: list[str] = []
    async with AsyncSessionLocal() as db:
        for line in log_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            summary["lines"] += 1
            record: dict = {}
            try:
                record = json.loads(line)
                meta = record.get("meta") or {}
                await settle_usage(
                    db,
                    uuid.UUID(str(record["user_id"])),
                    int(record["units"]),
                    str(record["ref"]),
                    meta,
                    write_zero_row=meta.get("waived") == "empty_answer",
                )
            except Exception as exc:  # keep the line for the next replay
                summary["failed"] += 1
                remaining.append(line)
                print(f"could not apply ref={record.get('ref')!r}: {exc}")
            else:
                summary["applied"] += 1

    if remaining:
        remaining_path = Path(str(log_path) + ".remaining")
        remaining_path.write_text("\n".join(remaining) + "\n", encoding="utf-8")
    return summary


async def main() -> None:
    log_path = (
        Path(sys.argv[1]) if len(sys.argv) > 1 else Path(settings.UNSETTLED_LOG_PATH)
    )
    summary = await replay_unsettled_log(log_path)
    print(
        "Replayed unsettled usage from {path}: {lines} line(s), "
        "{applied} applied, {failed} failed".format(path=log_path, **summary)
    )
    if summary["failed"]:
        print(f"Failures kept in {log_path}.remaining")


if __name__ == "__main__":
    asyncio.run(main())
