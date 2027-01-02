#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 LogiMentor

"""Test scripts/run_synth_reports.py with mock vendor tools.

No vendor tool is used, so these tests show how the script judges what a build
leaves behind, not that the Tcl it generates works in a real tool. That is what
the status `unvalidated` is for: the tests treat every tool as validated unless
they say otherwise, so that a fault shows as a false `pass`.

Each test runs the script as a user would, on a PATH that holds only the mocks
and git. A mock takes the run id and the other fixed lines of the metrics file
from the script it is given, as a tool running that script would. The mocks are
POSIX executables, so the tests need Linux or macOS.
"""

from __future__ import annotations

import contextlib
import csv
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_synth_reports as synth  # noqa: E402

ROOT = synth.ROOT
FIXTURES = ROOT / "scripts" / "synth_fixtures"
TOP = "lm_math_fi_mult"
SHIPPED_VALIDATED_TOOLS = synth.VALIDATED_TOOLS
EXECUTABLES = {"vivado": "vivado", "quartus": "quartus_sh", "radiant": "radiantc", "libero": "libero"}

# What a tool answers about a good build at the default 10 ns.
ANSWERS = {"tool_version": "1.2.3", "top": TOP, "clock_period_ns": "10.000", "setup_slack_ns": "4.000",
           "lut": "33", "ff": "144", "dsp": "2", "ram": "0"}

LIBERO_REPORT = f"project/designer/{TOP}/{TOP}_compile_netlist_resources.xml"
LIBERO_XML = """\
<?xml version="1.0" encoding="UTF-8" standalone="no" ?>
<doc>
<title>Compile Report</title>
<section><name>Device Selection</name></section>
<table><header></header>
<row><cell>Family</cell><cell>PolarFire</cell></row>
<row><cell>Device</cell><cell>MPF100T</cell></row>
<row><cell>Package</cell><cell>FCG484</cell></row>
<row><cell>Speed Grade</cell><cell>-1</cell></row>
</table>
<section><name>Source Files</name></section>
<table><header></header>
<row><cell>Topcell</cell><cell>lm_math_fi_mult</cell></row>
<row><cell>Source</cell><cell>@CWD@/project/synthesis/lm_math_fi_mult.vm</cell></row>
</table>
<section><name>Resource Usage</name></section>
<table><header><cell>Type</cell><cell>Used</cell><cell>Total</cell><cell>Percentage</cell></header>
<row><cell>4LUT</cell><cell>144</cell><cell>108600</cell><cell>0.13</cell></row>
<row><cell>DFF</cell><cell>257</cell><cell>108600</cell><cell>0.24</cell></row>
<row><cell>I/O Register Flip-Flops </cell><cell>0</cell><cell>732</cell><cell>0.00</cell></row>
<row><cell>uSRAM</cell><cell>3</cell><cell>1008</cell><cell>0.00</cell></row>
<row><cell>LSRAM</cell><cell>1</cell><cell>352</cell><cell>0.00</cell></row>
<row><cell>Math</cell><cell>4</cell><cell>336</cell><cell>1.19</cell></row>
</table>
<section><name>Detailed Logic Resource Usage</name></section>
<table><header><cell>Type</cell><cell>4LUT</cell><cell>DFF</cell></header>
<row><cell>Total Used</cell><cell>144</cell><cell>257</cell></row>
</table>
</doc>
"""

# The mock: it writes `files`, then a metrics file with the lines `keys`, made of
# the fixed lines of its script and of `answers`, one piece of it replaced.
MOCK = """\
#!{python}
import pathlib, re, sys
answers, files, replace, output, code = {spec!r}
for name, text in files.items():
    if text is None:
        continue
    path = pathlib.Path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.replace("@CWD@", str(pathlib.Path.cwd())), encoding="utf-8")
if answers is not None:
    script = "".join(path.read_text(encoding="utf-8") for path in pathlib.Path.cwd().glob("*.tcl"))
    values = dict(re.findall(r"^set lm_metrics\\((\\w+)\\) \\{{(.*)\\}}$", script, re.MULTILINE), end="complete")
    values.update(answers)
    text = "".join(f"{{key}}={{values[key]}}\\n" for key in {keys!r})
    if replace[0] not in text:
        sys.exit("the mock has nothing to replace")
    pathlib.Path("metrics.txt").write_text(text.replace(*replace), encoding="latin-1")
sys.stdout.buffer.write(output.encode())
sys.exit(code)
"""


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
        validated = mock.patch.object(synth, "VALIDATED_TOOLS", synth.DEFAULT_TOOLS)
        validated.start()
        self.addCleanup(validated.stop)

    def executable(self, path: Path, text: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)
        return path

    def install(self, tool: str, /, files: dict[str, str | None] | None = None, replace: tuple[str, str] = ("", ""),
             output: str = "", code: int = 0, metrics: bool = True, path: Path | None = None,
             keys: Sequence[str] = synth.METRICS_KEYS,
             **answers: str) -> Path:
        """Install a tool that leaves these metrics, files, output and exit code."""
        values = {**ANSWERS, "device": synth.device_name(tool), **answers}
        if tool == "libero":
            values.update(dict.fromkeys(synth.UTILIZATION, "report"))
            files = {LIBERO_REPORT: LIBERO_XML, **(files or {})}
        spec = (values if metrics else None, files or {}, replace, output, code)
        return self.executable(path or self.bin / EXECUTABLES[tool],
                               MOCK.format(python=sys.executable, spec=spec, keys=tuple(keys)))

    def run_script(self, *args: str, module: str = TOP, validated: tuple[str, ...] = synth.DEFAULT_TOOLS,
                   prelude: str = "", cwd: Path | None = None, path: str = "", **env: str) -> int:
        """Run main() with `validated` as the tools whose collection was checked."""
        driver = (f"import sys\nsys.path.insert(0, {str(ROOT / 'scripts')!r})\nimport run_synth_reports as synth\n"
                  f"synth.VALIDATED_TOOLS = {validated!r}\n{prelude}\nsys.exit(synth.main())\n")
        # Its input stays open and silent, like a terminal nobody types at.
        silent, keep = os.pipe()
        self.addCleanup(os.close, keep)
        kept = {k: v for k, v in os.environ.items() if not k.startswith("LM_SYNTH_")}
        try:
            done = subprocess.run(
                [sys.executable, "-B", "-c", driver, "--output-dir", str(self.out), "--module", module, *args],
                env={**kept, "PATH": path or str(self.bin), **env}, cwd=cwd, stdin=silent, timeout=60,
                capture_output=True, text=True, encoding="utf-8", errors="replace")
        finally:
            os.close(silent)
        self.stderr = done.stderr
        summary = self.out / "synthesis_summary.csv"
        self.rows = []
        if summary.exists():
            with summary.open(encoding="utf-8", newline="") as handle:
                self.rows = list(csv.DictReader(handle))
        return done.returncode

    def statuses(self) -> dict[str, str]:
        return {row["tool"]: row["status"] for row in self.rows}

    def figures(self, row: int = 0) -> tuple[str, ...]:
        return tuple(self.rows[row][key] for key in ("fmax_mhz", "wns_ns", "lut", "reg", "dsp", "ram"))

    def assert_result(self, code: int, expected_code: int, **statuses: str) -> None:
        self.assertEqual((statuses, expected_code), (self.statuses(), code), self.stderr)

    def assert_unusable(self, reason: str, tool: str = "vivado", clock_period: str = "10.000") -> None:
        """One build ends metrics_missing for `reason` and keeps no figure. The
        build is called directly, because there are many of these cases."""
        with contextlib.redirect_stdout(io.StringIO()):
            result = synth.build_one(tool, TOP, str(self.bin / EXECUTABLES[tool]), self.out,
                                     Decimal(clock_period), "commit", False)
        self.assertEqual("metrics_missing", result.status, result.detail)
        self.assertRegex(result.detail, reason)
        self.assertEqual((None, None, {}), (result.fmax_mhz, result.wns_ns, result.utilization))

    def assert_run_unusable(self, reason: str, *args: str) -> None:
        """A run of Vivado fails with the same outcome, and its summary says so."""
        self.assert_result(self.run_script("--tools", "vivado", *args), 1, vivado="metrics_missing")
        self.assertRegex(self.rows[0]["detail"], reason)
        self.assertEqual(("",) * 6, self.figures())

    # -- pass and unvalidated -----------------------------------------------

    def test_a_complete_build_passes_and_records_its_conditions(self) -> None:
        self.install("vivado")
        self.assert_result(self.run_script("--tools", "vivado"), 0, vivado="pass")
        row = self.rows[0]
        self.assertEqual(("166.67", "4.000", "33", "144", "2", "0"), self.figures())
        self.assertEqual(("", "1.2.3", "xc7a35tcsg324-1", "10.000"),
                         tuple(row[k] for k in ("detail", "tool_version", "device", "clock_period_ns")))
        self.assertEqual(row["run_id"], Path(row["report_dir"]).name)
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True,
                              capture_output=True, text=True).stdout.strip()
        self.assertIn(row["commit"], (head, head + "-dirty"))
        self.assertEqual(
            "g_din_a_w=24 g_din_a_binpnt=0 g_din_b_w=24 g_din_b_binpnt=0 g_dout_w=48 g_dout_binpnt=0 "
            "g_round_mode=C_LM_TRUNC_BITS g_din_a_type=C_LM_SIGNED g_din_b_type=C_LM_SIGNED "
            "g_dout_type=C_LM_SIGNED g_overflow=C_LM_WRAP g_pipe_stages=3", row["generics"])
        markdown = (self.out / "synthesis_summary.md").read_text(encoding="utf-8")
        for key in ("tool_version", "device", "commit", "clock_period_ns", "generics", "run_id"):
            self.assertIn(row[key], markdown)

    def test_every_tool_is_read(self) -> None:
        for tool in synth.DEFAULT_TOOLS:
            self.install(tool)
        self.assert_result(self.run_script("--tools", ",".join(synth.DEFAULT_TOOLS)), 0,
                           **dict.fromkeys(synth.DEFAULT_TOOLS, "pass"))
        # Libero leaves its resources in a report: LSRAM and uSRAM are both RAM.
        self.assertEqual([("166.67", "4.000", "33", "144", "2", "0")] * 3
                         + [("166.67", "4.000", "144", "257", "4", "4")],
                         [self.figures(row) for row in range(4)])

    def test_a_tool_that_was_never_checked_does_not_pass(self) -> None:
        for tool in synth.DEFAULT_TOOLS:
            self.install(tool)
            self.assert_result(self.run_script("--tools", tool, validated=()), 1, **{tool: "unvalidated"})
            self.assertEqual("166.67", self.rows[0]["fmax_mhz"])

    def fixture_problem(self, tool: str, directory: Path) -> str:
        """Why `directory` does not show that the collection of `tool` was checked."""
        metrics = directory / synth.METRICS_FILE
        reports = [path for path in directory.rglob("*") if path.is_file() and path != metrics]
        if not metrics.is_file() or not reports:
            return "needs a metrics file and the vendor reports it was checked against"
        for path in (metrics, *reports):
            text = path.read_text(encoding="utf-8", errors="replace")
            private = re.search(r"(?i)/home/|\\users\\|/root/|\bhost\s*(?:name)?\s*:|licen[sc]e|[\w.]+@[\w.]+", text)
            if private:
                return f"{path.name} holds {private.group()!r}"
        values = dict(line.split("=", 1) for line in metrics.read_text(encoding="utf-8").splitlines())
        # The fixture is judged as a build that ran in a directory named by its run id.
        build = self.dir / values["run_id"]
        shutil.copytree(directory, build)
        try:
            synth.read_metrics(build, tool, values["top"], Decimal(values["clock_period_ns"]))
        except synth.BadMetrics as exc:
            return str(exc)
        return ""

    def test_a_validated_tool_has_a_checked_fixture(self) -> None:
        for tool in SHIPPED_VALIDATED_TOOLS:
            self.assertEqual("", self.fixture_problem(tool, FIXTURES / tool))
        # The check itself: no report, a private detail, an incomplete file.
        directory = self.dir / "fixture"
        directory.mkdir()
        good = "".join(f"{key}={value}\n" for key, value in {
            **ANSWERS, "schema": synth.METRICS_SCHEMA, "run_id": "r1", "tool": "vivado",
            "device": synth.device_name("vivado"), "report": "none", "end": "complete"}.items()
            if key != "end") + "end=complete\n"
        for metrics, report, problem in ((good, None, "needs a metrics file"),
                                         (good, "| Host : pcl", "timing.rpt holds"),
                                         (good.replace("end=complete\n", ""), "WNS 4.000", "no end marker"),
                                         (good, "WNS 4.000", "")):
            (directory / "metrics.txt").write_text(metrics, encoding="utf-8")
            if report is not None:
                (directory / "timing.rpt").write_text(report, encoding="utf-8")
            self.assertIn(problem, self.fixture_problem("vivado", directory))
            shutil.rmtree(self.dir / "r1", ignore_errors=True)
        self.assertEqual("", self.fixture_problem("vivado", directory))

    # -- metrics_missing: the file ------------------------------------------

    def test_exit_0_without_a_metrics_file_does_not_pass(self) -> None:
        self.install("vivado", metrics=False)
        self.assert_run_unusable("^no metrics.txt$")

    def test_logs_and_vendor_reports_are_not_figures(self) -> None:
        # Everything earlier versions of the script took figures from.
        text = ("LM_SYNTH_METRIC WNS_NS=4.000\nLM_SYNTH_METRIC CLOCK_PERIOD_NS=10.000\n"
                "Hold Analysis\nSlack : 0.180\nFmax: 200.00 MHz\nType  : Slow Model Setup 'clk_i'\nSlack : 5.000\n"
                "| Slice LUTs | 33 |\n| Slice Registers | 144 |\n| DSPs | 2 |\n| Block RAM Tile | 0 |\n"
                "Total LUTs: 5\nTotal registers: 6\nDSP Blocks: 0\n")
        for tool in synth.DEFAULT_TOOLS:
            self.install(tool, metrics=False, output=text,
                      files={"x.rpt": text, "x.sta.summary": text, "x.twr": text, "x.log": text})
            self.assert_unusable("^no metrics.txt$", tool)

    def test_every_line_is_needed_once(self) -> None:
        for key in synth.METRICS_KEYS[:-1]:
            keys = [other for other in synth.METRICS_KEYS if other != key]
            self.install("vivado", keys=keys)
            self.assert_unusable(f"^no value for {key}$")
            self.install("vivado", **{key: ""})
            self.assert_unusable(f"^no value for {key}$")
            self.install("vivado", keys=[key, *synth.METRICS_KEYS])
            self.assert_unusable(f"states {key} twice$")

    def test_a_file_cut_short_is_not_read(self) -> None:
        # ram=12 cut after its first digit would be a figure, and a wrong one.
        self.install("vivado", ram="12", replace=("ram=12\nreport=none\nend=complete\n", "report=none\nram=1"))
        self.assert_unusable("no end marker")
        for end in ("", "end=comp", "end=complete", "end=complete\nlut=1\n", "end=complete\n\n"):
            self.install("vivado", replace=("end=complete\n", end))
            self.assert_unusable("no end marker")

    def test_a_line_that_is_not_known_is_refused(self) -> None:
        for line in ("hold_slack_ns=0.1", "WNS 4.000", ""):
            self.install("vivado", replace=("end=", f"{line}\nend="))
            self.assert_unusable("unknown line")

    def test_a_figure_that_is_not_a_complete_number_is_refused(self) -> None:
        for slack in ("inf", "nan", "4.", ".5", "4,5", "4e", "1e2", "4.000 ns", "<4", "${wns}", "4_0", "+4"):
            self.install("vivado", setup_slack_ns=slack)
            self.assert_unusable("^setup_slack_ns is not a number")
        for key in synth.UTILIZATION:
            for count in ("1,234", "3.7", "-1", "<1", "12 / 87", "report"):
                self.install("vivado", **{key: count})
                self.assert_unusable(f"^{key} is not a count")
        self.install("vivado", ram="1.5")
        self.assert_result(self.run_script("--tools", "vivado"), 0, vivado="pass")

    def test_a_file_that_cannot_be_read_leaves_the_other_builds(self) -> None:
        self.install("quartus")
        # A directory stands where the file should be, or the file is not UTF-8.
        for tool, reason, answer in (
                ("vivado", "metrics.txt cannot be read", {"files": {"metrics.txt/x": ""}, "metrics": False}),
                ("vivado", "metrics.txt is not text", {"replace": ("tool_version=", "tool_version=\xff")}),
                ("libero", "resources.xml cannot be read", {"files": {LIBERO_REPORT: None, LIBERO_REPORT + "/x": ""}})):
            self.install(tool, **answer)
            code = self.run_script("--tools", f"{tool},quartus")
            self.assert_result(code, 1, **{tool: "metrics_missing", "quartus": "pass"})
            self.assertIn(reason, self.rows[0]["detail"])
            self.assertTrue((self.out / "synthesis_summary.md").exists())

    # -- metrics_missing: another build -------------------------------------

    def test_the_metrics_of_another_run_are_not_read(self) -> None:
        # A complete file of an earlier build, which the tool puts in place again.
        self.install("vivado")
        self.assert_result(self.run_script("--tools", "vivado"), 0, vivado="pass")
        old = self.dir / "old.txt"
        shutil.copy2(Path(self.rows[0]["report_dir"]) / "metrics.txt", old)
        self.executable(self.bin / "vivado", f"#!{sys.executable}\nimport shutil\n"
                                             f"shutil.copyfile({str(old)!r}, 'metrics.txt')\n")
        self.assert_run_unusable("^run_id is ")

    def test_the_metrics_of_another_tool_top_or_device_are_not_read(self) -> None:
        for key, value in (("tool", "quartus"), ("top", "lm_math_fi_format"), ("device", "xc7a100tcsg324-1"),
                           ("schema", "lm_math_fi_synth_metrics/2"), ("report", "utilization.rpt")):
            self.install("vivado", **{key: value})
            self.assert_unusable(f"^{key} is '{value}', not ")

    def test_a_slack_for_another_clock_is_not_used(self) -> None:
        # Read as a slack at 2 ns, 0 ns at 10 ns would be a 500 MHz result.
        self.install("vivado", setup_slack_ns="0.000")
        self.assert_unusable("^clock_period_ns is 10.000, not 2.000$", clock_period="2.000")
        # A tool may print the same period in fewer or more digits.
        for period in ("2", "2.0000"):
            self.install("vivado", setup_slack_ns="0.500", clock_period_ns=period)
            self.assert_result(self.run_script("--tools", "vivado", "--clock-period", "2"), 0, vivado="pass")
            self.assertEqual("666.67", self.rows[0]["fmax_mhz"])

    def test_a_slack_that_gives_no_frequency_is_not_used(self) -> None:
        self.install("vivado", setup_slack_ns="10.000")
        self.assert_unusable("not below the period")

    def test_the_libero_report_must_be_whole_and_of_this_build(self) -> None:
        for old, new, reason in (
                ("</doc>", "", "not complete XML"),
                ("MPF100T", "MPF300T", "is for 'PolarFire MPF300T FCG484 -1'"),
                ("<cell>lm_math_fi_mult<", "<cell>lm_math_fi_format<", "is for 'lm_math_fi_format'"),
                ("@CWD@", "/another/build", "outside this build"),
                ("<cell>DFF</cell><cell>257<", "<cell>Flops</cell><cell>257<", "has no 'DFF'"),
                ("<cell>Math</cell><cell>4<", "<cell>Math</cell><cell>4.5<", "Math is not a count"),
                ("<cell>uSRAM<", "<cell>LSRAM<", "repeats a row of 'Resource Usage'"),
                ("<cell>Used</cell>", "<cell>Free</cell>", "other columns"),
                ("Detailed Logic Resource Usage", "Resource Usage", "has 2 tables 'Resource Usage'"),
                ("<name>Resource Usage", "<name>Resources", "has 0 tables 'Resource Usage'")):
            self.assertIn(old, LIBERO_XML)
            self.install("libero", files={LIBERO_REPORT: LIBERO_XML.replace(old, new)})
            self.assert_unusable(reason, "libero")
        # No report, and a figure that stands in the metrics file instead.
        good = self.install("libero").read_text(encoding="utf-8")
        for old, new, reason in ((repr(LIBERO_REPORT), repr("elsewhere.xml"), "^no lm_math_fi_mult_compile_"),
                                 ("'lut': 'report'", "'lut': '144'", "^lut is '144', not 'report'$")):
            self.assertIn(old, good)
            self.executable(self.bin / "libero", good.replace(old, new))
            self.assert_unusable(reason, "libero")

    # -- timing_fail --------------------------------------------------------

    def test_a_negative_slack_fails(self) -> None:
        # A violation smaller than the printed resolution keeps its sign.
        for slack, fmax in (("-2.500", "80.00"), ("-0.001", "99.99"), ("-0.000", "100.00")):
            self.install("vivado", setup_slack_ns=slack)
            self.assert_result(self.run_script("--tools", "vivado"), 1, vivado="timing_fail")
            self.assertEqual(fmax, self.rows[0]["fmax_mhz"])
        self.install("vivado", setup_slack_ns="0.000")
        self.assert_result(self.run_script("--tools", "vivado"), 0, vivado="pass")

    # -- missing ------------------------------------------------------------

    def test_a_requested_tool_that_is_missing_fails_the_run(self) -> None:
        self.install("vivado")
        self.assert_result(self.run_script("--tools", "vivado,quartus"), 1,
                           vivado="pass", quartus="missing")

    def test_auto_lists_the_tools_it_does_not_find(self) -> None:
        self.install("vivado")
        self.assert_result(self.run_script(), 0, vivado="pass", quartus="missing",
                           radiant="missing", libero="missing")
        self.assertEqual(["1.2.3", "unknown", "unknown", "unknown"], [row["tool_version"] for row in self.rows])

    def test_a_run_that_finds_no_tool_fails(self) -> None:
        self.assert_result(self.run_script(), 2, vivado="missing", quartus="missing",
                           radiant="missing", libero="missing")

    def test_a_tool_named_by_path_or_directory_is_not_replaced(self) -> None:
        self.install("vivado")
        for option, value in (("--vivado", str(self.dir / "none" / "vivado")),
                              ("--vivado", "./vivado"),
                              ("--vivado", "vivado-2099"),
                              ("--vivado-dir", str(self.dir / "none"))):
            self.assert_result(self.run_script("--tools", "vivado", option, value), 2, vivado="missing")

    # -- the tool that runs -------------------------------------------------

    def test_a_relative_tool_is_the_one_the_caller_sees(self) -> None:
        # Every way to name a tool relative to the caller's directory. The copy on
        # PATH fails, and so does one under the repository or the build directory.
        self.install("vivado", code=9)
        caller = self.dir / "caller"
        self.install("vivado", path=caller / "tools" / "vivado")
        git = str(self.bin)
        for args, path in ((("--vivado", "./tools/vivado"), git), (("--vivado", "tools/vivado"), git),
                           (("--vivado-dir", "tools"), git), ((), f"tools{os.pathsep}{git}")):
            self.assert_result(self.run_script("--tools", "vivado", *args, cwd=caller, path=path), 0, vivado="pass")
            log = (Path(self.rows[0]["report_dir"]) / "run_vivado.log").read_text(encoding="utf-8")
            self.assertTrue(log.startswith(f"+ {caller / 'tools' / 'vivado'} "), log)

    def test_a_linked_tool_is_started_under_its_own_name(self) -> None:
        # Vendor launchers look at the name they were started under.
        self.executable(self.dir / "launcher", f"#!/bin/sh\ntest \"${{0##*/}}\" = vivado && exec {self.dir}/real\n")
        self.install("vivado", path=self.dir / "real")
        (self.bin / "vivado").symlink_to(self.dir / "launcher")
        self.assert_result(self.run_script("--tools", "vivado"), 0, vivado="pass")

    def test_a_tool_failure_is_not_hidden_by_good_metrics(self) -> None:
        self.install("vivado", code=3)
        self.assert_result(self.run_script("--tools", "vivado"), 1, vivado="tool_failed")
        self.assertEqual(("exit code 3", ""), (self.rows[0]["detail"], self.rows[0]["fmax_mhz"]))

    def test_a_tool_that_cannot_start_leaves_the_other_builds(self) -> None:
        path = self.dir / "vivado"
        path.write_text("not a program\n", encoding="utf-8")
        self.install("quartus")
        self.assert_result(self.run_script("--tools", "vivado,quartus", "--vivado", str(path)), 1,
                           vivado="tool_failed", quartus="pass")
        self.assertIn("could not be started", self.rows[0]["detail"])

    def test_a_build_that_cannot_be_prepared_leaves_the_other_builds(self) -> None:
        self.install("vivado")
        self.install("quartus")
        prelude = ("def fail(*args): raise PermissionError(13, 'denied')\n"
                   "synth.SCRIPT_WRITERS['vivado'] = fail\n")
        self.assert_result(self.run_script("--tools", "vivado,quartus", prelude=prelude), 1,
                           vivado="tool_failed", quartus="pass")
        self.assertIn("could not be run", self.rows[0]["detail"])

    def test_a_tool_that_waits_for_input_ends(self) -> None:
        self.executable(self.bin / "vivado", f"#!{sys.executable}\nimport sys\nsys.stdin.read()\n")
        self.assert_run_unusable("^no metrics.txt$")

    def test_output_the_terminal_cannot_show_does_not_stop_the_run(self) -> None:
        self.install("vivado", output="temperature 85 \u00b0C\n")
        self.assert_result(self.run_script("--tools", "vivado", PYTHONIOENCODING="ascii", PYTHONUTF8="0"), 0,
                           vivado="pass")

    # -- build directories --------------------------------------------------

    def test_every_build_has_its_own_directory(self) -> None:
        # The second build leaves no metrics, next to the good ones of the first.
        self.install("vivado")
        self.assert_result(self.run_script("--tools", "vivado"), 0, vivado="pass")
        first = Path(self.rows[0]["report_dir"])
        self.install("vivado", metrics=False)
        self.assert_run_unusable("^no metrics.txt$", "--keep-build")
        second = Path(self.rows[0]["report_dir"])
        self.assertNotEqual(first, second)
        self.assertEqual(first.parent, second.parent)
        self.assertTrue((first / "metrics.txt").exists())
        # Without --keep-build the earlier directories are gone.
        self.assert_run_unusable("^no metrics.txt$")
        self.assertFalse(first.exists() or second.exists())

    # -- the run itself -----------------------------------------------------

    def test_emit_only_is_scripted_whatever_is_installed(self) -> None:
        self.assert_result(self.run_script("--tools", "vivado,libero", "--emit-only"), 0,
                           vivado="scripted", libero="scripted")
        self.assertEqual(["unknown", "unknown"], [row["tool_version"] for row in self.rows])
        self.assertTrue((Path(self.rows[0]["report_dir"]) / "run_vivado.tcl").exists())

    def test_a_malformed_clock_period_is_refused(self) -> None:
        self.install("vivado")
        for period in ("2,5", "0", "0.000", "-2", "+2", "nan", "inf", "1e1", "2.", ".5", "0.0001", "2.5ns",
                       "1_0", " 2", "", "\u0662", "1" + 30 * "0"):
            self.assertEqual(2, self.run_script("--tools", "vivado", f"--clock-period={period}"), period)
            self.assertEqual({}, self.statuses())

    def test_a_request_for_nothing_is_an_error_that_deletes_nothing(self) -> None:
        self.install("vivado")
        self.run_script("--tools", "vivado")
        for args in (("--tools", ","), ("--module", "nothing"), ("--clock-period", "2,5")):
            self.assertEqual(2, self.run_script(*args))
            self.assertEqual({"vivado": "pass"}, self.statuses())
        self.assertEqual(2, self.run_script("--tools", "vivado", module=","))

    def test_a_tool_or_module_named_twice_is_built_once(self) -> None:
        self.install("vivado")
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
