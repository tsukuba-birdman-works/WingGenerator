"""
Waiting Spinner & Progress Dialog for PySide6 CAD UI.
Prevents OS freeze/hang detection by regularly calling QApplication.processEvents()
during heavy batch calculations, 3D mesh building, and file exports.
"""

import math
from typing import Optional

from PySide6.QtCore import Qt, QTimer, QRectF
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QBrush
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QLabel,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

from ui.theme import get_active_theme, get_theme_palette


class SpinnerWidget(QWidget):
    """滑らかに回転するモダンな円形スピナーウィジェット"""

    def __init__(self, parent: Optional[QWidget] = None, size: int = 48, num_spokes: int = 12):
        super().__init__(parent)
        self._size = size
        self._num_spokes = num_spokes
        self._current_angle = 0
        self.setFixedSize(size, size)

        # アニメーションタイマー (バックグラウンド用)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._rotate_step)
        self._timer.setInterval(40) # ~25 fps

    def start(self):
        self._current_angle = 0
        self._timer.start()
        self.update()

    def stop(self):
        self._timer.stop()
        self.update()

    def step(self):
        """外部ループから手動で1ステップ進める"""
        self._current_angle = (self._current_angle + 1) % self._num_spokes
        self.update()

    def _rotate_step(self):
        self._current_angle = (self._current_angle + 1) % self._num_spokes
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        palette = get_theme_palette()
        base_color = QColor(palette.get('accent', '#38bdf8'))

        cx = self.width() / 2.0
        cy = self.height() / 2.0
        r_inner = self._size * 0.22
        r_outer = self._size * 0.44
        spoke_width = max(2.5, self._size * 0.08)

        painter.translate(cx, cy)

        for i in range(self._num_spokes):
            # 現在の回転位置との相対差でアルファ値を決定 (先頭が1.0、徐々にフェード)
            diff = (i - self._current_angle) % self._num_spokes
            alpha = int(255 * (1.0 - (diff / float(self._num_spokes)) * 0.82))
            alpha = max(35, min(255, alpha))

            color = QColor(base_color)
            color.setAlpha(alpha)

            pen = QPen(color, spoke_width, Qt.SolidLine, Qt.RoundCap)
            painter.setPen(pen)

            angle = i * (2.0 * math.pi / self._num_spokes)
            x1 = r_inner * math.cos(angle)
            y1 = r_inner * math.sin(angle)
            x2 = r_outer * math.cos(angle)
            y2 = r_outer * math.sin(angle)

            painter.drawLine(int(x1), int(y1), int(x2), int(y2))


class WaitingSpinnerDialog(QDialog):
    """
    重い計算・エクスポート時に表示するモーダル待機ダイアログ。
    update_progress() を呼ぶことで進捗を更新し、定期的に processEvents() を
    実行して OS のスタック検知（応答なし判定）を回避します。
    """

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        title: str = "計算中",
        message: str = "処理を実行しています...",
        total_steps: int = 0,
        show_bar: bool = True
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        # 閉じるボタン等を無効化
        self.setWindowFlags(Qt.Dialog | Qt.CustomizeWindowHint | Qt.WindowTitleHint)
        self.setFixedWidth(320)

        self._total_steps = total_steps
        self._current_step = 0

        self._init_ui(message, show_bar)

    def _init_ui(self, message: str, show_bar: bool):
        palette = get_theme_palette()
        is_dark = get_active_theme() == "dark"

        bg_col = palette.get("surface", "#111827" if is_dark else "#ffffff")
        border_col = palette.get("border_strong", "#334155" if is_dark else "#cbd5e1")
        text_col = palette.get("text_strong", "#f8fafc" if is_dark else "#0f172a")

        self.setStyleSheet(f"""
            QDialog {{
                background-color: {bg_col};
                border: 1px solid {border_col};
                border-radius: 8px;
            }}
            QLabel {{
                color: {text_col};
            }}
        """)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(14)
        lay.setAlignment(Qt.AlignCenter)

        # ぐるぐるスピナー
        self.spinner = SpinnerWidget(self, size=48, num_spokes=12)
        lay.addWidget(self.spinner, alignment=Qt.AlignCenter)

        # メッセージラベル
        self.lbl_msg = QLabel(message)
        font_msg = QFont()
        font_msg.setPointSize(10)
        font_msg.setBold(True)
        self.lbl_msg.setFont(font_msg)
        self.lbl_msg.setAlignment(Qt.AlignCenter)
        self.lbl_msg.setWordWrap(True)
        lay.addWidget(self.lbl_msg)

        # 詳細ステータスラベル
        self.lbl_sub = QLabel("")
        font_sub = QFont()
        font_sub.setPointSize(9)
        self.lbl_sub.setFont(font_sub)
        self.lbl_sub.setAlignment(Qt.AlignCenter)
        self.lbl_sub.setStyleSheet("color: palette(placeholder-text);")
        lay.addWidget(self.lbl_sub)

        # プログレスバー
        self.progress_bar = QProgressBar(self)
        self.progress_bar.setFixedHeight(10)
        self.progress_bar.setTextVisible(False)
        if self._total_steps > 0:
            self.progress_bar.setRange(0, self._total_steps)
            self.progress_bar.setValue(0)
        else:
            # 不定プログレス（インジケーター）
            self.progress_bar.setRange(0, 0)

        if not show_bar:
            self.progress_bar.hide()
        lay.addWidget(self.progress_bar)

    def set_total_steps(self, total: int):
        self._total_steps = total
        if total > 0:
            self.progress_bar.setRange(0, total)
        else:
            self.progress_bar.setRange(0, 0)
        self.process_events()

    def update_progress(self, current: int, total: Optional[int] = None, message: Optional[str] = None):
        """進捗を1ステップ更新し、OSイベントを消化する"""
        self._current_step = current
        if total is not None and total != self._total_steps:
            self.set_total_steps(total)

        if self._total_steps > 0:
            self.progress_bar.setValue(min(current, self._total_steps))
            pct = int((current / self._total_steps) * 100)
            self.lbl_sub.setText(f"{current} / {self._total_steps} ({pct}%)")

        if message:
            self.lbl_msg.setText(message)

        self.spinner.step()
        self.process_events()

    def set_message(self, message: str, sub_message: Optional[str] = None):
        self.lbl_msg.setText(message)
        if sub_message is not None:
            self.lbl_sub.setText(sub_message)
        self.spinner.step()
        self.process_events()

    def process_events(self):
        """OSのイベントキューを処理して応答なし（スタック）検知を防止"""
        app = QApplication.instance()
        if app:
            app.processEvents()

    def showEvent(self, event):
        super().showEvent(event)
        self.spinner.start()
        self.process_events()

    def closeEvent(self, event):
        self.spinner.stop()
        super().closeEvent(event)

    def __enter__(self):
        self.show()
        self.process_events()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
        self.process_events()
