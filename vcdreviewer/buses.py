"""Opt-in reconstruction of logical buses from VCD bit and slice declarations."""

import re

from vcdreviewer.checks import new_signal_stats, update_signal_stats
from vcdreviewer.coverage import ToggleCoverage


_TARGET = re.compile(r"^(?P<name>.+)\[(?P<left>[+-]?\d+)(?::(?P<right>[+-]?\d+))?\]$")
_RANGE = re.compile(r"^\[(?P<left>[+-]?\d+)(?::(?P<right>[+-]?\d+))?\]$")
_MAX_BUS_WIDTH = 1_000_000


def _indices(left, right):
    step = 1 if right >= left else -1
    return list(range(left, right + step, step))


def _source_range(declaration, target_min, target_max):
    """Return source indices in VCD value order without expanding invalid ranges."""
    width = declaration["width"]
    raw_range = declaration["range"]
    if raw_range:
        match = _RANGE.fullmatch(raw_range)
        if match is None:
            return None
        left = int(match.group("left"))
        right = int(match.group("right") or left)
    elif width > 1:
        left, right = width - 1, 0
    else:
        return None

    count = abs(right - left) + 1
    if count != width:
        overlaps = max(min(left, right), target_min) <= min(max(left, right), target_max)
        if overlaps:
            raise ValueError(
                f"source {declaration['name']!r} declares {raw_range or '[implicit range]'} "
                f"({count} indices) but has width {width}"
            )
        return None
    return _indices(left, right)


class BusAssembler:
    """Map source VCD bits to virtual buses and settle once per timestamp."""

    def __init__(
        self, specifications, declarations, signals, *,
        period=None, tolerance=0, toggle_coverage=False,
    ):
        self.buses = []
        self.by_code = {}
        self.timing = None
        # Every declaration's display name is an existing VCD name. This
        # includes ranges written after the reference, e.g. "$var wire 4 !
        # data [3:0] $end", as well as ranges embedded in the reference.
        declared_names = {item["name"] for item in declarations}
        requested = set()

        for bus_number, specification in enumerate(specifications):
            if not isinstance(specification, str):
                raise ValueError("--assemble-bus expects a hierarchical name and range")
            match = _TARGET.fullmatch(specification)
            if match is None:
                raise ValueError(
                    f"invalid bus {specification!r}; expected HIERARCHICAL_NAME[MSB:LSB]"
                )

            base_name = match.group("name")
            left = int(match.group("left"))
            right = int(match.group("right") or left)
            width = abs(right - left) + 1
            if width < 1 or width > _MAX_BUS_WIDTH:
                raise ValueError(
                    f"bus {specification!r} width must be between 1 and {_MAX_BUS_WIDTH}"
                )
            if specification in requested:
                raise ValueError(f"bus {specification!r} was selected more than once")
            requested.add(specification)

            if specification in declared_names:
                raise ValueError(
                    f"bus {specification!r} collides with an existing signal name"
                )

            target_indices = _indices(left, right)
            target_positions = {
                declared_index: position
                for position, declared_index in enumerate(target_indices)
            }
            target_min, target_max = min(target_indices), max(target_indices)
            owners = {}
            mappings = {}
            for declaration in declarations:
                if declaration["base_name"] != base_name or declaration["real"]:
                    continue

                source_indices = _source_range(declaration, target_min, target_max)
                if source_indices is None:
                    continue

                source_mapping = []
                code = declaration["code"]
                for source_position, declared_index in enumerate(source_indices):
                    target_position = target_positions.get(declared_index)
                    if target_position is None:
                        continue
                    identity = (code, source_position)
                    previous = owners.get(declared_index)
                    if previous is not None and previous[0] != identity:
                        raise ValueError(
                            f"bus {specification!r} has overlapping source declarations "
                            f"for bit [{declared_index}]: {previous[1]!r} and "
                            f"{declaration['name']!r}"
                        )
                    owners[declared_index] = (identity, declaration["name"])
                    if previous is None:
                        source_mapping.append((source_position, target_position))

                if source_mapping:
                    mappings.setdefault(code, set()).update(source_mapping)

            missing = [index for index in target_indices if index not in owners]
            if missing:
                labels = ", ".join(f"[{index}]" for index in missing)
                raise ValueError(
                    f"bus {specification!r} is missing source coverage for bit(s): {labels}"
                )

            internal_code = f"\x00assembled_bus_{bus_number}"
            while internal_code in signals:
                internal_code += "_"

            stats = new_signal_stats(period=period, tolerance=tolerance)
            if toggle_coverage:
                stats["coverage"] = ToggleCoverage(width, f"[{left}:{right}]")
            signal = {"name": specification, "width": width, "stats": stats}
            signals[internal_code] = signal

            bus_record = {
                "code": internal_code,
                "signal": signal,
                "bits": ["x"] * width,
                "dirty": False,
            }
            self.buses.append(bus_record)
            for code, source_mapping in mappings.items():
                self.by_code.setdefault(code, []).append(
                    (bus_record, tuple(sorted(source_mapping)))
                )

    def update(self, source_code, value):
        """Apply a source update without retaining event history."""
        for bus, mapping in self.by_code.get(source_code, ()):
            for source_position, target_position in mapping:
                bus["bits"][target_position] = value[source_position]
            bus["dirty"] = True

    def flush(self, time):
        """Publish one settled sample for each bus touched at this timestamp."""
        for bus in self.buses:
            if not bus["dirty"]:
                continue
            bus["dirty"] = False
            value = "".join(bus["bits"])
            signal = bus["signal"]
            stats = signal["stats"]
            previous = stats["previous_value"]

            if previous is None:
                # Do not establish a baseline from an observation beyond the
                # selected right boundary; ordinary signals ignore it too.
                if (self.timing is not None and self.timing.options.end is not None
                        and time > self.timing.options.end):
                    continue
                # The first settled sample establishes the baseline, not a transition.
                stats["has_changes"] = True
                stats["previous_value"] = value
                if self.timing is None or time >= self.timing.options.start:
                    stats["previous_time"] = time
                stats["all_unknown"] = all(bit in "xz" for bit in value)
                continue
            if value == previous:
                continue

            if self.timing is not None:
                self.timing.update(bus["code"], signal, time, value, False)
            else:
                update_signal_stats(stats, time, value)
