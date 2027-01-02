"""Streaming VCD parsing with line-aware diagnostics and safe recovery."""

from collections import deque
from dataclasses import dataclass
import re
import warnings

from vcdreviewer.checks import new_signal_stats, update_signal_stats
from vcdreviewer.coverage import ToggleCoverage, bit_indices
from vcdreviewer.timing import TimingAnalyzer, TimingOptions
from vcdreviewer.buses import BusAssembler
from vcdreviewer.index import load_index, save_index, capture_checkpoint, nearest_checkpoint

UNITS = {"s": 1.0, "ms": 1e-3, "us": 1e-6, "ns": 1e-9,
         "ps": 1e-12, "fs": 1e-15}
# Defensive limits: avoid huge integer conversion and vector allocations.
MAX_WIDTH = 1_000_000
MAX_TIME = (1 << 64) - 1
HEADER = {"$comment", "$date", "$version", "$timescale", "$scope",
          "$upscope", "$var", "$enddefinitions"}
METADATA = {"$comment", "$date", "$version"}
DUMP = {"$dumpvars", "$dumpall", "$dumpon", "$dumpoff"}
SCOPES = {"module", "task", "function", "begin", "fork", "generate",
          "struct", "union", "class", "interface", "package", "program"}
VAR_TYPES = {"event", "integer", "parameter", "real", "realtime", "reg",
             "supply0", "supply1", "time", "tri", "triand", "trior",
             "trireg", "tri0", "tri1", "wand", "wire", "wor", "logic",
             "bit", "shortint", "int", "longint", "byte", "shortreal"}
REAL_TYPES = {"real", "realtime", "shortreal"}
REAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
RANGE = re.compile(r"\[[+-]?[0-9]+(?::[+-]?[0-9]+)?\]")


@dataclass(frozen=True)
class Diagnostic:
    line: int
    category: str
    message: str
    fatal: bool = False

    def __str__(self):
        return f"line {self.line} [{self.category}]: {self.message}"


class VCDParseError(ValueError):
    """A parse failure with its original source location."""

    def __init__(self, diagnostic):
        self.diagnostic = diagnostic
        super().__init__(str(diagnostic))


@dataclass(frozen=True)
class Token:
    text: str
    line: int
    offset: int = 0


class Tokens:
    """Bounded lookahead; never materialize the full VCD."""

    def __init__(self, stream):
        self.stream = stream
        self.line = 1
        self._base_line = 1
        self._iterator = self._scan(stream)
        self._pending = deque()

    def _scan(self, stream):
        line_number = self._base_line
        while True:
            offset = stream.tell()
            raw = stream.readline()
            if not raw:
                return
            self.line = line_number
            try:
                line = raw.decode("utf-8")
            except UnicodeDecodeError as error:
                raise VCDParseError(Diagnostic(
                    self.line, "encoding", "invalid UTF-8 input", True
                )) from error
            cursor = 0
            for word in line.split():
                encoded = word.encode("utf-8")
                position = raw.find(encoded, cursor)
                yield Token(word, self.line, offset + position)
                cursor = position + len(encoded)
            line_number += 1

    def seek(self, offset, line):
        """Reset tokenization at a byte offset recorded by the index."""
        self.stream.seek(offset)
        self._base_line = line
        self.line = line
        self._pending.clear()
        self._iterator = self._scan(self.stream)

    def peek(self, offset=0):
        while len(self._pending) <= offset:
            token = next(self._iterator, None)
            if token is None:
                return None
            self._pending.append(token)
        return self._pending[offset]

    def pop(self):
        token = self.peek()
        if token is not None:
            self._pending.popleft()
        return token


def get_timescale(text):
    """Turn a standard VCD timescale into seconds per time unit."""
    match = re.fullmatch(r"(1|10|100)\s*(s|ms|us|ns|ps|fs)", text.strip())
    if match is None:
        raise ValueError("expected 1, 10 or 100 followed by a time unit")
    return int(match[1]) * UNITS[match[2]]


def fix_width(value, width):
    """Preserve the existing short-vector normalization semantics."""
    if len(value) >= width:
        return value
    fill = value[0] if value[0] in "xz" else "0"
    return fill * (width - len(value)) + value


def bounded_integer(text, maximum):
    if not re.fullmatch(r"[0-9]+", text):
        return None
    digits = text.lstrip("0") or "0"
    if len(digits) > len(str(maximum)):
        return None
    value = int(digits)
    return value if value <= maximum else None


def identifier(text):
    # VCD identifier codes are non-empty printable ASCII, including # and $.
    return bool(text) and all(33 <= ord(ch) <= 126 for ch in text)


class _Parser:
    def __init__(
        self, tokens, mode, diagnostic_sink, glitch_limit,
        period=None, tolerance=0, toggle_coverage=False,
        checkpoint_callback=None, on_value_change=None, on_signal_decl=None,
    ):
        self.tokens = tokens
        self.mode = mode
        self.sink = diagnostic_sink
        self.glitch_limit = glitch_limit
        self.period = period
        self.tolerance = tolerance
        self.toggle_coverage = toggle_coverage
        self.checkpoint_callback = checkpoint_callback
        self.on_value_change = on_value_change
        self.on_signal_decl = on_signal_decl
        self.timing = None
        self.signals = {}
        self.signal_names = {}
        self.declarations = []
        self.bus_assembler = None
        self.assertions = None
        self.types = {}
        self.scope = []
        self.timescale = 1e-9
        self.seen_timescale = False
        self.now = 0
        self.time_valid = True
        self.dump = None

    def error(self, token, category, message, *, fatal=False):
        diagnostic = Diagnostic(token.line, category, message, fatal)
        if fatal or self.mode == "strict":
            raise VCDParseError(diagnostic)
        self.sink(diagnostic)

    def metadata(self, start):
        # Metadata is free text; keywords inside it are NOT record boundaries.
        while (token := self.tokens.pop()) is not None:
            if token.text == "$end":
                return
        self.error(start, "truncated_metadata", "missing $end", fatal=True)

    def header_fields(self, start, *, fixed=0, fatal=False):
        """Read a directive body, preserving the next header command.

        The identifier-code slot of $var is special: any printable token,
        including a directive-looking code, can be a legitimate identifier.
        """
        fields = []
        while (token := self.tokens.peek()) is not None:
            code_slot = start.text == "$var" and len(fields) == 2
            if token.text == "$end" and not code_slot:
                self.tokens.pop()
                return fields
            if token.text in HEADER:
                if not code_slot:
                    break
                # A command-looking code is legal, but only when followed
                # by a plausible reference and terminator/range. Otherwise
                # preserve the next header command instead of swallowing it.
                reference = self.tokens.peek(1)
                after = self.tokens.peek(2)
                if (reference is None or after is None or
                        reference.text in HEADER or reference.text == "$end" or
                        not (after.text == "$end" or after.text.startswith("["))):
                    break
            # Keep malformed directives bounded in memory. Extra fields are
            # enough to reject; scan onward to the next safe boundary.
            self.tokens.pop()
            if len(fields) < max(fixed + 4, 8):
                fields.append(token)
        self.error(start, "missing_end", f"{start.text} missing $end",
                   fatal=fatal)
        return None

    def header(self):
        while (start := self.tokens.pop()) is not None:
            command = start.text
            if command in METADATA:
                self.metadata(start)
                continue
            if command not in HEADER:
                self.error(start, "unexpected_header", "unexpected header token",
                           fatal=command.startswith("$"))
                continue
            fields = self.header_fields(
                start, fixed=4 if command == "$var" else 2,
                fatal=command in {"$scope", "$upscope", "$timescale", "$enddefinitions"},
            )
            if fields is None:
                continue
            values = [token.text for token in fields]
            if command == "$scope":
                if len(values) != 2 or values[0] not in SCOPES:
                    self.error(start, "invalid_scope", "invalid $scope declaration",
                               fatal=True)
                self.scope.append(values[1])
            elif command == "$upscope":
                if values:
                    self.error(start, "invalid_scope", "$upscope takes no arguments",
                               fatal=True)
                if not self.scope:
                    self.error(start, "unbalanced_scope", "$upscope without $scope")
                else:
                    self.scope.pop()
            elif command == "$timescale":
                try:
                    scale = get_timescale(" ".join(values))
                except ValueError as error:
                    # An invalid scale cannot safely be replaced with 1ns.
                    self.error(start, "invalid_timescale", str(error), fatal=True)
                if self.seen_timescale:
                    self.error(start, "duplicate_timescale", "duplicate $timescale",
                               fatal=True)
                self.timescale = scale
                self.seen_timescale = True
            elif command == "$var":
                self.declare(start, fields)
            elif command == "$enddefinitions":
                if values or self.scope:
                    self.error(start, "unbalanced_scope" if self.scope else "invalid_header",
                               "open scopes or unexpected enddefinitions arguments",
                               fatal=True)
                return
        self.error(Token("", self.tokens.line), "missing_header_end",
                   "missing $enddefinitions $end", fatal=True)

    def declare(self, start, fields):
        values = [token.text for token in fields]
        if len(values) < 4 or values[0] not in VAR_TYPES:
            self.error(start, "invalid_declaration", "invalid $var declaration")
            return
        kind, raw_width, code, reference = values[:4]
        width = bounded_integer(raw_width, MAX_WIDTH)
        if width is None or width == 0:
            self.error(fields[1], "invalid_width", f"width must be 1..{MAX_WIDTH}")
            return
        if not identifier(code):
            self.error(fields[2], "invalid_identifier", "invalid VCD identifier code")
            return
        if len(values) > 4 and not RANGE.fullmatch("".join(values[4:])):
            self.error(fields[4], "invalid_range", "invalid signal range")
            return
        if code in self.signals:
            # Preserve existing alias behavior; conflicting declarations are
            # rejected rather than changing the interpretation of earlier data.
            if (self.signals[code]["width"] != width or
                    (self.types[code] in REAL_TYPES) != (kind in REAL_TYPES)):
                self.error(fields[2], "conflicting_identifier",
                           "identifier redeclared with incompatible width or type",
                           fatal=True)
        raw_range = "".join(values[4:])
        base_reference = reference
        embedded_range = re.fullmatch(
            r"(.+?)(\[[+-]?\d+(?::\d+)?\])", reference
        )
        if embedded_range:
            base_reference = embedded_range.group(1)
            if not raw_range:
                raw_range = embedded_range.group(2)

        name = ".".join(self.scope + [reference])
        display_name = name if embedded_range else name + raw_range
        self.declarations.append({
            "code": code,
            "name": display_name,
            "base_name": ".".join(self.scope + [base_reference]),
            "width": width,
            "real": kind in REAL_TYPES,
            "range": raw_range or None,
            "embedded_range": embedded_range is not None,
        })
        names = self.signal_names.setdefault(code, [])
        if display_name not in names:
            names.append(display_name)
        if self.on_signal_decl:
            self.on_signal_decl(display_name, width, kind in REAL_TYPES)
        if code in self.signals:
            self.signals[code]["aliases"] = list(names)
            return

        self.signals[code] = {
            "name": name,
            "aliases": list(names),
            "width": width,
            "stats": new_signal_stats(
                period=self.period,
                tolerance=self.tolerance,
            ),
        }
        if kind in REAL_TYPES:
            self.signals[code]["real"] = True
        elif self.toggle_coverage:
            self.signals[code]["stats"]["coverage"] = ToggleCoverage(
                width, raw_range or reference)
        if self.assertions:
            self.signals[code]["indices"] = bit_indices(width, raw_range or reference)
        self.types[code] = kind

    def timestamp(self, token):
        time = bounded_integer(token.text[1:], MAX_TIME)
        if time is None or time < self.now:
            self.time_valid = False
            self.error(token, "invalid_timestamp",
                       "timestamp must be nonnegative, monotonic and within 64 bits")
            return
        if time != self.now and self.bus_assembler is not None:
            self.bus_assembler.flush(self.now)
        if self.checkpoint_callback is not None:
            self.checkpoint_callback(time, token.offset, token.line, self.now,
                                     self.signals)
        if self.assertions:
            self.assertions.advance(time)
        self.now = time
        self.time_valid = True

    @staticmethod
    def record_like(text):
        return text.startswith(("#", "$", "b", "B", "r", "R", "0", "1", "x", "X", "z", "Z"))

    def value(self, start):
        text = start.text
        prefix = text[0].lower()
        if prefix in "br":
            value = text[1:].lower()
            candidate = self.tokens.peek()
            if candidate is None:
                self.error(start, "missing_identifier", "value change missing identifier")
                return
            code = candidate.text
            if code not in self.signals and self.record_like(code):
                # The next token may be another record; do not consume it.
                self.error(start, "missing_identifier", "expected declared identifier after value")
                return
            self.tokens.pop()
        else:
            value, code = prefix, text[1:]
        if code not in self.signals:
            self.error(start, "unknown_identifier", f"undeclared identifier {code!r}")
            return
        sig = self.signals[code]
        real = self.types[code] in REAL_TYPES
        if prefix == "r":
            if not real or not REAL.fullmatch(value):
                self.error(start, "invalid_value", "invalid real value or signal type")
                return
        elif real or not value or any(ch not in "01xz" for ch in value) or len(value) > sig["width"]:
            self.error(start, "invalid_value", "invalid binary value or signal width/type")
            return
        else:
            value = fix_width(value, sig["width"])
        if not self.time_valid:
            return
        if self.on_value_change:
            for name in self.signal_names.get(code, [sig["name"]]):
                self.on_value_change(name, sig["width"], self.now, value, real)
        if self.assertions and self.assertions.time is None:
            self.assertions.advance(self.now)
        if self.timing:
            self.timing.update(code, sig, self.now, value, real)
        else:
            update_signal_stats(sig["stats"], self.now, value, self.glitch_limit)
        if self.bus_assembler is not None:
            self.bus_assembler.update(code, value)

    def body(self):
        while (token := self.tokens.pop()) is not None:
            word = token.text
            if word.startswith("#"):
                if self.dump is not None:
                    self.error(token, "unterminated_dump", "dump block missing $end")
                    self.dump = None
                self.timestamp(token)
            elif word in DUMP:
                if self.dump is not None:
                    self.error(token, "nested_dump", "nested dump block")
                self.dump = token
            elif word == "$end":
                # The repository's sample has a legacy standalone final $end.
                self.dump = None
            elif word == "$comment":
                self.metadata(token)
            elif word[0] in "bBrR01xXzZ":
                self.value(token)
            elif word.startswith("$"):
                self.error(token, "unexpected_directive", "unsupported body directive",
                           fatal=True)
            else:
                self.error(token, "unexpected_token", "unexpected body token")
        if self.bus_assembler is not None:
            self.bus_assembler.flush(self.now)
        if self.dump is not None:
            self.error(self.dump, "unterminated_dump", "dump block missing $end at EOF")


def read_vcd(
    path,
    glitch_limit=0,
    *,
    mode="strict",
    on_diagnostic=None,
    period=None,
    tolerance=0,
    timing=None,
    toggle_coverage=False,
    assertions=None,
    on_value_change=None,
    on_signal_decl=None,
    assemble_buses=None,
    index_path=None,
    checkpoint_interval=10_000,
):
    """Return (signals, timescale, end_time), preserving the upstream API.

    Strict mode rejects the first invalid record. Tolerant mode reports and
    skips recoverable errors; ambiguous structural errors still abort.
    A diagnostic callback avoids keeping an unbounded list of errors.
    With toggle_coverage=True, each digital identifier tracks both directions
    per bit using only the selected time window.
    """
    if mode not in {"strict", "tolerant"}:
        raise ValueError("mode must be 'strict' or 'tolerant'")
    if on_diagnostic is None:
        def on_diagnostic(diagnostic):
            warnings.warn(str(diagnostic), RuntimeWarning, stacklevel=2)
    if checkpoint_interval < 1:
        raise ValueError("checkpoint_interval must be positive")
    if (index_path is None and assemble_buses is None and
            timing is not None and timing.start > 0):
        index_path = str(path) + ".vcdidx"
    # Checkpoints contain physical signal state only. A virtual bus needs all
    # preceding source updates to establish its carry-in value.
    index_data = load_index(path, index_path) if index_path and assemble_buses is None else None
    checkpoint_count = 0
    new_checkpoints = []

    def checkpoint_callback(time, offset, line, prior_time, signals):
        nonlocal checkpoint_count
        checkpoint_count += 1
        if checkpoint_count == 1 or checkpoint_count % checkpoint_interval == 0:
            new_checkpoints.append(capture_checkpoint(
                time, offset, line, prior_time, signals
            ))

    with open(path, "rb") as stream:
        parser = _Parser(
            Tokens(stream),
            mode,
            on_diagnostic,
            glitch_limit,
            period,
            tolerance,
            toggle_coverage,
            checkpoint_callback if index_path and index_data is None and assemble_buses is None else None,
            on_value_change,
            on_signal_decl,
        )
        parser.assertions = assertions
        parser.header()
        if assemble_buses:
            parser.bus_assembler = BusAssembler(
                assemble_buses,
                parser.declarations,
                parser.signals,
                period=period,
                tolerance=tolerance,
                toggle_coverage=toggle_coverage,
            )
        if assertions:
            assertions.bind(parser.signals)
        # Assertion evaluation depends on the complete preceding waveform
        # history, which is not represented in a VCD checkpoint. Keep the
        # sequential path whenever assertions are enabled.
        if (assertions is None and index_data is not None and
                timing is not None and timing.start > 0):
            checkpoint = nearest_checkpoint(index_data, timing.start)
            if checkpoint is not None:
                for code, state in checkpoint["states"].items():
                    if code in parser.signals:
                        stats = parser.signals[code]["stats"]
                        stats["has_changes"] = True
                        stats["previous_value"] = state[0]
                        stats["previous_time"] = state[1]
                        stats["all_unknown"] = all(ch in "xz" for ch in state[0])
                parser.now = checkpoint["prior_time"]
                parser.tokens.seek(checkpoint["offset"], checkpoint["line"])
        if timing is not None or glitch_limit > 0:
            parser.timing = TimingAnalyzer(parser.signals, timing or TimingOptions(), glitch_limit)
        if parser.bus_assembler is not None:
            parser.bus_assembler.timing = parser.timing
        parser.body()
        if parser.timing:
            parser.timing.finish()
    if index_path and index_data is None and mode == "strict" and assemble_buses is None:
        save_index(path, index_path, new_checkpoints, checkpoint_interval)
    return parser.signals, parser.timescale, parser.now
