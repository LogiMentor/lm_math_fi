#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 LogiMentor

"""Generate the JS golden-vector file from the fxpmath-based 0.1.0 model.

The JavaScript port reproduces the 0.1.0 Python model, a wrapper over
fxpmath==0.4.10 kept as scripts/fxpmath_reference.py, including the points
where its float64 pipeline is lossy. That model is the source of truth for the
port until the port moves to exact arithmetic; model/lm_math_fi_model, the
exact reference, differs from it outside fxpmath's exact domain. This script
exercises the 0.1.0 model across the full mode/format/value cross product and
emits a JSON file that the Node test runner replays to confirm the JS port
reproduces every result bit-for-bit.

Each vector records a replayable operation plus the model's exact outputs
(bits, raw_signed, raw_unsigned, hex, float). raw_signed / raw_unsigned are
emitted as decimal strings so values wider than 53 bits survive JSON.

The output is a pure function of this generator and the installed fxpmath version:
it embeds no git commit, timestamp, or other volatile field, so it is byte-for-byte
reproducible (and safe to sha256-pin downstream). The only provenance recorded is
the deterministic top-level `fxpmath_version` (asserted to equal 0.4.10) alongside
`count` and the vector array. The file is written and `--check`ed as raw UTF-8
bytes with LF line endings so no platform newline translation can occur.
"""

from __future__ import annotations

import json
import math
import pathlib
import sys
from importlib import metadata

sys.dont_write_bytecode = True

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT_PATH = ROOT / "js" / "golden_vectors.json"

sys.path.insert(0, str(ROOT / "scripts"))

from fxpmath_reference import (  # noqa: E402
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
    """Map a Python/fxpmath exception to a stable, language-neutral category.

    Derived from the exception TYPE actually raised (never assigned per case), so
    the labelling stays "match-fxpmath": every category comes from running fxpmath.
    Across the full vector set only two types occur:
      - OverflowError -> "domain_error": a value left the representable / 64-bit
        range during quantize/store (numpy's integer cast overflows).
      - ValueError    -> "parse_error": fxpmath rejected the literal/format while
        parsing the input string or value.
    Any other type maps to "error" (none occur today); the JS library produces the
    same two categories for the same inputs, so the harness can match on category.
    """
    if isinstance(exc, OverflowError):
        return "domain_error"
    if isinstance(exc, ValueError):
        return "parse_error"
    return "error"


class Builder:
    def __init__(self):
        self.entries = []
        self._id = 0
        self.skipped = []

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

    def try_add(self, op, spec, note=""):
        """Add a vector, but skip (and record) cases fxpmath itself cannot compute.

        Used only for extreme high-width probes: fxpmath raises (e.g. OverflowError)
        for some >64-bit results, which marks the edge of its supported domain. We
        record these so coverage limits are never silent.
        """
        try:
            return self.add(op, spec, note=note)
        except Exception as exc:  # noqa: BLE001 - intentional domain probe
            self.skipped.append((op, note, type(exc).__name__, str(exc)))
            return None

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
        """Add a vector recording either the model's value or, if the model raises,
        an expected-error vector. The JS port must reproduce the same outcome
        (value bit-for-bit, or a thrown exception)."""
        try:
            value = run_op({"op": op, "spec": spec})
        except Exception as exc:  # noqa: BLE001 - faithfully record fxpmath raising
            self._record_error(op, spec, note, exc)
            return None
        self._id += 1
        self.entries.append({
            "id": self._id,
            "op": op,
            "note": note,
            "spec": spec,
            "expect": expect_of(value),
        })
        return value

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
            # bit input, fractional (binpnt 4): float64-lossy above 2**53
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

    # ---- 5b. high-width arithmetic (exact in fxpmath via object/int) ---------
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
        # add_auto records the value when fxpmath computes one, or an expected-error
        # vector when it raises (e.g. narrowing a >64-bit product to a sub-64-bit
        # width, which the JS port must also raise on).
        b.add_auto("mul", {"left": left, "right": right,
                           "fmt": fmt_spec(lf[0] + rf[0], lf[1] + rf[1], lf[2] or rf[2]),
                           "rounding": "trunc_bits", "overflow": "wrap"}, note="hw mul full")
        b.add_auto("mul", {"left": left, "right": right,
                           "fmt": fmt_spec(32, max(lf[1], rf[1]), lf[2] or rf[2]),
                           "rounding": "round", "overflow": "wrap"}, note="hw mul narrow round")
        for op in ("add", "sub"):
            b.add_auto(op, {"left": left, "right": right,
                            "fmt": fmt_spec(max(lf[0], rf[0]) + 2, max(lf[1], rf[1]), lf[2] or rf[2]),
                            "rounding": "trunc_bits", "overflow": "wrap"}, note=f"hw {op}")

    # ---- 5c. high-width out-of-domain: products narrowed to a sub-64-bit format.
    #          fxpmath raises OverflowError here; the JS port must too. Includes the
    #          three review cases. Saturate clips instead of raising (a value).
    overflow_error_cases = [
        # (op, left, right, out_fmt) expected to RAISE
        ("mul", ctor_raw((1 << 59) - 1, 60, 0, True), ctor_raw((1 << 59) - 1, 60, 0, True), fmt_spec(32, 0, True)),
        ("mul", ctor_raw(1 << 62, 64, 0, True), ctor_raw(1 << 62, 64, 0, True), fmt_spec(32, 0, True)),
        ("mul", ctor_raw(1 << 39, 40, 0, False), ctor_raw(1 << 39, 40, 0, False), fmt_spec(32, 0, False)),
    ]
    for (op, left, right, out_fmt) in overflow_error_cases:
        b.add_error(op, {"left": left, "right": right, "fmt": out_fmt,
                         "rounding": "trunc_bits", "overflow": "wrap"},
                    note=f"out-of-domain {op} narrow to {out_fmt[0]}-bit wrap")
        # the same narrowing with saturate clips to the bound instead of raising
        b.add_auto(op, {"left": left, "right": right, "fmt": out_fmt,
                        "rounding": "trunc_bits", "overflow": "saturate"},
                   note=f"narrow to {out_fmt[0]}-bit saturate (clips, no raise)")

    # direct out-of-range integer inputs: fi(bigint) above uint64 / below int64 min
    # raises under wrap at width < 64, but not at width >= 64, nor under saturate.
    for signed in (True, False):
        b.add_error("fi", ctor_fi(vint(1 << 64), 32, 0, signed, overflow="wrap"),
                    note=f"fi int 2**64 ->32 wrap signed={signed}")
        b.add_error("fi", ctor_fi(vint(-(1 << 63) - 1), 32, 0, signed, overflow="wrap"),
                    note=f"fi int -(2**63)-1 ->32 wrap signed={signed}")
        b.add_auto("fi", ctor_fi(vint(1 << 64), 64, 0, signed, overflow="wrap"),
                   note=f"fi int 2**64 ->64 wrap (width>=64, no raise) signed={signed}")
        b.add_auto("fi", ctor_fi(vint(1 << 64), 32, 0, signed, overflow="saturate"),
                   note=f"fi int 2**64 ->32 saturate (clips) signed={signed}")
    # the critical "check is on the pre-shift integer" case: fi((2**60)+1, (32,4))
    # has a shifted candidate >2**64 yet must NOT raise (fxpmath's int64 multiply
    # wraps silently). Recorded as a value.
    for signed in (True, False):
        b.add_auto("fi", ctor_fi(vint((1 << 60) + 1), 32, 4, signed, overflow="wrap"),
                   note=f"fi int (2**60)+1 ->(32,4) wrap (pre-shift in range) signed={signed}")

    # ---- 6. negative zero in several forms ----------------------------------
    for signed in (True, False):
        b.add("fi", ctor_fi(vfloat(-0.0), 8, 4, signed), note="fi -0.0")
        b.add("fi", ctor_fi(vfloat(0.0), 8, 4, signed), note="fi 0.0")
        b.add("raw", ctor_raw(0, 8, 4, signed), note="raw 0")
    b.add("quantize", {"source": ctor_fi(vfloat(-0.0), 8, 4, True), "fmt": fmt_spec(4, 1, True), "rounding": "round"},
          note="quantize -0.0")

    # ---- 7. string-input vectors (fi with binary/hex/decimal literals) -------
    #         Exercises fxpmath's str2num rules: short signed literals are
    #         sign-extended (binary) or zero-padded (hex), over-wide literals
    #         raise, and a binary point is honored. add_auto records a value or an
    #         expected-error per the model.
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

    # The exact FIX-1 review cases, asserted explicitly.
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

    # Underscore digit separators (Python int(x, base) consumes them; the
    # underscore counts toward length, so 0b1_0 sign-extends to width 4 -> -6).
    b.add("fi", ctor_fi(vstr("0b1_0"), 4, 0, True), note="underscore 0b1_0 (4,0,s) == -6")
    b.add("fi", ctor_fi(vstr("0b1_0"), 4, 0, False), note="underscore 0b1_0 (4,0,u) == 2")
    b.add("fi", ctor_fi(vstr("0x1_F"), 8, 0, True), note="underscore 0x1_F (8,0,s) == 31")
    b.add("fi", ctor_fi(vstr("0x1_F"), 8, 0, False), note="underscore 0x1_F (8,0,u) == 31")
    underscore_literals = [
        "0b1_0", "0b10_1", "0b1_0_1", "0b1_011", "0x1_F", "0xF_F", "0xA_B", "0x1_a",
        "0b1_0.0_1", "0x1_F.8",  # underscore + point: per fxpmath length / hex rules
        "0b_10", "0b10_", "0b1__0", "0x_1F", "0x1F_", "0x1__F",  # invalid underscores
    ]
    for signed in (True, False):
        for lit in underscore_literals:
            b.add_auto("fi", ctor_fi(vstr(lit), 8, 0, signed),
                       note=f"underscore {lit} ->(8,0) signed={signed}")
            b.add_auto("fi", ctor_fi(vstr(lit), 8, 4, signed),
                       note=f"underscore {lit} ->(8,4) signed={signed}")

    # Hex literals with a binary point: fxpmath rejects all of them (int(hexbody,16)
    # chokes on '.'), at any binpnt. No valid case exists; recorded as it behaves.
    for signed in (True, False):
        for lit in ["0x1.8", "0xF.8", "0x1F.8", "0x0.4", "0xA.C", "0x.8"]:
            b.add_auto("fi", ctor_fi(vstr(lit), 8, 4, signed),
                       note=f"hex point {lit} ->(8,4) signed={signed}")
            b.add_auto("fi", ctor_fi(vstr(lit), 8, 0, signed),
                       note=f"hex point {lit} ->(8,0) signed={signed}")

    # High-width out-of-domain for add, sub, mult_add (only mul and direct-int were
    # pinned before). Wide operands whose result leaves the 64-bit range, narrowed to
    # a sub-64-bit format, raise under wrap; saturate clips instead.
    a70 = ctor_raw(1 << 68, 70, 0, True)
    b.add_error("add", {"left": a70, "right": a70, "fmt": fmt_spec(32, 0, True), "overflow": "wrap"},
                note="out-of-domain add narrow to 32-bit wrap")
    b.add_auto("add", {"left": a70, "right": a70, "fmt": fmt_spec(32, 0, True), "overflow": "saturate"},
               note="out-of-domain add narrow to 32-bit saturate (clips)")
    b.add_error("sub", {"left": a70, "right": ctor_raw(-(1 << 68), 70, 0, True),
                        "fmt": fmt_spec(32, 0, True), "overflow": "wrap"},
                note="out-of-domain sub narrow to 32-bit wrap")
    ma = ctor_raw(1 << 40, 60, 0, True)
    b.add_error("mult_add", {"left": ma, "right": ma, "addend": ctor_raw(7, 80, 0, True),
                             "fmt": fmt_spec(32, 0, True), "overflow": "wrap"},
                note="out-of-domain mult_add narrow to 32-bit wrap")
    b.add_auto("mult_add", {"left": ma, "right": ma, "addend": ctor_raw(7, 80, 0, True),
                            "fmt": fmt_spec(32, 0, True), "overflow": "saturate"},
               note="out-of-domain mult_add narrow to 32-bit saturate (clips)")

    # ---- 8. every case already asserted in test_lm_math_fi_model.py ---------
    add_unittest_cases(b)

    return b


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

    fxp_version = metadata.version("fxpmath")
    if fxp_version != "0.4.10":
        print(f"error: expected fxpmath==0.4.10, found {fxp_version}", file=sys.stderr)
        return 2

    failures = rtl_overlap_checks()
    if failures:
        print("error: model disagrees with VHDL-testbench overlap vectors:", file=sys.stderr)
        for got, want in failures:
            print(f"  got {got} want {want}", file=sys.stderr)
        return 1

    builder = build_vectors()
    entries = builder.entries

    # The document is a pure function of this generator + the installed fxpmath
    # version. It deliberately contains NO volatile fields (no git SHA, timestamp,
    # or RNG), so it is byte-reproducible and safe to sha256-pin downstream.
    doc = {
        "schema": "lm_math_fi.golden.v1",
        "fxpmath_version": fxp_version,
        "rounding_keys": ALL_ROUNDINGS,
        "overflow_keys": OVERFLOWS,
        "rtl_overlap_checked": True,
        "count": len(entries),
        "vectors": entries,
    }

    if builder.skipped:
        print(f"note: skipped {len(builder.skipped)} probe(s) that fxpmath itself cannot compute "
              "(edge of fxpmath's supported domain):")
        for op, note, exc, msg in builder.skipped:
            print(f"  - {op} [{note}]: {exc}: {msg}")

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
        print(f"golden vectors up to date, byte-identical ({len(entries)} vectors, fxpmath=={fxp_version})")
        return 0

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    # Write RAW BYTES so there is no platform newline translation; the file is pure
    # UTF-8 with LF line endings and a single trailing newline on every platform.
    OUT_PATH.write_bytes(serialized_bytes)

    print(f"wrote {len(entries)} vectors to {OUT_PATH.relative_to(ROOT)}")
    print(f"fxpmath=={fxp_version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
