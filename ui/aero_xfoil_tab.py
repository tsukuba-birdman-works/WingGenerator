"""
Interactive Aerodynamic & XFOIL Boundary-Layer Visualization Tab for PySideFEAWindow.
Displays:
  1. Pressure Coefficient Cp(x/c) with laminar-turbulent transition markers (Xtr_top, Xtr_bot)
  2. Airfoil Geometry with exact laminar/turbulent regions and transition points
  3. Skin Friction Coefficient Cf(x/c) with separation threshold (Cf = 0)
  4. Boundary-Layer Shape Factor H / Displacement Thickness delta* / Momentum Thickness theta / Ue/Vinf / Pressure p(Pa)
"""

from __future__ import annotations

import csv
from typing import Any, Callable, Dict, Optional

import matplotlib as mpl
import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure

# Configure CJK-capable sans-serif fallback so Japanese plot labels render cleanly
_cjk_fonts = [
    "Noto Sans CJK JP",
    "IPAGothic",
    "IPAexGothic",
    "TakaoGothic",
    "VL Gothic",
    "Yu Gothic",
    "Meiryo",
    "Hiragino Sans",
    "DejaVu Sans",
]
_cur_sans = list(mpl.rcParams.get("font.sans-serif", []))
mpl.rcParams["font.sans-serif"] = _cjk_fonts + [f for f in _cur_sans if f not in _cjk_fonts]
mpl.rcParams["axes.unicode_minus"] = False
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ui.theme import get_theme_manager, get_theme_palette, set_button_cta, set_widget_role


class AeroXfoilTabWidget(QWidget):
    """Tabbed aerodynamic & XFOIL boundary-layer inspector inside PySideFEAWindow."""

    def __init__(self, on_recompute: Optional[Callable[[], None]] = None, parent=None):
        super().__init__(parent)
        self._on_recompute = on_recompute
        self._aero_out: Optional[Dict[str, Any]] = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)

        # Top control bar
        h_top = QHBoxLayout()
        h_top.setSpacing(8)

        self.btn_recompute = QPushButton("XFOIL / 空力データ計算")
        set_button_cta(self.btn_recompute, "blue")
        self.btn_recompute.setMinimumHeight(26)
        self.btn_recompute.clicked.connect(self._trigger_recompute)
        h_top.addWidget(self.btn_recompute)

        h_top.addWidget(QLabel("右下グラフ:"))
        self.combo_bl_plot = QComboBox()
        self.combo_bl_plot.addItems([
            "形状係数 H & 排除厚 δ*",
            "物理圧力 p(x/c) [Pa]",
            "運動量厚 θ(x/c)",
            "外縁速度 Ue/Vinf",
        ])
        self.combo_bl_plot.currentIndexChanged.connect(self._redraw)
        h_top.addWidget(self.combo_bl_plot)

        self.btn_export_csv = QPushButton("XFOIL データ CSV 保存...")
        self.btn_export_csv.setProperty("compact", "true")
        self.btn_export_csv.setEnabled(False)
        self.btn_export_csv.clicked.connect(self._export_csv)
        h_top.addWidget(self.btn_export_csv)

        h_top.addStretch(1)
        lay.addLayout(h_top)

        # KPI summary strip
        self.lbl_kpi = QLabel(
            "「XFOIL / 空力データ計算」または FEA の「Run Analysis」を実行すると、Cp 分布・層流遷移点・境界層データが表示されます。"
        )
        self.lbl_kpi.setWordWrap(True)
        set_widget_role(self.lbl_kpi, "muted")
        lay.addWidget(self.lbl_kpi)

        # Matplotlib Figure (2x2 subplots) + Navigation Toolbar
        self.fig = Figure(figsize=(10.5, 6.2), dpi=100)
        self.canvas = FigureCanvasQTAgg(self.fig)
        self.toolbar = NavigationToolbar2QT(self.canvas, self)
        self.toolbar.setMaximumHeight(28)
        lay.addWidget(self.toolbar)
        lay.addWidget(self.canvas, stretch=1)

        get_theme_manager().theme_changed.connect(lambda _m: self._redraw())
        self._redraw()

    def _trigger_recompute(self):
        if callable(self._on_recompute):
            self._on_recompute()

    def set_aero_data(self, aero_out: Optional[Dict[str, Any]]):
        self._aero_out = aero_out
        self.btn_export_csv.setEnabled(aero_out is not None)
        self._update_kpi()
        self._redraw()

    def _update_kpi(self):
        if not self._aero_out:
            return
        m = self._aero_out.get("meta", {})
        xtr_t = m.get("xtr_top")
        xtr_b = m.get("xtr_bot")
        ld = m.get("l_over_d")
        xtr_t_s = f"{xtr_t * 100.0:.1f}% c" if isinstance(xtr_t, (int, float)) else "-"
        xtr_b_s = f"{xtr_b * 100.0:.1f}% c" if isinstance(xtr_b, (int, float)) else "-"
        ld_s = f"{ld:.1f}" if isinstance(ld, (int, float)) else "-"
        cdp_s = f"{m.get('cdp', 0.0):.5f}" if m.get("cd", 0.0) > 0 else "-"

        txt = (
            f"[{m.get('solver', '-')}]  AoA_eff={m.get('aoa_eff_deg', 0.0):.2f}°  |  "
            f"Re={m.get('reynolds', 0.0):,.0f}  |  "
            f"CL={m.get('cl', 0.0):.3f},  CD={m.get('cd', 0.0):.5f} (CDp={cdp_s}),  CM={m.get('cm', 0.0):.4f},  L/D={ld_s}\n"
            f"層流遷移点 (Transition):  上面 Xtr_top = {xtr_t_s}   |   下面 Xtr_bot = {xtr_b_s}   |   "
            f"翼区間揚力: 1G={m.get('lift_1g_N', 0.0):.2f} N, {m.get('load_factor_g', 1.0):g}G={m.get('lift_scaled_N', 0.0):.2f} N"
        )
        if m.get("warning"):
            set_widget_role(self.lbl_kpi, "warning")
            txt += f"   ({m['warning']})"
        else:
            set_widget_role(self.lbl_kpi, "accent")
        self.lbl_kpi.setStyleSheet("font-weight: bold;")
        self.lbl_kpi.setText(txt)

    def _redraw(self):
        th = get_theme_palette()
        bg = th["plot_outer_bg"]
        panel = th["plot_panel_bg"]
        bd = th["plot_panel_bd"]
        grid = th["plot_grid"]
        fg = th["text"]
        muted = th["muted"]
        col_u = th.get("plot_curve_u", "#38bdf8")
        col_l = th.get("plot_curve_l", "#fb923c")

        self.fig.clear()
        self.fig.patch.set_facecolor(bg)

        if not self._aero_out:
            ax = self.fig.add_subplot(111)
            ax.set_facecolor(panel)
            ax.text(
                0.5, 0.5,
                "「XFOIL / 空力データ計算」を押すと\nCp 分布・層流遷移点・表面摩擦 Cf・境界層 H / δ* が表示されます",
                ha="center", va="center", color=muted, fontsize=11, transform=ax.transAxes,
            )
            ax.set_xticks([]); ax.set_yticks([])
            for sp in ax.spines.values():
                sp.set_color(bd)
            self.canvas.draw_idle()
            return

        cp_res = self._aero_out["cp_result"]
        lift_dist = self._aero_out["lift_dist"]
        m = self._aero_out["meta"]
        bl = self._aero_out.get("bl_data") or getattr(cp_res, "bl_data", None)

        xtr_t = m.get("xtr_top")
        xtr_b = m.get("xtr_bot")
        xc = np.asarray(cp_res.x_c, dtype=float)
        cp_u = np.asarray(cp_res.cp_upper, dtype=float)
        cp_l = np.asarray(cp_res.cp_lower, dtype=float)

        axes = self.fig.subplots(2, 2)
        for ax in axes.ravel():
            ax.set_facecolor(panel)
            ax.grid(True, color=grid, lw=0.75)
            ax.tick_params(colors=muted, labelsize=8)
            for sp in ax.spines.values():
                sp.set_color(bd)

        # ------------------------------------------------------------
        # 1. Top-Left: Cp(x/c) + Transition Markers
        # ------------------------------------------------------------
        ax_cp = axes[0, 0]
        ax_cp.plot(xc, cp_u, color=col_u, lw=2.0, label="Upper Cp")
        ax_cp.plot(xc, cp_l, color=col_l, lw=2.0, label="Lower Cp")
        ax_cp.axhline(0.0, color=muted, lw=0.8, ls=":")
        if isinstance(xtr_t, (int, float)) and 0.0 <= xtr_t <= 1.0:
            ax_cp.axvline(xtr_t, color=col_u, ls="--", lw=1.3, alpha=0.85, label=f"Xtr_top={xtr_t:.3f}")
        if isinstance(xtr_b, (int, float)) and 0.0 <= xtr_b <= 1.0:
            ax_cp.axvline(xtr_b, color=col_l, ls="--", lw=1.3, alpha=0.85, label=f"Xtr_bot={xtr_b:.3f}")
        ax_cp.invert_yaxis()
        ax_cp.set_xlim(0.0, 1.0)
        ax_cp.set_xlabel("x / c", color=fg, fontsize=8.5)
        ax_cp.set_ylabel("Cp  (up = suction)", color=fg, fontsize=8.5)
        ax_cp.set_title("Pressure Coefficient Cp(x/c) & Transition", color=fg, fontsize=9.5, fontweight="bold")
        ax_cp.legend(facecolor=panel, edgecolor=bd, labelcolor=fg, fontsize=7.5, loc="best")

        # ------------------------------------------------------------
        # 2. Top-Right: Airfoil Contour + Laminar/Turbulent Transition Points
        # ------------------------------------------------------------
        ax_foil = axes[0, 1]
        coords = np.asarray(cp_res.airfoil_coords, dtype=float)
        if len(coords) >= 6:
            i_le = int(np.argmin(coords[:, 0]))
            up_xy = coords[:i_le + 1][::-1]
            lo_xy = coords[i_le:]
            ax_foil.plot(up_xy[:, 0], up_xy[:, 1], color=col_u, lw=1.8, alpha=0.55)
            ax_foil.plot(lo_xy[:, 0], lo_xy[:, 1], color=col_l, lw=1.8, alpha=0.55)
            ax_foil.fill(coords[:, 0], coords[:, 1], color=col_u, alpha=0.10)

            # Highlight laminar region & draw transition markers on airfoil surface
            if isinstance(xtr_t, (int, float)) and 0.0 <= xtr_t <= 1.0:
                lam_u = up_xy[up_xy[:, 0] <= xtr_t]
                if len(lam_u) >= 2:
                    ax_foil.plot(lam_u[:, 0], lam_u[:, 1], color="#22c55e", lw=3.0, label="Laminar (層流)")
                yu_tr = float(np.interp(xtr_t, up_xy[:, 0], up_xy[:, 1]))
                ax_foil.scatter([xtr_t], [yu_tr], color="#38bdf8", edgecolor="#ffffff", s=65, zorder=6)
                tx_t = (xtr_t - 0.28) if xtr_t > 0.72 else (xtr_t + 0.05)
                ax_foil.annotate(
                    f"Xtr_top={xtr_t*100:.1f}%", xy=(xtr_t, yu_tr), xytext=(tx_t, min(0.155, yu_tr + 0.035)),
                    color=col_u, fontsize=8, fontweight="bold",
                    arrowprops=dict(arrowstyle="->", color=col_u, lw=1.1),
                )
            if isinstance(xtr_b, (int, float)) and 0.0 <= xtr_b <= 1.0:
                lam_l = lo_xy[lo_xy[:, 0] <= xtr_b]
                if len(lam_l) >= 2:
                    ax_foil.plot(lam_l[:, 0], lam_l[:, 1], color="#22c55e", lw=3.0)
                yl_tr = float(np.interp(xtr_b, lo_xy[:, 0], lo_xy[:, 1]))
                ax_foil.scatter([xtr_b], [yl_tr], color="#fb923c", edgecolor="#ffffff", s=65, zorder=6)
                tx_b = (xtr_b - 0.30) if xtr_b > 0.72 else (xtr_b + 0.05)
                ax_foil.annotate(
                    f"Xtr_bot={xtr_b*100:.1f}%", xy=(xtr_b, yl_tr), xytext=(tx_b, max(-0.115, yl_tr - 0.045)),
                    color=col_l, fontsize=8, fontweight="bold",
                    arrowprops=dict(arrowstyle="->", color=col_l, lw=1.1),
                )
        ax_foil.set_xlim(-0.04, 1.04)
        ax_foil.set_ylim(-0.14, 0.20)
        ax_foil.set_xlabel("x / c", color=fg, fontsize=8.5)
        ax_foil.set_ylabel("y / c", color=fg, fontsize=8.5)
        ax_foil.set_title("Airfoil Surface & Laminar-Turbulent Transition", color=fg, fontsize=9.5, fontweight="bold")
        if ax_foil.get_legend_handles_labels()[0]:
            ax_foil.legend(facecolor=panel, edgecolor=bd, labelcolor=fg, fontsize=7.5, loc="upper left", framealpha=0.85)

        # ------------------------------------------------------------
        # 3. Bottom-Left: Skin Friction Cf(x/c)
        # ------------------------------------------------------------
        ax_cf = axes[1, 0]
        if bl is not None and len(bl.get("x_u", [])) >= 3:
            ax_cf.plot(bl["x_u"], bl["cf_u"], color=col_u, lw=1.9, label="Upper Cf")
            ax_cf.plot(bl["x_l"], bl["cf_l"], color=col_l, lw=1.9, label="Lower Cf")
            ax_cf.axhline(0.0, color="#ef4444", lw=1.1, ls="--", label="Separation (Cf=0)")
            if isinstance(xtr_t, (int, float)) and 0.0 <= xtr_t <= 1.0:
                ax_cf.axvline(xtr_t, color=col_u, ls=":", lw=1.1, alpha=0.8)
            if isinstance(xtr_b, (int, float)) and 0.0 <= xtr_b <= 1.0:
                ax_cf.axvline(xtr_b, color=col_l, ls=":", lw=1.1, alpha=0.8)
            ax_cf.set_xlim(0.0, 1.0)
            ax_cf.set_xlabel("x / c", color=fg, fontsize=8.5)
            ax_cf.set_ylabel("Skin Friction Cf", color=fg, fontsize=8.5)
            ax_cf.set_title("Boundary-Layer Skin Friction Cf(x/c)", color=fg, fontsize=9.5, fontweight="bold")
            ax_cf.legend(facecolor=panel, edgecolor=bd, labelcolor=fg, fontsize=7.5, loc="best")
        else:
            ax_cf.text(
                0.5, 0.5,
                "表面摩擦係数 Cf は XFOIL 粘性解析時に表示されます\n(現在: 非粘性パネル法フォールバック)",
                ha="center", va="center", color=muted, fontsize=9, transform=ax_cf.transAxes,
            )
            ax_cf.set_title("Boundary-Layer Skin Friction Cf(x/c)", color=fg, fontsize=9.5, fontweight="bold")

        # ------------------------------------------------------------
        # 4. Bottom-Right: Selectable BL parameter or Physical Pressure p(Pa)
        # ------------------------------------------------------------
        ax_r = axes[1, 1]
        mode_idx = self.combo_bl_plot.currentIndex()
        if mode_idx == 1 or bl is None:
            pu = np.asarray(lift_dist["p_upper"], dtype=float)
            pl = np.asarray(lift_dist["p_lower"], dtype=float)
            ax_r.plot(xc, pu, color=col_u, lw=1.9, label="Upper p (Pa)")
            ax_r.plot(xc, pl, color=col_l, lw=1.9, label="Lower p (Pa)")
            ax_r.fill_between(xc, pu, pl, color=col_u, alpha=0.12, label="Net Δp")
            ax_r.axhline(0.0, color=muted, lw=0.8, ls=":")
            ax_r.set_xlim(0.0, 1.0)
            ax_r.set_xlabel("x / c", color=fg, fontsize=8.5)
            ax_r.set_ylabel("Pressure (Pa)", color=fg, fontsize=8.5)
            ax_r.set_title(f"Surface Pressure p(x/c) at {m.get('load_factor_g', 1.0):g}G", color=fg, fontsize=9.5, fontweight="bold")
            ax_r.legend(facecolor=panel, edgecolor=bd, labelcolor=fg, fontsize=7.5, loc="best")
        elif mode_idx == 0:
            ax_r.plot(bl["x_u"], bl["h_u"], color=col_u, lw=1.9, label="Upper H (形状係数)")
            ax_r.plot(bl["x_l"], bl["h_l"], color=col_l, lw=1.9, label="Lower H")
            ax_r.set_xlim(0.0, 1.0)
            ax_r.set_ylim(0.0, min(8.0, max(4.5, float(np.nanpercentile(np.concatenate([bl["h_u"], bl["h_l"]]), 98)) * 1.15)))
            ax_r.set_xlabel("x / c", color=fg, fontsize=8.5)
            ax_r.set_ylabel("Shape Factor H", color=fg, fontsize=8.5)
            ax_r2 = ax_r.twinx()
            ax_r2.plot(bl["x_u"], bl["dstar_u"] * 1e3, color=col_u, lw=1.2, ls="--", alpha=0.75, label="Upper δ* (x1e-3)")
            ax_r2.plot(bl["x_l"], bl["dstar_l"] * 1e3, color=col_l, lw=1.2, ls="--", alpha=0.75, label="Lower δ* (x1e-3)")
            ax_r2.set_ylabel("δ*/c (x1e-3)", color=muted, fontsize=8)
            ax_r2.tick_params(colors=muted, labelsize=7.5)
            ax_r.set_title("Shape Factor H & Displacement Thickness δ*", color=fg, fontsize=9.5, fontweight="bold")
            ax_r.legend(facecolor=panel, edgecolor=bd, labelcolor=fg, fontsize=7.5, loc="upper left")
            ax_r2.legend(facecolor=panel, edgecolor=bd, labelcolor=fg, fontsize=7.0, loc="upper right")
        elif mode_idx == 2:
            ax_r.plot(bl["x_u"], bl["theta_u"] * 1e3, color=col_u, lw=1.9, label="Upper θ/c (x1e-3)")
            ax_r.plot(bl["x_l"], bl["theta_l"] * 1e3, color=col_l, lw=1.9, label="Lower θ/c (x1e-3)")
            ax_r.set_xlim(0.0, 1.0)
            ax_r.set_xlabel("x / c", color=fg, fontsize=8.5)
            ax_r.set_ylabel("θ/c (x1e-3)", color=fg, fontsize=8.5)
            ax_r.set_title("Momentum Thickness θ(x/c)", color=fg, fontsize=9.5, fontweight="bold")
            ax_r.legend(facecolor=panel, edgecolor=bd, labelcolor=fg, fontsize=7.5, loc="best")
        else:
            ax_r.plot(bl["x_u"], bl["ue_u"], color=col_u, lw=1.9, label="Upper Ue/Vinf")
            ax_r.plot(bl["x_l"], bl["ue_l"], color=col_l, lw=1.9, label="Lower Ue/Vinf")
            ax_r.axhline(1.0, color=muted, lw=0.8, ls=":")
            ax_r.set_xlim(0.0, 1.0)
            ax_r.set_xlabel("x / c", color=fg, fontsize=8.5)
            ax_r.set_ylabel("Ue / Vinf", color=fg, fontsize=8.5)
            ax_r.set_title("Edge Velocity Ue/Vinf", color=fg, fontsize=9.5, fontweight="bold")
            ax_r.legend(facecolor=panel, edgecolor=bd, labelcolor=fg, fontsize=7.5, loc="best")

        self.fig.tight_layout(pad=1.0, h_pad=1.2, w_pad=1.1)
        self.canvas.draw_idle()

    def _export_csv(self):
        if not self._aero_out:
            return
        path, _ = QFileDialog.getSaveFileName(self, "XFOIL 空力・境界層データ CSV 保存", "xfoil_aero_data.csv", "CSV Files (*.csv)")
        if not path:
            return
        try:
            bl = self._aero_out.get("bl_data")
            cp_res = self._aero_out["cp_result"]
            with open(path, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if bl is not None:
                    w.writerow(["Surface", "x_c", "y_c", "Ue_Vinf", "Dstar_c", "Theta_c", "Cf", "H"])
                    for i in range(len(bl["x_u"])):
                        w.writerow(["Upper", bl["x_u"][i], bl["y_u"][i], bl["ue_u"][i], bl["dstar_u"][i], bl["theta_u"][i], bl["cf_u"][i], bl["h_u"][i]])
                    for i in range(len(bl["x_l"])):
                        w.writerow(["Lower", bl["x_l"][i], bl["y_l"][i], bl["ue_l"][i], bl["dstar_l"][i], bl["theta_l"][i], bl["cf_l"][i], bl["h_l"][i]])
                else:
                    w.writerow(["x_c", "Cp_upper", "Cp_lower"])
                    for x, cu, cl in zip(cp_res.x_c, cp_res.cp_upper, cp_res.cp_lower):
                        w.writerow([x, cu, cl])
            QMessageBox.information(self, "保存完了", f"空力・境界層データを保存しました:\n{path}")
        except Exception as exc:
            QMessageBox.critical(self, "保存エラー", str(exc))
