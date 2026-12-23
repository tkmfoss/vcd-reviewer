"""The command-line interface: reads the options and runs the report."""

import argparse
import sys

from vcdreviewer import __version__
from vcdreviewer.parser import VCDParseError, read_vcd
from vcdreviewer.report import format_report, print_report
from vcdreviewer.timing import TimingOptions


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
    parser.add_argument(
        "--period",
        type=float,
        default=None,
        help="Expected clock period in VCD time units.",
    )
    parser.add_argument(
        "--tolerance",
        type=float,
        default=0,
        help="Allowed clock period deviation in VCD time units.",
    )
    parser.add_argument("--from", dest="start", type=int, metavar="T1",
                        help="first tick to include (default: 0)")
    parser.add_argument("--to", dest="end", type=int, metavar="T2",
                        help="last tick to include (default: end of trace)")
    parser.add_argument("--setup", type=int, metavar="N",
                        help="flag data changes up to N ticks before or on a rising edge")
    parser.add_argument("--bus-skew", type=int, metavar="N",
                        help="flag different bus bits settling within N ticks")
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

    if args.glitch < 0:
        parser.error("--glitch must be nonnegative")

    if args.period is not None and args.period <= 0:
        raise SystemExit("Error: --period must be greater than 0.")

    if args.tolerance < 0:
        raise SystemExit("Error: --tolerance cannot be negative.")

    if args.period is None and args.tolerance != 0:
        raise SystemExit("Error: --tolerance requires --period.")

    errors = 0
    timing = None
    if any(v is not None for v in (args.start, args.end, args.setup, args.bus_skew)):
        try:
            timing = TimingOptions(
                start=args.start or 0,
                end=args.end,
                setup=args.setup,
                bus_skew=args.bus_skew,
                clock=args.clock,
            )
        except ValueError as error:
            parser.error(str(error))

    def diagnostic(item):
        nonlocal errors
        errors += 1
        print(f"{args.load}: {item}", file=sys.stderr)

    try:
        signals, timescale, end_time = read_vcd(
            args.load,
            glitch_limit=args.glitch,
            mode=args.mode,
            on_diagnostic=diagnostic,
            period=args.period,
            tolerance=args.tolerance,
            timing=timing,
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

    if args.format == "text" and not args.output and not errors:
        print_report(
            args.load,
            signals,
            timescale,
            end_time,
            clock_name=args.clock,
            glitch_limit=args.glitch,
            period=args.period,
            tolerance=args.tolerance,
            timing=timing,
        )
        return

    rendered = format_report(
        args.load,
        signals,
        timescale,
        end_time,
        clock_name=args.clock,
        glitch_limit=args.glitch,
        period=args.period,
        tolerance=args.tolerance,
        fmt=args.format,
        timing=timing,
    )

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
