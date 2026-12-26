# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 LogiMentor

"""The exact model against fxpmath, inside the cross-check's sampling domain.

fxpmath==0.4.10, which the 0.1.0 model wrapped, converts through float64. These
tests do not characterise where fxpmath is exact. They compare the model with
fxpmath, driven as 0.1.0 drove it by the Fxpmath class below, on a seeded sample
drawn from the cross-check's sampling domain, a deliberately conservative subset
of the operations on which fxpmath is expected to agree:

* every format involved - the operands, the format an operation grows into,
  and the output - is at most SAMPLING_DOMAIN_WIDTH bits wide, has a binary
  point of at most SAMPLING_DOMAIN_BINPNT, and is not a signed one-bit
  format;
* every requantization that gains fractional bits stays within
  SAMPLING_DOMAIN_WIDTH bits too: its source width plus the fractional bits
  it gains is at most SAMPLING_DOMAIN_WIDTH;
* a float input is exactly representable in the format it is read into: it
  is finite, a multiple of 2**-binpnt, and within the format's range, so
  reading it never rounds or overflows. Rounding is exercised by the
  requantizations of quantize, add, sub, mul and mult_add instead;
* an int input is read into a format whose binary point is at most
  INT_INPUT_BINPNT, and its value scaled by 2**binpnt is below 2**63 in
  magnitude;
* every input is a Python int or float, a bit string or a raw value; no
  NumPy input is drawn, since the model's own tests cover NumPy scalars, and
  no string literal is read by fi, so the literal grammar, underscores
  included, lies outside.

The sampler draws one format in five with a binary point between 900 and
HIGHEST_BINPNT_DRAWN, across SAMPLING_DOMAIN_BINPNT, so the binary-point
bounds are exercised.

Inside the sampling domain the seeded sample must agree bit for bit. Outside
it, known disagreements are pinned, each required to lie outside the
sampling domain: the all-ones 54/4 value narrowed to 54/2, the two
Q1.31 x Q1.31 -> Q1.31 pairs whose product is 64 bits wide, a signed one-bit
value, a raw value at binary point 1024, the float just above -0.5 rounded
to an integer by nearest_neginf and nearest_away, NumPy's uint64 0 read at
binary point 63, which disagrees with NumPy 2 only, and the binary literal
"0b1_0" in a signed 8-bit format.

fxpmath is required. scripts/run_python_model_tests.py fails when it is not
installed, unless it is given --without-fxpmath, in which case this module is
not run at all.
"""

from __future__ import annotations

import contextlib
from fractions import Fraction
import io
import math
import random
import unittest
import warnings

from fxpmath import Fxp

import lm_math_fi_model as exact
from lm_math_fi_model import FiFormat

# The widest format, in bits, inside the sampling domain.
SAMPLING_DOMAIN_WIDTH = 53
# fxpmath constructs 2.0**binpnt. The highest finite power of two is 2**1023.
SAMPLING_DOMAIN_BINPNT = 1023
# The largest binary point an int input may be read into: fxpmath scales an
# int by 2**binpnt in a signed 64-bit integer.
INT_INPUT_BINPNT = 62

SEED = 0x1F2E3D4C5B6A7988
SAMPLES = 4000
WIDEST_DRAWN = 64
HIGHEST_BINPNT_DRAWN = 1100
ROUNDINGS = sorted(exact.ROUNDING_MAP)
OVERFLOWS = sorted(exact.OVERFLOW_MAP)


def representable(value: float, fmt) -> bool:
    """Whether a float is exactly a value of the format: finite, a multiple of
    2**-binpnt, and within the format's range."""
    if not math.isfinite(value):
        return False
    scaled = Fraction(value) * 2**fmt.binpnt
    low = -(1 << (fmt.width - 1)) if fmt.signed else 0
    high = (1 << (fmt.width - 1)) - 1 if fmt.signed else (1 << fmt.width) - 1
    return scaled.denominator == 1 and low <= scaled <= high


def in_sampling_domain(*formats, requantized=(), inputs=()) -> bool:
    """Whether the formats, the (source, destination) requantizations and the
    (value, format) inputs all lie inside the cross-check's sampling domain."""
    for value, fmt in inputs:
        if type(value) is float:
            if not representable(value, fmt):
                return False
        elif type(value) is int:
            if fmt.binpnt > INT_INPUT_BINPNT or abs(value) * 2**fmt.binpnt >= 2**63:
                return False
        else:
            return False
    if any(f.width > SAMPLING_DOMAIN_WIDTH or f.binpnt > SAMPLING_DOMAIN_BINPNT
           or (f.signed and f.width == 1) for f in formats):
        return False
    return all(source.width + max(0, target.binpnt - source.binpnt) <= SAMPLING_DOMAIN_WIDTH
               for source, target in requantized)


def quietly(call):
    """fxpmath warns, and prints, on some conversions; neither is a result."""
    with warnings.catch_warnings(), contextlib.redirect_stdout(io.StringIO()):
        warnings.simplefilter("ignore")
        return call()


# fxpmath's name for each rounding key. Written out rather than taken from the
# model's own map, so that a fault in that map is a disagreement.
FXPMATH_ROUNDING = {
    "trunc_bits": "bit_trunc",
    "trunc": "bit_trunc",
    "bit_trunc": "bit_trunc",
    "trunc_zero": "trunc",
    "fix": "fix",
    "round": "nearest_even",
    "round_even": "nearest_even",
    "nearest_even": "nearest_even",
    "round_pos_inf": "nearest_posinf",
    "nearest_posinf": "nearest_posinf",
    "round_neg_inf": "nearest_neginf",
    "nearest_neginf": "nearest_neginf",
    "round_zero": "nearest_zero",
    "nearest_zero": "nearest_zero",
    "round_away": "nearest_away",
    "nearest_away": "nearest_away",
    "round_inf": "nearest_away",
    "floor": "floor",
    "ceil": "ceil",
}


class Fxpmath:
    """A value held by fxpmath, built and combined as the 0.1.0 model did it: a
    raw value is read as a bit string, a bit string as a binary literal, and an
    operation's result, in the format fxpmath grows it to, is read again into
    the output format. The overflow keys are fxpmath's own names.

    One step is not 0.1.0's. fxpmath gives the difference of two unsigned values
    an unsigned format, where a negative one wraps; the model's is signed. So
    both operands are first read, exactly, into a signed format one bit wider,
    and fxpmath subtracts those."""

    def __init__(self, value: Fxp):
        self.value = value

    @property
    def bits(self) -> str:
        return self.value.bin(frac_dot=False).replace(".", "")

    @property
    def raw_signed(self) -> int:
        return int(self.value.val)

    @classmethod
    def fi(cls, value, fmt: FiFormat, *, rounding="trunc_bits", overflow="wrap") -> "Fxpmath":
        return cls(Fxp(value, signed=fmt.signed, n_word=fmt.width, n_frac=fmt.binpnt,
                       overflow=overflow, rounding=FXPMATH_ROUNDING[rounding]))

    @classmethod
    def bits_of(cls, pattern: str, fmt: FiFormat) -> "Fxpmath":
        return cls.fi("0b" + pattern, fmt)

    @classmethod
    def raw(cls, value: int, fmt: FiFormat) -> "Fxpmath":
        return cls.bits_of(format(value & ((1 << fmt.width) - 1), f"0{fmt.width}b"), fmt)

    def quantize(self, fmt: FiFormat, **modes) -> "Fxpmath":
        return self.fi(self.value, fmt, **modes)

    @staticmethod
    def difference(left: Fxp, right: Fxp) -> Fxp:
        if not left.signed and not right.signed:
            left, right = (Fxp(value, signed=True, n_word=value.n_word + 1, n_frac=value.n_frac)
                           for value in (left, right))
        return left - right

    def add(self, other: "Fxpmath", fmt: FiFormat, **modes) -> "Fxpmath":
        return self.fi(self.value + other.value, fmt, **modes)

    def sub(self, other: "Fxpmath", fmt: FiFormat, **modes) -> "Fxpmath":
        return self.fi(self.difference(self.value, other.value), fmt, **modes)

    def mul(self, other: "Fxpmath", fmt: FiFormat, **modes) -> "Fxpmath":
        return self.fi(self.value * other.value, fmt, **modes)

    def mult_add(self, right: "Fxpmath", addend: "Fxpmath", fmt: FiFormat, *, subtract=False,
                 **modes) -> "Fxpmath":
        product = self.value * right.value
        total = self.difference(product, addend.value) if subtract else product + addend.value
        return self.fi(total, fmt, **modes)


class Sampler:
    """Draws operations with random formats, modes and inputs. Formats are
    drawn up to WIDEST_DRAWN bits whatever the sampling domain, and an
    operation is kept only if it lies inside the sampling domain."""

    def __init__(self, seed: int):
        self.rng = random.Random(seed)

    def format(self):
        """A width up to WIDEST_DRAWN, and a binary point near the width or, one
        time in five, between 900 and HIGHEST_BINPNT_DRAWN, across the
        sampling domain's bound."""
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
        built until the operation is known to be inside the sampling domain."""
        width, binpnt, signed = self.format()
        fmt = FiFormat(width, binpnt, signed)
        if self.rng.random() < 0.5:
            pattern = self.pattern(width)
            return (fmt,
                    (lambda: exact.bits(pattern, fmt), lambda: Fxpmath.bits_of(pattern, fmt)),
                    f"bits('{pattern}', {width},{binpnt},{signed})")
        value = self.rng.randint(-(1 << width), (1 << width) - 1)
        return (fmt,
                (lambda: exact.raw(value, fmt), lambda: Fxpmath.raw(value, fmt)),
                f"raw({value}, {width},{binpnt},{signed})")

    def number(self, width: int, binpnt: int, signed: bool):
        """An int of about the format's magnitude, or a float that is exactly a
        value of the format: a raw value of the format times 2**-binpnt."""
        if self.rng.random() < 0.3:
            span = width - binpnt + 2
            return self.rng.randint(-(1 << max(span, 0)), 1 << max(span, 0))
        low = -(1 << (width - 1)) if signed else 0
        high = (1 << (width - 1)) - 1 if signed else (1 << width) - 1
        return math.ldexp(self.rng.randint(low, high), -binpnt)


def draw(sampler: Sampler):
    """One operation in the sampling domain: (description, exact result,
    fxpmath result)."""
    while True:
        kind = sampler.rng.choice(("fi", "fi", "quantize", "add", "sub", "mul", "mult_add"))
        width, binpnt, signed = sampler.format()
        out = FiFormat(width, binpnt, signed)
        modes = sampler.modes()
        if kind == "fi":
            value = sampler.number(width, binpnt, signed)
            if not in_sampling_domain(out, inputs=[(value, out)]):
                continue
            return (f"fi({value!r}, {width},{binpnt},{signed}, {modes})",
                    lambda: exact.fi(value, out, **modes),
                    lambda: Fxpmath.fi(value, out, **modes))
        left_fmt, left, left_text = sampler.operand()
        if kind == "quantize":
            if not in_sampling_domain(left_fmt, out, requantized=[(left_fmt, out)]):
                continue
            return (f"quantize({left_text} -> {width},{binpnt},{signed}, {modes})",
                    lambda: exact.quantize(left[0](), out, **modes),
                    lambda: left[1]().quantize(out, **modes))
        right_fmt, right, right_text = sampler.operand()
        if kind in ("add", "sub", "mul"):
            operator = {"add": "__add__", "sub": "__sub__", "mul": "__mul__"}[kind]
            grown = getattr(left[0](), operator)(right[0]())
            if not in_sampling_domain(left_fmt, right_fmt, grown.fmt, out,
                                      requantized=[(grown.fmt, out)]):
                continue
            exact_op, fxp_op = getattr(exact, kind), getattr(Fxpmath, kind)
            return (f"{kind}({left_text}, {right_text} -> {width},{binpnt},{signed}, {modes})",
                    lambda: exact_op(left[0](), right[0](), out, **modes),
                    lambda: fxp_op(left[1](), right[1](), out, **modes))
        addend_fmt, addend, addend_text = sampler.operand()
        subtract = sampler.rng.random() < 0.5
        product = left[0]() * right[0]()
        total = product - addend[0]() if subtract else product + addend[0]()
        if not in_sampling_domain(left_fmt, right_fmt, product.fmt, addend_fmt, total.fmt, out,
                                  requantized=[(total.fmt, out)]):
            continue
        return (f"mult_add({left_text}, {right_text}, {addend_text}, subtract={subtract} -> "
                f"{width},{binpnt},{signed}, {modes})",
                lambda: exact.mult_add(left[0](), right[0](), addend[0](), out,
                                       subtract=subtract, **modes),
                lambda: left[1]().mult_add(right[1](), addend[1](), out,
                                           subtract=subtract, **modes))


def outcome(call) -> str:
    try:
        return quietly(call).bits
    except (ValueError, OverflowError) as exc:
        return f"raises {type(exc).__name__}"


class FxpmathCrossCheckTest(unittest.TestCase):

    def test_seeded_sample_inside_the_sampling_domain(self) -> None:
        sampler = Sampler(SEED)
        disagreements = []
        for _ in range(SAMPLES):
            text, exact_call, fxp_call = draw(sampler)
            ours, theirs = outcome(exact_call), outcome(fxp_call)
            if ours != theirs:
                disagreements.append(f"{text}: exact {ours}, fxpmath {theirs}")
        self.assertEqual(disagreements, [],
                         f"{len(disagreements)} of {SAMPLES} operations inside the sampling domain "
                         f"disagree with fxpmath; the first: {disagreements[:3]}")

    def pinned(self, formats, exact_raw: int, fxpmath_raw: int, ours, theirs) -> None:
        self.assertFalse(in_sampling_domain(*formats),
                         "this pinned disagreement lies inside the sampling domain")
        self.assertEqual(ours.raw_signed, exact_raw)
        self.assertEqual(quietly(lambda: theirs.raw_signed), fxpmath_raw)

    def test_pinned_54_4_boundary(self) -> None:
        # fxpmath reads the 54-bit raw value through a float64 and loses it
        # entirely; the exact model keeps it, and narrows it exactly.
        source, target = FiFormat(54, 4, False), FiFormat(54, 2, False)
        ones = "1" * 54
        self.pinned((source, target), 4503599627370495, 0,
                    exact.quantize(exact.bits(ones, source), target),
                    quietly(lambda: Fxpmath.bits_of(ones, source).quantize(target)))

    def q1_31_pair(self, a: int, b: int, rounding: str, exact_raw: int, fxpmath_raw: int) -> None:
        q = FiFormat(32, 31, True)
        ours = exact.mul(exact.raw(a, q), exact.raw(b, q), q, rounding=rounding)
        theirs = quietly(lambda: Fxpmath.raw(a, q).mul(Fxpmath.raw(b, q), q, rounding=rounding))
        grown = exact.raw(a, q) * exact.raw(b, q)
        self.pinned((q, grown.fmt, q), exact_raw, fxpmath_raw, ours, theirs)

    def test_pinned_q1_31_trunc_pair(self) -> None:
        self.q1_31_pair(1501030296, 226166666, "trunc", 158084098, 158084099)

    def test_pinned_q1_31_round_pair(self) -> None:
        self.q1_31_pair(1073754169, 2122434021, "round", 1061229211, 1061229212)

    def test_pinned_signed_one_bit(self) -> None:
        one_bit = FiFormat(1, 0, True)
        self.assertFalse(in_sampling_domain(one_bit),
                         "this pinned disagreement lies inside the sampling domain")
        self.assertEqual(exact.bits("1", one_bit).raw_signed, -1)
        with self.assertRaisesRegex(TypeError, "exceptions must derive from BaseException"):
            quietly(lambda: Fxpmath.bits_of("1", one_bit))

    def test_pinned_large_binary_point(self) -> None:
        inside, outside = FiFormat(8, 1023, False), FiFormat(8, 1024, False)
        self.assertTrue(in_sampling_domain(inside))
        self.assertEqual(exact.raw(1, inside).raw_signed, 1)
        self.assertEqual(quietly(lambda: Fxpmath.raw(1, inside)).raw_signed, 1)
        self.assertFalse(in_sampling_domain(outside),
                         "this pinned disagreement lies inside the sampling domain")
        self.assertEqual(exact.raw(1, outside).raw_signed, 1)
        with self.assertRaises(OverflowError):
            quietly(lambda: Fxpmath.raw(1, outside))

    def test_pinned_float_just_above_minus_half(self) -> None:
        # Not a value of the format, so outside the sampling domain. fxpmath
        # rounds it through float arithmetic as if it were the tie -0.5.
        value = math.nextafter(-0.5, 0.0)
        fmt = FiFormat(8, 0, True)
        self.assertFalse(in_sampling_domain(fmt, inputs=[(value, fmt)]),
                         "this pinned disagreement lies inside the sampling domain")
        for rounding in ("nearest_neginf", "nearest_away"):
            with self.subTest(rounding=rounding):
                self.assertEqual(exact.fi(value, fmt, rounding=rounding).raw_signed, 0)
                self.assertEqual(quietly(lambda: Fxpmath.fi(value, fmt, rounding=rounding)).raw_signed, -1)

    def test_pinned_numpy_uint64_at_binary_point_63(self) -> None:
        # A NumPy input, and an integer input above INT_INPUT_BINPNT: fxpmath
        # multiplies it by the Python integer 2**63. NumPy 2 converts that to the
        # signed 64-bit type of the value, which cannot hold it, even for 0.
        # NumPy 1 chose the type of the product from the values instead, so
        # there fxpmath gives 0, as the exact model does.
        import numpy

        value = numpy.uint64(0)
        fmt = FiFormat(8, 63, False)
        self.assertFalse(in_sampling_domain(fmt, inputs=[(value, fmt)]),
                         "this pinned disagreement lies inside the sampling domain")
        self.assertEqual(exact.fi(value, fmt).raw_signed, 0)
        if int(numpy.__version__.split(".")[0]) >= 2:
            with self.assertRaises(OverflowError):
                quietly(lambda: Fxpmath.fi(value, fmt))
        else:
            self.assertEqual(quietly(lambda: Fxpmath.fi(value, fmt)).raw_signed, 0)

    def test_pinned_underscore_between_binary_digits(self) -> None:
        # A string literal, outside the sampling domain. fxpmath counts the
        # underscore as a digit, which sign extension copies.
        fmt = FiFormat(8, 0, True)
        self.assertFalse(in_sampling_domain(fmt, inputs=[("0b1_0", fmt)]),
                         "this pinned disagreement lies inside the sampling domain")
        self.assertEqual(exact.fi("0b1_0", fmt).raw_signed, -2)
        self.assertEqual(quietly(lambda: Fxpmath.fi("0b1_0", fmt)).raw_signed, -66)

    def test_fxp_objects_are_rejected(self) -> None:
        value = Fxp(1)
        fmt = FiFormat(8, 0)
        for constructor in (exact.fi, exact.raw, exact.bits):
            with self.subTest(constructor=constructor), self.assertRaises(ValueError):
                constructor(value, fmt)


if __name__ == "__main__":
    unittest.main()
