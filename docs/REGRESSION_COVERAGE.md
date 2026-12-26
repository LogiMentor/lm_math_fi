<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright 2026 LogiMentor -->

# Regression Coverage

The VHDL regression contains 6 self-checking testbenches and 127 named checks.
Each testbench reports `TEST PASSED` on success and fails with `severity
failure` on mismatch.

| Module | Testbench | Named checks | Main coverage |
|---|---|---:|---|
| `lm_math_fi_pkg` | `tb_lm_math_fi_pkg` | 51 | conversions, sign/zero extension, add/sub helpers, alignment, rounding modes, values of the deprecated rounding aliases, saturation, wrap, every latency function |
| `lm_math_fi_delay` | `tb_lm_math_fi_delay` | 12 | zero delay, one-cycle delay, multi-cycle delay, clock-enable hold/resume, latency function |
| `lm_math_fi_format` | `tb_lm_math_fi_format` | 16 | truncation, signed/unsigned nearest-even rounding, signed saturation, signed wrap, output pipeline, clock enable, latency function |
| `lm_math_fi_add_sub` | `tb_lm_math_fi_add_sub` | 20 | unsigned add/sub, wrapped and saturated, signed add/sub, signed fractional rounding, runtime select, output pipeline, input and output clock enable, latency function |
| `lm_math_fi_mult` | `tb_lm_math_fi_mult` | 15 | unsigned, signed minimum, mixed signedness, overflow wrap/saturation, signed/unsigned fractional rounding, pipeline, clock enable, latency function |
| `lm_math_fi_mult_add` | `tb_lm_math_fi_mult_add` | 13 | add, subtract, saturation, fractional rounding, wide addend alignment, pipeline, clock enable, latency function |

The Python reference-model regression adds 66 tests in three modules:
51 unit tests covering bit/raw construction, rounding aliases, directed and tie
rounding modes, wrap, saturation, widening, add, multiply, multiply-add, the
results a float64 pipeline gets wrong and the inputs the model accepts and
rejects; 5 that require the model to agree with both references of the vector
generator on every committed RTL vector; and 10 that cross-check it with
`fxpmath` on a sample drawn from the cross-check's sampling domain, a
conservative subset of the operations on which `fxpmath` is exact, and on the
known disagreements outside it.

## Direct Coverage Status

| Public item | Status |
|---|---|
| `lm_math_fi_pkg.vhd` | directly tested |
| `lm_math_fi_delay.vhd` | directly tested |
| `lm_math_fi_format.vhd` | directly tested |
| `lm_math_fi_add_sub.vhd` | directly tested |
| `lm_math_fi_mult.vhd` | directly tested |
| `lm_math_fi_mult_add.vhd` | directly tested |

## Gaps

The regression is directed, not exhaustive or randomized. It does not yet
collect functional coverage, does not sweep large DSP-tiling widths, and does
not validate timing closure on vendor devices.
