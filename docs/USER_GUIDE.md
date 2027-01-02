<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright 2026 LogiMentor -->

# User Guide

## Library Setup

Compile the synthesizable sources into `lm_math_fi_lib` in this order:

1. `src/lm_math_fi_pkg.vhd`
2. `src/lm_math_fi_delay.vhd`
3. `src/lm_math_fi_format.vhd`
4. `src/lm_math_fi_add_sub.vhd`
5. `src/lm_math_fi_mult.vhd`
6. `src/lm_math_fi_mult_add.vhd`

The RTL uses only IEEE VHDL packages plus entities from this repository.

## Fixed-Point Format

Every numeric port is a `std_logic_vector`. Its interpretation is controlled by
generics:

| Generic | Meaning |
|---|---|
| `*_w` | total bit width |
| `*_binpnt` | number of fractional bits |
| `*_type` or `g_representation` | `C_LM_SIGNED` or `C_LM_UNSIGNED` |
| `g_round_mode` | one of the `C_LM_*` rounding constants |
| `g_overflow` | `C_LM_WRAP` or `C_LM_SATURATE` |

For signed formats, the vector is two's-complement. For unsigned formats, the
vector is an unsigned integer scaled by `2**(-binpnt)`.

`C_LM_ROUND_NEAREST` and `C_LM_ROUND_INF` are deprecated aliases of
`C_LM_ROUND_EVEN` and `C_LM_ROUND_AWAY`. Their values do not change; use the
names they alias in new designs.

### The Binary Point

`*_binpnt` is the number of fractional bits. A stored word `R` of `*_w` bits with
binary point `B` denotes the exact value `R / 2**B`, where `R` is read as a
two's-complement integer for a signed format and as an unsigned integer
otherwise. Moving the binary point does not change the bits; it changes which
power of two each bit carries.

The binary point may equal or exceed the width. Such a format has no integer
bits: every bit is fractional and the binary point sits at or beyond the top of
the word, so the represented magnitude is below `2**(-(B - *_w))`. This is the
ordinary way to carry a normalized coefficient or a residual error term, and all
modules support it.

The binary-point generics are `natural`. Their domain is zero upwards and bears
no relationship to the width:

| Generic | Type | Domain |
|---|---|---|
| every `*_binpnt` on every entity | `natural` | `0` upwards; may equal or exceed the matching `*_w` |
| every `*_w` on every entity | `positive` | `1` upwards |

No upper bound is imposed on a binary point, and nothing rejects a large one.
A limit exists in practice, but it is a limit on the **distance between** binary
points rather than on any one of them. The modules size their internal signals
from the widths and from the difference between the binary points they must
align, so:

- binary points that are large but aligned with each other cost nothing. A
  conversion from `(4, 1000000000)` to `(4, 1000000000)` elaborates and runs.
- binary points far apart cost the difference. A conversion from `(4, 0)` to
  `(4, 1000000000)` asks for an internal object of about a gigabyte and fails.

So the practical bound is on `|source binpnt - destination binpnt|`, and on the
corresponding differences inside the arithmetic modules, not on the absolute
value of a binary point.

What the committed regression actually exercises is much smaller than either.
`f_lm_quantize` is checked exhaustively at binary points from 0 to 14 and
widths from 1 to 8, where every input value of every geometry can be
enumerated. It is also checked at sources and destinations up to 64 bits wide,
on six geometries, with named edge patterns and seeded samples instead of
enumeration; one of them drops 40 fraction bits. The four quantizing entities
are checked at widths up to 64 bits too, on a fixed list of cases that includes
a 60-bit product, a 64-bit addend and the two Q1.31 x Q1.31 pairs on which a
float64 product is one LSB off exact arithmetic. Run
`python scripts/gen_format_vectors.py --coverage` for the current figures of
the exhaustive set.

The conversion helpers in `lm_math_fi_pkg` take their binary points as `integer`
rather than `natural`, so the package accepts a wider domain than any entity can
express: a negative binary point, meaning a word whose least significant bit
carries a weight above `2**0`. Entities cannot be given one, because their
generics are `natural`.

The helpers `f_lm_add_sig` and `f_lm_sub_sig` need a `res_w` at least as large as
both operands, and stop with a diagnostic otherwise. `f_lm_add_uns` and
`f_lm_sub_uns` accept a smaller one and return the result modulo `2**res_w`.

## Clocking, Clock Enable, And Reset

All sequential modules use `clk_i`. No module currently has a reset port.
Pipeline contents before the first valid sample reaches the output are
intentionally unspecified. Integrations that require deterministic startup
values should add project-specific valid, flush, or reset wrapping.

`ce_i` gates internal registers and pipeline stages. If a selected generic path
is combinational, that path still follows its inputs even when `ce_i = '0'`.

Each entity's latency, in clock cycles with `ce_i` high, is returned by a
function in `lm_math_fi_pkg` that takes the entity's generics of the same
names: `f_lm_fi_delay_latency(g_delay)`,
`f_lm_fi_format_latency(g_pipe_stages)`,
`f_lm_fi_add_sub_latency(g_pipeline_input, g_pipeline_output)`,
`f_lm_fi_mult_latency(g_pipe_stages)` and
`f_lm_fi_mult_add_latency(g_pipe_stages)`. Every architecture sizes its
pipeline from its own function, so the value a design reads is the latency the
hardware has. Use the function to align valid signals or other side paths
rather than restating the latency.

The functions compute in VHDL's `natural` range, so a depth near
`natural'high` overflows: `f_lm_fi_mult_latency(natural'high)` has no
representable result, which VHDL treats as an error. GHDL, for example, stops
elaboration with a bound check failure. Pipeline depths are expected to be
small.

## Module Notes

`lm_math_fi_delay` implements a delay line for `std_logic_vector` data.
`g_delay = 0` is a pure combinational pass-through.

`lm_math_fi_format` converts width, binary point, rounding mode, signedness, and
overflow behavior. Use it at datapath boundaries where bit growth must be
controlled explicitly.

`lm_math_fi_add_sub` supports static add, static subtract, or runtime selection
through `sel_add_i` when `g_direction = C_LM_ADDSUB`. `g_pipeline_input` is
treated as a boolean input-register enable; `g_pipeline_output` is a delay
count. The sum or difference is exact, and is then rounded with `g_round_mode`
and fitted to the output with `g_overflow`, which is `C_LM_WRAP` by default.

`lm_math_fi_mult` registers the product, optionally adds pipeline stages, then
formats the result with the selected rounding and overflow behavior. The RTL
describes native-width products. Wide multipliers may require project-specific
tiling or placement guidance for maximum Fmax.

`lm_math_fi_mult_add` registers `a*b` and `c`, aligns both operands to an
internal format wide enough for the product and addend integer/fractional
ranges, adds or subtracts, optionally pipelines, and formats the output.

In both, a subtraction of unsigned operands has a signed internal result, so a
negative one is still negative when it is quantized. `C_LM_SATURATE` clamps it to
0. `C_LM_WRAP` reduces it modulo `2**g_dout_w`, also when the output is wider
than the internal result: unsigned 0 - 1 into 8 bits is 255 whatever the operand
widths. The rounding mode sees the negative value too, so `C_LM_TRUNC_ZERO` takes
-0.5 to 0.

## Reference Model

The Python reference model under `model/lm_math_fi_model` uses the same
vocabulary as the VHDL generics, and computes exactly. A value is an exact
integer, its raw value, together with its format; conversion, rescaling,
rounding and overflow are integer and rational arithmetic with no
floating-point step, so results are exact at any width. The model needs
nothing outside the Python standard library.

```python
from lm_math_fi_model import FiFormat, fi, mult_add

q_in = FiFormat(width=4, binpnt=2, signed=False)
q_out = FiFormat(width=6, binpnt=2, signed=False)

result = mult_add(
    fi(1.5, q_in),
    fi(0.75, q_in),
    fi(0.25, q_out),
    q_out,
    rounding="round",
    overflow="wrap",
)

assert result.bits == "000110"
```

What an input means:

- A format's `width` and `binpnt` are integers, a NumPy integer scalar
  included, and `signed`, like `mult_add`'s `subtract`, is a `bool`. Anything
  else raises `TypeError`: `FiFormat(8.0, 0)`, `FiFormat(True, 0)` and
  `FiFormat(8, 0, "false")` do.
- An `int`, a bit string (`bits`), a raw value (`raw`) and a binary or
  hexadecimal literal are exact. A literal must have at least one digit, and
  every digit must belong to its radix: `"0b2"` and `"0b-"` raise
  `ValueError`. Underscores are not digits and take up no bits:
  `fi("0b1_0", FiFormat(8, 0, True))` is -2, and `"0b1111_1111"` and
  `"0xF_F"` fit 8 bits. As in Python, an underscore stands between two
  digits, or right after the binary prefix, as in `"0b_1"`; none may follow
  the hexadecimal prefix.
- A binary literal without a point is the bits of the raw value. One with a point
  is padded with zeros after its last digit when it has fewer fractional digits
  than the format: `"0b1.1"` is 1.5 in an unsigned `(16, 12)` format, and
  `"0b1."` is 1. More fractional digits than `binpnt` raise `ValueError`, even
  zeros: `"0b1.01"` and `"0b1.10"` both raise at binary point 1. So do a literal
  with no digit, `"0b."`, and one with more than one point.
- After its prefix, a binary or hexadecimal literal holds only digits of its
  base, underscores and, when binary, one point. Whitespace, a sign or a second
  prefix there raises `ValueError`: `"0b1010 1010"`, `"0b-1"`, `"0x f"`, `"0x+f"`,
  `"0b10b1"` and `"0x0h1"` do. `"0x0b1"` is 177 in an unsigned 8-bit format,
  because `b` is a hexadecimal digit.
- A binary or hexadecimal literal starts with its prefix, `"0b"`, `"b"`, `"0x"` or
  `"0h"`. A sign, a digit or a point before it raises `ValueError`: `"-b01"`,
  `"1b01"`, `"-0b11"` and `"-0x1"` do.
- A `float` is the exact value of the double it holds, so `fi(0.1, ...)` is
  the double nearest to one tenth, not one tenth. A NumPy floating scalar
  of any width, `float16`, `float32`, `float64` or `longdouble`, is the exact
  value it holds, read through its `as_integer_ratio()`. NumPy integer
  scalars and other integer-like values use `__index__` in `fi` and `raw`.
  The model has no NumPy dependency.
- A decimal string is the exact rational number it spells: `fi("0.1", ...)`
  is one tenth, and is then rounded with the rounding mode you give. The two
  can differ below the double's precision, about `2**-53` relative to the
  value. A zero mantissa gives zero at any syntactically valid exponent.
  The exponent of a nonzero decimal string is bounded: past 1,000,000 in
  magnitude it raises `ValueError`. The bound applies to the exponent as
  written in the literal, less the number of digits after the point, not to
  the value's effective exponent once trailing zeros are removed:
  `"10e1000000"` is read, while `"1e1000001"`, the same number, and
  `"0.5e-1000000"` raise.
- A decimal string with no decimal point, read into a format with no
  fractional bits, is read by the integer parser, as in 0.1.0, and that
  parser takes no exponent: `fi("1e3", FiFormat(16, 0, True))` raises
  `ValueError`, while `fi("1.0e3", FiFormat(16, 0, True))` and
  `fi("1e3", FiFormat(16, 1, True))` read one thousand. The zero-mantissa and
  exponent-bound rules above apply only to strings the decimal parser reads.
- A string is ASCII. Any other character in it, be it a digit of another
  script, a sign or a space such as U+00A0, raises `ValueError`.
- Whitespace around a string is removed first, so `" 0b1 "` is a binary
  literal.
- A `fractions.Fraction` and a `decimal.Decimal` are exact.
- Booleans are rejected by `fi`, `raw` and `bits`. `fi` also rejects
  `None`, complex values and `fxpmath.Fxp` objects.
- Infinity and NaN, as a float, a `Decimal`, a NumPy scalar or a string
  (`"inf"`, `"infinity"` or `"nan"`, in any case and with either sign), raise
  `OverflowError`. No other input depends on a 64-bit range: an integer, or a
  result, wider than 64 bits is a value like any other.

A result is a `FiValue` holding `raw_signed` and `fmt`; `bits`,
`raw_unsigned` and `to_float()` are derived from them. `+`, `-` and `*` on two
values return the exact result in a format grown to hold it; `add`, `sub`,
`mul` and `mult_add` then quantize that result to the format you ask for. A
difference is always signed, because one of unsigned values can be negative:
unsigned `(4, 0)` minus unsigned `(4, 0)` is a signed `(6, 0)`, where 0.1.0 gave
an unsigned `(5, 0)` and wrapped into it. The rounding and overflow keys and the
other grown formats are those of 0.1.0.

Run the tests with:

```bash
python -m pip install -r requirements-dev.txt
python scripts/run_python_model_tests.py
```

The tests compare the model with both references of
`scripts/gen_format_vectors.py` on every committed RTL vector, and with
`fxpmath` on a sample drawn from the cross-check's sampling domain, a
conservative subset of the operations on which `fxpmath` is exact. `fxpmath`
is needed only for that cross-check, and the runner fails if it is missing;
pass `--without-fxpmath` to run every other test without it.

## Simulation

Run GHDL:

```bash
python scripts/run_ghdl_tests.py
```

Run QuestaSim / ModelSim:

```bash
repo_root="$(pwd -P)"
mkdir -p "$repo_root/build/questasim"
vsim -c -l "$repo_root/build/questasim/transcript" -wlf "$repo_root/build/questasim/vsim.wlf" -do "set ::LM_MATH_FI_QUESTASIM_DIR {$repo_root/sim/questasim}; do {$repo_root/sim/questasim/run_all.do}; quit -f"
```

Both flows keep generated output under `build/`.

## Synthesis Reports

`scripts/run_synth_reports.py` is a local utility for Vivado, Quartus, Radiant,
and Libero installations. It writes all scripts, logs, and summaries under
`build/synth`.

Use `--emit-only` to inspect generated scripts without running vendor tools.
Use `--module` to limit the run to one or more modules.

Each build ends in one status:

| Status | Meaning |
|---|---|
| `scripted` | `--emit-only`: the vendor script was written and nothing was run |
| `missing` | the tool was not found, so nothing was built |
| `tool_failed` | the build could not be prepared, or the tool could not be started or returned a non-zero code |
| `metrics_missing` | the tool returned 0, but its metrics file is absent, unreadable or incomplete, or describes another build; the summary says which |
| `timing_fail` | the setup slack at the requested clock period is negative |
| `unvalidated` | every figure was read and setup timing is met, but the way this tool's figures are collected has not been checked against a real run |
| `pass` | as `unvalidated`, for a tool whose collection has been checked |

**All four tools are `unvalidated` today**, so no build of theirs passes yet.

The run returns 0 only if every build is `pass` or `scripted`. A tool named in
`--tools` that is not found fails the run, even if another one is present. With
`--tools auto`, the default, an absent tool is listed as `missing` and does not
fail the run, unless no tool is found at all.

An executable or directory given for a tool is the only place the script looks
for it. A relative one is taken from the directory the script is called from. The
path found is made absolute once, and that file is the one that runs.

The clock period is a positive decimal number of ns with at most three decimals,
such as `2.5`. Anything else, `2,5` for example, is an error.

Every build runs in a new directory, `<tool>/<module>/<run id>` under the output
directory. The output directory is emptied before each run. `--keep-build` keeps
the directories of earlier builds, which are never read again.

Only setup timing is judged. **Hold is not checked**: a build can pass and still
violate hold, so read the tool's own timing report before using a result. Fmax is
`1000 / (clock period - setup slack)` and nothing else.

### The metrics file

The generated script asks the tool for each figure through its Tcl commands and
writes one file, `metrics.txt`, in the build directory. It holds these lines, each
exactly once, as `key=value`: `schema`, `run_id`, `tool`, `tool_version`, `top`,
`device`, `clock_period_ns`, `setup_slack_ns`, `lut`, `ff`, `dsp`, `ram`, `report`
and, last, `end=complete`. The run id, tool, top, device and clock period must be
the ones requested. Every figure must be a complete number. A figure the tool does
not give is left empty and makes the build `metrics_missing`. Logs and reports are
kept for the reader and never searched for figures.

| Tool | Slack and clock period | Resources | Documentation |
|---|---|---|---|
| Vivado | `get_timing_paths -setup`, `PERIOD` of `get_clocks` | `get_cells`, by primitive type and site | UG835, UG912 |
| Quartus | `get_timing_paths -setup` at each of `get_available_operating_conditions`, `get_clock_info -period` | `get_fitter_resource_usage` | the `::quartus::sta` and `::quartus::report` packages, `help -cmd <command>` |
| Radiant | `sta_get_slack -worst`, `sta_get_info -period` | `des_get_util_data` | FPGA-AN-02091 sections 3.4 and 3.6, FPGA-AN-02113 section 5.2.1.3, Radiant Help FPGA-UG-01042 |
| Libero | `list_paths` at each of three operating conditions, `list_clocks` | **a report file** | Libero SoC Design Suite Help, Tcl Command Reference, sections 21.8.20, 21.8.30 and 21.6.25 |

Libero is the only tool that needs a report file, and only for LUT, FF, DSP and
RAM: its Tcl reference documents no command that returns them. Its metrics file
names the report, `<top>_compile_netlist_resources.xml`, which section 6.3.4 of the
same help describes as the compile report with the resource usage and device
information. The script reads three tables of that XML file, `Device Selection`,
`Source Files` and `Resource Usage`, and refuses a report for another device or top,
or of a netlist outside the build directory. The report is written before layout.

The top in a Radiant metrics file, and the top and device in a Libero one, are the
requested values written back, because no documented command returns them. For
Libero the compile report is checked instead. For Radiant the top is not checked.

The counts are the ones each tool uses, so compare them within one tool only:

| Figure | Vivado | Quartus | Radiant | Libero |
|---|---|---|---|---|
| LUT | LUTs used, including as memory | combinational ALUTs for logic | LUTs | 4LUT |
| FF | registers and latches | registers | registers | DFF |
| DSP | DSP48 blocks | DSP blocks | DSPs | Math blocks |
| RAM | block RAM tiles, in halves | block memory **bits** | EBRs | LSRAM and uSRAM blocks |

### Validating a tool

A tool leaves `unvalidated` when `scripts/synth_fixtures/<tool>/` holds a metrics
file from a real run and the vendor reports it was compared with, and the tool is
added to `VALIDATED_TOOLS` in `scripts/run_synth_reports.py`. Remove license, host
and user details first: reports often name the computer and the source paths.
`scripts/test_run_synth_reports.py` fails if a listed tool has no such fixture, if
its metrics file is not complete, or if it finds a detail of that kind. It does not
compare the figures with the reports: that is the work of whoever adds them. If
the collection of a validated tool changes, validate it again.

### What the summaries record

The summaries record, for each build, the tool version, device, commit, clock
period, generics and run id. The generics are the entity's defaults, because the
generated scripts set none. The commit ends in `-dirty` if the working tree differs
from it. The version is `unknown` for a build without usable metrics.
