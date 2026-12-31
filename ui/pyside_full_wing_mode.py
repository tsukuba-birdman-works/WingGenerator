#!/usr/bin/env python3
"""
PySide6 (Qt6) 全翼統合生成・上反角プレビューウィンドウ (Full Wing Assembly Mode)
中央翼・第1翼・第2翼... の設定 JSON を読み込み、各接合部の絶対上反角に従って連結し、
前からの図 (Y-Z)、上からの図 (Y-X)、3Dモデルを表示・出力する。
"""

import json
import os
import sys
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, QPoint, QThread, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog,
    QFrame, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMainWindow, QMenu, QMessageBox, QProgressBar, QPushButton,
    QScrollArea, QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from core.full_wing_engine import (
    FullWingAssemblyEngine,
    load_wing_config_as_builder_params,
)
from ui.rib_cad_2d_widget import RibCAD2DWidget
from ui.rib_cad_3d_widget import RibCAD3DWidget
from ui.theme import (
    apply_app_theme,
    create_theme_toggle_button,
    get_app_icon,
    set_button_cta,
    set_widget_role,
)


class _FullWing3DWorker(QThread):
    """未キャッシュのパネル 3D メッシュをバックグラウンドで生成するスレッド"""
    progress_signal = Signal(str)
    finished_signal = Signal(dict, str)  # {cache_key: local_geoms}, build_token
    error_signal = Signal(str)

    def __init__(self, assembly_engine: FullWingAssemblyEngine, missing_tasks: List[tuple], build_token: str):
        super().__init__()
        self.assembly_engine = assembly_engine
        self.missing_tasks = missing_tasks  # [(cache_key, label, params_dict), ...]
        self.build_token = build_token

    def run(self):
        built: Dict[str, Any] = {}
        try:
            total = len(self.missing_tasks)
            for idx, (ckey, label, params) in enumerate(self.missing_tasks, start=1):
                self.progress_signal.emit(f"3D生成中 ({idx}/{total}): {label} ...")
                geoms, _ = self.assembly_engine.build_panel_local_3d(params)
                built[ckey] = geoms
            self.finished_signal.emit(built, self.build_token)
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.error_signal.emit(str(e))


class _WingSectionRow(QFrame):
    """全翼構成の 1 セクション（中央翼 または 第k翼）を入力するカードウィジェット"""
    changed = Signal()

    def __init__(self, kind: str, title_text: str, default_dihedral: float = 0.0, parent=None):
        super().__init__(parent)
        self.kind = kind  # 'center' or 'wing'
        self.params: Optional[Dict[str, Any]] = None
        self.cache_key: Optional[str] = None
        self.filepath: str = ""

        self.setFrameShape(QFrame.StyledPanel)
        set_widget_role(self, "card")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(4)

        # 上段: セクション名 + サマリ + 削除ボタン(外側翼のみ)
        top_row = QHBoxLayout()
        self.lbl_title = QLabel(title_text)
        self.lbl_title.setStyleSheet("font-weight: bold;")
        top_row.addWidget(self.lbl_title)

        self.lbl_info = QLabel("未読込")
        set_widget_role(self.lbl_info, "muted")
        self.lbl_info.setStyleSheet("font-size: 11px;")
        top_row.addWidget(self.lbl_info, stretch=1)
        lay.addLayout(top_row)

        # 中段: JSON パス + 参照 + クリア
        file_row = QHBoxLayout()
        file_row.setSpacing(4)
        self.txt_path = QLineEdit()
        self.txt_path.setPlaceholderText("設定 JSON ファイルを選択...")
        self.txt_path.setReadOnly(True)
        file_row.addWidget(self.txt_path, stretch=1)

        btn_browse = QPushButton("参照...")
        btn_browse.setProperty("compact", "true")
        btn_browse.clicked.connect(self._browse_json)
        file_row.addWidget(btn_browse)

        btn_clear = QPushButton("×")
        btn_clear.setFixedWidth(26)
        btn_clear.setProperty("compact", "true")
        btn_clear.setToolTip("設定をクリア")
        btn_clear.clicked.connect(self.clear_json)
        file_row.addWidget(btn_clear)
        lay.addLayout(file_row)

        # 下段: 左右配置モード + 接合部上反角 (絶対角度)
        opt_row = QHBoxLayout()
        opt_row.setSpacing(8)
        if self.kind == "center":
            lbl_mode = QLabel("種別: 中央翼 (Y=0 中心)")
            set_widget_role(lbl_mode, "muted")
            opt_row.addWidget(lbl_mode)
            self.combo_mode = None
        else:
            opt_row.addWidget(QLabel("配置:"))
            self.combo_mode = QComboBox()
            self.combo_mode.addItem("左右対称 (R&L)", "both")
            self.combo_mode.addItem("右翼のみ (Right)", "right")
            self.combo_mode.addItem("左翼のみ (Left)", "left")
            self.combo_mode.currentIndexChanged.connect(lambda _=0: self.changed.emit())
            opt_row.addWidget(self.combo_mode)

        opt_row.addStretch()
        self.lbl_dih = QLabel("上反角 (絶対):")
        opt_row.addWidget(self.lbl_dih)
        self.spin_dihedral = QDoubleSpinBox()
        self.spin_dihedral.setRange(-45.0, 45.0)
        self.spin_dihedral.setDecimals(2)
        self.spin_dihedral.setSingleStep(0.5)
        self.spin_dihedral.setSuffix(" °")
        self.spin_dihedral.setValue(float(default_dihedral))
        self.spin_dihedral.setFixedWidth(92)
        self.spin_dihedral.setToolTip("水平面 (Z=0) からの絶対上反角 [deg]（前の翼との相対角ではありません）")
        self.spin_dihedral.valueChanged.connect(lambda _=0: self.changed.emit())
        opt_row.addWidget(self.spin_dihedral)
        lay.addLayout(opt_row)

    def set_dihedral_mode_ui(self, mode_key: str):
        if mode_key == "disabled":
            self.lbl_dih.setText("上反角 (無効):")
            self.spin_dihedral.setEnabled(False)
            self.spin_dihedral.setToolTip("上反角モード「無効」のため 0° として扱われます")
        elif mode_key == "continuous":
            self.lbl_dih.setText("接合接線角 (絶対):")
            self.spin_dihedral.setEnabled(True)
            self.spin_dihedral.setToolTip("外端接合部での目標接線角 [deg]（根元接線角から外端へリブ区間程度で滑らかに曲げます）")
        else:
            self.lbl_dih.setText("上反角 (絶対):")
            self.spin_dihedral.setEnabled(True)
            self.spin_dihedral.setToolTip("水平面 (Z=0) からの絶対上反角 [deg]（パネル全体が直線傾斜）")

    def set_title(self, text: str):
        self.lbl_title.setText(text)

    def _browse_json(self):
        start_dir = os.path.dirname(self.filepath) if self.filepath else os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "preset"
        )
        path, _ = QFileDialog.getOpenFileName(
            self, f"{self.lbl_title.text()} の設定 JSON を選択", start_dir, "JSON Files (*.json)"
        )
        if path:
            try:
                self.load_json(path)
                self.changed.emit()
            except Exception as e:
                QMessageBox.critical(self, "読込エラー", f"設定の読み込みに失敗しました:\n{e}")

    def load_json(self, filepath: str):
        p = load_wing_config_as_builder_params(filepath)
        abs_p = os.path.abspath(filepath)
        mtime = os.path.getmtime(abs_p) if os.path.exists(abs_p) else 0.0
        self.filepath = abs_p
        self.params = p
        self.cache_key = f"{abs_p}::{mtime}"
        self.txt_path.setText(abs_p)
        span = float(p.get("wing_span", 0.0) or 0.0)
        c_r = float(p.get("chord_root", 0.0) or 0.0)
        c_t = float(p.get("chord_tip", 0.0) or 0.0)
        wt = p.get("wing_type", "Right")
        n_ribs = len(p.get("y_positions") or [])
        self.lbl_info.setText(f"[{wt}] Span={span:.0f}mm, c={c_r:.0f}→{c_t:.0f}mm, Ribs={n_ribs}")

    def clear_json(self):
        self.filepath = ""
        self.params = None
        self.cache_key = None
        self.txt_path.clear()
        self.lbl_info.setText("未読込")
        self.changed.emit()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "name": self.lbl_title.text(),
            "filepath": self.filepath,
            "mode": self.combo_mode.currentData() if self.combo_mode is not None else "center",
            "dihedral_deg": float(self.spin_dihedral.value()),
        }


class PySideFullWingWindow(QMainWindow):
    """PySide6 版 全翼生成モードウィンドウ"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("WingGenerator - Full Wing Assembly Mode (全翼生成・上反角)")
        self.setWindowIcon(get_app_icon())
        self.resize(1460, 900)
        self.setMinimumSize(1160, 720)

        self.assembly_engine = FullWingAssemblyEngine()
        self._local_2d_cache: Dict[str, Dict[str, Any]] = {}
        self._local_3d_cache: Dict[str, Dict[str, Any]] = {}
        self._weight_3d_cache: Dict[str, Any] = {}
        self._weight_window = None
        self._combined_3d_geoms: Dict[str, Any] = {}
        self._combined_3d_aux: List[Any] = []
        self._worker: Optional[_FullWing3DWorker] = None
        self._build_seq = 0
        self._wing_rows: List[_WingSectionRow] = []

        apply_app_theme(widget=self)
        self._setup_ui()

    def _setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_lay = QHBoxLayout(central)
        main_lay.setContentsMargins(10, 10, 10, 10)
        main_lay.setSpacing(10)

        splitter = QSplitter(Qt.Horizontal)
        main_lay.addWidget(splitter)

        # ==========================================
        # 左パネル: 翼構成リスト + 接合部座標 + 生成操作
        # ==========================================
        left_w = QWidget()
        left_w.setMinimumWidth(450)
        left_lay = QVBoxLayout(left_w)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.setSpacing(8)

        # 構成 JSON 保存/読込バー
        cfg_bar = QHBoxLayout()
        btn_load_asm = QPushButton("全翼構成を読込")
        btn_load_asm.clicked.connect(self.load_assembly_config)
        btn_save_asm = QPushButton("全翼構成を保存")
        btn_save_asm.clicked.connect(self.save_assembly_config)
        cfg_bar.addWidget(btn_load_asm)
        cfg_bar.addWidget(btn_save_asm)
        left_lay.addLayout(cfg_bar)

        # 翼セクション一覧（スクロール）
        grp_sec = QGroupBox("翼セクション連結（中央翼 → 外側・絶対上反角）")
        sec_vlay = QVBoxLayout(grp_sec)
        sec_vlay.setContentsMargins(6, 10, 6, 6)
        sec_vlay.setSpacing(6)

        dih_bar = QHBoxLayout()
        dih_bar.setSpacing(6)
        dih_bar.addWidget(QLabel("上反角モード:"))
        self.combo_dihedral_mode = QComboBox()
        self.combo_dihedral_mode.addItem("1. 無効 (0° フラット)", "disabled")
        self.combo_dihedral_mode.addItem("2. 不連続 (折れ角)", "discontinuous")
        self.combo_dihedral_mode.addItem("3. 連続 (滑らか曲線)", "continuous")
        self.combo_dihedral_mode.setCurrentIndex(1)
        self.combo_dihedral_mode.setToolTip(
            "無効: 0°フラット / 不連続: 接合部で折れ曲がる直線パネル / 連続: 接合部接線が設定上反角になるよう桁や部品をリブ区間程度で滑らかに曲げる"
        )
        self.combo_dihedral_mode.currentIndexChanged.connect(self._on_dihedral_mode_changed)
        dih_bar.addWidget(self.combo_dihedral_mode, stretch=1)
        sec_vlay.addLayout(dih_bar)

        # 接合ボルト締結バー（ボルト → ばね座金 → 平座金 → エンドリブ×2 → 平座金 → ロックナット）
        bolt_bar = QHBoxLayout()
        bolt_bar.setSpacing(6)
        self.chk_joint_bolts = QCheckBox("接合ボルト")
        self.chk_joint_bolts.setChecked(True)
        self.chk_joint_bolts.setToolTip(
            "接合部のエンドリブ間ボルト穴にISO規格ボルトを配置\n"
            "構成: ボルト → ばね座金 → 平座金 → エンドリブ×2 → 平座金 → ロックナット"
        )
        self.chk_joint_bolts.toggled.connect(self._on_bolt_options_changed)
        bolt_bar.addWidget(self.chk_joint_bolts)

        bolt_bar.addWidget(QLabel("種類:"))
        self.combo_bolt_type = QComboBox()
        self.combo_bolt_type.addItem("六角ボルト", "hex")
        self.combo_bolt_type.addItem("六角穴付き", "socket")
        self.combo_bolt_type.setCurrentIndex(0)
        self.combo_bolt_type.setToolTip("ボルトの頭部形状（六角ボルト / 六角穴付きキャップボルト）")
        self.combo_bolt_type.currentIndexChanged.connect(self._on_bolt_options_changed)
        bolt_bar.addWidget(self.combo_bolt_type)

        bolt_bar.addWidget(QLabel("頭側:"))
        self.combo_bolt_head = QComboBox()
        self.combo_bolt_head.addItem("翼根側 (Root→Tip)", "root")
        self.combo_bolt_head.addItem("翼端側 (Tip→Root)", "tip")
        self.combo_bolt_head.setCurrentIndex(0)
        self.combo_bolt_head.setToolTip("ボルトを通す向き（ボルト頭を翼根側にするか翼端側にするか）")
        self.combo_bolt_head.currentIndexChanged.connect(self._on_bolt_options_changed)
        bolt_bar.addWidget(self.combo_bolt_head, stretch=1)
        sec_vlay.addLayout(bolt_bar)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        self._sec_container = QWidget()
        self._sec_lay = QVBoxLayout(self._sec_container)
        self._sec_lay.setContentsMargins(2, 2, 2, 2)
        self._sec_lay.setSpacing(6)

        # Row 0: 中央翼（任意）
        self.center_row = _WingSectionRow("center", "中央翼 (Center, 任意)", default_dihedral=0.0)
        self.center_row.changed.connect(self._on_sections_changed)
        self._sec_lay.addWidget(self.center_row)

        # 初期スロット: 第1翼〜第5翼
        for k in range(1, 6):
            self._append_wing_row(default_dihedral=0.0, trigger_update=False)

        self._sec_lay.addStretch()
        scroll.setWidget(self._sec_container)
        sec_vlay.addWidget(scroll, stretch=1)

        row_btn_bar = QHBoxLayout()
        btn_add_w = QPushButton("+ 外側翼を追加")
        btn_add_w.setProperty("compact", "true")
        btn_add_w.clicked.connect(lambda: self._append_wing_row(default_dihedral=0.0, trigger_update=True))
        btn_rem_w = QPushButton("− 末尾を削除")
        btn_rem_w.setProperty("compact", "true")
        btn_rem_w.clicked.connect(self._remove_last_wing_row)
        row_btn_bar.addWidget(btn_add_w)
        row_btn_bar.addWidget(btn_rem_w)
        sec_vlay.addLayout(row_btn_bar)

        left_lay.addWidget(grp_sec, stretch=3)

        # 接合部・翼端座標サマリーテーブル
        grp_sum = QGroupBox("接合部・翼端座標サマリー")
        sum_lay = QVBoxLayout(grp_sum)
        sum_lay.setContentsMargins(6, 10, 6, 6)
        self.tbl_joints = QTableWidget(0, 4)
        self.tbl_joints.setHorizontalHeaderLabels(["セクション", "上反角(絶対)", "根元 (Y, Z)", "翼端 (Y, Z)"])
        self.tbl_joints.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tbl_joints.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tbl_joints.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.tbl_joints.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.tbl_joints.setMaximumHeight(175)
        self.tbl_joints.setEditTriggers(QTableWidget.NoEditTriggers)
        sum_lay.addWidget(self.tbl_joints)

        self.lbl_wing_totals = QLabel("投影全幅: - mm | 最大翼端高さ Z: - mm")
        set_widget_role(self.lbl_wing_totals, "muted")
        sum_lay.addWidget(self.lbl_wing_totals)

        self.lbl_bolt_warnings = QLabel("")
        self.lbl_bolt_warnings.setWordWrap(True)
        self.lbl_bolt_warnings.setVisible(False)
        sum_lay.addWidget(self.lbl_bolt_warnings)
        left_lay.addWidget(grp_sum, stretch=1)

        # 実行ボタン・プログレス
        act_row = QHBoxLayout()
        self.btn_build = QPushButton("全翼を生成・プレビュー更新")
        set_button_cta(self.btn_build, "blue")
        self.btn_build.setMinimumHeight(36)
        self.btn_build.clicked.connect(lambda: self.rebuild_views(force_3d=True))
        act_row.addWidget(self.btn_build, stretch=2)

        self.btn_weight = QPushButton("重量計算...")
        set_button_cta(self.btn_weight, "amber")
        self.btn_weight.setMinimumHeight(36)
        self.btn_weight.setToolTip("全翼の翼別重量・合計重量を計算（Batch Mode と共通の物性値・プリセットを使用）")
        self.btn_weight.clicked.connect(self.open_full_wing_weight_window)
        act_row.addWidget(self.btn_weight, stretch=1)
        left_lay.addLayout(act_row)

        exp_row = QHBoxLayout()
        self.btn_export_planform = QPushButton("平面形書き出し...")
        set_button_cta(self.btn_export_planform, "green")
        self.btn_export_planform.setMinimumHeight(34)
        self.btn_export_planform.setToolTip("全翼の平面形図（上からの図）を DXF / PNG / SVG 形式で書き出す")
        self.btn_export_planform.clicked.connect(self.export_full_wing_planform)
        exp_row.addWidget(self.btn_export_planform, stretch=1)

        self.btn_export_3d = QPushButton("3D書き出し...")
        self.btn_export_3d.setMinimumHeight(34)
        self.btn_export_3d.clicked.connect(self.export_full_wing_3d)
        exp_row.addWidget(self.btn_export_3d, stretch=1)
        left_lay.addLayout(exp_row)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        left_lay.addWidget(self.progress)

        self.lbl_status = QLabel("翼の設定 JSON を読み込んでください。")
        set_widget_role(self.lbl_status, "muted")
        left_lay.addWidget(self.lbl_status)

        splitter.addWidget(left_w)

        # ==========================================
        # 右パネル: 2D (前から・上から) / 3D プレビュー
        # ==========================================
        right_w = QWidget()
        right_lay = QVBoxLayout(right_w)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(4)

        grp_vp = QGroupBox("Full Wing Preview")
        vp_lay = QVBoxLayout(grp_vp)
        vp_lay.setContentsMargins(4, 4, 4, 4)
        vp_lay.setSpacing(4)

        self.stack = QStackedWidget()
        self.cad_2d_view = RibCAD2DWidget()
        self.cad_3d_view = RibCAD3DWidget()
        self.cad_3d_view.set_show_skins(True)
        self.stack.addWidget(self.cad_2d_view)
        self.stack.addWidget(self.cad_3d_view)

        ctrl = QWidget()
        ctrl.setFixedHeight(30)
        c_lay = QHBoxLayout(ctrl)
        c_lay.setContentsMargins(0, 0, 0, 0)
        c_lay.setSpacing(6)

        c_lay.addWidget(QLabel("表示:"))
        self.combo_view_mode = QComboBox()
        self.combo_view_mode.addItems([
            "前からの図 (Front View)",
            "上からの図 (Top View)",
            "3D (Full Wing 3D)",
        ])
        set_widget_role(self.combo_view_mode, "accent")
        self.combo_view_mode.currentIndexChanged.connect(self._on_view_mode_changed)
        c_lay.addWidget(self.combo_view_mode)

        # 2D用コントロール
        self.w_2d_ctrl = QWidget()
        l2 = QHBoxLayout(self.w_2d_ctrl)
        l2.setContentsMargins(0, 0, 0, 0)
        l2.setSpacing(4)
        btn_2d_fit = QPushButton("Fit")
        btn_2d_fit.setProperty("compact", "true")
        btn_2d_fit.clicked.connect(lambda: self.cad_2d_view.fit_to_data())
        l2.addWidget(btn_2d_fit)
        self.btn_2d_layers = QPushButton("Layers ▾")
        self.btn_2d_layers.setProperty("compact", "true")
        self.btn_2d_layers.clicked.connect(self._show_2d_layer_menu)
        l2.addWidget(self.btn_2d_layers)
        self.btn_2d_export_pf = QPushButton("平面形書き出し...")
        set_button_cta(self.btn_2d_export_pf, "green")
        self.btn_2d_export_pf.setProperty("compact", "true")
        self.btn_2d_export_pf.setToolTip("全翼の平面形図（上からの図）を DXF / PNG / SVG 形式で書き出す")
        self.btn_2d_export_pf.clicked.connect(self.export_full_wing_planform)
        l2.addWidget(self.btn_2d_export_pf)
        c_lay.addWidget(self.w_2d_ctrl)

        # 3D用コントロール
        self.w_3d_ctrl = QWidget()
        l3 = QHBoxLayout(self.w_3d_ctrl)
        l3.setContentsMargins(0, 0, 0, 0)
        l3.setSpacing(4)
        self.combo_3d_style = QComboBox()
        self.combo_3d_style.addItems(["1. CAD (Vibrant)", "2. Realistic (3D Output)", "3. CAD Gray"])
        self.combo_3d_style.currentIndexChanged.connect(self._on_3d_style_changed)
        l3.addWidget(self.combo_3d_style)

        for lbl, fn in [
            ("正面", lambda: self.cad_3d_view.set_aircraft_front_view()),
            ("上面", lambda: self.cad_3d_view.set_top_view()),
            ("側面", lambda: self.cad_3d_view.set_front_view()),
            ("斜め", lambda: self.cad_3d_view.set_isometric_view()),
            ("Fit", lambda: self.cad_3d_view.fit_to_content()),
        ]:
            b = QPushButton(lbl)
            b.setProperty("compact", "true")
            b.clicked.connect(fn)
            l3.addWidget(b)

        self.chk_3d_ribs = QCheckBox("Ribs")
        self.chk_3d_ribs.setChecked(True)
        self.chk_3d_ribs.toggled.connect(self.cad_3d_view.set_show_ribs)
        self.chk_3d_spars = QCheckBox("Spars")
        self.chk_3d_spars.setChecked(True)
        self.chk_3d_spars.toggled.connect(self.cad_3d_view.set_show_spars)
        self.chk_3d_skins = QCheckBox("Skins")
        self.chk_3d_skins.setChecked(True)
        self.chk_3d_skins.toggled.connect(self.cad_3d_view.set_show_skins)
        self.chk_3d_str = QCheckBox("Str")
        self.chk_3d_str.setChecked(True)
        self.chk_3d_str.toggled.connect(self.cad_3d_view.set_show_stringers)
        self.chk_3d_wire = QCheckBox("Wire")
        self.chk_3d_wire.setChecked(False)
        self.chk_3d_wire.toggled.connect(self.cad_3d_view.set_show_wireframe)
        for cb in (self.chk_3d_ribs, self.chk_3d_spars, self.chk_3d_skins, self.chk_3d_str, self.chk_3d_wire):
            l3.addWidget(cb)

        self.btn_gpu_viewer = QPushButton("GPU 3D")
        set_button_cta(self.btn_gpu_viewer, "blue")
        self.btn_gpu_viewer.setProperty("compact", "true")
        self.btn_gpu_viewer.setToolTip("C++ OpenGL 3.3 ネイティブ GPU 3D ビューアで全翼を高速表示")
        self.btn_gpu_viewer.clicked.connect(self._open_cpp_gpu_viewer)
        l3.addWidget(self.btn_gpu_viewer)

        self.w_3d_ctrl.setVisible(False)
        c_lay.addWidget(self.w_3d_ctrl)

        c_lay.addStretch()
        btn_theme = create_theme_toggle_button(self, compact=True)
        btn_theme.setProperty("compact", "true")
        c_lay.addWidget(btn_theme)
        vp_lay.addWidget(ctrl)
        vp_lay.addWidget(self.stack, stretch=1)

        right_lay.addWidget(grp_vp)
        splitter.addWidget(right_w)

        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 7)

    # ==========================================
    # セクション管理
    # ==========================================
    def _append_wing_row(self, default_dihedral: float = 0.0, trigger_update: bool = True) -> _WingSectionRow:
        idx = len(self._wing_rows) + 1
        row = _WingSectionRow("wing", f"第{idx}翼 (Wing {idx})", default_dihedral=default_dihedral)
        row.set_dihedral_mode_ui(self._get_dihedral_mode())
        row.changed.connect(self._on_sections_changed)
        self._wing_rows.append(row)
        # insert before trailing stretch
        insert_pos = max(0, self._sec_lay.count() - 1)
        self._sec_lay.insertWidget(insert_pos, row)
        if trigger_update:
            self._on_sections_changed()
        return row

    def _get_dihedral_mode(self) -> str:
        if hasattr(self, "combo_dihedral_mode"):
            return str(self.combo_dihedral_mode.currentData() or "discontinuous")
        return "discontinuous"

    def _on_dihedral_mode_changed(self):
        mode_key = self._get_dihedral_mode()
        self.center_row.set_dihedral_mode_ui(mode_key)
        for row in self._wing_rows:
            row.set_dihedral_mode_ui(mode_key)
        self.rebuild_views(force_3d=(self.combo_view_mode.currentIndex() == 2))

    def _remove_last_wing_row(self):
        if len(self._wing_rows) <= 1:
            return
        row = self._wing_rows.pop()
        self._sec_lay.removeWidget(row)
        row.deleteLater()
        self._on_sections_changed()

    def _collect_sections(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        if self.center_row.params is not None and self.center_row.cache_key:
            out.append({
                "kind": "center",
                "name": "中央翼",
                "params": self.center_row.params,
                "cache_key": self.center_row.cache_key,
                "mode": "center",
                "dihedral_deg": float(self.center_row.spin_dihedral.value()),
            })
        for idx, row in enumerate(self._wing_rows, start=1):
            if row.params is not None and row.cache_key:
                out.append({
                    "kind": "wing",
                    "name": f"第{idx}翼",
                    "params": row.params,
                    "cache_key": row.cache_key,
                    "mode": row.combo_mode.currentData() if row.combo_mode is not None else "both",
                    "dihedral_deg": float(row.spin_dihedral.value()),
                })
        return out

    def _ensure_2d_cache(self, sections: List[Dict[str, Any]]):
        for sec in sections:
            ck = sec["cache_key"]
            if ck not in self._local_2d_cache:
                self._local_2d_cache[ck] = self.assembly_engine.extract_panel_2d_data(sec["params"])

    # ==========================================
    # イベント・再描画
    # ==========================================
    def _on_sections_changed(self):
        self.rebuild_views(force_3d=False)

    def _on_bolt_options_changed(self):
        en = self.chk_joint_bolts.isChecked()
        self.combo_bolt_head.setEnabled(en)
        self.combo_bolt_type.setEnabled(en)
        sections = self._collect_sections()
        if not sections:
            return
        if self.combo_view_mode.currentIndex() == 2 and self._local_3d_cache:
            self._apply_assembled_3d(sections)
        else:
            self.rebuild_views(force_3d=False)

    def _get_bolt_head_side(self) -> str:
        val = self.combo_bolt_head.currentData() if hasattr(self, "combo_bolt_head") else "root"
        return str(val or "root")

    def _get_bolt_head_type(self) -> str:
        val = self.combo_bolt_type.currentData() if hasattr(self, "combo_bolt_type") else "hex"
        return str(val or "hex")

    def _update_bolt_warning_ui(self, bolt_info: Dict[str, Any]):
        warns = (bolt_info or {}).get("warnings") or []
        bolts = (bolt_info or {}).get("bolts") or []
        if warns:
            lines = ["⚠ ボルト穴ずれ警告:"] + [f"・{w}" for w in warns]
            self.lbl_bolt_warnings.setText("\n".join(lines))
            self.lbl_bolt_warnings.setStyleSheet(
                "QLabel { background: rgba(239, 68, 68, 0.16); color: #ef4444; "
                "border: 1px solid #ef4444; border-radius: 4px; padding: 6px; font-weight: bold; }"
            )
            self.lbl_bolt_warnings.setVisible(True)
        elif bolts:
            sizes = sorted({b["spec"]["name"] for b in bolts})
            self.lbl_bolt_warnings.setText(
                f"✓ 接合ボルト穴 OK ({len(bolts)}本 / {', '.join(sizes)})"
            )
            self.lbl_bolt_warnings.setStyleSheet(
                "QLabel { background: rgba(34, 197, 94, 0.12); color: #16a34a; "
                "border: 1px solid #22c55e; border-radius: 4px; padding: 4px 6px; }"
            )
            self.lbl_bolt_warnings.setVisible(True)
        else:
            self.lbl_bolt_warnings.setVisible(False)

    def _on_view_mode_changed(self, idx: int):
        is_3d = (idx == 2)
        self.w_2d_ctrl.setVisible(not is_3d)
        self.w_3d_ctrl.setVisible(is_3d)
        self.stack.setCurrentIndex(1 if is_3d else 0)
        self.rebuild_views(force_3d=is_3d)

    def _on_3d_style_changed(self, idx: int):
        styles = ("category", "realistic", "gray")
        self.cad_3d_view.set_render_style(styles[idx] if 0 <= idx < len(styles) else "category")

    def _open_cpp_gpu_viewer(self):
        if not self._combined_3d_geoms:
            QMessageBox.information(self, "GPU 3D ビューア", "先に 3D モデルを生成してください。")
            return
        try:
            from core.cpp_bridge import launch_cpp_gpu_viewer
            launch_cpp_gpu_viewer(self._combined_3d_geoms)
            self.lbl_status.setText("C++ OpenGL GPU 3D ビューアを起動しました。")
        except Exception as e:
            QMessageBox.warning(self, "GPU 3D ビューア", f"起動できませんでした:\n{e}")

    def _show_2d_layer_menu(self):
        layers = self.cad_2d_view.get_layers()
        if not layers:
            return
        menu = QMenu(self)
        act_all = menu.addAction("すべて表示")
        act_all.triggered.connect(self.cad_2d_view.show_all_layers)
        act_none = menu.addAction("すべて非表示")
        act_none.triggered.connect(self.cad_2d_view.hide_all_layers)
        menu.addSeparator()
        for lbl in layers:
            act = menu.addAction(lbl)
            act.setCheckable(True)
            act.setChecked(self.cad_2d_view.is_layer_visible(lbl))
            act.toggled.connect(lambda chk, name=lbl: self.cad_2d_view.set_layer_visible(name, chk))
        menu.exec(self.btn_2d_layers.mapToGlobal(QPoint(0, self.btn_2d_layers.height())))

    def rebuild_views(self, force_3d: bool = False):
        sections = self._collect_sections()
        if not sections:
            self.cad_2d_view.clear()
            self.cad_2d_view.set_title("翼の設定 JSON を読み込んでください")
            self.cad_2d_view.update()
            self.tbl_joints.setRowCount(0)
            self.lbl_wing_totals.setText("投影全幅: - mm | 最大翼端高さ Z: - mm")
            self.lbl_bolt_warnings.setVisible(False)
            self.lbl_status.setText("有効な翼セクションがありません。")
            return

        self._ensure_2d_cache(sections)
        d_mode = self._get_dihedral_mode()
        data_2d = self.assembly_engine.assemble_2d_views(sections, self._local_2d_cache, dihedral_mode=d_mode)
        joints_info = data_2d["joints_info"]
        self._update_joints_table(joints_info, dihedral_mode=d_mode)
        self._update_bolt_warning_ui(data_2d.get("bolt_analysis", {}))

        mode_idx = self.combo_view_mode.currentIndex()
        if mode_idx in (0, 1):
            self._render_2d_view(mode_idx, data_2d, dihedral_mode=d_mode)

        if mode_idx == 2 or force_3d:
            self._build_or_refresh_3d(sections)

    def _update_joints_table(self, joints_info: List[Dict[str, Any]], dihedral_mode: str = "discontinuous"):
        self.tbl_joints.setRowCount(len(joints_info))
        y_vals, z_vals = [0.0], [0.0]
        for r, ji in enumerate(joints_info):
            self.tbl_joints.setItem(r, 0, QTableWidgetItem(ji["panel"]))
            if dihedral_mode == "disabled":
                ang_str = "0.00° (無効)"
            elif dihedral_mode == "continuous":
                s_deg = float(ji.get("dihedral_start_deg", ji["dihedral_deg"]))
                e_deg = float(ji["dihedral_deg"])
                ang_str = f"{s_deg:.2f}°→{e_deg:.2f}°"
            else:
                ang_str = f"{ji['dihedral_deg']:.2f}°"
            it_ang = QTableWidgetItem(ang_str)
            it_ang.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.tbl_joints.setItem(r, 1, it_ang)
            self.tbl_joints.setItem(r, 2, QTableWidgetItem(f"({ji['root_y']:.1f}, {ji['root_z']:.1f})"))
            self.tbl_joints.setItem(r, 3, QTableWidgetItem(f"({ji['tip_y']:.1f}, {ji['tip_z']:.1f})"))
            y_vals.extend([ji["root_y"], ji["tip_y"]])
            z_vals.extend([ji["root_z"], ji["tip_z"]])

        proj_span = max(y_vals) - min(y_vals)
        max_z = max(z_vals)
        self.lbl_wing_totals.setText(f"投影全幅: {proj_span:.1f} mm ({proj_span/1000.0:.2f} m) | 最大翼端高さ Z: {max_z:.1f} mm")

    def _populate_2d_widget(self, target_view: RibCAD2DWidget, mode_idx: int, data_2d: Dict[str, Any], dihedral_mode: str = "discontinuous"):
        target_view.clear()
        mode_lbl_map = {"disabled": "無効 (0°)", "discontinuous": "不連続", "continuous": "連続曲線"}
        m_lbl = mode_lbl_map.get(dihedral_mode, dihedral_mode)
        if mode_idx == 0:
            # 前からの図 (Y vs Z)
            pack = data_2d["front"]
            for poly in pack["polys"]:
                target_view.add_polygon(
                    poly["pts"], fill_color=poly["fill"], border_color=poly["border"],
                    border_width=poly["width"], alpha=poly["alpha"], label=poly["label"],
                )
            for ln in pack["lines"]:
                style = Qt.DashLine if ln["style"] == "dash" else Qt.SolidLine
                target_view.add_polyline(ln["pts"], ln["color"], width=ln["width"], style=style, label=ln["label"])
            for mk in pack["markers"]:
                target_view.add_marker(mk["y"], mk["z"], shape=mk["shape"], color=mk["color"], size=6, label=mk["label"])
            target_view.set_labels("Span Y (mm) [◀ Left / Right ▶]", "Height Z (mm) [上反角反映]")
            target_view.set_title(f"Full Wing Front View (前からの図・上反角: {m_lbl})")
        else:
            # 上からの図 (Y vs -X)
            pack = data_2d["top"]
            for poly in pack["polys"]:
                target_view.add_polygon(
                    poly["pts"], fill_color=poly["fill"], border_color=poly["border"],
                    border_width=poly["width"], alpha=poly["alpha"], label=poly["label"],
                )
            for ln in pack["lines"]:
                style = Qt.DashLine if ln["style"] == "dash" else Qt.SolidLine
                target_view.add_polyline(ln["pts"], ln["color"], width=ln["width"], style=style, label=ln["label"])
            for mk in pack["markers"]:
                target_view.add_marker(mk["y"], -mk["x"], shape=mk["shape"], color=mk["color"], size=6, label=mk["label"])
            target_view.set_labels("Span Y (mm) [◀ Left / Right ▶]", "Chord X (mm) [▲ LE: 前縁 / ▼ TE: 後縁]")
            target_view.set_title(f"Full Wing Top View (上からの図・上反角: {m_lbl})")

    def _render_2d_view(self, mode_idx: int, data_2d: Dict[str, Any], dihedral_mode: str = "discontinuous"):
        self._populate_2d_widget(self.cad_2d_view, mode_idx, data_2d, dihedral_mode=dihedral_mode)
        self.cad_2d_view.fit_to_data()

    def _build_or_refresh_3d(self, sections: List[Dict[str, Any]], after_callback=None):
        missing = []
        seen_keys = set()
        for sec in sections:
            ck = sec["cache_key"]
            if ck not in self._local_3d_cache and ck not in seen_keys:
                seen_keys.add(ck)
                missing.append((ck, sec["name"], sec["params"]))

        if not missing:
            self._apply_assembled_3d(sections)
            if after_callback:
                after_callback()
            return

        self._build_seq += 1
        token = f"b_{self._build_seq}"
        if self._worker is not None and self._worker.isRunning():
            # 進行中ワーカーが終了してから再実行できるようUIロックせず待機通知
            self.lbl_status.setText("前の3D生成の完了を待機中...")
            return

        self.btn_build.setEnabled(False)
        self.progress.setVisible(True)
        self._pending_sections = sections
        self._pending_after_cb = after_callback
        self._worker = _FullWing3DWorker(self.assembly_engine, missing, token)
        self._worker.progress_signal.connect(self.lbl_status.setText)
        self._worker.finished_signal.connect(self._on_3d_worker_finished)
        self._worker.error_signal.connect(self._on_3d_worker_error)
        self._worker.start()

    def _on_3d_worker_finished(self, built: Dict[str, Any], token: str):
        self._local_3d_cache.update(built)
        self.btn_build.setEnabled(True)
        self.progress.setVisible(False)
        sections = self._collect_sections()
        self._apply_assembled_3d(sections)
        cb = getattr(self, "_pending_after_cb", None)
        self._pending_after_cb = None
        if cb:
            cb()

    def _on_3d_worker_error(self, err_msg: str):
        self.btn_build.setEnabled(True)
        self.progress.setVisible(False)
        self.lbl_status.setText("3D生成エラー")
        QMessageBox.critical(self, "3D生成エラー", f"全翼 3D モデルの生成に失敗しました:\n{err_msg}")

    def _apply_assembled_3d(self, sections: List[Dict[str, Any]]):
        d_mode = self._get_dihedral_mode()
        show_bolts = bool(self.chk_joint_bolts.isChecked()) if hasattr(self, "chk_joint_bolts") else True
        head_side = self._get_bolt_head_side()
        head_type = self._get_bolt_head_type()
        combined, aux_raw = self.assembly_engine.assemble_3d_scene(
            sections, self._local_3d_cache, dihedral_mode=d_mode,
            show_joint_bolts=show_bolts, bolt_head_side=head_side, bolt_head_type=head_type,
        )
        bolt_info = self.assembly_engine.analyze_joint_bolts(sections, dihedral_mode=d_mode)
        self._update_bolt_warning_ui(bolt_info)
        aux = [
            (pts, col, w, Qt.DashDotLine if st == "dashdot" else (Qt.DashLine if st == "dash" else Qt.SolidLine))
            for pts, col, w, st in aux_raw
        ]
        self._combined_3d_geoms = combined
        self._combined_3d_aux = aux
        mode_lbl = {"disabled": "無効/0°", "discontinuous": "不連続", "continuous": "連続曲線"}.get(d_mode, d_mode)
        self.cad_3d_view.set_full_wing_models(combined, title=f"Full Wing Assembly (全翼3D・{mode_lbl})", aux_lines=aux)
        self.lbl_status.setText(f"全翼 3D 更新完了 ({len(combined)} メッシュ / {mode_lbl})")

    # ==========================================
    # 全翼構成の保存・読込 / 3D出力
    # ==========================================
    def save_assembly_config(self):
        path, _ = QFileDialog.getSaveFileName(self, "全翼構成を保存", "full_wing_config.json", "JSON Files (*.json)")
        if not path:
            return
        if not path.lower().endswith(".json"):
            path += ".json"
        data = {
            "dihedral_mode": self._get_dihedral_mode(),
            "show_joint_bolts": bool(self.chk_joint_bolts.isChecked()),
            "bolt_head_side": self._get_bolt_head_side(),
            "bolt_head_type": self._get_bolt_head_type(),
            "center": self.center_row.to_dict(),
            "wings": [r.to_dict() for r in self._wing_rows],
        }
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            self.lbl_status.setText(f"全翼構成を保存: {os.path.basename(path)}")
        except Exception as e:
            QMessageBox.critical(self, "保存エラー", str(e))

    def load_assembly_config(self, filepath=None):
        if not filepath:
            filepath, _ = QFileDialog.getOpenFileName(self, "全翼構成を読込", "", "JSON Files (*.json)")
        if not filepath:
            return
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)

            base_dir = os.path.dirname(os.path.abspath(filepath))

            def _resolve_p(fp: str) -> str:
                if not fp:
                    return ""
                if os.path.exists(fp):
                    return fp
                cand = os.path.join(base_dir, fp)
                return cand if os.path.exists(cand) else fp

            d_mode = str(data.get("dihedral_mode", "discontinuous") or "discontinuous")
            idx_dm = self.combo_dihedral_mode.findData(d_mode)
            if idx_dm >= 0:
                self.combo_dihedral_mode.blockSignals(True)
                self.combo_dihedral_mode.setCurrentIndex(idx_dm)
                self.combo_dihedral_mode.blockSignals(False)

            if "show_joint_bolts" in data:
                self.chk_joint_bolts.blockSignals(True)
                self.chk_joint_bolts.setChecked(bool(data.get("show_joint_bolts", True)))
                self.chk_joint_bolts.blockSignals(False)
            if "bolt_head_side" in data:
                idx_bh = self.combo_bolt_head.findData(str(data.get("bolt_head_side", "root")))
                if idx_bh >= 0:
                    self.combo_bolt_head.blockSignals(True)
                    self.combo_bolt_head.setCurrentIndex(idx_bh)
                    self.combo_bolt_head.blockSignals(False)
            if "bolt_head_type" in data:
                idx_bt = self.combo_bolt_type.findData(str(data.get("bolt_head_type", "hex")))
                if idx_bt >= 0:
                    self.combo_bolt_type.blockSignals(True)
                    self.combo_bolt_type.setCurrentIndex(idx_bt)
                    self.combo_bolt_type.blockSignals(False)
            en_b = self.chk_joint_bolts.isChecked()
            self.combo_bolt_head.setEnabled(en_b)
            self.combo_bolt_type.setEnabled(en_b)

            c_cfg = data.get("center", {})
            self.center_row.blockSignals(True)
            self.center_row.spin_dihedral.setValue(float(c_cfg.get("dihedral_deg", 0.0) or 0.0))
            c_fp = _resolve_p(c_cfg.get("filepath", ""))
            if c_fp and os.path.exists(c_fp):
                self.center_row.load_json(c_fp)
            else:
                self.center_row.clear_json()
            self.center_row.set_dihedral_mode_ui(self._get_dihedral_mode())
            self.center_row.blockSignals(False)

            w_list = data.get("wings", [])
            while len(self._wing_rows) < max(1, len(w_list)):
                self._append_wing_row(default_dihedral=0.0, trigger_update=False)
            while len(self._wing_rows) > max(1, len(w_list)):
                self._remove_last_wing_row()

            cur_dm = self._get_dihedral_mode()
            for row, w_cfg in zip(self._wing_rows, w_list):
                row.blockSignals(True)
                row.spin_dihedral.setValue(float(w_cfg.get("dihedral_deg", 0.0) or 0.0))
                m_val = w_cfg.get("mode", "both")
                idx_m = row.combo_mode.findData(m_val)
                if idx_m >= 0:
                    row.combo_mode.setCurrentIndex(idx_m)
                w_fp = _resolve_p(w_cfg.get("filepath", ""))
                if w_fp and os.path.exists(w_fp):
                    row.load_json(w_fp)
                else:
                    row.clear_json()
                row.set_dihedral_mode_ui(cur_dm)
                row.blockSignals(False)

            self.rebuild_views(force_3d=(self.combo_view_mode.currentIndex() == 2))
            self.lbl_status.setText(f"全翼構成を読込: {os.path.basename(filepath)}")
        except Exception as e:
            QMessageBox.critical(self, "読込エラー", str(e))

    def export_full_wing_planform(self):
        """全翼の平面形図（上からの図）を DXF / PNG / SVG として書き出す。"""
        sections = self._collect_sections()
        if not sections:
            QMessageBox.warning(self, "出力エラー", "先に翼の設定 JSON を読み込んでください。")
            return

        path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "全翼 平面形図を書き出し",
            "full_wing_planform.dxf",
            "DXF CAD Drawing (*.dxf);;PNG Image (*.png);;SVG Vector (*.svg)",
        )
        if not path:
            return
        if not os.path.splitext(path)[1]:
            if "PNG" in (selected_filter or ""):
                path += ".png"
            elif "SVG" in (selected_filter or ""):
                path += ".svg"
            else:
                path += ".dxf"

        try:
            for sec in sections:
                ck = sec["cache_key"]
                if ck not in self._local_2d_cache:
                    self._local_2d_cache[ck] = self.assembly_engine.extract_panel_2d_data(sec["params"])
            d_mode = self._get_dihedral_mode()
            data_2d = self.assembly_engine.assemble_2d_views(sections, self._local_2d_cache, dihedral_mode=d_mode)

            export_view = RibCAD2DWidget()
            export_view.set_background_theme(self.cad_2d_view.bg_theme, self.cad_2d_view.bg_color)
            export_view.hidden_layers = set(self.cad_2d_view.hidden_layers)
            self._populate_2d_widget(export_view, 1, data_2d, dihedral_mode=d_mode)
            export_view.export_drawing(path)
            self.lbl_status.setText(f"全翼平面形図を書き出し: {os.path.basename(path)}")
            QMessageBox.information(self, "書き出し完了", f"全翼 平面形図を書き出しました:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "書き出しエラー", f"全翼 平面形図の書き出しに失敗しました:\n{e}")

    def export_full_wing_3d(self):
        sections = self._collect_sections()
        if not sections:
            QMessageBox.warning(self, "出力エラー", "先に翼の設定 JSON を読み込んでください。")
            return

        path, _ = QFileDialog.getSaveFileName(
            self,
            "全翼 3D モデルを書き出し",
            "full_wing.glb",
            "glTF Binary (*.glb);;3MF (*.3mf);;STL (*.stl);;OBJ (*.obj)",
        )
        if not path:
            return

        def _do_export():
            try:
                self.assembly_engine.export_3d_file(path, self._combined_3d_geoms)
                QMessageBox.information(self, "出力完了", f"全翼 3D モデルを書き出しました:\n{path}")
            except Exception as e:
                QMessageBox.critical(self, "出力エラー", f"3D 書き出しに失敗しました:\n{e}")

        missing = [s["cache_key"] for s in sections if s["cache_key"] not in self._local_3d_cache]
        if missing:
            self._build_or_refresh_3d(sections, after_callback=_do_export)
        else:
            self._apply_assembled_3d(sections)
            _do_export()

    def open_full_wing_weight_window(self):
        sections = self._collect_sections()
        if not sections:
            QMessageBox.warning(self, "重量計算", "先に翼の設定 JSON を読み込んでください。")
            return
        from ui.pyside_weight_window import PySideFullWingWeightWindow

        if self._weight_window is None:
            self._weight_window = PySideFullWingWeightWindow(
                self.assembly_engine,
                sections,
                weight_3d_cache=self._weight_3d_cache,
                parent=self,
            )
        else:
            self._weight_window.set_sections(sections)
        self._weight_window.show()
        self._weight_window.raise_()
        self._weight_window.activateWindow()


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")
    win = PySideFullWingWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
