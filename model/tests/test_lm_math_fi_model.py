# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 LogiMentor

from __future__ import annotations

from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
import pathlib
import subprocess
import sys
from types import SimpleNamespace
import unittest

from lm_math_fi_model import FiFormat, FiValue, add, bits, fi, mul, mult_add, quantize, raw, sub

MODEL_DIR = pathlib.Path(__file__).resolve().parents[1]
Q1_31 = FiFormat(32, 31, True)


class FiModelTest(unittest.TestCase):
    def test_bits_and_raw_values(self) -> None:
        fmt = FiFormat(width=5, binpnt=2, signed=True)
        value = bits("10111", fmt)

        self.assertEqual(value.bits, "10111")
        self.assertEqual(value.raw_signed, -9)
        self.assertEqual(value.raw_unsigned, 23)
        self.assertEqual(value.to_float(), -2.25)

    def test_trunc_uses_bit_truncation(self) -> None:
        source = bits("10111", FiFormat(width=5, binpnt=2, signed=True))
        result = quantize(source, FiFormat(width=5, binpnt=1, signed=True), rounding="trunc_bits")

        self.assertEqual(result.bits, "11011")
        self.assertEqual(result.to_float(), -2.5)

    def test_truncate_toward_zero(self) -> None:
        source = bits("10111", FiFormat(width=5, binpnt=2, signed=True))
        result = quantize(source, FiFormat(width=5, binpnt=1, signed=True), rounding="trunc_zero")

        self.assertEqual(result.bits, "11100")
        self.assertEqual(result.to_float(), -2.0)

    def test_signed_round_half_even(self) -> None:
        out_fmt = FiFormat(width=5, binpnt=1, signed=True)

        self.assertEqual(quantize(bits("10111", FiFormat(5, 2, True)), out_fmt, rounding="round").bits, "11100")
        self.assertEqual(quantize(bits("10101", FiFormat(5, 2, True)), out_fmt, rounding="round").bits, "11010")

    def test_rounding_tie_modes(self) -> None:
        out_fmt = FiFormat(width=5, binpnt=1, signed=True)
        pos = bits("01001", FiFormat(5, 2, True))
        neg = bits("10111", FiFormat(5, 2, True))

        self.assertEqual(quantize(pos, out_fmt, rounding="floor").bits, "00100")
        self.assertEqual(quantize(neg, out_fmt, rounding="ceil").bits, "11100")
        self.assertEqual(quantize(pos, out_fmt, rounding="round_pos_inf").bits, "00101")
        self.assertEqual(quantize(neg, out_fmt, rounding="round_pos_inf").bits, "11100")
        self.assertEqual(quantize(pos, out_fmt, rounding="round_neg_inf").bits, "00100")
        self.assertEqual(quantize(neg, out_fmt, rounding="round_neg_inf").bits, "11011")
        self.assertEqual(quantize(pos, out_fmt, rounding="round_zero").bits, "00100")
        self.assertEqual(quantize(neg, out_fmt, rounding="round_zero").bits, "11100")
        self.assertEqual(quantize(pos, out_fmt, rounding="round_away").bits, "00101")
        self.assertEqual(quantize(neg, out_fmt, rounding="round_away").bits, "11011")
        self.assertEqual(quantize(pos, out_fmt, rounding="round_inf").bits, "00101")
        self.assertEqual(quantize(neg, out_fmt, rounding="round_inf").bits, "11011")

    def test_unsigned_sub_wraps_modulo_the_output_width(self) -> None:
        left = bits("0001", FiFormat(4, 0, False))
        right = bits("0011", FiFormat(4, 0, False))

        self.assertEqual(sub(left, right, FiFormat(5, 0, False)).bits, "11110")
        self.assertEqual(sub(left, right, FiFormat(8, 0, False)).bits, "11111110")
        self.assertEqual(sub(raw(0, left.fmt), raw(1, left.fmt), FiFormat(8, 0, False)).raw_unsigned, 255)

    def test_unsigned_sub_below_zero_saturates_to_zero(self) -> None:
        u4 = FiFormat(4, 0, False)
        out = FiFormat(8, 0, False)

        self.assertEqual(sub(raw(1, u4), raw(3, u4), out, overflow="saturate").raw_unsigned, 0)
        self.assertEqual(mult_add(raw(0, u4), raw(0, u4), raw(1, u4), out,
                                  subtract=True, overflow="saturate").raw_unsigned, 0)
        self.assertEqual(mult_add(raw(0, u4), raw(0, u4), raw(1, u4), FiFormat(20, 0, False),
                                  subtract=True).raw_unsigned, (1 << 20) - 1)

    def test_difference_of_unsigned_values_is_signed_and_exact(self) -> None:
        difference = raw(0, FiFormat(4, 1, False)) - raw(15, FiFormat(4, 1, False))

        self.assertEqual(difference.fmt, FiFormat(6, 1, True))
        self.assertEqual(difference.raw_signed, -15)
        self.assertEqual((raw(15, FiFormat(4, 1, False)) + raw(15, FiFormat(4, 1, False))).fmt,
                         FiFormat(5, 1, False))

    def test_unsigned_to_signed_saturation(self) -> None:
        result = quantize(bits("1111", FiFormat(4, 0, False)), FiFormat(4, 0, True), overflow="saturate")

        self.assertEqual(result.bits, "0111")

    def test_unsigned_to_signed_widening_keeps_magnitude(self) -> None:
        result = quantize(bits("1111", FiFormat(4, 0, False)), FiFormat(5, 0, True), overflow="wrap")

        self.assertEqual(result.bits, "01111")

    def test_add_and_mul_match_rtl_vectors(self) -> None:
        self.assertEqual(add(raw(3, FiFormat(4, 1, False)), raw(5, FiFormat(4, 1, False)), FiFormat(5, 1, False)).bits, "01000")
        self.assertEqual(mul(raw(-3, FiFormat(4, 0, True)), raw(15, FiFormat(4, 0, False)), FiFormat(8, 0, True)).bits, "11010011")

    def test_fractional_mult_add_round_half_even(self) -> None:
        result = mult_add(
            fi(1.5, FiFormat(4, 2, False)),
            fi(0.75, FiFormat(4, 2, False)),
            fi(0.25, FiFormat(6, 2, False)),
            FiFormat(6, 2, False),
            rounding="round",
        )

        self.assertEqual(result.bits, "000110")


class ExactModelTest(unittest.TestCase):
    """Results that float64 arithmetic gets wrong, and the inputs the exact
    model treats differently from 0.1.0."""

    def test_q1_31_product_truncated_exactly(self) -> None:
        # The product lies about 7.5e-9 LSB below an integer boundary; a
        # float64 product rounds it onto the boundary, one LSB high.
        result = mul(raw(1501030296, Q1_31), raw(226166666, Q1_31), Q1_31, rounding="trunc")

        self.assertEqual(result.raw_signed, 158084098)

    def test_q1_31_product_rounded_exactly(self) -> None:
        # The product lies about 1.4e-9 LSB below the half; a float64 product
        # lands on the half and rounds up, one LSB high.
        result = mul(raw(1073754169, Q1_31), raw(2122434021, Q1_31), Q1_31, rounding="round")

        self.assertEqual(result.raw_signed, 1061229211)

    def test_54_bit_value_kept_and_narrowed_exactly(self) -> None:
        source = bits("1" * 54, FiFormat(54, 4, False))
        result = quantize(source, FiFormat(54, 2, False))

        self.assertEqual(source.raw_unsigned, (1 << 54) - 1)
        self.assertEqual(result.raw_signed, 4503599627370495)

    def test_decimal_strings_are_exact_rationals(self) -> None:
        self.assertEqual(fi("0.1", FiFormat(64, 60, True), rounding="round").raw_signed,
                         115292150460684698)
        self.assertEqual(fi("0.50000000000000001", FiFormat(8, 0, True), rounding="round").raw_signed, 1)
        self.assertEqual(fi("0.99999999999999999", FiFormat(8, 0, False), rounding="floor").raw_signed, 0)

    def test_decimal_exponent_range(self) -> None:
        for fmt in (FiFormat(8, 0), FiFormat(8, 2)):
            for exponent in ("9223372036854775808", "-9223372036854775808", "10000000", "-10000000"):
                with self.subTest(fmt=fmt, exponent=exponent), localcontext() as context:
                    context.traps[InvalidOperation] = False
                    self.assertEqual(fi("0.0e" + exponent, fmt).raw_signed, 0)
                    self.assertEqual(fi("-0.00E" + exponent, fmt).raw_signed, 0)
                    with self.assertRaisesRegex(ValueError, "decimal exponent"):
                        fi("1.0e" + exponent, fmt)

    def test_float_is_the_exact_value_of_the_double(self) -> None:
        fmt = FiFormat(64, 60, True)

        self.assertEqual(fi(0.1, fmt, rounding="round").raw_signed, round(Fraction(0.1) * 2**60))
        self.assertNotEqual(fi(0.1, fmt, rounding="round"), fi("0.1", fmt, rounding="round"))

    def test_fraction_and_decimal_inputs_are_exact(self) -> None:
        fmt = FiFormat(16, 15, True)

        self.assertEqual(fi(Fraction(1, 3), fmt, rounding="round").raw_signed, 10923)
        self.assertEqual(fi(Decimal("0.1"), FiFormat(64, 60, True), rounding="round"),
                         fi("0.1", FiFormat(64, 60, True), rounding="round"))

    def test_values_beyond_64_bits_are_values(self) -> None:
        self.assertEqual(fi(2**64, FiFormat(32, 0, True)).raw_signed, 0)
        self.assertEqual(fi(2**60 + 1, FiFormat(32, 4, True)).raw_signed, 16)
        self.assertEqual(fi(2**60 + 1, FiFormat(32, 4, True), overflow="saturate").raw_signed, 2**31 - 1)
        wide = FiFormat(70, 0, False)
        self.assertEqual(add(raw(2**69, wide), raw(2**69 + 5, wide), FiFormat(32, 0, False)).raw_signed, 5)

    def test_decimal_exponent_bound_is_one_million(self) -> None:
        # The bound applies to the literal as written, the exponent less the
        # digits after the point: "0.5e-1000000" is 5 times 10**-1000001.
        # Trailing zeros are not removed first, so "10e1000000" is within the
        # bound and "1e1000001", the same number, is not.
        fmt = FiFormat(8, 2, True)
        self.assertEqual(fi("1e-1000000", fmt, rounding="ceil").raw_signed, 1)
        for literal in ("7e1000000", "10e1000000", "5.0e1000001"):
            self.assertEqual(fi(literal, fmt, overflow="saturate").raw_signed, 127)
        for literal in ("1e-1000001", "1e1000001", "5e1000001", "0.5e-1000000", "10e-1000001"):
            with self.subTest(literal=literal), self.assertRaisesRegex(ValueError, "decimal exponent"):
                fi(literal, fmt)

    def test_non_finite_inputs_raise_overflow_error(self) -> None:
        for fmt in (FiFormat(8, 0), FiFormat(8, 2)):
            for value in (float("inf"), float("-inf"), float("nan"), Decimal("NaN"),
                          "inf", "-InF", "+INF", " +Infinity ", "nan", "+NaN", "-nAn"):
                with self.subTest(value=value, fmt=fmt), self.assertRaises(OverflowError):
                    fi(value, fmt)

    def test_signed_one_bit_values(self) -> None:
        self.assertEqual(bits("1", FiFormat(1, 0, True)).raw_signed, -1)
        self.assertEqual(bits("0", FiFormat(1, 1, True)).raw_signed, 0)
        self.assertEqual(raw(1, FiFormat(1, 1, True)).to_float(), -0.5)

    def test_literal_grammar_is_unchanged(self) -> None:
        self.assertEqual(fi("0b1", FiFormat(4, 0, True)).raw_signed, -1)
        self.assertEqual(fi("0xF", FiFormat(4, 0, True)).raw_signed, -1)
        self.assertEqual(fi("0xf", FiFormat(8, 4, True)).raw_signed, 15)
        self.assertEqual(fi("0b11", FiFormat(4, 2, True)).raw_signed, -1)
        self.assertEqual(fi("0b1.01", FiFormat(8, 2, False)).raw_signed, 5)
        self.assertEqual(fi("1E1", FiFormat(8, 1, True)).raw_signed, 20)
        self.assertEqual(fi(" 1_0.5 ", FiFormat(8, 1, True)).raw_signed, 21)
        for literal, fmt in (("1e3", FiFormat(16, 0, True)), ("3/4", FiFormat(8, 2, True)),
                             ("0x1.8", FiFormat(8, 1, False)),
                             ("0b11111", FiFormat(4, 0, False)), ("+-inf", FiFormat(8, 2))):
            with self.subTest(literal=literal), self.assertRaises(ValueError):
                fi(literal, fmt)

    def test_a_short_binary_fraction_is_padded_with_zeros(self) -> None:
        cases = (("0b1.1", 1, 3), ("0b1.1", 2, 6), ("0b1.1", 3, 12), ("0b1.", 0, 1), ("0b1.", 3, 8),
                 ("0b.1", 3, 4), ("b1.01", 3, 10), ("0b1.0_1", 3, 10))
        self.assertEqual([(literal, binpnt, fi(literal, FiFormat(8, binpnt, False)).raw_signed)
                          for literal, binpnt, _ in cases], list(cases))
        self.assertEqual(fi("0b1.1", FiFormat(16, 12, False)).to_float(), 1.5)
        self.assertEqual(fi("0b1.1", FiFormat(8, 4, True)).to_float(), -0.5)

    def raw_values(self, cases) -> list[tuple[str, int, int]]:
        """The literals, with their binary point and raw value, that are read."""
        read = []
        for literal, binpnt in cases:
            try:
                read.append((literal, binpnt, fi(literal, FiFormat(8, binpnt, False)).raw_signed))
            except ValueError:
                pass
        return read

    def test_excess_fractional_digits_are_rejected(self) -> None:
        # 0.1.0 read them as if the point were not there: "0b1.01" had raw value
        # 5 at binary points 0, 1 and 2.
        self.assertEqual(self.raw_values((("0b1.01", 1), ("0b1.01", 0), ("0b1.10", 1), ("0b1.0", 0),
                                          ("0b1.011", 2), ("0b1.0_1", 1), ("0b.1", 0))), [])

    def test_a_binary_point_needs_a_digit(self) -> None:
        self.assertEqual(self.raw_values([(literal, binpnt) for literal in ("0b.", "b.")
                                          for binpnt in range(4)]), [])

    def test_a_second_binary_point_is_rejected(self) -> None:
        self.assertEqual(self.raw_values([(literal, binpnt) for literal in ("0b1.0.1", "0b1..", "0b..", "0b..1")
                                          for binpnt in range(4)]), [])

    def test_whitespace_and_signs_after_the_binary_prefix_are_rejected(self) -> None:
        # 0.1.0 skipped a space or a '+' and took any '-' for a sign.
        inside = ("0b1 0", "0b1 .1", "0b1.0 1", "0b 1", "b 1", "0b1\t0", "0b1\n0", "0b1\x1c0",
                  "0b-1", "0b+1", "b-1", "0b1-0", "0b1+", "0b1 -", "-b-1", "0b1.-1")
        self.assertEqual(self.raw_values([(literal, binpnt) for literal in inside for binpnt in range(4)]), [])
        with self.assertRaises(ValueError):
            fi("0b1010 1010", FiFormat(8, 0, False))
        # Nor is a second prefix read, which 0.1.0 skipped too.
        self.assertEqual(self.read_in_some_format(("0b10b1", "0b0b1", "b0b1", "0bb1", "0b1.0b1", "0b10B1")), [])

    def read_in_some_format(self, literals) -> list[str]:
        """The literals that any narrow format reads, whatever their value."""
        read = []
        for literal in literals:
            for fmt in (FiFormat(width, binpnt, signed) for width in range(1, 10)
                        for binpnt in (0, 3) for signed in (True, False)):
                try:
                    fi(literal, fmt)
                except ValueError:
                    continue
                read.append(literal)
                break
        return read

    def test_a_based_literal_starts_with_its_prefix(self) -> None:
        # 0.1.0 took a sign before a binary 'b' for a sign, and a digit or a point
        # there for part of the value.
        before = ("1b01", "1b", "1b1", "-b01", "+b01", ".b01", "-b1.1", ".b", "2b1", "bb1", "xb1",
                  "-0b1", "+0b1", "-0x1", "-x1", "+h1", "1x1", ".x1", "x1", "h1")
        self.assertEqual(self.read_in_some_format(before), [])
        for literal in ("0b101", "b101", "0x5", "0h5", " b101\n"):
            with self.subTest(literal=literal):
                self.assertEqual(fi(literal, FiFormat(8, 0, False)).raw_signed, 5)

    def test_only_digits_follow_the_hexadecimal_prefix(self) -> None:
        # int() reads whitespace, a sign and a second prefix, and so did 0.1.0.
        inside = ("0x f", "0x+f", "0x-f", "0x0x1", "0x\tf", "0xf f", "0xf+", "0x0h1", "0h0x1", "0h0h1",
                  "0x0X1", "0x\x1cf", "0x.f", "0x")
        self.assertEqual(self.read_in_some_format(inside), [])
        # 'b' is a hexadecimal digit, and whitespace around the literal is removed.
        self.assertEqual(fi("0x0b1", FiFormat(8, 0, False)).raw_signed, 177)
        self.assertEqual(fi("0x0b1", FiFormat(8, 0, True)).raw_signed, -79)
        self.assertEqual(fi(" 0hF_f ", FiFormat(8, 0, True)).raw_signed, -1)

    def test_a_binary_literal_is_checked_before_it_is_padded(self) -> None:
        # No string holds 2**64 zeros: padding first raised OverflowError.
        for literal in ("0b1..", "0b1.0.1", "0b1.", "0b11.0"):
            with self.subTest(literal=literal), self.assertRaises(ValueError):
                fi(literal, FiFormat(8, 2**64, False))

    def test_whitespace_around_a_literal_is_removed_first(self) -> None:
        # 0.1.0 looked for the prefix before removing the whitespace, so
        # " 0b1 " went to the decimal parser, and "0b1\n" counted the newline
        # as a digit: -65 in a signed 8-bit format.
        for literal, fmt, expected in ((" 0b1 ", FiFormat(8, 0, True), -1),
                                       (" 0b1 ", FiFormat(8, 0, False), 1),
                                       ("0b1\n", FiFormat(8, 0, True), -1),
                                       ("\t0b1.1\r\n", FiFormat(8, 1, False), 3),
                                       ("  0xF ", FiFormat(8, 0, True), 15),
                                       ("\v0hF\f", FiFormat(8, 4, False), 15),
                                       (" 12 ", FiFormat(8, 0, True), 12),
                                       ("\x1c1.5\x1f", FiFormat(8, 1, True), 3)):
            with self.subTest(literal=literal, fmt=fmt):
                self.assertEqual(fi(literal, fmt).raw_signed, expected)
        for literal in ("", "  ", " 0b "):
            with self.subTest(literal=literal), self.assertRaises(ValueError):
                fi(literal, FiFormat(8, 0, True))

    def test_a_literal_is_ascii(self) -> None:
        # str.strip(), int() and float() read the whitespace and the decimal
        # digits of every script, and so did 0.1.0.
        digits = ("\u0661\u0662", "\uff11\uff10", "\U0001d7d7", "0b1\u0660", "0b1\U0001d7ce",
                  "0b\U0001d7cf", "0x\u0661f", "0x\U0001d7cff", "1.\U0001d7d3", "1.0e\U0001d7cf", "1\u00b2")
        prefixes = ("\U0001d7ceb1", "\U0001d7cex1", "\uff10b1", "0\uff421", "0\uff581")
        signs = ("\u22121", "\uff0b1", "0b\u22121", "1.0e\u22121")
        spaces = ("\u00a01", "1\u2003", "1\x85", "\ufeff1", "\u00a00b1", "0x\u00a0f", "\u3000 0xf")
        words = ("inf\u00a0", "\uff49nf", "nan\u2003", "\ud835")
        for literal in digits + prefixes + signs + spaces + words:
            for fmt in (FiFormat(8, 0, True), FiFormat(8, 3, False)):
                with self.subTest(literal=ascii(literal), fmt=fmt), self.assertRaisesRegex(ValueError, "not ASCII"):
                    fi(literal, fmt)
        for literal, width in (("1\u0660", 2), ("1\U0001d7ce", 2), ("1\U0001d7ce", 3), ("\u00a01", 1)):
            with self.subTest(bits=ascii(literal), width=width), self.assertRaises(ValueError):
                bits(literal, FiFormat(width, 0, False))

    def test_underscore_after_the_binary_prefix(self) -> None:
        # One underscore may follow the binary prefix, as 0.1.0 and Python's
        # int(..., 0) accept. 0.1.0 accepted none after a hexadecimal prefix.
        self.assertEqual(fi("0b_1", FiFormat(8, 0, False)).raw_signed, 1)
        self.assertEqual(fi("b_1", FiFormat(8, 0, False)).raw_signed, 1)
        self.assertEqual(fi("0b_1", FiFormat(1, 0, False)).raw_signed, 1)
        self.assertEqual(fi("0b_101", FiFormat(5, 0, True)).raw_signed, -3)
        self.assertEqual(fi("0b_1.1", FiFormat(8, 1, False)).raw_signed, 3)
        for literal, fmt in (("0b__1", FiFormat(8, 0, False)), ("0b_", FiFormat(8, 0, False)),
                             ("0b_-1", FiFormat(8, 0, True)), ("0x_f", FiFormat(8, 0, False)),
                             ("0h_f", FiFormat(8, 0, False))):
            with self.subTest(literal=literal), self.assertRaises(ValueError):
                fi(literal, fmt)

    def test_underscores_between_binary_digits_are_not_bits(self) -> None:
        # 0.1.0 counted each underscore as a digit: "0b1_0" sign-extended to
        # 10111110 (-66) and "0b1111_1111" was nine digits for eight bits.
        cases = (("0b1_0", FiFormat(8, 0, True), -2), ("0b1_0", FiFormat(8, 0, False), 2),
                 ("0b1111_1111", FiFormat(8, 0, False), 255),
                 ("0b1111_1111", FiFormat(8, 0, True), -1),
                 ("0b0111_1111", FiFormat(8, 0, True), 127),
                 ("0b1_0.1", FiFormat(8, 1, True), -3), ("0b1.0_1", FiFormat(8, 3, False), 10))
        for literal, fmt, expected in cases:
            with self.subTest(literal=literal, fmt=fmt):
                self.assertEqual(fi(literal, fmt).raw_signed, expected)
        for literal in ("0b1__0", "0b10_", "0b1_.0", "0b1._0", "0b-_1"):
            with self.subTest(literal=literal), self.assertRaises(ValueError):
                fi(literal, FiFormat(8, 1, True))

    def test_underscores_between_hexadecimal_digits_are_not_bits(self) -> None:
        cases = (("0xF_F", FiFormat(8, 0, True), -1), ("0xF_F", FiFormat(8, 0, False), 255),
                 ("0x7_F", FiFormat(8, 0, True), 127), ("0x1_0", FiFormat(5, 0, False), 16),
                 ("0xFF_FF", FiFormat(16, 0, False), 65535), ("0hF_F", FiFormat(8, 0, True), -1))
        for literal, fmt, expected in cases:
            with self.subTest(literal=literal, fmt=fmt):
                self.assertEqual(fi(literal, fmt).raw_signed, expected)
        for literal in ("0x1__f", "0xf_", "0x_f"):
            with self.subTest(literal=literal), self.assertRaises(ValueError):
                fi(literal, FiFormat(8, 0, False))

    def test_invalid_based_digits(self) -> None:
        for literal, fmt in (("0b2", FiFormat(1, 0)), ("0b2", FiFormat(8, 0)),
                             ("0b2", FiFormat(8, 2, False)), ("0b12", FiFormat(8, 0)),
                             ("0b1.2", FiFormat(8, 2)), ("0b1b", FiFormat(8, 0)),
                             ("0b21", FiFormat(2, 0)),
                             ("0xG", FiFormat(8, 0))):
            with self.subTest(literal=literal, fmt=fmt), self.assertRaises(ValueError):
                fi(literal, fmt)

    def test_unsupported_inputs_are_rejected(self) -> None:
        for value in ("0b", "0b1j", "0b-", "b-", 1j, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                fi(value, FiFormat(4, 0, False))

    def test_bool_is_rejected_by_all_constructors(self) -> None:
        for constructor in (fi, raw, bits):
            for value in (False, True):
                with self.subTest(constructor=constructor, value=value), self.assertRaises(ValueError):
                    constructor(value, FiFormat(4, 0, False))

    def accepted(self, build, values) -> list[str]:
        """The values, as text, that build() does not reject for their type. A
        ValueError is a rejection of what the value stands for, not of its type."""
        taken = []
        for value in values:
            try:
                build(value)
            except TypeError:
                continue
            except ValueError:
                pass
            taken.append(repr(value))
        return taken

    def accepted_in_format(self, values) -> dict[str, list[str]]:
        return {"width": self.accepted(lambda value: FiFormat(value, 0), values),
                "binpnt": self.accepted(lambda value: FiFormat(8, value), values)}

    def accepted_kinds(self, kinds) -> dict[str, list[str]]:
        """The kinds of which a format field takes any value: what a failure
        says then does not depend on how a NumPy version prints its scalars."""
        taken = {kind: self.accepted_in_format(values) for kind, values in kinds.items()}
        return {field: [kind for kind in kinds if taken[kind][field]] for field in ("width", "binpnt")}

    def test_format_width_and_binpnt_are_not_booleans(self) -> None:
        # Older NumPy versions give their boolean scalars an __index__, so there
        # only the check for a boolean rejects them. The class stands in for one
        # whatever version is installed, if any.
        class IndexableNumpyBool:
            dtype = SimpleNamespace(kind="b")

            def __index__(self):
                return 1

        numpy_booleans = [IndexableNumpyBool()]
        try:
            from numpy import bool_
            numpy_booleans.append(bool_(True))
        except ModuleNotFoundError:
            pass
        self.assertEqual(self.accepted_kinds({"bool": (True, False), "NumPy bool": numpy_booleans}),
                         {"width": [], "binpnt": []})

    def test_format_width_and_binpnt_are_integers(self) -> None:
        values = (8.5, 8.0, "8", None, Fraction(8), Decimal(8), (8,))
        self.assertEqual(self.accepted_in_format(values), {"width": [], "binpnt": []})
        for width, binpnt in ((0, 0), (-1, 0), (8, -1)):
            with self.subTest(width=width, binpnt=binpnt), self.assertRaises(ValueError):
                FiFormat(width, binpnt)

    def test_format_signed_is_a_bool(self) -> None:
        self.assertEqual(self.accepted(lambda value: FiFormat(8, 0, value), (0, 1, "false", "", None, 1.0, [])), [])

    def test_a_rejected_flag_is_named_by_its_type(self) -> None:
        # The repr() of an int this long raises ValueError, and one of a class of
        # the caller's can raise anything. An object can also claim to be a bool.
        class Posing:
            __class__ = bool

            def __repr__(self):
                raise RuntimeError("repr() was called")

        one = raw(1, FiFormat(4, 0, False))
        flags = {"signed": lambda value: FiFormat(8, 0, value),
                 "subtract": lambda value: mult_add(one, one, one, FiFormat(8, 0), subtract=value)}
        misnamed = []
        for flag, build in flags.items():
            for value, name in ((10**4300, "int"), (Posing(), "Posing"), ("false", "str")):
                try:
                    build(value)
                    message = "accepted"
                except (TypeError, ValueError, RuntimeError) as exc:
                    message = str(exc)
                if not (message.startswith(f"{flag} must be a bool, not <class '") and message.endswith(f"{name}'>")):
                    misnamed.append(f"{flag} {name}")
        self.assertEqual(misnamed, [])

    def test_mult_add_subtract_is_a_bool(self) -> None:
        one = raw(1, FiFormat(4, 0, False))
        fmt = FiFormat(8, 0, False)
        self.assertEqual(self.accepted(lambda value: mult_add(one, one, one, fmt, subtract=value),
                                       (0, 1, "false", "", None)), [])
        self.assertEqual(mult_add(one, one, one, fmt, subtract=True).raw_signed, 0)
        self.assertEqual(mult_add(one, one, one, fmt, subtract=False).raw_signed, 2)

    def test_format_takes_numpy_integers_and_no_other_numpy_scalar(self) -> None:
        try:
            import numpy as np
        except ModuleNotFoundError:
            self.skipTest("numpy is not installed")
        self.assertEqual(self.accepted_kinds({"NumPy float64": (np.float64(8.0),)}), {"width": [], "binpnt": []})
        self.assertEqual(len(self.accepted(lambda signed: FiFormat(8, 0, signed), (np.bool_(True),))), 0)
        for kind in (np.int8, np.uint8, np.int64, np.uint64):
            fmt = FiFormat(kind(8), kind(3))
            self.assertEqual(fmt, FiFormat(8, 3))
            self.assertIs(type(fmt.width), int)
            self.assertIs(type(fmt.binpnt), int)

    def test_integer_index_protocol(self) -> None:
        class IndexOnly:
            def __index__(self):
                return 2**64 + 1

        fmt = FiFormat(66, 0, False)
        self.assertEqual(fi(IndexOnly(), fmt).raw_signed, 2**64 + 1)
        self.assertEqual(raw(IndexOnly(), fmt).raw_signed, 2**64 + 1)

    def test_numpy_scalars_when_available(self) -> None:
        try:
            import numpy as np
        except ModuleNotFoundError:
            self.skipTest("numpy is not installed")
        fractional = FiFormat(32, 27, False)
        self.assertEqual(fi(np.float32(0.1), fractional).raw_signed, 13421773)
        self.assertNotEqual(fi(np.float32(0.1), fractional), fi("0.1", fractional))
        integer = FiFormat(65, 0, False)
        for constructor in (fi, raw):
            self.assertEqual(constructor(np.uint64(2**63 + 1), integer).raw_signed, 2**63 + 1)
            self.assertEqual(constructor(np.int64(-7), FiFormat(8, 0)).raw_signed, -7)
        for constructor in (fi, raw, bits):
            with self.assertRaises(ValueError):
                constructor(np.bool_(True), integer)
        with self.assertRaises(OverflowError):
            fi(np.float32("inf"), fractional)

    def test_numpy_floating_scalars_are_exact(self) -> None:
        try:
            import numpy as np
        except ModuleNotFoundError:
            self.skipTest("numpy is not installed")
        # 0.1 and 1 + 2**-60 in each type; the latter is exact only in a
        # longdouble wider than a double. A wide format holds every one of them
        # without rounding, so the raw value is the exact ratio, scaled.
        fmt = FiFormat(160, 150, False)
        for kind in (np.float16, np.float32, np.float64, np.longdouble):
            for value in (kind(0.1), kind(1) + kind(2) ** -60):
                numerator, denominator = value.as_integer_ratio()
                with self.subTest(kind=kind.__name__, value=repr(value)):
                    self.assertEqual(fi(value, fmt).raw_signed * denominator,
                                     numerator * 2**150)
            for name in ("inf", "-inf", "nan"):
                with self.subTest(kind=kind.__name__, value=name), self.assertRaises(OverflowError):
                    fi(kind(name), fmt)

    def test_value_holds_only_its_raw_integer_and_format(self) -> None:
        value = fi(1.25, FiFormat(6, 2, True))

        self.assertEqual(value, FiValue(5, FiFormat(6, 2, True)))
        self.assertFalse(hasattr(value, "value"))
        with self.assertRaises(ValueError):
            FiValue(32, FiFormat(6, 2, True))

    def test_model_imports_only_the_standard_library(self) -> None:
        probe = ("import sys; sys.path.insert(0, sys.argv[1]); import lm_math_fi_model; "
                 "print(sorted(m for m in ('fxpmath', 'numpy') if m in sys.modules))")
        result = subprocess.run([sys.executable, "-B", "-c", probe, str(MODEL_DIR)],
                                capture_output=True, text=True, check=True)

        self.assertEqual(result.stdout.strip(), "[]")


if __name__ == "__main__":
    unittest.main()
