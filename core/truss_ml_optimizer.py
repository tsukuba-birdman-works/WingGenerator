"""
Machine-Learning (Constrained Gaussian Process Bayesian Optimization)
Truss Cutout Optimizer for WingGenerator (Python Stable Engine).

Uses:
  - core.engine.RibGeneratorEngine (exact 2D rib & truss geometry)
  - core.aero_engine.solve_panel_cp (2D vortex-panel aerodynamic Cp pressure)
  - SciPy sparse direct 2D plane-stress CST FEM (exact K*u = F in ~15 ms/trial)
  - Pure NumPy/SciPy Gaussian Process (Matern 5/2) + Constrained Expected Improvement (cEI)
"""

from __future__ import annotations

import copy
import json
import math
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
from scipy.linalg import cho_factor, cho_solve
from scipy.optimize import minimize
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import spsolve
from scipy.stats import norm
from shapely import contains_xy
from shapely.geometry import Polygon

from core.aero_engine import solve_panel_cp
from core.engine import RibGeneratorEngine
from core.full_wing_engine import load_wing_config_as_builder_params


# =====================================================================
# 1. Data Structures & Design Space
# =====================================================================

@dataclass
class TrussOptConfig:
    """Structural, aerodynamic, and optimization settings."""
    # Aerodynamic load conditions
    velocity_ms: Optional[float] = None     # None -> read from project JSON
    air_density: float = 1.225              # kg/m^3
    aoa_deg: Optional[float] = None         # None -> read from project JSON
    load_factor_g: float = 2.0              # Load Factor (G)

    # Material & FEM settings
    foam_density_g_cm3: float = 0.027       # g/cm^3 (Styrofoam)
    e_foam_mpa: float = 25.0                # Young's modulus (MPa)
    nu_foam: float = 0.30                   # Poisson's ratio
    allow_stress_mpa: float = 0.30          # Limit / allowable stress (MPa)
    mesh_size_mm: float = 10.0              # 2D fast FEM grid spacing (mm)
    fix_rear_spar: bool = True

    # Solver selection: "fast" (SciPy CST), "ccx" (CalculiX+Gmsh), "hybrid" (fast BO + ccx verify)
    solver: str = "fast"
    ccx_mesh_size_mm: float = 6.0           # Gmsh mesh size for CalculiX (mm)
    ccx_plank: bool = False
    ccx_plank_e_mpa: float = 15.0
    ccx_stringer: bool = False
    ccx_stringer_e_mpa: float = 10000.0
    ccx_ribcap: bool = False
    ccx_ribcap_e_mpa: float = 100000.0
    ccx_adhesive: bool = False
    ccx_adhesive_e_mpa: float = 5.0
    ccx_adhesive_thick_mm: float = 1.0
    ccx_work_dir: str = "/tmp/winggen_ml_ccx"
    verify_top_k: int = 3                   # Number of top fast candidates to verify in hybrid mode

    # Constraints (stress <= allow_stress_mpa at load_factor_g)
    max_disp_limit_mm: float = 1e6          # Optional displacement limit (mm; 1e6 = unconstrained)

    # Search bounds
    angle_bounds: Tuple[float, float] = (38.0, 75.0)
    beam_bounds: Tuple[float, float] = (9.0, 24.0)
    margin_outer_bounds: Tuple[float, float] = (9.0, 22.0)
    margin_spar_bounds: Tuple[float, float] = (9.0, 22.0)
    fillet_bounds: Tuple[float, float] = (2.5, 9.0)
    front_n_bounds: Tuple[int, int] = (2, 5)
    rear_n_bounds: Tuple[int, int] = (2, 5)
    scale_bounds: Tuple[float, float] = (0.55, 1.00)
    optimize_n: bool = True                 # Also optimize truss_front_n & truss_rear_n
    optimize_scales: bool = True            # Also optimize front/rear hole scale factors

    # Bayesian Optimization budget
    n_trials: int = 40
    n_init: int = 12
    seed: int = 42


@dataclass
class RibEvalResult:
    """Evaluation result of a single candidate truss parameter set."""
    ok: bool = False
    feasible: bool = False
    params: Dict[str, Any] = field(default_factory=dict)

    # Aggregated metrics (across evaluated stations)
    weight_g: float = 1e6
    cutout_pct: float = 0.0
    orig_area_mm2: float = 0.0
    net_area_mm2: float = 0.0
    max_vm_mpa: float = 1e6
    safety_factor: float = 0.0
    max_disp_mm: float = 1e6
    total_lift_n: float = 0.0
    n_truss_holes: int = 0
    warnings: List[str] = field(default_factory=list)
    eval_ms: float = 0.0

    # Primary station geometry/mesh (kept for visualization)
    rib_mod: Optional[np.ndarray] = None
    truss_holes: List[np.ndarray] = field(default_factory=list)
    hole_m: Optional[np.ndarray] = None
    hole_r: Optional[np.ndarray] = None
    nodes: Optional[np.ndarray] = None
    tris: Optional[np.ndarray] = None
    disp: Optional[np.ndarray] = None
    elem_vm: Optional[np.ndarray] = None


# =====================================================================
# 2. Fast 2D Plane-Stress Rib FEA + Aero Cp Evaluator
# =====================================================================

def _min_dist_points_to_poly_edges(pts: np.ndarray, poly: np.ndarray) -> np.ndarray:
    """Vectorized minimum distance from (N, 2) points to closed polygon edges."""
    if poly is None or len(poly) < 2:
        return np.full(len(pts), 1e18, dtype=float)
    a = poly
    b = np.roll(poly, -1, axis=0)
    ab = b - a                                  # (M, 2)
    ab_len2 = np.sum(ab * ab, axis=1)           # (M,)
    ab_len2 = np.where(ab_len2 < 1e-12, 1.0, ab_len2)

    # Chunk over edges to keep memory small and cache-friendly
    out = np.full(len(pts), 1e18, dtype=float)
    chunk = 64
    for i0 in range(0, len(a), chunk):
        i1 = min(len(a), i0 + chunk)
        ai = a[i0:i1]                           # (C, 2)
        abi = ab[i0:i1]                         # (C, 2)
        l2i = ab_len2[i0:i1]                    # (C,)
        # (N, C, 2)
        pa = pts[:, None, :] - ai[None, :, :]
        t = np.sum(pa * abi[None, :, :], axis=2) / l2i[None, :]
        t = np.clip(t, 0.0, 1.0)
        proj = ai[None, :, :] + t[:, :, None] * abi[None, :, :]
        d2 = np.sum((pts[:, None, :] - proj) ** 2, axis=2)
        out = np.minimum(out, np.sqrt(np.min(d2, axis=1)))
    return out


class FastRibFEAEvaluator:
    """Evaluates truss parameter candidates via RibGeneratorEngine + 2D CST FEA."""

    def __init__(
        self,
        json_path: str,
        opt_cfg: TrussOptConfig,
        station_indices: Optional[Sequence[int]] = None,
    ):
        self.json_path = json_path
        self.cfg = opt_cfg
        self.engine = RibGeneratorEngine()
        self.base_p = load_wing_config_as_builder_params(json_path)

        # Compute rib Y positions
        y_list = self.engine.compute_rib_y_positions(
            float(self.base_p.get("wing_span") or 0.0),
            float(self.base_p.get("rib_interval") or 200.0),
            str(self.base_p.get("wing_type") or "Right"),
            str(self.base_p.get("center_rib_mode") or "通常"),
        )
        self.y_positions = [float(y) for y in y_list]
        if not self.y_positions:
            raise ValueError(f"No ribs generated for {json_path}")

        if station_indices:
            self.station_indices = [
                max(0, min(len(self.y_positions) - 1, int(idx)))
                for idx in station_indices
            ]
        else:
            # Default: interior rib #1 (first standard truss rib with full spacing)
            self.station_indices = [min(1, len(self.y_positions) - 1)]

        # Resolve aero defaults from project JSON
        self.velocity_ms = float(
            opt_cfg.velocity_ms
            if opt_cfg.velocity_ms is not None
            else (self.base_p.get("design_airspeed") or 7.7)
        )
        self.aoa_deg = float(
            opt_cfg.aoa_deg
            if opt_cfg.aoa_deg is not None
            else (self.base_p.get("base_aoa") or 3.4)
        )
        self.rib_spacing_mm = float(self.base_p.get("rib_interval") or 200.0)

        # Cache aerodynamic Cp distribution per station (outer airfoil shape doesn't depend on truss!)
        self._aero_cache: Dict[int, Any] = {}
        for idx in self.station_indices:
            y_loc = self.y_positions[idx]
            thick = self._rib_thick(idx)
            res = self.engine.generate_rib_at_y(self.base_p, y_loc, idx, thick)
            orig_pts = np.asarray(res.final_rib_orig, dtype=float)
            # Compute local washout-adjusted AoA
            span = float(self.base_p.get("wing_span") or 3400.0)
            is_c = self.base_p.get("wing_type") in ("Center", "中央", "center", "Center (中央)")
            half_s = (span * 0.5) if is_c else span
            t_s = min(1.0, abs(y_loc) / max(half_s, 1e-6))
            wash = float(self.base_p.get("washout_tip") or 0.0) * t_s
            local_aoa = self.aoa_deg - wash
            aero = solve_panel_cp(orig_pts, local_aoa, n_panels=120)
            self._aero_cache[idx] = aero

    def _rib_thick(self, idx: int) -> float:
        n = len(self.y_positions)
        if idx == 0:
            return float(self.base_p.get("root_rib_thick") or self.base_p.get("rib_thick") or 7.0)
        if idx == n - 1:
            return float(self.base_p.get("tip_rib_thick") or self.base_p.get("rib_thick") or 7.0)
        return float(self.base_p.get("rib_thick") or 7.0)

    def get_baseline_truss_params(self) -> Dict[str, Any]:
        p = self.base_p
        return {
            "base_truss_angle": float(p.get("base_truss_angle") or 60.0),
            "beam_width": float(p.get("beam_width") or 15.0),
            "margin_outer": float(p.get("margin_outer") or 15.0),
            "margin_spar": float(p.get("margin_spar") or 15.0),
            "truss_fillet": float(p.get("truss_fillet") or 5.0),
            "truss_front_n": int(p.get("truss_front_n") or 3),
            "truss_rear_n": int(p.get("truss_rear_n") or 3),
            "truss_scale_front": str(p.get("truss_scale_front") or ""),
            "truss_scale_rear": str(p.get("truss_scale_rear") or ""),
        }

    def _eval_single_station(
        self, p_mod: Dict[str, Any], idx: int, keep_mesh: bool = False
    ) -> RibEvalResult:
        res = RibEvalResult()
        y_loc = self.y_positions[idx]
        thick = self._rib_thick(idx)
        out = self.engine.generate_rib_at_y(p_mod, y_loc, idx, thick)

        orig_pts = np.asarray(out.final_rib_orig, dtype=float)
        mod_pts = np.asarray(out.final_rib_mod, dtype=float)
        truss_holes = [np.asarray(h, dtype=float) for h in (out.final_truss_holes if out.final_truss_holes is not None else []) if len(h) >= 3]
        xb_active = [np.asarray(h, dtype=float) for h in (out.xb_r_active if out.xb_r_active is not None else []) if len(h) >= 3]
        diag_polys = [np.asarray(h, dtype=float) for h in (out.diag_poly_pts_list if out.diag_poly_pts_list is not None else []) if len(h) >= 3]
        hole_m = np.asarray(out.hole_m, dtype=float) if out.hole_m is not None and len(out.hole_m) >= 3 else None
        hole_r = np.asarray(out.hole_r, dtype=float) if out.hole_r is not None and len(out.hole_r) >= 3 else None
        hole_f = np.asarray(out.hole_f, dtype=float) if out.hole_f is not None and len(out.hole_f) >= 3 else None
        hole_f2 = np.asarray(out.hole_f2, dtype=float) if out.hole_f2 is not None and len(out.hole_f2) >= 3 else None
        hole_b1 = np.asarray(out.hole_b1, dtype=float) if out.hole_b1 is not None and len(out.hole_b1) >= 3 else None
        hole_b2 = np.asarray(out.hole_b2, dtype=float) if out.hole_b2 is not None and len(out.hole_b2) >= 3 else None
        warnings_list = list(getattr(out, "warnings_list", None) or [])

        if len(mod_pts) < 3:
            res.warnings = warnings_list or ["Invalid rib polygon"]
            return res

        outer_poly = Polygon(mod_pts).buffer(0)
        orig_poly = Polygon(orig_pts).buffer(0)
        if outer_poly.is_empty or not outer_poly.is_valid:
            res.warnings = warnings_list + ["Invalid outer rib geometry"]
            return res

        all_hole_arrs: List[np.ndarray] = []
        for h in truss_holes + xb_active + diag_polys:
            all_hole_arrs.append(h)
        for h in (hole_m, hole_r, hole_f, hole_f2, hole_b1, hole_b2):
            if h is not None and len(h) >= 3:
                all_hole_arrs.append(h)

        hole_polys = []
        net_poly = outer_poly
        for ha in all_hole_arrs:
            hp = Polygon(ha).buffer(0)
            if not hp.is_empty and hp.area > 0.1:
                hole_polys.append(hp)
                net_poly = net_poly.difference(hp)

        orig_area = float(orig_poly.area)
        net_area = max(0.0, float(net_poly.area))
        res.orig_area_mm2 = orig_area
        res.net_area_mm2 = net_area
        res.cutout_pct = (1.0 - net_area / orig_area) * 100.0 if orig_area > 1e-6 else 0.0
        res.weight_g = net_area * thick * (self.cfg.foam_density_g_cm3 * 1e-3)
        res.n_truss_holes = len(truss_holes)
        res.warnings = warnings_list

        # Build isotropic X-triangulated 2D mesh inside net_poly
        x0, y0, x1, y1 = outer_poly.bounds
        h_grid = max(4.0, float(self.cfg.mesh_size_mm))
        nx = max(4, int(math.ceil((x1 - x0) / h_grid)))
        ny = max(4, int(math.ceil((y1 - y0) / h_grid)))
        while nx * ny > 12000:
            h_grid *= 1.15
            nx = max(4, int(math.ceil((x1 - x0) / h_grid)))
            ny = max(4, int(math.ceil((y1 - y0) / h_grid)))

        # Vectorized centroid check for all 4 triangles per cell
        ix = np.arange(nx)
        iy = np.arange(ny)
        gx, gy = np.meshgrid(ix, iy)  # (ny, nx)
        gx = gx.ravel()
        gy = gy.ravel()

        cx_cell = x0 + (gx + 0.5) * h_grid
        cy_cell = y0 + (gy + 0.5) * h_grid
        # 4 sub-triangle centroids per cell (bottom, right, top, left)
        offsets = [
            (0.0, -h_grid / 3.0),
            (h_grid / 3.0, 0.0),
            (0.0, h_grid / 3.0),
            (-h_grid / 3.0, 0.0),
        ]
        n_corners = (nx + 1) * (ny + 1)
        g00 = gy * (nx + 1) + gx
        g10 = gy * (nx + 1) + (gx + 1)
        g11 = (gy + 1) * (nx + 1) + (gx + 1)
        g01 = (gy + 1) * (nx + 1) + gx
        gc = n_corners + gy * nx + gx
        tri_gids_all = [
            np.stack([g00, g10, gc], axis=1),
            np.stack([g10, g11, gc], axis=1),
            np.stack([g11, g01, gc], axis=1),
            np.stack([g01, g00, gc], axis=1),
        ]

        kept_tris_list = []
        for k, (ox, oy) in enumerate(offsets):
            tx = cx_cell + ox
            ty = cy_cell + oy
            mask = contains_xy(net_poly, tx, ty)
            if np.any(mask):
                kept_tris_list.append(tri_gids_all[k][mask])

        if not kept_tris_list:
            return res

        raw_tris = np.vstack(kept_tris_list)
        uniq_gids, inv = np.unique(raw_tris, return_inverse=True)
        tris = inv.reshape(-1, 3)

        # Decode node coordinates from grid IDs
        is_center = uniq_gids >= n_corners
        nodes = np.empty((len(uniq_gids), 2), dtype=float)
        c_ids = uniq_gids[~is_center]
        nodes[~is_center, 0] = x0 + (c_ids % (nx + 1)) * h_grid
        nodes[~is_center, 1] = y0 + (c_ids // (nx + 1)) * h_grid
        m_ids = uniq_gids[is_center] - n_corners
        nodes[is_center, 0] = x0 + ((m_ids % nx) + 0.5) * h_grid
        nodes[is_center, 1] = y0 + ((m_ids // nx) + 0.5) * h_grid

        # Fixed boundary conditions near main spar (and rear spar)
        fix_tol = h_grid * 1.15
        fixed = np.zeros(len(nodes), dtype=bool)
        if hole_m is not None:
            fixed |= (_min_dist_points_to_poly_edges(nodes, hole_m) <= fix_tol)
        if self.cfg.fix_rear_spar and hole_r is not None:
            fixed |= (_min_dist_points_to_poly_edges(nodes, hole_r) <= fix_tol)
        if np.sum(fixed) < 3:
            c_m = np.asarray(out.c_m, dtype=float)
            d_m = np.hypot(nodes[:, 0] - c_m[0], nodes[:, 1] - c_m[1])
            fixed[np.argsort(d_m)[:6]] = True

        # Keep only edge-connected triangle component anchored to fixed nodes (prevents pin/floating islands)
        e01 = np.sort(tris[:, [0, 1]], axis=1)
        e12 = np.sort(tris[:, [1, 2]], axis=1)
        e20 = np.sort(tris[:, [2, 0]], axis=1)
        all_edges = np.vstack([e01, e12, e20])
        n_tris = len(tris)
        tri_ids_for_edge = np.tile(np.arange(n_tris), 3)
        edge_keys = all_edges[:, 0].astype(np.int64) * len(nodes) + all_edges[:, 1].astype(np.int64)

        order = np.argsort(edge_keys)
        ek_sorted = edge_keys[order]
        ti_sorted = tri_ids_for_edge[order]
        # Pairs of adjacent triangles sharing an edge
        same = ek_sorted[:-1] == ek_sorted[1:]
        t_a = ti_sorted[:-1][same]
        t_b = ti_sorted[1:][same]
        adj: List[List[int]] = [[] for _ in range(n_tris)]
        for a_i, b_i in zip(t_a.tolist(), t_b.tolist()):
            adj[a_i].append(b_i)
            adj[b_i].append(a_i)

        tri_fixed = fixed[tris[:, 0]] | fixed[tris[:, 1]] | fixed[tris[:, 2]]
        vis = np.zeros(n_tris, dtype=bool)
        queue = np.flatnonzero(tri_fixed).tolist()
        vis[queue] = True
        qi = 0
        while qi < len(queue):
            cur = queue[qi]
            qi += 1
            for nb in adj[cur]:
                if not vis[nb]:
                    vis[nb] = True
                    queue.append(nb)

        tris = tris[vis]
        if len(tris) < 4:
            return res
        used_nodes, inv2 = np.unique(tris, return_inverse=True)
        nodes = nodes[used_nodes]
        fixed = fixed[used_nodes]
        tris = inv2.reshape(-1, 3)

        # Identify outer boundary edges (edges belonging to exactly 1 triangle & near mod_pts)
        n_n = len(nodes)
        n_e = len(tris)
        dir_edges = np.vstack([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]])
        undir = np.sort(dir_edges, axis=1)
        ukeys = undir[:, 0].astype(np.int64) * n_n + undir[:, 1].astype(np.int64)
        _, first_idx, counts = np.unique(ukeys, return_index=True, return_counts=True)
        b_edges = dir_edges[first_idx[counts == 1]]

        # Aerodynamic pressure loading on outer airfoil edges
        aero = self._aero_cache[idx]
        q_dyn = 0.5 * self.cfg.air_density * (self.velocity_ms ** 2) * self.cfg.load_factor_g
        i_le = int(np.argmin(orig_pts[:, 0]))
        i_te = int(np.argmax(orig_pts[:, 0]))
        le_pt = orig_pts[i_le]
        te_pt = orig_pts[i_te]
        ch_vec = te_pt - le_pt
        chord = max(1.0, float(np.hypot(ch_vec[0], ch_vec[1])))
        ch_u = ch_vec / chord
        ch_n = np.array([-ch_u[1], ch_u[0]])

        pa = nodes[b_edges[:, 0]]
        pb = nodes[b_edges[:, 1]]
        mids = 0.5 * (pa + pb)
        outer_mask = _min_dist_points_to_poly_edges(mids, mod_pts) <= h_grid * 1.15
        b_edges = b_edges[outer_mask]
        pa = pa[outer_mask]
        pb = pb[outer_mask]
        mids = mids[outer_mask]

        F = np.zeros(n_n * 2, dtype=float)
        if len(b_edges) > 0:
            ev = pb - pa
            elen = np.hypot(ev[:, 0], ev[:, 1])
            valid_e = elen > 1e-6
            b_edges, ev, elen, mids = b_edges[valid_e], ev[valid_e], elen[valid_e], mids[valid_e]
            nx_out = ev[:, 1] / elen
            ny_out = -ev[:, 0] / elen

            rel = mids - le_pt[None, :]
            xc = np.clip((rel[:, 0] * ch_u[0] + rel[:, 1] * ch_u[1]) / chord, 0.0, 1.0)
            is_upper = (rel[:, 0] * ch_n[0] + rel[:, 1] * ch_n[1]) >= 0.0

            cp_u = np.interp(xc, aero.x_c, aero.cp_upper)
            cp_l = np.interp(xc, aero.x_c, aero.cp_lower)
            cp_val = np.where(is_upper, cp_u, cp_l)
            p_mpa = (cp_val * q_dyn) * 1e-6
            f_mag = -p_mpa * elen * self.rib_spacing_mm
            fx = f_mag * nx_out
            fy = f_mag * ny_out

            np.add.at(F, b_edges[:, 0] * 2, 0.5 * fx)
            np.add.at(F, b_edges[:, 0] * 2 + 1, 0.5 * fy)
            np.add.at(F, b_edges[:, 1] * 2, 0.5 * fx)
            np.add.at(F, b_edges[:, 1] * 2 + 1, 0.5 * fy)
            res.total_lift_n = float(np.sum(fy))

        # Vectorized 2D Plane-Stress CST Stiffness Matrix Assembly
        E = max(0.1, float(self.cfg.e_foam_mpa))
        nu = float(np.clip(self.cfg.nu_foam, 0.01, 0.48))
        coef = E / (1.0 - nu * nu)
        D = np.array([
            [coef, coef * nu, 0.0],
            [coef * nu, coef, 0.0],
            [0.0, 0.0, coef * 0.5 * (1.0 - nu)],
        ], dtype=float)

        p0 = nodes[tris[:, 0]]
        p1 = nodes[tris[:, 1]]
        p2 = nodes[tris[:, 2]]
        twoA = (p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1]) - (p2[:, 0] - p0[:, 0]) * (p1[:, 1] - p0[:, 1])
        area = 0.5 * np.abs(twoA)
        inv2A = 1.0 / np.where(np.abs(twoA) < 1e-9, 1.0, twoA)

        b0 = (p1[:, 1] - p2[:, 1]) * inv2A
        c0 = (p2[:, 0] - p1[:, 0]) * inv2A
        b1 = (p2[:, 1] - p0[:, 1]) * inv2A
        c1 = (p0[:, 0] - p2[:, 0]) * inv2A
        b2 = (p0[:, 1] - p1[:, 1]) * inv2A
        c2 = (p1[:, 0] - p0[:, 0]) * inv2A

        # B shape: (n_e, 3, 6)
        B = np.zeros((n_e, 3, 6), dtype=float)
        B[:, 0, 0] = b0; B[:, 0, 2] = b1; B[:, 0, 4] = b2
        B[:, 1, 1] = c0; B[:, 1, 3] = c1; B[:, 1, 5] = c2
        B[:, 2, 0] = c0; B[:, 2, 1] = b0; B[:, 2, 2] = c1
        B[:, 2, 3] = b1; B[:, 2, 4] = c2; B[:, 2, 5] = b2

        # Ke = thick * area * B^T D B -> (n_e, 6, 6)
        DB = np.einsum("ij,ejk->eik", D, B)
        Ke = np.einsum("eij,eik->ejk", B, DB) * (thick * area[:, None, None])

        dofs = np.stack([
            tris[:, 0] * 2, tris[:, 0] * 2 + 1,
            tris[:, 1] * 2, tris[:, 1] * 2 + 1,
            tris[:, 2] * 2, tris[:, 2] * 2 + 1,
        ], axis=1)  # (n_e, 6)

        rows = np.repeat(dofs, 6, axis=1).ravel()
        cols = np.tile(dofs, (1, 6)).ravel()
        K = coo_matrix((Ke.ravel(), (rows, cols)), shape=(n_n * 2, n_n * 2)).tocsc()

        # Solve reduced free-DOF system with exact sparse LU (spsolve)
        fixed_dofs = np.repeat(fixed, 2)
        free_dofs = np.flatnonzero(~fixed_dofs)
        u = np.zeros(n_n * 2, dtype=float)
        if len(free_dofs) > 0:
            K_ff = K[free_dofs][:, free_dofs]
            F_f = F[free_dofs]
            try:
                u[free_dofs] = spsolve(K_ff, F_f)
            except Exception:
                return res

        if not np.all(np.isfinite(u)):
            return res

        disp = u.reshape(n_n, 2)
        u_elem = u[dofs]  # (n_e, 6)
        stress = np.einsum("eij,ej->ei", DB, u_elem)  # (n_e, 3): sxx, syy, txy
        sxx, syy, txy = stress[:, 0], stress[:, 1], stress[:, 2]
        vm = np.sqrt(np.maximum(0.0, sxx * sxx - sxx * syy + syy * syy + 3.0 * txy * txy))

        res.max_disp_mm = float(np.max(np.hypot(disp[:, 0], disp[:, 1])))
        res.max_vm_mpa = float(np.max(vm)) if len(vm) > 0 else 0.0
        res.safety_factor = (
            float(self.cfg.allow_stress_mpa / res.max_vm_mpa)
            if res.max_vm_mpa > 1e-9
            else 999.0
        )
        res.ok = True
        res.feasible = (
            res.max_vm_mpa <= self.cfg.allow_stress_mpa
            and res.max_disp_mm <= self.cfg.max_disp_limit_mm
            and len(res.warnings) == 0
        )

        if keep_mesh:
            res.rib_mod = mod_pts
            res.truss_holes = truss_holes
            res.hole_m = hole_m
            res.hole_r = hole_r
            res.nodes = nodes
            res.tris = tris
            res.disp = disp
            res.elem_vm = vm

        return res

    def evaluate(self, truss_params: Dict[str, Any], keep_mesh: bool = False) -> RibEvalResult:
        t0 = time.perf_counter()
        p_mod = copy.deepcopy(self.base_p)
        p_mod.update(truss_params)

        station_results = [
            self._eval_single_station(p_mod, idx, keep_mesh=(keep_mesh and k == 0))
            for k, idx in enumerate(self.station_indices)
        ]
        agg = RibEvalResult(params=dict(truss_params))
        if not all(r.ok for r in station_results):
            agg.eval_ms = (time.perf_counter() - t0) * 1000.0
            agg.warnings = [w for r in station_results for w in r.warnings]
            return agg

        # Aggregate: mean weight/cutout across stations, worst-case SF / stress / displacement
        agg.ok = True
        agg.weight_g = float(np.mean([r.weight_g for r in station_results]))
        agg.cutout_pct = float(np.mean([r.cutout_pct for r in station_results]))
        agg.orig_area_mm2 = float(np.mean([r.orig_area_mm2 for r in station_results]))
        agg.net_area_mm2 = float(np.mean([r.net_area_mm2 for r in station_results]))
        agg.max_vm_mpa = float(np.max([r.max_vm_mpa for r in station_results]))
        agg.safety_factor = float(np.min([r.safety_factor for r in station_results]))
        agg.max_disp_mm = float(np.max([r.max_disp_mm for r in station_results]))
        agg.total_lift_n = float(np.mean([r.total_lift_n for r in station_results]))
        agg.n_truss_holes = station_results[0].n_truss_holes
        agg.warnings = [w for r in station_results for w in r.warnings]
        agg.feasible = (
            agg.max_vm_mpa <= self.cfg.allow_stress_mpa
            and agg.max_disp_mm <= self.cfg.max_disp_limit_mm
            and len(agg.warnings) == 0
        )
        if keep_mesh:
            r0 = station_results[0]
            agg.rib_mod = r0.rib_mod
            agg.truss_holes = r0.truss_holes
            agg.hole_m = r0.hole_m
            agg.hole_r = r0.hole_r
            agg.nodes = r0.nodes
            agg.tris = r0.tris
            agg.disp = r0.disp
            agg.elem_vm = r0.elem_vm

        agg.eval_ms = (time.perf_counter() - t0) * 1000.0
        return agg


# =====================================================================
# 2b. High-Accuracy CalculiX (ccx + Gmsh) Evaluator
# =====================================================================

class CalculixRibFEAEvaluator(FastRibFEAEvaluator):
    """
    High-accuracy FEA evaluator using core.fea_engine.RibFEAEngine (Gmsh + CalculiX ccx).
    Supports Plank, Stringer, Rib Cap, and Adhesive modeling identical to batch_mode FEA.
    """

    def __init__(
        self,
        json_path: str,
        opt_cfg: TrussOptConfig,
        station_indices: Optional[Sequence[int]] = None,
    ):
        super().__init__(json_path, opt_cfg, station_indices=station_indices)
        import os
        from core.solver_locator import find_ccx
        self.ccx_path = find_ccx()
        if not self.ccx_path:
            raise RuntimeError("CalculiX (ccx) が見つかりません。PATH または tools/ に ccx を配置してください。")
        os.makedirs(self.cfg.ccx_work_dir, exist_ok=True)

        # Precompute aero pressure distribution in RibFEAEngine format (lift_dist) per station
        from core.aero_engine import generate_aero_pressure_distribution
        self._ccx_aero_cache: Dict[int, Dict[str, Any]] = {}
        span = float(self.base_p.get("wing_span") or 3400.0)
        is_c = self.base_p.get("wing_type") in ("Center", "中央", "center", "Center (中央)")
        half_s = (span * 0.5) if is_c else span
        for idx in self.station_indices:
            y_loc = self.y_positions[idx]
            thick = self._rib_thick(idx)
            out = self.engine.generate_rib_at_y(self.base_p, y_loc, idx, thick)
            t_s = min(1.0, abs(y_loc) / max(half_s, 1e-6))
            wash = float(self.base_p.get("washout_tip") or 0.0) * t_s
            chord_loc, _, local_aoa, blend_loc, _, _ = self.engine.get_local_params(self.base_p, y_loc)
            ctx = {
                "rib_label": f"Rib {idx}",
                "idx": idx,
                "y_local": abs(y_loc),
                "wing_span": half_s,
                "chord": float(chord_loc),
                "aoa": self.aoa_deg,
                "airspeed": self.velocity_ms,
                "washout_deg": wash,
                "local_aoa": float(local_aoa),
                "blend_ratio": float(blend_loc),
                "rib_spacing": self.rib_spacing_mm,
                "is_carbon": False,
                "thickness": thick,
            }
            aero_out = generate_aero_pressure_distribution(
                rib_params=self.base_p,
                rib_result=out,
                rib_context=ctx,
                velocity_ms=self.velocity_ms,
                aoa_deg=self.aoa_deg,
                rho_kg_m3=self.cfg.air_density,
                nu_m2_s=1.5e-5,
                load_factor_g=self.cfg.load_factor_g,
                rib_spacing_mm=self.rib_spacing_mm,
                rib_thickness_mm=thick,
                scale_to_rib_spacing=True,
                apply_washout=True,
                solver_mode="auto",
            )
            self._ccx_aero_cache[idx] = {
                "lift_dist": aero_out["lift_dist"],
                "chord": float(chord_loc),
                "lift_scaled_N": float(aero_out["meta"]["lift_scaled_N"]),
            }

    def _eval_single_station(
        self, p_mod: Dict[str, Any], idx: int, keep_mesh: bool = False
    ) -> RibEvalResult:
        import os
        import subprocess
        from core.fea_engine import RibFEAEngine

        res = RibEvalResult()
        y_loc = self.y_positions[idx]
        thick = self._rib_thick(idx)
        out = self.engine.generate_rib_at_y(p_mod, y_loc, idx, thick)

        orig_pts = np.asarray(out.final_rib_orig, dtype=float)
        mod_pts = np.asarray(out.final_rib_mod, dtype=float)
        truss_holes = [np.asarray(h, dtype=float) for h in (out.final_truss_holes if out.final_truss_holes is not None else []) if len(h) >= 3]
        xb_active = [np.asarray(h, dtype=float) for h in (out.xb_r_active if out.xb_r_active is not None else []) if len(h) >= 3]
        diag_polys = [np.asarray(h, dtype=float) for h in (out.diag_poly_pts_list if out.diag_poly_pts_list is not None else []) if len(h) >= 3]
        hole_m = np.asarray(out.hole_m, dtype=float) if out.hole_m is not None and len(out.hole_m) >= 3 else None
        hole_r = np.asarray(out.hole_r, dtype=float) if out.hole_r is not None and len(out.hole_r) >= 3 else None
        hole_f = np.asarray(out.hole_f, dtype=float) if out.hole_f is not None and len(out.hole_f) >= 3 else None
        hole_f2 = np.asarray(out.hole_f2, dtype=float) if out.hole_f2 is not None and len(out.hole_f2) >= 3 else None
        hole_b1 = np.asarray(out.hole_b1, dtype=float) if out.hole_b1 is not None and len(out.hole_b1) >= 3 else None
        hole_b2 = np.asarray(out.hole_b2, dtype=float) if out.hole_b2 is not None and len(out.hole_b2) >= 3 else None
        warnings_list = list(getattr(out, "warnings_list", None) or [])

        if len(mod_pts) < 3:
            res.warnings = warnings_list or ["Invalid rib polygon"]
            return res

        outer_poly = Polygon(mod_pts).buffer(0)
        orig_poly = Polygon(orig_pts).buffer(0)
        if outer_poly.is_empty or not outer_poly.is_valid:
            res.warnings = warnings_list + ["Invalid outer rib geometry"]
            return res

        net_poly = outer_poly
        for ha in truss_holes + xb_active + diag_polys:
            hp = Polygon(ha).buffer(0)
            if not hp.is_empty and hp.area > 0.1:
                net_poly = net_poly.difference(hp)
        for h in (hole_m, hole_r, hole_f, hole_f2, hole_b1, hole_b2):
            if h is not None and len(h) >= 3:
                hp = Polygon(h).buffer(0)
                if not hp.is_empty and hp.area > 0.1:
                    net_poly = net_poly.difference(hp)

        if getattr(net_poly, "geom_type", "") == "MultiPolygon":
            net_poly = max(net_poly.geoms, key=lambda g: g.area)

        orig_area = float(orig_poly.area)
        net_area = max(0.0, float(net_poly.area))
        res.orig_area_mm2 = orig_area
        res.net_area_mm2 = net_area
        res.cutout_pct = (1.0 - net_area / orig_area) * 100.0 if orig_area > 1e-6 else 0.0
        res.weight_g = net_area * thick * (self.cfg.foam_density_g_cm3 * 1e-3)
        res.n_truss_holes = len(truss_holes)
        res.warnings = warnings_list

        # Build CalculiX model via RibFEAEngine
        fea = RibFEAEngine(work_dir=self.cfg.ccx_work_dir)
        aero_info = self._ccx_aero_cache[idx]
        fea.lift_dist = aero_info["lift_dist"]
        res.total_lift_n = aero_info["lift_scaled_N"]

        spar_centers = []
        spar_hole_polys = []
        if out.c_m is not None and len(out.c_m) >= 2:
            spar_centers.append(out.c_m)
        if hole_m is not None:
            spar_hole_polys.append(hole_m)
        if self.cfg.fix_rear_spar:
            if out.c_r is not None and len(out.c_r) >= 2:
                spar_centers.append(out.c_r)
            if hole_r is not None:
                spar_hole_polys.append(hole_r)

        plank_poly = None
        plank_params = None
        if self.cfg.ccx_plank and out.plank_poly_rot is not None and len(out.plank_poly_rot) >= 3:
            pp = Polygon(out.plank_poly_rot).buffer(0)
            if not pp.is_empty:
                plank_poly = pp
                plank_params = {"enabled": True, "E": self.cfg.ccx_plank_e_mpa, "width": self.rib_spacing_mm}

        str_pts = None
        str_params = None
        if self.cfg.ccx_stringer and getattr(out, "stringer_pts_list", None):
            str_pts = out.stringer_pts_list
            span_L = float(self.base_p.get("wing_span") or 3400.0)
            str_params = {"enabled": True, "E": self.cfg.ccx_stringer_e_mpa, "span_L": span_L, "rib_pos_a": max(1.0, abs(y_loc))}

        rc_pts = None
        rc_params = None
        if self.cfg.ccx_ribcap and getattr(out, "rc_cap_pts_list", None):
            rc_pts = out.rc_cap_pts_list
            rc_params = {
                "enabled": True,
                "E": self.cfg.ccx_ribcap_e_mpa,
                "thick": float(self.base_p.get("rc1_thick") or 0.2),
                "width": float(self.base_p.get("rc1_width") or 6.0),
            }

        adh_params = None
        if self.cfg.ccx_adhesive:
            adh_params = {"enabled": True, "E": self.cfg.ccx_adhesive_e_mpa, "thick": self.cfg.ccx_adhesive_thick_mm}

        mat_props = {"E": self.cfg.e_foam_mpa, "nu": self.cfg.nu_foam}
        try:
            inp_path = fea.generate_fea_model(
                polygon=net_poly,
                spar_centers=spar_centers,
                chord=aero_info["chord"],
                material_props=mat_props,
                thickness=thick,
                mesh_size=self.cfg.ccx_mesh_size_mm,
                stringer_pts_list=str_pts,
                stringer_params=str_params,
                plank_poly=plank_poly,
                plank_params=plank_params,
                spar_hole_polygons=spar_hole_polys,
                chord_ref_pts=orig_pts,
                rib_cap_pts_list=rc_pts,
                rib_cap_params=rc_params,
                adhesive_params=adh_params,
            )
            job_name = os.path.splitext(os.path.basename(inp_path))[0]
            dat_path = os.path.join(self.cfg.ccx_work_dir, f"{job_name}.dat")
            if os.path.exists(dat_path):
                os.remove(dat_path)
            proc = subprocess.run(
                [self.ccx_path, "-i", job_name],
                cwd=self.cfg.ccx_work_dir,
                capture_output=True,
                text=True,
                timeout=120,
            )
            if proc.returncode != 0 or not os.path.exists(dat_path):
                res.warnings = warnings_list + [f"CalculiX failed (code {proc.returncode})"]
                return res
            disp_dict, stress_dict, _ = fea.parse_dat_results(dat_path)
        except Exception as exc:
            res.warnings = warnings_list + [f"CalculiX error: {exc}"]
            return res

        if not disp_dict or not stress_dict:
            return res

        # Evaluate foam rib stress specifically (exclude high-modulus carbon rib caps)
        rib_eids = [int(e) for e in fea.mesh_data.get("triTagsRib", [])]
        rib_stresses = [stress_dict[e] for e in rib_eids if e in stress_dict]
        if not rib_stresses:
            rib_stresses = list(stress_dict.values())

        disp_vals = np.array(list(disp_dict.values()), dtype=float)
        res.max_disp_mm = float(np.max(np.linalg.norm(disp_vals[:, :2], axis=1)))
        res.max_vm_mpa = float(np.max(rib_stresses))
        res.safety_factor = (
            float(self.cfg.allow_stress_mpa / res.max_vm_mpa)
            if res.max_vm_mpa > 1e-9
            else 999.0
        )
        res.ok = True
        res.feasible = (
            res.max_vm_mpa <= self.cfg.allow_stress_mpa
            and res.max_disp_mm <= self.cfg.max_disp_limit_mm
            and len(res.warnings) == 0
        )

        if keep_mesh:
            # Map Gmsh node tags -> 0..N-1 for Matplotlib tripcolor
            ntags = fea.mesh_data["nodeTags"]
            ncoords = fea.mesh_data["nodeCoords"]
            tag_to_idx = {int(t): i for i, t in enumerate(ntags)}
            t_rib = fea.mesh_data["triNodesRib"]
            tri_idx = np.array([[tag_to_idx[int(a)], tag_to_idx[int(b)], tag_to_idx[int(c)]] for a, b, c in t_rib], dtype=int)
            evm = np.array([stress_dict.get(int(e), 0.0) for e in rib_eids], dtype=float)
            res.rib_mod = mod_pts
            res.truss_holes = truss_holes
            res.hole_m = hole_m
            res.hole_r = hole_r
            res.nodes = ncoords[:, :2]
            res.tris = tri_idx
            res.elem_vm = evm

        return res


# =====================================================================
# 3. Gaussian Process Surrogate (Matern 5/2, pure NumPy/SciPy)
# =====================================================================

class GaussianProcessSurrogate:
    """Lightweight, rock-solid GP regressor with Matern 5/2 kernel."""

    def __init__(self, noise: float = 1e-4):
        self.noise = noise
        self.X: Optional[np.ndarray] = None
        self.y_mean: float = 0.0
        self.y_std: float = 1.0
        self.length_scale: float = 0.45
        self.signal_var: float = 1.0
        self._L: Optional[Tuple[np.ndarray, bool]] = None
        self._alpha: Optional[np.ndarray] = None

    @staticmethod
    def _matern52(X1: np.ndarray, X2: np.ndarray, ls: float, sv: float) -> np.ndarray:
        d2 = np.sum((X1[:, None, :] - X2[None, :, :]) ** 2, axis=2)
        r = np.sqrt(np.maximum(d2, 0.0)) / max(ls, 1e-4)
        s5 = math.sqrt(5.0) * r
        return sv * (1.0 + s5 + (5.0 / 3.0) * r * r) * np.exp(-s5)

    def fit(self, X: np.ndarray, y: np.ndarray) -> None:
        self.X = np.asarray(X, dtype=float)
        y = np.asarray(y, dtype=float)
        self.y_mean = float(np.mean(y))
        self.y_std = float(np.std(y))
        if self.y_std < 1e-9:
            self.y_std = 1.0
        yn = (y - self.y_mean) / self.y_std
        n = len(yn)

        # Tune (log_ls, log_sv, log_noise) via marginal log-likelihood
        def neg_mll(theta: np.ndarray) -> float:
            ls = math.exp(float(theta[0]))
            sv = math.exp(float(theta[1]))
            sn = math.exp(float(theta[2]))
            K = self._matern52(self.X, self.X, ls, sv) + (sn + 1e-6) * np.eye(n)
            try:
                L = cho_factor(K, lower=True)
                alpha = cho_solve(L, yn)
                logdet = 2.0 * float(np.sum(np.log(np.diag(L[0]))))
                return 0.5 * float(yn @ alpha) + 0.5 * logdet
            except Exception:
                return 1e9

        res = minimize(
            neg_mll,
            x0=np.array([math.log(0.45), 0.0, math.log(max(self.noise, 1e-4))]),
            bounds=[(-2.5, 1.5), (-3.0, 2.5), (-9.0, -0.5)],
            method="L-BFGS-B",
        )
        self.length_scale = math.exp(float(res.x[0]))
        self.signal_var = math.exp(float(res.x[1]))
        sn = math.exp(float(res.x[2]))

        K = self._matern52(self.X, self.X, self.length_scale, self.signal_var) + (sn + 1e-6) * np.eye(n)
        self._L = cho_factor(K, lower=True)
        self._alpha = cho_solve(self._L, yn)

    def predict(self, X_new: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        assert self.X is not None and self._L is not None and self._alpha is not None
        K_s = self._matern52(X_new, self.X, self.length_scale, self.signal_var)
        mu_n = K_s @ self._alpha
        v = cho_solve(self._L, K_s.T)
        var_n = np.maximum(1e-9, self.signal_var - np.sum(K_s * v.T, axis=1))
        mu = self.y_mean + self.y_std * mu_n
        std = self.y_std * np.sqrt(var_n)
        return mu, std


# =====================================================================
# 4. Constrained Bayesian Truss Optimizer (cEI)
# =====================================================================

class ConstrainedBayesianTrussOptimizer:
    """
    Optimizes WingGenerator rib truss parameters via Constrained Bayesian Optimization:
      Minimize: rib weight (g)
      Subject to: Safety Factor >= target_sf, Max Displacement <= max_disp_limit_mm
    """

    def __init__(self, evaluator: FastRibFEAEvaluator, cfg: TrussOptConfig):
        self.evaluator = evaluator
        self.cfg = cfg
        self.rng = np.random.default_rng(cfg.seed)
        self.base_params = evaluator.get_baseline_truss_params()

        # Build normalized [0, 1]^D variable specification
        # [angle, beam, margin_outer, margin_spar, fillet, (front_n, rear_n), (scale_f, scale_r)]
        self.var_names: List[str] = [
            "base_truss_angle",
            "beam_width",
            "margin_outer",
            "margin_spar",
            "truss_fillet",
        ]
        self.bounds: List[Tuple[float, float]] = [
            cfg.angle_bounds,
            cfg.beam_bounds,
            cfg.margin_outer_bounds,
            cfg.margin_spar_bounds,
            cfg.fillet_bounds,
        ]
        if cfg.optimize_n:
            self.var_names += ["truss_front_n", "truss_rear_n"]
            self.bounds += [
                (float(cfg.front_n_bounds[0]), float(cfg.front_n_bounds[1])),
                (float(cfg.rear_n_bounds[0]), float(cfg.rear_n_bounds[1])),
            ]
        if cfg.optimize_scales:
            self.var_names += ["scale_front_avg", "scale_rear_avg"]
            self.bounds += [cfg.scale_bounds, cfg.scale_bounds]

        self.dim = len(self.var_names)
        self.history: List[RibEvalResult] = []
        self.X_obs: List[np.ndarray] = []

    def _decode(self, u: np.ndarray) -> Dict[str, Any]:
        p = dict(self.base_params)
        vals = {}
        for i, name in enumerate(self.var_names):
            lo, hi = self.bounds[i]
            vals[name] = lo + float(np.clip(u[i], 0.0, 1.0)) * (hi - lo)

        p["base_truss_angle"] = round(vals["base_truss_angle"], 1)
        p["beam_width"] = round(vals["beam_width"], 1)
        p["margin_outer"] = round(vals["margin_outer"], 1)
        p["margin_spar"] = round(vals["margin_spar"], 1)
        p["truss_fillet"] = round(vals["truss_fillet"], 1)

        if self.cfg.optimize_n:
            nf = int(round(vals["truss_front_n"]))
            nr = int(round(vals["truss_rear_n"]))
            p["truss_front_n"] = nf
            p["truss_rear_n"] = nr
        else:
            nf = int(p["truss_front_n"])
            nr = int(p["truss_rear_n"])

        if self.cfg.optimize_scales:
            sf = round(vals["scale_front_avg"], 2)
            sr = round(vals["scale_rear_avg"], 2)
            p["truss_scale_front"] = ",".join([f"{sf:.2f}"] * max(1, nf))
            p["truss_scale_rear"] = ",".join([f"{sr:.2f}"] * max(1, nr))
        return p

    def _encode_baseline(self) -> np.ndarray:
        u = np.full(self.dim, 0.5, dtype=float)
        bp = self.base_params
        for i, name in enumerate(self.var_names):
            lo, hi = self.bounds[i]
            if name in bp and isinstance(bp[name], (int, float)):
                u[i] = np.clip((float(bp[name]) - lo) / max(hi - lo, 1e-6), 0.0, 1.0)
            elif name == "scale_front_avg":
                s_raw = str(bp.get("truss_scale_front") or "")
                nums = [float(x) for x in s_raw.split(",") if x.strip()] if s_raw else [1.0]
                u[i] = np.clip((float(np.mean(nums)) - lo) / max(hi - lo, 1e-6), 0.0, 1.0)
            elif name == "scale_rear_avg":
                s_raw = str(bp.get("truss_scale_rear") or "")
                nums = [float(x) for x in s_raw.split(",") if x.strip()] if s_raw else [1.0]
                u[i] = np.clip((float(np.mean(nums)) - lo) / max(hi - lo, 1e-6), 0.0, 1.0)
        return u

    def _latin_hypercube(self, n: int) -> np.ndarray:
        pts = np.zeros((n, self.dim), dtype=float)
        for d in range(self.dim):
            perm = self.rng.permutation(n)
            pts[:, d] = (perm + self.rng.uniform(0.0, 1.0, size=n)) / n
        return pts

    def _select_next_candidate(self) -> np.ndarray:
        X = np.vstack(self.X_obs)
        valid_idx = [i for i, r in enumerate(self.history) if r.ok]
        if len(valid_idx) < 4:
            return self.rng.uniform(0.0, 1.0, size=self.dim)

        Xv = X[valid_idx]
        y_w = np.array([self.history[i].weight_g for i in valid_idx], dtype=float)
        y_lvm = np.log(np.maximum([self.history[i].max_vm_mpa for i in valid_idx], 1e-6))
        y_ld = np.log(np.maximum([self.history[i].max_disp_mm for i in valid_idx], 1e-4))

        gp_w = GaussianProcessSurrogate()
        gp_vm = GaussianProcessSurrogate()
        gp_d = GaussianProcessSurrogate()
        gp_w.fit(Xv, y_w)
        gp_vm.fit(Xv, y_lvm)
        gp_d.fit(Xv, y_ld)

        # Sample candidate pool (global random + local perturbations around best feasible)
        n_global = 1800
        n_local = 600
        cand_global = self.rng.uniform(0.0, 1.0, size=(n_global, self.dim))

        feas_idx = [i for i in valid_idx if self.history[i].feasible]
        if feas_idx:
            best_i = min(feas_idx, key=lambda i: self.history[i].weight_g)
            f_best = self.history[best_i].weight_g
            center = X[best_i]
        else:
            best_i = min(valid_idx, key=lambda i: self.history[i].max_vm_mpa)
            f_best = float(np.min(y_w))
            center = X[best_i]

        cand_local = np.clip(center[None, :] + self.rng.normal(0.0, 0.10, size=(n_local, self.dim)), 0.0, 1.0)
        cands = np.vstack([cand_global, cand_local])

        mu_w, std_w = gp_w.predict(cands)
        mu_vm, std_vm = gp_vm.predict(cands)
        mu_d, std_d = gp_d.predict(cands)

        # Expected Improvement for minimization of weight
        imp = f_best - mu_w - 0.01 * np.std(y_w)
        z = imp / np.maximum(std_w, 1e-9)
        ei = np.maximum(0.0, imp * norm.cdf(z) + std_w * norm.pdf(z))

        # Probability of feasibility: max_vm_mpa <= allow_stress_mpa and disp <= max_disp_limit
        p_vm = norm.cdf((math.log(max(self.cfg.allow_stress_mpa, 1e-6)) - mu_vm) / np.maximum(std_vm, 1e-9))
        p_disp = norm.cdf((math.log(max(self.cfg.max_disp_limit_mm, 1e-4)) - mu_d) / np.maximum(std_d, 1e-9))
        p_feas = p_vm * p_disp

        if feas_idx:
            acq = ei * p_feas
        else:
            # If no feasible point found yet, maximize probability of feasibility
            acq = p_feas + 1e-3 * ei

        # Avoid duplicate evaluations
        d_min = np.min(np.linalg.norm(cands[:, None, :] - X[None, :, :], axis=2), axis=1)
        acq = np.where(d_min < 0.015, -1.0, acq)
        return cands[int(np.argmax(acq))]

    def run(
        self,
        callback: Optional[Callable[[int, int, RibEvalResult, Optional[RibEvalResult]], None]] = None,
    ) -> Tuple[RibEvalResult, RibEvalResult, List[RibEvalResult]]:
        """Run full optimization and return (baseline, best_result, history)."""
        n_total = max(self.cfg.n_trials, 4)
        n_lhs = max(2, min(self.cfg.n_init, n_total - 1))

        # Trial 0: exact baseline
        u0 = self._encode_baseline()
        base_res = self.evaluator.evaluate(self.base_params, keep_mesh=True)
        self.X_obs.append(u0)
        self.history.append(base_res)
        best: Optional[RibEvalResult] = base_res if base_res.feasible else None
        if callback:
            callback(0, n_total, base_res, best)

        # Phase 1: Latin Hypercube exploration
        lhs_pts = self._latin_hypercube(n_lhs)
        for k in range(n_lhs):
            t_idx = k + 1
            if t_idx >= n_total:
                break
            u = lhs_pts[k]
            res = self.evaluator.evaluate(self._decode(u), keep_mesh=False)
            self.X_obs.append(u)
            self.history.append(res)
            if res.feasible and (best is None or res.weight_g < best.weight_g):
                best = res
            if callback:
                callback(t_idx, n_total, res, best)

        # Phase 2: Constrained GP-BO (cEI)
        for t_idx in range(len(self.history), n_total):
            u = self._select_next_candidate()
            res = self.evaluator.evaluate(self._decode(u), keep_mesh=False)
            self.X_obs.append(u)
            self.history.append(res)
            if res.feasible and (best is None or res.weight_g < best.weight_g):
                best = res
            if callback:
                callback(t_idx, n_total, res, best)

        # Re-evaluate winner with full mesh kept for plotting
        if best is None:
            valid = [r for r in self.history if r.ok]
            best = min(valid, key=lambda r: r.max_vm_mpa) if valid else base_res
        best_full = self.evaluator.evaluate(best.params, keep_mesh=True)
        return base_res, best_full, self.history


# =====================================================================
# 5. JSON Export Helper (preserves all 400+ project keys)
# =====================================================================

def save_optimized_project_json(
    src_json_path: str, dst_json_path: str, opt_truss_params: Dict[str, Any]
) -> None:
    """Write optimized truss parameters into a copy of the original project JSON."""
    with open(src_json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    def _update_recursive(obj: Any) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k in opt_truss_params and not isinstance(v, dict):
                    # Preserve string formatting used by PySide6 / C++ ParamStore
                    val = opt_truss_params[k]
                    obj[k] = str(val) if isinstance(v, str) else val
                elif isinstance(v, dict):
                    _update_recursive(v)

    _update_recursive(data)
    with open(dst_json_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=4)
