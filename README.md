# VCD Reviewer 🔍



<p align="center">
  <strong>A fast, friendly command-line reviewer for VCD waveform files.</strong>
</p>

<p align="center">
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/python-3.10%2B-blue.svg" alt="Python 3.10+"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green.svg" alt="MIT License"></a>
</p>

VCD Reviewer loads a Value Change Dump (`.vcd`) file produced by a Verilog/SystemVerilog simulator and prints a quick, readable summary of what happened in the simulation: which signals exist, how wide they are, how often they toggle, and whether anything looks suspicious. It is a small command-line tool for hardware design students, FPGA/ASIC developers, and anyone who wants a fast sanity check of a waveform without opening a full waveform viewer.

The project is maintained for the **FOSSSoC-S1** contribution season (December phase), hosted by TKM FOSS.

## Preview

```text
$ python3 vcd-reviewer.py --load examples/sample.vcd
File: examples/sample.vcd   Duration: 50 time units

Signal                Width  Toggles  Notes
tb.clk                1      10       5 rising edges, 100 MHz
tb.reset              1      0
tb.data               4      3

Summary: 3 signals, 13 value changes, 0 warning(s)
```

## Features

- Load a VCD file with a single command.
- Report the total simulation duration in time units.
- List every signal with its full hierarchical name (e.g. `tb.clk`).
- Show the bit width of each signal.
- Count how many times each signal toggles.
- Count rising edges on clock-like signals and estimate their frequency.
- Detect individual short and long clock cycles using an expected period and optional tolerance.
- Detect the clock automatically (a signal named `clk` or `clock`), or choose it with `-c`.
- Warn about signals that only ever hold unknown (`X`) or high-impedance (`Z`) values.
- Optionally detect short-duration pulses using a configurable time threshold (`-g`).
- Reconstruct selected logical buses from separately declared bits and vector slices with `--assemble-bus`.
- Show the tool version with `-v`.
- Print a summary line with the number of signals, total value changes, and warnings.
- Clear error messages when required arguments are missing.
- Simple command-line interface with built-in help.

## Tech Stack

|         Area           |   Technology   |
|------------------------|----------------|
| Language               | Python 3.10+   |
| Command line           | argparse       |
| Testing                | pytest         |
| Continuous integration | GitHub Actions |

## Project Structure

```text
vcd-reviewer/
│
├── .github/
│   └── workflows/
│       └── tests.yml
│
├── examples/
│   └── sample.vcd
│
├── tests/
│   └── test_cli.py
│
├── vcdreviewer/
│   ├── __init__.py
│   ├── __main__.py
│   ├── cli.py
│   ├── parser.py
│   ├── checks.py
│   └── report.py
│
├── .gitignore
├── LICENSE
├── README.md
├── CONTRIBUTING.md
├── CODE_OF_CONDUCT.md
├── requirements-dev.txt
└── vcd-reviewer.py            
```

## Prerequisites

- **Python 3.10 or newer**
- **pip**
- **Git** (to clone the repository)
- A `.vcd` file to review (a sample is included in `examples/`)

## Installation

1. Clone the repository:

   ```bash
  git clone https://github.com/tkmfoss/vcd-reviewer.git
  cd vcd-reviewer
   ```

2. Create and activate a virtual environment:

   ```bash
   python3 -m venv .venv
   ```

   Linux and macOS:

   ```bash
   source .venv/bin/activate
   ```

   Windows PowerShell:

   ```powershell
   .venv\Scripts\Activate.ps1
   ```

3. The tool itself needs no extra packages. For development and for running the
   test suite, install the development dependencies:

   ```bash
   pip install -r requirements-dev.txt
   ```

## Running the Application

Review a VCD file:

```bash
python3 vcd-reviewer.py --load examples/sample.vcd
```

Show the built-in help:

```bash
python3 vcd-reviewer.py --help
```

The `-l` / `--load` argument is required. Running the tool without it prints:

```text
vcdreviewer: error: the following arguments are required: -l/--load
```

### Command-line options

|      Option       |                  Description                         |
|-------------------|------------------------------------------------------|
| `-l`, `--load`    | Path to the VCD file to review (required)            |
| `-c`, `--clock`   | Clock signal name (default: `clk` or `clock`)        |
| `-g`, `--glitch`  | Flag short pulses and temporary X/Z values (default: off) |
| `--period`        | Expected clock period in VCD time units (default: off) |
| `--tolerance`     | Allowed deviation from the expected period (default: 0; requires `--period`) |
| `--from T1`       | Start at tick T1, inclusive (default: 0) |
| `--to T2`         | Stop at tick T2, inclusive (default: last timestamp) |
| `--setup N`       | Check data changes up to N ticks before a rising clock edge |
| `--bus-skew N`    | Check bus bits settling across distinct ticks at most N ticks apart |
| `--assemble-bus NAME[RANGE]` | Reconstruct a logical bus from separately declared bits/slices (repeatable) |
| `--toggle-coverage` | Report bits that switched both ways |
| `--min-toggle-coverage P` | Require at least P percent overall coverage (0–100, requires `--toggle-coverage`) |
| `--strict`        | Reject invalid VCD records (default) |
| `--tolerant`      | Recover safe records; label partial results |
| `-v`, `--version` | Show version information |
| `-h`, `--help`    | Show the help text |

### Clock cycle detection

Use `--period` to specify the expected clock period in VCD time units.
The optional `--tolerance` allows a deviation from that period.

```bash
python -m vcdreviewer -l examples/sample.vcd --period 10
python -m vcdreviewer -l examples/sample.vcd --period 10 --tolerance 1
### Checking per-bit toggle coverage

```bash
python3 vcd-reviewer.py -l examples/coverage.vcd --toggle-coverage
```

Both four-bit buses in this example have three recorded values. Checking
each bit shows which ones the testbench exercised in both directions.

| Signal | Values | Covered bits | Missing both directions |
| --- | --- | --- | --- |
| `tb.partial` | `0000 → 0001 → 0000` | 1/4 (25%) | `[3:1]` |
| `tb.full` | `0000 → 1111 → 0000` | 4/4 (100%) | None |

A bit needs both a direct `0 → 1` and a direct `1 → 0`. An initial sample
or repeated value earns no credit. X and Z interrupt only the affected
bit. For example, `0 → X → 1` earns no rise. Previously observed directions
are retained. Changes at the same tick are processed in file order.
With a [time window](#inspecting-a-time-window), earlier levels establish
the initial state and only transitions in the inclusive window earn credit.

The overall result is **5/8 bits (62.5%)**. Each digital identifier counts
once, including idle bits. Real signals are excluded. The parser stores
one extra byte per digital bit when enabled, regardless of trace length.

```bash
python3 vcd-reviewer.py -l examples/coverage.vcd --toggle-coverage \
  --min-toggle-coverage 75 --format json --output coverage.json
```

This writes the report and exits with status 1 because 62.5% is below
75%. A target of 62.5% passes. With no digital bits, coverage is N/A
(JSON `null`) and any requested minimum fails. Invalid options and
partial reports keep their existing error behavior.

JSON adds `toggle_coverage` to the report and each digital signal. CSV
repeats the overall totals on each row. The ranges in `missing_rise`,
`missing_fall` and `missing_both` are mutually exclusive. They use declared
bit indices when the range matches the width, otherwise positions run
from `width - 1` down to 0. Without `--toggle-coverage` the original
output is unchanged.

### Persistent time-window index

When a time-window query uses `--from N` with `N > 0`, VCD Reviewer
automatically maintains a disposable sidecar index at
`<input-file>.vcdidx`. The first query scans the file and records periodic
checkpoints (every 10,000 timestamp records by default). Each checkpoint stores
the byte offset, source line, timestamp, and the signal values immediately
before that timestamp. Later queries validate the source fingerprint and use
binary search to resume from the latest checkpoint strictly before the requested
start tick. Events at the exact left boundary—including repeated timestamp
records—are therefore always replayed.

The index is a cache, not source data. It is written atomically, ignored by Git,
and safely rebuilt if it is malformed or the source file's size, modification
time, or edge-content fingerprint changes. Delete the sidecar to force a rebuild.
The Python API also accepts `index_path=` and `checkpoint_interval=` in
`read_vcd()` to select a custom sidecar or checkpoint frequency. Set
`index_path=False` only if you want to manage indexing externally; omitting it
keeps the normal API behaviour.

The index is most useful for repeated analyses of large files with different
nonzero `--from` values. The initial run still has to scan the complete VCD to
build the index; subsequent runs only replay the suffix from the nearest earlier
checkpoint. Queries starting at tick zero retain the normal sequential path.

### Inspecting a time window

```bash
python3 vcd-reviewer.py -l examples/sample.vcd --from 5 --to 35 --setup 0 --bus-skew 1 -g 3
```

The sample has four rising edges in this window, including the edges at ticks
5 and 35. The clock runs at 100 MHz. The data bus changes on three of those
edges, first at tick 15. Use `--format json` or `--format csv` to export the
same observations.

All limits use nonnegative integer VCD ticks. The start must precede an
explicit end. An end beyond the trace is clipped to the last timestamp.
Earlier records establish the starting levels without adding to the counts.
The parser still validates the entire file. Reported timestamps are absolute,
while duration is the elapsed time inside the window.

- **Setup.** Select a one-bit digital clock with `-c` (short or hierarchical
  name), or use automatic clock detection. A digital data change in
  `[edge - N, edge]` counts once, even when setup intervals overlap. With
  `--setup 0`, only coincidences count, in either file order. The analyzer
  retains unmatched changes within the lookback and discards older ones.
- **Bus skew.** Writes at the same tick form one net bus update. A pair of
  consecutive known updates counts if at least one bit settles in the first
  update and a different bit changes in the second within N ticks. Repeated
  flips of the same bit do not count. An unknown value interrupts the pair.
- **Short pulses and X/Z.** A positive `-g N` checks scalar pulses shorter
  than N ticks. It also reports a separate transient when a known scalar or
  vector contains any X/Z and becomes fully known again within N ticks,
  including exactly N. A short scalar X/Z pulse can meet both checks.
  Truncating a pulse at a window boundary does not create a glitch. A signal
  that stays entirely unknown still gets the separate stuck warning.

Text warnings include counts and first offending ticks. JSON reports window
bounds in `metadata` and findings under each signal's `timing` object, keyed
by `setup`, `bus_skew` or `transient_xz`. Each finding has `count` and
`first`. CSV adds window and clock columns with the new flags, plus
`_count` and `_first` columns for the timing checks.

### Checking protocol behavior

```sh
python3 vcd-reviewer.py -l examples/protocol.vcd --protocol valid-ready --protocol req-ack
```

Use `--assert` for inline expressions, `--rules` for JSON suites and
`--fail-on-violation` to fail a CI run after saving the report.
See [waveform assertions](docs/assertions.md) for sampling, reset,
signal bindings, timing windows and examples.

### Parser validation and recovery

```bash
python vcd-reviewer.py --load examples/sample.vcd --strict
python vcd-reviewer.py --load damaged.vcd --tolerant
```

Strict mode (the default) stops at the first invalid record. Tolerant mode skips
recoverable records, prints line-numbered diagnostics to stderr, and marks text
reports as PARTIAL, including reports saved with `--output`. A partial report
contains observations from accepted records, not a complete reconstruction:
timing and transition statistics may be incomplete or inaccurate across skipped
data. To avoid silently exporting incomplete metrics in the existing structured
schemas, JSON and CSV export are suppressed if parsing produced recoverable
errors. Use `--format text` to inspect partial results instead. Valid JSON/CSV
exports are unchanged.

Exit codes:

- 0: complete parse without diagnostics.
- 1: fatal parse error, strict rejection, or file I/O failure; no report.
- 2: recoverable errors (partial text report or suppressed structured export);
  also argparse's standard usage error code.

The existing `read_vcd(path, glitch_limit=0)` return tuple is unchanged.
Use `mode="tolerant", on_diagnostic=callback` for programmatic recovery. The
callback receives immutable Diagnostic objects (`line`, `category`, `message`,
`fatal`). Without a callback, recoverable errors emit RuntimeWarning. Fatal
errors raise VCDParseError with a diagnostic attribute.

Malformed timestamps quarantine following changes until a valid nondecreasing
timestamp. Invalid declarations and values are validated before mutating signal
statistics. Missing vector identifiers preserve likely next record boundaries.
Ambiguous structural errors (invalid scale, broken scope structure, missing
header terminator, unsupported directives) abort instead of guessing. Declared
identifier codes take precedence in vector/real identifier positions; malformed
input may be inherently ambiguous when a code resembles a record. Metadata is
consumed until `$end`, not interpreted as waveform events.

The existing 1 ns default for missing timescale, legacy trailing standalone
`$end`, vector normalization, compatible alias behavior, and online statistics
are retained. Standard timescale multipliers are 1, 10, and 100. Defensive limits
are 1,000,000 bits per signal and timestamps up to 2^64-1. Unsupported
simulator-specific extensions, including nonnumeric real tokens, are rejected.
This is not a complete IEEE conformance implementation. Dump-control availability
semantics and alias redesign are outside this change.

### Understanding the output

```text
File: examples/sample.vcd   Duration: 50 time units

Signal                Width  Toggles  Notes
tb.clk                1      10       5 rising edges, 100 MHz
tb.reset              1      0
tb.data               4      3

Summary: 3 signals, 13 value changes, 0 warning(s)
```

|   Field   |                            Meaning                                          |
|-----------|-----------------------------------------------------------------------------|
| `File`    | The VCD file that was loaded                                                |
| `Duration`| Length of the simulation, in the time units of the VCD file                 |
| `Signal`  | Full hierarchical name of the signal                                        |
| `Width`   | Number of bits in the signal                                                |
| `Toggles` | Number of value changes recorded for the signal                             |
| `Notes`   | Extra observations, such as rising edge count and estimated clock frequency |
| `Summary` | Total signals, total value changes, and number of warnings raised           |

In the sample above, `tb.clk` changes 10 times, giving 5 rising edges and an estimated clock of 100 MHz. `tb.reset` never changes during the run, and the 4-bit `tb.data` bus changes 3 times, for 13 value changes overall.The Signal column automatically adjusts its width to accommodate long hierarchical signal names, keeping the other report columns aligned.

## Development

Run the whole test suite:

```bash
python3 -m pytest
```

Run a single test file or a single test:

```bash
python3 -m pytest tests/test_cli.py
python3 -m pytest tests/test_cli.py::test_version_option_prints_a_version
```

The suite works on small VCD files stored in the repository, so no simulator is required.

### Troubleshooting

- **`error: the following arguments are required: -l/--load`**: you forgot to pass a file. Use `--load path/to/file.vcd`.
- **File not found**: check the path is relative to the directory you are running the command from.
- **No clock information in the report**: your clock is not named `clk` or `clock`. Pass its name with `-c`.
- **Unexpected empty output**: make sure the file is a valid VCD generated by your simulator (it should contain `$var` and `$enddefinitions` sections).

## Contributing

Contributions of all sizes are welcome: bug reports, documentation improvements, tests, and new features.

1. **Fork** the repository on GitHub.
2. **Clone your fork** and create a branch:

   ```bash
   git clone https://github.com/tkmfoss/vcd-reviewer.git
   cd vcd-reviewer
   git checkout -b fix/short-description
   ```

3. **Make your change.** Keep the pull request focused on a single issue, and add or update tests when the behaviour changes.
4. **Commit** with a clear message:

   ```bash
   git add .
   git commit -m "Add a test for the version option"
   ```

5. **Push** the branch and open a pull request against `main`. Link the issue it resolves in the pull request description.

Please read [CONTRIBUTING.md](CONTRIBUTING.md) for the full setup and review workflow, and follow the [Code of Conduct](CODE_OF_CONDUCT.md). If you are new to the project, look for issues labelled `good first issue`.

## Development Standards

- Follow the style of the existing code: 4 spaces, small functions, and clear names.
- Add a test for every bug fix and for new behaviour.
- Keep pull requests small and limited to one issue.
- Update the README when a change affects users.
- Do not commit local artifacts such as `.venv`, `__pycache__`, or generated report files.
- AI tools are allowed. Mention it in your PR description, and make sure you can explain every line you submit.

## License

This project is licensed under the MIT License. See the [LICENSE](LICENSE) file for details.

## Acknowledgements

- The FOSSSoC-S1 organisers and all contributors who help maintain VCD Reviewer.
- The open-source hardware and EDA community whose tools produce the waveforms this project reads.

---

## 🚀 FOSSSoC Season 1 Contribution Guidelines

This repository is an official project for **FOSSSoC Season 1 (December Phase)** hosted by **[TKM FOSS](https://github.com/tkmfoss)**.

- 📋 **Active Issues:** Browse open challenges on the [Issues Tab](https://github.com/tkmfoss/vcd-reviewer/issues) (tagged `soc-s1`).

---

### 1. How to Claim an Issue
1. Browse open issues tagged with `soc-s1`.
2. Comment `/claim` on an unassigned issue.
3. Our automated bot will immediately assign you if you meet the eligibility criteria.
4. ⚠️ **1-Issue Rule:** You can only have **ONE active claimed issue at any time** across all FOSSSoC repositories. You must have your pull request merged or closed before claiming another.
5. ⏳ **Tiered Inactivity Window:** You have **3 days (72 hours)** for Easy issues, and **5 days (120 hours)** for Medium and Hard issues to open a pull request. If no PR is opened within this window, the bot automatically unassigns the issue to keep opportunities open for others.

---

### 2. How to Raise a New Issue & Work on It
Found an unlisted bug, an edge case in VCD parsing, or an idea for a new analysis feature? You are strongly encouraged to propose it!

#### Step A: Check Existing Issues & PRs
Before creating a new issue, search the [Issues Tab](https://github.com/tkmfoss/vcd-reviewer/issues) and [Pull Requests Tab](https://github.com/tkmfoss/vcd-reviewer/pulls) to make sure someone else hasn't already reported, claimed, or fixed it. Duplicate issues will be closed.

#### Step B: Open an Issue with a Template
1. Go to [New Issue](https://github.com/tkmfoss/vcd-reviewer/issues/new/choose).
2. Choose either **Bug Report** or **Feature Request**.
3. Fill out all template sections: the exact command you ran, the VCD file (attach it if possible), steps to reproduce, expected vs observed behavior, relevant files, and your proposed approach.

#### Step C: Mentor Review & Difficulty Assignment
- A project mentor (`@hrudulmmn` / `@mhdfayiiz` / `@ganes4real`) will review your proposal to verify that it is constructive, non-trivial, and fits the tool.
- If approved, the mentor will tag your issue with:
  - `soc-s1` label (mandatory for automated leaderboard tracking).
  - The appropriate difficulty tier: `level:easy` (10 pts), `level:medium` (25 pts), or `level:hard` (50 pts).
- ⚠️ **IMPORTANT:** **Do not start coding or submit a PR until a mentor has reviewed and labeled the issue!** PRs linked to unapproved or unlabeled issues cannot be scored by the automated leaderboard.

#### Step D: Claim and Begin Working
- As soon as the mentor adds the labels, comment `/claim` on the issue to assign yourself.
- The standard **1-Issue Rule** applies (you cannot claim if you already have an active assigned issue).
- Your **tiered inactivity clock (3 days for Easy, 5 days for Medium/Hard)** begins once assigned.

---

### 3. How to Submit Your Solution
1. Fork this repository to your personal GitHub account.
2. Clone your fork locally and create a descriptive branch:
   ```bash
   git checkout -b fix/vcd-empty-file-handling
   ```
3. Set up your environment and run the test suite:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate  # On Windows: .venv\Scripts\Activate.ps1
   pip install -r requirements-dev.txt
   pytest -v
   ```
4. Commit your changes with clear commit messages and push to your fork.
5. Open a Pull Request targeting `main` of `tkmfoss/vcd-reviewer`.
6. 🔗 **CRITICAL:** Include `Fixes #<issue_number>` in your pull request description (e.g., `Fixes #1`). This automatically links the issue, closes it upon merge, and ensures the automated leaderboard tracks your score!

---

### 4. Scoring & Points

| Difficulty |      Tag       |   Points   |                        Description                       |
-------------|----------------|------------|----------------------------------------------------------|
| 🟢 Easy    | `level:easy`   | **10 pts** | Localized CLI fixes, documentation guides, small output tweaks                      |
| 🟡 Medium  | `level:medium` | **25 pts** | New analysis features, VCD edge cases, output formats such as JSON                  | 
| 🔴 Hard    | `level:hard`   | **50 pts** | Parser performance on large files, multi-bit/vector handling, robust error recovery |

- 🌟 **Quality Bonus:** **+5 bonus points** for clean, well-documented code with thorough PR descriptions (awarded via `quality:excellent` label).
- ⚡ **Early Bird Bonus:** **+5 bonus points** on your earliest scored PR opened during Week 1 (December 1 – December 7).
- 🛑 **Repository Cap:** Maximum of **5 scored PRs** per repository.

---

### 5. 🎯 Starter Issues & Bug Hunting

Starter beginner-friendly issues (`level:easy`) are available on the [Issues Tab](https://github.com/tkmfoss/vcd-reviewer/issues) to help you get started with your first pull request!

Beyond the starter issues, contributors are encouraged to test edge cases: empty files, missing `$timescale`, nested scopes, vector signals with `x`/`z` values, very large dumps, and unusual identifier codes. If you spot a bug or have an idea for an enhancement, follow the steps above to open a **Bug Report** or **Feature Request**!
### Reconstructing logical buses

Some VCD producers declare one logical vector as separate bit-selects or
non-overlapping slices. Select the logical range explicitly:

```bash
python3 vcd-reviewer.py -l design.vcd --assemble-bus 'tb.data[1:0]'
```

The selected range is ordered from its declared left index to its right
index. Scalar declarations such as `tb.data[1]` and `tb.data[0]`, as well
as vector slices such as `tb.data[3:2]` and `tb.data[1:0]`, can contribute
to the same bus. Source declarations must be digital, have compatible widths,
and cover every requested bit exactly once. Missing or overlapping coverage,
and collisions with an existing signal name, are reported as errors.

The assembler starts each bit at `X` until that source bit is observed. It
collects updates across a timestamp and publishes one settled sample after
all records at that tick have been read. Thus same-tick changes do not create
intermediate bus transitions. The first settled sample establishes the
baseline; later settled changes feed the ordinary statistics and, when
enabled, per-bit toggle coverage. This also honours inclusive `--from` /
`--to` windows by replaying earlier source updates to establish carry-in
state. Bus state is kept per selected bit, not as an event history.

Use `--toggle-coverage` with `--assemble-bus` to include the reconstructed
bus in per-bit coverage. The virtual signal appears in text, JSON and CSV
reports only when requested; default output remains unchanged.
