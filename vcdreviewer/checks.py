"""Clock selection, waveform checks and streaming signal statistics."""


def find_clock(signals, wanted):
    """Find the clock: the signal called `wanted`, or one named clk/clock."""
    for sig in signals.values():
        if sig["width"] != 1 or sig.get("real"):
            continue
        short_name = sig["name"].split(".")[-1].lower()
        if wanted and wanted.lower() in (short_name, sig["name"].lower()):
            return sig
        if not wanted and short_name in ("clk", "clock"):
            return sig
    return None


def count_toggles(changes):
    """How many times did the value change?"""
    toggles = 0
    previous = None
    for time, value in changes:
        if value != previous:
            toggles += 1
        previous = value
    return toggles


def rising_edges(changes):
    """Times at which the signal went from 0 to 1."""
    if not changes:
        return []
    edges = []
    previous = None
    for time, value in changes:
        if previous == "0" and value == "1":
            edges.append(time)
        previous = value
    return edges


def clock_frequency(edges, timescale):
    """Frequency in Hz from a list of rising-edge times."""
    if len(edges) < 2:
        return None
    cycles = len(edges) - 1
    period = (edges[-1] - edges[0]) / cycles * timescale
    return 1 / period


def is_stuck_unknown(changes):
    """True if the signal only ever held X or Z."""
    if not changes:
        return False
    for time, value in changes:
        for ch in value:
            if ch not in "xz":
                return False
    return True


def count_glitches(changes, limit):
    """Count pulses shorter than `limit` time units."""
    glitches = 0
    for n in range(1, len(changes)):
        length = changes[n][0] - changes[n - 1][0]
        if 0 < length < limit:
            glitches += 1
    return glitches


def new_signal_stats(period=None, tolerance=0):
    """Create a bounded-memory statistics record for one signal."""
    stats = {
        "has_changes": False,
        "previous_value": None,
        "previous_time": None,
        "toggle_count": 0,
        "rising_edge_count": 0,
        "first_rising_edge": None,
        "last_rising_edge": None,
        "all_unknown": True,
        "glitch_count": 0,
    }

    if period is not None:
        stats.update({
            "expected_period": period,
            "tolerance": tolerance,
            "previous_rising_edge": None,
            "min_cycle_period": None,
            "max_cycle_period": None,
            "short_cycle_count": 0,
            "long_cycle_count": 0,
            "normal_cycle_count": 0,
            "first_short_cycle": None,
            "first_long_cycle": None,
        })

    return stats

def update_signal_stats(stats, time, value, glitch_limit=0):
    """Update signal statistics using one new value change."""
    previous = stats["previous_value"]
    previous_time = stats["previous_time"]

    if not stats["has_changes"]:
        stats["has_changes"] = True
        stats["toggle_count"] = 1
        stats["all_unknown"] = all(ch in "xz" for ch in value)

    else:
        if value != previous:
            stats["toggle_count"] += 1

        if previous == "0" and value == "1":
            if stats["rising_edge_count"] == 0:
                stats["first_rising_edge"] = time

            stats["rising_edge_count"] += 1
            stats["last_rising_edge"] = time

            if "expected_period" in stats:
                previous_edge = stats["previous_rising_edge"]

                if previous_edge is not None:
                    cycle_period = time - previous_edge

                    if cycle_period > 0:
                        minimum = stats["min_cycle_period"]
                        maximum = stats["max_cycle_period"]

                        if minimum is None or cycle_period < minimum:
                            stats["min_cycle_period"] = cycle_period

                        if maximum is None or cycle_period > maximum:
                            stats["max_cycle_period"] = cycle_period

                        expected = stats["expected_period"]
                        tolerance = stats["tolerance"]

                        if cycle_period < expected - tolerance:
                            stats["short_cycle_count"] += 1

                            if stats["first_short_cycle"] is None:
                                stats["first_short_cycle"] = (
                                    previous_edge, time, cycle_period
                                )

                        elif cycle_period > expected + tolerance:
                            stats["long_cycle_count"] += 1

                            if stats["first_long_cycle"] is None:
                                stats["first_long_cycle"] = (
                                    previous_edge, time, cycle_period
                                )

                        else:
                            stats["normal_cycle_count"] += 1

                stats["previous_rising_edge"] = time

        if glitch_limit > 0 and previous_time is not None:
            duration = time - previous_time
            if 0 < duration < glitch_limit:
                stats["glitch_count"] += 1

        if any(ch not in "xz" for ch in value):
            stats["all_unknown"] = False

    stats["previous_value"] = value
    stats["previous_time"] = time
