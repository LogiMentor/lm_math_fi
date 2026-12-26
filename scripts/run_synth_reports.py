#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 LogiMentor

"""Run local FPGA builds and collect timing/utilization summaries.

Every requested build ends in one of these statuses:

  scripted         --emit-only: the vendor script was written, nothing was run
  missing          the tool was not found, so nothing was built
  tool_failed      the tool could not be started or returned a non-zero code
  metrics_missing  the tool returned 0, but this build produced no usable timing,
                   LUT, register or DSP figure
  timing_fail      the build reports a negative slack, or an Fmax below the target
  pass             the tool returned 0, every figure above was read from this
                   build, and timing is met

The run returns 0 only if every build is pass or scripted. The one exception is
a tool that --tools auto looked for and did not find: it is listed as missing and
does not fail the run, unless no tool was found at all.
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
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
CLOCK_PERIOD_NS = 10.0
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

UTIL_PATTERNS = {
    "lut": [
        # Vivado marks a count taken before placement with an asterisk.
        r"Slice LUTs\*?[ \t]*\|[ \t]*([0-9,]+)",
        r"Total LUTs[ \t]*[:;][ \t]*([0-9,]+)",
        r"Combinational ALUTs[ \t]*[:;][ \t]*([0-9,]+)",
        r"Combinational ALUT usage for logic[ \t]*[:;][ \t]*([0-9,]+)",
        r"Logic LUTs[ \t]*[:;][ \t]*([0-9,]+)",
    ],
    "reg": [
        r"Slice Registers[ \t]*\|[ \t]*([0-9,]+)",
        r"Total registers[ \t]*[:;][ \t]*([0-9,]+)",
        r"Dedicated logic registers[ \t]*[:;][ \t]*([0-9,]+)",
        r"Registers[ \t]*[:;][ \t]*([0-9,]+)",
    ],
    "dsp": [
        r"DSPs[ \t]*\|[ \t]*([0-9,]+)",
        r"DSP Blocks[ \t]*[:;][ \t]*([0-9,]+)",
        r"embedded multiplier.*?[:;][ \t]*([0-9,]+)",
        r"Mult(?:iplier)?s?[ \t]*[:;][ \t]*([0-9,]+)",
    ],
    "ram": [
        r"Block RAM Tile[ \t]*\|[ \t]*([0-9,]+)",
        r"Block RAMs?[ \t]*[:;][ \t]*([0-9,]+)",
        r"Memory bits[ \t]*[:;][ \t]*([0-9,]+)",
        r"EBRs?[ \t]*[:;][ \t]*([0-9,]+)",
    ],
}

# The figures a build must report, with timing, before it can pass.
REQUIRED_UTILIZATION = ("lut", "reg", "dsp")

UNKNOWN = "unknown"

# The version each tool prints in its banner or in the header of its reports.
VERSION_PATTERNS = {
    "vivado": r"\bVivado\s+v([0-9][\w.]*)",
    "quartus": r"\bVersion\s+([0-9][\w.]*(?:\s+Build\s+[0-9]+)?)",
    "radiant": r"\bRadiant\b[^\n]*?\b([0-9]+\.[0-9][0-9.]*)",
    "libero": r"\bLibero\b[^\n]*?\bv?([0-9]+\.[0-9][0-9.]*)",
}

TOOL_SUBDIRS = {
    "vivado": ("", "bin"),
    "quartus": ("", "bin", "bin64", "quartus/bin", "quartus/bin64"),
    "radiant": ("", "bin", "bin/nt", "bin/nt64", "bin/lin", "bin/lin64"),
    "libero": ("", "bin"),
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
    clock_period_ns: float
    generics: str
    detail: str = ""
    tool_version: str = UNKNOWN
    fmax_mhz: float | None = None
    wns_ns: float | None = None
    utilization: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Timing:
    """What a build says about its timing: the worst setup slack, the worst slack
    of any kind and the lowest Fmax the tool itself states."""
    setup_slack_ns: float | None = None
    worst_slack_ns: float | None = None
    stated_fmax_mhz: float | None = None


def host_is_windows() -> bool:
    if HOST_PLATFORM.lower() == "windows":
        return True
    if HOST_PLATFORM.lower() == "linux":
        return False
    return platform.system().lower().startswith("win")


def abs_path(path: Path | str) -> Path:
    path = Path(path)
    if not path.is_absolute():
        path = ROOT / path
    return path.resolve()


def tool_work_dir(output_root: Path, tool: str, top: str) -> Path:
    return output_root / tool / top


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
    """The executable to run, or None. An executable or directory the user names
    is the only place looked at: another copy on PATH never stands in for it."""
    # Tested on the text, because Path("./vivado") is the same as Path("vivado").
    if "/" in executable or os.sep in executable:
        candidate = abs_path(executable)
        return str(candidate) if candidate.is_file() else None

    names = executable_names(tool, executable)
    if install_dir:
        root = abs_path(install_dir)
        for subdir in TOOL_SUBDIRS[tool]:
            for name in names:
                candidate = root / subdir / name
                if candidate.is_file():
                    return str(candidate)
        return None

    for name in names:
        found = shutil.which(name)
        if found:
            return found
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
            raise SystemExit(f"cannot read a generic of {top}: {declaration.strip()!r}")
        values.append(f"{match.group(1)}={match.group(2)}")
    if not values:
        raise SystemExit(f"cannot read the generics of {top}")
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


def write_common_sdc(work_dir: Path, clock_period_ns: float) -> Path:
    sdc = work_dir / "clock.sdc"
    write_file(
        sdc,
        f"create_clock -name clk_i -period {clock_period_ns:.3f} [get_ports {{clk_i}}]\n",
    )
    return sdc


def vivado_script(top: str, work_dir: Path, clock_period_ns: float) -> Path:
    script = work_dir / "run_vivado.tcl"
    files = source_list_tcl()
    write_file(
        script,
        f"""set part {VIVADO_PART}
set clk_period {clock_period_ns:.3f}
set src_files [list {files}]
create_project -in_memory -part ${{part}}
set_property target_language VHDL [current_project]
foreach src ${{src_files}} {{
  read_vhdl -vhdl2008 -library {LIB_NAME} $src
}}
synth_design -top {top} -part ${{part}} -mode out_of_context
if {{[llength [get_ports -quiet clk_i]] > 0}} {{
  create_clock -period ${{clk_period}} -name clk_i [get_ports clk_i]
}}
report_utilization -file {tcl_quote(tcl_path(work_dir / "utilization.rpt"))}
opt_design
place_design
route_design
report_timing_summary -delay_type max -file {tcl_quote(tcl_path(work_dir / "timing.rpt"))}
set paths [get_timing_paths -quiet -max_paths 1 -setup]
if {{[llength ${{paths}}] > 0}} {{
  set wns [get_property SLACK [lindex ${{paths}} 0]]
  puts "LM_SYNTH_METRIC WNS_NS=${{wns}}"
}}
puts "LM_SYNTH_METRIC CLOCK_PERIOD_NS=${{clk_period}}"
""",
    )
    return script


def quartus_script(top: str, work_dir: Path, clock_period_ns: float) -> Path:
    sdc = write_common_sdc(work_dir, clock_period_ns)
    script = work_dir / "run_quartus.tcl"
    assignments = "\n".join(
        f"set_global_assignment -name VHDL_FILE {tcl_quote(tcl_path(ROOT / src))} -library {LIB_NAME}"
        for src in SRC_FILES
    )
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
""",
    )
    return script


def radiant_script(top: str, work_dir: Path, clock_period_ns: float) -> Path:
    sdc = write_common_sdc(work_dir, clock_period_ns)
    script = work_dir / "run_radiant.tcl"
    sources = "\n".join(
        f"prj_src add {tcl_quote(tcl_path(ROOT / src))} -work {LIB_NAME}" for src in SRC_FILES
    )
    write_file(
        script,
        f"""set project_name {top}
set impl_name impl1
prj_project new -name ${{project_name}} -impl ${{impl_name}} -dev {RADIANT_DEVICE} -synthesis {RADIANT_SYNTH}
{sources}
prj_src add {tcl_quote(tcl_path(sdc))}
prj_impl option top {top}
prj_run Synthesis -impl ${{impl_name}}
prj_run Map -impl ${{impl_name}}
prj_run PAR -impl ${{impl_name}}
prj_project save
prj_project close
""",
    )
    return script


def libero_script(top: str, work_dir: Path, clock_period_ns: float) -> Path:
    sdc = write_common_sdc(work_dir, clock_period_ns)
    script = work_dir / "run_libero.tcl"
    imports = "\n".join(
        f"import_files -hdl_source {tcl_quote(tcl_path(ROOT / src))} -library {LIB_NAME}"
        for src in SRC_FILES
    )
    write_file(
        script,
        f"""new_project \\
  -location {tcl_quote(tcl_path(work_dir))} \\
  -name {top} \\
  -hdl VHDL \\
  -family {tcl_quote(LIBERO_FAMILY)} \\
  -die {tcl_quote(LIBERO_DIE)} \\
  -package {tcl_quote(LIBERO_PACKAGE)} \\
  -speed {tcl_quote(LIBERO_SPEED)}
{imports}
set_root -module {top}
import_files -sdc {tcl_quote(tcl_path(sdc))}
run_tool -name {{SYNTHESIZE}}
run_tool -name {{PLACEROUTE}}
run_tool -name {{VERIFYTIMING}}
save_project
close_project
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
    """The tool's return code, None if it could not be started, and its output."""
    printable = " ".join(command)
    print(f"+ {printable}", flush=True)
    output: list[str] = []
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
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
        except OSError as exc:
            log.write(f"{exc}\n")
            return None, str(exc)
        assert proc.stdout is not None
        for line in proc.stdout:
            sys.stdout.write(line)
            log.write(line)
            output.append(line)
        return proc.wait(), "".join(output)


def parse_number(text: str) -> float | None:
    """A finite number, or None: a tool writes an unconstrained slack as inf."""
    try:
        value = float(text.replace(",", "").strip())
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def is_negative(value: float) -> bool:
    """Whether a slack is a violation. A printed -0.000 is one, rounded."""
    return math.copysign(1.0, value) < 0


def worst(values: list[float]) -> float | None:
    return min(values, key=lambda value: (value, not is_negative(value)), default=None)


SLACK_PATTERN = re.compile(
    r"(?:\bslack\s*[:=]|\bWNS\(ns\)\s*[:|])\s*(-?[0-9]+(?:\.[0-9]+)?(?:e[-+]?[0-9]+)?)", re.IGNORECASE)


# The row of the constrained clock in the Clocks table of a Quartus timing report.
QUARTUS_CLOCK_PATTERN = re.compile(r"^;[ \t]*clk_i[ \t]*;[ \t]*Base[ \t]*;[ \t]*([^\s;]+)[ \t]*;", re.MULTILINE)


def parse_timing(text: str, clock_period_ns: float) -> tuple[Timing, str]:
    """The timing a build reports, and why it cannot be used, if it cannot.

    A slack belongs to the clock the build was constrained with, so a build that
    states another clock than this run asked for has no usable timing."""
    setup: list[float] = []
    other: list[float] = []
    fmax: list[float] = []

    stated_clocks = QUARTUS_CLOCK_PATTERN.findall(text)
    for key, value in re.findall(r"^LM_SYNTH_METRIC ([A-Z0-9_]+)=(\S+)\s*$", text, re.MULTILINE):
        number = parse_number(value)
        if key == "CLOCK_PERIOD_NS":
            stated_clocks.append(value)
        if key == "WNS_NS" and number is not None:
            setup.append(number)

    for value in stated_clocks:
        number = parse_number(value)
        if number is None or abs(number - clock_period_ns) > 1e-6:
            return Timing(), f"the build states a clock of {value} ns, not {clock_period_ns:.3f} ns"

    # The analysis a slack belongs to is named before it on its line or, by
    # Quartus, on a "Type :" line just above.
    previous = ""
    for line in text.splitlines():
        match = SLACK_PATTERN.search(line)
        number = parse_number(match.group(1)) if match else None
        if number is not None:
            kind = line[:match.start()] + (previous if re.match(r"\s*Type\s*:", previous) else "")
            is_setup = not re.search(r"hold|recovery|removal|pulse", kind, re.IGNORECASE)
            (setup if is_setup else other).append(number)
        previous = line

    for value in re.findall(r"Fmax[^0-9\n\r-]*([0-9]+(?:\.[0-9]+)?)\s*MHz", text, re.IGNORECASE):
        fmax.append(float(value))

    return Timing(worst(setup), worst(setup + other), min(fmax, default=None)), ""


def fmax_of(timing: Timing, clock_period_ns: float) -> float | None:
    if timing.stated_fmax_mhz is not None:
        return timing.stated_fmax_mhz or None
    if timing.setup_slack_ns is None or timing.setup_slack_ns >= clock_period_ns:
        return None
    return 1000.0 / (clock_period_ns - timing.setup_slack_ns)


def timing_violation(timing: Timing, clock_period_ns: float) -> str:
    """What the build violates, or "" if it reports no violation."""
    if timing.worst_slack_ns is not None and is_negative(timing.worst_slack_ns):
        return f"worst slack {timing.worst_slack_ns:.3f} ns"
    # A stated Fmax is rounded, so it is compared to one part in ten thousand.
    target = 1000.0 / clock_period_ns
    if timing.stated_fmax_mhz is not None and timing.stated_fmax_mhz < target * (1 - 1e-4):
        return f"Fmax {timing.stated_fmax_mhz:.2f} MHz, below the {target:.2f} MHz target"
    return ""


def parse_utilization(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for key, patterns in UTIL_PATTERNS.items():
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match and match.group(1).strip(","):
                values[key] = match.group(1).replace(",", "")
                break
    return values


def parse_version(tool: str, text: str) -> str:
    match = re.search(VERSION_PATTERNS[tool], text)
    return match.group(1) if match else UNKNOWN


REPORT_SUFFIXES = {".rpt", ".summary", ".sta", ".fit", ".map", ".mrp", ".twr", ".log"}

# Modification time and size of each report.
ReportStamps = dict[Path, tuple[int, int]]


def report_stamps(report_dir: Path) -> ReportStamps:
    stamps: ReportStamps = {}
    for path in sorted(report_dir.rglob("*")):
        if path.is_file() and path.suffix.lower() in REPORT_SUFFIXES:
            info = path.stat()
            stamps[path] = (info.st_mtime_ns, info.st_size)
    return stamps


def mark_start(work_dir: Path) -> int:
    """The file system's time now, returned once that clock has moved past it, so
    that a file written afterwards is strictly newer and an older one is not."""
    marker = work_dir / "run_start.stamp"
    marker.write_text("start\n", encoding="utf-8")
    start = marker.stat().st_mtime_ns
    deadline = time.monotonic() + 10
    while marker.stat().st_mtime_ns <= start:
        if time.monotonic() > deadline:
            raise SystemExit(f"the clock of the file system holding {work_dir} does not advance")
        time.sleep(0.001)
        marker.write_text("start\n", encoding="utf-8")
    return start


def collect_report_text(report_dir: Path, start_ns: int, before: ReportStamps) -> str:
    """The reports this build wrote: newer than its start, and not among those
    that were already there. A kept report dated in the future is still old."""
    chunks: list[str] = []
    for path, stamp in report_stamps(report_dir).items():
        if stamp[0] > start_ns and before.get(path) != stamp:
            chunks.append(path.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(chunks)


def build_one(
    tool: str,
    top: str,
    command: str | None,
    output_root: Path,
    clock_period_ns: float,
    commit: str,
    emit_only: bool,
) -> SynthResult:
    work_dir = tool_work_dir(output_root, tool, top)
    result = SynthResult(
        tool=tool,
        top=top,
        status="scripted",
        report_dir=work_dir,
        device=device_name(tool),
        commit=commit,
        clock_period_ns=clock_period_ns,
        generics=default_generics(top),
    )
    if command is None and not emit_only:
        result.status = "missing"
        result.detail = "tool not found"
        return result

    work_dir.mkdir(parents=True, exist_ok=True)
    script = SCRIPT_WRITERS[tool](top, work_dir, clock_period_ns)
    if command is None or emit_only:
        return result

    # Not <tool>.log: Vivado writes a vivado.log of its own in this directory.
    log_file = work_dir / f"run_{tool}.log"
    log_file.unlink(missing_ok=True)
    before = report_stamps(work_dir)
    start_ns = mark_start(work_dir)
    returncode, output = run_command(command_for(tool, command, script), work_dir, log_file)
    text = output + "\n" + collect_report_text(work_dir, start_ns, before)
    result.tool_version = parse_version(tool, text)
    if returncode != 0:
        result.status = "tool_failed"
        result.detail = (f"could not be started: {output}" if returncode is None
                         else f"exit code {returncode}")
        return result

    timing, unusable = parse_timing(text, clock_period_ns)
    result.wns_ns = timing.setup_slack_ns
    result.fmax_mhz = fmax_of(timing, clock_period_ns)
    result.utilization = parse_utilization(text)
    missing = [] if result.fmax_mhz is not None else ["timing"]
    missing += [key for key in REQUIRED_UTILIZATION if key not in result.utilization]
    violation = timing_violation(timing, clock_period_ns)
    notes = [violation, unusable, "not reported: " + ", ".join(missing) if missing else ""]
    result.detail = "; ".join(note for note in notes if note)
    result.status = "timing_fail" if violation else "metrics_missing" if missing else "pass"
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


def parse_period(value: str) -> float:
    """A clock period in the picosecond resolution the constraints are written in."""
    number = parse_number(value)
    if number is None or round(number, 3) <= 0:
        raise argparse.ArgumentTypeError(f"not a clock period in ns: {value!r}")
    return round(number, 3)


def format_float(value: float | None, digits: int = 2) -> str:
    return "" if value is None else f"{value:.{digits}f}"


def summary_paths(output_root: Path) -> tuple[Path, Path]:
    return output_root / "synthesis_summary.csv", output_root / "synthesis_summary.md"


def write_summary(results: list[SynthResult], output_root: Path) -> None:
    csv_path, md_path = summary_paths(output_root)
    figures = [
        [
            format_float(result.fmax_mhz),
            format_float(result.wns_ns, 3),
            *(result.utilization.get(key, "") for key in ("lut", "reg", "dsp", "ram")),
        ]
        for result in results
    ]
    conditions = [
        [result.tool_version, result.device, result.commit, f"{result.clock_period_ns:.3f}", result.generics]
        for result in results
    ]

    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["tool", "module", "status", "fmax_mhz", "wns_ns", "lut", "reg", "dsp", "ram", "report_dir",
                         "detail", "tool_version", "device", "commit", "clock_period_ns", "generics"])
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
        "| Tool | Module | Tool version | Device | Commit | Clock ns | Generics |",
        "|---|---|---|---|---|---:|---|",
        *(row(result.tool, f"`{result.top}`", *condition) for result, condition in zip(results, conditions)),
        "",
        "Raw logs and vendor reports are stored under the per-tool module directories.",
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
        help="Do not empty the output directory first. Reports that were already there are ignored.",
    )
    args = parser.parse_args()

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
