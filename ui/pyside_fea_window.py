#!/usr/bin/env python3
"""
PySide6 (Qt6) による CalculiX FEA 解析ウィンドウ
翼型リブの空力荷重（揚力分布）、スパー反力、変形形状、ミーゼス応力解析
"""

import os
import sys
import threading
import numpy as np

from PySide6.QtCore import Qt, QTimer, Signal, QObject
from PySide6.QtWidgets import (
    QDialog, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QLineEdit, QCheckBox, QComboBox, QPushButton, QFileDialog,
    QMessageBox, QGroupBox, QFrame, QScrollArea
)
from PySide6.QtGui import QFont, QColor

from core.fea_engine import RibFEAEngine
from ui.fea_cad_widget import FEACanvasWidget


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

    def _safe_emit(self, sig, *args):
        try:
            sig.emit(*args)
        except RuntimeError:
            pass

    def run(self):
        try:
            csv_path = self.params['csv_path']
            self._safe_emit(self.status, "Loading Lift CSV...")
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
            if getattr(self.rib_result, 'diag_poly_pts_list', None) is not None:
                for h in self.rib_result.diag_poly_pts_list:
                    if h is not None and len(h) >= 3:
                        holes.append(h)

            try:
                poly = Polygon(self.rib_result.final_rib_mod, holes).buffer(0)
            except Exception as e:
                raise RuntimeError(f"Failed to build polygon from rib data: {e}")

            spar_centers = []
            spar_hole_polygons = []
            if getattr(self.rib_result, 'c_m', None) is not None and len(self.rib_result.c_m) >= 2:
                spar_centers.append(tuple(self.rib_result.c_m))
                if getattr(self.rib_result, 'hole_m', None) is not None and len(self.rib_result.hole_m) >= 3:
                    spar_hole_polygons.append(self.rib_result.hole_m)
            if getattr(self.rib_result, 'c_r', None) is not None and len(self.rib_result.c_r) >= 2:
                spar_centers.append(tuple(self.rib_result.c_r))
                if getattr(self.rib_result, 'hole_r', None) is not None and len(self.rib_result.hole_r) >= 3:
                    spar_hole_polygons.append(self.rib_result.hole_r)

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

            chord_ref_pts = getattr(self.rib_result, 'final_rib_orig', None)

            self._safe_emit(self.status, "Generating Mesh & INP...")
            inp_path = self.engine.generate_fea_model(
                poly, spar_centers, chord, mat_props, thick,
                stringer_pts_list=stringer_pts_list,
                stringer_params=stringer_params,
                plank_poly=plank_poly,
                plank_params=plank_params,
                spar_hole_polygons=spar_hole_polygons if spar_hole_polygons else None,
                chord_ref_pts=chord_ref_pts
            )

            self._safe_emit(self.status, "Running CalculiX...")
            import subprocess
            job_name = os.path.splitext(os.path.basename(inp_path))[0]
            res = subprocess.run(["ccx", job_name], cwd=self.work_dir, capture_output=True, text=True)

            if res.returncode != 0:
                err_msg = res.stderr.strip() if res.stderr else res.stdout.strip()
                raise RuntimeError(f"CalculiX failed (code {res.returncode}):\n{err_msg}")

            dat_path = os.path.join(self.work_dir, f"{job_name}.dat")
            if not os.path.exists(dat_path):
                raise RuntimeError(f"CalculiX finished but no .dat file was produced.\nLog:\n{res.stdout[-500:]}")

            self._safe_emit(self.status, "Parsing results...")
            disp, stress, rf = self.engine.parse_dat_results(dat_path)
            try:
                loads = self.engine.parse_inp_loads(inp_path)
            except Exception:
                loads = {}

            mat_parts = [f"E={E:g}MPa"]
            if self.params['plank_enabled']:
                mat_parts.append(f"Plank E={self.params['plank_E']:g}MPa")
            if self.params['str_enabled']:
                mat_parts.append(f"Str E={self.params['str_E']:g}MPa")

            self._safe_emit(self.finished, {
                'disp': disp,
                'stress': stress,
                'rf': rf,
                'loads': loads,
                'allow_stress': self.params['allow_stress'],
                'thick': thick,
                'mat_summary': ", ".join(mat_parts)
            })
        except Exception as e:
            self._safe_emit(self.error, str(e))


class PySideFEAWindow(QDialog):
    """PySide6版 CalculiX FEA 解析ウィンドウ"""

    def __init__(self, parent, rib_result, rib_params, work_dir=".", rib_context=None):
        super().__init__(parent)
        self.rib_result = rib_result
        self.rib_params = rib_params
        self.rib_context = rib_context or {}
        self.work_dir = os.path.abspath(work_dir)
        self.engine = RibFEAEngine(work_dir=self.work_dir)

        rib_label = self.rib_context.get('rib_label')
        title = f"CalculiX FEA Analysis - {rib_label}" if rib_label else "CalculiX FEA Analysis (PySide6)"
        self.setWindowTitle(title)
        self.resize(1100, 880)
        self.setMinimumSize(920, 720)

        self.last_disp = None
        self.last_stress = None
        self.last_rf = None
        self.last_loads = None
        self.last_mat_summary = ""

        self._build_ui()

    @staticmethod
    def _estimate_youngs_modulus(mat_name: str, role: str, default_val: float) -> float:
        """Batch Mode のマテリアル名から標準的なヤング率 (MPa) を推定"""
        if not mat_name:
            return default_val
        key = str(mat_name).lower()
        if 'styrofoam' in key or 'スタイロ' in key:
            return 15.0
        if 'ethylene' in key or 'エスレン' in key:
            return 20.0
        if 'carbon' in key or 'カーボン' in key:
            return 120000.0 if role == 'stringer' else 70000.0
        if 'kevlar' in key or 'ケブラー' in key:
            return 60000.0 if role == 'stringer' else 30000.0
        if 'wood' in key or 'balsa' in key or '木' in key:
            return 10000.0 if role == 'stringer' else 3000.0
        return default_val

    def _resolve_initial_defaults(self) -> dict:
        """Batch Mode から渡された rib_params / rib_context を UI 初期値へ展開"""
        p = self.rib_params if isinstance(self.rib_params, dict) else {}
        ctx = self.rib_context or {}

        mat_rib = ctx.get('mat_rib') or p.get('mat_ribs', 'Styrofoam (Blue)')
        mat_plank = ctx.get('mat_plank') or p.get('mat_plank', 'Styrofoam (Blue)')
        mat_str = ctx.get('mat_stringer') or p.get('mat_stringers', 'Wood (Brown)')

        rib_thick = float(ctx.get('rib_thick', p.get('rib_thick', 5.0)))
        wing_span = float(ctx.get('wing_span', p.get('wing_span', 1000.0)))
        y_local = ctx.get('y_local')
        if y_local is None:
            y_pos = p.get('y_positions', [])
            idx = int(ctx.get('idx', 0))
            y_local = float(y_pos[idx]) if (y_pos and 0 <= idx < len(y_pos)) else wing_span * 0.5
        else:
            y_local = float(y_local)

        rib_spacing = ctx.get('rib_spacing')
        if rib_spacing is None:
            y_pos = p.get('y_positions', [])
            if len(y_pos) >= 2:
                rib_spacing = float(abs(y_pos[1] - y_pos[0]))
            else:
                rib_spacing = 100.0
        else:
            rib_spacing = float(rib_spacing)

        str_pts = getattr(self.rib_result, 'stringer_pts_list', None)
        plk_pts = getattr(self.rib_result, 'plank_poly_rot', None)
        has_str = bool(str_pts is not None and len(str_pts) > 0)
        has_plk = bool(plk_pts is not None and len(plk_pts) >= 3)

        return {
            'rib_label': ctx.get('rib_label', 'Rib'),
            'mat_rib': mat_rib,
            'mat_plank': mat_plank,
            'mat_str': mat_str,
            'E': self._estimate_youngs_modulus(mat_rib, 'rib', 15.0),
            'thick': rib_thick,
            'str_enabled': bool(ctx.get('stringer_active', has_str)),
            'str_L': wing_span,
            'str_a': y_local,
            'str_E': self._estimate_youngs_modulus(mat_str, 'stringer', 10000.0),
            'plank_enabled': bool(ctx.get('plank_active', has_plk)),
            'plank_E': self._estimate_youngs_modulus(mat_plank, 'plank', 3000.0),
            'plank_width': rib_spacing,
        }

    def _build_ui(self):
        defaults = self._resolve_initial_defaults()

        root_lay = QVBoxLayout(self)
        root_lay.setContentsMargins(10, 10, 10, 10)
        root_lay.setSpacing(8)

        # 1. コントロールパネル
        grp_ctrl = QGroupBox("FEA Configuration & Parameters")
        grid = QGridLayout(grp_ctrl)
        grid.setContentsMargins(10, 14, 10, 8)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)

        # Inherited Context Summary
        ctx_text = (
            f"Target: {defaults['rib_label']}  |  "
            f"Rib Mat: {defaults['mat_rib']} (t={defaults['thick']:g}mm)  |  "
            f"Plank Mat: {defaults['mat_plank']}  |  "
            f"Stringer Mat: {defaults['mat_str']}"
        )
        if defaults['str_enabled'] and (defaults['str_a'] <= 0.0 or defaults['str_a'] >= defaults['str_L']):
            ctx_text += "  [Note: End rib (a=0 or L) skips beam spring]"
        lbl_ctx = QLabel(ctx_text)
        lbl_ctx.setStyleSheet("color: #94a3b8; font-size: 11px;")
        grid.addWidget(lbl_ctx, 0, 0, 1, 5)

        # CSV Selection
        grid.addWidget(QLabel("Lift Dist CSV:"), 1, 0, Qt.AlignRight)
        self.txt_csv = QLineEdit()
        grid.addWidget(self.txt_csv, 1, 1, 1, 3)
        btn_browse = QPushButton("Browse")
        btn_browse.clicked.connect(self._browse_csv)
        grid.addWidget(btn_browse, 1, 4)

        # Material Props
        grid.addWidget(QLabel("Young's Modulus E (MPa):"), 2, 0, Qt.AlignRight)
        self.txt_e = QLineEdit(f"{defaults['E']:g}")
        self.txt_e.setToolTip(f"Batch設定マテリアル: {defaults['mat_rib']} から自動推定")
        grid.addWidget(self.txt_e, 2, 1)

        grid.addWidget(QLabel("Poisson's Ratio nu:"), 2, 2, Qt.AlignRight)
        self.txt_nu = QLineEdit("0.3")
        grid.addWidget(self.txt_nu, 2, 3)

        grid.addWidget(QLabel("Rib Thickness (mm):"), 3, 0, Qt.AlignRight)
        self.txt_thick = QLineEdit(f"{defaults['thick']:g}")
        self.txt_thick.setToolTip("Batch設定のリブ厚から自動引き継ぎ")
        grid.addWidget(self.txt_thick, 3, 1)

        grid.addWidget(QLabel("Allowable Stress (MPa):"), 3, 2, Qt.AlignRight)
        self.txt_allow_stress = QLineEdit("10.0")
        grid.addWidget(self.txt_allow_stress, 3, 3)

        # Stringers Checkbox & inputs
        self.chk_str = QCheckBox("Model Stringers as Elastic Springs")
        self.chk_str.setChecked(defaults['str_enabled'])
        grid.addWidget(self.chk_str, 4, 0, 1, 2)

        h_str = QWidget()
        lay_s = QHBoxLayout(h_str)
        lay_s.setContentsMargins(0, 0, 0, 0)
        lay_s.setSpacing(6)
        lay_s.addWidget(QLabel("Span L:"))
        self.txt_str_L = QLineEdit(f"{defaults['str_L']:g}")
        self.txt_str_L.setFixedWidth(65)
        self.txt_str_L.setToolTip("Batch設定の片翼スパン長 (wing_span) から自動引き継ぎ")
        lay_s.addWidget(self.txt_str_L)
        lay_s.addWidget(QLabel("Pos a:"))
        self.txt_str_a = QLineEdit(f"{defaults['str_a']:g}")
        self.txt_str_a.setFixedWidth(65)
        self.txt_str_a.setToolTip("選択中リブのローカルY位置から自動引き継ぎ")
        lay_s.addWidget(self.txt_str_a)
        lay_s.addWidget(QLabel("E (MPa):"))
        self.txt_str_E = QLineEdit(f"{defaults['str_E']:g}")
        self.txt_str_E.setFixedWidth(65)
        self.txt_str_E.setToolTip(f"Batch設定マテリアル: {defaults['mat_str']} から自動推定")
        lay_s.addWidget(self.txt_str_E)
        grid.addWidget(h_str, 4, 2, 1, 3)

        # Planking Checkbox & inputs
        self.chk_plank = QCheckBox("Include Planking (D-Tube Skin)")
        self.chk_plank.setChecked(defaults['plank_enabled'])
        grid.addWidget(self.chk_plank, 5, 0, 1, 2)

        h_plk = QWidget()
        lay_p = QHBoxLayout(h_plk)
        lay_p.setContentsMargins(0, 0, 0, 0)
        lay_p.setSpacing(6)
        lay_p.addWidget(QLabel("Plank E:"))
        self.txt_plank_E = QLineEdit(f"{defaults['plank_E']:g}")
        self.txt_plank_E.setFixedWidth(65)
        self.txt_plank_E.setToolTip(f"Batch設定マテリアル: {defaults['mat_plank']} から自動推定")
        lay_p.addWidget(self.txt_plank_E)
        lay_p.addWidget(QLabel("Rib Spacing:"))
        self.txt_plank_w = QLineEdit(f"{defaults['plank_width']:g}")
        self.txt_plank_w.setFixedWidth(65)
        self.txt_plank_w.setToolTip("y_positions における選択リブの負担間隔から自動計算")
        lay_p.addWidget(self.txt_plank_w)
        grid.addWidget(h_plk, 5, 2, 1, 3)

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

        lay_act.addWidget(QLabel("Disp Scale:"))
        self.combo_scale = QComboBox()
        self.combo_scale.addItems(["Auto (15%)", "1x (True)", "2x", "5x", "10x", "20x", "50x"])
        self.combo_scale.setToolTip("変形描画の拡大率 (Autoは常に翼弦15%サイズに正規化、1xや固定倍率で剛性差を比較可能)")
        self.combo_scale.currentIndexChanged.connect(self._replot)
        lay_act.addWidget(self.combo_scale)

        self.chk_fix_color = QCheckBox("Fix Color to Allowable")
        self.chk_fix_color.setChecked(False)
        self.chk_fix_color.setToolTip("カラーバー上限を Allowable Stress 値に固定")
        self.chk_fix_color.toggled.connect(self._replot)
        lay_act.addWidget(self.chk_fix_color)

        self.lbl_status = QLabel("Ready.")
        self.lbl_status.setMinimumWidth(180)
        self.lbl_status.setStyleSheet("color: #38bdf8; font-weight: bold;")
        lay_act.addWidget(self.lbl_status)
        lay_act.addStretch()

        btn_fit = QPushButton("Fit View")
        btn_fit.clicked.connect(lambda: self.canvas.fit_to_data())
        lay_act.addWidget(btn_fit)

        grid.addWidget(h_act, 6, 0, 1, 5)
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

        # 3. PySide6 ネイティブ QPainter FEA ビューポート
        self.canvas = FEACanvasWidget()
        root_lay.addWidget(self.canvas, stretch=1)

    def _browse_csv(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select Lift Dist CSV", "", "CSV Files (*.csv);;All Files (*.*)")
        if path:
            self.txt_csv.setText(path)

    @staticmethod
    def _clean_num_str(s: str) -> str:
        trans = str.maketrans('０１２３４５６７８９．－＋ｅＥ', '0123456789.-+eE')
        return s.translate(trans).replace(',', '').replace(' ', '').strip()

    def _safe_float(self, txt, default=0.0):
        try:
            return float(self._clean_num_str(txt.text()))
        except Exception:
            return default

    def _parse_float_strict(self, txt, label: str, min_val: float = None) -> float:
        raw = self._clean_num_str(txt.text())
        try:
            val = float(raw)
        except Exception:
            raise ValueError(f"「{label}」の入力値 '{txt.text()}' を数値として読み取れません。")
        if min_val is not None and val < min_val:
            raise ValueError(f"「{label}」は {min_val} 以上である必要があります (現在: {val})。")
        return val

    def _run_analysis(self):
        csv_path = self.txt_csv.text().strip()
        if not csv_path or not os.path.exists(csv_path):
            QMessageBox.critical(self, "Error", "Please select a valid CSV file.")
            return

        try:
            params = {
                'csv_path': csv_path,
                'E': self._parse_float_strict(self.txt_e, "Young's Modulus E", 1e-6),
                'nu': self._parse_float_strict(self.txt_nu, "Poisson's Ratio nu", 0.0),
                'thick': self._parse_float_strict(self.txt_thick, "Rib Thickness", 1e-6),
                'allow_stress': self._parse_float_strict(self.txt_allow_stress, "Allowable Stress", 1e-6),
                'str_enabled': self.chk_str.isChecked(),
                'str_L': self._parse_float_strict(self.txt_str_L, "Span L", 1e-6) if self.chk_str.isChecked() else self._safe_float(self.txt_str_L, 1000.0),
                'str_a': self._parse_float_strict(self.txt_str_a, "Pos a", 0.0) if self.chk_str.isChecked() else self._safe_float(self.txt_str_a, 500.0),
                'str_E': self._parse_float_strict(self.txt_str_E, "Stringer E", 0.0) if self.chk_str.isChecked() else self._safe_float(self.txt_str_E, 10000.0),
                'plank_enabled': self.chk_plank.isChecked(),
                'plank_E': self._parse_float_strict(self.txt_plank_E, "Plank E", 1e-6) if self.chk_plank.isChecked() else self._safe_float(self.txt_plank_E, 3000.0),
                'plank_width': self._parse_float_strict(self.txt_plank_w, "Rib Spacing", 1e-6) if self.chk_plank.isChecked() else self._safe_float(self.txt_plank_w, 100.0),
            }
        except ValueError as e:
            QMessageBox.warning(self, "Invalid Parameter", str(e))
            return

        self.btn_run.setEnabled(False)
        self.lbl_status.setText("Starting analysis...")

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
        self.last_mat_summary = data.get('mat_summary', '')
        self._plot_results(
            data['disp'], data['stress'], data['rf'], data['loads'],
            allow_stress=data['allow_stress'], thick=data['thick']
        )
        self.lbl_status.setText("Analysis Complete.")

    def _replot(self):
        if self.last_disp is not None and self.canvas.has_data:
            allow_s = self._safe_float(self.txt_allow_stress, 10.0)
            self.canvas.update_display_options(
                disp_scale_mode=self.combo_scale.currentText(),
                fix_color=self.chk_fix_color.isChecked(),
                show_rf_arrows=self.chk_rf.isChecked(),
                allow_stress=allow_s
            )

    def _plot_results(self, disp, stress, rf, loads=None, allow_stress=10.0, thick=5.0):
        self.last_disp = disp
        self.last_stress = stress
        self.last_rf = rf
        self.last_loads = loads or {}

        coords = self.engine.mesh_data['nodeCoords']
        tri_nodes = self.engine.mesh_data['triNodes']
        tags = self.engine.mesh_data['nodeTags']

        ux = np.zeros(len(coords))
        uy = np.zeros(len(coords))
        tag_to_idx = {int(tag): i for i, tag in enumerate(tags)}

        for tag, (dx, dy, dz) in disp.items():
            idx = tag_to_idx.get(int(tag))
            if idx is not None:
                ux[idx] = dx
                uy[idx] = dy

        chord = (
            float(np.max(coords[:, 0]) - np.min(coords[:, 0]))
            if len(coords) > 0
            else (self.rib_params.get('chord', 100.0) if isinstance(self.rib_params, dict) else getattr(self.rib_params, 'chord', 100.0))
        )

        # tag -> 0-based index への高速マッピング
        max_tag = int(np.max(tags)) if len(tags) > 0 else 0
        if len(tri_nodes) > 0 and max_tag >= int(np.max(tri_nodes)) and int(np.min(tri_nodes)) >= 0:
            lut = np.zeros(max_tag + 1, dtype=np.int32)
            for i, t in enumerate(tags):
                lut[int(t)] = i
            tri_idx = lut[tri_nodes]
        else:
            tri_idx = np.zeros_like(tri_nodes, dtype=np.int32)
            for i, row in enumerate(tri_nodes):
                for j, t in enumerate(row):
                    tri_idx[i, j] = tag_to_idx.get(int(t), 0)

        tri_tags = self.engine.mesh_data['triTags']
        element_stress = np.array([stress.get(int(t), 0.0) for t in tri_tags], dtype=float)

        node_stress = np.zeros(len(coords), dtype=float)
        node_count = np.zeros(len(coords), dtype=float)
        if len(tri_idx) > 0:
            for j in range(3):
                np.add.at(node_stress, tri_idx[:, j], element_stress)
                np.add.at(node_count, tri_idx[:, j], 1.0)
        valid = node_count > 0
        node_stress[valid] /= node_count[valid]

        self.canvas.set_results(
            coords=coords,
            tri_idx=tri_idx,
            element_stress=element_stress,
            ux=ux,
            uy=uy,
            loads=self.last_loads,
            rf=rf,
            node_tags=tags,
            node_stress=node_stress,
            c_m=getattr(self.rib_result, 'c_m', None),
            c_r=getattr(self.rib_result, 'c_r', None),
            chord=chord,
            allow_stress=allow_stress,
            disp_scale_mode=self.combo_scale.currentText() if hasattr(self, 'combo_scale') else "Auto (15%)",
            fix_color=self.chk_fix_color.isChecked() if hasattr(self, 'chk_fix_color') else False,
            show_rf_arrows=self.chk_rf.isChecked() if hasattr(self, 'chk_rf') else True,
            mat_summary=getattr(self, 'last_mat_summary', ''),
            reset_view=True
        )
        self._update_rf_labels(rf, thick)

    def _update_rf_labels(self, rf, thick):
        node_coords = self.engine.mesh_data['nodeCoords']
        node_tags = self.engine.mesh_data['nodeTags']
        c_m = getattr(self.rib_result, 'c_m', None)
        c_r = getattr(self.rib_result, 'c_r', None)

        def _spar_perimeter(attr_name, hole_attr, param_key):
            if hasattr(self.rib_result, attr_name):
                r = float(getattr(self.rib_result, attr_name).get('radius', 10.0))
                return 2.0 * np.pi * r
            hole_pts = getattr(self.rib_result, hole_attr, None)
            if hole_pts is not None and len(hole_pts) >= 3:
                hp = np.asarray(hole_pts, dtype=float)
                closed = np.vstack([hp, hp[0]]) if not np.allclose(hp[0], hp[-1]) else hp
                segs = np.diff(closed, axis=0)
                return float(np.sum(np.hypot(segs[:, 0], segs[:, 1])))
            if isinstance(self.rib_params, dict) and param_key in self.rib_params:
                return float(np.pi * float(self.rib_params[param_key]))
            return 2.0 * np.pi * 10.0

        perim_main = _spar_perimeter('main_spar_params', 'hole_m', 'spar_hole_dia')
        perim_rear = _spar_perimeter('rear_spar_params', 'hole_r', 'rear_spar_dia')

        total_rf_main = np.zeros(2)
        total_rf_rear = np.zeros(2)

        for tag, force in rf.items():
            idx_arr = np.where(node_tags == tag)[0]
            if len(idx_arr) > 0:
                coord = node_coords[idx_arr[0]]
                dm = float(np.hypot(coord[0] - c_m[0], coord[1] - c_m[1])) if c_m is not None else float('inf')
                dr = float(np.hypot(coord[0] - c_r[0], coord[1] - c_r[1])) if c_r is not None else float('inf')
                if dm <= dr and np.isfinite(dm):
                    total_rf_main += force
                elif np.isfinite(dr):
                    total_rf_rear += force

        area_main = perim_main * thick
        area_rear = perim_rear * thick

        Fm_mag = float(np.linalg.norm(total_rf_main))
        Fr_mag = float(np.linalg.norm(total_rf_rear))
        tau_m = Fm_mag / area_main if area_main > 0 else 0.0
        tau_r = Fr_mag / area_rear if area_rear > 0 else 0.0

        self.lbl_rf_main.setText(f"Main Spar (Force / Shear): {Fm_mag:.1f} N / {tau_m:.3f} MPa")
        self.lbl_rf_rear.setText(f"Rear Spar (Force / Shear): {Fr_mag:.1f} N / {tau_r:.3f} MPa")

    def closeEvent(self, event):
        if hasattr(self, 'canvas') and hasattr(self.canvas, 'stop_timers'):
            self.canvas.stop_timers()
        super().closeEvent(event)
