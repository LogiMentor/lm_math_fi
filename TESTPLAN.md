<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright 2026 LogiMentor -->

# Test Plan

## Objectives

Verify that the public fixed-point modules compile as VHDL-2008, produce the
expected fixed-point results for directed edge cases, and keep all generated
output under `build/`.

## Regression Commands

```bash
python scripts/check_repo_hygiene.py --all-refs
python scripts/test_run_synth_reports.py
python scripts/run_python_model_tests.py
python scripts/gen_js_golden_vectors.py --check
python scripts/run_ghdl_tests.py
python scripts/run_ghdl_generic_domain_tests.py
python scripts/check_repo_hygiene.py --no-history
node --test js/test/golden.test.mjs
```

That is every check CI runs on a push, in the order CI runs it, across all three
of its jobs. Running the list locally and running CI test the same things.

## VHDL Testbenches

| Testbench | Checks | Cases |
|---|---:|---|
| `tb_lm_math_fi_pkg` | 51 | helper conversion, extension, alignment, resize, all rounding modes, values of the deprecated rounding aliases, wrap, saturation, every latency function |
| `tb_lm_math_fi_delay` | 12 | `g_delay` 0/1/3, pipeline fill, clock-enable hold/resume, latency function |
| `tb_lm_math_fi_format` | 16 | truncation, signed/unsigned nearest-even rounding, positive/negative saturation, wrap, output pipeline, latency function |
| `tb_lm_math_fi_add_sub` | 20 | unsigned add/sub, wrapped and saturated below zero and above the range, signed add/sub, signed fractional rounding, dynamic select, input/output clock-enable behavior, latency function |
| `tb_lm_math_fi_mult` | 15 | unsigned max/wrap/saturation, signed minimum operand, mixed signedness, signed/unsigned fractional rounding, pipeline, latency function |
| `tb_lm_math_fi_mult_add` | 13 | add, subtract, fractional multiply-add, wide addend alignment, saturation, pipeline, latency function |

## Generic-Domain Gate

`scripts/run_ghdl_generic_domain_tests.py` drives the units under
`sim/generic_domain/`. There is one testbench per entity under test; its
generics mirror the entity's own, with legal defaults, and a case is selected by
a top-level generic override rather than by a dedicated file.

Positive half:

| Unit | Checks |
|---|---|
| `tb_legal_sweep` | every entity across the full legal cross-product of its discrete-domain generics, including all nine rounding modes, all four alias spellings, the minimum legal width, and degenerate binary points on all four quantizing entities; no assertion may fire |
| `tb_quantize_vectors` | replays the committed `f_lm_quantize` vectors, and enforces its own coverage policy on them: every geometry must carry every combination of input value, source signedness, destination signedness, rounding mode and overflow mode exactly once, with the signednesses and modes being those `lm_math_fi_pkg` accepts, and the declared geometries must cover all eight geometry families the bench names. The product is enforced through a canonical row order and a row count equal to the product of the domain sizes. Which signednesses and modes are required is asked of the package on each run, so a mode added there is demanded of the vectors, in every combination, rather than silently uncovered |
| `tb_quantize_wide_vectors` | replays the committed wide `f_lm_quantize` vectors, at sources and destinations up to 64 bits, and states its own requirements on them. W1: every edge of a catalogue the bench computes from each geometry (zero, one, all ones, the MSB alone, the signed maximum, MSB and LSB, the ties in the dropped bits and their neighbours in both signs, and one past each saturation bound) must appear, with its pattern, in every combination of source signedness, destination signedness, rounding mode and overflow mode. W2: each combination must carry 32 samples that the bench draws from one plain xorshift64 stream, seeded from a constant of the bench and never re-seeded; a file must restate that seed exactly once, and a missing statement, a second one or any other value fails. The stream's blocks go to the geometries in the bench's canonical order, strictly increasing (old_w, old_bp, new_w, new_bp), and a file that declares its geometries in another order fails. Every field is parsed as a whole token, so a hex field with more or fewer than 16 digits, or two fields joined, fails naming the line. W3: the geometries must cover a source wider than 53 bits, a destination wider than 32 bits, a fractional reduction of a raw value above `2**53`, a 64-bit side, and more than 32 dropped fraction bits. W4: canonical row order and an exact row count. The signednesses and modes are asked of the package, as in `tb_quantize_vectors` |
| `tb_wide_entities` | replays the committed wide entity vectors against `lm_math_fi_add_sub`, `lm_math_fi_format`, `lm_math_fi_mult` and `lm_math_fi_mult_add` at widths up to 64 bits, one instance for each case of a list the bench owns: add_sub (54,4) +/- (54,4) -> (54,2) in every signedness, rounding mode and overflow mode; format on the six wide geometries in every signedness, rounding mode and overflow mode; mult (30,28) x (30,28) -> (32,28) and -> (60,56) in every pair of operand signednesses, and Q1.31 x Q1.31 -> Q1.31, truncated and rounded; mult_add (24,12) x (24,12) with an addend below the product's binary point, (48,16) -> (32,10), and above it, (56,30) -> (64,28), an output wider than the internal result, and (32,31) x (32,31) +/- (64,62) -> (32,31), each unsigned and signed, adding and subtracting, in every overflow mode and in two or three rounding modes. W1: every edge the bench computes for a case must appear, with its operands: the wide catalogue for format, every pairing of the operand corners (for mult_add every triple) for the others, the ties in the dropped bits for add_sub, a product cancelled exactly by the addend and one LSB either side for mult_add, and, for the Q1.31 cases, the two pairs on which a float64 product is one LSB off exact arithmetic. W2: each case must carry 32 samples from one plain xorshift64 stream, seeded from a constant of the bench and never re-seeded, three steps per sample; a file must restate that seed exactly once. W3: the file must declare exactly the bench's cases, each at its position in the bench's canonical order, which decides the block of the stream each case receives. W4: canonical row order within a case and an exact row count. Fields are parsed as whole tokens, as in `tb_quantize_wide_vectors`, whose edge catalogue, stream, domains and field reader the two benches share in `tb_wide_pkg`. Each row is held for the entity's latency function plus two clocks, so the bench checks values; latency is `tb_latency`'s |
| `tb_degenerate_formats` | value checks driving all four quantizing entities across every geometry family, in both signednesses at width 1, and `lm_math_fi_add_sub` and `lm_math_fi_mult_add` on unsigned subtraction above, at and below zero, saturated and wrapped, into outputs narrower and wider than the internal result |
| `tb_latency` | measures every entity's latency at pipeline depths 0 to 3, `lm_math_fi_add_sub` on both `g_pipeline_input` settings and all three output branches, and compares each measurement with the entity's latency function and with a documented table held in the bench as literals |
| `tb_neg_*` with no override | each negative testbench runs to completion, proving that all of its defaults are legal |

Counts are deliberately absent here. Each testbench reports its own totals when
it runs, and `python scripts/gen_format_vectors.py --coverage` prints the current
coverage matrix. A number copied into a document is wrong within two commits.

Negative half, one case per generic-domain check:

| Entity | Rejected by an assertion | Rejected by the generic's subtype |
|---|---|---|
| `lm_math_fi_pkg.f_lm_quantize` | rounding mode, overflow mode | — |
| `lm_math_fi_pkg.f_lm_add_sig`, `f_lm_sub_sig` | result narrower than the first or the second operand | — |
| `lm_math_fi_delay` | — | `g_data_w`, `g_delay` |
| `lm_math_fi_format` | `g_representation`, `g_round_mode`, `g_overflow` | `g_din_w`, `g_dout_w` |
| `lm_math_fi_add_sub` | `g_direction`, `g_representation`, `g_round_mode`, `g_overflow` | `g_pipeline_input`, `g_din1_w`, `g_din2_w`, `g_dout_w` |
| `lm_math_fi_mult` | `g_din_a_type`, `g_din_b_type`, `g_dout_type`, `g_round_mode`, `g_overflow` | `g_pipe_stages`, `g_din_a_w`, `g_din_b_w`, `g_dout_w` |
| `lm_math_fi_mult_add` | `g_add_sub`, `g_representation`, `g_round_mode`, `g_overflow` | `g_pipe_stages`, `g_din_a_w`, `g_din_b_w`, `g_din_c_w`, `g_dout_w` |

Assertion cases are matched on the diagnostic text, which this repository owns.
Subtype cases are matched on the failing phase and the generic's name only,
because GHDL's wording for an out-of-subtype value is tool output that changes
across versions. The runner additionally pins the subtype each entity declares,
so a subtype case cannot pass if an entity's own declaration were widened.

The runner also checks in source that each architecture declares `C_LATENCY`
from its own latency function, called with its own generics, uses it, and uses
the generic that sets its output depth nowhere else except as a formal in a
generic map or port map; comments and literals are not read as code. A
measurement cannot see an architecture that bypasses its function while
computing the same value; this check can. It does not prove that the pipeline
is built from `C_LATENCY`; the measurement does.

## Python Reference Tests

The Python model tests cover:

| Area | Cases |
|---|---|
| Construction | bit strings and raw integer patterns, a signed one-bit value |
| Rounding | bit truncation, truncate toward zero, nearest-even, tie-directed modes |
| Overflow | wrap, saturation, unsigned-to-signed resize, values beyond 64 bits |
| Arithmetic | add, subtract, multiply, multiply-add |
| Exactness | the two Q1.31 products a float64 pipeline gets one LSB wrong, a 54-bit value narrowed, decimal strings as exact rationals, float, `Fraction` and `Decimal` inputs, non-finite inputs rejected |
| Inputs | non-finite strings in every case and sign, digits outside the radix, underscores in binary and hexadecimal literals, signed and unsigned, whitespace around a literal, characters that are not ASCII, sign-only literals, short and excess binary fractions, a binary literal with no digit or two points, whitespace, signs and a second prefix after a binary or hexadecimal prefix, anything before one, format fields and flags of the wrong type, decimal exponents (zero mantissa, both sides of the bound of one million), booleans in `fi`, `raw` and `bits`, NumPy integer and floating scalars, `None`, complex and `Fxp` objects |
| Agreement with the generator | every vector of `scripts/gen_format_vectors.py`, narrow and wide, quantize and entity compositions, against both of its references, RefA and RefB; the model and the generator share no code |
| Cross-check with `fxpmath` | a seeded sample of every operation from the cross-check's sampling domain, a conservative subset, and the known disagreements outside it |

## Synthesis Report Tests

`scripts/test_run_synth_reports.py` runs `scripts/run_synth_reports.py` with mock
vendor tools:

| Status | Cases |
|---|---|
| `pass` | a complete metrics file of each tool, the Libero resources in its compile report, and the conditions of the build in both summaries |
| `unvalidated` | the same file, for each tool, when its collection was never checked; a tool listed as checked needs its fixture |
| `metrics_missing`, the file | no file next to logs and reports full of figures, each line absent, empty or repeated, an unknown line, a file cut short, figures that are not complete numbers, a file that cannot be read |
| `metrics_missing`, another build | the run id, tool, top, device, schema or clock period of another build; a Libero report that is incomplete or of another device, top or directory |
| `timing_fail` | a negative setup slack, and one that rounds to -0.000 |
| `missing` | a requested tool next to one that is present, `auto`, no tool at all, a path, name or directory that does not exist while the tool is on `PATH` |
| `tool_failed` | a non-zero exit code with good metrics, a file that cannot be executed, a build that cannot be prepared; the other tools still run |
| The tool that runs | relative paths, directories and `PATH` entries taken from the caller's directory, a linked launcher, one that waits for input, output the terminal cannot show |
| Build directories | a new one for each build, kept or removed, and never read again |
| The run | `--emit-only`, empty and unknown requests, malformed clock periods, duplicates, the generics of every module, a modified tree |

## Open Gaps

Add constrained-random RTL vectors against the Python model.

Add synthesis report baselines for representative devices after local vendor
tool runs are available.

Add explicit wide-multiplier tests once a device-aware multiplier generator is
introduced.

Add divider coverage if a fixed-point divider module is added.
