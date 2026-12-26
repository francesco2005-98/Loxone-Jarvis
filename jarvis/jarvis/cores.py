"""How many processor cores Jarvis may use. Not what the machine has: a container or a virtual machine may get fewer."""

from __future__ import annotations

import os
from pathlib import Path

QUOTA = Path("/sys/fs/cgroup/cpu.max")  # "200000 100000" is two cores, "max 100000" is no limit


TOPOLOGY = Path("/sys/devices/system/cpu")


def cores() -> int:
    """For work that is split into pieces of its own: every core, hyperthreads included."""
    try:
        count = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        count = os.cpu_count() or 4
    try:
        limit, period = QUOTA.read_text().split()[:2]
        if limit != "max":
            count = min(count, -(-int(limit) // int(period)))
    except (OSError, ValueError, ZeroDivisionError):
        pass
    return max(1, count)


def real_cores() -> int:
    """For one calculation that is spread over threads. Two threads on one real core only wait for each other there."""
    try:
        mine = os.sched_getaffinity(0)
        real = {(TOPOLOGY / f"cpu{number}" / "topology" / "thread_siblings_list").read_text().strip() for number in mine}
    except (AttributeError, OSError):
        return cores()
    return max(1, min(cores(), len(real)))
