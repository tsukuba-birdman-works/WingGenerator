#!/usr/bin/env python3
"""
PySide6 (Qt6) による CalculiX FEA 解析ウィンドウ
翼型リブの空力荷重（揚力分布）、スパー反力、変形形状、ミーゼス応力解析
"""

import os
import sys
import atexit
import shutil
import tempfile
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
from core.aero_engine import generate_aero_pressure_distribution, save_lift_distribution_csv
from ui.fea_cad_widget import FEACanvasWidget
from ui.aero_cp_dialog import AeroCpPreviewDialog
from ui.theme import (
    apply_app_theme,
    create_theme_toggle_button,
    set_button_cta,
    set_widget_role,
)


class AnalysisWorker(QObject):
    finished = Signal(dict)
    error = Signal(str)
    status = Signal(str)

    def __init__(self, engine, rib_result, rib_params, work_dir, params, rib_context=None):
        super().__init__()
        self.engine = engine
        self.rib_result = rib_result
        self.rib_params = rib_params
        self.rib_context = rib_context or {}
        self.work_dir = work_dir
        self.params = params

    def _safe_emit(self, sig, *args):
        try:
            sig.emit(*args)
        except RuntimeError:
            pass

    def run(self):
        try:
            load_mode = self.params.get('load_mode', 'csv')
            aero_out = None
            if load_mode == 'aero':
                self._safe_emit(self.status, "Computing Aero Pressure (XFOIL / Panel)...")
                aero_cfg = self.params['aero_cfg']
                aero_out = generate_aero_pressure_distribution(
                    rib_params=self.rib_params,
                    rib_result=self.rib_result,
                    rib_context=self.rib_context,
                    velocity_ms=aero_cfg['velocity_ms'],
                    aoa_deg=aero_cfg['aoa_deg'],
                    rho_kg_m3=aero_cfg['rho_kg_m3'],
                    nu_m2_s=aero_cfg['nu_m2_s'],
                    load_factor_g=aero_cfg['load_factor_g'],
                    rib_spacing_mm=aero_cfg['rib_spacing_mm'],
                    rib_thickness_mm=self.params['thick'],
                    scale_to_rib_spacing=aero_cfg['scale_to_rib_spacing'],
                    apply_washout=aero_cfg['apply_washout'],
                    solver_mode=aero_cfg['solver_mode'],
                )
                self.engine.lift_dist = aero_out['lift_dist']
            else:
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

            rc_params = {
                'enabled': self.params.get('rc_enabled', False),
                'E': self.params.get('rc_E', 70000.0),
                'thick': self.params.get('rc_thick', 0.2),
                'width': self.params.get('rc_width', 6.0),
            }
            rc_cap_pts_list = getattr(self.rib_result, 'rc_cap_pts_list', None)

            chord_ref_pts = getattr(self.rib_result, 'final_rib_orig', None)

            self._safe_emit(self.status, "Generating Mesh & INP...")
            inp_path = self.engine.generate_fea_model(
                poly, spar_centers, chord, mat_props, thick,
                stringer_pts_list=stringer_pts_list,
                stringer_params=stringer_params,
                plank_poly=plank_poly,
                plank_params=plank_params,
                spar_hole_polygons=spar_hole_polygons if spar_hole_polygons else None,
                chord_ref_pts=chord_ref_pts,
                rib_cap_pts_list=rc_cap_pts_list,
                rib_cap_params=rc_params,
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
            if self.params.get('rc_enabled') and self.engine.mesh_data.get('ribCapTags'):
                mat_parts.append(
                    f"Cap E={self.params['rc_E']:g}MPa ({self.params['rc_thick']:g}x{self.params['rc_width']:g}mm)"
                )
            if self.params['str_enabled']:
                mat_parts.append(f"Str E={self.params['str_E']:g}MPa")
            if aero_out is not None:
                am = aero_out['meta']
                mat_parts.append(
                    f"Aero({am['solver']}: V={am['velocity_ms']:g}m/s, AoA={am['aoa_eff_deg']:g}deg, CL={am['cl']:.2f}, {am['load_factor_g']:g}G)"
                )

            self._safe_emit(self.finished, {
                'disp': disp,
                'stress': stress,
                'rf': rf,
                'loads': loads,
                'allow_stress': self.params['allow_stress'],
                'thick': thick,
                'mat_summary': ", ".join(mat_parts),
                'aero_out': aero_out,
            })
        except Exception as e:
            self._safe_emit(self.error, str(e))


class PySideFEAWindow(QDialog):
    """PySide6版 CalculiX FEA 解析ウィンドウ"""

    def __init__(self, parent, rib_result, rib_params, work_dir=None, rib_context=None, cleanup_on_close=None):
        super().__init__(parent)
        self.rib_result = rib_result
        self.rib_params = rib_params
        self.rib_context = rib_context or {}
        self._cleaned_up = False
        self._worker_thread = None
        if work_dir is None:
            self._owned_temp_dir = tempfile.mkdtemp(prefix="winggen_fea_")
            self.work_dir = self._owned_temp_dir
            self._cleanup_on_close = True if cleanup_on_close is None else bool(cleanup_on_close)
        else:
            self._owned_temp_dir = None
            self.work_dir = os.path.abspath(work_dir)
            self._cleanup_on_close = False if cleanup_on_close is None else bool(cleanup_on_close)
        self.engine = RibFEAEngine(work_dir=self.work_dir)
        atexit.register(self._cleanup_temp_files)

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

        apply_app_theme(widget=self)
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
        rc_pts = getattr(self.rib_result, 'rc_cap_pts_list', None)
        has_str = bool(str_pts is not None and len(str_pts) > 0)
        has_plk = bool(plk_pts is not None and len(plk_pts) >= 3)
        has_rc = bool(
            isinstance(rc_pts, (tuple, list)) and any(len(g) > 0 for g in rc_pts if g is not None)
        )

        mat_rc = ctx.get('mat_rib_caps') or p.get('mat_rib_caps', 'Carbon (Gloss)')
        rc1_act = bool(ctx.get('rc1_act', p.get('rc1_act', False)))
        rc2_act = bool(ctx.get('rc2_act', p.get('rc2_act', False)))
        rc_thick = float(ctx.get('rc1_thick', p.get('rc1_thick', 0.2)) if rc1_act or not rc2_act else ctx.get('rc2_thick', p.get('rc2_thick', 0.2)))
        rc_width = float(ctx.get('rc1_width', p.get('rc1_width', 6.0)) if rc1_act or not rc2_act else ctx.get('rc2_width', p.get('rc2_width', 6.0)))

        chord_val = ctx.get('chord')
        if chord_val is None:
            ref_pts = getattr(self.rib_result, 'final_rib_orig', None)
            if ref_pts is None or len(ref_pts) < 2:
                ref_pts = getattr(self.rib_result, 'final_rib_mod', None)
            if ref_pts is not None and len(ref_pts) >= 2:
                arr_c = np.asarray(ref_pts, dtype=float)
                chord_val = float(np.max(arr_c[:, 0]) - np.min(arr_c[:, 0]))
            else:
                chord_val = 1000.0

        return {
            'rib_label': ctx.get('rib_label', 'Rib'),
            'mat_rib': mat_rib,
            'mat_plank': mat_plank,
            'mat_str': mat_str,
            'mat_rc': mat_rc,
            'E': self._estimate_youngs_modulus(mat_rib, 'rib', 15.0),
            'thick': rib_thick,
            'chord': float(chord_val),
            'washout_deg': float(ctx.get('washout_deg', 0.0)),
            'blend_ratio': float(ctx.get('blend_ratio', 0.0)),
            'file1': ctx.get('file1') or p.get('file1', ''),
            'file2': ctx.get('file2') or p.get('file2', ''),
            'str_enabled': bool(ctx.get('stringer_active', has_str)),
            'str_L': wing_span,
            'str_a': y_local,
            'str_E': self._estimate_youngs_modulus(mat_str, 'stringer', 10000.0),
            'plank_enabled': bool(ctx.get('plank_active', has_plk)),
            'plank_E': self._estimate_youngs_modulus(mat_plank, 'plank', 3000.0),
            'plank_width': rib_spacing,
            'has_rc': has_rc,
            'rc_enabled': bool(ctx.get('rc_active', has_rc) and has_rc),
            'rc_E': self._estimate_youngs_modulus(mat_rc, 'rib_cap', 70000.0),
            'rc_thick': rc_thick,
            'rc_width': rc_width,
        }

    def _build_ui(self):
        defaults = self._resolve_initial_defaults()
        self._defaults = defaults
        self.last_aero_result = None

        root_lay = QVBoxLayout(self)
        root_lay.setContentsMargins(10, 10, 10, 10)
        root_lay.setSpacing(8)

        # 1. コントロールパネル
        grp_ctrl = QGroupBox("FEA Configuration && Parameters")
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
        set_widget_role(lbl_ctx, "muted")
        grid.addWidget(lbl_ctx, 0, 0, 1, 5)

        # Load Source Mode Switcher
        grid.addWidget(QLabel("Load Source:"), 1, 0, Qt.AlignRight)
        h_mode = QWidget()
        lay_mode = QHBoxLayout(h_mode)
        lay_mode.setContentsMargins(0, 0, 0, 0)
        lay_mode.setSpacing(10)
        self.combo_load_mode = QComboBox()
        self.combo_load_mode.addItems([
            "Lift Dist CSV",
            "Experimental: Airfoil + Airspeed (Cp Auto-Gen)",
        ])
        self.combo_load_mode.setToolTip("CSV読み込み または 翼型・迎角・機速からの空力圧力自動生成を選択")
        self.combo_load_mode.currentIndexChanged.connect(self._on_load_mode_changed)
        lay_mode.addWidget(self.combo_load_mode)

        f1_name = os.path.basename(defaults['file1']) if defaults['file1'] else "contour"
        f2_name = os.path.basename(defaults['file2']) if defaults['file2'] else ""
        foil_txt = f"Airfoil: {f1_name}"
        if f2_name and defaults['file2'] != defaults['file1'] and defaults['blend_ratio'] > 0.0:
            foil_txt += f" + {f2_name} ({defaults['blend_ratio']:.0%})"
        foil_txt += f"  |  c={defaults['chord']:.1f}mm, washout={defaults['washout_deg']:g}deg"
        lbl_foil_ref = QLabel(foil_txt)
        set_widget_role(lbl_foil_ref, "muted")
        lay_mode.addWidget(lbl_foil_ref)
        lay_mode.addStretch()
        grid.addWidget(h_mode, 1, 1, 1, 4)

        # CSV Selection Panel (Row 2)
        self.csv_panel = QWidget()
        lay_csv = QHBoxLayout(self.csv_panel)
        lay_csv.setContentsMargins(0, 0, 0, 0)
        lay_csv.setSpacing(8)
        lay_csv.addWidget(QLabel("Lift Dist CSV:"))
        self.txt_csv = QLineEdit()
        lay_csv.addWidget(self.txt_csv, stretch=1)
        btn_browse = QPushButton("Browse")
        btn_browse.clicked.connect(self._browse_csv)
        lay_csv.addWidget(btn_browse)
        grid.addWidget(self.csv_panel, 2, 0, 1, 5)

        # Experimental Airfoil + Airspeed Panel (Row 3)
        self.aero_panel = QWidget()
        lay_aero_v = QVBoxLayout(self.aero_panel)
        lay_aero_v.setContentsMargins(0, 2, 0, 2)
        lay_aero_v.setSpacing(4)

        row_a1 = QHBoxLayout()
        row_a1.setContentsMargins(0, 0, 0, 0)
        row_a1.setSpacing(6)
        row_a1.addWidget(QLabel("Airspeed V (m/s):"))
        self.txt_aero_v = QLineEdit("8.0")
        self.txt_aero_v.setFixedWidth(58)
        row_a1.addWidget(self.txt_aero_v)

        row_a1.addWidget(QLabel("AoA (deg):"))
        self.txt_aero_aoa = QLineEdit("3.0")
        self.txt_aero_aoa.setFixedWidth(54)
        row_a1.addWidget(self.txt_aero_aoa)

        row_a1.addWidget(QLabel("Load Factor (G):"))
        self.txt_aero_nz = QLineEdit("1.0")
        self.txt_aero_nz.setFixedWidth(50)
        self.txt_aero_nz.setToolTip("荷重倍数 nz [G]（例: 定常水平 1.0G、制限荷重 3.5〜3.8G）")
        row_a1.addWidget(self.txt_aero_nz)

        row_a1.addWidget(QLabel("Solver:"))
        self.combo_aero_solver = QComboBox()
        self.combo_aero_solver.addItems(["Auto (XFOIL -> Panel)", "XFOIL (Viscous)", "Panel (NumPy Inviscid)"])
        self.combo_aero_solver.setToolTip("XFOIL（粘性境界層解析）を優先し、利用不可時は純Pythonパネル法へフォールバック")
        row_a1.addWidget(self.combo_aero_solver)
        row_a1.addStretch()
        lay_aero_v.addLayout(row_a1)

        row_a2 = QHBoxLayout()
        row_a2.setContentsMargins(0, 0, 0, 0)
        row_a2.setSpacing(8)
        row_a2.addWidget(QLabel("rho (kg/m^3):"))
        self.txt_aero_rho = QLineEdit("1.225")
        self.txt_aero_rho.setFixedWidth(58)
        row_a2.addWidget(self.txt_aero_rho)

        self.chk_aero_spacing = QCheckBox("Scale by Rib Spacing")
        self.chk_aero_spacing.setChecked(True)
        self.chk_aero_spacing.setToolTip("圧力を (Rib Spacing / Rib Thickness) 倍してリブ1枚の負担幅分の空力荷重を再現")
        row_a2.addWidget(self.chk_aero_spacing)

        self.chk_aero_washout = QCheckBox("Subtract Washout")
        self.chk_aero_washout.setChecked(False)
        self.chk_aero_washout.setToolTip("翼根/翼端ねじり下げ角（正=前縁下がり）を局所実効迎角から差し引く (AoA_eff = AoA - washout)")
        row_a2.addWidget(self.chk_aero_washout)

        btn_aero_prev = QPushButton("Preview Cp")
        btn_aero_prev.clicked.connect(self._preview_aero_cp)
        row_a2.addWidget(btn_aero_prev)

        btn_aero_csv = QPushButton("Export CSV")
        btn_aero_csv.clicked.connect(self._export_aero_csv)
        row_a2.addWidget(btn_aero_csv)
        row_a2.addStretch()
        lay_aero_v.addLayout(row_a2)

        self.lbl_aero_info = QLabel("Ready to compute Cp(x/c) from local airfoil geometry.")
        set_widget_role(self.lbl_aero_info, "muted")
        lay_aero_v.addWidget(self.lbl_aero_info)

        self.aero_panel.setVisible(False)
        grid.addWidget(self.aero_panel, 3, 0, 1, 5)

        # Material Props
        grid.addWidget(QLabel("Young's Modulus E (MPa):"), 4, 0, Qt.AlignRight)
        self.txt_e = QLineEdit(f"{defaults['E']:g}")
        self.txt_e.setToolTip(f"Batch設定マテリアル: {defaults['mat_rib']} から自動推定")
        grid.addWidget(self.txt_e, 4, 1)

        grid.addWidget(QLabel("Poisson's Ratio nu:"), 4, 2, Qt.AlignRight)
        self.txt_nu = QLineEdit("0.3")
        grid.addWidget(self.txt_nu, 4, 3)

        grid.addWidget(QLabel("Rib Thickness (mm):"), 5, 0, Qt.AlignRight)
        self.txt_thick = QLineEdit(f"{defaults['thick']:g}")
        self.txt_thick.setToolTip("Batch設定のリブ厚から自動引き継ぎ")
        grid.addWidget(self.txt_thick, 5, 1)

        grid.addWidget(QLabel("Allowable Stress (MPa):"), 5, 2, Qt.AlignRight)
        self.txt_allow_stress = QLineEdit("10.0")
        grid.addWidget(self.txt_allow_stress, 5, 3)

        # Stringers Checkbox & inputs
        self.chk_str = QCheckBox("Model Stringers as Elastic Springs")
        self.chk_str.setChecked(defaults['str_enabled'])
        grid.addWidget(self.chk_str, 6, 0, 1, 2)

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
        grid.addWidget(h_str, 6, 2, 1, 3)

        # Planking Checkbox & inputs
        self.chk_plank = QCheckBox("Include Planking (D-Tube Skin)")
        self.chk_plank.setChecked(defaults['plank_enabled'])
        grid.addWidget(self.chk_plank, 7, 0, 1, 2)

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
        grid.addWidget(h_plk, 7, 2, 1, 3)

        # Rib Caps Checkbox & inputs
        self.chk_rc = QCheckBox("Include Rib Caps (Strip Skin)")
        self.chk_rc.setChecked(defaults['rc_enabled'])
        if not defaults['has_rc']:
            self.chk_rc.setEnabled(False)
            self.chk_rc.setToolTip("Batch設定でリブキャップ (RC1/RC2) が有効になっていません。")
        else:
            self.chk_rc.setToolTip("外周輪郭に沿ったリブキャップ (T3D2膜要素, A = Thick x Width) の曲げ・軸剛性寄与を含める")
        grid.addWidget(self.chk_rc, 8, 0, 1, 2)

        h_rc = QWidget()
        lay_rc = QHBoxLayout(h_rc)
        lay_rc.setContentsMargins(0, 0, 0, 0)
        lay_rc.setSpacing(6)
        lay_rc.addWidget(QLabel("Cap E (MPa):"))
        self.txt_rc_E = QLineEdit(f"{defaults['rc_E']:g}")
        self.txt_rc_E.setFixedWidth(68)
        self.txt_rc_E.setToolTip(f"Batch設定マテリアル: {defaults['mat_rc']} から自動推定")
        lay_rc.addWidget(self.txt_rc_E)
        lay_rc.addWidget(QLabel("Thick:"))
        self.txt_rc_thick = QLineEdit(f"{defaults['rc_thick']:g}")
        self.txt_rc_thick.setFixedWidth(50)
        self.txt_rc_thick.setToolTip("リブキャップ半径方向厚み (mm)")
        lay_rc.addWidget(self.txt_rc_thick)
        lay_rc.addWidget(QLabel("Width:"))
        self.txt_rc_width = QLineEdit(f"{defaults['rc_width']:g}")
        self.txt_rc_width.setFixedWidth(50)
        self.txt_rc_width.setToolTip("リブキャップ翼幅方向幅 (mm)")
        lay_rc.addWidget(self.txt_rc_width)
        grid.addWidget(h_rc, 8, 2, 1, 3)

        # Action bar
        h_act = QWidget()
        lay_act = QHBoxLayout(h_act)
        lay_act.setContentsMargins(0, 0, 0, 0)
        lay_act.setSpacing(12)

        self.btn_run = QPushButton("Run Analysis")
        set_button_cta(self.btn_run, "blue")
        self.btn_run.setMinimumHeight(28)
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
        set_widget_role(self.lbl_status, "accent")
        self.lbl_status.setStyleSheet("font-weight: bold;")
        lay_act.addWidget(self.lbl_status)
        lay_act.addStretch()

        btn_theme = create_theme_toggle_button(self, compact=True)
        lay_act.addWidget(btn_theme)

        btn_fit = QPushButton("Fit View")
        btn_fit.clicked.connect(lambda: self.canvas.fit_to_data())
        lay_act.addWidget(btn_fit)

        grid.addWidget(h_act, 9, 0, 1, 5)
        root_lay.addWidget(grp_ctrl)

        for w in [self.txt_aero_v, self.txt_aero_aoa, self.txt_aero_nz, self.txt_aero_rho, self.txt_plank_w, self.txt_thick]:
            w.textChanged.connect(self._update_aero_hint)
        self.chk_aero_spacing.toggled.connect(self._update_aero_hint)
        self.chk_aero_washout.toggled.connect(self._update_aero_hint)
        self._update_aero_hint()

        # 2. 接着接合部せん断応力 & リブキャップ応力パネル
        self.grp_rf = QGroupBox("Adhesive Joint Stress (Spar) && Components")
        lay_rf = QGridLayout(self.grp_rf)
        lay_rf.setContentsMargins(10, 10, 10, 6)
        self.lbl_rf_main = QLabel("Main Spar (Force / Shear): -")
        self.lbl_rf_rear = QLabel("Rear Spar (Force / Shear): -")
        self.lbl_rc_stress = QLabel("Rib Cap Max Axial Stress: -")
        lay_rf.addWidget(self.lbl_rf_main, 0, 0)
        lay_rf.addWidget(self.lbl_rf_rear, 0, 1)
        lay_rf.addWidget(self.lbl_rc_stress, 0, 2)
        root_lay.addWidget(self.grp_rf)

        # 3. PySide6 ネイティブ QPainter FEA ビューポート
        self.canvas = FEACanvasWidget()
        root_lay.addWidget(self.canvas, stretch=1)

    def _on_load_mode_changed(self, idx: int):
        is_aero = (idx == 1)
        self.csv_panel.setVisible(not is_aero)
        self.aero_panel.setVisible(is_aero)
        if is_aero:
            self._update_aero_hint()

    def _update_aero_hint(self):
        v = self._safe_float(self.txt_aero_v, 0.0)
        aoa = self._safe_float(self.txt_aero_aoa, 0.0)
        rho = self._safe_float(self.txt_aero_rho, 1.225)
        nz = self._safe_float(self.txt_aero_nz, 1.0)
        spacing = self._safe_float(self.txt_plank_w, self._defaults['plank_width'])
        thick = self._safe_float(self.txt_thick, self._defaults['thick'])
        c_m = self._defaults['chord'] * 1e-3
        aoa_eff = aoa - self._defaults['washout_deg'] if self.chk_aero_washout.isChecked() else aoa

        if v > 0 and rho > 0 and thick > 0:
            re_est = v * c_m / 1.5e-5
            q_pa = 0.5 * rho * v * v
            w_scale = (spacing / thick) if self.chk_aero_spacing.isChecked() else 1.0
            set_widget_role(self.lbl_aero_info, "muted")
            self.lbl_aero_info.setStyleSheet("")
            self.lbl_aero_info.setText(
                f"Conditions: AoA_eff={aoa_eff:g} deg  |  Re={re_est:,.0f}  |  q={q_pa:.2f} Pa  |  "
                f"Width Scale={w_scale:.2f}x ({nz:g}G)  — Click 'Preview Cp' or 'Run Analysis'"
            )

    def _format_aero_summary(self, aero_out: dict):
        m = aero_out['meta']
        text = (
            f"[{m['solver']}]  AoA_eff={m['aoa_eff_deg']:g} deg  |  Re={m['reynolds']:,.0f}  |  q={m['q_pa']:.2f} Pa  |  "
            f"CL={m['cl']:.3f}, CD={m['cd']:.4f}  |  Bay Lift: 1G={m['lift_1g_N']:.2f} N, {m['load_factor_g']:g}G={m['lift_scaled_N']:.2f} N"
        )
        self.lbl_aero_info.setStyleSheet("font-weight: bold;")
        if m.get('warning'):
            set_widget_role(self.lbl_aero_info, "warning")
            text += f"  ({m['warning']})"
        else:
            set_widget_role(self.lbl_aero_info, "accent")
        self.lbl_aero_info.setText(text)

    def _collect_aero_params(self) -> dict:
        solver_idx = self.combo_aero_solver.currentIndex()
        solver_map = {0: 'auto', 1: 'xfoil', 2: 'panel'}
        return {
            'velocity_ms': self._parse_float_strict(self.txt_aero_v, "Airspeed V (m/s)", 0.1),
            'aoa_deg': self._parse_float_strict(self.txt_aero_aoa, "AoA (deg)"),
            'load_factor_g': self._parse_float_strict(self.txt_aero_nz, "Load Factor (G)", 0.01),
            'rho_kg_m3': self._parse_float_strict(self.txt_aero_rho, "Air Density rho", 1e-4),
            'nu_m2_s': 1.5e-5,
            'rib_spacing_mm': self._parse_float_strict(self.txt_plank_w, "Rib Spacing", 1e-6),
            'scale_to_rib_spacing': self.chk_aero_spacing.isChecked(),
            'apply_washout': self.chk_aero_washout.isChecked(),
            'solver_mode': solver_map.get(solver_idx, 'auto'),
        }

    def _compute_aero_now(self) -> dict:
        cfg = self._collect_aero_params()
        thick = self._parse_float_strict(self.txt_thick, "Rib Thickness", 1e-6)
        aero_out = generate_aero_pressure_distribution(
            rib_params=self.rib_params,
            rib_result=self.rib_result,
            rib_context=self.rib_context,
            velocity_ms=cfg['velocity_ms'],
            aoa_deg=cfg['aoa_deg'],
            rho_kg_m3=cfg['rho_kg_m3'],
            nu_m2_s=cfg['nu_m2_s'],
            load_factor_g=cfg['load_factor_g'],
            rib_spacing_mm=cfg['rib_spacing_mm'],
            rib_thickness_mm=thick,
            scale_to_rib_spacing=cfg['scale_to_rib_spacing'],
            apply_washout=cfg['apply_washout'],
            solver_mode=cfg['solver_mode'],
        )
        self.last_aero_result = aero_out
        self._format_aero_summary(aero_out)
        return aero_out

    def _preview_aero_cp(self):
        try:
            self.lbl_status.setText("Computing Cp preview...")
            aero_out = self._compute_aero_now()
            self.lbl_status.setText("Cp Preview Ready.")
            dlg = AeroCpPreviewDialog(aero_out, self)
            dlg.exec()
        except ValueError as e:
            QMessageBox.warning(self, "Invalid Parameter", str(e))
            self.lbl_status.setText("Ready.")
        except Exception as e:
            QMessageBox.critical(self, "Aero Calculation Error", f"Failed to compute aerodynamic pressure:\n{e}")
            self.lbl_status.setText("Aero failed.")

    def _export_aero_csv(self):
        try:
            aero_out = self._compute_aero_now()
        except ValueError as e:
            QMessageBox.warning(self, "Invalid Parameter", str(e))
            return
        except Exception as e:
            QMessageBox.critical(self, "Aero Calculation Error", f"Failed to compute aerodynamic pressure:\n{e}")
            return

        path, _ = QFileDialog.getSaveFileName(
            self, "Save Generated Lift Dist CSV", "aero_lift_distribution.csv", "CSV Files (*.csv);;All Files (*.*)"
        )
        if path:
            save_lift_distribution_csv(path, aero_out['lift_dist'])
            self.lbl_status.setText(f"Saved CSV: {os.path.basename(path)}")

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
        is_aero = (self.combo_load_mode.currentIndex() == 1)
        csv_path = self.txt_csv.text().strip()
        if not is_aero and (not csv_path or not os.path.exists(csv_path)):
            QMessageBox.critical(self, "Error", "Please select a valid CSV file.")
            return

        try:
            params = {
                'load_mode': 'aero' if is_aero else 'csv',
                'csv_path': csv_path,
                'aero_cfg': self._collect_aero_params() if is_aero else None,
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
                'rc_enabled': self.chk_rc.isChecked(),
                'rc_E': self._parse_float_strict(self.txt_rc_E, "Rib Cap E", 1e-6) if self.chk_rc.isChecked() else self._safe_float(self.txt_rc_E, 70000.0),
                'rc_thick': self._parse_float_strict(self.txt_rc_thick, "Rib Cap Thick", 1e-6) if self.chk_rc.isChecked() else self._safe_float(self.txt_rc_thick, 0.2),
                'rc_width': self._parse_float_strict(self.txt_rc_width, "Rib Cap Width", 1e-6) if self.chk_rc.isChecked() else self._safe_float(self.txt_rc_width, 6.0),
            }
        except ValueError as e:
            QMessageBox.warning(self, "Invalid Parameter", str(e))
            return

        self.btn_run.setEnabled(False)
        self.lbl_status.setText("Starting analysis...")

        self.worker = AnalysisWorker(
            self.engine, self.rib_result, self.rib_params, self.work_dir, params, rib_context=self.rib_context
        )
        self.worker.status.connect(self.lbl_status.setText)
        self.worker.error.connect(self._on_worker_error)
        self.worker.finished.connect(self._on_worker_finished)

        self._worker_thread = threading.Thread(target=self.worker.run, daemon=True)
        self._worker_thread.start()

    def _on_worker_error(self, err_msg):
        self.btn_run.setEnabled(True)
        self.lbl_status.setText("Analysis failed.")
        QMessageBox.critical(self, "Analysis Error", f"CalculiX analysis error:\n{err_msg}")

    def _on_worker_finished(self, data):
        self.btn_run.setEnabled(True)
        self.lbl_status.setText("Plotting results...")
        self.last_mat_summary = data.get('mat_summary', '')
        aero_out = data.get('aero_out')
        if aero_out is not None:
            self.last_aero_result = aero_out
            self._format_aero_summary(aero_out)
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

        rib_cap_tags = self.engine.mesh_data.get('ribCapTags', [])
        rib_cap_pairs = self.engine.mesh_data.get('ribCapNodePairs', [])
        if rib_cap_tags:
            rc_max = max((float(stress.get(int(t), 0.0)) for t in rib_cap_tags), default=0.0)
            self.lbl_rc_stress.setText(f"Rib Cap Max Axial Stress: {rc_max:.3f} MPa ({len(rib_cap_tags)} segs)")
        else:
            self.lbl_rc_stress.setText("Rib Cap Max Axial Stress: -")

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
            rib_cap_pairs=rib_cap_pairs,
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

    def _cleanup_temp_files(self):
        if self._cleaned_up or not getattr(self, '_cleanup_on_close', False):
            return
        worker_thread = getattr(self, '_worker_thread', None)
        if isinstance(worker_thread, threading.Thread) and worker_thread.is_alive():
            try:
                worker_thread.join(timeout=2.0)
            except Exception:
                pass
        if getattr(self, '_owned_temp_dir', None):
            if os.path.isdir(self._owned_temp_dir):
                shutil.rmtree(self._owned_temp_dir, ignore_errors=True)
            self._cleaned_up = True
            try:
                atexit.unregister(self._cleanup_temp_files)
            except Exception:
                pass
            return
        if os.path.isdir(self.work_dir):
            for fname in (
                "rib_fea.inp", "rib_fea.dat", "rib_fea.frd",
                "rib_fea.12d", "rib_fea.cvg", "rib_fea.sta", "spooles.out"
            ):
                fpath = os.path.join(self.work_dir, fname)
                if os.path.exists(fpath):
                    try:
                        os.remove(fpath)
                    except OSError:
                        pass
            self._cleaned_up = True
            try:
                atexit.unregister(self._cleanup_temp_files)
            except Exception:
                pass

    def _stop_and_cleanup(self):
        if hasattr(self, 'canvas') and hasattr(self.canvas, 'stop_timers'):
            self.canvas.stop_timers()
        self._cleanup_temp_files()

    def done(self, result):
        self._stop_and_cleanup()
        super().done(result)

    def closeEvent(self, event):
        self._stop_and_cleanup()
        super().closeEvent(event)
