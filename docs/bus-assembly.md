# Logical bus reconstruction

VCD files can describe one logical vector using multiple scalar bit-selects or
non-overlapping vector slices. The opt-in `--assemble-bus` option reconstructs
the selected range as a virtual signal:

```bash
python3 vcd-reviewer.py -l design.vcd --assemble-bus 'tb.data[1:0]'
```

All source declarations must be in the same hierarchy and use the same base
reference. The declared indices must cover the selected range exactly once.
Ascending and descending ranges are supported, as are non-zero indices.
Missing bits, overlaps, width/range mismatches, real-valued sources, and
collisions with an existing signal name cannot silently produce a partial
bus; the request fails with a diagnostic.

Each bit starts as `X` until its source is first observed. Changes at one
timestamp are accumulated and published as one settled sample when the next
timestamp begins, or at EOF. The first settled sample is the baseline rather
than a transition. Later samples update the existing signal statistics.
With `--toggle-coverage`, the virtual bus is also included in per-bit coverage.

For `--from` / `--to` time windows, source events before the left boundary are
still replayed to establish the bus carry-in value, while only transitions in
the inclusive window are measured. Reconstruction is streaming: it stores
only the selected bus bits and the current source-to-bus mapping, not an event
history. The option is repeatable to assemble more than one bus.
