"""Read the host meter's append-only daily spend log."""

import json
from dataclasses import dataclass
from pathlib import Path


def valid_usd(value: object) -> bool:
    return type(value) in (int, float) and 0 <= value < float("inf")


@dataclass(frozen=True)
class SpendSource:
    path: Path
    daily_cap_usd: float


def read_spend(path: Path, day: str) -> tuple[float | None, bool]:
    latest = None, False
    try:
        with path.open("rb") as stream:
            for line in stream:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict) and record.get("day") == day:
                    cost = record.get("cost_usd")
                    latest = (cost, record.get("estimated") is True) if valid_usd(cost) else (None, False)
    except (OSError, ValueError):
        return None, False
    return latest
