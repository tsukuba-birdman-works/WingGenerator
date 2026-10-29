#!/usr/bin/env python3
"""
PySide6 (Qt6) による翼端フィン設計ジェネレーター (Wingtip Fin Generator)
ホーナーチップ (Horner)、ウイングレット (Winglet)、エンド板、ドーム形状の3Dモデリング
Matplotlib plot_trisurf による穴や鱗のない美しいソリッド3Dプレビュー
STL / OBJ / GLB / flow5 エクスポート対応
"""

import sys
import os
import json
import numpy as np

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
        QFormLayout, QLabel, QLineEdit, QDoubleSpinBox, QSpinBox, QComboBox,
        QCheckBox, QPushButton, QGroupBox, QScrollArea, QFileDialog,
        QMessageBox, QSplitter, QFrame
    )
    from PySide6.QtGui import QFont, QColor
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
    from matplotlib.figure import Figure
    PYSIDE6_AVAILABLE = True
except ImportError:
    PYSIDE6_AVAILABLE = False

from core.fin_engine import WingtipFinEngine


class Fin3DView(QWidget):
    """
    Matplotlib plot_trisurf を埋め込んだ高品質 3D ビューポート。
    トライアングルメッシュの表裏を正確に滑らかにシェーディングし、
    穴や鱗のような描画乱れのない立体プレビューを実現。
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        # 3D ツールバー
        tbar = QHBoxLayout()
        tbar.setContentsMargins(4, 4, 4, 4)
        tbar.setSpacing(6)

        btn_iso = QPushButton("等角図 (Iso)")
        btn_iso.setStyleSheet("padding: 4px 8px; font-size: 11px;")
        btn_iso.clicked.connect(lambda: self.set_view(elev=25, azim=-45))
        tbar.addWidget(btn_iso)

        btn_top = QPushButton("上面 (Top)")
        btn_top.setStyleSheet("padding: 4px 8px; font-size: 11px;")
        btn_top.clicked.connect(lambda: self.set_view(elev=90, azim=0))
        tbar.addWidget(btn_top)

        btn_front = QPushButton("正面 (Front)")
        btn_front.setStyleSheet("padding: 4px 8px; font-size: 11px;")
        btn_front.clicked.connect(lambda: self.set_view(elev=0, azim=0))
        tbar.addWidget(btn_front)

        btn_side = QPushButton("側面 (Side)")
        btn_side.setStyleSheet("padding: 4px 8px; font-size: 11px;")
        btn_side.clicked.connect(lambda: self.set_view(elev=0, azim=90))
        tbar.addWidget(btn_side)

        tbar.addSpacing(10)

        self.chk_main = QCheckBox("主翼リファレンス")
        self.chk_main.setChecked(True)
        self.chk_main.toggled.connect(self._redraw)
        tbar.addWidget(self.chk_main)

        self.chk_spar = QCheckBox("スパーライン")
        self.chk_spar.setChecked(True)
        self.chk_spar.toggled.connect(self._redraw)
        tbar.addWidget(self.chk_spar)

        tbar.addStretch()

        btn_pop = QPushButton("別ウィンドウで開く")
        btn_pop.setStyleSheet("padding: 4px 8px; font-size: 11px;")
        btn_pop.clicked.connect(self.show_popout)
        tbar.addWidget(btn_pop)

        layout.addLayout(tbar)

        # Matplotlib 3D キャンバス
        self.fig = Figure(figsize=(8, 6), dpi=100)
        self.ax = self.fig.add_subplot(111, projection='3d')
        self.canvas = FigureCanvasQTAgg(self.fig)
        layout.addWidget(self.canvas)

        # 内部データ
        self.fin_mesh = None
        self.main_mesh = None
        self.color_rgba = [56, 189, 248, 255]
        self.style_name = "Fin"
        self._popups = []

    def set_data(self, fin_mesh, main_mesh=None, color_rgba=None, style_name="Fin"):
        self.fin_mesh = fin_mesh
        self.main_mesh = main_mesh
        if color_rgba is not None:
            self.color_rgba = color_rgba
        self.style_name = style_name
        self._redraw()

    def set_view(self, elev: float, azim: float):
        self.ax.view_init(elev=elev, azim=azim)
        self.canvas.draw_idle()

    def _redraw(self):
        self.ax.clear()

        if self.fin_mesh is None:
            self.ax.text2D(0.5, 0.5, "3Dモデル未生成\n「3Dプレビュー更新」を押してください",
                           transform=self.ax.transAxes, ha="center", va="center")
            self.canvas.draw()
            return

        # 1. 主翼リファレンス (半透明グレー)
        if self.chk_main.isChecked() and self.main_mesh is not None:
            mv = self.main_mesh.vertices
            mf = self.main_mesh.faces
            self.ax.plot_trisurf(mv[:, 0], mv[:, 1], mv[:, 2],
                                 triangles=mf, color=[0.6, 0.6, 0.6], shade=True, alpha=0.35)

        # 2. 翼端フィン (選択色・ソリッド)
        v = self.fin_mesh.vertices
        f = self.fin_mesh.faces
        c_norm = np.array(self.color_rgba) / 255.0
        self.ax.plot_trisurf(v[:, 0], v[:, 1], v[:, 2],
                             triangles=f, color=c_norm, shade=True, alpha=0.92)

        # 3. スパー破線 (赤点線)
        if self.chk_spar.isChecked():
            spar_list = []
            if self.chk_main.isChecked() and self.main_mesh is not None and 'spar_line' in self.main_mesh.metadata:
                spar_list.append(self.main_mesh.metadata['spar_line'])
            if 'spar_line' in self.fin_mesh.metadata:
                spar_list.append(self.fin_mesh.metadata['spar_line'])
            if spar_list:
                spar_all = np.vstack(spar_list)
                self.ax.plot(spar_all[:, 0], spar_all[:, 1], spar_all[:, 2],
                             'r--', linewidth=2, label="Main Spar Line")
                self.ax.legend(loc="upper right", fontsize=8)

        # 軸ラベル
        self.ax.set_xlabel("X (Chord / mm)")
        self.ax.set_ylabel("Y (Span / mm)")
        self.ax.set_zlabel("Z (Height / mm)")
        self.ax.set_title(f"Wingtip Fin - {self.style_name}", fontsize=11, fontweight="bold")

        # アスペクト比を等比率に設定
        verts = [self.fin_mesh.vertices]
        if self.chk_main.isChecked() and self.main_mesh is not None:
            verts.append(self.main_mesh.vertices)
        all_v = np.vstack(verts)
        max_range = np.array([
            all_v[:, 0].max() - all_v[:, 0].min(),
            all_v[:, 1].max() - all_v[:, 1].min(),
            all_v[:, 2].max() - all_v[:, 2].min()
        ]).max() * 0.5

        mid_x = (all_v[:, 0].max() + all_v[:, 0].min()) * 0.5
        mid_y = (all_v[:, 1].max() + all_v[:, 1].min()) * 0.5
        mid_z = (all_v[:, 2].max() + all_v[:, 2].min()) * 0.5

        self.ax.set_xlim(mid_x - max_range, mid_x + max_range)
        self.ax.set_ylim(mid_y - max_range, mid_y + max_range)
        self.ax.set_zlim(mid_z - max_range, mid_z + max_range)

        self.canvas.draw()

    def show_popout(self):
        """別ウィンドウで独立表示"""
        pop = QMainWindow(self)
        pop.setWindowTitle("Wingtip Fin 3D Preview (Pop-out)")
        pop.resize(900, 700)

        view = Fin3DView(pop)
        view.set_data(self.fin_mesh, self.main_mesh, self.color_rgba, self.style_name)
        pop.setCentralWidget(view)
        pop.show()
        self._popups.append(pop)


class PySideWingtipFinWindow(QMainWindow):
    """PySide6版 翼端フィン設計ウィンドウ"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("WingGenerator - Wingtip Fin Generator (PySide6)")
        self.resize(1380, 890)
        self.setMinimumSize(1100, 750)

        self.engine = WingtipFinEngine()

        self.colors_dict = {
            "Styrofoam (Blue)": [56, 189, 248, 255],
            "Carbon Fiber (Black)": [40, 40, 40, 255],
            "Glossy White": [245, 245, 245, 255],
            "Aerodynamic Yellow": [250, 210, 0, 255],
            "Racing Red": [220, 30, 40, 255],
            "Emerald Green": [20, 180, 100, 255]
        }

        self.current_fin_mesh = None
        self.current_main_mesh = None

        self._setup_ui()
        self._on_style_changed(self.cb_style.currentText())
        self.update_preview()

    def _setup_ui(self):
        central_widget = QWidget()
        central_widget.setStyleSheet("background-color: #f5f5f7;")
        self.setCentralWidget(central_widget)
        main_layout = QHBoxLayout(central_widget)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(10)

        splitter = QSplitter(Qt.Horizontal)
        main_layout.addWidget(splitter)

        # ==========================================
        # 左パネル: パラメータ設定 (スクロール可能)
        # ==========================================
        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QFrame.NoFrame)
        left_scroll.setMinimumWidth(400)

        left_content = QWidget()
        self.left_vbox = QVBoxLayout(left_content)
        self.left_vbox.setContentsMargins(4, 4, 10, 4)
        self.left_vbox.setSpacing(10)

        title_lbl = QLabel("Wingtip Fin Parameters")
        title_lbl.setFont(QFont("Arial", 14, QFont.Bold))
        title_lbl.setStyleSheet("color: #1a1a1a; margin-bottom: 4px;")
        self.left_vbox.addWidget(title_lbl)

        # --- 1. 基本設定 ---
        grp_base = QGroupBox("Wingtip Fin Settings")
        grp_base.setStyleSheet("QGroupBox { font-weight: bold; }")
        lay_base = QFormLayout(grp_base)
        lay_base.setContentsMargins(10, 12, 10, 10)
        lay_base.setSpacing(8)

        h_af = QHBoxLayout()
        self.txt_airfoil = QLineEdit()
        self.txt_airfoil.setPlaceholderText("未選択 (デフォルト翼型)")
        btn_af_browse = QPushButton("Browse")
        btn_af_browse.clicked.connect(lambda: self._browse_dat(self.txt_airfoil))
        h_af.addWidget(self.txt_airfoil)
        h_af.addWidget(btn_af_browse)
        lay_base.addRow("Tip Airfoil (.dat):", h_af)

        self.sb_chord_root = QDoubleSpinBox()
        self.sb_chord_root.setRange(10.0, 3000.0)
        self.sb_chord_root.setValue(200.0)
        self.sb_chord_root.setSuffix(" mm")
        lay_base.addRow("Root Chord:", self.sb_chord_root)

        self.sb_span = QDoubleSpinBox()
        self.sb_span.setRange(10.0, 5000.0)
        self.sb_span.setValue(250.0)
        self.sb_span.setSuffix(" mm")
        lay_base.addRow("Fin Span / Height:", self.sb_span)

        self.sb_sweep = QDoubleSpinBox()
        self.sb_sweep.setRange(-45.0, 85.0)
        self.sb_sweep.setValue(30.0)
        self.sb_sweep.setSuffix(" deg")
        lay_base.addRow("Sweep Angle:", self.sb_sweep)

        self.sb_taper = QDoubleSpinBox()
        self.sb_taper.setRange(0.01, 1.0)
        self.sb_taper.setSingleStep(0.05)
        self.sb_taper.setValue(0.10)
        lay_base.addRow("Taper Ratio:", self.sb_taper)

        self.sb_slices = QSpinBox()
        self.sb_slices.setRange(5, 100)
        self.sb_slices.setValue(20)
        lay_base.addRow("Resolution (Slices):", self.sb_slices)

        self.cb_side = QComboBox()
        self.cb_side.addItems(["Right", "Left"])
        lay_base.addRow("Wing Side:", self.cb_side)

        self.left_vbox.addWidget(grp_base)

        # --- 2. スタイル選択 & 条件付きパラメータ ---
        grp_style = QGroupBox("Fin Style / Curvature")
        grp_style.setStyleSheet("QGroupBox { font-weight: bold; }")
        lay_style = QVBoxLayout(grp_style)
        lay_style.setContentsMargins(10, 12, 10, 10)
        lay_style.setSpacing(8)

        f_style_combo = QHBoxLayout()
        f_style_combo.addWidget(QLabel("Style:"))
        self.cb_style = QComboBox()
        self.cb_style.addItems([
            "Horner Upward", "Horner Downward", "Symmetrical",
            "Flat / Standard", "Round Dome", "Winglet"
        ])
        self.cb_style.currentTextChanged.connect(self._on_style_changed)
        f_style_combo.addWidget(self.cb_style)
        lay_style.addLayout(f_style_combo)

        # 動的パラメータ切替エリア
        # A. Horner Parameters
        self.frame_horner = QFrame()
        lay_horner = QFormLayout(self.frame_horner)
        lay_horner.setContentsMargins(0, 4, 0, 0)
        self.sb_horner_pwr = QDoubleSpinBox()
        self.sb_horner_pwr.setRange(0.5, 6.0)
        self.sb_horner_pwr.setValue(2.0)
        self.sb_horner_pwr.setSingleStep(0.1)
        lay_horner.addRow("Horner Power:", self.sb_horner_pwr)

        self.sb_curve_pwr = QDoubleSpinBox()
        self.sb_curve_pwr.setRange(0.5, 6.0)
        self.sb_curve_pwr.setValue(2.0)
        self.sb_curve_pwr.setSingleStep(0.1)
        lay_horner.addRow("Curve Power:", self.sb_curve_pwr)
        lay_style.addWidget(self.frame_horner)

        # B. Standard / Winglet Parameters
        self.frame_standard = QFrame()
        lay_std = QFormLayout(self.frame_standard)
        lay_std.setContentsMargins(0, 4, 0, 0)
        self.sb_cant = QDoubleSpinBox()
        self.sb_cant.setRange(-85.0, 85.0)
        self.sb_cant.setValue(45.0)
        self.sb_cant.setSuffix(" deg")
        lay_std.addRow("Dihedral / Cant:", self.sb_cant)

        self.sb_twist = QDoubleSpinBox()
        self.sb_twist.setRange(-30.0, 30.0)
        self.sb_twist.setValue(-2.0)
        self.sb_twist.setSuffix(" deg")
        lay_std.addRow("Twist / Washout:", self.sb_twist)

        self.sb_thick_scale = QDoubleSpinBox()
        self.sb_thick_scale.setRange(0.1, 5.0)
        self.sb_thick_scale.setValue(1.0)
        self.sb_thick_scale.setSingleStep(0.1)
        lay_std.addRow("Thickness Scale:", self.sb_thick_scale)

        self.sb_spar_pct = QDoubleSpinBox()
        self.sb_spar_pct.setRange(5.0, 95.0)
        self.sb_spar_pct.setValue(40.0)
        self.sb_spar_pct.setSuffix(" %")
        lay_std.addRow("Spar Rot Center:", self.sb_spar_pct)
        lay_style.addWidget(self.frame_standard)

        # C. Winglet Specific Parameters
        self.frame_winglet = QFrame()
        lay_wlet = QFormLayout(self.frame_winglet)
        lay_wlet.setContentsMargins(0, 4, 0, 0)
        self.sb_wlet_flat = QDoubleSpinBox()
        self.sb_wlet_flat.setRange(0.0, 1000.0)
        self.sb_wlet_flat.setValue(50.0)
        self.sb_wlet_flat.setSuffix(" mm")
        lay_wlet.addRow("Flat Width:", self.sb_wlet_flat)

        self.sb_wlet_bend = QDoubleSpinBox()
        self.sb_wlet_bend.setRange(5.0, 1000.0)
        self.sb_wlet_bend.setValue(50.0)
        self.sb_wlet_bend.setSuffix(" mm")
        lay_wlet.addRow("Bend Radius:", self.sb_wlet_bend)

        self.sb_wlet_height = QDoubleSpinBox()
        self.sb_wlet_height.setRange(10.0, 2000.0)
        self.sb_wlet_height.setValue(150.0)
        self.sb_wlet_height.setSuffix(" mm")
        lay_wlet.addRow("Winglet Height:", self.sb_wlet_height)
        lay_style.addWidget(self.frame_winglet)

        self.left_vbox.addWidget(grp_style)

        # --- 3. 主翼リファレンス ---
        grp_main = QGroupBox("Main Wing Section (Reference)")
        grp_main.setStyleSheet("QGroupBox { font-weight: bold; }")
        lay_main = QFormLayout(grp_main)
        lay_main.setContentsMargins(10, 12, 10, 10)
        lay_main.setSpacing(8)

        h_maf = QHBoxLayout()
        self.txt_main_airfoil = QLineEdit()
        self.txt_main_airfoil.setPlaceholderText("未選択 (Tipと同じ)")
        btn_maf_browse = QPushButton("Browse")
        btn_maf_browse.clicked.connect(lambda: self._browse_dat(self.txt_main_airfoil))
        h_maf.addWidget(self.txt_main_airfoil)
        h_maf.addWidget(btn_maf_browse)
        lay_main.addRow("Main Airfoil (.dat):", h_maf)

        self.sb_main_span = QDoubleSpinBox()
        self.sb_main_span.setRange(50.0, 10000.0)
        self.sb_main_span.setValue(500.0)
        self.sb_main_span.setSuffix(" mm")
        lay_main.addRow("Main Span:", self.sb_main_span)

        self.sb_main_chord = QDoubleSpinBox()
        self.sb_main_chord.setRange(50.0, 5000.0)
        self.sb_main_chord.setValue(300.0)
        self.sb_main_chord.setSuffix(" mm")
        lay_main.addRow("Main Root Chord:", self.sb_main_chord)

        self.sb_main_sweep = QDoubleSpinBox()
        self.sb_main_sweep.setRange(-45.0, 85.0)
        self.sb_main_sweep.setValue(15.0)
        self.sb_main_sweep.setSuffix(" deg")
        lay_main.addRow("Main Sweep Angle:", self.sb_main_sweep)

        self.sb_main_spar_r = QDoubleSpinBox()
        self.sb_main_spar_r.setRange(5.0, 95.0)
        self.sb_main_spar_r.setValue(40.0)
        self.sb_main_spar_r.setSuffix(" %")
        lay_main.addRow("Main Root Spar:", self.sb_main_spar_r)

        self.sb_main_spar_t = QDoubleSpinBox()
        self.sb_main_spar_t.setRange(5.0, 95.0)
        self.sb_main_spar_t.setValue(40.0)
        self.sb_main_spar_t.setSuffix(" %")
        lay_main.addRow("Main Tip Spar:", self.sb_main_spar_t)

        self.left_vbox.addWidget(grp_main)

        # --- 4. 外観カラー ---
        grp_color = QGroupBox("Color Preset")
        grp_color.setStyleSheet("QGroupBox { font-weight: bold; }")
        lay_color = QHBoxLayout(grp_color)
        lay_color.addWidget(QLabel("Preset:"))
        self.cb_color = QComboBox()
        self.cb_color.addItems(list(self.colors_dict.keys()))
        self.cb_color.currentTextChanged.connect(lambda: self.update_preview())
        lay_color.addWidget(self.cb_color)
        self.left_vbox.addWidget(grp_color)

        # --- 5. 設定保存・読込 ---
        h_cfg = QHBoxLayout()
        btn_load_cfg = QPushButton("Load Config (JSON)")
        btn_load_cfg.clicked.connect(self.load_config)
        btn_save_cfg = QPushButton("Save Config (JSON)")
        btn_save_cfg.clicked.connect(self.save_config)
        h_cfg.addWidget(btn_load_cfg)
        h_cfg.addWidget(btn_save_cfg)
        self.left_vbox.addLayout(h_cfg)

        # --- 更新ボタン ---
        btn_update = QPushButton("Update 3D Preview")
        btn_update.setFont(QFont("Arial", 10, QFont.Bold))
        btn_update.setStyleSheet("background-color: #0071e3; color: white; padding: 10px; border-radius: 4px;")
        btn_update.clicked.connect(self.update_preview)
        self.left_vbox.addWidget(btn_update)

        # --- 6. 3Dモデルエクスポート ---
        grp_export = QGroupBox("Export 3D Model (Fin Only)")
        grp_export.setStyleSheet("QGroupBox { font-weight: bold; }")
        lay_exp = QVBoxLayout(grp_export)
        lay_exp.setSpacing(6)

        btn_stl = QPushButton("Export STL")
        btn_stl.setStyleSheet("background-color: #34c759; color: white; font-weight: bold; padding: 6px;")
        btn_stl.clicked.connect(lambda: self.export_model("stl"))
        lay_exp.addWidget(btn_stl)

        btn_obj = QPushButton("Export OBJ")
        btn_obj.setStyleSheet("background-color: #ff9500; color: white; font-weight: bold; padding: 6px;")
        btn_obj.clicked.connect(lambda: self.export_model("obj"))
        lay_exp.addWidget(btn_obj)

        btn_glb = QPushButton("Export GLB (glTF)")
        btn_glb.setStyleSheet("background-color: #af52de; color: white; font-weight: bold; padding: 6px;")
        btn_glb.clicked.connect(lambda: self.export_model("glb"))
        lay_exp.addWidget(btn_glb)

        btn_flow5 = QPushButton("Export to flow5 (TXT)")
        btn_flow5.setStyleSheet("background-color: #000000; color: white; font-weight: bold; padding: 6px;")
        btn_flow5.clicked.connect(self.export_flow5)
        lay_exp.addWidget(btn_flow5)

        self.left_vbox.addWidget(grp_export)

        # ランチャーへ戻るボタン
        btn_launcher = QPushButton("← Return to Launcher")
        btn_launcher.setStyleSheet("background-color: #8e8e93; color: white; padding: 6px;")
        btn_launcher.clicked.connect(self.return_to_launcher)
        self.left_vbox.addWidget(btn_launcher)

        left_scroll.setWidget(left_content)
        splitter.addWidget(left_scroll)

        # ==========================================
        # 右パネル: 3D CAD ビューポート
        # ==========================================
        self.cad_3d_view = Fin3DView(self)
        splitter.addWidget(self.cad_3d_view)

        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 7)

    def _browse_dat(self, line_edit: QLineEdit):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Airfoil DAT file", "", "DAT Files (*.dat *.txt);;All Files (*.*)"
        )
        if path:
            line_edit.setText(path)
            self.update_preview()

    def _on_style_changed(self, style_text: str):
        is_horner = "Horner" in style_text
        is_winglet = (style_text == "Winglet")
        is_std = not is_horner and style_text != "Round Dome"

        self.frame_horner.setVisible(is_horner)
        self.frame_standard.setVisible(is_std)
        self.frame_winglet.setVisible(is_winglet)

    def get_ui_params(self):
        color_key = self.cb_color.currentText()
        c_rgba = self.colors_dict.get(color_key, [56, 189, 248, 255])
        wing_side = "Left" if self.cb_side.currentText() == "Left" else "Right"

        return {
            'airfoil_path': self.txt_airfoil.text().strip(),
            'span': self.sb_span.value(),
            'cant_angle': self.sb_cant.value(),
            'sweep_angle': self.sb_sweep.value(),
            'taper_ratio': self.sb_taper.value(),
            'twist_deg': self.sb_twist.value(),
            'thickness_scale': self.sb_thick_scale.value(),
            'chord_root': self.sb_chord_root.value(),
            'spar_pct': self.sb_spar_pct.value(),
            'style': self.cb_style.currentText(),
            'color_rgba': c_rgba,
            'hoerner_power': self.sb_horner_pwr.value(),
            'curve_power': self.sb_curve_pwr.value(),
            'y_slices': self.sb_slices.value(),
            'wing_side': wing_side,

            # Winglet params
            'winglet_w_flat': self.sb_wlet_flat.value(),
            'winglet_r_bend': self.sb_wlet_bend.value(),
            'winglet_h_up': self.sb_wlet_height.value(),

            # Main wing params
            'main_span': self.sb_main_span.value(),
            'main_chord_root': self.sb_main_chord.value(),
            'main_sweep': self.sb_main_sweep.value(),
            'main_airfoil_path': self.txt_main_airfoil.text().strip(),
            'main_spar_pct_root': self.sb_main_spar_r.value(),
            'main_spar_pct_tip': self.sb_main_spar_t.value()
        }

    def update_preview(self):
        """パラメータに基づき3Dメッシュを再生成してビューポートに反映"""
        try:
            params = self.get_ui_params()
            self.current_fin_mesh = self.engine.generate_fin_mesh(params)
            self.current_main_mesh = self.engine.generate_main_wing_mesh(params)

            self.cad_3d_view.set_data(
                self.current_fin_mesh,
                self.current_main_mesh,
                color_rgba=params['color_rgba'],
                style_name=params['style']
            )
        except Exception as e:
            QMessageBox.warning(self, "Preview Error", f"Could not generate 3D preview:\n{str(e)}")

    def export_model(self, file_type: str):
        if self.current_fin_mesh is None:
            self.update_preview()
            if self.current_fin_mesh is None:
                QMessageBox.warning(self, "Error", "No 3D model available to export.")
                return

        path, _ = QFileDialog.getSaveFileName(
            self, f"Save Wingtip Fin Model ({file_type.upper()})",
            f"Wingtip_Fin.{file_type}",
            f"{file_type.upper()} Files (*.{file_type})"
        )
        if not path:
            return
        if not path.endswith(f".{file_type}"):
            path += f".{file_type}"

        try:
            params = self.get_ui_params()
            mesh = self.engine.generate_fin_mesh(params)
            mesh.export(path, file_type=file_type)
            QMessageBox.information(self, "Export Successful", f"Saved 3D Model to:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "Export Error", f"Could not export 3D model:\n{str(e)}")

    def export_flow5(self):
        if self.current_fin_mesh is None:
            self.update_preview()

        sections = self.current_fin_mesh.metadata.get('flow5_sections', []) if self.current_fin_mesh else []
        if not sections:
            QMessageBox.warning(self, "Export Error", "No section data found. Please update preview first.")
            return

        path, _ = QFileDialog.getSaveFileName(
            self, "Save flow5 Wing Text File",
            "Wingtip_Fin.txt",
            "Text Files (*.txt);;All Files (*.*)"
        )
        if not path:
            return
        if not path.endswith(".txt"):
            path += ".txt"

        try:
            with open(path, 'w', encoding='utf-8') as f:
                f.write("Wingtip_Fin\n")
                f.write("// Y_span      Chord      Offset_X   Dihedral   Twist      Foil_Name\n")
                for s in sections:
                    y_span = s['y_span'] / 1000.0
                    chord = s['chord'] / 1000.0
                    offset = s['offset_x'] / 1000.0
                    dihedral = s['dihedral']
                    twist = s['twist']
                    foil = s['airfoil']
                    f.write(f"   {y_span:.4f}      {chord:.4f}      {offset:.4f}      {dihedral:.2f}      {twist:.2f}      {foil}\n")
            QMessageBox.information(self, "Export Successful", f"flow5 import text saved to:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "Export Error", f"Failed to export flow5 data:\n{str(e)}")

    def save_config(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Config", "Wingtip_Fin_config.json", "JSON Files (*.json)"
        )
        if not path:
            return
        if not path.endswith(".json"):
            path += ".json"

        try:
            params = self.get_ui_params()
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(params, f, indent=2, ensure_ascii=False)
            QMessageBox.information(self, "Save Successful", f"Saved configuration to:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "Save Error", f"Could not save configuration:\n{str(e)}")

    def load_config(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Load Config", "", "JSON Files (*.json);;All Files (*.*)"
        )
        if not path:
            return

        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)

            if 'airfoil_path' in data: self.txt_airfoil.setText(data['airfoil_path'])
            if 'span' in data: self.sb_span.setValue(float(data['span']))
            if 'chord_root' in data: self.sb_chord_root.setValue(float(data['chord_root']))
            if 'sweep_angle' in data: self.sb_sweep.setValue(float(data['sweep_angle']))
            if 'taper_ratio' in data: self.sb_taper.setValue(float(data['taper_ratio']))
            if 'y_slices' in data: self.sb_slices.setValue(int(data['y_slices']))
            if 'style' in data: self.cb_style.setCurrentText(data['style'])
            if 'hoerner_power' in data: self.sb_horner_pwr.setValue(float(data['hoerner_power']))
            if 'curve_power' in data: self.sb_curve_pwr.setValue(float(data['curve_power']))
            if 'cant_angle' in data: self.sb_cant.setValue(float(data['cant_angle']))
            if 'twist_deg' in data: self.sb_twist.setValue(float(data['twist_deg']))
            if 'thickness_scale' in data: self.sb_thick_scale.setValue(float(data['thickness_scale']))
            if 'spar_pct' in data: self.sb_spar_pct.setValue(float(data['spar_pct']))
            if 'winglet_w_flat' in data: self.sb_wlet_flat.setValue(float(data['winglet_w_flat']))
            if 'winglet_r_bend' in data: self.sb_wlet_bend.setValue(float(data['winglet_r_bend']))
            if 'winglet_h_up' in data: self.sb_wlet_height.setValue(float(data['winglet_h_up']))
            if 'main_span' in data: self.sb_main_span.setValue(float(data['main_span']))
            if 'main_chord_root' in data: self.sb_main_chord.setValue(float(data['main_chord_root']))
            if 'main_sweep' in data: self.sb_main_sweep.setValue(float(data['main_sweep']))
            if 'main_airfoil_path' in data: self.txt_main_airfoil.setText(data['main_airfoil_path'])

            self.update_preview()
            QMessageBox.information(self, "Load Successful", "Configuration loaded successfully.")
        except Exception as e:
            QMessageBox.critical(self, "Load Error", f"Could not load configuration:\n{str(e)}")

    def return_to_launcher(self):
        self.close()
        import subprocess
        launcher_script = os.path.join(os.path.dirname(os.path.dirname(__file__)), "main.py")
        subprocess.Popen([sys.executable, launcher_script])


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    win = PySideWingtipFinWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
