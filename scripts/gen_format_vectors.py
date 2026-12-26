#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 LogiMentor

"""Generate the format-domain expectations the generic-domain gate replays.

Produces four committed files:

  sim/generic_domain/f_lm_quantize_vectors.txt       expectations for f_lm_quantize,
                                                     every input of narrow formats
  sim/generic_domain/f_lm_quantize_wide_vectors.txt  expectations for f_lm_quantize
                                                     at widths up to 64 bits, on
                                                     edges and seeded samples
  sim/generic_domain/wide_entity_vectors.txt         expectations for the four
                                                     quantizing entities at widths
                                                     up to 64 bits, on edges and
                                                     seeded samples
  sim/generic_domain/tb_degenerate_formats.vhd       expectations for the four
                                                     entities that quantize a result

INDEPENDENCE IS THE POINT OF THIS FILE
  Nothing here imports, calls, or is transcribed from src/, model/ or js/. The
  arithmetic is written from the documented semantics: a stored word R with
  binary point B denotes the exact rational R / 2**B, with R read as two's
  complement when the format is signed. An expectation taken from the code under
  test would certify nothing, so this file must never grow a dependency on it.

TWO REFERENCES FOR THE ARITHMETIC, ONE COMPOSITION PER OPERATION
  Every expectation is computed through two references, A and B, each with
  its own decode, rescale, rounding and overflow:

    reference A   stored value decoded with int(bits, 2) and a 2**n correction;
                  rescaling by floor division and remainder; overflow by masking
                  for wrap and min/max for saturate
    reference B   stored value decoded as a weighted sum with a negative
                  most-significant weight; rescaling through exact Fraction
                  arithmetic against the midpoint; overflow by modular reduction
                  onto the representable interval for wrap and an explicit
                  comparison chain for saturate

  Decoding, rescaling, rounding and overflow are implemented twice, once in
  each reference, and the two results are compared on the final emitted bit
  string, so corrupting any one of those steps in either reference is caught.

  The composition of each operation - the binary point a module aligns its
  operands to, the sum or product of the decoded integers, and that the exact
  result is quantized once, into the output format - is written ONCE
  (_quantize, _mult, _add_sub, _mult_add) and run with each reference plugged
  in. A slip in a composition reaches both references alike and is not caught
  by their agreement; it is checked by the gate's comparison of these
  expectations against the RTL, and by the Python model, which composes the
  operations its own way.

  WHAT THIS DOES NOT BUY. Two references cannot disagree about a composition
  they were both handed. The doubling catches an arithmetic slip in decode,
  rescale, rounding or overflow; it does not catch a shared misreading of what
  a module does, nor a slip in the composition itself.

USAGE
  python scripts/gen_format_vectors.py             regenerate every file
  python scripts/gen_format_vectors.py --check     fail if any has drifted
  python scripts/gen_format_vectors.py --coverage  print the coverage matrix

  The --check form is a gate step, so the committed expectations cannot drift
  from the generator that is supposed to produce them.

REGENERATING IS A DELIBERATE ACT
  It re-baselines what the library is allowed to compute. Do it only when a
  behaviour change is intended, and say so in the changelog.
"""

from __future__ import annotations

import argparse
import sys
from fractions import Fraction
from pathlib import Path
from typing import NamedTuple


ROOT = Path(__file__).resolve().parents[1]
GATE_DIR = ROOT / "sim" / "generic_domain"
VECTOR_FILE = GATE_DIR / "f_lm_quantize_vectors.txt"
ENTITY_TB_FILE = GATE_DIR / "tb_degenerate_formats.vhd"

TRUNC_BITS, ROUND_EVEN, CEIL, TRUNC_ZERO, FLOOR = 0, 1, 2, 3, 4
ROUND_POS_INF, ROUND_NEG_INF, ROUND_ZERO, ROUND_AWAY = 5, 6, 7, 8
SATURATE, WRAP = 1, 2
UNSIGNED, SIGNED = 1, 2
ADD, SUB = 0, 1

ROUND_NAME = {
    TRUNC_BITS: "C_LM_TRUNC_BITS", ROUND_EVEN: "C_LM_ROUND_EVEN", CEIL: "C_LM_CEIL",
    TRUNC_ZERO: "C_LM_TRUNC_ZERO", FLOOR: "C_LM_FLOOR",
    ROUND_POS_INF: "C_LM_ROUND_POS_INF", ROUND_NEG_INF: "C_LM_ROUND_NEG_INF",
    ROUND_ZERO: "C_LM_ROUND_ZERO", ROUND_AWAY: "C_LM_ROUND_AWAY",
}
OVF_NAME = {SATURATE: "C_LM_SATURATE", WRAP: "C_LM_WRAP"}
ARITH_NAME = {UNSIGNED: "C_LM_UNSIGNED", SIGNED: "C_LM_SIGNED"}
DIR_NAME = {ADD: "C_LM_ADD", SUB: "C_LM_SUB"}
ARITH_TAG = {UNSIGNED: "U", SIGNED: "S"}

ALL_ROUNDS = list(range(9))
ALL_OVFS = [SATURATE, WRAP]
ALL_ARITHS = [UNSIGNED, SIGNED]


def bits_of(raw: int, width: int) -> str:
    """Render a stored integer as a two's-complement bit string. Presentation,
    not arithmetic: both references agree on what a bit string looks like."""
    return format(raw & ((1 << width) - 1), f"0{width}b")


# ===========================================================================
# Reference A
# ===========================================================================

class RefA:
    name = "A"

    @staticmethod
    def decode(bits: str, arith: int) -> int:
        value = int(bits, 2)
        if arith == SIGNED and bits[0] == "1":
            return value - (1 << len(bits))
        return value

    @staticmethod
    def store(value: int, width: int, arith: int, ovf: int) -> int:
        if arith == SIGNED:
            low, high = -(1 << (width - 1)), (1 << (width - 1)) - 1
        else:
            low, high = 0, (1 << width) - 1
        if ovf == SATURATE:
            return max(low, min(high, value))
        value &= (1 << width) - 1
        if arith == SIGNED and value >= (1 << (width - 1)):
            value -= 1 << width
        return value

    @staticmethod
    def rescale(raw: int, src_bp: int, dst_bp: int, mode: int) -> int:
        delta = dst_bp - src_bp
        if delta >= 0:
            return raw << delta
        den = 1 << (-delta)
        quotient, remainder = divmod(raw, den)
        if remainder == 0:
            return quotient
        if mode in (TRUNC_BITS, FLOOR):
            return quotient
        if mode == CEIL:
            return quotient + 1
        if mode == TRUNC_ZERO:
            return quotient + 1 if raw < 0 else quotient
        doubled = 2 * remainder
        if doubled > den:
            return quotient + 1
        if doubled < den:
            return quotient
        if mode == ROUND_EVEN:
            return quotient if quotient % 2 == 0 else quotient + 1
        if mode == ROUND_POS_INF:
            return quotient + 1
        if mode == ROUND_NEG_INF:
            return quotient
        if mode == ROUND_ZERO:
            return quotient + 1 if raw < 0 else quotient
        if mode == ROUND_AWAY:
            return quotient if raw < 0 else quotient + 1
        raise ValueError(f"unknown rounding mode {mode}")


# ===========================================================================
# Reference B
# ===========================================================================

class RefB:
    name = "B"

    @staticmethod
    def decode(bits: str, arith: int) -> int:
        # Two's complement straight from its definition: every bit carries its
        # own weight, and the most significant weight is negative when signed.
        width = len(bits)
        total = 0
        for index, char in enumerate(reversed(bits)):
            if char == "1":
                weight = 1 << index
                if arith == SIGNED and index == width - 1:
                    total -= weight
                else:
                    total += weight
        return total

    @staticmethod
    def store(value: int, width: int, arith: int, ovf: int) -> int:
        span = 1 << width
        low = -(span // 2) if arith == SIGNED else 0
        high = low + span - 1
        if ovf == SATURATE:
            if value < low:
                return low
            if value > high:
                return high
            return value
        # Modular reduction onto the representable interval.
        return ((value - low) % span) + low

    @staticmethod
    def rescale(raw: int, src_bp: int, dst_bp: int, mode: int) -> int:
        # The exact represented value, then the destination's integer scale.
        exact = Fraction(raw) / (Fraction(2) ** src_bp) * (Fraction(2) ** dst_bp)
        below = exact.numerator // exact.denominator
        if Fraction(below) == exact:
            return below
        above = below + 1
        if mode in (TRUNC_BITS, FLOOR):
            return below
        if mode == CEIL:
            return above
        if mode == TRUNC_ZERO:
            return above if exact < 0 else below
        midpoint = Fraction(2 * below + 1, 2)
        if exact > midpoint:
            return above
        if exact < midpoint:
            return below
        if mode == ROUND_EVEN:
            return below if below % 2 == 0 else above
        if mode == ROUND_POS_INF:
            return above
        if mode == ROUND_NEG_INF:
            return below
        if mode == ROUND_ZERO:
            return above if exact < 0 else below
        if mode == ROUND_AWAY:
            return below if exact < 0 else above
        raise ValueError(f"unknown rounding mode {mode}")


# ===========================================================================
# The operations, written once. Each composition is run with either reference
# plugged in and uses only that reference's helpers. The composition itself is
# shared, so a slip in it is not caught by the agreement of the two references;
# only the gate's comparison against the RTL checks it.
# ===========================================================================

def _quantize(R, inbits, ow, obp, oa, nw, nbp, na, rnd, ovf) -> str:
    return bits_of(R.store(R.rescale(R.decode(inbits, oa), obp, nbp, rnd), nw, na, ovf), nw)


def _mult(R, abits, bbits, aw, abp, aa, bw, bbp, ba, nw, nbp, na, rnd, ovf) -> str:
    product = R.decode(abits, aa) * R.decode(bbits, ba)
    product_arith = UNSIGNED if (aa == UNSIGNED and ba == UNSIGNED) else SIGNED
    held = R.store(product, aw + bw, product_arith, WRAP)
    return bits_of(R.store(R.rescale(held, abp + bbp, nbp, rnd), nw, na, ovf), nw)


def _add_sub(R, abits, bbits, aw, abp, bw, bbp, arith, nw, nbp, na, rnd, ovf, direction) -> str:
    # Exact, then quantize: aligning to the larger binary point drops no bit, and
    # the result, negative for some unsigned subtractions, is not stored anywhere
    # before the output format.
    res_bp = max(abp, bbp)
    a = R.rescale(R.decode(abits, arith), abp, res_bp, TRUNC_BITS)
    b = R.rescale(R.decode(bbits, arith), bbp, res_bp, TRUNC_BITS)
    exact = a + b if direction == ADD else a - b
    return bits_of(R.store(R.rescale(exact, res_bp, nbp, rnd), nw, na, ovf), nw)


def _mult_add(R, abits, bbits, cbits, aw, abp, bw, bbp, cw, cbp, arith,
              nw, nbp, na, rnd, ovf, direction) -> str:
    # Exact, then quantize, as _add_sub.
    mult_bp = abp + bbp
    sum_bp = max(mult_bp, cbp)
    raw_product = R.decode(abits, arith) * R.decode(bbits, arith)
    product = R.rescale(raw_product, mult_bp, sum_bp, TRUNC_BITS)
    addend = R.rescale(R.decode(cbits, arith), cbp, sum_bp, TRUNC_BITS)
    exact = product + addend if direction == ADD else product - addend
    return bits_of(R.store(R.rescale(exact, sum_bp, nbp, rnd), nw, na, ovf), nw)


_DISAGREEMENTS: list[str] = []
_AGREED = 0


def _both(fn, *args) -> str:
    """Run the whole computation under both references and require agreement."""
    global _AGREED
    a = fn(RefA, *args)
    b = fn(RefB, *args)
    if a != b:
        _DISAGREEMENTS.append(f"{fn.__name__}{args!r}: A={a} B={b}")
    _AGREED += 1
    return a


def quantize(*args) -> str:
    return _both(_quantize, *args)


def mult(*args) -> str:
    return _both(_mult, *args)


def add_sub(*args) -> str:
    return _both(_add_sub, *args)


def mult_add(*args) -> str:
    return _both(_mult_add, *args)


# ===========================================================================
# Geometry families. The bench states which must be present; this is only the
# same classification, used to report coverage.
# ===========================================================================

def families(ow: int, obp: int, nw: int, nbp: int) -> list[str]:
    """Classify a source -> destination geometry. A geometry may be in several."""
    out = []
    if obp < ow and nbp < nw:
        out.append("ordinary")
    if obp == ow or nbp == nw:
        out.append("bp_equals_width")
    if obp > ow:
        out.append("bp_above_width_src")
    if nbp > nw:
        out.append("bp_above_width_dst")
    # Bit weights: source spans 2**-obp .. 2**(ow-1-obp).
    if -nbp > ow - 1 - obp:
        out.append("disjoint_dst_above")
    if -obp > nw - 1 - nbp:
        out.append("disjoint_dst_below")
    src = set(range(-obp, ow - obp))
    dst = set(range(-nbp, nw - nbp))
    if len(src & dst) == 1:
        out.append("one_bit_overlap")
    if ow == 1 or nw == 1:
        out.append("width_1")
    return out


REQUIRED_FAMILIES = [
    "ordinary", "bp_equals_width", "bp_above_width_src", "bp_above_width_dst",
    "disjoint_dst_above", "disjoint_dst_below", "one_bit_overlap", "width_1",
]


# ===========================================================================
# The vector file
# ===========================================================================

VECTOR_GEOMETRIES = [
    ("ordinary narrowing, the original baseline geometry", 6, 2, 4, 1),
    ("binary point equal to the width, both sides",        4, 4, 4, 4),
    ("binary point equal to the width, narrowing",         4, 4, 4, 0),
    ("binary point equal to the width, widening",          4, 0, 4, 4),
    ("binary point above the width, source only",          4, 6, 4, 2),
    ("binary point above the width, destination only",     4, 2, 4, 6),
    ("binary point above the width, both sides",           4, 8, 4, 6),
    ("disjoint bit weights, destination entirely above",   4, 8, 4, 0),
    ("disjoint bit weights, destination entirely below",   4, 0, 4, 8),
    ("exactly one bit of weight overlap",                  4, 4, 4, 1),
    ("width 1, no fractional bits",                        1, 0, 1, 0),
    ("width 1, binary point equal to the width",           1, 1, 1, 1),
    ("width 1 source into a wider destination",            1, 1, 4, 3),
    ("width 1 destination from a wider source",            4, 3, 1, 1),
    ("width 1, binary point above the width",              1, 3, 2, 1),
]


def build_vectors():
    rows = []
    tally = []
    for _label, ow, obp, nw, nbp in VECTOR_GEOMETRIES:
        before = len(rows)
        for value in range(1 << ow):
            inbits = bits_of(value, ow)
            for oa in ALL_ARITHS:
                for na in ALL_ARITHS:
                    for rnd in ALL_ROUNDS:
                        for ovf in ALL_OVFS:
                            expected = int(
                                quantize(inbits, ow, obp, oa, nw, nbp, na, rnd, ovf), 2
                            )
                            rows.append((ow, obp, oa, nw, nbp, na, rnd, ovf, value, expected))
        tally.append((ow, obp, nw, nbp, len(rows) - before))
    return rows, tally


def render_vector_file(rows, tally) -> str:
    head = [
        "# SPDX-License-Identifier: Apache-2.0",
        "# Copyright 2026 LogiMentor",
        "#",
        "# Expected values for lm_math_fi_pkg.f_lm_quantize, replayed by",
        "# sim/generic_domain/tb_quantize_vectors.vhd.",
        "#",
        "# GENERATED FILE - do not edit by hand.",
        "#",
        "# HOW THESE WERE PRODUCED",
        "#   Every value here is emitted by scripts/gen_format_vectors.py, which",
        "#   computes the arithmetic from the documented semantics using Python's",
        "#   arbitrary-precision integers and fractions. Decoding, rescaling, rounding",
        "#   and overflow are implemented twice, in two references that share none of",
        "#   that arithmetic, and it refuses to emit unless both agree on every bit",
        "#   string. The composition of each operation is written once; the gate's",
        "#   comparison against the RTL is what checks it. The generator imports",
        "#   nothing from src/, model/ or js/.",
        "#",
        "#   Regenerate:      python scripts/gen_format_vectors.py",
        "#   Verify committed: python scripts/gen_format_vectors.py --check",
        "#   The generic-domain gate runs the second on every invocation.",
        "#",
        "#   Regenerating is a deliberate act: it re-baselines the arithmetic. Do it",
        "#   only when a behaviour change is intended, and say so in the changelog.",
        "#",
        "# COVERAGE",
        "#   Every input value of each geometry, crossed with 2 source signednesses",
        "#   (C_LM_UNSIGNED = 1, C_LM_SIGNED = 2), 2 destination signednesses, 9",
        "#   rounding modes (C_LM_TRUNC_BITS = 0 .. C_LM_ROUND_AWAY = 8) and 2 overflow",
        "#   modes (C_LM_SATURATE = 1, C_LM_WRAP = 2). The four alias constants share a",
        "#   value with one of the nine rounding modes, so they are covered by the",
        "#   value they alias.",
        "#",
        "#   The testbench does not take this on trust. It requires each geometry to",
        "#   carry every one of its 2**old_width distinct input values, requires the",
        "#   declared geometries to cover a set of families it names itself, and",
        "#   requires every combination of input value, source signedness,",
        "#   destination signedness, rounding mode and overflow mode exactly once per",
        "#   geometry, the domains being those the package accepts. A reduced vector",
        "#   set that is internally consistent still fails.",
        "#",
        "#   The combination requirement is enforced through the row order: within a",
        "#   geometry the rows must be strictly increasing in the canonical order",
        "#   (value, old_arith, new_arith, rounding, overflow), value most",
        "#   significant, and the geometry must carry exactly as many rows as the",
        "#   product of its domain sizes. This generator emits in that order.",
        "#",
    ]
    for (label, ow, obp, nw, nbp), (_a, _b, _c, _d, count) in zip(VECTOR_GEOMETRIES, tally):
        fams = ",".join(families(ow, obp, nw, nbp))
        head.append(f"#     ({ow},{obp}) -> ({nw},{nbp})  {count:5d} rows  {label}")
        head.append(f"#         families: {fams}")
    head += [
        "#",
        "# FORMAT",
        "#   Lines beginning with '#!' are manifest directives:",
        "#     #! 0 <total>                                expected number of vectors",
        "#     #! 1 <old_w> <old_bp> <new_w> <new_bp> <n>  expected rows per geometry",
        "#   Other lines beginning with '#' are prose. Every remaining line is one",
        "#   vector:",
        "#     old_width old_binpnt old_arith new_width new_binpnt new_arith",
        "#     rounding overflow value expected",
        "#   where `value` and `expected` are unsigned integer renderings of the source",
        "#   and destination bit patterns.",
        "#",
    ]
    head.append(f"#! 0 {len(rows)}")
    for ow, obp, nw, nbp, count in tally:
        head.append(f"#! 1 {ow} {obp} {nw} {nbp} {count}")
    body = [" ".join(str(x) for x in row) for row in rows]
    return "\n".join(head + body) + "\n"


# ===========================================================================
# The wide vector file
#
# tb_quantize_vectors enumerates every input of a narrow source and reads its
# values as VHDL integers, so it cannot take a source wider than 12 bits. The
# wide file covers sources and destinations up to 64 bits instead, with hex
# fields, and replaces enumeration by two kinds of input that
# tb_quantize_wide_vectors computes itself and requires:
#
#   edges    a catalogue of named bit patterns derived from each geometry,
#            mirrored below from the bench (the bench states the requirement);
#   samples  WIDE_SAMPLES values per combination from one plain xorshift64
#            stream for the whole file, seeded from WIDE_SEED and never
#            re-seeded. The seed and the sampling policy are the bench's
#            (C_SEED and its header), and so is the order of the
#            geometries, which decides the block of the stream each one
#            receives; they are mirrored here, and the
#            algorithm implemented again, not shared: a slip in either copy
#            shows up as a W2 failure.
# ===========================================================================

WIDE_VECTOR_FILE = GATE_DIR / "f_lm_quantize_wide_vectors.txt"

# The bench's C_SEED. The file header must restate it exactly once; the
# bench rejects a missing statement, a second one, and any other value.
WIDE_SEED = 0x9E3779B97F4A7C15
WIDE_SAMPLES = 32
WIDE_WARMUP = 8
MASK64 = (1 << 64) - 1

# In the bench's canonical order, strictly increasing (old_w, old_bp, new_w,
# new_bp): the bench rejects a declaration out of that order, because the
# order decides which block of the sample stream each geometry receives.
WIDE_GEOMETRIES = [
    ("widening into a 64-bit destination",                    32, 31, 64, 62),
    ("48-bit source, 12 fraction bits dropped",               48, 24, 24, 12),
    ("48-bit source, 24 fraction bits dropped",               48, 40, 18, 16),
    ("54-bit source and destination, 2 fraction bits dropped", 54, 4, 54, 2),
    ("64-bit source, 40 fraction bits dropped",               64, 40, 20, 0),
    ("64-bit source, 31 fraction bits dropped",               64, 62, 32, 31),
]
_WIDE_KEYS = [geometry[1:] for geometry in WIDE_GEOMETRIES]
if any(a >= b for a, b in zip(_WIDE_KEYS, _WIDE_KEYS[1:])):
    raise SystemExit("WIDE_GEOMETRIES must be in strictly increasing canonical order of "
                     "(old_w, old_bp, new_w, new_bp), as tb_quantize_wide_vectors requires")

# The edge catalogue, in the bench's order. The index is the edge id a row
# carries.
WIDE_EDGE_NAMES = [
    "zero", "one", "all_ones", "msb_only", "max_signed", "msb_or_one",
    "tie_keep_even_pos", "tie_keep_odd_pos", "below_tie_pos", "above_tie_pos",
    "tie_keep_even_neg", "tie_keep_odd_neg", "below_tie_neg", "above_tie_neg",
    "past_signed_max", "past_signed_min", "past_unsigned_max", "past_unsigned_min",
]


def wide_edges(ow: int, obp: int, nw: int, nbp: int) -> list[tuple[int, int]]:
    """(edge id, source bit pattern) for every edge that applies to the
    geometry, in catalogue order. Mirrors f_edge_applies and f_edge_values in
    sim/generic_domain/tb_wide_pkg.vhd, which both wide benches share."""
    d = obp - nbp
    mod = 1 << ow
    edges = {
        0: 0,
        1: 1,
        2: mod - 1,
        3: 1 << (ow - 1),
        4: (1 << (ow - 1)) - 1,
        5: (1 << (ow - 1)) | 1,
    }
    if 1 <= d <= ow - 3:
        half = 1 << (d - 1)
        edges[6] = ((2 << d) | half) % mod
        edges[7] = ((1 << d) | half) % mod
        edges[8] = ((2 << d) | (half - 1)) % mod
        edges[10] = ((-2 << d) + half) % mod
        edges[11] = ((-1 << d) + half) % mod
        edges[12] = ((-2 << d) + half - 1) % mod
        if d >= 2:
            edges[9] = ((2 << d) | (half + 1)) % mod
            edges[13] = ((-2 << d) + half + 1) % mod
    if d >= 0:
        if nw - 1 + d <= ow - 1:
            edges[14] = (1 << (nw - 1 + d)) % mod
        if nw - 1 + d <= ow - 2:
            edges[15] = (-((1 << (nw - 1 + d)) + (1 << d))) % mod
        if nw + d <= ow - 1:
            edges[16] = (1 << (nw + d)) % mod
        if d <= ow - 1:
            edges[17] = (-(1 << d)) % mod
    return sorted(edges.items())


def xorshift64(state: int) -> int:
    if state == 0:
        raise ValueError("the xorshift64 state is zero, which the stream would never leave")
    state ^= (state << 13) & MASK64
    state ^= state >> 7
    state ^= (state << 17) & MASK64
    return state


def wide_stream(seed: int, warmup: int = WIDE_WARMUP):
    """One sample stream, as a wide bench draws it: warmup steps from the seed,
    then one state per step. tb_quantize_wide_vectors takes one step per sample,
    through the geometries in canonical order, the combinations of each in
    canonical order, and the samples of each combination in order;
    tb_wide_entities takes ENTITY_OPERANDS steps per sample, through its cases
    in canonical order."""
    state = seed
    for _ in range(warmup):
        state = xorshift64(state)
    while True:
        state = xorshift64(state)
        yield state


WIDE_CLASSES = [
    ("source wider than 53 bits", lambda ow, obp, nw, nbp: ow > 53),
    ("destination wider than 32 bits", lambda ow, obp, nw, nbp: nw > 32),
    ("fractional reduction of a raw value above 2**53",
     lambda ow, obp, nw, nbp: obp > nbp and ow >= 54),
    ("a 64-bit side", lambda ow, obp, nw, nbp: ow >= 64 or nw >= 64),
    ("more than 32 fraction bits dropped", lambda ow, obp, nw, nbp: obp - nbp > 32),
]


def build_wide_vectors():
    rows = []
    tally = []
    stream = wide_stream(WIDE_SEED)
    for _label, ow, obp, nw, nbp in WIDE_GEOMETRIES:
        before = len(rows)
        edges = wide_edges(ow, obp, nw, nbp)
        for oa in ALL_ARITHS:
            for na in ALL_ARITHS:
                for rnd in ALL_ROUNDS:
                    for ovf in ALL_OVFS:
                        inputs = [(0, edge_id, value) for edge_id, value in edges]
                        inputs += [(1, k, next(stream) & ((1 << ow) - 1))
                                   for k in range(WIDE_SAMPLES)]
                        for kind, index, value in inputs:
                            expected = int(
                                quantize(bits_of(value, ow), ow, obp, oa, nw, nbp, na, rnd, ovf), 2
                            )
                            rows.append((ow, obp, oa, nw, nbp, na, rnd, ovf,
                                         kind, index, value, expected))
        tally.append((ow, obp, nw, nbp, len(edges), len(rows) - before))
    return rows, tally


def render_wide_file(rows, tally) -> str:
    head = [
        "# SPDX-License-Identifier: Apache-2.0",
        "# Copyright 2026 LogiMentor",
        "#",
        "# Expected values for lm_math_fi_pkg.f_lm_quantize at widths up to 64 bits,",
        "# replayed by sim/generic_domain/tb_quantize_wide_vectors.vhd.",
        "#",
        "# GENERATED FILE - do not edit by hand.",
        "#",
        "# HOW THESE WERE PRODUCED",
        "#   Every expected value is emitted by scripts/gen_format_vectors.py through",
        "#   the same two independent references as f_lm_quantize_vectors.txt, and",
        "#   only if both agree. The generator imports nothing from src/, model/ or js/.",
        "#",
        "#   Regenerate:      python scripts/gen_format_vectors.py",
        "#   Verify committed: python scripts/gen_format_vectors.py --check",
        "#",
        "# COVERAGE",
        "#   A wide source cannot be enumerated, so each geometry carries, for every",
        "#   combination of source signedness, destination signedness, rounding mode",
        "#   and overflow mode, two kinds of input:",
        "#     edges    every pattern of the bench's edge catalogue that applies to the",
        "#              geometry (zero, one, all ones, the MSB alone, the signed",
        "#              maximum, MSB and LSB, the ties in the dropped bits and their",
        "#              neighbours in both signs, and one past each saturation bound);",
        f"#     samples  {WIDE_SAMPLES} values per combination of one plain xorshift64",
        "#              stream (x ^= x << 13; x ^= x >> 7; x ^= x << 17, all modulo",
        "#              2**64) for the whole file, seeded from the testbench's own",
        f"#              seed and never re-seeded: it runs {WIDE_WARMUP} steps, then gives one",
        "#              sample per step, geometry by geometry in canonical order,",
        "#              each combination in canonical order, reduced to the source",
        "#              width.",
        "#   The testbench computes the edges and draws the samples itself and",
        "#   requires both, so this file supplies expected values only. The seed",
        "#   and the sampling policy are the testbench's, not this file's, and so",
        "#   is the order of the geometries: strictly increasing (old_w, old_bp,",
        "#   new_w, new_bp), which decides the block of the stream each receives,",
        "#   and in which the manifest must declare them. It also",
        "#   requires the geometries to cover classes it names, the rows of each",
        "#   geometry in canonical order, and exactly the row count that implies.",
        "#",
    ]
    for (label, ow, obp, nw, nbp), (_a, _b, _c, _d, n_edges, count) in zip(WIDE_GEOMETRIES, tally):
        head.append(f"#     ({ow},{obp}) -> ({nw},{nbp})  {n_edges:2d} edges  {count:5d} rows  {label}")
    head += [
        "#",
        "# FORMAT",
        "#   Lines beginning with '#!' are manifest directives:",
        "#     #! 0 <total>                                expected number of vectors",
        "#     #! 1 <old_w> <old_bp> <new_w> <new_bp> <n>  expected rows per geometry,",
        "#                                                 in canonical order, strictly",
        "#                                                 increasing (old_w, old_bp,",
        "#                                                 new_w, new_bp)",
        "#     #! 2 <seed>                                 the testbench's sample seed,",
        "#                                                 restated for readers exactly",
        "#                                                 once; a missing statement or",
        "#                                                 any other value fails",
        "#   Other lines beginning with '#' are prose. Every remaining line is one",
        "#   vector:",
        "#     old_width old_binpnt old_arith new_width new_binpnt new_arith",
        "#     rounding overflow kind index value expected",
        "#   where kind is 0 for an edge (index = edge id) and 1 for a sample",
        "#   (index = sample number), and value and expected are the source and",
        "#   destination bit patterns as 16 hex digits.",
        "#",
        f"#! 2 {WIDE_SEED:016X}",
        f"#! 0 {len(rows)}",
    ]
    for ow, obp, nw, nbp, _n_edges, count in tally:
        head.append(f"#! 1 {ow} {obp} {nw} {nbp} {count}")
    body = [" ".join(str(x) for x in row[:10]) + f" {row[10]:016X} {row[11]:016X}"
            for row in rows]
    return "\n".join(head + body) + "\n"


# ===========================================================================
# The wide entity vector file
#
# tb_wide_entities instantiates the four quantizing entities on wide formats,
# one instance per case, and replays this file against them. As for the wide
# f_lm_quantize file, the bench computes every input itself and requires it;
# this file supplies expected values only. Mirrored here from the bench:
#
#   cases    the bench's list, in its canonical order, strictly increasing
#            (entity, then every generic in the order WideCase lists them).
#            The file declares them in that order, and the bench rejects a
#            declaration that is not its own case at that position.
#   edges    per case, the edges the bench computes from the case alone: the
#            wide catalogue for format; every pairing (or, for mult_add,
#            every triple) of the six operand corners for the others; a product
#            the addend cancels, and one LSB either side, for mult_add; the two
#            Q1.31 reproducer pairs for the Q1.31 mult cases; the ties in the
#            dropped bits, on the first operand, for add_sub;
#   samples  ENTITY_SAMPLES per case from one plain xorshift64 stream for the
#            whole file, seeded from ENTITY_SEED and never re-seeded, taking
#            ENTITY_OPERANDS steps per sample (operands 1, 2 and 3 in that
#            order, each reduced to its width, an operand the entity does not
#            have reduced to zero), through the cases in canonical order.
#
# The seed, the sampling policy and the case order are the bench's; they are
# mirrored here, not shared, so a slip in either copy shows up in the bench.
# ===========================================================================

WIDE_ENTITY_FILE = GATE_DIR / "wide_entity_vectors.txt"

# The bench's C_SEED, C_SAMPLES, C_WARMUP and C_OPERANDS. The file header must
# restate the seed exactly once; the bench rejects a missing statement, a
# second one, and any other value.
ENTITY_SEED = 0xD1B54A32D192ED03
ENTITY_SAMPLES = 32
ENTITY_WARMUP = 8
ENTITY_OPERANDS = 3

# The entities, numbered in the bench's canonical order.
E_ADD_SUB, E_FORMAT, E_MULT, E_MULT_ADD = 0, 1, 2, 3
ENTITY_KIND_NAME = {E_ADD_SUB: "add_sub", E_FORMAT: "format", E_MULT: "mult",
                    E_MULT_ADD: "mult_add"}


class WideCase(NamedTuple):
    """One instance of tb_wide_entities. The field order is the canonical
    order's key; a field the entity does not have is zero."""
    entity: int
    aw: int
    abp: int
    at: int
    bw: int
    bbp: int
    bt: int
    cw: int
    cbp: int
    nw: int
    nbp: int
    nt: int
    rnd: int
    ovf: int
    direction: int


# The two Q1.31 x Q1.31 -> Q1.31 pairs on which a float64 product is off by
# one LSB from exact arithmetic: (edge id, name, operand 1, operand 2).
Q131_PAIRS = [
    (36, "q131_trunc_pair", 1501030296, 226166666),
    (37, "q131_round_pair", 1073754169, 2122434021),
]

ENTITY_CORNER_NAMES = WIDE_EDGE_NAMES[:6]


def wide_entity_cases() -> list[WideCase]:
    """The bench's cases, in its canonical order."""
    cases = []
    # add_sub (54,4) +/- (54,4) -> (54,2): every signedness, rounding mode and
    # overflow mode, both directions.
    for arith in ALL_ARITHS:
        for rnd in ALL_ROUNDS:
            for ovf in ALL_OVFS:
                for direction in (ADD, SUB):
                    cases.append(WideCase(E_ADD_SUB, 54, 4, arith, 54, 4, arith, 0, 0,
                                          54, 2, arith, rnd, ovf, direction))
    # format on the wide geometries: every signedness, rounding mode and
    # overflow mode.
    for _label, ow, obp, nw, nbp in WIDE_GEOMETRIES:
        for arith in ALL_ARITHS:
            for rnd in ALL_ROUNDS:
                for ovf in ALL_OVFS:
                    cases.append(WideCase(E_FORMAT, ow, obp, arith, 0, 0, 0, 0, 0,
                                          nw, nbp, arith, rnd, ovf, 0))
    # mult (30,28) x (30,28): every pair of operand signednesses, the result
    # signed unless both are unsigned; -> (32,28) truncated and rounded, each
    # with both overflow modes, and -> (60,56), the exact product.
    for at in ALL_ARITHS:
        for bt in ALL_ARITHS:
            nt = UNSIGNED if (at == UNSIGNED and bt == UNSIGNED) else SIGNED
            for rnd in (TRUNC_BITS, ROUND_EVEN):
                for ovf in ALL_OVFS:
                    cases.append(WideCase(E_MULT, 30, 28, at, 30, 28, bt, 0, 0,
                                          32, 28, nt, rnd, ovf, 0))
            cases.append(WideCase(E_MULT, 30, 28, at, 30, 28, bt, 0, 0,
                                  60, 56, nt, TRUNC_BITS, WRAP, 0))
    # mult Q1.31 x Q1.31 -> Q1.31, signed, truncated and rounded, each with both
    # overflow modes.
    for rnd in (TRUNC_BITS, ROUND_EVEN):
        for ovf in ALL_OVFS:
            cases.append(WideCase(E_MULT, 32, 31, SIGNED, 32, 31, SIGNED, 0, 0,
                                  32, 31, SIGNED, rnd, ovf, 0))
    # mult_add (24,12) x (24,12), whose product has binary point 24, with an
    # addend below it, (48,16) -> (32,10), and above it, (56,30) -> (64,28), an
    # output wider than the internal result: every signedness and overflow mode,
    # both directions, rounded down and to nearest away from zero.
    for arith in ALL_ARITHS:
        for cw, cbp, nw, nbp in ((48, 16, 32, 10), (56, 30, 64, 28)):
            for rnd in (FLOOR, ROUND_AWAY):
                for ovf in ALL_OVFS:
                    for direction in (ADD, SUB):
                        cases.append(WideCase(E_MULT_ADD, 24, 12, arith, 24, 12, arith, cw, cbp,
                                              nw, nbp, arith, rnd, ovf, direction))
    # mult_add (32,31) x (32,31) +/- (64,62) -> (32,31), a 64-bit product aligned
    # with its addend: every signedness and overflow mode, both directions,
    # rounded to nearest even, up and toward zero.
    for arith in ALL_ARITHS:
        for rnd in (ROUND_EVEN, CEIL, TRUNC_ZERO):
            for ovf in ALL_OVFS:
                for direction in (ADD, SUB):
                    cases.append(WideCase(E_MULT_ADD, 32, 31, arith, 32, 31, arith, 64, 62,
                                          32, 31, arith, rnd, ovf, direction))
    if any(a >= b for a, b in zip(cases, cases[1:])):
        raise SystemExit("wide_entity_cases() must list the cases in strictly increasing "
                         "canonical order, as tb_wide_entities requires")
    return cases


def entity_corner(width: int, corner: int) -> int:
    """Mirrors f_corner in tb_wide_pkg: the six patterns of any width."""
    return {
        0: 0,
        1: 1,
        2: (1 << width) - 1,
        3: 1 << (width - 1),
        4: (1 << (width - 1)) - 1,
        5: (1 << (width - 1)) | 1,
    }[corner]


def cancelling_operands(case: WideCase) -> list[tuple[int, int, int, int]]:
    """Mirrors edges 216 to 218 of f_case_edge in the bench: a product that is
    positive in either signedness, and the addend that cancels it exactly, then
    one LSB of the addend past it and one short of it."""
    a, b = 1 << (case.aw - 2), (1 << (case.bw - 1)) - 1
    shift = case.cbp - case.abp - case.bbp
    addend, dropped = (a * b << shift, 0) if shift >= 0 else divmod(a * b, 1 << -shift)
    if dropped:
        raise SystemExit("cancelling_operands(): the addend's format cannot hold the product")
    sign = 1 if case.direction == SUB else -1
    return [(216 + i, a, b, sign * (addend + offset) & ((1 << case.cw) - 1))
            for i, offset in enumerate((0, 1, -1))]


def wide_entity_edges(case: WideCase) -> list[tuple[int, int, int, int]]:
    """(edge id, operand 1, operand 2, operand 3) for every edge of the case,
    in edge id order. Mirrors f_case_edge_applies and f_case_edge in the bench."""
    if case.entity == E_FORMAT:
        return [(edge_id, value, 0, 0)
                for edge_id, value in wide_edges(case.aw, case.abp, case.nw, case.nbp)]
    if case.entity == E_MULT_ADD:
        return [(i * 36 + j * 6 + k, entity_corner(case.aw, i), entity_corner(case.bw, j),
                 entity_corner(case.cw, k))
                for i in range(6) for j in range(6) for k in range(6)] + cancelling_operands(case)
    edges = [(i * 6 + j, entity_corner(case.aw, i), entity_corner(case.bw, j), 0)
             for i in range(6) for j in range(6)]
    if case.entity == E_MULT and (case.aw, case.abp, case.bw, case.bbp) == (32, 31, 32, 31):
        edges += [(edge_id, a, b, 0) for edge_id, _name, a, b in Q131_PAIRS]
    if case.entity == E_ADD_SUB:
        ties = dict(wide_edges(case.aw, case.abp, case.nw, case.nbp))
        edges += [(30 + tie, ties[tie], 0, 0) for tie in range(6, 14) if tie in ties]
    return edges


def wide_entity_expectation(case: WideCase, a: int, b: int, c: int) -> int:
    if case.entity == E_FORMAT:
        bits = quantize(bits_of(a, case.aw), case.aw, case.abp, case.at,
                        case.nw, case.nbp, case.nt, case.rnd, case.ovf)
    elif case.entity == E_MULT:
        bits = mult(bits_of(a, case.aw), bits_of(b, case.bw),
                    case.aw, case.abp, case.at, case.bw, case.bbp, case.bt,
                    case.nw, case.nbp, case.nt, case.rnd, case.ovf)
    elif case.entity == E_ADD_SUB:
        bits = add_sub(bits_of(a, case.aw), bits_of(b, case.bw),
                       case.aw, case.abp, case.bw, case.bbp, case.at,
                       case.nw, case.nbp, case.nt, case.rnd, case.ovf, case.direction)
    else:
        bits = mult_add(bits_of(a, case.aw), bits_of(b, case.bw), bits_of(c, case.cw),
                        case.aw, case.abp, case.bw, case.bbp, case.cw, case.cbp,
                        case.at, case.nw, case.nbp, case.nt, case.rnd, case.ovf,
                        case.direction)
    return int(bits, 2)


def build_wide_entity_vectors():
    rows = []
    tally = []
    stream = wide_stream(ENTITY_SEED, ENTITY_WARMUP)
    for index, case in enumerate(wide_entity_cases()):
        before = len(rows)
        masks = ((1 << case.aw) - 1, (1 << case.bw) - 1, (1 << case.cw) - 1)
        inputs = [(0, edge_id, a, b, c) for edge_id, a, b, c in wide_entity_edges(case)]
        n_edges = len(inputs)
        for k in range(ENTITY_SAMPLES):
            a, b, c = (next(stream) & mask for mask in masks)
            inputs.append((1, k, a, b, c))
        for kind, edge_or_sample, a, b, c in inputs:
            rows.append((index, kind, edge_or_sample, a, b, c,
                         wide_entity_expectation(case, a, b, c)))
        tally.append((case, n_edges, len(rows) - before))
    return rows, tally


def render_wide_entity_file(rows, tally) -> str:
    per_entity = {}
    for case, _n_edges, count in tally:
        cases_seen, rows_seen = per_entity.get(case.entity, (0, 0))
        per_entity[case.entity] = (cases_seen + 1, rows_seen + count)
    head = [
        "# SPDX-License-Identifier: Apache-2.0",
        "# Copyright 2026 LogiMentor",
        "#",
        "# Expected values for the quantizing entities at widths up to 64 bits,",
        "# replayed by sim/generic_domain/tb_wide_entities.vhd.",
        "#",
        "# GENERATED FILE - do not edit by hand.",
        "#",
        "# HOW THESE WERE PRODUCED",
        "#   Every expected value is emitted by scripts/gen_format_vectors.py through",
        "#   the same two independent references as f_lm_quantize_vectors.txt, and",
        "#   only if both agree. The generator imports nothing from src/, model/ or js/.",
        "#",
        "#   Regenerate:      python scripts/gen_format_vectors.py",
        "#   Verify committed: python scripts/gen_format_vectors.py --check",
        "#",
        "# COVERAGE",
        "#   One case is one instance of the testbench, with its generics fixed. The",
        "#   testbench lists its cases and their canonical order itself; this file",
        "#   declares them in that order. Each case carries two kinds of input:",
        "#     edges    every edge the testbench computes for the case: the wide",
        "#              catalogue for format; every pairing, or for mult_add every",
        "#              triple, of the operand corners zero, one, all ones, the MSB",
        "#              alone, the signed maximum, and MSB and LSB, for the others;",
        "#              a product cancelled exactly, and one LSB either side, for",
        "#              mult_add; the two Q1.31 reproducer pairs for the Q1.31 mult",
        "#              cases; and",
        "#              the ties in the dropped bits, on the first operand, for",
        "#              add_sub;",
        f"#     samples  {ENTITY_SAMPLES} per case from one plain xorshift64 stream (x ^= x << 13;",
        "#              x ^= x >> 7; x ^= x << 17, all modulo 2**64) for the whole",
        "#              file, seeded from the testbench's own seed and never",
        f"#              re-seeded: it runs {ENTITY_WARMUP} steps, then takes {ENTITY_OPERANDS} steps per sample,",
        "#              operands 1, 2 and 3 in that order, each reduced to its width",
        "#              (an operand the entity does not have is zero), through the",
        "#              cases in canonical order.",
        "#   The testbench computes the edges and draws the samples itself and",
        "#   requires both, so this file supplies expected values only. The seed,",
        "#   the sampling policy and the case order are the testbench's, not this",
        "#   file's. It also requires the rows of each case in canonical order",
        "#   (kind, index), and exactly the row count that implies.",
        "#",
    ]
    for entity in sorted(per_entity):
        n_cases, n_rows = per_entity[entity]
        head.append(f"#     {ENTITY_KIND_NAME[entity]:9s} {n_cases:4d} cases  {n_rows:6d} rows")
    head += [
        "#",
        "# FORMAT",
        "#   Lines beginning with '#!' are manifest directives:",
        "#     #! 0 <total>    expected number of vectors",
        "#     #! 1 <case> <entity> <aw> <abp> <at> <bw> <bbp> <bt> <cw> <cbp>",
        "#          <nw> <nbp> <nt> <rounding> <overflow> <direction> <n>",
        "#                     one case and its expected row count, in canonical",
        "#                     order: case is its position, entity 0 add_sub,",
        "#                     1 format, 2 mult, 3 mult_add; a, b and c are the",
        "#                     operands and n the result, as width, binary point",
        "#                     and signedness; a field the entity lacks is zero",
        "#     #! 2 <seed>     the testbench's sample seed, restated for readers",
        "#                     exactly once; a missing statement or any other",
        "#                     value fails",
        "#   Other lines beginning with '#' are prose. Every remaining line is one",
        "#   vector:",
        "#     case kind index operand1 operand2 operand3 expected",
        "#   where kind is 0 for an edge (index = edge id) and 1 for a sample",
        "#   (index = sample number), and the operands and the expected result are",
        "#   bit patterns as 16 hex digits.",
        "#",
        f"#! 2 {ENTITY_SEED:016X}",
        f"#! 0 {len(rows)}",
    ]
    for index, (case, _n_edges, count) in enumerate(tally):
        head.append(f"#! 1 {index} " + " ".join(str(field) for field in case) + f" {count}")
    body = [f"{row[0]} {row[1]} {row[2]} {row[3]:016X} {row[4]:016X} {row[5]:016X} {row[6]:016X}"
            for row in rows]
    return "\n".join(head + body) + "\n"


# ===========================================================================
# The entity testbench
# ===========================================================================

W4 = [0, 1, 5, 7, 8, 15]
W1 = [0, 1]


def _fmt(tag, note, ow, obp, nw, nbp, arith, rnd, ovf, values):
    return dict(kind="format", tag=tag, note=note, ow=ow, obp=obp, nw=nw, nbp=nbp,
                arith=arith, rnd=rnd, ovf=ovf, values=[(v,) for v in values])


def _mul(tag, note, aw, abp, bw, bbp, nw, nbp, arith, rnd, ovf, values):
    return dict(kind="mult", tag=tag, note=note, aw=aw, abp=abp, bw=bw, bbp=bbp,
                nw=nw, nbp=nbp, arith=arith, rnd=rnd, ovf=ovf, values=values)


def _as(tag, note, aw, abp, bw, bbp, nw, nbp, arith, rnd, ovf, direction, values):
    return dict(kind="add_sub", tag=tag, note=note, aw=aw, abp=abp, bw=bw, bbp=bbp,
                nw=nw, nbp=nbp, arith=arith, rnd=rnd, ovf=ovf, direction=direction,
                values=values)


def _ma(tag, note, aw, abp, bw, bbp, cw, cbp, nw, nbp, arith, rnd, ovf, direction, values):
    return dict(kind="mult_add", tag=tag, note=note, aw=aw, abp=abp, bw=bw, bbp=bbp,
                cw=cw, cbp=cbp, nw=nw, nbp=nbp, arith=arith, rnd=rnd, ovf=ovf,
                direction=direction, values=values)


def _pairs(xs, ys):
    return [(a, b) for a in xs for b in ys]


def _triples(xs, ys, zs):
    return [(a, b, c) for a in xs for b in ys for c in zs]


ENTITY_CASES = [
    # --- lm_math_fi_format ---------------------------------------------------
    _fmt("f_ordinary_u", "ordinary narrowing", 6, 2, 4, 1, UNSIGNED, ROUND_EVEN, SATURATE, [0, 1, 22, 37, 63]),
    _fmt("f_ordinary_s", "ordinary narrowing", 6, 2, 4, 1, SIGNED, ROUND_EVEN, SATURATE, [0, 1, 22, 37, 63]),
    _fmt("f_bpeq_u", "binary point equal to the width", 4, 4, 4, 4, UNSIGNED, ROUND_EVEN, SATURATE, W4),
    _fmt("f_bpeq_s", "binary point equal to the width", 4, 4, 4, 4, SIGNED, ROUND_EVEN, SATURATE, W4),
    _fmt("f_bpgt_src_u", "binary point above the width, source", 4, 8, 4, 2, UNSIGNED, TRUNC_BITS, WRAP, W4),
    _fmt("f_bpgt_src_s", "binary point above the width, source", 4, 8, 4, 2, SIGNED, TRUNC_BITS, WRAP, W4),
    _fmt("f_bpgt_dst_u", "binary point above the width, destination", 4, 2, 4, 8, UNSIGNED, ROUND_AWAY, SATURATE, W4),
    _fmt("f_bpgt_dst_s", "binary point above the width, destination", 4, 2, 4, 8, SIGNED, ROUND_AWAY, SATURATE, W4),
    _fmt("f_bpgt_both_s", "binary point above the width, both sides", 4, 8, 4, 6, SIGNED, ROUND_EVEN, SATURATE, W4),
    _fmt("f_disj_above_s", "disjoint weights, destination above source", 4, 8, 4, 0, SIGNED, ROUND_AWAY, SATURATE, W4),
    _fmt("f_disj_below_u", "disjoint weights, destination below source", 4, 0, 4, 8, UNSIGNED, TRUNC_BITS, SATURATE, W4),
    _fmt("f_overlap1_u", "exactly one bit of weight overlap", 4, 4, 4, 1, UNSIGNED, ROUND_EVEN, WRAP, W4),
    _fmt("f_w1_u", "width 1 unsigned, binary point equal to the width", 1, 1, 1, 1, UNSIGNED, ROUND_EVEN, SATURATE, W1),
    _fmt("f_w1_s", "width 1 signed, binary point equal to the width", 1, 1, 1, 1, SIGNED, ROUND_EVEN, SATURATE, W1),
    _fmt("f_w1_from_wide_s", "width 1 signed destination from a wider source", 4, 3, 1, 1, SIGNED, ROUND_EVEN, SATURATE, W4),
    _fmt("f_w1_to_wide_s", "width 1 signed source into a wider destination", 1, 3, 4, 1, SIGNED, ROUND_EVEN, SATURATE, W1),
    # --- lm_math_fi_mult -----------------------------------------------------
    _mul("m_ordinary_s", "ordinary narrowing", 4, 1, 4, 1, 6, 2, SIGNED, ROUND_EVEN, SATURATE,
         _pairs((0, 1, 7, 8, 15), (1, 15))),
    _mul("m_bpeq_u", "binary point equal to the width", 4, 4, 4, 4, 4, 4, UNSIGNED, ROUND_EVEN, SATURATE,
         _pairs((0, 3, 15), (0, 5, 15))),
    _mul("m_bpeq_s", "binary point equal to the width", 4, 4, 4, 4, 4, 4, SIGNED, ROUND_EVEN, SATURATE,
         _pairs((0, 3, 15), (0, 5, 15))),
    _mul("m_bpgt_s", "binary point above the width", 4, 6, 4, 6, 4, 8, SIGNED, TRUNC_BITS, WRAP,
         _pairs((0, 1, 7, 8), (1, 15))),
    _mul("m_bpgt_dst_u", "binary point above the width, destination", 4, 1, 4, 1, 4, 9, UNSIGNED, ROUND_EVEN, SATURATE,
         _pairs((0, 1, 15), (1, 15))),
    _mul("m_disj_below_u", "disjoint weights, destination below source", 4, 0, 4, 0, 4, 12, UNSIGNED, TRUNC_BITS, SATURATE,
         _pairs((0, 1, 15), (1, 15))),
    _mul("m_disj_above_s", "disjoint weights, destination above source", 4, 8, 4, 8, 4, 0, SIGNED, ROUND_AWAY, SATURATE,
         _pairs((0, 1, 8, 15), (1, 15))),
    _mul("m_overlap1_u", "exactly one bit of weight overlap", 4, 4, 4, 4, 4, 1, UNSIGNED, ROUND_EVEN, WRAP,
         _pairs((0, 3, 15), (5, 15))),
    _mul("m_w1_u", "width 1 unsigned", 1, 1, 1, 1, 1, 1, UNSIGNED, ROUND_EVEN, SATURATE, _pairs(W1, W1)),
    _mul("m_w1_s", "width 1 signed", 1, 1, 1, 1, 1, 1, SIGNED, ROUND_EVEN, SATURATE, _pairs(W1, W1)),
    # --- lm_math_fi_add_sub --------------------------------------------------
    _as("a_ordinary_s", "ordinary narrowing", 4, 1, 4, 1, 6, 2, SIGNED, ROUND_EVEN, WRAP, ADD,
        _pairs((0, 1, 8, 15), (1, 7, 15))),
    _as("a_bpeq_u", "binary point equal to the width", 4, 4, 4, 4, 4, 4, UNSIGNED, ROUND_EVEN, WRAP, ADD,
        _pairs((0, 1, 15), (0, 7, 15))),
    _as("a_bpeq_s", "binary point equal to the width", 4, 4, 4, 4, 4, 4, SIGNED, ROUND_EVEN, WRAP, ADD,
        _pairs((0, 1, 15), (0, 7, 15))),
    _as("a_bpgt_s", "binary point above the width", 4, 8, 4, 6, 4, 9, SIGNED, ROUND_EVEN, WRAP, SUB,
        _pairs((0, 1, 8, 15), (1, 15))),
    _as("a_bpgt_src_u", "binary point above the width, source", 4, 6, 4, 6, 4, 2, UNSIGNED, TRUNC_BITS, WRAP, ADD,
        _pairs((0, 1, 15), (1, 15))),
    _as("a_disj_below_u", "disjoint weights, destination below source", 4, 0, 4, 0, 4, 10, UNSIGNED, TRUNC_BITS, WRAP, ADD,
        _pairs((0, 1, 15), (1, 15))),
    _as("a_disj_above_s", "disjoint weights, destination above source", 4, 8, 4, 8, 4, 0, SIGNED, ROUND_AWAY, WRAP, ADD,
        _pairs((0, 1, 8, 15), (1, 15))),
    _as("a_overlap1_u", "exactly one bit of weight overlap", 4, 4, 4, 4, 4, 1, UNSIGNED, ROUND_EVEN, WRAP, ADD,
        _pairs((0, 3, 15), (5, 15))),
    _as("a_w1_u", "width 1 unsigned", 1, 1, 1, 1, 1, 1, UNSIGNED, ROUND_EVEN, WRAP, ADD, _pairs(W1, W1)),
    _as("a_w1_s", "width 1 signed", 1, 1, 1, 1, 1, 1, SIGNED, ROUND_EVEN, WRAP, ADD, _pairs(W1, W1)),
    _as("a_sub_above_u", "unsigned subtract above zero", 4, 0, 4, 0, 4, 0, UNSIGNED, TRUNC_BITS, WRAP, SUB,
        [(15, 1), (8, 3), (9, 8), (15, 0)]),
    _as("a_sub_zero_u", "unsigned subtract to zero", 4, 1, 4, 2, 6, 2, UNSIGNED, TRUNC_BITS, WRAP, SUB,
        [(0, 0), (1, 2), (7, 14)]),
    _as("a_sat_narrow_u", "sum above the range saturates", 4, 0, 4, 0, 4, 0, UNSIGNED, TRUNC_BITS, SATURATE, ADD,
        [(15, 1), (7, 8), (15, 15)]),
    _as("a_sat_narrow_s", "sum outside the range saturates", 4, 0, 4, 0, 4, 0, SIGNED, TRUNC_BITS, SATURATE, ADD,
        [(7, 1), (8, 15), (7, 8)]),
    _as("a_sat_wide_s", "sum outside the range of a wider output saturates",
        4, 0, 4, 0, 6, 3, SIGNED, TRUNC_BITS, SATURATE, ADD, [(7, 1), (8, 15), (7, 8)]),
    _as("a_sub_sat_u", "unsigned subtract below zero saturates to 0",
        4, 0, 4, 0, 4, 0, UNSIGNED, TRUNC_BITS, SATURATE, SUB, [(0, 1), (3, 5), (0, 15), (15, 0)]),
    _as("a_sub_sat_wide_u", "unsigned subtract below zero saturates to 0 in a wider output",
        4, 0, 4, 0, 8, 0, UNSIGNED, TRUNC_BITS, SATURATE, SUB, [(0, 1), (3, 5), (0, 15), (15, 0)]),
    _as("a_sub_wrap_u", "unsigned subtract below zero wraps modulo the output width", 4, 0, 4, 0, 4, 0, UNSIGNED, TRUNC_BITS, WRAP, SUB,
        [(0, 1), (3, 5), (0, 15)]),
    _as("a_sub_wide_u", "unsigned subtract below zero wraps modulo a wider output's width",
        4, 0, 4, 0, 8, 0, UNSIGNED, TRUNC_BITS, WRAP, SUB, [(0, 1), (3, 5), (0, 15)]),
    _as("a_sub_round_u", "unsigned subtract below zero is rounded toward zero, then wraps",
        4, 2, 4, 2, 4, 0, UNSIGNED, TRUNC_ZERO, WRAP, SUB, [(0, 1), (0, 4), (3, 9), (0, 15)]),
    # --- lm_math_fi_mult_add -------------------------------------------------
    _ma("ma_bpeq_u", "binary point equal to the width everywhere",
        4, 4, 4, 4, 8, 8, 8, 8, UNSIGNED, ROUND_EVEN, SATURATE, ADD,
        _triples((0, 3, 15), (0, 15), (0, 129, 255))),
    _ma("ma_bpeq_s", "binary point equal to the width everywhere",
        4, 4, 4, 4, 8, 8, 8, 8, SIGNED, ROUND_EVEN, SATURATE, ADD,
        _triples((0, 3, 15), (0, 15), (0, 129, 255))),
    _ma("ma_bpgt_ops_s", "binary point above the width on the operands",
        4, 6, 4, 6, 8, 2, 8, 4, SIGNED, ROUND_EVEN, SATURATE, ADD,
        _triples((0, 1, 8, 15), (1, 15), (0, 200))),
    _ma("ma_bpgt_addend_s", "binary point above the width on the addend, subtract",
        4, 1, 4, 1, 8, 12, 8, 4, SIGNED, ROUND_EVEN, SATURATE, SUB,
        _triples((0, 1, 8), (1, 15), (0, 129, 255))),
    _ma("ma_bpgt_all_u", "binary point above the width everywhere",
        4, 6, 4, 6, 8, 12, 8, 14, UNSIGNED, ROUND_AWAY, WRAP, ADD,
        _triples((0, 1, 15), (1, 15), (0, 255))),
    _ma("ma_bpgt_out_s", "binary point above the width on the output only",
        4, 1, 4, 1, 8, 1, 4, 9, SIGNED, ROUND_EVEN, SATURATE, ADD,
        _triples((0, 1, 8), (1, 15), (0, 200))),
    _ma("ma_disj_below_u", "disjoint weights, destination below source",
        4, 0, 4, 0, 8, 0, 4, 14, UNSIGNED, TRUNC_BITS, SATURATE, ADD,
        _triples((0, 1, 15), (1, 15), (0, 255))),
    _ma("ma_disj_above_s", "disjoint weights, destination above source",
        4, 8, 4, 8, 8, 10, 4, 0, SIGNED, ROUND_AWAY, SATURATE, ADD,
        _triples((0, 1, 8), (1, 15), (0, 255))),
    _ma("ma_overlap1_u", "exactly one bit of weight overlap",
        4, 4, 4, 4, 8, 8, 4, 5, UNSIGNED, ROUND_EVEN, WRAP, ADD,
        _triples((0, 3, 15), (5, 15), (0, 255))),
    _ma("ma_w1_u", "width 1 unsigned everywhere",
        1, 1, 1, 1, 1, 1, 1, 1, UNSIGNED, ROUND_EVEN, SATURATE, ADD, _triples(W1, W1, W1)),
    _ma("ma_w1_s", "width 1 signed everywhere",
        1, 1, 1, 1, 1, 1, 1, 1, SIGNED, ROUND_EVEN, SATURATE, ADD, _triples(W1, W1, W1)),
    _ma("ma_sub_above_u", "unsigned subtract above zero",
        4, 0, 4, 0, 8, 0, 8, 0, UNSIGNED, ROUND_EVEN, SATURATE, SUB,
        [(15, 15, 1), (3, 5, 2), (1, 1, 0), (15, 15, 224)]),
    _ma("ma_sub_zero_u", "unsigned subtract to zero",
        4, 0, 4, 0, 8, 1, 8, 1, UNSIGNED, ROUND_EVEN, SATURATE, SUB,
        [(0, 0, 0), (3, 5, 30), (15, 8, 240)]),
    _ma("ma_sub_sat_u", "unsigned subtract below zero saturates to 0",
        4, 0, 4, 0, 8, 0, 8, 0, UNSIGNED, ROUND_EVEN, SATURATE, SUB,
        [(0, 0, 1), (1, 1, 3), (3, 5, 16), (0, 15, 255)]),
    _ma("ma_sub_sat_wide_u", "unsigned subtract below zero saturates to 0 in a wider output",
        4, 0, 4, 0, 4, 0, 16, 0, UNSIGNED, ROUND_EVEN, SATURATE, SUB,
        [(0, 0, 1), (1, 1, 3), (0, 15, 15)]),
    _ma("ma_sub_wrap_u", "unsigned subtract below zero wraps modulo the output width",
        4, 0, 4, 0, 8, 0, 8, 0, UNSIGNED, ROUND_EVEN, WRAP, SUB,
        [(0, 0, 1), (1, 1, 3), (0, 15, 255)]),
    _ma("ma_sub_wide_u", "unsigned subtract below zero wraps modulo a wider output's width",
        4, 0, 4, 0, 8, 0, 20, 0, UNSIGNED, ROUND_EVEN, WRAP, SUB,
        [(0, 0, 1), (1, 1, 3), (0, 15, 255)]),
    _ma("ma_sub_round_u", "unsigned subtract below zero is rounded away from zero, then wraps",
        4, 1, 4, 1, 8, 3, 8, 1, UNSIGNED, ROUND_AWAY, WRAP, SUB,
        [(0, 0, 1), (0, 0, 2), (1, 1, 6), (3, 3, 255)]),
]

ENTITY_OF = {"format": "lm_math_fi_format", "mult": "lm_math_fi_mult",
             "add_sub": "lm_math_fi_add_sub", "mult_add": "lm_math_fi_mult_add"}


def case_geometry(case):
    """The (source, destination) geometry a case exercises, for classification.
    For the arithmetic modules the source is the widest operand format."""
    if case["kind"] == "format":
        return case["ow"], case["obp"], case["nw"], case["nbp"]
    return case["aw"], case["abp"], case["nw"], case["nbp"]


def entity_expectation(case, vals) -> str:
    kind = case["kind"]
    if kind == "format":
        return quantize(bits_of(vals[0], case["ow"]), case["ow"], case["obp"],
                        case["arith"], case["nw"], case["nbp"], case["arith"],
                        case["rnd"], case["ovf"])
    if kind == "mult":
        return mult(bits_of(vals[0], case["aw"]), bits_of(vals[1], case["bw"]),
                    case["aw"], case["abp"], case["arith"],
                    case["bw"], case["bbp"], case["arith"],
                    case["nw"], case["nbp"], case["arith"], case["rnd"], case["ovf"])
    if kind == "add_sub":
        return add_sub(bits_of(vals[0], case["aw"]), bits_of(vals[1], case["bw"]),
                       case["aw"], case["abp"], case["bw"], case["bbp"],
                       case["arith"], case["nw"], case["nbp"], case["arith"],
                       case["rnd"], case["ovf"], case["direction"])
    return mult_add(bits_of(vals[0], case["aw"]), bits_of(vals[1], case["bw"]),
                    bits_of(vals[2], case["cw"]),
                    case["aw"], case["abp"], case["bw"], case["bbp"],
                    case["cw"], case["cbp"], case["arith"], case["nw"], case["nbp"],
                    case["arith"], case["rnd"], case["ovf"], case["direction"])


def _geometry_text(case) -> str:
    dst = f'({case["nw"]},{case["nbp"]})'
    if case["kind"] == "format":
        return f'({case["ow"]},{case["obp"]}) -> {dst}'
    if case["kind"] == "mult":
        return f'({case["aw"]},{case["abp"]})x({case["bw"]},{case["bbp"]}) -> {dst}'
    sign = "+" if case["direction"] == ADD else "-"
    if case["kind"] == "add_sub":
        return f'({case["aw"]},{case["abp"]}){sign}({case["bw"]},{case["bbp"]}) -> {dst}'
    return (f'({case["aw"]},{case["abp"]})x({case["bw"]},{case["bbp"]})'
            f'{sign}({case["cw"]},{case["cbp"]}) -> {dst}')


def coverage_matrix():
    """Per-entity family coverage, derived from the committed cases."""
    matrix = {e: set() for e in ENTITY_OF.values()}
    for case in ENTITY_CASES:
        ow, obp, nw, nbp = case_geometry(case)
        matrix[ENTITY_OF[case["kind"]]].update(families(ow, obp, nw, nbp))
    signedness = {e: set() for e in ENTITY_OF.values()}
    for case in ENTITY_CASES:
        ow, obp, nw, nbp = case_geometry(case)
        if "width_1" in families(ow, obp, nw, nbp):
            signedness[ENTITY_OF[case["kind"]]].add(ARITH_TAG[case["arith"]])
    return matrix, signedness


def render_entity_tb() -> str:
    decls, insts, steps = [], [], []
    n_checks = 0

    for case in ENTITY_CASES:
        tag, kind = case["tag"], case["kind"]
        if kind == "format":
            decls += [
                f'  signal s_{tag}_din  : std_logic_vector({case["ow"] - 1} downto 0) := (others => \'0\');',
                f'  signal s_{tag}_dout : std_logic_vector({case["nw"] - 1} downto 0);',
            ]
            insts.append(f"""  inst_{tag} : entity lm_math_fi_lib.lm_math_fi_format
    generic map(g_din_w => {case['ow']}, g_din_binpnt => {case['obp']},
                g_dout_w => {case['nw']}, g_dout_binpnt => {case['nbp']},
                g_pipe_stages => 0, g_round_mode => {ROUND_NAME[case['rnd']]},
                g_overflow => {OVF_NAME[case['ovf']]},
                g_representation => {ARITH_NAME[case['arith']]})
    port map(clk_i => clk_tb, ce_i => '1', din_i => s_{tag}_din, dout_o => s_{tag}_dout);
""")
        elif kind in ("mult", "add_sub"):
            decls += [
                f'  signal s_{tag}_a    : std_logic_vector({case["aw"] - 1} downto 0) := (others => \'0\');',
                f'  signal s_{tag}_b    : std_logic_vector({case["bw"] - 1} downto 0) := (others => \'0\');',
                f'  signal s_{tag}_dout : std_logic_vector({case["nw"] - 1} downto 0);',
            ]
            if kind == "mult":
                insts.append(f"""  inst_{tag} : entity lm_math_fi_lib.lm_math_fi_mult
    generic map(g_din_a_w => {case['aw']}, g_din_a_binpnt => {case['abp']},
                g_din_b_w => {case['bw']}, g_din_b_binpnt => {case['bbp']},
                g_dout_w => {case['nw']}, g_dout_binpnt => {case['nbp']},
                g_round_mode => {ROUND_NAME[case['rnd']]},
                g_din_a_type => {ARITH_NAME[case['arith']]},
                g_din_b_type => {ARITH_NAME[case['arith']]},
                g_dout_type => {ARITH_NAME[case['arith']]},
                g_overflow => {OVF_NAME[case['ovf']]}, g_pipe_stages => 0)
    port map(clk_i => clk_tb, ce_i => '1', din1_i => s_{tag}_a, din2_i => s_{tag}_b,
             dout_o => s_{tag}_dout);
""")
            else:
                insts.append(f"""  inst_{tag} : entity lm_math_fi_lib.lm_math_fi_add_sub
    generic map(g_direction => {DIR_NAME[case['direction']]},
                g_representation => {ARITH_NAME[case['arith']]},
                g_pipeline_input => 0, g_pipeline_output => 0,
                g_din1_w => {case['aw']}, g_din1_binpnt => {case['abp']},
                g_din2_w => {case['bw']}, g_din2_binpnt => {case['bbp']},
                g_dout_w => {case['nw']}, g_dout_binpnt => {case['nbp']},
                g_round_mode => {ROUND_NAME[case['rnd']]},
                g_overflow => {OVF_NAME[case['ovf']]})
    port map(clk_i => clk_tb, ce_i => '1', sel_add_i => '1',
             din1_i => s_{tag}_a, din2_i => s_{tag}_b, dout_o => s_{tag}_dout);
""")
        else:
            decls += [
                f'  signal s_{tag}_a    : std_logic_vector({case["aw"] - 1} downto 0) := (others => \'0\');',
                f'  signal s_{tag}_b    : std_logic_vector({case["bw"] - 1} downto 0) := (others => \'0\');',
                f'  signal s_{tag}_c    : std_logic_vector({case["cw"] - 1} downto 0) := (others => \'0\');',
                f'  signal s_{tag}_dout : std_logic_vector({case["nw"] - 1} downto 0);',
            ]
            insts.append(f"""  inst_{tag} : entity lm_math_fi_lib.lm_math_fi_mult_add
    generic map(g_din_a_w => {case['aw']}, g_din_a_binpnt => {case['abp']},
                g_din_b_w => {case['bw']}, g_din_b_binpnt => {case['bbp']},
                g_din_c_w => {case['cw']}, g_din_c_binpnt => {case['cbp']},
                g_dout_w => {case['nw']}, g_dout_binpnt => {case['nbp']},
                g_add_sub => {DIR_NAME[case['direction']]},
                g_round_mode => {ROUND_NAME[case['rnd']]},
                g_representation => {ARITH_NAME[case['arith']]},
                g_overflow => {OVF_NAME[case['ovf']]}, g_pipe_stages => 0)
    port map(clk_i => clk_tb, ce_i => '1', din1_i => s_{tag}_a, din2_i => s_{tag}_b,
             din3_i => s_{tag}_c, dout_o => s_{tag}_dout);
""")

    for case in ENTITY_CASES:
        tag = case["tag"]
        geometry = _geometry_text(case)
        steps.append(f'    -- {case["note"]}: {ARITH_TAG[case["arith"]]}{geometry}')
        for vals in case["values"]:
            expected = entity_expectation(case, vals)
            if case["kind"] == "format":
                steps.append(f'    s_{tag}_din <= "{bits_of(vals[0], case["ow"])}";')
            elif case["kind"] in ("mult", "add_sub"):
                steps.append(f'    s_{tag}_a <= "{bits_of(vals[0], case["aw"])}";'
                             f' s_{tag}_b <= "{bits_of(vals[1], case["bw"])}";')
            else:
                steps.append(f'    s_{tag}_a <= "{bits_of(vals[0], case["aw"])}";'
                             f' s_{tag}_b <= "{bits_of(vals[1], case["bw"])}";'
                             f' s_{tag}_c <= "{bits_of(vals[2], case["cw"])}";')
            steps.append("    p_settle(clk_tb);")
            label = (f'{case["note"]} {ARITH_TAG[case["arith"]]}{geometry} '
                     f'in={"/".join(str(v) for v in vals)}')
            steps.append(f'    p_check_slv(s_{tag}_dout, "{expected}", "{label}");')
            n_checks += 1
        steps.append("")

    matrix, w1_sign = coverage_matrix()
    cov_lines = ["-- COVERAGE, derived from the cases below:"]
    for entity in ENTITY_OF.values():
        present = [f for f in REQUIRED_FAMILIES if f in matrix[entity]]
        missing = [f for f in REQUIRED_FAMILIES if f not in matrix[entity]]
        cov_lines.append(f"--   {entity}")
        cov_lines.append(f"--     families: {', '.join(present) if present else 'none'}")
        if missing:
            cov_lines.append(f"--     NOT covered here: {', '.join(missing)}")
        cov_lines.append(f"--     width-1 signedness: "
                         f"{', '.join(sorted(w1_sign[entity])) if w1_sign[entity] else 'none'}")

    newline = "\n"
    return f"""-- SPDX-License-Identifier: Apache-2.0
-- Copyright 2026 LogiMentor
--
-- GENERATED FILE - do not edit by hand.
-- Produced by scripts/gen_format_vectors.py; the generic-domain gate runs that
-- script with --check on every invocation, so an edit here fails the gate.
--
-- Value checks for every quantizing entity at degenerate binary points.
--
-- A binary point equal to or greater than its width is a legal fixed-point
-- format: every bit is fractional and the point sits outside the word. Nothing
-- constrains a binary point against a width, so every module must produce the
-- right answer for one, not merely elaborate. tb_legal_sweep covers elaboration;
-- this testbench covers the results.
--
{newline.join(cov_lines)}
--
-- HOW THE EXPECTED VALUES WERE PRODUCED
--   By scripts/gen_format_vectors.py, which computes the arithmetic from the
--   documented semantics using arbitrary-precision integers and fractions.
--   Decoding, rescaling, rounding and overflow are implemented twice, in two
--   references that share none of that arithmetic, and it refuses to emit
--   unless both agree on every bit string. The composition of each operation is
--   written once; the gate's comparison against the RTL is what checks it. The
--   generator imports nothing from src/, model/ or js/.
--
--   For the three arithmetic modules the composition is: the exact sum,
--   difference, product or product-sum, then one quantization into the output
--   format. An unsigned subtraction can therefore go negative before it is
--   quantized: saturation clamps it to 0, and wrapping reduces it modulo two to
--   the output width. Both references share that composition, so the doubling
--   catches an arithmetic slip in decode, rescale, rounding or overflow, not a
--   shared misreading of what a module does.

library ieee;
use ieee.std_logic_1164.all;

library lm_math_fi_lib;
use lm_math_fi_lib.lm_math_fi_pkg.all;
use lm_math_fi_lib.tb_lm_math_fi_test_pkg.all;

entity tb_degenerate_formats is
end entity tb_degenerate_formats;

architecture a_tb of tb_degenerate_formats is
  signal s_done  : boolean := false;
  signal clk_tb  : std_logic := '0';

{newline.join(decls)}

  -- Settle long enough for the modules with a registered stage (mult and
  -- mult_add are one clock; format and add_sub are combinational here).
  procedure p_settle(signal clk : in std_logic) is
  begin
    wait until rising_edge(clk);
    wait until rising_edge(clk);
    wait for 1 ns;
  end procedure;

begin

  proc_clk : process
  begin
    while not s_done loop
      clk_tb <= '0';
      wait for C_TB_CLK_PERIOD / 2;
      clk_tb <= '1';
      wait for C_TB_CLK_PERIOD / 2;
    end loop;
    clk_tb <= '0';
    wait;
  end process proc_clk;

{newline.join(insts)}
  proc_main : process
  begin
{newline.join(steps)}
    report "TEST PASSED: tb_degenerate_formats ({n_checks} checks)" severity note;
    s_done <= true;
    wait;
  end process proc_main;

end architecture a_tb;
"""


def print_coverage(rows, tally) -> None:
    matrix, w1_sign = coverage_matrix()
    print("Entity value-check coverage, derived from ENTITY_CASES:")
    print(f"  {'entity':22s} {'families covered':60s} width-1 signedness")
    for entity in ENTITY_OF.values():
        present = [f for f in REQUIRED_FAMILIES if f in matrix[entity]]
        signs = ", ".join(sorted(w1_sign[entity])) or "none"
        print(f"  {entity:22s} {', '.join(present):60s} {signs}")
        missing = [f for f in REQUIRED_FAMILIES if f not in matrix[entity]]
        if missing:
            print(f"  {'':22s} NOT covered: {', '.join(missing)}")
    print()
    print(f"Entity value checks: {sum(len(c['values']) for c in ENTITY_CASES)}")
    print(f"Vector rows: {len(rows)} over {len(tally)} geometries")
    print("Vector geometry families:")
    for _label, ow, obp, nw, nbp in VECTOR_GEOMETRIES:
        print(f"  ({ow},{obp}) -> ({nw},{nbp})  {', '.join(families(ow, obp, nw, nbp))}")
    covered = set()
    for _label, ow, obp, nw, nbp in VECTOR_GEOMETRIES:
        covered.update(families(ow, obp, nw, nbp))
    missing = [f for f in REQUIRED_FAMILIES if f not in covered]
    print(f"Vector families missing: {', '.join(missing) if missing else 'none'}")
    print(f"Binary points used by committed vectors: "
          f"{sorted({g[2] for g in VECTOR_GEOMETRIES} | {g[4] for g in VECTOR_GEOMETRIES})}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true",
                        help="Regenerate in memory and fail if either committed file differs.")
    parser.add_argument("--coverage", action="store_true",
                        help="Print the derived coverage matrix and exit.")
    args = parser.parse_args()

    rows, tally = build_vectors()
    vector_text = render_vector_file(rows, tally)
    wide_rows, wide_tally = build_wide_vectors()
    wide_text = render_wide_file(wide_rows, wide_tally)
    entity_rows, entity_tally = build_wide_entity_vectors()
    wide_entity_text = render_wide_entity_file(entity_rows, entity_tally)
    entity_text = render_entity_tb()

    if _DISAGREEMENTS:
        print("error: the two references disagree; nothing was written:",
              file=sys.stderr)
        for line in _DISAGREEMENTS[:10]:
            print(f"  {line}", file=sys.stderr)
        return 2

    if args.coverage:
        print_coverage(rows, tally)
        return 0

    targets = [(VECTOR_FILE, vector_text), (WIDE_VECTOR_FILE, wide_text),
               (WIDE_ENTITY_FILE, wide_entity_text), (ENTITY_TB_FILE, entity_text)]

    if args.check:
        failed = False
        for path, text in targets:
            rel = path.relative_to(ROOT).as_posix()
            if not path.is_file():
                print(f"error: {rel} is missing; run scripts/gen_format_vectors.py",
                      file=sys.stderr)
                failed = True
                continue
            if path.read_bytes() != text.encode("utf-8"):
                print(f"error: {rel} does not match the generator; regenerate it with "
                      "'python scripts/gen_format_vectors.py'", file=sys.stderr)
                failed = True
        if failed:
            return 1
        print(f"format expectations up to date: {len(rows)} vectors over "
              f"{len(VECTOR_GEOMETRIES)} geometries, {len(wide_rows)} wide vectors over "
              f"{len(WIDE_GEOMETRIES)} geometries, {len(entity_rows)} wide entity vectors "
              f"over {len(entity_tally)} cases and "
              f"{sum(len(c['values']) for c in ENTITY_CASES)} entity checks, "
              f"{_AGREED} expectations each computed twice with no disagreement")
        return 0

    for path, text in targets:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        print(f"wrote {path.relative_to(ROOT).as_posix()}")
    print(f"{len(rows)} vectors over {len(VECTOR_GEOMETRIES)} geometries, "
          f"{len(wide_rows)} wide vectors over {len(WIDE_GEOMETRIES)} geometries, "
          f"{len(entity_rows)} wide entity vectors over {len(entity_tally)} cases and "
          f"{sum(len(c['values']) for c in ENTITY_CASES)} entity checks; "
          f"{_AGREED} expectations each computed twice with no disagreement")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
