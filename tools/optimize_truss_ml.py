#!/usr/bin/env python3
"""
CLI Tool: Machine-Learning (Constrained Bayesian Optimization) Rib Truss Optimizer

Example:
  python3 tools/optimize_truss_ml.py preset/27_1.json --trials 40 --load-g 2.5 --allow-stress 0.30 \
      --out preset/27_1_truss_opt.json --plot truss_opt_report.png --csv truss_opt_history.csv
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
import time
from typing import List, Optional

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.tri as mtri
import numpy as np

# Allow running directly from repo root or tools/
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from core.truss_ml_optimizer import (
    CalculixRibFEAEvaluator,
    ConstrainedBayesianTrussOptimizer,
    FastRibFEAEvaluator,
    RibEvalResult,
    TrussOptConfig,
    save_optimized_project_json,
)


def save_history_csv(filepath: str, history: List[RibEvalResult]) -> None:
    keys = [
        "trial", "feasible", "weight_g", "cutout_pct", "max_vm_mpa",
        "safety_factor", "max_disp_mm", "n_truss_holes", "eval_ms",
        "base_truss_angle", "beam_width", "margin_outer", "margin_spar",
        "truss_fillet", "truss_front_n", "truss_rear_n",
        "truss_scale_front", "truss_scale_rear",
    ]
    with open(filepath, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(keys)
        for i, r in enumerate(history):
            p = r.params
            w.writerow([
                i, int(r.feasible), f"{r.weight_g:.3f}", f"{r.cutout_pct:.2f}",
                f"{r.max_vm_mpa:.5f}", f"{r.safety_factor:.3f}", f"{r.max_disp_mm:.4f}",
                r.n_truss_holes, f"{r.eval_ms:.1f}",
                p.get("base_truss_angle", ""), p.get("beam_width", ""),
                p.get("margin_outer", ""), p.get("margin_spar", ""),
                p.get("truss_fillet", ""), p.get("truss_front_n", ""),
                p.get("truss_rear_n", ""), p.get("truss_scale_front", ""),
                p.get("truss_scale_rear", ""),
            ])


def save_report_plot(
    filepath: str,
    base: RibEvalResult,
    best: RibEvalResult,
    history: List[RibEvalResult],
    cfg: TrussOptConfig,
) -> None:
    plt.rcParams["axes.unicode_minus"] = False
    fig, axes = plt.subplots(2, 2, figsize=(14, 8.5), dpi=140)
    fig.patch.set_facecolor("#0b0f19")

    vmax = max(base.max_vm_mpa, best.max_vm_mpa, 1e-4)

    def _draw_rib_fea(ax, res: RibEvalResult, title: str):
        ax.set_facecolor("#0f172a")
        if res.nodes is not None and res.tris is not None and res.elem_vm is not None:
            triang = mtri.Triangulation(res.nodes[:, 0], res.nodes[:, 1], res.tris)
            tpc = ax.tripcolor(
                triang, facecolors=res.elem_vm, cmap="turbo",
                vmin=0.0, vmax=vmax, shading="flat",
            )
            cb = fig.colorbar(tpc, ax=ax, fraction=0.035, pad=0.02)
            cb.set_label("Von Mises (MPa)", color="#cbd5e1", fontsize=8)
            cb.ax.yaxis.set_tick_params(color="#cbd5e1", labelcolor="#cbd5e1", labelsize=7)
        if res.rib_mod is not None and len(res.rib_mod) >= 3:
            pts = np.vstack([res.rib_mod, res.rib_mod[0]])
            ax.plot(pts[:, 0], pts[:, 1], color="#e2e8f0", lw=1.0, alpha=0.85)
        for h in res.truss_holes:
            hp = np.vstack([h, h[0]])
            ax.plot(hp[:, 0], hp[:, 1], color="#38bdf8", lw=0.9, alpha=0.9)
        ax.set_aspect("equal", adjustable="box")
        ax.set_title(title, color="#f8fafc", fontsize=10, fontweight="bold")
        ax.tick_params(colors="#94a3b8", labelsize=8)
        for sp in ax.spines.values():
            sp.set_color("#334155")

    _draw_rib_fea(
        axes[0, 0], base,
        f"Baseline ({cfg.load_factor_g:g}G)  |  W={base.weight_g:.2f} g, Cut={base.cutout_pct:.1f}%, VM={base.max_vm_mpa:.3f}/{cfg.allow_stress_mpa:.3f} MPa",
    )
    dw = best.weight_g - base.weight_g
    dw_pct = (dw / base.weight_g * 100.0) if base.weight_g > 1e-6 else 0.0
    _draw_rib_fea(
        axes[0, 1], best,
        f"ML Optimized ({dw:+.2f} g / {dw_pct:+.1f}%)  |  W={best.weight_g:.2f} g, Cut={best.cutout_pct:.1f}%, VM={best.max_vm_mpa:.3f} MPa",
    )

    # Bottom-left: Convergence curve
    ax_c = axes[1, 0]
    ax_c.set_facecolor("#0f172a")
    trials = np.arange(len(history))
    feas_w = [r.weight_g if r.feasible else np.nan for r in history]
    infeas_w = [r.weight_g if (r.ok and not r.feasible) else np.nan for r in history]
    best_so_far = []
    cur_best = np.inf
    for r in history:
        if r.feasible and r.weight_g < cur_best:
            cur_best = r.weight_g
        best_so_far.append(cur_best if np.isfinite(cur_best) else np.nan)

    ax_c.scatter(trials, infeas_w, color="#ef4444", alpha=0.45, s=22, label="Infeasible (SF/Disp)")
    ax_c.scatter(trials, feas_w, color="#38bdf8", alpha=0.85, s=28, label="Feasible")
    ax_c.plot(trials, best_so_far, color="#22c55e", lw=2.2, label="Best Feasible Weight")
    ax_c.axhline(base.weight_g, color="#fbbf24", ls="--", lw=1.1, label="Baseline Weight")
    ax_c.set_xlabel("Trial #", color="#cbd5e1", fontsize=9)
    ax_c.set_ylabel("Rib Weight (g)", color="#cbd5e1", fontsize=9)
    ax_c.set_title("GP-BO Convergence (Constrained Expected Improvement)", color="#f8fafc", fontsize=10, fontweight="bold")
    ax_c.grid(True, color="#1e293b", lw=0.8)
    ax_c.legend(facecolor="#111827", edgecolor="#334155", labelcolor="#e2e8f0", fontsize=8)
    ax_c.tick_params(colors="#94a3b8", labelsize=8)
    for sp in ax_c.spines.values():
        sp.set_color("#334155")

    # Bottom-right: Weight vs Max Von Mises Stress Pareto scatter
    ax_p = axes[1, 1]
    ax_p.set_facecolor("#0f172a")
    valid = [(i, r) for i, r in enumerate(history) if r.ok]
    xs = [r.weight_g for _, r in valid]
    ys = [r.max_vm_mpa for _, r in valid]
    cs = [i for i, _ in valid]
    sc = ax_p.scatter(xs, ys, c=cs, cmap="viridis", s=34, alpha=0.88, edgecolors="#0f172a", linewidths=0.4)
    cb2 = fig.colorbar(sc, ax=ax_p, fraction=0.035, pad=0.02)
    cb2.set_label("Trial #", color="#cbd5e1", fontsize=8)
    cb2.ax.yaxis.set_tick_params(color="#cbd5e1", labelcolor="#cbd5e1", labelsize=7)
    ax_p.axhline(cfg.allow_stress_mpa, color="#ef4444", ls="--", lw=1.4, label=f"Limit Stress = {cfg.allow_stress_mpa:.3f} MPa")
    ax_p.scatter([base.weight_g], [base.max_vm_mpa], color="#fbbf24", marker="s", s=85, zorder=5, label="Baseline")
    ax_p.scatter([best.weight_g], [best.max_vm_mpa], color="#22c55e", marker="*", s=180, zorder=6, label="Optimized Best")
    ax_p.set_xlabel("Rib Weight (g)  [lower is better]", color="#cbd5e1", fontsize=9)
    ax_p.set_ylabel("Max Von Mises Stress (MPa)  [<= Limit]", color="#cbd5e1", fontsize=9)
    ax_p.set_title(f"Design Trade-off at {cfg.load_factor_g:g}G: Weight vs Max Stress", color="#f8fafc", fontsize=10, fontweight="bold")
    ax_p.grid(True, color="#1e293b", lw=0.8)
    ax_p.legend(facecolor="#111827", edgecolor="#334155", labelcolor="#e2e8f0", fontsize=8)
    ax_p.tick_params(colors="#94a3b8", labelsize=8)
    for sp in ax_p.spines.values():
        sp.set_color("#334155")

    plt.tight_layout()
    plt.savefig(filepath, facecolor=fig.get_facecolor(), dpi=140)
    plt.close(fig)


def main() -> int:
    ap = argparse.ArgumentParser(
        description="ML (Gaussian Process Bayesian Optimization) Rib Truss Optimizer (Python Stable)"
    )
    ap.add_argument("json_path", help="Input project JSON path (e.g., preset/27_1.json)")
    ap.add_argument("--trials", type=int, default=40, help="Total BO trials including baseline (default: 40)")
    ap.add_argument("--init", type=int, default=12, help="Initial Latin Hypercube samples (default: 12)")
    ap.add_argument("--stations", type=str, default="1", help="Comma-separated rib indices to evaluate (e.g. '1' or '1,8,15')")
    ap.add_argument("--solver", type=str, choices=("fast", "ccx", "hybrid"), default="fast",
                    help="FEA solver: 'fast' (SciPy CST), 'ccx' (CalculiX+Gmsh), 'hybrid' (fast BO + ccx verification)")
    ap.add_argument("--fea-preset", type=str, default="", help="Optional FEA preset JSON (e.g. preset/fea_preset.json)")
    ap.add_argument("--ccx-mesh-size", type=float, default=6.0, help="Gmsh mesh size for CalculiX in mm (default: 6.0)")
    ap.add_argument("--ccx-plank", action="store_true", help="Include Plank in CalculiX model")
    ap.add_argument("--ccx-stringer", action="store_true", help="Include Stringer springs in CalculiX model")
    ap.add_argument("--ccx-ribcap", action="store_true", help="Include Rib Cap trusses in CalculiX model")
    ap.add_argument("--ccx-adhesive", action="store_true", help="Include Adhesive springs in CalculiX model")
    ap.add_argument("--verify-top", type=int, default=3, help="Top-K feasible candidates to verify with ccx in hybrid mode (default: 3)")
    ap.add_argument("--load-g", type=float, default=2.0, help="Design Load Factor in G (default: 2.0)")
    ap.add_argument("--allow-stress", type=float, default=0.30, help="Limit / allowable Von Mises stress in MPa (default: 0.30)")
    ap.add_argument("--max-disp", type=float, default=1e6, help="Optional max displacement limit in mm (default: unconstrained)")
    ap.add_argument("--velocity", type=float, default=None, help="Override design airspeed in m/s")
    ap.add_argument("--aoa", type=float, default=None, help="Override AoA in deg")
    ap.add_argument("--mesh-size", type=float, default=10.0, help="2D FEA mesh size in mm (default: 10.0)")
    ap.add_argument("--min-beam", type=float, default=9.0, help="Min truss beam width in mm (default: 9.0)")
    ap.add_argument("--min-margin", type=float, default=9.0, help="Min outer/spar margin in mm (default: 9.0)")
    ap.add_argument("--keep-n", action="store_true", help="Keep truss_front_n / truss_rear_n fixed")
    ap.add_argument("--no-scales", action="store_true", help="Do not optimize truss_scale_front / rear")
    ap.add_argument("--seed", type=int, default=42, help="Random seed (default: 42)")
    ap.add_argument("--out", type=str, default="", help="Output optimized project JSON path")
    ap.add_argument("--csv", type=str, default="", help="Output trial history CSV path")
    ap.add_argument("--plot", type=str, default="", help="Output 4-panel PNG report path")
    args = ap.parse_args()

    stations = [int(s.strip()) for s in args.stations.split(",") if s.strip()]
    # Optional FEA preset overrides (material E, nu, allow_stress, plank/str/rc/adh flags)
    fp = {}
    if args.fea_preset and os.path.exists(args.fea_preset):
        import json
        with open(args.fea_preset, "r", encoding="utf-8") as f:
            fp = json.load(f)

    cfg = TrussOptConfig(
        velocity_ms=args.velocity,
        aoa_deg=args.aoa,
        load_factor_g=args.load_g,
        e_foam_mpa=float(fp.get("E", 25.0)),
        nu_foam=float(fp.get("nu", 0.30)),
        allow_stress_mpa=args.allow_stress,
        mesh_size_mm=args.mesh_size,
        solver=args.solver,
        ccx_mesh_size_mm=args.ccx_mesh_size,
        ccx_plank=bool(args.ccx_plank or fp.get("plank_enabled", False)),
        ccx_plank_e_mpa=float(fp.get("plank_E", 15.0)),
        ccx_stringer=bool(args.ccx_stringer or fp.get("str_enabled", False)),
        ccx_stringer_e_mpa=float(fp.get("str_E", 10000.0)),
        ccx_ribcap=bool(args.ccx_ribcap or fp.get("rc_enabled", False)),
        ccx_ribcap_e_mpa=float(fp.get("rc_E", 100000.0)),
        ccx_adhesive=bool(args.ccx_adhesive or fp.get("adh_enabled", False)),
        ccx_adhesive_e_mpa=float(fp.get("adh_E", 5.0)),
        ccx_adhesive_thick_mm=float(fp.get("adh_thick", 1.0)),
        verify_top_k=args.verify_top,
        max_disp_limit_mm=args.max_disp,
        beam_bounds=(args.min_beam, 24.0),
        margin_outer_bounds=(args.min_margin, 22.0),
        margin_spar_bounds=(args.min_margin, 22.0),
        optimize_n=not args.keep_n,
        optimize_scales=not args.no_scales,
        n_trials=args.trials,
        n_init=args.init,
        seed=args.seed,
    )

    solver_desc = {
        "fast": "SciPy 2D CST FEA",
        "ccx": f"CalculiX (ccx + Gmsh {cfg.ccx_mesh_size_mm:g}mm)",
        "hybrid": f"Hybrid (Fast GP-BO -> CalculiX {cfg.ccx_mesh_size_mm:g}mm Top-{cfg.verify_top_k} Verify)",
    }[cfg.solver]

    print("=" * 78)
    print(f" WingGenerator ML Truss Optimizer ({solver_desc})")
    print(f" Project : {args.json_path} | Stations: {stations} | Trials: {cfg.n_trials} (LHS={cfg.n_init})")
    print(f" Target  : Minimize Rib Weight  s.t.  Load={cfg.load_factor_g:g}G, VM <= {cfg.allow_stress_mpa:.3f} MPa, Disp <= {cfg.max_disp_limit_mm:.2f} mm")
    if cfg.solver in ("ccx", "hybrid"):
        print(f" CalculiX: E={cfg.e_foam_mpa:g}MPa, Plank={cfg.ccx_plank}, Str={cfg.ccx_stringer}, RC={cfg.ccx_ribcap}, Adh={cfg.ccx_adhesive}")
    print("=" * 78)

    t_start = time.perf_counter()
    if cfg.solver == "ccx":
        evaluator = CalculixRibFEAEvaluator(args.json_path, cfg, station_indices=stations)
    else:
        evaluator = FastRibFEAEvaluator(args.json_path, cfg, station_indices=stations)
    opt = ConstrainedBayesianTrussOptimizer(evaluator, cfg)

    def _cb(idx: int, total: int, r: RibEvalResult, best: Optional[RibEvalResult]):
        phase = "BASE" if idx == 0 else ("LHS " if idx <= cfg.n_init else "GPBO")
        tag = "OK  " if r.feasible else "NG  "
        best_s = f"{best.weight_g:.2f}g" if best is not None else "---"
        ratio_pct = (r.max_vm_mpa / cfg.allow_stress_mpa * 100.0) if cfg.allow_stress_mpa > 1e-9 else 0.0
        p = r.params
        print(
            f"[{idx:02d}/{total-1:02d} {phase}] {tag} "
            f"W={r.weight_g:6.2f}g (Cut={r.cutout_pct:4.1f}%) | "
            f"VM={r.max_vm_mpa:.4f}MPa ({ratio_pct:5.1f}%) Disp={r.max_disp_mm:4.2f}mm | "
            f"ang={p['base_truss_angle']:4.1f} bw={p['beam_width']:4.1f} "
            f"mo={p['margin_outer']:4.1f} ms={p['margin_spar']:4.1f} "
            f"n=({p['truss_front_n']},{p['truss_rear_n']}) | Best={best_s} ({r.eval_ms:.0f}ms)"
        )

    base, best, history = opt.run(callback=_cb)

    # Hybrid mode: verify Baseline + Top-K feasible fast candidates with CalculiX (ccx)
    if cfg.solver == "hybrid":
        print("\n" + "-" * 78)
        print(f" [HYBRID VERIFICATION] Running CalculiX (ccx, mesh={cfg.ccx_mesh_size_mm:g}mm) on Baseline + Top-{cfg.verify_top_k}...")
        ccx_eval = CalculixRibFEAEvaluator(args.json_path, cfg, station_indices=stations)
        base_ccx = ccx_eval.evaluate(base.params, keep_mesh=True)
        print(
            f"   [CCX BASE] {'OK  ' if base_ccx.feasible else 'NG  '} "
            f"W={base_ccx.weight_g:6.2f}g | VM={base_ccx.max_vm_mpa:.4f}MPa "
            f"({base_ccx.max_vm_mpa/cfg.allow_stress_mpa*100:.1f}%) Disp={base_ccx.max_disp_mm:.2f}mm ({base_ccx.eval_ms:.0f}ms)"
        )
        feas_cands = sorted([r for r in history if r.feasible], key=lambda r: r.weight_g)
        other_cands = sorted([r for r in history if r.ok and not r.feasible], key=lambda r: r.weight_g)
        ranked_cands = feas_cands + other_cands

        verified_best: Optional[RibEvalResult] = base_ccx if base_ccx.feasible else None
        found_improved_ok = False
        seen_keys = {tuple(sorted(base.params.items()))}
        k_done = 0
        max_ccx_checks = max(cfg.verify_top_k, 20)
        for cand in ranked_cands:
            if base_ccx.feasible and cand.weight_g >= base_ccx.weight_g - 1e-4:
                continue
            key = tuple(sorted(cand.params.items()))
            if key in seen_keys:
                continue
            seen_keys.add(key)
            k_done += 1
            ccx_r = ccx_eval.evaluate(cand.params, keep_mesh=True)
            print(
                f"   [CCX #{k_done:02d} ] {'OK  ' if ccx_r.feasible else 'NG  '} "
                f"W={ccx_r.weight_g:6.2f}g | VM={ccx_r.max_vm_mpa:.4f}MPa "
                f"({ccx_r.max_vm_mpa/cfg.allow_stress_mpa*100:.1f}%) Disp={ccx_r.max_disp_mm:.2f}mm ({ccx_r.eval_ms:.0f}ms)"
            )
            if ccx_r.feasible:
                if verified_best is None or ccx_r.weight_g < verified_best.weight_g:
                    verified_best = ccx_r
                if (not base_ccx.feasible) or (ccx_r.weight_g < base_ccx.weight_g - 1e-4):
                    found_improved_ok = True
            if found_improved_ok and k_done >= max(1, cfg.verify_top_k):
                break
            if k_done >= max_ccx_checks:
                print(f"   ※ 上限 {max_ccx_checks} 件まで CCX 検証を実行しました。")
                break
        base = base_ccx
        if verified_best is not None:
            best = verified_best

    elapsed = time.perf_counter() - t_start

    dw = best.weight_g - base.weight_g
    dw_pct = (dw / base.weight_g * 100.0) if base.weight_g > 1e-6 else 0.0
    n_feas = sum(1 for r in history if r.feasible)
    base_ratio = base.max_vm_mpa / cfg.allow_stress_mpa * 100.0
    best_ratio = best.max_vm_mpa / cfg.allow_stress_mpa * 100.0

    print("\n" + "=" * 78)
    print(f" Optimization Complete in {elapsed:.1f}s  ({n_feas}/{len(history)} feasible trials at {cfg.load_factor_g:g}G)")
    print("-" * 78)
    print(f" {'Metric':<22} {'Baseline':>14} {'Optimized':>14} {'Delta':>14}")
    print("-" * 78)
    print(f" {'Rib Weight (g)':<22} {base.weight_g:>14.2f} {best.weight_g:>14.2f} {dw:>+8.2f} ({dw_pct:+.1f}%)")
    print(f" {'Cutout Ratio (%)':<22} {base.cutout_pct:>14.1f} {best.cutout_pct:>14.1f} {best.cutout_pct - base.cutout_pct:>+14.1f}")
    print(f" {'Max Von Mises (MPa)':<22} {base.max_vm_mpa:>14.4f} {best.max_vm_mpa:>14.4f} {best.max_vm_mpa - base.max_vm_mpa:>+14.4f}")
    print(f" {'Stress / Limit (%)':<22} {base_ratio:>13.1f}% {best_ratio:>13.1f}% {best_ratio - base_ratio:>+13.1f}%")
    print(f" {'Max Disp (mm)':<22} {base.max_disp_mm:>14.3f} {best.max_disp_mm:>14.3f} {best.max_disp_mm - base.max_disp_mm:>+14.3f}")
    print("-" * 78)
    print(" Optimized Truss Parameters:")
    for k in (
        "base_truss_angle", "beam_width", "margin_outer", "margin_spar",
        "truss_fillet", "truss_front_n", "truss_rear_n",
        "truss_scale_front", "truss_scale_rear",
    ):
        print(f"   {k:<20}: {base.params.get(k)}  ->  {best.params.get(k)}")
    print("=" * 78)

    if args.out:
        save_optimized_project_json(args.json_path, args.out, best.params)
        print(f" Saved optimized JSON : {args.out}")
    if args.csv:
        save_history_csv(args.csv, history)
        print(f" Saved history CSV    : {args.csv}")
    if args.plot:
        save_report_plot(args.plot, base, best, history, cfg)
        print(f" Saved report PNG     : {args.plot}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
