
"""Reading a VCD file and turning it into Python data."""

from vcdreviewer.checks import new_signal_stats, update_signal_stats

# How many seconds one VCD time unit is worth.
UNITS = {
    "s": 1.0,
    "ms": 1e-3,
    "us": 1e-6,
    "ns": 1e-9,
    "ps": 1e-12,
    "fs": 1e-15,
}


def get_timescale(text):
    """Turn text like '1ns' or '10 ps' into seconds per time unit."""
    text = text.replace(" ", "")
    digits = ""
    for ch in text:
        if ch.isdigit():
            digits += ch
    unit = text[len(digits):]
    return int(digits) * UNITS[unit]


def fix_width(value, width):
    """A VCD may drop leading zeros: 'b101' on a 4-bit bus means 0101."""
    if len(value) >= width:
        return value
    fill = "0"
    if value[0] in "xz":
        fill = value[0]
    return fill * (width - len(value)) + value


def read_vcd(path, glitch_limit=0):
    """Read a VCD file line by line and calculate bounded-memory statistics.

    Returns (signals, timescale, end_time).
    """
    signals = {}
    scope = []
    timescale = 1e-9
    in_header = True
    now = 0

    with open(path) as f:
        words = (word for line in f for word in line.split())
        words = iter(words)

        for word in words:
            if in_header:
                if word in ("$comment", "$date", "$version"):
                    for token in words:
                        if token == "$end":
                            break

                elif word == "$timescale":
                    parts = []
                    for token in words:
                        if token == "$end":
                            break
                        parts.append(token)
                    timescale = get_timescale("".join(parts))

                elif word == "$scope":
                    next(words)  # scope type
                    scope.append(next(words))
                    next(words)  # $end

                elif word == "$upscope":
                    if scope:
                        scope.pop()
                    next(words)  # $end

                elif word == "$var":
                    next(words)  # variable type
                    width = int(next(words))
                    code = next(words)
                    reference = next(words)
                    name = ".".join(scope + [reference])

                    signals[code] = {
                        "name": name,
                        "width": width,
                        "stats": new_signal_stats(),
                    }

                    # Skip optional range information until $end.
                    for token in words:
                        if token == "$end":
                            break

                elif word == "$enddefinitions":
                    next(words)  # $end
                    in_header = False

            else:
                if word.startswith("#"):
                    now = int(word[1:])

                elif word[0] in "bB":
                    code = next(words, None)
                    if code in signals:
                        value = word[1:].lower()
                        value = fix_width(
                            value, signals[code]["width"]
                        )
                        update_signal_stats(
                            signals[code]["stats"],
                            now,
                            value,
                            glitch_limit,
                        )

                elif word[0] in "rR":
                    code = next(words, None)
                    if code in signals:
                        value = word[1:].lower()
                        update_signal_stats(
                            signals[code]["stats"],
                            now,
                            value,
                            glitch_limit,
                        )

                elif word[0] in "01xXzZ":
                    code = word[1:]
                    if code in signals:
                        value = word[0].lower()
                        value = fix_width(
                            value, signals[code]["width"]
                        )
                        update_signal_stats(
                            signals[code]["stats"],
                            now,
                            value,
                            glitch_limit,
                        )

                elif word in (
                    "$dumpvars",
                    "$dumpall",
                    "$dumpon",
                    "$dumpoff",
                    "$end",
                ):
                    continue

    return signals, timescale, now
