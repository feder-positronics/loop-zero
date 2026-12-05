"""Host-local commitments shared by the independent JIT managers."""

import fcntl
import json
import os
import tempfile
from pathlib import Path

from ..capacity import Fit
from . import decide, usage


def _active(directory):
    for path in directory.glob("listener-*"):
        with path.open() as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield json.load(stream)
            else:
                path.unlink()


def reserve(directory, path, host, lane, identity, snapshot, aliases, background):
    """Return a verdict and, if admitted, an open lease file the caller must close."""
    if not identity:
        raise ValueError("a listener lease needs its capacity identity")
    directory.mkdir(mode=0o700, exist_ok=True)
    if directory.stat().st_uid != os.getuid():
        raise PermissionError(f"{directory} is not owned by this account")
    directory.chmod(0o700)
    with (directory / "admission.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            active = list(_active(directory))
        except (OSError, ValueError):
            verdict = Fit(True, "usage-unavailable")
        else:
            verdict = decide(
                path, host, lane,
                lambda config: usage(config, snapshot(), active, aliases, background),
            )
        if not verdict.fits:
            return verdict, None
        fd, name = tempfile.mkstemp(dir=directory, prefix="listener-")
        lease = os.fdopen(fd, "w")
        try:
            fcntl.flock(lease, fcntl.LOCK_EX)
            json.dump((lane, identity), lease)
            lease.flush()
        except BaseException:
            lease.close()
            Path(name).unlink()
            raise
        return verdict, lease
