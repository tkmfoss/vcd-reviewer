"""Streaming per-bit toggle coverage for normalized digital values."""

from itertools import groupby
import re


RISE = 1
FALL = 2
BOTH = RISE | FALL
MISSING = {0: "missing_both", RISE: "missing_fall", FALL: "missing_rise"}


def bit_indices(width, reference):
    """Map left-to-right VCD digits to declared indices when available."""
    match = re.search(r"\[([+-]?\d{1,18})(?::([+-]?\d{1,18}))?\]$", reference)
    if match:
        left = int(match[1])
        right = int(match[2] or match[1])
        if abs(left - right) + 1 == width:
            step = 1 if right > left else -1
            return range(left, right + step, step)
    return range(width - 1, -1, -1)


def totals(covered, width):
    return {
        "covered_bits": covered,
        "total_bits": width,
        "percent": 100 * covered / width if width else None,
    }


class ToggleCoverage:
    def __init__(self, width, reference):
        self.indices = bit_indices(width, reference)
        self.seen = bytearray(width)

    def observe(self, previous, value):
        # Reuse the parser's previous sample. Only adjacent known values count,
        # so an X/Z interrupts that bit without erasing earlier coverage.
        if previous is None or previous == value:
            return
        for i, (old, new) in enumerate(zip(previous, value)):
            if old == "0" and new == "1":
                self.seen[i] |= RISE
            elif old == "1" and new == "0":
                self.seen[i] |= FALL

    def summary(self):
        result = totals(self.seen.count(BOTH), len(self.seen))
        result.update({key: [] for key in MISSING.values()})
        offset = 0
        for state, run in groupby(self.seen):
            left = self.indices[offset]
            offset += sum(1 for _ in run)
            right = self.indices[offset - 1]
            if state != BOTH:
                label = f"[{left}]" if left == right else f"[{left}:{right}]"
                result[MISSING[state]].append(label)
        return result
