# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 LogiMentor

"""The exact model against the vector generator's two references.

scripts/gen_format_vectors.py computes every committed RTL expectation twice,
with RefA and RefB, and the gate replays those expectations against the RTL.
The model shares no code with the generator: it is written from the documented
semantics, and it composes the arithmetic its own way, in growing formats,
where the generator aligns integers to a common binary point. These tests require the model
to give RefA's result and RefB's result on every narrow geometry in full, on
every narrow entity case, on every wide geometry and on every wide entity
case, with the same inputs the generator uses.

The dependency is one way: these tests import the generator by path, and the
generator imports nothing from model/.
"""

from __future__ import annotations

import ast
import importlib.util
import pathlib
import sys
import unittest

from lm_math_fi_model import FiFormat, add, bits, mul, mult_add, sub

ROOT = pathlib.Path(__file__).resolve().parents[2]
GENERATOR = ROOT / "scripts" / "gen_format_vectors.py"
MODEL_DIR = ROOT / "model" / "lm_math_fi_model"

sys.dont_write_bytecode = True
_spec = importlib.util.spec_from_file_location("gen_format_vectors", GENERATOR)
gen = importlib.util.module_from_spec(_spec)
sys.modules["gen_format_vectors"] = gen
_spec.loader.exec_module(gen)

# The generator's mode numbers are the package's constants; the model takes
# their rounding and overflow keys.
ROUNDING_KEY = {
    gen.TRUNC_BITS: "trunc_bits", gen.ROUND_EVEN: "round_even", gen.CEIL: "ceil",
    gen.TRUNC_ZERO: "trunc_zero", gen.FLOOR: "floor",
    gen.ROUND_POS_INF: "round_pos_inf", gen.ROUND_NEG_INF: "round_neg_inf",
    gen.ROUND_ZERO: "round_zero", gen.ROUND_AWAY: "round_away",
}
OVERFLOW_KEY = {gen.SATURATE: "saturate", gen.WRAP: "wrap"}
SHOWN = 5


def fmt(width: int, binpnt: int, arith: int) -> FiFormat:
    return FiFormat(width, binpnt, arith == gen.SIGNED)


def operand(value: int, width: int, binpnt: int, arith: int):
    return bits(gen.bits_of(value, width), fmt(width, binpnt, arith))


def tag(arith: int) -> str:
    return gen.ARITH_TAG[arith]


class Disagreements:
    """Collects the inputs on which the model, RefA and RefB do not all agree,
    and reports them by geometry."""

    def __init__(self, what: str):
        self.what = what
        self.found: list[str] = []
        self.geometries: list[str] = []
        self.checked = 0

    def check(self, geometry: str, detail: str, model: str, ref_a: str, ref_b: str) -> None:
        self.checked += 1
        if model == ref_a == ref_b:
            return
        if geometry not in self.geometries:
            self.geometries.append(geometry)
        self.found.append(f"geometry {geometry} {detail}: model {model}, RefA {ref_a}, RefB {ref_b}")

    def report(self) -> str | None:
        if not self.found:
            return None
        lines = [f"{len(self.found)} of {self.checked} {self.what} disagree, in "
                 f"{len(self.geometries)} geometries; the first is {self.geometries[0]}"]
        lines += self.found[:SHOWN]
        if len(self.found) > SHOWN:
            lines.append(f"... and {len(self.found) - SHOWN} more")
        return "\n".join(lines)


def quantize_three_ways(value, ow, obp, oa, nw, nbp, na, rnd, ovf):
    inbits = gen.bits_of(value, ow)
    model = operand(value, ow, obp, oa).quantize(
        fmt(nw, nbp, na), rounding=ROUNDING_KEY[rnd], overflow=OVERFLOW_KEY[ovf]).bits
    args = (inbits, ow, obp, oa, nw, nbp, na, rnd, ovf)
    return model, gen._quantize(gen.RefA, *args), gen._quantize(gen.RefB, *args)


def mult_three_ways(a, b, aw, abp, at, bw, bbp, bt, nw, nbp, nt, rnd, ovf):
    model = mul(operand(a, aw, abp, at), operand(b, bw, bbp, bt), fmt(nw, nbp, nt),
                rounding=ROUNDING_KEY[rnd], overflow=OVERFLOW_KEY[ovf]).bits
    args = (gen.bits_of(a, aw), gen.bits_of(b, bw), aw, abp, at, bw, bbp, bt, nw, nbp, nt, rnd, ovf)
    return model, gen._mult(gen.RefA, *args), gen._mult(gen.RefB, *args)


def add_sub_three_ways(a, b, aw, abp, bw, bbp, arith, nw, nbp, na, rnd, ovf, direction):
    operation = add if direction == gen.ADD else sub
    model = operation(operand(a, aw, abp, arith), operand(b, bw, bbp, arith), fmt(nw, nbp, na),
                      rounding=ROUNDING_KEY[rnd], overflow=OVERFLOW_KEY[ovf]).bits
    args = (gen.bits_of(a, aw), gen.bits_of(b, bw), aw, abp, bw, bbp, arith, nw, nbp, na, rnd,
            ovf, direction)
    return model, gen._add_sub(gen.RefA, *args), gen._add_sub(gen.RefB, *args)


def mult_add_three_ways(a, b, c, aw, abp, bw, bbp, cw, cbp, arith, nw, nbp, na, rnd, ovf, direction):
    model = mult_add(operand(a, aw, abp, arith), operand(b, bw, bbp, arith),
                     operand(c, cw, cbp, arith), fmt(nw, nbp, na),
                     subtract=direction == gen.SUB,
                     rounding=ROUNDING_KEY[rnd], overflow=OVERFLOW_KEY[ovf]).bits
    args = (gen.bits_of(a, aw), gen.bits_of(b, bw), gen.bits_of(c, cw), aw, abp, bw, bbp, cw, cbp,
            arith, nw, nbp, na, rnd, ovf, direction)
    return model, gen._mult_add(gen.RefA, *args), gen._mult_add(gen.RefB, *args)


def quantize_geometry(ow, obp, oa, nw, nbp, na, rnd, ovf) -> str:
    return (f"({ow},{obp})->({nw},{nbp}) {tag(oa)}->{tag(na)} rounding={ROUNDING_KEY[rnd]} "
            f"overflow={OVERFLOW_KEY[ovf]}")


class AgainstGeneratorTest(unittest.TestCase):

    def test_narrow_geometries_in_full(self) -> None:
        found = Disagreements("narrow f_lm_quantize vectors")
        rows, _tally = gen.build_vectors()
        for ow, obp, oa, nw, nbp, na, rnd, ovf, value, _expected in rows:
            found.check(quantize_geometry(ow, obp, oa, nw, nbp, na, rnd, ovf),
                        f"input {gen.bits_of(value, ow)}",
                        *quantize_three_ways(value, ow, obp, oa, nw, nbp, na, rnd, ovf))
        self.assertEqual(found.checked, 16704)
        self.assertIsNone(found.report())

    def test_narrow_entity_cases(self) -> None:
        found = Disagreements("narrow entity vectors")
        for case in gen.ENTITY_CASES:
            kind, arith, rnd = case["kind"], case["arith"], case["rnd"]
            for vals in case["values"]:
                detail = f"operands {' '.join(str(v) for v in vals)}"
                if kind == "format":
                    found.check(f"{case['tag']} format " + quantize_geometry(
                                    case["ow"], case["obp"], arith, case["nw"], case["nbp"], arith,
                                    rnd, case["ovf"]),
                                detail,
                                *quantize_three_ways(vals[0], case["ow"], case["obp"], arith,
                                                     case["nw"], case["nbp"], arith, rnd,
                                                     case["ovf"]))
                elif kind == "mult":
                    found.check(f"{case['tag']} mult", detail,
                                *mult_three_ways(vals[0], vals[1], case["aw"], case["abp"], arith,
                                                 case["bw"], case["bbp"], arith, case["nw"],
                                                 case["nbp"], arith, rnd, case["ovf"]))
                elif kind == "add_sub":
                    found.check(f"{case['tag']} add_sub", detail,
                                *add_sub_three_ways(vals[0], vals[1], case["aw"], case["abp"],
                                                    case["bw"], case["bbp"], arith, case["nw"],
                                                    case["nbp"], arith, rnd, case["ovf"],
                                                    case["direction"]))
                else:
                    found.check(f"{case['tag']} mult_add", detail,
                                *mult_add_three_ways(vals[0], vals[1], vals[2], case["aw"],
                                                     case["abp"], case["bw"], case["bbp"],
                                                     case["cw"], case["cbp"], arith, case["nw"],
                                                     case["nbp"], arith, rnd, case["ovf"],
                                                     case["direction"]))
        self.assertGreater(found.checked, 0)
        self.assertIsNone(found.report())

    def test_wide_geometries(self) -> None:
        found = Disagreements("wide f_lm_quantize vectors")
        rows, _tally = gen.build_wide_vectors()
        for ow, obp, oa, nw, nbp, na, rnd, ovf, kind, index, value, _expected in rows:
            what = f"edge '{gen.WIDE_EDGE_NAMES[index]}'" if kind == 0 else f"sample {index}"
            found.check(quantize_geometry(ow, obp, oa, nw, nbp, na, rnd, ovf),
                        f"{what} input 0x{value:X}",
                        *quantize_three_ways(value, ow, obp, oa, nw, nbp, na, rnd, ovf))
        self.assertEqual(found.checked, 20520)
        self.assertIsNone(found.report())

    def test_wide_entity_cases(self) -> None:
        found = Disagreements("wide entity vectors")
        cases = gen.wide_entity_cases()
        rows, _tally = gen.build_wide_entity_vectors()
        for index, kind, number, a, b, c, _expected in rows:
            case = cases[index]
            what = f"edge {number}" if kind == 0 else f"sample {number}"
            name = gen.ENTITY_KIND_NAME[case.entity]
            geometry = (f"case {index} {name} ({case.aw},{case.abp}){tag(case.at)} "
                        f"({case.bw},{case.bbp}) ({case.cw},{case.cbp}) -> "
                        f"({case.nw},{case.nbp}){tag(case.nt)} rounding={ROUNDING_KEY[case.rnd]} "
                        f"overflow={OVERFLOW_KEY[case.ovf]} direction={case.direction}")
            detail = f"{what} operands 0x{a:X} 0x{b:X} 0x{c:X}"
            if case.entity == gen.E_FORMAT:
                result = quantize_three_ways(a, case.aw, case.abp, case.at, case.nw, case.nbp,
                                             case.nt, case.rnd, case.ovf)
            elif case.entity == gen.E_MULT:
                result = mult_three_ways(a, b, case.aw, case.abp, case.at, case.bw, case.bbp,
                                         case.bt, case.nw, case.nbp, case.nt, case.rnd, case.ovf)
            elif case.entity == gen.E_ADD_SUB:
                result = add_sub_three_ways(a, b, case.aw, case.abp, case.bw, case.bbp, case.at,
                                            case.nw, case.nbp, case.nt, case.rnd, case.ovf,
                                            case.direction)
            else:
                result = mult_add_three_ways(a, b, c, case.aw, case.abp, case.bw, case.bbp,
                                             case.cw, case.cbp, case.at, case.nw, case.nbp,
                                             case.nt, case.rnd, case.ovf, case.direction)
            found.check(geometry, detail, *result)
        self.assertEqual(found.checked, 31428)
        self.assertIsNone(found.report())

    def test_model_and_generator_share_no_code(self) -> None:
        def imported(path: pathlib.Path) -> set[str]:
            names = set()
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    names |= {alias.name.split(".")[0] for alias in node.names}
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names.add(node.module.split(".")[0])
            return names

        self.assertNotIn("lm_math_fi_model", imported(GENERATOR))
        for path in sorted(MODEL_DIR.glob("*.py")):
            with self.subTest(path=path.name):
                self.assertNotIn("gen_format_vectors", imported(path))


if __name__ == "__main__":
    unittest.main()
