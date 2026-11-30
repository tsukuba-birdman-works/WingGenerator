"""
Station Specs Dialog (翼諸元表出力ダイアログ)
Outputs wing stations specs (Ribs, Jigs, Connectors, End Ribs) along spanwise coordinates.
Supports CSV export, TSV Clipboard copy (for spreadsheet pasting), and custom row color styling.
"""

import csv
import io
import json
import os
import sys
from typing import Any, Dict, List, Optional

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ui.theme import (
    apply_app_theme,
    get_active_theme,
    get_app_icon,
    get_theme_palette,
    set_button_cta,
    set_widget_role,
)


def calculate_y_positions_from_params(span: float, interval: float, is_center: bool = False) -> List[float]:
    """リブのY座標リストを計算"""
    if span <= 0 or interval <= 0:
        return []

    if is_center:
        half_span = span / 2.0
        rem = half_span % interval
        if rem < 1e-3 or abs(interval - rem) < 1e-3:
            y_half = list(np.arange(0, half_span + 1e-3, interval))
        else:
            y_half = [0.0]
            curr = 0.0
            while curr + interval < half_span - 1e-3:
                curr += interval
                y_half.append(round(curr, 4))
            if abs(y_half[-1] - half_span) > 1e-3:
                if (half_span - y_half[-1]) < 1.0 and len(y_half) > 1:
                    y_half[-1] = half_span
                else:
                    y_half.append(half_span)

        y_left = [-float(y) for y in reversed(y_half) if y > 0]
        y_right = [float(y) for y in y_half if y > 0]
        return y_left + [0.0] + y_right
    else:
        rem = span % interval
        if rem < 1e-3 or abs(interval - rem) < 1e-3:
            y_pos = list(np.arange(0, span + 1e-3, interval))
        else:
            edge = (rem + interval) / 2.0
            y_pos = [0.0]
            if span > edge:
                y_pos.append(edge)
                curr = edge
                while curr + interval < span - edge + 1e-3:
                    curr += interval
                    y_pos.append(curr)
            if abs(y_pos[-1] - span) > 1e-3:
                y_pos.append(span)

        return [float(round(y, 4)) for y in y_pos]


def extract_station_specs(params: Dict[str, Any], include_carbon: bool = False) -> Dict[str, Any]:
    """
    翼パラメータから諸元表（ステーション仕様）を抽出・計算する。
    戻り値:
    {
        'wing_name': str,
        'wing_span': float,
        'joint_length': float,
        'rib_interval': float,
        'wing_type': str,
        'stations': [
            {
                'part': 'エンドリブ' | 'リブ' | 'ジグ' | 'コネクタ' | 'カーボンリブ',
                'category': 'end_rib' | 'rib' | 'jig' | 'connector' | 'carbon_rib',
                'y_pos': float,        # 翼根が0の座標系
                'y_from_joint': float, # 翼根 + 接合部長
                'y_from_tip': float,   # 翼長 - 翼根座標
                'detail': str,
            },
            ...
        ]
    }
    """
    def safe_f(v, default=0.0):
        try:
            return float(v) if v is not None and str(v).strip() != '' else default
        except Exception:
            return default

    wing_name = str(params.get('wing_name', '翼')).strip()
    if not wing_name:
        wing_name = '翼'
    span = safe_f(params.get('wing_span', 0.0))
    joint = safe_f(params.get('joint_length', 0.0))
    interval = safe_f(params.get('rib_interval', 0.0))
    wing_type = str(params.get('wing_type', 'Right')).strip()
    is_center = wing_type in ('Center', '中央', 'center', 'Center (中央)')

    stations = []

    # 1. リブ
    if 'y_positions' in params and params['y_positions']:
        y_positions = [float(y) for y in params['y_positions']]
    else:
        y_positions = calculate_y_positions_from_params(span, interval, is_center)

    for i, y in enumerate(y_positions):
        if is_center:
            is_end = (i == 0 or i == len(y_positions) - 1)
            is_mid = (abs(y) < 1e-4)
            part_name = "エンドリブ" if is_end else ("リブ (Center)" if is_mid else "リブ")
            category = "end_rib" if is_end else "rib"
        else:
            is_end = (i == 0 or i == len(y_positions) - 1)
            part_name = "エンドリブ" if is_end else "リブ"
            category = "end_rib" if is_end else "rib"

        stations.append({
            'part': part_name,
            'category': category,
            'y_pos': y,
            'detail': f"Rib #{i+1}"
        })

    # 2. ジグ
    jig_str = str(params.get('jig_y_positions', '')).strip()
    if jig_str:
        for chunk in jig_str.replace(';', ',').replace('\n', ',').split(','):
            chunk = chunk.strip()
            if not chunk:
                continue
            try:
                jy = float(chunk)
                stations.append({
                    'part': "ジグ",
                    'category': "jig",
                    'y_pos': jy,
                    'detail': "Jig"
                })
            except ValueError:
                pass

    # 3. コネクタ
    if 'connectors' in params and params['connectors']:
        for item in params['connectors']:
            if isinstance(item, (list, tuple)) and len(item) >= 1:
                try:
                    cy = float(item[0])
                    ctype = str(item[1]) if len(item) > 1 else ""
                    stations.append({
                        'part': "コネクタ",
                        'category': "connector",
                        'y_pos': cy,
                        'detail': ctype
                    })
                except (ValueError, TypeError):
                    pass
    else:
        for i in range(1, 5):
            y_val_str = str(params.get(f'conn{i}_y', '')).strip()
            if y_val_str:
                try:
                    cy = float(y_val_str)
                    ctype = str(params.get(f'conn{i}_type', '')).strip()
                    stations.append({
                        'part': "コネクタ",
                        'category': "connector",
                        'y_pos': cy,
                        'detail': ctype
                    })
                except ValueError:
                    pass

    # 4. カーボンリブ (オプション)
    if include_carbon and len(y_positions) > 0:
        cr_root_in = bool(params.get('cr_root_in_act', False))
        cr_root_out = bool(params.get('cr_root_out_act', False))
        cr_tip_in = bool(params.get('cr_tip_in_act', False))
        cr_tip_out = bool(params.get('cr_tip_out_act', False))

        if is_center:
            center_idx = int(np.argmin([abs(y) for y in y_positions]))
            y_center = y_positions[center_idx]
            if cr_root_in:
                stations.append({'part': "カーボンリブ", 'category': "carbon_rib", 'y_pos': y_center, 'detail': "Center Inner"})
            if cr_root_out:
                stations.append({'part': "カーボンリブ", 'category': "carbon_rib", 'y_pos': y_center, 'detail': "Center Outer"})
            if cr_tip_in:
                stations.append({'part': "カーボンリブ", 'category': "carbon_rib", 'y_pos': y_positions[0], 'detail': "Left Tip Inner"})
                stations.append({'part': "カーボンリブ", 'category': "carbon_rib", 'y_pos': y_positions[-1], 'detail': "Right Tip Inner"})
            if cr_tip_out:
                stations.append({'part': "カーボンリブ", 'category': "carbon_rib", 'y_pos': y_positions[0], 'detail': "Left Tip Outer"})
                stations.append({'part': "カーボンリブ", 'category': "carbon_rib", 'y_pos': y_positions[-1], 'detail': "Right Tip Outer"})
        else:
            if cr_root_in:
                stations.append({'part': "カーボンリブ", 'category': "carbon_rib", 'y_pos': y_positions[0], 'detail': "Root Inner"})
            if cr_root_out:
                stations.append({'part': "カーボンリブ", 'category': "carbon_rib", 'y_pos': y_positions[0], 'detail': "Root Outer"})
            if cr_tip_in:
                stations.append({'part': "カーボンリブ", 'category': "carbon_rib", 'y_pos': y_positions[-1], 'detail': "Tip Inner"})
            if cr_tip_out:
                stations.append({'part': "カーボンリブ", 'category': "carbon_rib", 'y_pos': y_positions[-1], 'detail': "Tip Outer"})

    # ソート順: y_pos昇順。同位置なら end_rib < rib < carbon_rib < connector < jig
    order_map = {'end_rib': 0, 'rib': 1, 'carbon_rib': 2, 'connector': 3, 'jig': 4}
    stations.sort(key=lambda s: (round(s['y_pos'], 4), order_map.get(s['category'], 99)))

    # 座標計算
    for s in stations:
        y = s['y_pos']
        s['y_from_joint'] = y + joint
        if is_center:
            # 中央翼の場合: 右翼端からの距離
            s['y_from_tip'] = (span / 2.0) - y
        else:
            # 普通の翼: 翼端から
            s['y_from_tip'] = span - y

    return {
        'wing_name': wing_name,
        'wing_span': span,
        'joint_length': joint,
        'rib_interval': interval,
        'wing_type': wing_type,
        'stations': stations
    }


def format_coord(val: float) -> str:
    """座標をスマートにフォーマット (整数値なら整数、小数なら有効桁表示)"""
    if abs(val - round(val)) < 1e-4:
        return str(int(round(val)))
    return f"{val:.2f}".rstrip('0').rstrip('.')


def generate_tsv(specs: Dict[str, Any]) -> str:
    """表計算ソフト直接ペースト用 TSV 文字列を生成"""
    out = io.StringIO()
    wing_name = specs.get('wing_name', '翼')
    stations = specs.get('stations', [])

    out.write(f"{wing_name}\n\n")
    out.write("部品\t位置\t接合部端から\t翼端から\n")
    for s in stations:
        p = s['part']
        y1 = format_coord(s['y_pos'])
        y2 = format_coord(s['y_from_joint'])
        y3 = format_coord(s['y_from_tip'])
        out.write(f"{p}\t{y1}\t{y2}\t{y3}\n")

    return out.getvalue()


def generate_csv_text(specs: Dict[str, Any]) -> str:
    """CSV 文字列を生成"""
    out = io.StringIO()
    writer = csv.writer(out)
    wing_name = specs.get('wing_name', '翼')
    stations = specs.get('stations', [])

    writer.writerow([wing_name])
    writer.writerow([])
    writer.writerow(["部品", "位置", "接合部端から", "翼端から"])
    for s in stations:
        writer.writerow([
            s['part'],
            format_coord(s['y_pos']),
            format_coord(s['y_from_joint']),
            format_coord(s['y_from_tip'])
        ])

    return out.getvalue()


# カテゴリごとの配色定義 (Light / Dark)
ROW_THEMES = {
    "light": {
        "end_rib": {"bg": QColor("#D9E1F2"), "fg": QColor("#1E293B")},     # 薄青紫 / スレートブルー
        "rib": {"bg": QColor("#BDD7EE"), "fg": QColor("#1E293B")},         # 薄水色
        "jig": {"bg": QColor("#FFF2CC"), "fg": QColor("#713F12")},         # 淡い黄色
        "connector": {"bg": QColor("#E2EFDA"), "fg": QColor("#14532D")},   # 淡い黄緑
        "carbon_rib": {"bg": QColor("#E2E8F0"), "fg": QColor("#334155")},  # 淡いグレー
        "default": {"bg": QColor("#FFFFFF"), "fg": QColor("#0F172A")},
    },
    "dark": {
        "end_rib": {"bg": QColor("#1E293B"), "fg": QColor("#E2E8F0")},     # スレートダーク
        "rib": {"bg": QColor("#172554"), "fg": QColor("#BFDBFE")},         # ディープブルー
        "jig": {"bg": QColor("#422006"), "fg": QColor("#FEF08A")},         # ディープアンバー
        "connector": {"bg": QColor("#14532D"), "fg": QColor("#BBF7D0")},   # ディープエメラルド
        "carbon_rib": {"bg": QColor("#334155"), "fg": QColor("#F1F5F9")},  # ミュートスレート
        "default": {"bg": QColor("#0F172A"), "fg": QColor("#E2E8F0")},
    }
}


class StationSpecsDialog(QDialog):
    """翼諸元表出力ダイアログ"""

    def __init__(self, params: Dict[str, Any], parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.raw_params = dict(params)
        self.specs = extract_station_specs(self.raw_params, include_carbon=False)

        self.setWindowTitle(f"翼諸元表 (Station Specs) - {self.specs['wing_name']}")
        self.setWindowIcon(get_app_icon())
        self.resize(580, 780)
        self.setMinimumSize(480, 500)

        self._init_ui()
        self._populate_table()
        apply_app_theme(widget=self)

    def _init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(14, 14, 14, 14)
        main_layout.setSpacing(10)

        # 1. ヘッダーエリア
        header_frame = QFrame()
        header_frame.setFrameShape(QFrame.StyledPanel)
        header_frame.setStyleSheet(
            "QFrame { background-color: palette(alternate-base); border-radius: 6px; padding: 6px; }"
        )
        header_lay = QVBoxLayout(header_frame)
        header_lay.setContentsMargins(8, 6, 8, 6)
        header_lay.setSpacing(4)

        # 翼名タイトル
        self.lbl_title = QLabel(self.specs['wing_name'])
        title_font = QFont()
        title_font.setPointSize(14)
        title_font.setBold(True)
        self.lbl_title.setFont(title_font)
        header_lay.addWidget(self.lbl_title)

        # 諸元サマリー
        info_lay = QHBoxLayout()
        info_lay.setSpacing(12)
        span_str = format_coord(self.specs['wing_span'])
        joint_str = format_coord(self.specs['joint_length'])
        interval_str = format_coord(self.specs['rib_interval'])
        wing_type = self.specs['wing_type']

        lbl_summary = QLabel(
            f"翼長: <b>{span_str} mm</b>  |  接合部長: <b>{joint_str} mm</b>  |  "
            f"リブ間隔: <b>{interval_str} mm</b>  |  翼種: <b>{wing_type}</b>"
        )
        set_widget_role(lbl_summary, "muted")
        info_lay.addWidget(lbl_summary)
        info_lay.addStretch()

        # オプション: カーボンリブ表示
        self.chk_carbon = QCheckBox("カーボンリブを表示")
        self.chk_carbon.setChecked(False)
        self.chk_carbon.toggled.connect(self._on_carbon_toggled)
        info_lay.addWidget(self.chk_carbon)

        header_lay.addLayout(info_lay)
        main_layout.addWidget(header_frame)

        # 2. テーブルウィジェット
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["部品", "位置", "接合部端から", "翼端から"])
        self.table.setAlternatingRowColors(False)
        self.table.setShowGrid(True)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.ExtendedSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(25)

        main_layout.addWidget(self.table)

        # 3. フッター・操作バー
        footer_lay = QHBoxLayout()
        footer_lay.setSpacing(8)

        self.lbl_status = QLabel("")
        set_widget_role(self.lbl_status, "accent")
        footer_lay.addWidget(self.lbl_status)
        footer_lay.addStretch()

        # クリップボードにコピー
        btn_copy = QPushButton("📋 クリップボードにコピー (表計算ソフト用)")
        set_button_cta(btn_copy, "emerald")
        btn_copy.setToolTip("表計算ソフト等にそのままCtrl+Vで貼り付けられるTSV形式でコピーします")
        btn_copy.clicked.connect(self.copy_to_clipboard)
        footer_lay.addWidget(btn_copy)

        # CSVエクスポート
        btn_csv = QPushButton("💾 CSVエクスポート")
        set_button_cta(btn_csv, "blue")
        btn_csv.setToolTip("表計算ソフト等で開けるBOM付きUTF-8形式でCSV保存します")
        btn_csv.clicked.connect(self.export_csv)
        footer_lay.addWidget(btn_csv)

        # 閉じる
        btn_close = QPushButton("閉じる")
        set_widget_role(btn_close, "muted")
        btn_close.clicked.connect(self.accept)
        footer_lay.addWidget(btn_close)

        main_layout.addLayout(footer_lay)

        # ショートカット: Ctrl+C でクリップボードコピー
        shortcut_copy = QShortcut(QKeySequence.Copy, self)
        shortcut_copy.activated.connect(self._copy_selection_or_all)

    def _on_carbon_toggled(self, checked: bool):
        self.specs = extract_station_specs(self.raw_params, include_carbon=checked)
        self._populate_table()

    def _populate_table(self):
        theme_name = get_active_theme()
        theme_mode = "dark" if theme_name == "dark" else "light"
        color_palette = ROW_THEMES[theme_mode]

        stations = self.specs.get('stations', [])
        self.table.setRowCount(len(stations))

        font_num = QFont()
        font_num.setFamily("Monospace")
        font_num.setPointSize(10)

        font_part = QFont()
        font_part.setPointSize(10)
        font_part.setBold(True)

        for row, s in enumerate(stations):
            cat = s.get('category', 'default')
            colors = color_palette.get(cat, color_palette['default'])
            bg_color = colors['bg']
            fg_color = colors['fg']

            # 1. 部品
            it_part = QTableWidgetItem(s['part'])
            it_part.setFont(font_part)
            it_part.setTextAlignment(Qt.AlignVCenter | Qt.AlignLeft)
            it_part.setBackground(bg_color)
            it_part.setForeground(fg_color)
            if s.get('detail'):
                it_part.setToolTip(f"{s['part']} ({s['detail']})")
            self.table.setItem(row, 0, it_part)

            # 2. 位置 (翼根が0)
            it_pos = QTableWidgetItem(format_coord(s['y_pos']))
            it_pos.setFont(font_num)
            it_pos.setTextAlignment(Qt.AlignVCenter | Qt.AlignRight)
            it_pos.setBackground(bg_color)
            it_pos.setForeground(fg_color)
            self.table.setItem(row, 1, it_pos)

            # 3. 接合部端から (位置 + 接合部長)
            it_joint = QTableWidgetItem(format_coord(s['y_from_joint']))
            it_joint.setFont(font_num)
            it_joint.setTextAlignment(Qt.AlignVCenter | Qt.AlignRight)
            it_joint.setBackground(bg_color)
            it_joint.setForeground(fg_color)
            self.table.setItem(row, 2, it_joint)

            # 4. 翼端から (翼長 - 位置)
            it_tip = QTableWidgetItem(format_coord(s['y_from_tip']))
            it_tip.setFont(font_num)
            it_tip.setTextAlignment(Qt.AlignVCenter | Qt.AlignRight)
            it_tip.setBackground(bg_color)
            it_tip.setForeground(fg_color)
            self.table.setItem(row, 3, it_tip)

    def _show_temporary_status(self, text: str, ms: int = 3000):
        self.lbl_status.setText(text)
        QTimer.singleShot(ms, lambda: self.lbl_status.setText("") if self.lbl_status.text() == text else None)

    def copy_to_clipboard(self):
        """全体の諸元表をTSV形式でクリップボードにコピー (表計算ソフト貼り付け用)"""
        tsv_text = generate_tsv(self.specs)
        clipboard = QApplication.clipboard()
        clipboard.setText(tsv_text)
        self._show_temporary_status("✓ 表計算ソフト用TSVをクリップボードにコピーしました")

    def _copy_selection_or_all(self):
        """選択範囲があれば選択セルを、なければ全表をコピー"""
        selected_ranges = self.table.selectedRanges()
        if not selected_ranges:
            self.copy_to_clipboard()
            return

        rows = sorted(set(r for sel in selected_ranges for r in range(sel.topRow(), sel.bottomRow() + 1)))
        cols = sorted(set(c for sel in selected_ranges for c in range(sel.leftColumn(), sel.rightColumn() + 1)))

        lines = []
        for r in rows:
            line = []
            for c in cols:
                item = self.table.item(r, c)
                line.append(item.text() if item else "")
            lines.append("\t".join(line))

        clipboard = QApplication.clipboard()
        clipboard.setText("\n".join(lines))
        self._show_temporary_status("✓ 選択セルをクリップボードにコピーしました")

    def export_csv(self):
        """CSVファイルに保存"""
        wing_name = self.specs.get('wing_name', 'wing')
        default_filename = f"{wing_name}_specs.csv"

        path, _ = QFileDialog.getSaveFileName(
            self,
            "諸元表をCSVにエクスポート",
            default_filename,
            "CSV Files (*.csv);;All Files (*)"
        )
        if not path:
            return

        if not path.lower().endswith('.csv'):
            path += '.csv'

        try:
            csv_text = generate_csv_text(self.specs)
            with open(path, 'w', newline='', encoding='utf-8-sig') as f:
                f.write(csv_text)
            self._show_temporary_status(f"✓ CSVを保存しました: {os.path.basename(path)}")
            QMessageBox.information(self, "エクスポート完了", f"諸元表CSVを保存しました:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "エラー", f"CSV保存に失敗しました:\n{e}")


def load_preset_or_params(path_or_dict: Any) -> Dict[str, Any]:
    """プリセットファイルまたは辞書を展開するヘルパー"""
    if isinstance(path_or_dict, dict):
        return path_or_dict

    if isinstance(path_or_dict, str) and os.path.isfile(path_or_dict):
        with open(path_or_dict, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if isinstance(data, dict):
            params = {}
            for tab, groups in data.items():
                if isinstance(groups, dict):
                    for grp, p in groups.items():
                        if isinstance(p, dict):
                            params.update(p)
                        else:
                            params[grp] = p
                else:
                    params[tab] = groups
            return params

    return {}


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    preset_path = sys.argv[1] if len(sys.argv) > 1 else 'preset/27_tespi.json'
    params = load_preset_or_params(preset_path)
    dlg = StationSpecsDialog(params)
    dlg.show()
    sys.exit(dlg.exec())


if __name__ == '__main__':
    main()
