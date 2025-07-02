# SPDX-License-Identifier: Apache-2.0
"""QEMU icount mapping used by the deterministic virtual clock."""

from __future__ import annotations


def icount_instruction_ns(shift: int) -> int:
    """Nanoseconds of guest virtual time advanced per executed instruction."""
    if not 0 <= shift <= 10:
        raise ValueError("icount shift must be between 0 and 10")
    return 1 << shift


def icount_elapsed_ns(instructions: int, shift: int) -> int:
    if instructions < 0:
        raise ValueError("instructions must be non-negative")
    return instructions * icount_instruction_ns(shift)


def deterministic_args(shift: int = 0) -> list[str]:
    """QEMU arguments for deterministic instruction-counted virtual time.

    This mode requires TCG. It intentionally disables wall-clock alignment
    and sleeping because replayable model time, not host pacing, is the goal.
    """
    icount_instruction_ns(shift)
    return [
        "-accel",
        "tcg,thread=single",
        "-icount",
        f"shift={shift},align=off,sleep=off",
        "-rtc",
        "clock=vm",
    ]
