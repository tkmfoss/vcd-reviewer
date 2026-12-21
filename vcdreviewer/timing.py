"""Streaming timing checks. All timestamps are absolute VCD ticks."""

from collections import deque
from dataclasses import dataclass

from vcdreviewer.checks import find_clock, update_signal_stats


@dataclass(frozen=True)
class TimingOptions:
    start: int = 0
    end: int | None = None
    setup: int | None = None
    bus_skew: int | None = None
    clock: str | None = None

    def __post_init__(self):
        for flag, value in (("--from", self.start), ("--setup", self.setup),
                            ("--bus-skew", self.bus_skew)):
            if value is not None and value < 0:
                raise ValueError(f"{flag} must be nonnegative")
        if self.end is not None and self.end <= self.start:
            raise ValueError("--to must be greater than --from")


def record(stats, kind, time):
    events = stats.setdefault("timing", {})
    item = events.setdefault(kind, {"count": 0, "first": time})
    item["count"] += 1


def unknown(value):
    return "x" in value or "z" in value


@dataclass
class BusStep:
    """Net transition at a single timestamp and the previous settled bit mask."""
    stats: dict
    time: int
    before: str
    after: str
    last_mask: int = 0
    last_time: int = 0

    def finish(self, limit):
        if self.before == self.after:
            return
        if unknown(self.before) or unknown(self.after):
            self.last_mask = 0
            return
        mask = int(self.before, 2) ^ int(self.after, 2)
        # At least one bit from the earlier change must have stayed put.
        # Two atomic writes flipping the same bits are not a staggered update.
        if self.last_mask & ~mask and self.time - self.last_time <= limit:
            record(self.stats, "bus_skew", self.last_time)
        self.last_mask = mask
        self.last_time = self.time


class TimingAnalyzer:
    def __init__(self, signals, options, glitch_limit):
        self.options = options
        self.limit = glitch_limit
        self.clock = find_clock(signals, options.clock)
        if options.setup is not None and self.clock is None:
            raise ValueError("--setup requires a one-bit clock (select it with --clock)")
        self.pending = deque()
        self.last_edge = None
        self.unknown_since = {}
        self.bus_steps = {}

    def update(self, code, signal, time, value, real):
        stats = signal["stats"]
        if time < self.options.start:
            # Carry the level, but no pulse start, counts or warning history.
            stats.update(has_changes=True, previous_value=value,
                         all_unknown=all(bit in "xz" for bit in value))
            return
        if self.options.end is not None and time > self.options.end:
            return

        previous = stats["previous_value"]
        if previous == value:
            return
        if time == self.options.start and stats["previous_time"] is None:
            # A carried level replaced exactly at the left edge has no duration.
            stats["all_unknown"] = True
        if previous is not None and not real:
            if self.options.setup is not None:
                self.check_setup(signal, time, previous, value)
            if self.limit:
                self.check_unknown(code, stats, time, previous, value)
            if self.options.bus_skew is not None and signal["width"] > 1:
                self.check_bus(code, stats, time, previous, value)
        update_signal_stats(stats, time, value, self.limit)

    def check_setup(self, signal, time, previous, value):
        # Keep only unmatched transitions in the active lookback. A transition
        # inside overlapping setup intervals belongs to the first matching edge.
        cutoff = time - self.options.setup
        while self.pending and self.pending[0][0] < cutoff:
            self.pending.popleft()
        if signal is self.clock:
            if previous == "0" and value == "1":
                self.last_edge = time
                while self.pending:
                    changed, stats = self.pending.popleft()
                    record(stats, "setup", changed)
        elif self.last_edge == time:
            # The clock may precede the data in the same timestamp block.
            record(signal["stats"], "setup", time)
        else:
            self.pending.append((time, signal["stats"]))

    def check_unknown(self, code, stats, time, previous, value):
        if unknown(value):
            if not unknown(previous):
                self.unknown_since[code] = time
        else:
            start = self.unknown_since.pop(code, None)
            if start is not None and time - start <= self.limit:
                record(stats, "transient_xz", start)

    def check_bus(self, code, stats, time, previous, value):
        # Combine writes at one tick before comparing distinct settling steps.
        step = self.bus_steps.get(code)
        if step is None:
            self.bus_steps[code] = BusStep(stats, time, previous, value)
            return
        if step.time != time:
            step.finish(self.options.bus_skew)
            step.time = time
            step.before = previous
        step.after = value

    def finish(self):
        for step in self.bus_steps.values():
            step.finish(self.options.bus_skew)
