#!/usr/bin/env python3
"""
PySide6 (Qt6) による翼全体リブ一括設計 (Batch Wing Mode)
リブ外形スケーリング、肉抜き孔、組立治具タブ、ストリンガー欠き取り、
スパー貫通孔の一括自動生成、2D高精度CADプレビュー、DXF / G-code / GLBエクスポート対応
"""

import os
import sys
import json
import logging
import subprocess
import tempfile
import numpy as np

try:
    from PySide6.QtCore import Qt, QObject, Signal, QTimer, QPointF
    from PySide6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
        QGridLayout, QFormLayout, QTabWidget, QScrollArea, QGroupBox,
        QLabel, QLineEdit, QCheckBox, QComboBox, QPushButton,
        QSplitter, QFileDialog, QMessageBox, QFrame, QSizePolicy,
        QStackedWidget, QColorDialog
    )
    from PySide6.QtGui import QFont, QColor
    from ui.rib_cad_2d_widget import RibCAD2DWidget
    from ui.rib_cad_3d_widget import RibCAD3DWidget
    PYSIDE6_AVAILABLE = True
except ImportError:
    PYSIDE6_AVAILABLE = False

from core.engine import RibGeneratorEngine, RibParameters, RibGenerationResult
from core.export_3d import Wing3DBuilder
from core.export_dxf import WingDXFExporter
from core.cam_engine import SpindleCAMEngine
from utils.config import ConfigHelper
from ui.param_spec import BATCH_PARAMS


# ==========================================
# 変数バインディングクラス (Tkinter Variable互換)
# ==========================================
class PyVar(QObject):
    """
    Tkinter の Variable (StringVar / DoubleVar / IntVar / BooleanVar) と
    完全な互換性を持つ PySide6 用の変数ラッパー。
    ConfigHelper や既存のパラメータ取得コードから .get() / .set() で直接呼び出せ、
    ウィジェットの入力変更を即座に検知して trace_add コールバックを実行。
    """
    changed = Signal(object)

    def __init__(self, value=None, var_type=str):
        super().__init__()
        self._type = var_type
        self._value = value
        self._widget = None
        self._callbacks = []
        self._is_internal_update = False

    def attach_widget(self, widget):
        self._widget = widget
        if isinstance(widget, QLineEdit):
            if self._value is not None:
                widget.setText(str(self._value))
            widget.textChanged.connect(self._on_widget_changed)
        elif isinstance(widget, QCheckBox):
            if self._value is not None:
                widget.setChecked(bool(self._value))
            widget.toggled.connect(self._on_widget_changed)
        elif isinstance(widget, QComboBox):
            if self._value is not None:
                idx = widget.findText(str(self._value))
                if idx >= 0:
                    widget.setCurrentIndex(idx)
                else:
                    widget.setEditText(str(self._value))
            widget.currentTextChanged.connect(self._on_widget_changed)

    def _on_widget_changed(self, *args):
        if self._is_internal_update:
            return
        if isinstance(self._widget, QLineEdit):
            self._value = self._widget.text()
        elif isinstance(self._widget, QCheckBox):
            self._value = self._widget.isChecked()
        elif isinstance(self._widget, QComboBox):
            self._value = self._widget.currentText()
        self._notify()

    def get(self):
        if self._widget is not None:
            if isinstance(self._widget, QLineEdit):
                return self._widget.text()
            elif isinstance(self._widget, QCheckBox):
                return self._widget.isChecked()
            elif isinstance(self._widget, QComboBox):
                return self._widget.currentText()
        if self._type == bool:
            return self._value in [True, "True", "true", 1, "1"] if isinstance(self._value, (str, int, bool)) else bool(self._value)
        return self._value if self._value is not None else ""

    def set(self, val):
        self._value = val
        if self._widget is not None:
            self._is_internal_update = True
            try:
                if isinstance(self._widget, QLineEdit):
                    self._widget.setText(str(val) if val is not None else "")
                elif isinstance(self._widget, QCheckBox):
                    b_val = val in [True, "True", "true", 1, "1"] if isinstance(val, (str, int, bool)) else bool(val)
                    self._widget.setChecked(b_val)
                elif isinstance(self._widget, QComboBox):
                    idx = self._widget.findText(str(val))
                    if idx >= 0:
                        self._widget.setCurrentIndex(idx)
                    else:
                        self._widget.setEditText(str(val))
            finally:
                self._is_internal_update = False
        self._notify()

    def trace_add(self, mode, callback):
        self._callbacks.append(callback)

    def _notify(self):
        val = self.get()
        self.changed.emit(val)
        for cb in self._callbacks:
            try:
                cb()
            except Exception:
                pass


# ==========================================
# パラメータマネージャ & UIビルダー
# ==========================================
class PySideParameterManager:
    def __init__(self, obj, param_spec):
        self.obj = obj
        self.spec = param_spec
        self.vars = {}
        for p in self.spec:
            vtype = p['type']
            def_val = p['default']
            if vtype == 'bool':
                var = PyVar(bool(def_val), bool)
            elif vtype == 'int':
                var = PyVar(int(def_val) if def_val else 0, int)
            elif vtype == 'float':
                var = PyVar(str(def_val) if def_val is not None else "", float)
            else:
                var = PyVar(str(def_val).strip("'\"") if def_val else "", str)
            self.vars[p['id']] = var
            setattr(obj, p['id'], var)

    def get_all_vars(self):
        return self.vars


class PySideUIBuilder:
    def __init__(self, param_manager, file_browse_callback=None):
        self.pm = param_manager
        self.file_browse_callback = file_browse_callback

    def build_tabs(self, tab_widget, pm):
        spec = pm.spec
        obj = pm.obj

        tabs_dict = {}
        for p in spec:
            tab = p.get('tab', 'Other')
            group = p.get('group', 'General')
            if tab not in tabs_dict:
                tabs_dict[tab] = {}
            if group not in tabs_dict[tab]:
                tabs_dict[tab][group] = []
            tabs_dict[tab][group].append(p)

        obj.tabs_frames = {}
        obj.groups_frames = {}

        for tab_name, groups in tabs_dict.items():
            if tab_name == "Unknown":
                continue

            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QScrollArea.NoFrame)

            container = QWidget()
            layout = QVBoxLayout(container)
            layout.setContentsMargins(8, 8, 8, 8)
            layout.setSpacing(8)

            obj.tabs_frames[tab_name] = container

            for group_name, params in groups.items():
                if group_name == "Unknown":
                    continue
                grp = QGroupBox(group_name)
                grp_layout = QGridLayout(grp)
                grp_layout.setContentsMargins(8, 14, 8, 8)
                grp_layout.setHorizontalSpacing(8)
                grp_layout.setVerticalSpacing(4)
                obj.groups_frames[group_name] = grp
                self.render_params(grp_layout, [p['id'] for p in params], columns=2)
                layout.addWidget(grp)

            layout.addStretch()
            scroll.setWidget(container)
            tab_widget.addTab(scroll, tab_name)

    def render_params(self, grid, param_ids, columns=2):
        r, c = 0, 0
        for pid in param_ids:
            p = next((x for x in self.pm.spec if x['id'] == pid), None)
            if not p:
                continue

            label_text = p.get('label', pid) + ":"
            wtype = p.get('widget', 'entry')
            var = self.pm.vars[pid]

            if wtype == 'hidden':
                continue
            elif wtype == 'checkbutton':
                chk = QCheckBox(p.get('label', pid))
                var.attach_widget(chk)
                grid.addWidget(chk, r, c, 1, 2)
                c += 2
            elif wtype == 'entry':
                lbl = QLabel(label_text)
                txt = QLineEdit()
                var.attach_widget(txt)
                grid.addWidget(lbl, r, c, Qt.AlignRight)
                grid.addWidget(txt, r, c + 1)
                c += 2
            elif wtype == 'combobox':
                lbl = QLabel(label_text)
                combo = QComboBox()
                opts = p.get('values', None)
                if not opts:
                    if p.get('id', '').startswith('mat_'):
                        from core.materials import AVAILABLE_MATERIALS
                        opts = list(AVAILABLE_MATERIALS.keys())
                    else:
                        opts = ['Right', 'Left']
                combo.addItems([str(o) for o in opts])
                var.attach_widget(combo)
                grid.addWidget(lbl, r, c, Qt.AlignRight)
                grid.addWidget(combo, r, c + 1)
                c += 2
            elif wtype == 'file':
                lbl = QLabel(label_text)
                h_box = QWidget()
                h_lay = QHBoxLayout(h_box)
                h_lay.setContentsMargins(0, 0, 0, 0)
                h_lay.setSpacing(2)
                txt = QLineEdit()
                var.attach_widget(txt)
                btn = QPushButton("...")
                btn.setFixedWidth(28)
                if self.file_browse_callback:
                    btn.clicked.connect(lambda checked=False, v=var: self.file_browse_callback(v))
                h_lay.addWidget(txt)
                h_lay.addWidget(btn)
                grid.addWidget(lbl, r, c, Qt.AlignRight)
                grid.addWidget(h_box, r, c + 1)
                c += 2
            elif wtype == 'range_pair':
                lbl = QLabel(label_text)
                linked_id = p.get('linked_id')
                linked_var = self.pm.vars.get(linked_id)
                h_box = QWidget()
                h_lay = QHBoxLayout(h_box)
                h_lay.setContentsMargins(0, 0, 0, 0)
                h_lay.setSpacing(2)
                txt1 = QLineEdit()
                var.attach_widget(txt1)
                h_lay.addWidget(txt1)
                h_lay.addWidget(QLabel("~"))
                if linked_var:
                    txt2 = QLineEdit()
                    linked_var.attach_widget(txt2)
                    h_lay.addWidget(txt2)
                grid.addWidget(lbl, r, c, Qt.AlignRight)
                grid.addWidget(h_box, r, c + 1)
                c += 2
            elif wtype == 'bolt_triple':
                lbl = QLabel(label_text)
                linked_x = p.get('linked_x')
                linked_y = p.get('linked_y')
                var_x = self.pm.vars.get(linked_x)
                var_y = self.pm.vars.get(linked_y)
                h_box = QWidget()
                h_lay = QHBoxLayout(h_box)
                h_lay.setContentsMargins(0, 0, 0, 0)
                h_lay.setSpacing(2)
                h_lay.addWidget(QLabel("D:"))
                txt_d = QLineEdit()
                var.attach_widget(txt_d)
                h_lay.addWidget(txt_d)
                h_lay.addWidget(QLabel("X:"))
                if var_x:
                    txt_x = QLineEdit()
                    var_x.attach_widget(txt_x)
                    h_lay.addWidget(txt_x)
                h_lay.addWidget(QLabel("Y:"))
                if var_y:
                    txt_y = QLineEdit()
                    var_y.attach_widget(txt_y)
                    h_lay.addWidget(txt_y)
                grid.addWidget(lbl, r, c, Qt.AlignRight)
                grid.addWidget(h_box, r, c + 1)
                c += 2

            if c >= columns * 2:
                c = 0
                r += 1


# ==========================================
# メインウィンドウ: PySideBatchWindow
# ==========================================
class PySideBatchWindow(QMainWindow):
    """PySide6版 翼全体リブ設計ウィンドウ (Batch Wing Mode)"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("WingGenerator - Batch Wing Mode (PySide6 CAD)")
        self.resize(1450, 920)
        self.setMinimumSize(1200, 750)

        self.engine = RibGeneratorEngine()
        self.init_cam_variables()

        # パラメータマネージャの初期化
        self.pm = PySideParameterManager(self, BATCH_PARAMS)
        self.ui_builder = PySideUIBuilder(self.pm, file_browse_callback=self.browse_file)

        # ストリンガー変数
        self.str_vars = {}
        for name in ["A", "B", "C", "D", "E"]:
            is_act = (name in ["A", "B"])
            pos_val = "-15.0" if name == "A" else ("60.0" if name == "B" else "")
            self.str_vars[name] = {
                'active': PyVar(is_act, bool),
                'plank_int': PyVar(False, bool),
                'pos': PyVar(pos_val, str),
                'w': PyVar("5.0", str),
                'd': PyVar("4.0", str),
                'use_dxf': PyVar(False, bool),
                'dxf': PyVar("", str)
            }

        # 内部状態
        self.y_positions = []
        self.truss_angles_dict = {}
        self.current_rib_idx = PyVar(0, int)
        self.local_truss_angle = PyVar("60.0", str)
        self.last_warnings = []
        self.is_updating_ui = False
        self.preview_items = []
        self.user_zoomed = False
        self.saved_view_limits = None
        self._pan_start = None
        self._pan_xlim = None
        self._pan_ylim = None
        self._last_selected_rib_idx = None
        self._cached_single_result = None
        self._cached_single_params = None
        self.active_tab_name = "翼全体"
        self._prev_tab_name = None
        self._last_calc_params = None

        self._apply_dark_theme()
        self.create_widgets()
        self.calculate_y_positions()

    def _apply_dark_theme(self):
        """洗練されたCADダークモードテーマ"""
        self.setStyleSheet("""
            QMainWindow {
                background-color: #0b0f19;
            }
            QWidget {
                color: #e2e8f0;
                font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
            }
            QScrollArea {
                background-color: #0b0f19;
                border: none;
            }
            QGroupBox {
                background-color: #111827;
                border: 1px solid #1f2937;
                border-radius: 6px;
                margin-top: 14px;
                padding-top: 14px;
                font-weight: bold;
                color: #38bdf8;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                subcontrol-position: top left;
                left: 10px;
                padding: 0 4px;
            }
            QLabel {
                color: #cbd5e1;
                font-size: 11px;
            }
            QLineEdit, QComboBox {
                background-color: #1e293b;
                border: 1px solid #334155;
                border-radius: 4px;
                padding: 4px 6px;
                color: #f8fafc;
                font-size: 11px;
            }
            QLineEdit:focus, QComboBox:focus {
                border: 1px solid #38bdf8;
            }
            QComboBox QAbstractItemView {
                background-color: #1e293b;
                color: #f8fafc;
                selection-background-color: #0284c7;
                selection-color: #ffffff;
            }
            QCheckBox {
                color: #e2e8f0;
                font-size: 11px;
            }
            QCheckBox::indicator {
                width: 14px;
                height: 14px;
                border: 1px solid #475569;
                border-radius: 3px;
                background-color: #1e293b;
            }
            QCheckBox::indicator:checked {
                background-color: #0284c7;
                border-color: #38bdf8;
            }
            QPushButton {
                background-color: #1e293b;
                border: 1px solid #334155;
                border-radius: 4px;
                padding: 5px 12px;
                color: #f8fafc;
                font-size: 11px;
            }
            QPushButton:hover {
                background-color: #334155;
                border-color: #475569;
            }
            QPushButton:pressed {
                background-color: #0f172a;
            }
            QTabWidget::pane {
                border: 1px solid #1f2937;
                background-color: #0b0f19;
            }
            QTabBar::tab {
                background-color: #111827;
                color: #94a3b8;
                padding: 6px 12px;
                border: 1px solid #1f2937;
                border-bottom: none;
                border-top-left-radius: 4px;
                border-top-right-radius: 4px;
                font-size: 11px;
            }
            QTabBar::tab:selected {
                background-color: #1e293b;
                color: #38bdf8;
                font-weight: bold;
                border-color: #38bdf8;
            }
            QSplitter::handle {
                background-color: #1f2937;
                width: 3px;
            }
        """)

    # --- ヘルパーメソッド ---
    def safe_float(self, var, default=0.0):
        try:
            val = var.get() if hasattr(var, 'get') else var
            if isinstance(val, str):
                val = val.strip()
                return float(val) if val else default
            return float(val)
        except Exception:
            return default

    def safe_float_or_none(self, var):
        try:
            val = var.get() if hasattr(var, 'get') else var
            if isinstance(val, str):
                val = val.strip()
                return float(val) if val else None
            return float(val)
        except Exception:
            return None

    def safe_int(self, var, default=0):
        try:
            val = var.get() if hasattr(var, 'get') else var
            if isinstance(val, str):
                val = val.strip()
                return int(val) if val else default
            return int(val)
        except Exception:
            return default

    def get_all_vars(self):
        v = self.pm.get_all_vars().copy()
        for name in ["A", "B", "C", "D", "E"]:
            for key in ['active', 'plank_int', 'pos', 'w', 'd', 'use_dxf', 'dxf']:
                v[f'str_{name}_{key}'] = self.str_vars[name][key]
        if hasattr(self, 'get_cam_vars'):
            v.update(self.get_cam_vars())
        return v

    def save_config(self, filepath=None, show_dialog=True):
        if not filepath:
            filepath, _ = QFileDialog.getSaveFileName(
                self, "Save Batch Config", "", "JSON Files (*.json)"
            )
        if not filepath:
            return
        if not os.path.splitext(filepath)[1]:
            filepath += ".json"

        try:
            all_vars = self.get_all_vars()
            structured = {
                "Project Settings": {
                    "Paths": {
                        "file1_path": str(all_vars.get("file1_path", PyVar("")).get()),
                        "file2_path": str(all_vars.get("file2_path", PyVar("")).get()),
                        "export_dir": str(all_vars.get("export_dir", PyVar("")).get())
                    }
                }
            }
            structured_keys = {"file1_path", "file2_path", "export_dir"}
            if hasattr(self, 'pm'):
                for p in self.pm.spec:
                    tab = p.get('tab', 'Other')
                    group = p.get('group', 'General')
                    key = p['id']

                    if tab not in structured:
                        structured[tab] = {}
                    if group not in structured[tab]:
                        structured[tab][group] = {}

                    if key in all_vars:
                        structured[tab][group][key] = all_vars[key].get()
                        structured_keys.add(key)

            extras = {}
            for k, v in all_vars.items():
                if k not in structured_keys:
                    extras[k] = v.get()

            if extras:
                structured["Extras"] = {"Custom Features": extras}

            clean_structured = {}
            for t_k, t_v in structured.items():
                clean_group = {g_k: g_v for g_k, g_v in t_v.items() if (g_v or isinstance(g_v, dict))}
                if clean_group:
                    clean_structured[t_k] = clean_group

            with open(filepath, "w", encoding="utf-8") as f:
                json.dump(clean_structured, f, indent=4, ensure_ascii=False)
            if show_dialog:
                QMessageBox.information(self, "Success", f"Saved config to:\n{filepath}")
        except Exception as e:
            if show_dialog:
                QMessageBox.critical(self, "Save Error", str(e))
            else:
                raise e

    def load_config(self, filepath=None, show_dialog=True):
        if not filepath:
            filepath, _ = QFileDialog.getOpenFileName(
                self, "Load Batch Config", "", "JSON Files (*.json)"
            )
        if not filepath:
            return
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)

            flat_data = {}
            if any(isinstance(v, dict) for v in data.values()):
                for top_k, top_v in data.items():
                    if isinstance(top_v, dict):
                        for mid_k, mid_v in top_v.items():
                            if isinstance(mid_v, dict):
                                for k, v in mid_v.items():
                                    flat_data[k] = v
                            else:
                                flat_data[mid_k] = mid_v
                    else:
                        flat_data[top_k] = top_v
            else:
                flat_data = data.get("variables", data)

            if 'rear_spar_dx' in flat_data:
                flat_data['rear_spar_dx_root'] = flat_data['rear_spar_dx']
                flat_data['rear_spar_dx_tip'] = flat_data['rear_spar_dx']
            if 'rear_spar_dy' in flat_data:
                flat_data['rear_spar_dy_root'] = flat_data['rear_spar_dy']
                flat_data['rear_spar_dy_tip'] = flat_data['rear_spar_dy']

            self.is_updating_ui = True
            vars_dict = self.get_all_vars()

            for key, val in flat_data.items():
                if key in vars_dict:
                    var = vars_dict[key]
                    var.set(val)

            self.is_updating_ui = False
            self.calculate_y_positions()
            self.update_preview_full()

            if show_dialog:
                QMessageBox.information(self, "Success", f"Loaded config from:\n{filepath}")
        except Exception as e:
            self.is_updating_ui = False
            if show_dialog:
                QMessageBox.critical(self, "Load Error", str(e))
            else:
                raise e

    # --- ストリンガー & CAM データ ---
    def get_stringers_data(self):
        data = []
        for name in ["A", "B", "C", "D", "E"]:
            if not self.str_vars[name]['active'].get() or not str(self.str_vars[name]['pos'].get()).strip():
                continue
            try:
                data.append({
                    'pos': float(str(self.str_vars[name]['pos'].get()).strip()),
                    'w': float(str(self.str_vars[name]['w'].get()).strip() or "5.0"),
                    'd': float(str(self.str_vars[name]['d'].get()).strip() or "4.0"),
                    'plank_int': bool(self.str_vars[name]['plank_int'].get()),
                    'use_dxf': bool(self.str_vars[name]['use_dxf'].get()),
                    'dxf_path': str(self.str_vars[name]['dxf'].get()).strip()
                })
            except ValueError:
                continue
        return data

    def init_cam_variables(self):
        self.tabs_active = PyVar(True, bool)
        self.truss_tab_width = PyVar("4.0", str)
        self.outer_tab_width = PyVar("6.0", str)
        self.outer_tab_interval = PyVar("100.0", str)
        self.tab_angle_deg = PyVar("45.0", str)
        self.tab_exclusion_stringer = PyVar("10.0", str)
        self.tab_exclusion_le_te = PyVar("30.0", str)
        self.main_spar_support_w = PyVar("2.0", str)
        self.main_spar_support_h = PyVar("5.0", str)
        self.main_spar_support_thick = PyVar("2.0", str)
        self.tab_thickness = PyVar("3.0", str)
        self.spar_bridge_padding = PyVar("10.0", str)
        self.spar_bridge_thickness = PyVar("2.0", str)

        self.cam_tool_dia = PyVar("2.0", str)
        self.cam_mat_thick = PyVar("10.0", str)
        self.cam_safe_z = PyVar("5.0", str)
        self.cam_feed_rate = PyVar("2000", str)
        self.cam_spindle_speed = PyVar("12000", str)
        self.cam_extra_depth = PyVar("0.5", str)
        self.cam_milling_dir = PyVar("Conventional (Outer CW)", str)

    def get_cam_vars(self):
        return {
            'tabs_active': self.tabs_active,
            'truss_tab_width': self.truss_tab_width,
            'outer_tab_width': self.outer_tab_width,
            'outer_tab_interval': self.outer_tab_interval,
            'tab_angle_deg': self.tab_angle_deg,
            'tab_exclusion_stringer': self.tab_exclusion_stringer,
            'tab_exclusion_le_te': self.tab_exclusion_le_te,
            'main_spar_support_w': self.main_spar_support_w,
            'main_spar_support_h': self.main_spar_support_h,
            'main_spar_support_thick': self.main_spar_support_thick,
            'tab_thickness': self.tab_thickness,
            'spar_bridge_padding': self.spar_bridge_padding,
            'spar_bridge_thickness': self.spar_bridge_thickness,
            'cam_tool_dia': self.cam_tool_dia,
            'cam_mat_thick': self.cam_mat_thick,
            'cam_safe_z': self.cam_safe_z,
            'cam_feed_rate': self.cam_feed_rate,
            'cam_spindle_speed': self.cam_spindle_speed,
            'cam_extra_depth': self.cam_extra_depth,
            'cam_milling_dir': self.cam_milling_dir
        }

    def save_tool_config(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save Tool Config", "", "JSON Files (*.json)")
        if not path:
            return
        if not os.path.splitext(path)[1]:
            path += '.json'
        try:
            data = {
                "cam_tool_dia": self.cam_tool_dia.get(),
                "cam_mat_thick": self.cam_mat_thick.get(),
                "cam_safe_z": self.cam_safe_z.get(),
                "cam_feed_rate": self.cam_feed_rate.get(),
                "cam_spindle_speed": self.cam_spindle_speed.get(),
                "cam_extra_depth": self.cam_extra_depth.get(),
                "cam_milling_dir": self.cam_milling_dir.get()
            }
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            QMessageBox.information(self, "Success", f"Saved tool config to:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "Error", str(e))

    def load_tool_config(self):
        path, _ = QFileDialog.getOpenFileName(self, "Load Tool Config", "", "JSON Files (*.json)")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if "cam_tool_dia" in data: self.cam_tool_dia.set(data["cam_tool_dia"])
            if "cam_mat_thick" in data: self.cam_mat_thick.set(data["cam_mat_thick"])
            if "cam_safe_z" in data: self.cam_safe_z.set(data["cam_safe_z"])
            if "cam_feed_rate" in data: self.cam_feed_rate.set(data["cam_feed_rate"])
            if "cam_spindle_speed" in data: self.cam_spindle_speed.set(data["cam_spindle_speed"])
            if "cam_extra_depth" in data: self.cam_extra_depth.set(data["cam_extra_depth"])
            if "cam_milling_dir" in data: self.cam_milling_dir.set(data["cam_milling_dir"])
            QMessageBox.information(self, "Success", f"Loaded tool config from:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "Error", str(e))

    # --- パラメータ辞書の構築 ---
    def _get_builder_params(self):
        """3DビルダーやDXF/G-codeエクスポーターに渡すためのパラメータを辞書として収集"""
        xb_zones = []
        xb_offset = self.safe_float(getattr(self, 'xbrace_offset', PyVar('0.0')))
        for s_var, e_var in [(self.xb_start_a, self.xb_end_a), (self.xb_start_b, self.xb_end_b), (self.xb_start_c, self.xb_end_c)]:
            try:
                s_str, e_str = str(s_var.get()).strip(), str(e_var.get()).strip()
                if s_str and e_str:
                    xb_zones.append((float(s_str), float(e_str), xb_offset))
            except Exception:
                pass

        # Joint Sleeves
        joint_sleeves = []
        for i in [1, 2]:
            act_var = getattr(self, f'js{i}_act', PyVar(False, bool))
            if act_var.get():
                joint_sleeves.append({
                    'type': getattr(self, f'js{i}_type', PyVar('Foam+Cap')).get(),
                    'start': self.safe_float(getattr(self, f'js{i}_start')),
                    'end': self.safe_float(getattr(self, f'js{i}_end')),
                    'out_dia': self.safe_float(getattr(self, f'js{i}_out_dia')),
                    't1': self.safe_float(getattr(self, f'js{i}_t1')),
                    't2': self.safe_float(getattr(self, f'js{i}_t2')),
                })

        # Connectors
        connectors = []
        for y_v, t_v in zip([self.conn1_y, self.conn2_y, self.conn3_y, self.conn4_y],
                            [self.conn1_type, self.conn2_type, self.conn3_type, self.conn4_type]):
            y_str = str(y_v.get()).strip()
            if y_str:
                try:
                    connectors.append((float(y_str), str(t_v.get()).strip()))
                except ValueError:
                    pass

        # Carbon Rib Configs
        carbon_rib_configs = [
            {'loc': 'root', 'pos': 'inner', 'idx': 0, 'act': getattr(self, 'cr_root_in_act', PyVar(False, bool)).get(), 'te': True},
            {'loc': 'root', 'pos': 'outer', 'idx': 0, 'act': getattr(self, 'cr_root_out_act', PyVar(False, bool)).get(), 'te': getattr(self, 'cr_root_out_te', PyVar(False, bool)).get()},
            {'loc': 'tip', 'pos': 'inner', 'idx': len(self.y_positions)-1, 'act': getattr(self, 'cr_tip_in_act', PyVar(False, bool)).get(), 'te': True},
            {'loc': 'tip', 'pos': 'outer', 'idx': len(self.y_positions)-1, 'act': getattr(self, 'cr_tip_out_act', PyVar(False, bool)).get(), 'te': getattr(self, 'cr_tip_out_te', PyVar(False, bool)).get()},
        ]

        # Diagonal Spars
        diag1_ym, diag1_yr = self.safe_float(self.diag1_y_main), self.safe_float(self.diag1_y_rear)
        diag2_ym, diag2_yr = self.safe_float(self.diag2_y_main), self.safe_float(self.diag2_y_rear)

        # Tab Support params
        truss_tab_width = self.safe_float(self.truss_tab_width, 4.0)
        ms_tab_w = self.safe_float(self.main_spar_support_w, 4.0) if hasattr(self, 'main_spar_support_w') else 4.0
        ms_tab_d = self.safe_float(self.main_spar_support_h, 10.0) if hasattr(self, 'main_spar_support_h') else 10.0
        ms_tab_thick = self.safe_float(self.main_spar_support_thick, 3.0) if hasattr(self, 'main_spar_support_thick') else 3.0

        wing_name = str(getattr(self, 'wing_name', PyVar('')).get()).strip().replace('/', '_').replace('\\', '_')

        return {
            'file1': os.path.abspath(self.file1_path.get()) if self.file1_path.get() else '',
            'file2': os.path.abspath(self.file2_path.get()) if self.file2_path.get() else '',
            'y_positions': self.y_positions,
            'truss_angles_dict': getattr(self, 'truss_angles_dict', {}),
            'stringers_data': self.get_stringers_data(),
            'wing_type': getattr(self, 'wing_type', PyVar("Linear")).get(),
            'wing_name': wing_name,
            **{k: self.safe_float(getattr(self, k)) for k in ['joint_length', 'wing_span', 'chord_root', 'chord_tip', 'spar_pos_root', 'spar_pos_tip', 'washout_root', 'washout_tip', 'base_aoa', 'plank_start', 'plank_end', 'plank_thick', 'plank_part_start', 'plank_part_end', 'te_cut', 'te_overlap', 'beam_width', 'edge_beam_width', 'margin_spar', 'margin_bolt', 'margin_outer', 'margin_outer_edge', 'base_truss_angle', 'truss_fillet', 'min_hole_dia', 'xbrace_offset', 'rib_thick', 'cr_thick', 'te_cap_thick', 'rc1_start', 'rc1_end', 'rc1_thick', 'rc1_width', 'rc2_start', 'rc2_end', 'rc2_thick', 'rc2_width', 'te_balsa_start', 'te_balsa_end', 'te_balsa_thick', 'le_interp_range', 'le_interp_divisions'] if hasattr(self, k)},
            **{k: self.safe_float(getattr(self, k), default=None) for k in ['front_spar_dx', 'front_spar_dy', 'front_spar_dx_root', 'front_spar_dy_root', 'front_spar_dx_tip', 'front_spar_dy_tip', 'rear_spar_dx_root', 'rear_spar_dy_root', 'rear_spar_dx_tip', 'rear_spar_dy_tip', 'rear_spar_dx', 'rear_spar_dy'] if hasattr(self, k)},
            **{k: self.safe_float(getattr(self, k), default=-1.0) for k in ['spar_hole_dia', 'spar_hole_dv', 'front_spar_dia', 'rear_spar_dia', 'xbrace_dia', 'xbrace_wire_dia'] if hasattr(self, k)},
            **{k: self.safe_int(getattr(self, k)) for k in ['truss_front_n', 'truss_rear_n'] if hasattr(self, k)},
            **{k: self.pm.vars[k].get() for k in ['safe_margin_var', 'truss_scale_front', 'truss_scale_rear', 'te_cap_uf_act', 'te_cap_lf_act', 'te_cap_ur_act', 'te_cap_lr_act', 'rc1_act', 'rc2_act', 'te_balsa_act', 'diag1_active', 'diag2_active', 'jig_y_positions', 'jig_base_height', 'jig_base_thickness', 'jig_wall_thickness', 'jig_pillar_angle', 'jig_te_stopper_height', 'jig_slot_interval', 'jig_slot_width', 'jig_slot_depth', 'dxf_layer_rib_outline', 'dxf_layer_holes', 'dxf_layer_truss', 'dxf_layer_plank', 'dxf_layer_te_part', 'dxf_layer_te_balsa', 'dxf_layer_jig_outline', 'dxf_all_in_one', 'le_interp_active', 'rear_spar_cutoff_act', 'cr_root_in_act', 'cr_root_out_act', 'cr_tip_in_act', 'cr_tip_out_act'] if k in self.pm.vars},
            **{k: float(self.pm.vars[k].get()) for k in ['rear_spar_cutoff_start', 'rear_spar_main_conn'] if k in self.pm.vars and str(self.pm.vars[k].get()).replace('.', '', 1).isdigit()},
            'dxf_selections': {k: v.get() for k, v in getattr(self, 'dxf_selection_vars', {}).items()},
            'cnc_selections': {k: v.get() for k, v in getattr(self, 'cnc_selection_vars', {}).items()},
            **{k: getattr(self, k).get() for k in ['export_main_spar', 'export_front_spar', 'export_rear_spar', 'export_plank', 'export_te', 'export_connectors', 'export_stringers', 'export_xbrace_wires', 'export_diag_spars', 'export_carbon_ribs', 'export_te_caps', 'export_rib_caps', 'export_te_balsa', 'export_film', 'export_joint_sleeves'] if hasattr(self, k)},
            **{f'mat_{k}': getattr(self, f'mat_{k}').get() for k in ['ribs', 'main_spar', 'front_spar', 'rear_spar', 'plank', 'te', 'connectors', 'stringers', 'xbrace_wires', 'diag_spars', 'carbon_ribs', 'te_caps', 'rib_caps', 'te_balsa', 'film', 'js_cap', 'js_foam', 'js_skin'] if hasattr(self, f'mat_{k}')},
            'main_spar_inner_dia': self.safe_float(self.main_spar_inner_dia),
            'front_spar_inner_dia': self.safe_float(self.front_spar_inner_dia),
            'rear_spar_inner_dia': self.safe_float(self.rear_spar_inner_dia),
            'xbrace_wire_dia': self.safe_float(getattr(self, 'xbrace_wire_dia', PyVar("28.0"))),
            'bolt_spacer_inner_dia': self.safe_float(getattr(self, 'bolt_spacer_inner_dia', PyVar("4.0"))),
            'bolt_spacer_length': self.safe_float(getattr(self, 'bolt_spacer_length', PyVar("10.0"))),
            'root_bolt1': (self.safe_float(self.root_bolt1_dx, default=None), self.safe_float(self.root_bolt1_dy, default=None), self.safe_float(self.root_bolt1_dia, default=-1.0)) if hasattr(self, 'root_bolt1_dx') else (0,0,-1.0),
            'root_bolt2': (self.safe_float(self.root_bolt2_dx, default=None), self.safe_float(self.root_bolt2_dy, default=None), self.safe_float(self.root_bolt2_dia, default=-1.0)) if hasattr(self, 'root_bolt2_dx') else (0,0,-1.0),
            'tip_bolt1': (self.safe_float(self.tip_bolt1_dx, default=None), self.safe_float(self.tip_bolt1_dy, default=None), self.safe_float(self.tip_bolt1_dia, default=-1.0)) if hasattr(self, 'tip_bolt1_dx') else (0,0,-1.0),
            'tip_bolt2': (self.safe_float(self.tip_bolt2_dx, default=None), self.safe_float(self.tip_bolt2_dy, default=None), self.safe_float(self.tip_bolt2_dia, default=-1.0)) if hasattr(self, 'tip_bolt2_dx') else (0,0,-1.0),
            'xb_zones': xb_zones, 'connectors': connectors, 'carbon_rib_configs': carbon_rib_configs, 'joint_sleeves': joint_sleeves,
            'diag1_y_main': diag1_ym, 'diag1_y_rear': diag1_yr, 'diag1_range': (min(diag1_ym, diag1_yr), max(diag1_ym, diag1_yr)) if abs(diag1_yr - diag1_ym) > 1e-5 else (-1,-1),
            'diag2_y_main': diag2_ym, 'diag2_y_rear': diag2_yr, 'diag2_range': (min(diag2_ym, diag2_yr), max(diag2_ym, diag2_yr)) if abs(diag2_yr - diag2_ym) > 1e-5 else (-1,-1),
            'te_cap_uf_w': self.safe_float(getattr(self, 'te_cap_uf_w', PyVar("0.0"))),
            'te_cap_lf_w': self.safe_float(getattr(self, 'te_cap_lf_w', PyVar("0.0"))),
            'te_cap_ur_w': self.safe_float(getattr(self, 'te_cap_ur_w', PyVar("0.0"))),
            'te_cap_lr_w': self.safe_float(getattr(self, 'te_cap_lr_w', PyVar("0.0"))),
            'tabs_active': bool(getattr(self, 'tabs_active', PyVar(False)).get()),
            'truss_tab_width': truss_tab_width,
            'main_spar_support_w': ms_tab_w,
            'main_spar_support_h': ms_tab_d,
            'main_spar_support_thick': ms_tab_thick,
            'tab_thickness': self.safe_float(getattr(self, 'tab_thickness', PyVar("3.0")), 3.0),
            'outer_tab_width': self.safe_float(getattr(self, 'outer_tab_width', PyVar("6.0")), 6.0),
            'outer_tab_interval': self.safe_float(getattr(self, 'outer_tab_interval', PyVar("100.0")), 100.0),
            'tab_angle_deg': self.safe_float(getattr(self, 'tab_angle_deg', PyVar("45.0")), 45.0),
            'tab_exclusion_stringer': self.safe_float(getattr(self, 'tab_exclusion_stringer', PyVar("10.0")), 10.0),
            'tab_exclusion_le_te': self.safe_float(getattr(self, 'tab_exclusion_le_te', PyVar("30.0")), 30.0),
            'cam_tool_dia': self.safe_float(getattr(self, 'cam_tool_dia', PyVar("2.0")), 2.0),
            'cam_mat_thick': self.safe_float(getattr(self, 'cam_mat_thick', PyVar("10.0")), 10.0),
            'cam_safe_z': self.safe_float(getattr(self, 'cam_safe_z', PyVar("5.0")), 5.0),
            'cam_feed_rate': self.safe_float(getattr(self, 'cam_feed_rate', PyVar("2000")), 2000.0),
            'cam_spindle_speed': self.safe_float(getattr(self, 'cam_spindle_speed', PyVar("12000")), 12000.0),
            'cam_extra_depth': self.safe_float(getattr(self, 'cam_extra_depth', PyVar("0.5")), 0.5),
            'cam_milling_dir': str(getattr(self, 'cam_milling_dir', PyVar("Conventional (Outer CW)")).get()),
            'spar_bridge_padding': self.safe_float(getattr(self, 'spar_bridge_padding', PyVar("0.5")), 0.5),
            'spar_bridge_thickness': self.safe_float(getattr(self, 'spar_bridge_thickness', PyVar("3.0")), 3.0),
        }

    # ==========================================
    # UI 構築 (create_widgets)
    # ==========================================
    def create_widgets(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QHBoxLayout(central_widget)
        main_layout.setContentsMargins(6, 6, 6, 6)
        main_layout.setSpacing(6)

        splitter = QSplitter(Qt.Horizontal)
        main_layout.addWidget(splitter)

        # ------------------------------------------
        # 左パネル: パラメータ設定 Notebook (Tabs)
        # ------------------------------------------
        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)

        # Top Bar: Load / Save Config
        f_top = QWidget()
        f_top_lay = QHBoxLayout(f_top)
        f_top_lay.setContentsMargins(0, 0, 0, 0)
        f_top_lay.setSpacing(6)

        btn_load = QPushButton("Load Config")
        btn_load.clicked.connect(self.load_config)
        f_top_lay.addWidget(btn_load)

        btn_save = QPushButton("Save Config")
        btn_save.clicked.connect(self.save_config)
        f_top_lay.addWidget(btn_save)

        btn_return = QPushButton("← Launcher")
        btn_return.setStyleSheet("color: #94a3b8;")
        btn_return.clicked.connect(self.return_to_launcher)
        f_top_lay.addWidget(btn_return)

        left_layout.addWidget(f_top)

        # Tab Widget
        self.notebook = QTabWidget()
        left_layout.addWidget(self.notebook)

        # Build tabs from BATCH_PARAMS
        self.ui_builder.build_tabs(self.notebook, self.pm)

        # Custom Tab 1: Tabs & Supports
        self._build_tabs_and_supports_ui()

        # Custom Tab 2: CNC
        self._build_cnc_ui()

        # Custom Group: ストリンガー (in プランク・後縁 tab)
        if 'プランク・後縁' in self.pm.obj.tabs_frames:
            self._build_stringers_ui(self.pm.obj.tabs_frames['プランク・後縁'])

        # Custom Button in 翼全体
        if '翼全体' in self.pm.obj.tabs_frames:
            btn_gen_pos = QPushButton("Generate Positions")
            btn_gen_pos.setStyleSheet("background-color: #0284c7; font-weight: bold; padding: 6px;")
            btn_gen_pos.clicked.connect(self.calculate_y_positions)
            self.pm.obj.tabs_frames['翼全体'].layout().insertWidget(
                self.pm.obj.tabs_frames['翼全体'].layout().count() - 1, btn_gen_pos
            )

        # Custom Button in Xブレース
        if 'Xブレース' in self.pm.obj.groups_frames:
            btn_auto_xb = QPushButton("自動設定")
            btn_auto_xb.clicked.connect(self.auto_set_xbrace_zones)
            grp_xb_lay = self.pm.obj.groups_frames['Xブレース'].layout()
            grp_xb_lay.addWidget(btn_auto_xb, grp_xb_lay.rowCount(), 0, 1, 4)

        # Custom in Foam Tab
        if 'Foam' in self.pm.obj.tabs_frames:
            self._build_foam_tab_custom(self.pm.obj.tabs_frames['Foam'])

        # Custom in DXF Tab
        if 'DXF' in self.pm.obj.tabs_frames:
            self._build_dxf_tab_custom(self.pm.obj.tabs_frames['DXF'])

        # Custom in Export3D Tab
        if 'Export3D' in self.pm.obj.tabs_frames:
            self._build_export3d_tab_custom(self.pm.obj.tabs_frames['Export3D'])

        self.notebook.currentChanged.connect(self._on_tab_changed)

        splitter.addWidget(left_widget)

        # ------------------------------------------
        # 右パネル: 2D CAD プレビュー
        # ------------------------------------------
        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(4)

        grp_preview = QGroupBox("Preview & CAD Viewport")
        preview_layout = QVBoxLayout(grp_preview)
        preview_layout.setContentsMargins(4, 4, 4, 4)
        preview_layout.setSpacing(2)

        # 超コンパクト・スリム 1行コントロールバー (高さ28pxに完全集約)
        ctrl_frame = QWidget()
        ctrl_frame.setFixedHeight(28)
        ctrl_lay = QHBoxLayout(ctrl_frame)
        ctrl_lay.setContentsMargins(0, 0, 0, 0)
        ctrl_lay.setSpacing(4)

        # 1. プレビューモード選択
        ctrl_lay.addWidget(QLabel("Mode:"))
        self.combo_main_view_mode = QComboBox()
        self.combo_main_view_mode.addItems([
            "2D Preview",
            "3D Single Model",
            "3D Full Wing"
        ])
        self.combo_main_view_mode.setStyleSheet("font-weight: bold; color: #38bdf8;")
        self.combo_main_view_mode.currentIndexChanged.connect(self._on_main_view_mode_changed)
        ctrl_lay.addWidget(self.combo_main_view_mode)

        # 2. リブ選択 (2D / 3D Single 時)
        self.lbl_select_rib = QLabel("Rib:")
        ctrl_lay.addWidget(self.lbl_select_rib)
        self.combo_rib = QComboBox()
        self.combo_rib.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.combo_rib.currentIndexChanged.connect(self.on_rib_select_fast)
        ctrl_lay.addWidget(self.combo_rib)

        # 3. 2D / 3D スタイル選択
        self.lbl_view_style = QLabel("Style:")
        ctrl_lay.addWidget(self.lbl_view_style)

        # 2D用スタイル (Auto/Standard/Tabs/CNC)
        self.combo_preview_mode = QComboBox()
        self.combo_preview_mode.addItems(["Auto (Tab)", "Standard", "Tabs & Supports", "CNC Toolpath"])
        self.combo_preview_mode.currentIndexChanged.connect(lambda idx: self.update_preview_full())
        ctrl_lay.addWidget(self.combo_preview_mode)

        # 3D用スタイル (1.パーツ別色分け / 2.実機マテリアル色 / 3.グレー / 4.ワイヤーフレーム)
        self.combo_3d_style = QComboBox()
        self.combo_3d_style.addItems([
            "1. パーツ別色分け",
            "2. 実機マテリアル色 (3D Output)",
            "3. グレー",
            "4. ワイヤーフレーム"
        ])
        self.combo_3d_style.setStyleSheet("font-weight: bold; color: #38bdf8;")
        self.combo_3d_style.currentIndexChanged.connect(self._on_3d_style_changed)
        ctrl_lay.addWidget(self.combo_3d_style)
        self.combo_3d_style.hide()

        # 4. モード別インラインコントロール (QStackedWidget - 1行に埋め込み)
        self.mode_ctrl_stack = QStackedWidget()
        self.mode_ctrl_stack.setFixedHeight(28)

        # --- 2D用: Local Angle ---
        self.frame_2d_ctrl = QWidget()
        lay_2d = QHBoxLayout(self.frame_2d_ctrl)
        lay_2d.setContentsMargins(0, 0, 0, 0)
        lay_2d.setSpacing(3)
        lay_2d.addWidget(QLabel("Angle:"))
        self.txt_local_angle = QLineEdit("60.0")
        self.txt_local_angle.setFixedWidth(45)
        self.local_truss_angle.attach_widget(self.txt_local_angle)
        lay_2d.addWidget(self.txt_local_angle)
        btn_apply_angle = QPushButton("Set")
        btn_apply_angle.setFixedWidth(36)
        btn_apply_angle.clicked.connect(self.apply_local_angle_full)
        lay_2d.addWidget(btn_apply_angle)
        self.mode_ctrl_stack.addWidget(self.frame_2d_ctrl)

        # --- 3D Single用: Cam ---
        self.frame_3d_single = QWidget()
        lay_3d_s = QHBoxLayout(self.frame_3d_single)
        lay_3d_s.setContentsMargins(0, 0, 0, 0)
        lay_3d_s.setSpacing(4)
        lay_3d_s.addWidget(QLabel("Cam:"))
        self.combo_cam_single = QComboBox()
        self.combo_cam_single.addItems(["Iso", "Top", "Front", "Side", "Fit"])
        self.combo_cam_single.currentIndexChanged.connect(self._on_cam_preset_selected)
        lay_3d_s.addWidget(self.combo_cam_single)
        self.mode_ctrl_stack.addWidget(self.frame_3d_single)

        # --- 3D Full Wing用: Cam, Toggles & Update ---
        self.frame_3d_full = QWidget()
        lay_3d_f = QHBoxLayout(self.frame_3d_full)
        lay_3d_f.setContentsMargins(0, 0, 0, 0)
        lay_3d_f.setSpacing(4)
        lay_3d_f.addWidget(QLabel("Cam:"))
        self.combo_cam_full = QComboBox()
        self.combo_cam_full.addItems(["Iso", "Top", "Front", "Side", "Fit"])
        self.combo_cam_full.currentIndexChanged.connect(self._on_cam_preset_selected)
        lay_3d_f.addWidget(self.combo_cam_full)

        self.chk_3d_ribs = QCheckBox("Ribs")
        self.chk_3d_ribs.setChecked(True)
        self.chk_3d_ribs.toggled.connect(lambda val: self.cad_3d_view.set_show_ribs(val))
        lay_3d_f.addWidget(self.chk_3d_ribs)

        self.chk_3d_spars = QCheckBox("Spars")
        self.chk_3d_spars.setChecked(True)
        self.chk_3d_spars.toggled.connect(lambda val: self.cad_3d_view.set_show_spars(val))
        lay_3d_f.addWidget(self.chk_3d_spars)

        self.chk_3d_skins = QCheckBox("Skins")
        self.chk_3d_skins.setChecked(False)
        self.chk_3d_skins.toggled.connect(lambda val: self.cad_3d_view.set_show_skins(val))
        lay_3d_f.addWidget(self.chk_3d_skins)

        self.btn_update_wing_3d = QPushButton("Update")
        self.btn_update_wing_3d.setStyleSheet("background-color: #0284c7; color: white; font-weight: bold;")
        self.btn_update_wing_3d.clicked.connect(lambda: self.draw_3d_full_wing(force_rebuild=True))
        lay_3d_f.addWidget(self.btn_update_wing_3d)

        self.mode_ctrl_stack.addWidget(self.frame_3d_full)
        ctrl_lay.addWidget(self.mode_ctrl_stack)

        # 5. 背景色選択 (Dark / Gray / Light / Navy / Custom...)
        self.lbl_bg = QLabel("BG:")
        self.combo_bg = QComboBox()
        self.combo_bg.addItems(["Dark", "Gray (CAD)", "Light (White)", "Navy", "Custom..."])
        self.combo_bg.setToolTip("プレビュー背景色を変更 (ショートカット: B)\n黒いカーボン材が見やすい Gray / Light 推奨")
        self.combo_bg.currentIndexChanged.connect(self._on_bg_theme_changed)
        ctrl_lay.addWidget(self.lbl_bg)
        ctrl_lay.addWidget(self.combo_bg)

        # 6. 右端アクション
        self.btn_gen_all = QPushButton("Gen ALL")
        self.btn_gen_all.clicked.connect(lambda: self.update_preview_full())
        ctrl_lay.addWidget(self.btn_gen_all)

        btn_fea = QPushButton("Run FEA")
        btn_fea.setStyleSheet("background-color: #7c3aed; color: white; font-weight: bold;")
        btn_fea.clicked.connect(self.open_fea_window)
        ctrl_lay.addWidget(btn_fea)

        preview_layout.addWidget(ctrl_frame)

        # ビューポート (QStackedWidget): 2D CAD vs 3D CAD
        self.preview_stack = QStackedWidget()
        self.cad_view = RibCAD2DWidget()
        self.cad_view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.preview_stack.addWidget(self.cad_view)

        self.cad_3d_view = RibCAD3DWidget()
        self.cad_3d_view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.cad_3d_view.bg_theme_changed.connect(self._sync_bg_theme_combo)
        self.preview_stack.addWidget(self.cad_3d_view)

        preview_layout.addWidget(self.preview_stack)
        self.canvas = self.cad_view  # エイリアス互換

        right_layout.addWidget(grp_preview)
        splitter.addWidget(right_widget)

        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 6)

        # 自動プレビュー更新トリガーの接続
        for var in self.pm.vars.values():
            var.trace_add("write", lambda *args: self.update_preview_fast())
        for d in self.str_vars.values():
            for var in d.values():
                var.trace_add("write", lambda *args: self.update_preview_fast())
        for var in self.get_cam_vars().values():
            var.trace_add("write", lambda *args: self.update_preview_fast())

    # --- 各タブのカスタムUI構築 ---
    def _build_stringers_ui(self, parent_layout_widget):
        grp_str = QGroupBox("ストリンガー")
        grid = QGridLayout(grp_str)
        grid.setContentsMargins(6, 12, 6, 6)
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(4)

        headers = ["Act", "Pos(%)", "W(mm)", "D(mm)", "Plank一体化", "Use DXF", "DXF Path", ""]
        for col, h in enumerate(headers):
            lbl = QLabel(h)
            lbl.setFont(QFont("Arial", 8, QFont.Bold))
            grid.addWidget(lbl, 0, col)

        for i, name in enumerate(["A", "B", "C", "D", "E"]):
            row = i + 1
            d = self.str_vars[name]

            chk_act = QCheckBox(name)
            d['active'].attach_widget(chk_act)
            grid.addWidget(chk_act, row, 0)

            txt_pos = QLineEdit()
            txt_pos.setFixedWidth(50)
            d['pos'].attach_widget(txt_pos)
            grid.addWidget(txt_pos, row, 1)

            txt_w = QLineEdit()
            txt_w.setFixedWidth(40)
            d['w'].attach_widget(txt_w)
            grid.addWidget(txt_w, row, 2)

            txt_d = QLineEdit()
            txt_d.setFixedWidth(40)
            d['d'].attach_widget(txt_d)
            grid.addWidget(txt_d, row, 3)

            chk_plank = QCheckBox()
            d['plank_int'].attach_widget(chk_plank)
            grid.addWidget(chk_plank, row, 4, Qt.AlignCenter)

            chk_use_dxf = QCheckBox()
            d['use_dxf'].attach_widget(chk_use_dxf)
            grid.addWidget(chk_use_dxf, row, 5, Qt.AlignCenter)

            txt_dxf = QLineEdit()
            d['dxf'].attach_widget(txt_dxf)
            grid.addWidget(txt_dxf, row, 6)

            btn_browse = QPushButton("...")
            btn_browse.setFixedWidth(28)
            btn_browse.clicked.connect(lambda checked=False, v=d['dxf']: self.browse_file(v, is_dxf=True))
            grid.addWidget(btn_browse, row, 7)

        parent_layout_widget.layout().insertWidget(
            parent_layout_widget.layout().count() - 1, grp_str
        )

    def _build_tabs_and_supports_ui(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        grp_supp = QGroupBox("Holding Tabs & E-Supports")
        lay_supp = QVBoxLayout(grp_supp)
        lay_supp.setContentsMargins(8, 14, 8, 8)
        lay_supp.setSpacing(8)

        chk_enable_all = QCheckBox("Enable All Tabs")
        self.tabs_active.attach_widget(chk_enable_all)
        lay_supp.addWidget(chk_enable_all)

        # 1. Holding Tabs
        grp_truss = QGroupBox("Holding Tabs")
        form_truss = QFormLayout(grp_truss)
        form_truss.setContentsMargins(8, 12, 8, 8)

        txt_tw = QLineEdit()
        self.truss_tab_width.attach_widget(txt_tw)
        form_truss.addRow("Inner Tab Base Width (mm):", txt_tw)

        txt_otw = QLineEdit()
        self.outer_tab_width.attach_widget(txt_otw)
        form_truss.addRow("Outer Tab Base Width (mm):", txt_otw)

        txt_oti = QLineEdit()
        self.outer_tab_interval.attach_widget(txt_oti)
        form_truss.addRow("Outer Tab Interval (mm):", txt_oti)

        txt_tt = QLineEdit()
        self.tab_thickness.attach_widget(txt_tt)
        form_truss.addRow("Tab Thickness Z (mm):", txt_tt)

        txt_ta = QLineEdit()
        self.tab_angle_deg.attach_widget(txt_ta)
        form_truss.addRow("Tab Z Angle (deg):", txt_ta)

        txt_tes = QLineEdit()
        self.tab_exclusion_stringer.attach_widget(txt_tes)
        form_truss.addRow("Exclusion (Stringer, mm):", txt_tes)

        txt_tele = QLineEdit()
        self.tab_exclusion_le_te.attach_widget(txt_tele)
        form_truss.addRow("Exclusion (LE/TE, mm):", txt_tele)

        lay_supp.addWidget(grp_truss)

        # 2. Main Spar E-Support
        grp_ms = QGroupBox("Main Spar E-Support")
        form_ms = QFormLayout(grp_ms)
        form_ms.setContentsMargins(8, 12, 8, 8)

        txt_msw = QLineEdit()
        self.main_spar_support_w.attach_widget(txt_msw)
        form_ms.addRow("Leg Width (mm):", txt_msw)

        txt_msh = QLineEdit()
        self.main_spar_support_h.attach_widget(txt_msh)
        form_ms.addRow("Lift Height (mm):", txt_msh)

        txt_mst = QLineEdit()
        self.main_spar_support_thick.attach_widget(txt_mst)
        form_ms.addRow("Snap Thickness Z (mm):", txt_mst)

        lay_supp.addWidget(grp_ms)

        # 3. F/R Spar Tabs
        grp_fr = QGroupBox("F/R Spar Tabs")
        form_fr = QFormLayout(grp_fr)
        form_fr.setContentsMargins(8, 12, 8, 8)

        txt_sbp = QLineEdit()
        self.spar_bridge_padding.attach_widget(txt_sbp)
        form_fr.addRow("Bridge Padding (mm):", txt_sbp)

        txt_sbt = QLineEdit()
        self.spar_bridge_thickness.attach_widget(txt_sbt)
        form_fr.addRow("Snap Thickness Z (mm):", txt_sbt)

        lay_supp.addWidget(grp_fr)
        layout.addWidget(grp_supp)
        layout.addStretch()

        scroll.setWidget(container)
        self.notebook.addTab(scroll, "Tabs & Supports")
        self.pm.obj.tabs_frames['Tabs & Supports'] = container

    def _build_cnc_ui(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        # 1. 3-Axis CNC CAM Settings
        grp_cam = QGroupBox("3-Axis CNC CAM Settings")
        form_cam = QFormLayout(grp_cam)
        form_cam.setContentsMargins(8, 14, 8, 8)

        txt_tdia = QLineEdit()
        self.cam_tool_dia.attach_widget(txt_tdia)
        form_cam.addRow("Tool Diameter (mm):", txt_tdia)

        txt_mthk = QLineEdit()
        self.cam_mat_thick.attach_widget(txt_mthk)
        form_cam.addRow("Material Thickness (mm):", txt_mthk)

        txt_sz = QLineEdit()
        self.cam_safe_z.attach_widget(txt_sz)
        form_cam.addRow("Clearance / Safe Z (mm):", txt_sz)

        txt_fr = QLineEdit()
        self.cam_feed_rate.attach_widget(txt_fr)
        form_cam.addRow("Cut Feed Rate (mm/min):", txt_fr)

        txt_ss = QLineEdit()
        self.cam_spindle_speed.attach_widget(txt_ss)
        form_cam.addRow("Spindle Speed (RPM):", txt_ss)

        txt_ed = QLineEdit()
        self.cam_extra_depth.attach_widget(txt_ed)
        form_cam.addRow("Extra Cut Depth (mm):", txt_ed)

        combo_md = QComboBox()
        combo_md.addItems(["Conventional (Outer CW)", "Climb (Outer CCW)"])
        self.cam_milling_dir.attach_widget(combo_md)
        form_cam.addRow("Milling Direction:", combo_md)

        # Tool config buttons
        h_tool_btn = QWidget()
        lay_tb = QHBoxLayout(h_tool_btn)
        lay_tb.setContentsMargins(0, 4, 0, 0)
        btn_load_t = QPushButton("Load Tool Config")
        btn_load_t.clicked.connect(self.load_tool_config)
        lay_tb.addWidget(btn_load_t)

        btn_save_t = QPushButton("Save Tool Config")
        btn_save_t.clicked.connect(self.save_tool_config)
        lay_tb.addWidget(btn_save_t)

        form_cam.addRow("", h_tool_btn)
        layout.addWidget(grp_cam)

        # 2. CNC Selection UI
        self.create_cnc_selection_ui(container)

        # Export G-Code Button
        btn_gcode = QPushButton("Export G-Code")
        btn_gcode.setStyleSheet("background-color: #ea580c; color: white; font-weight: bold; padding: 7px;")
        btn_gcode.clicked.connect(self.export_gcode_all)
        layout.addWidget(btn_gcode)

        layout.addStretch()
        scroll.setWidget(container)
        self.notebook.addTab(scroll, "CNC")
        self.pm.obj.tabs_frames['CNC'] = container

    def _build_foam_tab_custom(self, parent_container):
        grp_foam = QGroupBox("切り出し範囲")
        form_f = QFormLayout(grp_foam)
        form_f.setContentsMargins(8, 14, 8, 8)

        self.combo_foam_start = QComboBox()
        form_f.addRow("開始リブ:", self.combo_foam_start)

        self.combo_foam_end = QComboBox()
        form_f.addRow("終了リブ:", self.combo_foam_end)

        parent_container.layout().insertWidget(0, grp_foam)

        btn_foam_py = QPushButton("Foam CAMを開く (PySide6)")
        btn_foam_py.setStyleSheet("background-color: #16a34a; color: white; font-weight: bold; padding: 7px;")
        btn_foam_py.clicked.connect(self.open_in_foam_cam_pyside)
        parent_container.layout().insertWidget(1, btn_foam_py)

        btn_foam_tk = QPushButton("Foam CAMを開く (Tkinter旧版)")
        btn_foam_tk.setStyleSheet("color: #94a3b8;")
        btn_foam_tk.clicked.connect(self.open_in_foam_cam)
        parent_container.layout().insertWidget(2, btn_foam_tk)

    def _build_dxf_tab_custom(self, parent_container):
        self.create_dxf_selection_ui(parent_container)

        btn_dxf = QPushButton("Export DXF")
        btn_dxf.setStyleSheet("background-color: #16a34a; color: white; font-weight: bold; padding: 7px;")
        btn_dxf.clicked.connect(self.export_dxf)
        parent_container.layout().insertWidget(
            parent_container.layout().count() - 1, btn_dxf
        )

    def _build_export3d_tab_custom(self, parent_container):
        btn_obj = QPushButton("Export 3D Models (GLB)")
        btn_obj.setStyleSheet("background-color: #9333ea; color: white; font-weight: bold; padding: 7px;")
        btn_obj.clicked.connect(self.export_obj)
        parent_container.layout().insertWidget(
            parent_container.layout().count() - 1, btn_obj
        )

        btn_w_py = QPushButton("Export Weight Report (PySide6)")
        btn_w_py.setStyleSheet("background-color: #f59e0b; color: white; font-weight: bold; padding: 7px;")
        btn_w_py.clicked.connect(self.open_weight_window_pyside)
        parent_container.layout().insertWidget(
            parent_container.layout().count() - 1, btn_w_py
        )

        btn_w_tk = QPushButton("Export Weight Report (Tkinter旧版)")
        btn_w_tk.setStyleSheet("color: #94a3b8;")
        btn_w_tk.clicked.connect(self.open_weight_window)
        parent_container.layout().insertWidget(
            parent_container.layout().count() - 1, btn_w_tk
        )

    # --- DXF & CNC 選択リスト UI ---
    def create_dxf_selection_ui(self, parent_widget):
        grp = QGroupBox("Rib/Jig Export Selection")
        lay = QVBoxLayout(grp)
        lay.setContentsMargins(6, 12, 6, 6)

        h_btn = QWidget()
        h_btn_lay = QHBoxLayout(h_btn)
        h_btn_lay.setContentsMargins(0, 0, 0, 0)
        btn_all = QPushButton("Select All")
        btn_all.clicked.connect(lambda: self._set_all_dxf_selection(True))
        btn_none = QPushButton("Deselect All")
        btn_none.clicked.connect(lambda: self._set_all_dxf_selection(False))
        h_btn_lay.addWidget(btn_all)
        h_btn_lay.addWidget(btn_none)
        lay.addWidget(h_btn)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumHeight(160)
        self.dxf_scrollable_container = QWidget()
        self.dxf_scroll_layout = QVBoxLayout(self.dxf_scrollable_container)
        self.dxf_scroll_layout.setContentsMargins(4, 4, 4, 4)
        self.dxf_scroll_layout.setSpacing(2)
        scroll.setWidget(self.dxf_scrollable_container)
        lay.addWidget(scroll)

        parent_widget.layout().insertWidget(
            parent_widget.layout().count() - 1, grp
        )
        self.dxf_selection_vars = {}

    def _set_all_dxf_selection(self, state):
        for var in self.dxf_selection_vars.values():
            var.set(state)

    def update_dxf_selection_ui(self):
        if not hasattr(self, 'dxf_scroll_layout'):
            return

        while self.dxf_scroll_layout.count():
            item = self.dxf_scroll_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        prev_selections = {k: v.get() for k, v in self.dxf_selection_vars.items()}
        self.dxf_selection_vars.clear()

        if hasattr(self, 'preview_items'):
            for item in self.preview_items:
                if item['type'] == 'jig':
                    key = f"jig_{item['jig_idx']}"
                elif item['type'] == 'carbon':
                    key = f"carbon_{item['loc']}_{item['pos']}_{item['idx']}"
                else:
                    key = f"rib___{item['idx']}"
                var = PyVar(prev_selections.get(key, True), bool)
                self.dxf_selection_vars[key] = var
                chk = QCheckBox(item['label'])
                var.attach_widget(chk)
                self.dxf_scroll_layout.addWidget(chk)
            self.dxf_scroll_layout.addStretch()

    def create_cnc_selection_ui(self, parent_widget):
        grp = QGroupBox("Rib/Jig CNC Export Selection")
        lay = QVBoxLayout(grp)
        lay.setContentsMargins(6, 12, 6, 6)

        h_btn = QWidget()
        h_btn_lay = QHBoxLayout(h_btn)
        h_btn_lay.setContentsMargins(0, 0, 0, 0)
        btn_all = QPushButton("Select All")
        btn_all.clicked.connect(lambda: self._set_all_cnc_selection(True))
        btn_none = QPushButton("Deselect All")
        btn_none.clicked.connect(lambda: self._set_all_cnc_selection(False))
        h_btn_lay.addWidget(btn_all)
        h_btn_lay.addWidget(btn_none)
        lay.addWidget(h_btn)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumHeight(160)
        self.cnc_scrollable_container = QWidget()
        self.cnc_scroll_layout = QVBoxLayout(self.cnc_scrollable_container)
        self.cnc_scroll_layout.setContentsMargins(4, 4, 4, 4)
        self.cnc_scroll_layout.setSpacing(2)
        scroll.setWidget(self.cnc_scrollable_container)
        lay.addWidget(scroll)

        parent_widget.layout().addWidget(grp)
        self.cnc_selection_vars = {}

    def _set_all_cnc_selection(self, state):
        for var in self.cnc_selection_vars.values():
            var.set(state)

    def update_cnc_selection_ui(self):
        if not hasattr(self, 'cnc_scroll_layout'):
            return

        while self.cnc_scroll_layout.count():
            item = self.cnc_scroll_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        prev_selections = {k: v.get() for k, v in self.cnc_selection_vars.items()}
        self.cnc_selection_vars.clear()

        if hasattr(self, 'preview_items'):
            for item in self.preview_items:
                if item['type'] == 'jig':
                    key = f"jig_{item['jig_idx']}"
                elif item['type'] == 'carbon':
                    key = f"carbon_{item['loc']}_{item['pos']}_{item['idx']}"
                elif item['type'] == 'te_balsa':
                    key = f"te_balsa_{item['idx']}"
                else:
                    key = f"rib___{item['idx']}"
                var = PyVar(prev_selections.get(key, True), bool)
                self.cnc_selection_vars[key] = var
                chk = QCheckBox(item['label'])
                var.attach_widget(chk)
                self.cnc_scroll_layout.addWidget(chk)
            self.cnc_scroll_layout.addStretch()

    # --- ファイル参照 ---
    def browse_file(self, var, is_dxf=False):
        ftypes = "DXF Files (*.dxf);;All Files (*.*)" if is_dxf else "DAT Files (*.dat *.txt);;All Files (*.*)"
        path, _ = QFileDialog.getOpenFileName(self, "Select File", "", ftypes)
        if path:
            var.set(path)
            self.update_preview_full()

    # --- タブ切替イベント ---
    def _on_tab_changed(self, idx):
        if not hasattr(self, 'combo_rib'):
            return
        current_tab_name = self.notebook.tabText(idx)
        self.active_tab_name = current_tab_name
        prev_tab = getattr(self, '_prev_tab_name', None)

        jig_val = self.pm.vars.get('jig_y_positions').get() if 'jig_y_positions' in self.pm.vars else ''
        cr_states = (
            getattr(self, 'cr_root_in_act', PyVar(False)).get(),
            getattr(self, 'cr_root_out_act', PyVar(False)).get(),
            getattr(self, 'cr_tip_in_act', PyVar(False)).get(),
            getattr(self, 'cr_tip_out_act', PyVar(False)).get(),
        )
        curr_p = (
            self.safe_float(self.wing_span),
            self.safe_float(self.rib_interval),
            self.safe_float(self.joint_length),
            jig_val,
            cr_states
        )
        last_p = getattr(self, '_last_calc_params', None)

        if last_p != curr_p:
            self.calculate_y_positions()
            self._last_calc_params = curr_p
            self.update_preview_full()
        elif prev_tab != current_tab_name:
            self.update_preview_fast()

        self._prev_tab_name = current_tab_name

    # --- リブ位置の計算 ---
    def calculate_y_positions(self):
        if getattr(self, 'is_updating_ui', False):
            return
        self._cached_full_wing_key = None
        try:
            span = self.safe_float(self.wing_span)
            interval = self.safe_float(self.rib_interval)
            joint = self.safe_float(self.joint_length)

            if span <= 0 or interval <= 0:
                self.y_positions = []
                self.combo_rib.clear()
                return

            y_pos = []
            rem = span % interval
            if rem < 1e-3 or abs(interval - rem) < 1e-3:
                y_pos = list(np.arange(0, span + 1e-3, interval))
            else:
                edge = (rem + interval) / 2.0
                y_pos.append(0.0)
                if span > edge:
                    y_pos.append(edge)
                    curr = edge
                    while curr + interval < span - edge + 1e-3:
                        curr += interval
                        y_pos.append(curr)
                if abs(y_pos[-1] - span) > 1e-3:
                    y_pos.append(span)

            self.y_positions = y_pos

            items = []
            for i, y in enumerate(self.y_positions):
                items.append({'type': 'rib', 'idx': i, 'y_local': y, 'label': f"Rib {i} (Y={y + joint:.1f}mm)"})

            if self.cr_root_in_act.get() and len(self.y_positions) > 0:
                items.append({'type': 'carbon', 'loc': 'root', 'pos': 'inner', 'idx': 0, 'y_local': self.y_positions[0], 'label': f"C-Rib Root Inner (Y={self.y_positions[0] + joint:.1f}mm)"})
            if self.cr_root_out_act.get() and len(self.y_positions) > 0:
                items.append({'type': 'carbon', 'loc': 'root', 'pos': 'outer', 'idx': 0, 'y_local': self.y_positions[0], 'label': f"C-Rib Root Outer (Y={self.y_positions[0] + joint:.1f}mm)"})
            if self.cr_tip_in_act.get() and len(self.y_positions) > 0:
                items.append({'type': 'carbon', 'loc': 'tip', 'pos': 'inner', 'idx': len(self.y_positions)-1, 'y_local': self.y_positions[-1], 'label': f"C-Rib Tip Inner (Y={self.y_positions[-1] + joint:.1f}mm)"})
            if self.cr_tip_out_act.get() and len(self.y_positions) > 0:
                items.append({'type': 'carbon', 'loc': 'tip', 'pos': 'outer', 'idx': len(self.y_positions)-1, 'y_local': self.y_positions[-1], 'label': f"C-Rib Tip Outer (Y={self.y_positions[-1] + joint:.1f}mm)"})

            # TE Balsa
            te_balsa_active = self.pm.vars.get('te_balsa_act').get() if 'te_balsa_act' in self.pm.vars else False
            if te_balsa_active and len(self.y_positions) > 0:
                root_cr = self.cr_root_in_act.get() or self.cr_root_out_act.get()
                tip_cr = self.cr_tip_in_act.get() or self.cr_tip_out_act.get()
                for i, y in enumerate(self.y_positions):
                    is_root = (i == 0)
                    is_tip = (i == len(self.y_positions) - 1)
                    if (is_root and root_cr) or (is_tip and tip_cr):
                        continue
                    items.append({'type': 'te_balsa', 'idx': i, 'y_local': y, 'label': f"TE Balsa {i} (Y={y + joint:.1f}mm)"})

            # Jigs
            try:
                jig_str = self.pm.vars.get('jig_y_positions').get() if 'jig_y_positions' in self.pm.vars else ''
                if jig_str:
                    jigs = [float(v.strip()) for v in str(jig_str).split(',') if v.strip()]
                    for j_idx, jy in enumerate(jigs):
                        closest_idx = 0
                        min_dist = 99999
                        for r_idx, ry in enumerate(self.y_positions):
                            if abs(ry - jy) < min_dist:
                                min_dist = abs(ry - jy)
                                closest_idx = r_idx
                        items.append({'type': 'jig', 'idx': closest_idx, 'jig_idx': j_idx, 'y_local': jy, 'label': f"Jig {j_idx} (Y={jy + joint:.1f}mm)"})
            except Exception as e:
                print("Jig extraction error:", e)

            self.preview_items = items
            c_values = [item['label'] for item in items]

            self.combo_rib.blockSignals(True)
            self.combo_rib.clear()
            self.combo_rib.addItems(c_values)
            self.combo_rib.blockSignals(False)

            if hasattr(self, 'combo_foam_start'):
                rib_only_values = [item['label'] for item in items if item['type'] == 'rib']
                self.combo_foam_start.clear()
                self.combo_foam_start.addItems(rib_only_values)
                self.combo_foam_end.clear()
                self.combo_foam_end.addItems(rib_only_values)
                if rib_only_values:
                    self.combo_foam_start.setCurrentIndex(0)
                    self.combo_foam_end.setCurrentIndex(len(rib_only_values) - 1)

            if len(c_values) > 0:
                current = self.current_rib_idx.get()
                if not isinstance(current, int) or current >= len(c_values):
                    current = 0
                self.combo_rib.setCurrentIndex(current)
                self.current_rib_idx.set(current)

            self.on_rib_select_fast(None)
            self.update_dxf_selection_ui()
            self.update_cnc_selection_ui()
        except Exception as e:
            print("calculate_y_positions error:", e)

    # --- プレビュー操作ハンドラ ---
    def auto_set_xbrace_zones(self):
        vals = []
        for v in [self.conn1_y, self.conn2_y, self.conn3_y, self.conn4_y]:
            try:
                val_str = str(v.get()).strip()
                if val_str:
                    vals.append(float(val_str))
            except ValueError:
                pass
        vals.sort()
        if len(vals) >= 2:
            self.xb_start_a.set(str(vals[0]))
            self.xb_end_a.set(str(vals[1]))
            if len(vals) >= 3:
                self.xb_start_b.set(str(vals[1]))
                self.xb_end_b.set(str(vals[2]))
            else:
                self.xb_start_b.set("")
                self.xb_end_b.set("")
            if len(vals) >= 4:
                self.xb_start_c.set(str(vals[2]))
                self.xb_end_c.set(str(vals[3]))
            else:
                self.xb_start_c.set("")
                self.xb_end_c.set("")
        self.update_preview_full()

    def on_rib_select_fast(self, event=None):
        idx = self.combo_rib.currentIndex()
        if idx >= 0 and hasattr(self, 'preview_items') and idx < len(self.preview_items):
            prev_idx = getattr(self, '_last_selected_rib_idx', None)
            if prev_idx != idx:
                self.user_zoomed = False
                self.saved_view_limits = None
                self._last_selected_rib_idx = idx
            self.current_rib_idx.set(idx)
            angle = self.truss_angles_dict.get(self.preview_items[idx]['idx'], self.safe_float(self.base_truss_angle))
            was_updating = getattr(self, 'is_updating_ui', False)
            self.is_updating_ui = True
            self.local_truss_angle.set(str(angle))
            self.is_updating_ui = was_updating
            self.update_preview_fast()

    def on_rib_select_full(self, event=None):
        idx = self.combo_rib.currentIndex()
        if idx >= 0 and hasattr(self, 'preview_items') and idx < len(self.preview_items):
            prev_idx = getattr(self, '_last_selected_rib_idx', None)
            if prev_idx != idx:
                self.user_zoomed = False
                self.saved_view_limits = None
                self._last_selected_rib_idx = idx
            self.current_rib_idx.set(idx)
            angle = self.truss_angles_dict.get(self.preview_items[idx]['idx'], self.safe_float(self.base_truss_angle))
            was_updating = getattr(self, 'is_updating_ui', False)
            self.is_updating_ui = True
            self.local_truss_angle.set(str(angle))
            self.is_updating_ui = was_updating
            self.update_preview_full()

    def apply_local_angle_full(self, event=None):
        idx = self.current_rib_idx.get()
        if hasattr(self, 'preview_items') and isinstance(idx, int) and idx < len(self.preview_items):
            real_idx = self.preview_items[idx]['idx']
            new_angle = self.safe_float(self.local_truss_angle)
            self.truss_angles_dict[real_idx] = new_angle
            self.update_preview_full()

    # --- ズーム・パンプロパティ & メソッド (QPainter) ---
    @property
    def user_zoomed(self):
        return getattr(self.cad_view, 'user_zoomed', False)

    @user_zoomed.setter
    def user_zoomed(self, val):
        if hasattr(self, 'cad_view'):
            self.cad_view.user_zoomed = val

    def zoom_in(self):
        if hasattr(self, 'preview_stack') and self.preview_stack.currentIndex() == 1:
            if hasattr(self, 'cad_3d_view'):
                self.cad_3d_view.dist = float(np.clip(self.cad_3d_view.dist * 0.85, 20.0, 50000.0))
                self.cad_3d_view.update()
        elif hasattr(self, 'cad_view'):
            self.cad_view.scale = min(self.cad_view.scale * 1.25, 150.0)
            self.cad_view.user_zoomed = True
            self.cad_view.update()

    def zoom_out(self):
        if hasattr(self, 'preview_stack') and self.preview_stack.currentIndex() == 1:
            if hasattr(self, 'cad_3d_view'):
                self.cad_3d_view.dist = float(np.clip(self.cad_3d_view.dist * 1.18, 20.0, 50000.0))
                self.cad_3d_view.update()
        elif hasattr(self, 'cad_view'):
            self.cad_view.scale = max(self.cad_view.scale / 1.25, 0.005)
            self.cad_view.user_zoomed = True
            self.cad_view.update()

    def reset_view(self):
        if hasattr(self, 'preview_stack') and self.preview_stack.currentIndex() == 1:
            if hasattr(self, 'cad_3d_view'):
                self.cad_3d_view.fit_to_content()
        elif hasattr(self, 'cad_view'):
            self.cad_view.reset_view()

    def _apply_view_limits(self):
        pass

    def get_local_params(self, y_local):
        p = self._get_builder_params()
        return self.engine.get_local_params(p, y_local)

    # --- プレビュー更新ルーチン ---
    def _on_cam_preset_selected(self, idx):
        """カメラプリセットコンボボックスの選択イベント"""
        sender = self.sender()
        text = sender.currentText() if sender else "Iso"
        if text == "Iso":
            self.cad_3d_view.set_isometric_view()
        elif text == "Top":
            self.cad_3d_view.set_top_view()
        elif text == "Front":
            self.cad_3d_view.set_front_view()
        elif text == "Side":
            self.cad_3d_view.set_side_view()
        elif text == "Fit":
            self.cad_3d_view.fit_to_content()

    def _on_3d_style_changed(self, idx):
        """3D表示スタイル（1.パーツ別色分け / 2.実機マテリアル色 / 3.グレー / 4.ワイヤーフレーム）の切り替え"""
        styles = ['category', 'realistic', 'gray', 'wireframe']
        if 0 <= idx < len(styles):
            self.cad_3d_view.set_render_style(styles[idx])

    def _on_bg_theme_changed(self, idx):
        """プレビュー背景色の変更ハンドラ"""
        themes = ['dark', 'gray', 'light', 'navy', 'custom']
        if not (0 <= idx < len(themes)):
            return
        theme = themes[idx]
        if theme == 'custom':
            c = QColorDialog.getColor(QColor(60, 60, 60), self, "プレビュー背景色を選択")
            if c.isValid():
                self.cad_3d_view.set_background_theme('custom', c)
                self.cad_view.set_background_theme('custom', c)
            else:
                # キャンセル時は現在のテーマに戻す
                curr_th = getattr(self.cad_3d_view, 'bg_theme', 'dark')
                revert_idx = themes.index(curr_th) if curr_th in themes else 0
                self.combo_bg.blockSignals(True)
                self.combo_bg.setCurrentIndex(revert_idx)
                self.combo_bg.blockSignals(False)
        else:
            self.cad_3d_view.set_background_theme(theme)
            self.cad_view.set_background_theme(theme)

    def _sync_bg_theme_combo(self, theme, custom_color):
        """3Dビューポートでのキー操作等による背景変更をコンボボックスに同期"""
        themes = ['dark', 'gray', 'light', 'navy', 'custom']
        if theme in themes:
            idx = themes.index(theme)
            self.combo_bg.blockSignals(True)
            self.combo_bg.setCurrentIndex(idx)
            self.combo_bg.blockSignals(False)
            self.cad_view.set_background_theme(theme, custom_color)

    def _on_main_view_mode_changed(self, idx):
        """プレビュー表示モード（2D / 3D Single / 3D Full Wing）の切り替え"""
        mode = self.combo_main_view_mode.currentText()
        if mode == "2D Preview":
            self.preview_stack.setCurrentIndex(0)
            self.mode_ctrl_stack.setCurrentIndex(0)
            self.lbl_select_rib.show()
            self.combo_rib.show()
            self.lbl_view_style.show()
            self.combo_preview_mode.show()
            self.combo_3d_style.hide()
            self.btn_gen_all.show()
            self.update_preview_full()
        elif mode == "3D Single Model":
            self.preview_stack.setCurrentIndex(1)
            self.mode_ctrl_stack.setCurrentIndex(1)
            self.lbl_select_rib.show()
            self.combo_rib.show()
            self.lbl_view_style.show()
            self.combo_preview_mode.hide()
            self.combo_3d_style.show()
            self.btn_gen_all.hide()
            self.update_preview_full()
        elif mode == "3D Full Wing":
            self.preview_stack.setCurrentIndex(1)
            self.mode_ctrl_stack.setCurrentIndex(2)
            self.lbl_select_rib.hide()
            self.combo_rib.hide()
            self.lbl_view_style.show()
            self.combo_preview_mode.hide()
            self.combo_3d_style.show()
            self.btn_gen_all.hide()
            self.update_preview_full()

    def update_preview_fast(self, *args):
        self.update_preview(fast_mode=True)

    def update_preview_full(self, *args):
        self.update_preview(fast_mode=False)

    def update_preview(self, fast_mode=False):
        if getattr(self, 'is_updating_ui', False):
            return
        if not self.file1_path.get() or not self.file2_path.get():
            return

        main_mode = getattr(self, 'combo_main_view_mode', None)
        mode_text = main_mode.currentText() if main_mode is not None else "2D Preview"

        # 3D Full Wing モードの場合はリブ選択なしで即実行
        if mode_text == "3D Full Wing":
            try:
                p = self._get_builder_params()
                p['fast_mode'] = fast_mode
                self.draw_3d_full_wing(p, fast_mode=fast_mode)
            except Exception as e:
                logging.exception(f"3D Full Wing build error: {e}")
            return

        if not hasattr(self, 'preview_items'):
            return

        item_idx = self.current_rib_idx.get()
        if not isinstance(item_idx, int) or item_idx >= len(self.preview_items):
            return

        item = self.preview_items[item_idx]
        is_carbon = (item['type'] == 'carbon')
        idx = item['idx']

        y_local = item['y_local']
        t_rib = self.safe_float(self.cr_thick) if is_carbon else self.safe_float(self.rib_thick)
        te_cut_val = self.safe_float(self.te_cut)

        if is_carbon:
            if item['loc'] == 'root' and item['pos'] == 'outer' and not self.cr_root_out_te.get():
                te_cut_val = 0.0
            if item['loc'] == 'tip' and item['pos'] == 'outer' and not self.cr_tip_out_te.get():
                te_cut_val = 0.0

        mode = self.combo_preview_mode.currentText()
        active_tab = getattr(self, 'active_tab_name', '')

        if mode == "Auto (Tab)":
            if active_tab == "Tabs & Supports":
                effective_mode = "tabs_supports"
            elif active_tab == "CNC":
                effective_mode = "cnc"
            else:
                effective_mode = "standard"
        elif mode == "Tabs & Supports":
            effective_mode = "tabs_supports"
        elif mode == "CNC Toolpath":
            effective_mode = "cnc"
        else:
            effective_mode = "standard"

        try:
            p = self._get_builder_params()
            p['fast_mode'] = fast_mode

            # 3D Single Model モードのルーティング
            if mode_text == "3D Single Model":
                self.draw_3d_single_model(item, y_local, idx, is_carbon, te_cut_val, t_rib, p,
                                          effective_mode=effective_mode, fast_mode=fast_mode)
                return

            if effective_mode == "tabs_supports":
                self.draw_tabs_supports_plot(item, y_local, idx, is_carbon, te_cut_val, t_rib, p, fast_mode=fast_mode)
                return
            elif effective_mode == "cnc":
                self.draw_cnc_plot(item, y_local, idx, is_carbon, te_cut_val, t_rib, p, fast_mode=fast_mode)
                return

            if item.get('type') == 'te_balsa':
                res = self.engine.generate_rib_at_y(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val)
                self._cached_single_result = res
                self._cached_single_params = p
                self.last_warnings = res.warnings_list
                chord, spar_pct, washout, blend, local_xb_pct, x_dia = self.get_local_params(y_local)
                title = f"{item['label']} - Chord: {chord:.1f}mm, Washout: {washout:.2f}°" + (" [FAST PREVIEW]" if fast_mode else "")

                self.cad_view.clear()
                self.cad_view.set_title(title)
                self.cad_view.set_warnings(self.last_warnings)
                self.cad_view.set_labels("X (mm)", "Y (mm)")
                if res.te_balsa_pts is not None and len(res.te_balsa_pts) > 0:
                    self.cad_view.add_polyline(res.te_balsa_pts, "#b45309", width=2.5, label="TE Balsa Outline")
                if getattr(res, 'te_balsa_holes', None):
                    for bh in res.te_balsa_holes:
                        if len(bh) > 0:
                            self.cad_view.add_polyline(bh, "#ef4444", width=1.5, style=Qt.DashLine, label="Spar Cutout Hole")
                if res.final_rib_mod is not None and len(res.final_rib_mod) > 0:
                    self.cad_view.add_polyline(res.final_rib_mod, "#38bdf8", width=1.0, style=Qt.DotLine, alpha=0.35, label="Rib Profile (Ref)")

                if not getattr(self.cad_view, 'user_zoomed', False):
                    self.cad_view.fit_to_data()
                else:
                    self.cad_view.update()
                return

            if item.get('type') == 'jig':
                res_jig = self.engine.generate_jig_at_y(p, y_local, return_full=True)
                self.last_warnings = []
                chord, spar_pct, washout, blend, local_xb_pct, x_dia = self.get_local_params(y_local)
                title = f"{item['label']} - Chord: {chord:.1f}mm, Washout: {washout:.2f}°" + (" [FAST PREVIEW]" if fast_mode else "")

                dummy_pts = np.array([])
                c_m = np.array(res_jig['c_m']) if res_jig and 'c_m' in res_jig else dummy_pts
                c_f = np.array(res_jig['c_f']) if res_jig and 'c_f' in res_jig else dummy_pts
                c_r = np.array(res_jig['c_r']) if res_jig and 'c_r' in res_jig else dummy_pts

                def make_circle(c, d, dv=0):
                    if d <= 0 or len(c) < 2:
                        return dummy_pts
                    ang = np.linspace(0, 2*np.pi, 60)
                    r_h = d / 2
                    r_v = (dv if dv > 0 else d) / 2
                    return np.column_stack((c[0] + r_h*np.cos(ang), c[1] + r_v*np.sin(ang)))

                h_m = make_circle(c_m, res_jig.get('d_m', 0) if res_jig else 0, res_jig.get('dv_m', 0) if res_jig else 0)
                h_f = make_circle(c_f, res_jig.get('d_f', 0) if res_jig else 0)
                h_r = make_circle(c_r, res_jig.get('d_r', 0) if res_jig else 0)

                jig_pts = np.array(res_jig.get('jig_pts', []) or []) if res_jig else dummy_pts
                wing_pts = np.array(res_jig.get('wing_pts', []) or []) if res_jig else dummy_pts

                self.draw_plot(dummy_pts, c_m, h_m, c_r, h_r, c_f, h_f, [], [], [], [], [], [], dummy_pts, dummy_pts, dummy_pts, dummy_pts, dummy_pts, dummy_pts, [], None, title, jig_pts=jig_pts, jig_wing_pts=wing_pts)
            else:
                res = self.engine.generate_rib_at_y(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val)
                self._cached_single_result = res
                self._cached_single_params = p
                self.last_warnings = res.warnings_list
                chord, spar_pct, washout, blend, local_xb_pct, x_dia = self.get_local_params(y_local)
                angle = p['truss_angles_dict'].get(idx, p['base_truss_angle'])
                title = f"{item['label']} - Chord: {chord:.1f}mm, Washout: {washout:.2f}°, Truss: {angle:.1f}°" + (" [FAST PREVIEW]" if fast_mode else "")
                self.draw_plot(*res[:12], self.last_warnings, res.plank_poly_rot, res.te_part_coords, res.c_b1, res.hole_b1, res.c_b2, res.hole_b2, res.diag_poly_pts_list, res.final_rib_orig, title, res.te_cap_pts_list, res.rc_cap_pts_list, te_balsa_pts=res.te_balsa_pts, te_balsa_holes=getattr(res, 'te_balsa_holes', None))
        except Exception as e:
            print("Preview Error:", e)

    def draw_plot(self, rib_pts, c_m, h_m, c_r, h_r, c_f, h_f, t_holes, xb_act, xb_c_act, xb_skip, xb_c_skip, warnings_list, plank_poly, te_part, c_b1, hole_b1, c_b2, hole_b2, diag_poly_pts_list, final_rib_orig, title, te_cap_pts_list=None, rc_cap_pts_list=None, jig_pts=None, jig_wing_pts=None, te_balsa_pts=None, te_balsa_holes=None):
        self.cad_view.clear()
        self.cad_view.set_title(title)
        self.cad_view.set_warnings(warnings_list)
        self.cad_view.set_labels("X (mm)", "Y (mm)")

        if len(rib_pts) > 0:
            self.cad_view.add_polyline(rib_pts, "#3b82f6", width=2.0, label="Rib Shape")

        if final_rib_orig is not None and len(final_rib_orig) > 0:
            le = final_rib_orig[np.argmin(final_rib_orig[:, 0])]
            te = final_rib_orig[0]
            self.cad_view.add_polyline(np.array([le, te]), "#71717a", width=0.8, style=Qt.DashDotLine, label="Chord Line")

        if self.safe_float(self.spar_hole_dia) > 0 and len(h_m) > 0:
            self.cad_view.add_marker(c_m[0], c_m[1], shape='x', color="#ef4444", size=5)
            self.cad_view.add_polyline(h_m, "#ef4444", width=1.5, label="Main Spar")
        if self.safe_float(self.front_spar_dia) > 0 and len(h_f) > 0:
            self.cad_view.add_marker(c_f[0], c_f[1], shape='x', color="#06b6d4", size=5)
            self.cad_view.add_polyline(h_f, "#06b6d4", width=1.5, label="Front Spar")
        if self.safe_float(self.rear_spar_dia) > 0 and len(h_r) > 0:
            self.cad_view.add_marker(c_r[0], c_r[1], shape='x', color="#d946ef", size=5)
            self.cad_view.add_polyline(h_r, "#d946ef", width=1.5, label="Rear Spar")

        if len(hole_b1) > 0:
            self.cad_view.add_marker(c_b1[0], c_b1[1], shape='x', color="#ef4444", size=4)
            self.cad_view.add_polyline(hole_b1, "#ef4444", width=1.5)
        if len(hole_b2) > 0:
            self.cad_view.add_marker(c_b2[0], c_b2[1], shape='x', color="#ef4444", size=4)
            self.cad_view.add_polyline(hole_b2, "#ef4444", width=1.5)

        for i, h in enumerate(t_holes):
            self.cad_view.add_polyline(h, "#f97316", width=1.5, label="Truss Holes" if i == 0 else None)
        for xb in xb_act:
            self.cad_view.add_polyline(xb, "#f97316", width=1.5)
        for i, c in enumerate(xb_c_act):
            self.cad_view.add_marker(c[0], c[1], shape='x', color="#f97316", size=5, label="X-Brace" if i == 0 else None)
        for xb in xb_skip:
            self.cad_view.add_polyline(xb, "#71717a", width=1.2, style=Qt.DotLine)
        for i, diag_pts in enumerate(diag_poly_pts_list):
            if len(diag_pts) > 0:
                self.cad_view.add_polyline(diag_pts, "#a855f7", width=2.0, label="Diagonal Spar" if i == 0 else None)

        if len(plank_poly) > 0:
            self.cad_view.add_polyline(plank_poly, "#22c55e", width=1.5, alpha=0.85, label="Plank Layer")
        if len(te_part) > 0:
            self.cad_view.add_polyline(te_part, "#06b6d4", width=2.0, label="TE Part")

        if te_cap_pts_list is not None:
            drawn_te_cap = False
            for cap_pts in te_cap_pts_list:
                if len(cap_pts) > 0:
                    self.cad_view.add_polyline(cap_pts, "#e2e8f0", width=2.0, label="TE Cap" if not drawn_te_cap else None)
                    drawn_te_cap = True

        if rc_cap_pts_list is not None:
            drawn_rc_cap = False
            for cap_pts in rc_cap_pts_list[0] + rc_cap_pts_list[1]:
                if len(cap_pts) > 0:
                    self.cad_view.add_polyline(cap_pts, "#10b981", width=2.0, label="Rib Cap" if not drawn_rc_cap else None)
                    drawn_rc_cap = True

        if te_balsa_pts is not None and len(te_balsa_pts) > 0:
            self.cad_view.add_polyline(te_balsa_pts, "#b45309", width=2.0, label="TE Balsa")
        if te_balsa_holes is not None:
            for bh in te_balsa_holes:
                if len(bh) > 0:
                    self.cad_view.add_polyline(bh, "#ef4444", width=1.2, style=Qt.DashLine)

        if jig_wing_pts is not None and len(jig_wing_pts) > 0:
            self.cad_view.add_polyline(jig_wing_pts, "#38bdf8", width=1.2, style=Qt.DashLine, alpha=0.5, label="Wing Shape (ref)")
        if jig_pts is not None and len(jig_pts) > 0:
            jig_arr = np.array(jig_pts)
            self.cad_view.add_polyline(jig_arr, "#ef4444", width=2.5, label="Jig Outline")

        if not getattr(self.cad_view, 'user_zoomed', False):
            self.cad_view.fit_to_data()
        else:
            self.cad_view.update()

    def draw_tabs_supports_plot(self, item, y_local, idx, is_carbon, te_cut_val, t_rib, p, fast_mode=False):
        cam = SpindleCAMEngine()
        self.cad_view.clear()
        self.cad_view.set_labels("X (mm)", "Y (mm)")

        if item.get('type') == 'te_balsa':
            res = self.engine.generate_rib_at_y(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val)
            self._cached_single_result = res
            self._cached_single_params = p
            te_balsa_pts = getattr(res, 'te_balsa_pts', None)
            te_balsa_holes = getattr(res, 'te_balsa_holes', None) or []
            cam_data = cam.compute_te_balsa_cam_data(te_balsa_pts, te_balsa_holes, p) if te_balsa_pts is not None else None
            origin_pt = cam_data['origin_pt'] if cam_data else np.array([0.0, 0.0])

            if te_balsa_pts is not None and len(te_balsa_pts) > 0:
                self.cad_view.add_polyline(te_balsa_pts, "#b45309", width=2.5, label="TE Balsa Outline")
            if te_balsa_holes:
                for bh in te_balsa_holes:
                    if len(bh) > 0:
                        self.cad_view.add_polyline(bh, "#ef4444", width=1.5, style=Qt.DashLine, label="Spar Cutout Hole")

            if res.final_rib_mod is not None and len(res.final_rib_mod) > 0:
                self.cad_view.add_polyline(res.final_rib_mod, "#38bdf8", width=1.0, style=Qt.DotLine, alpha=0.35, label="Rib Profile (Ref)")

            if cam_data and cam_data.get('outer_tab_centers'):
                for tx, ty in cam_data['outer_tab_centers']:
                    self.cad_view.add_marker(tx + origin_pt[0], ty + origin_pt[1], shape='s', color='#f59e0b', fill_color='#d97706', size=7,
                                             label=f"Tabs (w={cam_data['tab_width']:.1f}mm, t={cam_data['tab_thickness']:.1f}mm)")

            tab_stat = "ENABLED" if p.get('tabs_active', True) else "DISABLED"
            title = f"{item['label']} - TE Balsa Tabs & Supports [{tab_stat}] (1mm Balsa, ø2mm Tool)"
            warnings_list = cam_data.get('warnings', []) if cam_data else []
        elif item.get('type') == 'jig':
            res_jig = self.engine.generate_jig_at_y(p, y_local, return_full=True)
            jig_pts = res_jig.get('jig_pts', []) if res_jig else []
            c_m = res_jig.get('c_m', [0, 0]) if res_jig else [0, 0]
            wing_pts = res_jig.get('wing_pts', []) if res_jig else []

            cam_data = cam.compute_jig_cam_data(jig_pts, c_m, p) if jig_pts else None
            origin_pt = np.array(c_m)

            if wing_pts is not None and len(wing_pts) > 0:
                w_arr = np.array(wing_pts)
                self.cad_view.add_polyline(w_arr, "#38bdf8", width=1.2, style=Qt.DashLine, alpha=0.5, label="Wing Shape (Ref)")

            if jig_pts and len(jig_pts) > 0:
                j_arr = np.array(jig_pts)
                self.cad_view.add_polyline(j_arr, "#2563eb", width=2.5, label="Jig Outline")

            if cam_data and cam_data.get('outer_tab_centers'):
                for tx, ty in cam_data['outer_tab_centers']:
                    self.cad_view.add_marker(tx + origin_pt[0], ty + origin_pt[1], shape='s', color='#f59e0b', fill_color='#d97706', size=7,
                                             label=f"Outer Tabs (w={cam_data['outer_tab_w']:.1f}mm)")

            tab_stat = "ENABLED" if p.get('tabs_active', True) else "DISABLED"
            title = f"{item['label']} - Jig Tabs & Supports [{tab_stat}]"
            warnings_list = cam_data.get('warnings', []) if cam_data else []
        else:
            res = self.engine.generate_rib_at_y(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val)
            self._cached_single_result = res
            self._cached_single_params = p
            chord, spar_pct, washout, blend, local_xb_pct, x_dia = self.get_local_params(y_local)

            cam_data = cam.compute_rib_cam_data(res, p)
            origin_pt = cam_data['origin_pt']

            if res.final_rib_orig is not None and len(res.final_rib_orig) > 0:
                le = res.final_rib_orig[np.argmin(final_rib_orig[:, 0])] if 'final_rib_orig' in locals() else res.final_rib_orig[np.argmin(res.final_rib_orig[:, 0])]
                te = res.final_rib_orig[0]
                self.cad_view.add_polyline(np.array([le, te]), "#71717a", width=0.8, style=Qt.DashDotLine, label="Chord Line")

            if res.final_rib_mod is not None and len(res.final_rib_mod) > 0:
                self.cad_view.add_polyline(res.final_rib_mod, "#60a5fa", width=1.2, style=Qt.DotLine, alpha=0.7, label="Original Rib Profile")

            poly_supp = cam_data.get('poly_rib_with_supports')
            if poly_supp and not poly_supp.is_empty:
                for g in (poly_supp.geoms if poly_supp.geom_type == 'MultiPolygon' else [poly_supp]):
                    ext_coords = np.array(g.exterior.coords) + origin_pt
                    self.cad_view.add_polyline(ext_coords, "#2563eb", width=2.2, label="Supported Rib Contour")
                    for interior in g.interiors:
                        int_coords = np.array(interior.coords) + origin_pt
                        self.cad_view.add_polyline(int_coords, "#2563eb", width=1.2, style=Qt.DashLine, label="Support Gap Cutout")

            if cam_data.get('snap_lines'):
                for s_line in cam_data['snap_lines']:
                    line_coords = np.array(s_line) + origin_pt
                    self.cad_view.add_polyline(line_coords, "#ec4899", width=2.0, style=Qt.DashLine, label="Support Snap Grooves")

            c_m = res.c_m
            d_m = float(p.get('spar_hole_dia', 0.0))
            if d_m > 0:
                ang = np.linspace(0, 2*np.pi, 60)
                hm = np.column_stack((c_m[0] + (d_m/2)*np.cos(ang), c_m[1] + (d_m/2)*np.sin(ang)))
                self.cad_view.add_marker(c_m[0], c_m[1], shape='x', color="#ef4444", size=5, label="Main Spar (CNC Origin)")
                self.cad_view.add_polyline(hm, "#ef4444", width=1.5)

            d_f = float(p.get('front_spar_dia', 0.0))
            if d_f > 0 and len(res.hole_f) > 0:
                self.cad_view.add_marker(res.c_f[0], res.c_f[1], shape='x', color="#06b6d4", size=5)
                self.cad_view.add_polyline(res.hole_f, "#06b6d4", width=1.5, label="Front Spar")

            d_r = float(p.get('rear_spar_dia', 0.0))
            if d_r > 0 and len(res.hole_r) > 0:
                self.cad_view.add_marker(res.c_r[0], res.c_r[1], shape='x', color="#d946ef", size=5)
                self.cad_view.add_polyline(res.hole_r, "#d946ef", width=1.5, label="Rear Spar")

            if len(res.hole_b1) > 0:
                self.cad_view.add_marker(res.c_b1[0], res.c_b1[1], shape='x', color="#ef4444", size=4)
                self.cad_view.add_polyline(res.hole_b1, "#ef4444", width=1.5)
            if len(res.hole_b2) > 0:
                self.cad_view.add_marker(res.c_b2[0], res.c_b2[1], shape='x', color="#ef4444", size=4)
                self.cad_view.add_polyline(res.hole_b2, "#ef4444", width=1.5)

            for diag_pts in res.diag_poly_pts_list:
                if len(diag_pts) > 0:
                    self.cad_view.add_polyline(diag_pts, "#a855f7", width=1.8, label="Diagonal Spar")
            for xb in res.xb_r_active:
                self.cad_view.add_polyline(xb, "#f97316", width=1.5)
            for c in res.active_xb_centers:
                self.cad_view.add_marker(c[0], c[1], shape='x', color="#f97316", size=5, label="X-Brace")

            for h in res.final_truss_holes:
                if len(h) > 0:
                    self.cad_view.add_polyline(h, "#f97316", width=1.5, label="Truss Holes")

            if cam_data.get('outer_tab_centers'):
                for tx, ty in cam_data['outer_tab_centers']:
                    self.cad_view.add_marker(tx + origin_pt[0], ty + origin_pt[1], shape='s', color='#f59e0b', fill_color='#d97706', size=7,
                                             label=f"Outer Tabs (w={cam_data['outer_tab_w']:.1f}mm)")

            if cam_data.get('shifted_tab_centers'):
                for tx, ty in cam_data['shifted_tab_centers']:
                    self.cad_view.add_marker(tx + origin_pt[0], ty + origin_pt[1], shape='o', color='#eab308', fill_color='#ca8a04', size=5,
                                             label=f"Truss Tabs (w={cam_data['tab_width']:.1f}mm)")

            tab_stat = "ENABLED" if p.get('tabs_active', True) else "DISABLED"
            title = f"{item['label']} - Tabs & Supports [{tab_stat}] (Outer: {cam_data['outer_tab_w']:.1f}mm, Truss: {cam_data['tab_width']:.1f}mm)"
            warnings_list = cam_data.get('warnings', [])

        self.cad_view.set_title(title)
        self.cad_view.set_warnings(warnings_list)

        if not getattr(self.cad_view, 'user_zoomed', False):
            self.cad_view.fit_to_data()
        else:
            self.cad_view.update()

    def draw_cnc_plot(self, item, y_local, idx, is_carbon, te_cut_val, t_rib, p, fast_mode=False):
        cam = SpindleCAMEngine()
        self.cad_view.clear()

        if item.get('type') == 'te_balsa':
            res = self.engine.generate_rib_at_y(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val)
            self._cached_single_result = res
            self._cached_single_params = p
            te_balsa_pts = getattr(res, 'te_balsa_pts', None)
            te_balsa_holes = getattr(res, 'te_balsa_holes', None) or []
            cam_data = cam.compute_te_balsa_cam_data(te_balsa_pts, te_balsa_holes, p) if te_balsa_pts is not None else None
            title_prefix = f"{item['label']} [1mm Balsa]"
        elif item.get('type') == 'jig':
            res_jig = self.engine.generate_jig_at_y(p, y_local, return_full=True)
            jig_pts = res_jig.get('jig_pts', []) if res_jig else []
            c_m = res_jig.get('c_m', [0, 0]) if res_jig else [0, 0]
            cam_data = cam.compute_jig_cam_data(jig_pts, c_m, p) if jig_pts else None
            title_prefix = f"{item['label']} [Jig]"
        else:
            res = self.engine.generate_rib_at_y(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val)
            self._cached_single_result = res
            self._cached_single_params = p
            cam_data = cam.compute_rib_cam_data(res, p)
            title_prefix = f"{item['label']}"

        if not cam_data:
            self.cad_view.set_title("No CAM data available")
            self.cad_view.update()
            return

        tool_dia = cam_data['tool_dia']
        tool_radius = cam_data['tool_radius']
        cut_z = cam_data['cut_z']
        tab_z = cam_data['tab_z']
        safe_z = cam_data['safe_z']

        # WCS Origin Crosshairs
        self.cad_view.add_marker(0, 0, shape='+', color='#ef4444', size=12, width=2.0, label="CNC Origin (0,0)")

        # Part silhouette
        if item.get('type') == 'te_balsa':
            poly_part = cam_data.get('poly_balsa')
        elif item.get('type') == 'jig':
            poly_part = cam_data.get('poly_jig')
        else:
            poly_part = cam_data.get('poly_rib_with_supports')

        if poly_part and not poly_part.is_empty:
            for g in (poly_part.geoms if poly_part.geom_type == 'MultiPolygon' else [poly_part]):
                ext = np.array(g.exterior.coords)
                self.cad_view.add_polyline(ext, "#38bdf8", width=1.0, style=Qt.DashLine, alpha=0.5, label="Part Outline (Ref)")
                for interior in g.interiors:
                    inte = np.array(interior.coords)
                    self.cad_view.add_polyline(inte, "#38bdf8", width=0.8, style=Qt.DotLine, alpha=0.4)

        if item.get('type') == 'te_balsa' and cam_data.get('wcs_holes'):
            for wh in cam_data['wcs_holes']:
                wh_arr = np.array(wh)
                self.cad_view.add_polyline(wh_arr, "#ef4444", width=0.9, style=Qt.DotLine, alpha=0.6)

        from shapely.geometry import LineString
        curr_pos = (0.0, 0.0)
        toolpaths = cam_data.get('toolpaths', [])

        for tp in toolpaths:
            path_3d = tp['path_3d']
            if not path_3d or len(path_3d) < 2:
                continue
            start_pt = path_3d[0]

            self.cad_view.add_polyline([[curr_pos[0], curr_pos[1]], [start_pt[0], start_pt[1]]],
                                      "#38bdf8", width=1.2, style=Qt.DotLine, alpha=0.85, label="Rapid Move (G0)")

            self.cad_view.add_marker(start_pt[0], start_pt[1], shape='o',
                                     color='#22c55e', fill_color='#15803d', size=5, label="Plunge Point (G1)")

            pts_xy = np.array([[pt[0], pt[1]] for pt in path_3d])
            try:
                ls = LineString(pts_xy)
                swath = ls.buffer(tool_radius, cap_style=1)
                if getattr(swath, 'geom_type', '') == 'Polygon':
                    sw_c = np.array(swath.exterior.coords)
                    self.cad_view.add_polygon(sw_c, fill_color="#38bdf8", alpha=0.25, label=f"Cut Swath (ø{tool_dia:.1f}mm)")
                elif getattr(swath, 'geom_type', '') == 'MultiPolygon':
                    for sg in swath.geoms:
                        sw_c = np.array(sg.exterior.coords)
                        self.cad_view.add_polygon(sw_c, fill_color="#38bdf8", alpha=0.25, label=f"Cut Swath (ø{tool_dia:.1f}mm)")
            except Exception:
                pass

            for k in range(len(path_3d) - 1):
                p1 = path_3d[k]
                p2 = path_3d[k+1]
                avg_z = (p1[2] + p2[2]) / 2.0

                if tp.get('specific_z') is not None:
                    self.cad_view.add_polyline([[p1[0], p1[1]], [p2[0], p2[1]]], color='#d946ef', style=Qt.DashLine, width=2.0, label="Snap Groove Cut")
                elif avg_z > cut_z + 0.1:
                    self.cad_view.add_polyline([[p1[0], p1[1]], [p2[0], p2[1]]], color='#f97316', width=2.6, label=f"Tab Ramp Cut (Z={tab_z:.1f})")
                else:
                    self.cad_view.add_polyline([[p1[0], p1[1]], [p2[0], p2[1]]], color='#2563eb', width=1.8, label=f"Full Cut (Z={cut_z:.1f})")

            num_arrows = 3 if tp['is_outer'] and len(path_3d) > 20 else 1
            step = len(path_3d) // (num_arrows + 1)
            for a_i in range(1, num_arrows + 1):
                idx_a = a_i * step
                if 0 < idx_a < len(path_3d):
                    p_prev = path_3d[idx_a - 1]
                    p_curr = path_3d[idx_a]
                    dx, dy = p_curr[0] - p_prev[0], p_curr[1] - p_prev[1]
                    if np.hypot(dx, dy) > 1e-3:
                        self.cad_view.add_arrow(p_prev, p_curr, color='#ef4444', head_size=10)

            end_pt = path_3d[-1]
            self.cad_view.add_marker(end_pt[0], end_pt[1], shape='x', color='#ef4444', size=5, width=1.6, label="Retract Point (G0)")
            curr_pos = (end_pt[0], end_pt[1])

        title = f"{title_prefix} - CNC Toolpath [Tool: ø{tool_dia:.1f}mm | Feed: {cam_data['feed_rate']:.0f} mm/min | {cam_data['milling_dir']}]"
        self.cad_view.set_title(title)
        self.cad_view.set_warnings(cam_data.get('warnings', []))

        if item.get('type') == 'te_balsa':
            self.cad_view.set_labels("X rel to Stock Origin (mm)", "Y rel to Stock Origin (mm)")
            if not getattr(self.cad_view, 'user_zoomed', False):
                all_tp_pts = []
                for tp in cam_data.get('toolpaths', []):
                    all_tp_pts.extend([[pt[0], pt[1]] for pt in tp.get('path_3d', [])])
                if all_tp_pts:
                    tp_arr = np.array(all_tp_pts)
                    pad_x = max((float(np.max(tp_arr[:, 0])) - float(np.min(tp_arr[:, 0]))) * 0.15, 10.0)
                    pad_y = max((float(np.max(tp_arr[:, 1])) - float(np.min(tp_arr[:, 1]))) * 0.25, 10.0)
                    self.cad_view.set_custom_limits(
                        (float(np.min(tp_arr[:, 0])) - pad_x, float(np.max(tp_arr[:, 0])) + pad_x),
                        (float(np.min(tp_arr[:, 1])) - pad_y, float(np.max(tp_arr[:, 1])) + pad_y)
                    )
        else:
            self.cad_view.set_labels("X rel to Main Spar (mm)", "Y rel to Main Spar (mm)")

        if not getattr(self.cad_view, 'user_zoomed', False):
            self.cad_view.fit_to_data()
        else:
            self.cad_view.update()

    def draw_3d_single_model(self, item, y_local, idx, is_carbon, te_cut_val, t_rib, p, effective_mode="standard", fast_mode=False):
        """普段の2Dプレビューのモデルを 3D 表示"""
        import trimesh
        from shapely.geometry import Polygon

        # 1. リブまたはパーツの生成
        if item.get('type') == 'te_balsa':
            res = self.engine.generate_rib_at_y(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val)
            self._cached_single_result = res
            self._cached_single_params = p
            te_balsa_pts = getattr(res, 'te_balsa_pts', None)
            te_balsa_holes = getattr(res, 'te_balsa_holes', None) or []
            if te_balsa_pts is None or len(te_balsa_pts) < 3:
                self.cad_3d_view.clear()
                return

            holes = [h for h in te_balsa_holes if h is not None and len(h) >= 3]
            poly = Polygon(te_balsa_pts, holes=holes)
            mesh = trimesh.creation.extrude_polygon(poly, height=1.0)
            v = mesh.vertices.copy()
            mesh.vertices = np.column_stack([v[:, 0], v[:, 2] - 0.5, v[:, 1]])
            title = f"{item['label']} - 3D TE Balsa (t=1.0mm)"
            mat_name = p.get('mat_te_balsa', 'Wood (Brown)')
            self.cad_3d_view.set_single_model(mesh, color_rgba=[234, 179, 8, 255], title=title, material_name=mat_name)
            return

        elif item.get('type') == 'jig':
            c_m = item.get('c_m', [0, 0])
            h_m = p.get('main_spar_h', 20.0)
            c_r = item.get('c_r', [0, 0])
            h_r = p.get('rear_spar_h', 15.0)
            res_jig = self.engine.generate_jig_at_y(p, y_local, c_m, h_m, c_r, h_r, idx)
            jig_pts = res_jig.get('jig_pts', []) if res_jig else []
            if not jig_pts or len(jig_pts) < 3:
                self.cad_3d_view.clear()
                return
            poly = Polygon(jig_pts)
            mesh = trimesh.creation.extrude_polygon(poly, height=5.0)
            v = mesh.vertices.copy()
            mesh.vertices = np.column_stack([v[:, 0], v[:, 2] - 2.5, v[:, 1]])
            title = f"{item['label']} - 3D Jig (t=5.0mm)"
            self.cad_3d_view.set_single_model(mesh, color_rgba=[37, 99, 235, 255], title=title)
            return

        else:
            # 通常リブ / カーボンリブ
            res = self.engine.generate_rib_at_y(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val)
            self._cached_single_result = res
            self._cached_single_params = p

            if effective_mode == "tabs_supports":
                cam = SpindleCAMEngine()
                cam_data = cam.compute_rib_cam_data(res, p)
                poly_sup = cam_data.get('poly_rib_with_supports')
                if poly_sup is not None and getattr(poly_sup, 'geom_type', '') == 'Polygon':
                    pts = np.array(poly_sup.exterior.coords)
                    holes = [np.array(h.coords) for h in poly_sup.interiors]
                else:
                    pts = res.final_rib_mod if len(res.final_rib_mod) > 0 else res.final_rib_orig
                    holes = [h for h in [res.hole_m, res.hole_r, res.hole_f, res.hole_b1, res.hole_b2] + (res.final_truss_holes or []) + (res.diag_poly_pts_list or []) if h is not None and len(h) >= 3]
            else:
                pts = res.final_rib_mod if len(res.final_rib_mod) > 0 else res.final_rib_orig
                if pts is None or len(pts) < 3:
                    self.cad_3d_view.clear()
                    return
                holes = []
                for h in [res.hole_m, res.hole_r, res.hole_f, res.hole_b1, res.hole_b2]:
                    if h is not None and len(h) >= 3:
                        holes.append(h)
                for h in (res.final_truss_holes or []):
                    if h is not None and len(h) >= 3:
                        holes.append(h)
                for h in (res.diag_poly_pts_list or []):
                    if h is not None and len(h) >= 3:
                        holes.append(h)

            scene_rib_data = [(0.0, t_rib, pts, holes, 'CarbonRibs' if is_carbon else 'Ribs')]

            # 1. カーボンキャップ (Rib Caps) - 3Dエクスポートと同一の幾何座標
            if p.get('export_rib_caps', True) and len(res) > 23 and res[23]:
                rc1_pts, rc2_pts = res[23]
                if p.get('rc1_act', False) and p.get('rc1_width', 0) > 0:
                    w1 = float(p.get('rc1_width', 6.0))
                    for cp in rc1_pts:
                        if len(cp) >= 3:
                            scene_rib_data.append((t_rib / 2.0 - w1 / 2.0, w1, cp, [], 'Rib_Cap'))
                if p.get('rc2_act', False) and p.get('rc2_width', 0) > 0:
                    w2 = float(p.get('rc2_width', 6.0))
                    for cp in rc2_pts:
                        if len(cp) >= 3:
                            scene_rib_data.append((t_rib / 2.0 - w2 / 2.0, w2, cp, [], 'Rib_Cap'))

            # 2. 後縁バルサ (TE Balsa) - リブ両面にサンドイッチ配置
            if p.get('export_te_balsa', True) and p.get('te_balsa_act', False) and not is_carbon:
                te_balsa_pts = getattr(res, 'te_balsa_pts', None)
                if te_balsa_pts is not None and len(te_balsa_pts) >= 3:
                    b_thick = float(p.get('te_balsa_thick', 1.0))
                    bh_list = [h for h in (getattr(res, 'te_balsa_holes', None) or []) if len(h) >= 3]
                    scene_rib_data.append((-b_thick, b_thick, te_balsa_pts, bh_list, 'TE_Balsa'))
                    scene_rib_data.append((t_rib, b_thick, te_balsa_pts, bh_list, 'TE_Balsa'))

            # 3. 隣接カーボンリブ (Carbon Ribs: ルート/翼端で外側/内側に積層)
            if not is_carbon and p.get('export_carbon_ribs', True):
                y_pos_list = p.get('y_positions', [])
                is_root_rib = (idx == 0)
                is_tip_rib = (len(y_pos_list) > 0 and idx == len(y_pos_list) - 1)
                cr_out = (is_root_rib and getattr(self, 'cr_root_out_act', PyVar(False)).get()) or (is_tip_rib and getattr(self, 'cr_tip_out_act', PyVar(False)).get())
                cr_in = (is_root_rib and getattr(self, 'cr_root_in_act', PyVar(False)).get()) or (is_tip_rib and getattr(self, 'cr_tip_in_act', PyVar(False)).get())

                c_thick = float(p.get('cr_thick', 0.3))
                if cr_out:
                    res_cr = self.engine.generate_rib_at_y(p, y_local, idx, c_thick, is_carbon=True, te_cut_override=p.get('te_cut', 0.0))
                    pts_cr = res_cr.final_rib_mod if len(res_cr.final_rib_mod) > 0 else res_cr.final_rib_orig
                    if pts_cr is not None and len(pts_cr) >= 3:
                        h_cr = [h for h in [res_cr.hole_m, res_cr.hole_r, res_cr.hole_f, res_cr.hole_b1, res_cr.hole_b2] + (res_cr.final_truss_holes or []) + (res_cr.diag_poly_pts_list or []) if h is not None and len(h) >= 3]
                        scene_rib_data.append((-c_thick, c_thick, pts_cr, h_cr, 'CarbonRibs'))
                if cr_in:
                    res_cr = self.engine.generate_rib_at_y(p, y_local, idx, c_thick, is_carbon=True, te_cut_override=p.get('te_cut', 0.0))
                    pts_cr = res_cr.final_rib_mod if len(res_cr.final_rib_mod) > 0 else res_cr.final_rib_orig
                    if pts_cr is not None and len(pts_cr) >= 3:
                        h_cr = [h for h in [res_cr.hole_m, res_cr.hole_r, res_cr.hole_f, res_cr.hole_b1, res_cr.hole_b2] + (res_cr.final_truss_holes or []) + (res_cr.diag_poly_pts_list or []) if h is not None and len(h) >= 3]
                        scene_rib_data.append((t_rib, c_thick, pts_cr, h_cr, 'CarbonRibs'))

            # スパーパイプ（リブを貫通する円筒）
            other_meshes = {}
            from core.export_3d import Wing3DExporter
            pipe_len = max(80.0, t_rib * 4.0)
            y_pipe_start = t_rib / 2.0 - pipe_len / 2.0
            y_pipe_end = t_rib / 2.0 + pipe_len / 2.0

            spar_dia = p.get('spar_hole_dia', 40.0)
            if res.c_m is not None and spar_dia > 0:
                p_m = [[res.c_m[0], y_pipe_start, res.c_m[1]], [res.c_m[0], y_pipe_end, res.c_m[1]]]
                other_meshes['Main_Spar'] = Wing3DExporter.generate_pipe_mesh(p_m, spar_dia / 2.0, max(0.1, spar_dia / 2.0 - 1.5))

            f_dia = p.get('front_spar_dia', 0.0)
            if res.c_f is not None and f_dia > 0:
                p_f = [[res.c_f[0], y_pipe_start, res.c_f[1]], [res.c_f[0], y_pipe_end, res.c_f[1]]]
                other_meshes['Front_Spar'] = Wing3DExporter.generate_pipe_mesh(p_f, f_dia / 2.0, max(0.1, f_dia / 2.0 - 1.0))

            r_dia = p.get('rear_spar_dia', 0.0)
            if res.c_r is not None and r_dia > 0:
                p_r = [[res.c_r[0], y_pipe_start, res.c_r[1]], [res.c_r[0], y_pipe_end, res.c_r[1]]]
                other_meshes['Rear_Spar'] = Wing3DExporter.generate_pipe_mesh(p_r, r_dia / 2.0, max(0.1, r_dia / 2.0 - 1.0))

            from core.materials import AVAILABLE_MATERIALS, MATERIAL_PBR_PROPERTIES
            def get_mat_props(mat_key, default_rgba=[200, 200, 200, 255]):
                mat_name = p.get(mat_key, '')
                rgba = AVAILABLE_MATERIALS.get(mat_name, default_rgba)
                pbr = MATERIAL_PBR_PROPERTIES.get(mat_name, (0.1, 0.5))
                return (rgba, pbr[0], pbr[1])

            part_colors = {
                'Ribs': get_mat_props('mat_ribs', [135, 206, 235, 255]),
                'Main_Spar': get_mat_props('mat_main_spar', [30, 30, 30, 255]),
                'Front_Spar': get_mat_props('mat_front_spar', [30, 30, 30, 255]),
                'Rear_Spar': get_mat_props('mat_rear_spar', [30, 30, 30, 255]),
                'Rib_Cap': get_mat_props('mat_rib_caps', [30, 30, 30, 255]),
                'TE_Balsa': get_mat_props('mat_te_balsa', [205, 170, 125, 255]),
                'CarbonRibs': get_mat_props('mat_carbon_ribs', [30, 30, 30, 255]),
            }

            single_geoms = Wing3DExporter.build_scene_geoms(scene_rib_data, other_meshes, is_left_wing=False, part_colors=part_colors, params=p)

            # 補助線 (Chord line)
            aux_lines = []
            if res.final_rib_orig is not None and len(res.final_rib_orig) > 0:
                le = res.final_rib_orig[np.argmin(res.final_rib_orig[:, 0])]
                te = res.final_rib_orig[0]
                line_pts = np.array([
                    [le[0], t_rib / 2.0, le[1]],
                    [te[0], t_rib / 2.0, te[1]]
                ])
                aux_lines.append((line_pts, "#71717a", 1.2, Qt.DashDotLine))

            tab_info = " [With Tabs]" if effective_mode == "tabs_supports" else ""
            title = f"{item['label']} - 3D Solid Model (t={t_rib:.1f}mm){tab_info}"
            self.cad_3d_view.set_single_model(single_geoms, title=title, aux_lines=aux_lines)

    def draw_3d_full_wing(self, p=None, force_rebuild=False, fast_mode=False):
        """設計中の翼全体を 3D プレビュー"""
        if p is None:
            p = self._get_builder_params()
        p['fast_mode'] = fast_mode

        # パラメータのキャッシュキー
        cache_key = (
            p.get('wing_span', 0), p.get('joint_length', 0), p.get('rib_thick', 0),
            p.get('spar_pos_root', 0), p.get('spar_pos_tip', 0),
            tuple(p.get('y_positions', [])), p.get('wing_type', 'Right'),
            p.get('te_cut', 0)
        )

        if not force_rebuild and hasattr(self, '_cached_full_wing_geoms') and getattr(self, '_cached_full_wing_key', None) == cache_key:
            scene_geoms = self._cached_full_wing_geoms
            analytics = getattr(self, '_cached_full_wing_analytics', {})
        else:
            builder = Wing3DBuilder(self.engine, p)
            scene_geoms, analytics = builder.build_geometry()
            self._cached_full_wing_geoms = scene_geoms
            self._cached_full_wing_analytics = analytics
            self._cached_full_wing_key = cache_key

        span_len = analytics.get('main_spar_span_mm', p.get('wing_span', 0))
        wing_type = p.get('wing_type', 'Right')
        title = f"Full Wing 3D Assembly ({wing_type} Wing, Span={span_len:.1f}mm)"

        # スパー中心線等の補助線
        aux_lines = []
        if 'Main_Spar' in scene_geoms and hasattr(scene_geoms['Main_Spar'], 'bounds'):
            b = scene_geoms['Main_Spar'].bounds
            y0, y1 = b[0][1], b[1][1]
            spar_axis = np.array([[0.0, y0, 0.0], [0.0, y1, 0.0]])
            aux_lines.append((spar_axis, "#f59e0b", 2.0, Qt.DashLine))

        self.cad_3d_view.set_full_wing_models(scene_geoms, title=title, aux_lines=aux_lines)

    # ==========================================
    # エクスポート & サブウィンドウ連携
    # ==========================================
    def open_fea_window(self):
        if getattr(self, 'is_updating_ui', False):
            return

        try:
            p = self._get_builder_params()
            item_idx = self.current_rib_idx.get()
            item = None
            if hasattr(self, 'preview_items') and isinstance(item_idx, int) and 0 <= item_idx < len(self.preview_items):
                item = self.preview_items[item_idx]

            f1, f2 = p.get('file1', ''), p.get('file2', '')
            if item is not None and f1 and f2 and os.path.exists(f1) and os.path.exists(f2):
                # 3D Full Wing 等でキャッシュが古い場合でも現在選択中のリブを最新設定で再生成
                is_carbon = (item.get('type') == 'carbon')
                idx = int(item.get('idx', 0))
                y_local = float(item.get('y_local', 0.0))
                t_rib = self.safe_float(self.cr_thick) if is_carbon else self.safe_float(self.rib_thick)
                te_cut_val = self.safe_float(self.te_cut)
                if is_carbon:
                    if item.get('loc') == 'root' and item.get('pos') == 'outer' and not self.cr_root_out_te.get():
                        te_cut_val = 0.0
                    if item.get('loc') == 'tip' and item.get('pos') == 'outer' and not self.cr_tip_out_te.get():
                        te_cut_val = 0.0
                res = self.engine.generate_rib_at_y(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val)
                self._cached_single_result = res
                self._cached_single_params = p
                rib_label = item.get('label', f'Rib {idx}')
            elif hasattr(self, '_cached_single_result') and self._cached_single_result is not None:
                res = self._cached_single_result
                p = self._cached_single_params or p
                is_carbon = False
                idx = 0
                y_positions = p.get('y_positions', [0.0])
                y_local = float(y_positions[0]) if y_positions else 0.0
                t_rib = float(p.get('rib_thick', 5.0))
                rib_label = "Selected Rib"
            else:
                QMessageBox.critical(self, "Error", "Please select a rib from the dropdown and ensure it previews correctly.")
                return

            # 当該リブの負担幅 (左右隣接リブ間隔の平均) を算出
            y_positions = p.get('y_positions', [])
            if len(y_positions) >= 2 and 0 <= idx < len(y_positions):
                if idx == 0:
                    rib_spacing = abs(y_positions[1] - y_positions[0])
                elif idx == len(y_positions) - 1:
                    rib_spacing = abs(y_positions[-1] - y_positions[-2])
                else:
                    rib_spacing = 0.5 * (abs(y_positions[idx] - y_positions[idx - 1]) + abs(y_positions[idx + 1] - y_positions[idx]))
            else:
                rib_spacing = self.safe_float(self.rib_interval) or 100.0

            chord_loc, washout_loc, blend_loc = None, 0.0, 0.0
            try:
                chord_loc, _, washout_loc, blend_loc, _, _ = self.engine.get_local_params(p, y_local)
            except Exception:
                pass

            rib_context = {
                'rib_label': rib_label,
                'idx': idx,
                'y_local': y_local,
                'wing_span': float(p.get('wing_span', 1000.0)),
                'chord': float(chord_loc) if chord_loc is not None else None,
                'washout_deg': float(washout_loc),
                'blend_ratio': float(blend_loc),
                'file1': p.get('file1', ''),
                'file2': p.get('file2', ''),
                'rib_thick': float(t_rib),
                'rib_spacing': float(rib_spacing),
                'is_carbon': is_carbon,
                'mat_rib': p.get('mat_carbon_ribs' if is_carbon else 'mat_ribs', 'Styrofoam (Blue)'),
                'mat_plank': p.get('mat_plank', 'Styrofoam (Blue)'),
                'mat_stringer': p.get('mat_stringers', 'Wood (Brown)'),
                'plank_active': bool(p.get('export_plank', True) and res.plank_poly_rot is not None and len(res.plank_poly_rot) >= 3),
                'stringer_active': bool(p.get('export_stringers', True) and res.stringer_pts_list and len(res.stringer_pts_list) > 0),
            }

            from ui.pyside_fea_window import PySideFEAWindow
            dialog = PySideFEAWindow(self, res, p, work_dir=os.path.abspath("."), rib_context=rib_context)
            dialog.exec()
        except Exception as e:
            import traceback
            traceback.print_exc()
            QMessageBox.critical(self, "Error", f"Failed to open FEA: {e}")

    def export_dxf(self):
        f1, f2 = self.file1_path.get(), self.file2_path.get()
        if not f1 or not f2 or not os.path.exists(f1) or not os.path.exists(f2):
            QMessageBox.critical(self, "Error", "Please select valid airfoil files.")
            return
        if not self.y_positions:
            QMessageBox.critical(self, "Error", "No rib positions generated. Check span and interval.")
            return

        dir_path = QFileDialog.getExistingDirectory(self, "Select Output Directory for Wing DXFs")
        if not dir_path:
            return

        try:
            params = self._get_builder_params()
            exporter = WingDXFExporter(self.engine, params)
            exported_count = exporter.export_all_ribs(dir_path)
            QMessageBox.information(self, "Success", f"Exported {exported_count} ribs to:\n{dir_path}")
        except Exception as e:
            QMessageBox.critical(self, "Export Error", str(e))

    def export_obj(self):
        f1, f2 = self.file1_path.get(), self.file2_path.get()
        if not f1 or not f2 or not os.path.exists(f1) or not os.path.exists(f2):
            QMessageBox.critical(self, "Error", "Please select valid files.")
            return
        if not self.y_positions:
            QMessageBox.critical(self, "Error", "No rib positions generated. Check span and interval.")
            return

        filepath, _ = QFileDialog.getSaveFileName(
            self, "Save 3D Model", "", "glTF Binary (*.glb);;Wavefront OBJ (*.obj)"
        )
        if not filepath:
            return
        if not os.path.splitext(filepath)[1]:
            filepath += '.glb'

        try:
            import trimesh
        except ImportError:
            QMessageBox.critical(self, "Error", "trimesh library is required for 3D export.\nPlease run: pip install trimesh")
            return

        try:
            params = self._get_builder_params()
            params['tabs_active'] = False
            builder = Wing3DBuilder(self.engine, params)
            builder.build_and_export(filepath)
            QMessageBox.information(self, "Success", f"Exported 3D Model to:\n{filepath}")
        except Exception as e:
            QMessageBox.critical(self, "Export Error", str(e))

    def export_gcode_all(self):
        f1, f2 = self.file1_path.get(), self.file2_path.get()
        if not f1 or not f2 or not os.path.exists(f1) or not os.path.exists(f2):
            QMessageBox.critical(self, "Error", "Please select valid files.")
            return
        if not self.y_positions:
            QMessageBox.critical(self, "Error", "No rib positions generated. Check span and interval.")
            return

        dir_path = QFileDialog.getExistingDirectory(self, "Select Output Directory for Wing G-Codes")
        if not dir_path:
            return

        try:
            params = self._get_builder_params()
            cam = SpindleCAMEngine()

            exported_count = 0
            all_warnings = []
            selections = params.get('cnc_selections', {})

            # 1. Normal Ribs
            for i, y_local in enumerate(params['y_positions']):
                key = f"rib___{i}"
                if selections and not selections.get(key, True):
                    continue
                res = self.engine.generate_rib_at_y(params, y_local, i, params['rib_thick'])
                gcode_str, warnings = cam.generate_gcode(res, params)
                y_global = y_local + params['joint_length']
                filename = f"Rib_{i:02d}_Y{y_global:.1f}.gcode"
                filepath = os.path.join(dir_path, filename)
                with open(filepath, "w", encoding="utf-8") as f:
                    f.write(gcode_str)
                if warnings:
                    all_warnings.extend([f"Rib {i}: {w}" for w in warnings])
                exported_count += 1

            # 2. Carbon Ribs
            for cconf in params['carbon_rib_configs']:
                if not cconf['act']:
                    continue
                idx = cconf['idx']
                y_local = params['y_positions'][idx]
                key = f"carbon_{cconf['loc']}_{cconf['pos']}_{idx}"
                if selections and not selections.get(key, True):
                    continue

                te_cut_override = params['te_cut'] if cconf['te'] else 0.0
                res = self.engine.generate_rib_at_y(params, y_local, idx, params['cr_thick'], is_carbon=True, te_cut_override=te_cut_override)
                gcode_str, warnings = cam.generate_gcode(res, params)
                y_global = y_local + params['joint_length']
                filename = f"CarbonRib_{cconf['loc'].capitalize()}_{cconf['pos'].capitalize()}_Y{y_global:.1f}.gcode"
                filepath = os.path.join(dir_path, filename)
                with open(filepath, "w", encoding="utf-8") as f:
                    f.write(gcode_str)
                if warnings:
                    all_warnings.extend([f"CarbonRib {cconf['loc']}_{cconf['pos']}: {w}" for w in warnings])
                exported_count += 1

            # 3. Jigs
            jig_str = params.get('jig_y_positions', '')
            if jig_str:
                joint = float(params.get('joint_length', 0.0))
                jigs = [float(v.strip()) for v in str(jig_str).split(',') if v.strip()]
                for j_idx, jy in enumerate(jigs):
                    key = f"jig_{j_idx}"
                    if selections and not selections.get(key, True):
                        continue
                    res_jig = self.engine.generate_jig_at_y(params, jy, return_full=True)
                    if not res_jig or not res_jig.get('jig_pts'):
                        continue
                    gcode_str, warnings = cam.generate_jig_gcode(res_jig['jig_pts'], res_jig['c_m'], params)
                    y_global = jy + joint
                    filename = f"Jig_{j_idx:02d}_Y{y_global:.1f}.gcode"
                    filepath = os.path.join(dir_path, filename)
                    with open(filepath, "w", encoding="utf-8") as f:
                        f.write(gcode_str)
                    if warnings:
                        all_warnings.extend([f"Jig {j_idx}: {w}" for w in warnings])
                    exported_count += 1

            # 4. TE Balsa
            if params.get('te_balsa_act', False):
                root_cr = (
                    self.cr_root_in_act.get() or self.cr_root_out_act.get() or
                    any(c.get('loc') == 'root' and c.get('act') for c in params.get('carbon_rib_configs', []))
                )
                tip_cr = (
                    self.cr_tip_in_act.get() or self.cr_tip_out_act.get() or
                    any(c.get('loc') == 'tip' and c.get('act') for c in params.get('carbon_rib_configs', []))
                )

                for i, y_local in enumerate(params['y_positions']):
                    key = f"te_balsa_{i}"
                    if selections and not selections.get(key, True):
                        continue
                    is_root = (i == 0)
                    is_tip = (i == len(params['y_positions']) - 1)
                    if (is_root and root_cr) or (is_tip and tip_cr):
                        continue
                    res = self.engine.generate_rib_at_y(params, y_local, i, params['rib_thick'])
                    te_balsa_pts = getattr(res, 'te_balsa_pts', None)
                    if te_balsa_pts is None or len(te_balsa_pts) < 3:
                        continue
                    te_balsa_holes = getattr(res, 'te_balsa_holes', None) or []
                    gcode_str, warnings = cam.generate_te_balsa_gcode(te_balsa_pts, te_balsa_holes, params)
                    y_global = y_local + params['joint_length']
                    filename = f"TE_Balsa_{i:02d}_Y{y_global:.1f}.gcode"
                    filepath = os.path.join(dir_path, filename)
                    with open(filepath, "w", encoding="utf-8") as f:
                        f.write(gcode_str)
                    if warnings:
                        all_warnings.extend([f"TE Balsa {i}: {w}" for w in warnings])
                    exported_count += 1

            if all_warnings:
                msg = f"Exported {exported_count} G-code files with warnings:\n\n" + "\n".join(all_warnings[:20])
                if len(all_warnings) > 20:
                    msg += f"\n... and {len(all_warnings) - 20} more warnings."
                QMessageBox.warning(self, "Export Warning", msg)
            else:
                QMessageBox.information(self, "Success", f"Exported {exported_count} G-code files to:\n{dir_path}")
        except Exception as e:
            import traceback
            traceback.print_exc()
            QMessageBox.critical(self, "Export Error", str(e))

    def open_in_foam_cam_pyside(self):
        """PySide6版 Foam CAM を別プロセスとして起動"""
        idx_start = self.combo_foam_start.currentIndex()
        idx_end = self.combo_foam_end.currentIndex()
        if idx_start < 0 or idx_end < 0:
            QMessageBox.critical(self, "Error", "Please select valid start and end ribs.")
            return
        if not self.file1_path.get() or not self.file2_path.get():
            QMessageBox.critical(self, "Error", "Please load Airfoil profiles first.")
            return

        target = self.foam_target.get()

        def get_poly(idx):
            y_local = self.y_positions[idx]
            t_rib = self.safe_float(self.rib_thick)
            p = self._get_builder_params()
            p['fast_mode'] = True
            res = self.engine.generate_rib_at_y(p, y_local, idx, t_rib)
            poly = res.plank_poly_rot if target == "Plank" else res.te_part_coords
            return poly, res.c_m

        try:
            poly1, c_m1 = get_poly(idx_start)
            poly2, c_m2 = get_poly(idx_end)
            if len(poly1) == 0 or len(poly2) == 0:
                QMessageBox.critical(self, "Error", f"Could not extract {target} polygon. Ensure its settings (Thickness/TE Cut) are configured.")
                return

            if idx_start <= idx_end:
                poly_root, c_m_root, poly_tip, c_m_tip = poly1, c_m1, poly2, c_m2
            else:
                poly_root, c_m_root, poly_tip, c_m_tip = poly2, c_m2, poly1, c_m1
                idx_start, idx_end = idx_end, idx_start

            temp_root = os.path.abspath(f"temp_foam_{target.replace(' ', '')}_Root.dxf")
            temp_tip = os.path.abspath(f"temp_foam_{target.replace(' ', '')}_Tip.dxf")

            self.engine.export_single_poly_dxf(temp_root, poly_root, c_m_root)
            self.engine.export_single_poly_dxf(temp_tip, poly_tip, c_m_tip)

            temp_center = None
            use_simplify_te = False
            if target == "TE Part":
                use_simplify_te = getattr(self, 'foam_simplify_te', PyVar(True)).get()
                y_center = (self.y_positions[idx_start] + self.y_positions[idx_end]) / 2.0
                closest_idx = int(np.argmin([abs(y - y_center) for y in self.y_positions]))
                t_rib = self.safe_float(self.rib_thick)
                p = self._get_builder_params()
                p['fast_mode'] = True
                res_center = self.engine.generate_rib_at_y(p, y_center, closest_idx, t_rib)
                poly_center = res_center.te_part_coords
                c_m_center = res_center.c_m
                if len(poly_center) > 0:
                    temp_center = os.path.abspath(f"temp_foam_{target.replace(' ', '')}_Center.dxf")
                    self.engine.export_single_poly_dxf(temp_center, poly_center, c_m_center)

            calc_width = abs(self.y_positions[idx_end] - self.y_positions[idx_start])
            if calc_width < 1.0:
                calc_width = 910.0

            t_thick = self.safe_float(self.plank_thick) if target == "Plank" else self.safe_float(self.rib_thick)
            use_custom_plank = getattr(self, 'foam_custom_plank_path', PyVar(True)).get() if target == "Plank" else False

            root_f = temp_center if (use_simplify_te and temp_center) else temp_root
            tip_f = temp_center if (use_simplify_te and temp_center) else temp_tip

            cfg = {
                'root_file': root_f, 'tip_file': tip_f, 'block_width': calc_width,
                'wing_type': self.wing_type.get(), 'target_type': target, 'target_thickness': t_thick,
                'cut_kerf': self.safe_float(self.foam_cut_kerf, 1.5),
                'wire_dist': self.safe_float(self.foam_wire_dist, 1000.0),
                'offset_x': self.safe_float(self.foam_offset_x, 0.0),
                'offset_y': self.safe_float(self.foam_offset_y, 0.0),
                'entry_x': self.safe_float(self.foam_entry_x, 0.0),
                'entry_y': self.safe_float(self.foam_entry_y, 0.0),
                'feedrate': self.safe_float(self.foam_feedrate, 100.0),
                'custom_plank_path': use_custom_plank,
                'simplify_te': use_simplify_te,
                'center_file': temp_center,
                'orig_root_file': temp_root,
                'orig_tip_file': temp_tip
            }

            tmp = tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False, encoding='utf-8')
            json.dump(cfg, tmp, ensure_ascii=False)
            tmp.close()

            subprocess.Popen([sys.executable, "-m", "ui.pyside_foam_mode", tmp.name])
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to launch PySide6 Foam CAM:\n{e}")

    def open_in_foam_cam(self):
        """Tkinter旧版 Foam CAM を起動 (別プロセス)"""
        idx_start = self.combo_foam_start.currentIndex()
        idx_end = self.combo_foam_end.currentIndex()
        if idx_start < 0 or idx_end < 0:
            QMessageBox.critical(self, "Error", "Please select valid start and end ribs.")
            return

        cmd = [sys.executable, "-c", f"""
import tkinter as tk
from ui.batch_mode import RibGeneratorGUI_Batch
root = tk.Tk()
app = RibGeneratorGUI_Batch(root)
app.combo_foam_start.current({idx_start})
app.combo_foam_end.current({idx_end})
app.open_in_foam_cam()
"""]
        subprocess.Popen(cmd)

    def open_weight_window_pyside(self):
        """PySide6版の重量計算ウインドウを起動"""
        try:
            params = self._get_builder_params()
            tmp = tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False, encoding='utf-8')
            json.dump(params, tmp, ensure_ascii=False)
            tmp.close()
            subprocess.Popen([sys.executable, "-m", "ui.pyside_weight_window", tmp.name])
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to launch PySide6 Weight Window:\n{e}")

    def open_weight_window(self):
        """Tkinter版の重量計算ウインドウを起動"""
        try:
            params = self._get_builder_params()
            tmp = tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False, encoding='utf-8')
            json.dump(params, tmp, ensure_ascii=False)
            tmp.close()
            cmd = [sys.executable, "-c", f"""
import tkinter as tk, json
from ui.weight_window import WeightWindow
from core.engine import RibGeneratorEngine
root = tk.Tk()
with open('{tmp.name}') as f: params = json.load(f)
WeightWindow(root, RibGeneratorEngine(), params)
root.mainloop()
"""]
            subprocess.Popen(cmd)
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to launch Tkinter Weight Window:\n{e}")

    def return_to_launcher(self):
        self.close()
        base_dir = os.path.dirname(os.path.dirname(__file__))
        cmd = [sys.executable, os.path.join(base_dir, "main.py")]
        subprocess.Popen(cmd)


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    win = PySideBatchWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
