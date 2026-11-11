"""
PySide6 QPainter preview dialog for generated airfoil Cp and FEA pressure distributions.
"""

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
import numpy as np

from core.aero_engine import save_lift_distribution_csv
from ui.theme import get_theme_manager, get_theme_palette, set_widget_role


class AeroCpPlotWidget(QWidget):
    """Dual QPainter plot showing -Cp(x/c) and FEA pressure p_upper/p_lower (MPa)."""

    def __init__(self, aero_result: dict, parent=None):
        super().__init__(parent)
        self.setMinimumSize(700, 460)
        self.setMouseTracking(True)
        self.hover_xc = None

        cp = aero_result["cp_result"]
        ld = aero_result["lift_dist"]
        self.x_c = np.asarray(cp.x_c, dtype=float)
        self.cp_u = np.asarray(cp.cp_upper, dtype=float)
        self.cp_l = np.asarray(cp.cp_lower, dtype=float)
        self.p_u = np.asarray(ld["p_upper"], dtype=float)
        self.p_l = np.asarray(ld["p_lower"], dtype=float)

    def mouseMoveEvent(self, event):
        rect = self.rect()
        left, right = 68.0, float(rect.width() - 28)
        px = float(event.position().x())
        if left <= px <= right and right > left:
            self.hover_xc = float(np.clip((px - left) / (right - left), 0.0, 1.0))
        else:
            self.hover_xc = None
        self.update()

    def leaveEvent(self, event):
        self.hover_xc = None
        self.update()

    @staticmethod
    def _nice_range(vals_list, zero_anchor=True):
        v_min = min(float(np.min(v)) for v in vals_list)
        v_max = max(float(np.max(v)) for v in vals_list)
        if zero_anchor:
            v_min = min(v_min, 0.0)
            v_max = max(v_max, 0.0)
        span = max(v_max - v_min, 1e-9)
        pad = span * 0.12
        return v_min - pad, v_max + pad

    def _draw_panel(
        self,
        painter: QPainter,
        box: QRectF,
        title: str,
        y_label: str,
        x_vals: np.ndarray,
        series_a: np.ndarray,
        label_a: str,
        color_a: QColor,
        series_b: np.ndarray,
        label_b: str,
        color_b: QColor,
        fmt_str: str,
    ):
        # Panel background & border (theme-aware)
        pal = get_theme_palette()
        painter.setPen(QPen(QColor(pal["plot_panel_bd"]), 1.0))
        painter.setBrush(QColor(pal["plot_panel_bg"]))
        painter.drawRoundedRect(box, 6, 6)

        y_min, y_max = self._nice_range([series_a, series_b], zero_anchor=True)
        left, right = box.left(), box.right()
        top, bottom = box.top(), box.bottom()

        def to_pt(xc_val, y_val):
            px = left + xc_val * (right - left)
            t = (y_val - y_min) / max(y_max - y_min, 1e-12)
            py = bottom - t * (bottom - top)
            return QPointF(px, py)

        # Grid lines
        grid_pen = QPen(QColor(pal["plot_grid"]), 1.0, Qt.DotLine)
        font_axis = QFont("Sans", 9)
        painter.setFont(font_axis)

        for gx in [0.0, 0.25, 0.5, 0.75, 1.0]:
            x_px = left + gx * (right - left)
            painter.setPen(grid_pen)
            painter.drawLine(QPointF(x_px, top), QPointF(x_px, bottom))
            painter.setPen(QColor(pal["muted"]))
            painter.drawText(QRectF(x_px - 22, bottom + 3, 44, 16), Qt.AlignCenter, f"{gx:.2f}")

        n_y_ticks = 5
        for i in range(n_y_ticks + 1):
            yv = y_min + (y_max - y_min) * (i / n_y_ticks)
            y_px = to_pt(0.0, yv).y()
            painter.setPen(grid_pen)
            painter.drawLine(QPointF(left, y_px), QPointF(right, y_px))
            painter.setPen(QColor(pal["muted"]))
            painter.drawText(QRectF(4, y_px - 9, left - 10, 18), Qt.AlignRight | Qt.AlignVCenter, fmt_str.format(yv))

        # Zero line
        if y_min <= 0.0 <= y_max:
            y0 = to_pt(0.0, 0.0).y()
            painter.setPen(QPen(QColor(pal["plot_zero"]), 1.2, Qt.DashLine))
            painter.drawLine(QPointF(left, y0), QPointF(right, y0))

        # Curves
        painter.save()
        painter.setClipRect(box.adjusted(-1, -1, 1, 1))
        for vals, col in [(series_b, color_b), (series_a, color_a)]:
            path = QPainterPath()
            for idx, (xv, yv) in enumerate(zip(x_vals, vals)):
                pt = to_pt(float(xv), float(yv))
                if idx == 0:
                    path.moveTo(pt)
                else:
                    path.lineTo(pt)
            painter.setPen(QPen(col, 2.2))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)

        # Hover vertical marker
        if self.hover_xc is not None:
            hx = left + self.hover_xc * (right - left)
            painter.setPen(QPen(QColor(pal["label"]), 1.0, Qt.DashLine))
            painter.drawLine(QPointF(hx, top), QPointF(hx, bottom))
            ya = float(np.interp(self.hover_xc, x_vals, series_a))
            yb = float(np.interp(self.hover_xc, x_vals, series_b))
            for yv, col in [(ya, color_a), (yb, color_b)]:
                pt = to_pt(self.hover_xc, yv)
                painter.setBrush(col)
                painter.setPen(QPen(QColor(pal["plot_panel_bg"]), 1.5))
                painter.drawEllipse(pt, 4.0, 4.0)
        painter.restore()

        # Title & legend
        painter.setFont(QFont("Sans", 10, QFont.Bold))
        painter.setPen(QColor(pal["text"]))
        painter.drawText(QRectF(left, top - 22, 340, 20), Qt.AlignLeft | Qt.AlignVCenter, title)

        painter.setFont(QFont("Sans", 9))
        painter.setPen(color_a)
        painter.drawText(QRectF(right - 270, top - 22, 130, 20), Qt.AlignRight | Qt.AlignVCenter, f"━ {label_a}")
        painter.setPen(color_b)
        painter.drawText(QRectF(right - 135, top - 22, 135, 20), Qt.AlignRight | Qt.AlignVCenter, f"━ {label_b}")

        # Y axis label
        painter.setPen(QColor(pal["muted"]))
        painter.drawText(QRectF(6, top - 22, left - 10, 20), Qt.AlignRight | Qt.AlignVCenter, y_label)

    def paintEvent(self, event):
        pal = get_theme_palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.fillRect(self.rect(), QColor(pal["plot_outer_bg"]))

        w = float(self.width())
        h = float(self.height())
        left, right = 68.0, max(120.0, w - 28.0)
        mid = h * 0.50

        top_box = QRectF(left, 34.0, right - left, max(80.0, mid - 68.0))
        bot_box = QRectF(left, mid + 20.0, right - left, max(80.0, h - mid - 66.0))

        self._draw_panel(
            painter,
            top_box,
            "Surface Pressure Coefficient (-Cp vs x/c)",
            "-Cp",
            self.x_c,
            -self.cp_u,
            "Upper (-Cp)",
            QColor(pal["plot_curve_u"]),
            -self.cp_l,
            "Lower (-Cp)",
            QColor(pal["plot_curve_l"]),
            "{:.2f}",
        )

        self._draw_panel(
            painter,
            bot_box,
            "FEA Input Pressure (Rib-Thickness Equivalent MPa)",
            "MPa",
            self.x_c,
            self.p_u,
            "p_upper",
            QColor(pal["plot_curve_pu"]),
            self.p_l,
            "p_lower",
            QColor(pal["plot_curve_pl"]),
            "{:.2e}",
        )

        # Shared X axis caption
        painter.setFont(QFont("Sans", 9, QFont.Bold))
        painter.setPen(QColor(pal["label"]))
        painter.drawText(QRectF(left, h - 22, right - left, 18), Qt.AlignCenter, "Chordwise Position x / c")

        # Hover HUD
        if self.hover_xc is not None:
            cpu = float(np.interp(self.hover_xc, self.x_c, self.cp_u))
            cpl = float(np.interp(self.hover_xc, self.x_c, self.cp_l))
            pu = float(np.interp(self.hover_xc, self.x_c, self.p_u))
            pl = float(np.interp(self.hover_xc, self.x_c, self.p_l))
            hud = (
                f"x/c = {self.hover_xc:.3f}  |  "
                f"Cp_u = {cpu:+.3f}, Cp_l = {cpl:+.3f}  |  "
                f"p_u = {pu:+.3e} MPa, p_l = {pl:+.3e} MPa"
            )
            painter.setFont(QFont("Monospace", 9))
            painter.setPen(QColor(pal["text"]))
            painter.drawText(QRectF(left, 6, right - left, 18), Qt.AlignRight | Qt.AlignVCenter, hud)


class AeroCpPreviewDialog(QDialog):
    """Modal preview dialog for aerodynamic pressure distribution + CSV export."""

    def __init__(self, aero_result: dict, parent=None):
        super().__init__(parent)
        self.aero_result = aero_result
        self.setWindowTitle("Aerodynamic Pressure Distribution Preview (Experimental)")
        self.resize(840, 580)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        m = aero_result["meta"]
        summary = (
            f"Solver: {m['solver']}   |   Airfoil: {m['source']}   |   "
            f"c = {m['chord_mm']:.1f} mm, V = {m['velocity_ms']:.2f} m/s, AoA_eff = {m['aoa_eff_deg']:.2f} deg\n"
            f"Re = {m['reynolds']:.0f}, q = {m['q_pa']:.2f} Pa   |   "
            f"CL = {m['cl']:.4f}, CD = {m['cd']:.5f}, Cm = {m['cm']:.4f}   |   "
            f"Bay Lift: 1G = {m['lift_1g_N']:.2f} N, {m['load_factor_g']:g}G = {m['lift_scaled_N']:.2f} N "
            f"(Width Scale = {m['width_scale']:.2f}x)"
        )
        lbl_sum = QLabel(summary)
        set_widget_role(lbl_sum, "card")
        lay.addWidget(lbl_sum)

        if m.get("warning"):
            lbl_warn = QLabel(f"Note: {m['warning']}")
            set_widget_role(lbl_warn, "warning")
            lbl_warn.setWordWrap(True)
            lay.addWidget(lbl_warn)

        plot = AeroCpPlotWidget(aero_result, self)
        mgr = get_theme_manager()
        mgr.theme_changed.connect(plot.update)
        plot.destroyed.connect(lambda *_: _try_disconnect_cp(mgr.theme_changed, plot.update))
        lay.addWidget(plot, stretch=1)

        row_btn = QHBoxLayout()
        row_btn.addStretch()
        btn_csv = QPushButton("Export Lift Dist CSV...")
        btn_csv.clicked.connect(self._export_csv)
        row_btn.addWidget(btn_csv)
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.accept)
        row_btn.addWidget(btn_close)
        lay.addLayout(row_btn)

    def _export_csv(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Generated Lift Dist CSV", "aero_lift_distribution.csv", "CSV Files (*.csv);;All Files (*.*)"
        )
        if path:
            save_lift_distribution_csv(path, self.aero_result["lift_dist"])
            QMessageBox.information(self, "Saved", f"Saved pressure distribution to:\n{path}")


def _try_disconnect_cp(sig, slot):
    try:
        sig.disconnect(slot)
    except Exception:
        pass
