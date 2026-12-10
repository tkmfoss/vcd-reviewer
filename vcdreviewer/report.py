
"""Building and printing the report."""


def find_clock(signals, wanted):
    """Find the clock: the signal called `wanted`, or one named clk/clock."""
    for sig in signals.values():
        if sig["width"] != 1:
            continue
        short_name = sig["name"].split(".")[-1].lower()
        if wanted and short_name == wanted.lower():
            return sig
        if not wanted and short_name in ("clk", "clock"):
            return sig
    return None


def format_freq(hz):
    """Turn 100000000.0 into '100 MHz'."""
    if hz >= 1e9:
        return f"{hz / 1e9:g} GHz"
    if hz >= 1e6:
        return f"{hz / 1e6:g} MHz"
    if hz >= 1e3:
        return f"{hz / 1e3:g} kHz"
    return f"{hz:g} Hz"


def print_report(path, signals, timescale, end_time,
                 clock_name=None, glitch_limit=0):
    """Print one line per signal, then a summary line."""
    clock = find_clock(signals, clock_name)
    total_changes = 0
    warnings = 0

    signal_width = max(
        22,
        max((len(sig["name"]) for sig in signals.values()), default=0)
    ) + 2

    print(f"File: {path}   Duration: {end_time} time units")
    print()
    print(f"{'Signal':<{signal_width}}{'Width':<7}{'Toggles':<9}Notes")

    for sig in signals.values():
        stats = sig["stats"]
        toggles = stats["toggle_count"]
        total_changes += toggles
        notes = []

        if sig is clock:
            edge_count = stats["rising_edge_count"]
            notes.append(f"{edge_count} rising edges")

            if edge_count >= 2:
                period = (
                    (stats["last_rising_edge"] -
                     stats["first_rising_edge"])
                    / (edge_count - 1)
                    * timescale
                )

                if period > 0:
                    notes.append(format_freq(1 / period))

        if stats["has_changes"] and stats["all_unknown"]:
            notes.append("WARNING: stuck at X/Z")
            warnings += 1

        if glitch_limit > 0 and sig["width"] == 1:
            glitches = stats["glitch_count"]
            if glitches > 0:
                notes.append(f"WARNING: {glitches} glitch(es)")
                warnings += glitches

        print(
            f"{sig['name']:<{signal_width}}"
            f"{sig['width']:<7}"
            f"{toggles:<9}"
            f"{', '.join(notes)}"
        )

    print()
    print(
        f"Summary: {len(signals)} signals, "
        f"{total_changes} value changes, "
        f"{warnings} warning(s)"
    )
