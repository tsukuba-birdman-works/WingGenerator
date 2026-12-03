"""
Centralized UI theme manager (Dark / Light CAD themes) for all PySide6 windows & dialogs.
"""

import json
import os
import sys
from typing import Dict

from PySide6.QtCore import QObject, Signal, Qt, QLoggingCategory
from PySide6.QtGui import QColor, QPalette, QIcon, QPixmap
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

if sys.platform.startswith("linux"):
    QLoggingCategory.setFilterRules("qt.qpa.wayland.textinput.warning=false")

_PREF_PATH = os.path.expanduser("~/.config/ribgenerator_ui_theme.json")

THEMES: Dict[str, Dict[str, str]] = {
    "dark": {
        "name": "dark",
        "bg": "#0b0f19",
        "surface": "#111827",
        "surface_alt": "#0f172a",
        "input_bg": "#1e293b",
        "btn_bg": "#1e293b",
        "btn_hover": "#334155",
        "btn_pressed": "#0f172a",
        "border": "#1f2937",
        "border_strong": "#334155",
        "check_border": "#475569",
        "text": "#e2e8f0",
        "text_strong": "#f8fafc",
        "label": "#cbd5e1",
        "muted": "#94a3b8",
        "accent": "#38bdf8",
        "accent_fill": "#0284c7",
        "accent_hover": "#0369a1",
        "accent_border": "#38bdf8",
        "warning": "#fbbf24",
        "disabled_bg": "#0f172a",
        "disabled_text": "#64748b",
        "tab_bg": "#111827",
        "tab_text": "#94a3b8",
        "tab_sel_bg": "#1e293b",
        "table_bg": "#0f172a",
        "table_alt": "#162032",
        "table_grid": "#1f2937",
        "header_bg": "#1e293b",
        "header_text": "#cbd5e1",
        "splitter": "#1f2937",
        "scrollbar_bg": "#0f172a",
        "scrollbar_handle": "#334155",
        "scrollbar_hover": "#475569",
        "secondary_bg": "#334155",
        "secondary_text": "#f8fafc",
        "outline_bg": "#0f172a",
        "banner_blue_bg": "#0f2942",
        "banner_blue_bd": "#1d4ed8",
        "banner_amber_bg": "#2e1b06",
        "banner_amber_bd": "#b45309",
        "plot_outer_bg": "#020617",
        "plot_panel_bg": "#0f172a",
        "plot_panel_bd": "#334155",
        "plot_grid": "#1e293b",
        "plot_zero": "#475569",
        "plot_curve_u": "#38bdf8",
        "plot_curve_l": "#f59e0b",
        "plot_curve_pu": "#22d3ee",
        "plot_curve_pl": "#fb923c",
    },
    "light": {
        "name": "light",
        "bg": "#f1f5f9",
        "surface": "#ffffff",
        "surface_alt": "#f8fafc",
        "input_bg": "#ffffff",
        "btn_bg": "#ffffff",
        "btn_hover": "#e2e8f0",
        "btn_pressed": "#cbd5e1",
        "border": "#cbd5e1",
        "border_strong": "#94a3b8",
        "check_border": "#64748b",
        "text": "#0f172a",
        "text_strong": "#0f172a",
        "label": "#1e293b",
        "muted": "#475569",
        "accent": "#0369a1",
        "accent_fill": "#0284c7",
        "accent_hover": "#0369a1",
        "accent_border": "#0284c7",
        "warning": "#b45309",
        "disabled_bg": "#e2e8f0",
        "disabled_text": "#64748b",
        "tab_bg": "#e2e8f0",
        "tab_text": "#475569",
        "tab_sel_bg": "#ffffff",
        "table_bg": "#ffffff",
        "table_alt": "#f8fafc",
        "table_grid": "#e2e8f0",
        "header_bg": "#e2e8f0",
        "header_text": "#0f172a",
        "splitter": "#cbd5e1",
        "scrollbar_bg": "#f1f5f9",
        "scrollbar_handle": "#cbd5e1",
        "scrollbar_hover": "#94a3b8",
        "secondary_bg": "#e2e8f0",
        "secondary_text": "#0f172a",
        "outline_bg": "#eff6ff",
        "banner_blue_bg": "#e0f2fe",
        "banner_blue_bd": "#7dd3fc",
        "banner_amber_bg": "#fef3c7",
        "banner_amber_bd": "#f59e0b",
        "plot_outer_bg": "#f1f5f9",
        "plot_panel_bg": "#ffffff",
        "plot_panel_bd": "#cbd5e1",
        "plot_grid": "#e2e8f0",
        "plot_zero": "#94a3b8",
        "plot_curve_u": "#0284c7",
        "plot_curve_l": "#d97706",
        "plot_curve_pu": "#0e7490",
        "plot_curve_pl": "#c2410c",
    },
}


class ThemeManager(QObject):
    """Application-wide UI theme state and Qt signal dispatcher."""

    theme_changed = Signal(str)

    def __init__(self):
        super().__init__()
        self._theme = self._load_initial_theme()

    @staticmethod
    def _load_initial_theme() -> str:
        env_val = os.environ.get("RIBGEN_UI_THEME", "").strip().lower()
        if env_val in THEMES:
            return env_val
        try:
            if os.path.exists(_PREF_PATH):
                with open(_PREF_PATH, "r", encoding="utf-8") as f:
                    data = json.load(f)
                saved = str(data.get("ui_theme", "")).strip().lower()
                if saved in THEMES:
                    return saved
        except Exception:
            pass
        return "dark"

    @staticmethod
    def _save_pref(theme_name: str) -> None:
        if os.environ.get("RIBGEN_UI_THEME", "").strip().lower() in THEMES:
            return
        try:
            os.makedirs(os.path.dirname(_PREF_PATH), exist_ok=True)
            with open(_PREF_PATH, "w", encoding="utf-8") as f:
                json.dump({"ui_theme": theme_name}, f)
        except Exception:
            pass

    @property
    def current_theme(self) -> str:
        return self._theme

    def palette_dict(self, theme_name: str = None) -> Dict[str, str]:
        name = theme_name if theme_name in THEMES else self._theme
        return THEMES[name]

    def set_theme(self, theme_name: str, persist: bool = True, app: QApplication = None) -> str:
        name = theme_name if theme_name in THEMES else "dark"
        self._theme = name
        if persist:
            self._save_pref(name)
        target_app = app or QApplication.instance()
        if target_app is not None:
            target_app.setStyle("Fusion")
            target_app.setPalette(build_qpalette(name))
            target_app.setStyleSheet(build_stylesheet(name))
            target_app.setProperty("ribgen_ui_theme", name)
        self.theme_changed.emit(name)
        return name

    def toggle_theme(self) -> str:
        nxt = "light" if self._theme == "dark" else "dark"
        return self.set_theme(nxt, persist=True)


_MANAGER = None


def get_theme_manager() -> ThemeManager:
    global _MANAGER
    if _MANAGER is None:
        _MANAGER = ThemeManager()
    return _MANAGER


def get_active_theme() -> str:
    return get_theme_manager().current_theme


def get_theme_palette(theme_name: str = None) -> Dict[str, str]:
    return get_theme_manager().palette_dict(theme_name)


def build_qpalette(theme_name: str = "dark") -> QPalette:
    t = THEMES.get(theme_name, THEMES["dark"])
    pal = QPalette()
    pal.setColor(QPalette.Window, QColor(t["bg"]))
    pal.setColor(QPalette.WindowText, QColor(t["text"]))
    pal.setColor(QPalette.Base, QColor(t["input_bg"]))
    pal.setColor(QPalette.AlternateBase, QColor(t["table_alt"]))
    pal.setColor(QPalette.ToolTipBase, QColor(t["surface"]))
    pal.setColor(QPalette.ToolTipText, QColor(t["text"]))
    pal.setColor(QPalette.Text, QColor(t["text_strong"]))
    pal.setColor(QPalette.Button, QColor(t["btn_bg"]))
    pal.setColor(QPalette.ButtonText, QColor(t["text_strong"]))
    pal.setColor(QPalette.BrightText, QColor("#ffffff"))
    pal.setColor(QPalette.Highlight, QColor(t["accent_fill"]))
    pal.setColor(QPalette.HighlightedText, QColor("#ffffff"))
    pal.setColor(QPalette.PlaceholderText, QColor(t["muted"]))
    pal.setColor(QPalette.Disabled, QPalette.Text, QColor(t["disabled_text"]))
    pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(t["disabled_text"]))
    pal.setColor(QPalette.Disabled, QPalette.WindowText, QColor(t["disabled_text"]))
    return pal


def build_stylesheet(theme_name: str = "dark") -> str:
    t = THEMES.get(theme_name, THEMES["dark"])
    return f"""
        QMainWindow, QDialog, QMessageBox {{
            background-color: {t['bg']};
            color: {t['text']};
        }}
        QWidget {{
            color: {t['text']};
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
        }}
        QScrollArea {{
            background-color: {t['bg']};
            border: 1px solid {t['border']};
            border-radius: 4px;
        }}
        QScrollArea > QWidget > QWidget {{
            background-color: {t['bg']};
        }}
        QGroupBox {{
            background-color: {t['surface']};
            border: 1px solid {t['border']};
            border-radius: 6px;
            margin-top: 14px;
            padding-top: 14px;
            font-weight: bold;
            color: {t['accent']};
        }}
        QGroupBox::title {{
            subcontrol-origin: margin;
            subcontrol-position: top left;
            left: 10px;
            padding: 1px 6px;
            border-radius: 3px;
            background-color: {t['bg']};
            color: {t['accent']};
        }}
        QLabel {{
            color: {t['label']};
            font-size: 11px;
            background-color: transparent;
        }}
        QLabel[role="title"] {{
            color: {t['text_strong']};
        }}
        QLabel[role="muted"] {{
            color: {t['muted']};
        }}
        QLabel[role="accent"] {{
            color: {t['accent']};
        }}
        QLabel[role="warning"] {{
            color: {t['warning']};
        }}
        QFrame[role="card"], QLabel[role="card"] {{
            background-color: {t['surface']};
            border: 1px solid {t['border']};
            border-radius: 8px;
            padding: 8px;
        }}
        QFrame[role="banner_blue"] {{
            background-color: {t['banner_blue_bg']};
            border: 1px solid {t['banner_blue_bd']};
            border-radius: 6px;
            padding: 6px;
        }}
        QFrame[role="banner_amber"] {{
            background-color: {t['banner_amber_bg']};
            border: 1px solid {t['banner_amber_bd']};
            border-radius: 6px;
            padding: 6px;
        }}
        QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
            background-color: {t['input_bg']};
            border: 1px solid {t['border_strong']};
            border-radius: 4px;
            padding: 4px 6px;
            color: {t['text_strong']};
            font-size: 11px;
        }}
        QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
            border: 1px solid {t['accent_border']};
        }}
        QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{
            background-color: {t['disabled_bg']};
            color: {t['disabled_text']};
        }}
        QComboBox[role="accent"] {{
            color: {t['accent']};
            font-weight: bold;
        }}
        QComboBox QAbstractItemView {{
            background-color: {t['input_bg']};
            color: {t['text_strong']};
            border: 1px solid {t['border_strong']};
            selection-background-color: {t['accent_fill']};
            selection-color: #ffffff;
        }}
        QCheckBox, QRadioButton {{
            color: {t['label']};
            font-size: 11px;
            spacing: 5px;
            background-color: transparent;
        }}
        QCheckBox:disabled, QRadioButton:disabled {{
            color: {t['disabled_text']};
        }}
        QCheckBox::indicator {{
            width: 14px;
            height: 14px;
            border: 1px solid {t['check_border']};
            border-radius: 3px;
            background-color: {t['input_bg']};
        }}
        QCheckBox::indicator:checked {{
            background-color: {t['accent_fill']};
            border-color: {t['accent_border']};
        }}
        QRadioButton::indicator {{
            width: 13px;
            height: 13px;
            border: 1px solid {t['check_border']};
            border-radius: 7px;
            background-color: {t['input_bg']};
        }}
        QRadioButton::indicator:checked {{
            background-color: {t['accent_fill']};
            border: 3px solid {t['input_bg']};
        }}
        QPushButton {{
            background-color: {t['btn_bg']};
            border: 1px solid {t['border_strong']};
            border-radius: 4px;
            padding: 5px 10px;
            color: {t['text_strong']};
            font-size: 11px;
        }}
        QPushButton:hover {{
            background-color: {t['btn_hover']};
            border-color: {t['accent_border']};
        }}
        QPushButton:pressed {{
            background-color: {t['btn_pressed']};
        }}
        QPushButton:disabled {{
            background-color: {t['disabled_bg']};
            color: {t['disabled_text']};
            border-color: {t['border']};
        }}
        QPushButton[role="muted"] {{
            color: {t['muted']};
        }}
        QPushButton[role="secondary"] {{
            background-color: {t['secondary_bg']};
            color: {t['secondary_text']};
            border-color: {t['border_strong']};
        }}
        QPushButton[role="accent_outline"] {{
            background-color: {t['outline_bg']};
            color: {t['accent']};
            border: 1px solid {t['accent']};
            font-weight: bold;
        }}
        QPushButton[compact="true"] {{
            padding: 3px 4px;
        }}
        QPushButton[cta="blue"] {{
            background-color: #0284c7;
            border: 1px solid #0369a1;
            color: #ffffff;
            font-weight: bold;
        }}
        QPushButton[cta="blue"]:hover {{
            background-color: #0369a1;
        }}
        QPushButton[cta="green"] {{
            background-color: #16a34a;
            border: 1px solid #15803d;
            color: #ffffff;
            font-weight: bold;
        }}
        QPushButton[cta="green"]:hover {{
            background-color: #15803d;
        }}
        QPushButton[cta="purple"] {{
            background-color: #7c3aed;
            border: 1px solid #6d28d9;
            color: #ffffff;
            font-weight: bold;
        }}
        QPushButton[cta="purple"]:hover {{
            background-color: #6d28d9;
        }}
        QPushButton[cta="violet"] {{
            background-color: #9333ea;
            border: 1px solid #7e22ce;
            color: #ffffff;
            font-weight: bold;
        }}
        QPushButton[cta="violet"]:hover {{
            background-color: #7e22ce;
        }}
        QPushButton[cta="orange"] {{
            background-color: #ea580c;
            border: 1px solid #c2410c;
            color: #ffffff;
            font-weight: bold;
        }}
        QPushButton[cta="orange"]:hover {{
            background-color: #c2410c;
        }}
        QPushButton[cta="amber"] {{
            background-color: #d97706;
            border: 1px solid #b45309;
            color: #ffffff;
            font-weight: bold;
        }}
        QPushButton[cta="amber"]:hover {{
            background-color: #b45309;
        }}
        QTabWidget::pane {{
            border: 1px solid {t['border']};
            background-color: {t['bg']};
        }}
        QTabBar::tab {{
            background-color: {t['tab_bg']};
            color: {t['tab_text']};
            padding: 6px 12px;
            border: 1px solid {t['border']};
            border-bottom: none;
            border-top-left-radius: 4px;
            border-top-right-radius: 4px;
            font-size: 11px;
        }}
        QTabBar::tab:selected {{
            background-color: {t['tab_sel_bg']};
            color: {t['accent']};
            font-weight: bold;
            border-color: {t['accent_border']};
        }}
        QTableWidget, QTreeWidget, QListWidget {{
            background-color: {t['table_bg']};
            alternate-background-color: {t['table_alt']};
            color: {t['text']};
            gridline-color: {t['table_grid']};
            border: 1px solid {t['border']};
            selection-background-color: {t['accent_fill']};
            selection-color: #ffffff;
        }}
        QHeaderView::section, QTableCornerButton::section {{
            background-color: {t['header_bg']};
            color: {t['header_text']};
            border: 1px solid {t['table_grid']};
            padding: 4px 6px;
            font-weight: bold;
            font-size: 11px;
        }}
        QProgressBar {{
            background-color: {t['surface_alt']};
            border: 1px solid {t['border_strong']};
            border-radius: 4px;
            text-align: center;
            color: {t['text_strong']};
        }}
        QProgressBar::chunk {{
            background-color: {t['accent_fill']};
            border-radius: 3px;
        }}
        QSplitter::handle {{
            background-color: {t['splitter']};
            width: 3px;
            height: 3px;
        }}
        QScrollBar:vertical, QScrollBar:horizontal {{
            background: {t['scrollbar_bg']};
            width: 10px;
            height: 10px;
            margin: 0px;
        }}
        QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{
            background: {t['scrollbar_handle']};
            border-radius: 4px;
            min-height: 20px;
            min-width: 20px;
        }}
        QScrollBar::handle:hover {{
            background: {t['scrollbar_hover']};
        }}
        QScrollBar::add-line, QScrollBar::sub-line {{
            width: 0px;
            height: 0px;
        }}
        QMenu {{
            background-color: {t['surface']};
            color: {t['text']};
            border: 1px solid {t['border_strong']};
        }}
        QMenu::item:selected {{
            background-color: {t['accent_fill']};
            color: #ffffff;
        }}
        QToolTip {{
            background-color: {t['surface']};
            color: {t['text_strong']};
            border: 1px solid {t['border_strong']};
            padding: 4px 6px;
        }}
    """


def get_app_icon() -> QIcon:
    """Return application QIcon loaded from ui/icon.png and ui/icon.svg with multiple resolutions."""
    icon = QIcon()
    base_dir = os.path.dirname(__file__)
    icon_png = os.path.join(base_dir, 'icon.png')
    icon_svg = os.path.join(base_dir, 'icon.svg')

    if os.path.exists(icon_png):
        pix = QPixmap(icon_png)
        if not pix.isNull():
            for sz in (16, 24, 32, 48, 64, 128, 256):
                scaled = pix.scaled(sz, sz, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                icon.addPixmap(scaled)
        icon.addFile(icon_png)

    if os.path.exists(icon_svg):
        icon.addFile(icon_svg)

    return icon


_desktop_entry_ensured = False


def ensure_linux_desktop_entry():
    """Ensure Linux desktop entry and hicolor theme icons exist and are up to date."""
    global _desktop_entry_ensured
    if sys.platform != "linux" or _desktop_entry_ensured:
        return
    _desktop_entry_ensured = True
    try:
        base_dir = os.path.dirname(__file__)
        icon_png = os.path.join(base_dir, "icon.png")
        icon_svg = os.path.join(base_dir, "icon.svg")
        home = os.path.expanduser("~")
        apps_dir = os.path.join(home, ".local", "share", "applications")
        os.makedirs(apps_dir, exist_ok=True)

        desktop_file = os.path.join(apps_dir, "winggenerator.desktop")
        root_dir = os.path.abspath(os.path.join(base_dir, ".."))
        main_py = os.path.join(root_dir, "main.py")
        py_bin = sys.executable or "/usr/bin/python3"

        desktop_content = f"""[Desktop Entry]
Version=1.0
Type=Application
Name=WingGenerator
Comment=Wing & Rib Generator CAD/CAM
Exec={py_bin} {main_py}
Icon=winggenerator
Terminal=false
Categories=Engineering;Development;
StartupWMClass=winggenerator
"""
        should_write = True
        if os.path.exists(desktop_file):
            try:
                with open(desktop_file, "r", encoding="utf-8") as f:
                    if f.read().strip() == desktop_content.strip():
                        should_write = False
            except Exception:
                should_write = True

        if should_write:
            with open(desktop_file, "w", encoding="utf-8") as f:
                f.write(desktop_content)

        # Install icons to hicolor
        hicolor_base = os.path.join(home, ".local", "share", "icons", "hicolor")

        # Scalable SVG
        if os.path.exists(icon_svg):
            svg_target_dir = os.path.join(hicolor_base, "scalable", "apps")
            os.makedirs(svg_target_dir, exist_ok=True)
            svg_target = os.path.join(svg_target_dir, "winggenerator.svg")
            try:
                import shutil
                shutil.copy2(icon_svg, svg_target)
            except Exception:
                pass

        # Multi-resolution PNGs
        if os.path.exists(icon_png):
            pix = QPixmap(icon_png)
            if not pix.isNull():
                for sz in (16, 24, 32, 48, 64, 128, 256):
                    sz_dir = os.path.join(hicolor_base, f"{sz}x{sz}", "apps")
                    os.makedirs(sz_dir, exist_ok=True)
                    sz_path = os.path.join(sz_dir, "winggenerator.png")
                    scaled = pix.scaled(sz, sz, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    scaled.save(sz_path, "PNG")

        # Update caches quietly
        try:
            import subprocess
            subprocess.run(["gtk-update-icon-cache", "-q", "-t", hicolor_base], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(["update-desktop-database", apps_dir], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
    except Exception:
        pass


def apply_app_theme(theme_name: str = None, widget: QWidget = None) -> str:
    """Apply active or specified theme globally to QApplication (and repolish widget if provided)."""
    mgr = get_theme_manager()
    name = theme_name if theme_name in THEMES else mgr.current_theme
    mgr.set_theme(name, persist=False)
    app = QApplication.instance()
    if app is not None:
        if not app.property("_winggenerator_app_id_init"):
            app.setProperty("_winggenerator_app_id_init", True)
            if not app.applicationName() or app.applicationName() in ("python3", "python"):
                app.setApplicationName("winggenerator")
            if hasattr(app, "setDesktopFileName") and not app.desktopFileName():
                try:
                    app.setDesktopFileName("winggenerator")
                except Exception:
                    pass
            app_icon = get_app_icon()
            if not app_icon.isNull():
                app.setWindowIcon(app_icon)
            ensure_linux_desktop_entry()
    if widget is not None:
        repolish_widget(widget)
    return name


def repolish_widget(widget: QWidget) -> None:
    """Force Qt to refresh dynamic property selectors ([role=...], [cta=...]) on widget tree."""
    if widget is None:
        return
    st = widget.style()
    st.unpolish(widget)
    st.polish(widget)
    widget.update()


def set_widget_role(widget: QWidget, role: str) -> None:
    widget.setProperty("role", role)
    repolish_widget(widget)


def set_button_cta(btn: QPushButton, cta: str) -> None:
    btn.setProperty("cta", cta)
    repolish_widget(btn)


def create_theme_toggle_button(parent: QWidget = None, compact: bool = True) -> QPushButton:
    """Create a synchronized Dark/Light theme toggle button for any PySide6 window."""
    btn = QPushButton(parent)
    btn.setToolTip("UI全体のテーマ (Dark Mode / Light Mode) を切り替え")

    def _sync_label(theme_name: str):
        try:
            if compact:
                btn.setText("UI: Dark" if theme_name == "dark" else "UI: Light")
            else:
                btn.setText("テーマ: ダーク (Dark)" if theme_name == "dark" else "テーマ: ライト (Light)")
        except RuntimeError:
            pass

    mgr = get_theme_manager()
    _sync_label(mgr.current_theme)
    btn.clicked.connect(lambda: mgr.toggle_theme())
    mgr.theme_changed.connect(_sync_label)
    btn.destroyed.connect(lambda *_: _safe_disconnect(mgr.theme_changed, _sync_label))
    return btn


def _safe_disconnect(sig, slot) -> None:
    try:
        sig.disconnect(slot)
    except Exception:
        pass
