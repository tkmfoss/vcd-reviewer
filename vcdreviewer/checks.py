"""The checks. Each function receives a signal's list of (time, value) pairs."""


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
        if 0 < length <= limit:
            glitches += 1
    return glitches