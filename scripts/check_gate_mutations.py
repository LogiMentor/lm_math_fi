#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 LogiMentor

"""Check that the repository's gates actually fail when they should.

A gate that cannot fail is not a gate. This script breaks the repository in a
known way, runs the gate that mutation targets, and requires it to fail FOR THE
STATED REASON - then puts everything back.

Every mutation names the gate it runs, one of GATES below: the generic-domain
gate, the GHDL regression, the Python model tests, the JavaScript golden-vector
replay, the repository hygiene check or the synthesis-report tests. Only that gate is run for it, and its
output is the only output judged. Each gate is first run once on the unmodified
tree and must pass there, so a mutation is never credited with a failure the
tree already had. The vector-file mutations V1-V10 name the generic-domain gate
too: they run its vector bench, tb_quantize_vectors, directly in the build its
baseline left, after that bench has passed on the committed vector file.

A mutation counts as caught only when the check it targets is the one that
failed, identified by name, and the diagnostic that check produced says what the
mutation declares it should say. A gate that fell over before reaching that check
is reported as an infrastructure failure, never as a detection: a Python
traceback, a missing dependency or a missing build is not evidence that a gate
works.

A gate that ran less than it should is an infrastructure failure too, at the
baseline and under every mutation:
  * the Python and JavaScript gates must run at least one test, and under a
    mutation exactly as many as they run on the unmodified tree; a skipped test
    does not count as one that ran. The JavaScript
    test file must never be reported as a test itself, which is what Node.js
    does when the file throws while loading or registers no test;
  * every unit the GHDL gates run, as their runners list them, must report.
    Every unit must also analyse and elaborate, unless the mutation declares
    that phase as its expected outcome.

  python scripts/check_gate_mutations.py          run them all
  python scripts/check_gate_mutations.py --list   name them without running

The Python model gate needs the packages in requirements-dev.txt, and the
JavaScript gate needs Node.js on PATH (or --node).

SCOPE. The gates catch accidental regression. They do not claim to resist
deliberate tampering, and no mutation here edits a testbench so that it
misreports. See the verification strategy note in docs/VERIFICATION.md.

A judge can be too loose as well as too strict: if two mutations fail the same
check, a judge that only looks for that check's failure would accept either
mutation's output for the other. It can also overlook a failure the mutation does
not explain. So the judges of the JavaScript port's mutations that fail the
golden replay, M14, B1, B2, I2, I12, I14, I16, I18 and I20, require it to
fail on exactly the vectors their fault reaches, no fewer and no more: the same
fault is applied to the exact Python model, in memory, and the vectors whose
result it changes are the ones that must fail.

The mutations that share a failing check are also cross-judged after the run - every judge's required and forbidden
patterns are applied to every one of those mutations' outputs, and must accept
its own output and reject the rest. Only the patterns are applied: the gate's
structure and completeness checks are left out, so that a cell is decided by
attribution and by nothing else. That matrix is printed, with the patterns that
reject each cell, and a judge whose patterns accept another mutation's output
fails the harness.

This is deliberately not run on every push: it edits tracked files while it runs.
CI runs it on pull requests. It refuses to start unless the working tree is
clean. Before anything is edited it snapshots the bytes of every file a mutation
may touch; after each mutation, even one that fails or raises, it writes those
bytes back, removes the files the mutation created, and compares every file's
SHA-256 with the snapshot. Git is not used to restore anything, so an index lock
or a line-ending setting cannot change what is put back. A file that does not
match stops the harness.
"""

from __future__ import annotations

import argparse
import ast
import functools
import inspect
import hashlib
import json
import math
import re
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Callable
from unittest import mock

# The golden-vector generator and the Python model are imported to compute which
# vectors a fault reaches. A bytecode cache beside them would be generated output
# outside build/, which the hygiene check rejects.
sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
GENERATOR = ROOT / "scripts" / "gen_format_vectors.py"
WORKDIR = ROOT / "build" / "ghdl_generic_domain"

RUNNER = "scripts/run_ghdl_generic_domain_tests.py"
REGRESSION = "scripts/run_ghdl_tests.py"
GEN = "scripts/gen_format_vectors.py"
TB_DELAY = "sim/generic_domain/tb_neg_delay.vhd"
TB_FORMAT = "sim/generic_domain/tb_neg_format.vhd"
SRC_DELAY = "src/lm_math_fi_delay.vhd"
SRC_FORMAT = "src/lm_math_fi_format.vhd"
SRC_ADD_SUB = "src/lm_math_fi_add_sub.vhd"
SRC_MULT_ADD = "src/lm_math_fi_mult_add.vhd"
SRC_MULT = "src/lm_math_fi_mult.vhd"
VECTORS = "sim/generic_domain/f_lm_quantize_vectors.txt"
WIDE_VECTORS = "sim/generic_domain/f_lm_quantize_wide_vectors.txt"
WIDE_ENTITY_VECTORS = "sim/generic_domain/wide_entity_vectors.txt"
ENTITY_TB = "sim/generic_domain/tb_degenerate_formats.vhd"
MODEL = "model/lm_math_fi_model/__init__.py"
MODEL_CROSSCHECK = "model/tests/test_fxpmath_crosscheck.py"
JS_PORT = "js/lm_math_fi.mjs"
JS_TEST = "js/test/golden.test.mjs"
JS_VECTORS = "js/golden_vectors.json"
SRC_PKG = "src/lm_math_fi_pkg.vhd"
README = "README.md"
SYNTH = "scripts/run_synth_reports.py"
SYNTH_TEST = "scripts/test_run_synth_reports.py"

# Every file a mutation may edit. Their bytes are snapshotted before the first
# mutation and written back after each one, and _edit() refuses a file that is
# not listed, so a new mutation cannot leave a tracked file modified behind it.
TOUCHED = [RUNNER, GEN, TB_DELAY, TB_FORMAT, SRC_DELAY, SRC_FORMAT, SRC_ADD_SUB,
           SRC_MULT, SRC_MULT_ADD, VECTORS, ENTITY_TB, MODEL, JS_PORT, SRC_PKG,
           README, WIDE_VECTORS, WIDE_ENTITY_VECTORS, MODEL_CROSSCHECK,
           SYNTH]

# The gates a mutation can target, in the order their baselines run. Each is
# the command CI runs for that gate, with one exception: the JavaScript replay
# is run with the TAP reporter, so that its output has the same shape on every
# Node.js version rather than whatever the default reporter prints.
GATES = {
    "generic-domain": "the generic-domain gate (scripts/run_ghdl_generic_domain_tests.py)",
    "ghdl-regression": "the GHDL regression (scripts/run_ghdl_tests.py)",
    "python-model": "the Python model tests (scripts/run_python_model_tests.py)",
    "js-golden": "the JavaScript golden-vector replay (js/test/golden.test.mjs)",
    "hygiene": "the repository hygiene check (scripts/check_repo_hygiene.py --no-history)",
    "synth-report": "the synthesis-report tests (scripts/test_run_synth_reports.py)",
}


def gate_command(gate: str, ghdl: str, node: str) -> list[str]:
    commands = {
        "generic-domain": [sys.executable, RUNNER, "--ghdl", ghdl],
        "ghdl-regression": [sys.executable, REGRESSION, "--ghdl", ghdl],
        "python-model": [sys.executable, "scripts/run_python_model_tests.py"],
        "js-golden": [node, "--test", "--test-reporter=tap", JS_TEST],
        "hygiene": [sys.executable, "scripts/check_repo_hygiene.py", "--no-history"],
        "synth-report": [sys.executable, SYNTH_TEST],
    }
    return commands[gate]


# Text that means the harness itself, or the environment, went wrong - never a
# detection.
INFRASTRUCTURE_SIGNS = [
    "Traceback (most recent call last)",
    "was not found on PATH",
    "SyntaxError",
    "missing Python dependency",
    "ERR_MODULE_NOT_FOUND",
    "Cannot find module",
    # unittest reports a test module it could not import as one failing test,
    # with a traceback and "Ran 1 test", so neither of the Python gate's other
    # signs would catch it.
    "Failed to import test module",
]


@dataclass(frozen=True)
class Judge:
    """What the failing output must and must not say for a mutation to count.

    Every pattern in `require` must match some line of the output, and no
    pattern in `forbid` may match any line. Patterns are regular expressions.
    `forbid` is what keeps a judge honest: a mutation that leaves every
    dimension complete must not be accepted on the strength of a note that
    names an absent one, and the other way round. When `python_failures` is
    set, every listed unittest test must have exactly one failure report
    with its own assertion pattern, and no other tests may fail. When
    `golden_fault` is set, one of GOLDEN_FAULTS, the golden replay must report
    every vector that fault reaches and no other."""
    require: tuple[str, ...]
    forbid: tuple[str, ...] = ()
    python_failures: tuple[tuple[str, str], ...] = ()
    golden_fault: str | None = None

    def describe(self) -> str:
        text = " and ".join(f"say {r!r}" for r in self.require)
        if self.forbid:
            text += "; and not " + " nor ".join(f"{f!r}" for f in self.forbid)
        if self.python_failures:
            text += "; unittest failures: " + ", ".join(
                f"{test}: {pattern!r}" for test, pattern in self.python_failures)
        if self.golden_fault:
            text += ("; failing golden vectors: exactly those whose result changes when "
                     f"the exact model {self.golden_fault}")
        return text


# A note the bench emits only when a geometry is short of the product while
# every single dimension is complete - the case the marginals could not see.
COMBINATIONS_NOTE = "shortfall is in the combinations"
# A note the bench emits per required value that a short geometry never shows.
ABSENT_SIGNEDNESS = r"signedness -?\d+ absent"
ABSENT_ROUNDING = r"rounding mode -?\d+ absent"
ABSENT_OVERFLOW = r"overflow mode -?\d+ absent"


def source_path_re(rel: str) -> str:
    """ROOT/rel as a simulator prints it: absolute, with either separator. The
    runners hand GHDL absolute paths, so a diagnostic attributed to this file
    names it in full, and a file elsewhere that ends the same way does not
    match."""
    parts = (ROOT.as_posix().rstrip("/") + "/" + rel).split("/")
    return r"[\\/]".join(re.escape(part) for part in parts)


def declaration_line(rel: str, text: str) -> int:
    """The line of rel holding text, which must occur on exactly one line."""
    lines = (ROOT / rel).read_text(encoding="utf-8").splitlines()
    hits = [number for number, line in enumerate(lines, 1) if text in line]
    if len(hits) != 1:
        raise SystemExit(f"expected exactly one line of {rel} to contain {text!r}, "
                         f"found {len(hits)}; a judge anchored on it has to be updated")
    return hits[0]


def golden_vector(op: str, spec: dict) -> tuple[int, str]:
    """The id and note of the one golden vector with this operation and, among
    its spec, these fields. A judge names a vector by what it computes, so that
    regenerating the file cannot leave it pinned to an id that has moved."""
    if not _GOLDEN:
        _GOLDEN.extend(json.loads((ROOT / JS_VECTORS).read_text(encoding="utf-8"))["vectors"])
    hits = [v for v in _GOLDEN if v["op"] == op and spec.items() <= v["spec"].items()]
    if len(hits) != 1:
        raise SystemExit(f"expected exactly one {op} vector of {JS_VECTORS} with {spec}, "
                         f"found {len(hits)}; a judge anchored on it has to be updated")
    return hits[0]["id"], hits[0]["note"]


_GOLDEN: list[dict] = []


def vector_fails(op: str, spec: dict, message: str) -> str:
    """The line on which the golden replay reports that vector, with this
    mismatch, as a pattern anchored on its id."""
    number, note = golden_vector(op, spec)
    return rf"^\s*#{number} \({op}, {re.escape(note)}\): {message}"


# ---------------------------------------------------------------------------
# Which golden vectors a fault of the JavaScript port reaches. Each fault is
# applied to the exact Python model, in memory, and the vectors whose result it
# changes are those the replay must report. The committed vector file is not
# consulted: a vector that fails because its expectation was altered is not one
# the fault reaches.
# ---------------------------------------------------------------------------

def _fault_ties_up(model) -> list:
    """M14 in the model: a nearest-even tie goes up, and so does a tie between
    two doubles in to_float(), which the port rounds by the same rule, on the
    magnitude."""
    exact_round = model._round
    exact_to_float = model.FiValue.to_float

    def round_(num, den, method):
        if method == "nearest_even" and 2 * (num % den) == den:
            return num // den + 1
        return exact_round(num, den, method)

    def to_float(value):
        near = exact_to_float(value)
        exact = abs(Fraction(value.raw_signed, 1 << value.fmt.binpnt))
        above = math.nextafter(abs(near), math.inf)
        tie = exact > abs(near) and exact - Fraction(abs(near)) == Fraction(above) - exact
        return math.copysign(above, value.raw_signed) if tie else near

    return [mock.patch.object(model, "_round", round_),
            mock.patch.object(model.FiValue, "to_float", to_float)]


def _fault_narrowing_through_float64(model) -> list:
    """B1 in the model: a quantize that drops fractional bits rounds the raw
    value times 2**delta as a double."""
    exact_quantize = model.FiValue.quantize

    def quantize(value, fmt, *, rounding="trunc_bits", overflow="wrap"):
        delta = fmt.binpnt - value.fmt.binpnt
        if delta >= 0:
            return exact_quantize(value, fmt, rounding=rounding, overflow=overflow)
        scaled = Fraction(float(value.raw_signed) * 2.0 ** delta)
        integers = model.FiFormat(fmt.width, 0, fmt.signed)
        stored = model.fi(scaled, integers, rounding=rounding, overflow=overflow)
        return model.FiValue(stored.raw_signed, fmt)

    return [mock.patch.object(model.FiValue, "quantize", quantize)]


def _fault_decimals_through_float64(model) -> list:
    """B2 in the model: a decimal string is the double nearest to it, and one
    beyond the largest double is an infinity, which has no value."""
    return [mock.patch.object(model, "_decimal_fraction", lambda literal: Fraction(float(literal)))]


# Six faults of the based literals, each as the text it replaces in the model's
# _binary_integer, or for the last one _hex_integer. The model's own mutation makes
# that edit in the file, and the judge of the port's makes it in memory, so both
# count, pad and skip the same characters.
EXCESS_DIGITS_TAKEN = ("    if len(fraction) > places:\n", "    if False:\n")
FRACTION_NOT_PADDED = ("    digits = whole + fraction.ljust(places, \"0\")\n",
                       "    digits = whole + fraction\n")
NO_DIGITS_PADDED = ("    if not whole + fraction:\n",
                    "    if not whole + fraction.ljust(places, \"0\"):\n")
BINARY_HEAD_IGNORED = ("    if head not in (\"\", \"0\"):\n", "    if False:\n")
BINARY_REST_SKIPPED = ("    whole, point, fraction = digits.partition(\".\")\n",
                       "    digits = re.sub(r\"0b|[ \\t+-]\", \"\", digits)\n"
                       "    whole, point, fraction = digits.partition(\".\")\n")
HEX_REST_SKIPPED = ("    digits = literal[2:]\n",
                    "    digits = re.sub(r\"0x|[ \\t+-]\", \"\", literal[2:])\n")


def _edited(function: str, old: str, new: str):
    """The fault that makes this edit to a function of the model, in memory."""
    def fault(model) -> list:
        source = inspect.getsource(getattr(model, function))
        if source.count(old) != 1:
            raise SystemExit(f"expected exactly one {old!r} in the model's {function}; "
                             "the fault has to be updated")
        edited: dict = {}
        exec("from __future__ import annotations\n" + source.replace(old, new), vars(model), edited)
        return [mock.patch.object(model, function, edited[function])]
    return fault


GOLDEN_FAULTS = {
    "rounds every nearest-even tie up": _fault_ties_up,
    "narrows through float64": _fault_narrowing_through_float64,
    "reads a decimal string as a double": _fault_decimals_through_float64,
    "takes excess fractional digits in a binary literal": _edited("_binary_integer", *EXCESS_DIGITS_TAKEN),
    "does not pad a short binary fraction": _edited("_binary_integer", *FRACTION_NOT_PADDED),
    "pads a binary literal that has no digit": _edited("_binary_integer", *NO_DIGITS_PADDED),
    "ignores what stands before a binary prefix": _edited("_binary_integer", *BINARY_HEAD_IGNORED),
    "skips more than underscores after a binary prefix": _edited("_binary_integer", *BINARY_REST_SKIPPED),
    "skips more than underscores after a hexadecimal prefix": _edited("_hex_integer", *HEX_REST_SKIPPED),
}


@functools.cache
def vectors_reached_by(fault: str) -> frozenset[int]:
    """The ids of the golden vectors whose result the fault changes."""
    import gen_js_golden_vectors as generator
    import lm_math_fi_model as model

    def outcome(entry):
        try:
            return generator.expect_of(generator.run_op(entry))
        except (ValueError, OverflowError) as exc:
            return {"error": {"category": generator._error_category(exc),
                              "py_type": type(exc).__name__}}

    entries = generator.build_vectors().entries
    with ExitStack() as applied:
        for patch in GOLDEN_FAULTS[fault](model):
            applied.enter_context(patch)
        reached = frozenset(entry["id"] for entry in entries if outcome(entry) != entry["expect"])
    if not reached:
        raise SystemExit(f"no golden vector changes when the exact model {fault}; "
                         "the vectors or the fault have to be updated")
    return reached


def golden_failure_reasons(out: str, fault: str | None) -> list[str]:
    """Why the vectors the golden replay reports are not exactly those the fault
    reaches; empty when they are, or when the judge names no fault."""
    if fault is None:
        return []
    reported = [int(n) for n in re.findall(r"^\s*#(\d+) \(\w+, ", out, re.MULTILINE)]
    totals = [int(n) for n in re.findall(r"^\s*(\d+)/\d+ vectors mismatched:$", out, re.MULTILINE)]
    if totals != [len(reported)] or len(set(reported)) != len(reported):
        return [f"the golden replay lists {len(reported)} failing vectors, "
                f"where its totals say {totals}"]
    expected = vectors_reached_by(fault)
    reasons = []
    for ids, what in ((expected - set(reported), "the fault reaches but the replay does not report"),
                      (set(reported) - expected, "the replay reports but the fault does not reach")):
        if ids:
            shown = ", ".join(f"#{n}" for n in sorted(ids)[:5]) + (", ..." if len(ids) > 5 else "")
            reasons.append(f"{len(ids)} golden vector{'' if len(ids) == 1 else 's'} {what}: {shown}")
    return reasons


def _raw(value: int, width: int, binpnt: int, signed: bool) -> dict:
    return {"ctor": "raw", "value": str(value), "fmt": [width, binpnt, signed]}


# The replay test and the toFloat() test as TAP reports their failures, and any
# test of the file but the ones named.
JS_REPLAY = "golden vectors reproduce the exact Python model bit-for-bit"
JS_TO_FLOAT = "toFloat is the double nearest to the value"
JS_SIGNED = "a format's signed is a Boolean"
JS_SUBTRACT = "mult_add's subtract is a Boolean"
JS_BASED_PREFIX = "a based literal starts with its prefix"
JS_BASED_DIGITS = "a based literal holds only digits of its base after its prefix"


def js_failures_other_than(*tests: str) -> str:
    return r"^not ok \d+ - (?!(?:" + "|".join(re.escape(test) for test in tests) + r")$)"


# The vectors the three mutations of the JavaScript port are judged by. M14: the
# tie 0.25 -> 0.0 | 0.5, which nearest-even gives to the even 0. B1: the two
# Q1.31 pairs whose float64 product is one LSB high. B2: the three decimal
# strings whose nearest double rounds to another value. I2: "0b1.01" at binary
# point 1, and "0b1.10", whose extra digit is a zero. I12: 1.5 at binary point 12
# and "0b1." at 3. I14: "0b." in both signednesses. I16: a space among the digits
# after the point, a sign right after the prefix and a second prefix. I18: the
# same for a hexadecimal prefix, with the space right after it. I20: a digit, a
# sign and a point before the prefix.
M14_TIE = vector_fails(
    "quantize", {"source": _raw(1, 6, 2, True), "fmt": [6, 1, True], "rounding": "nearest_even"},
    r"bits 000001 != 000000;")
B1_TRUNC_PAIR, B1_ROUND_PAIR = (
    vector_fails("mul", {"left": _raw(left, 32, 31, True), "right": _raw(right, 32, 31, True),
                         "fmt": [32, 31, True], "rounding": rounding},
                 rf"bits [01]{{32}} != [01]{{32}}; raw_signed {wrong} != {exact};")
    for left, right, rounding, wrong, exact in (
        (1501030296, 226166666, "trunc", 158084099, 158084098),
        (1073754169, 2122434021, "round", 1061229212, 1061229211)))
B2_TENTH, B2_ABOVE_HALF, B2_BELOW_ONE = (
    vector_fails("fi", {"value": {"t": "str", "v": text}, "fmt": fmt, "rounding": rounding},
                 rf"bits [01]+ != [01]+; raw_signed {wrong} != {exact};")
    for text, fmt, rounding, wrong, exact in (
        ("0.1", [64, 60, True], "round", 115292150460684704, 115292150460684698),
        ("0.50000000000000001", [8, 0, True], "round", 0, 1),
        ("0.99999999999999999", [8, 0, False], "floor", 1, 0)))
I2_EXCESS_ONE, I2_EXCESS_ZERO = (
    vector_fails("fi", {"value": {"t": "str", "v": text}, "fmt": [8, 1, False]},
                 r"expected to throw \(parse_error\) but returned a value$")
    for text in ("0b1.01", "0b1.10"))
I12_ONE_AND_A_HALF, I12_POINT_AT_THE_END = (
    vector_fails("fi", {"value": {"t": "str", "v": text}, "fmt": fmt},
                 rf"bits [01]+ != [01]+; raw_signed {wrong} != {exact};")
    for text, fmt, wrong, exact in (("0b1.1", [16, 12, False], 3, 6144), ("0b1.", [8, 3, False], 1, 8)))
I14_SIGNED, I14_UNSIGNED = (
    vector_fails("fi", {"value": {"t": "str", "v": "0b."}, "fmt": [8, 2, signed]},
                 r"expected to throw \(parse_error\) but returned a value$")
    for signed in (True, False))
I16_SPACE, I16_SIGN, I16_PREFIX, I18_SPACE, I18_SIGN, I18_PREFIX = (
    vector_fails("fi", {"value": {"t": "str", "v": text}, "fmt": fmt},
                 r"expected to throw \(parse_error\) but returned a value$")
    for text, fmt in (("0b1.0 1", [8, 3, False]), ("b-1", [8, 3, False]), ("0b0b1", [8, 1, False]),
                      ("0x f", [8, 1, False]), ("0x-f", [8, 1, False]), ("0x0x1", [8, 1, False])))
I20_DIGIT, I20_SIGN, I20_POINT = (
    vector_fails("fi", {"value": {"t": "str", "v": text}, "fmt": [8, 2, False]},
                 r"expected to throw \(parse_error\) but returned a value$")
    for text in ("1b01", "-b01", ".b01"))


# The declaration M4 turns into an out-of-range constant, as GHDL attributes it.
# GHDL 5 rejects it while elaborating ("<file>:<line>:<col>:error: value out of
# range"); GHDL 6 elaborates and then fails as the design starts ("...:error:
# bound check failure at <file>:<line>"). Either names this file and this line.
M4_SITE = (source_path_re("src/lm_math_fi_mult_add.vhd") + ":"
           + str(declaration_line("src/lm_math_fi_mult_add.vhd",
                                  "constant C_MULT_INT_W   : integer")))


def _edit(rel: str, old: str, new: str, *, count: int = 1) -> None:
    if rel not in TOUCHED:
        raise SystemExit(f"mutation edits {rel}, which is not in TOUCHED; add it there "
                         "so that the snapshot covers it and puts it back")
    path = ROOT / rel
    text = path.read_text(encoding="utf-8")
    found = text.count(old)
    if found != count:
        raise SystemExit(
            f"mutation cannot be applied: expected {count} occurrence(s) of\n"
            f"  {old[:100]!r}\nin {rel}, found {found}. The file has moved on; "
            "update the mutation."
        )
    path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")


# ---------------------------------------------------------------------------
# Mutations run through the whole gate
# ---------------------------------------------------------------------------

def m1_wrong_expected_text() -> None:
    _edit(RUNNER,
          '"lm_math_fi_mult_add: generic g_add_sub = 2 is not a supported value"',
          '"lm_math_fi_mult_add: generic g_add_sub = 2 is perfectly acceptable"')


def m2_illegal_default() -> None:
    _edit(TB_FORMAT,
          "    g_overflow       : natural  := C_LM_WRAP;",
          "    g_overflow       : natural  := 0;")


def m3_widened_entity_generic() -> None:
    _edit(SRC_DELAY,
          "    g_data_w : positive := 1",
          "    g_data_w : natural  := 1")


def m4_mult_add_constants() -> None:
    _edit(SRC_MULT_ADD,
          "  constant C_MULT_INT_W   : integer := C_MULT_WIDTH - C_MULT_BINPNT;",
          "  constant C_MULT_INT_W   : natural := C_MULT_WIDTH - C_MULT_BINPNT;")
    _edit(SRC_MULT_ADD,
          "  constant C_ADDEND_INT_W : integer := g_din_c_w - g_din_c_binpnt;",
          "  constant C_ADDEND_INT_W : natural := g_din_c_w - g_din_c_binpnt;")


def m5_unrelated_failure_named_after_the_generic() -> None:
    """Widen the testbench boundary so the override is accepted there, decouple
    it from the module so elaboration succeeds, and fail at 1 ns for a reason
    that has nothing to do with the generic. Targets the phase check."""
    _edit(TB_DELAY, "    g_data_w : positive := 4", "    g_data_w : natural  := 4")
    _edit(TB_DELAY,
          "generic map(g_delay => g_delay, g_data_w => g_data_w)",
          "generic map(g_delay => g_delay, g_data_w => 4)")
    _edit(TB_DELAY,
          "  signal s_din  : std_logic_vector(g_data_w - 1 downto 0) := (others => '0');\n"
          "  signal s_dout : std_logic_vector(g_data_w - 1 downto 0);",
          "  signal s_din  : std_logic_vector(3 downto 0) := (others => '0');\n"
          "  signal s_dout : std_logic_vector(3 downto 0);")
    _edit(TB_DELAY, "  proc_guard : process",
          "  proc_watchdog : process\n"
          "  begin\n"
          "    if g_data_w = 0 then\n"
          "      wait for 1 ns;\n"
          '      assert false report "an unrelated failure" severity failure;\n'
          "    end if;\n"
          "    wait;\n"
          "  end process proc_watchdog;\n\n"
          "  proc_guard : process")


def m6_hand_edited_expectation() -> None:
    path = ROOT / VECTORS
    lines = path.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        if line and not line.startswith("#"):
            fields = line.split()
            fields[-1] = str(int(fields[-1]) ^ 1)
            lines[index] = " ".join(fields)
            break
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def m7_assertion_moves_into_the_package() -> None:
    """Neuter lm_math_fi_add_sub's own g_round_mode assertion so the one inside
    lm_math_fi_pkg.f_lm_quantize, which the entity calls, fires instead.

    The run still fails at time zero, still on an out-of-domain g_round_mode.
    Only source-location attribution can see that the entity under test stopped
    validating and the package picked up the slack. The assertion is left in
    place with its message intact, so it is still locatable - the case fails
    because the failure came from somewhere else, not because the target
    vanished.
    """
    _edit(SRC_ADD_SUB,
          "  assert f_lm_valid_round_mode(g_round_mode)\n"
          "    report \"lm_math_fi_add_sub: generic g_round_mode = \"",
          "  assert true  -- mutation: this entity no longer validates\n"
          "    report \"lm_math_fi_add_sub: generic g_round_mode = \"")


def m8_corrupt_one_reference() -> None:
    """Corrupt saturation in reference B only. Both references must compute the
    whole path, so this has to surface as a disagreement rather than as two
    pipelines quietly sharing a broken helper."""
    _edit(GEN,
          "        if ovf == SATURATE:\n"
          "            if value < low:\n"
          "                return low\n"
          "            if value > high:\n"
          "                return high\n"
          "            return value",
          "        if ovf == SATURATE:\n"
          "            if value < low:\n"
          "                return low\n"
          "            if value > high:\n"
          "                return high - 1\n"
          "            return value")


def m9_duplicate_diagnostic_earlier_in_the_file() -> None:
    """Review round 3: give an EARLIER assertion the diagnostic of a later one,
    leaving the later one in place.

    Attribution used to key each generic to the first assertion in the file that
    named it, so the earlier copy won and the case was satisfied by a diagnostic
    from a line that is not the assertion it targets. It passed, reporting the
    wrong origin - and went on passing once the real assertion was neutered,
    which is what made it a blocker rather than a cosmetic complaint.

    Two assertions keyed on one generic is now an ambiguity the gate refuses to
    resolve, because it cannot tell which of them a diagnostic came from.
    """
    _edit(SRC_MULT,
          "  assert f_lm_valid_representation(g_din_a_type)",
          "  assert f_lm_valid_representation(g_din_b_type)\n"
          "    report \"lm_math_fi_mult: generic g_din_b_type = \"\n"
          "         & integer'image(g_din_b_type)\n"
          "         & \" is not a valid representation\"\n"
          "    severity failure;\n"
          "\n"
          "  assert f_lm_valid_representation(g_din_a_type)")


def m10_remove_a_subtype_case() -> None:
    """Review round 4: delete the negative case for a pinned declaration.

    The gate used to report a count of interface declarations verified while
    exercising fewer of them, because nothing tied the two lists together.
    Pinning proves what an entity SAYS; only a negative case proves the tool
    enforces it. Removing a case must now fail the gate rather than quietly
    shrink what it covers."""
    _edit(RUNNER,
          '    subtype_case("tb_neg_format", "g_pipe_stages", "-1",\n'
          '                 "a negative pipeline depth is not a configuration"),\n',
          "")


def m11_reduced_generator_regenerated() -> None:
    """Review round 5: reduce the generator so that C_LM_WRAP is emitted only
    for even input values, then REGENERATE both committed files from it.

    Every input value is still enumerated, every rounding and overflow mode
    still appears in every geometry, every family is covered, the manifest is
    exactly consistent with the rows, and --check passes because the file was
    produced by the generator as it now stands. The old marginal requirements
    - every value present, every mode present - were all satisfied by this.
    Only the product is short: odd values never meet WRAP. The bench must
    notice that per geometry, as a row count below the product of the domains,
    and nothing earlier in the gate may fail."""
    _edit(GEN,
          "                        for ovf in ALL_OVFS:\n"
          "                            expected = int(\n",
          "                        for ovf in ALL_OVFS:\n"
          "                            if ovf == WRAP and value % 2 == 1:\n"
          "                                continue\n"
          "                            expected = int(\n")
    gen = subprocess.run([sys.executable, str(GENERATOR)], cwd=ROOT,
                         capture_output=True, text=True)
    if gen.returncode != 0:
        raise RuntimeError("the reduced generator failed to regenerate:\n"
                           + (gen.stdout or "") + (gen.stderr or ""))


# ---------------------------------------------------------------------------
# One mutation per gate other than the generic-domain gate. Each breaks the
# code that gate exists to protect, not the gate's own expectations: these
# prove that the harness reaches the gate and attributes its failure to the
# right check.
# ---------------------------------------------------------------------------

def m12_delay_line_ignores_clock_enable() -> None:
    """The multi-stage delay line shifts on every clock edge whatever ce_i says.

    Nothing in the generic-domain gate checks a delay line's values with ce_i
    low, so only the directed testbench under sim/tb can see this. The one-stage
    branch is left alone, so the first check to fail is the multi-stage one."""
    _edit(SRC_DELAY,
          "        if ce_i = '1' then\n"
          "          s_delay_line(0) <= din_i;",
          "        if true then  -- mutation: clock enable ignored\n"
          "          s_delay_line(0) <= din_i;")


def m13_model_trunc_zero_floors() -> None:
    """The Python model maps trunc_zero to floor instead of toward zero, so a
    negative value with dropped bits rounds down instead of up."""
    _edit(MODEL,
          '    "trunc_zero": "trunc",',
          '    "trunc_zero": "floor",')


def a1_narrowing_through_float64() -> None:
    """The model narrows a value through float64 again, as 0.1.0 did: the raw
    value times 2**delta as a double, then rounded."""
    _edit(MODEL,
          "            candidate = _round(self.raw_signed, 1 << -delta, method)\n",
          "            candidate = _round(*Fraction(float(self.raw_signed) * 2.0 ** delta)"
          ".as_integer_ratio(),\n"
          "                               method)\n")


def a2_crosscheck_domain_widened() -> None:
    """The fxpmath cross-check's sampling domain admits formats one bit wider,
    54 bits, which takes in the pinned 54/4 disagreement."""
    _edit(MODEL_CROSSCHECK,
          "SAMPLING_DOMAIN_WIDTH = 53\n",
          "SAMPLING_DOMAIN_WIDTH = 54\n")


def a3_saturate_upper_bound_off_by_one() -> None:
    """The model saturates one below the format's largest value."""
    _edit(MODEL,
          "        return min(max(candidate, _low(fmt)), _high(fmt))\n",
          "        return min(max(candidate, _low(fmt)), _high(fmt) - 1)\n")


def m14_js_round_even_ties_up() -> None:
    """The JavaScript port resolves every nearest-even tie upwards, so a tie
    whose lower neighbour is even comes out one LSB high."""
    _edit(JS_PORT,
          "      return floor % 2n === 0n ? floor : floor + 1n;",
          "      return floor + 1n;  // mutation: ties always round up")


def b1_js_narrowing_through_float64() -> None:
    """The JavaScript port narrows a value through float64 again, as 0.1.0 did:
    the raw value times 2**delta as a double, then rounded."""
    _edit(JS_PORT,
          "        : _roundDiv(this._raw, 1n << BigInt(-delta), method);\n"
          "    return",
          "        : _roundRatio(_numberRatio(Number(this._raw) * 2 ** delta), method);\n"
          "    return")
    _edit(JS_PORT,
          "function _checkFmt(width, binpnt) {\n",
          "function _roundRatio({ num, den }, method) {\n"
          "  return _roundDiv(num, den, method);\n"
          "}\n\n"
          "function _checkFmt(width, binpnt) {\n")


def b2_js_decimals_through_number() -> None:
    """The JavaScript port reads a decimal string as the double nearest to it
    again, as 0.1.0 did, once its grammar is checked."""
    _edit(JS_PORT,
          "  const [, sign, whole = \"\"",
          "  return _numberRatio(Number(literal.replace(/_/g, \"\")));\n"
          "  const [, sign, whole = \"\"")


# ---------------------------------------------------------------------------
# Input validation. Each mutation removes one check, and nothing else, from the
# model, the JavaScript port or the package.
# ---------------------------------------------------------------------------

def i1_model_takes_excess_digits() -> None:
    """The model reads a binary literal with more digits after its point than
    the format has, as if the point were not there."""
    _edit(MODEL, *EXCESS_DIGITS_TAKEN)


def i2_js_takes_excess_digits() -> None:
    """The JavaScript port does the same."""
    _edit(JS_PORT,
          "  if (fraction.length > places) {\n",
          "  if (false) {\n")


def i3_model_format_takes_booleans() -> None:
    """The model takes a boolean width or binary point for 0 or 1."""
    _edit(MODEL,
          "    if _is_boolean(value):\n"
          "        raise TypeError(f\"{name} must be an integer, not a boolean\")\n",
          "")


def i4_model_format_takes_fractions() -> None:
    """The model keeps a width or a binary point as it is given."""
    _edit(MODEL,
          "        return index(value)\n"
          "    except TypeError as exc:\n",
          "        return value\n"
          "    except TypeError as exc:\n")


def i5_model_signed_is_truthy() -> None:
    """The model takes any object as a format's signed."""
    _edit(MODEL, "        _require_bool(\"signed\", self.signed)\n", "")


def i6_model_subtract_is_truthy() -> None:
    """The model takes any object as mult_add's subtract."""
    _edit(MODEL, "    _require_bool(\"subtract\", subtract)\n", "")


def i7_js_signed_is_truthy() -> None:
    """The JavaScript port converts a format's signed to a Boolean, as 0.1.0
    did."""
    _edit(JS_PORT, "    _requireBoolean(\"signed\", signed);\n", "")
    _edit(JS_PORT, "    this.signed = signed;\n", "    this.signed = Boolean(signed);\n")


def i8_js_subtract_is_truthy() -> None:
    """The JavaScript port takes any value as mult_add's subtract, as 0.1.0
    did."""
    _edit(JS_PORT, "  _requireBoolean(\"subtract\", subtract);\n", "")


def i19_model_ignores_before_binary_prefix() -> None:
    """The model reads a binary literal from its 'b' on, whatever character
    stands before it."""
    _edit(MODEL, *BINARY_HEAD_IGNORED)


def i20_js_ignores_before_binary_prefix() -> None:
    """The JavaScript port does the same."""
    _edit(JS_PORT,
          "  if (prefix !== 0 && text.slice(0, prefix) !== \"0\") throw",
          "  if (false) throw")


def _signed_helper_unchecked(name: str) -> None:
    # The message stays, so the assertion can still be located: the cases fail
    # because nothing fired, not because the assertion is gone.
    _edit(SRC_PKG,
          "    assert res_w >= l_vec'length and res_w >= r_vec'length\n"
          f"      report \"lm_math_fi_pkg.{name}: ",
          "    assert true  -- mutation: the widths are no longer checked\n"
          f"      report \"lm_math_fi_pkg.{name}: ")


def i9_add_sig_unchecked() -> None:
    """f_lm_add_sig accepts a result narrower than its operands."""
    _signed_helper_unchecked("f_lm_add_sig")


def i10_sub_sig_unchecked() -> None:
    """f_lm_sub_sig accepts a result narrower than its operands."""
    _signed_helper_unchecked("f_lm_sub_sig")


def i11_model_does_not_pad() -> None:
    """The model reads a short binary fraction without padding it, as if its
    last digit were the last of the format."""
    _edit(MODEL, *FRACTION_NOT_PADDED)


def i12_js_does_not_pad() -> None:
    """The JavaScript port does the same."""
    _edit(JS_PORT,
          "  digits = whole + fraction.padEnd(places, \"0\");\n",
          "  digits = whole + fraction;\n")


def i13_model_pads_no_digits() -> None:
    """The model pads a binary literal that has a point and no digit, so that it
    reads as 0."""
    _edit(MODEL, *NO_DIGITS_PADDED)


def i14_js_pads_no_digits() -> None:
    """The JavaScript port does the same."""
    _edit(JS_PORT,
          "  if (whole + fraction === \"\") throw",
          "  if (whole + fraction.padEnd(places, \"0\") === \"\") throw")


def i15_model_skips_after_binary_prefix() -> None:
    """The model skips whitespace, signs and a second prefix after the prefix of
    a binary literal, as if they were not there."""
    _edit(MODEL, *BINARY_REST_SKIPPED)


def i16_js_skips_after_binary_prefix() -> None:
    """The JavaScript port does the same."""
    _edit(JS_PORT,
          "  let digits = text.slice(prefix + 1);\n",
          "  let digits = text.slice(prefix + 1).replace(/0b|[ \\t+-]/g, \"\");\n")


def i17_model_skips_after_hex_prefix() -> None:
    """The model does so after the prefix of a hexadecimal literal."""
    _edit(MODEL, *HEX_REST_SKIPPED)


def i18_js_skips_after_hex_prefix() -> None:
    """The JavaScript port does so too."""
    _edit(JS_PORT,
          "  const digits = literal.slice(2);\n",
          "  const digits = literal.slice(2).replace(/0x|[ \\t+-]/g, \"\");\n")


# ---------------------------------------------------------------------------
# The deprecation of C_LM_ROUND_NEAREST and C_LM_ROUND_INF. Two promises are
# checked: every document that names them says they are deprecated, and the
# deprecation changes no value.
# ---------------------------------------------------------------------------

# The start of a tb_latency disagreement, as GHDL prints it.
LATENCY_WARNING = r"tb_latency\.vhd:\d+:\d+:@[^:]+:\(report warning\): tb_latency: "
# A failure of any check in the generic-domain gate other than tb_latency, as
# the runner lists it at the end. E1 and E3 target tb_latency alone.
OTHER_THAN_TB_LATENCY = r"^\s*- (?!tb_latency: )"

# The README row that pairs the calculator option round_inf with C_LM_ROUND_INF.
README_ROUND_INF_ROW = "| `round_inf` | `C_LM_ROUND_INF` | deprecated alias of `C_LM_ROUND_AWAY` |"
README_ROUND_INF_LINE = declaration_line(README, README_ROUND_INF_ROW)


def h1_readme_row_drops_deprecated() -> None:
    """The README row for C_LM_ROUND_INF stops saying it is deprecated, so it
    presents a deprecated constant as current."""
    _edit(README, README_ROUND_INF_ROW,
          "| `round_inf` | `C_LM_ROUND_INF` | alias of `C_LM_ROUND_AWAY` |")


def h2_deprecated_constant_changes_value() -> None:
    """C_LM_ROUND_INF takes the value of C_LM_ROUND_POS_INF, a different mode,
    which is the value change the deprecation promises not to make."""
    _edit(SRC_PKG,
          "  constant C_LM_ROUND_INF     : integer := C_LM_ROUND_AWAY;",
          "  constant C_LM_ROUND_INF     : integer := C_LM_ROUND_POS_INF;")


# ---------------------------------------------------------------------------
# The latency functions. The generic-domain gate holds each architecture to
# its function twice: tb_latency measures the latency and compares it with the
# function and with a documented table, and the runner checks in source that
# the architecture takes its depth from the function.
# ---------------------------------------------------------------------------

def e1_mult_gains_a_register() -> None:
    """mult's product register feeds one extra register before its pipeline, so
    the entity is one cycle slower than f_lm_fi_mult_latency says."""
    _edit(SRC_MULT,
          "  s_pipe_reg(0) <= s_dout_reg;",
          "  s_pipe_reg(0) <= s_dout_reg when rising_edge(clk_i) and ce_i = '1';"
          "  -- mutation: one extra register")


def e2_mult_bypasses_its_function() -> None:
    """mult computes its latency from g_pipe_stages directly. The value is the
    same, so nothing measurable changes; only the source check can notice."""
    _edit(SRC_MULT,
          "  constant C_LATENCY     : natural := f_lm_fi_mult_latency(g_pipe_stages);",
          "  constant C_LATENCY     : natural := g_pipe_stages + 1;")


def e3_mult_function_off_by_one() -> None:
    """f_lm_fi_mult_latency counts one register too many, and the architecture,
    sized from it, follows. Measurement and function agree; only the
    documented table disagrees."""
    _edit(SRC_PKG,
          "  function f_lm_fi_mult_latency(g_pipe_stages : natural) return natural is\n"
          "  begin\n"
          "    return g_pipe_stages + 1;",
          "  function f_lm_fi_mult_latency(g_pipe_stages : natural) return natural is\n"
          "  begin\n"
          "    return g_pipe_stages + 2;")


# ---------------------------------------------------------------------------
# The wide vectors. tb_quantize_wide_vectors computes its edges and
# regenerates its seeded samples itself, so the generator can be reduced and
# the files regenerated - the provenance step then passes - and the bench is
# what must notice. D1 breaks the package where only wide formats reach it.
# ---------------------------------------------------------------------------

OTHER_THAN_WIDE_BENCH = r"^\s*- (?!tb_quantize_wide_vectors: )"
WIDE_MISMATCH = r"tb_quantize_wide_vectors: MISMATCH "
# The notes and the summary failure of each requirement the wide bench states.
# The bench stops at its first MISMATCH, before it can print the summaries of W1
# and W2, so each pattern also matches the note printed at the wrong row itself.
WIDE_EDGE_NOTE = (r"tb_quantize_wide_vectors: (W1 fails|.*(absent in \d+ of|edge rows do not carry"
                  r"| edge '[^']*': file input ))")
WIDE_SAMPLE_NOTE = r"tb_quantize_wide_vectors: (W2 fails|.*seeded sequence)"
WIDE_CLASS_NOTE = r"tb_quantize_wide_vectors: (W3 fails|no declared geometry covers)"
WIDE_ORDER_NOTE = (r"tb_quantize_wide_vectors: (W4 fails|.*does not follow its predecessor"
                   r"|.* rows, but \()")
# Every diagnostic the wide bench attributes to a line of the file: a seed the
# file states a second time or differently, or a malformed field.
WIDE_LINE_DIAGNOSTIC = r"tb_quantize_wide_vectors: line \d+: "

# The same for tb_wide_entities, which states W1 to W4 for its cases.
OTHER_THAN_ENTITY_BENCH = r"^\s*- (?!tb_wide_entities: )"
OTHER_THAN_WIDE_BENCHES = r"^\s*- (?!tb_quantize_wide_vectors: |tb_wide_entities: )"
ENTITY_MISMATCH = r"tb_wide_entities: MISMATCH "
# The bench stops at its first MISMATCH, before it can print the summaries of W1
# and W2, so each pattern also matches the note printed at the wrong row itself.
ENTITY_EDGE_NOTE = (r"tb_wide_entities: (W1 fails|.*(: edge '[^']*' absent$|edge rows do not carry"
                    r"| edge '[^']*': file operands ))")
ENTITY_SAMPLE_NOTE = r"tb_wide_entities: (W2 fails|.*seeded sequence)"
ENTITY_CASE_NOTE = r"tb_wide_entities: (W3 fails|the first case the vector file does not declare)"
ENTITY_ORDER_NOTE = (r"tb_wide_entities: (W4 fails|.*does not follow its predecessor"
                     r"|.* rows, but \d+ edges|.* rows but \d+ were present)")
# Every diagnostic tb_wide_entities attributes to a line of the file.
ENTITY_LINE_DIAGNOSTIC = r"tb_wide_entities: line \d+: "


def provenance_fails(rel: str) -> str:
    """The line the generic-domain gate lists when the provenance step finds
    rel different from what the generator produces."""
    return (rf"^\s*- {re.escape(GEN)}: error: {re.escape(rel)} does not match "
            r"the generator;")


def other_generator_errors(rel: str) -> str:
    """Any error the generator's --check reports other than rel not matching.
    The gate lists the first on its "- scripts/gen_format_vectors.py:" line
    and any further ones on lines of their own, so both forms are matched."""
    return (rf"(?:^\s*|- {re.escape(GEN)}: |FAIL )error: "
            rf"(?!{re.escape(rel)} does not match the generator;)")


def _regenerate(what: str) -> None:
    gen = subprocess.run([sys.executable, "-B", str(GENERATOR)], cwd=ROOT,
                         capture_output=True, text=True)
    if gen.returncode != 0:
        raise RuntimeError(f"the {what} generator failed to regenerate:\n"
                           + (gen.stdout or "") + (gen.stderr or ""))


def d1_any_one_stops_at_bit_31() -> None:
    """f_any_one, which every rounding mode uses to ask whether any dropped bit
    is set, scans no higher than bit 31. Every narrow format the other benches
    use stays below that; only a geometry that drops more than 32 fraction
    bits reaches it."""
    _edit(SRC_PKG,
          "    for bit_index in low_bit to high_bit loop",
          "    for bit_index in low_bit to minimum(high_bit, 31) loop")


def d2_one_edge_dropped_for_one_rounding_mode() -> None:
    """The generator stops emitting the edge tie_keep_even_pos when rounding to
    nearest even, then regenerates every file, so the manifest is consistent
    and the provenance step passes."""
    _edit(GEN,
          "                        inputs = [(0, edge_id, value) for edge_id, value in edges]\n",
          "                        inputs = [(0, edge_id, value) for edge_id, value in edges\n"
          "                                  if not (rnd == ROUND_EVEN and edge_id == 6)]\n")
    _regenerate("reduced")


def d3_samples_from_another_seed() -> None:
    """The generator draws its sample stream from a seed other than the bench's,
    while the file header still states the bench's seed, then regenerates.
    Every count is unchanged and every expected value is right for the input
    it is paired with; only the inputs are not the bench's stream."""
    _edit(GEN,
          "    stream = wide_stream(WIDE_SEED)\n",
          "    stream = wide_stream(WIDE_SEED ^ 1)\n")
    _regenerate("reseeded")


def d4_hand_edited_wide_expectation() -> None:
    """One expected value in the wide file is edited by hand."""
    path = ROOT / WIDE_VECTORS
    lines = path.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        if line and not line.startswith("#"):
            fields = line.split()
            fields[-1] = f"{int(fields[-1], 16) ^ 1:016X}"
            lines[index] = " ".join(fields)
            break
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def d5_one_q131_pair_dropped_for_one_case() -> None:
    """The generator stops emitting the edge q131_round_pair for the Q1.31 mult
    case that rounds and wraps, then regenerates every file, so the manifest
    is consistent and the provenance step passes. Edge 37 of an add_sub case
    is a tie, and those cases wrap too, so the entity is part of the
    condition."""
    _edit(GEN,
          "        inputs = [(0, edge_id, a, b, c) for edge_id, a, b, c in wide_entity_edges(case)]\n",
          "        inputs = [(0, edge_id, a, b, c) for edge_id, a, b, c in wide_entity_edges(case)\n"
          "                  if not (case.entity == E_MULT and edge_id == 37\n"
          "                          and case.rnd == ROUND_EVEN and case.ovf == WRAP)]\n")
    _regenerate("reduced")


def d6_entity_samples_from_another_seed() -> None:
    """The generator draws the entity sample stream from a seed other than the
    bench's, while the file header still states the bench's seed, then
    regenerates. Every count is unchanged and every expected value is right
    for the operands it is paired with; only the operands are not the bench's
    stream."""
    _edit(GEN,
          "    stream = wide_stream(ENTITY_SEED, ENTITY_WARMUP)\n",
          "    stream = wide_stream(ENTITY_SEED ^ 1, ENTITY_WARMUP)\n")
    _regenerate("reseeded")


def d7_hand_edited_entity_expectation() -> None:
    """One expected value in the wide entity file is edited by hand."""
    path = ROOT / WIDE_ENTITY_VECTORS
    lines = path.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        if line and not line.startswith("#"):
            fields = line.split()
            fields[-1] = f"{int(fields[-1], 16) ^ 1:016X}"
            lines[index] = " ".join(fields)
            break
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


# ---------------------------------------------------------------------------
# Unsigned subtraction. The narrow checks in tb_degenerate_formats name what
# they subtract, so each judge can require its own check to be the one that
# failed.
# ---------------------------------------------------------------------------

# A check of p_check_slv in the shared test package, as GHDL prints its failure.
CHECK_FAILURE = r"tb_lm_math_fi_test_pkg\.vhd:\d+:\d+:@[^:]+:\(assertion failure\): "
# A failure of any check in the generic-domain gate other than the two benches
# that check the entities' values, as the runner lists it at the end.
OTHER_THAN_ENTITY_VALUES = r"^\s*- (?!tb_degenerate_formats: |tb_wide_entities: )"
# What the judges of those two benches forbid: any other failure, and a wide
# vector file whose operands are not the ones the wide bench computes.
ENTITY_VALUES_FORBID = (OTHER_THAN_ENTITY_VALUES, ENTITY_EDGE_NOTE, ENTITY_SAMPLE_NOTE)


def g1_add_sub_always_wraps() -> None:
    """lm_math_fi_add_sub ignores g_overflow and wraps, on every output branch,
    as it did before it had the generic. The generic and its assertion stay."""
    _edit(SRC_ADD_SUB,
          "        g_overflow       => g_overflow,\n",
          "        g_overflow       => C_LM_WRAP,\n")
    _edit(SRC_ADD_SUB, "g_round_mode, g_overflow);", "g_round_mode, C_LM_WRAP);", count=2)


def g2_unsigned_sub_is_unsigned_again() -> None:
    """lm_math_fi_mult_add holds an unsigned difference in the unsigned format,
    without the extra bit, so a negative one wraps before it is quantized."""
    _edit(SRC_MULT_ADD,
          "  constant C_SUM_REPRESENTATION : natural := f_sum_representation;\n",
          "  constant C_SUM_REPRESENTATION : natural := g_representation;\n")


def g3_add_sub_overflow_unchecked() -> None:
    """Neuter lm_math_fi_add_sub's own g_overflow assertion, as M7 does for
    g_round_mode. The run still fails at time zero on the same value, from the
    check inside f_lm_quantize."""
    _edit(SRC_ADD_SUB,
          "  assert f_lm_valid_overflow(g_overflow)\n"
          "    report \"lm_math_fi_add_sub: generic g_overflow = \"",
          "  assert true  -- mutation: this entity no longer validates\n"
          "    report \"lm_math_fi_add_sub: generic g_overflow = \"")


def g4_unsigned_sub_adds() -> None:
    """lm_math_fi_mult_add adds the addend in its unsigned subtract branch."""
    _edit(SRC_MULT_ADD,
          "        - signed(f_lm_quantize(s_din3,\n"
          "                               C_SUM_W, C_SUM_BINPNT, C_SUM_REPRESENTATION,",
          "        + signed(f_lm_quantize(s_din3,\n"
          "                               C_SUM_W, C_SUM_BINPNT, C_SUM_REPRESENTATION,")


def g5_wrap_zero_extends() -> None:
    """lm_math_fi_mult_add reads its signed internal result as unsigned when it
    wraps, so a negative one is extended with zeros into an output wider than
    the internal result. Saturation still sees the sign."""
    _edit(SRC_MULT_ADD,
          "                           C_SUM_W, C_SUM_BINPNT, C_SUM_REPRESENTATION,\n"
          "                           g_round_mode, g_overflow);",
          "                           C_SUM_W, C_SUM_BINPNT,\n"
          "                           f_lm_max(g_representation,\n"
          "                                    C_SUM_REPRESENTATION * boolean'pos(g_overflow /= C_LM_WRAP)),\n"
          "                           g_round_mode, g_overflow);")


def m15_source_loses_copyright_header() -> None:
    """A source file loses its copyright line."""
    _edit(SRC_FORMAT,
          "-- Copyright 2026 LogiMentor\n",
          "")


def s1_synth_passes_without_figures() -> None:
    """A build whose tool returned 0 passes, whatever it left behind."""
    _edit(SYNTH, '        result.status = "metrics_missing"\n', '        result.status = "pass"\n')


def s2_synth_forgives_a_missing_tool() -> None:
    """A tool named in --tools that is not found does not fail the run."""
    _edit(SYNTH, '({"missing"} if args.tools == "auto" else set())', '{"missing"}')


def s3_synth_ignores_the_run_id() -> None:
    """The metrics of another run are read as this build's."""
    _edit(SYNTH, '"run_id": work_dir.name, ', '')


def s4_synth_reads_a_truncated_file() -> None:
    """A metrics file cut short is read as far as it goes."""
    _edit(SYNTH, '    if not text.endswith("\\nend=complete\\n"):\n',
          '    text = text.partition("\\nend=")[0] + "\\nend=complete\\n"\n    if False:\n')


def s5_synth_passes_an_unvalidated_tool() -> None:
    """A tool whose collection was never checked against a real run passes."""
    _edit(SYNTH, "    elif tool not in VALIDATED_TOOLS:\n", "    elif False:\n")


def s6_synth_ignores_a_negative_slack() -> None:
    """A negative setup slack is not a violation."""
    _edit(SYNTH, "    return slack_ns.is_signed()\n", "    return False\n")


def s7_synth_ignores_the_exit_code() -> None:
    """A tool that fails after writing good metrics is judged on the metrics."""
    _edit(SYNTH, "    if returncode != 0:\n", "    if returncode is None:\n")


def s8_synth_ignores_the_clock_period() -> None:
    """A slack counts even if the build was constrained with another clock."""
    _edit(SYNTH, '    if Decimal(values["clock_period_ns"]) != clock_period_ns:\n', "    if False:\n")


def s9_synth_takes_a_path_from_the_repository() -> None:
    """A relative tool path is taken from the repository, not from the caller."""
    _edit(SYNTH, "    return Path(os.path.abspath(path))\n", "    return Path(os.path.abspath(ROOT / path))\n")


def s10_synth_reads_part_of_a_number() -> None:
    """A figure counts if it begins with a number."""
    _edit(SYNTH, "        if not re.fullmatch(NUMBER, values[key]):\n",
          '        values[key] = (re.match(NUMBER, values[key]) or [""])[0] or values[key]\n'
          "        if not re.fullmatch(NUMBER, values[key]):\n")


def s11_synth_stops_at_an_unreadable_file() -> None:
    """A metrics file that cannot be read ends the run, without a summary."""
    _edit(SYNTH, "    except OSError as exc:\n        raise BadMetrics(", "    except InterruptedError as exc:\n        raise BadMetrics(")


def s12_synth_reads_a_report_of_another_build() -> None:
    """The Libero compile report may be of a netlist outside the build."""
    _edit(SYNTH, '    if not path_is_relative_to(Path(cell(source, "Source")).resolve(), work_dir):\n', "    if False:\n")


def synth_turned(status: str, tool: str) -> str:
    """The assertion of a synthesis-report test whose build passes where the
    given status, and a failed run, were expected."""
    return (rf"^AssertionError: Tuples differ: \(\{{'{tool}': '{status}'\}}, 1\) "
            rf"!= \(\{{'{tool}': 'pass'\}}, 0\)")


# One build that the script reads where it should find no usable metrics.
SYNTH_READ = r"^AssertionError: 'metrics_missing' != 'pass'$"


PHASES = ("analysis", "elaboration")


@dataclass(frozen=True)
class Mutation:
    """One way of breaking the repository, and how its gate must react.

    `expectations` lists the (check, reason) pairs that count as catching it.
    More than one is allowed only where the CHECK that notices legitimately
    differs between simulators; every pair names a check this gate runs and a
    reason this repository writes, never a phrase the simulator chose.

    `phase` is None for a mutation every unit of a GHDL gate must still analyse
    and elaborate under. A mutation that is meant to stop a unit at analysis or
    elaboration names that phase; a unit stopping at any other phase is then
    still an infrastructure failure."""
    tag: str
    note: str
    gate: str
    mutate: Callable[[], None]
    expectations: list[tuple[str, str]]
    judge: Judge = Judge(require=())
    phase: str | None = None

    def __post_init__(self):
        if self.gate not in GATES:
            raise SystemExit(f"{self.tag} targets unknown gate {self.gate!r}; expected "
                             "one of " + ", ".join(GATES))
        if self.phase is not None and self.phase not in PHASES:
            raise SystemExit(f"{self.tag} declares unknown phase {self.phase!r}; expected "
                             "one of " + ", ".join(PHASES))


GATE_MUTATIONS = [
    Mutation("M1", "runner expects assertion text the library never emits",
             "generic-domain", m1_wrong_expected_text,
             [("tb_neg_mult_add[g_add_sub=2]", "message no longer contains")]),
    Mutation("M2", "a negative testbench default is itself illegal",
             "generic-domain", m2_illegal_default,
             [("tb_neg_format defaults", "at least one default is illegal")]),
    Mutation("M3", "an entity generic is widened back to natural",
             "generic-domain", m3_widened_entity_generic,
             [("src/lm_math_fi_delay.vhd", "is declared 'natural', expected 'positive'")]),
    # A constant whose subtype its value violates is noticed while elaborating
    # the design that uses it, either by the elaboration step or, once the
    # design starts, by the run. Both checks are the gate's own, worded by the
    # runner; which of the two notices is the simulator's business. What is
    # pinned is the diagnostic: GHDL's report against the very declaration
    # this mutation edits. A source file that no longer analyses is not M4,
    # and is an infrastructure failure because M4 does not declare analysis.
    Mutation("M4", "the two mult_add bit-count constants go back to natural",
             "generic-domain", m4_mult_add_constants,
             [("tb_legal_sweep", "simulation failed"),
              ("tb_legal_sweep", "elaboration failed")],
             Judge(require=(rf"(?:^{M4_SITE}:\d+:error: value out of range$"
                            rf"|:error: bound check failure at {M4_SITE}$)",)),
             phase="elaboration"),
    Mutation("M5", "review round 1: boundary widened, unrelated failure at 1 ns",
             "generic-domain", m5_unrelated_failure_named_after_the_generic,
             [("tb_neg_delay[g_data_w=0]", "wrong phase")]),
    # The provenance step names the file that differs. M6 and D4 both fail it,
    # so each judge requires its own file and forbids the other's. M6's judge
    # also requires the narrow bench's MISMATCH on the edited row, and
    # forbids any other provenance error and a failure in any other unit.
    Mutation("M6", "one committed expectation is edited by hand",
             "generic-domain", m6_hand_edited_expectation,
             [(GEN, "does not match the generator")],
             Judge(require=(provenance_fails(VECTORS),
                            r"tb_quantize_vectors: MISMATCH \(6,2\)->\(4,1\) old_arith=1 "
                            r"new_arith=1 rounding=0 overflow=1 value=0 expected=0001 "
                            r"actual=0000$"),
                   forbid=(provenance_fails(WIDE_VECTORS), other_generator_errors(VECTORS),
                           r"^\s*- (?!scripts/gen_format_vectors\.py: |tb_quantize_vectors: )"))),
    Mutation("M7", "an entity stops validating and f_lm_quantize's assertion fires instead",
             "generic-domain", m7_assertion_moves_into_the_package,
             [("tb_neg_add_sub[g_round_mode=42]", "not from the assertion this case targets")]),
    Mutation("M8", "saturation corrupted in one reference only",
             "generic-domain", m8_corrupt_one_reference,
             [(GEN, "references disagree")]),
    Mutation("M9", "review round 3: an earlier assertion carries a later one's diagnostic",
             "generic-domain", m9_duplicate_diagnostic_earlier_in_the_file,
             [("tb_neg_mult[g_din_b_type=0]", "are keyed on 'g_din_b_type'")]),
    Mutation("M10", "review round 4: a pinned declaration loses its negative case",
             "generic-domain", m10_remove_a_subtype_case,
             [("interface declaration", "no subtype case on tb_neg_format exercises it")]),
    # The committed files are regenerated from the reduced generator, so the
    # provenance step passes and the bench is the only thing left to notice.
    # Every dimension is still complete, so the bench must attribute the
    # shortfall to the combinations and must not name any value as absent:
    # this is the mutation that proves the product catches what the marginals
    # could not.
    Mutation("M11", "review round 5: generator emits WRAP only for even inputs, files regenerated",
             "generic-domain", m11_reduced_generator_regenerated,
             [("tb_quantize_vectors", "do not carry every combination")],
             Judge(require=(COMBINATIONS_NOTE,),
                   forbid=(ABSENT_SIGNEDNESS, ABSENT_ROUNDING, ABSENT_OVERFLOW))),
    # The runner names the failing testbench in its summary as
    # "- <testbench>: <reason>", matched whole so that GHDL's own
    # "<testbench>...:error: simulation failed" line does not count. The judge
    # then requires the assertion failure p_check_slv (in the shared test
    # package) raises with this testbench's own label for the check that must
    # fail, so a different check failing in the same testbench is not
    # accepted. The same mutation also fails tb_lm_math_fi_format, whose output
    # pipeline is a lm_math_fi_delay; that is expected and not judged.
    Mutation("M12", "the multi-stage delay line ignores clock enable",
             "ghdl-regression", m12_delay_line_ignores_clock_enable,
             [("tb_lm_math_fi_delay: simulation failed", "- ")],
             Judge(require=(r"tb_lm_math_fi_test_pkg\.vhd:\d+:\d+:@[^:]+:\(assertion failure\): "
                            r"clock enable holds delay line expected=0x1 actual=0x2$",))),
    # unittest names the failing test on its FAIL: line. The judge requires
    # each failure to carry its trunc_zero assertion in that test's own report.
    Mutation("M13", "the Python model maps trunc_zero to floor",
             "python-model", m13_model_trunc_zero_floors,
             [("test_truncate_toward_zero", "FAIL:")],
             Judge(require=(r"^FAILED \(failures=6\)$",), forbid=(r"^ERROR: ",),
                   python_failures=(
                       ("test_truncate_toward_zero", r"^AssertionError: '11011' != '11100'$"),
                       ("test_narrow_geometries_in_full",
                        r"^AssertionError: .169 of 16704 narrow f_lm_quantize vectors disagree, "
                        r"in 24 geometries; the first is \(6,2\)->\(4,1\) S->U "
                        r"rounding=trunc_zero overflow=wrap\\n"),
                       ("test_wide_geometries",
                        r"^AssertionError: .248 of 20520 wide f_lm_quantize vectors disagree, "
                        r"in 15 geometries; the first is \(48,24\)->\(24,12\) S->U "
                        r"rounding=trunc_zero overflow=wrap\\n"),
                       ("test_wide_entity_cases",
                        r"^AssertionError: .677 of 31428 wide entity vectors disagree, "
                        r"in 20 geometries; the first is case 15 add_sub .* "
                        r"rounding=trunc_zero overflow=wrap direction=1\\n"),
                       ("test_narrow_entity_cases",
                        r"^AssertionError: .3 of 428 narrow entity vectors disagree, in 1 geometries; "
                        r"the first is a_sub_round_u add_sub\\n"),
                       ("test_seeded_sample_inside_the_sampling_domain",
                        r"^Diff is \d+ characters long\..* : 11 of 4000 operations inside the sampling domain "
                        r"disagree with fxpmath; the first: \[.add\(raw\(0, 2,0,False\), "
                        r"raw\(19277627625489, 45,45,True\) -> 12,5,True, "
                        r"\{'rounding': 'trunc_zero', 'overflow': 'saturate'\}")))),
    # TAP names the failing test on its "not ok" line, matched with the test's
    # full name. M14, B1 and B2 all fail the replay, so each judge requires the
    # replay to fail on exactly the vectors its own fault reaches, names some of
    # them with both values, and forbids a failure of any other test of the
    # file. toFloat() rounds by the same
    # nearest-even rule, so under M14 its test must fail too, on the tie
    # between zero and the smallest double.
    Mutation("M14", "the JavaScript port rounds every nearest-even tie up",
             "js-golden", m14_js_round_even_ties_up,
             [(JS_REPLAY, "not ok 2 - ")],
             Judge(require=(M14_TIE, rf"^not ok \d+ - {re.escape(JS_TO_FLOAT)}$",
                            r"^\s*5e-324 !== 0$"),
                   forbid=(js_failures_other_than(JS_REPLAY, JS_TO_FLOAT),),
                   golden_fault="rounds every nearest-even tie up")),
    Mutation("B1", "the JavaScript port narrows through float64 again",
             "js-golden", b1_js_narrowing_through_float64,
             [(JS_REPLAY, "not ok 2 - ")],
             Judge(require=(B1_TRUNC_PAIR, B1_ROUND_PAIR),
                   forbid=(js_failures_other_than(JS_REPLAY),),
                   golden_fault="narrows through float64")),
    Mutation("B2", "the JavaScript port parses decimal strings through Number()",
             "js-golden", b2_js_decimals_through_number,
             [(JS_REPLAY, "not ok 2 - ")],
             Judge(require=(B2_TENTH, B2_ABOVE_HALF, B2_BELOW_ONE),
                   forbid=(js_failures_other_than(JS_REPLAY),),
                   golden_fault="reads a decimal string as a double")),
    # Input validation: each mutation removes one check. The model's tests list
    # every value a check lets through, so a judge names them. A FiFormat test
    # covers NumPy scalars too, and must fail with I4 and I5. NumPy 1 and 2 print
    # their scalars differently, and only with NumPy 1 does I3 also let a NumPy
    # boolean through.
    Mutation("I1", "the model takes excess fractional digits in a binary literal",
             "python-model", i1_model_takes_excess_digits,
             [("test_excess_fractional_digits_are_rejected", "FAIL:")],
             Judge(require=(r"^FAILED \(failures=1\)$",), forbid=(r"^ERROR: ",),
                   python_failures=(
                       ("test_excess_fractional_digits_are_rejected",
                        r"^AssertionError: Lists differ: \[\('0b1\.01', 1, 5\), "),))),
    Mutation("I2", "the JavaScript port takes excess fractional digits in a binary literal",
             "js-golden", i2_js_takes_excess_digits,
             [(JS_REPLAY, "not ok 2 - ")],
             Judge(require=(I2_EXCESS_ONE, I2_EXCESS_ZERO),
                   forbid=(js_failures_other_than(JS_REPLAY),),
                   golden_fault="takes excess fractional digits in a binary literal")),
    Mutation("I3", "the model's FiFormat takes a boolean width or binary point",
             "python-model", i3_model_format_takes_booleans,
             [("test_format_width_and_binpnt_are_not_booleans", "FAIL:")],
             Judge(require=(r"^FAILED \(failures=1\)$",), forbid=(r"^ERROR: ",),
                   python_failures=(
                       ("test_format_width_and_binpnt_are_not_booleans",
                        r"^AssertionError: \{'width': \['bool', 'NumPy bool'\], "
                        r"'binpnt': \['bool', 'NumPy bool'\]\} != "),))),
    Mutation("I4", "the model's FiFormat takes a width or binary point that is not an integer",
             "python-model", i4_model_format_takes_fractions,
             [("test_format_width_and_binpnt_are_integers", "FAIL:")],
             Judge(require=(r"^FAILED \(failures=2\)$",), forbid=(r"^ERROR: ",),
                   python_failures=(
                       ("test_format_width_and_binpnt_are_integers",
                        r"^AssertionError: \{'width': \['8\.5', '8\.0', "),
                       ("test_format_takes_numpy_integers_and_no_other_numpy_scalar",
                        r"^AssertionError: \{'width': \['NumPy float64'\], 'binpnt': \['NumPy float64'\]\} != ")))),
    Mutation("I5", "the model's FiFormat takes any object as signed",
             "python-model", i5_model_signed_is_truthy,
             [("test_format_signed_is_a_bool", "FAIL:")],
             Judge(require=(r"^FAILED \(failures=3\)$",), forbid=(r"^ERROR: ",),
                   python_failures=(
                       ("test_a_rejected_flag_is_named_by_its_type",
                        r"^AssertionError: Lists differ: \['signed int', 'signed Posing', 'signed str'\] != \[\]$"),
                       ("test_format_signed_is_a_bool",
                        r"^AssertionError: Lists differ: \['0', '1', \"'false'\", \"''\", 'None', '1\.0', "
                        r"'\[\]'\] != \[\]$"),
                       ("test_format_takes_numpy_integers_and_no_other_numpy_scalar",
                        r"^AssertionError: 1 != 0$")))),
    Mutation("I6", "the model's mult_add takes any object as subtract",
             "python-model", i6_model_subtract_is_truthy,
             [("test_mult_add_subtract_is_a_bool", "FAIL:")],
             Judge(require=(r"^FAILED \(failures=2\)$",), forbid=(r"^ERROR: ",),
                   python_failures=(
                       ("test_a_rejected_flag_is_named_by_its_type",
                        r"^AssertionError: Lists differ: \['subtract int', 'subtract Posing', 'subtract str'\] != \[\]$"),
                       ("test_mult_add_subtract_is_a_bool",
                        r"^AssertionError: Lists differ: \['0', '1', \"'false'\", \"''\", 'None'\] != \[\]$")))),
    Mutation("I7", "the JavaScript port's FiFormat converts signed to a Boolean",
             "js-golden", i7_js_signed_is_truthy,
             [(JS_SIGNED, "not ok ")],
             Judge(require=(r"^\s*error: 'Missing expected exception\.'$",),
                   forbid=(js_failures_other_than(JS_SIGNED),))),
    Mutation("I8", "the JavaScript port's mult_add takes any value as subtract",
             "js-golden", i8_js_subtract_is_truthy,
             [(JS_SUBTRACT, "not ok ")],
             Judge(require=(r"^\s*error: 'Missing expected exception\.'$",),
                   forbid=(js_failures_other_than(JS_SUBTRACT),))),
    # One assertion checks both operands, so both cases of the helper must fail,
    # and nothing else.
    *(Mutation(tag, f"{name} accepts a result narrower than its operands",
               "generic-domain", mutate,
               [(f"tb_neg_pkg[{first}=5]", "ran to completion")],
               Judge(require=tuple(rf"^\s*- tb_neg_pkg\[{generic}=5\]: the design ran to completion "
                                   r"instead of being rejected$" for generic in (first, second)),
                     forbid=(rf"^\s*- (?!tb_neg_pkg\[(?:{first}|{second})=5\]: )",)))
      for tag, name, mutate, first, second in (
          ("I9", "f_lm_add_sig", i9_add_sig_unchecked, "g_add_l_w", "g_add_r_w"),
          ("I10", "f_lm_sub_sig", i10_sub_sig_unchecked, "g_sub_l_w", "g_sub_r_w"))),
    Mutation("I11", "the model does not pad a short binary fraction",
             "python-model", i11_model_does_not_pad,
             [("test_a_short_binary_fraction_is_padded_with_zeros", "FAIL:")],
             Judge(require=(r"^FAILED \(failures=2\)$",), forbid=(r"^ERROR: ",),
                   python_failures=(
                       ("test_a_short_binary_fraction_is_padded_with_zeros",
                        r"^First differing element 1:\n\('0b1\.1', 2, 3\)\n\('0b1\.1', 2, 6\)$"),
                       ("test_underscores_between_binary_digits_are_not_bits",
                        r"^AssertionError: 5 != 10$")))),
    Mutation("I12", "the JavaScript port does not pad a short binary fraction",
             "js-golden", i12_js_does_not_pad,
             [(JS_REPLAY, "not ok 2 - ")],
             Judge(require=(I12_ONE_AND_A_HALF, I12_POINT_AT_THE_END),
                   forbid=(js_failures_other_than(JS_REPLAY),),
                   golden_fault="does not pad a short binary fraction")),
    Mutation("I13", "the model pads a binary literal that has no digit",
             "python-model", i13_model_pads_no_digits,
             [("test_a_binary_point_needs_a_digit", "FAIL:")],
             Judge(require=(r"^FAILED \(failures=1\)$",), forbid=(r"^ERROR: ",),
                   python_failures=(
                       ("test_a_binary_point_needs_a_digit",
                        r"^AssertionError: Lists differ: \[\('0b\.', 1, 0\), \('0b\.', 2, 0\), "),))),
    Mutation("I14", "the JavaScript port pads a binary literal that has no digit",
             "js-golden", i14_js_pads_no_digits,
             [(JS_REPLAY, "not ok 2 - ")],
             Judge(require=(I14_SIGNED, I14_UNSIGNED),
                   forbid=(js_failures_other_than(JS_REPLAY),),
                   golden_fault="pads a binary literal that has no digit")),
    Mutation("I15", "the model skips whitespace, signs and a second prefix after a binary prefix",
             "python-model", i15_model_skips_after_binary_prefix,
             [("test_whitespace_and_signs_after_the_binary_prefix_are_rejected", "FAIL:")],
             Judge(require=(r"^FAILED \(failures=1\)$",), forbid=(r"^ERROR: ",),
                   python_failures=(
                       ("test_whitespace_and_signs_after_the_binary_prefix_are_rejected",
                        r"^AssertionError: Lists differ: \[\('0b1 0', 0, 2\), "),))),
    Mutation("I16", "the JavaScript port skips whitespace, signs and a second prefix after a binary prefix",
             "js-golden", i16_js_skips_after_binary_prefix,
             [(JS_REPLAY, "not ok 2 - ")],
             Judge(require=(I16_SPACE, I16_SIGN, I16_PREFIX),
                   forbid=(js_failures_other_than(JS_REPLAY, JS_BASED_DIGITS),),
                   golden_fault="skips more than underscores after a binary prefix")),
    Mutation("I17", "the model skips whitespace, signs and a second prefix after a hexadecimal prefix",
             "python-model", i17_model_skips_after_hex_prefix,
             [("test_only_digits_follow_the_hexadecimal_prefix", "FAIL:")],
             Judge(require=(r"^FAILED \(failures=1\)$",), forbid=(r"^ERROR: ",),
                   python_failures=(
                       ("test_only_digits_follow_the_hexadecimal_prefix",
                        r"^AssertionError: Lists differ: \['0x f', '0x\+f', '0x-f', '0x0x1', "),))),
    Mutation("I18", "the JavaScript port skips whitespace, signs and a second prefix after a hexadecimal prefix",
             "js-golden", i18_js_skips_after_hex_prefix,
             [(JS_REPLAY, "not ok 2 - ")],
             Judge(require=(I18_SPACE, I18_SIGN, I18_PREFIX),
                   forbid=(js_failures_other_than(JS_REPLAY, JS_BASED_DIGITS),),
                   golden_fault="skips more than underscores after a hexadecimal prefix")),
    Mutation("I19", "the model ignores what stands before a binary prefix",
             "python-model", i19_model_ignores_before_binary_prefix,
             [("test_a_based_literal_starts_with_its_prefix", "FAIL:")],
             Judge(require=(r"^FAILED \(failures=1\)$",), forbid=(r"^ERROR: ",),
                   python_failures=(
                       ("test_a_based_literal_starts_with_its_prefix",
                        r"^AssertionError: Lists differ: \['1b01', '1b1', '-b01', '\+b01', '\.b01', "),))),
    Mutation("I20", "the JavaScript port ignores what stands before a binary prefix",
             "js-golden", i20_js_ignores_before_binary_prefix,
             [(JS_REPLAY, "not ok 2 - ")],
             Judge(require=(I20_DIGIT, I20_SIGN, I20_POINT),
                   forbid=(js_failures_other_than(JS_REPLAY, JS_BASED_PREFIX),),
                   golden_fault="ignores what stands before a binary prefix")),
    # The synthesis-report tests drive the script with mock vendor tools. Each
    # judge names every test its fault must fail, with the status it produces,
    # and rejects any other failure.
    *(Mutation(tag, note, "synth-report", mutate,
               [(failures[0][0], "FAIL:")],
               Judge(require=(rf"^FAILED \(failures={len(failures)}\)$",), forbid=(r"^ERROR: ",),
                     python_failures=failures))
      for tag, note, mutate, failures in (
          ("S1", "a synthesis build passes on its exit code alone", s1_synth_passes_without_figures,
           (*((test, SYNTH_READ) for test in (
               "test_logs_and_vendor_reports_are_not_figures",
               "test_every_line_is_needed_once",
               "test_a_file_cut_short_is_not_read",
               "test_a_line_that_is_not_known_is_refused",
               "test_a_figure_that_is_not_a_complete_number_is_refused",
               "test_the_metrics_of_another_tool_top_or_device_are_not_read",
               "test_a_slack_for_another_clock_is_not_used",
               "test_a_slack_that_gives_no_frequency_is_not_used",
               "test_the_libero_report_must_be_whole_and_of_this_build")),
            *((test, synth_turned("metrics_missing", "vivado")) for test in (
                "test_exit_0_without_a_metrics_file_does_not_pass",
                "test_the_metrics_of_another_run_are_not_read",
                "test_a_tool_that_waits_for_input_ends",
                "test_every_build_has_its_own_directory")),
            ("test_a_file_that_cannot_be_read_leaves_the_other_builds",
             r"^AssertionError: Tuples differ: \(\{'vivado': 'metrics_missing', 'quartus': 'pass'\}, 1\) "
             r"!= \(\{'vivado': 'pass', 'quartus': 'pass'\}, 0\)$"))),
          ("S2", "a requested synthesis tool that is missing does not fail the run",
           s2_synth_forgives_a_missing_tool,
           (("test_a_requested_tool_that_is_missing_fails_the_run",
             r"^AssertionError: Tuples differ: \(\{'vivado': 'pass', 'quartus': 'missing'\}, 1\) "
             r"!= \(\{'vivado': 'pass', 'quartus': 'missing'\}, 0\)$"),)),
          ("S3", "the metrics of another run are read", s3_synth_ignores_the_run_id,
           (("test_the_metrics_of_another_run_are_not_read", synth_turned("metrics_missing", "vivado")),)),
          ("S4", "a metrics file cut short is read", s4_synth_reads_a_truncated_file,
           (("test_a_file_cut_short_is_not_read", SYNTH_READ),
            ("test_a_validated_tool_has_a_checked_fixture",
             r"^AssertionError: 'no end marker' not found in "))),
          ("S5", "a tool whose collection was never checked passes", s5_synth_passes_an_unvalidated_tool,
           (("test_a_tool_that_was_never_checked_does_not_pass", synth_turned("unvalidated", "vivado")),)),
          ("S6", "a negative slack passes", s6_synth_ignores_a_negative_slack,
           (("test_a_negative_slack_fails", synth_turned("timing_fail", "vivado")),)),
          ("S7", "a synthesis tool that fails is judged on its metrics", s7_synth_ignores_the_exit_code,
           (("test_a_tool_failure_is_not_hidden_by_good_metrics", synth_turned("tool_failed", "vivado")),)),
          ("S8", "a slack counts for a clock the build was not constrained with",
           s8_synth_ignores_the_clock_period,
           (("test_a_slack_for_another_clock_is_not_used", SYNTH_READ),)),
          ("S9", "a relative tool path is taken from the repository",
           s9_synth_takes_a_path_from_the_repository,
           (("test_a_relative_tool_is_the_one_the_caller_sees",
             r"^AssertionError: Tuples differ: \(\{'vivado': 'pass'\}, 0\) != \(\{'vivado': 'missing'\}, 2\)$"),)),
          ("S10", "a figure counts if it begins with a number", s10_synth_reads_part_of_a_number,
           (("test_a_figure_that_is_not_a_complete_number_is_refused", SYNTH_READ),)),
          ("S11", "a metrics file that cannot be read ends the run", s11_synth_stops_at_an_unreadable_file,
           (("test_a_file_that_cannot_be_read_leaves_the_other_builds",
             r"^AssertionError: Tuples differ: \(\{'vivado': 'metrics_missing', 'quartus': 'pass'\}, 1\) "
             r"!= \(\{\}, 1\)$"),)),
          ("S12", "the Libero compile report of another build is read",
           s12_synth_reads_a_report_of_another_build,
           (("test_the_libero_report_must_be_whole_and_of_this_build", SYNTH_READ),)))),
    # The hygiene check lists a failing file by its repository-relative path,
    # as "- <path>: <reason>". The judge matches that line whole, so a file
    # elsewhere whose path merely ends in the same name does not count.
    Mutation("M15", "a source file loses its copyright header",
             "hygiene", m15_source_loses_copyright_header,
             [(SRC_FORMAT, "missing LogiMentor copyright header")],
             Judge(require=(rf"^\s*- {re.escape(SRC_FORMAT)}: missing LogiMentor copyright header$",))),
    # The hygiene check names the file and line of a Markdown line that names
    # a deprecated constant without saying so. The judge requires that line
    # for the README row whole, and forbids any other hygiene failure.
    Mutation("H1", "the README row for C_LM_ROUND_INF stops saying it is deprecated",
             "hygiene", h1_readme_row_drops_deprecated,
             [(f"{README}:{README_ROUND_INF_LINE}", "does not say it is deprecated")],
             Judge(require=(rf"^\s*- {re.escape(README)}:{README_ROUND_INF_LINE}: names "
                            r"C_LM_ROUND_INF but does not say it is deprecated$",),
                   forbid=(rf"^\s*- (?!{re.escape(README)}:{README_ROUND_INF_LINE}: )",))),
    # The package bench pins each deprecated constant to the mode it aliases.
    # The judge requires that check's assertion for C_LM_ROUND_INF, with both
    # values, and forbids a failure in any other testbench.
    Mutation("H2", "C_LM_ROUND_INF changes value",
             "ghdl-regression", h2_deprecated_constant_changes_value,
             [("tb_lm_math_fi_pkg: simulation failed", "- ")],
             Judge(require=(r"tb_lm_math_fi_test_pkg\.vhd:\d+:\d+:@[^:]+:\(assertion failure\): "
                            r"C_LM_ROUND_INF aliases C_LM_ROUND_AWAY expected=8 actual=5$",),
                   forbid=(r"^\s*- (?!tb_lm_math_fi_pkg: )",))),
    # tb_latency reports every measurement that disagrees, with a report of
    # severity warning, then fails its summary. E1 makes mult slower than its function:
    # the judge requires the measurement against the function at depth 2, and
    # forbids a disagreement on any other entity and a failure of any other
    # check in the gate.
    Mutation("E1", "mult gains a register its latency function does not count",
             "generic-domain", e1_mult_gains_a_register,
             [("tb_latency", "simulation failed")],
             Judge(require=(LATENCY_WARNING + r"lm_math_fi_mult g_pipe_stages=2: "
                            r"measured 4, f_lm_fi_mult_latency 3$",),
                   forbid=(LATENCY_WARNING + r"lm_math_fi_(?!mult g_pipe_stages=)",
                           OTHER_THAN_TB_LATENCY))),
    # Same latency, computed without the function: only the source check fails.
    Mutation("E2", "mult computes its latency without its function",
             "generic-domain", e2_mult_bypasses_its_function,
             [("latency function",
               "does not declare C_LATENCY from f_lm_fi_mult_latency(g_pipe_stages)")],
             Judge(require=(r"^\s*- latency function: src/lm_math_fi_mult\.vhd: the architecture "
                            r"does not declare C_LATENCY from f_lm_fi_mult_latency\(g_pipe_stages\)$",),
                   forbid=(r"^\s*- (?!latency function: src/lm_math_fi_mult\.vhd: )",))),
    # The function and the architecture agree on the wrong latency. The judge
    # requires the measurement against the documented table at depth 2, and
    # forbids any disagreement with a function, which is E1's diagnostic, and a
    # failure of any other check in the gate.
    Mutation("E3", "mult's latency function is off by one and the architecture follows it",
             "generic-domain", e3_mult_function_off_by_one,
             [("tb_latency", "simulation failed")],
             Judge(require=(LATENCY_WARNING + r"lm_math_fi_mult g_pipe_stages=2: "
                            r"measured 4, documented table 3$",),
                   forbid=(LATENCY_WARNING + r".*: measured [^,]+, f_lm_fi_",
                           LATENCY_WARNING + r"lm_math_fi_(?!mult g_pipe_stages=)",
                           OTHER_THAN_TB_LATENCY))),
    # Each wide bench stops at its first MISMATCH. Only the geometry that drops
    # 40 bits has dropped bits above bit 31 - in both benches, where it is a
    # format geometry in tb_wide_entities - so the first one must be there: the
    # tie edge, whose only dropped bit set is bit 39, under ceil (rounding=2),
    # which asks f_any_one whether any dropped bit is set and so must round up.
    # The judge requires that MISMATCH from both wide benches, and forbids a
    # failure in any other unit - tb_quantize_vectors included - and a note of
    # any of either bench's W1 to W4.
    Mutation("D1", "f_any_one scans no higher than bit 31",
             "generic-domain", d1_any_one_stops_at_bit_31,
             [("tb_quantize_wide_vectors", "simulation failed")],
             Judge(require=(r"tb_quantize_wide_vectors: MISMATCH \(64,40\)->\(20,0\) "
                            r"old_arith=1 new_arith=1 rounding=2 overflow=1 "
                            r"edge 'tie_keep_even_pos' value=0x0000028000000000 "
                            r"expected=0x00003 actual=0x00002$",
                            r"tb_wide_entities: MISMATCH case 220 format \(64,40\)->\(20,0\) U "
                            r"rounding=2 overflow=1 edge 'tie_keep_even_pos' "
                            r"operands=0x0000028000000000 0x0000000000000000 0x0000000000000000 "
                            r"expected=0x00003 actual=0x00002$"),
                   forbid=(WIDE_EDGE_NOTE, WIDE_SAMPLE_NOTE, WIDE_CLASS_NOTE,
                           WIDE_ORDER_NOTE, WIDE_LINE_DIAGNOSTIC, ENTITY_EDGE_NOTE,
                           ENTITY_SAMPLE_NOTE, ENTITY_CASE_NOTE, ENTITY_ORDER_NOTE,
                           ENTITY_LINE_DIAGNOSTIC, OTHER_THAN_WIDE_BENCHES))),
    # Regenerated, so provenance passes. The judge requires W1 to name the edge
    # in the geometry that drops the most bits, absent in exactly the 8
    # combinations that round to nearest even, and the W1 summary over the five
    # geometries that drop bits; it forbids any other edge being named, a
    # sample note, a MISMATCH, and a failure in any other unit.
    Mutation("D2", "generator drops one edge for one rounding mode, files regenerated",
             "generic-domain", d2_one_edge_dropped_for_one_rounding_mode,
             [("tb_quantize_wide_vectors", "simulation failed")],
             Judge(require=(r"tb_quantize_wide_vectors: geometry \(64,40\)->\(20,0\): "
                            r"edge 'tie_keep_even_pos' absent in 8 of 72 combinations$",
                            r"tb_quantize_wide_vectors: W1 fails: 5 edge shortfalls;"),
                   forbid=(r"edge '(?!tie_keep_even_pos')[a-z_]+' absent",
                           r"edge rows do not carry", WIDE_SAMPLE_NOTE, WIDE_CLASS_NOTE,
                           WIDE_MISMATCH, WIDE_LINE_DIAGNOSTIC, OTHER_THAN_WIDE_BENCH))),
    # Regenerated, so provenance passes and every count is right, and the
    # header still states the bench's seed, so no seed diagnostic fires. The
    # judge requires W2's note for the 64-bit geometry with both values: the
    # input the reseeded generator wrote and the one the bench draws from its
    # own seed. A file of all-zero samples, or one restating the seed, says
    # something else and is rejected. It also requires W2's summary over all
    # six geometries, and forbids an edge note, a MISMATCH, a line diagnostic
    # and any other failure.
    Mutation("D3", "generator draws its samples from another seed, files regenerated",
             "generic-domain", d3_samples_from_another_seed,
             [("tb_quantize_wide_vectors", "simulation failed")],
             Judge(require=(r"tb_quantize_wide_vectors: geometry \(64,62\)->\(32,31\) "
                            r"old_arith=1 new_arith=1 rounding=0 overflow=1 sample 0: "
                            r"file input 0x5D54D8DB2B6C0D5B, seeded sequence 0xAB798BD3F71015E3$",
                            r"tb_quantize_wide_vectors: W2 fails: 6 geometries carry samples"),
                   forbid=(WIDE_EDGE_NOTE, WIDE_CLASS_NOTE, WIDE_ORDER_NOTE,
                           WIDE_MISMATCH, WIDE_LINE_DIAGNOSTIC, OTHER_THAN_WIDE_BENCH))),
    # Provenance names the wide file, and the bench, which runs anyway,
    # reports the edited row. The judge requires both, and forbids the narrow
    # file being named, any other provenance error, a line diagnostic, and a
    # failure in any unit but the wide bench.
    Mutation("D4", "one committed wide expectation is edited by hand",
             "generic-domain", d4_hand_edited_wide_expectation,
             [(GEN, "does not match the generator")],
             Judge(require=(provenance_fails(WIDE_VECTORS),
                            r"tb_quantize_wide_vectors: MISMATCH \(32,31\)->\(64,62\) "
                            r"old_arith=1 new_arith=1 rounding=0 overflow=1 edge 'zero' "
                            r"value=0x0000000000000000 expected=0x0000000000000001 "
                            r"actual=0x0000000000000000$"),
                   forbid=(provenance_fails(VECTORS), other_generator_errors(WIDE_VECTORS),
                           WIDE_LINE_DIAGNOSTIC,
                           r"^\s*- (?!scripts/gen_format_vectors\.py: |tb_quantize_wide_vectors: )"))),
    # Regenerated, so provenance passes. The judge requires W1 to name the
    # dropped pair in the one case it was dropped from, the Q1.31 case that
    # rounds (rounding=1) and wraps (overflow=2), and the W1 summary over that
    # one case; it forbids any other edge or case being named, a sample, case
    # or order note, a MISMATCH, a line diagnostic, and a failure in any other
    # unit.
    Mutation("D5", "generator drops a Q1.31 reproducer pair from one case, files regenerated",
             "generic-domain", d5_one_q131_pair_dropped_for_one_case,
             [("tb_wide_entities", "simulation failed")],
             Judge(require=(r"tb_wide_entities: case 311 mult \(32,31\)Sx\(32,31\)S->\(32,31\)S "
                            r"rounding=1 overflow=2: edge 'q131_round_pair' absent$",
                            r"tb_wide_entities: W1 fails: 1 edge shortfalls;"),
                   forbid=(r"edge '(?!q131_round_pair')[^']*' absent",
                           r"tb_wide_entities: case (?!311 )\d+ .*absent",
                           r"edge rows do not carry", ENTITY_SAMPLE_NOTE, ENTITY_CASE_NOTE,
                           ENTITY_ORDER_NOTE, ENTITY_MISMATCH, ENTITY_LINE_DIAGNOSTIC,
                           OTHER_THAN_ENTITY_BENCH))),
    # Regenerated, so provenance passes and every count is right, and the
    # header still states the bench's seed, so no seed diagnostic fires. The
    # judge requires W2's note for the first mult_add case, the one case with
    # three operands, as the reseeded generator wrote them and as the bench
    # draws them from its own seed, in the order a, b, c; and W2's summary over
    # every case. A file of all-zero samples says something else and is
    # rejected. It forbids an edge, case or order note, a MISMATCH, a line
    # diagnostic and any other failure.
    Mutation("D6", "generator draws the entity samples from another seed, files regenerated",
             "generic-domain", d6_entity_samples_from_another_seed,
             [("tb_wide_entities", "simulation failed")],
             Judge(require=(r"tb_wide_entities: case 312 mult_add \(24,12\)x\(24,12\)\+\(48,16\)"
                            r"->\(32,10\) U rounding=4 overflow=1 sample 0: file operands "
                            r"0x0000000000271029 0x0000000000107449 0x00000E0B079266E1, "
                            r"seeded sequence 0x00000000004C55BA 0x00000000005AE391 "
                            r"0x0000CE1893229216$",
                            r"tb_wide_entities: W2 fails: 368 cases carry samples"),
                   forbid=(ENTITY_EDGE_NOTE, ENTITY_CASE_NOTE, ENTITY_ORDER_NOTE,
                           ENTITY_MISMATCH, ENTITY_LINE_DIAGNOSTIC, OTHER_THAN_ENTITY_BENCH))),
    # Provenance names the wide entity file, and the bench, which runs anyway,
    # reports the edited row. The judge requires both, and forbids any other
    # file being named, any other provenance error, a line diagnostic, and a
    # failure in any unit but the entity bench.
    Mutation("D7", "one committed wide entity expectation is edited by hand",
             "generic-domain", d7_hand_edited_entity_expectation,
             [(GEN, "does not match the generator")],
             Judge(require=(provenance_fails(WIDE_ENTITY_VECTORS),
                            r"tb_wide_entities: MISMATCH case 0 add_sub \(54,4\)\+\(54,4\)->\(54,2\) "
                            r"U rounding=0 overflow=1 edge '\(zero,zero\)' operands=0x0000000000000000 "
                            r"0x0000000000000000 0x0000000000000000 "
                            r"expected=0x00000000000001 actual=0x00000000000000$"),
                   forbid=(provenance_fails(VECTORS), provenance_fails(WIDE_VECTORS),
                           other_generator_errors(WIDE_ENTITY_VECTORS), ENTITY_LINE_DIAGNOSTIC,
                           r"^\s*- (?!scripts/gen_format_vectors\.py: |tb_wide_entities: )"))),
    # G1, G2, G4 and G5 all fail tb_degenerate_formats, which stops at its first
    # failing check, and tb_wide_entities, which stops at its first MISMATCH.
    # Each judge requires its own check from the one and its own case, edge and
    # operands from the other, with both values. It forbids a failure in any
    # other unit, and a note that an edge or a sample does not carry the bench's
    # operands. The four are cross-judged.
    #
    # G1's are the first of lm_math_fi_add_sub to saturate: a sum above the range,
    # and 0 - 1, unsigned.
    Mutation("G1", "add_sub ignores g_overflow and always wraps",
             "generic-domain", g1_add_sub_always_wraps,
             [("tb_degenerate_formats", "simulation failed")],
             Judge(require=(CHECK_FAILURE + r"sum above the range saturates U\(4,0\)\+\(4,0\) "
                            r"-> \(4,0\) in=15/1 expected=0xF actual=0x0$",
                            r"tb_wide_entities: MISMATCH case 1 add_sub \(54,4\)-\(54,4\)->\(54,2\) U "
                            r"rounding=0 overflow=1 edge '\(zero,one\)' operands=0x0000000000000000 "
                            r"0x0000000000000001 0x0000000000000000 "
                            r"expected=0x00000000000000 actual=0x3FFFFFFFFFFFFF$"),
                   forbid=ENTITY_VALUES_FORBID)),
    # G2's is the first negative unsigned difference in lm_math_fi_mult_add: it
    # saturates to the maximum again, where 0 is required.
    Mutation("G2", "mult_add's unsigned subtraction goes back to unsigned arithmetic",
             "generic-domain", g2_unsigned_sub_is_unsigned_again,
             [("tb_degenerate_formats", "simulation failed")],
             Judge(require=(CHECK_FAILURE + r"unsigned subtract below zero saturates to 0 "
                            r"U\(4,0\)x\(4,0\)-\(8,0\) -> \(8,0\) in=0/0/1 expected=0x00 actual=0xFF$",
                            r"tb_wide_entities: MISMATCH case 313 mult_add \(24,12\)x\(24,12\)-\(48,16\)"
                            r"->\(32,10\) U rounding=4 overflow=1 edge '\(zero,zero,one\)' "
                            r"operands=0x0000000000000000 0x0000000000000000 0x0000000000000001 "
                            r"expected=0x00000000 actual=0xFFFFFFFF$"),
                   forbid=ENTITY_VALUES_FORBID)),
    # As M7, the failure must be attributed to another assertion than the
    # entity's own: here f_lm_quantize's, which the runner names by file. The
    # bench has no lm_math_fi_format in it on purpose, because that instance's
    # assertions fire before the entity's even when the entity validates.
    Mutation("G3", "add_sub stops validating g_overflow and an inner assertion fires instead",
             "generic-domain", g3_add_sub_overflow_unchecked,
             [("tb_neg_add_sub[g_overflow=0]", "not from the assertion this case targets")],
             Judge(require=(r"^\s*- tb_neg_add_sub\[g_overflow=0\]: failed at time zero, but not from the "
                            r"assertion this case targets \(src/lm_math_fi_add_sub\.vhd:\d+, the one "
                            r"checking g_overflow\)\. The failure came from lm_math_fi_pkg\.vhd:\d+\.",
                            r"lm_math_fi_pkg\.f_lm_quantize: overflow mode 0 is not a supported value"),
                   forbid=(r"^\s*- (?!tb_neg_add_sub\[g_overflow=0\]: )",))),
    # The first unsigned subtraction the gate checks in lm_math_fi_mult_add has a
    # positive result, 15 * 15 - 1, so an adder in its place is one check away
    # from every rule about negative results. In the wide bench 0 * 0 - 1 LSB is
    # 0 either way, saturated, so the first case to differ is the next edge.
    Mutation("G4", "mult_add adds where it should subtract, unsigned",
             "generic-domain", g4_unsigned_sub_adds,
             [("tb_degenerate_formats", "simulation failed")],
             Judge(require=(CHECK_FAILURE + r"unsigned subtract above zero U\(4,0\)x\(4,0\)-\(8,0\) "
                            r"-> \(8,0\) in=15/15/1 expected=0xE0 actual=0xE2$",
                            r"tb_wide_entities: MISMATCH case 313 mult_add \(24,12\)x\(24,12\)-\(48,16\)"
                            r"->\(32,10\) U rounding=4 overflow=1 edge '\(zero,zero,all_ones\)' "
                            r"operands=0x0000000000000000 0x0000000000000000 0x0000FFFFFFFFFFFF "
                            r"expected=0x00000000 actual=0xFFFFFFFF$"),
                   forbid=ENTITY_VALUES_FORBID)),
    # The same negative difference as G2's, wrapped into 20 bits: the 10-bit
    # internal result extended with zeros instead of its sign. In the wide bench
    # it is the case whose 64-bit output is wider than the 58-bit internal result.
    Mutation("G5", "mult_add's wrap zero-extends into a wider output",
             "generic-domain", g5_wrap_zero_extends,
             [("tb_degenerate_formats", "simulation failed")],
             Judge(require=(CHECK_FAILURE + r"unsigned subtract below zero wraps modulo a wider output's "
                            r"width U\(4,0\)x\(4,0\)-\(8,0\) -> \(20,0\) in=0/0/1 "
                            r"expected=0xFFFFF actual=0x003FF$",
                            r"tb_wide_entities: MISMATCH case 323 mult_add \(24,12\)x\(24,12\)-\(56,30\)"
                            r"->\(64,28\) U rounding=4 overflow=2 edge '\(zero,zero,one\)' "
                            r"operands=0x0000000000000000 0x0000000000000000 0x0000000000000001 "
                            r"expected=0xFFFFFFFFFFFFFFFF actual=0x00FFFFFFFFFFFFFF$"),
                   forbid=ENTITY_VALUES_FORBID)),
    # Narrowing through float64 is exact up to 2**53, so the narrow agreement
    # tests pass and the wide ones fail. The judge requires the two Q1.31 unit
    # tests to fail with the float64 result, one LSB high, and both wide
    # agreement tests to name their first geometry, the 54-bit one. The 54-bit
    # unit test and the three pinned cross-check cases must also report their
    # own assertions for that fault.
    Mutation("A1", "the model narrows through float64 again",
             "python-model", a1_narrowing_through_float64,
             [("test_q1_31_product_truncated_exactly", "FAIL:")],
             Judge(require=(r"^FAILED \(failures=8\)$",), forbid=(r"^ERROR: ",),
                   python_failures=(
                       ("test_q1_31_product_truncated_exactly", r"^AssertionError: 158084099 != 158084098$"),
                       ("test_q1_31_product_rounded_exactly", r"^AssertionError: 1061229212 != 1061229211$"),
                       ("test_54_bit_value_kept_and_narrowed_exactly",
                        r"^AssertionError: 4503599627370496 != 4503599627370495$"),
                       ("test_wide_geometries",
                        r"^AssertionError: .169 of 20520 wide f_lm_quantize vectors disagree, "
                        r"in 68 geometries; the first is \(54,4\)->\(54,2\) U->U "
                        r"rounding=trunc_bits overflow=saturate\\n"),
                       ("test_wide_entity_cases",
                        r"^AssertionError: .1388 of 31428 wide entity vectors disagree, in 121 "
                        r"geometries; the first is case 0 add_sub \(54,4\)U "),
                       ("test_pinned_54_4_boundary", r"^AssertionError: 4503599627370496 != 4503599627370495$"),
                       ("test_pinned_q1_31_trunc_pair", r"^AssertionError: 158084099 != 158084098$"),
                       ("test_pinned_q1_31_round_pair", r"^AssertionError: 1061229212 != 1061229211$")))),
    # A 54-bit format is now inside the sampling domain. The 54/4 boundary case
    # is pinned as lying outside it, and must say so; nothing else may fail.
    Mutation("A2", "the fxpmath cross-check's sampling domain is widened to 54 bits",
             "python-model", a2_crosscheck_domain_widened,
             [("test_pinned_54_4_boundary", "FAIL:")],
             Judge(require=(r"^FAIL: test_pinned_54_4_boundary \(test_fxpmath_crosscheck\."
                            r"FxpmathCrossCheckTest\.test_pinned_54_4_boundary\)$",
                            r"^AssertionError: True is not false : this pinned disagreement lies "
                            r"inside the sampling domain$",
                            r"^FAILED \(failures=1\)$"),
                   forbid=(r"^ERROR: ",))),
    # Every saturating result at the top of its range comes out one low. The
    # judge requires the narrow agreement test to name the first geometry that
    # disagrees, with the input. The other agreement tests, the cross-check
    # sample and the three unit tests that saturate must report their own
    # one-low result.
    Mutation("A3", "the model's saturate upper bound is off by one",
             "python-model", a3_saturate_upper_bound_off_by_one,
             [("test_narrow_geometries_in_full", "FAIL:")],
             Judge(require=(r"^FAILED \(failures=8\)$",), forbid=(r"^ERROR: ",),
                   python_failures=(
                       ("test_narrow_geometries_in_full",
                        r"^AssertionError: .2702 of 16704 narrow f_lm_quantize vectors "
                        r"disagree, in 262 geometries; the first is \(6,2\)->\(4,1\) U->S "
                        r"rounding=ceil overflow=saturate\\ngeometry \(6,2\)->\(4,1\) U->S "
                        r"rounding=ceil overflow=saturate input 001101: model 0110, RefA 0111, "
                        r"RefB 0111\\n"),
                       ("test_narrow_entity_cases",
                        r"^AssertionError: .71 of 428 narrow entity vectors disagree, in 22 geometries; "
                        r"the first is f_ordinary_u format \(6,2\)->\(4,1\) U->U "
                        r"rounding=round_even overflow=saturate\\n"),
                       ("test_wide_geometries",
                        r"^AssertionError: .3935 of 20520 wide f_lm_quantize vectors disagree, "
                        r"in 144 geometries; the first is \(48,24\)->\(24,12\) U->U "
                        r"rounding=trunc_bits overflow=saturate\\n"),
                       ("test_wide_entity_cases",
                        r"^AssertionError: .3791 of 31428 wide entity vectors disagree, "
                        r"in 94 geometries; the first is case 108 format .* "
                        r"rounding=trunc_bits overflow=saturate direction=0\\n"),
                       ("test_seeded_sample_inside_the_sampling_domain",
                        r"^Diff is \d+ characters long\..* : 373 of 4000 operations inside the sampling domain "
                        r"disagree with fxpmath; the first: \[.fi\(710829, 19,1,False, "
                        r"\{'rounding': 'floor', 'overflow': 'saturate'\}\): exact 1111111111111111110, "
                        r"fxpmath 1111111111111111111"),
                       ("test_values_beyond_64_bits_are_values", r"^AssertionError: 2147483646 != 2147483647$"),
                       ("test_decimal_exponent_bound_is_one_million", r"^AssertionError: 126 != 127$"),
                       ("test_unsigned_to_signed_saturation", r"^AssertionError: '0110' != '0111'$")))),
]


def gates_in_use() -> list[str]:
    """The gates at least one mutation targets, vector mutations included, in
    GATES order."""
    used = {mutation.gate for mutation in GATE_MUTATIONS}
    used |= {mutation.gate for mutation in VECTOR_MUTATIONS}
    return [gate for gate in GATES if gate in used]


# ---------------------------------------------------------------------------
# Vector-file mutations, handed straight to the bench
# ---------------------------------------------------------------------------
# These belong to the generic-domain gate: tb_quantize_vectors is one of its
# units. Run through the whole gate they would be caught by the provenance step
# before the bench ever saw them, so they go straight to the bench - which is
# the thing whose coverage protection they test - in the build the gate's
# baseline left behind. That baseline must pass first, and so must the bench on
# the committed vector file, before any of them runs.

# The gate whose vector bench the vector mutations run.
VECTOR_BENCH_GATE = "generic-domain"


@dataclass(frozen=True)
class VectorMutation:
    """A vector file the bench must reject, and how it must say so."""
    tag: str
    note: str
    gate: str
    transform: Callable[[str], str]
    judge: Judge

    def __post_init__(self):
        if self.gate != VECTOR_BENCH_GATE:
            raise SystemExit(f"{self.tag} names gate {self.gate!r}, but the vector bench "
                             f"belongs to {VECTOR_BENCH_GATE!r}")


def _split(text):
    head = [l for l in text.splitlines() if l.startswith("#")]
    rows = [l for l in text.splitlines() if l and not l.startswith("#")]
    return head, rows


def _remanifest(rows):
    """Rebuild a manifest that is exactly consistent with the rows given, the way
    a regenerated reduction would be."""
    per = {}
    order = []
    for row in rows:
        f = row.split()
        key = (f[0], f[1], f[3], f[4])
        if key not in per:
            per[key] = 0
            order.append(key)
        per[key] += 1
    head = [f"#! 0 {len(rows)}"]
    for key in order:
        head.append(f"#! 1 {key[0]} {key[1]} {key[2]} {key[3]} {per[key]}")
    return head


def v_truncate(text: str) -> str:
    head, rows = _split(text)
    return "\n".join(head + rows[:1]) + "\n"


def v_drop_degenerate(text: str) -> str:
    _head, rows = _split(text)
    base = [r for r in rows if tuple(r.split()[i] for i in (0, 1, 3, 4)) == ("6", "2", "4", "1")]
    dropped = len(rows) - len(base)
    padded = base + [base[0]] * dropped
    prose = [l for l in text.splitlines() if l.startswith("#") and not l.startswith("#!")]
    manifest = [l for l in text.splitlines() if l.startswith("#!")]
    return "\n".join(prose + manifest + padded) + "\n"


def v_strip_manifest(text: str) -> str:
    return "\n".join(l for l in text.splitlines() if not l.startswith("#!")) + "\n"


def v_zero_input_only(text: str) -> str:
    """Review round 2: regenerate enumerating only the zero input. Every geometry
    is still declared and every per-geometry count still matches its rows."""
    prose = [l for l in text.splitlines() if l.startswith("#") and not l.startswith("#!")]
    _head, rows = _split(text)
    kept = [r for r in rows if r.split()[8] == "0"]
    return "\n".join(prose + _remanifest(kept) + kept) + "\n"


def v_zero_input_padded(text: str) -> str:
    """Review round 2: the same reduction, padded back to the original row count
    per geometry, so the totals and per-geometry counts are untouched."""
    prose = [l for l in text.splitlines() if l.startswith("#") and not l.startswith("#!")]
    _head, rows = _split(text)
    by_geom = {}
    order = []
    for row in rows:
        f = row.split()
        key = (f[0], f[1], f[3], f[4])
        if key not in by_geom:
            by_geom[key] = {"all": [], "zero": []}
            order.append(key)
        by_geom[key]["all"].append(row)
        if f[8] == "0":
            by_geom[key]["zero"].append(row)
    out = []
    for key in order:
        zero = by_geom[key]["zero"]
        want = len(by_geom[key]["all"])
        padded = (zero * ((want // len(zero)) + 1))[:want]
        out += padded
    return "\n".join(prose + _remanifest(out) + out) + "\n"


def _keep_where(text: str, field: int, value: str) -> str:
    """Keep only the rows whose field matches, and rebuild a manifest that is
    exactly consistent with what is left - a regenerated reduction, not a
    damaged file. Every input value survives, so requirement 1 still passes."""
    prose = [l for l in text.splitlines() if l.startswith("#") and not l.startswith("#!")]
    _head, rows = _split(text)
    kept = [r for r in rows if r.split()[field] == value]
    return "\n".join(prose + _remanifest(kept) + kept) + "\n"


def v_one_rounding_mode(text: str) -> str:
    """Review round 3: the generator emits only C_LM_TRUNC_BITS. Every geometry
    is declared, every count matches, every input value is enumerated and all
    eight families are present - only eight of the nine rounding modes the
    package defines have gone. The rows that remain are still in canonical
    order, so this surfaces as a geometry short of the product."""
    return _keep_where(text, 6, "0")


def v_one_overflow_mode(text: str) -> str:
    """The same reduction over overflow: only C_LM_SATURATE survives."""
    return _keep_where(text, 7, "1")


def _first_geometry_rows(text: str):
    """The prose, the manifest and the data rows, with the index range of the
    first geometry's rows in the data list."""
    prose = [l for l in text.splitlines() if l.startswith("#") and not l.startswith("#!")]
    manifest = [l for l in text.splitlines() if l.startswith("#!")]
    _head, rows = _split(text)
    key = tuple(rows[0].split()[i] for i in (0, 1, 3, 4))
    end = 0
    while end < len(rows) and tuple(rows[end].split()[i] for i in (0, 1, 3, 4)) == key:
        end += 1
    return prose, manifest, rows, end


def v_swap_two_rows(text: str) -> str:
    """Review round 5: two adjacent rows of one geometry exchanged. Every
    combination is still present exactly once, every count matches, every value
    is enumerated. The bench requires the canonical order, so the second of the
    two is reported as not following its predecessor."""
    prose, manifest, rows, _end = _first_geometry_rows(text)
    rows[0], rows[1] = rows[1], rows[0]
    return "\n".join(prose + manifest + rows) + "\n"


def v_repeat_a_row(text: str) -> str:
    """Review round 5: the last row of the first geometry is replaced by a copy
    of the row before it. The row count, the manifest, every input value, every
    mode and every family are untouched; one combination now appears twice and
    one not at all. A count alone cannot see this; the strict order can."""
    prose, manifest, rows, end = _first_geometry_rows(text)
    rows[end - 1] = rows[end - 2]
    return "\n".join(prose + manifest + rows) + "\n"


def v_out_of_domain_values(text: str) -> str:
    """Review round 4: satisfy the distinct-value count with values that are not
    inputs to the source format.

    Keep only each geometry's zero-input rows and replicate that block
    2**old_width times, relabelling the value 0, 2**ow, 2*2**ow, ... Every one
    of those truncates back to 0, so the expectation already on the row is still
    the right answer and nothing mismatches - but the bench used to index its
    distinct-value tracking with the raw value, so it counted 2**ow distinct
    inputs while exercising exactly one. Row counts, the manifest, the families
    and every mode are untouched."""
    prose = [l for l in text.splitlines() if l.startswith("#") and not l.startswith("#!")]
    manifest = [l for l in text.splitlines() if l.startswith("#!")]
    _head, rows = _split(text)
    by_geom, order = {}, []
    for row in rows:
        f = row.split()
        key = (f[0], f[1], f[3], f[4])
        if key not in by_geom:
            by_geom[key] = []
            order.append(key)
        by_geom[key].append(f)
    out = []
    for key in order:
        span = 1 << int(key[0])
        zero = [f for f in by_geom[key] if f[8] == "0"]
        for k in range(span):
            for f in zero:
                g = list(f)
                g[8] = str(k * span)
                out.append(" ".join(g))
    return "\n".join(prose + manifest + out) + "\n"


VECTOR_MUTATIONS = [
    VectorMutation("V1", "vector file truncated to a single data row",
                   "generic-domain", v_truncate,
                   Judge(require=("the vector file has been truncated or padded",))),
    VectorMutation("V2", "every degenerate-format vector dropped, total padded back",
                   "generic-domain", v_drop_degenerate,
                   Judge(require=("do not carry the number of rows the manifest declares",))),
    VectorMutation("V3", "the manifest directives are removed",
                   "generic-domain", v_strip_manifest,
                   Judge(require=("missing its manifest",))),
    VectorMutation("V4", "review round 2: regenerated enumerating only the zero input",
                   "generic-domain", v_zero_input_only,
                   Judge(require=("do not enumerate their whole input space",))),
    VectorMutation("V5", "review round 2: zero input padded back to the original row counts",
                   "generic-domain", v_zero_input_padded,
                   Judge(require=("do not enumerate their whole input space",))),
    # V6 and V7 fail the same product check as M11. What tells them apart is
    # the attribution: each must name the dimension it emptied, and nothing
    # else - not the other dimension, and not the combinations note.
    VectorMutation("V6", "review round 3: regenerated with only one rounding mode",
                   "generic-domain", v_one_rounding_mode,
                   Judge(require=("do not carry every combination", ABSENT_ROUNDING),
                         forbid=(ABSENT_SIGNEDNESS, ABSENT_OVERFLOW, COMBINATIONS_NOTE))),
    VectorMutation("V7", "review round 3: regenerated with only one overflow mode",
                   "generic-domain", v_one_overflow_mode,
                   Judge(require=("do not carry every combination", ABSENT_OVERFLOW),
                         forbid=(ABSENT_SIGNEDNESS, ABSENT_ROUNDING, COMBINATIONS_NOTE))),
    VectorMutation("V8", "review round 4: distinct-value count met with out-of-domain values",
                   "generic-domain", v_out_of_domain_values,
                   Judge(require=("is outside the domain of a",))),
    VectorMutation("V9", "review round 5: two adjacent rows of one geometry exchanged",
                   "generic-domain", v_swap_two_rows,
                   Judge(require=("does not follow its predecessor",))),
    VectorMutation("V10", "review round 5: a row repeated in place of its successor, counts intact",
                   "generic-domain", v_repeat_a_row,
                   Judge(require=("does not follow its predecessor",))),
]

# The mutations that fail the same check and are told apart only by what the
# check says about them. Each one's judge is fed every one of these outputs.
CROSS_JUDGED = ["V6", "V7", "M11", "E1", "E3", "M6", "D1", "D2", "D3", "D4",
                "D5", "D6", "D7", "A1", "A2", "A3", "M14", "B1", "B2",
                "G1", "G2", "G4", "G5",
                "I1", "I2", "I3", "I4", "I5", "I6", "I7", "I8", "I9", "I10",
                "I11", "I12", "I13", "I14", "I15", "I16", "I17", "I18", "I19", "I20",
                "S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9", "S10",
                "S11", "S12"]


# ---------------------------------------------------------------------------
# Putting the tree back
# ---------------------------------------------------------------------------

def tree_is_clean() -> bool:
    out = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT,
                         capture_output=True, text=True).stdout.strip()
    return out == ""


class RestoreError(RuntimeError):
    """A file could not be put back exactly as it was before the mutation."""


def _shown(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


class Snapshot:
    """The bytes of every file a mutation may touch, taken before the first one.

    restored() writes them back after its block, however the block ends,
    removes the files the block said it would create, and compares every
    file's SHA-256 with the snapshot. Nothing goes through git, so neither an
    index lock nor a line-ending conversion setting can change what is put
    back. Any difference raises RestoreError, which stops the harness."""

    def __init__(self, rels: list[str]):
        self.data = {rel: (ROOT / rel).read_bytes() for rel in rels}
        self.digests = {rel: hashlib.sha256(data).hexdigest()
                        for rel, data in self.data.items()}

    @contextmanager
    def restored(self, created: tuple[Path, ...] = ()):
        try:
            yield
        finally:
            self.restore(created)

    def restore(self, created: tuple[Path, ...] = ()) -> None:
        problems = []
        for path in created:
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                problems.append(f"{_shown(path)}: could not be removed ({exc})")
        for rel, data in self.data.items():
            path = ROOT / rel
            try:
                if path.is_file() and path.read_bytes() == data:
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            except OSError as exc:
                problems.append(f"{rel}: could not be written back ({exc})")
        problems += self.mismatches()
        problems += [f"{_shown(path)}: created by the mutation and still present"
                     for path in created if path.exists()]
        if problems:
            raise RestoreError("\n".join(problems))

    def mismatches(self) -> list[str]:
        found = []
        for rel, digest in self.digests.items():
            try:
                now = hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()
            except OSError as exc:
                found.append(f"{rel}: unreadable after restoring ({exc})")
                continue
            if now != digest:
                found.append(f"{rel}: SHA-256 {now} after restoring, {digest} in the snapshot")
        return found


# ---------------------------------------------------------------------------
# Running a gate, and what it must show to have run completely
# ---------------------------------------------------------------------------

def run_gate(gate: str, ghdl: str, node: str) -> tuple[int, str]:
    try:
        r = subprocess.run(gate_command(gate, ghdl, node), cwd=ROOT,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace")
    except FileNotFoundError as exc:
        # The gate's own executable is missing; say so in the words the
        # infrastructure check recognises rather than crash the harness.
        return 127, f"error: '{exc.filename}' was not found on PATH"
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def run_vector_bench(ghdl: str, vector_path: Path) -> tuple[int, str]:
    r = subprocess.run(
        [ghdl, "-r", "--std=08", "--work=lm_math_fi_lib", f"--workdir={WORKDIR}",
         f"-P{WORKDIR}", "tb_quantize_vectors",
         f"-gg_vector_file={vector_path.name}",
         "--assert-level=error", "--stop-time=1us"],
        cwd=WORKDIR, capture_output=True, text=True,
    )
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def runner_list(rel: str, name: str) -> list[str]:
    """The literal list a runner assigns to `name`, read from its source.

    The runner is the one place a gate's units are listed. Reading the list
    from it, rather than repeating it here, means a unit added there is
    required here too. The source is parsed, not imported, so nothing in it
    runs; and it is read from the unmodified tree, before any mutation, so a
    mutation that drops a unit from the runner cannot drop it from what is
    required."""
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"), filename=rel)
    for node in tree.body:
        if (isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == name for t in node.targets)):
            value = ast.literal_eval(node.value)
            if isinstance(value, list) and value and all(isinstance(v, str) for v in value):
                return value
    raise SystemExit(f"{rel} no longer assigns {name} a non-empty literal list of names; "
                     "update unit_reports() to read that gate's units from where they are")


def unit_reports(gate: str) -> dict[str, str]:
    """Each unit a GHDL gate runs, mapped to the pattern of the line reporting it.

    The generic-domain gate reports each positive testbench as
    "ok|FAIL <unit>: ..." and the default-legality run of each negative
    testbench as "ok|FAIL <unit> defaults: ..."; the regression reports each
    testbench as "ok|FAIL <unit>: ...". The other gates have no units."""
    def line(unit: str, suffix: str = "") -> str:
        return rf"^  (?:ok  |FAIL) {re.escape(unit)}{suffix}: "
    if gate == "generic-domain":
        units = {u: line(u) for u in runner_list(RUNNER, "POSITIVE_UNITS")}
        units.update({u: line(u, " defaults") for u in runner_list(RUNNER, "NEGATIVE_UNITS")})
        return units
    if gate == "ghdl-regression":
        return {u: line(u) for u in runner_list(REGRESSION, "TB_LIST")}
    return {}


# The lines by which a GHDL gate says that a unit stopped at analysis or
# elaboration: (phase, pattern, whether the gate stops there, so that no unit
# after it reports).
PHASE_FAILURES = {
    "generic-domain": [
        ("analysis", r"^Generic-domain gate failed: (?:source analysis failed|support "
                     r"package analysis failed|gate testbench analysis failed|missing "
                     r"gate testbench)", True),
        ("elaboration", r"^Generic-domain gate failed: elaboration failed: ", True),
    ],
    "ghdl-regression": [
        ("analysis", r"^GHDL regression failed: source analysis failed: ", True),
        ("analysis", r"^  FAIL \S+: (?:test package|testbench) analysis failed$", False),
        ("elaboration", r"^  FAIL \S+: testbench elaboration failed$", False),
    ],
}

# How the test gates say how many tests they counted, and how many of those
# did not run. Both runners count a skipped test among their tests, so a
# mutation that skipped a test would otherwise leave the count unchanged.
# Node.js also counts a todo test, whose failure does not fail the run, and a
# cancelled one.
TEST_TOTALS = {
    "python-model": r"^Ran (\d+) tests? in ",
    "synth-report": r"^Ran (\d+) tests? in ",
    "js-golden": r"^# tests (\d+)$",
}
TESTS_NOT_RUN = {
    "python-model": (r"^(?:OK|FAILED) \(.*\bskipped=(\d+)",),
    "synth-report": (r"^(?:OK|FAILED) \(.*\bskipped=(\d+)",),
    "js-golden": (r"^# skipped (\d+)$", r"^# todo (\d+)$", r"^# cancelled (\d+)$"),
}


@dataclass(frozen=True)
class Baseline:
    """What a gate did on the unmodified tree, for every mutated run of it to
    be held to: how many tests it ran, and the units that must report."""
    tests: int | None = None
    units: dict[str, str] = field(default_factory=dict)


def tests_counted(gate: str, output: str) -> list[int]:
    """The number of tests the gate ran, as a list with one entry per line on
    which it reported its total: empty if it never did, and longer than one if
    it did more than once, which leaves the number undefined."""
    pattern = TEST_TOTALS.get(gate)
    if pattern is None:
        return []
    totals = [int(n) for n in re.findall(pattern, output, re.MULTILINE)]
    if len(totals) != 1:
        return totals
    not_run = sum(int(n) for not_run_pattern in TESTS_NOT_RUN.get(gate, ())
                  for n in re.findall(not_run_pattern, output, re.MULTILINE))
    return [totals[0] - not_run]


def test_file_as_a_test(output: str) -> str | None:
    """The TAP line on which Node.js reports the test file itself as a test.

    Node.js does that only when the file failed while loading - a throw at the
    top level, before any test was registered - or registered no test at all,
    and it counts that entry as one test. A file that registers its tests never
    appears under its own name."""
    for match in re.finditer(r"^(?:not )?ok \d+ - (.+)$", output, re.MULTILINE):
        name = match.group(1).replace("\\\\", "/").replace("\\", "/")
        if name == JS_TEST or name.endswith("/" + JS_TEST):
            return match.group(0)
    return None


def ran_less_than_it_should(gate: str, output: str, baseline: Baseline | None,
                            phase: str | None = None) -> str | None:
    """Why this run of the gate is not a complete run of it, or None.

    `baseline` is None while the baseline itself is being taken; the units are
    then read from the runner, and there is no count to compare with yet."""
    if gate in TEST_TOTALS:
        counts = tests_counted(gate, output)
        if len(counts) != 1:
            return ("there is no line saying how many tests ran, so the tests never ran"
                    if not counts else
                    f"{len(counts)} lines say how many tests ran, where there must be one")
        if counts[0] == 0:
            return "it ran no tests"
        if gate == "js-golden":
            entry = test_file_as_a_test(output)
            if entry is not None:
                return ("Node.js reported the test file itself as a test, on the line "
                        f"\"{entry.strip()}\", so it threw while loading or registered "
                        "no test")
        if baseline is not None and counts[0] != baseline.tests:
            return (f"it ran {counts[0]} test{'' if counts[0] == 1 else 's'}, where it "
                    f"runs {baseline.tests} on the unmodified tree")
    stopped = False
    for stage, pattern, stops in PHASE_FAILURES.get(gate, []):
        hit = re.search(pattern + ".*$", output, re.MULTILINE)
        if hit is None:
            continue
        if stage != phase:
            return (f"{hit.group(0).strip()!r}: a unit did not get through {stage}, "
                    + ("which this mutation does not declare as its expected outcome"
                       if baseline is not None else "on the unmodified tree"))
        stopped = stopped or stops
    if not stopped:
        units = baseline.units if baseline is not None else unit_reports(gate)
        missing = [unit for unit, pattern in units.items()
                   if re.search(pattern, output, re.MULTILINE) is None]
        if missing:
            return (f"{len(missing)} of the {len(units)} units this gate runs never "
                    "reported: " + ", ".join(missing))
    return None


# How each gate starts the line that names a failing check: the GHDL runners
# and the hygiene check list failures as "- ..." or "FAIL ...", unittest writes
# "FAIL: test_name" or "ERROR: test_name", and TAP writes "not ok N - name".
FAILURE_LINE_STARTS = ("FAIL", "- ", "ERROR:", "not ok")


# Signs that are part of an ordinary failure report for one gate, and so are not
# evidence that the gate fell over: unittest prints a traceback for every
# failing assertion.
EXPECTED_IN_GATE_OUTPUT = {
    "python-model": {"Traceback (most recent call last)"},
    "synth-report": {"Traceback (most recent call last)"},
}


def infrastructure_problem(output: str, gate: str | None = None,
                           baseline: Baseline | None = None,
                           phase: str | None = None) -> str | None:
    tolerated = EXPECTED_IN_GATE_OUTPUT.get(gate, set())
    for sign in INFRASTRUCTURE_SIGNS:
        if sign in output and sign not in tolerated:
            return repr(sign)
    if gate is None:
        return None
    return ran_less_than_it_should(gate, output, baseline, phase)


def notes_problem(out: str, judge: Judge) -> str | None:
    """None when the output says everything the judge requires and nothing it
    forbids; otherwise why it does not."""
    lines = out.splitlines()
    for pattern in judge.require:
        if not any(re.search(pattern, line) for line in lines):
            return f"the output never says {pattern!r}"
    for pattern in judge.forbid:
        hit = next((line for line in lines if re.search(pattern, line)), None)
        if hit is not None:
            return (f"the output says {pattern!r}, which this mutation must not"
                    f" provoke: {hit.strip()[:160]}")
    return next(iter(python_failure_reasons(out, judge.python_failures)
                     + golden_failure_reasons(out, judge.golden_fault)), None)


def python_failure_reasons(out: str, expected: tuple[tuple[str, str], ...]) -> list[str]:
    """Check assertion text within each unittest failure's own report."""
    if not expected:
        return []
    patterns = dict(expected)
    seen = set()
    reasons = []
    for section in re.split(r"^={70}\n", out, flags=re.MULTILINE):
        header = re.match(r"FAIL: (\w+) \([^\n]+\)\n", section)
        if header is None:
            continue
        test = header[1]
        if test not in patterns:
            reasons.append(f"unexpected unittest failure: {test}")
        elif test in seen:
            reasons.append(f"duplicate unittest failure: {test}")
        elif re.search(patterns[test], section[header.end():], re.MULTILINE) is None:
            reasons.append(f"{test} never says {patterns[test]!r} in its failure report")
        seen.add(test)
    reasons.extend(f"no failure report for {test}" for test in patterns if test not in seen)
    return reasons


def judge_gate(rc: int, out: str, gate: str, expectations: list[tuple[str, str]],
               judge: Judge = Judge(require=()), baseline: Baseline | None = None,
               phase: str | None = None):
    """Caught, not caught, or the gate did not run completely."""
    problem = infrastructure_problem(out, gate, baseline, phase)
    if problem is not None:
        return "INFRA", f"the gate did not run completely: {problem}"
    if rc == 0:
        return "MISSED", "the gate passed; the mutation went undetected"
    # The failing line has to be one of the checks this mutation targets, and
    # it has to say what the mutation declares for that check.
    for expect_test, expect_reason in expectations:
        for line in out.splitlines():
            if expect_test in line and expect_reason in line:
                problem = notes_problem(out, judge)
                if problem is not None:
                    return "WRONG", (f"{expect_test} failed with {expect_reason!r},"
                                     f" but {problem}")
                return "CAUGHT", line.strip()
    for expect_test, expect_reason in expectations:
        for line in out.splitlines():
            if expect_test in line and line.strip().startswith(FAILURE_LINE_STARTS):
                return "WRONG", (f"{expect_test} failed, but not with "
                                 f"{expect_reason!r}: {line.strip()[:300]}")
    # Nothing matched. Show what the gate did say, so a mismatch is diagnosable
    # from a CI log without another round trip.
    said = [l.strip() for l in out.splitlines()
            if l.strip().startswith(FAILURE_LINE_STARTS) or "error:" in l][:6]
    wanted = " or ".join(f"{t} / {r!r}" for t, r in expectations)
    if said:
        return "WRONG", ("none of the expected checks failed: wanted " + wanted
                         + ". The gate reported: " + " | ".join(said))
    return "WRONG", ("none of the expected checks failed: wanted " + wanted
                     + ", and the gate reported nothing recognisable")


def judge_bench(rc: int, out: str, judge: Judge):
    problem = infrastructure_problem(out)
    if problem is not None:
        return "INFRA", f"the bench did not run cleanly ({problem})"
    if rc == 0:
        return "MISSED", "the bench passed; the mutation went undetected"
    problem = notes_problem(out, judge)
    if problem is not None:
        return "WRONG", f"the bench failed, but {problem}"
    first = next(line for line in out.splitlines() if re.search(judge.require[0], line))
    return "CAUGHT", first.strip()[:170]


def pattern_reasons(out: str, judge: Judge) -> list[str]:
    """Every reason the judge's patterns reject the output: each required
    pattern that no line matches, each forbidden pattern that some line does,
    and each difference from the failures it lists. Empty when it accepts."""
    lines = out.splitlines()
    reasons = [f"never says {pattern!r}" for pattern in judge.require
               if not any(re.search(pattern, line) for line in lines)]
    reasons += [f"says {pattern!r}" for pattern in judge.forbid
                if any(re.search(pattern, line) for line in lines)]
    return (reasons + python_failure_reasons(out, judge.python_failures)
            + golden_failure_reasons(out, judge.golden_fault))


def cross_judge(captured: dict[str, tuple[str, Judge]]) -> bool:
    """Apply every cross-judged judge's patterns to every cross-judged output.

    `captured` maps a tag to (output, judge). Only the judge's required and
    forbidden patterns are applied - not the gate's structure, not its
    completeness, not the check its failure is expected on - because the cells
    off the diagonal are outputs of a different gate or bench, and a judge
    must reject them for what they say, not for what they lack as a run. The
    diagonal must be accepted, and every other cell rejected on at least one
    named pattern. Prints the matrix and the reasons, and returns whether it
    is as it must be."""
    tags = [t for t in CROSS_JUDGED if t in captured]
    print("=" * 78)
    print("Cross-judge: each judge's patterns against each output")
    print("(diagonal accepted, every other cell rejected on a named pattern)")
    print("=" * 78)
    print(f"  {'output \\ judge':16s}" + "".join(f"{t:12s}" for t in tags))
    ok = True
    shown = []
    for out_tag in tags:
        out, _own = captured[out_tag]
        cells = []
        for judge_tag in tags:
            reasons = pattern_reasons(out, captured[judge_tag][1])
            accepted = not reasons
            as_it_must = accepted == (out_tag == judge_tag)
            ok = ok and as_it_must
            cell = "accepts" if accepted else "rejects"
            cells.append(f"{cell:12s}" if as_it_must else f"{cell + '!':12s}")
            if out_tag != judge_tag or not as_it_must:
                shown.append((out_tag, judge_tag, reasons))
        print(f"  {out_tag:16s}" + "".join(cells))
    for out_tag, judge_tag, reasons in shown:
        why = "; ".join(reasons) if reasons else "no pattern rejects it"
        print(f"    {out_tag} output, {judge_tag} judge: {why}")
    print("  ok: every judge rejects every other mutation's output on a named pattern"
          if ok else
          "  FAIL: a cell marked '!' is not what it must be - a judge's patterns are"
          " too loose, or a mutation is no longer told apart")
    return ok


def take_baselines(ghdl: str, node: str) -> dict[str, Baseline] | None:
    """Run every gate a mutation targets on the unmodified tree. Each must pass
    and run completely; what it ran becomes what every mutated run of it must
    run too. None if any gate falls short."""
    print("=" * 78)
    print("Baseline: every gate a mutation targets must pass before anything is broken")
    print("=" * 78)
    baselines = {}
    for gate in gates_in_use():
        gate_started = time.monotonic()
        rc, out = run_gate(gate, ghdl, node)
        problem = infrastructure_problem(out, gate)
        if rc != 0 or problem is not None:
            why = (f"it did not run completely: {problem}" if problem is not None
                   else "it fails on an unmodified tree; fix that first")
            print(f"error: {GATES[gate]} does not pass: {why}", file=sys.stderr)
            print(out[-2000:], file=sys.stderr)
            return None
        counts = tests_counted(gate, out)
        baselines[gate] = Baseline(tests=counts[0] if counts else None,
                                   units=unit_reports(gate))
        ran = (f", {counts[0]} tests" if counts else
               f", all {len(baselines[gate].units)} units reported" if baselines[gate].units
               else "")
        print(f"  ok: {GATES[gate]} passes{ran} ({time.monotonic() - gate_started:.0f}s)")
        if gate == VECTOR_BENCH_GATE and VECTOR_MUTATIONS:
            problem = vector_bench_baseline(ghdl)
            if problem is not None:
                print(f"error: the vector bench in the build of {GATES[gate]} does not "
                      f"pass on the committed vector file: {problem}", file=sys.stderr)
                return None
            print("  ok: its vector bench, tb_quantize_vectors, passes on the committed "
                  "vector file")
    return baselines


def vector_bench_baseline(ghdl: str) -> str | None:
    """Why tb_quantize_vectors, run directly as the vector mutations run it,
    does not pass on the committed vector file; None when it does. The
    generic-domain gate has just copied that file into its build."""
    committed = WORKDIR / Path(VECTORS).name
    if not committed.is_file():
        return f"{committed.name} is not in the gate's build"
    rc, out = run_vector_bench(ghdl, committed)
    problem = infrastructure_problem(out)
    if problem is not None:
        return f"it did not run cleanly ({problem})"
    if rc != 0 or "TEST PASSED" not in out:
        tail = " | ".join(l.strip() for l in out.splitlines()[-4:])
        return f"exit code {rc}, and it did not report TEST PASSED: {tail}"
    return None


def run_all(args, snapshot: Snapshot) -> int:
    started = time.monotonic()
    results = []
    captured: dict = {}

    # Computed while the model and the generator are the committed ones.
    for m in GATE_MUTATIONS:
        if m.judge.golden_fault:
            print(f"{m.tag} must fail exactly {len(vectors_reached_by(m.judge.golden_fault))} "
                  "golden vectors")

    baselines = take_baselines(args.ghdl, args.node)
    if baselines is None:
        return 1
    baseline_time = time.monotonic() - started

    # The vector mutations run first, while the bench is still the one the
    # generic-domain baseline built from the unmodified tree and checked.
    original = (ROOT / VECTORS).read_text(encoding="utf-8")
    for v in VECTOR_MUTATIONS:
        print("=" * 78)
        print(f"{v.tag}: {v.note}")
        print(f"  runs tb_quantize_vectors directly, in the build of {GATES[v.gate]}")
        print("=" * 78)
        mutated = WORKDIR / f"mutated_{v.tag}.txt"
        with snapshot.restored(created=(mutated,)):
            mutated.write_text(v.transform(original), encoding="utf-8", newline="\n")
            rc, out = run_vector_bench(args.ghdl, mutated)
        verdict, detail = judge_bench(rc, out, v.judge)
        results.append((v.tag, verdict, detail))
        captured[v.tag] = (out, v.judge)
        print(f"  {verdict:6s} {detail[:600]}")

    for m in GATE_MUTATIONS:
        print("=" * 78)
        print(f"{m.tag}: {m.note}")
        print(f"  runs {GATES[m.gate]}")
        print("=" * 78)
        with snapshot.restored():
            m.mutate()
            rc, out = run_gate(m.gate, args.ghdl, args.node)
        verdict, detail = judge_gate(rc, out, m.gate, m.expectations, m.judge,
                                     baselines[m.gate], m.phase)
        results.append((m.tag, verdict, detail))
        captured[m.tag] = (out, m.judge)
        print(f"  {verdict:6s} {detail[:600]}")

    cross_ok = cross_judge(captured)

    elapsed = time.monotonic() - started
    print("=" * 78)
    for tag, verdict, detail in results:
        print(f"  {verdict:6s} {tag}: {detail[:200]}")
    caught = [r for r in results if r[1] == "CAUGHT"]
    infra = [r for r in results if r[1] == "INFRA"]
    print()
    print(f"{len(caught)} of {len(results)} mutations caught, "
          f"{len(infra)} infrastructure failures, cross-judge "
          f"{'ok' if cross_ok else 'FAILED'}, in {elapsed:.0f}s "
          f"(baseline gate runs {baseline_time:.0f}s of that)")
    if not tree_is_clean():
        print("error: the working tree is not clean after the run; check "
              "'git status'", file=sys.stderr)
        return 1
    return 0 if len(caught) == len(results) and cross_ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--list", action="store_true", help="Name the mutations and exit.")
    parser.add_argument("--ghdl", default="ghdl", help="GHDL executable")
    parser.add_argument("--node", default="node", help="Node.js executable")
    args = parser.parse_args()

    if args.list:
        for m in GATE_MUTATIONS:
            pairs = "; or ".join(f"{t} must report {r!r}" for t, r in m.expectations)
            print(f"  {m.tag}  {m.note}\n        runs {GATES[m.gate]}\n        {pairs}")
            if m.judge.require:
                print(f"        and the output must {m.judge.describe()}")
            if m.phase is not None:
                print(f"        a unit may stop at {m.phase}, which is its expected outcome")
        for v in VECTOR_MUTATIONS:
            print(f"  {v.tag}  {v.note}\n        runs tb_quantize_vectors directly, in the "
                  f"build of {GATES[v.gate]}\n        tb_quantize_vectors must "
                  f"{v.judge.describe()}")
        print(f"  cross-judged against each other: {', '.join(CROSS_JUDGED)}")
        return 0

    if not tree_is_clean():
        print("error: the working tree has uncommitted changes. The baselines must "
              "run on the committed tree, and every file a mutation touches is put "
              "back to the bytes it had when the harness started. Commit or stash "
              "first.", file=sys.stderr)
        return 2

    snapshot = Snapshot(TOUCHED)
    try:
        return run_all(args, snapshot)
    except RestoreError as exc:
        print("error: the harness stops here, because a file could not be put back "
              "exactly as it was:\n" + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
