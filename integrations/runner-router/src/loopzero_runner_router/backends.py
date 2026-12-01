"""Display labels supplied by the consumer for the built-in backends."""

from .config import Lane


def labels(lane: Lane, backend: str) -> list[str]:
    return lane.backends[backend].labels
