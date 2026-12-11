#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 LogiMentor

"""Run the Python model tests under model/tests.

The model itself needs nothing outside the standard library, but one test
module, test_fxpmath_crosscheck, compares it with fxpmath. When fxpmath is not
installed this runner fails rather than skip that module silently; pass
--without-fxpmath to run every other test module instead, and the run says
that the cross-check did not run.
"""

from __future__ import annotations

import argparse
import importlib.util
import pathlib
import sys
import unittest


sys.dont_write_bytecode = True

ROOT = pathlib.Path(__file__).resolve().parents[1]
MODEL_DIR = ROOT / "model"
TEST_DIR = MODEL_DIR / "tests"
CROSSCHECK = "test_fxpmath_crosscheck"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--without-fxpmath", action="store_true",
                        help=f"do not run {CROSSCHECK}, the only module that needs fxpmath")
    args = parser.parse_args()

    if not args.without_fxpmath and importlib.util.find_spec("fxpmath") is None:
        print(
            f"error: missing Python dependency 'fxpmath', which {CROSSCHECK} needs; run "
            "'python -m pip install -r requirements-dev.txt', or pass --without-fxpmath "
            "to run every other test module",
            file=sys.stderr,
        )
        return 2

    sys.path.insert(0, str(MODEL_DIR))
    sys.path.insert(0, str(TEST_DIR))
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite()
    for path in sorted(TEST_DIR.glob("test_*.py")):
        if args.without_fxpmath and path.stem == CROSSCHECK:
            continue
        suite.addTests(loader.loadTestsFromName(path.stem))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if args.without_fxpmath:
        print(f"note: {CROSSCHECK} was not run (--without-fxpmath); the model was not "
              "compared with fxpmath", file=sys.stderr)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
