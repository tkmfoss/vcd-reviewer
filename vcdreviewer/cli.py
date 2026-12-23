"""The command-line interface: reads the options and runs the report."""

import argparse
from decimal import Decimal, InvalidOperation
import sys

from vcdreviewer import __version__
from vcdreviewer.parser import VCDParseError, read_vcd
from vcdreviewer.report import build_report, render_report
from vcdreviewer.timing import TimingOptions


def percentage(text):
    try:
        value = Decimal(text)
    except InvalidOperation:
        value = None
    if value is None or not value.is_finite() or not 0 <= value <= 100:
        raise argparse.ArgumentTypeError("expected a percentage from 0 to 100")
    return value


def build_parser():
    parser = argparse.ArgumentParser(
        prog="vcdreviewer",
        description="A command-line analyzer for VCD waveform files.")
    parser.add_argument("-l", "--load", required=True, metavar="FILE",
                        help="VCD file to analyze")
    parser.add_argument("-c", "--clock", metavar="NAME",
                        help="clock signal name (default: clk or clock)")
    parser.add_argument("-g", "--glitch", type=int, default=0, metavar="N",
                        help="flag pulses shorter than N ticks and X/Z excursions up to N ticks")
    parser.add_argument("--from", dest="start", type=int, metavar="T1",
                        help="first tick to include (default: 0)")
    parser.add_argument("--to", dest="end", type=int, metavar="T2",
                        help="last tick to include (default: end of trace)")
    parser.add_argument("--setup", type=int, metavar="N",
                        help="flag data changes up to N ticks before or on a rising edge")
    parser.add_argument("--bus-skew", type=int, metavar="N",
                        help="flag different bus bits settling within N ticks")
    parser.add_argument("--toggle-coverage", action="store_true",
                        help="report digital bits that switched in both directions")
    parser.add_argument("--min-toggle-coverage", type=percentage, metavar="P",
                        help="fail below P percent overall (requires --toggle-coverage)")
    parser.add_argument("-f", "--format", choices=["text", "json", "csv"],
                        default="text",
                        help="report output format (default: text)")
    parser.add_argument("-o", "--output", metavar="FILE",
                        help="write report to FILE instead of stdout")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--strict", dest="mode", action="store_const",
                       const="strict", help="reject invalid VCD (default)")
    modes.add_argument("--tolerant", dest="mode", action="store_const",
                       const="tolerant", help="recover safe records; mark partial results")
    parser.set_defaults(mode="strict")
    parser.add_argument("-v", "--version", action="version",
                        version=f"vcdreviewer {__version__}")
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    if args.min_toggle_coverage is not None and not args.toggle_coverage:
        parser.error("--min-toggle-coverage requires --toggle-coverage")
    if args.glitch < 0:
        parser.error("--glitch must be nonnegative")
    timing = None
    if any(v is not None for v in (args.start, args.end, args.setup, args.bus_skew)):
        try:
            timing = TimingOptions(start=args.start or 0, end=args.end,
                                   setup=args.setup, bus_skew=args.bus_skew,
                                   clock=args.clock)
        except ValueError as error:
            parser.error(str(error))
    errors = 0

    def diagnostic(item):
        nonlocal errors
        errors += 1
        print(f"{args.load}: {item}", file=sys.stderr)

    try:
        signals, timescale, end_time = read_vcd(
            args.load, glitch_limit=args.glitch, mode=args.mode,
            on_diagnostic=diagnostic, timing=timing,
            toggle_coverage=args.toggle_coverage,
        )
    except OSError as error:
        sys.exit(f"vcdreviewer: cannot read file: {error}")
    except VCDParseError as error:
        sys.exit(f"vcdreviewer: {args.load}: {error}")
    except ValueError as error:
        parser.error(str(error))

    if timing and timing.start > end_time:
        parser.error("--from is beyond the end of the trace")

    if errors and args.format != "text":
        print("Partial report: JSON/CSV export suppressed; use --format text.",
              file=sys.stderr)
        sys.exit(2)

    report = build_report(
        args.load,
        signals,
        timescale,
        end_time,
        clock_name=args.clock,
        glitch_limit=args.glitch,
        timing=timing,
        toggle_coverage=args.toggle_coverage,
    )
    rendered = render_report(report, args.format)

    if errors:
        rendered = (f"PARTIAL REPORT: {errors} parsing error(s); "
                    f"metrics may be incomplete.\n{rendered}")

    if args.output:
        try:
            with open(args.output, "w", encoding="utf-8", newline="") as handle:
                handle.write(rendered)
                if not rendered.endswith("\n"):
                    handle.write("\n")
        except OSError as error:
            sys.exit(f"vcdreviewer: cannot write file: {error}")
    else:
        print(rendered)
    if errors:
        sys.exit(2)

    # Compare counts, not the rounded percentage displayed in the report.
    minimum = args.min_toggle_coverage
    if minimum is not None:
        coverage = report["toggle_coverage"]
        total = coverage["total_bits"]
        if not total:
            sys.exit("vcdreviewer: toggle coverage N/A (no digital bits)")
        if 100 * coverage["covered_bits"] < minimum * total:
            sys.exit(f"vcdreviewer: toggle coverage below {minimum}%")
