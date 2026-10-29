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


class PySideLauncherWindow(QMainWindow):
    """PySide6版 シンプル・無骨なモード選択ランチャー"""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("WingGenerator - Ver.1.0.0 (Mode Select)")
        self.resize(1020, 260)
        self.setMinimumSize(940, 220)

        # 画面中央に配置
        screen = QApplication.primaryScreen().geometry()
        x = (screen.width() - self.width()) // 2
        y = (screen.height() - self.height()) // 2
        self.move(x, y)

        self._active_windows = []
        self._setup_ui()

    def _setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        central.setStyleSheet("background-color: #f5f5f7;")

        layout = QVBoxLayout(central)
        layout.setContentsMargins(20, 25, 20, 25)
        layout.setSpacing(20)

        # タイトル (元のTkinter版そのまま)
        title_lbl = QLabel("Select Generation Mode")
        title_lbl.setFont(QFont("Arial", 16, QFont.Bold))
        title_lbl.setStyleSheet("color: #1a1a1a;")
        title_lbl.setAlignment(Qt.AlignCenter)
        layout.addWidget(title_lbl)

        # ボタンフレーム (水平配置)
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(12)
        btn_layout.setAlignment(Qt.AlignCenter)

        def make_btn(text: str, bg_color: str, hover_color: str, border_color: str, on_click):
            btn = QPushButton(text)
            btn.setFont(QFont("Arial", 11))
            btn.setFixedSize(225, 75)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(f"""
                QPushButton {{
                    background-color: {bg_color};
                    color: #000000;
                    border: 1px solid {border_color};
                    border-radius: 4px;
                    text-align: center;
                }}
                QPushButton:hover {{
                    background-color: {hover_color};
                }}
                QPushButton:pressed {{
                    background-color: {border_color};
                }}
            """)
            btn.clicked.connect(on_click)
            return btn

        # 1. Batch Wing Mode
        btn_batch = make_btn(
            "Batch Wing Mode\n(翼全体のリブ設計)",
            "#cce5ff", "#b8dcff", "#99c2ff",
            self.launch_batch_mode
        )
        btn_layout.addWidget(btn_batch)

        # 2. 4-Axis Foam CAM
        btn_foam = make_btn(
            "4-Axis Foam CAM\n(熱線フォームカッター)",
            "#d4edda", "#c3e6cb", "#a3d9b1",
            self.launch_foam_cam
        )
        btn_layout.addWidget(btn_foam)

        # 3. Wingtip Fin Gen
        btn_fin = make_btn(
            "Wingtip Fin Gen\n(翼端フィン設計)",
            "#e8d8f8", "#dccef2", "#d0b8f0",
            self.launch_fin_gen
        )
        btn_layout.addWidget(btn_fin)

        # 4. Weight Calculator
        btn_weight = make_btn(
            "Weight Calculator\n(主翼重量・剛性計算)",
            "#fff3cd", "#ffeeba", "#ffe699",
            self.launch_weight_calc
        )
        btn_layout.addWidget(btn_weight)

        layout.addLayout(btn_layout)
        layout.addStretch()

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

    def launch_weight_calc(self):
        """Weight Calculator (PySide6) を起動"""
        from ui.pyside_weight_window import PySideWeightWindow
        win = PySideWeightWindow()
        win.show()
        self._active_windows.append(win)

    def launch_batch_mode(self):
        """Batch Wing Mode (Tkinter) を安全にサブプロセスで起動"""
        base_dir = os.path.dirname(os.path.dirname(__file__))
        cmd = [sys.executable, os.path.join(base_dir, "main.py"), "--batch"]
        subprocess.Popen(cmd)


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    win = PySideLauncherWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
