#!/usr/bin/env python3
"""
PySide6 (Qt6) による翼全体リブ一括設計 (Batch Wing Mode)
リブ外形スケーリング、肉抜き孔、組立治具タブ、ストリンガー欠き取り、
スパー貫通孔の一括自動生成、2D高精度CADプレビュー、DXF / G-code / GLBエクスポート対応
"""

import os
import re
import sys
import json
import atexit
import shutil
import logging
import subprocess
import tempfile
import numpy as np

try:
    from PySide6.QtCore import Qt, QObject, Signal, QTimer, QPointF, QPoint, QEvent
    from PySide6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
        QGridLayout, QFormLayout, QTabWidget, QScrollArea, QGroupBox,
        QLabel, QLineEdit, QCheckBox, QRadioButton, QComboBox, QPushButton,
        QSplitter, QFileDialog, QMessageBox, QFrame, QSizePolicy,
        QStackedWidget, QColorDialog, QMenu
    )
    from PySide6.QtGui import QFont, QColor
    from ui.rib_cad_2d_widget import RibCAD2DWidget
    from ui.rib_cad_3d_widget import RibCAD3DWidget
    from ui.theme import (
        apply_app_theme,
        create_theme_toggle_button,
        get_app_icon,
        set_button_cta,
        set_widget_role,
    )
    PYSIDE6_AVAILABLE = True
except ImportError:
    PYSIDE6_AVAILABLE = False

from core.engine import RibGeneratorEngine, RibParameters, RibGenerationResult
from core.export_3d import Wing3DBuilder
from core.export_dxf import WingDXFExporter
from core.cam_engine import SpindleCAMEngine
from ui.param_spec import (
    BATCH_PARAMS,
    JIG_DEFAULT_CONFIG_KEYS,
    load_default_params,
    save_default_params,
    get_default_config_path,
    refresh_param_defaults
)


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
                val_str = str(self._value)
                idx = widget.findText(val_str)
                if idx < 0 and val_str != "":
                    # Keep preset/legacy option selectable instead of silently falling back to index 0
                    widget.addItem(val_str)
                    idx = widget.findText(val_str)
                if idx >= 0:
                    widget.setCurrentIndex(idx)
                elif widget.isEditable():
                    widget.setEditText(val_str)
                elif val_str == "":
                    widget.setCurrentIndex(-1)
            else:
                widget.setCurrentIndex(-1)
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
                text = self._widget.text()
                if self._type is int:
                    try:
                        return int(text)
                    except (ValueError, TypeError):
                        return text
                return text
            elif isinstance(self._widget, QCheckBox):
                return self._widget.isChecked()
            elif isinstance(self._widget, QComboBox):
                return self._widget.currentText()
        if self._type == bool:
            return self._value in [True, "True", "true", 1, "1"] if isinstance(self._value, (str, int, bool)) else bool(self._value)
        if self._type is int and not isinstance(self._value, int):
            try:
                return int(self._value)
            except (ValueError, TypeError):
                return self._value
        return self._value if self._value is not None else ""

    def set(self, val):
        if self._type is int and val is not None:
            try:
                val = int(val)
            except (ValueError, TypeError):
                pass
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
                    val_str = str(val) if val is not None else ""
                    idx = self._widget.findText(val_str)
                    if idx < 0 and val_str != "":
                        self._widget.addItem(val_str)
                        idx = self._widget.findText(val_str)
                    if idx >= 0:
                        self._widget.setCurrentIndex(idx)
                    elif self._widget.isEditable():
                        self._widget.setEditText(val_str)
                    elif val_str == "":
                        self._widget.setCurrentIndex(-1)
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
    def __init__(self, obj, param_spec, defaults=None):
        self.obj = obj
        self.spec = param_spec
        self.vars = {}

        if defaults is None:
            defaults = load_default_params()
        has_defaults = bool(defaults)

        for p in self.spec:
            vtype = p['type']
            widget = p.get('widget', 'entry')
            pid = p['id']

            if has_defaults and pid in defaults:
                def_val = defaults[pid]
            elif has_defaults and 'default' in p:
                def_val = p['default']
            else:
                def_val = False if (vtype == 'bool' or widget == 'checkbutton') else ""

            if vtype == 'bool':
                var = PyVar(bool(def_val) if (def_val is not None and def_val != "") else False, bool)
            elif vtype == 'int':
                var = PyVar(int(def_val) if (def_val is not None and def_val != "") else "", int)
            elif vtype == 'float':
                var = PyVar(str(def_val) if (def_val is not None and def_val != "") else "", float)
            else:
                var = PyVar(str(def_val).strip("'\"") if (def_val is not None and def_val != "") else "", str)
            self.vars[pid] = var
            setattr(obj, pid, var)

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
                btn.setProperty("compact", "true")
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


class _JigDefaultGuardFilter(QObject):
    """初期値ファイル専管のジグ共通寸法入力欄に対する誤編集防止イベントフィルタ"""

    _NAV_KEYS = {
        Qt.Key_Tab, Qt.Key_Backtab, Qt.Key_Shift, Qt.Key_Control,
        Qt.Key_Alt, Qt.Key_Meta, Qt.Key_Escape,
        Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down,
        Qt.Key_Home, Qt.Key_End, Qt.Key_PageUp, Qt.Key_PageDown,
    }

    def __init__(self, owner, parent=None):
        super().__init__(parent)
        self._owner = owner

    def eventFilter(self, obj, event):
        if getattr(self._owner, '_jig_defaults_unlocked', False):
            return False
        etype = event.type()
        if etype == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            QTimer.singleShot(0, lambda w=obj: self._owner._prompt_unlock_jig_defaults(target_widget=w))
            return True
        if etype == QEvent.KeyPress:
            if event.key() in self._NAV_KEYS:
                return False
            if (event.modifiers() & Qt.ControlModifier) and event.key() == Qt.Key_C:
                return False
            QTimer.singleShot(0, lambda w=obj: self._owner._prompt_unlock_jig_defaults(target_widget=w))
            return True
        return False


# ==========================================
# メインウィンドウ: PySideBatchWindow
# ==========================================
class PySideBatchWindow(QMainWindow):
    """PySide6版 翼全体リブ設計ウィンドウ (Batch Wing Mode)"""

    SPAR_COORD_PAIRS = [
        ('front_spar_dx', 'front_spar_dy'),
        ('front_spar2_dx', 'front_spar2_dy'),
        ('rear_spar_dx_root', 'rear_spar_dy_root'),
        ('rear_spar_dx_tip', 'rear_spar_dy_tip'),
        ('root_bolt1_dx', 'root_bolt1_dy'),
        ('root_bolt2_dx', 'root_bolt2_dy'),
        ('tip_bolt1_dx', 'tip_bolt1_dy'),
        ('tip_bolt2_dx', 'tip_bolt2_dy'),
    ]
    SPAR_COORD_KEYS = {k for pair in SPAR_COORD_PAIRS for k in pair}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("WingGenerator - Batch Wing Mode (PySide6 CAD)")
        self.setWindowIcon(get_app_icon())
        self.resize(1450, 920)
        self.setMinimumSize(1200, 750)

        self.engine = RibGeneratorEngine()

        # 初期値設定ファイルから初期値を読み込み (存在しない場合は empty)
        defaults = load_default_params()
        has_defaults = bool(defaults)

        self.init_cam_variables(defaults=defaults)

        # パラメータマネージャの初期化
        self.pm = PySideParameterManager(self, BATCH_PARAMS, defaults=defaults)
        self.ui_builder = PySideUIBuilder(self.pm, file_browse_callback=self.browse_file)

        # ストリンガー変数
        self.str_vars = {}
        for name in ["A", "B", "C", "D", "E"]:
            if has_defaults:
                def_act = bool(defaults.get(f'str_{name}_active', name in ["A", "B"]))
                def_pos = str(defaults.get(f'str_{name}_pos', "-15.0" if name == "A" else ("60.0" if name == "B" else "")))
                def_w = str(defaults.get(f'str_{name}_w', "5.0"))
                def_d = str(defaults.get(f'str_{name}_d', "4.0"))
                def_cap_t = str(defaults.get(f'str_{name}_cap_t', "0.0"))
                def_cap_w = str(defaults.get(f'str_{name}_cap_w', ""))
                def_plank_int = bool(defaults.get(f'str_{name}_plank_int', False))
                def_use_dxf = bool(defaults.get(f'str_{name}_use_dxf', False))
                def_dxf = str(defaults.get(f'str_{name}_dxf', ""))
            else:
                def_act = False
                def_pos = ""
                def_w = ""
                def_d = ""
                def_cap_t = "0.0"
                def_cap_w = ""
                def_plank_int = False
                def_use_dxf = False
                def_dxf = ""

            self.str_vars[name] = {
                'active': PyVar(def_act, bool),
                'plank_int': PyVar(def_plank_int, bool),
                'pos': PyVar(def_pos, str),
                'w': PyVar(def_w, str),
                'd': PyVar(def_d, str),
                'cap_t': PyVar(def_cap_t, str),
                'cap_w': PyVar(def_cap_w, str),
                'use_dxf': PyVar(def_use_dxf, bool),
                'dxf': PyVar(def_dxf, str)
            }

        # 局所ストリンガー変数 (スパン範囲指定 × 6)
        self.local_str_vars = {}
        for idx in range(1, 7):
            key_i = str(idx)
            if has_defaults:
                def_act = bool(defaults.get(f'lstr_{idx}_active', False))
                def_pos = str(defaults.get(f'lstr_{idx}_pos', ""))
                def_w = str(defaults.get(f'lstr_{idx}_w', "5.0"))
                def_d = str(defaults.get(f'lstr_{idx}_d', "4.0"))
                def_cap_t = str(defaults.get(f'lstr_{idx}_cap_t', "0.0"))
                def_cap_w = str(defaults.get(f'lstr_{idx}_cap_w', ""))
                def_ys = str(defaults.get(f'lstr_{idx}_y_start', ""))
                def_ye = str(defaults.get(f'lstr_{idx}_y_end', ""))
                def_plank_int = bool(defaults.get(f'lstr_{idx}_plank_int', False))
                def_use_dxf = bool(defaults.get(f'lstr_{idx}_use_dxf', False))
                def_dxf = str(defaults.get(f'lstr_{idx}_dxf', ""))
            else:
                def_act = False
                def_pos = ""
                def_w = "5.0"
                def_d = "4.0"
                def_cap_t = "0.0"
                def_cap_w = ""
                def_ys = ""
                def_ye = ""
                def_plank_int = False
                def_use_dxf = False
                def_dxf = ""

            self.local_str_vars[key_i] = {
                'active': PyVar(def_act, bool),
                'plank_int': PyVar(def_plank_int, bool),
                'pos': PyVar(def_pos, str),
                'w': PyVar(def_w, str),
                'd': PyVar(def_d, str),
                'cap_t': PyVar(def_cap_t, str),
                'cap_w': PyVar(def_cap_w, str),
                'y_start': PyVar(def_ys, str),
                'y_end': PyVar(def_ye, str),
                'use_dxf': PyVar(def_use_dxf, bool),
                'dxf': PyVar(def_dxf, str)
            }

        # プランク段付き変数（コード方向）
        self.plank_stepped_act = PyVar(bool(defaults.get('plank_stepped_act', True if has_defaults else False)), bool)
        self.plank_zone_vars = {}
        default_zones = [
            ('A', True, "立体切り出し", "-10.0", "20.0", "3.0", False),
            ('B', True, "立体切り出し", "20.0", "40.0", "2.0", False),
            ('C', True, "立体切り出し", "40.0", "65.0", "1.5", False),
            ('D', False, "立体切り出し", "0.0", "0.0", "1.0", False),
            ('E', False, "立体切り出し", "0.0", "0.0", "1.0", False),
        ] if has_defaults else [
            ('A', False, "", "", "", "", False),
            ('B', False, "", "", "", "", False),
            ('C', False, "", "", "", "", False),
            ('D', False, "", "", "", "", False),
            ('E', False, "", "", "", "", False),
        ]
        for name, is_act, z_type, s_val, e_val, t_val, l_val in default_zones:
            self.plank_zone_vars[name] = {
                'act': PyVar(bool(defaults.get(f'plank_zone_{name}_act', is_act)), bool),
                'type': PyVar(str(defaults.get(f'plank_zone_{name}_type', z_type)), str),
                'start': PyVar(str(defaults.get(f'plank_zone_{name}_start', s_val)), str),
                'end': PyVar(str(defaults.get(f'plank_zone_{name}_end', e_val)), str),
                'thick': PyVar(str(defaults.get(f'plank_zone_{name}_thick', t_val)), str),
                'linear': PyVar(bool(defaults.get(f'plank_zone_{name}_linear', l_val)), bool)
            }

        # 内部状態
        self.y_positions = []
        self.truss_angles_dict = {}
        self.current_rib_idx = PyVar(0, int)
        self.local_truss_angle = PyVar(str(defaults.get('local_truss_angle', "60.0" if has_defaults else "")), str)
        self.last_warnings = []
        self.is_updating_ui = False
        self._spar_coord_mode = 'chord'  # 'chord' (保存基準) or 'grid' (UI変換表示)
        self._spar_coord_syncing = False
        self._spar_chord_values = {}
        self.custom_dxf_entries = []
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
        self._jig_defaults_unlocked = False
        self._jig_unlock_prompt_open = False
        self._jig_default_guard_filter = None
        self._jig_default_edit_widgets = []
        self._spawned_temp_resources = []
        atexit.register(self._cleanup_temp_resources)

        self._apply_dark_theme()
        self.create_widgets()
        self.calculate_y_positions()
        self.current_config_path = None
        self._last_saved_jig_defaults = self._get_jig_defaults_snapshot()
        self._last_saved_snapshot = self._get_config_snapshot()

    def _get_config_snapshot(self):
        try:
            jig_def_set = set(JIG_DEFAULT_CONFIG_KEYS)
            snap = {}
            for k, v in self.get_all_vars().items():
                if k in jig_def_set:
                    continue
                if k in self.SPAR_COORD_KEYS:
                    snap[k] = str(self._get_spar_chord_str(k))
                else:
                    snap[k] = str(v.get())
            snap['__custom_dxf_parts__'] = json.dumps(self.get_custom_dxf_parts_data(), ensure_ascii=False, sort_keys=True)
            return snap
        except Exception:
            return {}

    @staticmethod
    def _normalize_jig_default_val(val):
        s = str(val).strip() if val is not None else ""
        if not s:
            return ""
        try:
            f = float(s)
            return f"{f:.6f}"
        except (ValueError, TypeError):
            return s

    def _get_jig_defaults_snapshot(self):
        snap = {}
        if not hasattr(self, 'pm'):
            return snap
        for k in JIG_DEFAULT_CONFIG_KEYS:
            if k in self.pm.vars:
                snap[k] = self._normalize_jig_default_val(self.pm.vars[k].get())
        return snap

    def _has_unsaved_jig_defaults(self):
        if not hasattr(self, '_last_saved_jig_defaults') or self._last_saved_jig_defaults is None:
            return False
        return self._get_jig_defaults_snapshot() != self._last_saved_jig_defaults

    # --- スパー・ボルト座標基準 (コード線基準 <-> グリッド基準) ---
    @staticmethod
    def _fmt_spar_coord(val: float) -> str:
        if abs(val) < 1e-6:
            return "0"
        s = f"{val:.3f}".rstrip("0").rstrip(".")
        return "0" if s in ("-0", "") else s

    @staticmethod
    def _chord_to_grid_xy(dx: float, dy: float, base_aoa_deg: float):
        th = np.radians(-base_aoa_deg)
        c, s = np.cos(th), np.sin(th)
        return (dx * c - dy * s, dx * s + dy * c)

    @staticmethod
    def _grid_to_chord_xy(gx: float, gy: float, base_aoa_deg: float):
        th = np.radians(base_aoa_deg)
        c, s = np.cos(th), np.sin(th)
        return (gx * c - gy * s, gx * s + gy * c)

    def _get_spar_chord_str(self, key: str) -> str:
        if key in self._spar_chord_values:
            return self._spar_chord_values[key]
        if hasattr(self, 'pm') and key in self.pm.vars:
            return str(self.pm.vars[key].get())
        return ""

    def _sync_chord_cache_from_vars(self):
        if not hasattr(self, 'pm'):
            return
        for k in self.SPAR_COORD_KEYS:
            if k in self.pm.vars:
                self._spar_chord_values[k] = str(self.pm.vars[k].get())

    def _refresh_spar_widgets_from_chord_cache(self):
        if not hasattr(self, 'pm') or self._spar_coord_syncing:
            return
        self._spar_coord_syncing = True
        prev_updating = self.is_updating_ui
        self.is_updating_ui = True
        try:
            aoa = self.safe_float(getattr(self, 'base_aoa', 0.0), 0.0)
            for kx, ky in self.SPAR_COORD_PAIRS:
                if kx not in self.pm.vars or ky not in self.pm.vars:
                    continue
                sx = self._spar_chord_values.get(kx, "")
                sy = self._spar_chord_values.get(ky, "")
                if self._spar_coord_mode == 'chord':
                    self.pm.vars[kx].set(sx)
                    self.pm.vars[ky].set(sy)
                else:
                    sx_t, sy_t = str(sx).strip(), str(sy).strip()
                    if sx_t == "" and sy_t == "":
                        self.pm.vars[kx].set("")
                        self.pm.vars[ky].set("")
                    else:
                        try:
                            cx = float(sx_t) if sx_t else 0.0
                            cy = float(sy_t) if sy_t else 0.0
                            gx, gy = self._chord_to_grid_xy(cx, cy, aoa)
                            self.pm.vars[kx].set(self._fmt_spar_coord(gx))
                            self.pm.vars[ky].set(self._fmt_spar_coord(gy))
                        except ValueError:
                            self.pm.vars[kx].set(sx)
                            self.pm.vars[ky].set(sy)

            # 外部 DXF パーツの X, Y も同時に座標変換して表示更新
            for entry in getattr(self, 'custom_dxf_entries', []):
                sx = entry.get('_chord_x', str(entry['x'].get()))
                sy = entry.get('_chord_y', str(entry['y'].get()))
                if self._spar_coord_mode == 'chord':
                    entry['x'].set(sx)
                    entry['y'].set(sy)
                else:
                    sx_t, sy_t = str(sx).strip(), str(sy).strip()
                    if sx_t == "" and sy_t == "":
                        entry['x'].set("")
                        entry['y'].set("")
                    else:
                        try:
                            cx = float(sx_t) if sx_t else 0.0
                            cy = float(sy_t) if sy_t else 0.0
                            gx, gy = self._chord_to_grid_xy(cx, cy, aoa)
                            entry['x'].set(self._fmt_spar_coord(gx))
                            entry['y'].set(self._fmt_spar_coord(gy))
                        except ValueError:
                            entry['x'].set(sx)
                            entry['y'].set(sy)
        finally:
            self.is_updating_ui = prev_updating
            self._spar_coord_syncing = False

    def _on_custom_dxf_xy_edited(self, entry):
        if self._spar_coord_syncing or self.is_updating_ui:
            return
        sx = str(entry['x'].get()).strip()
        sy = str(entry['y'].get()).strip()
        if self._spar_coord_mode == 'chord':
            entry['_chord_x'] = sx
            entry['_chord_y'] = sy
            return
        if sx == "" and sy == "":
            entry['_chord_x'] = ""
            entry['_chord_y'] = ""
        else:
            try:
                gx = float(sx) if sx else 0.0
                gy = float(sy) if sy else 0.0
                aoa = self.safe_float(getattr(self, 'base_aoa', 0.0), 0.0)
                cx, cy = self._grid_to_chord_xy(gx, gy, aoa)
                entry['_chord_x'] = self._fmt_spar_coord(cx)
                entry['_chord_y'] = self._fmt_spar_coord(cy)
            except ValueError:
                pass

    def _on_spar_coord_var_edited(self, edited_key: str):
        if self._spar_coord_syncing or self.is_updating_ui or not hasattr(self, 'pm'):
            return
        if self._spar_coord_mode == 'chord':
            if edited_key in self.pm.vars:
                self._spar_chord_values[edited_key] = str(self.pm.vars[edited_key].get())
            return

        # グリッド基準で編集された値をコード線基準に逆変換してキャッシュへ反映
        for kx, ky in self.SPAR_COORD_PAIRS:
            if edited_key in (kx, ky):
                sx = str(self.pm.vars[kx].get()).strip() if kx in self.pm.vars else ""
                sy = str(self.pm.vars[ky].get()).strip() if ky in self.pm.vars else ""
                if sx == "" and sy == "":
                    self._spar_chord_values[kx] = ""
                    self._spar_chord_values[ky] = ""
                else:
                    try:
                        gx = float(sx) if sx else 0.0
                        gy = float(sy) if sy else 0.0
                        aoa = self.safe_float(getattr(self, 'base_aoa', 0.0), 0.0)
                        cx, cy = self._grid_to_chord_xy(gx, gy, aoa)
                        self._spar_chord_values[kx] = self._fmt_spar_coord(cx)
                        self._spar_chord_values[ky] = self._fmt_spar_coord(cy)
                    except ValueError:
                        pass
                break

    def _on_base_aoa_changed_for_spar_coords(self):
        if self._spar_coord_syncing or self.is_updating_ui:
            return
        if self._spar_coord_mode == 'grid':
            self._refresh_spar_widgets_from_chord_cache()
            if hasattr(self, '_lbl_spar_coord_info'):
                aoa = self.safe_float(getattr(self, 'base_aoa', 0.0), 0.0)
                self._lbl_spar_coord_info.setText(
                    f"現在: グリッド基準（画面水平X・垂直Y / 迎角 {aoa:g}° で座標変換中）\n"
                    "※ 保存時は自動的にコード線基準へ変換されます。迎角変更時は桁も追従します。"
                )

    def _on_spar_coord_mode_changed(self, mode: str):
        if mode not in ('chord', 'grid') or mode == self._spar_coord_mode:
            return
        self._spar_coord_mode = mode
        self._refresh_spar_widgets_from_chord_cache()
        if hasattr(self, '_lbl_spar_coord_info'):
            if mode == 'chord':
                self._lbl_spar_coord_info.setText(
                    "現在: コード線基準（+X: 後縁方向, +Y: 翼上面方向）\n"
                    "※ 保存値はコード線基準。ねじり下げ時は翼型のみ回転し、迎角変更時は桁も追従します。"
                )
            else:
                aoa = self.safe_float(getattr(self, 'base_aoa', 0.0), 0.0)
                self._lbl_spar_coord_info.setText(
                    f"現在: グリッド基準（画面水平X・垂直Y / 迎角 {aoa:g}° で座標変換中）\n"
                    "※ 保存時は自動的にコード線基準へ変換されます。迎角変更時は桁も追従します。"
                )

    def _build_spar_coord_frame_ui(self, parent_tab_widget):
        grp = QGroupBox("座標基準 (F/Rスパ・ボルト穴・外部パーツ)")
        lay = QVBoxLayout(grp)
        lay.setContentsMargins(8, 10, 8, 8)
        lay.setSpacing(4)

        row = QHBoxLayout()
        row.setSpacing(12)
        self.rb_spar_chord = QRadioButton("コード線基準 (保存値)")
        self.rb_spar_grid = QRadioButton("グリッド基準 (画面XY)")
        self.rb_spar_chord.setToolTip("主桁中心を原点とし、基準コード線（取り付け迎角に沿った軸）で座標を指定・表示します。")
        self.rb_spar_grid.setToolTip("主桁中心を原点とし、画面グリッドの水平X・垂直Yで座標を指定・表示します（保存時はコード線基準に変換）。")
        self.rb_spar_chord.setChecked(True)
        self.rb_spar_chord.toggled.connect(lambda checked: self._on_spar_coord_mode_changed('chord') if checked else None)
        self.rb_spar_grid.toggled.connect(lambda checked: self._on_spar_coord_mode_changed('grid') if checked else None)
        row.addWidget(self.rb_spar_chord)
        row.addWidget(self.rb_spar_grid)
        row.addStretch(1)
        lay.addLayout(row)

        self._lbl_spar_coord_info = QLabel(
            "現在: コード線基準（+X: 後縁方向, +Y: 翼上面方向）\n"
            "※ 保存値はコード線基準。ねじり下げ時は翼型のみ回転し、迎角変更時は桁・外部パーツも追従します。"
        )
        self._lbl_spar_coord_info.setWordWrap(True)
        self._lbl_spar_coord_info.setStyleSheet("font-size: 11px; color: #94a3b8;")
        lay.addWidget(self._lbl_spar_coord_info)

        parent_tab_widget.layout().insertWidget(0, grp)

    def is_config_modified(self):
        if not hasattr(self, '_last_saved_snapshot') or self._last_saved_snapshot is None:
            return False
        return self._get_config_snapshot() != self._last_saved_snapshot

    def _cleanup_temp_resources(self):
        remaining = []
        for proc, target_path in getattr(self, '_spawned_temp_resources', []):
            still_running = (proc is not None and proc.poll() is None)
            if still_running:
                remaining.append((proc, target_path))
                continue
            if not target_path:
                continue
            try:
                if os.path.isdir(target_path):
                    shutil.rmtree(target_path, ignore_errors=True)
                elif os.path.exists(target_path):
                    os.remove(target_path)
            except OSError:
                pass
        self._spawned_temp_resources = remaining

    def closeEvent(self, event):
        if self._has_unsaved_jig_defaults():
            msg_jig = QMessageBox(self)
            msg_jig.setWindowTitle("初期値ファイルの未保存変更（ジグ設定）")
            msg_jig.setText(
                "ジグベース・ジグ足の設定が変更されています。\n"
                "これらの保存先は初期値ファイル (default_params.json) です。\n"
                "閉じる前に初期値ファイルへ保存しますか？"
            )
            msg_jig.setIcon(QMessageBox.Warning)
            btn_j_save = msg_jig.addButton("初期値ファイルに保存", QMessageBox.AcceptRole)
            btn_j_discard = msg_jig.addButton("保存しない", QMessageBox.DestructiveRole)
            btn_j_cancel = msg_jig.addButton("キャンセル", QMessageBox.RejectRole)
            msg_jig.setDefaultButton(btn_j_save)
            msg_jig.exec()

            clicked_j = msg_jig.clickedButton()
            if clicked_j == btn_j_save:
                if not self.save_jig_defaults_to_default_file(show_dialog=False):
                    event.ignore()
                    return
            elif clicked_j == btn_j_cancel:
                event.ignore()
                return

        if self.is_config_modified():
            msg = QMessageBox(self)
            msg.setWindowTitle("未保存の変更")
            msg.setText("設定が変更されています。\n閉じる前に保存しますか？")
            msg.setIcon(QMessageBox.Question)
            btn_save = msg.addButton("保存", QMessageBox.AcceptRole)
            btn_discard = msg.addButton("保存しない", QMessageBox.DestructiveRole)
            btn_cancel = msg.addButton("キャンセル", QMessageBox.RejectRole)
            msg.setDefaultButton(btn_save)
            msg.exec()

            clicked = msg.clickedButton()
            if clicked == btn_save:
                if not self.save_config():
                    event.ignore()
                    return
            elif clicked == btn_cancel:
                event.ignore()
                return
            # btn_discard の場合は保存せずにそのまま閉じる

        self._cleanup_temp_resources()
        super().closeEvent(event)

    def _apply_dark_theme(self):
        """アプリケーション全体の統一テーマ (Dark / Light) を適用"""
        apply_app_theme(widget=self)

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
            for key in ['active', 'plank_int', 'pos', 'w', 'd', 'cap_t', 'cap_w', 'use_dxf', 'dxf']:
                v[f'str_{name}_{key}'] = self.str_vars[name][key]
        for idx in range(1, 7):
            key_i = str(idx)
            for key in ['active', 'plank_int', 'pos', 'w', 'd', 'cap_t', 'cap_w', 'y_start', 'y_end', 'use_dxf', 'dxf']:
                v[f'lstr_{idx}_{key}'] = self.local_str_vars[key_i][key]
        v['plank_stepped_act'] = self.plank_stepped_act
        for name in ["A", "B", "C", "D", "E"]:
            for key in ['act', 'type', 'start', 'end', 'thick', 'linear']:
                v[f'plank_zone_{name}_{key}'] = self.plank_zone_vars[name][key]
        if hasattr(self, 'get_cam_vars'):
            v.update(self.get_cam_vars())
        return v

    def save_config(self, filepath=None, show_dialog=True):
        if show_dialog and self._has_unsaved_jig_defaults():
            msg_j = QMessageBox(self)
            msg_j.setWindowTitle("ジグ共通寸法の保存先")
            msg_j.setIcon(QMessageBox.Warning)
            msg_j.setText(
                "ジグベース・ジグ足の設定が変更されています。\n"
                "これらの保存先は翼設定ファイルではなく初期値ファイル (default_params.json) です。\n\n"
                "初期値ファイルへ保存してから翼設定ファイルを保存しますか？"
            )
            btn_save_both = msg_j.addButton("初期値ファイルにも保存", QMessageBox.AcceptRole)
            btn_wing_only = msg_j.addButton("翼設定のみ保存", QMessageBox.DestructiveRole)
            btn_cancel = msg_j.addButton("キャンセル", QMessageBox.RejectRole)
            msg_j.setDefaultButton(btn_save_both)
            msg_j.exec()
            clicked = msg_j.clickedButton()
            if clicked == btn_cancel:
                return False
            if clicked == btn_save_both:
                if not self.save_jig_defaults_to_default_file(show_dialog=False):
                    return False

        if not filepath:
            if getattr(self, 'current_config_path', None):
                default_cfg = self.current_config_path
            else:
                wname = str(getattr(self, 'wing_name', PyVar('')).get()).strip().replace('/', '_').replace('\\', '_')
                default_cfg = f"{wname}_config.json" if wname else "wing_config.json"
            filepath, _ = QFileDialog.getSaveFileName(
                self, "Save Batch Config", default_cfg, "JSON Files (*.json);;All Files (*)"
            )
        if not filepath:
            return False
        if not os.path.splitext(filepath)[1]:
            filepath += ".json"

        try:
            all_vars = self.get_all_vars()
            jig_default_set = set(JIG_DEFAULT_CONFIG_KEYS)
            structured = {
                "Project Settings": {
                    "Paths": {
                        "file1_path": str(all_vars.get("file1_path", PyVar("")).get()),
                        "file2_path": str(all_vars.get("file2_path", PyVar("")).get()),
                        "export_dir": str(all_vars.get("export_dir", PyVar("")).get())
                    }
                }
            }
            structured_keys = {"file1_path", "file2_path", "export_dir"} | jig_default_set
            if hasattr(self, 'pm'):
                for p in self.pm.spec:
                    tab = p.get('tab', 'Other')
                    group = p.get('group', 'General')
                    key = p['id']
                    if key in jig_default_set:
                        continue

                    if tab not in structured:
                        structured[tab] = {}
                    if group not in structured[tab]:
                        structured[tab][group] = {}

                    if key in all_vars:
                        structured[tab][group][key] = self._get_spar_chord_str(key) if key in self.SPAR_COORD_KEYS else all_vars[key].get()
                        structured_keys.add(key)

            extras = {}
            for k, v in all_vars.items():
                if k not in structured_keys:
                    extras[k] = self._get_spar_chord_str(k) if k in self.SPAR_COORD_KEYS else v.get()
            custom_parts = self.get_custom_dxf_parts_data()
            if custom_parts:
                extras['custom_dxf_parts'] = custom_parts

            if extras:
                structured["Extras"] = {"Custom Features": extras}

            clean_structured = {}
            for t_k, t_v in structured.items():
                clean_group = {g_k: g_v for g_k, g_v in t_v.items() if g_v}
                if clean_group:
                    clean_structured[t_k] = clean_group

            with open(filepath, "w", encoding="utf-8") as f:
                json.dump(clean_structured, f, indent=4, ensure_ascii=False)
            self.current_config_path = filepath
            self._last_saved_snapshot = self._get_config_snapshot()
            if show_dialog:
                QMessageBox.information(self, "Success", f"Saved config to:\n{filepath}")
            return True
        except Exception as e:
            if show_dialog:
                QMessageBox.critical(self, "Save Error", str(e))
            else:
                raise e
            return False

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

            if 'spar_hole_dia' in flat_data:
                if 'spar_hole_dia_root' not in flat_data:
                    flat_data['spar_hole_dia_root'] = flat_data['spar_hole_dia']
                if 'spar_hole_dia_tip' not in flat_data:
                    flat_data['spar_hole_dia_tip'] = flat_data['spar_hole_dia']
            if 'spar_hole_dv' in flat_data:
                if 'spar_hole_dv_root' not in flat_data:
                    flat_data['spar_hole_dv_root'] = flat_data['spar_hole_dv']
                if 'spar_hole_dv_tip' not in flat_data:
                    flat_data['spar_hole_dv_tip'] = flat_data['spar_hole_dv']

            if 'plank_stepped_act' not in flat_data and 'plank_zone_A_start' not in flat_data:
                p_st = str(flat_data.get('plank_start', '-10.0'))
                p_en = str(flat_data.get('plank_end', '65.0'))
                p_th = str(flat_data.get('plank_thick', '3.0'))
                flat_data['plank_stepped_act'] = True
                flat_data['plank_zone_A_act'] = True
                flat_data['plank_zone_A_start'] = p_st
                flat_data['plank_zone_A_end'] = p_en
                flat_data['plank_zone_A_thick'] = p_th
                flat_data['plank_zone_A_linear'] = False
                for z_name in ['B', 'C', 'D', 'E']:
                    flat_data[f'plank_zone_{z_name}_act'] = False

            for z_name in ['A', 'B', 'C', 'D', 'E']:
                if f'plank_zone_{z_name}_type' not in flat_data:
                    flat_data[f'plank_zone_{z_name}_type'] = "立体切り出し"

            # Normalize legacy connector shapes to the 3 standard options: ['Y', 'V(root-up)', 'V(root-down)']
            for c_idx in range(1, 5):
                c_key = f'conn{c_idx}_type'
                if c_key in flat_data:
                    c_val = str(flat_data[c_key]).strip()
                    c_val_l = c_val.lower()
                    if c_val_l in ('y', 'y-shape', 'y_shape'):
                        flat_data[c_key] = 'Y'
                    elif 'root-down' in c_val_l or 'in-down' in c_val_l or 'out-up' in c_val_l:
                        flat_data[c_key] = 'V(root-down)'
                    elif c_val.startswith('V') or 'v-shape' in c_val_l:
                        flat_data[c_key] = 'V(root-up)'

            if 'rc1_recess' not in flat_data:
                flat_data['rc1_recess'] = True
            if 'rc2_recess' not in flat_data:
                flat_data['rc2_recess'] = True
            if 'center_rib_mode' not in flat_data or not str(flat_data.get('center_rib_mode', '')).strip():
                flat_data['center_rib_mode'] = '通常'
            if 'mat_plank_sheet' not in flat_data or not str(flat_data.get('mat_plank_sheet', '')).strip():
                flat_data['mat_plank_sheet'] = 'Ethylene Sheet (White)'
            if 'export_plank_sheet' not in flat_data:
                flat_data['export_plank_sheet'] = bool(flat_data.get('export_plank', True))

            self.truss_angles_dict = {}
            self._cached_single_result = None
            self._cached_single_params = None

            merged_data = self._get_initial_flat_config()
            initial_jig_defaults = {
                k: merged_data[k] for k in JIG_DEFAULT_CONFIG_KEYS if k in merged_data
            }
            keep_unsaved_jig = {}
            if self._has_unsaved_jig_defaults():
                keep_unsaved_jig = {
                    k: self.pm.vars[k].get() for k in JIG_DEFAULT_CONFIG_KEYS if k in self.pm.vars
                }

            merged_data.update(flat_data)
            # ジグベース・ジグ足諸元は初期値ファイル専管のため、読込時は初期値ファイルの値を維持する
            merged_data.update(keep_unsaved_jig if keep_unsaved_jig else initial_jig_defaults)
            self.apply_flat_config(merged_data, clear_unspecified=True)
            if not keep_unsaved_jig:
                self._last_saved_jig_defaults = self._get_jig_defaults_snapshot()
                self._set_jig_defaults_unlocked(False)
            self.current_config_path = filepath
            self._last_saved_snapshot = self._get_config_snapshot()

            if show_dialog:
                QMessageBox.information(self, "Success", f"Loaded config from:\n{filepath}")
        except Exception as e:
            self.is_updating_ui = False
            if show_dialog:
                QMessageBox.critical(self, "Load Error", str(e))
            else:
                raise e

    def _get_initial_flat_config(self) -> dict:
        """初期値設定ファイル (default_params.json) と各パラメータ定義のデフォルト値から初期辞書を構築する。"""
        defaults = load_default_params()
        has_defaults = bool(defaults)
        init_data = {}

        if hasattr(self, 'pm'):
            for p in self.pm.spec:
                pid = p['id']
                vtype = p['type']
                widget = p.get('widget', 'entry')
                if has_defaults and pid in defaults:
                    def_val = defaults[pid]
                elif has_defaults and 'default' in p:
                    def_val = p['default']
                else:
                    def_val = False if (vtype == 'bool' or widget == 'checkbutton') else ""

                if vtype == 'bool':
                    init_data[pid] = bool(def_val) if (def_val is not None and def_val != "") else False
                elif vtype == 'int':
                    init_data[pid] = int(def_val) if (def_val is not None and def_val != "") else ""
                elif vtype == 'float':
                    init_data[pid] = str(def_val) if (def_val is not None and def_val != "") else ""
                else:
                    init_data[pid] = str(def_val).strip("'\"") if (def_val is not None and def_val != "") else ""

        for name in ["A", "B", "C", "D", "E"]:
            if has_defaults:
                init_data[f'str_{name}_active'] = bool(defaults.get(f'str_{name}_active', name in ["A", "B"]))
                init_data[f'str_{name}_pos'] = str(defaults.get(f'str_{name}_pos', "-15.0" if name == "A" else ("60.0" if name == "B" else "")))
                init_data[f'str_{name}_w'] = str(defaults.get(f'str_{name}_w', "5.0"))
                init_data[f'str_{name}_d'] = str(defaults.get(f'str_{name}_d', "4.0"))
                init_data[f'str_{name}_cap_t'] = str(defaults.get(f'str_{name}_cap_t', "0.0"))
                init_data[f'str_{name}_cap_w'] = str(defaults.get(f'str_{name}_cap_w', ""))
                init_data[f'str_{name}_plank_int'] = bool(defaults.get(f'str_{name}_plank_int', False))
                init_data[f'str_{name}_use_dxf'] = bool(defaults.get(f'str_{name}_use_dxf', False))
                init_data[f'str_{name}_dxf'] = str(defaults.get(f'str_{name}_dxf', ""))
            else:
                init_data[f'str_{name}_active'] = False
                init_data[f'str_{name}_pos'] = ""
                init_data[f'str_{name}_w'] = ""
                init_data[f'str_{name}_d'] = ""
                init_data[f'str_{name}_cap_t'] = "0.0"
                init_data[f'str_{name}_cap_w'] = ""
                init_data[f'str_{name}_plank_int'] = False
                init_data[f'str_{name}_use_dxf'] = False
                init_data[f'str_{name}_dxf'] = ""

        for idx in range(1, 7):
            if has_defaults:
                init_data[f'lstr_{idx}_active'] = bool(defaults.get(f'lstr_{idx}_active', False))
                init_data[f'lstr_{idx}_pos'] = str(defaults.get(f'lstr_{idx}_pos', ""))
                init_data[f'lstr_{idx}_w'] = str(defaults.get(f'lstr_{idx}_w', "5.0"))
                init_data[f'lstr_{idx}_d'] = str(defaults.get(f'lstr_{idx}_d', "4.0"))
                init_data[f'lstr_{idx}_cap_t'] = str(defaults.get(f'lstr_{idx}_cap_t', "0.0"))
                init_data[f'lstr_{idx}_cap_w'] = str(defaults.get(f'lstr_{idx}_cap_w', ""))
                init_data[f'lstr_{idx}_y_start'] = str(defaults.get(f'lstr_{idx}_y_start', ""))
                init_data[f'lstr_{idx}_y_end'] = str(defaults.get(f'lstr_{idx}_y_end', ""))
                init_data[f'lstr_{idx}_plank_int'] = bool(defaults.get(f'lstr_{idx}_plank_int', False))
                init_data[f'lstr_{idx}_use_dxf'] = bool(defaults.get(f'lstr_{idx}_use_dxf', False))
                init_data[f'lstr_{idx}_dxf'] = str(defaults.get(f'lstr_{idx}_dxf', ""))
            else:
                init_data[f'lstr_{idx}_active'] = False
                init_data[f'lstr_{idx}_pos'] = ""
                init_data[f'lstr_{idx}_w'] = "5.0"
                init_data[f'lstr_{idx}_d'] = "4.0"
                init_data[f'lstr_{idx}_cap_t'] = "0.0"
                init_data[f'lstr_{idx}_cap_w'] = ""
                init_data[f'lstr_{idx}_y_start'] = ""
                init_data[f'lstr_{idx}_y_end'] = ""
                init_data[f'lstr_{idx}_plank_int'] = False
                init_data[f'lstr_{idx}_use_dxf'] = False
                init_data[f'lstr_{idx}_dxf'] = ""

        init_data['plank_stepped_act'] = bool(defaults.get('plank_stepped_act', True if has_defaults else False))
        default_zones = [
            ('A', True, "立体切り出し", "-10.0", "20.0", "3.0", False),
            ('B', True, "立体切り出し", "20.0", "40.0", "2.0", False),
            ('C', True, "立体切り出し", "40.0", "65.0", "1.5", False),
            ('D', False, "立体切り出し", "0.0", "0.0", "1.0", False),
            ('E', False, "立体切り出し", "0.0", "0.0", "1.0", False),
        ] if has_defaults else [
            ('A', False, "", "", "", "", False),
            ('B', False, "", "", "", "", False),
            ('C', False, "", "", "", "", False),
            ('D', False, "", "", "", "", False),
            ('E', False, "", "", "", "", False),
        ]
        for name, is_act, z_type, s_val, e_val, t_val, l_val in default_zones:
            init_data[f'plank_zone_{name}_act'] = bool(defaults.get(f'plank_zone_{name}_act', is_act))
            init_data[f'plank_zone_{name}_type'] = str(defaults.get(f'plank_zone_{name}_type', z_type))
            init_data[f'plank_zone_{name}_start'] = str(defaults.get(f'plank_zone_{name}_start', s_val))
            init_data[f'plank_zone_{name}_end'] = str(defaults.get(f'plank_zone_{name}_end', e_val))
            init_data[f'plank_zone_{name}_thick'] = str(defaults.get(f'plank_zone_{name}_thick', t_val))
            init_data[f'plank_zone_{name}_linear'] = bool(defaults.get(f'plank_zone_{name}_linear', l_val))

        cam_fallbacks = [
            ('tabs_active', bool, True),
            ('truss_tab_width', str, "4.0"),
            ('outer_tab_width', str, "6.0"),
            ('outer_tab_interval', str, "100.0"),
            ('tab_angle_deg', str, "45.0"),
            ('tab_exclusion_stringer', str, "10.0"),
            ('tab_exclusion_le_te', str, "30.0"),
            ('main_spar_support_w', str, "2.0"),
            ('main_spar_support_h', str, "5.0"),
            ('main_spar_support_thick', str, "2.0"),
            ('tab_thickness', str, "3.0"),
            ('spar_bridge_padding', str, "10.0"),
            ('spar_bridge_thickness', str, "2.0"),
            ('cam_tool_dia', str, "2.0"),
            ('cam_mat_thick', str, "10.0"),
            ('cam_safe_z', str, "5.0"),
            ('cam_feed_rate', str, "2000"),
            ('cam_spindle_speed', str, "12000"),
            ('cam_extra_depth', str, "0.5"),
            ('cam_milling_dir', str, "Conventional (Outer CW)"),
        ]
        for ck, ctype, cdef in cam_fallbacks:
            if ctype is bool:
                init_data[ck] = bool(defaults.get(ck, cdef if has_defaults else False))
            else:
                init_data[ck] = str(defaults.get(ck, cdef if has_defaults else ""))

        init_data['custom_dxf_parts'] = []
        return init_data

    def apply_flat_config(self, flat_data, clear_unspecified=False):
        """フラットな辞書データを全変数に適用する。clear_unspecified=True の場合、辞書に含まれないキーは empty / False に初期化する。"""
        self.is_updating_ui = True
        try:
            vars_dict = self.get_all_vars()
            for key, var in vars_dict.items():
                if key in flat_data:
                    var.set(flat_data[key])
                elif clear_unspecified:
                    var.set(False if var._type is bool else "")
            if 'custom_dxf_parts' in flat_data and isinstance(flat_data['custom_dxf_parts'], list):
                self._set_custom_dxf_parts_data(flat_data['custom_dxf_parts'])
            elif clear_unspecified:
                self._set_custom_dxf_parts_data([])
        finally:
            self._sync_chord_cache_from_vars()
            if self._spar_coord_mode == 'grid':
                self._refresh_spar_widgets_from_chord_cache()
            self.is_updating_ui = False
        self.calculate_y_positions()
        self.update_preview_full()

    def save_as_default_config(self):
        """現在の全パラメータ設定を初期値設定ファイル (default_params.json) として保存する。"""
        all_vars = self.get_all_vars()
        flat_data = {
            k: (self._get_spar_chord_str(k) if k in self.SPAR_COORD_KEYS else v.get())
            for k, v in all_vars.items()
        }
        try:
            path = save_default_params(flat_data)
            refresh_param_defaults()
            self._last_saved_jig_defaults = self._get_jig_defaults_snapshot()
            self._set_jig_defaults_unlocked(False)
            QMessageBox.information(self, "初期値設定保存", f"現在の設定を初期値設定ファイルとして保存しました:\n{path}")
            return True
        except Exception as e:
            QMessageBox.warning(self, "エラー", f"初期値設定ファイルの保存に失敗しました:\n{e}")
            return False

    def reload_default_config(self):
        """初期値設定ファイル (default_params.json) からパラメータを再読み込みする。ファイルが存在しない場合は empty にリセット。"""
        defaults = load_default_params()
        if not defaults:
            QMessageBox.warning(self, "初期値再読み込み", "初期値設定ファイルが存在しないため、全パラメータを空 (empty) にリセットします。")
            self.apply_flat_config({}, clear_unspecified=True)
            self._last_saved_jig_defaults = self._get_jig_defaults_snapshot()
            self._set_jig_defaults_unlocked(False)
            return
        self.truss_angles_dict = {}
        self.apply_flat_config(self._get_initial_flat_config(), clear_unspecified=True)
        self._last_saved_jig_defaults = self._get_jig_defaults_snapshot()
        self._set_jig_defaults_unlocked(False)

    def _show_load_context_menu(self, pos):
        menu = QMenu(self)
        act_load = menu.addAction("設定ファイルを開く (Open Config...)")
        act_reload_default = menu.addAction("初期値設定を再読み込み (Reload Default Config)")
        act_clear = menu.addAction("全パラメータを空にリセット (Clear All to Empty)")

        sender_btn = self.sender()
        global_pos = sender_btn.mapToGlobal(pos) if sender_btn else self.mapToGlobal(pos)
        chosen = menu.exec(global_pos)
        if chosen == act_load:
            self.load_config()
        elif chosen == act_reload_default:
            self.reload_default_config()
        elif chosen == act_clear:
            self.apply_flat_config({}, clear_unspecified=True)

    def _show_save_context_menu(self, pos):
        menu = QMenu(self)
        act_save = menu.addAction("設定ファイルを保存 (Save Config...)")
        act_save_default = menu.addAction("現在の設定を初期値として保存 (Save as Default Config)")

        sender_btn = self.sender()
        global_pos = sender_btn.mapToGlobal(pos) if sender_btn else self.mapToGlobal(pos)
        chosen = menu.exec(global_pos)
        if chosen == act_save:
            self.save_config()
        elif chosen == act_save_default:
            self.save_as_default_config()

    # --- ストリンガー & CAM データ ---
    def get_stringers_data(self):
        data = []
        for name in ["A", "B", "C", "D", "E"]:
            if not self.str_vars[name]['active'].get() or not str(self.str_vars[name]['pos'].get()).strip():
                continue
            try:
                data.append({
                    'id': f'str_{name}',
                    'pos': float(str(self.str_vars[name]['pos'].get()).strip()),
                    'w': float(str(self.str_vars[name]['w'].get()).strip() or "5.0"),
                    'd': float(str(self.str_vars[name]['d'].get()).strip() or "4.0"),
                    'cap_t': max(0.0, float(str(self.str_vars[name]['cap_t'].get()).strip() or "0.0")),
                    'cap_w': max(0.0, float(str(self.str_vars[name]['cap_w'].get()).strip() or "0.0")),
                    'y_start': None,
                    'y_end': None,
                    'plank_int': bool(self.str_vars[name]['plank_int'].get()),
                    'use_dxf': bool(self.str_vars[name]['use_dxf'].get()),
                    'dxf_path': str(self.str_vars[name]['dxf'].get()).strip()
                })
            except ValueError:
                continue
        for idx in range(1, 7):
            key_i = str(idx)
            lv = self.local_str_vars.get(key_i)
            if not lv or not lv['active'].get() or not str(lv['pos'].get()).strip():
                continue
            try:
                ys_str = str(lv['y_start'].get()).strip()
                ye_str = str(lv['y_end'].get()).strip()
                ys_val = float(ys_str) if ys_str else None
                ye_val = float(ye_str) if ye_str else None
                data.append({
                    'id': f'lstr_{idx}',
                    'pos': float(str(lv['pos'].get()).strip()),
                    'w': float(str(lv['w'].get()).strip() or "5.0"),
                    'd': float(str(lv['d'].get()).strip() or "4.0"),
                    'cap_t': max(0.0, float(str(lv['cap_t'].get()).strip() or "0.0")),
                    'cap_w': max(0.0, float(str(lv['cap_w'].get()).strip() or "0.0")),
                    'y_start': ys_val,
                    'y_end': ye_val,
                    'plank_int': bool(lv['plank_int'].get()),
                    'use_dxf': bool(lv['use_dxf'].get()),
                    'dxf_path': str(lv['dxf'].get()).strip()
                })
            except ValueError:
                continue
        return data

    def init_cam_variables(self, defaults=None):
        if defaults is None:
            defaults = load_default_params()
        has_defaults = bool(defaults)

        # 1. タブ & サポート設定
        self.tabs_active = PyVar(bool(defaults.get('tabs_active', True if has_defaults else False)), bool)
        self.truss_tab_width = PyVar(str(defaults.get('truss_tab_width', "4.0" if has_defaults else "")), str)
        self.outer_tab_width = PyVar(str(defaults.get('outer_tab_width', "6.0" if has_defaults else "")), str)
        self.outer_tab_interval = PyVar(str(defaults.get('outer_tab_interval', "100.0" if has_defaults else "")), str)
        self.tab_angle_deg = PyVar(str(defaults.get('tab_angle_deg', "45.0" if has_defaults else "")), str)
        self.tab_exclusion_stringer = PyVar(str(defaults.get('tab_exclusion_stringer', "10.0" if has_defaults else "")), str)
        self.tab_exclusion_le_te = PyVar(str(defaults.get('tab_exclusion_le_te', "30.0" if has_defaults else "")), str)
        self.main_spar_support_w = PyVar(str(defaults.get('main_spar_support_w', "2.0" if has_defaults else "")), str)
        self.main_spar_support_h = PyVar(str(defaults.get('main_spar_support_h', "5.0" if has_defaults else "")), str)
        self.main_spar_support_thick = PyVar(str(defaults.get('main_spar_support_thick', "2.0" if has_defaults else "")), str)
        self.tab_thickness = PyVar(str(defaults.get('tab_thickness', "3.0" if has_defaults else "")), str)
        self.spar_bridge_padding = PyVar(str(defaults.get('spar_bridge_padding', "10.0" if has_defaults else "")), str)
        self.spar_bridge_thickness = PyVar(str(defaults.get('spar_bridge_thickness', "2.0" if has_defaults else "")), str)

        # 2. 切削・CAM設定
        self.cam_tool_dia = PyVar(str(defaults.get('cam_tool_dia', "2.0" if has_defaults else "")), str)
        self.cam_mat_thick = PyVar(str(defaults.get('cam_mat_thick', "10.0" if has_defaults else "")), str)
        self.cam_safe_z = PyVar(str(defaults.get('cam_safe_z', "5.0" if has_defaults else "")), str)
        self.cam_feed_rate = PyVar(str(defaults.get('cam_feed_rate', "2000" if has_defaults else "")), str)
        self.cam_spindle_speed = PyVar(str(defaults.get('cam_spindle_speed', "12000" if has_defaults else "")), str)
        self.cam_extra_depth = PyVar(str(defaults.get('cam_extra_depth', "0.5" if has_defaults else "")), str)
        self.cam_milling_dir = PyVar(str(defaults.get('cam_milling_dir', "Conventional (Outer CW)" if has_defaults else "")), str)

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
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Tool Config", "tool_config.json", "JSON Files (*.json);;All Files (*)"
        )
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

        # Carbon Rib Configs (RootSide / TipSide)
        is_center = getattr(self, 'wing_type', PyVar('Right')).get() in ('Center', '中央', 'center', 'Center (中央)')
        if is_center and len(self.y_positions) > 0:
            has_center_rib = any(abs(y) < 1e-3 for y in self.y_positions)
            carbon_rib_configs = []
            if has_center_rib:
                center_idx = int(np.argmin([abs(y) for y in self.y_positions]))
                carbon_rib_configs.extend([
                    {'loc': 'root', 'pos': 'rootside', 'idx': center_idx, 'act': getattr(self, 'cr_root_out_act', PyVar(False, bool)).get(), 'te': getattr(self, 'cr_root_out_te', PyVar(False, bool)).get()},
                    {'loc': 'root', 'pos': 'tipside', 'idx': center_idx, 'act': getattr(self, 'cr_root_in_act', PyVar(False, bool)).get(), 'te': True},
                ])
            carbon_rib_configs.extend([
                {'loc': 'tip', 'pos': 'rootside', 'idx': 0, 'act': getattr(self, 'cr_tip_in_act', PyVar(False, bool)).get(), 'te': True},
                {'loc': 'tip', 'pos': 'tipside', 'idx': 0, 'act': getattr(self, 'cr_tip_out_act', PyVar(False, bool)).get(), 'te': getattr(self, 'cr_tip_out_te', PyVar(False, bool)).get()},
                {'loc': 'tip', 'pos': 'rootside', 'idx': len(self.y_positions)-1, 'act': getattr(self, 'cr_tip_in_act', PyVar(False, bool)).get(), 'te': True},
                {'loc': 'tip', 'pos': 'tipside', 'idx': len(self.y_positions)-1, 'act': getattr(self, 'cr_tip_out_act', PyVar(False, bool)).get(), 'te': getattr(self, 'cr_tip_out_te', PyVar(False, bool)).get()},
            ])
        else:
            carbon_rib_configs = [
                {'loc': 'root', 'pos': 'rootside', 'idx': 0, 'act': getattr(self, 'cr_root_out_act', PyVar(False, bool)).get(), 'te': getattr(self, 'cr_root_out_te', PyVar(False, bool)).get()},
                {'loc': 'root', 'pos': 'tipside', 'idx': 0, 'act': getattr(self, 'cr_root_in_act', PyVar(False, bool)).get(), 'te': True},
                {'loc': 'tip', 'pos': 'rootside', 'idx': len(self.y_positions)-1, 'act': getattr(self, 'cr_tip_in_act', PyVar(False, bool)).get(), 'te': True},
                {'loc': 'tip', 'pos': 'tipside', 'idx': len(self.y_positions)-1, 'act': getattr(self, 'cr_tip_out_act', PyVar(False, bool)).get(), 'te': getattr(self, 'cr_tip_out_te', PyVar(False, bool)).get()},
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

        ret = {
            'file1': os.path.abspath(self.file1_path.get()) if self.file1_path.get() else '',
            'file2': os.path.abspath(self.file2_path.get()) if self.file2_path.get() else '',
            'y_positions': self.y_positions,
            'truss_angles_dict': getattr(self, 'truss_angles_dict', {}),
            'stringers_data': self.get_stringers_data(),
            'wing_type': getattr(self, 'wing_type', PyVar("Right")).get(),
            'center_rib_mode': getattr(self, 'center_rib_mode', PyVar("通常")).get() or "通常",
            'wing_name': wing_name,
            **{k: (self._get_spar_chord_str(k) if k in self.SPAR_COORD_KEYS else v.get()) for k, v in self.pm.vars.items()},
            **{k: self.safe_float(getattr(self, k)) for k in ['joint_length', 'wing_span', 'rib_interval', 'chord_root', 'chord_tip', 'spar_pos_root', 'spar_pos_tip', 'washout_root', 'washout_tip', 'base_aoa', 'airspeed', 'jig_thickness', 'plank_start', 'plank_end', 'plank_thick', 'plank_part_start', 'plank_part_end', 'te_cut', 'te_overlap', 'beam_width', 'edge_beam_width', 'margin_spar', 'margin_bolt', 'margin_outer', 'margin_outer_edge', 'base_truss_angle', 'truss_fillet', 'min_hole_dia', 'xbrace_offset', 'rib_thick', 'cr_thick', 'cr_start', 'cr_end', 'te_cap_thick', 'rc1_start', 'rc1_end', 'rc1_thick', 'rc1_width', 'rc2_start', 'rc2_end', 'rc2_thick', 'rc2_width', 'te_balsa_start', 'te_balsa_end', 'te_balsa_thick', 'main_spar_balsa_od', 'rear_spar_balsa_od', 'spar_balsa_thick', 'le_interp_range', 'le_interp_divisions', 'jig_base_chord_offset', 'jig_base_height'] if hasattr(self, k)},
            **{k: self.safe_float(getattr(self, k), default=None) for k in ['root_rib_thick', 'tip_rib_thick'] if hasattr(self, k)},
            **{k: self.safe_float(self._get_spar_chord_str(k) if k in self.SPAR_COORD_KEYS else getattr(self, k), default=None) for k in ['front_spar_dx', 'front_spar_dy', 'front_spar_dx_root', 'front_spar_dy_root', 'front_spar_dx_tip', 'front_spar_dy_tip', 'front_spar2_dx', 'front_spar2_dy', 'front_spar2_dx_root', 'front_spar2_dy_root', 'front_spar2_dx_tip', 'front_spar2_dy_tip', 'rear_spar_dx_root', 'rear_spar_dy_root', 'rear_spar_dx_tip', 'rear_spar_dy_tip', 'rear_spar_dx', 'rear_spar_dy'] if hasattr(self, k)},
            **{k: self.safe_float(getattr(self, k), default=-1.0) for k in ['spar_hole_dia_root', 'spar_hole_dia_tip', 'spar_hole_dv_root', 'spar_hole_dv_tip', 'spar_hole_dia', 'spar_hole_dv', 'front_spar_dia', 'front_spar2_dia', 'rear_spar_dia', 'xbrace_dia', 'xbrace_wire_dia'] if hasattr(self, k)},
            **{k: self.safe_int(getattr(self, k)) for k in ['truss_front_n', 'truss_rear_n'] if hasattr(self, k)},
            **{k: float(self.pm.vars[k].get()) for k in ['rear_spar_cutoff_start', 'rear_spar_main_conn'] if k in self.pm.vars and str(self.pm.vars[k].get()).replace('.', '', 1).isdigit()},
            'dxf_selections': {k: v.get() for k, v in getattr(self, 'dxf_selection_vars', {}).items()},
            'cnc_selections': {k: v.get() for k, v in getattr(self, 'cnc_selection_vars', {}).items()},
            **{k: getattr(self, k).get() for k in ['export_main_spar', 'export_front_spar', 'export_rear_spar', 'export_plank', 'export_plank_sheet', 'export_te', 'export_connectors', 'export_stringers', 'export_xbrace_wires', 'export_diag_spars', 'export_carbon_ribs', 'export_te_caps', 'export_rib_caps', 'export_te_balsa', 'export_spar_balsa', 'export_film', 'export_joint_sleeves', 'export_custom_parts'] if hasattr(self, k)},
            'custom_dxf_parts': self.get_custom_dxf_parts_data(),
            **{f'mat_{k}': getattr(self, f'mat_{k}').get() for k in ['ribs', 'main_spar', 'front_spar', 'rear_spar', 'plank', 'plank_sheet', 'te', 'connectors', 'stringers', 'xbrace_wires', 'diag_spars', 'carbon_ribs', 'te_caps', 'rib_caps', 'te_balsa', 'spar_balsa', 'film', 'js_cap', 'js_foam', 'js_skin'] if hasattr(self, f'mat_{k}')},
            'main_spar_inner_dia': self.safe_float(self.main_spar_inner_dia),
            'main_spar_weight_g': self.safe_float(getattr(self, 'main_spar_weight_g', PyVar("0.0")), default=0.0),
            'front_spar_inner_dia': self.safe_float(self.front_spar_inner_dia),
            'front_spar2_inner_dia': self.safe_float(self.front_spar2_inner_dia) if hasattr(self, 'front_spar2_inner_dia') else 0.0,
            'rear_spar_inner_dia': self.safe_float(self.rear_spar_inner_dia),
            'xbrace_wire_dia': self.safe_float(getattr(self, 'xbrace_wire_dia', PyVar("28.0"))),
            'bolt_spacer_inner_dia': self.safe_float(getattr(self, 'bolt_spacer_inner_dia', PyVar("4.0"))),
            'bolt_spacer_length': self.safe_float(getattr(self, 'bolt_spacer_length', PyVar("10.0"))),
            'root_bolt1': (self.safe_float(self._get_spar_chord_str('root_bolt1_dx'), default=None), self.safe_float(self._get_spar_chord_str('root_bolt1_dy'), default=None), self.safe_float(self.root_bolt1_dia, default=-1.0)) if hasattr(self, 'root_bolt1_dx') else (0,0,-1.0),
            'root_bolt2': (self.safe_float(self._get_spar_chord_str('root_bolt2_dx'), default=None), self.safe_float(self._get_spar_chord_str('root_bolt2_dy'), default=None), self.safe_float(self.root_bolt2_dia, default=-1.0)) if hasattr(self, 'root_bolt2_dx') else (0,0,-1.0),
            'tip_bolt1': (self.safe_float(self._get_spar_chord_str('tip_bolt1_dx'), default=None), self.safe_float(self._get_spar_chord_str('tip_bolt1_dy'), default=None), self.safe_float(self.tip_bolt1_dia, default=-1.0)) if hasattr(self, 'tip_bolt1_dx') else (0,0,-1.0),
            'tip_bolt2': (self.safe_float(self._get_spar_chord_str('tip_bolt2_dx'), default=None), self.safe_float(self._get_spar_chord_str('tip_bolt2_dy'), default=None), self.safe_float(self.tip_bolt2_dia, default=-1.0)) if hasattr(self, 'tip_bolt2_dx') else (0,0,-1.0),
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

        dh_root = ret.get('spar_hole_dia_root', -1.0)
        if dh_root <= 0:
            dh_root = ret.get('spar_hole_dia', -1.0)
            ret['spar_hole_dia_root'] = dh_root
        dh_tip = ret.get('spar_hole_dia_tip', -1.0)
        if dh_tip <= 0:
            dh_tip = dh_root
            ret['spar_hole_dia_tip'] = dh_tip

        dv_root = ret.get('spar_hole_dv_root', -1.0)
        if dv_root <= 0:
            dv_root = ret.get('spar_hole_dv', -1.0)
            if dv_root <= 0: dv_root = dh_root
            ret['spar_hole_dv_root'] = dv_root
        dv_tip = ret.get('spar_hole_dv_tip', -1.0)
        if dv_tip <= 0:
            dv_tip = dv_root
            ret['spar_hole_dv_tip'] = dv_tip

        ret['spar_hole_dia'] = dh_root
        ret['spar_hole_dv'] = dv_root

        # Stepped Plank Zones
        plank_zones = []
        for idx, name in enumerate(["A", "B", "C", "D", "E"]):
            d = self.plank_zone_vars[name]
            if not d['act'].get():
                continue
            try:
                s_pct = float(str(d['start'].get()).strip() or "0.0")
                e_pct = float(str(d['end'].get()).strip() or "0.0")
                t_val = float(str(d['thick'].get()).strip() or "0.0")
                is_lin = bool(d['linear'].get())
                z_type_raw = str(d['type'].get()).strip()
                z_type = 'sheet' if z_type_raw in ('シート', 'sheet') else 'solid'
                plank_zones.append({
                    'name': name,
                    'row_idx': idx,
                    'type': z_type,
                    'start': min(s_pct, e_pct),
                    'end': max(s_pct, e_pct),
                    'thick': t_val,
                    'linear': is_lin
                })
            except (ValueError, TypeError):
                continue

        is_stepped = len(plank_zones) > 0
        self.plank_stepped_act.val = is_stepped
        ret['plank_stepped_act'] = is_stepped
        ret['plank_zones'] = plank_zones

        if plank_zones:
            ret['plank_start'] = min(z['start'] for z in plank_zones)
            ret['plank_end'] = max(z['end'] for z in plank_zones)
            ret['plank_thick'] = max(z['thick'] for z in plank_zones)
        else:
            ret['plank_start'] = 0.0
            ret['plank_end'] = 0.0
            ret['plank_thick'] = 0.0

        p_part_st = getattr(self, 'plank_part_start', None)
        p_part_en = getattr(self, 'plank_part_end', None)
        ret['plank_part_start'] = self.safe_float(p_part_st, ret.get('plank_start', -10.0)) if p_part_st is not None else ret.get('plank_start', -10.0)
        ret['plank_part_end'] = self.safe_float(p_part_en, ret.get('plank_end', 65.0)) if p_part_en is not None else ret.get('plank_end', 65.0)

        defaults = load_default_params()
        if defaults:
            for dk, dv in defaults.items():
                if dk not in ret:
                    ret[dk] = dv

        return ret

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
        btn_load.setToolTip("設定ファイルを読み込み (右クリック: 初期値再読込・リセットメニュー)")
        btn_load.clicked.connect(self.load_config)
        btn_load.setContextMenuPolicy(Qt.CustomContextMenu)
        btn_load.customContextMenuRequested.connect(self._show_load_context_menu)
        f_top_lay.addWidget(btn_load)

        btn_save = QPushButton("Save Config")
        btn_save.setToolTip("設定ファイルを保存 (右クリック: 初期値として保存メニュー)")
        btn_save.clicked.connect(self.save_config)
        btn_save.setContextMenuPolicy(Qt.CustomContextMenu)
        btn_save.customContextMenuRequested.connect(self._show_save_context_menu)
        f_top_lay.addWidget(btn_save)

        btn_specs = QPushButton("諸元表")
        set_button_cta(btn_specs, "cyan")
        btn_specs.setToolTip("翼諸元表（リブ・ジグ・コネクタの各座標系位置）を表示・エクスポート")
        btn_specs.clicked.connect(self.open_station_specs_dialog)
        f_top_lay.addWidget(btn_specs)

        btn_return = QPushButton("← Launcher")
        set_widget_role(btn_return, "muted")
        btn_return.clicked.connect(self.return_to_launcher)
        f_top_lay.addWidget(btn_return)

        btn_theme = create_theme_toggle_button(self, compact=True)
        btn_theme.setProperty("compact", "true")
        f_top_lay.addWidget(btn_theme)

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

        # Custom Tab 3: 外部DXFパーツ (リブと平行配置)
        self._build_custom_dxf_parts_tab()

        # Custom Group: 座標基準切替 (in 翼全体 tab)
        if '翼全体' in self.pm.obj.tabs_frames:
            self._build_spar_coord_frame_ui(self.pm.obj.tabs_frames['翼全体'])

        # Custom Group: ストリンガー & プランク段付き設定 (in プランク・後縁 tab)
        if 'プランク・後縁' in self.pm.obj.tabs_frames:
            self._build_stepped_plank_ui(self.pm.obj.tabs_frames['プランク・後縁'])
            self._build_stringers_ui(self.pm.obj.tabs_frames['プランク・後縁'])

        # Custom Button in 翼全体
        if '翼全体' in self.pm.obj.tabs_frames:
            btn_gen_pos = QPushButton("Generate Positions")
            set_button_cta(btn_gen_pos, "blue")
            btn_gen_pos.setStyleSheet("padding: 6px;")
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

        # Custom in ジグ Tab (ジグベース・ジグ足共通寸法の警告保護＋初期値ファイル保存)
        if 'ジグ' in self.pm.obj.tabs_frames:
            self._build_jig_tab_custom(self.pm.obj.tabs_frames['ジグ'])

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
            "2D Planform (平面形)",
            "3D Single Model",
            "3D Full Wing"
        ])
        set_widget_role(self.combo_main_view_mode, "accent")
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

        # レイヤー表示・非表示ポップアップボタン
        self.btn_layers = QPushButton("Layers ▾")
        self.btn_layers.setProperty("compact", "true")
        self.btn_layers.setToolTip("CAD各レイヤーの表示・非表示を切り替え (凡例クリックでも直接切替可能)")
        self.btn_layers.clicked.connect(self._show_layers_menu)
        ctrl_lay.addWidget(self.btn_layers)

        # 3D用スタイル (1.パーツ別色分け / 2.実機マテリアル色 / 3.グレー / 4.ワイヤーフレーム)
        self.combo_3d_style = QComboBox()
        self.combo_3d_style.addItems([
            "1. パーツ別色分け",
            "2. 実機マテリアル色 (3D Output)",
            "3. グレー",
            "4. ワイヤーフレーム"
        ])
        set_widget_role(self.combo_3d_style, "accent")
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
        btn_apply_angle.setProperty("compact", "true")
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
        set_button_cta(self.btn_update_wing_3d, "blue")
        self.btn_update_wing_3d.clicked.connect(lambda: self.draw_3d_full_wing(force_rebuild=True))
        lay_3d_f.addWidget(self.btn_update_wing_3d)

        self.mode_ctrl_stack.addWidget(self.frame_3d_full)

        # --- 2D Planform用: Fit & Update ---
        self.frame_planform_ctrl = QWidget()
        lay_pf = QHBoxLayout(self.frame_planform_ctrl)
        lay_pf.setContentsMargins(0, 0, 0, 0)
        lay_pf.setSpacing(4)
        btn_fit_pf = QPushButton("Fit")
        btn_fit_pf.setProperty("compact", "true")
        btn_fit_pf.setToolTip("平面形を画面全体に自動フィット (視点リセット)")
        btn_fit_pf.clicked.connect(lambda: (setattr(self.cad_view, 'user_zoomed', False), self.cad_view.fit_to_data()))
        lay_pf.addWidget(btn_fit_pf)

        self.btn_update_pf = QPushButton("Update")
        set_button_cta(self.btn_update_pf, "blue")
        self.btn_update_pf.setToolTip("平面形プレビューを最新パラメータで再描画")
        self.btn_update_pf.clicked.connect(lambda: self.update_preview_full())
        lay_pf.addWidget(self.btn_update_pf)

        btn_specs_pf = QPushButton("諸元表")
        btn_specs_pf.setProperty("compact", "true")
        btn_specs_pf.setToolTip("翼諸元表（リブ・ジグ・コネクタの各座標系位置）を表示・エクスポート")
        btn_specs_pf.clicked.connect(self.open_station_specs_dialog)
        lay_pf.addWidget(btn_specs_pf)

        btn_export_pf = QPushButton("平面形書き出し...")
        set_button_cta(btn_export_pf, "green")
        btn_export_pf.setProperty("compact", "true")
        btn_export_pf.setToolTip("2D平面形図を DXF / PNG / SVG 形式で書き出す")
        btn_export_pf.clicked.connect(self.export_2d_planform)
        lay_pf.addWidget(btn_export_pf)

        self.mode_ctrl_stack.addWidget(self.frame_planform_ctrl)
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
        set_button_cta(btn_fea, "purple")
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

        # スパー・ボルト座標キャッシュ初期化 & 変換コールバック (プレビュー更新より先に実行)
        self._sync_chord_cache_from_vars()
        for k in self.SPAR_COORD_KEYS:
            if k in self.pm.vars:
                self.pm.vars[k].trace_add("write", lambda key=k: self._on_spar_coord_var_edited(key))
        if 'base_aoa' in self.pm.vars:
            self.pm.vars['base_aoa'].trace_add("write", lambda: self._on_base_aoa_changed_for_spar_coords())

        # 自動プレビュー更新トリガーの接続
        for var in self.pm.vars.values():
            var.trace_add("write", lambda *args: self.update_preview_fast())
        if hasattr(self, 'wing_type'):
            self.wing_type.trace_add("write", lambda *args: (self._sync_center_rib_mode_enabled(), self.calculate_y_positions(), self.update_preview_full()))
        if hasattr(self, 'center_rib_mode'):
            self.center_rib_mode.trace_add("write", lambda *args: (self.calculate_y_positions(), self.update_preview_full()))
        self._sync_center_rib_mode_enabled()
        for b_key in ('te_balsa_act', 'main_spar_balsa_act', 'rear_spar_balsa_act'):
            if b_key in self.pm.vars:
                self.pm.vars[b_key].trace_add("write", lambda *args: (None if self.is_updating_ui else self.calculate_y_positions()))
        for d in self.str_vars.values():
            for var in d.values():
                var.trace_add("write", lambda *args: self.update_preview_fast())
        for d in self.local_str_vars.values():
            for var in d.values():
                var.trace_add("write", lambda *args: self.update_preview_fast())
        for d in self.plank_zone_vars.values():
            for var in d.values():
                var.trace_add("write", lambda *args: self.update_preview_fast())
        for var in self.get_cam_vars().values():
            var.trace_add("write", lambda *args: self.update_preview_fast())

    # --- 各タブのカスタムUI構築 ---
    def _build_custom_dxf_parts_tab(self):
        tab_widget = QWidget()
        main_lay = QVBoxLayout(tab_widget)
        main_lay.setContentsMargins(6, 6, 6, 6)
        main_lay.setSpacing(6)

        info_lbl = QLabel(
            "外部 DXF 図面をリブと平行な平面（主桁中心が原点 X=0, Y=0）に任意個数配置します。\n"
            "3Dモデル（Single / Full Wing）・2Dプレビュー・平面形・重量計算に反映されます。"
        )
        info_lbl.setWordWrap(True)
        info_lbl.setStyleSheet("font-size: 11px; color: #94a3b8;")
        main_lay.addWidget(info_lbl)

        btn_row = QHBoxLayout()
        btn_add_file = QPushButton("+ DXFファイルから追加...")
        set_button_cta(btn_add_file, "blue")
        btn_add_file.clicked.connect(self._add_custom_dxf_from_dialog)
        btn_add_blank = QPushButton("+ 空パーツを追加")
        btn_add_blank.clicked.connect(lambda: self._add_custom_dxf_row())
        btn_row.addWidget(btn_add_file)
        btn_row.addWidget(btn_add_blank)
        btn_row.addStretch(1)
        main_lay.addLayout(btn_row)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.custom_dxf_container = QWidget()
        self.custom_dxf_list_layout = QVBoxLayout(self.custom_dxf_container)
        self.custom_dxf_list_layout.setContentsMargins(2, 2, 2, 2)
        self.custom_dxf_list_layout.setSpacing(8)
        self.custom_dxf_list_layout.addStretch(1)
        scroll.setWidget(self.custom_dxf_container)
        main_lay.addWidget(scroll)

        # Insert right after ジグ tab if present, else append
        insert_idx = self.notebook.count()
        for i in range(self.notebook.count()):
            if self.notebook.tabText(i) == 'ジグ':
                insert_idx = i + 1
                break
        self.notebook.insertTab(insert_idx, tab_widget, "外部パーツ")

    def _add_custom_dxf_from_dialog(self):
        filepath, _ = QFileDialog.getOpenFileName(
            self, "Select External DXF Part", "", "DXF Files (*.dxf);;All Files (*.*)"
        )
        if not filepath:
            return
        base_name = os.path.splitext(os.path.basename(filepath))[0]
        self._add_custom_dxf_row({
            'active': True,
            'name': base_name,
            'dxf_path': filepath,
            'x': 0.0,
            'y': 0.0,
            'span_y': 0.0,
            'material': 'Carbon (Gloss)',
            'thickness': 3.0,
            'extrude_align': '中心に合わせる',
        })

    def _add_custom_dxf_row(self, init_data=None, trigger_update=True):
        d = init_data or {}
        idx_num = len(self.custom_dxf_entries) + 1
        mat_options = [
            'Carbon (Gloss)', 'Carbon (Semi-Gloss)', 'Styrofoam (Blue)', 'Wood (Brown)',
            'Ethylene Sheet (White)', 'Kevlar (Yellow)', 'OPP Film (Clear)', 'Default (Gray)'
        ]
        align_options = ['中心に合わせる', '根に合わせる', '端に合わせる']

        init_cx = str(d.get('x', '0.0'))
        init_cy = str(d.get('y', '0.0'))
        disp_x, disp_y = init_cx, init_cy
        if self._spar_coord_mode == 'grid':
            try:
                aoa = self.safe_float(getattr(self, 'base_aoa', 0.0), 0.0)
                gx, gy = self._chord_to_grid_xy(float(init_cx or 0.0), float(init_cy or 0.0), aoa)
                disp_x, disp_y = self._fmt_spar_coord(gx), self._fmt_spar_coord(gy)
            except ValueError:
                pass

        entry = {
            'active': PyVar(bool(d.get('active', True)), bool),
            'name': PyVar(str(d.get('name', f"Part_{idx_num}")), str),
            'dxf_path': PyVar(str(d.get('dxf_path', '')), str),
            'x': PyVar(disp_x, str),
            'y': PyVar(disp_y, str),
            '_chord_x': init_cx,
            '_chord_y': init_cy,
            'rotation': PyVar(str(d.get('rotation', '0.0')), str),
            'span_y': PyVar(str(d.get('span_y', '0.0')), str),
            'material': PyVar(str(d.get('material', 'Carbon (Gloss)')), str),
            'thickness': PyVar(str(d.get('thickness', '3.0')), str),
            'extrude_align': PyVar(str(d.get('extrude_align', '中心に合わせる')), str),
        }

        card = QGroupBox(f"外部パーツ #{idx_num}")
        card_lay = QGridLayout(card)
        card_lay.setContentsMargins(6, 10, 6, 6)
        card_lay.setSpacing(4)

        # Row 0: Active + Name + Delete
        chk_act = QCheckBox("有効")
        entry['active'].attach_widget(chk_act)
        txt_name = QLineEdit()
        txt_name.setPlaceholderText("パーツ名 (例: Mount)")
        entry['name'].attach_widget(txt_name)
        btn_del = QPushButton("削除")
        btn_del.setProperty("compact", "true")
        btn_del.setFixedWidth(48)
        btn_del.clicked.connect(lambda: self._remove_custom_dxf_row(entry))

        r0 = QHBoxLayout()
        r0.setSpacing(6)
        r0.addWidget(chk_act)
        r0.addWidget(QLabel("名前:"))
        r0.addWidget(txt_name, 1)
        r0.addWidget(btn_del)
        card_lay.addLayout(r0, 0, 0, 1, 6)

        # Row 1: DXF File
        txt_path = QLineEdit()
        txt_path.setPlaceholderText("DXFファイルパス")
        entry['dxf_path'].attach_widget(txt_path)
        btn_browse = QPushButton("...")
        btn_browse.setProperty("compact", "true")
        btn_browse.setFixedWidth(28)
        btn_browse.clicked.connect(lambda: self.browse_file(entry['dxf_path'], is_dxf=True))
        r1 = QHBoxLayout()
        r1.setSpacing(4)
        r1.addWidget(QLabel("DXF:"))
        r1.addWidget(txt_path, 1)
        r1.addWidget(btn_browse)
        card_lay.addLayout(r1, 1, 0, 1, 6)

        # Row 2: X, Y, Rotation (deg)
        txt_x = QLineEdit()
        entry['x'].attach_widget(txt_x)
        txt_y = QLineEdit()
        entry['y'].attach_widget(txt_y)
        txt_rot = QLineEdit()
        txt_rot.setToolTip("部品の回転角 (度, 反時計回りが正)")
        entry['rotation'].attach_widget(txt_rot)
        card_lay.addWidget(QLabel("X (mm):"), 2, 0, Qt.AlignRight)
        card_lay.addWidget(txt_x, 2, 1)
        card_lay.addWidget(QLabel("Y (mm):"), 2, 2, Qt.AlignRight)
        card_lay.addWidget(txt_y, 2, 3)
        card_lay.addWidget(QLabel("回転 (°):"), 2, 4, Qt.AlignRight)
        card_lay.addWidget(txt_rot, 2, 5)

        # Row 3: Span Y, Thickness, Extrude Align
        txt_sy = QLineEdit()
        entry['span_y'].attach_widget(txt_sy)
        txt_th = QLineEdit()
        entry['thickness'].attach_widget(txt_th)
        cmb_align = QComboBox()
        cmb_align.addItems(align_options)
        entry['extrude_align'].attach_widget(cmb_align)
        card_lay.addWidget(QLabel("スパンY (mm):"), 3, 0, Qt.AlignRight)
        card_lay.addWidget(txt_sy, 3, 1)
        card_lay.addWidget(QLabel("厚さ (mm):"), 3, 2, Qt.AlignRight)
        card_lay.addWidget(txt_th, 3, 3)
        card_lay.addWidget(QLabel("押出基準:"), 3, 4, Qt.AlignRight)
        card_lay.addWidget(cmb_align, 3, 5)

        # Row 4: Material
        cmb_mat = QComboBox()
        cmb_mat.addItems(mat_options)
        entry['material'].attach_widget(cmb_mat)
        card_lay.addWidget(QLabel("材質:"), 4, 0, Qt.AlignRight)
        card_lay.addWidget(cmb_mat, 4, 1, 1, 5)

        entry['widget'] = card
        self.custom_dxf_entries.append(entry)
        # Insert before trailing stretch
        self.custom_dxf_list_layout.insertWidget(self.custom_dxf_list_layout.count() - 1, card)

        # Connect live preview & list refresh
        for key in ('x', 'y'):
            entry[key].trace_add("write", lambda e=entry: self._on_custom_dxf_xy_edited(e))
        for key in ('active', 'name', 'dxf_path', 'span_y'):
            entry[key].trace_add("write", lambda *args: (None if self.is_updating_ui else (self.calculate_y_positions(), self.update_preview_fast())))
        for key in ('x', 'y', 'rotation', 'material', 'thickness', 'extrude_align'):
            entry[key].trace_add("write", lambda *args: (None if self.is_updating_ui else self.update_preview_fast()))

        if trigger_update and not self.is_updating_ui:
            self.calculate_y_positions()
            self.update_preview_fast()

    def _remove_custom_dxf_row(self, entry):
        if entry in self.custom_dxf_entries:
            self.custom_dxf_entries.remove(entry)
        w = entry.get('widget')
        if w is not None:
            self.custom_dxf_list_layout.removeWidget(w)
            w.deleteLater()
        # Re-number remaining cards
        for i, e in enumerate(self.custom_dxf_entries):
            if e.get('widget'):
                e['widget'].setTitle(f"外部パーツ #{i + 1}")
        if not self.is_updating_ui:
            self.calculate_y_positions()
            self.update_preview_fast()

    def _set_custom_dxf_parts_data(self, parts_list):
        if not hasattr(self, 'custom_dxf_list_layout'):
            return
        for e in list(self.custom_dxf_entries):
            w = e.get('widget')
            if w is not None:
                self.custom_dxf_list_layout.removeWidget(w)
                w.deleteLater()
        self.custom_dxf_entries.clear()
        for item in (parts_list or []):
            if isinstance(item, dict):
                self._add_custom_dxf_row(item, trigger_update=False)

    def get_custom_dxf_parts_data(self):
        out = []
        for i, e in enumerate(getattr(self, 'custom_dxf_entries', [])):
            cx_raw = e.get('_chord_x', e['x'].get())
            cy_raw = e.get('_chord_y', e['y'].get())
            out.append({
                'active': bool(e['active'].get()),
                'name': str(e['name'].get()).strip() or f"Part_{i + 1}",
                'dxf_path': str(e['dxf_path'].get()).strip(),
                'x': self.safe_float(cx_raw, 0.0),
                'y': self.safe_float(cy_raw, 0.0),
                'rotation': self.safe_float(e.get('rotation', '0.0'), 0.0),
                'span_y': self.safe_float(e['span_y'], 0.0),
                'material': str(e['material'].get() or 'Carbon (Gloss)'),
                'thickness': self.safe_float(e['thickness'], 3.0),
                'extrude_align': str(e['extrude_align'].get() or '中心に合わせる'),
            })
        return out

    def _build_stepped_plank_ui(self, parent_layout_widget):
        grp_sp = QGroupBox("プランク段付き設定")
        lay_sp = QVBoxLayout(grp_sp)
        lay_sp.setContentsMargins(6, 10, 6, 6)
        lay_sp.setSpacing(6)

        grid_frame = QWidget()
        grid = QGridLayout(grid_frame)
        grid.setContentsMargins(0, 4, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)

        headers = ["区間", "属性", "開始 (%)", "終了 (%)", "厚み (mm)", "線形遷移"]
        for col, h in enumerate(headers):
            lbl = QLabel(h)
            lbl.setFont(QFont("Arial", 8, QFont.Bold))
            align = Qt.AlignCenter if col in (0, 5) else (Qt.AlignLeft | Qt.AlignVCenter)
            grid.addWidget(lbl, 0, col, align)

        self._stepped_widgets = {}

        for i, name in enumerate(["A", "B", "C", "D", "E"]):
            row = i + 1
            d = self.plank_zone_vars[name]

            chk_act = QCheckBox(f"区間 {name}")
            d['act'].attach_widget(chk_act)
            grid.addWidget(chk_act, row, 0)

            cmb_type = QComboBox()
            cmb_type.addItems(["立体切り出し", "シート"])
            cmb_type.setFixedWidth(88)
            d['type'].attach_widget(cmb_type)
            grid.addWidget(cmb_type, row, 1)

            txt_start = QLineEdit()
            txt_start.setFixedWidth(52)
            d['start'].attach_widget(txt_start)
            grid.addWidget(txt_start, row, 2)

            txt_end = QLineEdit()
            txt_end.setFixedWidth(52)
            d['end'].attach_widget(txt_end)
            grid.addWidget(txt_end, row, 3)

            txt_thick = QLineEdit()
            txt_thick.setFixedWidth(52)
            d['thick'].attach_widget(txt_thick)
            grid.addWidget(txt_thick, row, 4)

            chk_linear = QCheckBox()
            d['linear'].attach_widget(chk_linear)
            chk_linear.setToolTip("隣接するプランク区間の厚さを線形に結ぶ（連続テーパー）")
            grid.addWidget(chk_linear, row, 5, Qt.AlignCenter)

            self._stepped_widgets[name] = {
                'chk_act': chk_act,
                'cmb_type': cmb_type,
                'txt_start': txt_start,
                'txt_end': txt_end,
                'txt_thick': txt_thick,
                'chk_linear': chk_linear
            }

            def make_update_row(n=name):
                def update_row(*a):
                    if not hasattr(self, '_stepped_widgets') or n not in self._stepped_widgets:
                        return
                    w = self._stepped_widgets[n]
                    row_act = bool(self.plank_zone_vars[n]['act'].get())
                    is_lin = bool(self.plank_zone_vars[n]['linear'].get())
                    w['cmb_type'].setEnabled(row_act)
                    w['txt_start'].setEnabled(row_act)
                    w['txt_end'].setEnabled(row_act)
                    w['chk_linear'].setEnabled(row_act)
                    w['txt_thick'].setEnabled(row_act and not is_lin)
                    if is_lin:
                        w['txt_thick'].setPlaceholderText("線形")
                    else:
                        w['txt_thick'].setPlaceholderText("")
                return update_row

            fn_row = make_update_row(name)
            d['linear'].trace_add("write", fn_row)
            d['act'].trace_add("write", fn_row)

        def update_all_stepped_states(*a):
            if not hasattr(self, '_stepped_widgets'):
                return
            for n in ["A", "B", "C", "D", "E"]:
                w = self._stepped_widgets[n]
                row_act = bool(self.plank_zone_vars[n]['act'].get())
                is_lin = bool(self.plank_zone_vars[n]['linear'].get())
                w['cmb_type'].setEnabled(row_act)
                w['txt_start'].setEnabled(row_act)
                w['txt_end'].setEnabled(row_act)
                w['chk_linear'].setEnabled(row_act)
                w['txt_thick'].setEnabled(row_act and not is_lin)
                if is_lin:
                    w['txt_thick'].setPlaceholderText("線形")
                else:
                    w['txt_thick'].setPlaceholderText("")

        update_all_stepped_states()

        lay_sp.addWidget(grid_frame)

        # プランクグループ（タブ最上部）に挿入
        idx_to_insert = 0
        lay = parent_layout_widget.layout()
        for idx in range(lay.count()):
            item = lay.itemAt(idx)
            if item and item.widget() and isinstance(item.widget(), QGroupBox) and "プランク" in item.widget().title() and "後縁" not in item.widget().title() and "ストリンガー" not in item.widget().title() and "段付き" not in item.widget().title():
                idx_to_insert = idx
                break
        lay.insertWidget(idx_to_insert, grp_sp)

    def _build_stringers_ui(self, parent_layout_widget):
        grp_str = QGroupBox("ストリンガー")
        grid = QGridLayout(grp_str)
        grid.setContentsMargins(6, 12, 6, 6)
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(4)

        headers = ["Act", "Pos(%)", "W(mm)", "D(mm)", "CapT", "CapW", "Plank一体", "DXF", "DXF Path", ""]
        for col, h in enumerate(headers):
            lbl = QLabel(h)
            lbl.setFont(QFont("Arial", 8, QFont.Bold))
            if h == "CapT":
                lbl.setToolTip("ストリンガー上に貼るカーボンキャップ厚み (mm)。\nリブ彫り込み深さは D + CapT となり、キャップ上面がリブ表面（プランク面）とツライチになります。")
            elif h == "CapW":
                lbl.setToolTip("カーボンキャップ幅 (mm)。ストリンガーと中心合わせで配置（空欄または0でストリンガー幅 W と同じ）。")
            grid.addWidget(lbl, 0, col)

        for i, name in enumerate(["A", "B", "C", "D", "E"]):
            row = i + 1
            d = self.str_vars[name]

            chk_act = QCheckBox(name)
            d['active'].attach_widget(chk_act)
            grid.addWidget(chk_act, row, 0)

            txt_pos = QLineEdit()
            txt_pos.setFixedWidth(48)
            d['pos'].attach_widget(txt_pos)
            grid.addWidget(txt_pos, row, 1)

            txt_w = QLineEdit()
            txt_w.setFixedWidth(38)
            d['w'].attach_widget(txt_w)
            grid.addWidget(txt_w, row, 2)

            txt_d = QLineEdit()
            txt_d.setFixedWidth(38)
            d['d'].attach_widget(txt_d)
            grid.addWidget(txt_d, row, 3)

            txt_cap = QLineEdit()
            txt_cap.setFixedWidth(38)
            txt_cap.setPlaceholderText("0.0")
            txt_cap.setToolTip("カーボンキャップ厚 (mm): 総彫り込み深さ = D + CapT")
            d['cap_t'].attach_widget(txt_cap)
            grid.addWidget(txt_cap, row, 4)

            txt_cap_w = QLineEdit()
            txt_cap_w.setFixedWidth(38)
            txt_cap_w.setPlaceholderText("=W")
            txt_cap_w.setToolTip("カーボンキャップ幅 (mm): ストリンガーと中心合わせ（空欄/0で W と同じ）")
            d['cap_w'].attach_widget(txt_cap_w)
            grid.addWidget(txt_cap_w, row, 5)

            chk_plank = QCheckBox()
            d['plank_int'].attach_widget(chk_plank)
            grid.addWidget(chk_plank, row, 6, Qt.AlignCenter)

            chk_use_dxf = QCheckBox()
            d['use_dxf'].attach_widget(chk_use_dxf)
            grid.addWidget(chk_use_dxf, row, 7, Qt.AlignCenter)

            txt_dxf = QLineEdit()
            d['dxf'].attach_widget(txt_dxf)
            grid.addWidget(txt_dxf, row, 8)

            btn_browse = QPushButton("...")
            btn_browse.setFixedWidth(28)
            btn_browse.clicked.connect(lambda checked=False, v=d['dxf']: self.browse_file(v, is_dxf=True))
            grid.addWidget(btn_browse, row, 9)

        parent_layout_widget.layout().insertWidget(
            parent_layout_widget.layout().count() - 1, grp_str
        )

        # 局所ストリンガー (スパン範囲指定 × 6)
        grp_lstr = QGroupBox("局所ストリンガー (スパン範囲指定)")
        l_vbox = QVBoxLayout(grp_lstr)
        l_vbox.setContentsMargins(6, 10, 6, 6)
        l_vbox.setSpacing(4)

        lbl_lstr_note = QLabel("指定したスパン Y 範囲 (mm) 内のリブにのみ配置（空欄側は制限なし。中央翼で正の範囲は左右対称）")
        lbl_lstr_note.setStyleSheet("color: #6b7280; font-size: 11px;")
        lbl_lstr_note.setWordWrap(True)
        l_vbox.addWidget(lbl_lstr_note)

        lgrid = QGridLayout()
        lgrid.setContentsMargins(0, 0, 0, 0)
        lgrid.setHorizontalSpacing(4)
        lgrid.setVerticalSpacing(4)

        l_headers = ["Act", "Pos(%)", "W(mm)", "D(mm)", "CapT", "CapW", "開始Y", "終了Y", "Plank一体", "DXF", "DXF Path", ""]
        for col, h in enumerate(l_headers):
            lbl = QLabel(h)
            lbl.setFont(QFont("Arial", 8, QFont.Bold))
            if h == "CapT":
                lbl.setToolTip("ストリンガー上に貼るカーボンキャップ厚み (mm)。\nリブ彫り込み深さは D + CapT となり、キャップ上面がリブ表面（プランク面）とツライチになります。")
            elif h == "CapW":
                lbl.setToolTip("カーボンキャップ幅 (mm)。ストリンガーと中心合わせで配置（空欄または0でストリンガー幅 W と同じ）。")
            lgrid.addWidget(lbl, 0, col)

        for row_idx in range(1, 7):
            key_i = str(row_idx)
            d = self.local_str_vars[key_i]

            chk_act = QCheckBox(f"L{row_idx}")
            d['active'].attach_widget(chk_act)
            lgrid.addWidget(chk_act, row_idx, 0)

            txt_pos = QLineEdit()
            txt_pos.setFixedWidth(44)
            d['pos'].attach_widget(txt_pos)
            lgrid.addWidget(txt_pos, row_idx, 1)

            txt_w = QLineEdit()
            txt_w.setFixedWidth(34)
            d['w'].attach_widget(txt_w)
            lgrid.addWidget(txt_w, row_idx, 2)

            txt_d = QLineEdit()
            txt_d.setFixedWidth(34)
            d['d'].attach_widget(txt_d)
            lgrid.addWidget(txt_d, row_idx, 3)

            txt_cap = QLineEdit()
            txt_cap.setFixedWidth(34)
            txt_cap.setPlaceholderText("0.0")
            txt_cap.setToolTip("カーボンキャップ厚 (mm): 総彫り込み深さ = D + CapT")
            d['cap_t'].attach_widget(txt_cap)
            lgrid.addWidget(txt_cap, row_idx, 4)

            txt_cap_w = QLineEdit()
            txt_cap_w.setFixedWidth(34)
            txt_cap_w.setPlaceholderText("=W")
            txt_cap_w.setToolTip("カーボンキャップ幅 (mm): ストリンガーと中心合わせ（空欄/0で W と同じ）")
            d['cap_w'].attach_widget(txt_cap_w)
            lgrid.addWidget(txt_cap_w, row_idx, 5)

            txt_ys = QLineEdit()
            txt_ys.setFixedWidth(44)
            txt_ys.setPlaceholderText("mm")
            d['y_start'].attach_widget(txt_ys)
            lgrid.addWidget(txt_ys, row_idx, 6)

            txt_ye = QLineEdit()
            txt_ye.setFixedWidth(44)
            txt_ye.setPlaceholderText("mm")
            d['y_end'].attach_widget(txt_ye)
            lgrid.addWidget(txt_ye, row_idx, 7)

            chk_plank = QCheckBox()
            d['plank_int'].attach_widget(chk_plank)
            lgrid.addWidget(chk_plank, row_idx, 8, Qt.AlignCenter)

            chk_use_dxf = QCheckBox()
            d['use_dxf'].attach_widget(chk_use_dxf)
            lgrid.addWidget(chk_use_dxf, row_idx, 9, Qt.AlignCenter)

            txt_dxf = QLineEdit()
            d['dxf'].attach_widget(txt_dxf)
            lgrid.addWidget(txt_dxf, row_idx, 10)

            btn_browse = QPushButton("...")
            btn_browse.setFixedWidth(28)
            btn_browse.clicked.connect(lambda checked=False, v=d['dxf']: self.browse_file(v, is_dxf=True))
            lgrid.addWidget(btn_browse, row_idx, 11)

        l_vbox.addLayout(lgrid)
        parent_layout_widget.layout().insertWidget(
            parent_layout_widget.layout().count() - 1, grp_lstr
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

        # 2. Jig CNC Settings
        grp_jig_cam = QGroupBox("Jig CNC Settings (ジグ切削設定)")
        form_jig_cam = QFormLayout(grp_jig_cam)
        form_jig_cam.setContentsMargins(8, 14, 8, 8)

        txt_jstep = QLineEdit()
        if 'jig_cam_stepdown' in self.pm.vars:
            var_sd = self.pm.vars['jig_cam_stepdown']
            txt_jstep.setText(str(var_sd.get()))
            txt_jstep.textChanged.connect(lambda val: (var_sd.set(val), self.update_preview_fast() if hasattr(self, 'update_preview_fast') else None))
            var_sd.changed.connect(lambda v: txt_jstep.setText(str(v)) if txt_jstep.text() != str(v) else None)
        form_jig_cam.addRow("切込み深さ Stepdown (mm):", txt_jstep)

        chk_jmark_act = QCheckBox("印字（マーキング彫刻）を行う")
        txt_jmark_d = QLineEdit()
        txt_jmark_f = QLineEdit()

        def _sync_jig_mark_enabled(is_on: bool):
            txt_jmark_d.setEnabled(bool(is_on))
            txt_jmark_f.setEnabled(bool(is_on))

        if 'jig_cam_marking_act' in self.pm.vars:
            var_ma = self.pm.vars['jig_cam_marking_act']
            chk_jmark_act.setChecked(bool(var_ma.get()))
            _sync_jig_mark_enabled(bool(var_ma.get()))
            def _on_jmark_toggled(checked):
                if bool(var_ma.get()) != bool(checked):
                    var_ma.set(bool(checked))
                _sync_jig_mark_enabled(bool(checked))
                if hasattr(self, 'update_preview_fast'):
                    self.update_preview_fast()
            def _on_jmark_var_changed(v):
                b = bool(v)
                if chk_jmark_act.isChecked() != b:
                    chk_jmark_act.setChecked(b)
                _sync_jig_mark_enabled(b)
            chk_jmark_act.toggled.connect(_on_jmark_toggled)
            var_ma.changed.connect(_on_jmark_var_changed)
        form_jig_cam.addRow("", chk_jmark_act)

        if 'jig_cam_marking_depth' in self.pm.vars:
            var_md = self.pm.vars['jig_cam_marking_depth']
            txt_jmark_d.setText(str(var_md.get()))
            txt_jmark_d.textChanged.connect(lambda val: (var_md.set(val), self.update_preview_fast() if hasattr(self, 'update_preview_fast') else None))
            var_md.changed.connect(lambda v: txt_jmark_d.setText(str(v)) if txt_jmark_d.text() != str(v) else None)
        form_jig_cam.addRow("マーキング彫刻深さ (mm):", txt_jmark_d)

        if 'jig_cam_marking_feed' in self.pm.vars:
            var_mf = self.pm.vars['jig_cam_marking_feed']
            txt_jmark_f.setText(str(var_mf.get()))
            txt_jmark_f.textChanged.connect(lambda val: (var_mf.set(val), self.update_preview_fast() if hasattr(self, 'update_preview_fast') else None))
            var_mf.changed.connect(lambda v: txt_jmark_f.setText(str(v)) if txt_jmark_f.text() != str(v) else None)
        form_jig_cam.addRow("マーキング送り速度 (mm/min):", txt_jmark_f)

        layout.addWidget(grp_jig_cam)

        # 3. CNC Selection UI
        self.create_cnc_selection_ui(container)

        # Export G-Code Button
        btn_gcode = QPushButton("Export G-Code")
        set_button_cta(btn_gcode, "orange")
        btn_gcode.setStyleSheet("padding: 7px;")
        btn_gcode.clicked.connect(self.export_gcode_all)
        layout.addWidget(btn_gcode)

        # Direct Launch to C++ G-code Nester
        btn_nester = QPushButton("G-code Nester (C++) で並べる")
        set_button_cta(btn_nester, "blue")
        btn_nester.setStyleSheet("padding: 7px;")
        btn_nester.setToolTip("CNCタブで選択中のパーツ（リブ・カーボンリブ・ジグ・後縁バルサ・桁穴バルサ）の G-code を生成して C++ G-code Nester へ直接転送します")
        btn_nester.clicked.connect(self.launch_gcode_nester)
        layout.addWidget(btn_nester)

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
        set_button_cta(btn_foam_py, "green")
        btn_foam_py.setStyleSheet("padding: 7px;")
        btn_foam_py.clicked.connect(self.open_in_foam_cam_pyside)
        parent_container.layout().insertWidget(1, btn_foam_py)

        btn_foam_cpp = QPushButton("Foam CAMを開く (C++ 高速版)")
        set_button_cta(btn_foam_cpp, "blue")
        btn_foam_cpp.setStyleSheet("padding: 7px;")
        btn_foam_cpp.clicked.connect(self.open_in_foam_cam_cpp)
        parent_container.layout().insertWidget(2, btn_foam_cpp)

    def _build_dxf_tab_custom(self, parent_container):
        self.create_dxf_selection_ui(parent_container)

        if 'dxf_output_target' in self.pm.vars:
            def _on_target_changed(val):
                if val == 'リブのみ':
                    self._set_dxf_selection_by_filter('rib')
                elif val == 'リブ全種':
                    self._set_dxf_selection_by_filter('ribs_all')
                elif val == 'ジグのみ':
                    self._set_dxf_selection_by_filter('jig')
                elif val == 'カーボンのみ':
                    self._set_dxf_selection_by_filter('carbon')
                elif val == '後縁バルサのみ':
                    self._set_dxf_selection_by_filter('te_balsa')
                elif val == 'すべて':
                    self._set_dxf_selection_by_filter('all')
            self.pm.vars['dxf_output_target'].changed.connect(_on_target_changed)

        btn_dxf = QPushButton("Export DXF")
        set_button_cta(btn_dxf, "green")
        btn_dxf.setStyleSheet("padding: 7px;")
        btn_dxf.clicked.connect(self.export_dxf)
        parent_container.layout().insertWidget(
            parent_container.layout().count() - 1, btn_dxf
        )

    def _build_export3d_tab_custom(self, parent_container):
        btn_obj = QPushButton("Export 3D Models (STEP / 3MF / STL / OBJ / GLB)")
        set_button_cta(btn_obj, "violet")
        btn_obj.setStyleSheet("padding: 7px;")
        btn_obj.clicked.connect(self.export_obj)
        parent_container.layout().insertWidget(
            parent_container.layout().count() - 1, btn_obj
        )

        btn_w_py = QPushButton("Export Weight Report")
        set_button_cta(btn_w_py, "amber")
        btn_w_py.setStyleSheet("padding: 7px;")
        btn_w_py.clicked.connect(self.open_weight_window_pyside)
        parent_container.layout().insertWidget(
            parent_container.layout().count() - 1, btn_w_py
        )

        btn_specs_export = QPushButton("Export Station Specs (諸元表)")
        set_button_cta(btn_specs_export, "emerald")
        btn_specs_export.setStyleSheet("padding: 7px;")
        btn_specs_export.clicked.connect(self.open_station_specs_dialog)
        parent_container.layout().insertWidget(
            parent_container.layout().count() - 1, btn_specs_export
        )

    def _build_jig_tab_custom(self, parent_container):
        grp_ctrl = QGroupBox("ジグベース・ジグ足設定（初期値ファイル管理）")
        ctrl_lay = QVBoxLayout(grp_ctrl)
        ctrl_lay.setContentsMargins(8, 14, 8, 8)
        ctrl_lay.setSpacing(6)

        lbl_warn = QLabel(
            "⚠ ジグベース・ジグ足の寸法は標準冶具の共通設定です。変更しようとすると警告が表示され、\n"
            "保存先は個別の翼設定ファイルではなく初期値ファイル (default_params.json) になります。"
        )
        lbl_warn.setWordWrap(True)
        lbl_warn.setStyleSheet("font-size: 11px; color: #f59e0b;")
        ctrl_lay.addWidget(lbl_warn)

        row = QHBoxLayout()
        row.setSpacing(6)

        self.lbl_jig_default_status = QLabel("🔒 保護中（編集するにはロック解除が必要）")
        self.lbl_jig_default_status.setStyleSheet("font-size: 11px; font-weight: bold;")
        row.addWidget(self.lbl_jig_default_status, 1)

        self.btn_jig_default_unlock = QPushButton("変更を許可...")
        self.btn_jig_default_unlock.clicked.connect(self._on_toggle_jig_default_lock_clicked)
        row.addWidget(self.btn_jig_default_unlock)

        self.btn_jig_default_save = QPushButton("初期値ファイルに保存")
        set_button_cta(self.btn_jig_default_save, "green")
        self.btn_jig_default_save.setToolTip("ジグベース・ジグ足設定を default_params.json に保存します")
        self.btn_jig_default_save.clicked.connect(lambda: self.save_jig_defaults_to_default_file(show_dialog=True))
        row.addWidget(self.btn_jig_default_save)

        self.btn_jig_default_reload = QPushButton("初期値から再読込")
        self.btn_jig_default_reload.setToolTip("default_params.json からジグベース・ジグ足設定を読み直します")
        self.btn_jig_default_reload.clicked.connect(self.reload_jig_defaults_from_default_file)
        row.addWidget(self.btn_jig_default_reload)

        ctrl_lay.addLayout(row)

        tab_lay = parent_container.layout()
        insert_idx = max(0, tab_lay.count() - 1)
        grp_base = self.pm.obj.groups_frames.get('ジグベース諸元（初期値ファイル）')
        if grp_base is not None:
            found_idx = tab_lay.indexOf(grp_base)
            if found_idx >= 0:
                insert_idx = found_idx
        tab_lay.insertWidget(insert_idx, grp_ctrl)

        self._jig_default_guard_filter = _JigDefaultGuardFilter(self, self)
        self._jig_default_edit_widgets = []
        for k in JIG_DEFAULT_CONFIG_KEYS:
            var = self.pm.vars.get(k)
            w = getattr(var, '_widget', None) if var is not None else None
            if isinstance(w, QLineEdit):
                w.setToolTip("変更するには警告確認のうえロック解除してください（保存先: default_params.json）")
                w.installEventFilter(self._jig_default_guard_filter)
                self._jig_default_edit_widgets.append(w)

        self._set_jig_defaults_unlocked(False)

    def _set_jig_defaults_unlocked(self, unlocked: bool):
        self._jig_defaults_unlocked = bool(unlocked)
        for w in getattr(self, '_jig_default_edit_widgets', []):
            w.setReadOnly(not self._jig_defaults_unlocked)
            if self._jig_defaults_unlocked:
                w.setStyleSheet("border: 1px solid #f59e0b;")
            else:
                w.setStyleSheet("border: 1px dashed #64748b;")
        if hasattr(self, 'lbl_jig_default_status'):
            if self._jig_defaults_unlocked:
                self.lbl_jig_default_status.setText("🔓 ロック解除中（保存先: default_params.json）")
                self.lbl_jig_default_status.setStyleSheet("font-size: 11px; font-weight: bold; color: #f59e0b;")
            else:
                self.lbl_jig_default_status.setText("🔒 保護中（変更時警告・保存先: default_params.json）")
                self.lbl_jig_default_status.setStyleSheet("font-size: 11px; font-weight: bold; color: #94a3b8;")
        if hasattr(self, 'btn_jig_default_unlock'):
            self.btn_jig_default_unlock.setText("ロックする" if self._jig_defaults_unlocked else "変更を許可...")

    def _on_toggle_jig_default_lock_clicked(self):
        if self._jig_defaults_unlocked:
            self._set_jig_defaults_unlocked(False)
        else:
            self._prompt_unlock_jig_defaults()

    def _prompt_unlock_jig_defaults(self, target_widget=None):
        if self._jig_defaults_unlocked or getattr(self, '_jig_unlock_prompt_open', False):
            return
        self._jig_unlock_prompt_open = True
        try:
            ans = QMessageBox.warning(
                self,
                "ジグ共通寸法の変更警告",
                "ジグベース・ジグ足の寸法は標準冶具の共通設定であり、通常は変更しません。\n"
                "ここで変更した設定の保存先は、個別の翼設定ファイルではなく初期値ファイル (default_params.json) になります。\n\n"
                "編集を許可しますか？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if ans == QMessageBox.Yes:
                self._set_jig_defaults_unlocked(True)
                if isinstance(target_widget, QLineEdit):
                    target_widget.setFocus()
                    target_widget.selectAll()
            else:
                self._set_jig_defaults_unlocked(False)
                if isinstance(target_widget, QLineEdit):
                    target_widget.clearFocus()
        finally:
            self._jig_unlock_prompt_open = False

    def save_jig_defaults_to_default_file(self, show_dialog=True):
        """ジグベース・ジグ足設定のみを初期値ファイル (default_params.json) に保存する。"""
        label_map = {p['id']: p.get('label', p['id']) for p in BATCH_PARAMS}
        updates = {}
        for k in JIG_DEFAULT_CONFIG_KEYS:
            var = self.pm.vars.get(k) if hasattr(self, 'pm') else None
            if var is None:
                continue
            raw = str(var.get()).strip()
            if raw == "":
                updates[k] = ""
            else:
                try:
                    updates[k] = float(raw)
                except ValueError:
                    QMessageBox.warning(
                        self,
                        "入力エラー",
                        f"「{label_map.get(k, k)}」に不正な数値が入力されています: {raw}",
                    )
                    return False

        try:
            defaults = load_default_params()
            if not isinstance(defaults, dict):
                defaults = {}
            defaults.update(updates)
            target_path = get_default_config_path()
            path = save_default_params(defaults, filepath=target_path)
            refresh_param_defaults(path)
            self._last_saved_jig_defaults = self._get_jig_defaults_snapshot()
            self._set_jig_defaults_unlocked(False)
            self.update_preview_full()
            if show_dialog:
                QMessageBox.information(
                    self,
                    "初期値ファイル保存",
                    f"ジグベース・ジグ足設定を初期値ファイルに保存しました:\n{path}",
                )
            return True
        except Exception as e:
            QMessageBox.warning(self, "エラー", f"初期値ファイルへの保存に失敗しました:\n{e}")
            return False

    def reload_jig_defaults_from_default_file(self):
        """初期値ファイル (default_params.json) からジグベース・ジグ足設定のみを再読み込みする。"""
        defaults = load_default_params()
        if not defaults:
            QMessageBox.warning(self, "初期値再読み込み", "初期値設定ファイルが見つかりません。")
            return
        self.is_updating_ui = True
        try:
            for k in JIG_DEFAULT_CONFIG_KEYS:
                if k in self.pm.vars and k in defaults:
                    self.pm.vars[k].set(defaults[k])
        finally:
            self.is_updating_ui = False
        self._last_saved_jig_defaults = self._get_jig_defaults_snapshot()
        self._set_jig_defaults_unlocked(False)
        self.update_preview_full()

    # --- DXF & CNC 選択リスト UI ---
    def create_dxf_selection_ui(self, parent_widget):
        grp = QGroupBox("Rib/Jig Export Selection")
        lay = QVBoxLayout(grp)
        lay.setContentsMargins(6, 12, 6, 6)

        btn_grid = QWidget()
        btn_grid_lay = QGridLayout(btn_grid)
        btn_grid_lay.setContentsMargins(0, 0, 0, 0)
        btn_grid_lay.setSpacing(4)

        btn_all = QPushButton("全選択")
        btn_all.setToolTip("すべての項目を選択")
        btn_all.clicked.connect(lambda: self._set_dxf_selection_by_filter('all'))
        btn_none = QPushButton("全解除")
        btn_none.setToolTip("すべての選択を解除")
        btn_none.clicked.connect(lambda: self._set_dxf_selection_by_filter('none'))
        btn_ribs_all = QPushButton("リブ全種")
        btn_ribs_all.setToolTip("通常リブとカーボンリブを選択")
        btn_ribs_all.clicked.connect(lambda: self._set_dxf_selection_by_filter('ribs_all'))

        btn_rib = QPushButton("通常リブのみ")
        btn_rib.setToolTip("通常リブのみ選択")
        btn_rib.clicked.connect(lambda: self._set_dxf_selection_by_filter('rib'))
        btn_jig = QPushButton("ジグのみ")
        btn_jig.setToolTip("ジグのみ選択")
        btn_jig.clicked.connect(lambda: self._set_dxf_selection_by_filter('jig'))
        btn_carbon = QPushButton("CFRPのみ")
        btn_carbon.setToolTip("カーボンリブのみ選択")
        btn_carbon.clicked.connect(lambda: self._set_dxf_selection_by_filter('carbon'))
        btn_balsa = QPushButton("後縁バルサ")
        btn_balsa.setToolTip("後縁バルサのみ選択")
        btn_balsa.clicked.connect(lambda: self._set_dxf_selection_by_filter('te_balsa'))
        btn_sbalsa = QPushButton("桁穴バルサ")
        btn_sbalsa.setToolTip("桁穴バルサのみ選択")
        btn_sbalsa.clicked.connect(lambda: self._set_dxf_selection_by_filter('spar_balsa'))
        btn_balsa_all = QPushButton("バルサ全種")
        btn_balsa_all.setToolTip("後縁バルサと桁穴バルサを選択")
        btn_balsa_all.clicked.connect(lambda: self._set_dxf_selection_by_filter('balsa_all'))

        btn_grid_lay.addWidget(btn_all, 0, 0)
        btn_grid_lay.addWidget(btn_none, 0, 1)
        btn_grid_lay.addWidget(btn_ribs_all, 0, 2)
        btn_grid_lay.addWidget(btn_rib, 1, 0)
        btn_grid_lay.addWidget(btn_jig, 1, 1)
        btn_grid_lay.addWidget(btn_carbon, 1, 2)
        btn_grid_lay.addWidget(btn_balsa, 2, 0)
        btn_grid_lay.addWidget(btn_sbalsa, 2, 1)
        btn_grid_lay.addWidget(btn_balsa_all, 2, 2)
        lay.addWidget(btn_grid)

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

    def _set_dxf_selection_by_filter(self, filter_type):
        for key, var in self.dxf_selection_vars.items():
            if filter_type == 'all':
                var.set(True)
            elif filter_type == 'none':
                var.set(False)
            elif filter_type == 'ribs_all':
                var.set(key.startswith('rib___') or key.startswith('carbon_'))
            elif filter_type == 'rib':
                var.set(key.startswith('rib___'))
            elif filter_type == 'carbon':
                var.set(key.startswith('carbon_'))
            elif filter_type == 'jig':
                var.set(key.startswith('jig_'))
            elif filter_type == 'te_balsa':
                var.set(key.startswith('te_balsa_'))
            elif filter_type == 'spar_balsa':
                var.set(key.startswith('spar_balsa_'))
            elif filter_type == 'balsa_all':
                var.set(key.startswith('te_balsa_') or key.startswith('spar_balsa_'))

    def _set_all_dxf_selection(self, state):
        self._set_dxf_selection_by_filter('all' if state else 'none')

    def _add_collapsible_selection_section(self, parent_layout, state_key, title, count_label, vars_list, default_expanded=False):
        """カテゴリ別折りたたみセクション（ヘッダに開閉トグル＋カテゴリ全選択/解除ボタン）を追加し、bodyレイアウトを返す。"""
        if not hasattr(self, '_selection_section_expanded'):
            self._selection_section_expanded = {}
        is_exp = self._selection_section_expanded.get(state_key, default_expanded)

        wrapper = QWidget()
        w_lay = QVBoxLayout(wrapper)
        w_lay.setContentsMargins(0, 2, 0, 2)
        w_lay.setSpacing(2)

        hdr = QWidget()
        h_lay = QHBoxLayout(hdr)
        h_lay.setContentsMargins(0, 0, 0, 0)
        h_lay.setSpacing(4)

        btn_toggle = QPushButton(f"{'▼' if is_exp else '▶'} {title} ({count_label})")
        btn_toggle.setStyleSheet("text-align: left; font-weight: bold; padding: 3px 6px;")
        h_lay.addWidget(btn_toggle, 1)

        btn_all = QPushButton("全")
        btn_all.setFixedWidth(28)
        btn_all.setToolTip(f"{title} をすべて選択")
        btn_none = QPushButton("解")
        btn_none.setFixedWidth(28)
        btn_none.setToolTip(f"{title} をすべて解除")
        h_lay.addWidget(btn_all)
        h_lay.addWidget(btn_none)
        w_lay.addWidget(hdr)

        body = QWidget()
        b_lay = QVBoxLayout(body)
        b_lay.setContentsMargins(10, 2, 2, 4)
        b_lay.setSpacing(2)
        body.setVisible(is_exp)
        w_lay.addWidget(body)

        def _toggle():
            nxt = not body.isVisible()
            body.setVisible(nxt)
            self._selection_section_expanded[state_key] = nxt
            btn_toggle.setText(f"{'▼' if nxt else '▶'} {title} ({count_label})")

        btn_toggle.clicked.connect(_toggle)
        btn_all.clicked.connect(lambda: [v.set(True) for v in vars_list])
        btn_none.clicked.connect(lambda: [v.set(False) for v in vars_list])

        parent_layout.addWidget(wrapper)
        return b_lay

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
            all_items = [it for it in list(self.preview_items) + list(getattr(self, 'export_balsa_items', [])) if it['type'] != 'custom_dxf']
            ribs = [it for it in all_items if it['type'] == 'rib']
            carbons = [it for it in all_items if it['type'] == 'carbon']
            te_balsas = [it for it in all_items if it['type'] == 'te_balsa']
            spar_balsas = [it for it in all_items if it['type'] == 'spar_balsa']
            jigs = [it for it in all_items if it['type'] == 'jig']

            if ribs:
                sec_vars = []
                b_lay = self._add_collapsible_selection_section(self.dxf_scroll_layout, 'dxf_rib', '通常リブ', f"{len(ribs)}枚", sec_vars, default_expanded=True)
                for item in ribs:
                    key = f"rib___{item['idx']}"
                    var = PyVar(prev_selections.get(key, True), bool)
                    self.dxf_selection_vars[key] = var
                    sec_vars.append(var)
                    chk = QCheckBox(item['label'])
                    var.attach_widget(chk)
                    b_lay.addWidget(chk)

            if carbons:
                sec_vars = []
                b_lay = self._add_collapsible_selection_section(self.dxf_scroll_layout, 'dxf_carbon', 'カーボンリブ', f"{len(carbons)}枚", sec_vars, default_expanded=False)
                for item in carbons:
                    key = f"carbon_{item['loc']}_{item['pos']}_{item['idx']}"
                    var = PyVar(prev_selections.get(key, True), bool)
                    self.dxf_selection_vars[key] = var
                    sec_vars.append(var)
                    chk = QCheckBox(item['label'])
                    var.attach_widget(chk)
                    b_lay.addWidget(chk)

            if te_balsas:
                sec_vars = []
                b_lay = self._add_collapsible_selection_section(self.dxf_scroll_layout, 'dxf_te_balsa', '後縁バルサ (RootSide / TipSide)', f"{len(te_balsas)}リブ×2枚", sec_vars, default_expanded=False)
                for item in te_balsas:
                    row = QWidget()
                    r_lay = QHBoxLayout(row)
                    r_lay.setContentsMargins(0, 0, 0, 0)
                    r_lay.setSpacing(6)
                    lbl = QLabel(item['label'])
                    r_lay.addWidget(lbl, 1)
                    legacy_val = prev_selections.get(f"te_balsa_{item['idx']}", True)
                    for side, stxt in (('rootside', 'RootSide'), ('tipside', 'TipSide')):
                        key = f"te_balsa_{item['idx']}_{side}"
                        var = PyVar(prev_selections.get(key, legacy_val), bool)
                        self.dxf_selection_vars[key] = var
                        sec_vars.append(var)
                        chk = QCheckBox(stxt)
                        var.attach_widget(chk)
                        r_lay.addWidget(chk)
                    b_lay.addWidget(row)

            if spar_balsas:
                sec_vars = []
                b_lay = self._add_collapsible_selection_section(self.dxf_scroll_layout, 'dxf_spar_balsa', '桁穴バルサ', f"{len(spar_balsas)}リブ", sec_vars, default_expanded=False)
                for item in spar_balsas:
                    key = f"spar_balsa_{item['idx']}"
                    var = PyVar(prev_selections.get(key, True), bool)
                    self.dxf_selection_vars[key] = var
                    sec_vars.append(var)
                    chk = QCheckBox(item['label'])
                    var.attach_widget(chk)
                    b_lay.addWidget(chk)

            if jigs:
                sec_vars = []
                b_lay = self._add_collapsible_selection_section(self.dxf_scroll_layout, 'dxf_jig', 'ジグ', f"{len(jigs)}個", sec_vars, default_expanded=False)
                for item in jigs:
                    key = f"jig_{item['jig_idx']}"
                    var = PyVar(prev_selections.get(key, True), bool)
                    self.dxf_selection_vars[key] = var
                    sec_vars.append(var)
                    chk = QCheckBox(item['label'])
                    var.attach_widget(chk)
                    b_lay.addWidget(chk)

            self.dxf_scroll_layout.addStretch()

    def create_cnc_selection_ui(self, parent_widget):
        grp = QGroupBox("Rib/Jig CNC Export Selection")
        lay = QVBoxLayout(grp)
        lay.setContentsMargins(6, 12, 6, 6)

        btn_grid = QWidget()
        btn_grid_lay = QGridLayout(btn_grid)
        btn_grid_lay.setContentsMargins(0, 0, 0, 0)
        btn_grid_lay.setSpacing(4)

        btn_all = QPushButton("全選択")
        btn_all.setToolTip("すべての項目を選択")
        btn_all.clicked.connect(lambda: self._set_cnc_selection_by_filter('all'))
        btn_none = QPushButton("全解除")
        btn_none.setToolTip("すべての選択を解除")
        btn_none.clicked.connect(lambda: self._set_cnc_selection_by_filter('none'))
        btn_ribs_all = QPushButton("リブ全種")
        btn_ribs_all.setToolTip("通常リブとカーボンリブを選択")
        btn_ribs_all.clicked.connect(lambda: self._set_cnc_selection_by_filter('ribs_all'))

        btn_rib = QPushButton("通常リブのみ")
        btn_rib.setToolTip("通常リブのみ選択")
        btn_rib.clicked.connect(lambda: self._set_cnc_selection_by_filter('rib'))
        btn_jig = QPushButton("ジグのみ")
        btn_jig.setToolTip("ジグのみ選択")
        btn_jig.clicked.connect(lambda: self._set_cnc_selection_by_filter('jig'))
        btn_carbon = QPushButton("CFRPのみ")
        btn_carbon.setToolTip("カーボンリブのみ選択")
        btn_carbon.clicked.connect(lambda: self._set_cnc_selection_by_filter('carbon'))
        btn_balsa = QPushButton("後縁バルサ")
        btn_balsa.setToolTip("後縁バルサのみ選択")
        btn_balsa.clicked.connect(lambda: self._set_cnc_selection_by_filter('te_balsa'))
        btn_sbalsa = QPushButton("桁穴バルサ")
        btn_sbalsa.setToolTip("桁穴バルサのみ選択")
        btn_sbalsa.clicked.connect(lambda: self._set_cnc_selection_by_filter('spar_balsa'))
        btn_balsa_all = QPushButton("バルサ全種")
        btn_balsa_all.setToolTip("後縁バルサと桁穴バルサを選択")
        btn_balsa_all.clicked.connect(lambda: self._set_cnc_selection_by_filter('balsa_all'))

        btn_grid_lay.addWidget(btn_all, 0, 0)
        btn_grid_lay.addWidget(btn_none, 0, 1)
        btn_grid_lay.addWidget(btn_ribs_all, 0, 2)
        btn_grid_lay.addWidget(btn_rib, 1, 0)
        btn_grid_lay.addWidget(btn_jig, 1, 1)
        btn_grid_lay.addWidget(btn_carbon, 1, 2)
        btn_grid_lay.addWidget(btn_balsa, 2, 0)
        btn_grid_lay.addWidget(btn_sbalsa, 2, 1)
        btn_grid_lay.addWidget(btn_balsa_all, 2, 2)
        lay.addWidget(btn_grid)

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

    def _set_cnc_selection_by_filter(self, filter_type):
        for key, var in self.cnc_selection_vars.items():
            if filter_type == 'all':
                var.set(True)
            elif filter_type == 'none':
                var.set(False)
            elif filter_type == 'ribs_all':
                var.set(key.startswith('rib___') or key.startswith('carbon_'))
            elif filter_type == 'rib':
                var.set(key.startswith('rib___'))
            elif filter_type == 'carbon':
                var.set(key.startswith('carbon_'))
            elif filter_type == 'jig':
                var.set(key.startswith('jig_'))
            elif filter_type == 'te_balsa':
                var.set(key.startswith('te_balsa_'))
            elif filter_type == 'spar_balsa':
                var.set(key.startswith('spar_balsa_'))
            elif filter_type == 'balsa_all':
                var.set(key.startswith('te_balsa_') or key.startswith('spar_balsa_'))

    def _set_all_cnc_selection(self, state):
        self._set_cnc_selection_by_filter('all' if state else 'none')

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
            all_items = [it for it in list(self.preview_items) + list(getattr(self, 'export_balsa_items', [])) if it['type'] != 'custom_dxf']
            ribs = [it for it in all_items if it['type'] == 'rib']
            carbons = [it for it in all_items if it['type'] == 'carbon']
            te_balsas = [it for it in all_items if it['type'] == 'te_balsa']
            spar_balsas = [it for it in all_items if it['type'] == 'spar_balsa']
            jigs = [it for it in all_items if it['type'] == 'jig']

            if ribs:
                sec_vars = []
                b_lay = self._add_collapsible_selection_section(self.cnc_scroll_layout, 'cnc_rib', '通常リブ', f"{len(ribs)}枚", sec_vars, default_expanded=True)
                for item in ribs:
                    key = f"rib___{item['idx']}"
                    var = PyVar(prev_selections.get(key, True), bool)
                    self.cnc_selection_vars[key] = var
                    sec_vars.append(var)
                    chk = QCheckBox(item['label'])
                    var.attach_widget(chk)
                    b_lay.addWidget(chk)

            if carbons:
                sec_vars = []
                b_lay = self._add_collapsible_selection_section(self.cnc_scroll_layout, 'cnc_carbon', 'カーボンリブ', f"{len(carbons)}枚", sec_vars, default_expanded=False)
                for item in carbons:
                    key = f"carbon_{item['loc']}_{item['pos']}_{item['idx']}"
                    var = PyVar(prev_selections.get(key, True), bool)
                    self.cnc_selection_vars[key] = var
                    sec_vars.append(var)
                    chk = QCheckBox(item['label'])
                    var.attach_widget(chk)
                    b_lay.addWidget(chk)

            if te_balsas:
                sec_vars = []
                b_lay = self._add_collapsible_selection_section(self.cnc_scroll_layout, 'cnc_te_balsa', '後縁バルサ (RootSide / TipSide)', f"{len(te_balsas)}リブ×2枚", sec_vars, default_expanded=False)
                for item in te_balsas:
                    row = QWidget()
                    r_lay = QHBoxLayout(row)
                    r_lay.setContentsMargins(0, 0, 0, 0)
                    r_lay.setSpacing(6)
                    lbl = QLabel(item['label'])
                    r_lay.addWidget(lbl, 1)
                    legacy_val = prev_selections.get(f"te_balsa_{item['idx']}", True)
                    for side, stxt in (('rootside', 'RootSide'), ('tipside', 'TipSide')):
                        key = f"te_balsa_{item['idx']}_{side}"
                        var = PyVar(prev_selections.get(key, legacy_val), bool)
                        self.cnc_selection_vars[key] = var
                        sec_vars.append(var)
                        chk = QCheckBox(stxt)
                        var.attach_widget(chk)
                        r_lay.addWidget(chk)
                    b_lay.addWidget(row)

            if spar_balsas:
                sec_vars = []
                b_lay = self._add_collapsible_selection_section(self.cnc_scroll_layout, 'cnc_spar_balsa', '桁穴バルサ', f"{len(spar_balsas)}リブ", sec_vars, default_expanded=False)
                for item in spar_balsas:
                    key = f"spar_balsa_{item['idx']}"
                    var = PyVar(prev_selections.get(key, True), bool)
                    self.cnc_selection_vars[key] = var
                    sec_vars.append(var)
                    chk = QCheckBox(item['label'])
                    var.attach_widget(chk)
                    b_lay.addWidget(chk)

            if jigs:
                sec_vars = []
                b_lay = self._add_collapsible_selection_section(self.cnc_scroll_layout, 'cnc_jig', 'ジグ', f"{len(jigs)}個", sec_vars, default_expanded=False)
                jig_subparts = self._get_active_jig_subparts()
                for item in jigs:
                    j_idx = item['jig_idx']
                    key_all = f"jig_{j_idx}_all"
                    var_all = PyVar(prev_selections.get(key_all, prev_selections.get(f"jig_{j_idx}", True)), bool)
                    self.cnc_selection_vars[key_all] = var_all
                    sec_vars.append(var_all)
                    chk_all = QCheckBox(f"{item['label']} [全パーツ一括]")
                    var_all.attach_widget(chk_all)
                    b_lay.addWidget(chk_all)

                    for sp_code, sp_label, _sp_target, _sp_file in jig_subparts:
                        key_sp = f"jig_{j_idx}_{sp_code}"
                        var_sp = PyVar(prev_selections.get(key_sp, False), bool)
                        self.cnc_selection_vars[key_sp] = var_sp
                        sec_vars.append(var_sp)
                        chk_sp = QCheckBox(f"  └ Jig No.{j_idx + 1} [{sp_label}]")
                        var_sp.attach_widget(chk_sp)
                        b_lay.addWidget(chk_sp)

            self.cnc_scroll_layout.addStretch()

    def _get_active_jig_subparts(self, params=None):
        """現在の設計パラメータに実際に存在するジグ支持部サブパーツ一覧のみを返す。
        戻り値: list of (sp_code, sp_label, sp_target, sp_file)
        位置合わせスパ（前/後）がない場合は F / F' / R' / R'2 を含めない。
        """
        def _val(key, default=0.0):
            if params is not None and key in params:
                v = params.get(key, default)
            elif hasattr(self, 'pm') and key in self.pm.vars:
                v = self.pm.vars[key].get()
            elif hasattr(self, key):
                v = getattr(self, key).get()
            else:
                v = default
            return v

        def _flt(key, default=0.0):
            try:
                v = _val(key, default)
                if v is None or v == "":
                    return float(default)
                return float(v)
            except Exception:
                return float(default)

        split_raw = _val('jig_split_mode', True)
        if isinstance(split_raw, str):
            is_split = split_raw.strip().lower() not in ('false', '0', 'no', 'off')
        else:
            is_split = bool(split_raw)
        if not is_split:
            return []

        d_f = _flt('front_spar_dia', 0.0)
        f_dx = _flt('front_spar_dx_root', _flt('front_spar_dx', 0.0))
        d_f2 = _flt('front_spar2_dia', -1.0)
        f2_dx = _flt('front_spar2_dx_root', _flt('front_spar2_dx', 0.0))
        d_r = _flt('rear_spar_dia', 0.0)
        te_pad = _flt('te_cut', 0.0) + _flt('te_overlap', 0.0)

        align_front = []  # 前縁側位置合わせスパ (dx <= 0)
        align_rear = []   # 後縁側位置合わせスパ (dx > 0)
        for d_sp, dx_sp in ((d_f, f_dx), (d_f2, f2_dx)):
            if d_sp > 0.0:
                if dx_sp <= 0.0:
                    if not align_front:
                        align_front.append(('f', '支持部 F (位置合わせ前)', 'Support_F', 'Support_F'))
                    else:
                        align_front.append(('fp', "支持部 F' (位置合わせ前2)", "Support_F'", 'Support_Fp'))
                else:
                    if not align_rear:
                        align_rear.append(('rp', "支持部 R' (位置合わせ後)", "Support_R'", 'Support_Rp'))
                    else:
                        align_rear.append(('rp2', "支持部 R'2 (位置合わせ後2)", "Support_R'2", 'Support_Rp2'))

        subparts = []
        subparts.extend(align_front)
        subparts.append(('m', '支持部 M (主桁)', 'Support_M', 'Support_M'))
        if d_r > 0.0:
            subparts.append(('r', '支持部 R (リアスパ)', 'Support_R', 'Support_R'))
        subparts.extend(align_rear)
        if te_pad > 0.0:
            subparts.append(('te', '支持部 TE (後縁)', 'Support_TE', 'Support_TE'))
        subparts.append(('base', 'ベースプレート', 'ベースプレート', 'Base_Plate'))
        subparts.append(('feet', 'ジグ足 (1個)', 'ジグ足', 'Jig_Foot'))
        return subparts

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
            getattr(self, 'wing_type', PyVar('Right')).get(),
            getattr(self, 'center_rib_mode', PyVar('通常')).get() or '通常',
            self.safe_float(self.wing_span),
            self.safe_float(self.rib_interval),
            self.safe_float(self.joint_length),
            jig_val,
            cr_states,
            tuple(sp[0] for sp in self._get_active_jig_subparts()),
        )
        last_p = getattr(self, '_last_calc_params', None)

        if last_p != curr_p:
            self.calculate_y_positions()
            self._last_calc_params = curr_p
            self.update_preview_full()
        elif prev_tab != current_tab_name:
            self.update_preview_fast()

        self._prev_tab_name = current_tab_name

    def _sync_center_rib_mode_enabled(self):
        """中央翼選択時のみセンターリブ設定コンボを有効化する。"""
        is_center = getattr(self, 'wing_type', PyVar('Right')).get() in ('Center', '中央', 'center', 'Center (中央)')
        crm_var = self.pm.vars.get('center_rib_mode') if hasattr(self, 'pm') else None
        if crm_var is not None:
            w = getattr(crm_var, '_widget', None)
            if w is not None:
                try:
                    w.setEnabled(is_center)
                except Exception:
                    pass

    # --- リブ位置の計算 ---
    def calculate_y_positions(self):
        if getattr(self, 'is_updating_ui', False):
            return
        self._cached_full_wing_key = None
        try:
            self._sync_center_rib_mode_enabled()
            span = self.safe_float(self.wing_span)
            interval = self.safe_float(self.rib_interval)
            joint = self.safe_float(self.joint_length)
            wing_type = getattr(self, 'wing_type', PyVar('Right')).get()
            center_rib_mode = getattr(self, 'center_rib_mode', PyVar('通常')).get() or '通常'
            is_center = wing_type in ('Center', '中央', 'center', 'Center (中央)')

            if span <= 0 or interval <= 0:
                self.y_positions = []
                self.combo_rib.clear()
                return

            self.y_positions = self.engine.compute_rib_y_positions(span, interval, wing_type, center_rib_mode)

            items = []
            for i, y in enumerate(self.y_positions):
                if is_center:
                    if y < -1e-3:
                        lbl = f"Rib {i} (Left, Y={y:.1f}mm)"
                    elif y > 1e-3:
                        lbl = f"Rib {i} (Right, Y=+{y:.1f}mm)"
                    else:
                        lbl = f"Rib {i} (Center, Y=0.0mm)"
                    items.append({'type': 'rib', 'idx': i, 'y_local': y, 'label': lbl})
                else:
                    items.append({'type': 'rib', 'idx': i, 'y_local': y, 'label': f"Rib {i} (Y={y:.1f}mm)"})

            if is_center:
                has_center_rib = any(abs(y) < 1e-3 for y in self.y_positions)
                if has_center_rib:
                    center_idx = int(np.argmin([abs(y) for y in self.y_positions]))
                    y_center = self.y_positions[center_idx]
                    if self.cr_root_out_act.get():
                        items.append({'type': 'carbon', 'loc': 'root', 'pos': 'rootside', 'idx': center_idx, 'y_local': y_center, 'label': f"C-Rib Center RootSide (Y={y_center:.1f}mm)"})
                    if self.cr_root_in_act.get():
                        items.append({'type': 'carbon', 'loc': 'root', 'pos': 'tipside', 'idx': center_idx, 'y_local': y_center, 'label': f"C-Rib Center TipSide (Y={y_center:.1f}mm)"})
                if self.cr_tip_in_act.get() and len(self.y_positions) > 0:
                    items.append({'type': 'carbon', 'loc': 'tip', 'pos': 'rootside', 'idx': 0, 'y_local': self.y_positions[0], 'label': f"C-Rib Left Tip RootSide (Y={self.y_positions[0]:.1f}mm)"})
                    items.append({'type': 'carbon', 'loc': 'tip', 'pos': 'rootside', 'idx': len(self.y_positions)-1, 'y_local': self.y_positions[-1], 'label': f"C-Rib Right Tip RootSide (Y={self.y_positions[-1]:.1f}mm)"})
                if self.cr_tip_out_act.get() and len(self.y_positions) > 0:
                    items.append({'type': 'carbon', 'loc': 'tip', 'pos': 'tipside', 'idx': 0, 'y_local': self.y_positions[0], 'label': f"C-Rib Left Tip TipSide (Y={self.y_positions[0]:.1f}mm)"})
                    items.append({'type': 'carbon', 'loc': 'tip', 'pos': 'tipside', 'idx': len(self.y_positions)-1, 'y_local': self.y_positions[-1], 'label': f"C-Rib Right Tip TipSide (Y={self.y_positions[-1]:.1f}mm)"})
            else:
                if self.cr_root_out_act.get() and len(self.y_positions) > 0:
                    items.append({'type': 'carbon', 'loc': 'root', 'pos': 'rootside', 'idx': 0, 'y_local': self.y_positions[0], 'label': f"C-Rib Root RootSide (Y={self.y_positions[0]:.1f}mm)"})
                if self.cr_root_in_act.get() and len(self.y_positions) > 0:
                    items.append({'type': 'carbon', 'loc': 'root', 'pos': 'tipside', 'idx': 0, 'y_local': self.y_positions[0], 'label': f"C-Rib Root TipSide (Y={self.y_positions[0]:.1f}mm)"})
                if self.cr_tip_in_act.get() and len(self.y_positions) > 0:
                    items.append({'type': 'carbon', 'loc': 'tip', 'pos': 'rootside', 'idx': len(self.y_positions)-1, 'y_local': self.y_positions[-1], 'label': f"C-Rib Tip RootSide (Y={self.y_positions[-1]:.1f}mm)"})
                if self.cr_tip_out_act.get() and len(self.y_positions) > 0:
                    items.append({'type': 'carbon', 'loc': 'tip', 'pos': 'tipside', 'idx': len(self.y_positions)-1, 'y_local': self.y_positions[-1], 'label': f"C-Rib Tip TipSide (Y={self.y_positions[-1]:.1f}mm)"})

            # TE Balsa & Spar Hole Balsa (2Dプレビューではリブと一緒に表示し、単独プレビュー項目は追加しない。DXF/CNC選択リスト用のみ保持)
            balsa_items = []
            te_balsa_active = self.pm.vars.get('te_balsa_act').get() if 'te_balsa_act' in self.pm.vars else False
            if te_balsa_active and len(self.y_positions) > 0:
                root_cr = self.cr_root_in_act.get() or self.cr_root_out_act.get()
                tip_cr = self.cr_tip_in_act.get() or self.cr_tip_out_act.get()
                for i, y in enumerate(self.y_positions):
                    is_root = (abs(y) < 1e-3) if is_center else (i == 0)
                    is_tip = (i == 0 or i == len(self.y_positions) - 1) if is_center else (i == len(self.y_positions) - 1)
                    if (is_root and root_cr) or (is_tip and tip_cr):
                        continue
                    if is_center:
                        if y < -1e-3:
                            lbl = f"TE Balsa {i} (Left, Y={y:.1f}mm)"
                        elif y > 1e-3:
                            lbl = f"TE Balsa {i} (Right, Y=+{y:.1f}mm)"
                        else:
                            lbl = f"TE Balsa {i} (Center, Y=0.0mm)"
                        balsa_items.append({'type': 'te_balsa', 'idx': i, 'y_local': y, 'label': lbl})
                    else:
                        balsa_items.append({'type': 'te_balsa', 'idx': i, 'y_local': y, 'label': f"TE Balsa {i} (Y={y:.1f}mm)"})

            # Spar Hole Balsa (桁穴バルサ: 後縁バルサと同様エンドリブには付けない)
            main_sb_act = self.pm.vars.get('main_spar_balsa_act').get() if 'main_spar_balsa_act' in self.pm.vars else False
            rear_sb_act = self.pm.vars.get('rear_spar_balsa_act').get() if 'rear_spar_balsa_act' in self.pm.vars else False
            if (main_sb_act or rear_sb_act) and len(self.y_positions) > 0:
                root_cr = self.cr_root_in_act.get() or self.cr_root_out_act.get()
                tip_cr = self.cr_tip_in_act.get() or self.cr_tip_out_act.get()
                for i, y in enumerate(self.y_positions):
                    is_root = (abs(y) < 1e-3) if is_center else (i == 0)
                    is_tip = (i == 0 or i == len(self.y_positions) - 1) if is_center else (i == len(self.y_positions) - 1)
                    if (is_root and root_cr) or (is_tip and tip_cr):
                        continue
                    if is_center:
                        if y < -1e-3:
                            lbl = f"Spar Balsa {i} (Left, Y={y:.1f}mm)"
                        elif y > 1e-3:
                            lbl = f"Spar Balsa {i} (Right, Y=+{y:.1f}mm)"
                        else:
                            lbl = f"Spar Balsa {i} (Center, Y=0.0mm)"
                        balsa_items.append({'type': 'spar_balsa', 'idx': i, 'y_local': y, 'label': lbl})
                    else:
                        balsa_items.append({'type': 'spar_balsa', 'idx': i, 'y_local': y, 'label': f"Spar Balsa {i} (Y={y:.1f}mm)"})
            self.export_balsa_items = balsa_items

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
                        items.append({'type': 'jig', 'idx': closest_idx, 'jig_idx': j_idx, 'y_local': jy, 'label': f"Jig No.{j_idx + 1} (Y={jy:.1f}mm)"})
            except Exception as e:
                print("Jig extraction error:", e)

            # External DXF Parts (外部パーツ)
            for p_idx, cp in enumerate(self.get_custom_dxf_parts_data()):
                if cp.get('active', True):
                    sy = float(cp.get('span_y', 0.0) or 0.0)
                    nm = cp.get('name') or f"Part_{p_idx + 1}"
                    items.append({
                        'type': 'custom_dxf',
                        'part_idx': p_idx,
                        'idx': 0,
                        'y_local': sy,
                        'label': f"Ext: {nm} (Y={sy:.1f}mm)"
                    })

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
                    if is_center and len(rib_only_values) > 1:
                        c_idx = int(np.argmin([abs(y) for y in self.y_positions]))
                        self.combo_foam_start.setCurrentIndex(c_idx)
                        self.combo_foam_end.setCurrentIndex(len(rib_only_values) - 1)
                    else:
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
        r_conn = max(0.0, self.safe_float(getattr(self, 'rear_spar_dia', PyVar('0.0')), default=0.0) / 2.0)
        wire_r = max(0.0, self.safe_float(getattr(self, 'xbrace_wire_dia', PyVar('1.0')), default=1.0) / 2.0)
        conns = []
        for y_var, t_var in [
            (self.conn1_y, self.conn1_type),
            (self.conn2_y, self.conn2_type),
            (self.conn3_y, self.conn3_type),
            (self.conn4_y, self.conn4_type),
        ]:
            try:
                val_str = str(y_var.get()).strip()
                if val_str:
                    y_val = float(val_str)
                    ctype = str(t_var.get()).strip()
                    # V字コネクタは2本並び (2*r_conn)、Y字コネクタは1本 (r_conn) の外側から張る
                    half_w = (2.0 * r_conn if ctype.startswith("V") else r_conn) + wire_r
                    conns.append((y_val, half_w))
            except ValueError:
                pass
        conns.sort(key=lambda item: item[0])

        def _fmt(v: float) -> str:
            return f"{round(v, 2):g}"

        if len(conns) >= 2:
            self.xb_start_a.set(_fmt(conns[0][0] - conns[0][1]))
            self.xb_end_a.set(_fmt(conns[1][0] + conns[1][1]))
            if len(conns) >= 3:
                self.xb_start_b.set(_fmt(conns[1][0] - conns[1][1]))
                self.xb_end_b.set(_fmt(conns[2][0] + conns[2][1]))
            else:
                self.xb_start_b.set("")
                self.xb_end_b.set("")
            if len(conns) >= 4:
                self.xb_start_c.set(_fmt(conns[2][0] - conns[2][1]))
                self.xb_end_c.set(_fmt(conns[3][0] + conns[3][1]))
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

    def _generate_rib_for_item(self, p, y_local, idx, t_rib, is_carbon=False, te_cut_override=None, loc='root', pos='inner'):
        """通常リブ・カーボンリブを実際の押し出し中心に基づいて生成する。"""
        extrude_rng = None
        total_ribs = len(p.get('y_positions', []))
        if is_carbon:
            t_end_rib = self.engine.get_rib_thickness_at_index(p, idx, total_ribs, y_local)
            extrude_rng = self.engine.get_carbon_rib_extrude_range(
                y_local, idx, total_ribs,
                t_end_rib, t_rib,
                p.get('rib_extrude_align', '中心に合わせる'),
                p.get('wing_type', 'Right'),
                loc=loc or 'root', pos=pos or 'inner',
            )
        return self.engine.generate_rib_at_y(
            p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_override,
            extrude_range_override=extrude_rng,
        )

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
        """プレビュー表示モード（2D Preview / 2D Planform / 3D Single / 3D Full Wing）の切り替え"""
        mode = self.combo_main_view_mode.currentText()
        if mode == "2D Preview":
            self.preview_stack.setCurrentIndex(0)
            self.mode_ctrl_stack.setCurrentIndex(0)
            self.lbl_select_rib.show()
            self.combo_rib.show()
            self.lbl_view_style.show()
            self.combo_preview_mode.show()
            self.btn_layers.show()
            self.combo_3d_style.hide()
            self.btn_gen_all.show()
            self.cad_view.user_zoomed = False
            self.update_preview_full()
        elif mode == "2D Planform (平面形)":
            self.preview_stack.setCurrentIndex(0)
            self.mode_ctrl_stack.setCurrentIndex(3)
            self.lbl_select_rib.hide()
            self.combo_rib.hide()
            self.lbl_view_style.hide()
            self.combo_preview_mode.hide()
            self.btn_layers.show()
            self.combo_3d_style.hide()
            self.btn_gen_all.hide()
            self.cad_view.user_zoomed = False
            self.update_preview_full()
        elif mode == "3D Single Model":
            self.preview_stack.setCurrentIndex(1)
            self.mode_ctrl_stack.setCurrentIndex(1)
            self.lbl_select_rib.show()
            self.combo_rib.show()
            self.lbl_view_style.show()
            self.combo_preview_mode.hide()
            self.btn_layers.hide()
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
            self.btn_layers.hide()
            self.combo_3d_style.show()
            self.btn_gen_all.hide()
            self.update_preview_full()

    def _show_layers_menu(self):
        """2D CADプレビューのレイヤー表示・非表示メニューをポップアップ"""
        menu = QMenu(self)
        layers = self.cad_view.get_available_layers()
        if not layers:
            act = menu.addAction("表示中のレイヤーなし")
            act.setEnabled(False)
            menu.exec(self.btn_layers.mapToGlobal(QPoint(0, self.btn_layers.height())))
            return

        act_show_all = menu.addAction("すべてのレイヤーを表示")
        act_show_all.triggered.connect(self.cad_view.show_all_layers)

        act_hide_all = menu.addAction("すべてのレイヤーを非表示")
        act_hide_all.triggered.connect(self.cad_view.hide_all_layers)

        menu.addSeparator()

        for lbl in layers:
            act = menu.addAction(lbl)
            act.setCheckable(True)
            act.setChecked(self.cad_view.is_layer_visible(lbl))
            act.toggled.connect(lambda chk, name=lbl: self.cad_view.set_layer_visible(name, chk))

        menu.exec(self.btn_layers.mapToGlobal(QPoint(0, self.btn_layers.height())))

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

        # 2D Planform (平面形) モードの場合もリブ選択なしで即実行
        if mode_text == "2D Planform (平面形)":
            try:
                p = self._get_builder_params()
                p['fast_mode'] = fast_mode
                self.draw_2d_planform(p, fast_mode=fast_mode)
            except Exception as e:
                logging.exception(f"2D Planform build error: {e}")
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
            if item['loc'] == 'root' and item['pos'] in ('rootside', 'outer') and not self.cr_root_out_te.get():
                te_cut_val = 0.0
            if item['loc'] == 'tip' and item['pos'] in ('tipside', 'outer') and not self.cr_tip_out_te.get():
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
            if not is_carbon:
                t_rib = self.engine.get_rib_thickness_at_index(p, idx, len(p.get('y_positions', [])), y_local)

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
                res = self._generate_rib_for_item(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val, loc=item.get('loc', 'root'), pos=item.get('pos', 'inner'))
                self._cached_single_result = res
                self._cached_single_params = p
                self.last_warnings = res.warnings_list
                chord, spar_pct, local_aoa, blend, local_xb_pct, x_dia = self.get_local_params(y_local)
                title = f"{item['label']} - Chord: {chord:.1f}mm, AoA: {local_aoa:.2f}°" + (" [FAST PREVIEW]" if fast_mode else "")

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

            if item.get('type') == 'spar_balsa':
                res = self._generate_rib_for_item(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val, loc=item.get('loc', 'root'), pos=item.get('pos', 'inner'))
                self._cached_single_result = res
                self._cached_single_params = p
                self.last_warnings = res.warnings_list
                chord, spar_pct, local_aoa, blend, local_xb_pct, x_dia = self.get_local_params(y_local)
                title = f"{item['label']} - Chord: {chord:.1f}mm, AoA: {local_aoa:.2f}°" + (" [FAST PREVIEW]" if fast_mode else "")

                self.cad_view.clear()
                self.cad_view.set_title(title)
                self.cad_view.set_warnings(self.last_warnings)
                self.cad_view.set_labels("X (mm)", "Y (mm)")
                for sb in (getattr(res, 'spar_balsa_parts', None) or []):
                    ext = sb.get('exterior')
                    if ext is not None and len(ext) >= 3:
                        self.cad_view.add_polyline(ext, "#d97706", width=2.5, label="Spar Balsa Outline")
                    for bh in sb.get('holes', []):
                        if bh is not None and len(bh) >= 3:
                            self.cad_view.add_polyline(bh, "#ef4444", width=1.5, style=Qt.DashLine, label="Spar Cutout Hole")
                if res.final_rib_mod is not None and len(res.final_rib_mod) > 0:
                    self.cad_view.add_polyline(res.final_rib_mod, "#38bdf8", width=1.0, style=Qt.DotLine, alpha=0.35, label="Rib Profile (Ref)")

                if not getattr(self.cad_view, 'user_zoomed', False):
                    self.cad_view.fit_to_data()
                else:
                    self.cad_view.update()
                return

            if item.get('type') == 'custom_dxf':
                parts_list = self.get_custom_dxf_parts_data()
                p_idx = item.get('part_idx', 0)
                cp = parts_list[p_idx] if 0 <= p_idx < len(parts_list) else None
                self.cad_view.clear()
                self.cad_view.set_labels("X (mm, Main Spar=0)", "Y (mm, Main Spar=0)")
                if not cp:
                    self.cad_view.set_title("External DXF Part (not found)")
                    self.cad_view.update()
                    return
                polys_data = self.engine.load_dxf_polygons(cp.get('dxf_path', ''))
                ox, oy = float(cp.get('x', 0.0)), float(cp.get('y', 0.0))
                sy = float(cp.get('span_y', 0.0))
                th = float(cp.get('thickness', 3.0))
                al = cp.get('extrude_align', '中心に合わせる')
                title = f"Ext: {cp['name']} (Y={sy:.1f}mm, t={th:g}mm, {al}, {cp['material']})"
                self.cad_view.set_title(title)
                self.cad_view.set_warnings([] if polys_data else [f"DXFポリゴンが読み込めません: {cp.get('dxf_path', '')}"])

                # Reference rib profile at span_y (shifted so main spar is at 0,0)
                try:
                    res_ref = self.engine.generate_rib_at_y(p, sy, 0, p['rib_thick'], fast_mode=True)
                    if res_ref.final_rib_mod is not None and len(res_ref.final_rib_mod) > 0:
                        ref_rel = np.asarray(res_ref.final_rib_mod) - np.asarray(res_ref.c_m)
                        self.cad_view.add_polyline(ref_rel, "#38bdf8", width=1.0, style=Qt.DotLine, alpha=0.4, label="Rib Profile (Ref)")
                except Exception:
                    pass

                r_th = np.radians(float(cp.get('rotation', 0.0) or 0.0))
                R_part = np.array([[np.cos(r_th), -np.sin(r_th)], [np.sin(r_th), np.cos(r_th)]])
                s_th = np.radians(-float(p.get('base_aoa', 0.0) or 0.0))
                R_spar = np.array([[np.cos(s_th), -np.sin(s_th)], [np.sin(s_th), np.cos(s_th)]])
                self.cad_view.add_marker(0.0, 0.0, shape='+', color='#ef4444', size=8, width=1.5, label="Main Spar Origin")
                for pd in polys_data:
                    ext = pd.get('exterior')
                    if ext is not None and len(ext) >= 3:
                        self.cad_view.add_polyline((ext.dot(R_part.T) + np.array([ox, oy])).dot(R_spar.T), "#f43f5e", width=2.2, label="External DXF Part")
                    for h in pd.get('holes', []):
                        if h is not None and len(h) >= 3:
                            self.cad_view.add_polyline((h.dot(R_part.T) + np.array([ox, oy])).dot(R_spar.T), "#fb7185", width=1.4, style=Qt.DashLine, label="External DXF Part")

                if not getattr(self.cad_view, 'user_zoomed', False):
                    self.cad_view.fit_to_data()
                else:
                    self.cad_view.update()
                return

            if item.get('type') == 'jig':
                res_jig = self.engine.generate_jig_at_y(p, y_local, return_full=True, j_idx=item.get('jig_idx', 0), wing_name=p.get('wing_name', ''))
                self.last_warnings = []
                chord, spar_pct, local_aoa, blend, local_xb_pct, x_dia = self.get_local_params(y_local)
                title = f"{item['label']} - Assembled Jig (Chord: {chord:.1f}mm, AoA: {local_aoa:.2f}°)" + (" [FAST PREVIEW]" if fast_mode else "")

                dummy_pts = np.array([])
                c_m = np.array(res_jig['c_m']) if res_jig and 'c_m' in res_jig else dummy_pts
                c_f = np.array(res_jig['c_f']) if res_jig and 'c_f' in res_jig else dummy_pts
                c_f2 = np.array(res_jig['c_f2']) if res_jig and 'c_f2' in res_jig else None
                c_r = np.array(res_jig['c_r']) if res_jig and 'c_r' in res_jig else dummy_pts

                def make_circle(c, d, dv=0):
                    if d <= 0 or c is None or len(c) < 2:
                        return dummy_pts
                    ang = np.linspace(0, 2*np.pi, 60)
                    r_h = d / 2
                    r_v = (dv if dv > 0 else d) / 2
                    return np.column_stack((c[0] + r_h*np.cos(ang), c[1] + r_v*np.sin(ang)))

                h_m = make_circle(c_m, res_jig.get('d_m', 0) if res_jig else 0, res_jig.get('dv_m', 0) if res_jig else 0)
                h_f = make_circle(c_f, res_jig.get('d_f', 0) if res_jig else 0)
                h_f2 = make_circle(c_f2, res_jig.get('d_f2', -1.0) if res_jig else -1.0) if c_f2 is not None else dummy_pts
                h_r = make_circle(c_r, res_jig.get('d_r', 0) if res_jig else 0)

                jig_pts = np.array(res_jig.get('jig_pts', []) or []) if res_jig else dummy_pts
                wing_pts = np.array(res_jig.get('wing_pts', []) or []) if res_jig else dummy_pts

                diag_polys_jig = res_jig.get('diag_polys', []) if res_jig else []

                self.draw_plot(dummy_pts, c_m, h_m, c_r, h_r, c_f, h_f, [], [], [], [], [], [], dummy_pts, dummy_pts, dummy_pts, dummy_pts, dummy_pts, dummy_pts, diag_polys_jig, None, title, jig_pts=jig_pts, jig_wing_pts=wing_pts, split_jig=res_jig.get('split_jig'), c_f2=c_f2, h_f2=h_f2)
            else:
                res = self._generate_rib_for_item(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val, loc=item.get('loc', 'root'), pos=item.get('pos', 'inner'))
                self._cached_single_result = res
                self._cached_single_params = p
                self.last_warnings = res.warnings_list
                chord, spar_pct, washout, blend, local_xb_pct, x_dia = self.get_local_params(y_local)
                angle = p['truss_angles_dict'].get(idx, p['base_truss_angle'])
                if p.get('plank_stepped_act', False):
                    p_st = p.get('plank_start', -10.0)
                    p_en = p.get('plank_end', 65.0)
                    plank_info = f", Plank: {p_st:.0f}%~{p_en:.0f}% (Stepped)"
                else:
                    plank_info = ""
                title = f"{item['label']} - Chord: {chord:.1f}mm, Washout: {washout:.2f}°, Truss: {angle:.1f}°{plank_info}" + (" [FAST PREVIEW]" if fast_mode else "")
                te_balsa_rs, te_balsa_rs_holes = None, None
                te_balsa_ts, te_balsa_ts_holes = None, None
                if not is_carbon and p.get('te_balsa_act', False) and res.te_balsa_pts is not None and len(res.te_balsa_pts) >= 3:
                    te_balsa_rs, te_balsa_rs_holes, _, _, _ = self.engine.generate_te_balsa_side_at_y(p, y_local, idx, side='rootside')
                    te_balsa_ts, te_balsa_ts_holes, _, _, _ = self.engine.generate_te_balsa_side_at_y(p, y_local, idx, side='tipside')
                self.draw_plot(*res[:12], self.last_warnings, res.plank_poly_rot, res.te_part_coords, res.c_b1, res.hole_b1, res.c_b2, res.hole_b2, res.diag_poly_pts_list, res.final_rib_orig, title, res.te_cap_pts_list, res.rc_cap_pts_list, te_balsa_pts=res.te_balsa_pts, te_balsa_holes=getattr(res, 'te_balsa_holes', None), sheet_poly=getattr(res, 'sheet_poly_rot', None), spar_balsa_parts=getattr(res, 'spar_balsa_parts', None), c_f2=getattr(res, 'c_f2', None), h_f2=getattr(res, 'hole_f2', None), stringer_cap_pts_list=getattr(res, 'stringer_cap_pts_list', None), te_balsa_rs_pts=te_balsa_rs, te_balsa_rs_holes=te_balsa_rs_holes, te_balsa_ts_pts=te_balsa_ts, te_balsa_ts_holes=te_balsa_ts_holes)
        except Exception as e:
            print("Preview Error:", e)

    def draw_plot(self, rib_pts, c_m, h_m, c_r, h_r, c_f, h_f, t_holes, xb_act, xb_c_act, xb_skip, xb_c_skip, warnings_list, plank_poly, te_part, c_b1, hole_b1, c_b2, hole_b2, diag_poly_pts_list, final_rib_orig, title, te_cap_pts_list=None, rc_cap_pts_list=None, jig_pts=None, jig_wing_pts=None, te_balsa_pts=None, te_balsa_holes=None, sheet_poly=None, split_jig=None, spar_balsa_parts=None, c_f2=None, h_f2=None, stringer_cap_pts_list=None, te_balsa_rs_pts=None, te_balsa_rs_holes=None, te_balsa_ts_pts=None, te_balsa_ts_holes=None):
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

        if len(h_m) > 0:
            self.cad_view.add_marker(c_m[0], c_m[1], shape='x', color="#ef4444", size=5, label="Main Spar")
            self.cad_view.add_polyline(h_m, "#ef4444", width=1.5, label="Main Spar")
        if len(h_f) > 0:
            self.cad_view.add_marker(c_f[0], c_f[1], shape='x', color="#06b6d4", size=5, label="Align Spar 1 (位置合わせスパ1)")
            self.cad_view.add_polyline(h_f, "#06b6d4", width=1.5, label="Align Spar 1 (位置合わせスパ1)")
        if h_f2 is not None and len(h_f2) > 0 and c_f2 is not None:
            self.cad_view.add_marker(c_f2[0], c_f2[1], shape='x', color="#22d3ee", size=5, label="Align Spar 2 (位置合わせスパ2)")
            self.cad_view.add_polyline(h_f2, "#22d3ee", width=1.5, label="Align Spar 2 (位置合わせスパ2)")
        if len(h_r) > 0:
            self.cad_view.add_marker(c_r[0], c_r[1], shape='x', color="#d946ef", size=5, label="Rear Spar")
            self.cad_view.add_polyline(h_r, "#d946ef", width=1.5, label="Rear Spar")

        if len(hole_b1) > 0:
            self.cad_view.add_marker(c_b1[0], c_b1[1], shape='x', color="#ef4444", size=4, label="Bolt Holes")
            self.cad_view.add_polyline(hole_b1, "#ef4444", width=1.5, label="Bolt Holes")
        if len(hole_b2) > 0:
            self.cad_view.add_marker(c_b2[0], c_b2[1], shape='x', color="#ef4444", size=4, label="Bolt Holes")
            self.cad_view.add_polyline(hole_b2, "#ef4444", width=1.5, label="Bolt Holes")

        for i, h in enumerate(t_holes):
            self.cad_view.add_polyline(h, "#f97316", width=1.5, label="Truss Holes")
        for xb in xb_act:
            self.cad_view.add_polyline(xb, "#f97316", width=1.5, label="X-Brace")
        for i, c in enumerate(xb_c_act):
            self.cad_view.add_marker(c[0], c[1], shape='x', color="#f97316", size=5, label="X-Brace")
        for xb in xb_skip:
            self.cad_view.add_polyline(xb, "#71717a", width=1.2, style=Qt.DotLine, label="X-Brace")
        for i, diag_pts in enumerate(diag_poly_pts_list):
            if len(diag_pts) > 0:
                self.cad_view.add_polyline(diag_pts, "#a855f7", width=2.0, label="Diagonal Spar")

        if len(plank_poly) > 0:
            self.cad_view.add_polyline(plank_poly, "#22c55e", width=1.5, alpha=0.85, label="Plank Layer")
        if sheet_poly is not None and len(sheet_poly) > 0:
            if isinstance(sheet_poly, list) and len(sheet_poly) > 0 and isinstance(sheet_poly[0], (list, np.ndarray)) and len(np.shape(sheet_poly[0])) == 2:
                for idx_sp, sp in enumerate(sheet_poly):
                    if len(sp) > 0:
                        self.cad_view.add_polyline(sp, "#f59e0b", width=1.5, alpha=0.9, label="Plank Sheet (シート)")
            else:
                self.cad_view.add_polyline(sheet_poly, "#f59e0b", width=1.5, alpha=0.9, label="Plank Sheet (シート)")
        if len(te_part) > 0:
            self.cad_view.add_polyline(te_part, "#06b6d4", width=2.0, label="TE Part")

        if te_cap_pts_list is not None:
            for cap_pts in te_cap_pts_list:
                if len(cap_pts) > 0:
                    self.cad_view.add_polyline(cap_pts, "#e2e8f0", width=2.0, label="TE Cap")

        if rc_cap_pts_list is not None:
            for cap_pts in rc_cap_pts_list[0] + rc_cap_pts_list[1]:
                if len(cap_pts) > 0:
                    self.cad_view.add_polyline(cap_pts, "#10b981", width=2.0, label="Rib Cap")

        if stringer_cap_pts_list is not None:
            for cap_pts in stringer_cap_pts_list:
                if cap_pts is not None and len(cap_pts) >= 3:
                    self.cad_view.add_polygon(cap_pts, fill_color="#334155", border_color="#38bdf8", border_width=1.4, alpha=0.85, label="Stringer Cap")

        if te_balsa_rs_pts is not None and len(te_balsa_rs_pts) > 0:
            self.cad_view.add_polyline(te_balsa_rs_pts, "#d97706", width=2.0, label="TE Balsa (RootSide)")
            if te_balsa_rs_holes:
                for bh in te_balsa_rs_holes:
                    if len(bh) > 0:
                        self.cad_view.add_polyline(bh, "#ef4444", width=1.2, style=Qt.DashLine, label="TE Balsa (RootSide)")
        if te_balsa_ts_pts is not None and len(te_balsa_ts_pts) > 0:
            self.cad_view.add_polyline(te_balsa_ts_pts, "#0ea5e9", width=1.8, style=Qt.DashLine, label="TE Balsa (TipSide)")
            if te_balsa_ts_holes:
                for bh in te_balsa_ts_holes:
                    if len(bh) > 0:
                        self.cad_view.add_polyline(bh, "#38bdf8", width=1.2, style=Qt.DashLine, label="TE Balsa (TipSide)")
        elif te_balsa_rs_pts is None:
            if te_balsa_pts is not None and len(te_balsa_pts) > 0:
                self.cad_view.add_polyline(te_balsa_pts, "#b45309", width=2.0, label="TE Balsa")
            if te_balsa_holes is not None:
                for bh in te_balsa_holes:
                    if len(bh) > 0:
                        self.cad_view.add_polyline(bh, "#ef4444", width=1.2, style=Qt.DashLine, label="TE Balsa")

        if spar_balsa_parts:
            for sb in spar_balsa_parts:
                ext = sb.get('exterior')
                if ext is not None and len(ext) >= 3:
                    self.cad_view.add_polyline(ext, "#d97706", width=2.0, label="Spar Hole Balsa")
                for bh in sb.get('holes', []):
                    if bh is not None and len(bh) >= 3:
                        self.cad_view.add_polyline(bh, "#d97706", width=1.3, style=Qt.DashLine, label="Spar Hole Balsa")

        if jig_wing_pts is not None and len(jig_wing_pts) > 0:
            self.cad_view.add_polyline(jig_wing_pts, "#38bdf8", width=1.2, style=Qt.DashLine, alpha=0.5, label="Wing Shape (Ref)")

        if split_jig is not None:
            # ベースプレート (Base Plate)
            bp = split_jig.get('base_plate')
            if bp and bp.get('poly'):
                self.cad_view.add_polygon(np.array(bp['poly']), "#334155", border_color="#64748b", border_width=1.5, alpha=0.5, label="Jig Base Plate")
                for h in bp.get('holes', []):
                    self.cad_view.add_circle(h[0], h[1], h[2], color="#f87171", width=1.0, fill_color="#f87171", label="Jig Base Holes")

            # ジグ足 (Jig Feet - 嵌合状態)
            for foot in split_jig.get('jig_feet', []):
                if foot.get('poly'):
                    self.cad_view.add_polygon(np.array(foot['poly']), "#1e293b", border_color="#475569", border_width=1.5, alpha=0.6, label="Jig Feet")

            # 各支持部 (F, M, R, TE)
            supports = split_jig.get('supports', {})
            supp_colors = {
                'F': ('#0284c7', '#38bdf8'),
                "F'": ('#0284c7', '#38bdf8'),
                'M': ('#0369a1', '#0ea5e9'),
                'R': ('#075985', '#0284c7'),
                'R2': ('#075985', '#0284c7'),
                "R'": ('#0e7490', '#22d3ee'),
                "R'2": ('#0e7490', '#22d3ee'),
                'TE': ('#0c4a6e', '#38bdf8')
            }
            jig_tool_dia = max(0.1, self.safe_float(getattr(self, 'cam_tool_dia', PyVar("2.0")), 2.0))
            for s_key, s_data in supports.items():
                if s_data.get('poly'):
                    f_col, b_col = supp_colors.get(s_key, ('#0369a1', '#38bdf8'))
                    self.cad_view.add_polygon(np.array(s_data['poly']), f_col, border_color=b_col, border_width=1.8, alpha=0.45, label=f"Jig Support ({s_key})")
                    for h in s_data.get('holes', []):
                        self.cad_view.add_circle(h[0], h[1], h[2], color="#fbbf24", width=1.0, fill_color="#fbbf24", label="Jig Support Holes")
                    if s_data.get('text') and s_data.get('text_pos'):
                        tx, ty = s_data['text_pos']
                        self.cad_view.add_text(tx, ty, s_data['text'], color="#f8fafc", size=max(8, int(s_data.get('text_height', 10.0))), align='center', label="Jig Text", strokes=s_data.get('strokes'), stroke_width_mm=jig_tool_dia)
        elif jig_pts is not None and len(jig_pts) > 0:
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
        elif item.get('type') == 'spar_balsa':
            res = self.engine.generate_rib_at_y(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val)
            self._cached_single_result = res
            self._cached_single_params = p
            sb_parts = getattr(res, 'spar_balsa_parts', None) or []
            cam_data = cam.compute_spar_balsa_cam_data(sb_parts, p) if sb_parts else None
            origin_pt = cam_data['origin_pt'] if cam_data else np.array([0.0, 0.0])

            for sb in sb_parts:
                ext = sb.get('exterior')
                if ext is not None and len(ext) >= 3:
                    self.cad_view.add_polyline(ext, "#d97706", width=2.5, label="Spar Balsa Outline")
                for bh in sb.get('holes', []):
                    if bh is not None and len(bh) >= 3:
                        self.cad_view.add_polyline(bh, "#ef4444", width=1.5, style=Qt.DashLine, label="Spar Cutout Hole")

            if res.final_rib_mod is not None and len(res.final_rib_mod) > 0:
                self.cad_view.add_polyline(res.final_rib_mod, "#38bdf8", width=1.0, style=Qt.DotLine, alpha=0.35, label="Rib Profile (Ref)")

            if cam_data and cam_data.get('outer_tab_centers'):
                for tx, ty in cam_data['outer_tab_centers']:
                    self.cad_view.add_marker(tx + origin_pt[0], ty + origin_pt[1], shape='s', color='#f59e0b', fill_color='#d97706', size=7,
                                             label=f"Tabs (w={cam_data['tab_width']:.1f}mm, t={cam_data['tab_thickness']:.1f}mm)")

            tab_stat = "ENABLED" if p.get('tabs_active', True) else "DISABLED"
            sb_t = float(p.get('spar_balsa_thick', 1.0) or 1.0)
            title = f"{item['label']} - Spar Balsa Tabs & Supports [{tab_stat}] ({sb_t:g}mm Balsa)"
            warnings_list = cam_data.get('warnings', []) if cam_data else []
        elif item.get('type') == 'jig':
            res_jig = self.engine.generate_jig_at_y(p, y_local, return_full=True, j_idx=item.get('jig_idx', 0), wing_name=p.get('wing_name', ''))
            split_layout = res_jig.get('split_layout') if res_jig else None
            title = f"{item['label']} - Jig Cut Layout (板取り配置) [{p.get('wing_name', '')}]"
            self.cad_view.set_title(title)

            if split_layout and split_layout.get('polys'):
                jig_tool_dia = max(0.1, self.safe_float(getattr(self, 'cam_tool_dia', PyVar("2.0")), 2.0))
                for poly in split_layout.get('polys', []):
                    self.cad_view.add_polyline(np.array(poly['pts']), "#38bdf8", width=2.0, label="Cut Outline")
                for h in split_layout.get('holes', []):
                    self.cad_view.add_circle(h[0], h[1], h[2], color="#f87171", width=1.0, fill_color="#f87171", label="Holes")
                for t in split_layout.get('texts', []):
                    self.cad_view.add_text(t['pos'][0], t['pos'][1], t['text'], color="#fbbf24", size=max(8, int(t.get('height', 10.0))), align='center', label="Marking", strokes=t.get('strokes'), stroke_width_mm=jig_tool_dia)
            else:
                jig_pts = res_jig.get('jig_pts', []) if res_jig else []
                c_m = res_jig.get('c_m', [0, 0]) if res_jig else [0, 0]
                wing_pts = res_jig.get('wing_pts', []) if res_jig else []
                if wing_pts is not None and len(wing_pts) > 0:
                    w_arr = np.array(wing_pts)
                    self.cad_view.add_polyline(w_arr, "#38bdf8", width=1.2, style=Qt.DashLine, alpha=0.5, label="Wing Shape (Ref)")
                if jig_pts and len(jig_pts) > 0:
                    j_arr = np.array(jig_pts)
                    self.cad_view.add_polyline(j_arr, "#2563eb", width=2.5, label="Jig Outline")

            if not getattr(self.cad_view, 'user_zoomed', False):
                self.cad_view.fit_to_data()
            else:
                self.cad_view.update()
            return
        else:
            res = self._generate_rib_for_item(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val, loc=item.get('loc', 'root'), pos=item.get('pos', 'inner'))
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
            if res.hole_m is not None and len(res.hole_m) > 0:
                self.cad_view.add_marker(c_m[0], c_m[1], shape='x', color="#ef4444", size=5, label="Main Spar (CNC Origin)")
                self.cad_view.add_polyline(res.hole_m, "#ef4444", width=1.5)
            else:
                d_m = float(getattr(res, 'spar_hole_dia', p.get('spar_hole_dia', 0.0)) or 0.0)
                if d_m > 0:
                    ang = np.linspace(0, 2*np.pi, 60)
                    hm = np.column_stack((c_m[0] + (d_m/2)*np.cos(ang), c_m[1] + (d_m/2)*np.sin(ang)))
                    self.cad_view.add_marker(c_m[0], c_m[1], shape='x', color="#ef4444", size=5, label="Main Spar (CNC Origin)")
                    self.cad_view.add_polyline(hm, "#ef4444", width=1.5)

            d_f = float(p.get('front_spar_dia', 0.0))
            if d_f > 0 and len(res.hole_f) > 0:
                self.cad_view.add_marker(res.c_f[0], res.c_f[1], shape='x', color="#06b6d4", size=5)
                self.cad_view.add_polyline(res.hole_f, "#06b6d4", width=1.5, label="Align Spar 1 (位置合わせスパ1)")

            d_f2 = float(p.get('front_spar2_dia', -1.0) or -1.0)
            hole_f2 = getattr(res, 'hole_f2', None)
            c_f2 = getattr(res, 'c_f2', None)
            if d_f2 > 0 and c_f2 is not None and hole_f2 is not None and len(hole_f2) > 0:
                self.cad_view.add_marker(c_f2[0], c_f2[1], shape='x', color="#22d3ee", size=5)
                self.cad_view.add_polyline(hole_f2, "#22d3ee", width=1.5, label="Align Spar 2 (位置合わせスパ2)")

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
        elif item.get('type') == 'spar_balsa':
            res = self.engine.generate_rib_at_y(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val)
            self._cached_single_result = res
            self._cached_single_params = p
            sb_parts = getattr(res, 'spar_balsa_parts', None) or []
            cam_data = cam.compute_spar_balsa_cam_data(sb_parts, p) if sb_parts else None
            sb_t = float(p.get('spar_balsa_thick', 1.0) or 1.0)
            title_prefix = f"{item['label']} [{sb_t:g}mm Balsa]"
        elif item.get('type') == 'jig':
            res_jig = self.engine.generate_jig_at_y(p, y_local, return_full=True, j_idx=item.get('jig_idx', 0), wing_name=p.get('wing_name', ''))
            if res_jig and ('split_layout' in res_jig or 'split_jig' in res_jig):
                cam_data = cam.compute_split_jig_cam_data(res_jig, p, target_part='All Layout')
            else:
                jig_pts = res_jig.get('jig_pts', []) if res_jig else []
                c_m = res_jig.get('c_m', [0, 0]) if res_jig else [0, 0]
                cam_data = cam.compute_jig_cam_data(jig_pts, c_m, p) if jig_pts else None
            title_prefix = f"{item['label']}"
        else:
            res = self._generate_rib_for_item(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val, loc=item.get('loc', 'root'), pos=item.get('pos', 'inner'))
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
            polys_to_draw = [poly_part] if poly_part and not poly_part.is_empty else []
        elif item.get('type') == 'spar_balsa':
            polys_to_draw = cam_data.get('ref_polys', [])
        elif item.get('type') == 'jig':
            polys_to_draw = cam_data.get('ref_polys', [])
            if not polys_to_draw and cam_data.get('poly_jig'):
                polys_to_draw = [cam_data.get('poly_jig')]
        else:
            poly_part = cam_data.get('poly_rib_with_supports')
            polys_to_draw = [poly_part] if poly_part and not poly_part.is_empty else []

        for p_draw in polys_to_draw:
            if p_draw and not p_draw.is_empty:
                for g in (p_draw.geoms if p_draw.geom_type == 'MultiPolygon' else [p_draw]):
                    ext = np.array(g.exterior.coords)
                    self.cad_view.add_polyline(ext, "#38bdf8", width=1.0, style=Qt.DashLine, alpha=0.5, label="Part Outline (Ref)")
                    for interior in g.interiors:
                        inte = np.array(interior.coords)
                        self.cad_view.add_polyline(inte, "#38bdf8", width=0.8, style=Qt.DotLine, alpha=0.4)

        if item.get('type') in ('te_balsa', 'spar_balsa') and cam_data.get('wcs_holes'):
            for wh in cam_data['wcs_holes']:
                wh_arr = np.array(wh)
                self.cad_view.add_polyline(wh_arr, "#ef4444", width=0.9, style=Qt.DotLine, alpha=0.6)
        elif item.get('type') == 'jig' and cam_data.get('wcs_holes'):
            for wh in cam_data['wcs_holes']:
                hx, hy, hr = wh
                ang = np.linspace(0, 2*np.pi, 24)
                h_pts = np.column_stack([hx + hr * np.cos(ang), hy + hr * np.sin(ang)])
                self.cad_view.add_polyline(h_pts, "#ef4444", width=0.8, style=Qt.DotLine, alpha=0.5)

        from shapely.geometry import LineString
        curr_pos = None
        toolpaths = cam_data.get('toolpaths', [])

        for tp in toolpaths:
            path_3d = tp['path_3d']
            if not path_3d or len(path_3d) < 2:
                continue
            start_pt = path_3d[0]

            if curr_pos is not None:
                self.cad_view.add_polyline([[curr_pos[0], curr_pos[1]], [start_pt[0], start_pt[1]]],
                                          "#38bdf8", width=1.2, style=Qt.DotLine, alpha=0.85, label="Rapid Move (G0)")

            tp_type = tp.get('type')
            if tp_type == 'marking':
                pts_xy = np.array([[pt[0], pt[1]] for pt in path_3d])
                self.cad_view.add_polyline(pts_xy, "#eab308", width=3.5, width_mm=tool_dia, style=Qt.SolidLine, alpha=0.45, label=f"Marking Swath (ø{tool_dia:.1f}mm)")
                self.cad_view.add_polyline(pts_xy, "#fde047", width=1.1, style=Qt.SolidLine, alpha=0.95, label=f"Marking Engrave (Z={tp.get('z_cut', -0.5):.1f}mm)")
                curr_pos = (path_3d[-1][0], path_3d[-1][1])
                continue

            self.cad_view.add_marker(start_pt[0], start_pt[1], shape='o',
                                     color='#22c55e', fill_color='#15803d', size=5, label="Plunge Point (G1)")

            pts_xy = np.array([[pt[0], pt[1]] for pt in path_3d])
            try:
                ls = LineString(pts_xy)
                swath = ls.buffer(tool_radius, cap_style=1)
                sw_color = "#f97316" if tp_type == 'hole' else "#38bdf8"
                sw_label = f"Hole Cut (ø{2*tp.get('radius', tool_dia):.1f}mm)" if tp_type == 'hole' else f"Cut Swath (ø{tool_dia:.1f}mm)"
                if getattr(swath, 'geom_type', '') == 'Polygon':
                    sw_c = np.array(swath.exterior.coords)
                    self.cad_view.add_polygon(sw_c, fill_color=sw_color, alpha=0.25, label=sw_label)
                elif getattr(swath, 'geom_type', '') == 'MultiPolygon':
                    for sg in swath.geoms:
                        sw_c = np.array(sg.exterior.coords)
                        self.cad_view.add_polygon(sw_c, fill_color=sw_color, alpha=0.25, label=sw_label)
            except Exception:
                pass

            for k in range(len(path_3d) - 1):
                p1 = path_3d[k]
                p2 = path_3d[k+1]
                avg_z = (p1[2] + p2[2]) / 2.0

                if tp.get('specific_z') is not None:
                    self.cad_view.add_polyline([[p1[0], p1[1]], [p2[0], p2[1]]], color='#d946ef', style=Qt.DashLine, width=2.0, label="Snap Groove Cut")
                elif tp_type == 'hole':
                    self.cad_view.add_polyline([[p1[0], p1[1]], [p2[0], p2[1]]], color='#f97316', width=2.2, label=f"Hole Bore (Z={cut_z:.1f})")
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

        if item.get('type') in ['jig', 'te_balsa', 'spar_balsa']:
            self.cad_view.set_labels("X rel to Stock Origin (mm)", "Y rel to Stock Origin (mm)")
            if not getattr(self.cad_view, 'user_zoomed', False):
                all_tp_pts = []
                for tp in cam_data.get('toolpaths', []):
                    all_tp_pts.extend([[pt[0], pt[1]] for pt in tp.get('path_3d', [])])
                for p_draw in polys_to_draw:
                    if p_draw and not p_draw.is_empty:
                        for g in (p_draw.geoms if p_draw.geom_type == 'MultiPolygon' else [p_draw]):
                            all_tp_pts.extend(list(g.exterior.coords))
                if all_tp_pts:
                    tp_arr = np.array(all_tp_pts)
                    min_x_val = min(float(np.min(tp_arr[:, 0])), 0.0)
                    min_y_val = min(float(np.min(tp_arr[:, 1])), 0.0)
                    max_x_val = float(np.max(tp_arr[:, 0]))
                    max_y_val = float(np.max(tp_arr[:, 1]))
                    pad_x = max((max_x_val - min_x_val) * 0.1, 10.0)
                    pad_y = max((max_y_val - min_y_val) * 0.15, 10.0)
                    self.cad_view.set_custom_limits(
                        (min_x_val - pad_x, max_x_val + pad_x),
                        (min_y_val - pad_y, max_y_val + pad_y)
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
            mesh.invert()
            title = f"{item['label']} - 3D TE Balsa (t=1.0mm)"
            mat_name = p.get('mat_te_balsa', 'Wood (Brown)')
            self.cad_3d_view.set_single_model(mesh, color_rgba=[234, 179, 8, 255], title=title, material_name=mat_name)
            return

        elif item.get('type') == 'spar_balsa':
            res = self.engine.generate_rib_at_y(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val)
            self._cached_single_result = res
            self._cached_single_params = p
            sb_parts = getattr(res, 'spar_balsa_parts', None) or []
            if not sb_parts:
                self.cad_3d_view.clear()
                return
            sb_t = float(p.get('spar_balsa_thick', 1.0) or 1.0)
            meshes = []
            for sb in sb_parts:
                ext = sb.get('exterior')
                if ext is None or len(ext) < 3:
                    continue
                holes = [h for h in sb.get('holes', []) if h is not None and len(h) >= 3]
                poly = Polygon(ext, holes=holes).buffer(0)
                if poly.is_empty:
                    continue
                m = trimesh.creation.extrude_polygon(poly, height=sb_t)
                v = m.vertices.copy()
                m.vertices = np.column_stack([v[:, 0], v[:, 2] - sb_t / 2.0, v[:, 1]])
                m.invert()
                meshes.append(m)
            if not meshes:
                self.cad_3d_view.clear()
                return
            mesh = trimesh.util.concatenate(meshes) if len(meshes) > 1 else meshes[0]
            title = f"{item['label']} - 3D Spar Hole Balsa (t={sb_t:g}mm)"
            mat_name = p.get('mat_spar_balsa', 'Wood (Brown)')
            self.cad_3d_view.set_single_model(mesh, color_rgba=[234, 179, 8, 255], title=title, material_name=mat_name)
            return

        elif item.get('type') == 'custom_dxf':
            parts_list = self.get_custom_dxf_parts_data()
            p_idx = item.get('part_idx', 0)
            cp = parts_list[p_idx] if 0 <= p_idx < len(parts_list) else None
            if not cp:
                self.cad_3d_view.clear()
                return
            polys_data = self.engine.load_dxf_polygons(cp.get('dxf_path', ''))
            if not polys_data:
                self.cad_3d_view.clear()
                return
            ox, oy = float(cp.get('x', 0.0)), float(cp.get('y', 0.0))
            th = max(float(cp.get('thickness', 3.0) or 3.0), 0.01)
            r_th = np.radians(float(cp.get('rotation', 0.0) or 0.0))
            cos_r, sin_r = float(np.cos(r_th)), float(np.sin(r_th))
            s_th = np.radians(-float(p.get('base_aoa', 0.0) or 0.0))
            cos_s, sin_s = float(np.cos(s_th)), float(np.sin(s_th))
            def _rot_pt(px, py):
                fpx, fpy = float(px), float(py)
                rx = fpx * cos_r - fpy * sin_r
                ry = fpx * sin_r + fpy * cos_r
                tx, ty = rx + ox, ry + oy
                return (tx * cos_s - ty * sin_s, tx * sin_s + ty * cos_s)
            meshes = []
            for pd in polys_data:
                ext = pd.get('exterior')
                if ext is None or len(ext) < 3:
                    continue
                ext_s = [_rot_pt(pt[0], pt[1]) for pt in ext]
                holes_s = [[_rot_pt(pt[0], pt[1]) for pt in h] for h in pd.get('holes', []) if h is not None and len(h) >= 3]
                poly = Polygon(ext_s, holes=holes_s).buffer(0)
                if poly.is_empty:
                    continue
                for g in (list(poly.geoms) if poly.geom_type == 'MultiPolygon' else [poly]):
                    if g.geom_type == 'Polygon' and g.area > 0.05:
                        m = trimesh.creation.extrude_polygon(g, height=th)
                        v = m.vertices.copy()
                        m.vertices = np.column_stack([v[:, 0], v[:, 2] - th / 2.0, v[:, 1]])
                        m.invert()
                        meshes.append(m)
            if not meshes:
                self.cad_3d_view.clear()
                return
            mesh = trimesh.util.concatenate(meshes) if len(meshes) > 1 else meshes[0]
            title = f"Ext: {cp['name']} - 3D (t={th:g}mm, {cp['material']})"
            self.cad_3d_view.set_single_model(mesh, color_rgba=[244, 63, 94, 255], title=title, material_name=cp['material'])
            return

        elif item.get('type') == 'jig':
            res_jig = self.engine.generate_jig_at_y(p, y_local, return_full=True, j_idx=item.get('jig_idx', 0), wing_name=p.get('wing_name', ''))
            jig_pts = res_jig.get('jig_pts', []) if res_jig else []
            if not jig_pts or len(jig_pts) < 3:
                self.cad_3d_view.clear()
                return
            poly = Polygon(jig_pts)
            mesh = trimesh.creation.extrude_polygon(poly, height=5.0)
            v = mesh.vertices.copy()
            mesh.vertices = np.column_stack([v[:, 0], v[:, 2] - 2.5, v[:, 1]])
            mesh.invert()
            title = f"{item['label']} - 3D Jig (t=5.0mm)"
            self.cad_3d_view.set_single_model(mesh, color_rgba=[37, 99, 235, 255], title=title)
            return

        else:
            # 通常リブ / カーボンリブ
            res = self._generate_rib_for_item(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val, loc=item.get('loc', 'root'), pos=item.get('pos', 'inner'))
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
                    hole_f2 = getattr(res, 'hole_f2', None)
                    holes = [h for h in [res.hole_m, res.hole_r, res.hole_f, hole_f2, res.hole_b1, res.hole_b2] + (res.final_truss_holes or []) + (res.diag_poly_pts_list or []) if h is not None and len(h) >= 3]
            else:
                pts = res.final_rib_mod if len(res.final_rib_mod) > 0 else res.final_rib_orig
                if pts is None or len(pts) < 3:
                    self.cad_3d_view.clear()
                    return
                holes = []
                hole_f2 = getattr(res, 'hole_f2', None)
                for h in [res.hole_m, res.hole_r, res.hole_f, hole_f2, res.hole_b1, res.hole_b2]:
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
                    y_std_s_tb, _ = self.engine.get_rib_extrude_range(
                        y_local, idx, len(p.get('y_positions', [])), t_rib,
                        p.get('rib_extrude_align', '中心に合わせる'), p.get('wing_type', 'Right')
                    )
                    for side in ('rootside', 'tipside'):
                        b_pts, b_holes, _, b_ys, b_ye = self.engine.generate_te_balsa_side_at_y(p, y_local, idx, side=side)
                        if b_pts is not None and len(b_pts) >= 3:
                            bh_list = [h for h in (b_holes or []) if len(h) >= 3]
                            scene_rib_data.append((b_ys - y_std_s_tb, b_ye - b_ys, b_pts, bh_list, 'TE_Balsa'))

            if p.get('export_spar_balsa', True) and (p.get('main_spar_balsa_act', False) or p.get('rear_spar_balsa_act', False)) and not is_carbon:
                sb_parts = getattr(res, 'spar_balsa_parts', None) or []
                sb_thick = float(p.get('spar_balsa_thick', 1.0) or 1.0)
                if sb_thick > 0:
                    for sb in sb_parts:
                        ext = sb.get('exterior')
                        if ext is not None and len(ext) >= 3:
                            bh_list = [h for h in sb.get('holes', []) if h is not None and len(h) >= 3]
                            scene_rib_data.append((-sb_thick, sb_thick, ext, bh_list, 'Spar_Balsa'))
                            scene_rib_data.append((t_rib, sb_thick, ext, bh_list, 'Spar_Balsa'))

            # 3. 隣接カーボンリブ (Carbon Ribs: ルート/翼端で外側/内側に積層)
            if not is_carbon and p.get('export_carbon_ribs', True):
                y_pos_list = p.get('y_positions', [])
                is_c_wing = p.get('wing_type') in ('Center', '中央', 'center', 'Center (中央)')
                is_root_rib = (abs(y_local) < 1e-3) if is_c_wing else (idx == 0)
                is_tip_rib = (idx == 0 or idx == len(y_pos_list) - 1) if is_c_wing else (len(y_pos_list) > 0 and idx == len(y_pos_list) - 1)
                cr_out = (is_root_rib and getattr(self, 'cr_root_out_act', PyVar(False)).get()) or (is_tip_rib and getattr(self, 'cr_tip_out_act', PyVar(False)).get())
                cr_in = (is_root_rib and getattr(self, 'cr_root_in_act', PyVar(False)).get()) or (is_tip_rib and getattr(self, 'cr_tip_in_act', PyVar(False)).get())

                c_thick = float(p.get('cr_thick', 0.3))
                cr_loc = 'root' if is_root_rib else 'tip'
                total_ribs_loc = len(y_pos_list)
                y_std_s, _ = self.engine.get_rib_extrude_range(
                    y_local, idx, total_ribs_loc, t_rib,
                    p.get('rib_extrude_align', '中心に合わせる'), p.get('wing_type', 'Right')
                )
                for cr_active, cr_pos, cr_mkey in (
                    (cr_out, 'rootside' if is_root_rib else 'tipside', 'CarbonRibs_RootSide' if is_root_rib else 'CarbonRibs_TipSide'),
                    (cr_in, 'tipside' if is_root_rib else 'rootside', 'CarbonRibs_TipSide' if is_root_rib else 'CarbonRibs_RootSide'),
                ):
                    if not cr_active:
                        continue
                    res_cr = self._generate_rib_for_item(p, y_local, idx, c_thick, is_carbon=True, te_cut_override=p.get('te_cut', 0.0), loc=cr_loc, pos=cr_pos)
                    pts_cr = res_cr.final_rib_mod if len(res_cr.final_rib_mod) > 0 else res_cr.final_rib_orig
                    if pts_cr is not None and len(pts_cr) >= 3:
                        h_cr = [h for h in [res_cr.hole_m, res_cr.hole_r, res_cr.hole_f, getattr(res_cr, 'hole_f2', None), res_cr.hole_b1, res_cr.hole_b2] + (res_cr.final_truss_holes or []) + (res_cr.diag_poly_pts_list or []) if h is not None and len(h) >= 3]
                        cr_s, _ = self.engine.get_carbon_rib_extrude_range(
                            y_local, idx, total_ribs_loc, t_rib, c_thick,
                            p.get('rib_extrude_align', '中心に合わせる'), p.get('wing_type', 'Right'),
                            loc=cr_loc, pos=cr_pos,
                        )
                        scene_rib_data.append((cr_s - y_std_s, c_thick, pts_cr, h_cr, cr_mkey))

            # スパーパイプ（リブを貫通する円筒）
            other_meshes = {}
            from core.export_3d import Wing3DExporter
            pipe_len = max(80.0, t_rib * 4.0)
            y_pipe_start = t_rib / 2.0 - pipe_len / 2.0
            y_pipe_end = t_rib / 2.0 + pipe_len / 2.0

            spar_dia = float(getattr(res, 'spar_hole_dia', p.get('spar_hole_dia', 40.0)) or 40.0)
            spar_dv = float(getattr(res, 'spar_hole_dv', p.get('spar_hole_dv', spar_dia)) or spar_dia)
            if res.c_m is not None and spar_dia > 0:
                p_m = [[res.c_m[0], y_pipe_start, res.c_m[1]], [res.c_m[0], y_pipe_end, res.c_m[1]]]
                other_meshes['Main_Spar'] = Wing3DExporter.generate_pipe_mesh(p_m, (spar_dia / 2.0, spar_dv / 2.0), (max(0.1, spar_dia / 2.0 - 1.5), max(0.1, spar_dv / 2.0 - 1.5)))

            f_dia = p.get('front_spar_dia', 0.0)
            if res.c_f is not None and f_dia > 0:
                p_f = [[res.c_f[0], y_pipe_start, res.c_f[1]], [res.c_f[0], y_pipe_end, res.c_f[1]]]
                other_meshes['Front_Spar'] = Wing3DExporter.generate_pipe_mesh(p_f, f_dia / 2.0, max(0.1, f_dia / 2.0 - 1.0))

            f2_dia = float(p.get('front_spar2_dia', -1.0) or -1.0)
            c_f2 = getattr(res, 'c_f2', None)
            if c_f2 is not None and f2_dia > 0:
                p_f2 = [[c_f2[0], y_pipe_start, c_f2[1]], [c_f2[0], y_pipe_end, c_f2[1]]]
                other_meshes['Front_Spar_2'] = Wing3DExporter.generate_pipe_mesh(p_f2, f2_dia / 2.0, max(0.1, f2_dia / 2.0 - 1.0))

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
                'Front_Spar_2': get_mat_props('mat_front_spar', [30, 30, 30, 255]),
                'Rear_Spar': get_mat_props('mat_rear_spar', [30, 30, 30, 255]),
                'Rib_Cap': get_mat_props('mat_rib_caps', [30, 30, 30, 255]),
                'TE_Balsa': get_mat_props('mat_te_balsa', [205, 170, 125, 255]),
                'Spar_Balsa': get_mat_props('mat_spar_balsa', [205, 170, 125, 255]),
                'CarbonRibs': get_mat_props('mat_carbon_ribs', [30, 30, 30, 255]),
                'CarbonRibs_Inner': get_mat_props('mat_carbon_ribs', [30, 30, 30, 255]),
                'CarbonRibs_Outer': get_mat_props('mat_carbon_ribs', [30, 30, 30, 255]),
                'CarbonRibs_RootSide': get_mat_props('mat_carbon_ribs', [30, 30, 30, 255]),
                'CarbonRibs_TipSide': get_mat_props('mat_carbon_ribs', [30, 30, 30, 255]),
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

    def draw_2d_planform(self, p=None, fast_mode=False):
        """
        翼全体の2D平面形（Top-Down Planform）を2D CADビューにパラメトリック描画。
        桁（Main Spar）、F/Rスパー（Front/Rear Spar）、リブ（Ribs / Carbon Ribs）、
        後縁（TE / TE Cut / Plank）、Xブレース（X-Braces）、ジグ（Jigs）を真上から見た図。
        """
        if p is None:
            p = self._get_builder_params()
        p['fast_mode'] = fast_mode

        self.cad_view.clear()

        wing_type = p.get('wing_type', 'Right')
        is_left = wing_type in ('Left', '左', 'left', 'Left (左翼)')
        is_center = wing_type in ('Center', '中央', 'center', 'Center (中央)')
        effective_joint = 0.0 if is_center else float(p.get('joint_length', 0.0))
        wing_span = float(p.get('wing_span', 3000.0))
        y_positions = p.get('y_positions', [])
        if not y_positions:
            self.cad_view.set_title("No rib positions calculated")
            self.cad_view.update()
            return

        def to_global(y_local):
            if is_center:
                return float(y_local)
            elif is_left:
                return -float(y_local)
            else:
                return float(y_local)

        f1 = p.get('file1', '')
        f2 = p.get('file2', '')
        pts1 = self.engine.load_dat(f1) if f1 else []
        pts2 = self.engine.load_dat(f2) if f2 else []
        if len(pts1) == 0 or len(pts2) == 0:
            self.cad_view.set_title("Missing valid airfoil .dat files")
            self.cad_view.update()
            return

        y_global_list = []
        y_cad_le_list = []
        y_cad_te_orig_list = []
        y_cad_te_cut_list = []
        y_cad_te_part_start_list = []
        y_cad_plank_list = []
        y_cad_front_list = []
        y_cad_front2_list = []
        y_cad_rear_list = []

        # ストリンガー（通常＋局所）平面形用セグメント管理
        stringers_data = p.get('stringers_data', [])
        str_segments = {}     # sid -> list of segments; each segment is list of (yg, y_cad_low, y_cad_high)
        str_last_rib = {}     # sid -> last rib index
        str_meta = {}         # sid -> {'is_local': bool, 'pos': float, 'plank_int': bool}
        str_order = []

        te_cut = float(p.get('te_cut', 0.0) or 0.0)
        te_overlap = float(p.get('te_overlap', 0.0) or 0.0)
        plank_end = float(p.get('plank_end', 0.0) or 0.0)
        t_rib = float(p.get('rib_thick', 3.0))
        cr_thick = float(p.get('cr_thick', 1.0))
        carbon_rib_configs = p.get('carbon_rib_configs', [])

        front_dx_root = float(p.get('front_spar_dx_root', p.get('front_spar_dx', 0.0)) or 0.0)
        front_dx_tip = float(p.get('front_spar_dx_tip', p.get('front_spar_dx', 0.0)) or 0.0)
        front_dy_root = float(p.get('front_spar_dy_root', p.get('front_spar_dy', 0.0)) or 0.0)
        front_dy_tip = float(p.get('front_spar_dy_tip', p.get('front_spar_dy', 0.0)) or 0.0)

        front2_dx_root = float(p.get('front_spar2_dx_root', p.get('front_spar2_dx', 0.0)) or 0.0)
        front2_dx_tip = float(p.get('front_spar2_dx_tip', p.get('front_spar2_dx', 0.0)) or 0.0)
        front2_dy_root = float(p.get('front_spar2_dy_root', p.get('front_spar2_dy', 0.0)) or 0.0)
        front2_dy_tip = float(p.get('front_spar2_dy_tip', p.get('front_spar2_dy', 0.0)) or 0.0)

        rear_dx_root = float(p.get('rear_spar_dx_root', p.get('rear_spar_dx', 0.0)) or 0.0)
        rear_dx_tip = float(p.get('rear_spar_dx_tip', p.get('rear_spar_dx', 0.0)) or 0.0)
        rear_dy_root = float(p.get('rear_spar_dy_root', p.get('rear_spar_dy', 0.0)) or 0.0)
        rear_dy_tip = float(p.get('rear_spar_dy_tip', p.get('rear_spar_dy', 0.0)) or 0.0)

        # 1. 翼ステーションごとの計算 & リブ矩形描画
        for i, y_local in enumerate(y_positions):
            chord, spar_pct, washout, blend, xb_t, x_dia = self.engine.get_local_params(p, y_local)
            b_pts = self.engine.resample_airfoil(pts1, 200) * (1.0 - blend) + self.engine.resample_airfoil(pts2, 200) * blend
            scaled = b_pts * chord

            le_idx = np.argmin(scaled[:, 0])
            u_x_orig, u_y_orig = scaled[:le_idx+1, 0][::-1], scaled[:le_idx+1, 1][::-1]
            l_x_orig, l_y_orig = scaled[le_idx:, 0], scaled[le_idx:, 1]

            if p.get('le_interp_active', False):
                u_x_orig, u_y_orig, l_x_orig, l_y_orig = self.engine.interpolate_leading_edge(
                    u_x_orig, u_y_orig, l_x_orig, l_y_orig, chord,
                    float(p.get('le_interp_range', 10.0)), int(p.get('le_interp_divisions', 50))
                )

            spar_x = chord * (spar_pct / 100.0)
            spar_y = (np.interp(spar_x, u_x_orig, u_y_orig) + np.interp(spar_x, l_x_orig, l_y_orig)) / 2.0

            w_th = np.radians(-washout)
            R = np.array([[np.cos(w_th), -np.sin(w_th)], [np.sin(w_th), np.cos(w_th)]])

            scaled_orig = np.vstack((
                np.column_stack((u_x_orig[::-1], u_y_orig[::-1])),
                np.column_stack((l_x_orig[1:], l_y_orig[1:]))
            ))
            rot_orig = (scaled_orig - [spar_x, spar_y]).dot(R.T)
            x_le_rel = rot_orig[:, 0].min()
            x_te_orig_rel = rot_orig[:, 0].max()

            if te_cut > 0:
                u_pts_rev = np.column_stack((u_x_orig[::-1], u_y_orig[::-1]))
                dist_u = np.zeros(len(u_pts_rev))
                dist_u[1:] = np.cumsum(np.linalg.norm(np.diff(u_pts_rev, axis=0), axis=1))
                cut_u_x = np.interp(te_cut, dist_u, u_pts_rev[:, 0])
                cut_u_y = np.interp(te_cut, dist_u, u_pts_rev[:, 1])
                P_u_rot_rel = (np.array([cut_u_x, cut_u_y]) - [spar_x, spar_y]).dot(R.T)
                x_te_cut_rel = P_u_rot_rel[0]

                te_part_len = te_cut + max(0.0, te_overlap)
                tp_u_x = np.interp(te_part_len, dist_u, u_pts_rev[:, 0])
                tp_u_y = np.interp(te_part_len, dist_u, u_pts_rev[:, 1])
                P_tp_rot_rel = (np.array([tp_u_x, tp_u_y]) - [spar_x, spar_y]).dot(R.T)
                x_te_part_start_rel = P_tp_rot_rel[0]
            else:
                x_te_cut_rel = x_te_orig_rel
                x_te_part_start_rel = x_te_orig_rel

            if plank_end > 0:
                p_u_end_x = chord * (plank_end / 100.0)
                p_u_end_y = float(np.interp(p_u_end_x, u_x_orig, u_y_orig))
                P_plank_rel = (np.array([p_u_end_x, p_u_end_y]) - [spar_x, spar_y]).dot(R.T)
                x_plank_end_rel = P_plank_rel[0]
            else:
                x_plank_end_rel = x_le_rel

            s_th = np.radians(-float(p.get('base_aoa', 0.0) or 0.0))
            R_spar = np.array([[np.cos(s_th), -np.sin(s_th)], [np.sin(s_th), np.cos(s_th)]])

            t_val = blend
            f_dx = front_dx_root * (1.0 - t_val) + front_dx_tip * t_val
            f_dy = front_dy_root * (1.0 - t_val) + front_dy_tip * t_val
            c_f_rel = np.array([f_dx, f_dy]).dot(R_spar.T)

            f2_dx = front2_dx_root * (1.0 - t_val) + front2_dx_tip * t_val
            f2_dy = front2_dy_root * (1.0 - t_val) + front2_dy_tip * t_val
            c_f2_rel = np.array([f2_dx, f2_dy]).dot(R_spar.T)

            r_dx = rear_dx_root * (1.0 - t_val) + rear_dx_tip * t_val
            r_dy = rear_dy_root * (1.0 - t_val) + rear_dy_tip * t_val
            c_r_rel = np.array([r_dx, r_dy]).dot(R_spar.T)

            yg = to_global(y_local)
            y_cad_le = -x_le_rel
            y_cad_te_orig = -x_te_orig_rel
            y_cad_te_cut = -x_te_cut_rel
            y_cad_te_part_start = -x_te_part_start_rel
            y_cad_plank = -x_plank_end_rel
            y_cad_front = -c_f_rel[0]
            y_cad_front2 = -c_f2_rel[0]
            y_cad_rear = -c_r_rel[0]

            y_global_list.append(yg)
            y_cad_le_list.append(y_cad_le)
            y_cad_te_orig_list.append(y_cad_te_orig)
            y_cad_te_cut_list.append(y_cad_te_cut)
            y_cad_te_part_start_list.append(y_cad_te_part_start)
            y_cad_plank_list.append(y_cad_plank)
            y_cad_front_list.append(y_cad_front)
            y_cad_front2_list.append(y_cad_front2)
            y_cad_rear_list.append(y_cad_rear)

            # ストリンガー（通常＋局所）の平面形座標を収集
            if stringers_data:
                active_s_data = self.engine.filter_stringers_for_y(stringers_data, y_local, wing_type)
                if active_s_data:
                    x_all, y_all, s_all, nx_s, ny_s, _ = self.engine.get_loop_curve(u_x_orig, u_y_orig, l_x_orig, l_y_orig, chord)
                    for s_idx, st in enumerate(active_s_data):
                        sid = st.get('id', f'str_idx_{s_idx}')
                        pos_pct = float(st.get('pos', 0.0))
                        w_mm = float(st.get('w', 5.0))
                        px = float(np.interp(pos_pct, s_all, x_all))
                        py = float(np.interp(pos_pct, s_all, y_all))
                        nxi = float(np.interp(pos_pct, s_all, nx_s))
                        nyi = float(np.interp(pos_pct, s_all, ny_s))
                        nrm = (nxi**2 + nyi**2) ** 0.5
                        if nrm == 0:
                            nrm = 1.0
                        nxi /= nrm
                        nyi /= nrm
                        vec_t_loop = np.array([-nyi, nxi])
                        vec_t_le = vec_t_loop if pos_pct < 0 else -vec_t_loop
                        p_te = np.array([px, py])
                        p_le = p_te + vec_t_le * w_mm
                        p_te_rel = (p_te - [spar_x, spar_y]).dot(R.T)
                        p_le_rel = (p_le - [spar_x, spar_y]).dot(R.T)
                        yc1 = -float(p_te_rel[0])
                        yc2 = -float(p_le_rel[0])
                        yc_lo, yc_hi = (yc1, yc2) if yc1 <= yc2 else (yc2, yc1)

                        if sid not in str_segments:
                            str_segments[sid] = [[(yg, yc_lo, yc_hi)]]
                            str_order.append(sid)
                            str_meta[sid] = {
                                'is_local': str(sid).startswith('lstr_'),
                                'pos': pos_pct,
                                'plank_int': bool(st.get('plank_int', False)),
                            }
                        elif str_last_rib.get(sid) == i - 1:
                            str_segments[sid][-1].append((yg, yc_lo, yc_hi))
                        else:
                            str_segments[sid].append([(yg, yc_lo, yc_hi)])
                        str_last_rib[sid] = i

            # リブ矩形 (標準リブ・エンドリブ厚反映)
            rib_align = p.get('rib_extrude_align', '中心に合わせる')
            t_this_plan = self.engine.get_rib_thickness_at_index(p, i, len(y_positions), y_local)
            y_s_loc, y_e_loc = self.engine.get_rib_extrude_range(y_local, i, len(y_positions), t_this_plan, rib_align, wing_type)
            yg_s = to_global(y_s_loc)
            yg_e = to_global(y_e_loc)
            y0_rib = min(yg_s, yg_e)
            y1_rib = max(yg_s, yg_e)
            rib_box = [(y0_rib, y_cad_te_cut), (y1_rib, y_cad_te_cut), (y1_rib, y_cad_le), (y0_rib, y_cad_le)]
            self.cad_view.add_polygon(rib_box, fill_color="#334155", border_color="#64748b", border_width=1.0, alpha=0.7, label="Ribs (リブ)")

            # カーボンリブ
            cconfs = [c for c in carbon_rib_configs if c.get('act') and c.get('idx') == i]
            for cconf in cconfs:
                if is_left:
                    y0_cr = y1_rib if cconf.get('pos') == 'inner' else (y0_rib - cr_thick)
                    y1_cr = y0_cr + cr_thick
                elif is_center and i == 0:  # Left tip
                    y0_cr = y1_rib if cconf.get('pos') == 'inner' else (y0_rib - cr_thick)
                    y1_cr = y0_cr + cr_thick
                elif (is_center and i == len(y_positions) - 1) or cconf.get('loc') == 'tip':
                    y0_cr = (y0_rib - cr_thick) if cconf.get('pos') == 'inner' else y1_rib
                    y1_cr = y0_cr + cr_thick
                else:  # root or intermediate
                    y0_cr = y1_rib if cconf.get('pos') == 'inner' else (y0_rib - cr_thick)
                    y1_cr = y0_cr + cr_thick
                # 範囲指定の反映
                s1_cr = float(p.get('cr_start', 0.0) if p.get('cr_start') not in (None, '') else 0.0)
                s2_cr = float(p.get('cr_end', 100.0) if p.get('cr_end') not in (None, '') else 100.0)
                if (s1_cr < 0 and s2_cr > 0) or (s2_cr < 0 and s1_cr > 0):
                    pct_cr_s = (abs(s1_cr) + abs(s2_cr)) / 2.0
                    pct_cr_e = 100.0
                else:
                    pct_cr_s = min(abs(s1_cr), abs(s2_cr))
                    pct_cr_e = max(abs(s1_cr), abs(s2_cr))

                y_cr_start = y_cad_le + (y_cad_te_orig - y_cad_le) * (pct_cr_s / 100.0)
                y_cr_end = y_cad_le + (y_cad_te_orig - y_cad_le) * (pct_cr_e / 100.0)
                if cconf.get('te', False) and pct_cr_e >= 100.0:
                    y_cr_end = min(y_cr_end, y_cad_te_cut)
                cr_box = [(y0_cr, y_cr_end), (y1_cr, y_cr_end), (y1_cr, y_cr_start), (y0_cr, y_cr_start)]
                self.cad_view.add_polygon(cr_box, fill_color="#0284c7", border_color="#38bdf8", border_width=1.0, alpha=0.85, label="Carbon Rib (カーボンリブ)")

        # 2. ジグ（Jigs）の描画
        jig_str = p.get('jig_y_positions', '')
        t_jig = float(p.get('jig_thickness', 20.0))
        jig_align = p.get('jig_extrude_align', '中心に合わせる')
        if jig_str:
            jigs = [float(v.strip()) for v in str(jig_str).split(',') if v.strip()]
            jig_stations = []
            for jy in jigs:
                jig_stations.append(jy)
                if is_center and jy > 0 and -jy not in jigs:
                    jig_stations.append(-jy)
            for jy in jig_stations:
                jy_s_loc, jy_e_loc = self.engine.get_jig_extrude_range(jy, t_jig, jig_align, wing_type)
                jyg_s = to_global(jy_s_loc)
                jyg_e = to_global(jy_e_loc)
                y_j0 = min(jyg_s, jyg_e)
                y_j1 = max(jyg_s, jyg_e)
                jy_g = to_global(jy)

                res_jig = self.engine.generate_jig_at_y(p, jy, return_full=True)
                if res_jig and res_jig.get('jig_pts'):
                    j_pts = np.array(res_jig['jig_pts'])
                    c_m = res_jig.get('c_m', [0, 0])
                    y_cad_front = -(j_pts[:, 0].min() - c_m[0])
                    y_cad_back = -(j_pts[:, 0].max() - c_m[0])
                    c_f_jig = res_jig.get('c_f')
                    c_f2_jig = res_jig.get('c_f2')
                    c_r_jig = res_jig.get('c_r')
                else:
                    y_cad_front = float(np.interp(abs(jy), np.abs(y_positions), y_cad_le_list)) + 10.0
                    y_cad_back = float(np.interp(abs(jy), np.abs(y_positions), y_cad_te_orig_list)) - 10.0
                    c_f_jig, c_f2_jig, c_r_jig = None, None, None

                jbox = [(y_j0, y_cad_back), (y_j1, y_cad_back), (y_j1, y_cad_front), (y_j0, y_cad_front)]
                self.cad_view.add_polygon(jbox, fill_color="#ef4444", border_color="#dc2626", border_width=1.5, alpha=0.25, label="Jig (ジグ)")

                self.cad_view.add_marker(jy_g, 0.0, shape='+', color='#dc2626', size=8, label=None)
                if c_f_jig is not None and float(p.get('front_spar_dia', 0.0) or 0.0) > 0:
                    self.cad_view.add_marker(jy_g, -(c_f_jig[0] - c_m[0]), shape='+', color='#10b981', size=6, label=None)
                if c_f2_jig is not None and float(p.get('front_spar2_dia', -1.0) or -1.0) > 0:
                    self.cad_view.add_marker(jy_g, -(c_f2_jig[0] - c_m[0]), shape='+', color='#06b6d4', size=6, label=None)
                if c_r_jig is not None and float(p.get('rear_spar_dia', 0.0) or 0.0) > 0:
                    self.cad_view.add_marker(jy_g, -(c_r_jig[0] - c_m[0]), shape='+', color='#ef4444', size=6, label=None)

        # 2.5 外部 DXF パーツ
        for cp in p.get('custom_dxf_parts', []):
            if not isinstance(cp, dict) or not cp.get('active', True):
                continue
            polys_data = self.engine.load_dxf_polygons(cp.get('dxf_path', ''))
            if not polys_data:
                continue
            ox = float(cp.get('x', 0.0) or 0.0)
            oy = float(cp.get('y', 0.0) or 0.0)
            sy = float(cp.get('span_y', 0.0) or 0.0)
            th = max(float(cp.get('thickness', 3.0) or 3.0), 0.1)
            ys, ye = self.engine.get_custom_part_extrude_range(sy, th, cp.get('extrude_align', '中心に合わせる'), wing_type)
            if is_left:
                ys, ye = -ye, -ys
            r_th = np.radians(float(cp.get('rotation', 0.0) or 0.0))
            cos_r, sin_r = float(np.cos(r_th)), float(np.sin(r_th))
            s_th = np.radians(-float(p.get('base_aoa', 0.0) or 0.0))
            cos_s, sin_s = float(np.cos(s_th)), float(np.sin(s_th))
            all_xs = [
                ((float(pt[0]) * cos_r - float(pt[1]) * sin_r) + ox) * cos_s
                - ((float(pt[0]) * sin_r + float(pt[1]) * cos_r) + oy) * sin_s
                for pd in polys_data for pt in pd['exterior']
            ]
            if not all_xs:
                continue
            y_cad_hi = -min(all_xs)
            y_cad_lo = -max(all_xs)
            cbox = [(ys, y_cad_lo), (ye, y_cad_lo), (ye, y_cad_hi), (ys, y_cad_hi)]
            self.cad_view.add_polygon(cbox, fill_color="#f43f5e", border_color="#e11d48", border_width=1.6, alpha=0.5, label="External DXF Parts")

        # 3. 主桁（Main Spar）
        joint_len = float(p.get('joint_length', 0.0) or 0.0)
        if is_center:
            y_ms0 = -wing_span / 2.0
            y_ms1 = wing_span / 2.0
            dh_0, _ = self.engine.get_main_spar_dia_at_y(p, 0.0)
            dh_tip, _ = self.engine.get_main_spar_dia_at_y(p, wing_span / 2.0)
            ms_poly = [
                (y_ms0, -dh_tip/2.0), (0.0, -dh_0/2.0), (y_ms1, -dh_tip/2.0),
                (y_ms1, dh_tip/2.0), (0.0, dh_0/2.0), (y_ms0, dh_tip/2.0)
            ]
        elif is_left:
            y_ms0 = -wing_span
            y_ms1 = joint_len
            dh_0, _ = self.engine.get_main_spar_dia_at_y(p, 0.0)
            dh_tip, _ = self.engine.get_main_spar_dia_at_y(p, wing_span)
            dh_j, _ = self.engine.get_main_spar_dia_at_y(p, -joint_len)
            ms_poly = [
                (y_ms0, -dh_tip/2.0), (0.0, -dh_0/2.0), (y_ms1, -dh_j/2.0),
                (y_ms1, dh_j/2.0), (0.0, dh_0/2.0), (y_ms0, dh_tip/2.0)
            ]
        else:
            y_ms0 = -joint_len
            y_ms1 = wing_span
            dh_0, _ = self.engine.get_main_spar_dia_at_y(p, 0.0)
            dh_tip, _ = self.engine.get_main_spar_dia_at_y(p, wing_span)
            dh_j, _ = self.engine.get_main_spar_dia_at_y(p, -joint_len)
            ms_poly = [
                (y_ms0, -dh_j/2.0), (0.0, -dh_0/2.0), (y_ms1, -dh_tip/2.0),
                (y_ms1, dh_tip/2.0), (0.0, dh_0/2.0), (y_ms0, dh_j/2.0)
            ]

        self.cad_view.add_polygon(ms_poly, fill_color="#f59e0b", border_color="#f59e0b", border_width=1.5, alpha=0.18, label="Main Spar (主桁)")
        self.cad_view.add_polyline([(y_ms0, 0.0), (y_ms1, 0.0)], "#f59e0b", width=1.0, style=Qt.DashLine)

        # 3.1 主桁接合部（Joint Sleeves: 根リブ Y=0 基準、接合部領域は負の値）
        joint_sleeves = p.get('joint_sleeves', [])
        for js in joint_sleeves:
            js_s = float(js.get('start', 0.0) or 0.0)
            js_e = float(js.get('end', 0.0) or 0.0)
            out_dia = float(js.get('out_dia', 0.0) or 0.0)
            if out_dia <= 0:
                dh_js, _ = self.engine.get_main_spar_dia_at_y(p, (js_s + js_e) / 2.0)
                out_dia = dh_js + 10.0
            r_out = out_dia / 2.0
            if js_s != js_e:
                if is_center:
                    js_y0 = min(js_s, js_e)
                    js_y1 = max(js_s, js_e)
                    js_box = [(js_y0, -r_out), (js_y1, -r_out), (js_y1, r_out), (js_y0, r_out)]
                    self.cad_view.add_polygon(js_box, fill_color="#64748b", border_color="#94a3b8", border_width=1.2, alpha=0.35, label="Joint Sleeve (主桁接合部)")
                    if js_y0 >= 0.0 and js_y1 > 0.0:
                        js_box_c = [(-js_y1, -r_out), (-js_y0, -r_out), (-js_y0, r_out), (-js_y1, r_out)]
                        self.cad_view.add_polygon(js_box_c, fill_color="#64748b", border_color="#94a3b8", border_width=1.2, alpha=0.35, label="Joint Sleeve (主桁接合部)")
                else:
                    g0 = to_global(js_s)
                    g1 = to_global(js_e)
                    js_y0 = min(g0, g1)
                    js_y1 = max(g0, g1)
                    js_box = [(js_y0, -r_out), (js_y1, -r_out), (js_y1, r_out), (js_y0, r_out)]
                    self.cad_view.add_polygon(js_box, fill_color="#64748b", border_color="#94a3b8", border_width=1.2, alpha=0.35, label="Joint Sleeve (主桁接合部)")

        # 4. 位置合わせスパ 1 & 2（Align Spar 1 / 2）
        d_f = float(p.get('front_spar_dia', 0.0) or 0.0)
        if d_f > 0:
            pts_f_upper = [(yg, yc + d_f/2.0) for yg, yc in zip(y_global_list, y_cad_front_list)]
            pts_f_lower = [(yg, yc - d_f/2.0) for yg, yc in zip(y_global_list, y_cad_front_list)]
            pts_f_poly = pts_f_upper + pts_f_lower[::-1]
            self.cad_view.add_polygon(pts_f_poly, fill_color="#10b981", border_color="#10b981", border_width=1.5, alpha=0.18, label="Align Spar 1 (位置合わせスパ1)")
            self.cad_view.add_polyline(list(zip(y_global_list, y_cad_front_list)), "#10b981", width=1.0, style=Qt.DashLine, label="Align Spar 1 (位置合わせスパ1)")

        d_f2 = float(p.get('front_spar2_dia', -1.0) or -1.0)
        if d_f2 > 0:
            pts_f2_upper = [(yg, yc + d_f2/2.0) for yg, yc in zip(y_global_list, y_cad_front2_list)]
            pts_f2_lower = [(yg, yc - d_f2/2.0) for yg, yc in zip(y_global_list, y_cad_front2_list)]
            pts_f2_poly = pts_f2_upper + pts_f2_lower[::-1]
            self.cad_view.add_polygon(pts_f2_poly, fill_color="#22d3ee", border_color="#06b6d4", border_width=1.5, alpha=0.18, label="Align Spar 2 (位置合わせスパ2)")
            self.cad_view.add_polyline(list(zip(y_global_list, y_cad_front2_list)), "#06b6d4", width=1.0, style=Qt.DashLine, label="Align Spar 2 (位置合わせスパ2)")

        # 5. 後桁（Rear Spar）& 斜めリアスパ・コネクタ
        d_r = float(p.get('rear_spar_dia', 0.0))
        cutoff_active = bool(p.get('rear_spar_cutoff_act', False))
        y_start_cutoff = float(p.get('rear_spar_cutoff_start', 500.0))
        y_conn_main = float(p.get('rear_spar_main_conn', 800.0))

        # 主桁・リアスパ 2D トリム用ポリゴン（3D の blender_difference と同等の表面トリムを適用）
        _spar_trim_poly = None
        _ShpPoly = _ShpLine = None
        try:
            from shapely.geometry import Polygon as _ShpPoly, LineString as _ShpLine
            from shapely.ops import unary_union as _shp_union
            _trim_parts = []
            if len(y_global_list) >= 2:
                _ms_u = [(yg, self.engine.get_main_spar_dia_at_y(p, yl)[0] / 2.0) for yl, yg in zip(y_positions, y_global_list)]
                _ms_l = [(yg, -self.engine.get_main_spar_dia_at_y(p, yl)[0] / 2.0) for yl, yg in zip(y_positions, y_global_list)]
                _trim_parts.append(_ShpPoly(_ms_u + _ms_l[::-1]).buffer(0))
                if d_r > 0:
                    if cutoff_active and y_start_cutoff < y_conn_main:
                        _rs_pairs = [(yg, yc) for yl, yg, yc in zip(y_positions, y_global_list, y_cad_rear_list) if abs(yl) <= y_start_cutoff]
                    else:
                        _rs_pairs = list(zip(y_global_list, y_cad_rear_list))
                    if len(_rs_pairs) >= 2:
                        _rs_u = [(yg, yc + d_r / 2.0) for yg, yc in _rs_pairs]
                        _rs_l = [(yg, yc - d_r / 2.0) for yg, yc in _rs_pairs]
                        _trim_parts.append(_ShpPoly(_rs_u + _rs_l[::-1]).buffer(0))
            if _trim_parts:
                _spar_trim_poly = _shp_union(_trim_parts).buffer(0)
        except Exception:
            _spar_trim_poly = None

        def _draw_trimmed_pipe(p_s, p_e, p_s_ext, p_e_ext, half_w, fill_c, border_c, alpha_v, label_txt):
            vec_p = p_e_ext - p_s_ext
            L_p = float(np.linalg.norm(vec_p))
            if L_p <= 1e-3:
                return
            n_p = np.array([-vec_p[1], vec_p[0]]) / L_p * half_w
            pipe_box = [(p_s_ext - n_p).tolist(), (p_e_ext - n_p).tolist(), (p_e_ext + n_p).tolist(), (p_s_ext + n_p).tolist()]
            poly_drawn = False
            if _spar_trim_poly is not None and _ShpPoly is not None:
                try:
                    _dp = _ShpPoly(pipe_box).buffer(0).difference(_spar_trim_poly).buffer(0)
                    _geoms = list(_dp.geoms) if getattr(_dp, 'geom_type', '') == 'MultiPolygon' else ([_dp] if getattr(_dp, 'geom_type', '') == 'Polygon' else [])
                    for _g in _geoms:
                        if not _g.is_empty and _g.area > 1e-2:
                            self.cad_view.add_polygon(list(_g.exterior.coords), fill_color=fill_c, border_color=border_c, border_width=1.5, alpha=alpha_v, label=label_txt)
                            poly_drawn = True
                    _cl = _ShpLine([p_s_ext.tolist(), p_e_ext.tolist()]).difference(_spar_trim_poly)
                    _cl_geoms = list(_cl.geoms) if getattr(_cl, 'geom_type', '') == 'MultiLineString' else ([_cl] if getattr(_cl, 'geom_type', '') == 'LineString' else [])
                    for _lg in _cl_geoms:
                        if not _lg.is_empty and len(_lg.coords) >= 2:
                            self.cad_view.add_polyline(list(_lg.coords), fill_c, width=1.0, style=Qt.DashLine, label=label_txt)
                except Exception:
                    poly_drawn = False
            if not poly_drawn:
                n_raw = (p_e - p_s)
                L_r = float(np.linalg.norm(n_raw))
                if L_r > 1e-3:
                    nn = np.array([-n_raw[1], n_raw[0]]) / L_r * half_w
                    raw_box = [(p_s - nn).tolist(), (p_e - nn).tolist(), (p_e + nn).tolist(), (p_s + nn).tolist()]
                    self.cad_view.add_polygon(raw_box, fill_color=fill_c, border_color=border_c, border_width=1.5, alpha=alpha_v, label=label_txt)
                    self.cad_view.add_polyline([p_s.tolist(), p_e.tolist()], fill_c, width=1.0, style=Qt.DashLine, label=label_txt)

        if d_r > 0:
            if cutoff_active and y_start_cutoff < y_conn_main:
                y_co_yc = float(np.interp(y_start_cutoff, np.abs(y_positions), y_cad_rear_list))

                if is_center:
                    # 中央翼: -y_start_cutoff から +y_start_cutoff まで
                    rs_pts_g = []
                    rs_pts_yc = []
                    for y_loc, yg, yc in zip(y_positions, y_global_list, y_cad_rear_list):
                        if abs(y_loc) <= y_start_cutoff:
                            rs_pts_g.append(yg)
                            rs_pts_yc.append(yc)

                    if not rs_pts_g or rs_pts_g[0] > -y_start_cutoff:
                        rs_pts_g.insert(0, -y_start_cutoff)
                        rs_pts_yc.insert(0, y_co_yc)
                    if rs_pts_g[-1] < y_start_cutoff:
                        rs_pts_g.append(y_start_cutoff)
                        rs_pts_yc.append(y_co_yc)

                    if len(rs_pts_g) >= 2:
                        pts_r_upper = [(yg, yc + d_r/2.0) for yg, yc in zip(rs_pts_g, rs_pts_yc)]
                        pts_r_lower = [(yg, yc - d_r/2.0) for yg, yc in zip(rs_pts_g, rs_pts_yc)]
                        self.cad_view.add_polygon(pts_r_upper + pts_r_lower[::-1], fill_color="#ef4444", border_color="#ef4444", border_width=1.5, alpha=0.18, label="Rear Spar (後桁)")
                        self.cad_view.add_polyline(list(zip(rs_pts_g, rs_pts_yc)), "#ef4444", width=1.0, style=Qt.DashLine, label="Rear Spar (後桁)")

                    # 右側・左側 斜めコネクタ (主桁表面 [y_conn, sgn*R_main] を接続基準点とし、桁表面でトリム)
                    dh_cn, _ = self.engine.get_main_spar_dia_at_y(p, y_conn_main)
                    R_main_cn = dh_cn / 2.0
                    sgn_co_m = -1.0 if y_co_yc < 0 else 1.0
                    for sgn_co_side in (1.0, -1.0):
                        p_co_s = np.array([sgn_co_side * y_start_cutoff, y_co_yc])
                        p_conn_surf = np.array([sgn_co_side * y_conn_main, sgn_co_m * R_main_cn])
                        vec_s = p_conn_surf - p_co_s
                        L_s = float(np.linalg.norm(vec_s))
                        if L_s > 1e-3:
                            u_s = vec_s / L_s
                            ext_cn = min(R_main_cn * 0.9, (d_r / 2.0) * 2.5)
                            p_s0 = p_co_s + u_s * (d_r / 2.0) if len(rs_pts_g) >= 2 else p_co_s
                            _draw_trimmed_pipe(
                                p_s0, p_conn_surf, p_s0, p_conn_surf + u_s * ext_cn,
                                d_r / 2.0, "#f97316", "#ea580c", 0.28, "Diag Connector (斜めリアスパコネクタ)",
                            )
                else:
                    # 右翼または左翼
                    rs_pts_g = []
                    rs_pts_yc = []
                    for y_loc, yg, yc in zip(y_positions, y_global_list, y_cad_rear_list):
                        if abs(y_loc) <= y_start_cutoff:
                            rs_pts_g.append(yg)
                            rs_pts_yc.append(yc)

                    y_co_g = to_global(y_start_cutoff)
                    if not rs_pts_g or abs(rs_pts_g[-1] - y_co_g) > 1e-3:
                        rs_pts_g.append(y_co_g)
                        rs_pts_yc.append(y_co_yc)

                    if len(rs_pts_g) >= 2:
                        pts_r_upper = [(yg, yc + d_r/2.0) for yg, yc in zip(rs_pts_g, rs_pts_yc)]
                        pts_r_lower = [(yg, yc - d_r/2.0) for yg, yc in zip(rs_pts_g, rs_pts_yc)]
                        self.cad_view.add_polygon(pts_r_upper + pts_r_lower[::-1], fill_color="#ef4444", border_color="#ef4444", border_width=1.5, alpha=0.18, label="Rear Spar (後桁)")
                        self.cad_view.add_polyline(list(zip(rs_pts_g, rs_pts_yc)), "#ef4444", width=1.0, style=Qt.DashLine, label="Rear Spar (後桁)")

                    # 斜めコネクタ (主桁表面 [y_conn, sgn*R_main] を接続基準点とし、桁表面でトリム)
                    dh_cn, _ = self.engine.get_main_spar_dia_at_y(p, y_conn_main)
                    R_main_cn = dh_cn / 2.0
                    sgn_co_m = -1.0 if y_co_yc < 0 else 1.0
                    p_co = np.array([y_co_g, y_co_yc])
                    p_conn_surf = np.array([to_global(y_conn_main), sgn_co_m * R_main_cn])
                    vec = p_conn_surf - p_co
                    L = float(np.linalg.norm(vec))
                    if L > 1e-3:
                        u_co = vec / L
                        ext_cn = min(R_main_cn * 0.9, (d_r / 2.0) * 2.5)
                        p_s0 = p_co + u_co * (d_r / 2.0) if len(rs_pts_g) >= 2 else p_co
                        _draw_trimmed_pipe(
                            p_s0, p_conn_surf, p_s0, p_conn_surf + u_co * ext_cn,
                            d_r / 2.0, "#f97316", "#ea580c", 0.28, "Diag Connector (斜めリアスパコネクタ)",
                        )
            else:
                pts_r_upper = [(yg, yc + d_r/2.0) for yg, yc in zip(y_global_list, y_cad_rear_list)]
                pts_r_lower = [(yg, yc - d_r/2.0) for yg, yc in zip(y_global_list, y_cad_rear_list)]
                self.cad_view.add_polygon(pts_r_upper + pts_r_lower[::-1], fill_color="#ef4444", border_color="#ef4444", border_width=1.5, alpha=0.18, label="Rear Spar (後桁)")
                self.cad_view.add_polyline(list(zip(y_global_list, y_cad_rear_list)), "#ef4444", width=1.0, style=Qt.DashLine, label="Rear Spar (後桁)")

        _y_pos_arr = np.asarray(y_positions, dtype=float)
        _y_ord = np.argsort(_y_pos_arr)
        _y_pos_sorted = _y_pos_arr[_y_ord]
        _y_cad_rear_sorted = np.asarray(y_cad_rear_list, dtype=float)[_y_ord]

        def _interp_rear_yc(y_loc_val: float) -> float:
            if len(_y_pos_sorted) == 0:
                return 0.0
            if cutoff_active and y_start_cutoff < y_conn_main and abs(y_loc_val) > y_start_cutoff:
                y_co_v = float(np.interp(y_start_cutoff if y_loc_val >= 0 else -y_start_cutoff, _y_pos_sorted, _y_cad_rear_sorted))
                sgn_v = -1.0 if y_co_v < 0 else 1.0
                r_cn_v = self.engine.get_main_spar_dia_at_y(p, y_conn_main)[0] / 2.0
                t_c = (abs(y_loc_val) - y_start_cutoff) / (y_conn_main - y_start_cutoff)
                t_c = max(0.0, min(1.0, t_c))
                return y_co_v * (1.0 - t_c) + (sgn_v * r_cn_v) * t_c
            return float(np.interp(y_loc_val, _y_pos_sorted, _y_cad_rear_sorted))

        # 6. 斜めコネクタ（Diagonal Spars 1 & 2: 主桁表面基準＋リアスパ側中心線一致＋表面トリム）
        pipe_w_diag = d_r if d_r > 0 else 13.4
        r_diag = pipe_w_diag / 2.0
        r_rear_d = (d_r / 2.0) if d_r > 0 else 0.0
        for _, ym, yr in self.engine.get_effective_diag_spars(p):
            y_r_pos = _interp_rear_yc(yr)
            sgn_r_d = -1.0 if y_r_pos < 0 else 1.0
            dh_m_d, _ = self.engine.get_main_spar_dia_at_y(p, ym)
            R_main_d = dh_m_d / 2.0
            # 主桁表面 [ym, sgn*R_main] を接続基準点とし、リアスパ側は [yr, y_r - sgn*(r_rear - r_diag)]
            p_start = np.array([to_global(ym), sgn_r_d * R_main_d])
            p_end = np.array([to_global(yr), y_r_pos - sgn_r_d * (r_rear_d - r_diag)])
            vec_d = p_end - p_start
            L_d = float(np.linalg.norm(vec_d))
            if L_d > 1e-3:
                u_d = vec_d / L_d
                ext_main_d = min(R_main_d * 0.9, r_diag * 2.5)
                p_start_ext = p_start - u_d * ext_main_d
                _draw_trimmed_pipe(
                    p_start, p_end, p_start_ext, p_end,
                    r_diag, "#8b5cf6", "#7c3aed", 0.35, "Diag Spar (斜めコネクタ)",
                )

        # 7. コネクタ（Connectors 1〜4: 3D _generate_connector_meshes と同一の中央翼ミラー展開＋表面接続）
        r_conn = (d_r if d_r > 0 else 13.4) / 2.0
        for y_c_val, conn_type_str, is_neg_side in self.engine.get_effective_connectors(p):
            if str(conn_type_str).startswith("V"):
                sub_ys = [y_c_val + r_conn, y_c_val - r_conn] if is_neg_side else [y_c_val - r_conn, y_c_val + r_conn]
            else:
                sub_ys = [y_c_val]

            for sub_y in sub_ys:
                sub_yg = to_global(sub_y)
                sub_x_rear = _interp_rear_yc(sub_y)
                sgn_c = -1.0 if sub_x_rear < 0 else 1.0
                dh_c, _ = self.engine.get_main_spar_dia_at_y(p, sub_y)
                y_ms_surf = sgn_c * (dh_c / 2.0)
                y_rs_surf = sub_x_rear - sgn_c * (d_r / 2.0 if d_r > 0 else 0.0)
                p_cbox = [
                    (sub_yg - r_conn, y_rs_surf),
                    (sub_yg + r_conn, y_rs_surf),
                    (sub_yg + r_conn, y_ms_surf),
                    (sub_yg - r_conn, y_ms_surf)
                ]
                self.cad_view.add_polygon(p_cbox, fill_color="#06b6d4", border_color="#0891b2", border_width=1.2, alpha=0.35, label="Connector (コネクタ)")
                self.cad_view.add_polyline([(sub_yg, y_rs_surf), (sub_yg, y_ms_surf)], "#0891b2", width=1.0, style=Qt.DashLine, label="Connector (コネクタ)")

        # 8. Xブレース（X-Brace wires: 3D _generate_xbrace_meshes と同一ロジック＆中央翼ミラー展開）
        r_rear_xb = (d_r / 2.0) if d_r > 0 else 0.0
        wire_r_xb = float(p.get('xbrace_wire_dia', 2.0) or 2.0) / 2.0
        for y_s_val, y_e_val, offset in self.engine.get_effective_xb_zones(p):
            y_r_s = _interp_rear_yc(y_s_val)
            y_r_e = _interp_rear_yc(y_e_val)
            y_m_s = y_s_val - offset
            y_m_e = y_e_val + offset

            dh_ms, _ = self.engine.get_main_spar_dia_at_y(p, y_m_s)
            dh_me, _ = self.engine.get_main_spar_dia_at_y(p, y_m_e)
            p_ms0 = np.array([to_global(y_m_s), 0.0])
            p_me0 = np.array([to_global(y_m_e), 0.0])
            p_rs0 = np.array([to_global(y_s_val), y_r_s])
            p_re0 = np.array([to_global(y_e_val), y_r_e])
            vs = p_rs0 - p_ms0
            ve = p_re0 - p_me0
            us = vs / np.linalg.norm(vs) if np.linalg.norm(vs) > 1e-6 else np.array([0.0, -1.0])
            ue = ve / np.linalg.norm(ve) if np.linalg.norm(ve) > 1e-6 else np.array([0.0, -1.0])

            p_m1 = (p_ms0 + us * (dh_ms / 2.0 + wire_r_xb)).tolist()
            p_c1 = (p_re0 - ue * (r_rear_xb + wire_r_xb * 2.0)).tolist()
            p_c2 = (p_rs0 - us * (r_rear_xb + wire_r_xb * 2.0)).tolist()
            p_m2 = (p_me0 + ue * (dh_me / 2.0 + wire_r_xb)).tolist()

            self.cad_view.add_polyline([p_m1, p_c1], "#fbbf24", width=1.5, label="X-Brace (Xブレース)")
            self.cad_view.add_polyline([p_c2, p_m2], "#fbbf24", width=1.5, label="X-Brace (Xブレース)")

        # 7. 翼外形線（Envelope lines）& 後縁材（TE Part）
        if te_cut > 0 and len(y_global_list) >= 2:
            te_part_poly = (
                list(zip(y_global_list, y_cad_te_part_start_list))
                + list(zip(y_global_list, y_cad_te_orig_list))[::-1]
            )
            self.cad_view.add_polygon(
                te_part_poly,
                fill_color="#14b8a6",
                border_color="#0d9488",
                border_width=1.2,
                alpha=0.28,
                label="TE Part (後縁材)",
            )
            if te_overlap > 0:
                self.cad_view.add_polyline(
                    list(zip(y_global_list, y_cad_te_part_start_list)),
                    "#0d9488",
                    width=1.2,
                    style=Qt.DashLine,
                    label="TE Part (後縁材)",
                )

        self.cad_view.add_polyline(list(zip(y_global_list, y_cad_le_list)), "#38bdf8", width=2.0, label="Leading Edge (前縁)")
        if te_cut > 0:
            self.cad_view.add_polyline(list(zip(y_global_list, y_cad_te_cut_list)), "#06b6d4", width=2.0, label="Cut Trailing Edge (リブ後縁)")
            self.cad_view.add_polyline(list(zip(y_global_list, y_cad_te_orig_list)), "#94a3b8", width=1.0, style=Qt.DashLine, label="Theoretical TE (設計後縁)")
        else:
            self.cad_view.add_polyline(list(zip(y_global_list, y_cad_te_orig_list)), "#38bdf8", width=2.0, label="Trailing Edge (後縁)")

        # Root & Tip border
        self.cad_view.add_polyline([(y_global_list[0], y_cad_le_list[0]), (y_global_list[0], y_cad_te_cut_list[0])], "#38bdf8", width=1.5, label="Wing Border (翼端・翼根)")
        self.cad_view.add_polyline([(y_global_list[-1], y_cad_le_list[-1]), (y_global_list[-1], y_cad_te_cut_list[-1])], "#38bdf8", width=1.5, label="Wing Border (翼端・翼根)")

        # プランク境界線描画 (コード方向の区間境界)
        stepped_act = p.get('plank_stepped_act', False)
        plank_zones = p.get('plank_zones', [])
        resolved_zones = self.engine.resolve_plank_zones(plank_zones, float(p.get('plank_thick', 3.0) or 3.0)) if (stepped_act and plank_zones) else []
        if resolved_zones:
            max_end = max(z['end'] for z in resolved_zones)
            drawn_boundaries = set()
            for z in resolved_zones:
                for b_pct in [z['start'], z['end']]:
                    if b_pct in drawn_boundaries or b_pct <= 0.0:
                        continue
                    drawn_boundaries.add(b_pct)
                    pts = []
                    for yg, le, te in zip(y_global_list, y_cad_le_list, y_cad_te_orig_list):
                        y_cad = le + (te - le) * (b_pct / 100.0)
                        pts.append((yg, y_cad))
                    if abs(b_pct - max_end) < 1e-4:
                        self.cad_view.add_polyline(pts, "#a855f7", width=1.5, style=Qt.DashLine, label="Plank Line (プランク後端)")
                    else:
                        t_lbl = "立体" if z.get('type') == 'solid' else "シート"
                        lbl = f"Plank Step ({z['name']}[{t_lbl}]: {b_pct:.0f}%)"
                        self.cad_view.add_polyline(pts, "#ec4899", width=1.2, style=Qt.DashDotLine, label=lbl)
        elif plank_end > 0:
            self.cad_view.add_polyline(list(zip(y_global_list, y_cad_plank_list)), "#a855f7", width=1.2, style=Qt.DashLine, label="Plank Line (プランク後端)")

        # ストリンガー類描画（通常ストリンガー・局所ストリンガー）
        for sid in str_order:
            meta = str_meta.get(sid, {})
            is_local = meta.get('is_local', False)
            is_upper = meta.get('pos', 0.0) >= 0.0
            if is_local:
                fill_col = "#f97316" if is_upper else "#fb923c"
                line_col = "#ea580c" if is_upper else "#c2410c"
                line_style = Qt.SolidLine if is_upper else Qt.DashLine
                lbl = "Local Stringer 上面 (局所)" if is_upper else "Local Stringer 下面 (局所)"
            else:
                fill_col = "#10b981" if is_upper else "#14b8a6"
                line_col = "#059669" if is_upper else "#0f766e"
                line_style = Qt.SolidLine if is_upper else Qt.DashLine
                lbl = "Stringer 上面 (ストリンガー)" if is_upper else "Stringer 下面 (ストリンガー)"

            for seg in str_segments.get(sid, []):
                if len(seg) >= 2:
                    poly_pts = [(pt[0], pt[2]) for pt in seg] + [(pt[0], pt[1]) for pt in reversed(seg)]
                    self.cad_view.add_polygon(poly_pts, fill_color=fill_col, border_color=line_col, border_width=1.0, alpha=0.45 if is_upper else 0.25, label=lbl)
                    mid_pts = [(pt[0], 0.5 * (pt[1] + pt[2])) for pt in seg]
                    self.cad_view.add_polyline(mid_pts, line_col, width=1.4 if is_local else 1.2, style=line_style, label=lbl)
                elif len(seg) == 1:
                    yg_pt, yc_lo, yc_hi = seg[0]
                    half_t = max(t_rib * 0.5, 2.0)
                    poly_pts = [
                        (yg_pt - half_t, yc_lo), (yg_pt + half_t, yc_lo),
                        (yg_pt + half_t, yc_hi), (yg_pt - half_t, yc_hi)
                    ]
                    self.cad_view.add_polygon(poly_pts, fill_color=fill_col, border_color=line_col, border_width=1.0, alpha=0.45 if is_upper else 0.25, label=lbl)

        self.cad_view.set_labels("Span Y (mm)", "Chord X (mm) [▲ LE: 前縁 / ▼ TE: 後縁]")
        self.cad_view.set_title(f"Wing Planform 2D (平面形) - {wing_type} Wing (Span={wing_span:.1f}mm, Ribs={len(y_positions)})")

        if not getattr(self.cad_view, 'user_zoomed', False):
            self.cad_view.fit_to_data()
        else:
            self.cad_view.update()

    def export_2d_planform(self):
        """現在の2D平面形図を DXF / PNG / SVG として書き出す。"""
        p = self._get_builder_params()
        if not p.get('y_positions'):
            QMessageBox.warning(self, "出力エラー", "リブ位置が計算されていません。")
            return
        wname = str(p.get('wing_name', '') or '').strip().replace('/', '_').replace('\\', '_')
        default_name = f"{wname}_planform.dxf" if wname else "wing_planform.dxf"
        path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "2D 平面形図を書き出し",
            default_name,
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
            self.draw_2d_planform(p=p, fast_mode=False)
            self.cad_view.export_drawing(path)
            QMessageBox.information(self, "書き出し完了", f"2D 平面形図を書き出しました:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "書き出しエラー", f"2D 平面形図の書き出しに失敗しました:\n{e}")

    def draw_3d_full_wing(self, p=None, force_rebuild=False, fast_mode=False):
        """設計中の翼全体を 3D プレビュー"""
        if p is None:
            p = self._get_builder_params()
        p['fast_mode'] = fast_mode

        # パラメータのキャッシュキー
        cache_key = (
            p.get('wing_span', 0), p.get('joint_length', 0), p.get('rib_thick', 0),
            p.get('root_rib_thick', None), p.get('tip_rib_thick', None),
            p.get('rib_extrude_align', '中心に合わせる'),
            p.get('spar_pos_root', 0), p.get('spar_pos_tip', 0),
            tuple(p.get('y_positions', [])), p.get('wing_type', 'Right'),
            p.get('te_cut', 0),
            p.get('front_spar_dia', -1), p.get('front_spar_dx', 0), p.get('front_spar_dy', 0),
            p.get('front_spar2_dia', -1), p.get('front_spar2_dx', 0), p.get('front_spar2_dy', 0),
            tuple((js.get('type'), js.get('start'), js.get('end'), js.get('out_dia'), js.get('t1'), js.get('t2')) for js in p.get('joint_sleeves', [])),
            p.get('export_plank', True), p.get('export_plank_sheet', True),
            p.get('mat_plank', ''), p.get('mat_plank_sheet', ''),
            p.get('plank_stepped_act', False),
            tuple((z.get('name'), z.get('start'), z.get('end'), z.get('thick'), z.get('linear'), z.get('type')) for z in p.get('plank_zones', [])),
        )

        if not force_rebuild and hasattr(self, '_cached_full_wing_geoms') and getattr(self, '_cached_full_wing_key', None) == cache_key:
            scene_geoms = self._cached_full_wing_geoms
            analytics = getattr(self, '_cached_full_wing_analytics', {})
        else:
            builder = Wing3DBuilder(self.engine, p)
            if fast_mode:
                def on_fast_prog(cur, tot, msg):
                    app = QApplication.instance()
                    if app:
                        app.processEvents()
                scene_geoms, analytics = builder.build_geometry(progress_callback=on_fast_prog)
            else:
                from ui.waiting_spinner import WaitingSpinnerDialog
                total_ribs = len(p.get('y_positions', []))
                with WaitingSpinnerDialog(self, title="3D Full Wing 構築中", message="翼全体の3Dジオメトリを計算中...", total_steps=total_ribs + 5) as waiter:
                    scene_geoms, analytics = builder.build_geometry(progress_callback=waiter.update_progress)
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
                t_rib = self.safe_float(self.cr_thick) if is_carbon else self.engine.get_rib_thickness_at_index(p, idx, len(p.get('y_positions', [])), y_local)
                te_cut_val = self.safe_float(self.te_cut)
                if is_carbon:
                    if item.get('loc') == 'root' and item.get('pos') == 'outer' and not self.cr_root_out_te.get():
                        te_cut_val = 0.0
                    if item.get('loc') == 'tip' and item.get('pos') == 'outer' and not self.cr_tip_out_te.get():
                        te_cut_val = 0.0
                res = self._generate_rib_for_item(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val, loc=item.get('loc', 'root'), pos=item.get('pos', 'inner'))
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

            chord_loc, local_aoa, blend_loc = None, 0.0, 0.0
            local_washout = 0.0
            is_center = p.get('wing_type') in ('Center', '中央', 'center', 'Center (中央)')
            try:
                chord_loc, _, local_aoa, blend_loc, _, _ = self.engine.get_local_params(p, y_local)
                if is_center:
                    half_span = p.get('wing_span', 0.0) / 2.0 if p.get('wing_span', 0.0) > 0 else 1.0
                    t_ratio = min(max(abs(y_local) / half_span, 0.0), 1.0)
                else:
                    t_ratio = y_local / p['wing_span'] if p.get('wing_span', 0.0) > 0 else 0.0
                w_root = self.safe_float(getattr(self, 'washout_root', 0.0))
                w_tip = self.safe_float(getattr(self, 'washout_tip', 0.0))
                w_exp = self.safe_float(getattr(self, 'washout_exp', 1.0), 1.0)
                local_washout = w_root + (w_tip - w_root) * (t_ratio ** w_exp)
            except Exception:
                pass

            rc_tuple = getattr(res, 'rc_cap_pts_list', None)
            has_rc_geom = bool(
                isinstance(rc_tuple, (tuple, list)) and any(len(g) > 0 for g in rc_tuple if g is not None)
            )
            fea_y_local = abs(y_local)
            fea_wing_span = (float(p.get('wing_span', 1000.0)) / 2.0) if is_center else float(p.get('wing_span', 1000.0))

            rib_context = {
                'rib_label': rib_label,
                'idx': idx,
                'y_local': fea_y_local,
                'wing_span': fea_wing_span,
                'chord': float(chord_loc) if chord_loc is not None else None,
                'aoa': self.safe_float(getattr(self, 'base_aoa', 0.0)),
                'airspeed': self.safe_float(getattr(self, 'airspeed', 8.0), 8.0),
                'washout_deg': float(local_washout),
                'local_aoa': float(local_aoa),
                'blend_ratio': float(blend_loc),
                'file1': p.get('file1', ''),
                'file2': p.get('file2', ''),
                'rib_thick': float(t_rib),
                'rib_spacing': float(rib_spacing),
                'is_carbon': is_carbon,
                'mat_rib': p.get('mat_carbon_ribs' if is_carbon else 'mat_ribs', 'Styrofoam (Blue)'),
                'mat_plank': p.get('mat_plank', 'Styrofoam (Blue)'),
                'mat_stringer': p.get('mat_stringers', 'Wood (Brown)'),
                'mat_rib_caps': p.get('mat_rib_caps', 'Carbon (Gloss)'),
                'plank_active': bool(p.get('export_plank', True) and res.plank_poly_rot is not None and len(res.plank_poly_rot) >= 3),
                'stringer_active': bool(p.get('export_stringers', True) and res.stringer_pts_list and len(res.stringer_pts_list) > 0),
                'rc_active': bool((p.get('rc1_act', False) or p.get('rc2_act', False)) and has_rc_geom),
                'rc1_act': bool(p.get('rc1_act', False)),
                'rc1_thick': float(p.get('rc1_thick', 0.2)),
                'rc1_width': float(p.get('rc1_width', 6.0)),
                'rc2_act': bool(p.get('rc2_act', False)),
                'rc2_thick': float(p.get('rc2_thick', 0.2)),
                'rc2_width': float(p.get('rc2_width', 6.0)),
                'config_path': str(self.current_config_path or ''),
            }

            from ui.pyside_fea_window import PySideFEAWindow
            dialog = PySideFEAWindow(self, res, p, work_dir=None, rib_context=rib_context)
            try:
                dialog.exec()
            finally:
                dialog._stop_and_cleanup()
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
            from ui.waiting_spinner import WaitingSpinnerDialog
            with WaitingSpinnerDialog(self, title="DXFエクスポート中", message="DXFファイルを生成しています...") as waiter:
                exporter = WingDXFExporter(self.engine, params)
                exported_count = exporter.export_all_ribs(dir_path, progress_callback=waiter.update_progress)
            if params.get('dxf_all_in_one', False):
                QMessageBox.information(self, "Success", f"Exported {exported_count} parts into All_in_One.dxf at:\n{dir_path}")
            else:
                QMessageBox.information(self, "Success", f"Exported {exported_count} files to:\n{dir_path}")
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

        wname = str(getattr(self, 'wing_name', PyVar('')).get()).strip().replace('/', '_').replace('\\', '_')
        default_model = f"{wname}_wing.step" if wname else "wing_model.step"
        filters = (
            "STEP CAD Solid - FreeCAD/Fusion (*.step *.stp);;"
            "3MF 3D Assembly - FreeCAD/Fusion (*.3mf);;"
            "STL 3D Mesh (*.stl);;"
            "Wavefront OBJ (*.obj);;"
            "glTF Binary (*.glb);;"
            "IGES CAD (*.igs *.iges);;"
            "Stanford PLY (*.ply);;"
            "All Files (*)"
        )
        filepath, selected_filter = QFileDialog.getSaveFileName(
            self, "Save 3D Model", default_model, filters
        )
        if not filepath:
            return
        if not os.path.splitext(filepath)[1]:
            sf = str(selected_filter or "").lower()
            if ".step" in sf:
                filepath += ".step"
            elif ".3mf" in sf:
                filepath += ".3mf"
            elif ".stl" in sf:
                filepath += ".stl"
            elif ".obj" in sf:
                filepath += ".obj"
            elif ".igs" in sf:
                filepath += ".igs"
            elif ".ply" in sf:
                filepath += ".ply"
            else:
                filepath += ".glb"

        ext_upper = os.path.splitext(filepath)[1].lstrip('.').upper()
        try:
            import trimesh
        except ImportError:
            if ext_upper not in ('STEP', 'STP', 'IGS', 'IGES', 'BREP'):
                QMessageBox.critical(self, "Error", "trimesh library is required for 3D export.\nPlease run: pip install trimesh")
                return

        try:
            params = self._get_builder_params()
            params['tabs_active'] = False
            from ui.waiting_spinner import WaitingSpinnerDialog
            total_ribs = len(params.get('y_positions', []))
            with WaitingSpinnerDialog(self, title=f"3Dモデル ({ext_upper}) 出力中", message="3Dジオメトリを構築・保存しています...", total_steps=total_ribs + 5) as waiter:
                builder = Wing3DBuilder(self.engine, params)
                builder.build_and_export(filepath, progress_callback=waiter.update_progress)
            QMessageBox.information(self, "Success", f"Exported 3D Model ({ext_upper}) to:\n{filepath}")
        except Exception as e:
            QMessageBox.critical(self, "Export Error", str(e))

    def _export_selected_gcodes_to_dir(self, dir_path: str, spinner_title: str = "CNC G-code 出力中"):
        """CNC タブで選択中の全パーツ（通常リブ・カーボンリブ・ジグ・後縁バルサ・桁穴バルサ）を dir_path へ G-code 出力する"""
        params = self._get_builder_params()
        cam = SpindleCAMEngine()

        exported_count = 0
        all_warnings = []
        selections = params.get('cnc_selections', {})

        is_center = params.get('wing_type') in ('Center', '中央', 'center', 'Center (中央)')

        total_items = (
            len([i for i, y in enumerate(params['y_positions']) if not selections or selections.get(f"rib___{i}", True)]) +
            len([c for c in params.get('carbon_rib_configs', []) if c.get('act') and (not selections or selections.get(f"carbon_{c['loc']}_{c['pos']}_{c['idx']}", True))])
        )
        jig_str = params.get('jig_y_positions', '')
        jig_sub_keys = ['all', 'f', 'fp', 'm', 'r', 'r2', 'rp', 'rp2', 'te', 'base', 'feet']
        if jig_str:
            jigs = [float(v.strip()) for v in str(jig_str).split(',') if v.strip()]
            for j in range(len(jigs)):
                if not selections:
                    total_items += 1
                else:
                    for sk in jig_sub_keys:
                        if selections.get(f"jig_{j}_{sk}", False) or (sk == 'all' and selections.get(f"jig_{j}", False)):
                            total_items += 1
        if params.get('te_balsa_act', False):
            total_items += sum(
                1 for i in range(len(params['y_positions']))
                for side in ('rootside', 'tipside')
                if not selections or selections.get(f"te_balsa_{i}_{side}", selections.get(f"te_balsa_{i}", True))
            )
        if params.get('main_spar_balsa_act', False) or params.get('rear_spar_balsa_act', False):
            total_items += len([i for i in range(len(params['y_positions'])) if not selections or selections.get(f"spar_balsa_{i}", True)])
        total_items = max(1, total_items)

        from ui.waiting_spinner import WaitingSpinnerDialog
        with WaitingSpinnerDialog(self, title=spinner_title, message="G-codeツールパスを生成中...", total_steps=total_items) as waiter:
            # 1. Normal Ribs (根リブ基準)
            for i, y_local in enumerate(params['y_positions']):
                key = f"rib___{i}"
                if selections and not selections.get(key, True):
                    continue
                waiter.update_progress(exported_count + 1, total_items, f"リブ {i+1} Gコード生成中...")
                res = self.engine.generate_rib_at_y(params, y_local, i, self.engine.get_rib_thickness_at_index(params, i, len(params['y_positions']), y_local))
                gcode_str, warnings = cam.generate_gcode(res, params)
                y_global = y_local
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

                waiter.update_progress(exported_count + 1, total_items, f"カーボンリブ Gコード生成中...")
                te_cut_override = params['te_cut'] if cconf['te'] else 0.0
                res = self._generate_rib_for_item(
                    params, y_local, idx, params['cr_thick'],
                    is_carbon=True, te_cut_override=te_cut_override,
                    loc=cconf.get('loc', 'root'), pos=cconf.get('pos', 'inner'),
                )
                gcode_str, warnings = cam.generate_gcode(res, params)
                y_global = y_local
                pos_raw = str(cconf.get('pos', 'rootside')).lower()
                pos_tag = 'RootSide' if pos_raw == 'rootside' else ('TipSide' if pos_raw == 'tipside' else pos_raw.capitalize())
                filename = f"CarbonRib_{cconf['loc'].capitalize()}_{pos_tag}_Y{y_global:.1f}.gcode"
                filepath = os.path.join(dir_path, filename)
                with open(filepath, "w", encoding="utf-8") as f:
                    f.write(gcode_str)
                if warnings:
                    all_warnings.extend([f"CarbonRib {cconf['loc']}_{cconf['pos']}: {w}" for w in warnings])
                exported_count += 1

            # 3. Jigs
            if jig_str:
                jigs = [float(v.strip()) for v in str(jig_str).split(',') if v.strip()]
                wing_name = params.get('wing_name', '')
                jig_subparts = [('all', 'All Layout', 'All Layout', 'All_Layout')] + self._get_active_jig_subparts(params)
                for j_idx, jy in enumerate(jigs):
                    parts_to_export = []
                    if not selections:
                        parts_to_export.append(('All Layout', 'All Layout', 'All_Layout'))
                    else:
                        for sp_code, sp_label, sp_target, sp_file in jig_subparts:
                            if selections.get(f"jig_{j_idx}_{sp_code}", False) or (sp_code == 'all' and selections.get(f"jig_{j_idx}", False)):
                                parts_to_export.append((sp_label, sp_target, sp_file))

                    if not parts_to_export:
                        continue

                    res_jig = self.engine.generate_jig_at_y(params, jy, return_full=True, j_idx=j_idx, wing_name=wing_name)
                    if not res_jig:
                        continue

                    y_global = jy
                    is_split_jig = ('split_layout' in res_jig or 'split_jig' in res_jig)
                    raw_polys = []
                    if is_split_jig:
                        if 'split_layout' in res_jig:
                            raw_polys = res_jig['split_layout'].get('polys', [])
                        elif 'split_jig' in res_jig and isinstance(res_jig['split_jig'], dict):
                            raw_polys = res_jig['split_jig'].get('split_layout', {}).get('polys', [])
                    seen_subpart_poly_sets = set()

                    for p_label, p_target, p_file in parts_to_export:
                        out_p_file = p_file
                        if is_split_jig and p_target != 'All Layout' and raw_polys:
                            matched_polys, _ = cam._match_split_jig_target_polys(raw_polys, p_target)
                            if not matched_polys:
                                continue
                            poly_key = tuple(sorted(str(pl.get('name', '')) for pl in matched_polys))
                            if poly_key in seen_subpart_poly_sets:
                                continue
                            seen_subpart_poly_sets.add(poly_key)
                            if len(matched_polys) == 1 and '+' in str(matched_polys[0].get('name', '')):
                                safe_name = str(matched_polys[0]['name']).replace("'", "p")
                                out_p_file = re.sub(r'[^A-Za-z0-9_+.-]', '_', safe_name)

                        waiter.update_progress(exported_count + 1, total_items, f"ジグ {j_idx+1} [{p_label}] Gコード生成中...")
                        if is_split_jig:
                            gcode_str, warnings = cam.generate_split_jig_gcode(res_jig, params, target_part=p_target)
                        else:
                            gcode_str, warnings = cam.generate_jig_gcode(res_jig.get('jig_pts', []), res_jig.get('c_m', [0, 0]), params)

                        filename = f"Jig_No.{j_idx + 1}_Y{y_global:.1f}_{out_p_file}.gcode"
                        filepath = os.path.join(dir_path, filename)
                        with open(filepath, "w", encoding="utf-8") as f:
                            f.write(gcode_str)
                        if warnings:
                            all_warnings.extend([f"Jig No.{j_idx + 1} ({p_label}): {w}" for w in warnings])
                        exported_count += 1

            # 4. TE Balsa (RootSide / TipSide サンドイッチ2枚別形状)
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
                    is_root = (abs(y_local) < 1e-3) if is_center else (i == 0)
                    is_tip = (i == 0 or i == len(params['y_positions']) - 1) if is_center else (i == len(params['y_positions']) - 1)
                    if (is_root and root_cr) or (is_tip and tip_cr):
                        continue
                    for side, side_tag in (('rootside', 'RootSide'), ('tipside', 'TipSide')):
                        key_side = f"te_balsa_{i}_{side}"
                        if selections:
                            if key_side in selections:
                                if not selections.get(key_side, True):
                                    continue
                            elif not selections.get(f"te_balsa_{i}", True):
                                continue
                        waiter.update_progress(exported_count + 1, total_items, f"後縁バルサ {i+1} ({side_tag}) Gコード生成中...")
                        te_balsa_pts, te_balsa_holes, _, y_s, y_e = self.engine.generate_te_balsa_side_at_y(
                            params, y_local, i, side=side
                        )
                        if te_balsa_pts is None or len(te_balsa_pts) < 3:
                            continue
                        gcode_str, warnings = cam.generate_te_balsa_gcode(te_balsa_pts, te_balsa_holes, params)
                        y_mid = 0.5 * (y_s + y_e)
                        filename = f"TE_Balsa_{i:02d}_{side_tag}_Y{y_mid:.1f}.gcode"
                        filepath = os.path.join(dir_path, filename)
                        with open(filepath, "w", encoding="utf-8") as f:
                            f.write(gcode_str)
                        if warnings:
                            all_warnings.extend([f"TE Balsa {i} ({side_tag}): {w}" for w in warnings])
                        exported_count += 1

            # 5. Spar Hole Balsa (桁穴バルサ: 後縁バルサと同様エンドリブ除外)
            if params.get('main_spar_balsa_act', False) or params.get('rear_spar_balsa_act', False):
                root_cr = (
                    self.cr_root_in_act.get() or self.cr_root_out_act.get() or
                    any(c.get('loc') == 'root' and c.get('act') for c in params.get('carbon_rib_configs', []))
                )
                tip_cr = (
                    self.cr_tip_in_act.get() or self.cr_tip_out_act.get() or
                    any(c.get('loc') == 'tip' and c.get('act') for c in params.get('carbon_rib_configs', []))
                )

                for i, y_local in enumerate(params['y_positions']):
                    key = f"spar_balsa_{i}"
                    if selections and not selections.get(key, True):
                        continue
                    is_root = (abs(y_local) < 1e-3) if is_center else (i == 0)
                    is_tip = (i == 0 or i == len(params['y_positions']) - 1) if is_center else (i == len(params['y_positions']) - 1)
                    if (is_root and root_cr) or (is_tip and tip_cr):
                        continue
                    waiter.update_progress(exported_count + 1, total_items, f"桁穴バルサ {i+1} Gコード生成中...")
                    res = self.engine.generate_rib_at_y(params, y_local, i, self.engine.get_rib_thickness_at_index(params, i, len(params['y_positions']), y_local))
                    sb_parts = getattr(res, 'spar_balsa_parts', None) or []
                    if not sb_parts:
                        continue
                    gcode_str, warnings = cam.generate_spar_balsa_gcode(sb_parts, params)
                    y_global = y_local
                    filename = f"Spar_Balsa_{i:02d}_Y{y_global:.1f}.gcode"
                    filepath = os.path.join(dir_path, filename)
                    with open(filepath, "w", encoding="utf-8") as f:
                        f.write(gcode_str)
                    if warnings:
                        all_warnings.extend([f"Spar Balsa {i}: {w}" for w in warnings])
                    exported_count += 1

        return exported_count, all_warnings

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
            exported_count, all_warnings = self._export_selected_gcodes_to_dir(dir_path, spinner_title="CNC G-code 出力中")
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

    def launch_gcode_nester(self):
        """CNC タブで選択中の全パーツ（リブ・カーボンリブ・ジグ・後縁バルサ・桁穴バルサ）を生成し、C++ G-code Nester を直接起動する"""
        import subprocess
        import tempfile

        f1, f2 = self.file1_path.get(), self.file2_path.get()
        if not f1 or not f2 or not os.path.exists(f1) or not os.path.exists(f2):
            QMessageBox.critical(self, "Error", "Please select valid files.")
            return
        if not self.y_positions:
            QMessageBox.critical(self, "Error", "No rib positions generated. Check span and interval.")
            return

        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        exe_candidates = [
            os.path.join(base_dir, "cpp", "build", "bin", "winggen_app"),
            os.path.join(base_dir, "cpp", "build", "bin", "winggen_app.exe"),
        ]
        nester_exe = next((p for p in exe_candidates if os.path.isfile(p)), None)
        if not nester_exe:
            QMessageBox.warning(
                self,
                "G-code Nester 未ビルド",
                "C++ G-code Nester バイナリ (cpp/build/bin/winggen_app) が見つかりません。\n"
                "先に `cmake --build cpp/build -j` でビルドしてください。",
            )
            return

        try:
            tmp_dir = tempfile.mkdtemp(prefix="winggen_nester_")
            exported, _ = self._export_selected_gcodes_to_dir(tmp_dir, spinner_title="G-code Nester 転送準備")

            if exported == 0:
                QMessageBox.information(self, "G-code Nester", "出力対象のパーツが選択されていません。")
                return

            cmd = [nester_exe, "--nester-dir", tmp_dir]
            try:
                from ui.theme import get_active_theme
                if get_active_theme() == "light":
                    cmd.append("--light")
            except Exception:
                pass
            subprocess.Popen(cmd, cwd=base_dir)
        except Exception as e:
            import traceback
            traceback.print_exc()
            QMessageBox.critical(self, "G-code Nester 起動エラー", str(e))

    def _prepare_foam_cam_config(self):
        """Foam CAM (PySide6 / C++ 共通) 用の断面DXFと foam_config.json を生成して (cfg_path, foam_temp_dir) を返す"""
        idx_start = self.combo_foam_start.currentIndex()
        idx_end = self.combo_foam_end.currentIndex()
        if idx_start < 0 or idx_end < 0:
            QMessageBox.critical(self, "Error", "Please select valid start and end ribs.")
            return None, None
        if not self.file1_path.get() or not self.file2_path.get():
            QMessageBox.critical(self, "Error", "Please load Airfoil profiles first.")
            return None, None

        is_center = getattr(self, 'wing_type', PyVar('Right')).get() in ('Center', '中央', 'center', 'Center (中央)')
        center_rib_mode = getattr(self, 'center_rib_mode', PyVar('通常')).get() or '通常'
        no_center_rib = str(center_rib_mode).strip() in ('なし', 'None', 'none', 'off', 'False', 'false')
        has_center_rib = any(abs(y) < 1e-3 for y in self.y_positions)
        y_s = self.y_positions[idx_start]
        y_e = self.y_positions[idx_end]
        is_center_rect_bay = (
            is_center and no_center_rib and not has_center_rib
            and abs(idx_start - idx_end) == 1
            and ((y_s < -1e-4 and y_e > 1e-4) or (y_s > 1e-4 and y_e < -1e-4))
            and abs(y_s + y_e) < 1e-3
        )

        if is_center and not is_center_rect_bay and ((y_s < -1e-4 and y_e > 1e-4) or (y_s > 1e-4 and y_e < -1e-4)):
            QMessageBox.warning(
                self,
                "切り出しエラー",
                "中央翼では中心 (Y=0) を跨ぐフォーム切り出しは禁止されています。\n"
                "（センターリブ「なし」時の最中央矩形区間のみ一括切り出し可能です）\n"
                "左翼側 (Y <= 0) または右翼側 (Y >= 0) の範囲内で開始・終了リブを選択してください。"
            )
            return None, None

        target = self.foam_target.get()

        def get_poly(idx):
            y_local = self.y_positions[idx]
            t_rib = self.safe_float(self.rib_thick)
            p = self._get_builder_params()
            p['fast_mode'] = True
            res = self.engine.generate_rib_at_y(p, y_local, idx, t_rib)
            poly = res.plank_poly_rot if target == "Plank" else res.te_part_coords
            return poly, res.c_m

        foam_temp_dir = None
        try:
            poly1, c_m1 = get_poly(idx_start)
            poly2, c_m2 = get_poly(idx_end)
            if len(poly1) == 0 or len(poly2) == 0:
                QMessageBox.critical(self, "Error", f"Could not extract {target} polygon. Ensure its settings (Thickness/TE Cut) are configured.")
                return None, None

            if abs(y_s) <= abs(y_e):
                poly_root, c_m_root, poly_tip, c_m_tip = poly1, c_m1, poly2, c_m2
            else:
                poly_root, c_m_root, poly_tip, c_m_tip = poly2, c_m2, poly1, c_m1
                idx_start, idx_end = idx_end, idx_start

            foam_temp_dir = tempfile.mkdtemp(prefix="winggen_foam_")
            target_slug = target.replace(' ', '')
            temp_root = os.path.join(foam_temp_dir, f"temp_foam_{target_slug}_Root.dxf")
            temp_tip = os.path.join(foam_temp_dir, f"temp_foam_{target_slug}_Tip.dxf")

            self.engine.export_single_poly_dxf(temp_root, poly_root, c_m_root)
            self.engine.export_single_poly_dxf(temp_tip, poly_tip, c_m_tip)

            temp_center = None
            use_simplify_te = False
            if target == "TE Part":
                use_simplify_te = getattr(self, 'foam_simplify_te', PyVar(True)).get()
                if is_center_rect_bay:
                    y_center = abs(y_s)
                    closest_idx = idx_start
                else:
                    y_center = (self.y_positions[idx_start] + self.y_positions[idx_end]) / 2.0
                    closest_idx = int(np.argmin([abs(y - y_center) for y in self.y_positions]))
                t_rib = self.safe_float(self.rib_thick)
                p = self._get_builder_params()
                p['fast_mode'] = True
                res_center = self.engine.generate_rib_at_y(p, y_center, closest_idx, t_rib)
                poly_center = res_center.te_part_coords
                c_m_center = res_center.c_m
                if len(poly_center) > 0:
                    temp_center = os.path.join(foam_temp_dir, f"temp_foam_{target_slug}_Center.dxf")
                    self.engine.export_single_poly_dxf(temp_center, poly_center, c_m_center)

            calc_width = abs(self.y_positions[idx_end] - self.y_positions[idx_start])
            if calc_width < 1.0:
                calc_width = 910.0

            if target == "Plank":
                p_for_plank = self._get_builder_params()
                t_thick = self.engine.get_plank_thickness_at_y(p_for_plank, self.y_positions[idx_start])
            else:
                t_thick = self.safe_float(self.rib_thick)
            use_custom_plank = getattr(self, 'foam_custom_plank_path', PyVar(True)).get() if target == "Plank" else False

            root_f = temp_center if (use_simplify_te and temp_center) else temp_root
            tip_f = temp_center if (use_simplify_te and temp_center) else temp_tip

            if is_center:
                cam_wing_type = "Left" if (y_s <= 1e-4 and y_e <= 1e-4) else "Right"
            else:
                cam_wing_type = self.wing_type.get()

            cfg = {
                'root_file': root_f, 'tip_file': tip_f, 'block_width': calc_width,
                'wing_type': cam_wing_type, 'target_type': target, 'target_thickness': t_thick,
                'wing_name': str(getattr(self, 'wing_name', PyVar('')).get() or ''),
                'start_idx': int(idx_start), 'end_idx': int(idx_end),
                'y_start': float(self.y_positions[idx_start]), 'y_end': float(self.y_positions[idx_end]),
                'cut_kerf': self.safe_float(self.foam_cut_kerf, 1.5),
                'wire_dist': self.safe_float(self.foam_wire_dist, 1000.0),
                'offset_x': self.safe_float(self.foam_offset_x, 0.0),
                'offset_y': self.safe_float(self.foam_offset_y, 0.0),
                'entry_x': self.safe_float(self.foam_entry_x, 0.0),
                'entry_y': self.safe_float(self.foam_entry_y, 0.0),
                'feedrate': self.safe_float(self.foam_feedrate, 100.0),
                'start_move_cmd': getattr(self, 'foam_start_move_cmd', PyVar('G0')).get(),
                'start_feedrate': self.safe_float(getattr(self, 'foam_start_feedrate', None), 100.0),
                's_value': self.safe_float(getattr(self, 'foam_s_val', None), 1000.0),
                'custom_plank_path': use_custom_plank,
                'simplify_te': use_simplify_te,
                'center_file': temp_center,
                'orig_root_file': temp_root,
                'orig_tip_file': temp_tip,
                '_cleanup_dir': foam_temp_dir,
            }

            cfg_path = os.path.join(foam_temp_dir, "foam_config.json")
            with open(cfg_path, 'w', encoding='utf-8') as tmp:
                json.dump(cfg, tmp, ensure_ascii=False)
            return cfg_path, foam_temp_dir
        except Exception as e:
            if foam_temp_dir and os.path.isdir(foam_temp_dir):
                shutil.rmtree(foam_temp_dir, ignore_errors=True)
            QMessageBox.critical(self, "Error", f"Failed to prepare Foam CAM data: {e}")
            return None, None

    def open_in_foam_cam_pyside(self):
        """PySide6版 Foam CAM を別プロセスとして起動"""
        cfg_path, foam_temp_dir = self._prepare_foam_cam_config()
        if not cfg_path:
            return
        try:
            proc = subprocess.Popen([sys.executable, "-m", "ui.pyside_foam_mode", cfg_path])
            self._spawned_temp_resources.append((proc, foam_temp_dir))
        except Exception as e:
            if foam_temp_dir and os.path.isdir(foam_temp_dir):
                shutil.rmtree(foam_temp_dir, ignore_errors=True)
            QMessageBox.critical(self, "Error", f"Failed to launch PySide6 Foam CAM: {e}")

    def open_in_foam_cam_cpp(self):
        """C++版 Foam CAM (winggen_app --foam-config) を別プロセスとして起動"""
        root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        exe_candidates = [
            os.path.join(root_dir, "cpp", "build", "bin", "winggen_app"),
            os.path.join(root_dir, "cpp", "build", "bin", "winggen_app.exe"),
        ]
        app_exe = next((p for p in exe_candidates if os.path.isfile(p)), None)
        if not app_exe:
            QMessageBox.warning(
                self, "C++ Foam CAM 未ビルド",
                "C++ バイナリ (cpp/build/bin/winggen_app) が見つかりません。\n"
                "先に `cmake --build cpp/build --target winggen_app` を実行してください。"
            )
            return
        cfg_path, foam_temp_dir = self._prepare_foam_cam_config()
        if not cfg_path:
            return
        try:
            proc = subprocess.Popen([app_exe, "--foam-config", cfg_path])
            self._spawned_temp_resources.append((proc, foam_temp_dir))
        except Exception as e:
            if foam_temp_dir and os.path.isdir(foam_temp_dir):
                shutil.rmtree(foam_temp_dir, ignore_errors=True)
            QMessageBox.critical(self, "Error", f"Failed to launch C++ Foam CAM: {e}")
            QMessageBox.critical(self, "Error", f"Failed to launch PySide6 Foam CAM:\n{e}")

    def open_station_specs_dialog(self):
        """翼諸元表 (Station Specs) ダイアログを表示"""
        from ui.station_specs_dialog import StationSpecsDialog
        try:
            params = dict(self._get_builder_params())
            if hasattr(self, 'y_positions') and self.y_positions:
                params['y_positions'] = list(self.y_positions)
            dlg = StationSpecsDialog(params, parent=self)
            dlg.exec()
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to open Station Specs Dialog:\n{e}")

    def open_weight_window_pyside(self):
        """重量計算ウインドウ (PySide6) を起動"""
        tmp_path = None
        try:
            params = dict(self._get_builder_params())
            params['_temp_cleanup'] = True
            tmp = tempfile.NamedTemporaryFile(
                mode='w', prefix='winggen_weight_', suffix='.json', delete=False, encoding='utf-8'
            )
            tmp_path = tmp.name
            json.dump(params, tmp, ensure_ascii=False)
            tmp.close()
            proc = subprocess.Popen([sys.executable, "-m", "ui.pyside_weight_window", tmp_path])
            self._spawned_temp_resources.append((proc, tmp_path))
        except Exception as e:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            QMessageBox.critical(self, "Error", f"Failed to launch PySide6 Weight Window:\n{e}")

    def return_to_launcher(self):
        if not self.close():
            return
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
