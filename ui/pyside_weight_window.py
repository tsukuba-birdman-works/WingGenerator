#!/usr/bin/env python3
"""
PySide6 (Qt6) による重量計算ウィンドウ (Weight Calculator)
スタンドアロンデスクトップ実行対応
"""

import sys
import os
import json
import csv
import atexit
from typing import Dict, Any, List

try:
    from PySide6.QtCore import Qt, QThread, Signal
    from PySide6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
        QFormLayout, QLabel, QLineEdit, QDoubleSpinBox, QComboBox,
        QPushButton, QTableWidget, QTableWidgetItem, QHeaderView,
        QTabWidget, QGroupBox, QScrollArea, QProgressBar, QFileDialog,
        QMessageBox, QSplitter, QFrame
    )
    from PySide6.QtGui import QFont, QColor
    PYSIDE6_AVAILABLE = True
except ImportError:
    PYSIDE6_AVAILABLE = False

from core.weight_engine import DEFAULT_MATERIAL_PROPS, WeightCalculator
from core.export_3d import Wing3DBuilder
from core.engine import RibGeneratorEngine
from ui.theme import (
    apply_app_theme,
    create_theme_toggle_button,
    get_app_icon,
    set_button_cta,
    set_widget_role,
)


class WeightCalcThread(QThread):
    """幾何形状生成および重量計算をバックグラウンドで実行するスレッド"""
    finished_signal = Signal(list, float, dict)  # results, total_weight, analytics
    error_signal = Signal(str)
    status_signal = Signal(str)

    def __init__(self, engine, params: Dict[str, Any], mat_props: Dict[str, Any]):
        super().__init__()
        self.engine = engine
        self.params = params
        self.mat_props = mat_props

    def run(self):
        try:
            self.status_signal.emit("3D幾何メッシュを生成中... (Wing3DBuilder)")
            calc_params = self.params.copy()
            for k in [
                'export_ribs', 'export_plank', 'export_plank_sheet', 'export_te', 'export_film', 'export_stringers',
                'export_te_caps', 'export_rib_caps', 'export_connectors', 'export_diag_spars',
                'export_xbrace_wires', 'export_joint_sleeves', 'export_te_balsa', 'export_spar_balsa', 'export_rear_spar'
            ]:
                calc_params[k] = True

            builder = Wing3DBuilder(self.engine, calc_params)
            geoms, analytics = builder.build_geometry()

            self.status_signal.emit("各パーツの体積・面積・長さを計算中...")
            calc = WeightCalculator()
            results = calc.calculate_weights(geoms, self.mat_props, analytics, self.params)
            total_weight = sum(r.get('weight_g', 0.0) for r in results)

            self.finished_signal.emit(results, total_weight, analytics or {})
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.error_signal.emit(str(e))


class PySideWeightWindow(QMainWindow):
    """PySide6版 重量計算ウィンドウ"""

    MATERIAL_LABELS = {
        'foam_volume_density': 'フォーム材 体積密度 (g/cm³)',
        'foam_skin_area_density': 'フォーム材 溶融スキン密度 (g/m²)',
        'sheet_plank_volume_density': 'シートプランク 体積密度 (g/cm³)',
        'main_spar_mode': '主桁計算モード',
        'main_spar_weight_g': '主桁 固定重量 (g)',
        'main_spar_linear_density': '主桁 線密度 (g/m)',
        'carbon_tube_volume_density': 'C-パイプ 体積密度 (g/cm³)',
        'stringer_volume_density': 'ストリンガー 体積密度 (g/cm³)',
        'xbrace_linear_density': 'Xブレース 線密度 (g/m)',
        'carbon_rib_area_density': 'C-リブ 面密度 (g/m²)',
        'carbon_rib_adhesive_density': 'C-リブ 接着剤面密度 (g/m²)',
        'carbon_cap_area_density': 'C-キャップ 面密度 (g/m²)',
        'carbon_cap_adhesive_density': 'C-キャップ 接着剤面密度 (g/m²)',
        'film_area_density': 'フィルム 面密度 (g/m²)',
        'te_balsa_volume_density': '後縁バルサ 体積密度 (g/cm³)',
        'tape_linear_density': '両面テープ 線密度 (g/m)',
    }

    def __init__(self, engine=None, params=None, parent=None, cleanup_files=None):
        super().__init__(parent)
        self.setWindowTitle("WingGenerator - Weight Calculator (PySide6)")
        self.setWindowIcon(get_app_icon())
        self.resize(1320, 850)
        self.setMinimumSize(1100, 700)

        self.engine = engine if engine is not None else RibGeneratorEngine()
        self.params = params if params is not None else {}
        self._cleanup_files = list(cleanup_files or [])
        self._cleaned_up = False
        self.mat_widgets = {}
        self.current_results = []
        self.calc_thread = None
        atexit.register(self._cleanup_temp_files)

        self._setup_ui()

    def _cleanup_temp_files(self):
        if getattr(self, '_cleaned_up', False):
            return
        for fpath in getattr(self, '_cleanup_files', []):
            if fpath and os.path.exists(fpath):
                try:
                    os.remove(fpath)
                except OSError:
                    pass
        self._cleaned_up = True
        try:
            atexit.unregister(self._cleanup_temp_files)
        except Exception:
            pass

    def closeEvent(self, event):
        self._cleanup_temp_files()
        super().closeEvent(event)

    def _setup_ui(self):
        apply_app_theme(widget=self)
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QHBoxLayout(central_widget)
        main_layout.setContentsMargins(12, 12, 12, 12)
        main_layout.setSpacing(12)

        splitter = QSplitter(Qt.Horizontal)
        main_layout.addWidget(splitter)

        # ==========================================
        # 左パネル: 物性値設定 & 計算ボタン
        # ==========================================
        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(10)

        # スクロールエリア
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.StyledPanel)
        scroll_content = QWidget()
        scroll_layout = QVBoxLayout(scroll_content)
        scroll_layout.setSpacing(12)

        # グループ1: フォーム材
        gb_foam = QGroupBox("フォーム材 (Foam Materials)")
        fl_foam = QFormLayout(gb_foam)
        self._add_spin(fl_foam, 'foam_volume_density', 0.001, 1.0, 3, 0.005)
        self._add_spin(fl_foam, 'foam_skin_area_density', 0.0, 500.0, 1, 5.0)
        self._add_spin(fl_foam, 'sheet_plank_volume_density', 0.001, 2.0, 3, 0.005)
        scroll_layout.addWidget(gb_foam)

        # グループ2: 主桁
        gb_spar = QGroupBox("主桁 (Main Spar)")
        fl_spar = QFormLayout(gb_spar)
        cb_mode = QComboBox()
        cb_mode.addItem('固定重量', 'weight')
        cb_mode.addItem('計算', 'linear_density')
        def_mode = str(DEFAULT_MATERIAL_PROPS.get('main_spar_mode', 'weight'))
        cb_mode.setCurrentIndex(1 if def_mode in ('linear_density', '計算') else 0)
        cb_mode.currentIndexChanged.connect(lambda _=0: self._on_spar_mode_changed())
        self.mat_widgets['main_spar_mode'] = cb_mode
        fl_spar.addRow(self.MATERIAL_LABELS['main_spar_mode'], cb_mode)

        self._add_spin(fl_spar, 'main_spar_weight_g', 0.0, 10000.0, 1, 10.0)
        wing_spar_w = float((self.params or {}).get('main_spar_weight_g', 0.0) or 0.0)
        if wing_spar_w > 0.0 and 'main_spar_weight_g' in self.mat_widgets:
            self.mat_widgets['main_spar_weight_g'].setValue(wing_spar_w)
            self.mat_widgets['main_spar_weight_g'].setToolTip(
                f"翼設定ファイルの「主桁重量 (g)」({wing_spar_w:.1f} g) を反映しています。"
            )
        self._add_spin(fl_spar, 'main_spar_linear_density', 0.0, 1000.0, 1, 5.0)
        scroll_layout.addWidget(gb_spar)

        # グループ3: カーボンパイプ & ストリンガー & Xブレース
        gb_struct = QGroupBox("桁・ストリンガー・Xブレース")
        fl_struct = QFormLayout(gb_struct)
        self._add_spin(fl_struct, 'carbon_tube_volume_density', 0.1, 5.0, 2, 0.1)
        self._add_spin(fl_struct, 'stringer_volume_density', 0.05, 3.0, 2, 0.05)
        self._add_spin(fl_struct, 'xbrace_linear_density', 0.1, 50.0, 1, 0.5)
        scroll_layout.addWidget(gb_struct)

        # グループ4: カーボンリブ & キャップ
        gb_carbon = QGroupBox("カーボンリブ・キャップ材")
        fl_carbon = QFormLayout(gb_carbon)
        self._add_spin(fl_carbon, 'carbon_rib_area_density', 10.0, 2000.0, 1, 10.0)
        self._add_spin(fl_carbon, 'carbon_rib_adhesive_density', 0.0, 500.0, 1, 5.0)
        self._add_spin(fl_carbon, 'carbon_cap_area_density', 10.0, 2000.0, 1, 10.0)
        self._add_spin(fl_carbon, 'carbon_cap_adhesive_density', 0.0, 500.0, 1, 5.0)
        scroll_layout.addWidget(gb_carbon)

        # グループ5: フィルム・後縁バルサ・テープ
        gb_film = QGroupBox("フィルム・後縁・接着テープ")
        fl_film = QFormLayout(gb_film)
        self._add_spin(fl_film, 'film_area_density', 1.0, 200.0, 1, 1.0)
        self._add_spin(fl_film, 'te_balsa_volume_density', 0.01, 2.0, 2, 0.01)
        self._add_spin(fl_film, 'tape_linear_density', 0.1, 50.0, 1, 0.5)
        scroll_layout.addWidget(gb_film)

        scroll_layout.addStretch()
        scroll.setWidget(scroll_content)
        left_layout.addWidget(scroll)

        # プリセットボタン
        btn_preset_layout = QHBoxLayout()
        btn_load = QPushButton("プリセット読込")
        btn_load.clicked.connect(self.load_preset)
        btn_save = QPushButton("プリセット保存")
        btn_save.clicked.connect(self.save_preset)
        btn_preset_layout.addWidget(btn_load)
        btn_preset_layout.addWidget(btn_save)
        left_layout.addLayout(btn_preset_layout)

        # 計算実行ボタン
        self.btn_calc = QPushButton("重量を計算 (Calculate Weight)")
        self.btn_calc.setFixedHeight(40)
        set_button_cta(self.btn_calc, "blue")
        self.btn_calc.setStyleSheet("font-size: 14px;")
        self.btn_calc.clicked.connect(self.start_calculation)
        left_layout.addWidget(self.btn_calc)

        # プログレスバー & ステータス
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)  # インジケーター表示用
        self.progress_bar.setVisible(False)
        left_layout.addWidget(self.progress_bar)

        self.lbl_status = QLabel("")
        set_widget_role(self.lbl_status, "muted")
        left_layout.addWidget(self.lbl_status)

        left_widget.setMinimumWidth(380)
        splitter.addWidget(left_widget)

        # ==========================================
        # 右パネル: サマリーカード & レポートタブ
        # ==========================================
        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(10)

        # サマリーカード
        summary_card = QFrame()
        summary_card.setFrameShape(QFrame.StyledPanel)
        set_widget_role(summary_card, "card")
        sc_layout = QHBoxLayout(summary_card)

        v_tot = QVBoxLayout()
        lbl_tot_title = QLabel("総推定重量 (Total Estimated Weight)")
        set_widget_role(lbl_tot_title, "muted")
        lbl_tot_title.setStyleSheet("font-size: 12px; font-weight: bold;")
        self.lbl_total_weight = QLabel("0.00 g")
        set_widget_role(self.lbl_total_weight, "accent")
        self.lbl_total_weight.setStyleSheet("font-size: 26px; font-weight: bold;")
        v_tot.addWidget(lbl_tot_title)
        v_tot.addWidget(self.lbl_total_weight)
        sc_layout.addLayout(v_tot)

        sc_layout.addStretch()

        v_cnt = QVBoxLayout()
        lbl_cnt_title = QLabel("集計パーツ数")
        set_widget_role(lbl_cnt_title, "muted")
        lbl_cnt_title.setStyleSheet("font-size: 12px; font-weight: bold;")
        self.lbl_part_count = QLabel("0 点")
        set_widget_role(self.lbl_part_count, "title")
        self.lbl_part_count.setStyleSheet("font-size: 20px; font-weight: bold;")
        v_cnt.addWidget(lbl_cnt_title)
        v_cnt.addWidget(self.lbl_part_count)
        sc_layout.addLayout(v_cnt)

        sc_layout.addSpacing(24)

        v_truss = QVBoxLayout()
        lbl_truss_title = QLabel("トラス面積削減率 (平均)")
        set_widget_role(lbl_truss_title, "muted")
        lbl_truss_title.setStyleSheet("font-size: 12px; font-weight: bold;")
        self.lbl_truss_reduction = QLabel("- %")
        set_widget_role(self.lbl_truss_reduction, "title")
        self.lbl_truss_reduction.setStyleSheet("font-size: 20px; font-weight: bold;")
        v_truss.addWidget(lbl_truss_title)
        v_truss.addWidget(self.lbl_truss_reduction)
        sc_layout.addLayout(v_truss)

        btn_theme = create_theme_toggle_button(self, compact=True)
        btn_theme.setProperty("compact", "true")
        sc_layout.addWidget(btn_theme, alignment=Qt.AlignTop)

        right_layout.addWidget(summary_card)

        # タブウィジェット
        self.tabs = QTabWidget()

        # タブ1: 部品一覧詳細
        tab_detail = QWidget()
        td_layout = QVBoxLayout(tab_detail)

        # 検索フィルター & CSVエクスポート
        tb_bar = QHBoxLayout()
        tb_bar.addWidget(QLabel("フィルター:"))
        self.txt_filter = QLineEdit()
        self.txt_filter.setPlaceholderText("部品名やカテゴリで絞り込み...")
        self.txt_filter.textChanged.connect(self._filter_table)
        tb_bar.addWidget(self.txt_filter)

        btn_csv = QPushButton("CSVエクスポート")
        btn_csv.clicked.connect(self.export_csv)
        tb_bar.addWidget(btn_csv)
        td_layout.addLayout(tb_bar)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["カテゴリ", "部品名", "数量・計算式", "重量 (g)", "備考"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        td_layout.addWidget(self.table)

        self.tabs.addTab(tab_detail, "部品別詳細 (Detail)")

        # タブ2: カテゴリ別サマリー
        tab_cat = QWidget()
        tc_layout = QVBoxLayout(tab_cat)
        self.cat_table = QTableWidget(0, 4)
        self.cat_table.setHorizontalHeaderLabels(["カテゴリ名", "部品点数", "合計重量 (g)", "構成比率 (%)"])
        self.cat_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.cat_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.cat_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.cat_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.cat_table.setAlternatingRowColors(True)
        tc_layout.addWidget(self.cat_table)

        self.tabs.addTab(tab_cat, "カテゴリ別集計 (Category Breakdown)")

        right_layout.addWidget(self.tabs)
        splitter.addWidget(right_widget)

        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 7)

        self._on_spar_mode_changed()

    def _add_spin(self, layout: QFormLayout, key: str, min_val: float, max_val: float, decimals: int, step: float):
        sb = QDoubleSpinBox()
        sb.setRange(min_val, max_val)
        sb.setDecimals(decimals)
        sb.setSingleStep(step)
        sb.setValue(float(DEFAULT_MATERIAL_PROPS.get(key, 0.0)))
        layout.addRow(self.MATERIAL_LABELS.get(key, key), sb)
        self.mat_widgets[key] = sb

    def _on_spar_mode_changed(self, mode: str = ""):
        cb = self.mat_widgets.get('main_spar_mode')
        if isinstance(cb, QComboBox) and cb.currentData() is not None:
            is_fixed = (cb.currentData() == 'weight')
        else:
            is_fixed = (mode in ('固定重量', 'weight'))
        if 'main_spar_weight_g' in self.mat_widgets:
            self.mat_widgets['main_spar_weight_g'].setEnabled(is_fixed)
        if 'main_spar_linear_density' in self.mat_widgets:
            self.mat_widgets['main_spar_linear_density'].setEnabled(not is_fixed)

    def get_material_props(self) -> Dict[str, Any]:
        props = {}
        for key, w in self.mat_widgets.items():
            if isinstance(w, QComboBox):
                data = w.currentData()
                props[key] = data if data is not None else w.currentText()
            elif isinstance(w, QDoubleSpinBox):
                props[key] = w.value()
            elif isinstance(w, QLineEdit):
                props[key] = w.text()
        return props

    def start_calculation(self):
        self.btn_calc.setEnabled(False)
        self.progress_bar.setVisible(True)
        self.lbl_status.setText("計算中...")

        mat_props = self.get_material_props()
        self.calc_thread = WeightCalcThread(self.engine, self.params, mat_props)
        self.calc_thread.status_signal.connect(self.lbl_status.setText)
        self.calc_thread.finished_signal.connect(self._on_calculation_finished)
        self.calc_thread.error_signal.connect(self._on_calculation_error)
        self.calc_thread.start()

    def _on_calculation_finished(self, results: List[Dict[str, Any]], total_weight: float, analytics: Dict[str, Any] = None):
        self.current_results = results
        self.btn_calc.setEnabled(True)
        self.progress_bar.setVisible(False)
        self.lbl_status.setText("計算完了")

        # サマリー更新
        if total_weight >= 1000.0:
            self.lbl_total_weight.setText(f"{total_weight:.2f} g ({total_weight/1000.0:.3f} kg)")
        else:
            self.lbl_total_weight.setText(f"{total_weight:.2f} g")
        self.lbl_part_count.setText(f"{len(results)} 点")

        if analytics and 'rib_truss_avg_reduction_pct' in analytics:
            avg_red = float(analytics['rib_truss_avg_reduction_pct'])
            pcts = analytics.get('rib_truss_reduction_pcts', [])
            truss_cm2 = float(analytics.get('rib_truss_area_cm2', 0.0))
            before_cm2 = float(analytics.get('rib_before_truss_area_cm2', 0.0))
            self.lbl_truss_reduction.setText(f"{avg_red:.1f} %")
            if pcts:
                self.lbl_truss_reduction.setToolTip(
                    f"リブ別トラス面積削減率: 平均 {avg_red:.2f}% / 最小 {min(pcts):.1f}% 〜 最大 {max(pcts):.1f}%\n"
                    f"総削減面積: {truss_cm2:.1f} cm² / トラス前総面積: {before_cm2:.1f} cm² ({len(pcts)}枚)"
                )
        else:
            self.lbl_truss_reduction.setText("- %")
            self.lbl_truss_reduction.setToolTip("")

        # 詳細テーブル更新
        self._populate_detail_table(results)

        # カテゴリ集計更新
        self._populate_category_table(results, total_weight)

    def _populate_detail_table(self, results: List[Dict[str, Any]]):
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(results))
        for row, r in enumerate(results):
            it_cat = QTableWidgetItem(r.get('category', ''))
            it_name = QTableWidgetItem(r.get('display_name', ''))
            it_qty = QTableWidgetItem(r.get('quantity_str', ''))

            # 数値ソート用カスタムアイテム
            w_val = r.get('weight_g', 0.0)
            it_w = QTableWidgetItem(f"{w_val:.2f}")
            it_w.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            it_w.setData(Qt.UserRole, w_val)

            it_note = QTableWidgetItem(r.get('note', ''))

            self.table.setItem(row, 0, it_cat)
            self.table.setItem(row, 1, it_name)
            self.table.setItem(row, 2, it_qty)
            self.table.setItem(row, 3, it_w)
            self.table.setItem(row, 4, it_note)

        self.table.setSortingEnabled(True)

    def _populate_category_table(self, results: List[Dict[str, Any]], total_weight: float):
        cat_map: Dict[str, Dict[str, Any]] = {}
        for r in results:
            cat = r.get('category', 'その他')
            w = r.get('weight_g', 0.0)
            if cat not in cat_map:
                cat_map[cat] = {'count': 0, 'weight': 0.0}
            cat_map[cat]['count'] += 1
            cat_map[cat]['weight'] += w

        # 重量降順ソート
        sorted_cats = sorted(cat_map.items(), key=lambda x: x[1]['weight'], reverse=True)

        self.cat_table.setRowCount(len(sorted_cats))
        for row, (cat_name, data) in enumerate(sorted_cats):
            it_name = QTableWidgetItem(cat_name)
            it_cnt = QTableWidgetItem(f"{data['count']} 点")
            it_cnt.setTextAlignment(Qt.AlignCenter)

            it_w = QTableWidgetItem(f"{data['weight']:.2f}")
            it_w.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

            ratio = (data['weight'] / total_weight * 100.0) if total_weight > 0 else 0.0
            it_ratio = QTableWidgetItem(f"{ratio:.1f} %")
            it_ratio.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

            self.cat_table.setItem(row, 0, it_name)
            self.cat_table.setItem(row, 1, it_cnt)
            self.cat_table.setItem(row, 2, it_w)
            self.cat_table.setItem(row, 3, it_ratio)

    def _filter_table(self, query: str):
        query = query.strip().lower()
        for r in range(self.table.rowCount()):
            cat_txt = self.table.item(r, 0).text().lower() if self.table.item(r, 0) else ""
            name_txt = self.table.item(r, 1).text().lower() if self.table.item(r, 1) else ""
            match = (query in cat_txt) or (query in name_txt)
            self.table.setRowHidden(r, not match)

    def _on_calculation_error(self, err_msg: str):
        self.btn_calc.setEnabled(True)
        self.progress_bar.setVisible(False)
        self.lbl_status.setText("エラーが発生しました")
        QMessageBox.critical(self, "計算エラー", f"重量計算に失敗しました:\n{err_msg}")

    def save_preset(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "プリセットを保存", "weight_preset.json", "JSON Files (*.json);;All Files (*)"
        )
        if not path:
            return
        if not path.endswith('.json'):
            path += '.json'
        try:
            props = self.get_material_props()
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(props, f, indent=4, ensure_ascii=False)
            QMessageBox.information(self, "保存完了", f"プリセットを保存しました:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "保存エラー", f"保存に失敗しました:\n{e}")

    def load_preset(self):
        path, _ = QFileDialog.getOpenFileName(self, "プリセットを読込", "", "JSON Files (*.json)")
        if not path:
            return
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            for k, val in data.items():
                if k in self.mat_widgets:
                    w = self.mat_widgets[k]
                    if isinstance(w, QComboBox):
                        s_val = str(val)
                        idx_data = w.findData(s_val)
                        if idx_data >= 0:
                            w.setCurrentIndex(idx_data)
                        elif s_val in ('linear_density', '計算'):
                            w.setCurrentIndex(1)
                        elif s_val in ('weight', '固定重量'):
                            w.setCurrentIndex(0)
                        else:
                            w.setCurrentText(s_val)
                    elif isinstance(w, QDoubleSpinBox):
                        w.setValue(float(val))
                    elif isinstance(w, QLineEdit):
                        w.setText(str(val))
            wing_spar_w = float((self.params or {}).get('main_spar_weight_g', 0.0) or 0.0)
            preserved_msg = ""
            if wing_spar_w > 0.0 and 'main_spar_weight_g' in self.mat_widgets:
                self.mat_widgets['main_spar_weight_g'].setValue(wing_spar_w)
                preserved_msg = f"\n(主桁重量は翼設定ファイルの値 {wing_spar_w:.1f} g を維持しました)"
            self._on_spar_mode_changed()
            QMessageBox.information(self, "読込完了", f"プリセットを読み込みました:\n{path}{preserved_msg}")
        except Exception as e:
            QMessageBox.critical(self, "読込エラー", f"読込に失敗しました:\n{e}")

    def export_csv(self):
        if not self.current_results:
            QMessageBox.warning(self, "警告", "エクスポートする計算結果がありません。")
            return
        path, _ = QFileDialog.getSaveFileName(self, "CSVにエクスポート", "weight_report.csv", "CSV Files (*.csv)")
        if not path:
            return
        if not path.endswith('.csv'):
            path += '.csv'
        try:
            with open(path, 'w', newline='', encoding='utf-8-sig') as f:
                writer = csv.writer(f)
                writer.writerow(["カテゴリ", "部品名", "数量・計算式", "重量 (g)", "備考"])
                for r in self.current_results:
                    writer.writerow([
                        r.get('category', ''),
                        r.get('display_name', ''),
                        r.get('quantity_str', ''),
                        f"{r.get('weight_g', 0.0):.2f}",
                        r.get('note', '')
                    ])
            QMessageBox.information(self, "エクスポート完了", f"CSVを保存しました:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "エラー", f"CSV保存に失敗しました:\n{e}")


class FullWingWeightCalcThread(QThread):
    """全翼の 3D 構築と重量計算をバックグラウンドで実行するワーカースレッド"""
    finished_signal = Signal(dict)
    error_signal = Signal(str)
    status_signal = Signal(str)

    def __init__(self, assembly_engine, sections: List[Dict[str, Any]], mat_props: Dict[str, Any], weight_3d_cache=None):
        super().__init__()
        self.assembly_engine = assembly_engine
        self.sections = sections
        self.mat_props = mat_props
        self.weight_3d_cache = weight_3d_cache if weight_3d_cache is not None else {}

    def run(self):
        try:
            summary = self.assembly_engine.calculate_full_wing_weights(
                self.sections,
                self.mat_props,
                weight_3d_cache=self.weight_3d_cache,
                progress_callback=lambda msg: self.status_signal.emit(msg),
            )
            self.finished_signal.emit(summary)
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.error_signal.emit(str(e))


class PySideFullWingWeightWindow(QMainWindow):
    """全翼生成モード用の重量計算ウィンドウ（Batch Mode と共通の物性値・プリセット JSON を使用）"""

    MATERIAL_LABELS = PySideWeightWindow.MATERIAL_LABELS

    def __init__(
        self,
        assembly_engine,
        sections: List[Dict[str, Any]],
        weight_3d_cache: Optional[Dict[str, Any]] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("全翼 重量計算・レポート (Full Wing Weight Estimator)")
        self.setWindowIcon(get_app_icon())
        self.resize(1180, 760)
        self.setMinimumSize(940, 620)

        self.assembly_engine = assembly_engine
        self.sections = list(sections or [])
        self.weight_3d_cache = weight_3d_cache if weight_3d_cache is not None else {}
        self.mat_widgets: Dict[str, QWidget] = {}
        self._loaded_main_spar_weight_g = float(DEFAULT_MATERIAL_PROPS.get('main_spar_weight_g', 0.0))
        self.current_summary: Optional[Dict[str, Any]] = None
        self.calc_thread: Optional[FullWingWeightCalcThread] = None

        self._setup_ui()

    def set_sections(self, sections: List[Dict[str, Any]]):
        self.sections = list(sections or [])

    def _setup_ui(self):
        apply_app_theme(widget=self)
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QHBoxLayout(central_widget)
        main_layout.setContentsMargins(12, 12, 12, 12)
        main_layout.setSpacing(12)

        splitter = QSplitter(Qt.Horizontal)
        main_layout.addWidget(splitter)

        # ==========================================
        # 左パネル: 物性値設定 (Batch Mode と共通) & 計算ボタン
        # ==========================================
        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.StyledPanel)
        scroll_content = QWidget()
        scroll_layout = QVBoxLayout(scroll_content)
        scroll_layout.setSpacing(12)

        # グループ1: フォーム材
        gb_foam = QGroupBox("フォーム材 (Foam Materials)")
        fl_foam = QFormLayout(gb_foam)
        self._add_spin(fl_foam, 'foam_volume_density', 0.001, 1.0, 3, 0.005)
        self._add_spin(fl_foam, 'foam_skin_area_density', 0.0, 500.0, 1, 5.0)
        self._add_spin(fl_foam, 'sheet_plank_volume_density', 0.001, 2.0, 3, 0.005)
        scroll_layout.addWidget(gb_foam)

        # グループ2: 主桁
        gb_spar = QGroupBox("主桁 (Main Spar)")
        fl_spar = QFormLayout(gb_spar)
        cb_mode = QComboBox()
        cb_mode.addItem('固定重量 (各翼設定)', 'weight')
        cb_mode.addItem('計算', 'linear_density')
        def_mode = str(DEFAULT_MATERIAL_PROPS.get('main_spar_mode', 'weight'))
        cb_mode.setCurrentIndex(1 if def_mode in ('linear_density', '計算') else 0)
        cb_mode.currentIndexChanged.connect(lambda _=0: self._on_spar_mode_changed())
        self.mat_widgets['main_spar_mode'] = cb_mode
        fl_spar.addRow(self.MATERIAL_LABELS['main_spar_mode'], cb_mode)

        self.lbl_spar_note = QLabel("※ 固定重量モードでは各翼設定ファイル内の\n「主桁重量 (g)」を翼ごとに使用します。")
        self.lbl_spar_note.setWordWrap(True)
        set_widget_role(self.lbl_spar_note, "muted")
        fl_spar.addRow(self.lbl_spar_note)

        self._add_spin(fl_spar, 'main_spar_linear_density', 0.0, 1000.0, 1, 5.0)
        scroll_layout.addWidget(gb_spar)

        # グループ3: カーボンパイプ & ストリンガー & Xブレース
        gb_struct = QGroupBox("桁・ストリンガー・Xブレース")
        fl_struct = QFormLayout(gb_struct)
        self._add_spin(fl_struct, 'carbon_tube_volume_density', 0.1, 5.0, 2, 0.1)
        self._add_spin(fl_struct, 'stringer_volume_density', 0.05, 3.0, 2, 0.05)
        self._add_spin(fl_struct, 'xbrace_linear_density', 0.1, 50.0, 1, 0.5)
        scroll_layout.addWidget(gb_struct)

        # グループ4: カーボンリブ & キャップ
        gb_carbon = QGroupBox("カーボンリブ・キャップ材")
        fl_carbon = QFormLayout(gb_carbon)
        self._add_spin(fl_carbon, 'carbon_rib_area_density', 10.0, 2000.0, 1, 10.0)
        self._add_spin(fl_carbon, 'carbon_rib_adhesive_density', 0.0, 500.0, 1, 5.0)
        self._add_spin(fl_carbon, 'carbon_cap_area_density', 10.0, 2000.0, 1, 10.0)
        self._add_spin(fl_carbon, 'carbon_cap_adhesive_density', 0.0, 500.0, 1, 5.0)
        scroll_layout.addWidget(gb_carbon)

        # グループ5: フィルム・後縁バルサ・テープ
        gb_film = QGroupBox("フィルム・後縁・接着テープ")
        fl_film = QFormLayout(gb_film)
        self._add_spin(fl_film, 'film_area_density', 1.0, 200.0, 1, 1.0)
        self._add_spin(fl_film, 'te_balsa_volume_density', 0.01, 2.0, 2, 0.01)
        self._add_spin(fl_film, 'tape_linear_density', 0.1, 50.0, 1, 0.5)
        scroll_layout.addWidget(gb_film)

        scroll_layout.addStretch()
        scroll.setWidget(scroll_content)
        left_layout.addWidget(scroll)

        # プリセットボタン (Batch Mode の preset/weight.json と完全共通)
        btn_preset_layout = QHBoxLayout()
        btn_load = QPushButton("プリセット読込")
        btn_load.clicked.connect(self.load_preset)
        btn_save = QPushButton("プリセット保存")
        btn_save.clicked.connect(self.save_preset)
        btn_preset_layout.addWidget(btn_load)
        btn_preset_layout.addWidget(btn_save)
        left_layout.addLayout(btn_preset_layout)

        # 計算実行ボタン
        self.btn_calc = QPushButton("全翼重量を計算 (Calculate Full Wing)")
        self.btn_calc.setFixedHeight(40)
        set_button_cta(self.btn_calc, "blue")
        self.btn_calc.setStyleSheet("font-size: 14px;")
        self.btn_calc.clicked.connect(self.start_calculation)
        left_layout.addWidget(self.btn_calc)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(False)
        left_layout.addWidget(self.progress_bar)

        self.lbl_status = QLabel("")
        set_widget_role(self.lbl_status, "muted")
        left_layout.addWidget(self.lbl_status)

        left_widget.setMinimumWidth(380)
        splitter.addWidget(left_widget)

        # ==========================================
        # 右パネル: サマリーカード & レポートタブ
        # ==========================================
        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(10)

        summary_card = QFrame()
        summary_card.setFrameShape(QFrame.StyledPanel)
        set_widget_role(summary_card, "card")
        sc_layout = QHBoxLayout(summary_card)

        v_tot = QVBoxLayout()
        lbl_tot_title = QLabel("全翼推定合計重量 (Full Wing Total)")
        set_widget_role(lbl_tot_title, "muted")
        lbl_tot_title.setStyleSheet("font-size: 12px; font-weight: bold;")
        self.lbl_total_weight = QLabel("0.00 g")
        set_widget_role(self.lbl_total_weight, "accent")
        self.lbl_total_weight.setStyleSheet("font-size: 26px; font-weight: bold;")
        v_tot.addWidget(lbl_tot_title)
        v_tot.addWidget(self.lbl_total_weight)
        sc_layout.addLayout(v_tot)

        sc_layout.addStretch()

        v_spar = QVBoxLayout()
        lbl_spar_title = QLabel("主桁合計 (Main Spar Total)")
        set_widget_role(lbl_spar_title, "muted")
        lbl_spar_title.setStyleSheet("font-size: 12px; font-weight: bold;")
        self.lbl_spar_total = QLabel("0.00 g")
        set_widget_role(self.lbl_spar_total, "title")
        self.lbl_spar_total.setStyleSheet("font-size: 20px; font-weight: bold;")
        v_spar.addWidget(lbl_spar_title)
        v_spar.addWidget(self.lbl_spar_total)
        sc_layout.addLayout(v_spar)

        sc_layout.addSpacing(24)

        v_cnt = QVBoxLayout()
        lbl_cnt_title = QLabel("集計パネル数")
        set_widget_role(lbl_cnt_title, "muted")
        lbl_cnt_title.setStyleSheet("font-size: 12px; font-weight: bold;")
        self.lbl_panel_count = QLabel("0 枚")
        set_widget_role(self.lbl_panel_count, "title")
        self.lbl_panel_count.setStyleSheet("font-size: 20px; font-weight: bold;")
        v_cnt.addWidget(lbl_cnt_title)
        v_cnt.addWidget(self.lbl_panel_count)
        sc_layout.addLayout(v_cnt)

        btn_theme = create_theme_toggle_button(self, compact=True)
        btn_theme.setProperty("compact", "true")
        sc_layout.addWidget(btn_theme, alignment=Qt.AlignTop)

        right_layout.addWidget(summary_card)

        self.tabs = QTabWidget()

        # タブ1: 翼別サマリー
        tab_wings = QWidget()
        tw_layout = QVBoxLayout(tab_wings)
        self.wing_table = QTableWidget(0, 7)
        self.wing_table.setHorizontalHeaderLabels([
            "翼パネル", "配置", "スパン (mm)", "主桁 (g)", "主桁以外 (g)", "翼合計 (g)", "割合 (%)"
        ])
        self.wing_table.setAlternatingRowColors(True)
        self.wing_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.wing_table.setSelectionBehavior(QTableWidget.SelectRows)
        wh = self.wing_table.horizontalHeader()
        wh.setSectionResizeMode(0, QHeaderView.Stretch)
        for col_idx in range(1, 7):
            wh.setSectionResizeMode(col_idx, QHeaderView.ResizeToContents)
        tw_layout.addWidget(self.wing_table)
        self.tabs.addTab(tab_wings, "翼別サマリー (Per Wing)")

        # タブ2: カテゴリ別合計
        tab_cat = QWidget()
        tc_layout = QVBoxLayout(tab_cat)
        self.cat_table = QTableWidget(0, 4)
        self.cat_table.setHorizontalHeaderLabels(["カテゴリ", "パーツ点数", "合計重量 (g)", "割合 (%)"])
        self.cat_table.setAlternatingRowColors(True)
        self.cat_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.cat_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.cat_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.cat_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.cat_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        tc_layout.addWidget(self.cat_table)
        self.tabs.addTab(tab_cat, "カテゴリ別合計 (By Category)")

        # タブ3: 全パーツ詳細
        tab_detail = QWidget()
        td_layout = QVBoxLayout(tab_detail)
        filter_layout = QHBoxLayout()
        filter_layout.addWidget(QLabel("翼フィルタ:"))
        self.wing_filter_combo = QComboBox()
        self.wing_filter_combo.addItem("すべての翼", "")
        self.wing_filter_combo.currentIndexChanged.connect(lambda _=0: self._filter_detail_table())
        filter_layout.addWidget(self.wing_filter_combo)
        filter_layout.addWidget(QLabel("検索:"))
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("カテゴリ・部品名・備考で絞り込み...")
        self.search_input.textChanged.connect(lambda _="": self._filter_detail_table())
        filter_layout.addWidget(self.search_input, stretch=1)
        td_layout.addLayout(filter_layout)

        self.detail_table = QTableWidget(0, 6)
        self.detail_table.setHorizontalHeaderLabels(["翼パネル", "カテゴリ", "部品名", "数量・計算式", "重量 (g)", "備考"])
        self.detail_table.setAlternatingRowColors(True)
        self.detail_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.detail_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.detail_table.setSortingEnabled(True)
        dh = self.detail_table.horizontalHeader()
        dh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        dh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        dh.setSectionResizeMode(2, QHeaderView.Interactive)
        dh.setSectionResizeMode(3, QHeaderView.Interactive)
        dh.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        dh.setSectionResizeMode(5, QHeaderView.Stretch)
        self.detail_table.setColumnWidth(2, 180)
        self.detail_table.setColumnWidth(3, 180)
        td_layout.addWidget(self.detail_table)
        self.tabs.addTab(tab_detail, "全パーツ詳細 (All Parts)")

        right_layout.addWidget(self.tabs)

        # 下部ツールバー
        bottom_layout = QHBoxLayout()
        bottom_layout.addStretch()
        self.btn_export_csv = QPushButton("CSVエクスポート")
        self.btn_export_csv.clicked.connect(self.export_csv)
        bottom_layout.addWidget(self.btn_export_csv)
        right_layout.addLayout(bottom_layout)

        splitter.addWidget(right_widget)
        splitter.setSizes([380, 800])

        self._on_spar_mode_changed()

    def _add_spin(self, form_layout: QFormLayout, key: str, min_val: float, max_val: float, decimals: int, step: float):
        spin = QDoubleSpinBox()
        spin.setRange(min_val, max_val)
        spin.setDecimals(decimals)
        spin.setSingleStep(step)
        spin.setValue(float(DEFAULT_MATERIAL_PROPS.get(key, 0.0)))
        spin.setMinimumWidth(110)
        self.mat_widgets[key] = spin
        form_layout.addRow(self.MATERIAL_LABELS.get(key, key), spin)

    def _on_spar_mode_changed(self):
        cb = self.mat_widgets.get('main_spar_mode')
        if not isinstance(cb, QComboBox):
            return
        mode = cb.currentData() or cb.currentText()
        is_linear = mode in ('linear_density', '計算')
        w_lin = self.mat_widgets.get('main_spar_linear_density')
        if w_lin is not None:
            w_lin.setEnabled(is_linear)
        if hasattr(self, 'lbl_spar_note'):
            self.lbl_spar_note.setVisible(not is_linear)

    def get_material_props(self) -> Dict[str, Any]:
        props: Dict[str, Any] = {'main_spar_weight_g': self._loaded_main_spar_weight_g}
        for key, w in self.mat_widgets.items():
            if isinstance(w, QComboBox):
                data = w.currentData()
                props[key] = data if data is not None else w.currentText()
            elif isinstance(w, QDoubleSpinBox):
                props[key] = w.value()
            elif isinstance(w, QLineEdit):
                props[key] = w.text()
        return props

    def start_calculation(self):
        if not self.sections:
            QMessageBox.warning(self, "警告", "計算対象の翼セクションがありません。")
            return
        self.btn_calc.setEnabled(False)
        self.progress_bar.setVisible(True)
        self.lbl_status.setText("全翼の重量を計算中...")

        mat_props = self.get_material_props()
        self.calc_thread = FullWingWeightCalcThread(
            self.assembly_engine, self.sections, mat_props, weight_3d_cache=self.weight_3d_cache
        )
        self.calc_thread.status_signal.connect(self.lbl_status.setText)
        self.calc_thread.finished_signal.connect(self._on_calculation_finished)
        self.calc_thread.error_signal.connect(self._on_calculation_error)
        self.calc_thread.start()

    def _on_calculation_finished(self, summary: Dict[str, Any]):
        self.current_summary = summary
        self.btn_calc.setEnabled(True)
        self.progress_bar.setVisible(False)
        self.lbl_status.setText("計算完了")

        total_w = float(summary.get("total_weight_g", 0.0))
        spar_w = float(summary.get("main_spar_total_g", 0.0))
        panel_cnt = int(summary.get("panel_count", 0))

        if total_w >= 1000.0:
            self.lbl_total_weight.setText(f"{total_w:.2f} g ({total_w / 1000.0:.3f} kg)")
        else:
            self.lbl_total_weight.setText(f"{total_w:.2f} g")
        if spar_w >= 1000.0:
            self.lbl_spar_total.setText(f"{spar_w:.2f} g ({spar_w / 1000.0:.3f} kg)")
        else:
            self.lbl_spar_total.setText(f"{spar_w:.2f} g")
        self.lbl_panel_count.setText(f"{panel_cnt} 枚")

        self._populate_wing_table(summary.get("panels", []), total_w, spar_w)
        self._populate_category_table(summary.get("category_totals", []))
        self._populate_detail_table(summary.get("detail_rows", []), summary.get("panels", []))

    def _on_calculation_error(self, err_msg: str):
        self.btn_calc.setEnabled(True)
        self.progress_bar.setVisible(False)
        self.lbl_status.setText("計算エラー")
        QMessageBox.critical(self, "計算エラー", f"全翼の重量計算に失敗しました:\n{err_msg}")

    def _populate_wing_table(self, panels: List[Dict[str, Any]], total_w: float, spar_w: float):
        self.wing_table.setRowCount(len(panels) + (1 if panels else 0))
        total_span = 0.0
        for row, p in enumerate(panels):
            w_g = float(p.get("total_weight_g", 0.0))
            s_g = float(p.get("main_spar_weight_g", 0.0))
            ns_g = float(p.get("non_spar_weight_g", 0.0))
            span_mm = float(p.get("span_mm", 0.0))
            total_span += span_mm
            pct = (w_g / total_w * 100.0) if total_w > 0 else 0.0

            vals = [
                QTableWidgetItem(str(p.get("label", ""))),
                QTableWidgetItem(str(p.get("side", ""))),
                QTableWidgetItem(f"{span_mm:.1f}"),
                QTableWidgetItem(f"{s_g:.2f}"),
                QTableWidgetItem(f"{ns_g:.2f}"),
                QTableWidgetItem(f"{w_g:.2f}"),
                QTableWidgetItem(f"{pct:.1f} %"),
            ]
            for c_idx in range(2, 7):
                vals[c_idx].setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            vals[1].setTextAlignment(Qt.AlignCenter)
            f_bold = vals[5].font()
            f_bold.setBold(True)
            vals[5].setFont(f_bold)
            for c_idx, item in enumerate(vals):
                self.wing_table.setItem(row, c_idx, item)

        if panels:
            t_row = len(panels)
            non_spar_total = total_w - spar_w
            t_vals = [
                QTableWidgetItem("合計 (Full Wing Total)"),
                QTableWidgetItem(f"{len(panels)} 枚"),
                QTableWidgetItem(f"{total_span:.1f}"),
                QTableWidgetItem(f"{spar_w:.2f}"),
                QTableWidgetItem(f"{non_spar_total:.2f}"),
                QTableWidgetItem(f"{total_w:.2f}"),
                QTableWidgetItem("100.0 %"),
            ]
            for c_idx, item in enumerate(t_vals):
                f = item.font()
                f.setBold(True)
                item.setFont(f)
                if c_idx == 1:
                    item.setTextAlignment(Qt.AlignCenter)
                elif c_idx >= 2:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.wing_table.setItem(t_row, c_idx, item)

    def _populate_category_table(self, category_totals: List[Dict[str, Any]]):
        self.cat_table.setRowCount(len(category_totals))
        for row, ct in enumerate(category_totals):
            it_cat = QTableWidgetItem(str(ct.get("category", "")))
            it_cnt = QTableWidgetItem(f"{int(ct.get('count', 0))} 点")
            it_cnt.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            it_w = QTableWidgetItem(f"{float(ct.get('weight_g', 0.0)):.2f}")
            it_w.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            f_bold = it_w.font()
            f_bold.setBold(True)
            it_w.setFont(f_bold)
            it_pct = QTableWidgetItem(f"{float(ct.get('ratio_pct', 0.0)):.1f} %")
            it_pct.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

            self.cat_table.setItem(row, 0, it_cat)
            self.cat_table.setItem(row, 1, it_cnt)
            self.cat_table.setItem(row, 2, it_w)
            self.cat_table.setItem(row, 3, it_pct)

    def _populate_detail_table(self, detail_rows: List[Dict[str, Any]], panels: List[Dict[str, Any]]):
        self.wing_filter_combo.blockSignals(True)
        self.wing_filter_combo.clear()
        self.wing_filter_combo.addItem("すべての翼", "")
        for p in panels:
            self.wing_filter_combo.addItem(str(p.get("label", "")), str(p.get("label", "")))
        self.wing_filter_combo.blockSignals(False)

        self.detail_table.setSortingEnabled(False)
        self.detail_table.setRowCount(len(detail_rows))
        for row, r in enumerate(detail_rows):
            it_panel = QTableWidgetItem(str(r.get("panel_label", "")))
            it_cat = QTableWidgetItem(str(r.get("category", "")))
            it_name = QTableWidgetItem(str(r.get("display_name", "")))
            it_qty = QTableWidgetItem(str(r.get("quantity_str", "")))
            w_val = float(r.get("weight_g", 0.0))
            it_w = QTableWidgetItem()
            it_w.setData(Qt.DisplayRole, round(w_val, 2))
            it_w.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            it_note = QTableWidgetItem(str(r.get("note", "")))

            self.detail_table.setItem(row, 0, it_panel)
            self.detail_table.setItem(row, 1, it_cat)
            self.detail_table.setItem(row, 2, it_name)
            self.detail_table.setItem(row, 3, it_qty)
            self.detail_table.setItem(row, 4, it_w)
            self.detail_table.setItem(row, 5, it_note)

        self.detail_table.setSortingEnabled(True)
        self._filter_detail_table()

    def _filter_detail_table(self):
        wing_sel = self.wing_filter_combo.currentData() or ""
        q = self.search_input.text().strip().lower()
        for row in range(self.detail_table.rowCount()):
            p_item = self.detail_table.item(row, 0)
            p_txt = p_item.text() if p_item else ""
            if wing_sel and p_txt != wing_sel:
                self.detail_table.setRowHidden(row, True)
                continue
            if not q:
                self.detail_table.setRowHidden(row, False)
                continue
            match = False
            for col in (0, 1, 2, 3, 5):
                it = self.detail_table.item(row, col)
                if it and q in it.text().lower():
                    match = True
                    break
            self.detail_table.setRowHidden(row, not match)

    def save_preset(self):
        start_dir = "preset/weight.json" if os.path.isdir("preset") else "weight_preset.json"
        path, _ = QFileDialog.getSaveFileName(
            self, "プリセットを保存 (Batch Mode 共通)", start_dir, "JSON Files (*.json);;All Files (*)"
        )
        if not path:
            return
        if not path.endswith('.json'):
            path += '.json'
        try:
            props = self.get_material_props()
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(props, f, indent=4, ensure_ascii=False)
            QMessageBox.information(self, "保存完了", f"プリセットを保存しました:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "保存エラー", f"保存に失敗しました:\n{e}")

    def load_preset_file(self, path: str):
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if 'main_spar_weight_g' in data:
            try:
                self._loaded_main_spar_weight_g = float(data['main_spar_weight_g'])
            except Exception:
                pass
        for k, val in data.items():
            if k in self.mat_widgets:
                w = self.mat_widgets[k]
                if isinstance(w, QComboBox):
                    s_val = str(val)
                    idx_data = w.findData(s_val)
                    if idx_data >= 0:
                        w.setCurrentIndex(idx_data)
                    elif s_val in ('linear_density', '計算'):
                        w.setCurrentIndex(1)
                    elif s_val in ('weight', '固定重量'):
                        w.setCurrentIndex(0)
                    else:
                        w.setCurrentText(s_val)
                elif isinstance(w, QDoubleSpinBox):
                    w.setValue(float(val))
                elif isinstance(w, QLineEdit):
                    w.setText(str(val))
        self._on_spar_mode_changed()

    def load_preset(self):
        start_dir = "preset" if os.path.isdir("preset") else ""
        path, _ = QFileDialog.getOpenFileName(
            self, "プリセットを読込 (Batch Mode 共通)", start_dir, "JSON Files (*.json)"
        )
        if not path:
            return
        try:
            self.load_preset_file(path)
            QMessageBox.information(self, "読込完了", f"プリセットを読み込みました:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "読込エラー", f"読込に失敗しました:\n{e}")

    def export_csv_to_path(self, path: str):
        if not self.current_summary:
            raise ValueError("エクスポートする計算結果がありません。")
        with open(path, 'w', newline='', encoding='utf-8-sig') as f:
            writer = csv.writer(f)
            writer.writerow(["[翼別サマリー]"])
            writer.writerow(["翼パネル", "配置", "スパン (mm)", "主桁 (g)", "主桁以外 (g)", "翼合計 (g)", "割合 (%)"])
            total_w = float(self.current_summary.get("total_weight_g", 0.0))
            spar_w = float(self.current_summary.get("main_spar_total_g", 0.0))
            for p in self.current_summary.get("panels", []):
                w_g = float(p.get("total_weight_g", 0.0))
                pct = (w_g / total_w * 100.0) if total_w > 0 else 0.0
                writer.writerow([
                    p.get("label", ""),
                    p.get("side", ""),
                    f"{float(p.get('span_mm', 0.0)):.1f}",
                    f"{float(p.get('main_spar_weight_g', 0.0)):.2f}",
                    f"{float(p.get('non_spar_weight_g', 0.0)):.2f}",
                    f"{w_g:.2f}",
                    f"{pct:.1f}",
                ])
            writer.writerow([
                "合計 (Full Wing Total)",
                f"{len(self.current_summary.get('panels', []))} 枚",
                f"{sum(float(p.get('span_mm', 0.0)) for p in self.current_summary.get('panels', [])):.1f}",
                f"{spar_w:.2f}",
                f"{total_w - spar_w:.2f}",
                f"{total_w:.2f}",
                "100.0",
            ])
            writer.writerow([])
            writer.writerow(["[カテゴリ別合計]"])
            writer.writerow(["カテゴリ", "パーツ点数", "合計重量 (g)", "割合 (%)"])
            for ct in self.current_summary.get("category_totals", []):
                writer.writerow([
                    ct.get("category", ""),
                    int(ct.get("count", 0)),
                    f"{float(ct.get('weight_g', 0.0)):.2f}",
                    f"{float(ct.get('ratio_pct', 0.0)):.1f}",
                ])
            writer.writerow([])
            writer.writerow(["[全パーツ詳細]"])
            writer.writerow(["翼パネル", "カテゴリ", "部品名", "数量・計算式", "重量 (g)", "備考"])
            for r in self.current_summary.get("detail_rows", []):
                writer.writerow([
                    r.get("panel_label", ""),
                    r.get("category", ""),
                    r.get("display_name", ""),
                    r.get("quantity_str", ""),
                    f"{float(r.get('weight_g', 0.0)):.2f}",
                    r.get("note", ""),
                ])

    def export_csv(self):
        if not self.current_summary:
            QMessageBox.warning(self, "警告", "エクスポートする計算結果がありません。")
            return
        path, _ = QFileDialog.getSaveFileName(self, "CSVにエクスポート", "full_wing_weight_report.csv", "CSV Files (*.csv)")
        if not path:
            return
        if not path.endswith('.csv'):
            path += '.csv'
        try:
            self.export_csv_to_path(path)
            QMessageBox.information(self, "エクスポート完了", f"CSVを保存しました:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "エラー", f"CSV保存に失敗しました:\n{e}")


def load_preset_params(preset_path: str) -> Dict[str, Any]:
    """プリセットJSONまたはビルダーparamsから辞書を展開・構築するヘルパー"""
    import numpy as np
    if not os.path.exists(preset_path):
        return {}
    with open(preset_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    # 1. すでに _get_builder_params の出力（フラットな辞書）の場合
    if 'y_positions' in data:
        for k in ['root_bolt1', 'root_bolt2', 'tip_bolt1', 'tip_bolt2']:
            if k in data and isinstance(data[k], list):
                data[k] = tuple(data[k])
        if 'xb_zones' in data and isinstance(data['xb_zones'], list):
            data['xb_zones'] = [tuple(z) if isinstance(z, list) else z for z in data['xb_zones']]
        return data

    # 2. 階層構造のプリセットJSONの場合（standalone 実行時）
    params: Dict[str, Any] = {}
    for tab, groups in data.items():
        if isinstance(groups, dict):
            for grp, p in groups.items():
                if isinstance(p, dict):
                    params.update(p)
                else:
                    params[grp] = p
        else:
            params[tab] = groups

    def safe_f(v, default=0.0):
        try:
            return float(v) if v is not None and str(v).strip() != '' else default
        except Exception:
            return default

    def safe_i(v, default=0):
        try:
            return int(v) if v is not None and str(v).strip() != '' else default
        except Exception:
            return default

    def safe_b(v, default=False):
        if isinstance(v, bool): return v
        if isinstance(v, str): return v.lower() in ('true', '1', 'yes')
        return bool(v) if v is not None else default

    # ファイルパス
    file1 = params.get('file1_path', params.get('file1', ''))
    file2 = params.get('file2_path', params.get('file2', ''))
    params['file1'] = os.path.abspath(file1) if file1 else ''
    params['file2'] = os.path.abspath(file2) if file2 else ''

    float_keys = [
        'joint_length', 'wing_span', 'rib_interval', 'chord_root', 'chord_tip',
        'spar_pos_root', 'spar_pos_tip', 'washout_root', 'washout_tip', 'base_aoa', 'airspeed', 'jig_thickness',
        'plank_start', 'plank_end', 'plank_thick', 'plank_part_start', 'plank_part_end',
        'te_cut', 'te_overlap', 'beam_width', 'edge_beam_width', 'margin_spar',
        'margin_bolt', 'margin_outer', 'margin_outer_edge', 'base_truss_angle',
        'truss_fillet', 'min_hole_dia', 'xbrace_offset', 'rib_thick', 'root_rib_thick', 'tip_rib_thick', 'cr_thick',
        'te_cap_thick', 'rc1_start', 'rc1_end', 'rc1_thick', 'rc1_width',
        'rc2_start', 'rc2_end', 'rc2_thick', 'rc2_width', 'te_balsa_start',
        'te_balsa_end', 'te_balsa_thick', 'main_spar_balsa_od', 'rear_spar_balsa_od', 'spar_balsa_thick', 'le_interp_range', 'le_interp_divisions',
        'te_cap_uf_w', 'te_cap_lf_w', 'te_cap_ur_w', 'te_cap_lr_w',
        'truss_tab_width', 'main_spar_support_w', 'main_spar_support_h', 'main_spar_support_thick',
        'tab_thickness', 'outer_tab_width', 'outer_tab_interval', 'tab_angle_deg', 'tab_exclusion_stringer',
        'rear_spar_cutoff_start', 'rear_spar_main_conn', 'main_spar_weight_g',
        'bolt_spacer_inner_dia', 'bolt_spacer_length',
        'plank_zone_A_start', 'plank_zone_A_end', 'plank_zone_A_thick',
        'plank_zone_B_start', 'plank_zone_B_end', 'plank_zone_B_thick',
        'plank_zone_C_start', 'plank_zone_C_end', 'plank_zone_C_thick',
        'plank_zone_D_start', 'plank_zone_D_end', 'plank_zone_D_thick',
        'plank_zone_E_start', 'plank_zone_E_end', 'plank_zone_E_thick'
    ]
    for k in float_keys:
        params[k] = safe_f(params.get(k))

    for k in ['front_spar_dx', 'front_spar_dy', 'front_spar_dx_root', 'front_spar_dy_root',
              'front_spar_dx_tip', 'front_spar_dy_tip',
              'front_spar2_dx', 'front_spar2_dy', 'front_spar2_dx_root', 'front_spar2_dy_root',
              'front_spar2_dx_tip', 'front_spar2_dy_tip',
              'rear_spar_dx_root', 'rear_spar_dy_root',
              'rear_spar_dx_tip', 'rear_spar_dy_tip', 'rear_spar_dx', 'rear_spar_dy']:
        params[k] = safe_f(params.get(k), default=None)

    for k in ['spar_hole_dia', 'spar_hole_dv', 'front_spar_dia', 'front_spar2_dia', 'rear_spar_dia', 'xbrace_dia', 'xbrace_wire_dia',
              'front_spar_inner_dia', 'front_spar2_inner_dia', 'rear_spar_inner_dia', 'main_spar_inner_dia']:
        params[k] = safe_f(params.get(k), default=-1.0)

    for k in ['truss_front_n', 'truss_rear_n']:
        params[k] = safe_i(params.get(k), default=0)

    bool_keys = [
        'te_cap_uf_act', 'te_cap_lf_act', 'te_cap_ur_act', 'te_cap_lr_act',
        'rc1_act', 'rc1_recess', 'rc2_act', 'rc2_recess', 'te_balsa_act', 'main_spar_balsa_act', 'rear_spar_balsa_act', 'diag1_active', 'diag2_active',
        'rear_spar_cutoff_act', 'tabs_active', 'le_interp_active',
        'cr_root_in_act', 'cr_root_out_act', 'cr_tip_in_act', 'cr_tip_out_act',
        'export_main_spar', 'export_front_spar', 'export_rear_spar', 'export_plank', 'export_plank_sheet',
        'export_te', 'export_connectors', 'export_stringers', 'export_xbrace_wires',
        'export_diag_spars', 'export_carbon_ribs', 'export_te_caps', 'export_rib_caps',
        'export_te_balsa', 'export_spar_balsa', 'export_film', 'export_joint_sleeves', 'export_custom_parts',
        'plank_stepped_act',
        'plank_zone_A_act', 'plank_zone_A_linear',
        'plank_zone_B_act', 'plank_zone_B_linear',
        'plank_zone_C_act', 'plank_zone_C_linear',
        'plank_zone_D_act', 'plank_zone_D_linear',
        'plank_zone_E_act', 'plank_zone_E_linear'
    ]
    for k in bool_keys:
        params[k] = safe_b(params.get(k))

    # y_positions の計算 (中央翼・センターリブ通常/なし対応)
    span = params['wing_span']
    interval = params['rib_interval']
    wing_type = str(params.get('wing_type', 'Right') or 'Right')
    center_rib_mode = str(params.get('center_rib_mode', '通常') or '通常')
    params['wing_type'] = wing_type
    params['center_rib_mode'] = center_rib_mode
    params['y_positions'] = RibGeneratorEngine.compute_rib_y_positions(span, interval, wing_type, center_rib_mode)

    params['xb_zones'] = []
    offset_xb = safe_f(params.get('xbrace_offset', 0.0))
    for s_k, e_k in [('xb_start_a', 'xb_end_a'), ('xb_start_b', 'xb_end_b'), ('xb_start_c', 'xb_end_c')]:
        s_val, e_val = safe_f(params.get(s_k), -1), safe_f(params.get(e_k), -1)
        if s_val >= 0 and e_val > s_val:
            params['xb_zones'].append((s_val, e_val, offset_xb))

    params['connectors'] = []
    for i in range(1, 5):
        y_val = safe_f(params.get(f'conn{i}_y'), -1)
        t_val = params.get(f'conn{i}_type', '')
        if y_val >= 0 and t_val:
            params['connectors'].append((y_val, t_val))

    y_cnt = len(params['y_positions'])
    is_center = wing_type in ('Center', '中央', 'center', 'Center (中央)')
    if is_center and y_cnt > 0:
        has_center_rib = any(abs(y) < 1e-3 for y in params['y_positions'])
        cr_cfgs = []
        if has_center_rib:
            c_idx = int(np.argmin([abs(y) for y in params['y_positions']]))
            cr_cfgs.extend([
                {'loc': 'root', 'pos': 'inner', 'idx': c_idx, 'act': bool(params.get('cr_root_in_act', False)), 'te': True},
                {'loc': 'root', 'pos': 'outer', 'idx': c_idx, 'act': bool(params.get('cr_root_out_act', False)), 'te': bool(params.get('cr_root_out_te', False))},
            ])
        cr_cfgs.extend([
            {'loc': 'tip', 'pos': 'inner', 'idx': 0, 'act': bool(params.get('cr_tip_in_act', False)), 'te': True},
            {'loc': 'tip', 'pos': 'outer', 'idx': 0, 'act': bool(params.get('cr_tip_out_act', False)), 'te': bool(params.get('cr_tip_out_te', False))},
            {'loc': 'tip', 'pos': 'inner', 'idx': y_cnt - 1, 'act': bool(params.get('cr_tip_in_act', False)), 'te': True},
            {'loc': 'tip', 'pos': 'outer', 'idx': y_cnt - 1, 'act': bool(params.get('cr_tip_out_act', False)), 'te': bool(params.get('cr_tip_out_te', False))},
        ])
        params['carbon_rib_configs'] = cr_cfgs
    else:
        params['carbon_rib_configs'] = [
            {'loc': 'root', 'pos': 'inner', 'idx': 0, 'act': bool(params.get('cr_root_in_act', False)), 'te': True},
            {'loc': 'root', 'pos': 'outer', 'idx': 0, 'act': bool(params.get('cr_root_out_act', False)), 'te': bool(params.get('cr_root_out_te', False))},
            {'loc': 'tip', 'pos': 'inner', 'idx': max(0, y_cnt - 1), 'act': bool(params.get('cr_tip_in_act', False)), 'te': True},
            {'loc': 'tip', 'pos': 'outer', 'idx': max(0, y_cnt - 1), 'act': bool(params.get('cr_tip_out_act', False)), 'te': bool(params.get('cr_tip_out_te', False))},
        ]
    joint_sleeves = []
    for idx in (1, 2):
        if safe_b(params.get(f'js{idx}_act', False)):
            joint_sleeves.append({
                'type': str(params.get(f'js{idx}_type', 'Foam+Cap') or 'Foam+Cap'),
                'start': safe_f(params.get(f'js{idx}_start'), 0.0),
                'end': safe_f(params.get(f'js{idx}_end'), 0.0),
                'out_dia': safe_f(params.get(f'js{idx}_out_dia'), 0.0),
                't1': safe_f(params.get(f'js{idx}_t1'), 0.0),
                't2': safe_f(params.get(f'js{idx}_t2'), 0.0),
            })
    params['joint_sleeves'] = joint_sleeves
    str_data = []
    for name in ["A", "B", "C", "D", "E"]:
        act = safe_b(params.get(f'str_{name}_active', False))
        pos_str = str(params.get(f'str_{name}_pos', '')).strip()
        if not act or not pos_str:
            continue
        try:
            dxf_p = str(params.get(f'str_{name}_dxf', '')).strip()
            if dxf_p and not os.path.isabs(dxf_p):
                dxf_p = os.path.abspath(dxf_p)
            str_data.append({
                'id': f'str_{name}',
                'pos': float(pos_str),
                'w': safe_f(params.get(f'str_{name}_w'), 5.0),
                'd': safe_f(params.get(f'str_{name}_d'), 4.0),
                'cap_t': max(0.0, safe_f(params.get(f'str_{name}_cap_t'), 0.0)),
                'cap_w': max(0.0, safe_f(params.get(f'str_{name}_cap_w'), 0.0)),
                'y_start': None,
                'y_end': None,
                'plank_int': safe_b(params.get(f'str_{name}_plank_int', False)),
                'use_dxf': safe_b(params.get(f'str_{name}_use_dxf', False)),
                'dxf_path': dxf_p,
            })
        except Exception:
            pass
    for idx in range(1, 7):
        act = safe_b(params.get(f'lstr_{idx}_active', False))
        pos_str = str(params.get(f'lstr_{idx}_pos', '')).strip()
        if not act or not pos_str:
            continue
        try:
            dxf_p = str(params.get(f'lstr_{idx}_dxf', '')).strip()
            if dxf_p and not os.path.isabs(dxf_p):
                dxf_p = os.path.abspath(dxf_p)
            ys_raw = str(params.get(f'lstr_{idx}_y_start', '')).strip()
            ye_raw = str(params.get(f'lstr_{idx}_y_end', '')).strip()
            str_data.append({
                'id': f'lstr_{idx}',
                'pos': float(pos_str),
                'w': safe_f(params.get(f'lstr_{idx}_w'), 5.0),
                'd': safe_f(params.get(f'lstr_{idx}_d'), 4.0),
                'cap_t': max(0.0, safe_f(params.get(f'lstr_{idx}_cap_t'), 0.0)),
                'cap_w': max(0.0, safe_f(params.get(f'lstr_{idx}_cap_w'), 0.0)),
                'y_start': float(ys_raw) if ys_raw else None,
                'y_end': float(ye_raw) if ye_raw else None,
                'plank_int': safe_b(params.get(f'lstr_{idx}_plank_int', False)),
                'use_dxf': safe_b(params.get(f'lstr_{idx}_use_dxf', False)),
                'dxf_path': dxf_p,
            })
        except Exception:
            pass
    params['stringers_data'] = str_data

    plank_zones = []
    for name in ["A", "B", "C", "D", "E"]:
        act = safe_b(params.get(f'plank_zone_{name}_act', False))
        s_val = safe_f(params.get(f'plank_zone_{name}_start'), 0.0)
        e_val = safe_f(params.get(f'plank_zone_{name}_end'), 0.0)
        th_val = safe_f(params.get(f'plank_zone_{name}_thick'), 2.0)
        lin_val = safe_b(params.get(f'plank_zone_{name}_linear', False))
        type_val = str(params.get(f'plank_zone_{name}_type', '立体切り出し') or '立体切り出し')
        if act and e_val > s_val:
            plank_zones.append({
                'name': name,
                'start': s_val,
                'end': e_val,
                'thick': th_val,
                'linear': lin_val,
                'type': type_val
            })
    plank_zones.sort(key=lambda z: z['start'])
    params['plank_zones'] = plank_zones
    if not str(params.get('mat_plank_sheet', '') or '').strip():
        params['mat_plank_sheet'] = 'Ethylene Sheet (White)'
    if plank_zones and params.get('plank_stepped_act', False):
        params['plank_start'] = min(z['start'] for z in plank_zones)
        params['plank_end'] = max(z['end'] for z in plank_zones)
        params['plank_thick'] = max(z['thick'] for z in plank_zones)
    params['truss_angles_dict'] = {}
    params['wing_type'] = params.get('wing_type', 'Linear')
    params['root_bolt1'] = (safe_f(params.get('root_bolt1_dx'), None), safe_f(params.get('root_bolt1_dy'), None), safe_f(params.get('root_bolt1_dia'), -1.0))
    params['root_bolt2'] = (safe_f(params.get('root_bolt2_dx'), None), safe_f(params.get('root_bolt2_dy'), None), safe_f(params.get('root_bolt2_dia'), -1.0))
    params['tip_bolt1'] = (safe_f(params.get('tip_bolt1_dx'), None), safe_f(params.get('tip_bolt1_dy'), None), safe_f(params.get('tip_bolt1_dia'), -1.0))
    params['tip_bolt2'] = (safe_f(params.get('tip_bolt2_dx'), None), safe_f(params.get('tip_bolt2_dy'), None), safe_f(params.get('tip_bolt2_dia'), -1.0))

    return params


def main():
    if not PYSIDE6_AVAILABLE:
        print("エラー: PySide6 がインストールされていません。")
        print("以下のコマンドでインストールしてください:")
        print("  sudo apt update && sudo apt install -y python3-pyside6.qtwidgets")
        sys.exit(1)

    app = QApplication(sys.argv)
    app.setStyle("Fusion")  # モダンで統一感のあるFusionスタイル

    # コマンドライン引数でプリセット指定可能
    preset_file = sys.argv[1] if len(sys.argv) > 1 else 'preset/27_tespi.json'
    if not os.path.exists(preset_file):
        preset_file = 'preset/Ribgenerator.json'

    params = {}
    cleanup_files = []
    if os.path.exists(preset_file):
        with open(preset_file, 'r', encoding='utf-8') as f:
            raw_json = json.load(f)
        if isinstance(raw_json, dict) and raw_json.pop('_temp_cleanup', False):
            cleanup_files.append(os.path.abspath(preset_file))
        if isinstance(raw_json, dict) and 'y_positions' in raw_json and 'stringers_data' in raw_json:
            params = raw_json
        else:
            params = load_preset_params(preset_file)

    engine = RibGeneratorEngine()
    window = PySideWeightWindow(engine=engine, params=params, cleanup_files=cleanup_files)
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
