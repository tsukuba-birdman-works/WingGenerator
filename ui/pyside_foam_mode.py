#!/usr/bin/env python3
"""
PySide6 (Qt6) によるフォームカッターCAM (Foam Cutter CAM)
4軸 / 2軸 熱線フォームカッター 軌道計算 & Gコード生成
スタンドアロンデスクトップ実行対応
"""

import sys
import os
import json
import numpy as np

try:
    from PySide6.QtCore import Qt, QPointF
    from PySide6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
        QFormLayout, QLabel, QLineEdit, QDoubleSpinBox, QComboBox,
        QCheckBox, QRadioButton, QButtonGroup, QSlider, QPushButton,
        QGroupBox, QScrollArea, QFileDialog, QMessageBox, QSplitter,
        QFrame, QTabWidget
    )
    from PySide6.QtGui import QFont, QColor
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
    from matplotlib.figure import Figure
    PYSIDE6_AVAILABLE = True
except ImportError:
    PYSIDE6_AVAILABLE = False

from core.foam_engine import FoamCutterEngine


class PySideFoamCutterWindow(QMainWindow):
    """PySide6版 フォームカッターCAMウィンドウ"""

    def __init__(self, root_file=None, tip_file=None, block_width=None, wing_type=None,
                 target_type="Plank", target_thickness=0.0, cut_kerf=1.5, wire_dist=1000.0,
                 offset_x=0.0, offset_y=0.0, entry_x=0.0, entry_y=0.0, feedrate=100.0,
                 custom_plank_path=None, simplify_te=None, center_file=None,
                 orig_root_file=None, orig_tip_file=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("WingGenerator - 4-Axis Foam Cutter CAM (PySide6)")
        self.resize(1340, 880)
        self.setMinimumSize(1100, 750)

        self.engine = FoamCutterEngine()

        self.target_type = target_type
        self.target_thickness = target_thickness
        self.center_profile_path = center_file
        self.orig_root_profile_path = orig_root_file if orig_root_file else root_file
        self.orig_tip_profile_path = orig_tip_file if orig_tip_file else tip_file

        # 軌道データ保持用
        self.trajectory_xy = None
        self.trajectory_az = None
        self.foam_xy = None
        self.foam_az = None

        # ビュー状態
        self.view_axis = "LEFT"  # "LEFT" or "RIGHT"
        self.dragging_entry = False
        self.user_zoomed = False
        self.saved_view_limits = None
        self._pan_start = None
        self._pan_xlim = None
        self._pan_ylim = None

        # 初期値
        self.init_root_file = root_file if root_file else ""
        self.init_tip_file = tip_file if tip_file else ""
        self.init_block_width = block_width if block_width else 910.0
        self.init_wing_type = wing_type if wing_type else "Right"
        self.init_cut_kerf = cut_kerf
        self.init_wire_dist = wire_dist
        self.init_offset_x = offset_x
        self.init_offset_y = offset_y
        self.init_entry_x = entry_x
        self.init_entry_y = entry_y
        self.init_feedrate = feedrate
        self.init_custom_plank = custom_plank_path
        self.init_simplify_te = simplify_te

        self._setup_ui()

        # 初期ファイルが存在する場合は自動プレビュー
        if self.txt_root.text() and self.txt_tip.text():
            self.update_preview()

    def _setup_ui(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QHBoxLayout(central_widget)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(10)

        splitter = QSplitter(Qt.Horizontal)
        main_layout.addWidget(splitter)

        # ==========================================
        # 左パネル: 設定 & Gコード出力
        # ==========================================
        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(8)

        # スクロールエリア
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.StyledPanel)
        scroll_content = QWidget()
        scroll_layout = QVBoxLayout(scroll_content)
        scroll_layout.setSpacing(10)

        # --- ヘッダーバッジ ---
        header_frame = QFrame()
        header_frame.setFrameShape(QFrame.StyledPanel)
        bg_col = "#e8f4fd" if self.target_type == "Plank" else "#fef3e7"
        border_col = "#bee3f8" if self.target_type == "Plank" else "#feebc8"
        header_frame.setStyleSheet(f"QFrame {{ background-color: {bg_col}; border: 1px solid {border_col}; border-radius: 6px; padding: 6px; }}")
        hf_layout = QVBoxLayout(header_frame)
        hf_layout.setContentsMargins(8, 4, 8, 4)

        header_text = f"切り出し対象: {self.target_type}"
        if self.target_thickness > 0:
            header_text += f" (厚さ: {self.target_thickness:.1f} mm)"
        lbl_target = QLabel(header_text)
        lbl_target.setStyleSheet("font-weight: bold; font-size: 13px; color: #2c3e50;")
        hf_layout.addWidget(lbl_target)
        scroll_layout.addWidget(header_frame)

        # --- 断面プロファイル (Profiles) ---
        gb_profiles = QGroupBox("断面プロファイル (DXF Profiles)")
        fl_prof = QFormLayout(gb_profiles)

        h_root = QHBoxLayout()
        self.txt_root = QLineEdit(self.init_root_file)
        self.txt_root.setPlaceholderText("Root DXFファイルパス...")
        btn_browse_root = QPushButton("参照")
        btn_browse_root.clicked.connect(lambda: self._browse_dxf(self.txt_root))
        h_root.addWidget(self.txt_root)
        h_root.addWidget(btn_browse_root)
        fl_prof.addRow("Root [.dxf]:", h_root)

        h_tip = QHBoxLayout()
        self.txt_tip = QLineEdit(self.init_tip_file)
        self.txt_tip.setPlaceholderText("Tip DXFファイルパス...")
        btn_browse_tip = QPushButton("参照")
        btn_browse_tip.clicked.connect(lambda: self._browse_dxf(self.txt_tip))
        h_tip.addWidget(self.txt_tip)
        h_tip.addWidget(btn_browse_tip)
        fl_prof.addRow("Tip [.dxf]:", h_tip)

        scroll_layout.addWidget(gb_profiles)

        # --- マシン & 切削設定 ---
        gb_mach = QGroupBox("マシン & 切削設定 (Machine & Cut Settings)")
        fl_mach = QFormLayout(gb_mach)

        self.sb_kerf = QDoubleSpinBox()
        self.sb_kerf.setRange(-10.0, 10.0)
        self.sb_kerf.setDecimals(2)
        self.sb_kerf.setSingleStep(0.1)
        self.sb_kerf.setValue(self.init_cut_kerf)
        self.sb_kerf.valueChanged.connect(self.update_preview)
        fl_mach.addRow("Kerf / 溶け幅 (mm):", self.sb_kerf)

        self.sb_wire_dist = QDoubleSpinBox()
        self.sb_wire_dist.setRange(100.0, 5000.0)
        self.sb_wire_dist.setDecimals(1)
        self.sb_wire_dist.setSingleStep(50.0)
        self.sb_wire_dist.setValue(self.init_wire_dist)
        self.sb_wire_dist.valueChanged.connect(self.update_preview)
        fl_mach.addRow("電熱線タワー距離 (mm):", self.sb_wire_dist)

        self.sb_block_w = QDoubleSpinBox()
        self.sb_block_w.setRange(10.0, 5000.0)
        self.sb_block_w.setDecimals(1)
        self.sb_block_w.setSingleStep(50.0)
        self.sb_block_w.setValue(self.init_block_width)
        self.sb_block_w.valueChanged.connect(self.update_preview)
        fl_mach.addRow("材料ブロック幅 (mm):", self.sb_block_w)

        self.sb_feed = QDoubleSpinBox()
        self.sb_feed.setRange(1.0, 5000.0)
        self.sb_feed.setDecimals(0)
        self.sb_feed.setSingleStep(10.0)
        self.sb_feed.setValue(self.init_feedrate)
        fl_mach.addRow("送り速度 F (mm/min):", self.sb_feed)

        # オフセット (X, Y)
        h_off = QHBoxLayout()
        self.sb_ox = QDoubleSpinBox()
        self.sb_ox.setRange(-2000.0, 2000.0)
        self.sb_ox.setDecimals(1)
        self.sb_ox.setValue(self.init_offset_x)
        self.sb_ox.valueChanged.connect(self.update_preview)

        self.sb_oy = QDoubleSpinBox()
        self.sb_oy.setRange(-2000.0, 2000.0)
        self.sb_oy.setDecimals(1)
        self.sb_oy.setValue(self.init_offset_y)
        self.sb_oy.valueChanged.connect(self.update_preview)

        h_off.addWidget(QLabel("X:"))
        h_off.addWidget(self.sb_ox)
        h_off.addWidget(QLabel("Y:"))
        h_off.addWidget(self.sb_oy)
        fl_mach.addRow("オフセット (X, Y):", h_off)

        # エントリー点 (X, Y)
        h_entry = QHBoxLayout()
        self.sb_ex = QDoubleSpinBox()
        self.sb_ex.setRange(-2000.0, 2000.0)
        self.sb_ex.setDecimals(1)
        self.sb_ex.setValue(self.init_entry_x)
        self.sb_ex.valueChanged.connect(self.draw_plot)

        self.sb_ey = QDoubleSpinBox()
        self.sb_ey.setRange(-2000.0, 2000.0)
        self.sb_ey.setDecimals(1)
        self.sb_ey.setValue(self.init_entry_y)
        self.sb_ey.valueChanged.connect(self.draw_plot)

        h_entry.addWidget(QLabel("X:"))
        h_entry.addWidget(self.sb_ex)
        h_entry.addWidget(QLabel("Y:"))
        h_entry.addWidget(self.sb_ey)
        fl_mach.addRow("エントリー点 (X, Y):", h_entry)

        # 始点シフトスライダー
        h_shift = QHBoxLayout()
        self.slider_shift = QSlider(Qt.Horizontal)
        self.slider_shift.setRange(0, 100)
        self.slider_shift.setValue(0)
        self.lbl_shift_val = QLabel("0%")
        self.lbl_shift_val.setFixedWidth(36)
        self.slider_shift.valueChanged.connect(self._on_slider_shift_changed)
        h_shift.addWidget(self.slider_shift)
        h_shift.addWidget(self.lbl_shift_val)
        fl_mach.addRow("切削開始位置:", h_shift)

        # リバース
        self.chk_reverse = QCheckBox("切削方向反転 (Reverse Direction)")
        self.chk_reverse.toggled.connect(self.update_preview)
        fl_mach.addRow("", self.chk_reverse)

        # 回転角度 & 最適化
        h_rot = QHBoxLayout()
        self.sb_rot = QDoubleSpinBox()
        self.sb_rot.setRange(-180.0, 180.0)
        self.sb_rot.setDecimals(1)
        self.sb_rot.setSingleStep(0.5)
        self.sb_rot.setValue(0.0)
        self.sb_rot.valueChanged.connect(self.update_preview)
        btn_opt_rot = QPushButton("自動最適化")
        btn_opt_rot.clicked.connect(self.optimize_rotation)
        h_rot.addWidget(self.sb_rot)
        h_rot.addWidget(btn_opt_rot)
        fl_mach.addRow("回転角度 (deg):", h_rot)

        # スムージング
        self.chk_smooth = QCheckBox("カーブスムージング (Smooth Curves)")
        self.chk_smooth.toggled.connect(self.update_preview)
        fl_mach.addRow("", self.chk_smooth)

        # プランク専用パス & 後縁材簡略化
        is_te = (self.target_type == "TE Part")
        is_plank = (self.target_type == "Plank")

        self.chk_custom_plank = QCheckBox("Custom Plank Path / プランク専用パス")
        init_custom = False if is_te else (True if self.init_custom_plank is None else self.init_custom_plank)
        self.chk_custom_plank.setChecked(init_custom)
        if is_te:
            self.chk_custom_plank.setEnabled(False)
        self.chk_custom_plank.toggled.connect(self.update_preview)
        fl_mach.addRow("", self.chk_custom_plank)

        self.chk_simplify_te = QCheckBox("Simplify TE (2-DOF) / 後縁材簡略化")
        init_sim = True if is_te else (False if self.init_simplify_te is None else self.init_simplify_te)
        self.chk_simplify_te.setChecked(init_sim)
        if is_plank:
            self.chk_simplify_te.setEnabled(False)
        self.chk_simplify_te.toggled.connect(self._on_simplify_te_toggled)
        fl_mach.addRow("", self.chk_simplify_te)

        scroll_layout.addWidget(gb_mach)

        # --- Gコード出力設定 ---
        gb_gcode = QGroupBox("Gコード出力設定 (G-Code Output Config)")
        fl_gc = QFormLayout(gb_gcode)

        # 軸名
        h_axes = QHBoxLayout()
        self.txt_ax_lh = QLineEdit("X"); self.txt_ax_lh.setFixedWidth(28)
        self.txt_ax_lv = QLineEdit("Y"); self.txt_ax_lv.setFixedWidth(28)
        self.txt_ax_rh = QLineEdit("A"); self.txt_ax_rh.setFixedWidth(28)
        self.txt_ax_rv = QLineEdit("Z"); self.txt_ax_rv.setFixedWidth(28)
        for w in [self.txt_ax_lh, self.txt_ax_lv, self.txt_ax_rh, self.txt_ax_rv]:
            w.textChanged.connect(self.draw_plot)
        h_axes.addWidget(QLabel("Lh:")); h_axes.addWidget(self.txt_ax_lh)
        h_axes.addWidget(QLabel("Lv:")); h_axes.addWidget(self.txt_ax_lv)
        h_axes.addWidget(QLabel("Rh:")); h_axes.addWidget(self.txt_ax_rh)
        h_axes.addWidget(QLabel("Rv:")); h_axes.addWidget(self.txt_ax_rv)
        fl_gc.addRow("マシン軸名:", h_axes)

        # 熱線スピンドル
        h_spindle = QHBoxLayout()
        self.cb_spindle = QComboBox()
        self.cb_spindle.addItems(["M3", "M4 (Dynamic/Laser)"])
        self.sb_s_val = QDoubleSpinBox()
        self.sb_s_val.setRange(0.0, 1000.0)
        self.sb_s_val.setValue(83.0)
        h_spindle.addWidget(self.cb_spindle)
        h_spindle.addWidget(QLabel("S:"))
        h_spindle.addWidget(self.sb_s_val)
        fl_gc.addRow("熱線出力 (Spindle):", h_spindle)

        # 翼種別 (Right / Left)
        h_wing = QHBoxLayout()
        self.rb_right = QRadioButton("Right (右翼)")
        self.rb_left = QRadioButton("Left (左翼)")
        self.bg_wing = QButtonGroup(self)
        self.bg_wing.addButton(self.rb_right)
        self.bg_wing.addButton(self.rb_left)
        if self.init_wing_type == "Left":
            self.rb_left.setChecked(True)
        else:
            self.rb_right.setChecked(True)
        self.rb_right.toggled.connect(self.update_preview)
        h_wing.addWidget(self.rb_right)
        h_wing.addWidget(self.rb_left)
        fl_gc.addRow("翼種別:", h_wing)

        scroll_layout.addWidget(gb_gcode)

        scroll_layout.addStretch()
        scroll.setWidget(scroll_content)
        left_layout.addWidget(scroll)

        # アクションボタン
        btn_refresh = QPushButton("2D プレビュー更新")
        btn_refresh.setFixedHeight(34)
        btn_refresh.clicked.connect(self.update_preview)
        left_layout.addWidget(btn_refresh)

        btn_gcode = QPushButton("Gコードを生成・保存 (Generate G-Code)")
        btn_gcode.setFixedHeight(40)
        btn_gcode.setStyleSheet(
            "QPushButton { background-color: #2b78e4; color: white; font-weight: bold; font-size: 14px; border-radius: 5px; }"
            "QPushButton:hover { background-color: #1a62cb; }"
        )
        btn_gcode.clicked.connect(self.generate_gcode)
        left_layout.addWidget(btn_gcode)

        left_widget.setMinimumWidth(380)
        left_widget.setMaximumWidth(460)
        splitter.addWidget(left_widget)

        # ==========================================
        # 右パネル: 2D & 3D プレビュー
        # ==========================================
        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(6)

        # 上部コントロールバー (タワー選択・ズーム・操作案内)
        top_bar = QHBoxLayout()
        top_bar.addWidget(QLabel("表示タワー:"))

        self.rb_tower_left = QRadioButton("左タワー (XY)")
        self.rb_tower_right = QRadioButton("右タワー (AZ)")
        self.bg_tower = QButtonGroup(self)
        self.bg_tower.addButton(self.rb_tower_left)
        self.bg_tower.addButton(self.rb_tower_right)
        self.rb_tower_left.setChecked(True)
        self.rb_tower_left.toggled.connect(self._on_tower_changed)
        top_bar.addWidget(self.rb_tower_left)
        top_bar.addWidget(self.rb_tower_right)

        top_bar.addSpacing(15)
        top_bar.addWidget(QLabel("| ズーム:"))

        btn_zin = QPushButton("＋"); btn_zin.setFixedWidth(30)
        btn_zin.clicked.connect(self.zoom_in)
        btn_zout = QPushButton("－"); btn_zout.setFixedWidth(30)
        btn_zout.clicked.connect(self.zoom_out)
        btn_zrst = QPushButton("リセット"); btn_zrst.setFixedWidth(65)
        btn_zrst.clicked.connect(self.reset_view)
        top_bar.addWidget(btn_zin)
        top_bar.addWidget(btn_zout)
        top_bar.addWidget(btn_zrst)

        lbl_hint = QLabel("(ホイール: ズーム / 右ボタンドラッグ: パン / 緑X印ドラッグ: Entry移動)")
        lbl_hint.setStyleSheet("color: #718096; font-size: 11px;")
        top_bar.addWidget(lbl_hint)
        top_bar.addStretch()

        right_layout.addLayout(top_bar)

        # タブウィジェット (2D & 3D)
        self.view_tabs = QTabWidget()

        # タブ1: 2D プレビュー
        tab_2d = QWidget()
        layout_2d = QVBoxLayout(tab_2d)
        layout_2d.setContentsMargins(0, 0, 0, 0)

        self.fig_2d = Figure(figsize=(6, 6), dpi=100)
        self.ax_2d = self.fig_2d.add_subplot(111)
        self.canvas_2d = FigureCanvasQTAgg(self.fig_2d)
        layout_2d.addWidget(self.canvas_2d)

        # Matplotlib イベント接続
        self.canvas_2d.mpl_connect('scroll_event', self.on_mouse_scroll)
        self.canvas_2d.mpl_connect('button_press_event', self.on_mouse_press)
        self.canvas_2d.mpl_connect('motion_notify_event', self.on_mouse_drag)
        self.canvas_2d.mpl_connect('button_release_event', self.on_mouse_release)

        self.view_tabs.addTab(tab_2d, "2D 軌道プレビュー (2D Trajectory)")

        # タブ2: 3D 線織面プレビュー (Ruled Surface)
        tab_3d = QWidget()
        layout_3d = QVBoxLayout(tab_3d)
        layout_3d.setContentsMargins(0, 0, 0, 0)

        # 3Dツールバー
        t3d_bar = QHBoxLayout()
        lbl_3d_hint = QLabel("ドラッグ: 3D回転 / ホイール: 拡大縮小")
        lbl_3d_hint.setStyleSheet("color: #718096; font-size: 11px;")
        t3d_bar.addWidget(lbl_3d_hint)
        t3d_bar.addStretch()

        btn_pop_3d = QPushButton("別ウィンドウで開く")
        btn_pop_3d.clicked.connect(self.show_3d_popup)
        t3d_bar.addWidget(btn_pop_3d)
        layout_3d.addLayout(t3d_bar)

        self.fig_3d = Figure(figsize=(6, 6), dpi=100)
        self.ax_3d = self.fig_3d.add_subplot(111, projection='3d')
        self.canvas_3d = FigureCanvasQTAgg(self.fig_3d)
        layout_3d.addWidget(self.canvas_3d)

        self.view_tabs.addTab(tab_3d, "3D 線織面プレビュー (3D Ruled Surface)")
        self.view_tabs.currentChanged.connect(self._on_tab_changed)

        right_layout.addWidget(self.view_tabs)
        splitter.addWidget(right_widget)

        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 7)

    # ==========================================
    # コールバック & イベントハンドラ
    # ==========================================
    def _browse_dxf(self, line_edit: QLineEdit):
        path, _ = QFileDialog.getOpenFileName(self, "DXFファイルを選択", "", "DXF Files (*.dxf)")
        if path:
            line_edit.setText(path)
            basename = os.path.basename(path)
            if "TEPart" in basename:
                self.target_type = "TE Part"
                self.chk_custom_plank.setChecked(False)
                self.chk_custom_plank.setEnabled(False)
                self.chk_simplify_te.setEnabled(True)
            elif "Plank" in basename:
                self.target_type = "Plank"
                self.chk_simplify_te.setChecked(False)
                self.chk_simplify_te.setEnabled(False)
                self.chk_custom_plank.setEnabled(True)
            self.update_preview()

    def _on_slider_shift_changed(self, val: int):
        self.lbl_shift_val.setText(f"{val}%")
        self.update_preview()

    def _on_simplify_te_toggled(self, checked: bool):
        if checked:
            self.chk_custom_plank.setChecked(False)
            if getattr(self, 'center_profile_path', None) and os.path.exists(self.center_profile_path):
                self.txt_root.setText(self.center_profile_path)
                self.txt_tip.setText(self.center_profile_path)
        else:
            if getattr(self, 'orig_root_profile_path', None) and self.orig_root_profile_path:
                self.txt_root.setText(self.orig_root_profile_path)
            if getattr(self, 'orig_tip_profile_path', None) and self.orig_tip_profile_path:
                self.txt_tip.setText(self.orig_tip_profile_path)
        self.update_preview()

    def _on_tower_changed(self):
        self.view_axis = "LEFT" if self.rb_tower_left.isChecked() else "RIGHT"
        self.draw_plot()

    def _on_tab_changed(self, idx: int):
        if idx == 1:
            self.draw_3d_plot()

    def optimize_rotation(self):
        root_path = self.txt_root.text().strip()
        tip_path = self.txt_tip.text().strip()
        wing_type = "Right" if self.rb_right.isChecked() else "Left"
        f1, f2 = (tip_path, root_path) if wing_type == "Right" else (root_path, tip_path)

        if not os.path.exists(f1) or not os.path.exists(f2):
            QMessageBox.warning(self, "警告", "最適化を実行するにはRootとTipの有効なDXFファイルを指定してください。")
            return
        try:
            ox = self.sb_ox.value()
            oy = self.sb_oy.value()
            opt_angle = self.engine.find_optimal_rotation(f1, f2, ox, oy)
            self.sb_rot.setValue(round(opt_angle, 1))
            self.update_preview()
        except Exception as e:
            QMessageBox.critical(self, "最適化エラー", f"最適化中にエラーが発生しました:\n{e}")

    # ==========================================
    # 軌道計算 & 描画
    # ==========================================
    def update_preview(self):
        root_path = self.txt_root.text().strip()
        tip_path = self.txt_tip.text().strip()
        if not root_path or not tip_path:
            return

        wing_type = "Right" if self.rb_right.isChecked() else "Left"
        f1, f2 = (tip_path, root_path) if wing_type == "Right" else (root_path, tip_path)
        if self.chk_simplify_te.isChecked():
            f2 = f1

        try:
            self.trajectory_xy, self.trajectory_az, self.foam_xy, self.foam_az = self.engine.compute_trajectory(
                f1, f2,
                kerf=self.sb_kerf.value(),
                wire_l=self.sb_wire_dist.value(),
                block_w=self.sb_block_w.value(),
                ox=self.sb_ox.value(),
                oy=self.sb_oy.value(),
                shift_pct=self.slider_shift.value(),
                auto_center=False,
                reverse_path=self.chk_reverse.isChecked(),
                smooth_curves=self.chk_smooth.isChecked(),
                rotation_angle=self.sb_rot.value(),
                custom_plank_path=self.chk_custom_plank.isChecked()
            )
            self.draw_plot()
            if self.view_tabs.currentIndex() == 1:
                self.draw_3d_plot()
        except Exception as e:
            import traceback
            traceback.print_exc()

    def draw_plot(self):
        if self.trajectory_xy is None or self.trajectory_az is None:
            return

        self.ax_2d.clear()
        self.ax_2d.grid(True, linestyle='--', alpha=0.7)
        self.ax_2d.set_aspect('equal', adjustable='datalim')

        ex, ey = self.sb_ex.value(), self.sb_ey.value()
        ax_lh = self.txt_ax_lh.text().upper().strip()
        ax_lv = self.txt_ax_lv.text().upper().strip()
        ax_rh = self.txt_ax_rh.text().upper().strip()
        ax_rv = self.txt_ax_rv.text().upper().strip()

        is_simplified = self.chk_simplify_te.isChecked()
        title_suffix = " [2-DOF]" if is_simplified else ""

        if self.view_axis == "LEFT":
            machine_traj, foam_traj = self.trajectory_xy, self.foam_xy
            color_m, color_f = 'b-', 'c--'
            self.ax_2d.set_title(f"Left Tower ({ax_lh}{ax_lv}){title_suffix}")
            self.ax_2d.set_xlabel(ax_lh)
            self.ax_2d.set_ylabel(ax_lv)
        else:
            machine_traj, foam_traj = self.trajectory_az, self.foam_az
            color_m, color_f = 'g-', 'm--'
            self.ax_2d.set_title(f"Right Tower ({ax_rh}{ax_rv}){title_suffix}")
            self.ax_2d.set_xlabel(ax_rh)
            self.ax_2d.set_ylabel(ax_rv)

        self.ax_2d.plot(machine_traj[:, 0], machine_traj[:, 1], color_m, linewidth=1.5, label="Machine Trajectory")
        self.ax_2d.plot(foam_traj[:, 0], foam_traj[:, 1], color_f, linewidth=1.5, label="Foam Cut Profile")

        # 進行方向を示す矢印
        if len(machine_traj) > 5:
            p_start = machine_traj[0]
            idx_target = min(len(machine_traj) - 1, max(10, int(len(machine_traj) * 0.05)))
            p_target = machine_traj[idx_target]
            self.ax_2d.annotate('', xy=p_target, xytext=p_start,
                                arrowprops=dict(arrowstyle="-|>", color='red', lw=3, mutation_scale=22))

        # アプローチパス & 開始点 & エントリー点
        self.ax_2d.plot([ex, machine_traj[0, 0]], [ey, machine_traj[0, 1]], color='orange', linestyle='--', label="Lead In")
        self.ax_2d.plot(machine_traj[0, 0], machine_traj[0, 1], 'ro', markersize=6, label="Cut Start")
        self.ax_2d.plot(ex, ey, 'gX', markersize=10, label="Entry/Exit Point")
        self.ax_2d.legend()

        if getattr(self, 'user_zoomed', False) and getattr(self, 'saved_view_limits', None):
            self.ax_2d.set_xlim(self.saved_view_limits[0])
            self.ax_2d.set_ylim(self.saved_view_limits[1])

        self.canvas_2d.draw()

    def draw_3d_plot(self):
        if self.foam_xy is None or self.foam_az is None:
            return

        self.ax_3d.clear()
        bw_half = self.sb_block_w.value() / 2.0
        wd_half = self.sb_wire_dist.value() / 2.0

        chord_l, z_l = self.foam_xy[:, 0], self.foam_xy[:, 1]
        chord_r, z_r = self.foam_az[:, 0], self.foam_az[:, 1]
        mach_l_x, mach_l_y = self.trajectory_xy[:, 0], self.trajectory_xy[:, 1]
        mach_r_x, mach_r_y = self.trajectory_az[:, 0], self.trajectory_az[:, 1]

        x_3d_l = np.full_like(chord_l, -bw_half)
        x_3d_r = np.full_like(chord_r, bw_half)
        x_3d_mach_l = np.full_like(mach_l_x, -wd_half)
        x_3d_mach_r = np.full_like(mach_r_x, wd_half)

        # 軌道の輪郭線
        self.ax_3d.plot(x_3d_mach_l, mach_l_x, mach_l_y, 'c--', linewidth=1.5, alpha=0.7, label="Left Tower (XY)")
        self.ax_3d.plot(x_3d_mach_r, mach_r_x, mach_r_y, 'm--', linewidth=1.5, alpha=0.7, label="Right Tower (AZ)")
        self.ax_3d.plot(x_3d_l, chord_l, z_l, 'b-', linewidth=2, label="Left Foam Cut")
        self.ax_3d.plot(x_3d_r, chord_r, z_r, 'g-', linewidth=2, label="Right Foam Cut")

        # 線織面 (Ruled Surface) の描画
        step = max(1, len(chord_l) // 120)
        for i in range(0, len(chord_l), step):
            self.ax_3d.plot([x_3d_mach_l[i], x_3d_mach_r[i]], [mach_l_x[i], mach_r_x[i]], [mach_l_y[i], mach_r_y[i]], color='gray', alpha=0.2)
            self.ax_3d.plot([x_3d_l[i], x_3d_r[i]], [chord_l[i], chord_r[i]], [z_l[i], z_r[i]], color='black', alpha=0.4)

        # カット開始点
        self.ax_3d.plot([x_3d_mach_l[0]], [mach_l_x[0]], [mach_l_y[0]], 'ro')
        self.ax_3d.plot([x_3d_mach_r[0]], [mach_r_x[0]], [mach_r_y[0]], 'ro')

        self.ax_3d.set_xlabel('Wire Axis (Left-Right) mm')
        self.ax_3d.set_ylabel('Chord Axis (Front-Back) mm')
        self.ax_3d.set_zlabel('Z (Vertical) mm')
        self.ax_3d.set_title("Foam Block Cut Preview")
        self.ax_3d.legend()

        max_range = np.array([wd_half*2, mach_l_x.max()-mach_l_x.min(), mach_l_y.max()-mach_l_y.min()]).max() / 2.0
        mid_x = 0
        mid_y = (mach_l_x.max() + mach_l_x.min()) * 0.5
        mid_z = (mach_l_y.max() + mach_l_y.min()) * 0.5
        self.ax_3d.set_xlim(mid_x - max_range, mid_x + max_range)
        self.ax_3d.set_ylim(mid_y - max_range, mid_y + max_range)
        self.ax_3d.set_zlim(mid_z - max_range, mid_z + max_range)

        self.canvas_3d.draw()

    def show_3d_popup(self):
        """3Dプレビューを別ウィンドウで独立表示"""
        if self.foam_xy is None or self.foam_az is None:
            self.update_preview()
            if self.foam_xy is None:
                QMessageBox.warning(self, "エラー", "3D軌道を計算できませんでした。")
                return

        popup = QMainWindow(self)
        popup.setWindowTitle("3D Ruled Surface Preview (Pop-out)")
        popup.resize(950, 750)

        fig = Figure(figsize=(8, 6), dpi=100)
        ax = fig.add_subplot(111, projection='3d')
        canvas = FigureCanvasQTAgg(fig)
        popup.setCentralWidget(canvas)

        bw_half = self.sb_block_w.value() / 2.0
        wd_half = self.sb_wire_dist.value() / 2.0
        chord_l, z_l = self.foam_xy[:, 0], self.foam_xy[:, 1]
        chord_r, z_r = self.foam_az[:, 0], self.foam_az[:, 1]
        mach_l_x, mach_l_y = self.trajectory_xy[:, 0], self.trajectory_xy[:, 1]
        mach_r_x, mach_r_y = self.trajectory_az[:, 0], self.trajectory_az[:, 1]

        x_3d_l = np.full_like(chord_l, -bw_half)
        x_3d_r = np.full_like(chord_r, bw_half)
        x_3d_mach_l = np.full_like(mach_l_x, -wd_half)
        x_3d_mach_r = np.full_like(mach_r_x, wd_half)

        ax.plot(x_3d_mach_l, mach_l_x, mach_l_y, 'c--', linewidth=1.5, alpha=0.7, label="Left Tower (XY)")
        ax.plot(x_3d_mach_r, mach_r_x, mach_r_y, 'm--', linewidth=1.5, alpha=0.7, label="Right Tower (AZ)")
        ax.plot(x_3d_l, chord_l, z_l, 'b-', linewidth=2, label="Left Foam Cut")
        ax.plot(x_3d_r, chord_r, z_r, 'g-', linewidth=2, label="Right Foam Cut")

        step = max(1, len(chord_l) // 150)
        for i in range(0, len(chord_l), step):
            ax.plot([x_3d_mach_l[i], x_3d_mach_r[i]], [mach_l_x[i], mach_r_x[i]], [mach_l_y[i], mach_r_y[i]], color='gray', alpha=0.2)
            ax.plot([x_3d_l[i], x_3d_r[i]], [chord_l[i], chord_r[i]], [z_l[i], z_r[i]], color='black', alpha=0.4)

        ax.plot([x_3d_mach_l[0]], [mach_l_x[0]], [mach_l_y[0]], 'ro')
        ax.plot([x_3d_mach_r[0]], [mach_r_x[0]], [mach_r_y[0]], 'ro')

        ax.set_xlabel('Wire Axis (Left-Right) mm')
        ax.set_ylabel('Chord Axis (Front-Back) mm')
        ax.set_zlabel('Z (Vertical) mm')
        ax.set_title("Foam Block Cut Preview")
        ax.legend()

        max_range = np.array([wd_half*2, mach_l_x.max()-mach_l_x.min(), mach_l_y.max()-mach_l_y.min()]).max() / 2.0
        mid_x = 0
        mid_y = (mach_l_x.max() + mach_l_x.min()) * 0.5
        mid_z = (mach_l_y.max() + mach_l_y.min()) * 0.5
        ax.set_xlim(mid_x - max_range, mid_x + max_range)
        ax.set_ylim(mid_y - max_range, mid_y + max_range)
        ax.set_zlim(mid_z - max_range, mid_z + max_range)

        popup.show()
        canvas.draw()

    # ==========================================
    # マウス操作 (ズーム & パン & Entryドラッグ)
    # ==========================================
    def on_mouse_scroll(self, event):
        if event.inaxes != self.ax_2d: return
        if event.xdata is None or event.ydata is None: return

        base_scale = 1.25
        scale_factor = (1.0 / base_scale) if event.button == 'up' else base_scale

        cur_xlim = self.ax_2d.get_xlim()
        cur_ylim = self.ax_2d.get_ylim()
        xdata, ydata = event.xdata, event.ydata
        new_width = (cur_xlim[1] - cur_xlim[0]) * scale_factor
        new_height = (cur_ylim[1] - cur_ylim[0]) * scale_factor

        x_span = cur_xlim[1] - cur_xlim[0]
        y_span = cur_ylim[1] - cur_ylim[0]
        rel_x = (cur_xlim[1] - xdata) / x_span if x_span != 0 else 0.5
        rel_y = (cur_ylim[1] - ydata) / y_span if y_span != 0 else 0.5

        new_xlim = [xdata - new_width * (1.0 - rel_x), xdata + new_width * rel_x]
        new_ylim = [ydata - new_height * (1.0 - rel_y), ydata + new_height * rel_y]

        self.ax_2d.set_xlim(new_xlim)
        self.ax_2d.set_ylim(new_ylim)
        self.saved_view_limits = (new_xlim, new_ylim)
        self.user_zoomed = True
        self.canvas_2d.draw_idle()

    def on_mouse_press(self, event):
        if event.inaxes != self.ax_2d: return
        if getattr(event, 'dblclick', False):
            self.reset_view()
            return

        is_pan = (event.button in (2, 3)) or (event.button == 1 and getattr(event, 'key', None) == 'shift')
        if is_pan:
            self._pan_start = (event.x, event.y)
            self._pan_xlim = self.ax_2d.get_xlim()
            self._pan_ylim = self.ax_2d.get_ylim()
            self.canvas_2d.setCursor(Qt.SizeAllCursor)
            return

        if event.xdata is not None and event.button == 1:
            ex_px = self.ax_2d.transData.transform((self.sb_ex.value(), self.sb_ey.value()))
            if np.linalg.norm(ex_px - np.array([event.x, event.y])) < 18:
                self.dragging_entry = True

    def on_mouse_drag(self, event):
        if getattr(self, '_pan_start', None) is not None and event.x is not None and event.y is not None:
            bbox = self.ax_2d.bbox
            if bbox.width > 0 and bbox.height > 0:
                dx_px = event.x - self._pan_start[0]
                dy_px = event.y - self._pan_start[1]
                x_range = self._pan_xlim[1] - self._pan_xlim[0]
                y_range = self._pan_ylim[1] - self._pan_ylim[0]
                dx = dx_px * (x_range / bbox.width)
                dy = dy_px * (y_range / bbox.height)
                new_xlim = [self._pan_xlim[0] - dx, self._pan_xlim[1] - dx]
                new_ylim = [self._pan_ylim[0] - dy, self._pan_ylim[1] - dy]
                self.ax_2d.set_xlim(new_xlim)
                self.ax_2d.set_ylim(new_ylim)
                self.saved_view_limits = (new_xlim, new_ylim)
                self.user_zoomed = True
                self.canvas_2d.draw_idle()
            return

        if not self.dragging_entry or event.xdata is None: return
        self.sb_ex.blockSignals(True)
        self.sb_ey.blockSignals(True)
        self.sb_ex.setValue(round(event.xdata, 1))
        self.sb_ey.setValue(round(event.ydata, 1))
        self.sb_ex.blockSignals(False)
        self.sb_ey.blockSignals(False)
        self.draw_plot()

    def on_mouse_release(self, event):
        self.dragging_entry = False
        if getattr(self, '_pan_start', None) is not None:
            self.saved_view_limits = (self.ax_2d.get_xlim(), self.ax_2d.get_ylim())
            self.user_zoomed = True
            self._pan_start = None
            self.canvas_2d.setCursor(Qt.ArrowCursor)

    def zoom_in(self):
        self._zoom_relative(1.0 / 1.3)

    def zoom_out(self):
        self._zoom_relative(1.3)

    def _zoom_relative(self, scale_factor):
        cur_xlim = self.ax_2d.get_xlim()
        cur_ylim = self.ax_2d.get_ylim()
        cx = (cur_xlim[0] + cur_xlim[1]) / 2.0
        cy = (cur_ylim[0] + cur_ylim[1]) / 2.0
        new_w = (cur_xlim[1] - cur_xlim[0]) * scale_factor
        new_h = (cur_ylim[1] - cur_ylim[0]) * scale_factor
        new_xlim = [cx - new_w / 2.0, cx + new_w / 2.0]
        new_ylim = [cy - new_h / 2.0, cy + new_h / 2.0]
        self.ax_2d.set_xlim(new_xlim)
        self.ax_2d.set_ylim(new_ylim)
        self.saved_view_limits = (new_xlim, new_ylim)
        self.user_zoomed = True
        self.canvas_2d.draw_idle()

    def reset_view(self):
        self.user_zoomed = False
        self.saved_view_limits = None
        self.draw_plot()

    # ==========================================
    # Gコード生成
    # ==========================================
    def generate_gcode(self):
        if self.trajectory_xy is None:
            QMessageBox.warning(self, "警告", "先に軌道をプレビューしてください。")
            return

        axes = [
            self.txt_ax_lh.text().upper().strip(),
            self.txt_ax_lv.text().upper().strip(),
            self.txt_ax_rh.text().upper().strip(),
            self.txt_ax_rv.text().upper().strip()
        ]

        gcode_str = self.engine.generate_gcode_string(
            self.trajectory_xy, self.trajectory_az,
            self.foam_xy, self.foam_az,
            self.sb_ex.value(), self.sb_ey.value(), axes,
            target_f=self.sb_feed.value(),
            spindle_mode=self.cb_spindle.currentText(),
            s_value=self.sb_s_val.value(),
            two_axis=self.chk_simplify_te.isChecked()
        )

        save_path, _ = QFileDialog.getSaveFileName(self, "Gコードを保存", "", "G-Code Files (*.nc *.gcode)")
        if save_path:
            if not os.path.splitext(save_path)[1]:
                save_path += ".nc"
            try:
                with open(save_path, 'w', encoding='utf-8') as f:
                    f.write(gcode_str)
                QMessageBox.information(self, "保存完了", f"Gコードを保存しました:\n{save_path}")
            except Exception as e:
                QMessageBox.critical(self, "保存エラー", f"Gコード保存に失敗しました:\n{e}")


def main():
    if not PYSIDE6_AVAILABLE:
        print("エラー: PySide6 がインストールされていません。")
        print("以下のコマンドでインストールしてください:")
        print("  sudo apt update && sudo apt install -y python3-pyside6.qtwidgets")
        sys.exit(1)

    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")

    # CLI 引数の処理 (JSON設定ファイル or 2つのDXFファイル)
    kwargs = {}
    if len(sys.argv) == 2 and sys.argv[1].endswith('.json'):
        # JSONファイルから設定をロード
        with open(sys.argv[1], 'r', encoding='utf-8') as f:
            data = json.load(f)
        kwargs = data
    elif len(sys.argv) >= 3:
        kwargs['root_file'] = sys.argv[1]
        kwargs['tip_file'] = sys.argv[2]
    else:
        # デフォルトファイル探索
        for p in ['temp_foam_Plank_Root.dxf', 'temp_foam_TEPart_Center.dxf']:
            if os.path.exists(p):
                kwargs['root_file'] = os.path.abspath(p)
                kwargs['tip_file'] = os.path.abspath(p)
                if 'TEPart' in p:
                    kwargs['target_type'] = "TE Part"
                break

    window = PySideFoamCutterWindow(**kwargs)
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
