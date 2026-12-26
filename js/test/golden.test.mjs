// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 LogiMentor

// Node built-in test runner (no third-party deps). Replays the JSON golden
// vectors emitted by scripts/gen_js_golden_vectors.py from the exact Python model
// and asserts the JS library reproduces every entry bit-for-bit (including the
// inputs the model rejects, which are recorded as expected-error vectors). The
// tests after the replay cover what a JSON vector cannot carry.
//
// Run with:  node --test js/test/golden.test.mjs

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

import {
  FiFormat,
  FiValue,
  fi,
  bits,
  raw,
  quantize,
  add,
  sub,
  mul,
  mult_add,
} from "../lm_math_fi.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const vectorsPath = join(here, "..", "golden_vectors.json");
const doc = JSON.parse(readFileSync(vectorsPath, "utf-8"));

function asFmt(spec) {
  const [w, b, s] = spec;
  return new FiFormat(w, b, Boolean(s));
}

function asValue(valueSpec) {
  switch (valueSpec.t) {
    case "float":
      return Number(valueSpec.v);
    case "int":
      return BigInt(valueSpec.v);
    case "str":
      return String(valueSpec.v);
    default:
      throw new Error(`bad value spec ${JSON.stringify(valueSpec)}`);
  }
}

function buildCtor(ctor) {
  const fmt = asFmt(ctor.fmt);
  switch (ctor.ctor) {
    case "fi":
      return fi(asValue(ctor.value), fmt, {
        rounding: ctor.rounding ?? "trunc_bits",
        overflow: ctor.overflow ?? "wrap",
      });
    case "bits":
      return bits(ctor.value, fmt);
    case "raw":
      return raw(BigInt(ctor.value), fmt);
    default:
      throw new Error(`bad ctor ${ctor.ctor}`);
  }
}

function runOp(entry) {
  const s = entry.spec;
  switch (entry.op) {
    case "fi":
    case "bits":
    case "raw":
      return buildCtor(s);
    case "quantize":
      return quantize(buildCtor(s.source), asFmt(s.fmt), {
        rounding: s.rounding ?? "trunc_bits",
        overflow: s.overflow ?? "wrap",
      });
    case "add":
    case "sub":
    case "mul": {
      const fn = { add, sub, mul }[entry.op];
      return fn(buildCtor(s.left), buildCtor(s.right), asFmt(s.fmt), {
        rounding: s.rounding ?? "trunc_bits",
        overflow: s.overflow ?? "wrap",
      });
    }
    case "mult_add":
      return mult_add(
        buildCtor(s.left),
        buildCtor(s.right),
        buildCtor(s.addend),
        asFmt(s.fmt),
        {
          subtract: s.subtract ?? false,
          rounding: s.rounding ?? "trunc_bits",
          overflow: s.overflow ?? "wrap",
        }
      );
    default:
      throw new Error(`bad op ${entry.op}`);
  }
}

test(`golden vectors provenance (reference ${doc.reference})`, () => {
  assert.equal(doc.schema, "lm_math_fi.golden.v2");
  assert.equal(doc.reference, "model/lm_math_fi_model");
  assert.equal(doc.count, doc.vectors.length);
  assert.ok(doc.count > 0);
});

test("golden vectors reproduce the exact Python model bit-for-bit", () => {
  const failures = [];
  for (const entry of doc.vectors) {
    const e = entry.expect;
    // Expected-error vectors: the model raised, so the JS port must throw AND the
    // thrown error's category must equal the category the model's exception mapped
    // to. An unrelated JS error with the wrong category fails the vector.
    if (e.error) {
      const wantCategory = e.error.category;
      let caught;
      try {
        runOp(entry);
      } catch (err) {
        caught = err;
      }
      if (!caught) {
        failures.push(`#${entry.id} (${entry.op}, ${entry.note}): expected to throw (${wantCategory}) but returned a value`);
      } else if (caught.category !== wantCategory) {
        failures.push(
          `#${entry.id} (${entry.op}, ${entry.note}): threw category '${caught.category}' (${caught.message}) but expected '${wantCategory}'`
        );
      }
      continue;
    }
    let value;
    try {
      value = runOp(entry);
    } catch (err) {
      failures.push(`#${entry.id} (${entry.op}, ${entry.note}): threw ${err.message}`);
      continue;
    }
    const mismatches = [];
    if (value.bits !== e.bits) mismatches.push(`bits ${value.bits} != ${e.bits}`);
    if (value.raw_signed !== BigInt(e.raw_signed)) mismatches.push(`raw_signed ${value.raw_signed} != ${e.raw_signed}`);
    if (value.raw_unsigned !== BigInt(e.raw_unsigned)) mismatches.push(`raw_unsigned ${value.raw_unsigned} != ${e.raw_unsigned}`);
    if (value.hex !== e.hex) mismatches.push(`hex ${value.hex} != ${e.hex}`);
    // float: compare as IEEE-754 doubles. No vector holds NaN or an infinity.
    if (value.toFloat() !== e.float) {
      mismatches.push(`float ${value.toFloat()} != ${e.float}`);
    }
    if (mismatches.length) {
      failures.push(`#${entry.id} (${entry.op}, ${entry.note}): ${mismatches.join("; ")}`);
    }
  }
  // Every failing vector is listed: scripts/check_gate_mutations.py requires a
  // mutation to fail exactly the vectors its fault reaches.
  if (failures.length) {
    assert.fail(`${failures.length}/${doc.vectors.length} vectors mismatched:\n${failures.join("\n")}`);
  }
});

const category = (wanted) => (err) => err.name === "FiError" && err.category === wanted && err.code === wanted;

test("a non-finite input, and nothing else, throws a domain_error", () => {
  for (const fmt of [new FiFormat(8, 0), new FiFormat(8, 2, false), new FiFormat(80, 70)]) {
    for (const value of [Infinity, -Infinity, NaN, "inf", "-InF", "+INF", " +Infinity ", "nan", "+NaN", "-nAn"]) {
      assert.throws(() => fi(value, fmt), category("domain_error"), `${value}`);
    }
    for (const value of ["infin", "+-inf", "- inf", "i_nf", "nan1", "1e"]) {
      assert.throws(() => fi(value, fmt), category("parse_error"), value);
    }
    for (const value of [true, null, undefined, {}, []]) {
      assert.throws(() => fi(value, fmt), category("config_error"), String(value));
    }
  }
  assert.equal(fi(Number.MAX_VALUE, new FiFormat(8, 1100), { overflow: "saturate" }).raw_signed, 127n);
});

test("whitespace around a literal is removed before its prefix is looked for", () => {
  const signed = new FiFormat(8, 0, true);
  const unsigned = new FiFormat(8, 0, false);
  assert.equal(fi(" 0b1 ", signed).raw_signed, -1n);
  assert.equal(fi(" 0b1 ", unsigned).raw_signed, 1n);
  assert.equal(fi("0b1\n", signed).raw_signed, -1n);
  assert.equal(fi("  0xF ", signed).raw_signed, 15n);
  assert.equal(fi("\v0hF\f", unsigned).raw_signed, 15n);
  assert.equal(fi("\x1c12\x1f", signed).raw_signed, 12n);
  for (const literal of ["", "  ", " 0b "]) {
    assert.throws(() => fi(literal, signed), category("parse_error"), JSON.stringify(literal));
  }
});

test("a based literal holds only digits of its base after its prefix", () => {
  const inside = ["0b1 0", "0b1.0 1", "0b1\t0", "0b-1", "0b+1", "0b10b1", "0b0b1", "b0b1", "0bb1",
                  "0x f", "0x\tf", "0x+f", "0x-f", "0xf f", "0x0x1", "0x0h1", "0h0x1", "0h0h1", "0x0X1"];
  for (const literal of inside) {
    for (const [width, signed] of [[8, true], [8, false], [4, true], [4, false], [3, false]]) {
      assert.throws(() => fi(literal, new FiFormat(width, 0, signed)), category("parse_error"), literal);
    }
  }
  assert.equal(fi("0x0b1", new FiFormat(8, 0, false)).raw_signed, 177n); // 'b' is a hexadecimal digit
  assert.equal(fi(" 0hF_f ", new FiFormat(8, 0, true)).raw_signed, -1n);
});

test("a based literal starts with its prefix", () => {
  const before = ["1b01", "1b", "1b1", "-b01", "+b01", ".b01", "-b1.1", ".b", "2b1", "bb1", "xb1", "-0b1", "+0b1", "-0x1",
                  "-x1", "+h1", "1x1", ".x1", "x1", "h1"];
  for (const literal of before) {
    for (const [width, binpnt, signed] of [[8, 0, true], [8, 0, false], [8, 3, true], [8, 3, false]]) {
      assert.throws(() => fi(literal, new FiFormat(width, binpnt, signed)), category("parse_error"), literal);
    }
  }
  for (const literal of ["0b101", "b101", "0x5", "0h5", " b101\n"]) {
    assert.equal(fi(literal, new FiFormat(8, 0, false)).raw_signed, 5n, literal);
  }
});

test("a binary literal is checked before it is padded", () => {
  // 2**29 zeros are longer than a string can be.
  for (const literal of ["0b1..", "0b1.0.1", "0b1.", "0b11.0"]) {
    assert.throws(() => fi(literal, new FiFormat(8, 2 ** 29, false)), category("parse_error"), literal);
  }
});

test("a string with a character that is not ASCII throws a parse_error", () => {
  const digits = [
    "\u0661\u0662", "\uff11\uff10", "\u{1d7d7}", "0b1\u0660", "0b1\u{1d7ce}", "0b\u{1d7cf}",
    "0x\u0661f", "0x\u{1d7cf}f", "1.\u{1d7d3}", "1.0e\u{1d7cf}", "1\u00b2",
  ];
  const prefixes = ["\u{1d7ce}b1", "\u{1d7ce}x1", "\uff10b1", "0\uff421", "0\uff581"];
  const signs = ["\u22121", "\uff0b1", "0b\u22121", "1.0e\u22121"];
  const spaces = ["\u00a01", "1\u2003", "1\x85", "\ufeff1", "\u00a00b1", "0x\u00a0f", "\u3000 0xf"];
  const words = ["inf\u00a0", "\uff49nf", "nan\u2003", "\ud835"];
  for (const literal of [...digits, ...prefixes, ...signs, ...spaces, ...words]) {
    for (const fmt of [new FiFormat(8, 0, true), new FiFormat(8, 3, false)]) {
      assert.throws(() => fi(literal, fmt), (err) => category("parse_error")(err) && /not ASCII/.test(err.message), literal);
    }
  }
  for (const [literal, width] of [["1\u0660", 2], ["1\u{1d7ce}", 2], ["1\u{1d7ce}", 3], ["\u00a01", 1]]) {
    assert.throws(() => bits(literal, new FiFormat(width, 0, false)), category("parse_error"), literal);
  }
});

test("toFloat is the double nearest to the value", () => {
  const value = (rawSigned, width, binpnt) => new FiValue(rawSigned, new FiFormat(width, binpnt, true)).toFloat();
  assert.equal(value(2n ** 1030n, 1040, 1025), 32); // the raw value alone is beyond the largest double
  assert.equal(value(1n, 8, 1074), Number.MIN_VALUE);
  assert.equal(value(1n, 8, 1075), 0); // a tie with zero, the even neighbour
  assert.equal(value(-3n, 8, 1075), -2 * Number.MIN_VALUE);
  assert.equal(value(2n ** 53n + 1n, 64, 0), 2 ** 53); // a tie, to even
  assert.equal(value(2n ** 54n - 1n, 64, 1), 2 ** 53); // rounding carries into the exponent
  // Rounding to 53 bits and then to a subnormal would give 0 here.
  assert.equal(value(2n ** 60n + 1n, 64, 1135), Number.MIN_VALUE);
  // An infinity only when the rounding exceeds the largest double, which is
  // 2**1024 - 2**971: from the tie 2**1024 - 2**970 on.
  const largest = 2n ** 1024n - 2n ** 971n;
  const tie = 2n ** 1024n - 2n ** 970n;
  for (const [raw, expected] of [[largest, Number.MAX_VALUE], [largest + 1n, Number.MAX_VALUE],
                                 [tie - 1n, Number.MAX_VALUE], [tie, Infinity], [tie + 1n, Infinity]]) {
    assert.equal(value(raw, 1040, 0), expected);
    assert.equal(value(-raw, 1040, 0), -expected);
    assert.equal(value(raw << 8n, 1040, 8), expected);
  }
  assert.equal(value(2n ** 1024n, 1040, 0), Infinity);
  assert.equal(value(-(2n ** 1024n), 1040, 0), -Infinity);
});

test("a difference of unsigned values is signed and exact", () => {
  const u4 = new FiFormat(4, 0, false);
  const u8 = new FiFormat(8, 0, false);
  const zero = raw(0n, u4);
  const one = raw(1n, u4);
  const difference = zero.sub(one);
  assert.equal(difference.raw_signed, -1n);
  assert.deepEqual([difference.fmt.width, difference.fmt.binpnt, difference.fmt.signed], [6, 0, true]);
  assert.equal(sub(zero, one, u8).raw_unsigned, 255n);
  assert.equal(sub(zero, one, u4, { overflow: "saturate" }).raw_unsigned, 0n);
  assert.equal(mult_add(zero, zero, one, u8, { subtract: true, overflow: "saturate" }).raw_unsigned, 0n);
  // A sum of unsigned values stays unsigned.
  const sum = raw(15n, u4).add(raw(15n, u4));
  assert.equal(sum.raw_signed, 30n);
  assert.deepEqual([sum.fmt.width, sum.fmt.binpnt, sum.fmt.signed], [5, 0, false]);
});

test("raw and bits are lenient about their argument where the Python model is not", () => {
  assert.equal(raw("5", new FiFormat(8, 0, true)).raw_signed, 5n);
  assert.equal(raw("0x10", new FiFormat(8, 0, true)).raw_signed, 16n);
  assert.equal(bits(101, new FiFormat(3, 0, true)).raw_signed, -3n);
  assert.equal(bits(101n, new FiFormat(3, 0, true)).raw_signed, -3n);
});

// What an implicit conversion would turn into the string or number given.
const disguises = (value) => [
  [value],
  [[value]],
  Object(value),
  { toString: () => String(value) },
  { valueOf: () => value },
  { [Symbol.toPrimitive]: () => value },
];
const notScalars = [null, {}, [], Object.create(null), Symbol("5"), () => 5, new Date(5)];

test("raw takes a BigInt, an integer Number or an integer string", () => {
  const fmt = new FiFormat(8, 4, true);
  assert.equal(raw(-3n, fmt).raw_signed, -3n);
  assert.equal(raw(-3, fmt).raw_signed, -3n);
  assert.equal(raw(-0, fmt).raw_signed, 0n);
  assert.equal(raw(259, fmt).raw_signed, 3n);
  for (const text of ["-3", " -3\n", "253", "0xFD", "0b11111101", "0o375"]) {
    assert.equal(raw(text, fmt).raw_signed, -3n, text);
  }
  for (const value of [true, false, 1.5, NaN, Infinity, undefined, fi(5n, fmt), ...notScalars]) {
    assert.throws(() => raw(value, fmt), category("config_error"), typeof value);
  }
  for (const value of [...disguises(5), ...disguises(5n), ...disguises("5")]) {
    assert.throws(() => raw(value, fmt), category("config_error"));
  }
  for (const text of ["", " ", "\n", "1.5", "1e3", "1_0", "five", "0xG", "-0x1", "5n", "\u00a05", "\u0665", "\u{1d7d3}"]) {
    assert.throws(() => raw(text, fmt), category("parse_error"), JSON.stringify(text));
  }
});

test("bits takes a string, a Number or a BigInt", () => {
  const fmt = new FiFormat(3, 1, true);
  for (const value of ["101", "1_01", 101, 101n]) {
    assert.equal(bits(value, fmt).raw_signed, -3n, typeof value);
  }
  for (const value of [...disguises("101"), ...disguises(101), ...disguises(101n), [1, 0, 1], bits("101", fmt)]) {
    assert.throws(() => bits(value, fmt), category("config_error"));
  }
  for (const value of [true, false, undefined, ...notScalars]) {
    assert.throws(() => bits(value, fmt), category("config_error"), typeof value);
  }
  for (const value of ["", "10", "1010", "102", "1.1", " 101", 11, 1010, 102, 1.1, -10, NaN, -10n]) {
    assert.throws(() => bits(value, fmt), category("parse_error"), String(value));
  }
});

test("a rounding or overflow mode is a string", () => {
  const fmt = new FiFormat(8, 0, true);
  const source = fi(1.5, new FiFormat(8, 1, true));
  const operations = [
    (opts) => fi(1.5, fmt, opts),
    (opts) => fi(source, fmt, opts),
    (opts) => quantize(source, fmt, opts),
    (opts) => add(source, source, fmt, opts),
    (opts) => sub(source, source, fmt, opts),
    (opts) => mul(source, source, fmt, opts),
    (opts) => mult_add(source, source, source, fmt, opts),
  ];
  for (const operation of operations) {
    operation({ rounding: "round", overflow: "saturate" });
    operation({ rounding: undefined, overflow: undefined }); // the defaults
    for (const rounding of [...disguises("round"), ...notScalars, 5, true, "bogus", "toString", ""]) {
      assert.throws(() => operation({ rounding }), category("config_error"));
    }
    for (const overflow of [...disguises("wrap"), ...notScalars, 5, true, "bogus", ""]) {
      assert.throws(() => operation({ overflow }), category("config_error"));
    }
  }
});

// Everything here is truthy or falsy, and none of it is a Boolean.
const notBooleans = [0, 1, 0n, 1n, "", "false", "true", NaN, ...disguises(true), ...disguises(false), ...notScalars];

test("a format's signed is a Boolean", () => {
  const value = raw(1n, new FiFormat(4, 0, true));
  for (const signed of notBooleans) {
    assert.throws(() => new FiFormat(8, 0, signed), category("config_error"));
    assert.throws(() => value.quantize({ width: 8, binpnt: 0, signed }), category("config_error"));
  }
  assert.equal(new FiFormat(8, 0, false).signed, false);
  for (const fmt of [new FiFormat(8, 0), new FiFormat(8, 0, undefined), new FiFormat(8, 0, true)]) {
    assert.equal(fmt.signed, true);
  }
  assert.equal(value.quantize({ width: 8, binpnt: 0 }).fmt.signed, true);
});

test("a format's width and binpnt are integers", () => {
  for (const size of [true, 8.5, "8", 8n, null, undefined]) {
    assert.throws(() => new FiFormat(size, 0), category("config_error"));
    assert.throws(() => new FiFormat(8, size), category("config_error"));
  }
});

test("mult_add's subtract is a Boolean", () => {
  const one = raw(1n, new FiFormat(4, 0, false));
  const fmt = new FiFormat(8, 0, false);
  for (const subtract of notBooleans) {
    assert.throws(() => mult_add(one, one, one, fmt, { subtract }), category("config_error"));
  }
  assert.equal(mult_add(one, one, one, fmt, { subtract: true }).raw_signed, 0n);
  for (const opts of [undefined, {}, { subtract: undefined }, { subtract: false }]) {
    assert.equal(mult_add(one, one, one, fmt, opts).raw_signed, 2n);
  }
});

test("a FiValue is built only from a BigInt its format holds", () => {
  const signed = new FiFormat(8, 4, true);
  const unsigned = new FiFormat(8, 4, false);
  for (const [value, fmt] of [[-128n, signed], [127n, signed], [0n, unsigned], [255n, unsigned],
                              [-1n, new FiFormat(1, 0, true)], [0n, new FiFormat(1, 0, true)]]) {
    assert.equal(new FiValue(value, fmt).raw_signed, value);
  }
  for (const [value, fmt] of [[-129n, signed], [128n, signed], [255n, signed], [-1n, unsigned], [256n, unsigned],
                              [1n, new FiFormat(1, 0, true)], [2n, new FiFormat(1, 0, false)]]) {
    assert.throws(() => new FiValue(value, fmt), category("config_error"), `${value}`);
  }
  for (const value of [5, "5", true, undefined, ...disguises(5n), ...notScalars]) {
    assert.throws(() => new FiValue(value, signed), category("config_error"));
  }
  for (const fmt of [undefined, null, 8, {}, { width: 8 }, { width: 0, binpnt: 0 }]) {
    assert.throws(() => new FiValue(5n, fmt), category("config_error"));
  }
  assert.ok(new FiValue(5n, { width: 8, binpnt: 4 }).fmt instanceof FiFormat);
  // The limits of a format, on both sides of a 4-bit and a 64-bit boundary.
  for (const width of [2, 3, 4, 5, 31, 32, 33, 63, 64, 65, 1000]) {
    const half = 2n ** BigInt(width - 1);
    for (const [isSigned, low, high] of [[true, -half, half - 1n], [false, 0n, 2n * half - 1n]]) {
      const fmt = new FiFormat(width, 0, isSigned);
      for (const value of [low, high]) assert.equal(new FiValue(value, fmt).raw_signed, value);
      for (const [value, clamped, wrapped] of [[low - 1n, low, high], [high + 1n, high, low]]) {
        assert.throws(() => new FiValue(value, fmt), category("config_error"), `${value} in ${width} bits`);
        assert.equal(fi(value, fmt, { overflow: "saturate" }).raw_signed, clamped);
        assert.equal(fi(value, fmt, { overflow: "wrap" }).raw_signed, wrapped);
      }
    }
  }
});

test("a format may be wider than the largest BigInt", () => {
  // BigInt.asIntN and BigInt.asUintN take no width above 2**53 - 1.
  for (const width of [2 ** 30, 2 ** 60]) {
    const signed = new FiFormat(width, 0, true);
    const unsigned = new FiFormat(width, 0, false);
    for (const overflow of ["wrap", "saturate"]) {
      assert.equal(fi(1n, unsigned, { overflow }).raw_signed, 1n);
      assert.equal(fi(1n, signed, { overflow }).raw_signed, 1n);
      assert.equal(fi(-1n, signed, { overflow }).raw_signed, -1n);
      assert.equal(fi(-3n, new FiFormat(8, 0), { overflow }).quantize(signed, { overflow }).raw_signed, -3n);
    }
    assert.equal(fi(-1n, unsigned, { overflow: "saturate" }).raw_signed, 0n);
    assert.throws(() => new FiValue(-1n, unsigned), category("config_error"));
    for (const [literal, asSigned, asUnsigned] of [["0b1", -1n, 1n], ["0b01", 1n, 1n], ["0b101", -3n, 5n],
                                                   ["0x1f", 31n, 31n]]) {
      assert.equal(fi(literal, signed).raw_signed, asSigned, literal);
      if (asUnsigned !== undefined) assert.equal(fi(literal, unsigned).raw_signed, asUnsigned, literal);
    }
    assert.equal(raw(5n, signed).raw_unsigned, 5n);
    assert.equal(raw(5n, unsigned).raw_unsigned, 5n);
  }
});
