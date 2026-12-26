"""Reject growth above an area's line cap. Compare the working tree with BASE."""

import io
import os
import stat
import subprocess
import sys
from collections import Counter
from pathlib import Path

# Name, path, cap. The listener has separate budgets from the rest of the router.
BUDGETS = (
    ("src", "src/loopzero", 8281),
    ("runner_router", "integrations/runner-router/src", 554),
    ("runner_router_tests", "integrations/runner-router/tests", 455),
    ("runner_router_listener", "integrations/runner-router/src/loopzero_runner_router/listener", 200),
    ("runner_router_listener_tests", "integrations/runner-router/tests/listener", 180),
    ("workflow_health", "integrations/workflow-health/src", 800),
    ("workflow_health_tests", "integrations/workflow-health/tests", 397),
    ("staffing", "integrations/staffing/src", 310),
    ("staffing_tests", "integrations/staffing/tests", 175),
    ("wait_register", "integrations/wait-register/src", 320),
    ("wait_register_tests", "integrations/wait-register/tests", 230),
    ("code_health", "integrations/code-health/src", 330),
    ("code_health_tests", "integrations/code-health/tests", 200),
    ("tests", "tests", 13828),
    ("core_docs", "core", 1500),
    ("delegation_doc", "docs/DELEGATION.md", 660),
)


def area(path):
    for name, root, _ in BUDGETS:
        if path != root and not path.startswith(root + "/"):
            continue
        if name == "runner_router" and "/listener/" in path:
            continue
        if name == "runner_router_tests" and "/tests/listener/" in path:
            continue
        if path.endswith(".md" if name in {"core_docs", "delegation_doc"} else ".py"):
            return name
    return None


def lines(data):
    return data.count(b"\n") + int(bool(data) and not data.endswith(b"\n"))


def git(*args, data=None):
    return subprocess.check_output(["git", *args], input=data)


def count_base(base, paths):
    blobs = []
    for entry in git("ls-tree", "-rz", base, "--", *paths).split(b"\0"):
        if entry.startswith(b"100"):
            info, path = entry.split(b"\t", 1)
            if name := area(os.fsdecode(path)):
                blobs.append((name, info.split()[2]))
    # Only send object IDs, since paths can contain newlines. Git can report
    # a missing object in the response even when the process exits successfully.
    batch = io.BytesIO(git("cat-file", "--batch", data=b"".join(oid + b"\n" for _, oid in blobs)))
    counts = Counter()
    for name, oid in blobs:
        actual, kind, size = batch.readline().split()
        body = batch.read(int(size))
        if actual != oid or kind != b"blob" or len(body) != int(size) or batch.read(1) != b"\n":
            raise ValueError(f"invalid Git batch response for {oid!r}")
        counts[name] += lines(body)
    return counts


def count_tree(paths):
    counts = Counter()
    for raw in git("ls-files", "-zco", "--exclude-standard", "--", *paths).split(b"\0"):
        path = Path(os.fsdecode(raw))
        if name := area(str(path)):
            try:
                mode = path.lstat().st_mode
            except FileNotFoundError:
                continue  # Unstaged deletion.
            if stat.S_ISREG(mode):
                counts[name] += lines(path.read_bytes())
    return counts


def main():
    base = sys.argv[1] if len(sys.argv) > 1 else git("merge-base", "HEAD", "origin/main").strip().decode()
    paths = [root for _, root, _ in BUDGETS]
    before, current = count_base(base, paths), count_tree(paths)
    failed = False
    for name, _, cap in BUDGETS:
        now, was = current[name], before[name]
        print(f"{name}={now} (base {was}, delta {now - was}, cap {cap}, headroom {cap - now})")
        if now > cap and now > was:
            failed = True
    if failed:
        print("size budget: FAIL (over cap and grew against base)")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
