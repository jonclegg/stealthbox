"""Container memory, swap and pressure readings from Linux cgroup v2.

A container with both a RAM limit (`memory.max`) and a swap limit (`memory.swap.max`) is
meant to page idle browsers out into swap instead of killing them as soon as RAM fills.
Measuring committed memory against RAM+swap together, pinned/unswappable memory against
RAM, swap use against the swap limit, and kernel stall pressure (`memory.pressure`, PSI)
separates graceful swap use (cold browsers resting in swap, PSI near zero) from real
thrashing (active browsers fighting over RAM, PSI spiking) or exhaustion (commit or swap
near its ceiling).
"""

from __future__ import annotations

import errno
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("stealthbox.memory")

CGROUP = Path("/sys/fs/cgroup")
MEMINFO = Path("/proc/meminfo")


@dataclass(frozen=True)
class MemoryReading:
    """One snapshot of the container's memory and swap state.

    Ratios (`commit`, `ram`, `swap`, `unswappable`) are fractions of their respective
    limits (0.0 to 1.0, or higher briefly while pages move). Pressure values are Linux PSI
    percentages (0.0 to 100.0): the share of time tasks spent stalled on memory or swap.
    """

    commit: float
    ram: float
    swap: float = 0.0
    unswappable: float = 0.0
    psi_some_10: float = 0.0
    psi_some_60: float = 0.0
    psi_full_10: float = 0.0
    psi_full_60: float = 0.0


def parse_pressure(text: str) -> tuple[float, float, float, float]:
    """Parse Linux cgroup v2 `memory.pressure` into (some_10, some_60, full_10, full_60)."""
    values: dict[tuple[str, str], float] = {}
    for line in text.splitlines():
        parts = line.split()
        if not parts or parts[0] not in ("some", "full"):
            continue
        kind = parts[0]
        for field in parts[1:]:
            key, sep, raw = field.partition("=")
            if sep and key in ("avg10", "avg60"):
                values[(kind, key)] = float(raw)
    return (
        values.get(("some", "avg10"), 0.0),
        values.get(("some", "avg60"), 0.0),
        values.get(("full", "avg10"), 0.0),
        values.get(("full", "avg60"), 0.0),
    )


def _host_swap_bytes(meminfo: Path = MEMINFO) -> int | None:
    """Host SwapTotal in bytes, or None if `meminfo` is absent or lacks SwapTotal."""
    if not meminfo.exists():
        return None
    for line in meminfo.read_text().splitlines():
        if line.startswith("SwapTotal:"):
            parts = line.split()
            if len(parts) >= 2:
                return int(parts[1]) * 1024
    return None


def _swap_limit(cgroup: Path, meminfo: Path = MEMINFO) -> int:
    """Effective swap limit in bytes: cgroup `memory.swap.max` capped by host SwapTotal."""
    swap_max_file = cgroup / "memory.swap.max"
    if not swap_max_file.exists():
        return 0
    raw = swap_max_file.read_text().strip()
    host_swap = _host_swap_bytes(meminfo)
    if raw == "max":
        return host_swap or 0
    configured = int(raw)
    return min(configured, host_swap) if host_swap is not None else configured


def _pressure_readable(pressure_file: Path) -> bool:
    """Whether `memory.pressure` can be read: kernels booted with psi=0 expose the file
    but fail reads with EOPNOTSUPP."""
    if not pressure_file.exists():
        return False
    try:
        pressure_file.read_text()
    except OSError as error:
        if error.errno in (errno.EOPNOTSUPP, errno.ENOTSUP):
            logger.info("cgroup memory.pressure is not enabled on this kernel (%s); PSI checks are off", error)
            return False
        raise
    return True


def cgroup_memory(cgroup: Path = CGROUP, meminfo: Path = MEMINFO) -> Callable[[], MemoryReading] | None:
    """A reader of the container's cgroup v2 memory, swap and pressure, or None when the
    container has no memory limit (or off Linux): then there is nothing to guard.

    Non-droppable RAM is `memory.current` less page cache (`active_file`, `inactive_file`),
    reclaimable slab (`slab_reclaimable`) and `swapcached` (pages already counted in swap).
    Committed memory is non-droppable RAM plus `memory.swap.current`, divided by
    `memory.max + effective_swap_limit`. Unswappable RAM is `unevictable` plus
    non-reclaimable kernel memory (`kernel - slab_reclaimable`), since Linux's cgroup v2
    `kernel` counter already includes `slab`, `pagetables`, `kernel_stack`, `percpu`,
    `sock` and `vmalloc`.
    """
    limit_file = cgroup / "memory.max"
    if not limit_file.exists():
        return None
    raw_limit = limit_file.read_text().strip()
    if raw_limit == "max":
        return None
    ram_limit = int(raw_limit)
    swap_limit = _swap_limit(cgroup, meminfo)
    total_limit = ram_limit + swap_limit
    pressure_file = cgroup / "memory.pressure"
    has_pressure = _pressure_readable(pressure_file)

    def read() -> MemoryReading:
        current = int((cgroup / "memory.current").read_text())
        swap_current_file = cgroup / "memory.swap.current"
        swapped = int(swap_current_file.read_text()) if swap_current_file.exists() else 0
        stat = {key: int(value) for key, value in
                (line.split() for line in (cgroup / "memory.stat").read_text().splitlines())}
        droppable = (stat["active_file"] + stat["inactive_file"] + stat["slab_reclaimable"]
                     + stat["swapcached"])
        non_droppable_ram = max(0, current - droppable)
        committed = non_droppable_ram + swapped
        unswappable_ram = stat.get("unevictable", 0) + max(0, stat["kernel"] - stat["slab_reclaimable"])
        psi_some_10, psi_some_60, psi_full_10, psi_full_60 = (
            parse_pressure(pressure_file.read_text()) if has_pressure else (0.0, 0.0, 0.0, 0.0)
        )
        return MemoryReading(
            commit=committed / total_limit,
            ram=non_droppable_ram / ram_limit,
            swap=(swapped / swap_limit) if swap_limit > 0 else 0.0,
            unswappable=unswappable_ram / ram_limit,
            psi_some_10=psi_some_10,
            psi_some_60=psi_some_60,
            psi_full_10=psi_full_10,
            psi_full_60=psi_full_60,
        )

    return read
