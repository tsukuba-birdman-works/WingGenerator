#!/usr/bin/env python3
"""
PySide6 (Qt6) による CalculiX FEA 解析ウィンドウ
翼型リブの空力荷重（揚力分布）、スパー反力、変形形状、ミーゼス応力解析
"""

import os
import sys
import threading
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure

from PySide6.QtCore import Qt, QTimer, Signal, QObject
from PySide6.QtWidgets import (
    QDialog, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QLineEdit, QCheckBox, QPushButton, QFileDialog,
    QMessageBox, QGroupBox, QFrame, QScrollArea
)
from PySide6.QtGui import QFont, QColor

from core.fea_engine import RibFEAEngine


class AnalysisWorker(QObject):
    finished = Signal(dict)
    error = Signal(str)
    status = Signal(str)

    def __init__(self, engine, rib_result, rib_params, work_dir, params):
        super().__init__()
        self.engine = engine
        self.rib_result = rib_result
        self.rib_params = rib_params
        self.work_dir = work_dir
        self.params = params

    def run(self):
        try:
            csv_path = self.params['csv_path']
            self.status.emit("Loading Lift CSV...")
            self.engine.load_lift_csv(csv_path)

            E = self.params['E']
            nu = self.params['nu']
            thick = self.params['thick']
            mat_props = {'E': E, 'nu': nu}

            outer_pts = np.array(self.rib_result.final_rib_mod)
            if len(outer_pts) > 0:
                chord = np.max(outer_pts[:, 0]) - np.min(outer_pts[:, 0])
            else:
                chord = 100.0

            from shapely.geometry import Polygon
            holes = []
            if getattr(self.rib_result, 'hole_m', None) is not None and len(self.rib_result.hole_m) > 2:
                holes.append(self.rib_result.hole_m)
            if getattr(self.rib_result, 'hole_f', None) is not None and len(self.rib_result.hole_f) > 2:
                holes.append(self.rib_result.hole_f)
            if getattr(self.rib_result, 'hole_r', None) is not None and len(self.rib_result.hole_r) > 2:
                holes.append(self.rib_result.hole_r)
            if getattr(self.rib_result, 'final_truss_holes', None) is not None:
                for h in self.rib_result.final_truss_holes:
                    if len(h) >= 3:
                        holes.append(h)
            if getattr(self.rib_result, 'hole_b1', None) is not None and len(self.rib_result.hole_b1) > 2:
                holes.append(self.rib_result.hole_b1)
            if getattr(self.rib_result, 'hole_b2', None) is not None and len(self.rib_result.hole_b2) > 2:
                holes.append(self.rib_result.hole_b2)
            if getattr(self.rib_result, 'xb_r_active', None) is not None:
                for h in self.rib_result.xb_r_active:
                    if len(h) >= 3:
                        holes.append(h)

            try:
                poly = Polygon(self.rib_result.final_rib_mod, holes).buffer(0)
            except Exception as e:
                raise RuntimeError(f"Failed to build polygon from rib data: {e}")

            spar_centers = []
            if getattr(self.rib_result, 'c_m', None) is not None and len(self.rib_result.c_m) >= 2:
                spar_centers.append(tuple(self.rib_result.c_m))
            if getattr(self.rib_result, 'c_r', None) is not None and len(self.rib_result.c_r) >= 2:
                spar_centers.append(tuple(self.rib_result.c_r))

            stringer_params = {
                'enabled': self.params['str_enabled'],
                'span_L': self.params['str_L'],
                'rib_pos_a': self.params['str_a'],
                'E': self.params['str_E']
            }
            stringer_pts_list = getattr(self.rib_result, 'stringer_pts_list', [])

            plank_params = {
                'enabled': self.params['plank_enabled'],
                'E': self.params['plank_E'],
                'width': self.params['plank_width']
            }
            plank_poly_rot = getattr(self.rib_result, 'plank_poly_rot', [])
            plank_poly = None
            if len(plank_poly_rot) >= 3 and self.params['plank_enabled']:
                from shapely.geometry import Polygon as ShPolygon
                plank_poly = ShPolygon(plank_poly_rot).buffer(0)

            self.status.emit("Generating Mesh & INP...")
            inp_path = self.engine.generate_fea_model(
                poly, spar_centers, chord, mat_props, thick,
                stringer_pts_list=stringer_pts_list,
                stringer_params=stringer_params,
                plank_poly=plank_poly,
                plank_params=plank_params
            )

            self.status.emit("Running CalculiX...")
            import subprocess
            job_name = os.path.splitext(os.path.basename(inp_path))[0]
            res = subprocess.run(["ccx", job_name], cwd=self.work_dir, capture_output=True, text=True)

            if res.returncode != 0:
                err_msg = res.stderr.strip() if res.stderr else res.stdout.strip()
                raise RuntimeError(f"CalculiX failed (code {res.returncode}):\n{err_msg}")

            dat_path = os.path.join(self.work_dir, f"{job_name}.dat")
            if not os.path.exists(dat_path):
                raise RuntimeError(f"CalculiX finished but no .dat file was produced.\nLog:\n{res.stdout[-500:]}")

            self.status.emit("Parsing results...")
            disp, stress, rf = self.engine.parse_dat_results(dat_path)
            try:
                loads = self.engine.parse_inp_loads(inp_path)
            except Exception:
                loads = {}

            self.finished.emit({
                'disp': disp,
                'stress': stress,
                'rf': rf,
                'loads': loads,
                'allow_stress': self.params['allow_stress'],
                'thick': thick
            })
        except Exception as e:
            self.error.emit(str(e))


class PySideFEAWindow(QDialog):
    """PySide6版 CalculiX FEA 解析ウィンドウ"""

    def __init__(self, parent, rib_result, rib_params, work_dir="."):
        super().__init__(parent)
        self.setWindowTitle("CalculiX FEA Analysis (PySide6)")
        self.resize(1100, 880)
        self.setMinimumSize(920, 720)

        self.rib_result = rib_result
        self.rib_params = rib_params
        self.work_dir = os.path.abspath(work_dir)
        self.engine = RibFEAEngine(work_dir=self.work_dir)

        self.last_disp = None
        self.last_stress = None
        self.last_rf = None
        self.last_loads = None
        self.blink_scatter = None
        self.blink_state = False
        self.blink_timer = None

        self._build_ui()

    def _build_ui(self):
        root_lay = QVBoxLayout(self)
        root_lay.setContentsMargins(10, 10, 10, 10)
        root_lay.setSpacing(8)

        # 1. コントロールパネル
        grp_ctrl = QGroupBox("FEA Configuration & Parameters")
        grid = QGridLayout(grp_ctrl)
        grid.setContentsMargins(10, 14, 10, 8)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)

        # CSV Selection
        grid.addWidget(QLabel("Lift Dist CSV:"), 0, 0, Qt.AlignRight)
        self.txt_csv = QLineEdit()
        grid.addWidget(self.txt_csv, 0, 1, 1, 3)
        btn_browse = QPushButton("Browse")
        btn_browse.clicked.connect(self._browse_csv)
        grid.addWidget(btn_browse, 0, 4)

        # Material Props
        grid.addWidget(QLabel("Young's Modulus E (MPa):"), 1, 0, Qt.AlignRight)
        self.txt_e = QLineEdit("15.0")
        grid.addWidget(self.txt_e, 1, 1)

        grid.addWidget(QLabel("Poisson's Ratio nu:"), 1, 2, Qt.AlignRight)
        self.txt_nu = QLineEdit("0.3")
        grid.addWidget(self.txt_nu, 1, 3)

        grid.addWidget(QLabel("Rib Thickness (mm):"), 2, 0, Qt.AlignRight)
        self.txt_thick = QLineEdit("5.0")
        grid.addWidget(self.txt_thick, 2, 1)

        grid.addWidget(QLabel("Allowable Stress (MPa):"), 2, 2, Qt.AlignRight)
        self.txt_allow_stress = QLineEdit("10.0")
        grid.addWidget(self.txt_allow_stress, 2, 3)

        # Stringers Checkbox & inputs
        self.chk_str = QCheckBox("Model Stringers as Elastic Springs")
        self.chk_str.setChecked(True)
        grid.addWidget(self.chk_str, 3, 0, 1, 2)

        h_str = QWidget()
        lay_s = QHBoxLayout(h_str)
        lay_s.setContentsMargins(0, 0, 0, 0)
        lay_s.setSpacing(6)
        lay_s.addWidget(QLabel("Span L:"))
        self.txt_str_L = QLineEdit("1000.0")
        self.txt_str_L.setFixedWidth(65)
        lay_s.addWidget(self.txt_str_L)
        lay_s.addWidget(QLabel("Pos a:"))
        self.txt_str_a = QLineEdit("500.0")
        self.txt_str_a.setFixedWidth(65)
        lay_s.addWidget(self.txt_str_a)
        lay_s.addWidget(QLabel("E (MPa):"))
        self.txt_str_E = QLineEdit("10000.0")
        self.txt_str_E.setFixedWidth(65)
        lay_s.addWidget(self.txt_str_E)
        grid.addWidget(h_str, 3, 2, 1, 3)

        # Planking Checkbox & inputs
        self.chk_plank = QCheckBox("Include Planking (D-Tube Skin)")
        self.chk_plank.setChecked(True)
        grid.addWidget(self.chk_plank, 4, 0, 1, 2)

        h_plk = QWidget()
        lay_p = QHBoxLayout(h_plk)
        lay_p.setContentsMargins(0, 0, 0, 0)
        lay_p.setSpacing(6)
        lay_p.addWidget(QLabel("Plank E:"))
        self.txt_plank_E = QLineEdit("3000.0")
        self.txt_plank_E.setFixedWidth(65)
        lay_p.addWidget(self.txt_plank_E)
        lay_p.addWidget(QLabel("Rib Spacing:"))
        self.txt_plank_w = QLineEdit("100.0")
        self.txt_plank_w.setFixedWidth(65)
        lay_p.addWidget(self.txt_plank_w)
        grid.addWidget(h_plk, 4, 2, 1, 3)

        # Action bar
        h_act = QWidget()
        lay_act = QHBoxLayout(h_act)
        lay_act.setContentsMargins(0, 0, 0, 0)
        lay_act.setSpacing(12)

        self.btn_run = QPushButton("Run Analysis")
        self.btn_run.setStyleSheet("background-color: #0284c7; color: white; font-weight: bold; padding: 6px 14px;")
        self.btn_run.clicked.connect(self._run_analysis)
        lay_act.addWidget(self.btn_run)

        self.chk_rf = QCheckBox("Show RF Arrows")
        self.chk_rf.setChecked(True)
        self.chk_rf.toggled.connect(self._replot)
        lay_act.addWidget(self.chk_rf)

        self.lbl_status = QLabel("Ready.")
        self.lbl_status.setStyleSheet("color: #38bdf8; font-weight: bold;")
        lay_act.addWidget(self.lbl_status)
        lay_act.addStretch()

        grid.addWidget(h_act, 5, 0, 1, 5)
        root_lay.addWidget(grp_ctrl)

        # 2. 接着接合部せん断応力パネル
        self.grp_rf = QGroupBox("Adhesive Joint Stress (Spar)")
        lay_rf = QGridLayout(self.grp_rf)
        lay_rf.setContentsMargins(10, 10, 10, 6)
        self.lbl_rf_main = QLabel("Main Spar (Force / Shear): -")
        self.lbl_rf_rear = QLabel("Rear Spar (Force / Shear): -")
        lay_rf.addWidget(self.lbl_rf_main, 0, 0)
        lay_rf.addWidget(self.lbl_rf_rear, 0, 1)
        root_lay.addWidget(self.grp_rf)

        # 3. Matplotlib Canvas
        self.fig = Figure(figsize=(7, 5), dpi=100)
        self.ax = self.fig.add_subplot(111)
        self.canvas = FigureCanvasQTAgg(self.fig)
        root_lay.addWidget(self.canvas, stretch=1)

    def _browse_csv(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select Lift Dist CSV", "", "CSV Files (*.csv);;All Files (*.*)")
        if path:
            self.txt_csv.setText(path)

    def _safe_float(self, txt, default=0.0):
        try:
            return float(txt.text().strip())
        except Exception:
            return default

    def _run_analysis(self):
        csv_path = self.txt_csv.text().strip()
        if not csv_path or not os.path.exists(csv_path):
            QMessageBox.critical(self, "Error", "Please select a valid CSV file.")
            return

        self.btn_run.setEnabled(False)
        self.lbl_status.setText("Starting analysis...")

        params = {
            'csv_path': csv_path,
            'E': self._safe_float(self.txt_e, 15.0),
            'nu': self._safe_float(self.txt_nu, 0.3),
            'thick': self._safe_float(self.txt_thick, 5.0),
            'allow_stress': self._safe_float(self.txt_allow_stress, 10.0),
            'str_enabled': self.chk_str.isChecked(),
            'str_L': self._safe_float(self.txt_str_L, 1000.0),
            'str_a': self._safe_float(self.txt_str_a, 500.0),
            'str_E': self._safe_float(self.txt_str_E, 10000.0),
            'plank_enabled': self.chk_plank.isChecked(),
            'plank_E': self._safe_float(self.txt_plank_E, 3000.0),
            'plank_width': self._safe_float(self.txt_plank_w, 100.0)
        }

        self.worker = AnalysisWorker(self.engine, self.rib_result, self.rib_params, self.work_dir, params)
        self.worker.status.connect(self.lbl_status.setText)
        self.worker.error.connect(self._on_worker_error)
        self.worker.finished.connect(self._on_worker_finished)

        self.thread = threading.Thread(target=self.worker.run, daemon=True)
        self.thread.start()

    def _on_worker_error(self, err_msg):
        self.btn_run.setEnabled(True)
        self.lbl_status.setText("Analysis failed.")
        QMessageBox.critical(self, "Analysis Error", f"CalculiX analysis error:\n{err_msg}")

    def _on_worker_finished(self, data):
        self.btn_run.setEnabled(True)
        self.lbl_status.setText("Plotting results...")
        self._plot_results(
            data['disp'], data['stress'], data['rf'], data['loads'],
            allow_stress=data['allow_stress'], thick=data['thick']
        )
        self.lbl_status.setText("Analysis Complete.")

    def _replot(self):
        if self.last_disp is not None:
            allow_s = self._safe_float(self.txt_allow_stress, 10.0)
            thick = self._safe_float(self.txt_thick, 5.0)
            self._plot_results(self.last_disp, self.last_stress, self.last_rf, self.last_loads, allow_s, thick)

    def _plot_results(self, disp, stress, rf, loads=None, allow_stress=10.0, thick=5.0):
        self.last_disp = disp
        self.last_stress = stress
        self.last_rf = rf
        self.last_loads = loads

        if self.blink_timer is not None:
            self.blink_timer.stop()
            self.blink_timer = None

        if loads is None:
            loads = {}
        self.ax.clear()

        if hasattr(self, 'cbar') and self.cbar is not None:
            try:
                self.cbar.remove()
            except Exception:
                pass
            self.cbar = None

        if hasattr(self, 'cbar_rf') and self.cbar_rf is not None:
            try:
                self.cbar_rf.remove()
            except Exception:
                pass
            self.cbar_rf = None

        coords = self.engine.mesh_data['nodeCoords']
        tri_nodes = self.engine.mesh_data['triNodes']
        tags = self.engine.mesh_data['nodeTags']

        ux = np.zeros(len(coords))
        uy = np.zeros(len(coords))
        tag_to_idx = {tag: i for i, tag in enumerate(tags)}

        for tag, (dx, dy, dz) in disp.items():
            if tag in tag_to_idx:
                ux[tag_to_idx[tag]] = dx
                uy[tag_to_idx[tag]] = dy

        max_d = np.max(np.hypot(ux, uy)) if len(ux) > 0 else 0.0
        chord = (
            float(np.max(coords[:, 0]) - np.min(coords[:, 0]))
            if len(coords) > 0
            else (self.rib_params.get('chord', 100.0) if isinstance(self.rib_params, dict) else getattr(self.rib_params, 'chord', 100.0))
        )

        if max_d > 1e-6:
            scale = (chord * 0.15) / max_d
        else:
            scale = 1.0

        def_coords = coords.copy()
        def_coords[:, 0] += ux * scale
        def_coords[:, 1] += uy * scale

        tri_idx = np.zeros_like(tri_nodes)
        tri_tags = self.engine.mesh_data['triTags']
        element_stress = np.zeros(len(tri_nodes))

        for i, row in enumerate(tri_nodes):
            for j, t in enumerate(row):
                tri_idx[i, j] = tag_to_idx.get(t, 0)
            element_stress[i] = stress.get(tri_tags[i], 0.0)

        self.ax.triplot(coords[:, 0], coords[:, 1], tri_idx, color='lightgray', alpha=0.3, label='Original')

        max_s = np.max(element_stress) if len(element_stress) > 0 else 0.0
        min_sf = allow_stress / max_s if max_s > 0 else float('inf')

        vmax_s = np.percentile(element_stress, 98) if len(element_stress) > 0 else 0.0
        vmax_s = max(vmax_s, allow_stress * 0.1)

        tc = self.ax.tripcolor(
            def_coords[:, 0], def_coords[:, 1], tri_idx,
            facecolors=element_stress, cmap='jet', alpha=0.9, edgecolors='none',
            vmax=vmax_s, vmin=0.0
        )
        self.cbar = self.fig.colorbar(tc, ax=self.ax, label="Von Mises Stress (MPa)")

        # Load vectors
        if loads:
            drawn_pts = []
            l_x_in, l_y_in, u_in, v_in = [], [], [], []
            l_x_out, l_y_out, u_out, v_out = [], [], [], []

            mean_x = np.mean(def_coords[:, 0])
            mean_y = np.mean(def_coords[:, 1])

            for tag, force in loads.items():
                if tag in tag_to_idx:
                    idx = tag_to_idx[tag]
                    if np.hypot(force[0], force[1]) > 1e-4:
                        cx, cy = def_coords[idx, 0], def_coords[idx, 1]
                        too_close = False
                        for (dx, dy) in drawn_pts:
                            if np.hypot(cx - dx, cy - dy) < 15.0:
                                too_close = True
                                break

                        if not too_close:
                            drawn_pts.append((cx, cy))
                            dx_c = cx - mean_x
                            dy_c = cy - mean_y
                            if (force[0]*dx_c + force[1]*dy_c) < 0:
                                l_x_in.append(cx)
                                l_y_in.append(cy)
                                u_in.append(force[0])
                                v_in.append(force[1])
                            else:
                                l_x_out.append(cx)
                                l_y_out.append(cy)
                                u_out.append(force[0])
                                v_out.append(force[1])

            if len(l_x_out) > 0:
                self.ax.quiver(l_x_out, l_y_out, u_out, v_out, color='magenta', alpha=0.8, width=0.003, scale=None, label='Aero Suction', pivot='tail')
            if len(l_x_in) > 0:
                self.ax.quiver(l_x_in, l_y_in, u_in, v_in, color='magenta', alpha=0.8, width=0.003, scale=None, label='Aero Pressure', pivot='tip')

        # Reaction forces
        if rf:
            c_m = getattr(self.rib_result, 'c_m', None)
            c_r = getattr(self.rib_result, 'c_r', None)

            def get_inward_shift(cx, cy, shift_dist=3.0):
                best_center = None
                min_d = float('inf')
                for c in [c_m, c_r]:
                    if c is not None and len(c) >= 2:
                        d = np.hypot(cx - c[0], cy - c[1])
                        if d < min_d:
                            min_d = d
                            best_center = c
                if best_center is not None:
                    dx = best_center[0] - cx
                    dy = best_center[1] - cy
                    mag = np.hypot(dx, dy)
                    if mag > 1e-6:
                        return cx + shift_dist * (dx / mag), cy + shift_dist * (dy / mag)
                return cx, cy

            if self.chk_rf.isChecked():
                rf_drawn = []
                rf_x, rf_y, ru, rv = [], [], [], []
                for tag, force in rf.items():
                    if tag in tag_to_idx:
                        idx = tag_to_idx[tag]
                        if np.hypot(force[0], force[1]) > 1e-4:
                            cx, cy = def_coords[idx, 0], def_coords[idx, 1]
                            too_close = any(np.hypot(cx - dx, cy - dy) < 8.0 for (dx, dy) in rf_drawn)
                            if not too_close:
                                rf_drawn.append((cx, cy))
                                sx, sy = get_inward_shift(cx, cy, shift_dist=3.0)
                                rf_x.append(sx)
                                rf_y.append(sy)
                                ru.append(force[0])
                                rv.append(force[1])
                if len(rf_x) > 0:
                    self.ax.quiver(rf_x, rf_y, ru, rv, color='orange', alpha=0.9, width=0.004, scale=None, label='Adhesive Force')
            else:
                rf_x, rf_y, rf_mags = [], [], []
                for tag, force in rf.items():
                    if tag in tag_to_idx:
                        idx = tag_to_idx[tag]
                        mag = np.hypot(force[0], force[1])
                        if mag > 1e-4:
                            cx, cy = def_coords[idx, 0], def_coords[idx, 1]
                            sx, sy = get_inward_shift(cx, cy, shift_dist=3.0)
                            rf_x.append(sx)
                            rf_y.append(sy)
                            rf_mags.append(mag)
                if len(rf_x) > 0:
                    sc = self.ax.scatter(rf_x, rf_y, c=rf_mags, cmap='plasma', s=30, zorder=5, label='Adhesive Stress (Magnitude)')
                    self.cbar_rf = self.fig.colorbar(sc, ax=self.ax, label='Adhesive Force Magnitude (N)')

        self.ax.set_title(
            f"Max Disp: {max_d:.3f} mm, Max Stress: {max_s:.3f} MPa\n"
            f"Allowable Limit: {allow_stress:.1f} MPa (Min SF: {min_sf:.2f})"
        )
        self.ax.axis('equal')

        node_stress = np.zeros(len(def_coords))
        node_count = np.zeros(len(def_coords))
        for i in range(len(tri_idx)):
            for j in range(3):
                idx = tri_idx[i, j]
                node_stress[idx] += element_stress[i]
                node_count[idx] += 1

        valid = node_count > 0
        node_stress[valid] /= node_count[valid]

        exceed_idx = np.where(node_stress >= allow_stress)[0]
        self.blink_scatter = None
        self.blink_state = False
        if len(exceed_idx) > 0:
            ex_x = def_coords[exceed_idx, 0]
            ex_y = def_coords[exceed_idx, 1]
            self.blink_scatter = self.ax.scatter(ex_x, ex_y, c='red', s=40, marker='X', zorder=10, label='Limit Exceeded!')
            self.ax.legend(loc='upper right')
            self._start_blink()

        self.canvas.draw()
        self._update_rf_labels(rf, thick)

    def _update_rf_labels(self, rf, thick):
        node_coords = self.engine.mesh_data['nodeCoords']
        node_tags = self.engine.mesh_data['nodeTags']
        chord = float(self.rib_result.chord) if hasattr(self.rib_result, 'chord') else (
            float(np.max(node_coords[:, 0]) - np.min(node_coords[:, 0])) if len(node_coords) > 0 else 1000.0
        )
        c_m = getattr(self.rib_result, 'c_m', None)
        c_r = getattr(self.rib_result, 'c_r', None)

        def _spar_radius(attr_name, hole_attr, param_key):
            if hasattr(self.rib_result, attr_name):
                return float(getattr(self.rib_result, attr_name).get('radius', 10.0))
            hole_pts = getattr(self.rib_result, hole_attr, None)
            if hole_pts is not None and len(hole_pts) >= 3:
                hp = np.asarray(hole_pts)
                return float(max(np.ptp(hp[:, 0]), np.ptp(hp[:, 1])) * 0.5)
            if isinstance(self.rib_params, dict) and param_key in self.rib_params:
                return float(self.rib_params[param_key]) * 0.5
            return 10.0

        r_m = _spar_radius('main_spar_params', 'hole_m', 'spar_hole_dia')
        r_r = _spar_radius('rear_spar_params', 'hole_r', 'rear_spar_dia')

        total_rf_main = np.zeros(2)
        total_rf_rear = np.zeros(2)

        for tag, force in rf.items():
            idx_arr = np.where(node_tags == tag)[0]
            if len(idx_arr) > 0:
                coord = node_coords[idx_arr[0]]
                if c_m is not None and np.hypot(coord[0]-c_m[0], coord[1]-c_m[1]) < chord * 0.3:
                    total_rf_main += force
                elif c_r is not None and np.hypot(coord[0]-c_r[0], coord[1]-c_r[1]) < chord * 0.3:
                    total_rf_rear += force

        area_main = 2 * np.pi * r_m * thick
        area_rear = 2 * np.pi * r_r * thick

        Fm_mag = float(np.linalg.norm(total_rf_main))
        Fr_mag = float(np.linalg.norm(total_rf_rear))
        tau_m = Fm_mag / area_main if area_main > 0 else 0.0
        tau_r = Fr_mag / area_rear if area_rear > 0 else 0.0

        self.lbl_rf_main.setText(f"Main Spar (Force / Shear): {Fm_mag:.1f} N / {tau_m:.3f} MPa")
        self.lbl_rf_rear.setText(f"Rear Spar (Force / Shear): {Fr_mag:.1f} N / {tau_r:.3f} MPa")

    def _start_blink(self):
        if self.blink_timer is None:
            self.blink_timer = QTimer(self)
            self.blink_timer.timeout.connect(self._toggle_blink)
            self.blink_timer.start(500)

    def _toggle_blink(self):
        if self.blink_scatter is not None:
            self.blink_state = not self.blink_state
            self.blink_scatter.set_visible(self.blink_state)
            self.canvas.draw_idle()

    def closeEvent(self, event):
        if self.blink_timer is not None:
            self.blink_timer.stop()
            self.blink_timer = None
        super().closeEvent(event)
