"""Building and printing the report."""

import csv
import io
import json

from vcdreviewer.checks import find_clock
from vcdreviewer.coverage import totals


def format_freq(hz):
    """Turn 100000000.0 into '100 MHz'."""
    if hz >= 1e9:
        return f"{hz / 1e9:g} GHz"
    if hz >= 1e6:
        return f"{hz / 1e6:g} MHz"
    if hz >= 1e3:
        return f"{hz / 1e3:g} kHz"
    return f"{hz:g} Hz"


TIMING_LABELS = {
    "setup": "setup violation(s)",
    "bus_skew": "bus skew event(s)",
    "transient_xz": "transient X/Z excursion(s)",
}


def build_report(path, signals, timescale, end_time, clock_name=None,
                 glitch_limit=0, timing=None, toggle_coverage=False):
    """Collect waveform metrics and warnings into a format-agnostic dictionary."""
    clock = find_clock(signals, timing.clock if timing and timing.clock else clock_name)
    window = {}
    if timing:
        stop = min(end_time, timing.end) if timing.end is not None else end_time
        window = {"window_start": timing.start, "window_end": stop,
                  "setup": timing.setup, "bus_skew": timing.bus_skew}
        end_time = stop - timing.start
    total_changes = 0
    covered_bits = total_bits = 0
    warnings = 0
    signal_rows = []
    glitches_list = []

    for sig in signals.values():
        stats = sig["stats"]
        toggles = stats["toggle_count"]
        total_changes += toggles
        notes = []
        sig_warnings = []

        is_clock = sig is clock
        clock_details = None
        if is_clock:
            edge_count = stats["rising_edge_count"]
            notes.append(f"{edge_count} rising edges")
            freq_hz = None
            freq_display = None
            if edge_count >= 2:
                period = (
                    (stats["last_rising_edge"] - stats["first_rising_edge"])
                    / (edge_count - 1)
                    * timescale
                )
                if period > 0:
                    freq_hz = 1 / period
                    freq_display = format_freq(freq_hz)
                    notes.append(freq_display)
            clock_details = {
                "rising_edges": edge_count,
                "frequency_hz": freq_hz,
                "frequency": freq_display,
            }

        stuck_xz = bool(stats["has_changes"] and stats["all_unknown"])
        if stuck_xz:
            notes.append("WARNING: stuck at X/Z")
            sig_warnings.append("stuck at X/Z")
            warnings += 1

        glitch_count = 0
        if glitch_limit > 0 and sig["width"] == 1:
            glitch_count = stats["glitch_count"]
            if glitch_count > 0:
                notes.append(f"WARNING: {glitch_count} glitch(es)")
                sig_warnings.append(f"{glitch_count} glitch(es)")
                warnings += glitch_count
                glitches_list.append(
                    {
                        "signal": sig["name"],
                        "count": glitch_count,
                        "limit": glitch_limit,
                    }
                )

        events = stats.get("timing", {})
        for kind, details in events.items():
            message = (f"{details['count']} {TIMING_LABELS[kind]} "
                       f"(first at {details['first']})")
            notes.append("WARNING: " + message)
            sig_warnings.append(message)
            warnings += details["count"]

        if sig_warnings:
            status = "; ".join(sig_warnings)
        elif is_clock:
            status = "clock"
        else:
            status = "ok"

        coverage = None
        if "coverage" in stats:
            coverage = stats["coverage"].summary()
            covered_bits += coverage["covered_bits"]
            total_bits += coverage["total_bits"]

        signal_rows.append(
            {
                "name": sig["name"],
                "width": sig["width"],
                "toggles": toggles,
                "is_clock": is_clock,
                "clock": clock_details,
                "stuck_xz": stuck_xz,
                "glitches": glitch_count,
                "warnings": sig_warnings,
                "notes": notes,
                "status": status,
                **({"toggle_coverage": coverage} if coverage else {}),
                **({"timing": events} if events or timing else {}),
            }
        )

    report = {
        "metadata": {
            "file": str(path),
            "timescale": timescale,
            "duration": end_time,
            **window,
            "clock_signal": clock["name"] if clock else None,
            "glitch_limit": glitch_limit,
            "signal_count": len(signals),
            "total_changes": total_changes,
            "warning_count": warnings,
        },
        "signals": signal_rows,
        "glitches": glitches_list,
    }
    if toggle_coverage or total_bits:
        report["toggle_coverage"] = totals(covered_bits, total_bits)
    return report


def coverage_text(coverage):
    if not coverage["total_bits"]:
        return "N/A (no digital bits)"
    text = (f"{coverage['covered_bits']}/{coverage['total_bits']} bits covered "
            f"({coverage['percent']:.6g}%)")
    for key, label in (("missing_rise", "rise"), ("missing_fall", "fall"),
                       ("missing_both", "both directions")):
        if coverage.get(key):
            text += f" · missing {label} on " + ", ".join(coverage[key])
    return text


def format_text_report(report):
    """Render the standard aligned plain-text report."""
    meta = report["metadata"]
    signals = report["signals"]
    signal_width = (
        max(22, max((len(sig["name"]) for sig in signals), default=0)) + 2
    )

    lines = [
        f"File: {meta['file']}   Duration: {meta['duration']} time units",
        "",
        f"{'Signal':<{signal_width}}{'Width':<7}{'Toggles':<9}Notes",
    ]
    if "window_start" in meta:
        lines.insert(1, f"Window: [{meta['window_start']}, {meta['window_end']}] ticks")
    for sig in signals:
        lines.append(
            f"{sig['name']:<{signal_width}}"
            f"{sig['width']:<7}"
            f"{sig['toggles']:<9}"
            f"{', '.join(sig['notes'])}"
        )
        if "toggle_coverage" in sig:
            lines.append("  " + coverage_text(sig["toggle_coverage"]))
    lines.append("")
    if "toggle_coverage" in report:
        lines.append("Toggle coverage: " + coverage_text(report["toggle_coverage"]))
    lines.append(
        f"Summary: {meta['signal_count']} signals, "
        f"{meta['total_changes']} value changes, "
        f"{meta['warning_count']} warning(s)"
    )
    return "\n".join(lines)


def format_json_report(report):
    """Serialize the report dictionary as formatted JSON."""
    return json.dumps(report, indent=2)


def format_csv_report(report):
    """Serialize per-signal metrics as CSV rows."""
    buffer = io.StringIO()
    fieldnames = ["signal", "width", "toggles", "glitch", "status"]
    meta = report["metadata"]
    window = "window_start" in meta
    if window:
        fieldnames.extend(["window_start", "window_end", "rising_edges", "frequency_hz"])
    kinds = [kind for kind in ("setup", "bus_skew") if meta.get(kind) is not None]
    if (window and meta["glitch_limit"]) or any(
        "transient_xz" in row.get("timing", {}) for row in report["signals"]
    ):
        kinds.append("transient_xz")
    for kind in kinds:
        fieldnames.extend([kind + "_count", kind + "_first"])
    overall = report.get("toggle_coverage")
    if overall:
        fieldnames.extend(["covered_bits", "coverage_percent", "missing_rise",
                           "missing_fall", "missing_both", "overall_covered_bits",
                           "overall_total_bits", "overall_coverage_percent"])
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    for sig in report["signals"]:
        extra = {}
        if window:
            clock = sig["clock"] or {}
            extra.update(window_start=meta["window_start"], window_end=meta["window_end"],
                         rising_edges=clock.get("rising_edges"),
                         frequency_hz=clock.get("frequency_hz"))
        for kind in kinds:
            event = sig.get("timing", {}).get(kind, {})
            extra[kind + "_count"] = event.get("count", 0)
            extra[kind + "_first"] = event.get("first")
        if overall:
            extra.update(overall_covered_bits=overall["covered_bits"],
                         overall_total_bits=overall["total_bits"],
                         overall_coverage_percent=overall["percent"] if overall["total_bits"] else "N/A")
            coverage = sig.get("toggle_coverage")
            if coverage:
                extra.update(covered_bits=coverage["covered_bits"],
                             coverage_percent=coverage["percent"])
                for key in ("missing_rise", "missing_fall", "missing_both"):
                    extra[key] = " ".join(coverage[key])
        writer.writerow(
            {
                **extra,
                "signal": sig["name"],
                "width": sig["width"],
                "toggles": sig["toggles"],
                "glitch": sig["glitches"],
                "status": sig["status"],
            }
        )
    return buffer.getvalue()


def format_report(path, signals, timescale, end_time, clock_name=None,
                  glitch_limit=0, fmt="text", timing=None):
    """Build and serialize a report in 'text', 'json', or 'csv' format."""
    report = build_report(
        path, signals, timescale, end_time,
        clock_name=clock_name, glitch_limit=glitch_limit, timing=timing,
    )
    return render_report(report, fmt)


def render_report(report, fmt):
    """Serialize an already built report, including any optional metrics."""
    if fmt == "json":
        return format_json_report(report)
    if fmt == "csv":
        return format_csv_report(report)
    if fmt == "text":
        return format_text_report(report)
    raise ValueError(f"Unsupported format: {fmt}")


def print_report(path, signals, timescale, end_time, clock_name=None, glitch_limit=0):
    """Print one line per signal, then a summary line."""
    print(
        format_report(
            path, signals, timescale, end_time,
            clock_name=clock_name, glitch_limit=glitch_limit, fmt="text",
        )
    )
