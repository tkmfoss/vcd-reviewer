"""Reading a VCD file and turning it into Python data."""

# How many seconds one VCD time unit is worth.
UNITS = {"s": 1.0, "ms": 1e-3, "us": 1e-6, "ns": 1e-9, "ps": 1e-9, "fs": 1e-15}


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


def read_vcd(path):
    """Read a VCD file. Returns (signals, timescale, end_time).

    signals is a dictionary: code -> {"name", "width", "changes"}
    where changes is a list of (time, value) pairs.
    """
    with open(path) as f:
        words = f.read().split()

    signals = {}
    scope = []
    timescale = 1e-9
    in_header = True
    now = 0

    i = 0
    while i < len(words):
        word = words[i]

        if in_header:
            if word == "$timescale":
                end = words.index("$end", i)
                timescale = get_timescale("".join(words[i + 1:end]))
            elif word == "$scope":
                scope.append(words[i + 2])
            elif word == "$upscope":
                if scope:
                    scope.pop()
            elif word == "$var":
                width = int(words[i + 2])
                code = words[i + 3]
                name = ".".join(scope + [words[i + 4]])
                signals[code] = {
                    "name": name,
                    "width": width,
                    "changes": []
                }
            elif word == "$enddefinitions":
                in_header = False
        else:
            if word.startswith("#"):
                now = int(word[1:])

            elif word.startswith(("b", "B")):
                code = words[i + 1]
                if code in signals:
                    value = word[1:]
                    signals[code]["changes"].append((now, value))
                i += 1

            elif word.startswith(("r", "R")):
                code = words[i + 1]
                if code in signals:
                    value = word[1:]
                    signals[code]["changes"].append((now, value))
                i += 1

            elif word[0] in "01xXzZ":
                code = word[1:]
                if code in signals:
                    signals[code]["changes"].append((now, word[0]))

        i += 1

    return signals, timescale, now
