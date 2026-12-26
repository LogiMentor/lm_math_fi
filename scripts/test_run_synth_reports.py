#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 LogiMentor

"""Test scripts/run_synth_reports.py with mock vendor tools.

No vendor tool is used, so these tests show how the script judges what a tool
returns, not that its Tcl or its patterns suit a given release of a real one.
Each test runs the script as a user would, on a PATH that holds only the mocks
and git. The mocks are POSIX executables, so the tests need Linux or macOS.
"""

from __future__ import annotations

import csv
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_synth_reports as synth  # noqa: E402

ROOT = synth.ROOT
SCRIPT = ROOT / "scripts" / "run_synth_reports.py"
TOP = "lm_math_fi_mult"

VIVADO_UTILIZATION = """\
| Slice LUTs*             |   33 |     0 |          0 |     20800 |  0.16 |
| Slice Registers         |  144 |     0 |          0 |     41600 |  0.35 |
| Block RAM Tile |    0 |     0 |          0 |        50 |  0.00 |
| DSPs           |    2 |     0 |          0 |        90 |  2.22 |
"""
QUARTUS_FIT = """\
; Combinational ALUT usage for logic ; 12 ; ;
; Total registers ; 96 ;
; Total DSP Blocks ; 1 / 87 ( 1 % ) ;
"""


def quartus_timing(setup: str, hold: str = "0.180") -> str:
    return (f"Type  : Slow 1100mV 85C Model Setup 'clk_i'\nSlack : {setup}\nTNS   : 0.000\n\n"
            f"Type  : Fast 1100mV 0C Model Hold 'clk_i'\nSlack : {hold}\nTNS   : 0.000\n")


def vivado_output(wns: str, period: str = "10.000") -> str:
    return (f"****** Vivado v2023.2 (64-bit)\nLM_SYNTH_METRIC WNS_NS={wns}\n"
            f"LM_SYNTH_METRIC CLOCK_PERIOD_NS={period}\n")


class SynthReportTest(unittest.TestCase):
    def setUp(self) -> None:
        # The script writes only under build/.
        (ROOT / "build").mkdir(exist_ok=True)
        self.dir = Path(tempfile.mkdtemp(prefix="synth_test_", dir=ROOT / "build"))
        self.addCleanup(shutil.rmtree, self.dir)
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        self.out = self.dir / "out"
        git = shutil.which("git")
        self.assertIsNotNone(git, "these tests need git")
        (self.bin / "git").symlink_to(git)

    def mock(self, name: str, output: str = "", files: dict[str, str] | None = None,
             code: int = 0) -> Path:
        """A tool that prints `output`, writes `files` where it runs and exits."""
        path = self.bin / name
        path.write_text(
            f"#!{sys.executable}\nimport pathlib, sys\n"
            f"for name, text in {files or {}!r}.items():\n"
            "    pathlib.Path(name).write_text(text)\n"
            f"sys.stdout.write({output!r})\nsys.exit({code})\n", encoding="utf-8")
        path.chmod(0o755)
        return path

    def good_vivado(self, wns: str = "4.000") -> None:
        self.mock("vivado", vivado_output(wns), {"utilization.rpt": VIVADO_UTILIZATION})

    def run_script(self, *args: str, module: str = TOP) -> int:
        env = {k: v for k, v in os.environ.items() if not k.startswith("LM_SYNTH_")}
        env["PATH"] = str(self.bin)
        done = subprocess.run(
            [sys.executable, str(SCRIPT), "--output-dir", str(self.out), "--module", module, *args],
            env=env, capture_output=True, text=True, encoding="utf-8")
        self.stderr = done.stderr
        summary = self.out / "synthesis_summary.csv"
        self.rows = []
        if summary.exists():
            with summary.open(encoding="utf-8", newline="") as handle:
                self.rows = list(csv.DictReader(handle))
        return done.returncode

    def statuses(self) -> dict[str, str]:
        return {row["tool"]: row["status"] for row in self.rows}

    def assert_result(self, code: int, expected_code: int, **statuses: str) -> None:
        self.assertEqual((statuses, expected_code), (self.statuses(), code), self.stderr)

    # -- pass ---------------------------------------------------------------

    def test_a_complete_build_passes_and_records_its_conditions(self) -> None:
        self.good_vivado()
        code = self.run_script("--tools", "vivado")
        self.assert_result(code, 0, vivado="pass")
        row = self.rows[0]
        self.assertEqual(("166.67", "4.000", "33", "144", "2", "0", ""),
                         tuple(row[k] for k in ("fmax_mhz", "wns_ns", "lut", "reg", "dsp", "ram", "detail")))
        self.assertEqual(("2023.2", "xc7a35tcsg324-1", "10.000"),
                         tuple(row[k] for k in ("tool_version", "device", "clock_period_ns")))
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True,
                              capture_output=True, text=True).stdout.strip()
        self.assertIn(row["commit"], (head, head + "-dirty"))
        self.assertEqual(
            "g_din_a_w=24 g_din_a_binpnt=0 g_din_b_w=24 g_din_b_binpnt=0 g_dout_w=48 g_dout_binpnt=0 "
            "g_round_mode=C_LM_TRUNC_BITS g_din_a_type=C_LM_SIGNED g_din_b_type=C_LM_SIGNED "
            "g_dout_type=C_LM_SIGNED g_overflow=C_LM_WRAP g_pipe_stages=3", row["generics"])
        markdown = (self.out / "synthesis_summary.md").read_text(encoding="utf-8")
        for key in ("tool_version", "device", "commit", "clock_period_ns", "generics"):
            self.assertIn(row[key], markdown)

    def test_quartus_reports_are_read(self) -> None:
        self.mock("quartus_sh", "Info: Version 23.1std.0 Build 991 11/28/2023 SC Lite Edition\n",
                  {"x.fit.rpt": QUARTUS_FIT, "x.sta.summary": quartus_timing("5.000")})
        code = self.run_script("--tools", "quartus")
        self.assert_result(code, 0, quartus="pass")
        # The hold slack is smaller, and Fmax does not come from it.
        self.assertEqual(("200.00", "5.000", "12", "96", "1", "23.1std.0 Build 991"),
                         tuple(self.rows[0][k] for k in ("fmax_mhz", "wns_ns", "lut", "reg", "dsp", "tool_version")))

    # -- metrics_missing ----------------------------------------------------

    def test_exit_0_without_a_report_does_not_pass(self) -> None:
        self.mock("vivado")
        code = self.run_script("--tools", "vivado")
        self.assert_result(code, 1, vivado="metrics_missing")
        self.assertEqual("not reported: timing, lut, reg, dsp", self.rows[0]["detail"])

    def test_every_required_figure_must_be_reported(self) -> None:
        lines = VIVADO_UTILIZATION.splitlines(keepends=True)
        for index, name in ((0, "lut"), (1, "reg"), (3, "dsp")):
            self.mock("vivado", vivado_output("4.000"),
                      {"utilization.rpt": "".join(lines[:index] + lines[index + 1:])})
            self.assert_result(self.run_script("--tools", "vivado"), 1, vivado="metrics_missing")
            self.assertEqual(f"not reported: {name}", self.rows[0]["detail"])

    def test_a_slack_that_is_not_a_finite_number_is_not_a_figure(self) -> None:
        for wns in ("inf", "nan", "", "${wns}"):
            self.good_vivado(wns)
            self.assert_result(self.run_script("--tools", "vivado"), 1, vivado="metrics_missing")
            self.assertEqual("", self.rows[0]["fmax_mhz"])

    def test_a_slack_for_another_clock_is_not_used(self) -> None:
        self.good_vivado("0.000")
        self.assert_result(self.run_script("--tools", "vivado", "--clock-period", "2"), 1,
                           vivado="metrics_missing")
        self.assertIn("a clock of 10.000 ns, not 2.000 ns", self.rows[0]["detail"])
        self.assertEqual("", self.rows[0]["fmax_mhz"])

    def test_a_quartus_slack_for_another_clock_is_not_used(self) -> None:
        clocks = ("; Clock Name ; Type ; Period ; Frequency ; Rise  ; Fall  ;\n"
                  "; clk_i      ; Base ; {}  ; {} MHz ; 0.000 ; 1.000 ;\n")
        for period, frequency, code, status in (("2.000", "500.0", 0, "pass"),
                                                ("10.000", "100.0", 1, "metrics_missing")):
            self.mock("quartus_sh", "", {"x.fit.rpt": QUARTUS_FIT, "x.sta.summary": quartus_timing("0.000"),
                                         "x.sta.rpt": clocks.format(period, frequency)})
            self.assert_result(self.run_script("--tools", "quartus", "--clock-period", "2"), code, quartus=status)
        self.assertIn("a clock of 10.000 ns, not 2.000 ns", self.rows[0]["detail"])
        self.assertEqual("", self.rows[0]["fmax_mhz"])

    # -- missing ------------------------------------------------------------

    def test_a_requested_tool_that_is_missing_fails_the_run(self) -> None:
        self.good_vivado()
        self.assert_result(self.run_script("--tools", "vivado,quartus"), 1,
                           vivado="pass", quartus="missing")

    def test_auto_lists_the_tools_it_does_not_find(self) -> None:
        self.good_vivado()
        self.assert_result(self.run_script(), 0, vivado="pass", quartus="missing",
                           radiant="missing", libero="missing")
        self.assertEqual(["2023.2", "unknown", "unknown", "unknown"], [row["tool_version"] for row in self.rows])

    def test_a_run_that_finds_no_tool_fails(self) -> None:
        self.assert_result(self.run_script(), 2, vivado="missing", quartus="missing",
                           radiant="missing", libero="missing")

    def test_a_tool_named_by_path_or_directory_is_not_replaced(self) -> None:
        self.good_vivado()
        for option, value in (("--vivado", str(self.dir / "none" / "vivado")),
                              ("--vivado", "./vivado"),
                              ("--vivado", "vivado-2099"),
                              ("--vivado-dir", str(self.dir / "none"))):
            self.assert_result(self.run_script("--tools", "vivado", option, value), 2, vivado="missing")

    # -- tool_failed --------------------------------------------------------

    def test_a_tool_failure_is_not_hidden_by_good_reports(self) -> None:
        self.mock("vivado", vivado_output("4.000"), {"utilization.rpt": VIVADO_UTILIZATION}, code=3)
        self.assert_result(self.run_script("--tools", "vivado"), 1, vivado="tool_failed")
        self.assertEqual(("exit code 3", ""), (self.rows[0]["detail"], self.rows[0]["fmax_mhz"]))

    def test_a_tool_that_cannot_start_fails(self) -> None:
        path = self.dir / "vivado"
        path.write_text("not a program\n", encoding="utf-8")
        self.assert_result(self.run_script("--tools", "vivado", "--vivado", str(path)), 1, vivado="tool_failed")
        self.assertIn("could not be started", self.rows[0]["detail"])

    # -- timing_fail --------------------------------------------------------

    def test_a_negative_slack_fails(self) -> None:
        # A violation smaller than the printed resolution keeps its sign.
        for wns, fmax in (("-2.500", "80.00"), ("-0.000", "100.00")):
            self.good_vivado(wns)
            self.assert_result(self.run_script("--tools", "vivado"), 1, vivado="timing_fail")
            self.assertEqual(fmax, self.rows[0]["fmax_mhz"])

    def test_the_worst_slack_of_every_analysis_counts(self) -> None:
        for timing in (quartus_timing("5.000") + quartus_timing("-0.300"), quartus_timing("5.000", "-0.020")):
            self.mock("quartus_sh", "", {"x.fit.rpt": QUARTUS_FIT, "x.sta.summary": timing})
            self.assert_result(self.run_script("--tools", "quartus"), 1, quartus="timing_fail")

    def test_a_stated_fmax_below_the_target_fails(self) -> None:
        for fmax, status, expected in (("99.90", "timing_fail", 1), ("100.00", "pass", 0)):
            self.mock("radiantc", f"Fmax: {fmax} MHz\nTotal LUTs: 5\nTotal registers: 6\nDSP Blocks: 0\n")
            self.assert_result(self.run_script("--tools", "radiant"), expected, radiant=status)

    # -- old reports --------------------------------------------------------

    def leave_old_build(self) -> Path:
        """A 10 ns build with no slack to spare: read as a 2 ns one, it would be
        a 500 MHz result."""
        self.mock("quartus_sh", "", {"x.fit.rpt": QUARTUS_FIT, "x.sta.summary": quartus_timing("0.000")})
        self.assert_result(self.run_script("--tools", "quartus"), 0, quartus="pass")
        self.assertEqual("100.00", self.rows[0]["fmax_mhz"])
        self.mock("quartus_sh")
        return self.out / "quartus" / TOP / "x.sta.summary"

    def assert_nothing_was_read(self, *args: str) -> None:
        self.assert_result(self.run_script("--tools", "quartus", "--clock-period", "2", *args), 1,
                           quartus="metrics_missing")
        self.assertEqual(("", "", ""), tuple(self.rows[0][k] for k in ("fmax_mhz", "wns_ns", "lut")))

    def test_an_old_report_is_not_read_with_keep_build(self) -> None:
        report = self.leave_old_build()
        self.assert_nothing_was_read("--keep-build")
        self.assertTrue(report.exists())

    def test_an_old_report_dated_in_the_future_is_not_read(self) -> None:
        report = self.leave_old_build()
        os.utime(report, (4102444800, 4102444800))
        self.assert_nothing_was_read("--keep-build")

    def test_a_copied_old_report_is_not_read(self) -> None:
        # The tool puts it in place during the run, but it keeps its old date.
        report = self.leave_old_build()
        kept = self.dir / "kept.summary"
        shutil.copy2(report, kept)
        path = self.bin / "quartus_sh"
        path.write_text(f"#!{sys.executable}\nimport shutil\nshutil.copy2({str(kept)!r}, 'y.sta.summary')\n",
                        encoding="utf-8")
        self.assert_nothing_was_read("--keep-build")
        self.assertTrue(report.with_name("y.sta.summary").exists())

    def test_the_build_directory_is_emptied_by_default(self) -> None:
        report = self.leave_old_build()
        self.assert_nothing_was_read()
        self.assertFalse(report.exists())

    def test_a_kept_build_passes_on_its_new_reports_alone(self) -> None:
        self.leave_old_build()
        self.mock("quartus_sh", "", {"x.fit.rpt": QUARTUS_FIT.replace("12", "13"),
                                     "new.sta.summary": quartus_timing("0.500")})
        self.assert_result(self.run_script("--tools", "quartus", "--clock-period", "2", "--keep-build"), 0,
                           quartus="pass")
        self.assertEqual(("666.67", "13"), (self.rows[0]["fmax_mhz"], self.rows[0]["lut"]))

    # -- the run itself -----------------------------------------------------

    def test_emit_only_is_scripted_whatever_is_installed(self) -> None:
        self.assert_result(self.run_script("--tools", "vivado,libero", "--emit-only"), 0,
                           vivado="scripted", libero="scripted")
        self.assertEqual(["unknown", "unknown"], [row["tool_version"] for row in self.rows])
        self.assertTrue((self.out / "vivado" / TOP / "run_vivado.tcl").exists())

    def test_a_request_for_nothing_is_an_error_that_deletes_nothing(self) -> None:
        self.good_vivado()
        self.run_script("--tools", "vivado")
        for args in (("--tools", ","), ("--module", "nothing"), ("--clock-period", "0"),
                     ("--clock-period", "nan"), ("--clock-period", "0.0001")):
            self.assertEqual(2, self.run_script(*args))
            self.assertEqual({"vivado": "pass"}, self.statuses())
        self.assertEqual(2, self.run_script("--tools", "vivado", module=","))

    def test_a_tool_or_module_named_twice_is_built_once(self) -> None:
        self.good_vivado()
        self.assertEqual(0, self.run_script("--tools", "vivado,vivado", module=f"{TOP},{TOP}"))
        self.assertEqual(1, len(self.rows))

    def test_the_generics_of_every_module_are_read(self) -> None:
        for top in synth.SYNTH_TOPS:
            text = (ROOT / "src" / f"{top}.vhd").read_text(encoding="utf-8")
            entity = text[text.index(f"entity {top} is"):text.index(f"end {top};")]
            declared = [line.split(":")[0].strip() for line in entity.splitlines()
                        if line.strip().startswith("g_")]
            self.assertEqual(declared, [item.split("=")[0] for item in synth.default_generics(top).split()])

    def test_a_modified_tree_is_marked_in_the_commit(self) -> None:
        repo = self.dir / "repo"
        repo.mkdir()

        def git(*args: str) -> str:
            return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
                                   "-c", "commit.gpgsign=false", *args],
                                  cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

        # A directory inside a checkout, but not its top, has no commit of its own.
        self.assertEqual("unknown", synth.source_commit(repo))
        git("init", "-q")
        (repo / "a").write_text("1", encoding="utf-8")
        git("add", "a")
        git("commit", "-q", "--no-verify", "-m", "one")
        self.assertEqual(git("rev-parse", "HEAD"), synth.source_commit(repo))
        (repo / "a").write_text("2", encoding="utf-8")
        self.assertEqual(git("rev-parse", "HEAD") + "-dirty", synth.source_commit(repo))


if __name__ == "__main__":
    unittest.main(verbosity=2)
