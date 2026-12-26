<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright 2026 LogiMentor -->

# Verification

## Gates

The public-release gate is:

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

CI splits them across three jobs: repository hygiene with full ref inspection,
and the synthesis-report tests, which use mock vendor tools;
the Python model tests, the JavaScript golden-vector check, the GHDL regression,
the generic-domain gate and a post-regression hygiene check; and the Node golden
test. `scripts/check_gate_mutations.py` is deliberately not in the per-push
gate, because it edits tracked files while it runs; pull-request CI runs it in a
fourth job, and you can run it by hand when changing a gate.

## Scope

The regression checks:

| Area | Coverage |
|---|---|
| Signed and unsigned arithmetic | add/subtract, multiply, multiply-add |
| Binary-point conversion | resize, fractional input/output alignment |
| Rounding | bit truncation, truncate toward zero, floor, ceil, nearest-even, nearest tie directions |
| Overflow | wrap and saturation |
| Pipeline behavior | declared latencies and clock-enable hold/resume |
| Delay line behavior | zero, one-cycle, and multi-cycle delays |
| Python model | exact; agrees with both references of the vector generator on every committed RTL vector, and with `fxpmath` on a seeded sample drawn from the cross-check's sampling domain |
| JavaScript port | exact; gives the Python model's result on every golden vector, narrow, wide and on the literal grammar |
| Generic domains | every legal value of every discrete-domain generic is accepted, and every out-of-domain value is rejected with a diagnostic naming the generic |

## Generic Domains

`scripts/run_ghdl_generic_domain_tests.py` gates the generic domains in both
directions, using the units under `sim/generic_domain/`.

Positive half: every entity is instantiated across the full legal cross-product
of its discrete-domain generics and run past time 0, and no assertion may fire;
every entity is driven at degenerate binary points - equal to the width, above
the width, bit weights disjoint either way, one bit of overlap, and width 1 - and
the result is checked, not only that it elaborates; `f_lm_quantize` is replayed
against committed vectors that pin its arithmetic for every combination of input
value, source and destination signedness, rounding mode and overflow mode across
fifteen format geometries; `f_lm_quantize` is replayed again at widths up to
64 bits, on six geometries, against vectors whose inputs the bench computes
itself - named edge patterns derived from each geometry, and samples it draws
from one plain xorshift64 stream - in every combination of source and
destination signedness, rounding mode and overflow mode. The seed and the
sampling policy are stated in that bench, not taken from the file: the seed is
a constant of the bench, the stream runs through the whole file once and is
never re-seeded, and a file must restate the seed for its readers exactly
once, with the bench's value. The order of the geometries is canonical and
owned by the bench, strictly increasing (old_w, old_bp, new_w, new_bp): the
stream gives its blocks to the geometries in that order, and a file that
declares its geometries in any other order fails, so it cannot choose which
block a geometry receives; the four quantizing entities are replayed at widths
up to 64 bits as well, one instance for each case of a list that their bench,
`tb_wide_entities`, owns, under the same policy: the bench computes each
case's edges, among them the two Q1.31 x Q1.31 pairs on which a float64
product is one LSB off exact arithmetic, draws the samples from its own seed,
which the file must restate exactly once, and owns the order of the cases, in
which the file must declare every one of them, each at its position; the
catalogue, the stream, the domains and the field reader the two wide benches
share are in `tb_wide_pkg`; every entity's latency is measured at pipeline
depths 0 to 3 and compared with its latency function and with the documented
latency table, and each architecture is checked in source to take its
`C_LATENCY` from that function; and every negative testbench is run once with
no override, proving its defaults are all legal.

A binary point may equal or exceed its width; see the binary-point section of
docs/USER_GUIDE.md. Nothing constrains a binary point against a width, so the
gate covers that region rather than excluding it.

Negative half: one case per generic-domain check, selected by a top-level
generic override. A case passes only when the run fails, the testbench does not
reach its completion marker, and the output carries what the runner expects for
that case.

### What these gates claim

The gates in this repository catch accidental regression. They do not claim to
resist deliberate tampering. A new gate is not merged until a committed mutation
turns it red. A gate that passes because someone edited a testbench so that it
lies is not considered a defect in the gate.

`scripts/check_gate_mutations.py` is the committed record of that first
requirement: it breaks the repository in known ways and requires the gate to
notice each one, naming both the check that must fail and what it must say. It
edits tracked files while it runs, so it is not part of the per-push CI; CI runs
it on pull requests.

Each mutation names the gate it runs: the generic-domain gate, the GHDL
regression, the Python model tests, the JavaScript golden-vector replay, the
repository hygiene check or the synthesis-report tests. Every gate a mutation targets must pass on the
unmodified tree before any mutation runs, and only the targeted gate's output
is judged. The vector-file mutations name the generic-domain gate as well:
they run its vector bench, `tb_quantize_vectors`, directly in the build that
gate's baseline left, once the bench has passed on the committed vector file. A
gate that stopped before running its checks, for example because
a dependency is missing, is reported as an infrastructure failure, never as a
detection. Running the script therefore needs every gate's toolchain: GHDL,
the packages in `requirements-dev.txt`, and Node.js.

A gate that ran less than it should is an infrastructure failure as well. The
Python, JavaScript and synthesis-report gates must run at least one test, and under a mutation
exactly as many as on the unmodified tree. A skipped test does not count as one
that ran, and neither does the test file itself, which Node.js reports as a test
when the file throws while loading or registers no test. Both GHDL gates must
hear from every unit their runner lists, and every unit must analyse and
elaborate unless the mutation declares that phase as its expected outcome.

The script does not restore files through git. Before the first mutation it
snapshots the bytes of every file a mutation may touch. After each mutation,
however it ends, it writes those bytes back, removes the files the mutation
created, and compares each file's SHA-256 with the snapshot. A file that does
not match stops the run.

**Limits of mutation judges.** A judge discriminates by what the gate prints, so
two distinct causes that produce the same diagnostic are not told apart. M12's
judge accepts a change to the testbench's instance of the delay line as readily
as a change to the delay line itself, when both make the same check fail with
the same values. M13's judge accepts a Python model that maps `trunc_zero` to
`nearest_neginf` as readily as one that maps it to `floor`, because both fail
the same test with the same assertion. The wide benches stop at their first
mismatch by design, so a judge that relies on one, such as D4's, does not see a
fault in a later row of the vector file. Hand-editing a committed golden vector is
deliberate tampering, outside the scope stated above. It is caught by the
provenance check, `python scripts/gen_js_golden_vectors.py --check`, which
regenerates the vectors and compares them byte for byte.

**Exact failures of the JavaScript port's mutations.** M14, B1, B2, I2, I12, I14,
I16, I18 and I20 must make the golden replay fail on exactly the vectors their
fault reaches. The harness finds those by applying the same fault to the exact Python model in memory and
replaying the generator's vectors: the ones whose result changes must fail, and
no other may. The committed vector file is not consulted, so a vector that fails
for another reason, a corrupted expectation included, is rejected. The replay
lists every failing vector, with no limit, so that none is hidden.

## Reference Model

`model/lm_math_fi_model` is exact: it holds every value as an integer and
rounds with integer and rational arithmetic, with no floating-point step. Its
tests compare it with two other implementations:

- **The vector generator.** `model/tests/test_against_generator.py` requires
  the model to give the result of both of the generator's references, RefA and
  RefB, on every vector the generator writes: the full product of the narrow
  geometries, the narrow entity cases, the wide geometries and the wide entity
  cases. The model shares no code with the generator, and composes the
  arithmetic its own way, in growing formats, where the generator composes it
  the RTL's way; a test checks that neither imports the other.
- **fxpmath.** `model/tests/test_fxpmath_crosscheck.py` compares the model
  with `fxpmath==0.4.10`, driven as the 0.1.0 model drove it, on operations
  drawn from the cross-check's sampling domain. The sampling domain is a deliberately conservative subset
  of the operations on which fxpmath agrees with exact arithmetic; it does
  not characterise where fxpmath is exact, and an operation outside it may
  well agree. It is:
  - every format involved, the operands, the format an operation grows into
    and the output, is at most 53 bits wide, has a binary point of at most
    1023, and is not a signed one-bit format;
  - every requantization that gains fractional bits keeps its source width
    plus the bits it gains within 53;
  - a float input is exactly a value of the format it is read into: finite,
    a multiple of `2**-binpnt` and within the format's range, so reading it
    never rounds or overflows. Rounding is exercised by the requantizations
    of `quantize`, `add`, `sub`, `mul` and `mult_add`;
  - an integer input is read into a format whose binary point is at most 62,
    and its value scaled by `2**binpnt` is below `2**63` in magnitude, so
    `fi(0, FiFormat(20, 100, False))` lies outside;
  - every input is a Python `int` or `float`, a bit string or a raw value;
    NumPy inputs are left to the model's own tests, and no string literal
    is drawn, so the literal grammar lies outside.

  A seeded sample of 4000 operations from the sampling domain must agree bit
  for bit; it draws one format in five with a binary point between 900 and
  1100, across the bound. The sampling domain was also checked on 84,000
  sampled operations, the seeded 4000 and 20,000 from each of four other
  seeds, with no disagreement.

  One step is not the 0.1.0 model's. fxpmath gives the difference of two
  unsigned values an unsigned format and wraps a negative one; the exact
  model's is signed. The cross-check therefore reads both operands into a
  signed format one bit wider before fxpmath subtracts them.

  Eight known disagreements are pinned, each required to lie outside the
  sampling domain:
  - the all-ones 54/4 value narrowed to 54/2, which fxpmath reads as 0;
  - the two Q1.31 x Q1.31 -> Q1.31 pairs, whose 64-bit product fxpmath
    narrows one LSB high;
  - a signed one-bit value, which fxpmath cannot hold;
  - `raw(1, FiFormat(8, 1024, False))`: the exact model keeps raw value 1,
    fxpmath raises `OverflowError`;
  - `math.nextafter(-0.5, 0.0)` in `FiFormat(8, 0, True)`, rounded with
    `nearest_neginf` and with `nearest_away`: the exact model gives 0,
    fxpmath -1, as if the value were the tie -0.5;
  - `numpy.uint64(0)` at binary point 63: the exact model gives 0, fxpmath
    raises `OverflowError` with NumPy 2. With NumPy 1, which promotes integers
    by value, fxpmath gives 0 too, and the test requires that instead;
  - `"0b1_0"` in `FiFormat(8, 0, True)`: the exact model gives -2, fxpmath
    -66, counting the underscore as a digit that sign extension copies.

The requantization condition is needed. Without it, a requantization between
two formats of at most 53 bits can shift a raw value past 64 bits before
storing it, and fxpmath loses that value, under wrap and under saturate alike.

`scripts/run_python_model_tests.py` fails when fxpmath is not installed. With
`--without-fxpmath` it runs every module but the cross-check and says that the
cross-check did not run; CI never passes that flag.

The JavaScript port in `js/` computes exactly as well, and its golden vectors
come from this model: `js/test/golden.test.mjs` requires the port to give the
model's result, or an error of the matching category, on every vector of
`js/golden_vectors.json`. `js/README.md` lists the inputs the model accepts that
JavaScript cannot express, and the few places where the two differ on purpose.

**Limits of the deprecated-name rule.** The hygiene check requires every
Markdown line, and every comment line in `src/`, that names
`C_LM_ROUND_NEAREST` or `C_LM_ROUND_INF` to say "deprecated". The word
anywhere on the line satisfies it, even in a negated use such as "not
deprecated". In Markdown every line is text, so a name inside a link target,
or inside a VHDL string literal quoted in a code block, is checked like prose
and may be rejected. In `src/` a string literal is code and is not checked.
Both limits are accepted: the rule guards against accidental omission, not
against a deliberately misleading line, and its false positives fail closed.

To read `src/`, the rule uses a simplified VHDL lexer, `scripts/vhdl_lexer.py`,
not a full one; the latency source check below reads code through the same
lexer. Two constructs are known to mislead it:

- a qualified character literal that contains a double quote, such as
  `character'('"')`, which the lexer reads as the start of a string literal
  and which can therefore hide a comment, or code, later on the same line;
- an extended identifier (`\...\`), whose characters the lexer reads as
  ordinary text, so that one can create or hide a comment.

Both are accepted as out of scope: neither appears in this repository, and
neither is a plausible accidental omission.

**Limits of the latency source check.** The generic-domain runner checks in
source that each architecture declares `C_LATENCY` from its own latency
function, called with its own generics, uses it, and uses its depth generic
nowhere else except as a formal in a generic map or port map. That verifies
where `C_LATENCY` comes from, not that the pipeline is built from it. An
architecture that declares `C_LATENCY` correctly but builds its pipeline from
something else passes the source check; if its latency then differs from the
function's, `tb_latency`'s measurement catches it, not the source check. If the
latency happens to be the same, nothing fails, and the entity behaves as its
function says.

The check also requires the latency function to be called with positional
arguments, as every architecture in this repository does. A call with named
association, such as `f_lm_fi_format_latency(g_pipe_stages => g_pipe_stages)`,
is valid VHDL but is rejected; the check fails closed.

Two mechanisms enforce the domains, and they have different reach.

Width and pipeline-depth domains are contiguous numeric bounds, so they live in
the generic's own subtype: widths are `positive`, pipeline depths are `natural`,
and `lm_math_fi_add_sub.g_pipeline_input` is `natural range 0 to 1`. Every tool
that reads the entity enforces those, synthesis included.

Rounding modes, overflow modes, representations and the multiply-add selector
are enumerations encoded as integers. Their admissible set can grow and is not
contiguous in every case, and a range repeated on each entity would drift from
the constants in `lm_math_fi_pkg`, so they are checked by concurrent assertions
instead. A VHDL assertion is a simulation and elaboration diagnostic: an
out-of-domain rounding, overflow or representation value is rejected when the
design is simulated or elaborated, and is not rejected by synthesis tools that
ignore assertions. Ports and generics deliberately use standard types only, so
that an integrator never has to reference this library's package to instantiate
a module and so that mixed-language instantiation keeps working; that choice is
what rules out an enumerated generic type, which would have carried the domain
into synthesis.

## Known Limits

The regression is not exhaustive. Apart from the seeded samples in the two
wide vector files, which their benches regenerate and check like every other
input, it does not include random stimulus. It does not include formal proofs
or coverage collection.

The wide entity cases are a fixed list, not a sweep. `tb_wide_entities` sweeps
`lm_math_fi_format`, on six geometries, and `lm_math_fi_add_sub`, on one, adding
and subtracting, over every signedness, rounding mode and overflow mode the
package accepts. `lm_math_fi_mult` only
truncates and rounds (`C_LM_TRUNC`, `C_LM_ROUND`), on three geometries.
`lm_math_fi_mult_add` adds and subtracts in both signednesses and both overflow
modes, on three geometries, but in five of the nine rounding modes, and in two
or three on each. Other configurations of those two are checked only at narrow
widths.

Latency is checked only where `tb_latency` measures it, on the configurations
it instantiates, which are narrow formats. The wide benches check values, not
latency: each holds a row for the entity's latency function plus two clocks,
so an extra pipeline stage confined to a wide configuration is not detected.
This is accepted because pipeline depth in this RTL does not depend on width.

No reset behavior is verified because the RTL has no reset ports. Pipeline
contents before the first valid sample are unspecified; integrations that need
deterministic startup should add project-specific valid, flush, or reset
wrapping.

No vendor synthesis flow is part of CI. `scripts/run_synth_reports.py` can
generate local Vivado, Quartus, Radiant, and Libero scripts under
`build/synth`, but timing and utilization depend on local tool versions,
devices, constraints, and multiplier inference choices.

`scripts/test_run_synth_reports.py` tests how that script judges a build, with
mock tools only. It does not show that the generated Tcl runs on a given release
of a real tool, or that the script recognises that release's report wording. A
required figure it does not recognise makes the build `metrics_missing`; a
violation it does not recognise goes unnoticed if every required figure is read.

The generated constraints define the clock and no input or output delay, so only
register-to-register paths are timed. With their default generics,
`lm_math_fi_delay`, `lm_math_fi_format` and `lm_math_fi_add_sub` hold a single
register stage and have no such path. A tool that reports no slack for them
leaves them `metrics_missing`. For Vivado the script reads the setup slack only.

A slack is rejected if the build states another clock period than the one asked
for. The script reads that period from Vivado and Quartus. For Radiant and Libero
it takes the slack to belong to the clock it constrained the build with.

The current multiplier RTL is generic and portable. It does not yet implement a
device-aware generated wide-multiplier architecture with DSP tiling, placement,
or register-placement policy.

There is no fixed-point divider module in this repository.
