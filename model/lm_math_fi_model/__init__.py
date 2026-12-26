# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 LogiMentor

"""Exact fixed-point reference model for lm_math_fi.

The public API uses the same format vocabulary as the VHDL library:
``width`` is the total number of bits, ``binpnt`` is the number of
fractional bits, and ``signed`` selects two's-complement interpretation.

Every value is held as an exact Python integer, its raw value, together with
its format. Conversion, rescaling, rounding and overflow are integer and
rational arithmetic with no floating-point step, so results are exact at any
width:

* an ``int``, a bit string, a raw value and a based literal are exact;
* a ``float`` is taken as the exact value of the double it holds;
* a ``fractions.Fraction`` and a ``decimal.Decimal`` are taken exactly;
* a decimal string is the exact rational number it spells, so ``"0.1"`` is
  one tenth, not the double nearest to it;
* a string is ASCII: any other character in it raises ``ValueError``;
* a binary literal with a point has at most ``binpnt`` digits after it;
* a non-finite input (infinity or NaN, as a float, a Decimal or a string)
  raises ``OverflowError``; nothing else depends on a 64-bit range.

The rounding and overflow keys and the formats that ``+``, ``-`` and ``*``
grow into are those of the 0.1.0 model, which wrapped fxpmath 0.4.10, except
that a difference is always signed: one of unsigned values can be negative.
The model imports nothing outside the standard library.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Context, Decimal, InvalidOperation
from fractions import Fraction
import math
import re
import numbers
from operator import index
from typing import Any


# Friendly rounding keys -> canonical method names. The names are fxpmath's,
# kept so that the keys and their meaning are unchanged from 0.1.0.
ROUNDING_MAP = {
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

OVERFLOW_MAP = {
    "wrap": "wrap",
    "saturate": "saturate",
}

_MAX_DECIMAL_POWER = 1_000_000
_NONFINITE_STRINGS = {"inf", "infinity", "nan"}


@dataclass(frozen=True)
class FiFormat:
    """A format. ``width`` and ``binpnt`` are integers, a NumPy integer scalar
    or any other object with ``__index__`` included, and are held as ``int``;
    ``signed`` is a ``bool``. Anything else raises ``TypeError``."""

    width: int
    binpnt: int
    signed: bool = True

    def __post_init__(self) -> None:
        for name in ("width", "binpnt"):
            object.__setattr__(self, name, _format_integer(name, getattr(self, name)))
        _require_bool("signed", self.signed)
        if self.width <= 0:
            raise ValueError("width must be positive")
        if self.binpnt < 0:
            raise ValueError("binpnt must be non-negative")


@dataclass(frozen=True)
class FiValue:
    """A raw value and its format. ``raw_signed`` is the value in the format's
    natural form: two's complement for a signed format, non-negative for an
    unsigned one. The number represented is ``raw_signed / 2**fmt.binpnt``."""

    raw_signed: int
    fmt: FiFormat

    def __post_init__(self) -> None:
        if not isinstance(self.raw_signed, int) or isinstance(self.raw_signed, bool):
            raise TypeError("raw_signed must be an int")
        low, high = _low(self.fmt), _high(self.fmt)
        if not low <= self.raw_signed <= high:
            raise ValueError(f"raw value {self.raw_signed} is outside the format [{low}, {high}]")

    @classmethod
    def from_value(
        cls,
        value: Any,
        fmt: FiFormat,
        *,
        rounding: str = "trunc_bits",
        overflow: str = "wrap",
    ) -> "FiValue":
        method = _map_rounding(rounding)
        mode = _map_overflow(overflow)
        if isinstance(value, FiValue):
            return value.quantize(fmt, rounding=rounding, overflow=overflow)
        exact = _exact_value(value, fmt)
        scaled = exact * (1 << fmt.binpnt)
        return cls(_store(_round(scaled.numerator, scaled.denominator, method), fmt, mode), fmt)

    @classmethod
    def from_bits(cls, bits: str, fmt: FiFormat) -> "FiValue":
        if not isinstance(bits, str):
            raise ValueError("bits must be a bit string")
        clean_bits = bits.replace("_", "")
        if len(clean_bits) != fmt.width:
            raise ValueError("bit string length does not match format width")
        if any(bit not in "01" for bit in clean_bits):
            raise ValueError("bit string must contain only 0 or 1")
        return cls.from_value("0b" + clean_bits, fmt)

    @classmethod
    def from_raw(cls, raw_value: int, fmt: FiFormat) -> "FiValue":
        if _is_boolean(raw_value):
            raise ValueError("raw value must be an integer")
        try:
            raw_value = index(raw_value)
        except TypeError as exc:
            raise ValueError("raw value must be an integer") from exc
        mask = (1 << fmt.width) - 1
        return cls.from_bits(format(raw_value & mask, f"0{fmt.width}b"), fmt)

    @property
    def bits(self) -> str:
        return format(self.raw_unsigned, f"0{self.fmt.width}b")

    @property
    def raw_unsigned(self) -> int:
        return self.raw_signed & ((1 << self.fmt.width) - 1)

    def to_float(self) -> float:
        """The value as the nearest double, ties to even."""
        return float(Fraction(self.raw_signed, 1 << self.fmt.binpnt))

    def quantize(
        self,
        fmt: FiFormat,
        *,
        rounding: str = "trunc_bits",
        overflow: str = "wrap",
    ) -> "FiValue":
        method = _map_rounding(rounding)
        mode = _map_overflow(overflow)
        delta = fmt.binpnt - self.fmt.binpnt
        if delta >= 0:
            candidate = self.raw_signed << delta
        else:
            candidate = _round(self.raw_signed, 1 << -delta, method)
        return FiValue(_store(candidate, fmt, mode), fmt)

    # The full-precision operators return the exact result in a format grown to
    # hold it. A difference is always signed, because one of unsigned values can
    # be negative; every other format is sized as 0.1.0 sized it.
    def __add__(self, other: "FiValue") -> "FiValue":
        return _combine(self, other, subtract=False)

    def __sub__(self, other: "FiValue") -> "FiValue":
        return _combine(self, other, subtract=True)

    def __mul__(self, other: "FiValue") -> "FiValue":
        signed = self.fmt.signed or other.fmt.signed
        both_signed = self.fmt.signed and other.fmt.signed
        binpnt = self.fmt.binpnt + other.fmt.binpnt
        int_bits = _int_bits(self.fmt) + _int_bits(other.fmt) + (1 if both_signed else 0)
        grown = FiFormat(int_bits + binpnt + (1 if signed else 0), binpnt, signed)
        return FiValue(_store(self.raw_signed * other.raw_signed, grown, "wrap"), grown)


def fi(
    value: Any,
    fmt: FiFormat,
    *,
    rounding: str = "trunc_bits",
    overflow: str = "wrap",
) -> FiValue:
    return FiValue.from_value(value, fmt, rounding=rounding, overflow=overflow)


def bits(bits_value: str, fmt: FiFormat) -> FiValue:
    return FiValue.from_bits(bits_value, fmt)


def raw(raw_value: int, fmt: FiFormat) -> FiValue:
    return FiValue.from_raw(raw_value, fmt)


def quantize(
    value: FiValue,
    fmt: FiFormat,
    *,
    rounding: str = "trunc_bits",
    overflow: str = "wrap",
) -> FiValue:
    return value.quantize(fmt, rounding=rounding, overflow=overflow)


def add(
    left: FiValue,
    right: FiValue,
    fmt: FiFormat,
    *,
    rounding: str = "trunc_bits",
    overflow: str = "wrap",
) -> FiValue:
    return (left + right).quantize(fmt, rounding=rounding, overflow=overflow)


def sub(
    left: FiValue,
    right: FiValue,
    fmt: FiFormat,
    *,
    rounding: str = "trunc_bits",
    overflow: str = "wrap",
) -> FiValue:
    return (left - right).quantize(fmt, rounding=rounding, overflow=overflow)


def mul(
    left: FiValue,
    right: FiValue,
    fmt: FiFormat,
    *,
    rounding: str = "trunc_bits",
    overflow: str = "wrap",
) -> FiValue:
    return (left * right).quantize(fmt, rounding=rounding, overflow=overflow)


def mult_add(
    left: FiValue,
    right: FiValue,
    addend: FiValue,
    fmt: FiFormat,
    *,
    subtract: bool = False,
    rounding: str = "trunc_bits",
    overflow: str = "wrap",
) -> FiValue:
    _require_bool("subtract", subtract)
    product = left * right
    result = product - addend if subtract else product + addend
    return result.quantize(fmt, rounding=rounding, overflow=overflow)


# ---------------------------------------------------------------------------
# Formats, rounding and overflow
# ---------------------------------------------------------------------------

def _format_integer(name: str, value: Any) -> int:
    if _is_boolean(value):
        raise TypeError(f"{name} must be an integer, not a boolean")
    try:
        return index(value)
    except TypeError as exc:
        raise TypeError(f"{name} must be an integer, not {type(value).__name__}") from exc


def _require_bool(name: str, value: Any) -> None:
    # A truthy value would otherwise pass for True, the string "false" included.
    # The type is named, not the value, whose repr() can itself fail.
    if type(value) is not bool:
        raise TypeError(f"{name} must be a bool, not {type(value)}")


def _low(fmt: FiFormat) -> int:
    """The smallest raw value the format holds."""
    return -(1 << (fmt.width - 1)) if fmt.signed else 0


def _high(fmt: FiFormat) -> int:
    """The largest raw value the format holds."""
    return (1 << (fmt.width - 1)) - 1 if fmt.signed else (1 << fmt.width) - 1


def _int_bits(fmt: FiFormat) -> int:
    """Integer bits, not counting a sign bit; negative when the binary point
    lies above the width."""
    return fmt.width - fmt.binpnt - (1 if fmt.signed else 0)


def _round(num: int, den: int, method: str) -> int:
    """num / den, den > 0, rounded to an integer by a canonical method."""
    floor, rest = divmod(num, den)
    if rest == 0:
        return floor
    negative = num < 0
    if method in ("bit_trunc", "floor"):
        return floor
    if method == "ceil":
        return floor + 1
    if method in ("trunc", "fix"):
        return floor + 1 if negative else floor
    # The nearest-integer methods: compare the remainder with half a unit, then
    # break a tie by the method's rule.
    if 2 * rest < den:
        return floor
    if 2 * rest > den:
        return floor + 1
    if method == "nearest_even":
        return floor if floor % 2 == 0 else floor + 1
    if method == "nearest_posinf":
        return floor + 1
    if method == "nearest_neginf":
        return floor
    if method == "nearest_zero":
        return floor + 1 if negative else floor
    if method == "nearest_away":
        return floor if negative else floor + 1
    raise ValueError(f"<{method}> rounding method not valid")


def _store(candidate: int, fmt: FiFormat, mode: str) -> int:
    """Fit an integer into the format: clamp it, or keep its low width bits."""
    if mode == "saturate":
        return min(max(candidate, _low(fmt)), _high(fmt))
    wrapped = candidate & ((1 << fmt.width) - 1)
    if fmt.signed and wrapped >> (fmt.width - 1):
        wrapped -= 1 << fmt.width
    return wrapped


def _combine(left: FiValue, right: FiValue, *, subtract: bool) -> FiValue:
    signed = left.fmt.signed or right.fmt.signed or subtract
    binpnt = max(left.fmt.binpnt, right.fmt.binpnt)
    int_bits = max(_int_bits(left.fmt), _int_bits(right.fmt)) + 1
    grown = FiFormat(int_bits + binpnt + (1 if signed else 0), binpnt, signed)
    a = left.raw_signed << (binpnt - left.fmt.binpnt)
    b = right.raw_signed << (binpnt - right.fmt.binpnt)
    return FiValue(_store(a - b if subtract else a + b, grown, "wrap"), grown)


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------

def _exact_value(value: Any, fmt: FiFormat) -> Fraction:
    """The exact number an input denotes in the given format."""
    if _is_boolean(value):
        raise ValueError(f"Not supported input type: {type(value)}")
    if isinstance(value, str):
        return _parse_string(value, fmt)
    if isinstance(value, Fraction):
        return value
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise OverflowError(f"non-finite input {value!r} has no fixed-point value")
        return Fraction(value)
    try:
        integer = index(value)
    except TypeError as exc:
        if not isinstance(value, numbers.Real):
            raise ValueError(f"Not supported input type: {type(value)}") from exc
    else:
        return Fraction(integer)

    # A float, or a NumPy floating scalar of any width, longdouble included, is
    # the exact ratio it holds; converting it to float first would round a
    # longdouble wider than a double.
    as_ratio = getattr(value, "as_integer_ratio", None)
    if as_ratio is not None:
        try:
            numerator, denominator = as_ratio()
        except (OverflowError, ValueError) as exc:
            raise OverflowError(f"non-finite input {value!r} has no fixed-point value") from exc
        return Fraction(int(numerator), int(denominator))
    converted = float(value)
    if not math.isfinite(converted):
        raise OverflowError(f"non-finite input {value!r} has no fixed-point value")
    return Fraction(converted)


def _is_boolean(value: Any) -> bool:
    # Boolean scalars in older NumPy versions also provide __index__.
    return isinstance(value, bool) or getattr(getattr(value, "dtype", None), "kind", None) == "b"


def _parse_string(text: str, fmt: FiFormat) -> Fraction:
    """A string, once the whitespace around it is removed, is a binary or
    hexadecimal literal when 'b' or 'x' ('h' counts as 'x') is among its first
    two characters; otherwise it is a decimal literal. Only ASCII is read:
    str.strip(), int() and float() would also take the whitespace and the
    decimal digits of every other script."""
    if not text.isascii():
        raise ValueError(f"literal {text!r} has a character that is not ASCII")
    text = text.strip()
    name = text.lower()
    if name[:1] in ("+", "-"):
        name = name[1:]
    if name in _NONFINITE_STRINGS:
        raise OverflowError(f"non-finite input {text!r} has no fixed-point value")
    literal = text.replace("h", "x")
    if "b" in literal[:2]:
        literal = _without_binary_underscores(literal)
        if "." in literal or fmt.binpnt > 0:
            return _binary_fraction(literal, fmt)
        return Fraction(_binary_integer(literal, fmt.signed, fmt.width))
    if "x" in literal[:2]:
        integer = _hex_integer(literal, fmt.signed, fmt.width)
        return Fraction(integer, 1 << fmt.binpnt)
    if "." in literal or fmt.binpnt > 0:
        return _decimal_fraction(literal)
    return Fraction(int(literal))


_BINARY_UNDERSCORE = re.compile(r"(?<=[01b])_(?=[01])")


def _without_binary_underscores(literal: str) -> str:
    """A binary literal without its underscores, which are not digits. As in
    Python, an underscore must stand between two digits, or right after the
    prefix before a digit, as in "0b_1" or "0b1111_1111"; any other raises
    ValueError. 0.1.0 counted underscores as digits, so they took up bits of
    the width and were copied by sign extension."""
    if "_" in _BINARY_UNDERSCORE.sub("", literal):
        raise ValueError(f"binary literal {literal!r} has an underscore that is not between digits")
    return literal.replace("_", "")


def _binary_integer(literal: str, signed: bool, width: int) -> int:
    """A binary literal as an integer of the given width. A literal shorter
    than the width is extended with its first digit when signed and with zeros
    when unsigned; a longer one is rejected. A leading '-' negates the result.
    The literal has no underscores left: _parse_string removes them first."""
    digits = literal.replace("0b", "b", 1).replace("b", "", 1).replace(" ", "").replace("+", "")
    if not digits:
        raise ValueError(f"binary literal {literal!r} has no digits")
    if "j" in digits:
        raise ValueError(f"binary literal {literal!r} is complex, which is not supported")
    sign = -1 if digits[0] == "-" else 1
    digits = digits.replace("-", "")
    if not digits:
        raise ValueError(f"binary literal {literal!r} has no digits")
    if digits[0] not in "01":
        raise ValueError(f"binary literal {literal!r} must start with 0 or 1")
    if len(digits) < width:
        digits = (digits[0] if signed else "0") * (width - len(digits)) + digits
    elif len(digits) > width:
        raise ValueError(f"binary val has more bits ({len(digits)}) than word ({width})!")
    if signed:
        value = int(digits[1:] or "0", 2)
        if digits[0] == "1":
            value -= 1 << (width - 1)
    else:
        value = int(digits, 2)
    return sign * value


def _binary_fraction(literal: str, fmt: FiFormat) -> Fraction:
    """A binary literal with a binary point, or read into a format with
    fractional bits: its digits, the fractional part padded with zeros to
    binpnt digits, are the raw value of the format. A fraction with more digits
    than that is rejected, zeros included. A second point is not a digit, and
    _binary_integer rejects it."""
    whole, point, fraction = literal.partition(".")
    if point:
        digits = sum(character in "01" for character in fraction)
        if digits > fmt.binpnt:
            raise ValueError(f"binary literal {literal!r} has {digits} fractional digits, "
                             f"more than the format's {fmt.binpnt}")
        # The padding would otherwise give a literal without digits some.
        if not digits and not any(character in "01" for character in whole.replace("0b", "b", 1)):
            raise ValueError(f"binary literal {literal!r} has no digits")
        fraction += "0" * (fmt.binpnt - len(fraction))
    literal = whole + fraction
    return Fraction(_binary_integer(literal, fmt.signed, fmt.width), 1 << fmt.binpnt)


def _hex_integer(literal: str, signed: bool, width: int) -> int:
    """A hexadecimal literal is zero-extended to the width, then read as a
    binary literal of that width."""
    body = bin(int(literal.replace("0x", ""), 16))
    if len(body[2:]) < width:
        body = "0b" + "0" * (width - len(body[2:])) + body[2:]
    return _binary_integer(body, signed, width)


def _decimal_fraction(literal: str) -> Fraction:
    """A decimal literal in Python's float() grammar, as the exact rational
    number it spells. The bound on its exponent applies to the literal as it is
    written, the exponent less the number of digits after the point. Trailing
    zeros are digits like any other and are not removed first: "10e1000000" is
    within the bound and "1e1000001", the same number, is not."""
    float(literal)  # the grammar: raises ValueError on anything float() rejects
    text = literal.replace("_", "").lower()
    mantissa, marker, _ = text.partition("e")
    context = Context(traps=[InvalidOperation])
    try:
        if marker and Decimal(mantissa, context=context).is_zero():
            return Fraction(0)
        value = Decimal(text, context=context)
    except InvalidOperation as exc:
        raise ValueError("decimal exponent is outside the supported range") from exc
    if value.is_zero():
        return Fraction(0)
    # Fraction construction materializes a power of ten for this exponent.
    if abs(value.as_tuple().exponent) > _MAX_DECIMAL_POWER:
        raise ValueError("decimal exponent is outside the supported range")
    return Fraction(value)


def _map_rounding(rounding: str) -> str:
    try:
        return ROUNDING_MAP[rounding]
    except KeyError as exc:
        allowed = ", ".join(sorted(ROUNDING_MAP))
        raise ValueError(f"unsupported rounding mode {rounding!r}; expected one of: {allowed}") from exc


def _map_overflow(overflow: str) -> str:
    try:
        return OVERFLOW_MAP[overflow]
    except KeyError as exc:
        allowed = ", ".join(sorted(OVERFLOW_MAP))
        raise ValueError(f"unsupported overflow mode {overflow!r}; expected one of: {allowed}") from exc
