#!/usr/bin/env python3
"""
PySide6 (Qt6) による統合スプラッシュ＆モジュールランチャー (Mode Select Launcher)
WingGenerator - Aircraft Wing Design, 4-Axis Foam CAM & Structural Analysis Suite
"""

import sys
import os
import subprocess

try:
    from PySide6.QtCore import Qt, QPoint, QRectF
    from PySide6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
        QGridLayout, QLabel, QPushButton, QFrame, QMessageBox
    )
    from PySide6.QtGui import (
        QFont, QColor, QPainter, QPen, QBrush, QLinearGradient
    )
    PYSIDE6_AVAILABLE = True
except ImportError:
    PYSIDE6_AVAILABLE = False


class ModuleCardWidget(QFrame):
    """モダンなモード選択カード"""
    def __init__(self, icon: str, title: str, subtitle: str, badge: str,
                 desc: str, accent_color: str, on_launch=None, parent=None):
        super().__init__(parent)
        self.on_launch = on_launch
        self.accent_color = accent_color
        self.setObjectName("ModuleCard")

        self.setStyleSheet(f"""
            QFrame#ModuleCard {{
                background-color: #111827;
                border: 1px solid #1f2937;
                border-radius: 10px;
            }}
            QFrame#ModuleCard:hover {{
                border: 1px solid {accent_color};
                background-color: #172033;
            }}
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(8)

        # Header: Icon + Badge
        top_h = QHBoxLayout()
        lbl_icon = QLabel(icon)
        lbl_icon.setFont(QFont("Segoe UI Emoji", 24))
        top_h.addWidget(lbl_icon)

        top_h.addStretch()

        lbl_badge = QLabel(f" {badge} ")
        lbl_badge.setStyleSheet(f"""
            background-color: {accent_color}22;
            color: {accent_color};
            border: 1px solid {accent_color}66;
            border-radius: 4px;
            font-size: 10px;
            font-weight: bold;
            padding: 2px 6px;
        """)
        top_h.addWidget(lbl_badge)
        layout.addLayout(top_h)

        # Title
        lbl_title = QLabel(title)
        lbl_title.setFont(QFont("Arial", 13, QFont.Bold))
        lbl_title.setStyleSheet("color: #f8fafc;")
        layout.addWidget(lbl_title)

        # Subtitle
        lbl_sub = QLabel(subtitle)
        lbl_sub.setFont(QFont("Arial", 10))
        lbl_sub.setStyleSheet(f"color: {accent_color}; font-weight: bold;")
        layout.addWidget(lbl_sub)

        # Description
        lbl_desc = QLabel(desc)
        lbl_desc.setWordWrap(True)
        lbl_desc.setFont(QFont("Arial", 9))
        lbl_desc.setStyleSheet("color: #94a3b8; line-height: 140%;")
        lbl_desc.setMinimumHeight(52)
        layout.addWidget(lbl_desc)

        layout.addSpacing(6)

        # Action Button
        btn = QPushButton(f"{title} を起動")
        btn.setFont(QFont("Arial", 10, QFont.Bold))
        btn.setCursor(Qt.PointingHandCursor)
        btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {accent_color};
                color: #0b0f19;
                border: none;
                border-radius: 6px;
                padding: 9px;
            }}
            QPushButton:hover {{
                background-color: #ffffff;
                color: #000000;
            }}
        """)
        if on_launch:
            btn.clicked.connect(on_launch)
        layout.addWidget(btn)


class PySideLauncherWindow(QMainWindow):
    """PySide6版 WingGenerator スプラッシュ＆ランチャーウィンドウ"""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("WingGenerator - Aircraft Wing Design & CAM Suite")
        self.resize(1020, 640)
        self.setMinimumSize(920, 580)

        # ウィンドウを画面中央に配置
        screen = QApplication.primaryScreen().geometry()
        x = (screen.width() - self.width()) // 2
        y = (screen.height() - self.height()) // 2
        self.move(x, y)

        self._active_windows = []
        self._setup_ui()

    def _setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        central.setStyleSheet("background-color: #0b0f19;")

        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(28, 22, 28, 20)
        root_layout.setSpacing(16)

        # --- ヘッダー ---
        head_box = QVBoxLayout()
        head_box.setSpacing(4)

        top_bar = QHBoxLayout()
        logo_lbl = QLabel("✈ WING GENERATOR")
        logo_lbl.setFont(QFont("Arial", 20, QFont.Black))
        logo_lbl.setStyleSheet("color: #f8fafc; letter-spacing: 1px;")
        top_bar.addWidget(logo_lbl)

        ver_lbl = QLabel(" v1.0.0 (PySide6 Edition)")
        ver_lbl.setFont(QFont("Arial", 10, QFont.Bold))
        ver_lbl.setStyleSheet("color: #38bdf8;")
        top_bar.addWidget(ver_lbl)

        top_bar.addStretch()

        status_lbl = QLabel("● Standalone Desktop Suite")
        status_lbl.setFont(QFont("Arial", 9))
        status_lbl.setStyleSheet("color: #22c55e;")
        top_bar.addWidget(status_lbl)

        head_box.addLayout(top_bar)

        sub_lbl = QLabel("航空機・模型主翼 設計・4軸熱線CAM・空力フィン・構造重量解析 統合プラットフォーム")
        sub_lbl.setFont(QFont("Arial", 10))
        sub_lbl.setStyleSheet("color: #94a3b8;")
        head_box.addWidget(sub_lbl)

        root_layout.addLayout(head_box)

        # 区切り線
        sep = QFrame()
        sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet("color: #1f2937;")
        root_layout.addWidget(sep)

        # --- カードグリッド (2x2) ---
        grid = QGridLayout()
        grid.setSpacing(16)

        # 1. Batch Wing Mode
        card_batch = ModuleCardWidget(
            icon="📐",
            title="Batch Wing Mode",
            subtitle="翼全体のリブ設計 & DXF一括出力",
            badge="Core CAD",
            desc="リブ外形スケーリング、肉抜き孔、組立治具タブ、ストリンガー欠き取り、スパー貫通孔の一括自動生成とDXF出力。",
            accent_color="#38bdf8",
            on_launch=self.launch_batch_mode
        )
        grid.addWidget(card_batch, 0, 0)

        # 2. 4-Axis Foam CAM
        card_foam = ModuleCardWidget(
            icon="⚡",
            title="4-Axis Foam CAM",
            subtitle="熱線フォームカッター CAM & Gコード",
            badge="PySide6 Native",
            desc="4軸 / 2軸 CNC熱線カッター軌道計算、カーフ補正、アプローチパス設計、2D/3Dリアルタイム線織面プレビュー。",
            accent_color="#22c55e",
            on_launch=self.launch_foam_cam
        )
        grid.addWidget(card_foam, 0, 1)

        # 3. Wingtip Fin Gen
        card_fin = ModuleCardWidget(
            icon="🪽",
            title="Wingtip Fin Gen",
            subtitle="翼端フィン設計 & 3Dエクスポート",
            badge="PySide6 3D",
            desc="ホーナーチップ、ブレンデッドウイングレット、エンド板の3Dモデリング、STL/OBJ/glTF出力、flow5空力解析連携。",
            accent_color="#c084fc",
            on_launch=self.launch_fin_gen
        )
        grid.addWidget(card_fin, 1, 0)

        # 4. Weight Calculator
        card_weight = ModuleCardWidget(
            icon="⚖️",
            title="Weight Calculator",
            subtitle="主翼重量・剛性解析 & 3Dプレビュー",
            badge="PySide6 Analytics",
            desc="リブ、プランク、フィルム、接着剤の重量積算、重心(CG)位置、曲げ剛性(EI)・ねじり剛性(GJ)評価、部材内訳解析。",
            accent_color="#f59e0b",
            on_launch=self.launch_weight_calc
        )
        grid.addWidget(card_weight, 1, 1)

        root_layout.addLayout(grid)

        # --- フッター ---
        root_layout.addStretch()
        foot_h = QHBoxLayout()
        foot_lbl = QLabel("ヒント: 各モードは run_foam_pyside.py, run_fin_pyside.py, run_weight_pyside.py から直接起動することも可能です。")
        foot_lbl.setFont(QFont("Arial", 8))
        foot_lbl.setStyleSheet("color: #64748b;")
        foot_h.addWidget(foot_lbl)

        foot_h.addStretch()

        btn_tk = QPushButton("Tkinter旧ランチャーを開く")
        btn_tk.setFont(QFont("Arial", 8))
        btn_tk.setCursor(Qt.PointingHandCursor)
        btn_tk.setStyleSheet("color: #64748b; background: transparent; border: none; text-decoration: underline;")
        btn_tk.clicked.connect(self.launch_legacy_tkinter)
        foot_h.addWidget(btn_tk)

        root_layout.addLayout(foot_h)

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

    def launch_legacy_tkinter(self):
        """従来のTkinterランチャーを起動"""
        base_dir = os.path.dirname(os.path.dirname(__file__))
        cmd = [sys.executable, os.path.join(base_dir, "main.py"), "--tkinter"]
        subprocess.Popen(cmd)


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    win = PySideLauncherWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
