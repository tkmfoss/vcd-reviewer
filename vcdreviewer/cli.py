"""The command-line interface: reads the options and runs the report."""

import argparse
from decimal import Decimal, InvalidOperation
import sys

from vcdreviewer import __version__
from vcdreviewer.parser import VCDParseError, read_vcd
from vcdreviewer.diff import compare_vcd, render_diff_report
from vcdreviewer.assertions import AssertionSuite, PROTOCOLS, rule_specs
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
    parser.add_argument(
       "--compare",
        metavar="FILE",
        help="baseline VCD file to compare against the loaded target",
    )
    parser.add_argument(
        "--fail-on-diff",
        action="store_true",
        help="exit nonzero when waveform differences are detected",
    )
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
    parser.add_argument(
        "--assemble-bus", action="append", default=[], metavar="HIERARCHICAL_NAME[RANGE]",
        help="reconstruct a logical bus like tb.data[1:0] (repeatable)",
    )
    parser.add_argument("--toggle-coverage", action="store_true",
                        help="report digital bits that switched in both directions")
    parser.add_argument("--min-toggle-coverage", type=percentage, metavar="P",
                        help="fail below P percent overall (requires --toggle-coverage)")
    parser.add_argument("-f", "--format", choices=["text", "json", "csv"],
                        default="text",
                        help="report output format (default: text)")
    parser.add_argument("-o", "--output", metavar="FILE",
                        help="write report to FILE instead of stdout")
    checks = parser.add_argument_group("waveform assertions")
    checks.add_argument("--assert", dest="assertions", action="append", default=[],
                        metavar="EXPR", help="check a predicate or bounded implication (repeatable)")
    checks.add_argument("--rules", action="append", default=[], metavar="FILE",
                        help="read a JSON rule suite")
    checks.add_argument("--protocol", action="append", choices=PROTOCOLS, default=[],
                        help="check a handshake (repeatable)")
    checks.add_argument("--bind", action="append", default=[], metavar="ALIAS=SIGNAL,...",
                        help="map rule signal names to VCD references")
    checks.add_argument("--reset", metavar="SIGNAL", help="clear history and pending checks")
    checks.add_argument("--reset-active", choices=("high", "low"), help="default: high")
    checks.add_argument("--fail-on-violation", action="store_true",
                        help="exit nonzero after writing a failing assertion report")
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
    if args.fail_on_diff and not args.compare:
        parser.error("--fail-on-diff requires --compare")

    if args.compare:
        incompatible = []

        if args.clock is not None:
            incompatible.append("--clock")
        if args.glitch:
            incompatible.append("--glitch")
        if args.period is not None:
            incompatible.append("--period")
        if args.tolerance:
            incompatible.append("--tolerance")
        if any(v is not None for v in (
            args.start, args.end, args.setup, args.bus_skew
        )):
            incompatible.append("timing options")
        if args.toggle_coverage or args.min_toggle_coverage is not None:
            incompatible.append("toggle coverage options")
        if args.assemble_bus:
            incompatible.append("--assemble-bus")
        if any((
            args.assertions, args.rules, args.protocol, args.bind,
            args.reset, args.reset_active, args.fail_on_violation
        )):
            incompatible.append("assertion options")

        if incompatible:
            parser.error(
                "--compare cannot be combined with: "
                + ", ".join(incompatible)
            )
    if args.compare:
        errors = 0

        def comparison_diagnostic(item):
            nonlocal errors
            errors += 1
            print(f"vcdreviewer: {item}", file=sys.stderr)

        try:
            report = compare_vcd(
                args.compare,
                args.load,
                mode=args.mode,
                on_diagnostic=comparison_diagnostic,
            )
        except OSError as error:
            sys.exit(f"vcdreviewer: cannot read file: {error}")
        except VCDParseError as error:
            sys.exit(f"vcdreviewer: {error}")
        except ValueError as error:
            parser.error(str(error))

        if errors and args.format != "text":
            print(
                "Partial report: JSON/CSV export suppressed; "
                "use --format text.",
                file=sys.stderr,
            )
            sys.exit(2)

        rendered = render_diff_report(report, args.format)

        if errors:
            rendered = (
                f"PARTIAL REPORT: {errors} parsing error(s); "
                f"metrics may be incomplete.\n{rendered}"
            )

        if args.output:
            try:
                with open(
                    args.output, "w", encoding="utf-8", newline=""
                ) as handle:
                    handle.write(rendered)
                    if not rendered.endswith("\n"):
                        handle.write("\n")
            except OSError as error:
                sys.exit(f"vcdreviewer: cannot write file: {error}")
        else:
            print(rendered)

        if errors:
            sys.exit(2)

        if args.fail_on_diff and report["has_differences"]:
            sys.exit(1)

        return
    if args.min_toggle_coverage is not None and not args.toggle_coverage:
        parser.error("--min-toggle-coverage requires --toggle-coverage")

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
    if args.reset_active and not args.reset:
        parser.error("--reset-active requires --reset")
    try:
        specs = rule_specs(args)
    except (ValueError, OSError, RecursionError) as error:
        parser.error(f"invalid assertion rules: {error}")
    suite = AssertionSuite(specs, args.clock, timing) if specs else None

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
            assertions=suite,
            toggle_coverage=args.toggle_coverage,
            assemble_buses=args.assemble_bus or None,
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
        period=args.period,
        tolerance=args.tolerance,
        timing=timing,
        toggle_coverage=args.toggle_coverage,
    )
    if suite:
        report["assertions"] = suite.finish(end_time)

    if args.period is not None and report["metadata"]["clock_signal"] is None:
        parser.error("--period requires a clock signal, but none was found.")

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
    if args.fail_on_violation and any(row["failed"] for row in report["assertions"]):
        sys.exit(1)
