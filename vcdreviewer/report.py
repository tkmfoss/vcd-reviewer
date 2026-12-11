"""Building and printing the report."""

from vcdreviewer.checks import (
    clock_frequency,
    count_glitches,
    count_toggles,
    is_stuck_unknown,
    rising_edges,
)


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


def print_report(path, signals, timescale, end_time, clock_name=None, glitch_limit=0, diagnostics=None):
    """Print one line per signal, then a summary line (and any recovery diagnostics)."""
    clock = find_clock(signals, clock_name)
    total_changes = 0
    warnings = 0
    signal_width = max(22, max((len(sig["name"]) for sig in signals.values()), default=0)) + 2
    print(f"File: {path}   Duration: {end_time} time units")
    print()
    print(f"{'Signal':<{signal_width}}{'Width':<7}{'Toggles':<9}Notes")

    for sig in signals.values():
        changes = sig["changes"]
        toggles = count_toggles(changes)
        total_changes += toggles
        notes = []

        if sig is clock:
            edges = rising_edges(changes)
            notes.append(f"{len(edges)} rising edges")
            freq = clock_frequency(edges, timescale)
            if freq is not None:
                notes.append(format_freq(freq))

        if is_stuck_unknown(changes):
            notes.append("WARNING: stuck at X/Z")
            warnings += 1

        if glitch_limit > 0 and sig["width"] == 1:
            glitches = count_glitches(changes, glitch_limit)
            if glitches > 0:
                notes.append(f"WARNING: {glitches} glitch(es)")
                warnings += glitches

        print(f"{sig['name']:<{signal_width}}{sig['width']:<7}{toggles:<9}{', '.join(notes)}")

    print()
    print(f"Summary: {len(signals)} signals, {total_changes} value changes, "
          f"{warnings} warning(s)")

    if diagnostics:
        print()
        print(f"Parser diagnostics ({len(diagnostics)}):")
        for diag in diagnostics:
            print(f"  - {diag.format()}")