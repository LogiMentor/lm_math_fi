<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright 2026 LogiMentor -->

# Changelog

## [Unreleased]

### Added

- Latency functions in `lm_math_fi_pkg`, one per entity:
  `f_lm_fi_delay_latency(g_delay)`, `f_lm_fi_format_latency(g_pipe_stages)`,
  `f_lm_fi_add_sub_latency(g_pipeline_input, g_pipeline_output)`,
  `f_lm_fi_mult_latency(g_pipe_stages)` and
  `f_lm_fi_mult_add_latency(g_pipe_stages)`. Each returns the entity's
  latency in clock cycles for the given generics, and each architecture
  sizes its pipeline from its own function, so a design can read the
  latency instead of restating it. No latency changes.
  `lm_math_fi_delay` now uses `lm_math_fi_pkg`, which every file list
  already compiles first.
- `sim/generic_domain/tb_latency.vhd`, a positive unit of the generic-domain
  gate. It measures every entity's latency at pipeline depths 0 to 3, and
  `lm_math_fi_add_sub` on both input settings and all three output branches, and
  compares each measurement with the entity's latency function and with a
  documented table held in the bench as literals. The gate also checks in
  source that each architecture declares `C_LATENCY` from its function and
  uses its depth generic nowhere else, except as a formal in a generic map
  or port map. It reads code through `scripts/vhdl_lexer.py`, the VHDL lexer
  the hygiene rule for deprecated names also uses, so comments and string
  and character literals do not count.
- `p_check_latency` in the test package. `tb_lm_math_fi_pkg` pins every
  latency function with literals, and each entity testbench checks the
  latency its own timing is written for.
- Mutations E1-E3 in `scripts/check_gate_mutations.py` prove the latency
  checks. E1 adds a register to `lm_math_fi_mult` that its function does not
  count, and the measurement must disagree with the function. E2 computes
  mult's latency without its function, which changes nothing measurable, and
  the source check must name the file. E3 makes `f_lm_fi_mult_latency` count
  one register too many, with the architecture following it, and only the
  documented table may disagree. E1 and E3 are cross-judged.
- `sim/generic_domain/tb_quantize_wide_vectors.vhd`, a positive unit of the
  generic-domain gate, and `sim/generic_domain/f_lm_quantize_wide_vectors.txt`,
  its expectations, written by `scripts/gen_format_vectors.py` through the
  same two references as the other committed expectations and covered by its
  `--check`. The bench replays `f_lm_quantize` at sources and destinations up
  to 64 bits, on six geometries, and states four requirements: every edge of a
  catalogue it computes from each geometry in every combination of
  signedness, rounding mode and overflow mode; 32 samples per combination that
  it draws from one plain xorshift64 stream, seeded from a constant of the
  bench and never re-seeded, its blocks given to the geometries in a canonical
  order that the bench owns and the file must follow, so that the file cannot
  choose its samples; named classes of geometry, among them a 64-bit side
  and more than 32 dropped fraction bits; and a canonical row order with an
  exact row count.
- Mutations D1-D4 prove it. D1 makes `f_any_one` scan no higher than bit 31,
  which only the wide bench can see. D2 drops one edge for one rounding mode
  and D3 draws the samples from a seed other than the bench's while the file
  header still states the bench's, each with the files regenerated so that
  the provenance check passes. D4 edits one wide expectation by hand. M6 now
  requires the provenance check to name the narrow vector file, M6 and D4
  reject a run in which any other check also fails, and M6 and D1-D4 are
  cross-judged.
- `sim/generic_domain/tb_wide_entities.vhd`, a positive unit of the
  generic-domain gate, and `sim/generic_domain/wide_entity_vectors.txt`, its
  expectations, written by `scripts/gen_format_vectors.py` through the same two
  references and covered by its `--check`. The bench instantiates
  `lm_math_fi_add_sub`, `lm_math_fi_format`, `lm_math_fi_mult` and
  `lm_math_fi_mult_add` once for each case of a list it owns, at
  widths up to 64 bits: among them a 60-bit product, mixed operand
  signedness, a 64-bit addend, and Q1.31 x Q1.31 -> Q1.31 with the two
  pairs on which a float64 product is one LSB off exact arithmetic as named
  edges. It states the same four kinds of requirement as
  `tb_quantize_wide_vectors`, under the same policies: edges it computes,
  samples from its own seed, which the file states exactly once, a canonical
  case order it owns, and fields of exactly 16 hex digits.
- `sim/generic_domain/tb_wide_pkg.vhd`, the edge catalogue, xorshift64, mode
  domains and field reader that the two wide benches share.
  `tb_quantize_wide_vectors` now takes them from there.
- Mutations D5-D7 prove the entity bench, as D2-D4 prove the quantize bench.
  D5 drops one Q1.31 pair from one case and D6 draws the samples from a seed
  other than the bench's, each with the files regenerated, and D7 edits one
  expectation by hand. D1 now requires the MISMATCH from both wide benches.
  D5-D7 are cross-judged.
- `tb_wide_entities` runs 56 `lm_math_fi_mult_add` cases, where it ran 2, signed,
  rounded to nearest even and saturated. They are unsigned and signed, add and
  subtract, saturate and wrap, in five rounding modes, with an addend whose
  binary point is below, above and equal to the product's, and one output wider
  than the internal result. Three new edges cancel the product exactly, and
  leave one LSB of the addend on either side of zero.
- `tb_wide_entities` runs its `lm_math_fi_add_sub` cases in both overflow modes.
  `tb_latency` also measures the output branch of an unsigned
  subtraction, and `tb_lm_math_fi_add_sub` checks unsigned `C_LM_ADDSUB`,
  saturated and wrapped, which brings the regression to 127 checks.
- `js/golden_vectors.json` gains unsigned `sub` and `mult_add` results at and
  below zero, saturated, and wrapped into outputs narrower and wider than the
  full-precision result. The `mult_add` vectors that subtract eighths run in
  every rounding mode; the `sub` vectors and the other `mult_add` vectors use
  the default truncation only.
- `js/golden_vectors.json` gains 302 vectors of binary and hexadecimal literals:
  with a point, read at binary points on both sides of their own, and with
  whitespace, a sign or a second prefix after the prefix, or anything before it.
  The file now holds 8019 vectors.
- Mutations G1-G3 and G5 prove the unsigned subtraction and `g_overflow`. G1
  makes `lm_math_fi_add_sub` always wrap; G2 returns the unsigned subtraction of
  `lm_math_fi_mult_add` to unsigned arithmetic, and "unsigned subtract below zero
  saturates to 0" must fail; G3 neuters `lm_math_fi_add_sub`'s `g_overflow`
  assertion, and the gate must say that another one fired; G5 extends a wrapped
  negative result with zeros. G1, G2, G4 and G5 fail the same two benches, each on its
  own checks, and are cross-judged.
- Narrow checks of unsigned subtraction in `lm_math_fi_mult_add` and
  `lm_math_fi_add_sub`, in `sim/generic_domain/tb_degenerate_formats.vhd`:
  results above, at and below zero, wrapped and saturated, into outputs as wide
  as the operands and wider, and rounded. No GHDL gate checked a value of
  `lm_math_fi_mult_add` with `C_LM_UNSIGNED` and `C_LM_SUB` before. Mutation G4,
  which adds instead of subtracting there, passed both GHDL gates and now fails
  the generic-domain gate.
- `model/tests/test_against_generator.py` requires the Python model to give
  the result of both references of `scripts/gen_format_vectors.py`, RefA and
  RefB, on every vector it writes: the narrow geometries in full, the narrow
  entity cases, the wide geometries and the wide entity cases. The model and
  the generator share no code.
- `model/tests/test_fxpmath_crosscheck.py` compares the model with fxpmath
  on a seeded sample of every operation drawn from the cross-check's sampling
  domain, a deliberately conservative subset stated in `docs/VERIFICATION.md`,
  and pins eight known disagreements outside it: the all-ones 54/4 value
  narrowed to 54/2, the two Q1.31 pairs, a signed one-bit value, a raw value
  at binary point 1024, the float just above -0.5 rounded with
  `nearest_neginf` and `nearest_away`, `numpy.uint64(0)` at binary point 63,
  and the binary literal `"0b1_0"` in a signed 8-bit format. The NumPy one
  exists only with NumPy 2: with NumPy 1, which promotes integers by value,
  fxpmath gives the exact result, and the test requires that there.
- Mutations I1-I20 prove the input validation. Most remove one check: excess
  fractional digits in a binary literal, in the model (I1) and the port (I2); a
  boolean (I3) or a non-integer (I4) in a `FiFormat` of the model; `signed` and
  `subtract`, in the model (I5, I6) and the port (I7, I8); the result width of
  `f_lm_add_sig` (I9) and `f_lm_sub_sig` (I10); a literal with a point and no
  digit, in the model (I13) and the port (I14); whitespace, signs and a second
  prefix after the prefix of a binary literal, in the model (I15) and the port
  (I16), and of a hexadecimal one (I17, I18); and anything before a binary prefix
  (I19, I20). I11 and I12 stop padding a short fraction, in the model and the
  port. They are cross-judged.
- D1's judge also rejects a wrong edge operand reported by
  `tb_quantize_wide_vectors`. That bench stops at its first MISMATCH, before the
  summary the judge looked for.
- `scripts/run_python_model_tests.py --without-fxpmath` runs every test
  module but the fxpmath cross-check. Without the flag, a missing fxpmath
  fails the run, as before.
- Golden vectors for the values float64 arithmetic gets wrong, in
  `js/golden_vectors.json`: the two Q1.31 pairs in every
  rounding mode, 54/4 narrowed to 54/2, products up to 180 bits wide,
  multiply-adds above 53 bits on and beside a tie, decimal strings beside the
  float of the same number, the exponent bound, doubles next to a tie, and the
  literal grammar, underscores and surrounding whitespace included.
  `js/test/golden.test.mjs` also tests what a JSON vector cannot carry, such
  as a non-finite Number.
- Mutations B1 and B2 prove the port's tests. B1 narrows through float64
  again, and the replay must report both Q1.31 pairs; B2 parses decimal
  strings through `Number()`, and the replay must report three of them. Both,
  and M14, name their vectors by what they compute rather than by id, and the
  three are cross-judged. Each must fail exactly the vectors its fault reaches,
  found by applying the same fault to the exact Python model, so a replay in
  which any other vector also fails is rejected. The replay lists every failing
  vector, where it stopped at 40.
- Mutations A1-A3 prove the model's tests. A1 narrows through float64 again,
  and the Q1.31 unit tests and the wide agreement tests must fail. A2 widens
  the cross-check's domain to 54 bits, and the pinned 54/4 case must report
  that it now lies inside it. A3 saturates one below the format's largest
  value, and the agreement test must name the first geometry that disagrees.
  A1-A3 are cross-judged. M13's judge now also requires the agreement test to
  name a `trunc_zero` geometry, and allows the four tests that see the same
  fault. A judge for the Python gate names every test that must fail together
  with the assertion that test must report, so an allowed test failing for
  another reason is rejected.
- `scripts/test_run_synth_reports.py` tests `scripts/run_synth_reports.py` with
  mock vendor tools. CI runs it on every push. It is a gate of its own in
  `scripts/check_gate_mutations.py`, and mutations S1-S12, which are cross-judged,
  prove it: a build that passes on its exit code alone (S1), a requested tool whose
  absence is forgiven (S2), metrics read from another run (S3), from a file cut
  short (S4), for another clock (S8), from part of a number (S10) or from a Libero
  report of another build (S12), a tool never checked that passes (S5), a negative
  slack accepted (S6), a tool failure hidden by good metrics (S7), a relative tool
  path taken from the wrong directory (S9) and an unreadable file that ends the
  whole run (S11).

### Changed

- `scripts/run_synth_reports.py` no longer reports a build as `pass` from the
  tool's exit code alone, and no longer searches logs and reports for figures:
  - The generated script asks the tool for the figures through its Tcl commands and
    writes them to one file, `metrics.txt`, which is read strictly. Only Libero also
    needs a report, for its resources. `docs/USER_GUIDE.md` lists the commands, the
    figures and the vendor documentation.
  - Each build is now `scripted`, `missing`, `tool_failed`, `metrics_missing`,
    `timing_fail`, `unvalidated` or `pass`, which replace `pass` and `fail(N)`.
  - `unvalidated` is a complete build that meets setup timing, of a tool whose
    collection was never checked against a real run. It fails the run. All four
    tools start there, so none can pass yet.
  - Every build runs in a new directory with its own run id, and its metrics must
    state that id, the tool, top, device and clock period that were requested.
    `--keep-build` keeps earlier directories, which are not read again. The slack of
    an earlier build, made for a slower clock, could give a false Fmax.
  - The slack is the worst setup slack. For Quartus and Libero it is the worst over
    the operating conditions. Fmax is computed from it and the clock period only.
    Hold is not checked.
  - A tool named in `--tools` that is not found fails the run, even if another is
    present. It was skipped without a word. With `--tools auto` it is listed as
    `missing`.
  - An executable or directory given for a tool is the only place looked at, and a
    relative one is taken from the caller's directory. It was taken from the
    repository, or another copy on `PATH` could stand in for it.
  - A clock period such as `2,5`, one that is not positive, and one with more than
    three decimals are errors, and so is an empty `--tools` or `--module` list.
  - A file that cannot be read, or a tool that cannot start, ends that build only.
  - The summaries gain the tool version, device, commit, clock period, generics and
    run id of each build, and the reason for its status. The CSV columns that
    existed keep their names and order.
  - The tool's input is closed, so that one that stops at a prompt ends. Its output
    is saved as `run_<tool>.log`, because Vivado writes a `vivado.log` of its own.
- The generated Libero and Radiant scripts are corrected. The Libero script stopped
  at `set_root`, because it built no design hierarchy and named no library, and it
  gave its constraints to no tool. The Radiant script used commands that the
  Radiant command reference does not list and named no performance grade, which
  `LM_SYNTH_RADIANT_PERFORMANCE` now sets. It has never been run in Radiant.
- `lm_math_fi_add_sub` and `lm_math_fi_mult_add` compute an unsigned subtraction
  exactly and only then quantize it, so a negative result is no longer wrapped
  inside the entity first (#7). This changes the results 0.1.0 listed under
  Known limitations; that limitation is gone:
  - with `C_LM_SATURATE` a negative result is 0. It was the wrapped value,
    clamped to the largest unsigned value when that did not fit;
  - with `C_LM_WRAP` it is the exact result modulo `2**g_dout_w`, also when the
    output is wider than the internal result. `lm_math_fi_add_sub` on 4-bit
    operands with an 8-bit output gives 255 for 0 - 1, where it gave 31.
    Outputs no wider than 0.1.0's internal result are unchanged when no
    fraction bits are dropped;
  - a negative result is rounded as the negative number it is, which matters for
    the modes that depend on the sign: `C_LM_TRUNC_ZERO`, `C_LM_ROUND_ZERO` and
    `C_LM_ROUND_AWAY`. `lm_math_fi_add_sub` on (4,2) operands, 0 - 0.25 truncated
    toward zero into (4,0), gives 0, where it gave 7.

  The internal result of an unsigned subtraction is signed and one bit wider.
  No other configuration changes, and no latency does.
- `lm_math_fi_add_sub` has a new generic, `g_overflow`, last in the list:
  `C_LM_WRAP`, the default and the only behaviour it had, or `C_LM_SATURATE`. It
  replaces the workaround of a full-precision output followed by
  `lm_math_fi_format`. An unsupported value stops with a diagnostic, as in the
  other entities.
- **Interface change:** in the Python model and the JavaScript port, the
  difference of two unsigned values is signed, because it can be negative. `a - b`
  in Python and `a.sub(b)` in JavaScript return the exact value in a signed
  format one bit wider than before: with unsigned `(4, 0)` operands, 0 - 1 is -1
  in a signed `(6, 0)`, where it was 31 in an unsigned `(5, 0)`. The functions
  `sub` and `mult_add` quantize that value, so their results change exactly as
  the RTL's do. Code that reads the format or the raw value of a bare
  difference sees the change.
- `lm_math_fi_pkg.f_lm_add_sig` and `f_lm_sub_sig` stop with a diagnostic when
  `res_w` is narrower than either operand. Such a call returned neither the sum
  nor its low bits: `numeric_std`'s signed `resize` keeps the sign bit and drops
  the bits just below it. No entity makes one. `f_lm_add_uns` and `f_lm_sub_uns`
  are unchanged: a narrower result there is the exact one modulo `2**res_w`.
- `scripts/gen_format_vectors.py` composes `lm_math_fi_add_sub` and
  `lm_math_fi_mult_add` as the exact result followed by one quantization. The
  committed expectations of unsigned subtractions below zero change with it, in
  `sim/generic_domain/` and `js/golden_vectors.json`.
- **Interface change:** `FiValue.value`, the `fxpmath` object the Python
  model's values held, is removed. A `FiValue` now holds `raw_signed`, an
  `int`, and `fmt`; `bits`, `raw_unsigned` and `to_float()` are unchanged.
- The Python model in `model/lm_math_fi_model` is exact. It no longer uses
  fxpmath and imports nothing outside the standard library; every value is an
  integer raw value, rounded with integer and rational arithmetic. Results
  change where 0.1.0 went through float64: narrowing a raw value above
  `2**53`, such as the two Q1.31 x Q1.31 -> Q1.31 products 0.1.0 gave one LSB
  high, and reading a bit string, raw value or literal above `2**53` into a
  format with fractional bits, such as the all-ones 54/4 value 0.1.0 read as 0.
  The rounding and overflow keys and the formats `+` and `*` grow into are
  unchanged, as is that of `-` when either operand is signed.
- The model's inputs, compared with 0.1.0:
  - A decimal string is the exact rational number it spells, so `"0.1"` is
    one tenth rather than the double nearest to it, and can differ from the
    float `0.1`. A decimal string with a zero mantissa is zero at any
    syntactically valid exponent.
  - The exponent of a nonzero decimal string is bounded, and the bound
    applies to the exponent as written in the literal, less the number of
    digits after its point, not to the value's effective exponent once
    trailing zeros are removed. Past one million in magnitude it raises
    `ValueError` ("decimal exponent is outside the supported range"), where
    0.1.0, reading it through a double, stored 0. So `"1e1000001"` and
    `"0.5e-1000000"` raise, while `"10e1000000"`, the same number as the
    first, is read. Up to the bound a value takes at most about a third of a
    second.
  - Whitespace around a string is removed before its prefix is looked for, so
    `" 0b1 "` is a binary literal, where 0.1.0 raised `ValueError`, and
    `fi("0b1\n", FiFormat(8, 0, True))` is -1, where 0.1.0 counted the
    newline as a digit and returned -65.
  - A string is ASCII: any other character in it, as a digit, in a prefix, as
    a sign or as whitespace, raises `ValueError`. 0.1.0, and the exact model
    before this change, read the decimal digits of every script and removed
    Unicode whitespace, so `"\u0661\u0662"` was 12 and `"\u00a01"` was 1. The
    JavaScript port throws a `parse_error` for the same strings.
  - `fractions.Fraction` and `decimal.Decimal` inputs are exact.
  - NumPy scalars are still accepted, now without importing NumPy: integer
    scalars through `__index__` in `fi` and `raw`, floating scalars of every
    width in `fi` through `as_integer_ratio()`, so `numpy.float32(0.1)` is
    the exact value of that float32 and a `longdouble` wider than a double
    is not rounded to one.
  - A decimal string with no decimal point, read into a format with no
    fractional bits, is still read by the integer parser, which takes no
    exponent: `"1e3"` raises `ValueError` there, as in 0.1.0, while `"1.0e3"`
    is one thousand.
  - Underscores in a binary literal are not digits. 0.1.0 counted each one
    as a digit, so it took up a bit of the width and was copied by sign
    extension: `fi("0b1_0", FiFormat(8, 0, True))` is -2, where 0.1.0
    returned -66; `"0b1111_1111"` fits an 8-bit format, where 0.1.0 raised
    `ValueError` for nine digits; `fi("0b1.0_1", FiFormat(8, 3, False))` has
    raw value 10, where 0.1.0 returned 5; and `"0b_1"`, one underscore after
    the prefix, is accepted in every format, where 0.1.0 accepted it only in
    an unsigned format wider than the literal. As in Python, an underscore
    must stand between two digits or right after the prefix: `"0b1_.0"`,
    which 0.1.0 read as -66 in a signed 8-bit format, now raises
    `ValueError`, as do `"0b1__0"` and `"0b10_"`. Hexadecimal literals
    already followed this rule, in 0.1.0 too: `"0xF_F"` is 8 bits.
  - A binary literal with more digits after its point than the format has
    fractional bits raises `ValueError`, even when the extra digits are zeros.
    0.1.0 read it as if the point were not there: `"0b1.01"` had raw value 5 at
    binary points 0 and 1 as well as 2. So does a literal with a point and no
    digit, `"0b."`, which 0.1.0 read as 0 in a format with fractional bits, and
    one with two points, such as `"0b1.0.1"`, which 0.1.0 read as if it had
    none. A shorter fraction is still padded with zeros, `"0b1.1"` being 1.5 in
    an unsigned `(16, 12)` format, and a literal without a point is still the
    raw bits, at any binary point.
  - After its prefix, a binary or hexadecimal literal holds only digits of its
    base, underscores and, when binary, one point. Anything else raises
    `ValueError`: whitespace or a sign, as in `"0b1010 1010"`, `"0b-1"`, `"0x f"`
    and `"0x+f"`, and a second prefix, as in `"0b10b1"`, `"0x0x1"` and `"0x0h1"`.
    0.1.0 skipped a second prefix, a space or a plus sign among binary digits, and
    whitespace or a plus sign right after a hexadecimal prefix, and took a minus
    sign anywhere in a binary literal for a negation. `"0x0b1"` is still 177 in an
    unsigned 8-bit format, because `b` is a hexadecimal digit.
  - A binary or hexadecimal literal starts with its prefix, `"0b"`, `"b"`, `"0x"`
    or `"0h"`, once the whitespace around the string is removed. A sign, a digit
    or a point before a binary `b` raises `ValueError`: `"-b01"`, `"+b01"`,
    `"1b01"`, `"1b"` and `".b01"` do. 0.1.0 read them, in a signed 8-bit format, as
    -1, 1, -3, -1 and 1. `"-0b11"` and `"-0x1"` raise, as in 0.1.0.
  - Infinity and NaN raise `OverflowError` instead of storing 0, as a float,
    a `Decimal`, a NumPy scalar or a string: `"inf"`, `"infinity"` and
    `"nan"`, in any case and with either sign. 0.1.0 stored 0 for some
    strings and raised `ValueError` for others.
  - An integer or a result beyond 64 bits is a value: 0.1.0 raised
    `OverflowError` for some, and returned a wrong value for others, such as
    an integer whose scaled value passes `2**63` under saturate.
  - A signed one-bit value can be read, which 0.1.0 could not.
  - Rejected with `TypeError`:
    - a `FiFormat` whose `width` or `binpnt` is not an integer: a boolean, a
      float such as 8.5 or 8.0, a string or `None`. 0.1.0 accepted `True` and
      8.5. A NumPy integer scalar, or any object with `__index__`, is accepted
      and held as an `int`;
    - a `FiFormat` whose `signed`, or a `mult_add` whose `subtract`, is not a
      `bool`: 0.1.0 took any truthy value for `True`, the string `"false"`
      included. `numpy.bool_` is not a `bool`.
  - Rejected with `ValueError`:
    - a boolean, Python's or NumPy's, in `fi`, `raw` and `bits` alike: 0.1.0
      raised `OverflowError` in `fi`, took `True` as 1 in `raw`, and failed
      with `AttributeError` in `bits`;
    - `None`, which 0.1.0 stored as 0; complex values and literals; and
      `fxpmath.Fxp` objects, which 0.1.0 accepted;
    - a sign-only binary literal such as `"0b-"` or `"b-"`, which 0.1.0 read
      as 0 in an unsigned format and failed on with `IndexError` in a signed
      one;
    - a binary literal with a digit outside its radix: 0.1.0 failed on
      `"0b2"` with `TypeError` in a signed one-bit format, and read `"0b21"`
      as 1 in a signed two-bit one.
- The JavaScript port `js/lm_math_fi.mjs` is exact. It computes with `BigInt`
  and rational arithmetic, and gives the exact Python model's result for every
  input the model accepts and JavaScript can express. `js/README.md` lists
  those it cannot, and every change with examples; compared with 0.1.0, which
  reproduced fxpmath's float64 pipeline:
  - bit strings, raw values and based literals with fractional bits are exact
    above `2**53`, and can be read at a binary point of 1024 or more;
  - requantization that drops fractional bits is exact above `2**53`, so the
    two Q1.31 x Q1.31 -> Q1.31 products are no longer one LSB high;
  - integers and results beyond 64 bits are values, where some threw a
    `domain_error`. That category now means a non-finite input and nothing
    else, and the strings `"inf"`, `"infinity"` and `"nan"`, in any case and
    with either sign, throw it too, where they threw a `parse_error`;
  - a decimal string is the exact rational number it spells, under the same
    exponent bound as the model's;
  - a `Number` is rounded exactly, also one next to a tie, and every finite
    one is a value at every binary point;
  - literals follow the model's grammar: underscores in a binary literal are
    not bits, a signed one-bit value can be read, and surrounding whitespace is
    treated as the model treats it. So is the first digit of a signed literal
    exactly as long as the width:
    `fi("0b21", (2, 0, signed))` throws a `parse_error`, where 0.1.0 gave 1;
  - `toFloat()` is the exact value rounded to the nearest double in every format,
    and an infinity only when that rounding exceeds `Number.MAX_VALUE`;
  - arguments are not coerced: `raw` takes a `BigInt`, an integer `Number` or an
    integer string, `bits` a string, a `Number` or a `BigInt`, a rounding or
    overflow mode is a string, and a `FiValue` is built only from a `BigInt` its
    format holds. A Boolean, an array or another object throws a `config_error`,
    and so does a non-integer `Number` in `raw`; a string that is not an integer,
    the empty one included, throws a `parse_error` there. A format's `signed` and
    `mult_add`'s `subtract` are Booleans, or `undefined` for the default: anything
    else throws a `config_error`, where 0.1.0 took any truthy value for `true`,
    the string `"false"` included;
  - a binary literal with too many digits after its point, with two points, or
    with a point and no digit, a binary or hexadecimal one with whitespace, a
    sign or a second prefix after its prefix, and one with anything before its
    prefix throw a `parse_error`, where the model raises `ValueError`.
- `js/golden_vectors.json` is generated from the exact model, and its schema is
  `lm_math_fi.golden.v2`: the field `reference`, which names the model, replaces
  `fxpmath_version`. Its content, and so any hash pinned on it, changes.
  `scripts/gen_js_golden_vectors.py` no longer needs fxpmath.

- `scripts/check_gate_mutations.py` now reaches every gate, not only the
  generic-domain gate. Each mutation names the gate it runs: the generic-domain
  gate, the GHDL regression, the Python model tests, the JavaScript
  golden-vector replay or the repository hygiene check. Every targeted gate must
  pass on the unmodified tree first, and a gate that stopped before running its
  checks is reported as an infrastructure failure rather than as a detection.
  One mutation per newly reachable gate proves it: a delay line that ignores
  clock enable, a Python model that floors where it should truncate toward
  zero, a JavaScript port that rounds every nearest-even tie up, and a source
  file without its copyright line. The pull-request CI job that runs the script
  now installs the Python model dependencies and Node.js.
- `scripts/check_gate_mutations.py` holds every gate run to what the unmodified
  tree runs. The Python and JavaScript gates must run at least one test and,
  under a mutation, as many as on the unmodified tree, skipped tests excluded.
  Both GHDL gates must hear from every unit their runner lists, and a unit that
  stops at analysis or elaboration is an infrastructure failure unless the
  mutation declares that phase. M4 now requires GHDL's diagnostic against the
  declaration it edits, and M15 the exact path of the file it edits. Files a
  mutation touches are restored from a byte snapshot and checked by SHA-256,
  not through git. `scripts/run_ghdl_tests.py` prints one result line per
  testbench. The vector-file mutations name the generic-domain gate and run
  its vector bench directly, after that gate's baseline and after the bench
  has passed on the committed vector file. The cross-judge matrix applies only
  each judge's required and forbidden patterns, so that every cell is decided
  by attribution rather than by gate structure.
- CI runs Node.js 24 LTS, in place of Node.js 20, which is end-of-life, in
  every job that sets up Node.js, and uses `actions/checkout` and
  `actions/setup-node` v7, which themselves run on Node.js 24.

- `.gitattributes` fixes the line endings of every text file to LF, in the
  repository and in every working tree. A clone with `core.autocrlf=true`
  converted the generated files, and the `--check` of both generators failed on
  an untouched tree. Five files that were stored with CRLF are now LF:
  `CHANGELOG.md`, `CONTRIBUTING.md`, `TESTPLAN.md`, `docs/VERIFICATION.md` and
  `sim/generic_domain/tb_quantize_vectors.vhd`. Their text does not change.

### Deprecated

- `C_LM_ROUND_NEAREST` and `C_LM_ROUND_INF` are deprecated in favour of
  `C_LM_ROUND_EVEN` and `C_LM_ROUND_AWAY`, the modes they alias. Their values
  are unchanged and every entity still accepts them. The calculator and
  reference-model option `round_inf` is not deprecated.
  `scripts/check_repo_hygiene.py` requires every Markdown line, and every
  comment in `src/`, that names either constant to say on that line that it
  is deprecated, and `tb_lm_math_fi_pkg` pins both values. The names match
  in any case, as whole identifiers, and in `src/` both `--` comments and
  block comments count.
  `scripts/check_gate_mutations.py` proves both checks: H1 drops the mark
  from a README row, and H2 changes the value of the deprecated constant
  that row names.

## [0.1.0] - 2026-10-07

First tagged release. An earlier revision of this file labelled the initial
content 1.0.0; no 1.0.0 tag or release was ever published, and that content is
included in this entry.

### Added

- Self-contained fixed-point VHDL-2008 RTL under Apache-2.0: the package
  `lm_math_fi_pkg` and the entities `lm_math_fi_delay`, `lm_math_fi_format`,
  `lm_math_fi_add_sub`, `lm_math_fi_mult` and `lm_math_fi_mult_add`.
- Generic-domain assertions on every entity that has an enumerated generic, which
  is every entity except `lm_math_fi_delay`, whose generics are bounded by their
  subtypes. An out-of-domain signedness, rounding mode, overflow mode, direction
  or add/subtract selector now fails with a message naming the entity, the
  generic, the offending value and the accepted values. VHDL assertions are a
  simulation and elaboration diagnostic; most synthesis tools ignore them, and
  `docs/VERIFICATION.md` records what that means.
- Diagnostics on the rounding-mode and overflow fallback branches of
  `lm_math_fi_pkg.f_lm_quantize`. Every supported constant now has an explicit
  branch, so an unrecognised value stops instead of silently bit-truncating or
  wrapping.
- Python fixed-point reference helpers in `model/lm_math_fi_model`, a wrapper over
  `fxpmath==0.4.10`, and their tests.
- `js/lm_math_fi.mjs`, a zero-dependency ES module port of the Python reference
  model (#3). It exposes `FiFormat`, `fi`, `bits`, `raw`, `quantize`, `add`,
  `sub`, `mul` and `mult_add`, accepts the Python model's rounding and overflow
  keys, and follows fxpmath's float64 conversion pipeline, including where that
  pipeline is lossy, rather than computing exact rational results.
- The binary-point domain in `docs/USER_GUIDE.md`: what a binary point means, that
  it may equal or exceed the width, what actually bounds it in practice, and that
  the package helpers accept a wider domain than the entities can express.
- Self-checking testbenches under `sim/tb/`, one for the package and one for each
  entity, six in all. CI runs them under GHDL with `scripts/run_ghdl_tests.py`.
  QuestaSim scripts for the same testbenches are included under `sim/questasim/`;
  CI does not run them.
- The golden-vector oracle for the JavaScript port (#4): `js/golden_vectors.json`,
  6342 vectors generated from the Python model by
  `scripts/gen_js_golden_vectors.py`, and `js/test/golden.test.mjs`, which replays
  every vector against the port under Node's built-in test runner. The file
  carries no commit hash, timestamp or random field, so regenerating it
  reproduces it byte for byte, and `--check` compares the full bytes. Inputs on
  which fxpmath raises are recorded as expected-error vectors whose category is
  derived from the exception type, and the port must throw an error of the same
  category. CI runs both the byte-exact check and the replay.
- `scripts/run_ghdl_generic_domain_tests.py`, which gates the generic and format
  domains in both directions, using the units under `sim/generic_domain/`: a
  legal value must never be rejected, and an illegal one must be rejected in the
  phase the case declares, attributed to the specific assertion or generic
  subtype that case exists to exercise. Attribution is by source location,
  derived from `src/` on each run; two assertions keyed on the same thing are an
  ambiguity it refuses to resolve rather than one it picks from. It re-runs the
  generator with `--check` on every invocation.
- A coverage policy stated in `sim/generic_domain/tb_quantize_vectors.vhd`
  rather than derived from the vector file: every geometry must carry every
  combination of input value, source signedness, destination signedness,
  rounding mode and overflow mode exactly once, with the signednesses and modes
  being those `lm_math_fi_pkg` accepts, and the declared geometries must cover
  all eight geometry families the bench classifies for itself. The product is
  enforced through a canonical row order the bench defines plus a row count
  equal to the product of the domain sizes. Which signednesses and modes are
  required is asked of the package on each run, so a mode added there is
  demanded of the vectors, in every combination, rather than left silently
  uncovered. A vector set reduced but kept internally consistent fails, and the
  diagnostic names each signedness or mode absent from the failing geometry, or
  says that the shortfall is in the combinations rather than in any dimension.
- `sim/generic_domain/f_lm_quantize_vectors.txt` and
  `sim/generic_domain/tb_degenerate_formats.vhd`, the committed expectations, and
  `sim/generic_domain/tb_legal_sweep.vhd`, which instantiates every entity across
  the full legal cross-product of its discrete-domain generics.
- A statement in `docs/VERIFICATION.md` of what these gates claim: they catch
  accidental regression, and do not claim to resist deliberate tampering.
- `scripts/gen_format_vectors.py`, which produces every committed format
  expectation from the documented semantics using arbitrary-precision integers
  and fractions. Decoding, rescaling, rounding and overflow are implemented
  twice, in two references that share none of that arithmetic, compared on the
  emitted bit string, and it refuses to emit unless both agree. The composition
  of each operation is written once and is checked only by the gate's
  comparison against the RTL. It imports nothing from `src/`, `model/` or
  `js/`.
- `scripts/check_gate_mutations.py`, which breaks the repository in known ways and
  requires the gate to notice each one, naming the check that must fail and what
  it must say. Mutations that fail the same check are cross-judged, so that no
  judge is satisfied by another mutation's output. CI runs it on pull requests;
  it edits tracked files while it runs, so it is not part of the per-push gate.
- Repository hygiene checks in `scripts/check_repo_hygiene.py`, pre-commit hooks
  that run them, and GitHub Actions CI.
- `scripts/run_synth_reports.py`, which writes Vivado, Quartus, Radiant and Libero
  build scripts under `build/synth` and runs whichever of those tools it finds
  installed, or only writes the scripts with `--emit-only`. No synthesis tool
  runs in CI, and the script's presence is not evidence that any of these tools
  was run for this release.

### Changed

- **Interface change.** `g_pipeline_input` on `lm_math_fi_add_sub` is now
  `natural range 0 to 1`. It previously accepted any natural and treated every
  value above zero as one register stage; values above 1 are now rejected.
  Instantiations passing 0 or 1 are unaffected.
- **Interface change.** Every width generic is now `positive` rather than
  `natural`: `g_data_w`, `g_din_w`, `g_dout_w`, `g_din1_w`, `g_din2_w`,
  `g_din_a_w`, `g_din_b_w` and `g_din_c_w`. A width of 0 previously analysed,
  elaborated and ran, producing a degenerate null-vector instance.
- Narrowed the remaining `integer` generics to `natural`: `g_pipe_stages`,
  `g_round_mode`, `g_din_a_type`, `g_din_b_type` and `g_dout_type` on
  `lm_math_fi_mult`, `g_round_mode` and `g_representation` on
  `lm_math_fi_mult_add`, and `g_direction` on `lm_math_fi_add_sub`. No `integer`
  generic remains in the library.
- The local gate documented in `CONTRIBUTING.md`, `docs/VERIFICATION.md` and
  `TESTPLAN.md` now lists every check CI runs on a push, in CI's order. CI's
  behaviour is unchanged.

### Fixed

- `lm_math_fi_mult_add` aborted elaboration with a bound check failure whenever a
  binary point exceeded its width: `C_MULT_INT_W` and `C_ADDEND_INT_W` count bits
  above the binary point and were declared `natural`, so they failed for a purely
  fractional operand or addend. They are now `integer`. A binary point at or above
  the width is a legal format, and the other three quantizing modules already
  handled it. No result changes for any configuration that previously elaborated.
- `lm_math_fi_mult_add` given `C_LM_ADDSUB` and `lm_math_fi_add_sub` given a
  representation other than `C_LM_SIGNED` or `C_LM_UNSIGNED` previously selected
  no generate branch, left the result undriven and simulated silently at all-`U`.
  Both now stop with a diagnostic.

### Known limitations

- `lm_math_fi_add_sub` has no overflow-mode generic. It forms the sum or
  difference at full precision and then wraps it into the output format, so the
  result wraps whenever it does not fit the output format, for example when the
  output is narrower than the full-precision sum at the same binary point.
- Workaround: set `g_dout_w` and `g_dout_binpnt` to the full-precision format,
  which the entity computes internally as `C_RES_W` and `C_RES_BINPNT`, and feed
  the result to `lm_math_fi_format` with `g_overflow => C_LM_SATURATE`. Those two
  constants are local to the architecture, so the instantiating design has to
  compute the same values: `C_RES_BINPNT` is the larger of the two input binary
  points, and `C_RES_W` is the larger of the two inputs' integer-bit counts
  (width minus binary point) plus `C_RES_BINPNT` plus 1.
- The workaround does not recover an unsigned subtraction whose mathematical
  result is negative. That result has already wrapped within the full-precision
  format, as `sim/tb/tb_lm_math_fi_add_sub.vhd` asserts, so downstream
  saturation passes the wrapped value through when it fits the output format
  and clamps it to the largest unsigned value when it does not; in neither case
  is the result zero.
- `lm_math_fi_mult_add` with `g_representation => C_LM_UNSIGNED` and
  `g_add_sub => C_LM_SUB` behaves the same way: a negative difference wraps in
  the internal accumulator before `g_overflow` is applied, so `C_LM_SATURATE`
  passes the wrapped value through when it fits the output format and clamps it
  to the largest unsigned value when it does not; in neither case is the result
  zero.

[0.1.0]: https://github.com/LogiMentor/lm_math_fi/releases/tag/v0.1.0
