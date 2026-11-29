"""Optional-local KiCad ECAD Referee contract, S-expression parser, and ``kicad-cli`` runner.

Mirrors ``simulation_fea.py`` and ``simulation_cfd.py``:
1. **100% pure-Python importable in CI** (no KiCad required to run unit tests).
2. **Offline deterministic grading** inside ``makerbench-referee:latest`` using
   ``kicad-cli pcb drc``, ``kicad-cli pcb export svg``, ``kicad-cli pcb export gerbers``,
   and optional ``kicad-cli pcb export step``.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

PROFILE_NAME = "simulation-ecad"

EcadRequirementType = Literal[
    "max_drc_violations",
    "max_unconnected_items",
    "max_board_width_mm",
    "max_board_height_mm",
    "min_footprint_count",
    "min_routed_tracks",
    "min_mounting_holes",
    "min_track_width_mm",
]

ECAD_REQUIREMENT_METRIC: dict[str, str] = {
    "max_drc_violations": "drc_violations",
    "max_unconnected_items": "unconnected_items",
    "max_board_width_mm": "board_width_mm",
    "max_board_height_mm": "board_height_mm",
    "min_footprint_count": "footprint_count",
    "min_routed_tracks": "routed_tracks",
    "min_mounting_holes": "mounting_holes",
    "min_track_width_mm": "min_track_width_mm",
}


@dataclass(frozen=True)
class EcadSolverAvailability:
    available: bool
    status: str
    kicad_cli: Optional[str] = None
    reason: str = ""


def ecad_solver_availability() -> EcadSolverAvailability:
    cli = shutil.which("kicad-cli")
    if cli:
        return EcadSolverAvailability(available=True, status="available", kicad_cli=cli)
    return EcadSolverAvailability(
        available=False,
        status="unavailable",
        kicad_cli=None,
        reason="kicad-cli not installed on PATH; ECAD DRC grading is optional_local",
    )


class EcadRequirement(BaseModel):
    requirement_type: EcadRequirementType
    limit: float
    units: str = ""
    label: str = ""

    @property
    def direction(self) -> Literal["max", "min"]:
        return "max" if self.requirement_type.startswith("max_") else "min"

    @property
    def measured_metric(self) -> str:
        return ECAD_REQUIREMENT_METRIC[self.requirement_type]


class EcadRequirementSet(BaseModel):
    schema_version: str = "0.1"
    task_id: str
    required_refs: list[str] = Field(default_factory=list, description="Required reference designators, e.g. ['U1', 'J1'].")
    requirements: list[EcadRequirement] = Field(default_factory=list)


class EcadRequirementResult(BaseModel):
    requirement_type: EcadRequirementType
    direction: Literal["max", "min"]
    limit: float
    measured: Optional[float] = None
    passed: bool = False
    margin: Optional[float] = None
    detail: str = ""


class EcadGradeResult(BaseModel):
    schema_version: str = "0.1"
    task_id: str
    profile: str = PROFILE_NAME
    results: list[EcadRequirementResult] = Field(default_factory=list)
    passed: bool = False
    n_pass: int = 0
    n_total: int = 0


def grade_ecad_requirements(
    measured: dict[str, float],
    requirements: EcadRequirementSet,
) -> EcadGradeResult:
    """Deterministically grade measured KiCad PCB & DRC metrics."""
    results: list[EcadRequirementResult] = []
    for req in requirements.requirements:
        obs = measured.get(req.measured_metric)
        if obs is None or not math.isfinite(obs):
            results.append(
                EcadRequirementResult(
                    requirement_type=req.requirement_type,
                    direction=req.direction,
                    limit=req.limit,
                    measured=None,
                    passed=False,
                    detail=f"no measured {req.measured_metric}",
                )
            )
            continue
        if req.direction == "max":
            margin = req.limit - obs
            passed = obs <= req.limit
        else:
            margin = obs - req.limit
            passed = obs >= req.limit
        results.append(
            EcadRequirementResult(
                requirement_type=req.requirement_type,
                direction=req.direction,
                limit=req.limit,
                measured=round(float(obs), 4),
                passed=passed,
                margin=round(float(margin), 4),
                detail="met" if passed else "exceeded bound",
            )
        )
    n_total = len(results)
    n_pass = sum(1 for r in results if r.passed)
    return EcadGradeResult(
        task_id=requirements.task_id,
        results=results,
        passed=n_total > 0 and n_pass == n_total,
        n_pass=n_pass,
        n_total=n_total,
    )


# --------------------------------------------------------------------------- #
# Pure-Python KiCad .kicad_pcb & DRC report parsers (CI-testable)             #
# --------------------------------------------------------------------------- #

_START_END_RE = re.compile(
    r"\(start\s+([+-]?\d+(?:\.\d+)?)\s+([+-]?\d+(?:\.\d+)?)\)\s+"
    r"\(end\s+([+-]?\d+(?:\.\d+)?)\s+([+-]?\d+(?:\.\d+)?)\)",
    re.S,
)
_SEG_RE = re.compile(
    r"\(segment\s+\(start\s+([+-]?\d+(?:\.\d+)?)\s+([+-]?\d+(?:\.\d+)?)\)\s+"
    r"\(end\s+([+-]?\d+(?:\.\d+)?)\s+([+-]?\d+(?:\.\d+)?)\)\s+\(width\s+([+-]?\d+(?:\.\d+)?)\)\s+\(layer\s+\"([^\"]+)\"\)",
    re.S,
)
_REF_RE = re.compile(r"\(fp_text\s+reference\s+\"([^\"]+)\"")
_PROP_REF_RE = re.compile(r"\(property\s+\"Reference\"\s+\"([^\"]+)\"")
_NET_RE = re.compile(r"\(net\s+(\d+)\s+\"([^\"]*)\"\)")
_VIA_RE = re.compile(
    r"\(via\s+\(at\s+([+-]?\d+(?:\.\d+)?)\s+([+-]?\d+(?:\.\d+)?)\)\s+\(size\s+([+-]?\d+(?:\.\d+)?)\)([^)]*(?:\([^)]*\)[^)]*)*)\)",
    re.S,
)
_VIA_NET_RE = re.compile(r"\(net\s+(\d+)\)")


def _iter_sexpr_blocks(text: str, head_prefix: str) -> list[str]:
    """Extract balanced parenthesized S-expression blocks starting with ``head_prefix``."""
    blocks: list[str] = []
    pos = 0
    n = len(text)
    while True:
        idx = text.find(head_prefix, pos)
        if idx < 0:
            break
        depth = 0
        end = idx
        while end < n:
            ch = text[end]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    end += 1
                    break
            end += 1
        blocks.append(text[idx:end])
        pos = end
    return blocks


def inspect_kicad_pcb_text(text: str) -> dict[str, Any]:
    """Extract board dimensions, footprints, nets, mounting holes, and track stats from ``.kicad_pcb``."""
    xs: list[float] = []
    ys: list[float] = []
    for head in ("(gr_line ", "(gr_rect "):
        for blk in _iter_sexpr_blocks(text, head):
            if '"Edge.Cuts"' not in blk:
                continue
            m = _START_END_RE.search(blk)
            if m:
                xs.extend([float(m.group(1)), float(m.group(3))])
                ys.extend([float(m.group(2)), float(m.group(4))])

    width_mm = round(max(xs) - min(xs), 3) if xs else 0.0
    height_mm = round(max(ys) - min(ys), 3) if ys else 0.0

    refs = sorted(set(_REF_RE.findall(text) + _PROP_REF_RE.findall(text)))

    # Extract footprint placements (reference + center) for visual rendering & mounting hole count
    placements: list[dict[str, Any]] = []
    for chunk in _iter_sexpr_blocks(text, "(footprint "):
        m_at = re.search(r"\(at\s+([+-]?\d+(?:\.\d+)?)\s+([+-]?\d+(?:\.\d+)?)", chunk)
        m_ref = _REF_RE.search(chunk) or _PROP_REF_RE.search(chunk)
        if m_at and m_ref:
            placements.append({
                "ref": m_ref.group(1),
                "x": float(m_at.group(1)),
                "y": float(m_at.group(2)),
                "is_mounting_hole": "MountingHole" in chunk[:120] or "np_thru_hole" in chunk,
            })

    vias = []
    for blk in _iter_sexpr_blocks(text, "(via "):
        m_at = re.search(r"\(at\s+([+-]?\d+(?:\.\d+)?)\s+([+-]?\d+(?:\.\d+)?)\)", blk)
        m_sz = re.search(r"\(size\s+([+-]?\d+(?:\.\d+)?)\)", blk)
        m_nt = _VIA_NET_RE.search(blk)
        if m_at and m_sz:
            vias.append({
                "x": float(m_at.group(1)),
                "y": float(m_at.group(2)),
                "size": float(m_sz.group(1)),
                "net": int(m_nt.group(1)) if m_nt else None,
            })

    tracks = []
    widths: list[float] = []
    for m in _SEG_RE.finditer(text):
        w = float(m.group(5))
        widths.append(w)
        tracks.append({
            "x1": float(m.group(1)),
            "y1": float(m.group(2)),
            "x2": float(m.group(3)),
            "y2": float(m.group(4)),
            "width": w,
            "layer": m.group(6),
        })

    nets = {int(n): name for n, name in _NET_RE.findall(text) if name}
    mounting_holes = sum(1 for fp in placements if fp["is_mounting_hole"])

    return {
        "board_width_mm": width_mm,
        "board_height_mm": height_mm,
        "board_bounds_mm": [min(xs), min(ys), max(xs), max(ys)] if xs else None,
        "footprint_count": len(refs),
        "references": refs,
        "placements": placements,
        "vias": vias,
        "routed_tracks": len(tracks),
        "min_track_width_mm": round(min(widths), 4) if widths else 0.0,
        "net_count": len(nets),
        "nets": list(nets.values()),
        "net_name_to_id": {name: nid for nid, name in nets.items()},
        "mounting_holes": mounting_holes,
        "tracks": tracks,
    }


def parse_kicad_drc_report(text: str) -> dict[str, Any]:
    """Parse either KiCad 8/9 JSON DRC or KiCad 7 plain-text DRC report.

    Distinguishes real ``Severity: error`` DRC violations (clearance, shorts,
    hole clearance, dangling tracks) from ``Severity: warning`` advisories
    (e.g. missing external library table references).
    """
    stripped = text.strip()
    if stripped.startswith("{"):
        data = json.loads(stripped)
        violations = data.get("violations") or []
        unconnected = data.get("unconnected_items") or []
        errors = [v for v in violations if str(v.get("severity", "error")).lower() == "error"]
        return {
            "drc_violations": len(errors),
            "drc_warnings": len(violations) - len(errors),
            "unconnected_items": len(unconnected),
            "messages": [v.get("description", "") for v in errors[:20]],
        }

    # KiCad 7 plain-text DRC report format
    m_v = re.search(r"Found\s+(\d+)\s+DRC\s+violations", text, re.I)
    m_u = re.search(r"Found\s+(\d+)\s+unconnected\s+pads", text, re.I)
    summary_viol = int(m_v.group(1)) if m_v else 0
    n_unconn = int(m_u.group(1)) if m_u else 0

    lines = text.splitlines()
    error_msgs: list[str] = []
    warning_msgs: list[str] = []
    seen_severity = False
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("[") and "]:" in line:
            sev = "error"
            for j in range(i + 1, min(i + 4, len(lines))):
                sub = lines[j].strip()
                if "Severity:" in sub:
                    seen_severity = True
                    if "Severity: warning" in sub or "Severity: ignore" in sub:
                        sev = "warning"
                    break
            if sev == "error":
                error_msgs.append(line)
            else:
                warning_msgs.append(line)
        i += 1

    if seen_severity:
        n_err = len(error_msgs)
        n_warn = len(warning_msgs)
    else:
        n_err = summary_viol
        n_warn = 0

    return {
        "drc_violations": n_err,
        "drc_warnings": n_warn,
        "unconnected_items": n_unconn,
        "messages": error_msgs[:20],
    }


def _render_pcb_matplotlib_png(pcb_info: dict[str, Any], drc_info: dict[str, Any], out_png: Path) -> None:
    """Render a crisp dark-theme top/bottom copper overview PNG from parsed PCB geometry."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Circle, Rectangle

    fig, ax = plt.subplots(figsize=(9.0, 5.6), dpi=150)
    fig.patch.set_facecolor("#0b1220")
    ax.set_facecolor("#0f172a")
    ax.tick_params(colors="#cbd5e1", labelsize=8.5)
    for spine in ax.spines.values():
        spine.set_color("#334155")

    bounds = pcb_info.get("board_bounds_mm")
    if bounds:
        x0, y0, x1, y1 = bounds
        ax.add_patch(
            Rectangle(
                (x0, y0),
                x1 - x0,
                y1 - y0,
                facecolor="#064e3b",
                edgecolor="#fbbf24",
                linewidth=2.2,
                alpha=0.88,
                label="FR-4 Substrate (Edge.Cuts)",
                zorder=1,
            )
        )
        ax.set_xlim(x0 - 3.5, x1 + 3.5)
        ax.set_ylim(y1 + 3.5, y0 - 3.5)  # KiCad Y points down

    plotted_f = False
    plotted_b = False
    for seg in pcb_info.get("tracks", []):
        is_front = seg["layer"].startswith("F.")
        color = "#f87171" if is_front else "#38bdf8"
        lbl = None
        if is_front and not plotted_f:
            lbl = "F.Cu Copper Traces"
            plotted_f = True
        elif not is_front and not plotted_b:
            lbl = "B.Cu Copper Traces"
            plotted_b = True
        ax.plot(
            [seg["x1"], seg["x2"]],
            [seg["y1"], seg["y2"]],
            color=color,
            linewidth=max(1.8, seg["width"] * 5.2),
            solid_capstyle="round",
            label=lbl,
            zorder=3 if is_front else 2,
        )

    plotted_via = False
    for via in pcb_info.get("vias", []):
        ax.add_patch(
            Circle(
                (via["x"], via["y"]),
                radius=via["size"] * 0.55,
                facecolor="#fde047",
                edgecolor="#0f172a",
                linewidth=0.8,
                label="Through-Vias" if not plotted_via else None,
                zorder=4,
            )
        )
        plotted_via = True

    plotted_mh = False
    for fp in pcb_info.get("placements", []):
        if fp.get("is_mounting_hole"):
            ax.add_patch(
                Circle(
                    (fp["x"], fp["y"]),
                    radius=1.1,
                    facecolor="#0f172a",
                    edgecolor="#cbd5e1",
                    linewidth=1.4,
                    label="M2.2 Mounting Holes" if not plotted_mh else None,
                    zorder=5,
                )
            )
            plotted_mh = True
            ax.text(fp["x"], fp["y"] - 1.8, fp["ref"], color="#cbd5e1", fontsize=7.5, ha="center", va="bottom", zorder=6)
        else:
            ax.add_patch(
                Rectangle(
                    (fp["x"] - 1.8, fp["y"] - 1.5),
                    3.6,
                    3.0,
                    facecolor="#1e293b",
                    edgecolor="#e2e8f0",
                    linewidth=1.0,
                    alpha=0.82,
                    zorder=4,
                )
            )
            ax.text(
                fp["x"],
                fp["y"],
                fp["ref"],
                color="#f8fafc",
                fontsize=8.5,
                fontweight="bold",
                ha="center",
                va="center",
                zorder=6,
            )

    ax.set_aspect("equal", adjustable="datalim")
    status_tag = "DRC PASS" if drc_info["drc_violations"] == 0 and drc_info["unconnected_items"] == 0 else "DRC FAIL"
    ax.set_title(
        f"KiCad PCB Layout ({status_tag}) — {pcb_info['board_width_mm']:.1f} × {pcb_info['board_height_mm']:.1f} mm · "
        f"{pcb_info['footprint_count']} Footprints · {pcb_info['routed_tracks']} Traces",
        color="#f8fafc",
        fontsize=10.5,
        fontweight="bold",
    )
    ax.set_xlabel("X (mm)", color="#cbd5e1", fontsize=9)
    ax.set_ylabel("Y (mm, KiCad board coordinates)", color="#cbd5e1", fontsize=9)
    ax.grid(color="#1e293b", alpha=0.55)
    ax.legend(facecolor="#0b1220", edgecolor="#475569", labelcolor="#f8fafc", fontsize=8.0, loc="upper right", ncol=2)

    footer = (
        f"KiCad DRC: {drc_info['drc_violations']} errors · {drc_info['drc_warnings']} warnings · "
        f"{drc_info['unconnected_items']} unconnected  ·  "
        f"Nets: {pcb_info['net_count']}  ·  "
        f"Min Trace: {pcb_info['min_track_width_mm']:.2f} mm  ·  "
        f"Mounting Holes: {pcb_info['mounting_holes']}"
    )
    fig.text(0.5, 0.015, footer, ha="center", color="#94a3b8", fontsize=8.5)
    fig.tight_layout(rect=(0, 0.05, 1, 1))
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(str(out_png), dpi=150)
    plt.close(fig)


def _run_drc_report(kicad_cli: str, pcb_file: Path, drc_out: Path, timeout_s: int) -> str:
    """Run native KiCad DRC via ``kicad-cli pcb drc`` (KiCad 8/9) or ``pcbnew.WriteDRCReport`` (KiCad 7)."""
    # Try KiCad 8/9+ kicad-cli pcb drc first.
    res = subprocess.run(
        [kicad_cli, "pcb", "drc", "--output", str(drc_out), "--severity-all", str(pcb_file)],
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    if drc_out.is_file() and drc_out.stat().st_size > 0:
        return drc_out.read_text(encoding="utf-8", errors="replace")

    # KiCad 7.x does not expose `kicad-cli pcb drc`; invoke KiCad's native C++ DRC via pcbnew.
    py_script = (
        "import sys, pcbnew; "
        "b = pcbnew.LoadBoard(sys.argv[1]); "
        "ok = pcbnew.WriteDRCReport(b, sys.argv[2], pcbnew.EDA_UNITS_MILLIMETRES, True); "
        "sys.exit(0 if ok else 2)"
    )
    py_res = subprocess.run(
        ["python3", "-c", py_script, str(pcb_file), str(drc_out)],
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    if drc_out.is_file() and drc_out.stat().st_size > 0:
        return drc_out.read_text(encoding="utf-8", errors="replace")
    raise RuntimeError(
        f"KiCad DRC failed (kicad-cli rc={res.returncode}, pcbnew rc={py_res.returncode}): "
        f"{(py_res.stderr or res.stderr or res.stdout)[-600:]}"
    )


def run_kicad_pcb_referee(
    pcb_path: str | Path,
    out_dir: str | Path,
    *,
    requirements: Optional[EcadRequirementSet] = None,
    min_edge_clearance_mm: float = 0.0,
    power_net_names: tuple[str, ...] = (),
    export_step: bool = False,
    timeout_s: int = 120,
) -> dict[str, Any]:
    """Run headless KiCad DRC, SVG export, and Gerber+Drill export on a ``.kicad_pcb``."""
    avail = ecad_solver_availability()
    if not avail.available or not avail.kicad_cli:
        return {
            "status": "unavailable",
            "available": False,
            "profile": PROFILE_NAME,
            "reason": avail.reason,
        }

    pcb_file = Path(pcb_path).resolve()
    if not pcb_file.is_file():
        raise FileNotFoundError(f"KiCad PCB file not found: {pcb_file}")

    out_path = Path(out_dir).resolve()
    out_path.mkdir(parents=True, exist_ok=True)

    pcb_text = pcb_file.read_text(encoding="utf-8", errors="replace")
    pcb_info = inspect_kicad_pcb_text(pcb_text)

    with tempfile.TemporaryDirectory(prefix="mb_kicad_") as tmp:
        tmp_dir = Path(tmp)
        drc_out = tmp_dir / "drc_report.txt"
        drc_raw = _run_drc_report(avail.kicad_cli, pcb_file, drc_out, timeout_s)
        drc_info = parse_kicad_drc_report(drc_raw)
        (out_path / "kicad_drc.txt").write_text(drc_raw, encoding="utf-8")

        artifacts: dict[str, str] = {"kicad_drc_txt": "kicad_drc.txt"}

        # Export crisp vector SVG of top+bottom copper, silkscreen, and Edge.Cuts.
        svg_path = out_path / "kicad_pcb.svg"
        svg_res = subprocess.run(
            [
                avail.kicad_cli,
                "pcb",
                "export",
                "svg",
                "--layers",
                "F.Cu,B.Cu,F.SilkS,Edge.Cuts",
                "--page-size-mode",
                "2",
                "--output",
                str(svg_path),
                str(pcb_file),
            ],
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        if svg_res.returncode == 0 and svg_path.is_file():
            artifacts["kicad_pcb_svg"] = svg_path.name

        # Export JLCPCB-ready Gerbers + Excellon drill files into gerbers.zip!
        gerber_dir = tmp_dir / "gerbers"
        gerber_dir.mkdir()
        g_res = subprocess.run(
            [
                avail.kicad_cli,
                "pcb",
                "export",
                "gerbers",
                "--layers",
                "F.Cu,B.Cu,F.Mask,B.Mask,F.SilkS,B.SilkS,Edge.Cuts",
                "--output",
                str(gerber_dir) + "/",
                str(pcb_file),
            ],
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        subprocess.run(
            [
                avail.kicad_cli,
                "pcb",
                "export",
                "drill",
                "--output",
                str(gerber_dir) + "/",
                str(pcb_file),
            ],
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        if g_res.returncode == 0:
            gerber_files = sorted(gerber_dir.glob("*"))
            if gerber_files:
                zip_path = out_path / "gerbers.zip"
                with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    for gf in gerber_files:
                        if gf.is_file():
                            zf.write(gf, arcname=gf.name)
                artifacts["gerbers_zip"] = zip_path.name

        if export_step:
            step_out = out_path / "board_3d.step"
            step_res = subprocess.run(
                [
                    avail.kicad_cli,
                    "pcb",
                    "export",
                    "step",
                    "--subst-models",
                    "--output",
                    str(step_out),
                    str(pcb_file),
                ],
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
            if step_res.returncode == 0 and step_out.is_file() and step_out.stat().st_size > 0:
                artifacts["board_3d_step"] = step_out.name

    # Render dark-theme PNG preview card for the web portal.
    png_path = out_path / "kicad_pcb.png"
    _render_pcb_matplotlib_png(pcb_info, drc_info, png_path)
    if png_path.is_file():
        artifacts["kicad_pcb_png"] = png_path.name

    # Compute electrical-DFM metrics on the FULL parsed PCB (including every routed track
    # and via) BEFORE reducing `pcb` in the returned payload.
    from .mission_scoring import evaluate_ecad_electrical_dfm

    dfm_info = evaluate_ecad_electrical_dfm(
        pcb_info,
        min_edge_clearance_mm=min_edge_clearance_mm,
        power_net_names=power_net_names,
    )

    measured = {
        "drc_violations": float(drc_info["drc_violations"]),
        "unconnected_items": float(drc_info["unconnected_items"]),
        "board_width_mm": float(pcb_info["board_width_mm"]),
        "board_height_mm": float(pcb_info["board_height_mm"]),
        "footprint_count": float(pcb_info["footprint_count"]),
        "routed_tracks": float(pcb_info["routed_tracks"]),
        "mounting_holes": float(pcb_info["mounting_holes"]),
        "min_track_width_mm": float(pcb_info["min_track_width_mm"]),
        "copper_edge_clearance_mm": float(dfm_info["min_edge_clearance_mm"]),
    }

    out_payload: dict[str, Any] = {
        "status": "solved",
        "available": True,
        "profile": PROFILE_NAME,
        "measured": measured,
        "drc": drc_info,
        "dfm": dfm_info,
        "pcb": {k: v for k, v in pcb_info.items() if k != "tracks"},
        "artifacts": artifacts,
    }
    if requirements is not None:
        grade = grade_ecad_requirements(measured, requirements)
        out_payload["grade"] = grade.model_dump(mode="json")
    return out_payload
