"""
Aerodynamic pressure distribution solver for Ribgenerator FEA (Experimental).

Generates upper/lower chordwise pressure distributions Cp(x/c) from blended
airfoil coordinates, angle of attack, and airspeed using XFOIL (preferred,
viscous boundary layer) or a pure-NumPy Hess-Smith source/vortex panel method
(inviscid fallback), and maps them to RibFEAEngine force units.
"""

from dataclasses import dataclass
import csv
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, Optional, Tuple

import numpy as np


@dataclass
class AeroCpResult:
    """Result container for 2D airfoil Cp distribution calculation."""

    x_c: np.ndarray
    cp_upper: np.ndarray
    cp_lower: np.ndarray
    cl: float
    cd: float
    cm: float
    reynolds: float
    solver: str
    converged: bool
    warning: str
    elapsed_s: float
    airfoil_coords: np.ndarray
    cdp: float = 0.0
    xtr_top: Optional[float] = None
    xtr_bot: Optional[float] = None
    bl_data: Optional[Dict[str, np.ndarray]] = None


def _cosine_x_grid(n_pts: int = 201) -> np.ndarray:
    """Return cosine-spaced chord fractions [0, 1] clustered near LE and TE."""
    theta = np.linspace(0.0, np.pi, n_pts)
    return 0.5 * (1.0 - np.cos(theta))


def _normalize_airfoil_coords(pts: np.ndarray) -> np.ndarray:
    """Normalize coordinates to unit chord [0, 1] in Selig (TE->upper->LE->lower->TE) order."""
    arr = np.asarray(pts, dtype=float)
    if arr.ndim != 2 or arr.shape[1] < 2 or len(arr) < 8:
        raise ValueError("Airfoil coordinates must contain at least 8 (x, y) points.")
    arr = arr[:, :2].copy()

    # Remove consecutive duplicate points
    keep = [0]
    for i in range(1, len(arr)):
        if np.hypot(arr[i, 0] - arr[keep[-1], 0], arr[i, 1] - arr[keep[-1], 1]) > 1e-10:
            keep.append(i)
    arr = arr[keep]

    # Translate/scale so leading edge x_min = 0 and trailing edge x_max = 1
    le_idx = int(np.argmin(arr[:, 0]))
    le_pt = arr[le_idx].copy()
    x_span = float(np.max(arr[:, 0]) - le_pt[0])
    if x_span <= 1e-9:
        raise ValueError("Degenerate airfoil coordinates: zero chord length.")

    arr[:, 0] = (arr[:, 0] - le_pt[0]) / x_span
    arr[:, 1] = (arr[:, 1] - le_pt[1]) / x_span

    # Compute signed area; standard Selig (TE -> upper -> LE -> lower -> TE) is CCW (area > 0)
    closed = np.vstack([arr, arr[0]]) if not np.allclose(arr[0], arr[-1], atol=1e-9) else arr
    signed_area = 0.5 * float(np.sum(closed[:-1, 0] * closed[1:, 1] - closed[1:, 0] * closed[:-1, 1]))
    if signed_area < 0:
        arr = arr[::-1].copy()

    # Roll so contour starts at trailing edge (maximum x)
    te_idx = int(np.argmax(arr[:, 0]))
    if te_idx != 0:
        # Exclude duplicate wrap point before rolling if closed
        base = arr[:-1] if np.allclose(arr[0], arr[-1], atol=1e-7) else arr
        te_idx = int(np.argmax(base[:, 0]))
        arr = np.vstack([base[te_idx:], base[:te_idx], base[te_idx : te_idx + 1]])

    return arr


def _extract_coords_from_rib_result(rib_result: Any, washout_deg: float = 0.0) -> np.ndarray:
    """Derive normalized airfoil coordinates from RibGenerationResult.final_rib_orig."""
    orig = getattr(rib_result, "final_rib_orig", None)
    if orig is None or len(orig) < 8:
        raise ValueError("No valid airfoil coordinates (.dat paths or final_rib_orig) available.")
    pts = np.asarray(orig, dtype=float)[:, :2].copy()

    # Undo geometric rib twist so airfoil is returned at local zero-pitch reference
    if abs(washout_deg) > 1e-9:
        c_m = getattr(rib_result, "c_m", None)
        pivot = np.asarray(c_m[:2], dtype=float) if c_m is not None else pts.mean(axis=0)
        # Rib was rotated by -washout_deg in engine.py; undo with +washout_deg
        theta = np.radians(washout_deg)
        r_mat = np.array([[np.cos(theta), -np.sin(theta)], [np.sin(theta), np.cos(theta)]])
        pts = (pts - pivot).dot(r_mat.T) + pivot

    return _normalize_airfoil_coords(pts)


def build_blended_airfoil_coords(
    rib_params: Optional[Dict[str, Any]] = None,
    rib_result: Any = None,
    rib_context: Optional[Dict[str, Any]] = None,
    n_pts: int = 300,
) -> Tuple[np.ndarray, Dict[str, Any]]:
    """
    Build normalized local airfoil coordinates matching RibGeneratorEngine blending.

    Returns (coords, info) where info contains 'source', 'chord_mm', 'blend_ratio',
    'washout_deg', and 'y_local_mm'.
    """
    from core.engine import RibGeneratorEngine

    p = rib_params if isinstance(rib_params, dict) else {}
    ctx = rib_context or {}

    y_local = float(ctx.get("y_local", 0.0))
    wing_span = float(ctx.get("wing_span", p.get("wing_span", 1000.0)))

    eng = RibGeneratorEngine()
    chord_mm = ctx.get("chord")
    washout_deg = ctx.get("washout_deg")
    blend_ratio = ctx.get("blend_ratio")

    if chord_mm is None or washout_deg is None or blend_ratio is None:
        if "chord_root" in p and "chord_tip" in p and "spar_pos_root" in p and "xb_zones" in p:
            c_loc, _, w_loc, b_loc, _, _ = eng.get_local_params(p, y_local)
            chord_mm = c_loc if chord_mm is None else float(chord_mm)
            washout_deg = w_loc if washout_deg is None else float(washout_deg)
            c_tip_v = float(p.get("chord_tip", c_loc) or c_loc)
            w_foil_loc = (b_loc * c_tip_v) / max(c_loc, 1.0)
            blend_ratio = w_foil_loc if blend_ratio is None else float(blend_ratio)

    if chord_mm is None and rib_result is not None:
        ref = getattr(rib_result, "final_rib_orig", None)
        if ref is None or len(ref) < 2:
            ref = getattr(rib_result, "final_rib_mod", None)
        if ref is not None and len(ref) >= 2:
            ref_arr = np.asarray(ref, dtype=float)
            chord_mm = float(np.max(ref_arr[:, 0]) - np.min(ref_arr[:, 0]))

    chord_mm = float(chord_mm) if chord_mm is not None else 1000.0
    washout_deg = float(washout_deg) if washout_deg is not None else 0.0
    if blend_ratio is None:
        blend_ratio = float(np.clip(y_local / wing_span, 0.0, 1.0)) if wing_span > 0 else 0.0
    else:
        blend_ratio = float(np.clip(blend_ratio, 0.0, 1.0))

    file1 = ctx.get("file1") or p.get("file1", "")
    file2 = ctx.get("file2") or p.get("file2", "")

    if file1 and os.path.exists(file1):
        pts1 = eng.load_dat(file1)
        if len(pts1) >= 8:
            if file2 and os.path.exists(file2) and os.path.abspath(file2) != os.path.abspath(file1):
                pts2 = eng.load_dat(file2)
                if len(pts2) >= 8:
                    blended = (
                        eng.resample_airfoil(pts1, n_pts) * (1.0 - blend_ratio)
                        + eng.resample_airfoil(pts2, n_pts) * blend_ratio
                    )
                    src = f"{os.path.basename(file1)} ({1.0 - blend_ratio:.0%}) + {os.path.basename(file2)} ({blend_ratio:.0%})"
                else:
                    blended = eng.resample_airfoil(pts1, n_pts)
                    src = os.path.basename(file1)
            else:
                blended = eng.resample_airfoil(pts1, n_pts)
                src = os.path.basename(file1)

            coords = _normalize_airfoil_coords(blended)
            return coords, {
                "source": src,
                "chord_mm": chord_mm,
                "washout_deg": washout_deg,
                "blend_ratio": blend_ratio,
                "y_local_mm": y_local,
            }

    coords = _extract_coords_from_rib_result(rib_result, washout_deg=washout_deg)
    return coords, {
        "source": "final_rib_orig (fallback)",
        "chord_mm": chord_mm,
        "washout_deg": washout_deg,
        "blend_ratio": blend_ratio,
        "y_local_mm": y_local,
    }


def _split_upper_lower_cp(x_raw: np.ndarray, cp_raw: np.ndarray, n_grid: int = 201) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Split closed airfoil (TE -> upper -> LE -> lower -> TE) Cp values onto ascending [0, 1] grid."""
    le_idx = int(np.argmin(x_raw))

    # Upper branch: 0..le_idx (TE -> LE) reversed to LE -> TE
    x_u = x_raw[: le_idx + 1][::-1]
    cp_u = cp_raw[: le_idx + 1][::-1]

    # Lower branch: le_idx..end (LE -> TE)
    x_l = x_raw[le_idx:]
    cp_l = cp_raw[le_idx:]

    # Enforce monotonic non-decreasing x for robust np.interp near blunt noses
    x_u_mono, idx_u = np.unique(np.maximum.accumulate(x_u), return_index=True)
    cp_u_mono = cp_u[idx_u]

    x_l_mono, idx_l = np.unique(np.maximum.accumulate(x_l), return_index=True)
    cp_l_mono = cp_l[idx_l]

    x_grid = _cosine_x_grid(n_grid)
    cp_u_grid = np.interp(x_grid, x_u_mono, cp_u_mono)
    cp_l_grid = np.interp(x_grid, x_l_mono, cp_l_mono)
    return x_grid, cp_u_grid, cp_l_grid


def solve_xfoil_cp(
    coords: np.ndarray,
    aoa_deg: float,
    reynolds: float,
    mach: float = 0.0,
    iter_limit: int = 200,
    timeout: float = 15.0,
) -> AeroCpResult:
    """
    Run XFOIL viscous boundary-layer analysis and return chordwise Cp(x/c).

    Note: Ubuntu's XFOIL 6.99 package raises SIGFPE if `PLOP G` is toggled,
    so XFOIL is invoked only when a valid X11 DISPLAY is present and with
    space-free relative file names inside a temporary directory.
    """
    from core.solver_locator import find_xfoil, get_xfoil_guide
    xfoil_bin = find_xfoil()
    if not xfoil_bin:
        raise RuntimeError("xfoil binary was not found.\n" + get_xfoil_guide())
    if sys.platform != "win32" and not os.environ.get("DISPLAY"):
        raise RuntimeError("X11 DISPLAY is not set (XFOIL requires DISPLAY on this system).")

    re_val = max(float(reynolds), 1e4)
    aoa_val = float(aoa_deg)
    t0 = time.perf_counter()

    with tempfile.TemporaryDirectory() as tmpdir:
        foil_path = os.path.join(tmpdir, "foil.dat")
        cp_path = os.path.join(tmpdir, "cp.dat")
        polar_path = os.path.join(tmpdir, "polar.dat")
        dump_path = os.path.join(tmpdir, "bl_dump.dat")

        with open(foil_path, "w", encoding="utf-8") as f:
            f.write("RIBGEN_AIRFOIL\n")
            for x, y in coords:
                f.write(f" {x:.7f} {y:.7f}\n")

        cmd_lines = [
            "LOAD foil.dat",
            "PANE",
            "OPER",
            f"VISC {re_val:.0f}",
            f"MACH {mach:.4f}",
            f"ITER {int(iter_limit)}",
            "PACC",
            "polar.dat",
            "",
        ]
        # Warm up boundary layer when requesting larger AoA to improve convergence
        if abs(aoa_val) > 6.0:
            cmd_lines.append(f"ALFA {0.5 * aoa_val:.3f}")
        cmd_lines.extend([
            f"ALFA {aoa_val:.3f}",
            "CPWR cp.dat",
            "DUMP bl_dump.dat",
            "PACC",
            "",
            "QUIT",
            "",
        ])

        env = os.environ.copy()
        bin_dir = os.path.dirname(os.path.abspath(xfoil_bin))
        if bin_dir:
            env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")

        proc = subprocess.run(
            [xfoil_bin],
            input="\n".join(cmd_lines),
            text=True,
            capture_output=True,
            cwd=tmpdir,
            env=env,
            timeout=timeout,
        )
        elapsed = time.perf_counter() - t0

        if not os.path.exists(cp_path):
            tail = (proc.stderr or proc.stdout or "")[-300:]
            raise RuntimeError(f"XFOIL did not produce cp.dat (rc={proc.returncode}): {tail}")

        cp_pts = []
        with open(cp_path, "r", encoding="utf-8", errors="ignore") as f:
            for ln in f:
                s = ln.strip()
                if not s or s.startswith("#"):
                    continue
                parts = s.split()
                if len(parts) >= 2:
                    try:
                        cp_pts.append([float(parts[0]), float(parts[-1])])
                    except ValueError:
                        continue

        if len(cp_pts) < 10:
            raise RuntimeError(f"XFOIL cp.dat contained insufficient points ({len(cp_pts)}).")

        cp_arr = np.asarray(cp_pts, dtype=float)
        if not np.all(np.isfinite(cp_arr)) or np.max(np.abs(cp_arr[:, 1])) > 50.0:
            raise RuntimeError("XFOIL produced non-finite or diverging Cp values.")
        x_grid, cp_u, cp_l = _split_upper_lower_cp(cp_arr[:, 0], cp_arr[:, 1])

        # Parse polar for aerodynamic coefficients + transition points (Top_Xtr, Bot_Xtr)
        cl_val = float(np.trapezoid(cp_l - cp_u, x_grid))
        cd_val = 0.0
        cdp_val = 0.0
        cm_val = float(np.trapezoid((cp_u - cp_l) * (x_grid - 0.25), x_grid))
        xtr_top: Optional[float] = None
        xtr_bot: Optional[float] = None
        polar_hit = False
        if os.path.exists(polar_path):
            with open(polar_path, "r", encoding="utf-8", errors="ignore") as pf:
                for ln in pf:
                    parts = ln.strip().split()
                    if len(parts) >= 5:
                        try:
                            a_p = float(parts[0])
                            if abs(a_p - aoa_val) <= 0.05:
                                cl_val = float(parts[1])
                                cd_val = float(parts[2])
                                cdp_val = float(parts[3])
                                cm_val = float(parts[4])
                                if len(parts) >= 7:
                                    xtr_top = float(parts[5])
                                    xtr_bot = float(parts[6])
                                polar_hit = True
                        except ValueError:
                            continue

        # Parse XFOIL boundary-layer DUMP (s, x, y, Ue/Vinf, Dstar, Theta, Cf, H)
        bl_data: Optional[Dict[str, np.ndarray]] = None
        if os.path.exists(dump_path):
            rows = []
            with open(dump_path, "r", encoding="utf-8", errors="ignore") as df:
                for ln in df:
                    s_ln = ln.strip()
                    if not s_ln or s_ln.startswith("#"):
                        continue
                    parts = s_ln.split()
                    if len(parts) >= 8:
                        try:
                            rows.append([float(parts[k]) for k in range(8)])
                        except ValueError:
                            continue
            if len(rows) >= 10:
                arr = np.asarray(rows, dtype=float)
                wake_start = len(arr)
                for idx_r in range(len(arr) // 2, len(arr)):
                    if arr[idx_r, 1] > 1.0005:
                        wake_start = idx_r
                        break
                foil_bl = arr[:wake_start]
                if len(foil_bl) >= 10:
                    i_le = int(np.argmin(foil_bl[:, 1]))
                    up_bl = foil_bl[:i_le + 1][::-1]   # LE -> TE
                    lo_bl = foil_bl[i_le:]             # LE -> TE
                    bl_data = {
                        "x_u": up_bl[:, 1], "y_u": up_bl[:, 2], "ue_u": up_bl[:, 3],
                        "dstar_u": up_bl[:, 4], "theta_u": up_bl[:, 5], "cf_u": up_bl[:, 6], "h_u": up_bl[:, 7],
                        "x_l": lo_bl[:, 1], "y_l": lo_bl[:, 2], "ue_l": lo_bl[:, 3],
                        "dstar_l": lo_bl[:, 4], "theta_l": lo_bl[:, 5], "cf_l": lo_bl[:, 6], "h_l": lo_bl[:, 7],
                    }

        # Check convergence only on the final ALFA solve block
        last_block = proc.stdout.split("Side")[-1] if "Side" in proc.stdout else proc.stdout[-400:]
        converged = polar_hit and ("Convergence failed" not in last_block)
        warn = "" if converged else "XFOIL BL partial/non-convergence (check AoA/Re)"

        return AeroCpResult(
            x_c=x_grid,
            cp_upper=cp_u,
            cp_lower=cp_l,
            cl=cl_val,
            cd=cd_val,
            cm=cm_val,
            reynolds=re_val,
            solver="XFOIL",
            converged=converged,
            warning=warn,
            elapsed_s=elapsed,
            airfoil_coords=coords,
            cdp=cdp_val,
            xtr_top=xtr_top,
            xtr_bot=xtr_bot,
            bl_data=bl_data,
        )


def solve_panel_cp(coords: np.ndarray, aoa_deg: float, n_panels: int = 180) -> AeroCpResult:
    """
    Pure-NumPy Hess-Smith source + constant vortex panel method (inviscid Kutta).
    """
    t0 = time.perf_counter()
    pts = _normalize_airfoil_coords(coords)

    # Resample with arc-length parameter for smooth panel distribution
    base = pts[:-1] if np.allclose(pts[0], pts[-1], atol=1e-7) else pts
    # Convert from Selig CCW (TE->upper->LE->lower->TE) to CW (TE->lower->LE->upper->TE)
    cw_open = base[::-1]
    cw_closed = np.vstack([cw_open, cw_open[0]])
    seg_len = np.hypot(np.diff(cw_closed[:, 0]), np.diff(cw_closed[:, 1]))
    s_orig = np.insert(np.cumsum(seg_len), 0, 0.0)

    # Cosine spacing in arc-length concentrates panels around both TE and LE
    beta_s = np.linspace(0.0, np.pi, n_panels + 1)
    s_target = 0.5 * s_orig[-1] * (1.0 - np.cos(beta_s))
    x = np.interp(s_target, s_orig, cw_closed[:, 0])
    y = np.interp(s_target, s_orig, cw_closed[:, 1])

    # Handle open blunt TE gracefully by forcing closed TE midpoint
    x[0] = x[-1] = 0.5 * (x[0] + x[-1])
    y[0] = y[-1] = 0.5 * (y[0] + y[-1])

    n = len(x) - 1
    dx = x[1:] - x[:-1]
    dy = y[1:] - y[:-1]
    ds = np.maximum(np.hypot(dx, dy), 1e-12)
    theta = np.arctan2(dy, dx)
    xc = 0.5 * (x[:-1] + x[1:])
    yc = 0.5 * (y[:-1] + y[1:])

    rx = xc[:, None] - x[:-1][None, :]
    ry = yc[:, None] - y[:-1][None, :]
    ct = np.cos(theta)[None, :]
    st = np.sin(theta)[None, :]

    x_loc = rx * ct + ry * st
    y_loc = -rx * st + ry * ct
    r1_sq = np.maximum(x_loc ** 2 + y_loc ** 2, 1e-24)
    r2_sq = np.maximum((x_loc - ds[None, :]) ** 2 + y_loc ** 2, 1e-24)

    theta1 = np.arctan2(y_loc, x_loc)
    theta2 = np.arctan2(y_loc, x_loc - ds[None, :])
    beta = theta2 - theta1
    np.fill_diagonal(beta, np.pi)
    ln_ratio = 0.5 * np.log(r2_sq / r1_sq)
    np.fill_diagonal(ln_ratio, 0.0)

    inv_2pi = 1.0 / (2.0 * np.pi)
    us = -ln_ratio * inv_2pi
    vs = beta * inv_2pi
    uv = beta * inv_2pi
    vv = ln_ratio * inv_2pi

    u_s = us * ct - vs * st
    v_s = us * st + vs * ct
    u_v = uv * ct - vv * st
    v_v = uv * st + vv * ct

    # For CW ordering: tangent is (cos theta, sin theta), outward normal is (-sin theta, cos theta)
    nx = -np.sin(theta)
    ny = np.cos(theta)
    tx = np.cos(theta)
    ty = np.sin(theta)

    an = u_s * nx[:, None] + v_s * ny[:, None]
    at = u_s * tx[:, None] + v_s * ty[:, None]
    bn = np.sum(u_v * nx[:, None] + v_v * ny[:, None], axis=1)
    bt = np.sum(u_v * tx[:, None] + v_v * ty[:, None], axis=1)

    alpha = math.radians(aoa_deg)
    u_inf = math.cos(alpha)
    v_inf = math.sin(alpha)

    a_mat = np.zeros((n + 1, n + 1), dtype=float)
    b_vec = np.zeros(n + 1, dtype=float)
    a_mat[:n, :n] = an
    a_mat[:n, n] = bn
    b_vec[:n] = -(u_inf * nx + v_inf * ny)

    # Kutta condition: tangential velocities leaving top and bottom TE panels balance
    a_mat[n, :n] = at[0, :] + at[n - 1, :]
    a_mat[n, n] = bt[0] + bt[n - 1]
    b_vec[n] = -(u_inf * (tx[0] + tx[n - 1]) + v_inf * (ty[0] + ty[n - 1]))

    sol = np.linalg.solve(a_mat, b_vec)
    sigma = sol[:n]
    gamma = sol[n]
    vt = u_inf * tx + v_inf * ty + at @ sigma + gamma * bt
    cp_cw = 1.0 - vt ** 2

    # Reverse back from CW (TE->lower->LE->upper->TE) to Selig CCW (TE->upper->LE->lower->TE)
    x_ccw = xc[::-1]
    cp_ccw = cp_cw[::-1]
    x_grid, cp_u, cp_l = _split_upper_lower_cp(x_ccw, cp_ccw)

    cl_val = float(np.trapezoid(cp_l - cp_u, x_grid))
    cm_val = float(np.trapezoid((cp_u - cp_l) * (x_grid - 0.25), x_grid))
    elapsed = time.perf_counter() - t0

    return AeroCpResult(
        x_c=x_grid,
        cp_upper=cp_u,
        cp_lower=cp_l,
        cl=cl_val,
        cd=0.0,
        cm=cm_val,
        reynolds=0.0,
        solver="Panel (Hess-Smith, Inviscid)",
        converged=True,
        warning="Inviscid potential-flow approximation (tends to overpredict CL at low Re).",
        elapsed_s=elapsed,
        airfoil_coords=pts,
    )


def cp_to_fea_pressure(
    cp_res: AeroCpResult,
    velocity_ms: float,
    chord_mm: float,
    rho_kg_m3: float = 1.225,
    load_factor_g: float = 1.0,
    rib_spacing_mm: float = 100.0,
    rib_thickness_mm: float = 5.0,
    scale_to_rib_spacing: bool = True,
) -> Tuple[Dict[str, np.ndarray], Dict[str, float]]:
    """
    Convert Cp(x/c) into RibFEAEngine pressure arrays (MPa) and summary loads (N).

    Sign convention in RibFEAEngine.generate_fea_model:
      - Upper surface (ny >= 0): force_mag = +p_upper * trib_len * thickness (outward/upward for suction -> p_upper = -Cp_u * q_eff)
      - Lower surface (ny < 0):  force_mag = -p_lower * trib_len * thickness (inward/upward for +Cp    -> p_lower = +Cp_l * q_eff)

    Because RibFEAEngine multiplies p_val by rib `thickness` (e.g. 5-7 mm) instead
    of rib bay width `rib_spacing` (e.g. 200 mm), `width_scale = rib_spacing / thickness`
    converts surface pressure into the equivalent rib-bay force while preserving
    2D plane-stress section thickness `thickness` for rib stress calculation.
    """
    q_pa = 0.5 * float(rho_kg_m3) * (float(velocity_ms) ** 2)
    q_mpa = q_pa * 1e-6

    width_scale = (
        float(rib_spacing_mm) / float(rib_thickness_mm)
        if (scale_to_rib_spacing and rib_thickness_mm > 0)
        else 1.0
    )
    eff_scale_mpa = q_mpa * float(load_factor_g) * width_scale

    lift_dist = {
        "x_c": np.asarray(cp_res.x_c, dtype=float),
        "p_upper": (-np.asarray(cp_res.cp_upper, dtype=float)) * eff_scale_mpa,
        "p_lower": (+np.asarray(cp_res.cp_lower, dtype=float)) * eff_scale_mpa,
    }

    chord_m = float(chord_mm) * 1e-3
    span_w_m = (float(rib_spacing_mm) if scale_to_rib_spacing else float(rib_thickness_mm)) * 1e-3
    lift_1g_N = q_pa * float(cp_res.cl) * chord_m * span_w_m
    lift_scaled_N = lift_1g_N * float(load_factor_g)

    metrics = {
        "q_pa": q_pa,
        "q_mpa": q_mpa,
        "width_scale": width_scale,
        "eff_scale_mpa": eff_scale_mpa,
        "lift_1g_N": lift_1g_N,
        "lift_scaled_N": lift_scaled_N,
    }
    return lift_dist, metrics


def generate_aero_pressure_distribution(
    rib_params: Optional[Dict[str, Any]],
    rib_result: Any,
    rib_context: Optional[Dict[str, Any]],
    velocity_ms: float,
    aoa_deg: float,
    rho_kg_m3: float = 1.225,
    nu_m2_s: float = 1.5e-5,
    load_factor_g: float = 1.0,
    rib_spacing_mm: Optional[float] = None,
    rib_thickness_mm: Optional[float] = None,
    scale_to_rib_spacing: bool = True,
    apply_washout: bool = False,
    solver_mode: str = "auto",
) -> Dict[str, Any]:
    """
    Generate FEA pressure distribution end-to-end from airfoil, AoA, and airspeed.
    """
    if velocity_ms <= 0:
        raise ValueError("Airspeed V must be positive.")
    if rho_kg_m3 <= 0 or nu_m2_s <= 0:
        raise ValueError("Air density rho and kinematic viscosity nu must be positive.")

    coords, foil_info = build_blended_airfoil_coords(
        rib_params=rib_params,
        rib_result=rib_result,
        rib_context=rib_context,
    )
    chord_mm = float(foil_info["chord_mm"])
    washout_deg = float(foil_info["washout_deg"])
    aoa_eff_deg = float(aoa_deg) - washout_deg if apply_washout else float(aoa_deg)

    ctx = rib_context or {}
    p = rib_params if isinstance(rib_params, dict) else {}
    spacing_mm = float(
        rib_spacing_mm if rib_spacing_mm is not None else ctx.get("rib_spacing", 100.0)
    )
    thick_mm = float(
        rib_thickness_mm if rib_thickness_mm is not None else ctx.get("rib_thick", p.get("rib_thick", 5.0))
    )

    reynolds = float(velocity_ms) * (chord_mm * 1e-3) / float(nu_m2_s)
    mode = str(solver_mode or "auto").lower()

    fallback_note = ""
    if mode == "panel":
        cp_res = solve_panel_cp(coords, aoa_eff_deg)
    elif mode == "xfoil":
        cp_res = solve_xfoil_cp(coords, aoa_eff_deg, reynolds)
    else:
        try:
            cp_res = solve_xfoil_cp(coords, aoa_eff_deg, reynolds)
        except Exception as exc:
            fallback_note = f"XFOIL unavailable ({exc}); used Hess-Smith Panel fallback."
            cp_res = solve_panel_cp(coords, aoa_eff_deg)
            cp_res.reynolds = reynolds

    if fallback_note:
        cp_res.warning = f"{fallback_note} {cp_res.warning}".strip()

    lift_dist, metrics = cp_to_fea_pressure(
        cp_res=cp_res,
        velocity_ms=velocity_ms,
        chord_mm=chord_mm,
        rho_kg_m3=rho_kg_m3,
        load_factor_g=load_factor_g,
        rib_spacing_mm=spacing_mm,
        rib_thickness_mm=thick_mm,
        scale_to_rib_spacing=scale_to_rib_spacing,
    )

    meta = {
        **foil_info,
        **metrics,
        "aoa_input_deg": float(aoa_deg),
        "aoa_eff_deg": aoa_eff_deg,
        "apply_washout": bool(apply_washout),
        "velocity_ms": float(velocity_ms),
        "rho_kg_m3": float(rho_kg_m3),
        "nu_m2_s": float(nu_m2_s),
        "reynolds": reynolds,
        "load_factor_g": float(load_factor_g),
        "rib_spacing_mm": spacing_mm,
        "rib_thickness_mm": thick_mm,
        "scale_to_rib_spacing": bool(scale_to_rib_spacing),
        "cl": cp_res.cl,
        "cd": cp_res.cd,
        "cdp": cp_res.cdp,
        "cm": cp_res.cm,
        "xtr_top": cp_res.xtr_top,
        "xtr_bot": cp_res.xtr_bot,
        "l_over_d": (cp_res.cl / cp_res.cd) if cp_res.cd > 1e-6 else None,
        "solver": cp_res.solver,
        "converged": cp_res.converged,
        "warning": cp_res.warning,
        "elapsed_s": cp_res.elapsed_s,
    }
    return {
        "lift_dist": lift_dist,
        "cp_result": cp_res,
        "bl_data": cp_res.bl_data,
        "meta": meta,
    }


def save_lift_distribution_csv(filepath: str, lift_dist: Dict[str, Any]) -> None:
    """Save generated pressure distribution in Lift Dist CSV format (x_c, p_upper, p_lower)."""
    xc = np.asarray(lift_dist["x_c"], dtype=float)
    pu = np.asarray(lift_dist["p_upper"], dtype=float)
    pl = np.asarray(lift_dist["p_lower"], dtype=float)
    with open(filepath, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["x_c", "p_upper", "p_lower"])
        for x, u, l in zip(xc, pu, pl):
            writer.writerow([f"{x:.6f}", f"{u:.8e}", f"{l:.8e}"])
