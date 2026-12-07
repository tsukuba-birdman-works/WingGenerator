#!/usr/bin/env python3
"""
PySide6 (Qt6) によるスプラッシュ＆モジュールランチャー (Mode Selection)
元のTkinter版の無骨でシンプルな操作性を忠実に踏襲したコンパクトランチャー
"""

import sys
import os
import subprocess

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
        QLabel, QPushButton
    )
    from PySide6.QtGui import QFont
    PYSIDE6_AVAILABLE = True
except ImportError:
    PYSIDE6_AVAILABLE = False


from ui.theme import (
    apply_app_theme,
    create_theme_toggle_button,
    get_app_icon,
    get_theme_manager,
    set_widget_role,
)


class PySideLauncherWindow(QMainWindow):
    """PySide6版 シンプル・無骨なモード選択ランチャー"""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("WingGenerator - Ver.1.3.5 (Mode Select)")
        self.setWindowIcon(get_app_icon())
        self.resize(1020, 270)
        self.setMinimumSize(940, 230)

        # 画面中央に配置
        screen = QApplication.primaryScreen().geometry()
        x = (screen.width() - self.width()) // 2
        y = (screen.height() - self.height()) // 2
        self.move(x, y)

        self._active_windows = []
        self._mode_buttons = []
        apply_app_theme(widget=self)
        self._setup_ui()

    def _setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)

        layout = QVBoxLayout(central)
        layout.setContentsMargins(20, 16, 20, 20)
        layout.setSpacing(16)

        # ヘッダー行 (中央タイトル + 右端テーマ切替)
        hdr_row = QHBoxLayout()
        spacer_l = QWidget()
        spacer_l.setFixedWidth(160)
        hdr_row.addWidget(spacer_l)

        title_lbl = QLabel("Select Generation Mode")
        title_lbl.setFont(QFont("Arial", 16, QFont.Bold))
        set_widget_role(title_lbl, "title")
        title_lbl.setAlignment(Qt.AlignCenter)
        hdr_row.addWidget(title_lbl, stretch=1)

        btn_theme = create_theme_toggle_button(self, compact=False)
        btn_theme.setFixedWidth(160)
        hdr_row.addWidget(btn_theme)
        layout.addLayout(hdr_row)

        # ボタンフレーム (水平配置)
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(12)
        btn_layout.setAlignment(Qt.AlignCenter)

        def make_btn(text: str, dark_colors, light_colors, on_click):
            btn = QPushButton(text)
            btn.setFont(QFont("Arial", 11))
            btn.setFixedSize(225, 75)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(on_click)
            self._mode_buttons.append((btn, dark_colors, light_colors))
            return btn

        # 1. Batch Wing Mode
        btn_batch = make_btn(
            "Batch Wing Mode\n(翼全体のリブ設計)",
            ("#13294b", "#1b3a68", "#38bdf8", "#f8fafc"),
            ("#cce5ff", "#b8dcff", "#60a5fa", "#0f172a"),
            self.launch_batch_mode
        )
        btn_layout.addWidget(btn_batch)

        # 2. 4-Axis Foam CAM
        btn_foam = make_btn(
            "4-Axis Foam CAM\n(熱線フォームカッター)",
            ("#123524", "#184932", "#22c55e", "#f8fafc"),
            ("#d4edda", "#c3e6cb", "#4ade80", "#0f172a"),
            self.launch_foam_cam
        )
        btn_layout.addWidget(btn_foam)

        # 3. Wingtip Fin Gen
        btn_fin = make_btn(
            "Wingtip Fin Gen\n(翼端フィン設計)",
            ("#281a45", "#35235c", "#a855f7", "#f8fafc"),
            ("#e8d8f8", "#dccef2", "#c084fc", "#0f172a"),
            self.launch_fin_gen
        )
        btn_layout.addWidget(btn_fin)

        # 4. Full Wing Assembly Mode
        btn_full_wing = make_btn(
            "Full Wing Gen\n(全翼統合・上反角)",
            ("#3a260a", "#4d330e", "#f59e0b", "#f8fafc"),
            ("#fff3cd", "#ffeeba", "#fbbf24", "#0f172a"),
            self.launch_full_wing
        )
        btn_layout.addWidget(btn_full_wing)

        layout.addLayout(btn_layout)
        layout.addStretch()

        mgr = get_theme_manager()
        self._apply_card_styles(mgr.current_theme)
        mgr.theme_changed.connect(self._apply_card_styles)
        self.destroyed.connect(lambda *_: _try_disconnect(mgr.theme_changed, self._apply_card_styles))

    def _apply_card_styles(self, theme_name: str):
        for btn, dark_c, light_c in self._mode_buttons:
            bg_c, hov_c, bd_c, fg_c = dark_c if theme_name == "dark" else light_c
            try:
                btn.setStyleSheet(f"""
                    QPushButton {{
                        background-color: {bg_c};
                        color: {fg_c};
                        border: 1px solid {bd_c};
                        border-radius: 6px;
                        text-align: center;
                        font-weight: bold;
                    }}
                    QPushButton:hover {{
                        background-color: {hov_c};
                    }}
                    QPushButton:pressed {{
                        border: 2px solid {bd_c};
                    }}
                """)
            except RuntimeError:
                pass

    # ==========================================
    # ランチャー起動アクション
    # ==========================================
    def launch_foam_cam(self):
        """4-Axis Foam CAM (PySide6) を起動"""
        from ui.pyside_foam_mode import PySideFoamCutterWindow
        win = PySideFoamCutterWindow()
        win.show()
        self._active_windows.append(win)

    def launch_fin_gen(self):
        """Wingtip Fin Generator (PySide6) を起動"""
        from ui.pyside_fin_mode import PySideWingtipFinWindow
        win = PySideWingtipFinWindow()
        win.show()
        self._active_windows.append(win)

    def launch_full_wing(self):
        """Full Wing Assembly Mode (PySide6) を起動"""
        from ui.pyside_full_wing_mode import PySideFullWingWindow
        win = PySideFullWingWindow()
        win.show()
        self._active_windows.append(win)

    def launch_batch_mode(self):
        """Batch Wing Mode (PySide6) を起動"""
        from ui.pyside_batch_mode import PySideBatchWindow
        win = PySideBatchWindow()
        win.show()
        self._active_windows.append(win)


def _try_disconnect(sig, slot):
    try:
        sig.disconnect(slot)
    except Exception:
        pass


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    win = PySideLauncherWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
