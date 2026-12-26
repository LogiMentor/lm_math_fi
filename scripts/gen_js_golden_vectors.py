#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 LogiMentor

"""Generate the JS golden-vector file from the exact Python model.

model/lm_math_fi_model, the exact reference model, is the source of truth for the
JavaScript port in js/. This script exercises it across the full mode/format/value
cross product, and on the values float64 arithmetic gets wrong, and emits a JSON
file that the Node test runner replays to confirm the JS port reproduces every
result bit-for-bit.

Each vector records a replayable operation plus the model's exact outputs
(bits, raw_signed, raw_unsigned, hex, float), or the category of the error the
model raises. raw_signed / raw_unsigned are emitted as decimal strings so values
wider than 53 bits survive JSON.

The output is a pure function of this generator and the model: it embeds no git
commit, timestamp, or other volatile field, so it is byte-for-byte reproducible
(and safe to sha256-pin downstream). The top-level `reference` field names the
model the vectors come from. Nothing outside the standard library is needed. The
file is written and `--check`ed as raw UTF-8 bytes with LF line endings so no
platform newline translation can occur.
"""

from __future__ import annotations

import json
import math
import pathlib
import sys

sys.dont_write_bytecode = True

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT_PATH = ROOT / "js" / "golden_vectors.json"

SCHEMA = "lm_math_fi.golden.v2"
REFERENCE = "model/lm_math_fi_model"

sys.path.insert(0, str(ROOT / "model"))

from lm_math_fi_model import (  # noqa: E402
    FiFormat,
    ROUNDING_MAP,
    bits as m_bits,
    fi as m_fi,
    quantize as m_quantize,
    raw as m_raw,
    add as m_add,
    sub as m_sub,
    mul as m_mul,
    mult_add as m_mult_add,
)

ALL_ROUNDINGS = sorted(ROUNDING_MAP)
OVERFLOWS = ["wrap", "saturate"]


# --- value-spec helpers (replayable in both Python and JS) -------------------

def vfloat(v):
    return {"t": "float", "v": v}


def vint(v):
    return {"t": "int", "v": str(int(v))}


def vstr(v):
    return {"t": "str", "v": str(v)}


def fmt_spec(width, binpnt, signed):
    return [width, binpnt, signed]


def ctor_fi(value_spec, width, binpnt, signed, rounding="trunc_bits", overflow="wrap"):
    return {
        "ctor": "fi",
        "value": value_spec,
        "fmt": fmt_spec(width, binpnt, signed),
        "rounding": rounding,
        "overflow": overflow,
    }


def ctor_bits(bitstr, width, binpnt, signed):
    return {"ctor": "bits", "value": str(bitstr), "fmt": fmt_spec(width, binpnt, signed)}


def ctor_raw(rawval, width, binpnt, signed):
    return {"ctor": "raw", "value": str(int(rawval)), "fmt": fmt_spec(width, binpnt, signed)}


# --- model execution of a ctor / operation ----------------------------------

def _fmt(spec):
    w, b, s = spec
    return FiFormat(width=w, binpnt=b, signed=bool(s))


def _value(value_spec):
    t = value_spec["t"]
    v = value_spec["v"]
    if t == "float":
        return float(v)
    if t == "int":
        return int(v)
    if t == "str":
        return str(v)
    raise ValueError(f"bad value spec {value_spec!r}")


def build_ctor(ctor):
    fmt = _fmt(ctor["fmt"])
    kind = ctor["ctor"]
    if kind == "fi":
        return m_fi(
            _value(ctor["value"]),
            fmt,
            rounding=ctor.get("rounding", "trunc_bits"),
            overflow=ctor.get("overflow", "wrap"),
        )
    if kind == "bits":
        return m_bits(ctor["value"], fmt)
    if kind == "raw":
        return m_raw(int(ctor["value"]), fmt)
    raise ValueError(f"bad ctor {kind!r}")


def hex_of(value):
    digits = math.ceil(value.fmt.width / 4)
    return "0x" + format(value.raw_unsigned, "0{}X".format(digits))


def expect_of(value):
    return {
        "bits": value.bits,
        "raw_signed": str(value.raw_signed),
        "raw_unsigned": str(value.raw_unsigned),
        "hex": hex_of(value),
        "float": value.to_float(),
    }


def run_op(entry):
    op = entry["op"]
    s = entry["spec"]
    if op in ("fi", "bits", "raw"):
        return build_ctor(s)
    if op == "quantize":
        src = build_ctor(s["source"])
        return m_quantize(src, _fmt(s["fmt"]), rounding=s.get("rounding", "trunc_bits"), overflow=s.get("overflow", "wrap"))
    if op in ("add", "sub", "mul"):
        left = build_ctor(s["left"])
        right = build_ctor(s["right"])
        fn = {"add": m_add, "sub": m_sub, "mul": m_mul}[op]
        return fn(left, right, _fmt(s["fmt"]), rounding=s.get("rounding", "trunc_bits"), overflow=s.get("overflow", "wrap"))
    if op == "mult_add":
        left = build_ctor(s["left"])
        right = build_ctor(s["right"])
        addend = build_ctor(s["addend"])
        return m_mult_add(
            left, right, addend, _fmt(s["fmt"]),
            subtract=s.get("subtract", False),
            rounding=s.get("rounding", "trunc_bits"),
            overflow=s.get("overflow", "wrap"),
        )
    raise ValueError(f"bad op {op!r}")


# --- vector construction -----------------------------------------------------

def _error_category(exc):
    """The JS error category for an exception of the model.

    Derived from the exception type, never assigned per case: ValueError, a string
    the model cannot read, is "parse_error", and OverflowError, a non-finite input,
    is "domain_error". The vectors hold non-finite strings only, since JSON cannot
    carry a non-finite number; js/test/golden.test.mjs tests those directly. Any
    other exception is a fault in this generator or in the model.
    """
    if type(exc) is ValueError:
        return "parse_error"
    if type(exc) is OverflowError:
        return "domain_error"
    raise AssertionError(f"the model raised {type(exc).__name__}, which no vector may") from exc


class Builder:
    def __init__(self):
        self.entries = []
        self._id = 0

    def add(self, op, spec, note=""):
        value = run_op({"op": op, "spec": spec})
        self._id += 1
        self.entries.append({
            "id": self._id,
            "op": op,
            "note": note,
            "spec": spec,
            "expect": expect_of(value),
        })
        return value

    def _record_error(self, op, spec, note, exc):
        self._id += 1
        self.entries.append({
            "id": self._id,
            "op": op,
            "note": note,
            "spec": spec,
            "expect": {"error": {
                "category": _error_category(exc),
                "py_type": type(exc).__name__,
            }},
        })

    def add_auto(self, op, spec, note=""):
        """Add a vector recording either the model's value or, if the model rejects
        the input, an expected-error vector. The JS port must reproduce the same
        outcome (value bit-for-bit, or a thrown error of the same category)."""
        try:
            return self.add(op, spec, note=note)
        except ValueError as exc:
            self._record_error(op, spec, note, exc)
            return None

    def add_error(self, op, spec, note=""):
        """Add an expected-error vector, asserting the model actually raises."""
        try:
            run_op({"op": op, "spec": spec})
        except Exception as exc:  # noqa: BLE001 - the expected outcome
            self._record_error(op, spec, note, exc)
            return
        raise AssertionError(f"expected {op} [{note}] to raise, but it returned a value")


def build_vectors():
    b = Builder()

    # ---- 1. rounding cross product: quantize every source raw of a small -----
    #         signed/unsigned (W,2) format down to (W,1) for every rounding mode.
    #         This systematically covers ties (pos/neg) and non-ties.
    for signed in (True, False):
        src_w, src_bp = 6, 2
        if signed:
            raws = range(-(1 << (src_w - 1)), 1 << (src_w - 1))
        else:
            raws = range(0, 1 << src_w)
        for rnd in ALL_ROUNDINGS:
            for rv in raws:
                b.add("quantize", {
                    "source": ctor_raw(rv, src_w, src_bp, signed),
                    "fmt": fmt_spec(src_w, 1, signed),
                    "rounding": rnd,
                    "overflow": "wrap",
                }, note=f"round {rnd} signed={signed}")

    # ---- 2. float-input ties and near-ties for every rounding mode -----------
    float_vals = [
        0.0, -0.0, 0.125, -0.125, 0.375, -0.375, 0.625, -0.625, 0.875, -0.875,
        0.25, -0.25, 0.5, -0.5, 1.5, -1.5, 2.5, -2.5, 0.1, -0.1, 0.7, -0.7,
        1.0 / 3.0, -1.0 / 3.0, 0.96875, -0.96875,
    ]
    for signed in (True, False):
        for rnd in ALL_ROUNDINGS:
            for v in float_vals:
                if not signed and v < 0:
                    continue
                b.add("fi", ctor_fi(vfloat(v), 8, 2, signed, rounding=rnd, overflow="wrap"),
                      note=f"fi float {v} round {rnd}")

    # ---- 3. overflow: wrap and saturate, signed and unsigned ----------------
    for signed in (True, False):
        for ovf in OVERFLOWS:
            for v in [3.5, -3.5, 7.9, -7.9, 15.0, -15.0, 100.0, -100.0, 0.0]:
                if not signed and v < 0:
                    continue
                b.add("fi", ctor_fi(vfloat(v), 5, 1, signed, rounding="trunc_bits", overflow=ovf),
                      note=f"overflow {ovf} signed={signed} v={v}")

    # signed<->unsigned conversions (incl. the model's documented cases)
    for ovf in OVERFLOWS:
        b.add("quantize", {"source": ctor_bits("1111", 4, 0, False), "fmt": fmt_spec(4, 0, True), "overflow": ovf},
              note="unsigned->signed convert")
        b.add("quantize", {"source": ctor_bits("1111", 4, 0, False), "fmt": fmt_spec(5, 0, True), "overflow": ovf},
              note="unsigned->signed widen")
        b.add("quantize", {"source": ctor_raw(-1, 5, 0, True), "fmt": fmt_spec(4, 0, False), "overflow": ovf},
              note="signed->unsigned convert")

    # binpnt growth/shrink and width changes
    for rnd in ["trunc_bits", "trunc_zero", "fix", "round", "floor", "ceil"]:
        b.add("quantize", {"source": ctor_raw(0b10111, 5, 2, True), "fmt": fmt_spec(8, 4, True), "rounding": rnd},
              note="binpnt grow")
        b.add("quantize", {"source": ctor_raw(0b10111, 5, 2, True), "fmt": fmt_spec(5, 0, True), "rounding": rnd},
              note="binpnt shrink to int")

    # ---- 4. arithmetic: add/sub/mul/mult_add --------------------------------
    arith_ops = []
    for la, lb, ls in [(4, 1, False), (4, 1, True), (4, 2, True), (6, 3, True)]:
        for ra, rb, rs in [(4, 1, False), (4, 1, True), (4, 2, True)]:
            arith_ops.append(((la, lb, ls), (ra, rb, rs)))

    def operands(lf, rf):
        lw, lbp, lsg = lf
        rw, rbp, rsg = rf
        lmax = (1 << (lw - 1)) - 1 if lsg else (1 << lw) - 1
        lmin = -(1 << (lw - 1)) if lsg else 0
        rmax = (1 << (rw - 1)) - 1 if rsg else (1 << rw) - 1
        rmin = -(1 << (rw - 1)) if rsg else 0
        lvals = sorted({lmin, lmax, 0, lmin // 2, lmax // 2, 1, -1 if lsg else 0})
        rvals = sorted({rmin, rmax, 0, rmin // 2, rmax // 2, 1, -1 if rsg else 0})
        for lv in lvals:
            for rv in rvals:
                yield lv, rv

    for (lf, rf) in arith_ops:
        out_w = max(lf[0], rf[0]) + 2
        out_bp = max(lf[1], rf[1])
        out_signed = lf[2] or rf[2]
        for lv, rv in operands(lf, rf):
            left = ctor_raw(lv, *lf)
            right = ctor_raw(rv, *rf)
            for op in ("add", "sub", "mul"):
                b.add(op, {"left": left, "right": right,
                           "fmt": fmt_spec(out_w, out_bp, out_signed),
                           "rounding": "trunc_bits", "overflow": "wrap"},
                      note=f"{op}")
            # mult_add and msub
            addend = ctor_raw(rv, max(lf[0], rf[0]) + 1, out_bp, out_signed)
            for sub_flag in (False, True):
                b.add("mult_add", {"left": left, "right": right, "addend": addend,
                                   "fmt": fmt_spec(out_w + lf[1] + rf[1], out_bp, out_signed),
                                   "subtract": sub_flag,
                                   "rounding": "round", "overflow": "wrap"},
                      note=f"mult_add subtract={sub_flag}")

    # fractional mul with rounding (exercises requantization narrowing + ties)
    for rnd in ALL_ROUNDINGS:
        b.add("mul", {"left": ctor_raw(0b0010, 4, 2, False), "right": ctor_raw(0b0111, 4, 2, False),
                      "fmt": fmt_spec(8, 2, False), "rounding": rnd, "overflow": "wrap"},
              note=f"frac mul round {rnd}")
        b.add("mul", {"left": ctor_raw(-2, 4, 2, True), "right": ctor_raw(5, 4, 2, True),
                      "fmt": fmt_spec(8, 2, True), "rounding": rnd, "overflow": "wrap"},
              note=f"signed frac mul round {rnd}")

    # ---- 5. high-width boundary probes --------------------------------------
    #         widths around 52/53/54 and 63/64/65 for float, raw, and bit input.
    boundary_widths = [52, 53, 54, 63, 64, 65]
    for w in boundary_widths:
        for signed in (True, False):
            # bit input, integer (binpnt 0): exact at any width
            ones = "1" * w
            b.add("bits", ctor_bits(ones, w, 0, signed), note=f"bit int w={w} signed={signed}")
            # bit input, fractional (binpnt 4)
            b.add("bits", ctor_bits(ones, w, 4, signed), note=f"bit frac w={w} signed={signed}")
            # raw input across the boundary, integer and fractional
            probe_raws = [(1 << (w - 1)), (1 << (w - 1)) - 1, (1 << (w - 1)) + 1,
                          (1 << 53), (1 << 53) + 1, (1 << 52) + 3]
            for rv in probe_raws:
                b.add("raw", ctor_raw(rv, w, 0, signed), note=f"raw int w={w} rv={rv}")
                b.add("raw", ctor_raw(rv, w, 4, signed), note=f"raw frac w={w} rv={rv}")
            # float input near the 2**53 boundary at this width
            for v in [float(1 << 50), float((1 << 53) - 1), 1.5, 0.5, 123.456]:
                b.add("fi", ctor_fi(vfloat(v), w, 4, signed, rounding="round", overflow="wrap"),
                      note=f"fi float w={w} v={v}")
            # exact large-integer input (BigInt path mirrors a Python int)
            b.add("fi", ctor_fi(vint((1 << (w - 2)) + 1), w, 0, signed, rounding="trunc_bits", overflow="wrap"),
                  note=f"fi bigint w={w}")
            b.add("fi", ctor_fi(vint((1 << (w - 2)) + 1), w, 4, signed, rounding="trunc_bits", overflow="wrap"),
                  note=f"fi bigint frac w={w}")

    # ---- 5b. high-width arithmetic -------------------------------------------
    #          products and sums that exceed 53/64 bits, with narrowing requant.
    hw_pairs = [
        ((40, 0, True), (40, 0, True), (1 << 31) + 1, (1 << 31) - 1),
        ((60, 0, True), (60, 0, True), (1 << 50) + 12345, (1 << 50) + 67),
        ((64, 0, True), (64, 0, True), (1 << 62) + 5, -((1 << 62) - 9)),
        ((48, 20, True), (48, 20, True), (1 << 40) + 3, (1 << 40) - 7),
        ((40, 0, False), (40, 0, False), (1 << 39) + 1, (1 << 39) - 2),
    ]
    for (lf, rf, lv, rv) in hw_pairs:
        left = ctor_raw(lv, *lf)
        right = ctor_raw(rv, *rf)
        b.add("mul", {"left": left, "right": right,
                      "fmt": fmt_spec(lf[0] + rf[0], lf[1] + rf[1], lf[2] or rf[2]),
                      "rounding": "trunc_bits", "overflow": "wrap"}, note="hw mul full")
        b.add("mul", {"left": left, "right": right,
                      "fmt": fmt_spec(32, max(lf[1], rf[1]), lf[2] or rf[2]),
                      "rounding": "round", "overflow": "wrap"}, note="hw mul narrow round")
        for op in ("add", "sub"):
            b.add(op, {"left": left, "right": right,
                       "fmt": fmt_spec(max(lf[0], rf[0]) + 2, max(lf[1], rf[1]), lf[2] or rf[2]),
                       "rounding": "trunc_bits", "overflow": "wrap"}, note=f"hw {op}")

    # ---- 5c. results beyond 64 bits narrowed to a sub-64-bit format: values
    #          under wrap and saturate alike.
    narrowed_products = [
        ("mul", ctor_raw((1 << 59) - 1, 60, 0, True), ctor_raw((1 << 59) - 1, 60, 0, True), fmt_spec(32, 0, True)),
        ("mul", ctor_raw(1 << 62, 64, 0, True), ctor_raw(1 << 62, 64, 0, True), fmt_spec(32, 0, True)),
        ("mul", ctor_raw(1 << 39, 40, 0, False), ctor_raw(1 << 39, 40, 0, False), fmt_spec(32, 0, False)),
    ]
    for (op, left, right, out_fmt) in narrowed_products:
        for ovf in OVERFLOWS:
            b.add(op, {"left": left, "right": right, "fmt": out_fmt,
                       "rounding": "trunc_bits", "overflow": ovf},
                  note=f"beyond 64 bits: {op} narrow to {out_fmt[0]}-bit {ovf}")

    # integer inputs beyond 64 bits, and one whose scaled value is
    for signed in (True, False):
        b.add("fi", ctor_fi(vint(1 << 64), 32, 0, signed, overflow="wrap"),
              note=f"fi int 2**64 ->32 wrap signed={signed}")
        b.add("fi", ctor_fi(vint(-(1 << 63) - 1), 32, 0, signed, overflow="wrap"),
              note=f"fi int -(2**63)-1 ->32 wrap signed={signed}")
        b.add("fi", ctor_fi(vint(1 << 64), 64, 0, signed, overflow="wrap"),
              note=f"fi int 2**64 ->64 wrap signed={signed}")
        b.add("fi", ctor_fi(vint(1 << 64), 32, 0, signed, overflow="saturate"),
              note=f"fi int 2**64 ->32 saturate signed={signed}")
    for signed in (True, False):
        for ovf in OVERFLOWS:
            b.add("fi", ctor_fi(vint((1 << 60) + 1), 32, 4, signed, overflow=ovf),
                  note=f"fi int (2**60)+1 ->(32,4) {ovf} signed={signed}")

    # ---- 6. negative zero in several forms ----------------------------------
    for signed in (True, False):
        b.add("fi", ctor_fi(vfloat(-0.0), 8, 4, signed), note="fi -0.0")
        b.add("fi", ctor_fi(vfloat(0.0), 8, 4, signed), note="fi 0.0")
        b.add("raw", ctor_raw(0, 8, 4, signed), note="raw 0")
    b.add("quantize", {"source": ctor_fi(vfloat(-0.0), 8, 4, True), "fmt": fmt_spec(4, 1, True), "rounding": "round"},
          note="quantize -0.0")

    # ---- 7. string-input vectors (fi with binary/hex/decimal literals) -------
    #         Exercises the literal grammar: short signed literals are
    #         sign-extended (binary) or zero-padded (hex), over-wide literals
    #         raise, and so do more fractional digits than the format has; fewer
    #         are padded. add_auto records a value or an expected-error per the
    #         model.
    str_fmts = [
        (4, 0, True), (4, 0, False), (5, 2, True), (5, 2, False),
        (4, 2, True), (4, 2, False), (8, 0, True), (8, 0, False),
        (8, 4, True), (8, 4, False),
    ]
    binary_literals = [
        "0b0", "0b1", "0b10", "0b11", "0b101", "0b1011", "0b0101",
        "0b1.1", "0b0.1", "0b1.0", "0b11.01", "0b1.11", "0b0.11",
        "0b10000", "0b111111", "0b111.11",  # some over-wide -> raise
    ]
    hex_literals = [
        "0x0", "0x1", "0x7", "0x8", "0xA", "0xF", "0x10", "0x1F",
        "0xFF", "0x6", "0xC", "0x1A", "0x7F",
    ]
    decimal_literals = ["1.5", "-2.25", "0.1", "-0.1", "3", "-5", "0.0", "-0.0", "7"]
    for fmt in str_fmts:
        for lit in binary_literals:
            b.add_auto("fi", ctor_fi(vstr(lit), *fmt), note=f"str bin {lit} fmt={fmt}")
        for lit in hex_literals:
            b.add_auto("fi", ctor_fi(vstr(lit), *fmt), note=f"str hex {lit} fmt={fmt}")
        for lit in decimal_literals:
            b.add_auto("fi", ctor_fi(vstr(lit), *fmt), note=f"str dec {lit} fmt={fmt}")

    # A sign-extended, an over-wide and a fractional literal, asserted explicitly.
    b.add("fi", ctor_fi(vstr("0b1"), 4, 0, True), note="review: fi 0b1 (4,0,s) == -1")
    b.add_error("fi", ctor_fi(vstr("0b10000"), 4, 0, False), note="review: fi 0b10000 (4,0,u) raises")
    b.add("fi", ctor_fi(vstr("0b1.1"), 4, 2, False), note="review: fi 0b1.1 (4,2,u) == 1.5")

    # ---- 7b. non-canonical-but-valid (and invalid) string literals -----------

    # Uppercase radix prefixes are NOT based literals (detection is case-sensitive),
    # so they reach the base-10 parser and are rejected exactly as Python int()/
    # float() reject them. Octal prefixes too. All expected-error.
    for signed in (True, False):
        for lit in ["0XF", "0Xf", "0B1", "0B10", "0XFF", "0O17", "0o17"]:
            b.add_error("fi", ctor_fi(vstr(lit), 8, 0, signed),
                        note=f"uppercase/oct prefix {lit} ->(8,0) signed={signed}")
        # fractional format takes the float base-10 path; still rejected
        for lit in ["0X1", "0B1"]:
            b.add_error("fi", ctor_fi(vstr(lit), 8, 4, signed),
                        note=f"uppercase prefix frac {lit} ->(8,4) signed={signed}")

    # Underscore digit separators. An underscore is not a digit, so it takes up no
    # bit of the width and sign extension does not copy it: 0b1_0 is -2.
    b.add("fi", ctor_fi(vstr("0b1_0"), 4, 0, True), note="underscore 0b1_0 (4,0,s) == -2")
    b.add("fi", ctor_fi(vstr("0b1_0"), 4, 0, False), note="underscore 0b1_0 (4,0,u) == 2")
    b.add("fi", ctor_fi(vstr("0x1_F"), 8, 0, True), note="underscore 0x1_F (8,0,s) == 31")
    b.add("fi", ctor_fi(vstr("0x1_F"), 8, 0, False), note="underscore 0x1_F (8,0,u) == 31")
    underscore_literals = [
        "0b1_0", "0b10_1", "0b1_0_1", "0b1_011", "0x1_F", "0xF_F", "0xA_B", "0x1_a",
        "0b1_0.0_1", "0x1_F.8",  # underscore + point
        "0b_10", "b_10", "0b_1.1",  # one underscore after the binary prefix
        "0b1111_1111", "0b0111_1111", "0b1111_1111_1", "0x7_F", "0hF_F",  # at and over the width
        "0b10_", "0b1__0", "0b__10", "0b_", "0b1_.0", "0b1._0", "0b-_1",  # invalid underscores
        "0x_1F", "0h_1F", "0x1F_", "0x1__F",
    ]
    for signed in (True, False):
        for lit in underscore_literals:
            b.add_auto("fi", ctor_fi(vstr(lit), 8, 0, signed),
                       note=f"underscore {lit} ->(8,0) signed={signed}")
            b.add_auto("fi", ctor_fi(vstr(lit), 8, 4, signed),
                       note=f"underscore {lit} ->(8,4) signed={signed}")

    # Hex literals with a binary point: all rejected, at any binpnt.
    for signed in (True, False):
        for lit in ["0x1.8", "0xF.8", "0x1F.8", "0x0.4", "0xA.C", "0x.8"]:
            b.add_error("fi", ctor_fi(vstr(lit), 8, 4, signed),
                        note=f"hex point {lit} ->(8,4) signed={signed}")
            b.add_error("fi", ctor_fi(vstr(lit), 8, 0, signed),
                        note=f"hex point {lit} ->(8,0) signed={signed}")

    # add, sub and mult_add results beyond 64 bits, narrowed to 32 bits.
    a70 = ctor_raw(1 << 68, 70, 0, True)
    a70_odd = ctor_raw((1 << 68) + 5, 70, 0, True)
    ma = ctor_raw(1 << 40, 60, 0, True)
    for ovf in OVERFLOWS:
        b.add("add", {"left": a70, "right": a70_odd, "fmt": fmt_spec(32, 0, True), "overflow": ovf},
              note=f"beyond 64 bits: add narrow to 32-bit {ovf}")
        b.add("sub", {"left": a70_odd, "right": ctor_raw(-(1 << 68), 70, 0, True),
                      "fmt": fmt_spec(32, 0, True), "overflow": ovf},
              note=f"beyond 64 bits: sub narrow to 32-bit {ovf}")
        b.add("mult_add", {"left": ma, "right": ma, "addend": ctor_raw(7, 80, 0, True),
                           "fmt": fmt_spec(32, 0, True), "overflow": ovf},
              note=f"beyond 64 bits: mult_add narrow to 32-bit {ovf}")

    # ---- 8. every case already asserted in test_lm_math_fi_model.py ---------
    add_unittest_cases(b)

    # ---- 9. values that float64 arithmetic gets wrong -----------------------
    add_exact_narrowing_cases(b)
    add_exact_input_cases(b)

    # ---- 10. the rest of the literal grammar --------------------------------
    add_literal_grammar_cases(b)

    # ---- 11. unsigned subtraction below zero --------------------------------
    add_unsigned_difference_cases(b)

    # ---- 12. the binary point of a literal ----------------------------------
    add_binary_point_cases(b)

    return b


def add_exact_narrowing_cases(b):
    """Requantizations that drop fractional bits from a raw value above 2**53."""
    q31 = (32, 31, True)

    # The two Q1.31 pairs whose float64 product is one LSB off, in every mode.
    pairs = [(1501030296, 226166666), (1073754169, 2122434021)]
    for rnd in ALL_ROUNDINGS:
        for left, right in pairs:
            b.add("mul", {"left": ctor_raw(left, *q31), "right": ctor_raw(right, *q31),
                          "fmt": fmt_spec(*q31), "rounding": rnd, "overflow": "saturate"},
                  note=f"q1.31 pair {left}*{right} {rnd}")

    # 54/4 -> 54/2: one bit more than a double's significand.
    for signed in (False, True):
        sources = [(1 << 54) - 1, (1 << 54) - 2, (1 << 53) + 1, (1 << 53) + 2, (1 << 53) - 1]
        for value in sources:
            for rnd in ("trunc", "trunc_zero", "ceil", "round", "round_away"):
                b.add("quantize", {"source": ctor_raw(value, 54, 4, signed),
                                   "fmt": fmt_spec(54, 2, signed), "rounding": rnd, "overflow": "wrap"},
                      note=f"54/4 -> 54/2 raw={value} signed={signed} {rnd}")

    # Wide products, kept in full and narrowed. The first two lie one unit in
    # their last place below an integer at the output.
    wide = [
        ((48, 40, True), (48, 40, True), (1 << 46) + 1, (1 << 46) - 1, (24, 20)),
        ((64, 62, True), (64, 62, True), (1 << 62) + 1, (1 << 62) - 1, (64, 62)),
        ((64, 62, True), (64, 62, True), -(1 << 62) - 1, (1 << 61) - 1, (32, 30)),
        ((64, 32, False), (64, 32, False), (1 << 64) - 1, (1 << 64) - 1, (64, 32)),
        ((100, 90, True), (80, 70, False), (1 << 98) + 1, (1 << 79) - 1, (96, 80)),
    ]
    for lf, rf, lv, rv, (out_w, out_bp) in wide:
        signed = lf[2] or rf[2]
        operands = {"left": ctor_raw(lv, *lf), "right": ctor_raw(rv, *rf)}
        b.add("mul", {**operands, "fmt": fmt_spec(lf[0] + rf[0], lf[1] + rf[1], signed)},
              note="wide product in full")
        for rnd in ("trunc", "trunc_zero", "ceil", "round", "round_zero", "round_away"):
            for ovf in OVERFLOWS:
                b.add("mul", {**operands, "fmt": fmt_spec(out_w, out_bp, signed),
                              "rounding": rnd, "overflow": ovf},
                      note=f"wide product narrowed {rnd} {ovf}")

    # mult_add with a sum above 53 bits. A Q1.31 product is a multiple of
    # 2**-62, so the Q2.62 addend moves the sum on to and off a tie one unit
    # at a time.
    half = 1 << 30
    left, right = pairs[1]
    to_tie = half - (left * right) % (1 << 31)
    for offset in (-1, 0, 1):
        for sub_flag in (False, True):
            addend = to_tie + offset
            for rnd in ("trunc", "round", "round_away", "round_zero", "ceil"):
                b.add("mult_add", {"left": ctor_raw(left, *q31), "right": ctor_raw(right, *q31),
                                   "addend": ctor_raw(-addend if sub_flag else addend, 64, 62, True),
                                   "fmt": fmt_spec(*q31), "subtract": sub_flag,
                                   "rounding": rnd, "overflow": "saturate"},
                      note=f"mult_add above 53 bits, tie{offset:+d} subtract={sub_flag} {rnd}")


def add_exact_input_cases(b):
    """Inputs whose exact value is not the double, or the float64 product, that
    0.1.0 went through."""
    # A decimal string is the exact rational number it spells. Each is paired
    # with the same number as a float, which is the double nearest to it.
    decimals = [
        ("0.1", (64, 60, True), "round"),
        ("0.50000000000000001", (8, 0, True), "round"),
        ("0.99999999999999999", (8, 0, False), "floor"),
    ]
    for text, fmt, rnd in decimals:
        b.add("fi", ctor_fi(vstr(text), *fmt, rounding=rnd), note=f"decimal string {text} exact {rnd}")
        b.add("fi", ctor_fi(vfloat(float(text)), *fmt, rounding=rnd), note=f"float {text} as its double {rnd}")
    for text in ("-0.1", "0.3", "-0.50000000000000001", "0.49999999999999999", "1.5", "-2.5",
                 "123456789.123456789123456789", "9007199254740993", "9007199254740993.5"):
        for rnd in ("trunc", "trunc_zero", "ceil", "round", "round_zero", "round_away"):
            for fmt in ((8, 0, True), (64, 8, True), (80, 70, True)):
                b.add("fi", ctor_fi(vstr(text), *fmt, rounding=rnd), note=f"decimal string {text} {rnd}")

    # Forms of a decimal string, and its exponent. At binary point zero a string
    # with no point goes to the integer parser, which takes no exponent.
    for text in ("1e3", "1E3", "1.0e3", "1.e3", ".5e1", "+1.5e+1", "1_0.5", "1_0e0_1", "1e-3", "25e-1",
                 "1e", "e1", ".", "1.2.3", "1__0.5", "_1.5", "1_.5", "1._5", "1e_1", "3/4", "", "+", "+-1.5"):
        for fmt in ((16, 0, True), (16, 1, True)):
            b.add_auto("fi", ctor_fi(vstr(text), *fmt), note=f"decimal form {text!r} fmt={fmt}")

    # The exponent bound applies to the literal as written: the exponent less
    # the digits after the point, with trailing zeros kept. A zero mantissa is
    # zero at any exponent.
    for text in ("7e1000000", "10e1000000", "5.0e1000001", "1e-1000000"):
        b.add("fi", ctor_fi(vstr(text), 8, 2, True, rounding="ceil", overflow="saturate"),
              note=f"decimal exponent {text} within the bound")
    for text in ("1e1000001", "1e-1000001", "0.5e-1000000", "10e-1000001", "1.0e9223372036854775808"):
        b.add_error("fi", ctor_fi(vstr(text), 8, 2, True, rounding="ceil", overflow="saturate"),
                    note=f"decimal exponent {text} outside the bound")
    for text in ("0.0e1000001", "-0.00E-9223372036854775808", "0e99999999999999999999"):
        b.add("fi", ctor_fi(vstr(text), 8, 2, True), note=f"decimal zero {text}")

    # Doubles next to a tie, at the ends of the range, and beyond 2**53 once
    # scaled.
    for value in (math.nextafter(0.5, 0.0), math.nextafter(0.5, 1.0),
                  math.nextafter(-0.5, 0.0), math.nextafter(-0.5, -1.0),
                  5e-324, -5e-324, 2.2250738585072014e-308, 1e300, -1.7976931348623157e308):
        for rnd in ("trunc", "trunc_zero", "ceil", "round", "round_pos_inf", "round_neg_inf",
                    "round_zero", "round_away"):
            for ovf in OVERFLOWS:
                b.add("fi", ctor_fi(vfloat(value), 8, 0, True, rounding=rnd, overflow=ovf),
                      note=f"double {value!r} {rnd} {ovf}")
        b.add("fi", ctor_fi(vfloat(value), 1200, 1100, True, rounding="round"),
              note=f"double {value!r} at binary point 1100")

    # Based literals and raw values above 2**53 with fractional bits.
    for text in ("0b" + "1" * 54, "0b" + "1" * 50 + ".1111", "0x3" + "F" * 13, "0x20000000000001"):
        for signed in (False, True):
            b.add("fi", ctor_fi(vstr(text), 54, 4, signed), note=f"literal above 2**53 {text} signed={signed}")

    # Signed one-bit values, and a binary point of 1024 and above.
    for pattern in ("0", "1"):
        for binpnt in (0, 1):
            b.add("bits", ctor_bits(pattern, 1, binpnt, True), note="signed one-bit bits")
            b.add("raw", ctor_raw(int(pattern), 1, binpnt, True), note="signed one-bit raw")
            b.add("fi", ctor_fi(vstr("0b" + pattern), 1, binpnt, True), note="signed one-bit literal")
    for binpnt in (1023, 1024, 1074, 1080):
        for value in (1, 3, 255):
            b.add("raw", ctor_raw(value, 8, binpnt, False), note=f"raw {value} at binary point {binpnt}")


def add_literal_grammar_cases(b):
    """Corners of the string grammar the JS port shares with the Python model."""
    literals = [
        # whitespace around a literal is removed before its prefix is looked for
        " 0b1 ", "0b1\n", "\t0b101\r\n", "  0xF ", " 0hF", " b1", " 12 ", "\v1.5\f",
        "\x1c1\x1f", " ", " 0b ",
        # prefixes, and signs and spaces inside a based literal, which are rejected
        # after its prefix
        "b101", "1b", "0hF", "0b-1", "-b01", "0b+1", "0b1 0 1", "0x-f", "0x+f", "0x f", "0x\x1cf", "x1", "0b1-0",
        "0b", "b", "0b-", "b-", "0x", "0b2", "0b12", "0b1b", "0b10b1", "0b1j", "0xG", "-0b1", "+0x1",
        # several binary points, and points with no digit on one side or on both
        "0b1.0.1", "0b.1", "0b1.", "0b.",
        # a character that is not ASCII, as a digit, on and beyond the basic
        # multilingual plane; in or before a prefix; as a sign; as whitespace
        "\u0661\u0662", "\u0661.\u0665", "0b1\u0660", "0x\u0661f", "\uff11\uff10", "\U0001d7d7",
        "0b\u0661", "\u00b2", "0b1\U0001d7ce", "0b\U0001d7cf", "0x\U0001d7cff", "1.\U0001d7d3", "1.0e\U0001d7cf",
        "\U0001d7ceb1", "\U0001d7cex1", "0\uff421", "\uff10b1", "\u22121", "\uff0b1", "0b\u22121",
        "\u00a01", "1\u2003", "\x1c1\x85", "\ufeff1", "\u00a00b1", "0x\u00a0f", "inf\u00a0", "\uff49nf",
        # words
        "true", "None", "1,5", "0o7",
    ]
    for literal in literals:
        for fmt in ((8, 0, True), (8, 0, False), (8, 3, True), (4, 0, True), (1, 0, True), (1, 0, False)):
            b.add_auto("fi", ctor_fi(vstr(literal), *fmt), note=f"grammar {literal!r} fmt={fmt}")

    # The first digit of a signed literal exactly as long as the width, which
    # 0.1.0 did not look at, and whitespace right after it.
    b.add_error("fi", ctor_fi(vstr("0b21"), 2, 0, True), note="first digit outside the radix")
    b.add_error("fi", ctor_fi(vstr("0b1\t0"), 3, 0, True), note="whitespace after the first digit")

    # Infinity and NaN, in any case and with either sign, and near misses, which
    # are not literals at all.
    non_finite = ["inf", "-inf", "+Inf", "INFINITY", "-Infinity", "nan", "+NaN", "-nAn", " inf\n"]
    near_misses = ["infin", "+-inf", "- inf", "i_nf", "nan1"]
    for literal in non_finite + near_misses:
        for fmt in ((8, 0, True), (8, 3, False)):
            b.add_error("fi", ctor_fi(vstr(literal), *fmt), note=f"non-finite {literal!r} fmt={fmt}")


def add_unsigned_difference_cases(b):
    """Unsigned sub and mult_add results at and below zero: saturated, which
    gives 0, and wrapped into outputs narrower and wider than the full-precision
    result, which gives the result modulo 2**width. No output is exactly as wide
    as that result, which is 6 bits for the (4,0) sub and 10 for the (4,0)x(4,0)
    mult_add below."""
    u4 = (4, 0, False)
    outputs = [(4, 0), (8, 0), (9, 0), (20, 0), (80, 0)]
    for a, c in [(0, 1), (3, 5), (0, 15), (5, 5), (15, 1)]:
        for out_w, out_bp in outputs:
            for ovf in OVERFLOWS:
                b.add("sub", {"left": ctor_raw(a, *u4), "right": ctor_raw(c, *u4),
                              "fmt": fmt_spec(out_w, out_bp, False), "overflow": ovf},
                      note=f"unsigned sub {a}-{c} ->({out_w},{out_bp}) {ovf}")
    for left, right, c in [(0, 0, 1), (1, 1, 3), (0, 15, 255), (3, 5, 15), (15, 15, 1)]:
        for out_w, out_bp in outputs:
            for ovf in OVERFLOWS:
                b.add("mult_add", {"left": ctor_raw(left, *u4), "right": ctor_raw(right, *u4),
                                   "addend": ctor_raw(c, 8, 0, False),
                                   "fmt": fmt_spec(out_w, out_bp, False), "subtract": True,
                                   "overflow": ovf},
                      note=f"unsigned mult_add {left}*{right}-{c} ->({out_w},{out_bp}) {ovf}")
    # A negative difference is rounded as the negative number it is: 0*0 - c/8
    # halfway between two values of the output, and beside it.
    for c in (1, 2, 3, 6):
        for rnd in ALL_ROUNDINGS:
            for ovf in OVERFLOWS:
                b.add("mult_add", {"left": ctor_raw(0, 4, 1, False), "right": ctor_raw(0, 4, 1, False),
                                   "addend": ctor_raw(c, 8, 3, False), "fmt": fmt_spec(12, 1, False),
                                   "subtract": True, "rounding": rnd, "overflow": ovf},
                      note=f"unsigned mult_add -{c}/8 ->(12,1) {rnd} {ovf}")
    # The same above 53 and 64 bits.
    ones = (1 << 64) - 1
    for out_w in (32, 64, 200):
        for ovf in OVERFLOWS:
            b.add("mult_add", {"left": ctor_raw(1, 64, 32, False), "right": ctor_raw(1, 64, 32, False),
                               "addend": ctor_raw(ones, 64, 10, False),
                               "fmt": fmt_spec(out_w, 10, False), "subtract": True, "overflow": ovf},
                  note=f"unsigned mult_add below zero, wide ->({out_w},10) {ovf}")


def add_binary_point_cases(b):
    """A binary literal with a point is padded with zeros into a format with more
    fractional bits than it has digits after its point, and rejected by one with
    fewer. Each literal goes into binary points on both sides of its own."""
    literals = [
        "0b1.1", "0b1.10",  # the same number, but only the first fits binary point 1
        "0b1.01", "b1.01", "0b-1.01", "0b11.01", "0b.101", "0b1.", "0b.",
        "0b1_0.0_1",  # an underscore is not a digit
        "0b1.0.1", "0b1..", "0b..",  # a second point is never read
        "0b1111111.01", "0b111111.01",  # one bit too many for 8, and just enough
    ]
    for literal in literals:
        for binpnt in range(4):
            for signed in (True, False):
                b.add_auto("fi", ctor_fi(vstr(literal), 8, binpnt, signed),
                           note=f"binary point {literal!r} ->(8,{binpnt}) signed={signed}")
    b.add("fi", ctor_fi(vstr("0b1.1"), 16, 12, False), note="binary point 0b1.1 (16,12,u) == 1.5")
    # Whitespace and signs after the prefix, with a point and without one, and
    # signs before it.
    for literal in ("0b1.0 1", "0b1 .1", "0b1010 1010", "0b 1", "b 1", "0b1\t0", "0b1\x1c0",
                    "0b-1", "0b+1", "b-1", "0b1.-1", "0b1+", "-b-1", "-b01", "+b01", "-b0.1"):
        for fmt in ((8, 0, False), (8, 3, True), (8, 3, False)):
            b.add_auto("fi", ctor_fi(vstr(literal), *fmt), note=f"after the prefix {literal!r} fmt={fmt}")
    b.add_error("fi", ctor_fi(vstr(".b1"), 8, 3, False), note="point before the prefix .b1 (8,3,u)")
    # Rejected before the padding, which no string could hold.
    for literal in ("0b1..", "0b1.0.1", "0b1.", "0b11.0"):
        b.add_error("fi", ctor_fi(vstr(literal), 8, 1 << 29, False), note=f"unpaddable {literal!r}")
    # After the prefix of a based literal, a second prefix, and for a hexadecimal
    # one whitespace and signs too. The 'b' in "0x0b1" is a digit.
    for literal in ("0b10b1", "0b0b1", "b0b1", "0bb1", "0b1.0b1", "0x f", "0x\tf", "0x+f", "0x-f", "0xf f",
                    "0x0x1", "0x0h1", "0h0x1", "0h0h1", "0x0X1", "0x0b1", "0h0b1", "0xf_f", "0x0_f", "0x_f"):
        for fmt in ((8, 1, False), (8, 1, True), (4, 1, True), (3, 0, False)):
            b.add_auto("fi", ctor_fi(vstr(literal), *fmt), note=f"after the prefix {literal!r} fmt={fmt}")
    # Before the prefix there is nothing, and the four prefixes there are.
    for literal in ("1b01", "1b", "-b01", "+b01", ".b01", "-b1.1", "2b1", "-0b11", "+0b11", "1x1", "-x1", "+h1",
                    "0b101", "b101", "0x5", "0h5"):
        for fmt in ((8, 2, False), (8, 2, True), (5, 0, True)):
            b.add_auto("fi", ctor_fi(vstr(literal), *fmt), note=f"before the prefix {literal!r} fmt={fmt}")


def add_unittest_cases(b):
    # Mirror model/tests/test_lm_math_fi_model.py exactly.
    b.add("bits", ctor_bits("10111", 5, 2, True), note="ut bits_and_raw_values")
    b.add("quantize", {"source": ctor_bits("10111", 5, 2, True), "fmt": fmt_spec(5, 1, True), "rounding": "trunc_bits"}, note="ut trunc_bits")
    b.add("quantize", {"source": ctor_bits("10111", 5, 2, True), "fmt": fmt_spec(5, 1, True), "rounding": "trunc_zero"}, note="ut trunc_zero")
    b.add("quantize", {"source": ctor_bits("10111", 5, 2, True), "fmt": fmt_spec(5, 1, True), "rounding": "round"}, note="ut round even neg")
    b.add("quantize", {"source": ctor_bits("10101", 5, 2, True), "fmt": fmt_spec(5, 1, True), "rounding": "round"}, note="ut round even pos")
    for rnd, src in [("floor", "01001"), ("ceil", "10111"), ("round_pos_inf", "01001"), ("round_pos_inf", "10111"),
                     ("round_neg_inf", "01001"), ("round_neg_inf", "10111"), ("round_zero", "01001"), ("round_zero", "10111"),
                     ("round_away", "01001"), ("round_away", "10111"), ("round_inf", "01001"), ("round_inf", "10111")]:
        b.add("quantize", {"source": ctor_bits(src, 5, 2, True), "fmt": fmt_spec(5, 1, True), "rounding": rnd}, note=f"ut tie {rnd} {src}")
    b.add("sub", {"left": ctor_bits("0001", 4, 0, False), "right": ctor_bits("0011", 4, 0, False), "fmt": fmt_spec(5, 0, False)}, note="ut unsigned sub wrap")
    b.add("quantize", {"source": ctor_bits("1111", 4, 0, False), "fmt": fmt_spec(4, 0, True), "overflow": "saturate"}, note="ut u2s sat")
    b.add("quantize", {"source": ctor_bits("1111", 4, 0, False), "fmt": fmt_spec(5, 0, True), "overflow": "wrap"}, note="ut u2s widen")
    b.add("add", {"left": ctor_raw(3, 4, 1, False), "right": ctor_raw(5, 4, 1, False), "fmt": fmt_spec(5, 1, False)}, note="ut add rtl")
    b.add("mul", {"left": ctor_raw(-3, 4, 0, True), "right": ctor_raw(15, 4, 0, False), "fmt": fmt_spec(8, 0, True)}, note="ut mul rtl")
    b.add("mult_add", {"left": ctor_fi(vfloat(1.5), 4, 2, False), "right": ctor_fi(vfloat(0.75), 4, 2, False),
                       "addend": ctor_fi(vfloat(0.25), 6, 2, False), "fmt": fmt_spec(6, 2, False), "rounding": "round"}, note="ut mult_add round")


# --- RTL-overlap cross-check (vectors baked into the VHDL testbenches) -------

def rtl_overlap_checks():
    """Assert the model reproduces concrete expectations from the VHDL TBs.

    Sourced from sim/tb/tb_lm_math_fi_mult.vhd. This is a sanity cross-check
    (not the primary gate). Each entry: (operation result, expected bits).
    """
    F = FiFormat
    checks = [
        # unsigned 15*15 -> 225 in (8,0,U)
        (m_mul(m_raw(15, F(4, 0, False)), m_raw(15, F(4, 0, False)), F(8, 0, False)), "11100001"),
        # unsigned 15*15 wrap to (4,0,U) -> 1
        (m_mul(m_raw(15, F(4, 0, False)), m_raw(15, F(4, 0, False)), F(4, 0, False), overflow="wrap"), "0001"),
        # unsigned 15*15 saturate to (4,0,U) -> 15
        (m_mul(m_raw(15, F(4, 0, False)), m_raw(15, F(4, 0, False)), F(4, 0, False), overflow="saturate"), "1111"),
        # signed -3*5 -> -15 in (8,0,S)
        (m_mul(m_raw(-3, F(4, 0, True)), m_raw(5, F(4, 0, True)), F(8, 0, True)), "11110001"),
        # signed*unsigned -3*15 -> -45
        (m_mul(m_raw(-3, F(4, 0, True)), m_raw(15, F(4, 0, False)), F(8, 0, True)), "11010011"),
        # unsigned*signed 15*-3 -> -45
        (m_mul(m_raw(15, F(4, 0, False)), m_raw(-3, F(4, 0, True)), F(8, 0, True)), "11010011"),
        # unsigned frac round-even: 0.5 * 1.75 = 0.875 -> raw 3.5 -> 4
        (m_mul(m_raw(2, F(4, 2, False)), m_raw(7, F(4, 2, False)), F(8, 2, False), rounding="round_even"), "00000100"),
        # signed frac round-even tie toward even (zero): -0.5*1.25=-0.625 -> -2.5 -> -2
        (m_mul(m_raw(-2, F(4, 2, True)), m_raw(5, F(4, 2, True)), F(8, 2, True), rounding="round_even"), "11111110"),
        # signed min: -8*1 -> -8
        (m_mul(m_raw(-8, F(4, 0, True)), m_raw(1, F(4, 0, True)), F(8, 0, True)), "11111000"),
        # signed frac round-even tie to even (away): -0.5*1.75=-0.875 -> -3.5 -> -4
        (m_mul(m_raw(-2, F(4, 2, True)), m_raw(7, F(4, 2, True)), F(8, 2, True), rounding="round_even"), "11111100"),
    ]
    failures = []
    for value, expected in checks:
        if value.bits != expected:
            failures.append((value.bits, expected))
    return failures


# --- main --------------------------------------------------------------------

def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Regenerate in memory and verify the committed file matches BYTE-FOR-BYTE "
        "(no field excluded). Exit non-zero on any drift.",
    )
    args = parser.parse_args()

    failures = rtl_overlap_checks()
    if failures:
        print("error: model disagrees with VHDL-testbench overlap vectors:", file=sys.stderr)
        for got, want in failures:
            print(f"  got {got} want {want}", file=sys.stderr)
        return 1

    entries = build_vectors().entries

    # The document is a pure function of this generator and the model. It
    # deliberately contains NO volatile fields (no git SHA, timestamp, or RNG), so
    # it is byte-reproducible and safe to sha256-pin downstream.
    doc = {
        "schema": SCHEMA,
        "reference": REFERENCE,
        "rounding_keys": ALL_ROUNDINGS,
        "overflow_keys": OVERFLOWS,
        "rtl_overlap_checked": True,
        "count": len(entries),
        "vectors": entries,
    }

    serialized = json.dumps(doc, indent=1, ensure_ascii=False) + "\n"
    serialized_bytes = serialized.encode("utf-8")

    if args.check:
        if not OUT_PATH.exists():
            print(f"error: {OUT_PATH.relative_to(ROOT)} is missing; run the generator", file=sys.stderr)
            return 1
        # Compare RAW BYTES, not text: text mode would normalize CRLF/CR to LF and
        # could pass a line-ending-mutated file. Downstream pins a sha256 of the raw
        # bytes (which does not normalize newlines), so EOL drift must fail here.
        on_disk = OUT_PATH.read_bytes()
        if on_disk != serialized_bytes:
            print(
                "error: committed js/golden_vectors.json does not match the current generator "
                "byte-for-byte; regenerate with 'python scripts/gen_js_golden_vectors.py'",
                file=sys.stderr,
            )
            print(
                f"  on-disk {len(on_disk)} bytes vs generated {len(serialized_bytes)} bytes"
                f" (CR on disk: {on_disk.count(chr(13).encode())}, generated: 0)",
                file=sys.stderr,
            )
            return 1
        print(f"golden vectors up to date, byte-identical ({len(entries)} vectors, {SCHEMA})")
        return 0

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    # Write RAW BYTES so there is no platform newline translation; the file is pure
    # UTF-8 with LF line endings and a single trailing newline on every platform.
    OUT_PATH.write_bytes(serialized_bytes)

    print(f"wrote {len(entries)} vectors to {OUT_PATH.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
