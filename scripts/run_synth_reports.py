#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 LogiMentor

"""Run local FPGA builds and collect timing/utilization summaries.

Each build runs in a new directory under a run id of its own. The script the tool
runs there asks the tool for the figures through its Tcl commands and writes them
to one file, metrics.txt. Nothing else is read, except the one report that file
may name for a figure the tool has no command for; logs are kept but never parsed.

Every requested build ends in one of these statuses:

  scripted         --emit-only: the vendor script was written, nothing was run
  missing          the tool was not found, so nothing was built
  tool_failed      the build could not be prepared, or the tool could not be
                   started or returned a non-zero code
  metrics_missing  the tool returned 0, but its metrics file is absent, unreadable
                   or incomplete, or describes another build than this one
  timing_fail      the setup slack at the requested clock period is negative
  unvalidated      every figure was read and setup timing is met, but the way this
                   tool's figures are collected has not been checked against a
                   real run (see VALIDATED_TOOLS)
  pass             as unvalidated, for a tool whose collection has been checked

Only setup timing is judged. Hold is not checked.

The run returns 0 only if every build is pass or scripted. The one exception is
a tool that --tools auto looked for and did not find: it is listed as missing and
does not fail the run, unless no tool was found at all.
"""

from __future__ import annotations

import argparse
import csv
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

# The shared VHDL lexer lives next to this script. A bytecode cache beside it
# would be generated output outside build/.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from vhdl_lexer import vhdl_code_lines  # noqa: E402


ROOT = Path(__file__).resolve().parents[1]

# ---------------------------------------------------------------------------
# Local environment configuration
# ---------------------------------------------------------------------------
# Edit this block for the workstation that runs the local vendor builds.
# Values can also be overridden through the matching LM_SYNTH_* environment
# variables or command-line options.

HOST_PLATFORM = "auto"  # auto, windows, linux
CLOCK_PERIOD_NS = "10.000"
OUTPUT_ROOT = Path("build") / "synth"
DEFAULT_TOOLS = ("vivado", "quartus", "radiant", "libero")

TOOL_INSTALL_DIRS = {
    "vivado": os.environ.get("LM_SYNTH_VIVADO_DIR", ""),
    "quartus": os.environ.get("LM_SYNTH_QUARTUS_DIR", ""),
    "radiant": os.environ.get("LM_SYNTH_RADIANT_DIR", ""),
    "libero": os.environ.get("LM_SYNTH_LIBERO_DIR", ""),
}

TOOL_EXECUTABLES = {
    "vivado": os.environ.get("LM_SYNTH_VIVADO_EXE", "vivado"),
    "quartus": os.environ.get("LM_SYNTH_QUARTUS_SH", "quartus_sh"),
    "radiant": os.environ.get("LM_SYNTH_RADIANTC", "radiantc"),
    "libero": os.environ.get("LM_SYNTH_LIBERO_EXE", "libero"),
}

VIVADO_PART = os.environ.get("LM_SYNTH_VIVADO_PART", "xc7a35tcsg324-1")

QUARTUS_FAMILY = os.environ.get("LM_SYNTH_QUARTUS_FAMILY", "Cyclone V")
QUARTUS_DEVICE = os.environ.get("LM_SYNTH_QUARTUS_DEVICE", "5CSEMA5F31C6")

RADIANT_DEVICE = os.environ.get("LM_SYNTH_RADIANT_DEVICE", "LIFCL-40-9BG400C")
RADIANT_PERFORMANCE = os.environ.get("LM_SYNTH_RADIANT_PERFORMANCE", "9_High-Performance_1.0V")
RADIANT_SYNTH = os.environ.get("LM_SYNTH_RADIANT_SYNTH", "synplify")

LIBERO_FAMILY = os.environ.get("LM_SYNTH_LIBERO_FAMILY", "PolarFire")
LIBERO_DIE = os.environ.get("LM_SYNTH_LIBERO_DIE", "MPF100T")
LIBERO_PACKAGE = os.environ.get("LM_SYNTH_LIBERO_PACKAGE", "FCG484")
LIBERO_SPEED = os.environ.get("LM_SYNTH_LIBERO_SPEED", "-1")

# ---------------------------------------------------------------------------

LIB_NAME = "lm_math_fi_lib"

SRC_FILES = [
    "src/lm_math_fi_pkg.vhd",
    "src/lm_math_fi_delay.vhd",
    "src/lm_math_fi_format.vhd",
    "src/lm_math_fi_add_sub.vhd",
    "src/lm_math_fi_mult.vhd",
    "src/lm_math_fi_mult_add.vhd",
]

SYNTH_TOPS = [
    "lm_math_fi_delay",
    "lm_math_fi_format",
    "lm_math_fi_add_sub",
    "lm_math_fi_mult",
    "lm_math_fi_mult_add",
]

UNKNOWN = "unknown"

# The tools whose collection has been checked against a real run. A tool may be
# added only together with scripts/synth_fixtures/<tool>/, which holds a metrics
# file this script produced and the vendor reports it was checked against, free of
# license, host and user details; test_run_synth_reports.py requires them.
VALIDATED_TOOLS: tuple[str, ...] = ()

METRICS_SCHEMA = "lm_math_fi_synth_metrics/1"
METRICS_FILE = "metrics.txt"
UTILIZATION = ("lut", "ff", "dsp", "ram")
# The lines of a metrics file, in the order the generated scripts write them.
METRICS_KEYS = ("schema", "run_id", "tool", "tool_version", "top", "device", "clock_period_ns",
                "setup_slack_ns", *UTILIZATION, "report", "end")
# What a figure holds if the report named in the metrics file has it.
IN_REPORT = "report"

TOOL_SUBDIRS = {
    "vivado": ("", "bin"),
    "quartus": ("", "bin", "bin64", "quartus/bin", "quartus/bin64"),
    "radiant": ("", "bin", "bin/nt", "bin/nt64", "bin/lin", "bin/lin64"),
    "libero": ("", "bin", "Designer/bin"),
}

TOOL_BASENAMES = {
    "vivado": "vivado",
    "quartus": "quartus_sh",
    "radiant": "radiantc",
    "libero": "libero",
}


@dataclass
class SynthResult:
    tool: str
    top: str
    status: str
    report_dir: Path
    device: str
    commit: str
    clock_period_ns: Decimal
    generics: str = UNKNOWN
    run_id: str = ""
    detail: str = ""
    tool_version: str = UNKNOWN
    fmax_mhz: float | None = None
    wns_ns: Decimal | None = None
    utilization: dict[str, str] = field(default_factory=dict)


class BadMetrics(Exception):
    """The metrics of a build cannot be used; the message says why."""


@dataclass(frozen=True)
class Metrics:
    tool_version: str
    setup_slack_ns: Decimal
    utilization: dict[str, str]


def host_is_windows() -> bool:
    if HOST_PLATFORM.lower() == "windows":
        return True
    if HOST_PLATFORM.lower() == "linux":
        return False
    return platform.system().lower().startswith("win")


def abs_path(path: Path | str) -> Path:
    """`path`, taken from the top of the repository if it is relative."""
    path = Path(path)
    if not path.is_absolute():
        path = ROOT / path
    return path.resolve()


def caller_path(path: str) -> Path:
    """`path`, taken from the caller's working directory if it is relative. Links
    are kept: some tools look at the name they were started under."""
    return Path(os.path.abspath(path))


def path_is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def executable_names(tool: str, executable: str) -> list[str]:
    name = Path(executable).name or TOOL_BASENAMES[tool]
    if host_is_windows() and not name.lower().endswith((".bat", ".exe")):
        return [name, name + ".bat", name + ".exe"]
    return [name]


def resolve_tool(tool: str, executable: str, install_dir: str) -> str | None:
    """The absolute path of the executable to run, or None. An executable or
    directory the user names is the only place looked at: another copy on PATH
    never stands in for it. The builds run in directories of their own, so a path
    that stayed relative could name another file there."""
    # Tested on the text, because Path("./vivado") is the same as Path("vivado").
    if "/" in executable or os.sep in executable:
        candidate = caller_path(executable)
        return str(candidate) if candidate.is_file() else None

    names = executable_names(tool, executable)
    if install_dir:
        root = caller_path(install_dir)
        for subdir in TOOL_SUBDIRS[tool]:
            for name in names:
                candidate = root / subdir / name
                if candidate.is_file():
                    return str(candidate)
        return None

    for name in names:
        found = shutil.which(name)
        if found:
            return str(caller_path(found))
    return None


def device_name(tool: str) -> str:
    return {
        "vivado": VIVADO_PART,
        "quartus": f"{QUARTUS_FAMILY} {QUARTUS_DEVICE}",
        "radiant": RADIANT_DEVICE,
        "libero": f"{LIBERO_FAMILY} {LIBERO_DIE} {LIBERO_PACKAGE} {LIBERO_SPEED}",
    }[tool]


def source_commit(root: Path) -> str:
    """The commit checked out at `root`, marked -dirty if the tree differs from
    it, or "unknown" where `root` is not the top of a Git checkout."""
    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=root, check=True, text=True, encoding="utf-8",
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout.strip()

    try:
        if Path(git("rev-parse", "--show-toplevel")).resolve() != root.resolve():
            return UNKNOWN
        return git("rev-parse", "HEAD") + ("-dirty" if git("status", "--porcelain") else "")
    except (OSError, subprocess.CalledProcessError):
        return UNKNOWN


def default_generics(top: str) -> str:
    """Each generic of `top` and its default, as the entity declares them. The
    generated scripts set no generic, so these are the values that are built."""
    code = "\n".join(vhdl_code_lines((ROOT / "src" / f"{top}.vhd").read_text(encoding="utf-8")))
    entity = re.search(rf"\bentity\s+{top}\s+is\s+generic\s*\((.*?)\)\s*;\s*port\b", code,
                       re.DOTALL | re.IGNORECASE)
    values = []
    for declaration in entity.group(1).split(";") if entity else []:
        match = re.fullmatch(r"\s*(\w+)\s*:[^:]*:=\s*(\S+)\s*", declaration)
        if match is None:
            raise ValueError(f"cannot read a generic of {top}: {declaration.strip()!r}")
        values.append(f"{match.group(1)}={match.group(2)}")
    if not values:
        raise ValueError(f"cannot read the generics of {top}")
    return " ".join(values)


def tcl_path(path: Path | str) -> str:
    return abs_path(path).as_posix()


def tcl_quote(value: str | Path) -> str:
    text = str(value).replace("\\", "/")
    return "{" + text.replace("}", "\\}") + "}"


def write_file(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def source_list_tcl() -> str:
    return " ".join(tcl_quote(tcl_path(ROOT / src)) for src in SRC_FILES)


def write_common_sdc(work_dir: Path, clock_period_ns: Decimal) -> Path:
    sdc = work_dir / "clock.sdc"
    write_file(
        sdc,
        f"create_clock -name clk_i -period {clock_period_ns} [get_ports {{clk_i}}]\n",
    )
    return sdc


# What every generated script starts with. lm_ask records one figure; a question
# the tool cannot answer leaves it empty, which never counts as a figure. The file
# is renamed into place, so a run cut short leaves none.
METRICS_TCL = """\
proc lm_ask {key command} {
  global lm_metrics
  if {[catch {uplevel #0 $command} value]} {
    puts "lm_ask: no $key: $value"
    set value ""
  }
  set lm_metrics($key) [string trim [regsub -all {\\\\s+} $value { }]]
}
proc lm_write_metrics {path keys} {
  global lm_metrics
  set lm_metrics(end) complete
  set file [open $path.part w]
  fconfigure $file -encoding utf-8 -translation lf
  foreach key $keys { puts $file "$key=$lm_metrics($key)" }
  close $file
  file rename $path.part $path
}
"""


def metrics_tcl(tool: str, top: str, work_dir: Path) -> str:
    return (METRICS_TCL + f"set lm_metrics(schema) {{{METRICS_SCHEMA}}}\n"
            f"set lm_metrics(run_id) {{{work_dir.name}}}\n"
            f"set lm_metrics(tool) {{{tool}}}\n"
            f"set lm_metrics(report) {{{metrics_report(tool, top) or 'none'}}}\n")


def write_metrics_tcl(work_dir: Path) -> str:
    return f"lm_write_metrics {tcl_quote(tcl_path(work_dir / METRICS_FILE))} {{{' '.join(METRICS_KEYS)}}}\n"


def vivado_script(top: str, work_dir: Path, clock_period_ns: Decimal) -> Path:
    script = work_dir / "run_vivado.tcl"
    write_file(
        script,
        f"""{metrics_tcl("vivado", top, work_dir)}
set part {VIVADO_PART}
set src_files [list {source_list_tcl()}]
create_project -in_memory -part ${{part}}
set_property target_language VHDL [current_project]
foreach src ${{src_files}} {{
  read_vhdl -vhdl2008 -library {LIB_NAME} $src
}}
synth_design -top {top} -part ${{part}} -mode out_of_context
create_clock -period {clock_period_ns} -name clk_i [get_ports clk_i]
opt_design
place_design
route_design

# For the reader only: the figures below do not come from these reports.
report_utilization -file {tcl_quote(tcl_path(work_dir / "utilization.rpt"))}
report_timing_summary -delay_type max -file {tcl_quote(tcl_path(work_dir / "timing.rpt"))}

# Two functions packed in the O5 and O6 outputs of one LUT are one LUT used.
proc lm_lut_sites {{}} {{
  set sites {{}}
  foreach cell [get_cells -hierarchical -quiet -filter {{IS_PRIMITIVE && BEL =~ "*LUT"}}] {{
    lappend sites [get_property LOC $cell]/[regsub {{[56]LUT$}} [get_property BEL $cell] {{LUT}}]
  }}
  return [llength [lsort -unique $sites]]
}}
proc lm_cells {{filter}} {{
  return [llength [get_cells -hierarchical -quiet -filter "IS_PRIMITIVE && ($filter)"]]
}}
lm_ask tool_version {{version -short}}
lm_ask top {{get_property TOP [current_design]}}
lm_ask device {{get_property PART [current_design]}}
lm_ask clock_period_ns {{get_property PERIOD [get_clocks clk_i]}}
lm_ask setup_slack_ns {{get_property SLACK [get_timing_paths -setup -max_paths 1]}}
lm_ask lut {{lm_lut_sites}}
lm_ask ff {{lm_cells {{PRIMITIVE_TYPE =~ "FLOP_LATCH.*" || PRIMITIVE_TYPE =~ "REGISTER.*"}}}}
lm_ask dsp {{lm_cells {{REF_NAME =~ "DSP48*"}}}}
lm_ask ram {{
  set halves [expr {{2 * [lm_cells {{REF_NAME =~ "RAMB36*"}}] + [lm_cells {{REF_NAME =~ "RAMB18*"}}]}}]
  expr {{$halves % 2 ? $halves / 2.0 : $halves / 2}}
}}
{write_metrics_tcl(work_dir)}""",
    )
    return script


def quartus_script(top: str, work_dir: Path, clock_period_ns: Decimal) -> Path:
    sdc = write_common_sdc(work_dir, clock_period_ns)
    script = work_dir / "run_quartus.tcl"
    metrics_script = work_dir / "quartus_metrics.tcl"
    assignments = "\n".join(
        f"set_global_assignment -name VHDL_FILE {tcl_quote(tcl_path(ROOT / src))} -library {LIB_NAME}"
        for src in SRC_FILES
    )
    # The timing commands exist only in quartus_sta, which is started from the
    # installation that runs this script.
    write_file(
        script,
        f"""load_package flow
project_new {top} -overwrite
set_global_assignment -name FAMILY {tcl_quote(QUARTUS_FAMILY)}
set_global_assignment -name DEVICE {tcl_quote(QUARTUS_DEVICE)}
set_global_assignment -name TOP_LEVEL_ENTITY {top}
set_global_assignment -name VHDL_INPUT_VERSION VHDL_2008
{assignments}
set_global_assignment -name SDC_FILE {tcl_quote(tcl_path(sdc))}
execute_flow -compile
project_close
exec [file join $quartus(binpath) quartus_sta] -t {tcl_quote(tcl_path(metrics_script))} >@stdout 2>@stderr
""",
    )
    write_file(
        metrics_script,
        f"""{metrics_tcl("quartus", top, work_dir)}
load_package report
project_open {top}
load_report
create_timing_netlist
read_sdc
update_timing_netlist

proc lm_fitter_row {{name}} {{
  set id [get_report_panel_id {{Fitter||Fitter Summary}}]
  for {{set row 0}} {{$row < [get_number_of_rows -id $id]}} {{incr row}} {{
    set cells [get_report_panel_row -id $id -row $row]
    if {{[lindex $cells 0] eq $name}} {{ return [lindex $cells 1] }}
  }}
  error "the Fitter Summary has no row $name"
}}
# The count before the total of a figure such as "1,234 / 5,678 ( 1 % )".
proc lm_used {{text}} {{
  return [string map {{, {{}}}} [lindex [split [string trim $text]] 0]]
}}
# The worst setup slack over every operating condition of the device.
proc lm_setup_slack {{}} {{
  set slacks {{}}
  foreach_in_collection condition [get_available_operating_conditions] {{
    set_operating_conditions $condition
    update_timing_netlist
    set found 0
    foreach_in_collection path [get_timing_paths -setup -npaths 1] {{
      lappend slacks [get_path_info $path -slack]
      set found 1
    }}
    if {{!$found}} {{ error "no setup path at $condition" }}
  }}
  return [lindex [lsort -real $slacks] 0]
}}
lm_ask tool_version {{lrange $quartus(version) 1 3}}
lm_ask top {{lm_fitter_row {{Top-level Entity Name}}}}
lm_ask device {{concat [lm_fitter_row Family] [lm_fitter_row Device]}}
lm_ask clock_period_ns {{get_clock_info -period clk_i}}
lm_ask setup_slack_ns {{lm_setup_slack}}
lm_ask lut {{lm_used [get_fitter_resource_usage -alut -used]}}
lm_ask ff {{lm_used [get_fitter_resource_usage -reg -used]}}
lm_ask dsp {{lm_used [get_fitter_resource_usage -resource {{Total DSP Blocks}}]}}
lm_ask ram {{lm_used [get_fitter_resource_usage -mem_bit -used]}}
{write_metrics_tcl(work_dir)}project_close
""",
    )
    return script


def radiant_script(top: str, work_dir: Path, clock_period_ns: Decimal) -> Path:
    sdc = write_common_sdc(work_dir, clock_period_ns)
    script = work_dir / "run_radiant.tcl"
    sources = "\n".join(
        f"prj_add_source -work {LIB_NAME} {tcl_quote(tcl_path(ROOT / src))}" for src in SRC_FILES
    )
    # prj_open_milestone loads the routed design in memory, where the des_ and
    # sta_ commands can read it. Radiant documents no command that returns the top.
    write_file(
        script,
        f"""{metrics_tcl("radiant", top, work_dir)}
prj_create -name {top} -impl impl1 -dev {RADIANT_DEVICE} -performance {RADIANT_PERFORMANCE} -synthesis {RADIANT_SYNTH}
{sources}
prj_add_source {tcl_quote(tcl_path(sdc))}
prj_set_top_module {top}
prj_run Synthesis -impl impl1
prj_run Map -impl impl1
prj_run PAR -impl impl1
prj_save
set lm_metrics(top) {top}
lm_ask device {{prj_device -part}}
prj_open_milestone -postpar

# For the reader only: the figures below do not come from this report.
sta_report_timing -file {tcl_quote(tcl_path(work_dir / "timing.twr"))}

lm_ask tool_version {{sys_install_version}}
lm_ask clock_period_ns {{sta_get_info -clock clk_i -period}}
lm_ask setup_slack_ns {{sta_get_slack -worst}}
lm_ask lut {{des_get_util_data -lut}}
lm_ask ff {{des_get_util_data -reg}}
lm_ask dsp {{des_get_util_data -dsp}}
lm_ask ram {{des_get_util_data -ebr}}
{write_metrics_tcl(work_dir)}""",
    )
    return script


def libero_script(top: str, work_dir: Path, clock_period_ns: Decimal) -> Path:
    sdc = write_common_sdc(work_dir, clock_period_ns)
    script = work_dir / "run_libero.tcl"
    timing_script = work_dir / "libero_timing.tcl"
    answers = tcl_quote(tcl_path(work_dir / "libero_timing.txt"))
    project = work_dir / "project"
    imports = "\n".join(
        f"import_files -hdl_source {tcl_quote(tcl_path(ROOT / src))} -library {LIB_NAME}"
        for src in SRC_FILES
    )
    # The SmartTime commands exist only in a script that VERIFYTIMING runs, which
    # leaves its answers in a file for this one. Libero has no command that returns
    # the top, the device or the resources: the compile report states all three.
    write_file(
        script,
        f"""{metrics_tcl("libero", top, work_dir)}
new_project \\
  -location {tcl_quote(tcl_path(project))} \\
  -name {top} \\
  -hdl VHDL \\
  -family {tcl_quote(LIBERO_FAMILY)} \\
  -die {tcl_quote(LIBERO_DIE)} \\
  -package {tcl_quote(LIBERO_PACKAGE)} \\
  -speed {tcl_quote(LIBERO_SPEED)}
{imports}
build_design_hierarchy
set_root -module {{{top}::{LIB_NAME}}}
import_files -sdc {tcl_quote(tcl_path(sdc))}
foreach tool {{SYNTHESIZE PLACEROUTE VERIFYTIMING}} {{
  organize_tool_files -tool $tool -file {tcl_quote(tcl_path(project / "constraint" / sdc.name))} \\
    -module {{{top}::{LIB_NAME}}} -input_type {{constraint}}
}}
run_tool -name {{SYNTHESIZE}}
run_tool -name {{PLACEROUTE}}
run_tool -name {{VERIFYTIMING}} -script {tcl_quote(tcl_path(timing_script))}
# For the reader only. This comes last: every run deletes the reports of the one before.
run_tool -name {{VERIFYTIMING}}
set file [open {answers}]
array set lm_metrics [read $file]
close $file
lm_ask tool_version {{get_libero_version}}
set lm_metrics(top) {top}
set lm_metrics(device) {tcl_quote(device_name("libero"))}
foreach key {{{' '.join(UTILIZATION)}}} {{ set lm_metrics($key) {IN_REPORT} }}
{write_metrics_tcl(work_dir)}save_project
close_project
""",
    )
    write_file(
        timing_script,
        f"""{METRICS_TCL}
proc lm_clock_period {{}} {{
  set periods {{}}
  foreach line [split [list_clocks] "\\n"] {{
    set cells [split $line |]
    if {{[string trim [lindex $cells 2]] eq "clk_i"}} {{ lappend periods [string trim [lindex $cells 5]] }}
  }}
  if {{[llength $periods] != 1}} {{ error "clk_i is listed [llength $periods] times" }}
  return [lindex $periods 0]
}}
# The worst setup slack over the operating conditions SmartTime offers. The paths
# are listed worst first, but every one of them is compared.
proc lm_setup_slack {{}} {{
  set slacks {{}}
  foreach condition {{slow_lv_ht slow_lv_lt fast_hv_lt}} {{
    set_options -max_opcond $condition
    set lines [split [string trim [list_paths -analysis max -format csv -clock clk_i -type reg_to_reg]] "\\n"]
    set column [lsearch -exact [split [lindex $lines 0] ,] "Slack (ns)"]
    if {{$column < 0 || [llength $lines] < 2}} {{ error "no setup path at $condition" }}
    foreach line [lrange $lines 1 end] {{ lappend slacks [lindex [split $line ,] $column] }}
  }}
  return [lindex [lsort -real $slacks] 0]
}}
lm_ask clock_period_ns {{lm_clock_period}}
lm_ask setup_slack_ns {{lm_setup_slack}}
set file [open {answers} w]
puts $file [array get lm_metrics]
close $file
""",
    )
    return script


SCRIPT_WRITERS = {
    "vivado": vivado_script,
    "quartus": quartus_script,
    "radiant": radiant_script,
    "libero": libero_script,
}


def command_for(tool: str, command: str, script: Path) -> list[str]:
    base = [command]
    if tool == "vivado":
        return base + ["-mode", "batch", "-source", str(script)]
    if tool == "quartus":
        return base + ["-t", str(script)]
    if tool == "radiant":
        return base + [str(script)]
    if tool == "libero":
        return base + [f"SCRIPT:{script}"]
    raise ValueError(f"unknown tool: {tool}")


def run_command(command: list[str], cwd: Path, log_file: Path) -> tuple[int | None, str]:
    """The tool's return code, or None and the reason if it could not be started.
    Its input is closed: a tool that stops at a prompt must end, not wait."""
    printable = " ".join(command)
    print(f"+ {printable}", flush=True)
    with log_file.open("w", encoding="utf-8", newline="\n") as log:
        log.write(f"+ {printable}\n")
        log.flush()
        try:
            proc = subprocess.Popen(
                command,
                cwd=cwd,
                text=True,
                encoding="utf-8",
                errors="replace",
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
        except OSError as exc:
            log.write(f"{exc}\n")
            return None, str(exc)
        with proc:
            assert proc.stdout is not None
            for line in proc.stdout:
                sys.stdout.write(line)
                log.write(line)
        return proc.returncode, ""


# A complete decimal number, as opposed to "", "inf", "1.", "2,5" or "<none>".
NUMBER = r"-?[0-9]+(?:\.[0-9]+)?"
COUNT = r"[0-9]+"


def metrics_report(tool: str, top: str) -> str | None:
    """The report that holds figures `tool` has no command for, in the build
    directory, or None. Only Libero needs one, for its resources."""
    if tool == "libero":
        return f"project/designer/{top}/{top}_compile_netlist_resources.xml"
    return None


def read_text(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        raise BadMetrics(f"no {path.name}") from None
    except OSError as exc:
        raise BadMetrics(f"{path.name} cannot be read: {exc.strerror}") from None
    except UnicodeDecodeError:
        raise BadMetrics(f"{path.name} is not text") from None


def read_metrics(work_dir: Path, tool: str, top: str, clock_period_ns: Decimal) -> Metrics:
    """The figures of the build that ran in `work_dir`, or BadMetrics."""
    text = read_text(work_dir / METRICS_FILE)
    if not text.endswith("\nend=complete\n"):
        raise BadMetrics(f"{METRICS_FILE} has no end marker")
    values: dict[str, str] = {}
    for line in text.splitlines():
        key, equals, value = line.partition("=")
        if not equals or key not in METRICS_KEYS:
            raise BadMetrics(f"{METRICS_FILE} has an unknown line: {line[:80]!r}")
        if key in values:
            raise BadMetrics(f"{METRICS_FILE} states {key} twice")
        values[key] = value
    absent = [key for key in METRICS_KEYS if not values.get(key)]
    if absent:
        raise BadMetrics(f"no value for {', '.join(absent)}")

    report = metrics_report(tool, top)
    requested = {"schema": METRICS_SCHEMA, "run_id": work_dir.name, "tool": tool, "top": top,
                 "device": device_name(tool), "report": report or "none"}
    for key, value in requested.items():
        if values[key] != value:
            raise BadMetrics(f"{key} is {values[key]!r}, not {value!r}")
    for key in ("clock_period_ns", "setup_slack_ns"):
        if not re.fullmatch(NUMBER, values[key]):
            raise BadMetrics(f"{key} is not a number: {values[key]!r}")
    if Decimal(values["clock_period_ns"]) != clock_period_ns:
        raise BadMetrics(f"clock_period_ns is {values['clock_period_ns']}, not {clock_period_ns}")

    utilization = {key: values[key] for key in UTILIZATION}
    if report is not None:
        for key, value in utilization.items():
            if value != IN_REPORT:
                raise BadMetrics(f"{key} is {value!r}, not {IN_REPORT!r}")
        utilization = read_libero_resources(work_dir, report, top)
    for key, value in utilization.items():
        # Vivado counts half of a block RAM tile.
        if not re.fullmatch(COUNT + (r"(?:\.5)?" if key == "ram" else ""), value):
            raise BadMetrics(f"{key} is not a count: {value!r}")
    return Metrics(values["tool_version"], Decimal(values["setup_slack_ns"]), utilization)


def read_libero_resources(work_dir: Path, report: str, top: str) -> dict[str, str]:
    """The resources in the XML compile report of Libero, which is a list of
    sections, each a <section><name> followed by a <table> of <row><cell>."""
    name = Path(report).name
    try:
        document = ElementTree.fromstring(read_text(work_dir / report))
    except ElementTree.ParseError as exc:
        raise BadMetrics(f"{name} is not complete XML: {exc}") from None

    def table(title: str) -> dict[str, list[str]]:
        """The rows under the section `title`, by their first cell."""
        items = list(document)
        found = [after for item, after in zip(items, items[1:])
                 if item.tag == "section" and item.findtext("name") == title and after.tag == "table"]
        if len(found) != 1:
            raise BadMetrics(f"{name} has {len(found)} tables {title!r}")
        rows: dict[str, list[str]] = {}
        for row in found[0].iter("row"):
            cells = [(cell.text or "").strip() for cell in row.iter("cell")]
            if not cells or cells[0] in rows:
                raise BadMetrics(f"{name} repeats a row of {title!r}")
            rows[cells[0]] = cells[1:]
        rows[""] = [(cell.text or "").strip() for cell in found[0].findall("header/cell")]
        return rows

    def cell(rows: dict[str, list[str]], key: str) -> str:
        if not rows.get(key):
            raise BadMetrics(f"{name} has no {key!r}")
        return rows[key][0]

    device = table("Device Selection")
    built_for = " ".join(cell(device, key) for key in ("Family", "Device", "Package", "Speed Grade"))
    if built_for != device_name("libero"):
        raise BadMetrics(f"{name} is for {built_for!r}, not {device_name('libero')!r}")
    source = table("Source Files")
    if cell(source, "Topcell") != top:
        raise BadMetrics(f"{name} is for {cell(source, 'Topcell')!r}, not {top!r}")
    if not path_is_relative_to(Path(cell(source, "Source")).resolve(), work_dir):
        raise BadMetrics(f"{name} is of a netlist outside this build")
    resources = table("Resource Usage")
    if resources[""][:2] != ["Type", "Used"]:
        raise BadMetrics(f"{name} has other columns than expected")
    count = {key: cell(resources, key) for key in ("4LUT", "DFF", "Math", "LSRAM", "uSRAM")}
    for key, value in count.items():
        if not re.fullmatch(COUNT, value):
            raise BadMetrics(f"{key} is not a count: {value!r}")
    return {"lut": count["4LUT"], "ff": count["DFF"], "dsp": count["Math"],
            "ram": str(int(count["LSRAM"]) + int(count["uSRAM"]))}


def is_violation(slack_ns: Decimal) -> bool:
    """A printed -0.000 is a violation too: it is a negative slack, rounded."""
    return slack_ns.is_signed()


def fmax_of(slack_ns: Decimal, clock_period_ns: Decimal) -> float:
    if slack_ns >= clock_period_ns:
        raise BadMetrics(f"setup_slack_ns is {slack_ns}, not below the period")
    return float(1000 / (clock_period_ns - slack_ns))


def new_work_dir(output_root: Path, tool: str, top: str) -> Path:
    """A directory no other build has used, named by the run id of this one."""
    run_id = f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{secrets.token_hex(4)}"
    work_dir = output_root / tool / top / run_id
    work_dir.mkdir(parents=True)
    return work_dir


def build_one(
    tool: str,
    top: str,
    command: str | None,
    output_root: Path,
    clock_period_ns: Decimal,
    commit: str,
    emit_only: bool,
) -> SynthResult:
    result = SynthResult(
        tool=tool,
        top=top,
        status="tool_failed",
        report_dir=output_root / tool / top,
        device=device_name(tool),
        commit=commit,
        clock_period_ns=clock_period_ns,
    )
    try:
        result.generics = default_generics(top)
        if command is None and not emit_only:
            result.status = "missing"
            result.detail = "tool not found"
            return result
        work_dir = new_work_dir(output_root, tool, top)
        result.report_dir = work_dir
        result.run_id = work_dir.name
        script = SCRIPT_WRITERS[tool](top, work_dir, clock_period_ns)
        if command is None or emit_only:
            result.status = "scripted"
            return result
        # Not <tool>.log: Vivado writes a vivado.log of its own in this directory.
        returncode, error = run_command(command_for(tool, command, script), work_dir, work_dir / f"run_{tool}.log")
    except (OSError, ValueError) as exc:
        result.detail = f"the build could not be run: {exc}"
        return result
    if returncode != 0:
        result.detail = f"could not be started: {error}" if returncode is None else f"exit code {returncode}"
        return result

    try:
        metrics = read_metrics(work_dir, tool, top, clock_period_ns)
        fmax_mhz = fmax_of(metrics.setup_slack_ns, clock_period_ns)
    except BadMetrics as exc:
        result.status = "metrics_missing"
        result.detail = str(exc)
        return result
    result.tool_version = metrics.tool_version
    result.wns_ns = metrics.setup_slack_ns
    result.fmax_mhz = fmax_mhz
    result.utilization = metrics.utilization
    if is_violation(metrics.setup_slack_ns):
        result.status = "timing_fail"
        result.detail = f"setup slack {metrics.setup_slack_ns} ns"
    elif tool not in VALIDATED_TOOLS:
        result.status = "unvalidated"
        result.detail = f"the figures of {tool} have not been checked against a real run"
    else:
        result.status = "pass"
    return result


def split_names(values: list[str], known: tuple[str, ...] | list[str], what: str) -> list[str]:
    """The names in comma-separated `values`, once each. Naming none is an error:
    a run that builds nothing must not look like one that succeeded."""
    names = [item.strip().lower() for value in values for item in value.split(",") if item.strip()]
    unknown = [name for name in names if name not in known]
    if unknown:
        raise argparse.ArgumentTypeError(f"unknown {what}(s): {', '.join(unknown)}")
    if not names:
        raise argparse.ArgumentTypeError(f"no {what} named")
    return list(dict.fromkeys(names))


def parse_tools(value: str) -> list[str]:
    if value == "auto":
        return list(DEFAULT_TOOLS)
    return split_names([value], DEFAULT_TOOLS, "tool")


def parse_modules(values: list[str] | None) -> list[str]:
    if values is None:
        return list(SYNTH_TOPS)
    return split_names(values, SYNTH_TOPS, "module")


def parse_period(value: str) -> Decimal:
    """A clock period in ns, no finer than the picoseconds the constraints hold."""
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,3})?", value) or not Decimal(value):
        raise argparse.ArgumentTypeError(f"not a clock period in ns, such as 2.5: {value!r}")
    try:
        return Decimal(value).quantize(Decimal("0.001"))
    except InvalidOperation:
        raise argparse.ArgumentTypeError(f"too long for a clock period in ns: {value!r}") from None


def summary_paths(output_root: Path) -> tuple[Path, Path]:
    return output_root / "synthesis_summary.csv", output_root / "synthesis_summary.md"


def write_summary(results: list[SynthResult], output_root: Path) -> None:
    csv_path, md_path = summary_paths(output_root)
    figures = [
        [
            "" if result.fmax_mhz is None else f"{result.fmax_mhz:.2f}",
            "" if result.wns_ns is None else str(result.wns_ns),
            *(result.utilization.get(key, "") for key in UTILIZATION),
        ]
        for result in results
    ]
    conditions = [
        [result.tool_version, result.device, result.commit, str(result.clock_period_ns), result.generics,
         result.run_id]
        for result in results
    ]

    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["tool", "module", "status", "fmax_mhz", "wns_ns", "lut", "reg", "dsp", "ram", "report_dir",
                         "detail", "tool_version", "device", "commit", "clock_period_ns", "generics", "run_id"])
        for result, figure, condition in zip(results, figures, conditions):
            writer.writerow([result.tool, result.top, result.status, *figure, str(result.report_dir),
                             result.detail, *condition])

    def row(*cells: str) -> str:
        return "| " + " | ".join(" ".join(cell.replace("|", "\\|").split()) for cell in cells) + " |"

    lines = [
        "# Local Synthesis Summary",
        "",
        "| Tool | Module | Status | Fmax MHz | WNS ns | LUT | Reg | DSP | RAM | Detail |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---|",
        *(row(result.tool, f"`{result.top}`", result.status, *figure, result.detail)
          for result, figure in zip(results, figures)),
        "",
        "## Build Conditions",
        "",
        "| Tool | Module | Tool version | Device | Commit | Clock ns | Generics | Run id |",
        "|---|---|---|---|---|---:|---|---|",
        *(row(result.tool, f"`{result.top}`", *condition) for result, condition in zip(results, conditions)),
        "",
        "WNS is the worst setup slack; hold is not checked. Each build is in <tool>/<module>/<run id>.",
    ]
    write_file(md_path, "\n".join(lines) + "\n")


def list_tools(commands: dict[str, str], install_dirs: dict[str, str]) -> None:
    for tool in DEFAULT_TOOLS:
        command = commands[tool]
        install_dir = install_dirs[tool] or "<PATH>"
        found = resolve_tool(tool, command, install_dirs[tool])
        status = found if found else "not found"
        print(f"{tool:8s} dir={install_dir} exe={command} -> {status}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--tools",
        default="auto",
        help="Comma-separated tools to run, or auto for every known tool that is installed. "
             "A tool named here that is not found fails the run.",
    )
    parser.add_argument(
        "--module",
        action="append",
        help="Module to build. May be repeated or comma-separated. Defaults to all modules.",
    )
    parser.add_argument(
        "--clock-period",
        type=parse_period,
        default=CLOCK_PERIOD_NS,
        help="Clock period in ns used for generated constraints.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=OUTPUT_ROOT,
        help="Output directory for generated scripts, logs, and summaries.",
    )
    parser.add_argument("--vivado-dir", default=TOOL_INSTALL_DIRS["vivado"], help="Vivado install or bin directory")
    parser.add_argument("--quartus-dir", default=TOOL_INSTALL_DIRS["quartus"], help="Quartus install or bin directory")
    parser.add_argument("--radiant-dir", default=TOOL_INSTALL_DIRS["radiant"], help="Radiant install or bin directory")
    parser.add_argument("--libero-dir", default=TOOL_INSTALL_DIRS["libero"], help="Libero install or bin directory")
    parser.add_argument("--vivado", default=TOOL_EXECUTABLES["vivado"], help="Vivado executable name or path")
    parser.add_argument("--quartus-sh", default=TOOL_EXECUTABLES["quartus"], help="quartus_sh executable name or path")
    parser.add_argument("--radiantc", default=TOOL_EXECUTABLES["radiant"], help="radiantc executable name or path")
    parser.add_argument("--libero", default=TOOL_EXECUTABLES["libero"], help="Libero executable name or path")
    parser.add_argument(
        "--emit-only",
        action="store_true",
        help="Generate vendor scripts without running the tools.",
    )
    parser.add_argument(
        "--list-tools",
        action="store_true",
        help="Print tool discovery results and exit.",
    )
    parser.add_argument(
        "--keep-build",
        action="store_true",
        help="Keep the directories of earlier builds. They are never read again.",
    )
    args = parser.parse_args()

    # A tool may print what this terminal cannot show.
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="backslashreplace")

    commands = {
        "vivado": args.vivado,
        "quartus": args.quartus_sh,
        "radiant": args.radiantc,
        "libero": args.libero,
    }
    install_dirs = {
        "vivado": args.vivado_dir,
        "quartus": args.quartus_dir,
        "radiant": args.radiant_dir,
        "libero": args.libero_dir,
    }

    if args.list_tools:
        list_tools(commands, install_dirs)
        return 0

    try:
        selected_tools = parse_tools(args.tools)
        modules = parse_modules(args.module)
    except argparse.ArgumentTypeError as exc:
        parser.error(str(exc))
    output_root = abs_path(args.output_dir)
    build_root = abs_path("build")
    if not path_is_relative_to(output_root, build_root):
        print("Output directory must be under build/.", file=sys.stderr)
        return 2
    if output_root.exists() and not args.keep_build:
        shutil.rmtree(output_root)
    output_root.mkdir(parents=True, exist_ok=True)
    # An interrupted run must not leave an earlier summary standing as its own.
    for path in summary_paths(output_root):
        path.unlink(missing_ok=True)

    resolved = {tool: resolve_tool(tool, commands[tool], install_dirs[tool]) for tool in selected_tools}
    not_found = [] if args.emit_only else [tool for tool in selected_tools if resolved[tool] is None]
    nothing_found = len(not_found) == len(selected_tools)
    if nothing_found:
        print("No requested vendor tool was found. Set *_DIR in the script or use --emit-only.", file=sys.stderr)
    elif not_found and args.tools != "auto":
        print(f"Requested but not found, so this run will fail: {', '.join(not_found)}", file=sys.stderr)

    commit = source_commit(ROOT)
    results: list[SynthResult] = []
    for tool in selected_tools:
        for top in modules:
            print("=" * 72)
            print(f"{tool}: {top}")
            print("=" * 72, flush=True)
            result = build_one(
                tool=tool,
                top=top,
                command=resolved[tool],
                output_root=output_root,
                clock_period_ns=args.clock_period,
                commit=commit,
                emit_only=args.emit_only,
            )
            print(f"{tool} {top}: {result.status}" + (f" ({result.detail})" if result.detail else ""))
            results.append(result)

    write_summary(results, output_root)
    for path in summary_paths(output_root):
        print(f"Wrote {path}")

    if nothing_found:
        return 2
    accepted = {"pass", "scripted"} | ({"missing"} if args.tools == "auto" else set())
    return 0 if all(result.status in accepted for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
