# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 LogiMentor

"""The exact model against fxpmath, inside the domain where fxpmath is exact.

The 0.1.0 model, kept as scripts/fxpmath_reference.py, wraps fxpmath==0.4.10,
which converts through float64. It matches exact arithmetic on an operation
when every raw integer that passes through a float64 conversion is at most
2**53 in magnitude, every integer it stores under wrap lies in
[-2**63, 2**64 - 1], and float inputs are finite with |value * 2**binpnt| below
2**63. fxpmath also cannot hold a signed one-bit value at all: reading one
raises TypeError inside fxpmath. These tests use a simpler sufficient
condition, the stated domain:

* every format involved - the operands, the format an operation grows into,
  and the output - is at most EXACT_DOMAIN_WIDTH bits wide, has a binary
  point at most EXACT_DOMAIN_BINPNT, and is not a signed one-bit format.
  fxpmath scales by the double 2.0**binpnt, which is not finite above 1023;
* every requantization that gains fractional bits stays within
  EXACT_DOMAIN_WIDTH bits too: its source width plus the fractional bits it
  gains, the width of the integer fxpmath shifts into, is at most
  EXACT_DOMAIN_WIDTH. Without this a requantization between two narrow
  formats can shift a raw value past 64 bits, which fxpmath loses;
* an int input is read into a format whose binary point is at most
  INT_INPUT_BINPNT: fxpmath scales an int by the integer 2**binpnt in a
  signed 64-bit integer, and raises OverflowError, even for 0, when that
  factor does not fit;
* an int or float input, scaled by 2**binpnt, is below 2**63 in magnitude;
* the other inputs are bit strings and raw values.

The sampler draws one format in five with a binary point between 900 and
HIGHEST_BINPNT_DRAWN, across EXACT_DOMAIN_BINPNT, so both binary-point
conditions are exercised.

Inside that domain a seeded sample of every operation must agree bit for bit.
Just outside it, the known disagreements are pinned, so the stated edges are
shown to be real: the all-ones 54/4 value narrowed to 54/2, the two
Q1.31 x Q1.31 -> Q1.31 pairs whose product is 64 bits wide, a signed
one-bit value, and a raw value at binary point 1024.

fxpmath is required. scripts/run_python_model_tests.py fails when it is not
installed, unless it is given --without-fxpmath, in which case this module is
not run at all.
"""

from __future__ import annotations

import contextlib
from fractions import Fraction
import importlib.util
import io
import math
import pathlib
import random
import sys
import unittest
import warnings

import lm_math_fi_model as exact

ROOT = pathlib.Path(__file__).resolve().parents[2]
REFERENCE = ROOT / "scripts" / "fxpmath_reference.py"

sys.dont_write_bytecode = True
_spec = importlib.util.spec_from_file_location("fxpmath_reference", REFERENCE)
fxp = importlib.util.module_from_spec(_spec)
sys.modules["fxpmath_reference"] = fxp
_spec.loader.exec_module(fxp)

# The widest format, in bits, inside the stated domain.
EXACT_DOMAIN_WIDTH = 53
# fxpmath constructs 2.0**binpnt. The highest finite power of two is 2**1023.
EXACT_DOMAIN_BINPNT = 1023
# The largest binary point an int input may be read into: fxpmath scales an
# int by 2**binpnt in a signed 64-bit integer.
INT_INPUT_BINPNT = 62

SEED = 0x1F2E3D4C5B6A7988
SAMPLES = 4000
WIDEST_DRAWN = 64
HIGHEST_BINPNT_DRAWN = 1100
ROUNDINGS = sorted(exact.ROUNDING_MAP)
OVERFLOWS = sorted(exact.OVERFLOW_MAP)


def in_domain(*formats, requantized=(), inputs=()) -> bool:
    """Whether the formats, the (source, destination) requantizations and the
    (value, format) inputs all lie inside the stated domain."""
    for value, fmt in inputs:
        if isinstance(value, int) and fmt.binpnt > INT_INPUT_BINPNT:
            return False
        if abs(Fraction(value)) * 2**fmt.binpnt >= 2**63:
            return False
    if any(f.width > EXACT_DOMAIN_WIDTH or f.binpnt > EXACT_DOMAIN_BINPNT
           or (f.signed and f.width == 1) for f in formats):
        return False
    return all(source.width + max(0, target.binpnt - source.binpnt) <= EXACT_DOMAIN_WIDTH
               for source, target in requantized)


def quietly(call):
    """fxpmath warns, and prints, on some conversions; neither is a result."""
    with warnings.catch_warnings(), contextlib.redirect_stdout(io.StringIO()):
        warnings.simplefilter("ignore")
        return call()


def both_formats(width: int, binpnt: int, signed: bool):
    return exact.FiFormat(width, binpnt, signed), fxp.FiFormat(width, binpnt, signed)


class Sampler:
    """Draws operations with random formats, modes and inputs. Formats are
    drawn up to WIDEST_DRAWN bits whatever the domain, and an operation is
    kept only if every format it involves is inside the domain."""

    def __init__(self, seed: int):
        self.rng = random.Random(seed)

    def format(self):
        """A width up to WIDEST_DRAWN, and a binary point near the width or, one
        time in five, between 900 and HIGHEST_BINPNT_DRAWN, across the
        domain's bound."""
        width = self.rng.randint(1, WIDEST_DRAWN)
        if self.rng.random() < 0.2:
            binpnt = self.rng.randint(HIGHEST_BINPNT_DRAWN - 200, HIGHEST_BINPNT_DRAWN)
        else:
            binpnt = self.rng.randint(0, width + 4)
        return width, binpnt, self.rng.random() < 0.5

    def modes(self):
        return {"rounding": self.rng.choice(ROUNDINGS), "overflow": self.rng.choice(OVERFLOWS)}

    def pattern(self, width: int) -> str:
        return format(self.rng.getrandbits(width), f"0{width}b")

    def operand(self):
        """A value given as a bit string or as a raw integer: its exact format,
        how to build it in either model, and how to describe it. Nothing is
        built until the operation is known to be inside the domain."""
        width, binpnt, signed = self.format()
        pair = both_formats(width, binpnt, signed)
        if self.rng.random() < 0.5:
            pattern = self.pattern(width)
            return (pair[0],
                    (lambda: exact.bits(pattern, pair[0]), lambda: fxp.bits(pattern, pair[1])),
                    f"bits('{pattern}', {width},{binpnt},{signed})")
        value = self.rng.randint(-(1 << width), (1 << width) - 1)
        return (pair[0],
                (lambda: exact.raw(value, pair[0]), lambda: fxp.raw(value, pair[1])),
                f"raw({value}, {width},{binpnt},{signed})")

    def number(self, width: int, binpnt: int):
        """An int or a float of about the format's magnitude; some floats are
        exact ties in the format, so every tie rule is exercised."""
        span = width - binpnt + 2
        choice = self.rng.random()
        if choice < 0.3:
            return self.rng.randint(-(1 << max(span, 0)), 1 << max(span, 0))
        if choice < 0.6:
            steps = self.rng.randint(-(1 << (width + 1)), 1 << (width + 1))
            return math.ldexp(steps, -(binpnt + 1))
        return self.rng.uniform(-math.ldexp(1.0, span), math.ldexp(1.0, span))


def draw(sampler: Sampler):
    """One operation in the domain: (description, exact result, fxpmath result)."""
    while True:
        kind = sampler.rng.choice(("fi", "fi", "quantize", "add", "sub", "mul", "mult_add"))
        width, binpnt, signed = sampler.format()
        out = both_formats(width, binpnt, signed)
        modes = sampler.modes()
        if kind == "fi":
            value = sampler.number(width, binpnt)
            if not in_domain(out[0], inputs=[(value, out[0])]):
                continue
            return (f"fi({value!r}, {width},{binpnt},{signed}, {modes})",
                    lambda: exact.fi(value, out[0], **modes),
                    lambda: fxp.fi(value, out[1], **modes))
        left_fmt, left, left_text = sampler.operand()
        if kind == "quantize":
            if not in_domain(left_fmt, out[0], requantized=[(left_fmt, out[0])]):
                continue
            return (f"quantize({left_text} -> {width},{binpnt},{signed}, {modes})",
                    lambda: exact.quantize(left[0](), out[0], **modes),
                    lambda: fxp.quantize(left[1](), out[1], **modes))
        right_fmt, right, right_text = sampler.operand()
        if kind in ("add", "sub", "mul"):
            operator = {"add": "__add__", "sub": "__sub__", "mul": "__mul__"}[kind]
            grown = getattr(left[0](), operator)(right[0]())
            if not in_domain(left_fmt, right_fmt, grown.fmt, out[0],
                             requantized=[(grown.fmt, out[0])]):
                continue
            exact_op, fxp_op = getattr(exact, kind), getattr(fxp, kind)
            return (f"{kind}({left_text}, {right_text} -> {width},{binpnt},{signed}, {modes})",
                    lambda: exact_op(left[0](), right[0](), out[0], **modes),
                    lambda: fxp_op(left[1](), right[1](), out[1], **modes))
        addend_fmt, addend, addend_text = sampler.operand()
        subtract = sampler.rng.random() < 0.5
        product = left[0]() * right[0]()
        total = product - addend[0]() if subtract else product + addend[0]()
        if not in_domain(left_fmt, right_fmt, product.fmt, addend_fmt, total.fmt, out[0],
                         requantized=[(total.fmt, out[0])]):
            continue
        return (f"mult_add({left_text}, {right_text}, {addend_text}, subtract={subtract} -> "
                f"{width},{binpnt},{signed}, {modes})",
                lambda: exact.mult_add(left[0](), right[0](), addend[0](), out[0],
                                       subtract=subtract, **modes),
                lambda: fxp.mult_add(left[1](), right[1](), addend[1](), out[1],
                                     subtract=subtract, **modes))


def outcome(call) -> str:
    try:
        return quietly(call).bits
    except (ValueError, OverflowError) as exc:
        return f"raises {type(exc).__name__}"


class FxpmathCrossCheckTest(unittest.TestCase):

    def test_seeded_sample_inside_the_domain(self) -> None:
        sampler = Sampler(SEED)
        disagreements = []
        for _ in range(SAMPLES):
            text, exact_call, fxp_call = draw(sampler)
            ours, theirs = outcome(exact_call), outcome(fxp_call)
            if ours != theirs:
                disagreements.append(f"{text}: exact {ours}, fxpmath {theirs}")
        self.assertEqual(disagreements, [],
                         f"{len(disagreements)} of {SAMPLES} operations inside the domain "
                         f"disagree with fxpmath; the first: {disagreements[:3]}")

    def pinned(self, formats, exact_raw: int, fxpmath_raw: int, ours, theirs) -> None:
        self.assertFalse(in_domain(*formats),
                         "this pinned disagreement lies inside the stated domain")
        self.assertEqual(ours.raw_signed, exact_raw)
        self.assertEqual(quietly(lambda: theirs.raw_signed), fxpmath_raw)

    def test_pinned_54_4_boundary(self) -> None:
        # fxpmath reads the 54-bit raw value through a float64 and loses it
        # entirely; the exact model keeps it, and narrows it exactly.
        source, target = both_formats(54, 4, False), both_formats(54, 2, False)
        ones = "1" * 54
        self.pinned((source[0], target[0]), 4503599627370495, 0,
                    exact.quantize(exact.bits(ones, source[0]), target[0]),
                    quietly(lambda: fxp.quantize(fxp.bits(ones, source[1]), target[1])))

    def q1_31_pair(self, a: int, b: int, rounding: str, exact_raw: int, fxpmath_raw: int) -> None:
        q = both_formats(32, 31, True)
        ours = exact.mul(exact.raw(a, q[0]), exact.raw(b, q[0]), q[0], rounding=rounding)
        theirs = quietly(lambda: fxp.mul(fxp.raw(a, q[1]), fxp.raw(b, q[1]), q[1], rounding=rounding))
        grown = exact.raw(a, q[0]) * exact.raw(b, q[0])
        self.pinned((q[0], grown.fmt, q[0]), exact_raw, fxpmath_raw, ours, theirs)

    def test_pinned_q1_31_trunc_pair(self) -> None:
        self.q1_31_pair(1501030296, 226166666, "trunc", 158084098, 158084099)

    def test_pinned_q1_31_round_pair(self) -> None:
        self.q1_31_pair(1073754169, 2122434021, "round", 1061229211, 1061229212)

    def test_pinned_signed_one_bit(self) -> None:
        one_bit = both_formats(1, 0, True)
        self.assertFalse(in_domain(one_bit[0]),
                         "this pinned disagreement lies inside the stated domain")
        self.assertEqual(exact.bits("1", one_bit[0]).raw_signed, -1)
        with self.assertRaisesRegex(TypeError, "exceptions must derive from BaseException"):
            quietly(lambda: fxp.bits("1", one_bit[1]))

    def test_pinned_large_binary_point(self) -> None:
        inside, inside_legacy = both_formats(8, 1023, False)
        outside, outside_legacy = both_formats(8, 1024, False)
        self.assertTrue(in_domain(inside))
        self.assertEqual(exact.raw(1, inside).raw_signed, 1)
        self.assertEqual(quietly(lambda: fxp.raw(1, inside_legacy)).raw_signed, 1)
        self.assertFalse(in_domain(outside),
                         "this pinned disagreement lies inside the stated domain")
        self.assertEqual(exact.raw(1, outside).raw_signed, 1)
        with self.assertRaises(OverflowError):
            quietly(lambda: fxp.raw(1, outside_legacy))

    def test_fxp_objects_are_rejected(self) -> None:
        value = fxp.Fxp(1)
        fmt = exact.FiFormat(8, 0)
        for constructor in (exact.fi, exact.raw, exact.bits):
            with self.subTest(constructor=constructor), self.assertRaises(ValueError):
                constructor(value, fmt)


if __name__ == "__main__":
    unittest.main()
