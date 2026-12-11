"""Reading, validating, and recovering VCD waveform files."""

from dataclasses import dataclass, field
import math

# How many seconds one VCD time unit is worth.
UNITS = {"s": 1.0, "ms": 1e-3, "us": 1e-6, "ns": 1e-9, "ps": 1e-12, "fs": 1e-15}

HEADER_SKIP_KEYWORDS = {"$date", "$version", "$comment"}
DUMP_KEYWORDS = {"$dumpvars", "$dumpon", "$dumpoff", "$dumpall"}
KNOWN_VAR_TYPES = {
    "event",
    "integer",
    "parameter",
    "real",
    "realtime",
    "reg",
    "supply0",
    "supply1",
    "time",
    "tri",
    "triand",
    "trior",
    "trireg",
    "tri0",
    "tri1",
    "wand",
    "wire",
    "wor",
    "logic",
    "bit",
    "byte",
    "shortint",
    "int",
    "longint",
    "shortreal",
    "string",
}
VECTOR_CHARS = set("01xXzZ?")
SCALAR_CHARS = set("01xXzZ")


@dataclass(frozen=True)
class ParseDiagnostic:
    """Structured parser diagnostic with source line, category, and severity."""

    line: int
    category: str
    message: str
    severity: str = "error"
    token: str | None = None

    def format(self) -> str:
        prefix = f"Line {self.line} [{self.severity}:{self.category}]"
        if self.token:
            return f"{prefix}: {self.message} (near {self.token!r})"
        return f"{prefix}: {self.message}"


class VCDParseError(ValueError):
    """Raised in strict mode (or on unrecoverable input) with structured diagnostics."""

    def __init__(self, diagnostics: list[ParseDiagnostic]):
        self.diagnostics = list(diagnostics)
        summary = "; ".join(diag.format() for diag in self.diagnostics[:5])
        if len(self.diagnostics) > 5:
            summary += f"; ... ({len(self.diagnostics) - 5} more)"
        super().__init__(summary or "Invalid VCD input")


@dataclass
class ParseResult:
    """Result of parsing a VCD file, including signals and recovery diagnostics."""

    signals: dict[str, dict]
    timescale: float
    end_time: int
    diagnostics: list[ParseDiagnostic] = field(default_factory=list)

    @property
    def errors(self) -> list[ParseDiagnostic]:
        return [d for d in self.diagnostics if d.severity == "error"]

    @property
    def warnings(self) -> list[ParseDiagnostic]:
        return [d for d in self.diagnostics if d.severity == "warning"]


def get_timescale(text):
    """Turn text like '1ns' or '10 ps' into seconds per time unit."""
    cleaned = text.replace(" ", "").strip()
    if not cleaned:
        raise ValueError("Empty timescale value")

    digits_end = 0
    while digits_end < len(cleaned) and cleaned[digits_end].isdigit():
        digits_end += 1

    if digits_end == 0:
        raise ValueError(f"Timescale missing numeric multiplier: {text!r}")

    multiplier = int(cleaned[:digits_end])
    if multiplier <= 0:
        raise ValueError(f"Timescale multiplier must be positive: {text!r}")

    unit = cleaned[digits_end:]
    if unit not in UNITS:
        raise ValueError(f"Unsupported timescale unit {unit!r} in {text!r}")

    return multiplier * UNITS[unit]


def fix_width(value, width):
    """A VCD may drop leading zeros: 'b101' on a 4-bit bus means 0101."""
    if len(value) >= width:
        return value
    fill = "0"
    if value and value[0] in "xzXZ":
        fill = value[0]
    return fill * (width - len(value)) + value


def _tokenize_with_lines(text: str) -> list[tuple[str, int]]:
    """Split VCD text into `(token, 1_based_line_number)` pairs."""
    tokens: list[tuple[str, int]] = []
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        for word in raw_line.split():
            tokens.append((word, line_no))
    return tokens


def _is_vcd_directive(word: str) -> bool:
    """Return True for VCD keyword directives like `$var` or `$end`, not identifier `$`."""
    return len(word) > 1 and word.startswith("$") and word[1:].isalpha()


def _is_boundary_token(word: str, known_signals: dict[str, dict] | None = None) -> bool:
    """Return True if token starts a clear VCD record boundary for resynchronization."""
    if known_signals and word in known_signals:
        return False
    if _is_vcd_directive(word):
        return True
    if word.startswith("#") and len(word) > 1:
        return True
    return False


def _find_block_end(tokens: list[tuple[str, int]], start_idx: int) -> tuple[int | None, int]:
    """Scan from `start_idx` for `$end`, stopping early if a new `$command` starts before `$end`."""
    idx = start_idx
    while idx < len(tokens):
        tok, _ = tokens[idx]
        if tok == "$end":
            return idx, idx + 1
        if _is_vcd_directive(tok):
            # Missing $end before the next directive; resync right at the next directive.
            return None, idx
        idx += 1
    return None, idx


def _parse_vector_token(word: str) -> str | None:
    payload = word[1:]
    if not payload:
        return None
    if not all(ch in VECTOR_CHARS for ch in payload):
        return None
    return payload


def _parse_real_token(word: str) -> str | None:
    payload = word[1:]
    if not payload:
        return None
    try:
        numeric = float(payload)
    except ValueError:
        return None
    if not math.isfinite(numeric):
        return None
    return payload


def parse_vcd_text(text: str, *, strict: bool = False) -> ParseResult:
    """Parse VCD text with grammar-aware validation and error recovery."""
    tokens = _tokenize_with_lines(text)
    diagnostics: list[ParseDiagnostic] = []
    signals: dict[str, dict] = {}
    scope: list[str] = []
    timescale = 1e-9
    in_header = True
    in_dump_block = False
    now = 0
    saw_enddefinitions = False

    def record(line: int, category: str, message: str, *, severity: str = "error", token: str | None = None) -> None:
        diagnostics.append(ParseDiagnostic(line=line, category=category, message=message, severity=severity, token=token))

    if not tokens:
        record(1, "eof", "VCD input is empty.", severity="error")
        result = ParseResult(signals=signals, timescale=timescale, end_time=now, diagnostics=diagnostics)
        if strict:
            raise VCDParseError(result.errors)
        return result

    i = 0
    while i < len(tokens):
        word, line_no = tokens[i]

        if in_header:
            if word in HEADER_SKIP_KEYWORDS:
                end_idx, next_i = _find_block_end(tokens, i + 1)
                if end_idx is None:
                    record(line_no, "eof", f"Unterminated {word} block (missing $end).", token=word)
                i = next_i
                continue

            if word == "$timescale":
                end_idx, next_i = _find_block_end(tokens, i + 1)
                if end_idx is None:
                    record(line_no, "timescale", "Unterminated $timescale block (missing $end).", token=word)
                    i = next_i
                    continue
                raw_ts = "".join(tok for tok, _ in tokens[i + 1:end_idx])
                try:
                    timescale = get_timescale(raw_ts)
                except ValueError as exc:
                    record(line_no, "timescale", f"Invalid $timescale value: {exc}", token=raw_ts or word)
                i = next_i
                continue

            if word == "$scope":
                end_idx, next_i = _find_block_end(tokens, i + 1)
                if end_idx is None:
                    record(line_no, "scope", "Unterminated $scope directive (missing $end).", token=word)
                    i = next_i
                    continue
                args = [tok for tok, _ in tokens[i + 1:end_idx]]
                if len(args) < 2:
                    record(line_no, "scope", "Malformed $scope directive; expected scope type and name.", token=" ".join(args) or word)
                else:
                    scope.append(args[1])
                i = next_i
                continue

            if word == "$upscope":
                end_idx, next_i = _find_block_end(tokens, i + 1)
                if end_idx is None:
                    record(line_no, "scope", "Unterminated $upscope directive (missing $end).", token=word)
                    i = next_i
                    continue
                if not scope:
                    record(line_no, "scope", "Unbalanced $upscope with empty scope stack.", token=word)
                else:
                    scope.pop()
                i = next_i
                continue

            if word == "$var":
                end_idx, next_i = _find_block_end(tokens, i + 1)
                if end_idx is None:
                    record(line_no, "declaration", "Unterminated $var declaration (missing $end).", token=word)
                    i = next_i
                    continue
                args = [tok for tok, _ in tokens[i + 1:end_idx]]
                if len(args) < 4:
                    record(
                        line_no,
                        "declaration",
                        "Malformed $var declaration; expected type, size, identifier, and reference.",
                        token=" ".join(args) or word,
                    )
                    i = next_i
                    continue

                var_type, width_tok, code, ref_name = args[0], args[1], args[2], args[3]
                if var_type not in KNOWN_VAR_TYPES:
                    record(line_no, "declaration", f"Unknown VCD variable type {var_type!r}.", severity="warning", token=var_type)

                try:
                    width = int(width_tok)
                    if width <= 0:
                        raise ValueError("width must be positive")
                except ValueError:
                    record(line_no, "declaration", f"Invalid bit width {width_tok!r} in $var declaration.", token=width_tok)
                    i = next_i
                    continue

                if not code or _is_vcd_directive(code) or not all(33 <= ord(ch) <= 126 for ch in code) or not ref_name:
                    record(line_no, "declaration", "Invalid signal identifier or reference name in $var.", token=code)
                    i = next_i
                    continue

                full_name = ".".join(scope + [ref_name])
                signals[code] = {"name": full_name, "width": width, "changes": []}
                i = next_i
                continue

            if word == "$enddefinitions":
                end_idx, next_i = _find_block_end(tokens, i + 1)
                if end_idx is None:
                    record(line_no, "header", "Unterminated $enddefinitions directive (missing $end).", token=word)
                if scope:
                    record(
                        line_no,
                        "scope",
                        f"Unclosed scope(s) at $enddefinitions: {'.'.join(scope)}.",
                        severity="warning",
                    )
                saw_enddefinitions = True
                in_header = False
                i = next_i
                continue

            if word.startswith("#"):
                record(
                    line_no,
                    "header",
                    "Encountered timestamp before $enddefinitions; resynchronizing into simulation body.",
                    token=word,
                )
                in_header = False
                continue

            if _is_vcd_directive(word):
                end_idx, next_i = _find_block_end(tokens, i + 1)
                if end_idx is None:
                    record(line_no, "header", f"Unknown or unterminated header directive {word!r}.", token=word)
                else:
                    record(line_no, "header", f"Skipping unsupported header directive {word!r}.", severity="warning", token=word)
                i = next_i
                continue

            record(line_no, "header", f"Unexpected token {word!r} in VCD header.", token=word)
            i += 1
            continue

        # Simulation body (after $enddefinitions)
        if word.startswith("#"):
            ts_text = word[1:]
            if not ts_text.isdigit():
                record(line_no, "timestamp", f"Invalid timestamp token {word!r}.", token=word)
                i += 1
                continue
            parsed_time = int(ts_text)
            if parsed_time < now:
                record(
                    line_no,
                    "timestamp",
                    f"Non-monotonic timestamp #{parsed_time} after #{now}; keeping #{now}.",
                    token=word,
                )
                i += 1
                continue
            now = parsed_time
            i += 1
            continue

        if word in DUMP_KEYWORDS:
            if in_dump_block:
                record(line_no, "value_change", f"Nested {word} block without closing previous dump block.", severity="warning", token=word)
            in_dump_block = True
            i += 1
            continue

        if word == "$end":
            if in_dump_block:
                in_dump_block = False
            else:
                record(line_no, "value_change", "Stray $end outside dump block.", severity="warning", token=word)
            i += 1
            continue

        if word == "$enddefinitions":
            end_idx, next_i = _find_block_end(tokens, i + 1)
            record(line_no, "header", "Duplicate $enddefinitions directive in simulation body.", token=word)
            i = next_i if end_idx is not None else i + 1
            continue

        if word in HEADER_SKIP_KEYWORDS:
            end_idx, next_i = _find_block_end(tokens, i + 1)
            if end_idx is None:
                record(line_no, "eof", f"Unterminated {word} block in simulation body.", token=word)
            i = next_i
            continue

        if _is_vcd_directive(word):
            record(line_no, "value_change", f"Unexpected directive {word!r} in simulation body.", token=word)
            i += 1
            continue

        if word.startswith(("b", "B")):
            payload = _parse_vector_token(word)
            if payload is None:
                record(line_no, "value_change", f"Malformed binary vector value {word!r}.", token=word)
                if i + 1 < len(tokens) and not _is_boundary_token(tokens[i + 1][0], signals):
                    i += 2
                else:
                    i += 1
                continue
            if i + 1 >= len(tokens):
                record(line_no, "eof", f"Truncated vector change record {word!r} missing signal identifier.", token=word)
                i += 1
                continue
            next_tok, next_line = tokens[i + 1]
            if _is_boundary_token(next_tok, signals):
                record(
                    line_no,
                    "value_change",
                    f"Vector change {word!r} missing signal identifier before {next_tok!r}.",
                    token=word,
                )
                i += 1
                continue
            if next_tok in signals:
                signals[next_tok]["changes"].append((now, payload))
            else:
                record(next_line, "value_change", f"Unknown signal identifier {next_tok!r}.", severity="warning", token=next_tok)
            i += 2
            continue

        if word.startswith(("r", "R")):
            payload = _parse_real_token(word)
            if payload is None:
                record(line_no, "value_change", f"Malformed real value {word!r}.", token=word)
                if i + 1 < len(tokens) and not _is_boundary_token(tokens[i + 1][0], signals):
                    i += 2
                else:
                    i += 1
                continue
            if i + 1 >= len(tokens):
                record(line_no, "eof", f"Truncated real change record {word!r} missing signal identifier.", token=word)
                i += 1
                continue
            next_tok, next_line = tokens[i + 1]
            if _is_boundary_token(next_tok, signals):
                record(
                    line_no,
                    "value_change",
                    f"Real change {word!r} missing signal identifier before {next_tok!r}.",
                    token=word,
                )
                i += 1
                continue
            if next_tok in signals:
                signals[next_tok]["changes"].append((now, payload))
            else:
                record(next_line, "value_change", f"Unknown signal identifier {next_tok!r}.", severity="warning", token=next_tok)
            i += 2
            continue

        if word[0] in SCALAR_CHARS:
            if len(word) < 2:
                record(line_no, "value_change", f"Scalar change {word!r} missing signal identifier.", token=word)
                i += 1
                continue
            code = word[1:]
            if code in signals:
                signals[code]["changes"].append((now, word[0]))
            else:
                record(line_no, "value_change", f"Unknown signal identifier {code!r}.", severity="warning", token=code)
            i += 1
            continue

        record(line_no, "value_change", f"Unrecognized token {word!r} in simulation body.", token=word)
        i += 1

    if in_header and not saw_enddefinitions:
        last_line = tokens[-1][1]
        record(last_line, "eof", "Missing $enddefinitions $end terminator in VCD header.")

    if in_dump_block:
        last_line = tokens[-1][1]
        record(last_line, "eof", "Truncated dump block at end of file (missing $end).")

    result = ParseResult(signals=signals, timescale=timescale, end_time=now, diagnostics=diagnostics)
    if strict and result.errors:
        raise VCDParseError(result.errors)
    return result


def parse_vcd(path, *, strict: bool = False) -> ParseResult:
    """Read and parse a VCD file, returning a ParseResult with signals and diagnostics."""
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    return parse_vcd_text(text, strict=strict)


def read_vcd(path, *, strict: bool = False):
    """Read a VCD file. Returns (signals, timescale, end_time).

    signals is a dictionary: code -> {"name", "width", "changes"}
    where changes is a list of (time, value) pairs.
    """
    result = parse_vcd(path, strict=strict)
    return result.signals, result.timescale, result.end_time
