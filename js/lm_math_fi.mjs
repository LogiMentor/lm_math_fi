// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 LogiMentor

/**
 * Exact fixed-point helpers for lm_math_fi: a zero-dependency ES module port of
 * the Python reference model in model/lm_math_fi_model.
 *
 * The public API mirrors the Python model: `width` is the total number of bits,
 * `binpnt` is the number of fractional bits, and `signed` selects
 * two's-complement interpretation. The same rounding keys and overflow keys are
 * accepted.
 *
 * Every value is held as an exact BigInt, its raw value, together with its
 * format. Conversion, rescaling, rounding and overflow are BigInt and rational
 * arithmetic with no floating-point step, so results are exact at any width:
 *
 *   - a BigInt, a bit string, a raw value and a based literal are exact;
 *   - a Number is taken as the exact value of the double it holds;
 *   - a decimal string is the exact rational number it spells, so "0.1" is one
 *     tenth, not the double nearest to it;
 *   - a string is ASCII: any other character in it throws a "parse_error";
 *   - a binary literal with a point has at most `binpnt` digits after it;
 *   - a non-finite input, as a Number (Infinity, -Infinity, NaN) or a string
 *     ("inf", "infinity", "nan", any case, either sign), throws a
 *     "domain_error"; nothing else does, and nothing depends on a 64-bit range.
 *
 * CHANGES AGAINST 0.1.0, which reproduced the float64 pipeline of
 * fxpmath==0.4.10. js/README.md lists each with examples:
 *   1. Bit strings and raw values with binpnt > 0 are exact above 2**53, and can
 *      be read at a binary point of 1024 or more.
 *   2. Based literals with a binary point, or read with binpnt > 0, likewise.
 *   3. Requantization that drops fractional bits is exact above 2**53, in
 *      quantize, add, sub, mul and mult_add.
 *   4. Integers and results beyond 64 bits are values under "wrap", where some
 *      threw a "domain_error". Only a non-finite input throws one now, and the
 *      strings "inf" and "nan" do too, where they threw a "parse_error".
 *   5. A decimal string is the exact rational number it spells, not the nearest
 *      double, at any size up to the bound on its exponent, beyond which it
 *      throws a "parse_error".
 *   6. A Number is rounded exactly, also one next to a tie, and every finite
 *      Number is a value at every binary point.
 *   7. Underscores in a binary literal are not bits.
 *   8. A signed one-bit value can be read from bits, a raw value or a literal.
 *   9. Literals follow the Python model where 0.1.0 differed: signs and spaces
 *      inside a based literal, a first digit outside the radix, a repeated prefix
 *      letter, and the set of whitespace removed, which is ASCII only.
 *  10. toFloat() is the exact value rounded to the nearest double in every format.
 *  11. Arguments are not coerced: raw() takes a BigInt, an integer Number or an
 *      integer string, bits() a string, a Number or a BigInt, a rounding or
 *      overflow mode is a string, and a FiValue is built only from a BigInt its
 *      format holds. Anything else throws a "config_error", and a string that is
 *      not an integer, or not a bit string, a "parse_error".
 *  12. A difference of unsigned values is signed: sub() returns it exact, in a
 *      signed format one bit wider, where 0.1.0 wrapped a negative one into an
 *      unsigned format. The functions sub and mult_add quantize that exact value,
 *      so saturation clamps a negative one to 0 and wrapping reduces it modulo
 *      2**width of the output.
 *  13. A binary literal with more than binpnt digits after its point throws a
 *      "parse_error", where 0.1.0 ignored the position of the point, and so does
 *      one with a point and no digit. A shorter fraction is padded with zeros, as
 *      before.
 *  14. A format's `signed` and mult_add's `subtract` are Booleans, or undefined for
 *      the default. Anything else throws a "config_error", where 0.1.0 took any
 *      truthy value, the string "false" included, for true.
 *
 * raw_signed / raw_unsigned return BigInt to preserve exactness for raws wider
 * than 53 bits. `bits` and `hex` are strings; `toFloat()` returns a Number.
 */

// Friendly rounding keys -> canonical method names. Mirror of ROUNDING_MAP in the
// Python model. The names are fxpmath's, kept so that the keys and their meaning
// are unchanged from 0.1.0.
const ROUNDING_MAP = {
  trunc_bits: "bit_trunc",
  trunc: "bit_trunc",
  bit_trunc: "bit_trunc",
  trunc_zero: "trunc",
  fix: "fix",
  round: "nearest_even",
  round_even: "nearest_even",
  nearest_even: "nearest_even",
  round_pos_inf: "nearest_posinf",
  nearest_posinf: "nearest_posinf",
  round_neg_inf: "nearest_neginf",
  nearest_neginf: "nearest_neginf",
  round_zero: "nearest_zero",
  nearest_zero: "nearest_zero",
  round_away: "nearest_away",
  nearest_away: "nearest_away",
  round_inf: "nearest_away",
  floor: "floor",
  ceil: "ceil",
};

const OVERFLOW_SET = new Set(["wrap", "saturate"]);

/**
 * Error thrown by this library, carrying a stable, machine-readable `category`
 * (also mirrored on `code`) so callers and the golden-vector replay can match it.
 * Categories:
 *   - "parse_error"  : a literal or digit string was rejected, where the Python
 *                      model raises ValueError.
 *   - "domain_error" : an input to fi is infinity or NaN, as a Number or as a
 *                      string, where the Python model raises OverflowError.
 *                      Nothing else throws it.
 *   - "config_error" : invalid API usage (unknown rounding or overflow mode, bad
 *                      format, unsupported input type, a FiValue built from a raw
 *                      value its format does not hold).
 */
export class FiError extends Error {
  constructor(message, category) {
    super(message);
    this.name = "FiError";
    this.category = category;
    this.code = category;
  }
}

// An array or an object with a toString() would otherwise pass for the key it
// converts to.
function _requireModeName(kind, mode) {
  if (typeof mode !== "string") {
    throw new FiError(`${kind} mode must be a string, not ${_typeName(mode)}`, "config_error");
  }
}

function _typeName(value) {
  if (value === null) return "null";
  return Array.isArray(value) ? "array" : typeof value;
}

// A truthy value would otherwise pass for true, the string "false" included.
function _requireBoolean(name, value) {
  if (typeof value !== "boolean") {
    throw new FiError(`${name} must be a Boolean, not ${_typeName(value)}`, "config_error");
  }
}

function _mapRounding(rounding) {
  _requireModeName("rounding", rounding);
  if (!Object.prototype.hasOwnProperty.call(ROUNDING_MAP, rounding)) {
    const allowed = Object.keys(ROUNDING_MAP).sort().join(", ");
    throw new FiError(`unsupported rounding mode '${rounding}'; expected one of: ${allowed}`, "config_error");
  }
  return ROUNDING_MAP[rounding];
}

function _mapOverflow(overflow) {
  _requireModeName("overflow", overflow);
  if (!OVERFLOW_SET.has(overflow)) {
    const allowed = Array.from(OVERFLOW_SET).sort().join(", ");
    throw new FiError(`unsupported overflow mode '${overflow}'; expected one of: ${allowed}`, "config_error");
  }
  return overflow;
}

/**
 * num / den, den > 0, rounded to an integer by a canonical method. All BigInt, so
 * a tie is a tie only when the remainder is exactly half of den.
 */
function _roundDiv(num, den, method) {
  let floor = num / den; // BigInt division truncates toward zero
  let rest = num % den;
  if (rest < 0n) {
    floor -= 1n;
    rest += den;
  }
  if (rest === 0n) return floor;
  const negative = num < 0n;
  switch (method) {
    case "bit_trunc":
    case "floor":
      return floor;
    case "ceil":
      return floor + 1n;
    case "trunc":
    case "fix":
      return negative ? floor + 1n : floor;
  }
  // The nearest-integer methods: compare the remainder with half a unit, then
  // break a tie by the method's rule.
  const twice = 2n * rest;
  if (twice < den) return floor;
  if (twice > den) return floor + 1n;
  switch (method) {
    case "nearest_even":
      return floor % 2n === 0n ? floor : floor + 1n;
    case "nearest_posinf":
      return floor + 1n;
    case "nearest_neginf":
      return floor;
    case "nearest_zero":
      return negative ? floor + 1n : floor;
    case "nearest_away":
      return negative ? floor : floor + 1n;
    default:
      throw new FiError(`<${method}> rounding method not valid`, "config_error");
  }
}

/**
 * Fit an integer into the format: clamp it, or keep its low `width` bits. Returns
 * the raw value in the format's natural form (signed two's-complement value for a
 * signed format, non-negative for an unsigned one). An integer the format holds is
 * returned as it is, so the width costs something only when the result is as wide.
 */
function _store(candidate, fmt, overflow) {
  if (_fits(candidate, fmt)) return candidate;
  const { width, signed } = fmt;
  if (overflow === "wrap") {
    return signed ? BigInt.asIntN(width, candidate) : BigInt.asUintN(width, candidate);
  }
  if (candidate < 0n && !signed) return 0n;
  // The largest raw value is all ones. It is built as such, not from 2**width,
  // which needs one bit more and may be a BigInt the engine cannot build.
  const high = BigInt.asUintN(signed ? width - 1 : width, -1n);
  return candidate < 0n ? ~high : high;
}

// Whether a format holds a raw value. Decided from the value's bit length, so
// that the cost follows the value and not the width: 2**width may be a BigInt
// the engine cannot build. A negative value needs the bits of its complement,
// -raw - 1, and a sign bit.
function _fits(raw, { width, signed }) {
  if (!signed) return raw >= 0n && _bitLength(raw) <= width;
  return _bitLength(raw < 0n ? ~raw : raw) <= width - 1;
}

function _checkFmt(width, binpnt) {
  if (!Number.isInteger(width) || width <= 0) {
    throw new FiError("width must be a positive integer", "config_error");
  }
  if (!Number.isInteger(binpnt) || binpnt < 0) {
    throw new FiError("binpnt must be a non-negative integer", "config_error");
  }
}

export class FiFormat {
  constructor(width, binpnt, signed = true) {
    _checkFmt(width, binpnt);
    _requireBoolean("signed", signed);
    this.width = width;
    this.binpnt = binpnt;
    this.signed = signed;
    Object.freeze(this);
  }
}

// Coerce a FiFormat-like argument (FiFormat instance or {width, binpnt, signed})
// into a FiFormat.
function _asFmt(fmt) {
  if (fmt instanceof FiFormat) return fmt;
  if (fmt && typeof fmt === "object" && "width" in fmt && "binpnt" in fmt) {
    return new FiFormat(fmt.width, fmt.binpnt, "signed" in fmt ? fmt.signed : true);
  }
  throw new FiError("format must be a FiFormat or {width, binpnt, signed}", "config_error");
}

export class FiValue {
  /**
   * @param {bigint} rawSigned Stored raw value in the format's natural form
   *   (signed two's-complement value for signed; non-negative for unsigned). It
   *   must lie in the format's range; raw() wraps a value that does not.
   * @param {FiFormat} fmt
   */
  constructor(rawSigned, fmt) {
    fmt = _asFmt(fmt);
    if (typeof rawSigned !== "bigint") {
      throw new FiError(`rawSigned must be a BigInt, not ${_typeName(rawSigned)}`, "config_error");
    }
    if (!_fits(rawSigned, fmt)) {
      const kind = fmt.signed ? "a signed" : "an unsigned";
      throw new FiError(`raw value ${rawSigned} is outside the range of ${kind} ${fmt.width}-bit format`, "config_error");
    }
    this._raw = rawSigned; // BigInt
    this.fmt = fmt;
    Object.freeze(this);
  }

  // ---- constructors -------------------------------------------------------

  static fromValue(value, fmt, { rounding = "trunc_bits", overflow = "wrap" } = {}) {
    fmt = _asFmt(fmt);
    const method = _mapRounding(rounding);
    const ovf = _mapOverflow(overflow);

    if (value instanceof FiValue) {
      return value.quantize(fmt, { rounding, overflow });
    }
    const { num, den } = _exactValue(value, fmt);
    const candidate = _roundDiv(num << BigInt(fmt.binpnt), den, method);
    return new FiValue(_store(candidate, fmt, ovf), fmt);
  }

  static fromBits(bitsStr, fmt) {
    fmt = _asFmt(fmt);
    const clean = _bitText(bitsStr).replace(/_/g, "");
    if (clean.length !== fmt.width) {
      throw new FiError("bit string length does not match format width", "parse_error");
    }
    if (!/^[01]+$/.test(clean)) {
      throw new FiError("bit string must contain only 0 or 1", "parse_error");
    }
    return new FiValue(_store(BigInt("0b" + clean), fmt, "wrap"), fmt);
  }

  static fromRaw(rawValue, fmt) {
    fmt = _asFmt(fmt);
    return new FiValue(_store(_rawInteger(rawValue), fmt, "wrap"), fmt);
  }

  // ---- accessors ----------------------------------------------------------

  get bits() {
    return this.raw_unsigned.toString(2).padStart(this.fmt.width, "0");
  }

  get raw_signed() {
    return this._raw;
  }

  get raw_unsigned() {
    return this._raw < 0n ? BigInt.asUintN(this.fmt.width, this._raw) : this._raw;
  }

  get hex() {
    const digits = Math.ceil(this.fmt.width / 4);
    return "0x" + this.raw_unsigned.toString(16).toUpperCase().padStart(digits, "0");
  }

  /**
   * The exact value rounded to the nearest double, ties to even. The result is an
   * infinity only when that rounding exceeds Number.MAX_VALUE: a value above it by
   * less than half a unit in its last place still gives Number.MAX_VALUE.
   */
  toFloat() {
    return _nearestDouble(this._raw, this.fmt.binpnt);
  }

  // ---- operations ---------------------------------------------------------

  quantize(fmt, { rounding = "trunc_bits", overflow = "wrap" } = {}) {
    fmt = _asFmt(fmt);
    const method = _mapRounding(rounding);
    const ovf = _mapOverflow(overflow);
    const delta = fmt.binpnt - this.fmt.binpnt;
    const candidate =
      delta >= 0
        ? this._raw << BigInt(delta)
        : _roundDiv(this._raw, 1n << BigInt(-delta), method);
    return new FiValue(_store(candidate, fmt, ovf), fmt);
  }

  // Full-precision add/sub. The result is exact, in a format sized as the Python
  // model sizes it:
  //   n_frac = max(a.n_frac, b.n_frac)
  //   n_int  = max(a.n_int, b.n_int) + 1
  //   signed = a.signed || b.signed, and always for a difference
  // A difference of unsigned values can be negative, so it is signed, where 0.1.0
  // wrapped it into an unsigned format; the rest is sized as 0.1.0 did.
  _combineAdd(other, subtract) {
    const nfrac = Math.max(this.fmt.binpnt, other.fmt.binpnt);
    const nint = Math.max(_nint(this.fmt), _nint(other.fmt)) + 1;
    const signed = this.fmt.signed || other.fmt.signed || subtract;
    const a = this._raw << BigInt(nfrac - this.fmt.binpnt);
    const b = other._raw << BigInt(nfrac - other.fmt.binpnt);
    const exact = subtract ? a - b : a + b;
    return _intermediate(exact, nint, nfrac, signed);
  }

  add(other) {
    return this._combineAdd(other, false);
  }

  sub(other) {
    return this._combineAdd(other, true);
  }

  // Full-precision multiply:
  //   n_frac = a.n_frac + b.n_frac
  //   n_int  = a.n_int + b.n_int + (a.signed && b.signed ? 1 : 0)
  //   signed = a.signed || b.signed
  mul(other) {
    const nfrac = this.fmt.binpnt + other.fmt.binpnt;
    const nint = _nint(this.fmt) + _nint(other.fmt) + (this.fmt.signed && other.fmt.signed ? 1 : 0);
    const signed = this.fmt.signed || other.fmt.signed;
    const exact = this._raw * other._raw;
    return _intermediate(exact, nint, nfrac, signed);
  }
}

// Integer bits of a format, not counting a sign bit; negative when the binary
// point lies above the width.
function _nint(fmt) {
  return fmt.width - fmt.binpnt - (fmt.signed ? 1 : 0);
}

// Build an intermediate (un-quantized) FiValue in the grown result format
// (n_int, n_frac, signed), which always holds the exact value.
function _intermediate(exact, nint, nfrac, signed) {
  const fmt = new FiFormat(nint + nfrac + (signed ? 1 : 0), nfrac, signed);
  return new FiValue(_store(exact, fmt, "wrap"), fmt);
}

// ---- doubles --------------------------------------------------------------

const _F64 = new DataView(new ArrayBuffer(8));
const _F64_FRACTION = (1n << 52n) - 1n;

// The exact value of a finite double, as a ratio of BigInts: its 53-bit
// significand times a power of two, both read from its bits.
function _numberRatio(value) {
  if (!Number.isFinite(value)) throw _nonFinite(value);
  _F64.setFloat64(0, value);
  const word = _F64.getBigUint64(0);
  const field = Number((word >> 52n) & 0x7ffn);
  // A zero exponent field marks a subnormal, which has no implicit leading one.
  const significand = (word & _F64_FRACTION) | (field === 0 ? 0n : 1n << 52n);
  const exponent = (field === 0 ? 1 : field) - 1075;
  const num = word >> 63n ? -significand : significand;
  return exponent >= 0
    ? { num: num << BigInt(exponent), den: 1n }
    : { num, den: 1n << BigInt(-exponent) };
}

// raw / 2**binpnt rounded once to the nearest double, ties to even.
function _nearestDouble(raw, binpnt) {
  if (raw === 0n) return 0;
  const negative = raw < 0n;
  const magnitude = negative ? -raw : raw;
  // 2**top <= magnitude / 2**binpnt < 2**(top + 1). The last bit of the double
  // weighs 2**unit: 52 places below the first, or 2**-1074 for a subnormal.
  const top = _bitLength(magnitude) - 1 - binpnt;
  const unit = Math.max(top - 52, -1074);
  const drop = binpnt + unit;
  const significand =
    drop > 0 ? _roundDiv(magnitude, 1n << BigInt(drop), "nearest_even") : magnitude << BigInt(-drop);
  // Adding the significand, leading one included, to the exponent field less one
  // gives the double's bits; a carry out of the significand moves into the
  // exponent by itself, and for a subnormal the field is zero.
  const word = (BigInt(unit + 1074) << 52n) + significand;
  const infinity = 0x7ffn << 52n;
  _F64.setBigUint64(0, word < infinity ? word : infinity);
  const result = _F64.getFloat64(0);
  return negative ? -result : result;
}

function _bitLength(magnitude) {
  const hex = magnitude.toString(16);
  return 4 * hex.length - Math.clz32(parseInt(hex[0], 16)) + 28;
}

// ---- inputs ---------------------------------------------------------------

function _nonFinite(value) {
  return new FiError(`non-finite input ${value} has no fixed-point value`, "domain_error");
}

// Infinity or NaN as a string, in any case and with either sign.
const _NON_FINITE = /^[+-]?(?:inf|infinity|nan)$/i;

// The exact number an input denotes in the given format, as a ratio of BigInts.
function _exactValue(value, fmt) {
  switch (typeof value) {
    case "string":
      return _parseString(value, fmt);
    case "bigint":
      return { num: value, den: 1n };
    case "number":
      return _numberRatio(value);
    default:
      throw new FiError(`unsupported input type: ${typeof value}`, "config_error");
  }
}

// Every string this library reads is ASCII. A digit, sign, letter or space from
// the rest of Unicode is rejected before anything else looks at the string.
function _requireAscii(text) {
  if (/[^\x00-\x7f]/.test(text)) {
    throw new FiError(`literal '${text}' has a character that is not ASCII`, "parse_error");
  }
}

// The integer raw() is given: a BigInt, an integer Number, or a string BigInt()
// reads as an integer. BigInt() also reads an empty string, as 0, and converts an
// array or an object to a string first; neither is an integer.
function _rawInteger(value) {
  switch (typeof value) {
    case "bigint":
      return value;
    case "number":
      if (Number.isInteger(value)) return BigInt(value);
      throw new FiError(`raw value must be an integer, not ${value}`, "config_error");
    case "string":
      _requireAscii(value);
      try {
        if (value.trim() !== "") return BigInt(value);
      } catch (err) {
        if (!(err instanceof SyntaxError)) throw err;
      }
      throw new FiError(`raw value '${value}' is not an integer`, "parse_error");
    default:
      throw new FiError(`raw value must be an integer, not ${_typeName(value)}`, "config_error");
  }
}

// The text bits() is given: a string, or the decimal digits of a Number or a
// BigInt. String() would also read an array or an object as what it converts to.
function _bitText(value) {
  switch (typeof value) {
    case "string":
    case "number":
    case "bigint":
      return String(value);
    default:
      throw new FiError(`bit string must be a string or a number, not ${_typeName(value)}`, "config_error");
  }
}

// The ASCII whitespace Python's str.strip() removes. JavaScript's trim() leaves
// U+001C to U+001F. Python's int(), which reads the digits after a prefix, skips
// the same characters around them except those four.
const _SPACE = "\\t-\\r ";
const _outerSpace = (set) => new RegExp(`^[${set}]+|[${set}]+$`, "g");
const _STRIP_SPACE = _outerSpace(_SPACE + "\\x1c-\\x1f");
const _INT_SPACE = _outerSpace(_SPACE);

// The grammar of Python's int(text, base), for the bases a literal uses: an
// optional sign, the base's own prefix, and single underscores between digits.
const _INT_GRAMMAR = {
  2: /^([+-]?)(?:0b_?)?([01](?:_?[01])*)$/i,
  10: /^([+-]?)(\d(?:_?\d)*)$/,
  16: /^([+-]?)(?:0x_?)?([0-9a-f](?:_?[0-9a-f])*)$/i,
};
const _INT_PREFIX = { 2: "0b", 10: "", 16: "0x" };

function _parseInteger(text, base) {
  const match = _INT_GRAMMAR[base].exec(text.replace(_INT_SPACE, ""));
  if (match === null) {
    throw new FiError(`invalid base-${base} integer literal: ${text}`, "parse_error");
  }
  const magnitude = BigInt(_INT_PREFIX[base] + match[2].replace(/_/g, ""));
  return match[1] === "-" ? -magnitude : magnitude;
}

// A string, once the whitespace around it is removed, is a binary or hexadecimal
// literal when 'b' or 'x' ('h' counts as 'x') is among its first two characters;
// otherwise it is a decimal literal. Detection is case-sensitive, so "0B1" and
// "0XF" go to the decimal parser, which rejects them. A decimal literal with no
// point, read into a format with no fractional bits, goes to the integer parser,
// which takes no exponent.
function _parseString(text, fmt) {
  _requireAscii(text);
  const stripped = text.replace(_STRIP_SPACE, "");
  if (_NON_FINITE.test(stripped)) throw _nonFinite(`'${stripped}'`);
  const literal = stripped.replace(/h/g, "x");
  const head = literal.slice(0, 2);
  if (head.includes("b")) {
    return { num: _binaryRaw(literal, fmt), den: 1n << BigInt(fmt.binpnt) };
  }
  if (head.includes("x")) {
    return { num: _hexInteger(literal, fmt), den: 1n << BigInt(fmt.binpnt) };
  }
  if (literal.includes(".") || fmt.binpnt > 0) {
    return _decimalRatio(literal);
  }
  return { num: _parseInteger(literal, 10), den: 1n };
}

// A binary literal as a raw value of the format. With a binary point, the digits
// after it are padded with zeros to binpnt digits first; more than that are
// rejected, zeros included. A second point is not a digit, and _binaryInteger
// rejects it. An underscore is not a digit, and must stand between two digits or
// right after the prefix.
function _binaryRaw(literal, fmt) {
  let digits = literal.replace(/([01b])_(?=[01])/g, "$1");
  if (digits.includes("_")) {
    throw new FiError(
      `binary literal '${literal}' has an underscore that is not between digits`,
      "parse_error"
    );
  }
  const point = digits.indexOf(".");
  if (point !== -1) {
    const whole = digits.slice(0, point);
    const fraction = digits.slice(point + 1);
    const count = fraction.replace(/[^01]/g, "").length;
    if (count > fmt.binpnt) {
      throw new FiError(
        `binary literal '${literal}' has ${count} fractional digits, more than the format's ${fmt.binpnt}`,
        "parse_error"
      );
    }
    // The padding would otherwise give a literal without digits some.
    if (count === 0 && !/[01]/.test(whole.replace("0b", "b"))) {
      throw new FiError(`binary literal '${literal}' has no digits`, "parse_error");
    }
    digits = whole + fraction + "0".repeat(Math.max(0, fmt.binpnt - fraction.length));
  }
  return _binaryInteger(digits, fmt);
}

// A binary literal as an integer of the format's width. A literal shorter than the
// width is extended with its first digit when signed and with zeros when unsigned;
// a longer one is rejected. A leading '-' negates the result. Extending by more
// than two digits changes neither the value nor whether the digits are read, so
// the rest of the width is left out. The exception is whitespace at the end, as in
// "0b1\t-": it takes up places without being digits, so the value depends on the
// width.
function _binaryInteger(literal, { width, signed }) {
  let digits = literal.replace("0b", "b").replace("b", "").replace(/[ +]/g, "");
  const negative = digits[0] === "-";
  digits = digits.replace(/-/g, "");
  if (digits[0] !== "0" && digits[0] !== "1") {
    throw new FiError(`binary literal '${literal}' must start with 0 or 1`, "parse_error");
  }
  const length = digits.length;
  if (length > width) {
    throw new FiError(`binary val has more bits (${length}) than word (${width})!`, "parse_error");
  }
  const extended = /\s$/.test(digits) ? width : Math.min(width, length + 2);
  digits = (signed ? digits[0] : "0").repeat(extended - length) + digits;
  let value;
  if (signed) {
    value = digits.length > 1 ? _parseInteger(digits.slice(1), 2) : 0n;
    if (digits[0] === "1") value -= 1n << BigInt(extended - 1);
  } else {
    value = _parseInteger(digits, 2);
  }
  return negative ? -value : value;
}

// A hexadecimal literal is zero-extended to the width, then read as a binary
// literal of that width. One zero is enough here: _binaryInteger extends a literal
// that starts with it with zeros.
function _hexInteger(literal, fmt) {
  const value = _parseInteger(literal.replace(/0x/g, ""), 16);
  let body = value < 0n ? "-0b" + (-value).toString(2) : "0b" + value.toString(2);
  const digits = body.slice(2);
  if (digits.length < fmt.width) {
    body = "0b0" + digits;
  }
  return _binaryInteger(body, fmt);
}

// The grammar of Python's float(): an optional sign, digits with an optional
// point, and an optional exponent, with single underscores between digits.
const _DIGITS = "\\d(?:_?\\d)*";
const _DECIMAL_GRAMMAR = new RegExp(
  `^([+-]?)(?:(${_DIGITS})(?:\\.(${_DIGITS})?)?|\\.(${_DIGITS}))(?:e([+-]?${_DIGITS}))?$`,
  "i"
);
const _MAX_DECIMAL_POWER = 1_000_000n;

// A decimal literal as the exact rational number it spells. The bound on its
// exponent applies to the literal as it is written, the exponent less the number
// of digits after the point. Trailing zeros are digits like any other and are not
// removed first: "10e1000000" is within the bound and "1e1000001", the same
// number, is not.
function _decimalRatio(literal) {
  const match = _DECIMAL_GRAMMAR.exec(literal);
  if (match === null) {
    throw new FiError(`invalid decimal literal: ${literal}`, "parse_error");
  }
  const [, sign, whole = "", after = "", only = "", exponent = "0"] = match.map((group) =>
    group?.replace(/_/g, "")
  );
  const fraction = after || only;
  const magnitude = BigInt(whole + fraction);
  if (magnitude === 0n) return { num: 0n, den: 1n };
  const power = BigInt(exponent.replace("+", "")) - BigInt(fraction.length);
  if (power > _MAX_DECIMAL_POWER || power < -_MAX_DECIMAL_POWER) {
    throw new FiError("decimal exponent is outside the supported range", "parse_error");
  }
  const num = sign === "-" ? -magnitude : magnitude;
  return power >= 0n ? { num: num * 10n ** power, den: 1n } : { num, den: 10n ** -power };
}

// ---- module-level functions (mirror the Python model API) -----------------

export function fi(value, fmt, opts = {}) {
  return FiValue.fromValue(value, fmt, opts);
}

export function bits(bitsValue, fmt) {
  return FiValue.fromBits(bitsValue, fmt);
}

export function raw(rawValue, fmt) {
  return FiValue.fromRaw(rawValue, fmt);
}

export function quantize(value, fmt, opts = {}) {
  return value.quantize(fmt, opts);
}

export function add(left, right, fmt, opts = {}) {
  return left.add(right).quantize(fmt, opts);
}

export function sub(left, right, fmt, opts = {}) {
  return left.sub(right).quantize(fmt, opts);
}

export function mul(left, right, fmt, opts = {}) {
  return left.mul(right).quantize(fmt, opts);
}

export function mult_add(left, right, addend, fmt, opts = {}) {
  const { subtract = false, ...qopts } = opts;
  _requireBoolean("subtract", subtract);
  const product = left.mul(right);
  const result = subtract ? product.sub(addend) : product.add(addend);
  return result.quantize(fmt, qopts);
}

export { ROUNDING_MAP };
