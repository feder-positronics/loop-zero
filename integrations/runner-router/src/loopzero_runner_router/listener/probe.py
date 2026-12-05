"""Read the remote heavy-slot lock records and held locks without taking any lock."""

import inspect


def held_flocks():
    # List granted flock locks without taking any: a probe that tried the live
    # slot locks would make a concurrent non-blocking job start see a free slot
    # as busy. Waiter lines ("->") are not holders. Key on the inode alone:
    # btrfs and overlayfs stat() devices differ from the superblock device the
    # kernel prints, and a stray inode match only makes admission stricter.
    from pathlib import Path

    inodes = set()
    for line in Path("/proc/locks").read_text().splitlines():
        parts = line.split()
        if len(parts) > 5 and parts[1] == "FLOCK":
            inodes.add(int(parts[5].rsplit(":", 1)[1]))
    return inodes


def slot_snapshot(local_slot_pattern):
    # This function is sent as standalone source to the existing runner account.
    import json
    import os
    import re
    from pathlib import Path

    def available():
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
        raise ValueError("MemAvailable is missing")

    def record(path):
        try:
            stat = path.stat()
        except FileNotFoundError:
            return None
        if stat.st_ino not in locked:
            return None
        try:
            job = json.loads(path.with_suffix(".lock.job.json").read_text())
            cost = job["cost"]
            if type(cost) not in (int, float) or not 0 < cost <= cores:
                raise ValueError("invalid slot charge")
        except (FileNotFoundError, KeyError, TypeError, ValueError):
            return {"label": None, "cores": cores, "identity": None}
        managed = job.get("kind") in ("jit-job", "jit-api-light")
        return {
            "label": job.get("label") if managed else None,
            "cores": cost,
            "identity": job.get("capacity_identity") if managed else None,
        }

    before = available()
    cores = os.cpu_count() or 1
    locked = held_flocks()
    root = Path.home() / "heavy-slot"
    local = Path.home() / ".cache/intelflo-scratch/locks"
    paths = [
        *root.glob("heavy-remote-*.lock"),
        *(root / "light-secret-free").glob("api-*.lock"),
        *(path for path in local.glob("heavy-*.lock") if re.fullmatch(local_slot_pattern, path.name)),
    ]
    slots = [row for path in paths if (row := record(path)) is not None]
    return {"memory_mib": min(before, available()), "slots": slots}


def probe_source(local_slot_pattern):
    return (
        "import json\n"
        + inspect.getsource(held_flocks)
        + inspect.getsource(slot_snapshot)
        + f"\nprint(json.dumps(slot_snapshot({local_slot_pattern!r})))\n"
    )
