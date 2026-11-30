#!/usr/bin/env python3
"""
PySide6 (Qt6) によるフォームカッターCAM (Foam Cutter CAM)
4軸 / 2軸 熱線フォームカッター 軌道計算 & Gコード生成
ネイティブ QGraphicsView ハードウェア支援 2D CAD ベクタービューポート搭載
スタンドアロンデスクトップ実行対応
"""

import sys
import os
import math
import json
import atexit
import shutil
import tempfile
import numpy as np

try:
    from PySide6.QtCore import Qt, QPointF, QPoint, QRectF, QTimer
    from PySide6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
        QFormLayout, QLabel, QLineEdit, QDoubleSpinBox, QComboBox,
        QCheckBox, QRadioButton, QButtonGroup, QSlider, QPushButton,
        QGroupBox, QScrollArea, QFileDialog, QMessageBox, QSplitter,
        QFrame, QTabWidget, QGraphicsView, QGraphicsScene, QGraphicsItem,
        QGraphicsPathItem, QGraphicsLineItem
    )
    from PySide6.QtGui import (
        QFont, QColor, QPainter, QPen, QBrush, QPainterPath, QPolygonF, QLinearGradient
    )
    PYSIDE6_AVAILABLE = True
except ImportError:
    PYSIDE6_AVAILABLE = False

from core.foam_engine import FoamCutterEngine
from ui.theme import (
    apply_app_theme,
    create_theme_toggle_button,
    get_app_icon,
    set_button_cta,
    set_widget_role,
)


def _numpy_to_painter_path(pts: np.ndarray, is_closed: bool = False, jump_threshold: float = None) -> QPainterPath:
    """NumPy (N, 2) 座標配列を QPainterPath に変換"""
    path = QPainterPath()
    if pts is None or len(pts) == 0:
        return path
    path.moveTo(float(pts[0, 0]), float(pts[0, 1]))
    for i in range(1, len(pts)):
        x, y = float(pts[i, 0]), float(pts[i, 1])
        px, py = float(pts[i - 1, 0]), float(pts[i - 1, 1])
        if jump_threshold is not None and np.hypot(x - px, y - py) > jump_threshold:
            path.moveTo(x, y)
        else:
            path.lineTo(x, y)
    if is_closed:
        path.closeSubpath()
    return path


def get_trajectory_segments(pts: np.ndarray, jump_thresh: float = 25.0):
    """
    軌道座標配列を (切削セグメント範囲リスト, 移動セグメント範囲リスト) に分割。
    大ジャンプ (> jump_thresh) がある場合、切削パスと移動パスを明確に分離する。
    戻り値:
        cuts: [(start_idx, end_idx), ...] 切削セグメントのスライス範囲
        travels: [(start_idx, end_idx), ...] 移動/平行移動セグメントのスライス範囲
    """
    if pts is None or len(pts) == 0:
        return [], []
    diffs = np.hypot(pts[1:, 0] - pts[:-1, 0], pts[1:, 1] - pts[:-1, 1])
    jumps = np.where(diffs > jump_thresh)[0]
    if len(jumps) == 0:
        return [(0, len(pts))], []

    cuts = []
    travels = []
    curr_start = 0
    for j in jumps:
        cuts.append((curr_start, j + 1))
        # j+1 が開始点付近への戻り移動の場合、その次の点 (外側開始点への平行移動) までを移動パスとする
        if j + 2 < len(pts) and np.hypot(pts[j + 1, 0] - pts[0, 0], pts[j + 1, 1] - pts[0, 1]) < 1.0:
            travels.append((j, j + 3))
            curr_start = j + 2
        else:
            travels.append((j, j + 2))
            curr_start = j + 1
    if curr_start < len(pts):
        cuts.append((curr_start, len(pts)))
    return cuts, travels


class DirectionArrowItem(QGraphicsItem):
    """進行方向を示すコスメティック矢印 (ズーム倍率に依存せず一定ピクセルサイズを維持)"""
    def __init__(self, x: float = 0.0, y: float = 0.0, angle_deg: float = 0.0, color: QColor = None):
        super().__init__()
        self.setPos(x, y)
        self.color = color if color is not None else QColor(239, 68, 68)
        # ItemIgnoresTransformations ではビューの Y 反転 (scale(s, -s)) が適用されず、
        # Qt 画面座標系 (下向き +Y, 時計回りが正) となるため、
        # デカルト座標系 (上向き +Y, 反時計回りが正) の角度を反転して設定する
        self.setRotation(-angle_deg)
        self.setFlag(QGraphicsItem.ItemIgnoresTransformations, True)
        self.setZValue(60)

    def boundingRect(self) -> QRectF:
        return QRectF(-14, -14, 28, 28)

    def paint(self, painter: QPainter, option, widget=None):
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(QPen(QColor(255, 255, 255, 220), 1.2))
        painter.setBrush(QBrush(self.color))
        poly = QPolygonF([
            QPointF(9.0, 0.0),
            QPointF(-6.0, -5.5),
            QPointF(-2.5, 0.0),
            QPointF(-6.0, 5.5)
        ])
        painter.drawPolygon(poly)


class StartPointMarkerItem(QGraphicsItem):
    """切削開始点 (赤丸バッジ)"""
    def __init__(self, x: float = 0.0, y: float = 0.0):
        super().__init__()
        self.setPos(x, y)
        self.setFlag(QGraphicsItem.ItemIgnoresTransformations, True)
        self.setZValue(90)

    def boundingRect(self) -> QRectF:
        return QRectF(-10, -10, 20, 20)

    def paint(self, painter: QPainter, option, widget=None):
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setBrush(QBrush(QColor(239, 68, 68)))
        painter.setPen(QPen(QColor(255, 255, 255), 2.0))
        painter.drawEllipse(-5.0, -5.0, 10.0, 10.0)
        # 中心白点
        painter.setBrush(QBrush(QColor(255, 255, 255)))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(-1.5, -1.5, 3.0, 3.0)


class EndPointMarkerItem(QGraphicsItem):
    """切削終了点 (赤四角バッジ)"""
    def __init__(self, x: float = 0.0, y: float = 0.0):
        super().__init__()
        self.setPos(x, y)
        self.setFlag(QGraphicsItem.ItemIgnoresTransformations, True)
        self.setZValue(90)

    def boundingRect(self) -> QRectF:
        return QRectF(-10, -10, 20, 20)

    def paint(self, painter: QPainter, option, widget=None):
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setBrush(QBrush(QColor(239, 68, 68)))
        painter.setPen(QPen(QColor(255, 255, 255), 2.0))
        painter.drawRect(-4.5, -4.5, 9.0, 9.0)
        # 中心白四角
        painter.setBrush(QBrush(QColor(255, 255, 255)))
        painter.setPen(Qt.NoPen)
        painter.drawRect(-1.5, -1.5, 3.0, 3.0)


class EntryHandleItem(QGraphicsItem):
    """
    ドラッグ可能な熱線エントリー点 (Entry/Exit Point) ハンドル。
    緑のリングと十字クロス。ドラッグ時にアプローチ線と座標スピンボックスを即座に更新。
    """
    def __init__(self, x: float = 0.0, y: float = 0.0, on_moved=None):
        super().__init__()
        self.setPos(x, y)
        self.on_moved = on_moved
        self.setFlag(QGraphicsItem.ItemIgnoresTransformations, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setZValue(100)
        self._dragging = False

    def boundingRect(self) -> QRectF:
        return QRectF(-16, -16, 32, 32)

    def paint(self, painter: QPainter, option, widget=None):
        painter.setRenderHint(QPainter.Antialiasing, True)
        # 外側の半透明リング
        painter.setBrush(QBrush(QColor(34, 197, 94, 60)))
        painter.setPen(QPen(QColor(34, 197, 94, 230), 2.0))
        painter.drawEllipse(-11.0, -11.0, 22.0, 22.0)
        # 十字クロス
        painter.setPen(QPen(QColor(255, 255, 255), 2.5))
        painter.drawLine(-7.0, -7.0, 7.0, 7.0)
        painter.drawLine(-7.0, 7.0, 7.0, -7.0)
        # 中心ドット
        painter.setBrush(QBrush(QColor(34, 197, 94)))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(-2.5, -2.5, 5.0, 5.0)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._dragging = True
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging:
            scene_pos = event.scenePos()
            self.setPos(scene_pos)
            if self.on_moved:
                self.on_moved(scene_pos.x(), scene_pos.y())
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._dragging = False
            self.setCursor(Qt.PointingHandCursor)
            event.accept()
        else:
            super().mouseReleaseEvent(event)


class FoamCADGraphicsView(QGraphicsView):
    """
    熱線カッターCAM専用 2D CAD ベクターグラフィックスビュー
    - 高速ネイティブ 2D ベクターレンダリング (60+ FPS)
    - スムーズなパン & ズーム (ホイール / 右ボタンドラッグ / 中ボタンドラッグ)
    - デカルト座標系 (+X: 右, +Y: 上)
    - 動的目盛り付き CAD グリッド & 原点クロスヘア
    - リアルタイム座標 & ズーム HUD
    - フローティング凡例オーバーレイ
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.cad_scene = QGraphicsScene(self)
        self.cad_scene.setSceneRect(-50000, -50000, 100000, 100000)
        self.setScene(self.cad_scene)

        self.setRenderHint(QPainter.Antialiasing, True)
        self.setRenderHint(QPainter.SmoothPixmapTransform, True)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)

        # デカルト座標系: +Y を上向きにする
        self.scale(1.0, -1.0)

        # パン状態
        self._pan_active = False
        self._pan_start_pos = QPoint()
        self.has_user_transformed = False

        # マウストラッキングを有効にして座標をリアルタイム表示
        self.setMouseTracking(True)
        self._last_cursor_scene = QPointF(0.0, 0.0)
        self.current_grid_step = 100.0

        # --- HUD オーバーレイ (左下) ---
        self.hud_label = QLabel(self)
        self.hud_label.setStyleSheet(
            "QLabel {"
            "  background-color: rgba(20, 24, 30, 220);"
            "  color: #94a3b8;"
            "  border: 1px solid #334155;"
            "  border-radius: 5px;"
            "  padding: 4px 10px;"
            "  font-family: monospace;"
            "  font-size: 11px;"
            "}"
        )
        self.hud_label.setText("X: +0.0 mm | Y: +0.0 mm | Grid: 100 mm | Zoom: 100%")
        self.hud_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.hud_label.show()

        # --- 凡例オーバーレイ (右上) ---
        self.legend_frame = QFrame(self)
        self.legend_frame.setStyleSheet(
            "QFrame {"
            "  background-color: rgba(20, 24, 30, 230);"
            "  border: 1px solid #334155;"
            "  border-radius: 6px;"
            "  padding: 6px 10px;"
            "}"
            "QLabel {"
            "  font-size: 11px;"
            "  background: transparent;"
            "  border: none;"
            "}"
        )
        self.legend_frame.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        fl_leg = QVBoxLayout(self.legend_frame)
        fl_leg.setContentsMargins(6, 4, 6, 4)
        fl_leg.setSpacing(3)

        self.lbl_legend_title = QLabel("<b>Left Tower (XY)</b>", self.legend_frame)
        self.lbl_legend_title.setStyleSheet("color: #38bdf8; font-weight: bold; font-size: 12px;")
        fl_leg.addWidget(self.lbl_legend_title)

        self.lbl_legend_traj = QLabel("― マシン軌道 (Machine Trajectory)", self.legend_frame)
        self.lbl_legend_traj.setStyleSheet("color: #22c55e;")
        fl_leg.addWidget(self.lbl_legend_traj)

        self.lbl_legend_foam = QLabel("┄ 切り出し形状 (Foam Profile)", self.legend_frame)
        self.lbl_legend_foam.setStyleSheet("color: #38bdf8;")
        fl_leg.addWidget(self.lbl_legend_foam)

        self.lbl_legend_lead = QLabel("┄ アプローチ / 移動 (Lead / Travel)", self.legend_frame)
        self.lbl_legend_lead.setStyleSheet("color: #f97316;")
        fl_leg.addWidget(self.lbl_legend_lead)

        self.lbl_legend_start = QLabel("● 切削開始点 (Cut Start)", self.legend_frame)
        self.lbl_legend_start.setStyleSheet("color: #ef4444;")
        fl_leg.addWidget(self.lbl_legend_start)

        self.lbl_legend_end = QLabel("■ 切削終了点 (Cut End / Heat OFF)", self.legend_frame)
        self.lbl_legend_end.setStyleSheet("color: #ef4444;")
        fl_leg.addWidget(self.lbl_legend_end)

        self.lbl_legend_entry = QLabel("✕ エントリー点 (ドラッグ移動可)", self.legend_frame)
        self.lbl_legend_entry.setStyleSheet("color: #4ade80;")
        fl_leg.addWidget(self.lbl_legend_entry)

        self.lbl_legend_entry_move = QLabel("┄ 開始移動 (G0/G1 Move)", self.legend_frame)
        self.lbl_legend_entry_move.setStyleSheet("color: #38bdf8;")
        fl_leg.addWidget(self.lbl_legend_entry_move)

        self.legend_frame.show()

    def set_legend_info(self, tower_name: str, ax_h: str, ax_v: str, is_simplified: bool = False,
                        is_custom_plank: bool = False, traj_color: str = "#22c55e", foam_color: str = "#38bdf8"):
        """凡例のタイトルと色を動的に更新"""
        suffix = " [Custom Plank]" if is_custom_plank else (" [2-DOF]" if is_simplified else "")
        self.lbl_legend_title.setText(f"<b>{tower_name} ({ax_h}{ax_v}){suffix}</b>")
        self.lbl_legend_title.setStyleSheet(f"color: {foam_color}; font-weight: bold; font-size: 12px;")
        self.lbl_legend_traj.setStyleSheet(f"color: {traj_color};")
        self.lbl_legend_foam.setStyleSheet(f"color: {foam_color};")
        self._position_overlays()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_overlays()

    def _position_overlays(self):
        """HUDと凡例をビューの四隅に自動配置"""
        self.hud_label.adjustSize()
        self.hud_label.move(12, self.height() - self.hud_label.height() - 12)
        self.legend_frame.adjustSize()
        self.legend_frame.move(self.width() - self.legend_frame.width() - 14, 12)

    def drawBackground(self, painter: QPainter, rect: QRectF):
        # 背景色 (ダークCAD)
        painter.fillRect(rect, QColor(24, 26, 31))

        x_start = min(rect.left(), rect.right())
        x_end = max(rect.left(), rect.right())
        y_start = min(rect.top(), rect.bottom())
        y_end = max(rect.top(), rect.bottom())

        # 画面ピクセル長が 50px〜150px になるキリの良いグリッド幅を決定 (1, 5, 10 体系: 1, 5, 10, 50, 100, 500...)
        view_scale = max(abs(self.transform().m11()), 1e-4)
        target_step_px = 80.0
        target_step_mm = target_step_px / view_scale

        exp = math.floor(math.log10(max(target_step_mm, 1e-3)))
        base = target_step_mm / (10 ** exp)
        if base < 2.2:
            step = 1.0 * (10 ** exp)
        elif base < 7.0:
            step = 5.0 * (10 ** exp)
        else:
            step = 10.0 * (10 ** exp)

        if getattr(self, 'current_grid_step', None) != step:
            self.current_grid_step = step
            self._update_hud()

        # グリッド線描画
        pen_grid = QPen(QColor(255, 255, 255, 18), 1.0, Qt.SolidLine)
        pen_grid.setCosmetic(True)
        painter.setPen(pen_grid)

        start_x = math.floor(x_start / step) * step
        curr_x = start_x
        while curr_x <= x_end + step * 0.1:
            painter.drawLine(QPointF(curr_x, y_start), QPointF(curr_x, y_end))
            curr_x += step

        start_y = math.floor(y_start / step) * step
        curr_y = start_y
        while curr_y <= y_end + step * 0.1:
            painter.drawLine(QPointF(x_start, curr_y), QPointF(x_end, curr_y))
            curr_y += step

        # 原点軸 (Y=0 水平軸: 赤破線, X=0 垂直軸: 緑破線)
        pen_origin_x = QPen(QColor(239, 68, 68, 180), 1.2, Qt.DashLine)
        pen_origin_x.setCosmetic(True)
        painter.setPen(pen_origin_x)
        painter.drawLine(QPointF(x_start, 0.0), QPointF(x_end, 0.0))

        pen_origin_y = QPen(QColor(34, 197, 94, 180), 1.2, Qt.DashLine)
        pen_origin_y.setCosmetic(True)
        painter.setPen(pen_origin_y)
        painter.drawLine(QPointF(0.0, y_start), QPointF(0.0, y_end))

        # 目盛り数値ラベル (X軸・Y軸)
        painter.save()
        painter.resetTransform()  # ビューポートスクリーン座標系へリセット

        vw = self.viewport().width()
        vh = self.viewport().height()

        painter.setFont(QFont("Arial", 8))
        label_color = QColor("#94a3b8")
        label_color.setAlpha(150)
        painter.setPen(label_color)
        fm = painter.fontMetrics()

        p_origin = self.mapFromScene(QPointF(0.0, 0.0))
        sx_origin = p_origin.x()
        sy_origin = p_origin.y()

        hud_w = self.hud_label.width() if hasattr(self, 'hud_label') and self.hud_label.isVisible() else 280
        hud_h = self.hud_label.height() if hasattr(self, 'hud_label') and self.hud_label.isVisible() else 35
        leg_w = self.legend_frame.width() if hasattr(self, 'legend_frame') and self.legend_frame.isVisible() else 240
        leg_h = self.legend_frame.height() if hasattr(self, 'legend_frame') and self.legend_frame.isVisible() else 200

        # X目盛りラベル: Y=0が画面内なら軸直下、画面外なら画面下端に配置
        if 20 <= sy_origin <= vh - 45:
            lbl_y = int(sy_origin + 14)
        else:
            lbl_y = int(vh - 22)

        curr_x = start_x
        while curr_x <= x_end + step * 0.1:
            pt = self.mapFromScene(QPointF(curr_x, 0.0))
            sx = pt.x()
            in_hud_x = (sx < hud_w + 24 and lbl_y > vh - hud_h - 24)
            in_legend_x = (sx > vw - leg_w - 24 and lbl_y < leg_h + 24)
            if 30 <= sx <= vw - 30 and not in_hud_x and not in_legend_x:
                val_str = f"{int(round(curr_x))}" if step >= 1.0 else f"{curr_x:.1f}"
                tw = fm.horizontalAdvance(val_str)
                painter.drawText(int(sx - tw / 2.0), lbl_y, val_str)
            curr_x += step

        # Y目盛りラベル: X=0が画面内なら軸左側、画面外なら画面左端に配置
        if 45 <= sx_origin <= vw - 25:
            lbl_x = int(sx_origin - 6)
        else:
            lbl_x = 42

        curr_y = start_y
        while curr_y <= y_end + step * 0.1:
            pt = self.mapFromScene(QPointF(0.0, curr_y))
            sy = pt.y()
            in_hud_y = (lbl_x < hud_w + 24 and sy > vh - hud_h - 24)
            in_legend_y = (lbl_x > vw - leg_w - 24 and sy < leg_h + 24)
            is_origin = (abs(curr_y) < step * 0.1) and (0 <= sx_origin <= vw and 0 <= sy_origin <= vh)
            if 20 <= sy <= vh - 20 and not in_hud_y and not in_legend_y and not is_origin:
                val_str = f"{int(round(curr_y))}" if step >= 1.0 else f"{curr_y:.1f}"
                tw = fm.horizontalAdvance(val_str)
                painter.drawText(int(lbl_x - tw), int(sy + fm.ascent() / 2.0 - 1), val_str)
            curr_y += step

        # スケールバー (HUDの直上に配置)
        ruler_mm = step
        ruler_px = ruler_mm * view_scale
        bx = 14
        by = vh - hud_h - 22
        painter.setPen(QPen(label_color, 1.8))
        painter.drawLine(bx, by, int(bx + ruler_px), by)
        painter.drawLine(bx, by - 3, bx, by + 3)
        painter.drawLine(int(bx + ruler_px), by - 3, int(bx + ruler_px), by + 3)
        step_str = f"{ruler_mm:.0f} mm" if ruler_mm >= 1.0 else f"{ruler_mm:.1f} mm"
        painter.drawText(int(bx + ruler_px + 8), by + 3, step_str)

        painter.restore()

    def wheelEvent(self, event):
        zoom_in_factor = 1.18
        zoom_out_factor = 1.0 / zoom_in_factor
        factor = zoom_in_factor if event.angleDelta().y() > 0 else zoom_out_factor

        self.scale(factor, factor)
        self.has_user_transformed = True
        self._update_hud()

    def mousePressEvent(self, event):
        if event.button() in (Qt.MiddleButton, Qt.RightButton):
            self._pan_active = True
            self._pan_start_pos = event.position().toPoint() if hasattr(event, 'position') else event.pos()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint() if hasattr(event, 'position') else event.pos()
        if getattr(self, '_pan_active', False):
            delta = pos - self._pan_start_pos
            self._pan_start_pos = pos
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())
            self.has_user_transformed = True
            event.accept()
            self._update_hud()
            return

        super().mouseMoveEvent(event)
        self._last_cursor_scene = self.mapToScene(pos)
        self._update_hud()

    def mouseReleaseEvent(self, event):
        if getattr(self, '_pan_active', False) and event.button() in (Qt.MiddleButton, Qt.RightButton):
            self._pan_active = False
            self.setCursor(Qt.ArrowCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.fit_to_content()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def fit_to_content(self, items_rect: QRectF = None):
        """アイテム全体が収まるようにビューをセンタリング & ズーム調整"""
        if items_rect is None or items_rect.isEmpty():
            items_rect = self.cad_scene.itemsBoundingRect()

        if items_rect.isEmpty() or items_rect.width() <= 0 or items_rect.height() <= 0:
            return

        vw = max(20, self.viewport().width())
        vh = max(20, self.viewport().height())
        scale_x = vw / items_rect.width()
        scale_y = vh / items_rect.height()
        s = min(scale_x, scale_y) * 0.82

        self.resetTransform()
        self.scale(s, -s)
        self.centerOn(items_rect.center())
        self._update_hud()

    def zoom_in(self):
        self.scale(1.25, 1.25)
        self.has_user_transformed = True
        self._update_hud()

    def zoom_out(self):
        self.scale(1.0 / 1.25, 1.0 / 1.25)
        self.has_user_transformed = True
        self._update_hud()

    def _update_hud(self):
        zoom_pct = int(abs(self.transform().m11()) * 100)
        x_mm = self._last_cursor_scene.x()
        y_mm = self._last_cursor_scene.y()
        step = getattr(self, 'current_grid_step', 100.0)
        step_str = f"{step:.0f} mm" if step >= 1.0 else f"{step:.1f} mm"
        self.hud_label.setText(f"X: {x_mm:+7.1f} mm | Y: {y_mm:+7.1f} mm | Grid: {step_str} | Zoom: {zoom_pct}%")
        self._position_overlays()


class FoamCAD3DWidget(QWidget):
    """
    Qtネイティブ QPainter による 3D 線織面 (Ruled Surface) & マシン軌道 CAD ビューポート。
    外部OpenGL/VTK等に依存せず、純粋なPySide6 + NumPyベクトル演算により、
    60 FPSで滑らかな360度オービット回転、パン、ズームを実現。
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

        # カメラ状態
        self.azim = 38.0        # 水平方位角 (度, 0~360)
        self.elev = 26.0        # 仰角 (度, -89.5~89.5)
        self.dist = 1600.0      # カメラ距離 (mm)
        self.target_dist = 1600.0
        self.pan_x = 0.0        # スクリーンパン X (px)
        self.pan_y = 0.0        # スクリーンパン Y (px)
        self.center = np.array([0.0, 0.0, 0.0])  # 注視中心点 (mm)

        # 表示フラグ
        self.show_ruled_lines = True
        self.show_machine_path = True
        self.show_block_box = True

        # ジオメトリデータ (3D座標: X=スパン/熱線, Y=翼弦前後, Z=鉛直高さ)
        self.foam_l = None
        self.foam_r = None
        self.mach_l = None
        self.mach_r = None
        self.block_w = 900.0
        self.wire_dist = 1000.0
        self.block_bounds = None

        # マウスドラッグ状態
        self._orbit_active = False
        self._pan_active = False
        self._last_mouse_pos = None

    def set_data(self, foam_xy: np.ndarray, foam_az: np.ndarray,
                 traj_xy: np.ndarray, traj_az: np.ndarray,
                 block_w: float = 900.0, wire_dist: float = 1000.0):
        """3D幾何形状データを更新"""
        if foam_xy is None or foam_az is None:
            return

        self.block_w = float(block_w)
        self.wire_dist = float(wire_dist)
        bw_half = self.block_w / 2.0
        wd_half = self.wire_dist / 2.0

        # 3D座標へ変換: X=スパン/ワイヤー, Y=翼弦(前後), Z=鉛直(上下)
        self.foam_l = np.column_stack([np.full(len(foam_xy), -bw_half), foam_xy[:, 0], foam_xy[:, 1]])
        self.foam_r = np.column_stack([np.full(len(foam_az), bw_half), foam_az[:, 0], foam_az[:, 1]])

        if traj_xy is not None and len(traj_xy) > 0:
            self.mach_l = np.column_stack([np.full(len(traj_xy), -wd_half), traj_xy[:, 0], traj_xy[:, 1]])
        else:
            self.mach_l = None

        if traj_az is not None and len(traj_az) > 0:
            self.mach_r = np.column_stack([np.full(len(traj_az), wd_half), traj_az[:, 0], traj_az[:, 1]])
        else:
            self.mach_r = None

        # 全体バウンディングボックスと注視中心の計算
        pts_list = [self.foam_l, self.foam_r]
        if self.mach_l is not None:
            pts_list.append(self.mach_l)
        if self.mach_r is not None:
            pts_list.append(self.mach_r)
        all_pts = np.vstack(pts_list)

        min_b = np.min(all_pts, axis=0)
        max_b = np.max(all_pts, axis=0)
        self.center = (min_b + max_b) * 0.5
        self.center[0] = 0.0  # スパン方向は左右対称中央(X=0)を基準に注視

        diag = float(np.linalg.norm(max_b - min_b))
        self.target_dist = max(400.0, diag * 1.35)
        # 視点距離が初期値または極端な場合のみ適正化
        if self.dist == 1600.0 or self.dist < 50.0:
            self.dist = self.target_dist

        # フォームブロック外形枠 (余白付き直方体)
        y_min = min(self.foam_l[:, 1].min(), self.foam_r[:, 1].min())
        y_max = max(self.foam_l[:, 1].max(), self.foam_r[:, 1].max())
        z_min = min(self.foam_l[:, 2].min(), self.foam_r[:, 2].min())
        z_max = max(self.foam_l[:, 2].max(), self.foam_r[:, 2].max())
        margin_y = max(10.0, (y_max - y_min) * 0.05)
        margin_z = max(5.0, (z_max - z_min) * 0.1)
        self.block_bounds = (
            (-bw_half, bw_half),
            (y_min - margin_y, y_max + margin_y),
            (z_min - margin_z, z_max + margin_z)
        )
        self.update()

    def set_show_ruled_lines(self, show: bool):
        self.show_ruled_lines = show
        self.update()

    def set_show_machine_path(self, show: bool):
        self.show_machine_path = show
        self.update()

    def set_show_block_box(self, show: bool):
        self.show_block_box = show
        self.update()

    # --- 視点プリセット ---
    def set_isometric_view(self):
        self.azim = 38.0
        self.elev = 26.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.dist = self.target_dist
        self.update()

    def set_top_view(self):
        self.azim = 0.0
        self.elev = 89.5
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.dist = self.target_dist
        self.update()

    def set_front_view(self):
        self.azim = 0.0
        self.elev = 0.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.dist = self.target_dist
        self.update()

    def set_side_view(self):
        self.azim = 90.0
        self.elev = 0.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.dist = self.target_dist
        self.update()

    def fit_to_content(self):
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.dist = self.target_dist
        self.update()

    # --- マウスイベント ---
    def mousePressEvent(self, event):
        pos = event.position() if hasattr(event, 'position') else event.pos()
        self._last_mouse_pos = QPointF(pos.x(), pos.y())
        if event.button() == Qt.LeftButton:
            self._orbit_active = True
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
        elif event.button() in (Qt.RightButton, Qt.MiddleButton):
            self._pan_active = True
            self.setCursor(Qt.SizeAllCursor)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        pos = event.position() if hasattr(event, 'position') else event.pos()
        curr_pos = QPointF(pos.x(), pos.y())
        if self._last_mouse_pos is not None:
            dx = curr_pos.x() - self._last_mouse_pos.x()
            dy = curr_pos.y() - self._last_mouse_pos.y()
            if self._orbit_active:
                self.azim = (self.azim - dx * 0.45) % 360.0
                self.elev = float(np.clip(self.elev + dy * 0.45, -89.5, 89.5))
                self.update()
            elif self._pan_active:
                self.pan_x += dx
                self.pan_y += dy
                self.update()
        self._last_mouse_pos = curr_pos
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._orbit_active = False
            self.setCursor(Qt.ArrowCursor)
            event.accept()
        elif event.button() in (Qt.RightButton, Qt.MiddleButton):
            self._pan_active = False
            self.setCursor(Qt.ArrowCursor)
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.fit_to_content()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        factor = 0.88 if delta > 0 else 1.14
        self.dist = float(np.clip(self.dist * factor, 30.0, 30000.0))
        self.update()
        event.accept()

    # --- 3D透視投影 ---
    def _project(self, pts: np.ndarray, width: float, height: float):
        if pts is None or len(pts) == 0:
            return np.empty((0, 2)), np.empty((0,))

        theta = np.radians(self.azim)
        phi = np.radians(self.elev)
        cam_dir = np.array([
            np.cos(phi) * np.sin(theta),
            -np.cos(phi) * np.cos(theta),
            np.sin(phi)
        ])
        w = -cam_dir / np.linalg.norm(cam_dir)
        up_world = np.array([0.0, 0.0, 1.0])
        if abs(np.dot(w, up_world)) > 0.999:
            up_world = np.array([0.0, 1.0, 0.0])
        u = np.cross(w, up_world)
        u /= np.linalg.norm(u)
        v = np.cross(u, w)

        d = pts - self.center
        xc = d @ u
        yc = d @ v
        zc = self.dist + d @ w
        zc = np.maximum(zc, 1.0)

        # 視野角 45 度の透視投影
        f = (height * 0.5) / np.tan(np.radians(22.5))
        xs = width * 0.5 + self.pan_x + (xc / zc) * f
        ys = height * 0.5 + self.pan_y - (yc / zc) * f
        return np.column_stack([xs, ys]), zc

    # --- 描画処理 ---
    def paintEvent(self, event):
        painter = QPainter(self)
        self.draw(painter, self.width(), self.height())

    def draw(self, painter: QPainter, w: int, h: int):
        painter.setRenderHint(QPainter.Antialiasing, True)

        # 1. 背景グラデーション (CADダークスレート)
        grad = QLinearGradient(0, 0, 0, h)
        grad.setColorAt(0.0, QColor(15, 23, 42))   # #0f172a
        grad.setColorAt(1.0, QColor(3, 7, 18))     # #030712
        painter.fillRect(0, 0, w, h, grad)

        if self.foam_l is None:
            painter.setPen(QColor(148, 163, 184))
            painter.setFont(QFont('Sans-serif', 11))
            painter.drawText(QRectF(0, 0, w, h), Qt.AlignCenter, '3Dデータがありません')
            return

        # 2. フォームブロック枠 (直方体ワイヤーフレーム)
        if self.show_block_box and self.block_bounds:
            (bx0, bx1), (by0, by1), (bz0, bz1) = self.block_bounds
            corners = np.array([
                [bx0, by0, bz0], [bx1, by0, bz0], [bx1, by1, bz0], [bx0, by1, bz0],  # 底面
                [bx0, by0, bz1], [bx1, by0, bz1], [bx1, by1, bz1], [bx0, by1, bz1]   # 天面
            ])
            s_corners, _ = self._project(corners, w, h)
            pen_box = QPen(QColor(100, 116, 139, 90), 1.0, Qt.DashLine)
            painter.setPen(pen_box)
            for i in range(4):
                painter.drawLine(QPointF(s_corners[i, 0], s_corners[i, 1]),
                                 QPointF(s_corners[(i+1)%4, 0], s_corners[(i+1)%4, 1]))
                painter.drawLine(QPointF(s_corners[i+4, 0], s_corners[i+4, 1]),
                                 QPointF(s_corners[((i+1)%4)+4, 0], s_corners[((i+1)%4)+4, 1]))
                painter.drawLine(QPointF(s_corners[i, 0], s_corners[i, 1]),
                                 QPointF(s_corners[i+4, 0], s_corners[i+4, 1]))

        # 3. 3D各ポイントのスクリーン投影
        s_fl, _ = self._project(self.foam_l, w, h)
        s_fr, _ = self._project(self.foam_r, w, h)

        f_cuts, f_travels = get_trajectory_segments(self.foam_l[:, 1:3], jump_thresh=25.0)

        # 線織面 (Ruled Surface 熱線補間ライン)
        if self.show_ruled_lines and len(s_fl) > 0 and len(s_fr) > 0:
            step = max(1, len(s_fl) // 90)
            pen_rule = QPen(QColor(56, 189, 248, 80), 1.0)
            painter.setPen(pen_rule)
            for i in range(0, min(len(s_fl), len(s_fr)), step):
                # 移動/戻りパス区間内のステップは線織面の描画をスキップ
                if any(s <= i < e for s, e in f_travels):
                    continue
                painter.drawLine(QPointF(s_fl[i, 0], s_fl[i, 1]), QPointF(s_fr[i, 0], s_fr[i, 1]))

        # マシン軌道 (左右タワー & 熱線延長ライン)
        if self.show_machine_path and self.mach_l is not None and self.mach_r is not None:
            s_ml, _ = self._project(self.mach_l, w, h)
            s_mr, _ = self._project(self.mach_r, w, h)
            m_cuts, m_travels = get_trajectory_segments(self.mach_l[:, 1:3], jump_thresh=25.0)

            # タワー間を結ぶ熱線補間ライン
            if self.show_ruled_lines and len(s_ml) > 0 and len(s_mr) > 0:
                step_m = max(1, len(s_ml) // 70)
                pen_m_wire = QPen(QColor(148, 163, 184, 30), 0.8)
                painter.setPen(pen_m_wire)
                for i in range(0, min(len(s_ml), len(s_mr)), step_m):
                    if any(s <= i < e for s, e in m_travels):
                        continue
                    painter.drawLine(QPointF(s_ml[i, 0], s_ml[i, 1]), QPointF(s_mr[i, 0], s_mr[i, 1]))

            # タワー軌道描画関数
            def draw_poly_lines(screen_pts, cuts, travels, pen_cut):
                if len(screen_pts) == 0:
                    return
                # 切削セグメント
                painter.setPen(pen_cut)
                for s, e in cuts:
                    path = QPainterPath()
                    path.moveTo(float(screen_pts[s, 0]), float(screen_pts[s, 1]))
                    for pt in screen_pts[s+1:e]:
                        path.lineTo(float(pt[0]), float(pt[1]))
                    painter.drawPath(path)
                # 移動セグメント (オレンジ破線)
                pen_tr = QPen(QColor(249, 115, 22, 200), 1.5, Qt.DashLine)
                painter.setPen(pen_tr)
                for s, e in travels:
                    path = QPainterPath()
                    path.moveTo(float(screen_pts[s, 0]), float(screen_pts[s, 1]))
                    for pt in screen_pts[s+1:e]:
                        path.lineTo(float(pt[0]), float(pt[1]))
                    painter.drawPath(path)

            draw_poly_lines(s_ml, m_cuts, m_travels, QPen(QColor(56, 189, 248, 170), 1.5, Qt.DashLine))
            draw_poly_lines(s_mr, m_cuts, m_travels, QPen(QColor(245, 158, 11, 170), 1.5, Qt.DashLine))

            # マシン開始点
            if len(s_ml) > 0 and len(s_mr) > 0:
                painter.setBrush(QBrush(QColor(245, 158, 11)))
                painter.setPen(QPen(QColor(255, 255, 255, 180), 1.2))
                painter.drawEllipse(QPointF(s_ml[0, 0], s_ml[0, 1]), 3.5, 3.5)
                painter.drawEllipse(QPointF(s_mr[0, 0], s_mr[0, 1]), 3.5, 3.5)

        # 4. フォーム切削輪郭 (実線ハイライト & 移動部オレンジ破線)
        def draw_solid_profile(screen_pts, cuts, travels, color):
            if len(screen_pts) == 0:
                return
            pen_cut = QPen(color, 2.2, Qt.SolidLine)
            pen_cut.setJoinStyle(Qt.RoundJoin)
            painter.setPen(pen_cut)
            for s, e in cuts:
                path = QPainterPath()
                path.moveTo(float(screen_pts[s, 0]), float(screen_pts[s, 1]))
                for pt in screen_pts[s+1:e]:
                    path.lineTo(float(pt[0]), float(pt[1]))
                painter.drawPath(path)

            pen_tr = QPen(QColor(249, 115, 22, 220), 1.8, Qt.DashLine)
            painter.setPen(pen_tr)
            for s, e in travels:
                path = QPainterPath()
                path.moveTo(float(screen_pts[s, 0]), float(screen_pts[s, 1]))
                for pt in screen_pts[s+1:e]:
                    path.lineTo(float(pt[0]), float(pt[1]))
                painter.drawPath(path)

        draw_solid_profile(s_fl, f_cuts, f_travels, QColor(56, 189, 248))  # 左フォーム: エレクトリックシアン
        draw_solid_profile(s_fr, f_cuts, f_travels, QColor(34, 197, 94))   # 右フォーム: ネオングリーン

        # 5. 切削開始点 (赤丸バッジ) & 終了点 (赤四角バッジ)
        if len(s_fl) > 0 and len(s_fr) > 0:
            painter.setBrush(QBrush(QColor(239, 68, 68)))
            painter.setPen(QPen(QColor(255, 255, 255), 1.8))
            painter.drawEllipse(QPointF(s_fl[0, 0], s_fl[0, 1]), 5.0, 5.0)
            painter.drawEllipse(QPointF(s_fr[0, 0], s_fr[0, 1]), 5.0, 5.0)
            painter.drawRect(QRectF(s_fl[-1, 0] - 4.0, s_fl[-1, 1] - 4.0, 8.0, 8.0))
            painter.drawRect(QRectF(s_fr[-1, 0] - 4.0, s_fr[-1, 1] - 4.0, 8.0, 8.0))

        # 6. 左下 3D 座標軸インジケーター (XYZ Triad)
        triad_cx, triad_cy = 65.0, h - 65.0
        triad_len = 38.0
        theta = np.radians(self.azim)
        phi = np.radians(self.elev)
        cam_dir = np.array([
            np.cos(phi) * np.sin(theta),
            -np.cos(phi) * np.cos(theta),
            np.sin(phi)
        ])
        w_cam = -cam_dir / np.linalg.norm(cam_dir)
        up_world = np.array([0.0, 0.0, 1.0])
        if abs(np.dot(w_cam, up_world)) > 0.999:
            up_world = np.array([0.0, 1.0, 0.0])
        u_cam = np.cross(w_cam, up_world)
        u_cam /= np.linalg.norm(u_cam)
        v_cam = np.cross(u_cam, w_cam)

        axes_world = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])
        colors = [QColor(239, 68, 68), QColor(34, 197, 94), QColor(56, 189, 248)]
        labels = ['X (Wire)', 'Y (Chord)', 'Z (Up)']

        for ax, col, lbl in zip(axes_world, colors, labels):
            x2d = triad_cx + triad_len * np.dot(ax, u_cam)
            y2d = triad_cy - triad_len * np.dot(ax, v_cam)
            painter.setPen(QPen(col, 2.0))
            painter.drawLine(QPointF(triad_cx, triad_cy), QPointF(x2d, y2d))
            painter.setFont(QFont('Monospace', 8, QFont.Bold))
            painter.drawText(QPointF(x2d + 3, y2d + 3), lbl)

        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(QColor(255, 255, 255, 220)))
        painter.drawEllipse(QPointF(triad_cx, triad_cy), 2.5, 2.5)

        # 7. 左上 凡例 & スペック表示 (HUD Card)
        card_w, card_h = 240, 72
        painter.setBrush(QBrush(QColor(15, 23, 42, 210)))
        painter.setPen(QPen(QColor(51, 65, 85, 180), 1.0))
        painter.drawRoundedRect(QRectF(12, 12, card_w, card_h), 6, 6)

        painter.setFont(QFont('Sans-serif', 9))
        # Left Profile
        painter.setBrush(QBrush(QColor(56, 189, 248)))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QPointF(24, 28), 4, 4)
        painter.setPen(QColor(226, 232, 240))
        painter.drawText(36, 32, "Left Foam Cut")

        # Right Profile
        painter.setBrush(QBrush(QColor(34, 197, 94)))
        painter.drawEllipse(QPointF(130, 28), 4, 4)
        painter.setPen(QColor(226, 232, 240))
        painter.drawText(142, 32, "Right Foam Cut")

        # Dimensions
        painter.setPen(QColor(148, 163, 184))
        painter.setFont(QFont('Sans-serif', 8))
        painter.drawText(24, 52, f"Block Width: {self.block_w:.0f} mm")
        painter.drawText(130, 52, f"Wire Dist: {self.wire_dist:.0f} mm")
        painter.drawText(24, 69, "Hotwire Ruled Surface Preview")

        # 8. 右下 操作ヒント & カメラステータス
        zoom_pct = int((self.target_dist / max(1.0, self.dist)) * 100)
        hud_info = f"Azim: {self.azim:.0f}° | Elev: {self.elev:.0f}° | Zoom: {zoom_pct}%"
        painter.setFont(QFont('Monospace', 8))
        painter.setPen(QColor(148, 163, 184))
        painter.drawText(QRectF(w - 280, h - 35, 268, 16), Qt.AlignRight, hud_info)
        painter.setFont(QFont('Sans-serif', 8))
        painter.drawText(QRectF(w - 390, h - 20, 378, 16), Qt.AlignRight, "左ドラッグ: 回転 | 中ボタンドラッグ: 移動 | ホイール: ズーム")


class PySideFoamCutterWindow(QMainWindow):
    """PySide6版 フォームカッターCAMウィンドウ"""

    def __init__(self, root_file=None, tip_file=None, block_width=None, wing_type=None,
                 target_type="Plank", target_thickness=0.0, cut_kerf=1.5, wire_dist=1000.0,
                 offset_x=0.0, offset_y=0.0, entry_x=0.0, entry_y=0.0, feedrate=100.0,
                 custom_plank_path=None, simplify_te=None, center_file=None,
                 orig_root_file=None, orig_tip_file=None,
                 cleanup_dir=None, cleanup_files=None, parent=None,
                 start_move_cmd="G0", start_feedrate=None, s_value=1000.0, **kwargs):
        super().__init__(parent)
        self.setWindowTitle("WingGenerator - 4-Axis Foam Cutter CAM (PySide6 CAD)")
        self.setWindowIcon(get_app_icon())
        self.resize(1360, 890)
        self.setMinimumSize(1100, 750)

        self.engine = FoamCutterEngine()
        self._cleanup_dir = cleanup_dir
        self._cleanup_files = list(cleanup_files or [])
        self._cleaned_up = False
        atexit.register(self._cleanup_temp_files)

        self.target_type = target_type
        self.target_thickness = target_thickness
        self.center_profile_path = center_file
        self.orig_root_profile_path = orig_root_file if orig_root_file else root_file
        self.orig_tip_profile_path = orig_tip_file if orig_tip_file else tip_file

        # 軌道データ保持用
        self.trajectory_xy = None
        self.trajectory_az = None
        self.foam_xy = None
        self.foam_az = None

        # ビュー状態
        self.view_axis = "LEFT"  # "LEFT" or "RIGHT"

        # QGraphicsItem 参照
        self.lead_in_line = None
        self.lead_out_line = None
        self.entry_handle = None
        self.entry_move_line = None

        # 初期値
        self.init_root_file = root_file if root_file else ""
        self.init_tip_file = tip_file if tip_file else ""
        self.init_block_width = block_width if block_width else 910.0
        self.init_wing_type = wing_type if wing_type else "Right"
        self.init_cut_kerf = cut_kerf
        self.init_wire_dist = wire_dist
        self.init_offset_x = offset_x
        self.init_offset_y = offset_y
        self.init_entry_x = entry_x
        self.init_entry_y = entry_y
        self.init_feedrate = feedrate
        self.init_custom_plank = custom_plank_path
        self.init_simplify_te = simplify_te
        self.init_start_move_cmd = "G1" if str(start_move_cmd).upper().strip().startswith("G1") else "G0"
        self.init_start_feedrate = float(start_feedrate) if start_feedrate is not None else float(feedrate)
        raw_s = kwargs.get('s_value', kwargs.get('s_val', s_value))
        self.init_s_val = float(raw_s) if raw_s is not None else 1000.0

        self._setup_ui()

        # 初期ファイルが存在する場合は自動プレビュー
        if self.txt_root.text() and self.txt_tip.text():
            self.update_preview()

    def _setup_ui(self):
        apply_app_theme(widget=self)
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QHBoxLayout(central_widget)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(10)

        # デバウンス用タイマー (連続スピンボックス入力時のCPU負荷軽減)
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(120)  # 120ms
        self._preview_timer.timeout.connect(self.update_preview)

        splitter = QSplitter(Qt.Horizontal)
        main_layout.addWidget(splitter)

        # ==========================================
        # 左パネル: 設定 & Gコード出力
        # ==========================================
        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(8)

        # スクロールエリア
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.StyledPanel)
        scroll_content = QWidget()
        scroll_layout = QVBoxLayout(scroll_content)
        scroll_layout.setSpacing(10)

        # --- ヘッダーバッジ ---
        header_frame = QFrame()
        header_frame.setFrameShape(QFrame.StyledPanel)
        set_widget_role(header_frame, "banner_blue" if self.target_type == "Plank" else "banner_amber")
        hf_layout = QVBoxLayout(header_frame)
        hf_layout.setContentsMargins(8, 4, 8, 4)

        header_text = f"切り出し対象: {self.target_type}"
        if self.target_thickness > 0:
            header_text += f" (厚さ: {self.target_thickness:.1f} mm)"
        lbl_target = QLabel(header_text)
        set_widget_role(lbl_target, "title")
        lbl_target.setStyleSheet("font-weight: bold; font-size: 13px;")
        hf_layout.addWidget(lbl_target)
        scroll_layout.addWidget(header_frame)

        # --- 断面プロファイル (Profiles) ---
        gb_profiles = QGroupBox("断面プロファイル (DXF Profiles)")
        fl_prof = QFormLayout(gb_profiles)

        h_root = QHBoxLayout()
        self.txt_root = QLineEdit(self.init_root_file)
        self.txt_root.setPlaceholderText("Root DXFファイルパス...")
        btn_browse_root = QPushButton("参照")
        btn_browse_root.clicked.connect(lambda: self._browse_dxf(self.txt_root))
        h_root.addWidget(self.txt_root)
        h_root.addWidget(btn_browse_root)
        fl_prof.addRow("Root [.dxf]:", h_root)

        h_tip = QHBoxLayout()
        self.txt_tip = QLineEdit(self.init_tip_file)
        self.txt_tip.setPlaceholderText("Tip DXFファイルパス...")
        btn_browse_tip = QPushButton("参照")
        btn_browse_tip.clicked.connect(lambda: self._browse_dxf(self.txt_tip))
        h_tip.addWidget(self.txt_tip)
        h_tip.addWidget(btn_browse_tip)
        fl_prof.addRow("Tip [.dxf]:", h_tip)

        scroll_layout.addWidget(gb_profiles)

        # --- マシン & 切削設定 ---
        gb_mach = QGroupBox("マシン & 切削設定 (Machine & Cut Settings)")
        fl_mach = QFormLayout(gb_mach)

        self.sb_kerf = QDoubleSpinBox()
        self.sb_kerf.setRange(-10.0, 10.0)
        self.sb_kerf.setDecimals(2)
        self.sb_kerf.setSingleStep(0.1)
        self.sb_kerf.setValue(self.init_cut_kerf)
        self.sb_kerf.valueChanged.connect(self.schedule_preview_update)
        fl_mach.addRow("Kerf / 溶け幅 (mm):", self.sb_kerf)

        self.sb_wire_dist = QDoubleSpinBox()
        self.sb_wire_dist.setRange(100.0, 5000.0)
        self.sb_wire_dist.setDecimals(1)
        self.sb_wire_dist.setSingleStep(50.0)
        self.sb_wire_dist.setValue(self.init_wire_dist)
        self.sb_wire_dist.valueChanged.connect(self.schedule_preview_update)
        fl_mach.addRow("電熱線タワー距離 (mm):", self.sb_wire_dist)

        self.sb_block_w = QDoubleSpinBox()
        self.sb_block_w.setRange(10.0, 5000.0)
        self.sb_block_w.setDecimals(1)
        self.sb_block_w.setSingleStep(50.0)
        self.sb_block_w.setValue(self.init_block_width)
        self.sb_block_w.valueChanged.connect(self.schedule_preview_update)
        fl_mach.addRow("材料ブロック幅 (mm):", self.sb_block_w)

        self.sb_feed = QDoubleSpinBox()
        self.sb_feed.setRange(1.0, 5000.0)
        self.sb_feed.setDecimals(0)
        self.sb_feed.setSingleStep(10.0)
        self.sb_feed.setValue(self.init_feedrate)
        fl_mach.addRow("送り速度 F (mm/min):", self.sb_feed)

        # オフセット (X, Y)
        h_off = QHBoxLayout()
        self.sb_ox = QDoubleSpinBox()
        self.sb_ox.setRange(-2000.0, 2000.0)
        self.sb_ox.setDecimals(1)
        self.sb_ox.setValue(self.init_offset_x)
        self.sb_ox.valueChanged.connect(self.schedule_preview_update)

        self.sb_oy = QDoubleSpinBox()
        self.sb_oy.setRange(-2000.0, 2000.0)
        self.sb_oy.setDecimals(1)
        self.sb_oy.setValue(self.init_offset_y)
        self.sb_oy.valueChanged.connect(self.schedule_preview_update)

        h_off.addWidget(QLabel("X:"))
        h_off.addWidget(self.sb_ox)
        h_off.addWidget(QLabel("Y:"))
        h_off.addWidget(self.sb_oy)
        fl_mach.addRow("オフセット (X, Y):", h_off)

        # エントリー点 (X, Y)
        h_entry = QHBoxLayout()
        self.sb_ex = QDoubleSpinBox()
        self.sb_ex.setRange(-2000.0, 2000.0)
        self.sb_ex.setDecimals(1)
        self.sb_ex.setValue(self.init_entry_x)
        self.sb_ex.valueChanged.connect(self._on_entry_spinbox_changed)

        self.sb_ey = QDoubleSpinBox()
        self.sb_ey.setRange(-2000.0, 2000.0)
        self.sb_ey.setDecimals(1)
        self.sb_ey.setValue(self.init_entry_y)
        self.sb_ey.valueChanged.connect(self._on_entry_spinbox_changed)

        h_entry.addWidget(QLabel("X:"))
        h_entry.addWidget(self.sb_ex)
        h_entry.addWidget(QLabel("Y:"))
        h_entry.addWidget(self.sb_ey)
        fl_mach.addRow("エントリー点 (X, Y):", h_entry)

        # 始点シフトスライダー
        h_shift = QHBoxLayout()
        self.slider_shift = QSlider(Qt.Horizontal)
        self.slider_shift.setRange(0, 100)
        self.slider_shift.setValue(0)
        self.lbl_shift_val = QLabel("0%")
        self.lbl_shift_val.setFixedWidth(36)
        self.slider_shift.valueChanged.connect(self._on_slider_shift_changed)
        h_shift.addWidget(self.slider_shift)
        h_shift.addWidget(self.lbl_shift_val)
        fl_mach.addRow("切削開始位置:", h_shift)

        # リバース
        self.chk_reverse = QCheckBox("切削方向反転 (Reverse Direction)")
        self.chk_reverse.toggled.connect(self.schedule_preview_update)
        fl_mach.addRow("", self.chk_reverse)

        # 回転角度 & 最適化
        h_rot = QHBoxLayout()
        self.sb_rot = QDoubleSpinBox()
        self.sb_rot.setRange(-180.0, 180.0)
        self.sb_rot.setDecimals(1)
        self.sb_rot.setSingleStep(0.5)
        self.sb_rot.setValue(0.0)
        self.sb_rot.valueChanged.connect(self.schedule_preview_update)
        btn_opt_rot = QPushButton("自動最適化")
        btn_opt_rot.clicked.connect(self.optimize_rotation)
        h_rot.addWidget(self.sb_rot)
        h_rot.addWidget(btn_opt_rot)
        fl_mach.addRow("回転角度 (deg):", h_rot)

        # スムージング
        self.chk_smooth = QCheckBox("カーブスムージング (Smooth Curves)")
        self.chk_smooth.toggled.connect(self.schedule_preview_update)
        fl_mach.addRow("", self.chk_smooth)

        # プランク専用パス & 後縁材簡略化
        is_te = (self.target_type == "TE Part")
        is_plank = (self.target_type == "Plank")

        self.chk_custom_plank = QCheckBox("Custom Plank Path / プランク専用パス")
        init_custom = False if is_te else (True if self.init_custom_plank is None else self.init_custom_plank)
        self.chk_custom_plank.setChecked(init_custom)
        if is_te:
            self.chk_custom_plank.setEnabled(False)
        self.chk_custom_plank.toggled.connect(self.schedule_preview_update)
        fl_mach.addRow("", self.chk_custom_plank)

        self.chk_simplify_te = QCheckBox("Simplify TE (2-DOF) / 後縁材簡略化")
        init_sim = (True if self.init_simplify_te is None else bool(self.init_simplify_te)) if is_te else False
        self.chk_simplify_te.setChecked(init_sim)
        if is_plank:
            self.chk_simplify_te.setEnabled(False)
        self.chk_simplify_te.toggled.connect(self._on_simplify_te_toggled)
        fl_mach.addRow("", self.chk_simplify_te)

        scroll_layout.addWidget(gb_mach)

        # --- Gコード出力設定 ---
        gb_gcode = QGroupBox("Gコード出力設定 (G-Code Output Config)")
        fl_gc = QFormLayout(gb_gcode)

        # 軸名
        h_axes = QHBoxLayout()
        self.txt_ax_lh = QLineEdit("X"); self.txt_ax_lh.setFixedWidth(28)
        self.txt_ax_lv = QLineEdit("Y"); self.txt_ax_lv.setFixedWidth(28)
        self.txt_ax_rh = QLineEdit("A"); self.txt_ax_rh.setFixedWidth(28)
        self.txt_ax_rv = QLineEdit("Z"); self.txt_ax_rv.setFixedWidth(28)
        for w in [self.txt_ax_lh, self.txt_ax_lv, self.txt_ax_rh, self.txt_ax_rv]:
            w.textChanged.connect(self.draw_plot)

        h_axes.addWidget(QLabel("Lh:")); h_axes.addWidget(self.txt_ax_lh)
        h_axes.addWidget(QLabel("Lv:")); h_axes.addWidget(self.txt_ax_lv)
        h_axes.addWidget(QLabel("Rh:")); h_axes.addWidget(self.txt_ax_rh)
        h_axes.addWidget(QLabel("Rv:")); h_axes.addWidget(self.txt_ax_rv)
        fl_gc.addRow("マシン軸名:", h_axes)

        # 熱線スピンドル
        h_spindle = QHBoxLayout()
        self.cb_spindle = QComboBox()
        self.cb_spindle.addItems(["M3", "M4 (Dynamic/Laser)"])
        self.sb_s_val = QDoubleSpinBox()
        self.sb_s_val.setRange(0.0, 100000.0)
        self.sb_s_val.setDecimals(1)
        self.sb_s_val.setSingleStep(50.0)
        self.sb_s_val.setValue(self.init_s_val)
        h_spindle.addWidget(self.cb_spindle)
        h_spindle.addWidget(QLabel("S:"))
        h_spindle.addWidget(self.sb_s_val)
        fl_gc.addRow("熱線出力 (Spindle):", h_spindle)

        # 開始位置移動 (G0 / G1)
        h_start_move = QHBoxLayout()
        self.rb_start_g0 = QRadioButton("G0 (早送り)")
        self.rb_start_g1 = QRadioButton("G1 (直線補間)")
        self.bg_start_move = QButtonGroup(self)
        self.bg_start_move.addButton(self.rb_start_g0)
        self.bg_start_move.addButton(self.rb_start_g1)

        if self.init_start_move_cmd == "G1":
            self.rb_start_g1.setChecked(True)
        else:
            self.rb_start_g0.setChecked(True)

        self.sb_start_feed = QDoubleSpinBox()
        self.sb_start_feed.setRange(1.0, 5000.0)
        self.sb_start_feed.setDecimals(0)
        self.sb_start_feed.setSingleStep(10.0)
        self.sb_start_feed.setValue(self.init_start_feedrate)
        self.sb_start_feed.setEnabled(self.rb_start_g1.isChecked())
        self.rb_start_g1.toggled.connect(self._on_start_move_cmd_toggled)

        h_start_move.addWidget(self.rb_start_g0)
        h_start_move.addWidget(self.rb_start_g1)
        h_start_move.addWidget(QLabel("F:"))
        h_start_move.addWidget(self.sb_start_feed)
        fl_gc.addRow("開始位置移動:", h_start_move)

        # 翼種別 (Right / Left)
        h_wing = QHBoxLayout()
        self.rb_right = QRadioButton("Right (右翼)")
        self.rb_left = QRadioButton("Left (左翼)")
        self.bg_wing = QButtonGroup(self)
        self.bg_wing.addButton(self.rb_right)
        self.bg_wing.addButton(self.rb_left)
        if self.init_wing_type == "Left":
            self.rb_left.setChecked(True)
        else:
            self.rb_right.setChecked(True)
        self.rb_right.toggled.connect(self.schedule_preview_update)
        h_wing.addWidget(self.rb_right)
        h_wing.addWidget(self.rb_left)
        fl_gc.addRow("翼種別:", h_wing)

        scroll_layout.addWidget(gb_gcode)

        scroll_layout.addStretch()
        scroll.setWidget(scroll_content)
        left_layout.addWidget(scroll)

        # アクションボタン
        btn_refresh = QPushButton("2D プレビュー更新")
        btn_refresh.setFixedHeight(34)
        btn_refresh.clicked.connect(self.update_preview)
        left_layout.addWidget(btn_refresh)

        btn_gcode = QPushButton("Gコードを生成・保存 (Generate G-Code)")
        btn_gcode.setFixedHeight(40)
        set_button_cta(btn_gcode, "blue")
        btn_gcode.setStyleSheet("font-size: 14px;")
        btn_gcode.clicked.connect(self.generate_gcode)
        left_layout.addWidget(btn_gcode)

        left_widget.setMinimumWidth(380)
        left_widget.setMaximumWidth(460)
        splitter.addWidget(left_widget)

        # ==========================================
        # 右パネル: 2D & 3D プレビュー
        # ==========================================
        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(6)

        # 上部コントロールバー (タワー選択・ズーム・操作案内)
        top_bar = QHBoxLayout()
        top_bar.addWidget(QLabel("表示タワー:"))

        self.rb_tower_left = QRadioButton("左タワー (XY)")
        self.rb_tower_right = QRadioButton("右タワー (AZ)")
        self.bg_tower = QButtonGroup(self)
        self.bg_tower.addButton(self.rb_tower_left)
        self.bg_tower.addButton(self.rb_tower_right)
        self.rb_tower_left.setChecked(True)
        self.rb_tower_left.toggled.connect(self._on_tower_changed)
        top_bar.addWidget(self.rb_tower_left)
        top_bar.addWidget(self.rb_tower_right)

        top_bar.addSpacing(15)
        top_bar.addWidget(QLabel("| ズーム:"))

        btn_zin = QPushButton("＋")
        btn_zin.setProperty("compact", "true")
        btn_zin.setFixedWidth(30)
        btn_zin.setToolTip("ズームイン")
        btn_zin.clicked.connect(self.zoom_in)

        btn_zout = QPushButton("－")
        btn_zout.setProperty("compact", "true")
        btn_zout.setFixedWidth(30)
        btn_zout.setToolTip("ズームアウト")
        btn_zout.clicked.connect(self.zoom_out)

        btn_zfit = QPushButton("全体表示")
        btn_zfit.setProperty("compact", "true")
        btn_zfit.setFixedWidth(75)
        btn_zfit.setToolTip("全体が収まるように自動調整 (ダブルクリックでも可)")
        btn_zfit.clicked.connect(self.fit_view)

        btn_zrst = QPushButton("リセット")
        btn_zrst.setProperty("compact", "true")
        btn_zrst.setFixedWidth(65)
        btn_zrst.setToolTip("初期ズームと位置にリセット")
        btn_zrst.clicked.connect(self.reset_view)

        top_bar.addWidget(btn_zin)
        top_bar.addWidget(btn_zout)
        top_bar.addWidget(btn_zfit)
        top_bar.addWidget(btn_zrst)

        lbl_hint = QLabel("【操作】ホイール: ズーム / 右・中ボタンドラッグ: パン / ダブルクリック: 全体表示 / 緑Xドラッグ: Entry移動")
        set_widget_role(lbl_hint, "muted")
        top_bar.addWidget(lbl_hint)
        top_bar.addStretch()

        btn_theme = create_theme_toggle_button(self, compact=True)
        btn_theme.setProperty("compact", "true")
        top_bar.addWidget(btn_theme)

        right_layout.addLayout(top_bar)

        # タブウィジェット (2D & 3D)
        self.view_tabs = QTabWidget()

        # タブ1: 2D CAD ベクタービューポート (QGraphicsView)
        tab_2d = QWidget()
        layout_2d = QVBoxLayout(tab_2d)
        layout_2d.setContentsMargins(0, 0, 0, 0)

        self.cad_view = FoamCADGraphicsView(self)
        layout_2d.addWidget(self.cad_view)

        self.view_tabs.addTab(tab_2d, "2D 軌道プレビュー (2D Trajectory CAD)")

        # タブ2: 3D 線織面プレビュー (Ruled Surface)
        tab_3d = QWidget()
        layout_3d = QVBoxLayout(tab_3d)
        layout_3d.setContentsMargins(0, 0, 0, 0)
        layout_3d.setSpacing(4)

        self.cad_3d_view = FoamCAD3DWidget(self)
        t3d_bar = self._create_3d_toolbar(self.cad_3d_view, is_popup=False)
        layout_3d.addLayout(t3d_bar)
        layout_3d.addWidget(self.cad_3d_view)

        self.view_tabs.addTab(tab_3d, "3D 線織面プレビュー (3D Ruled Surface)")
        self.view_tabs.currentChanged.connect(self._on_tab_changed)

        right_layout.addWidget(self.view_tabs)
        splitter.addWidget(right_widget)

        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 7)

    # ==========================================
    # コールバック & イベントハンドラ
    # ==========================================
    def schedule_preview_update(self):
        """連続入力による負荷を抑えるデバウンス更新"""
        self._preview_timer.start(120)

    def _browse_dxf(self, line_edit: QLineEdit):
        path, _ = QFileDialog.getOpenFileName(self, "DXFファイルを選択", "", "DXF Files (*.dxf)")
        if path:
            line_edit.setText(path)
            basename = os.path.basename(path)
            if "TEPart" in basename:
                self.target_type = "TE Part"
                self.chk_custom_plank.setChecked(False)
                self.chk_custom_plank.setEnabled(False)
                self.chk_simplify_te.setEnabled(True)
            elif "Plank" in basename:
                self.target_type = "Plank"
                self.chk_simplify_te.setChecked(False)
                self.chk_simplify_te.setEnabled(False)
                self.chk_custom_plank.setEnabled(True)
            self.update_preview()

    def _on_slider_shift_changed(self, val: int):
        self.lbl_shift_val.setText(f"{val}%")
        self.update_preview()

    def _on_simplify_te_toggled(self, checked: bool):
        if checked:
            self.chk_custom_plank.setChecked(False)
            if getattr(self, 'center_profile_path', None) and os.path.exists(self.center_profile_path):
                self.txt_root.setText(self.center_profile_path)
                self.txt_tip.setText(self.center_profile_path)
        else:
            if getattr(self, 'orig_root_profile_path', None) and self.orig_root_profile_path:
                self.txt_root.setText(self.orig_root_profile_path)
            if getattr(self, 'orig_tip_profile_path', None) and self.orig_tip_profile_path:
                self.txt_tip.setText(self.orig_tip_profile_path)
        self.update_preview()

    def _on_tower_changed(self):
        self.view_axis = "LEFT" if self.rb_tower_left.isChecked() else "RIGHT"
        self.draw_plot()

    def _on_tab_changed(self, idx: int):
        if idx == 1:
            self.draw_3d_plot()

    def _on_entry_handle_moved(self, x: float, y: float):
        """緑Xハンドルをドラッグした時の超高速コールバック (O(1) 更新)"""
        self.sb_ex.blockSignals(True)
        self.sb_ey.blockSignals(True)
        self.sb_ex.setValue(round(x, 1))
        self.sb_ey.setValue(round(y, 1))
        self.sb_ex.blockSignals(False)
        self.sb_ey.blockSignals(False)

        # アプローチ線および退出線の端点を更新
        traj = self.trajectory_xy if self.view_axis == "LEFT" else self.trajectory_az
        if traj is not None and len(traj) > 0:
            if self.lead_in_line is not None:
                self.lead_in_line.setLine(x, y, float(traj[0, 0]), float(traj[0, 1]))
            if self.lead_out_line is not None:
                self.lead_out_line.setLine(float(traj[-1, 0]), float(traj[-1, 1]), x, y)
        if getattr(self, 'entry_move_line', None) is not None:
            self.entry_move_line.setLine(0.0, 0.0, x, y)
            self.entry_move_line.setVisible(abs(x) > 1e-3 or abs(y) > 1e-3)
        self.cad_view.viewport().update()

    def _on_entry_spinbox_changed(self):
        """スピンボックスからエントリー座標を変更した時の更新"""
        ex = self.sb_ex.value()
        ey = self.sb_ey.value()
        if self.entry_handle is not None:
            self.entry_handle.setPos(ex, ey)
        traj = self.trajectory_xy if self.view_axis == "LEFT" else self.trajectory_az
        if traj is not None and len(traj) > 0:
            if self.lead_in_line is not None:
                self.lead_in_line.setLine(ex, ey, float(traj[0, 0]), float(traj[0, 1]))
            if self.lead_out_line is not None:
                self.lead_out_line.setLine(float(traj[-1, 0]), float(traj[-1, 1]), ex, ey)
        if getattr(self, 'entry_move_line', None) is not None:
            self.entry_move_line.setLine(0.0, 0.0, ex, ey)
            self.entry_move_line.setVisible(abs(ex) > 1e-3 or abs(ey) > 1e-3)
        self.cad_view.viewport().update()

    def _on_start_move_cmd_toggled(self, checked: bool):
        """開始位置移動 (G0/G1) 切り替え時の更新"""
        self.sb_start_feed.setEnabled(checked)
        if getattr(self, 'entry_move_line', None) is not None:
            if checked:
                pen_move = QPen(QColor(52, 211, 153), 1.4, Qt.DashLine)  # Emerald green (G1 feed)
            else:
                pen_move = QPen(QColor(56, 189, 248), 1.3, Qt.DotLine)   # Sky blue (G0 rapid)
            pen_move.setCosmetic(True)
            self.entry_move_line.setPen(pen_move)
        if hasattr(self, 'cad_view') and hasattr(self.cad_view, 'lbl_legend_entry_move'):
            if checked:
                self.cad_view.lbl_legend_entry_move.setText("┄ 開始移動 (G1 送り)")
                self.cad_view.lbl_legend_entry_move.setStyleSheet("color: #34d399;")
            else:
                self.cad_view.lbl_legend_entry_move.setText("┄ 開始移動 (G0 早送り)")
                self.cad_view.lbl_legend_entry_move.setStyleSheet("color: #38bdf8;")
        self.cad_view.viewport().update()

    def optimize_rotation(self):
        root_path = self.txt_root.text().strip()
        tip_path = self.txt_tip.text().strip()
        wing_type = "Right" if self.rb_right.isChecked() else "Left"
        f1, f2 = (tip_path, root_path) if wing_type == "Right" else (root_path, tip_path)

        if not os.path.exists(f1) or not os.path.exists(f2):
            QMessageBox.warning(self, "警告", "最適化を実行するにはRootとTipの有効なDXFファイルを指定してください。")
            return
        try:
            ox = self.sb_ox.value()
            oy = self.sb_oy.value()
            opt_angle = self.engine.find_optimal_rotation(f1, f2, ox, oy)
            self.sb_rot.setValue(round(opt_angle, 1))
            self.update_preview()
        except Exception as e:
            QMessageBox.critical(self, "最適化エラー", f"最適化中にエラーが発生しました:\n{e}")

    # ==========================================
    # 軌道計算 & 描画
    # ==========================================
    def update_preview(self):
        root_path = self.txt_root.text().strip()
        tip_path = self.txt_tip.text().strip()
        if not root_path or not tip_path:
            return

        wing_type = "Right" if self.rb_right.isChecked() else "Left"
        f1, f2 = (tip_path, root_path) if wing_type == "Right" else (root_path, tip_path)
        if self.chk_simplify_te.isChecked():
            f2 = f1

        try:
            self.trajectory_xy, self.trajectory_az, self.foam_xy, self.foam_az = self.engine.compute_trajectory(
                f1, f2,
                kerf=self.sb_kerf.value(),
                wire_l=self.sb_wire_dist.value(),
                block_w=self.sb_block_w.value(),
                ox=self.sb_ox.value(),
                oy=self.sb_oy.value(),
                shift_pct=self.slider_shift.value(),
                auto_center=False,
                reverse_path=self.chk_reverse.isChecked(),
                smooth_curves=self.chk_smooth.isChecked(),
                rotation_angle=self.sb_rot.value(),
                custom_plank_path=self.chk_custom_plank.isChecked()
            )
            self.draw_plot()
            if self.view_tabs.currentIndex() == 1:
                self.draw_3d_plot()
        except Exception as e:
            import traceback
            traceback.print_exc()

    def draw_plot(self):
        """2D CAD ビューポートに軌道とプロファイルを高速描画"""
        if self.trajectory_xy is None or self.trajectory_az is None:
            return

        ex, ey = self.sb_ex.value(), self.sb_ey.value()
        ax_lh = self.txt_ax_lh.text().upper().strip()
        ax_lv = self.txt_ax_lv.text().upper().strip()
        ax_rh = self.txt_ax_rh.text().upper().strip()
        ax_rv = self.txt_ax_rv.text().upper().strip()

        is_simplified = self.chk_simplify_te.isChecked()
        is_custom_plank = self.chk_custom_plank.isChecked()

        if self.view_axis == "LEFT":
            machine_traj, foam_traj = self.trajectory_xy, self.foam_xy
            traj_color = QColor(34, 197, 94)    # ネオングリーン
            foam_color = QColor(56, 189, 248)   # エレクトリックシアン
            self.cad_view.set_legend_info("Left Tower", ax_lh, ax_lv, is_simplified, is_custom_plank, "#22c55e", "#38bdf8")
        else:
            machine_traj, foam_traj = self.trajectory_az, self.foam_az
            traj_color = QColor(245, 158, 11)   # アンバーゴールド
            foam_color = QColor(236, 72, 153)   # ネオンマゼンタ
            self.cad_view.set_legend_info("Right Tower", ax_rh, ax_rv, is_simplified, is_custom_plank, "#f59e0b", "#ec4899")

        # シーンアイテムを再構築
        scene = self.cad_view.cad_scene
        scene.clear()
        self.lead_in_line = None
        self.lead_out_line = None
        self.entry_handle = None

        m_cuts, m_travels = get_trajectory_segments(machine_traj, jump_thresh=25.0)
        f_cuts, f_travels = get_trajectory_segments(foam_traj, jump_thresh=25.0)

        # 1. フォーム切削形状 (切削部: 破線, 移動部: オレンジ破線)
        pen_foam = QPen(foam_color, 1.5, Qt.DashLine)
        pen_foam.setCosmetic(True)
        for s, e in f_cuts:
            path_f = _numpy_to_painter_path(foam_traj[s:e])
            f_item = QGraphicsPathItem(path_f)
            f_item.setPen(pen_foam)
            f_item.setZValue(10)
            scene.addItem(f_item)

        pen_foam_tr = QPen(QColor(249, 115, 22, 180), 1.2, Qt.DashLine)
        pen_foam_tr.setCosmetic(True)
        for s, e in f_travels:
            path_ft = _numpy_to_painter_path(foam_traj[s:e])
            ft_item = QGraphicsPathItem(path_ft)
            ft_item.setPen(pen_foam_tr)
            ft_item.setZValue(10)
            scene.addItem(ft_item)

        # 2. マシン軌道 (切削部: 実線, 移動部: オレンジ破線)
        pen_traj = QPen(traj_color, 2.0, Qt.SolidLine)
        pen_traj.setCosmetic(True)
        for s, e in m_cuts:
            path_traj = _numpy_to_painter_path(machine_traj[s:e])
            traj_item = QGraphicsPathItem(path_traj)
            traj_item.setPen(pen_traj)
            traj_item.setZValue(20)
            scene.addItem(traj_item)

        pen_travel = QPen(QColor(249, 115, 22), 1.5, Qt.DashLine)
        pen_travel.setCosmetic(True)
        for s, e in m_travels:
            path_t = _numpy_to_painter_path(machine_traj[s:e])
            t_item = QGraphicsPathItem(path_t)
            t_item.setPen(pen_travel)
            t_item.setZValue(25)
            scene.addItem(t_item)

            # 移動方向を示すオレンジ矢印 (戻りラインの中央に配置)
            if e - s >= 2:
                p0 = machine_traj[s]
                p1 = machine_traj[s + 1]
                d_vec = p1 - p0
                if np.hypot(d_vec[0], d_vec[1]) > 5.0:
                    mid = (p0 + p1) * 0.5
                    angle_deg = float(np.degrees(np.arctan2(d_vec[1], d_vec[0])))
                    scene.addItem(DirectionArrowItem(float(mid[0]), float(mid[1]), angle_deg, color=QColor(249, 115, 22)))

        # 3. 進行方向を示す矢印 (各切削セグメントの開始から約25mm進んだ位置に赤色矢印を配置)
        for s, e in m_cuts:
            seg = machine_traj[s:e]
            if len(seg) > 3:
                diffs = np.diff(seg, axis=0)
                seg_lens = np.hypot(diffs[:, 0], diffs[:, 1])
                cum_lens = np.insert(np.cumsum(seg_lens), 0, 0.0)
                total_len = cum_lens[-1]
                if total_len > 1.0:
                    target_dist = min(25.0, total_len * 0.20)
                    idx = int(np.searchsorted(cum_lens, target_dist))
                    idx = max(1, min(len(seg) - 2, idx))
                    pos = seg[idx]

                    t_vec = seg[idx + 1] - seg[idx - 1]
                    if np.hypot(t_vec[0], t_vec[1]) < 1e-6:
                        t_vec = seg[idx + 1] - seg[idx]
                    if np.hypot(t_vec[0], t_vec[1]) > 1e-6:
                        angle_deg = float(np.degrees(np.arctan2(t_vec[1], t_vec[0])))
                        arrow_item = DirectionArrowItem(float(pos[0]), float(pos[1]), angle_deg, color=QColor(239, 68, 68))
                        scene.addItem(arrow_item)

        # 4. 切削開始点 & 終了点
        start_x, start_y = float(machine_traj[0, 0]), float(machine_traj[0, 1])
        start_marker = StartPointMarkerItem(start_x, start_y)
        scene.addItem(start_marker)

        end_x, end_y = float(machine_traj[-1, 0]), float(machine_traj[-1, 1])
        end_marker = EndPointMarkerItem(end_x, end_y)
        scene.addItem(end_marker)

        # 5. アプローチパス (リードイン: オレンジ破線)
        self.lead_in_line = QGraphicsLineItem(ex, ey, start_x, start_y)
        pen_lead = QPen(QColor(249, 115, 22), 1.5, Qt.DashLine)
        pen_lead.setCosmetic(True)
        self.lead_in_line.setPen(pen_lead)
        self.lead_in_line.setZValue(30)
        scene.addItem(self.lead_in_line)

        # 6. 退出パス (リードアウト: オレンジ破線) - カスタムプランクパス時は終了点から5mm進んでその場で停止(M5)するため非描画
        if not is_custom_plank:
            self.lead_out_line = QGraphicsLineItem(end_x, end_y, ex, ey)
            pen_lead_out = QPen(QColor(249, 115, 22), 1.5, Qt.DashLine)
            pen_lead_out.setCosmetic(True)
            self.lead_out_line.setPen(pen_lead_out)
            self.lead_out_line.setZValue(30)
            scene.addItem(self.lead_out_line)
        else:
            self.lead_out_line = None

        # 7. 開始位置までの移動パス (0,0 -> ex,ey)
        is_g1 = hasattr(self, 'rb_start_g1') and self.rb_start_g1.isChecked()
        self.entry_move_line = QGraphicsLineItem(0.0, 0.0, ex, ey)
        if is_g1:
            pen_move = QPen(QColor(52, 211, 153), 1.4, Qt.DashLine)  # Emerald green (G1 feed)
        else:
            pen_move = QPen(QColor(56, 189, 248), 1.3, Qt.DotLine)   # Sky blue (G0 rapid)
        pen_move.setCosmetic(True)
        self.entry_move_line.setPen(pen_move)
        self.entry_move_line.setZValue(28)
        self.entry_move_line.setVisible(abs(ex) > 1e-3 or abs(ey) > 1e-3)
        scene.addItem(self.entry_move_line)

        # 凡例の開始移動表示を更新
        if hasattr(self.cad_view, 'lbl_legend_entry_move'):
            if is_g1:
                self.cad_view.lbl_legend_entry_move.setText("┄ 開始移動 (G1 送り)")
                self.cad_view.lbl_legend_entry_move.setStyleSheet("color: #34d399;")
            else:
                self.cad_view.lbl_legend_entry_move.setText("┄ 開始移動 (G0 早送り)")
                self.cad_view.lbl_legend_entry_move.setStyleSheet("color: #38bdf8;")

        # 8. エントリー点ハンドル (緑Xドラッグ可能)
        self.entry_handle = EntryHandleItem(ex, ey, on_moved=self._on_entry_handle_moved)
        scene.addItem(self.entry_handle)

        # 初回または未ズーム時は全体が収まるよう自動調整
        if not getattr(self.cad_view, 'has_user_transformed', False):
            all_path = _numpy_to_painter_path(machine_traj)
            self.cad_view.fit_to_content(all_path.boundingRect())

    def _create_3d_toolbar(self, view_3d, is_popup=False):
        """3Dビュー操作ツールバーを生成"""
        bar = QHBoxLayout()
        bar.setSpacing(6)
        bar.setContentsMargins(6, 4, 6, 4)

        btn_iso = QPushButton("等角図 (Iso)")
        btn_iso.setToolTip("アイソメトリック斜視図")
        btn_iso.setProperty("compact", "true")
        btn_iso.clicked.connect(view_3d.set_isometric_view)
        bar.addWidget(btn_iso)

        btn_top = QPushButton("上面 (Top)")
        btn_top.setToolTip("上面視点 (XY平面)")
        btn_top.setProperty("compact", "true")
        btn_top.clicked.connect(view_3d.set_top_view)
        bar.addWidget(btn_top)

        btn_front = QPushButton("正面 (Front)")
        btn_front.setToolTip("正面視点 (XZ平面)")
        btn_front.setProperty("compact", "true")
        btn_front.clicked.connect(view_3d.set_front_view)
        bar.addWidget(btn_front)

        btn_side = QPushButton("側面 (Side)")
        btn_side.setToolTip("側面視点 (YZ平面 / 翼型断面)")
        btn_side.setProperty("compact", "true")
        btn_side.clicked.connect(view_3d.set_side_view)
        bar.addWidget(btn_side)

        btn_fit = QPushButton("全体フィット")
        btn_fit.setToolTip("全体を視界に収める (ダブルクリックでも可)")
        btn_fit.setProperty("compact", "true")
        btn_fit.clicked.connect(view_3d.fit_to_content)
        bar.addWidget(btn_fit)

        bar.addSpacing(10)

        chk_rule = QCheckBox("線織面")
        chk_rule.setChecked(view_3d.show_ruled_lines)
        chk_rule.toggled.connect(view_3d.set_show_ruled_lines)
        bar.addWidget(chk_rule)

        chk_mach = QCheckBox("マシン軌道")
        chk_mach.setChecked(view_3d.show_machine_path)
        chk_mach.toggled.connect(view_3d.set_show_machine_path)
        bar.addWidget(chk_mach)

        chk_box = QCheckBox("ブロック枠")
        chk_box.setChecked(view_3d.show_block_box)
        chk_box.toggled.connect(view_3d.set_show_block_box)
        bar.addWidget(chk_box)

        bar.addStretch()

        if not is_popup:
            btn_pop = QPushButton("別ウィンドウで開く")
            btn_pop.setToolTip("3Dプレビューを別ウィンドウで独立表示")
            set_widget_role(btn_pop, "secondary")
            btn_pop.setProperty("compact", "true")
            btn_pop.clicked.connect(self.show_3d_popup)
            bar.addWidget(btn_pop)

        return bar

    def draw_3d_plot(self):
        """3D 線織面プレビュー (タブ選択時または計算更新時に高速実行)"""
        if self.foam_xy is None or self.foam_az is None:
            return

        if hasattr(self, 'cad_3d_view') and self.cad_3d_view is not None:
            self.cad_3d_view.set_data(
                self.foam_xy, self.foam_az,
                self.trajectory_xy, self.trajectory_az,
                block_w=self.sb_block_w.value(),
                wire_dist=self.sb_wire_dist.value()
            )

    def show_3d_popup(self):
        """3Dプレビューを別ウィンドウで独立表示"""
        if self.foam_xy is None or self.foam_az is None:
            self.update_preview()
            if self.foam_xy is None:
                QMessageBox.warning(self, "エラー", "3D軌道を計算できませんでした。")
                return

        popup = QMainWindow(self)
        popup.setWindowTitle("3D Ruled Surface Preview (Pop-out CAD)")
        popup.resize(1000, 750)

        central = QWidget(popup)
        vbox = QVBoxLayout(central)
        vbox.setContentsMargins(4, 4, 4, 4)
        vbox.setSpacing(4)

        popup_view = FoamCAD3DWidget(central)
        popup_view.set_data(
            self.foam_xy, self.foam_az,
            self.trajectory_xy, self.trajectory_az,
            block_w=self.sb_block_w.value(),
            wire_dist=self.sb_wire_dist.value()
        )

        bar = self._create_3d_toolbar(popup_view, is_popup=True)
        vbox.addLayout(bar)
        vbox.addWidget(popup_view)

        popup.setCentralWidget(central)
        popup.show()

        if not hasattr(self, '_popups'):
            self._popups = []
        self._popups.append(popup)

    # ==========================================
    # ズーム & ビュー操作
    # ==========================================
    def zoom_in(self):
        self.cad_view.zoom_in()

    def zoom_out(self):
        self.cad_view.zoom_out()

    def fit_view(self):
        traj = self.trajectory_xy if self.view_axis == "LEFT" else self.trajectory_az
        if traj is not None and len(traj) > 0:
            xmin, xmax = float(traj[:, 0].min()), float(traj[:, 0].max())
            ymin, ymax = float(traj[:, 1].min()), float(traj[:, 1].max())
            rect = QRectF(xmin, ymin, max(1.0, xmax - xmin), max(1.0, ymax - ymin))
            self.cad_view.fit_to_content(rect)

    def reset_view(self):
        self.cad_view.has_user_transformed = False
        self.fit_view()

    # ==========================================
    # Gコード生成
    # ==========================================
    def generate_gcode(self):
        if self.trajectory_xy is None:
            QMessageBox.warning(self, "警告", "先に軌道をプレビューしてください。")
            return

        axes = [
            self.txt_ax_lh.text().upper().strip(),
            self.txt_ax_lv.text().upper().strip(),
            self.txt_ax_rh.text().upper().strip(),
            self.txt_ax_rv.text().upper().strip()
        ]

        start_cmd = "G1" if hasattr(self, 'rb_start_g1') and self.rb_start_g1.isChecked() else "G0"
        start_feed = self.sb_start_feed.value() if (start_cmd == "G1" and hasattr(self, 'sb_start_feed')) else None

        gcode_str = self.engine.generate_gcode_string(
            self.trajectory_xy, self.trajectory_az,
            self.foam_xy, self.foam_az,
            self.sb_ex.value(), self.sb_ey.value(), axes,
            target_f=self.sb_feed.value(),
            spindle_mode=self.cb_spindle.currentText(),
            s_value=self.sb_s_val.value(),
            two_axis=self.chk_simplify_te.isChecked(),
            custom_plank=self.chk_custom_plank.isChecked(),
            start_move_cmd=start_cmd,
            start_feed=start_feed
        )

        target_slug = str(getattr(self, 'target_type', 'Plank')).replace(' ', '')
        wing_side = "Left" if self.rb_left.isChecked() else "Right"
        default_name = f"foam_{target_slug}_{wing_side}.nc"
        src_file = self.txt_root.text().strip()
        src_dir = os.path.dirname(os.path.abspath(src_file)) if src_file and os.path.exists(src_file) else ""
        try:
            in_temp = bool(src_dir) and os.path.commonpath([src_dir, os.path.abspath(tempfile.gettempdir())]) == os.path.abspath(tempfile.gettempdir())
        except ValueError:
            in_temp = False
        if not src_dir or in_temp:
            src_dir = os.getcwd()
        default_path = os.path.join(src_dir, default_name)

        save_path, _ = QFileDialog.getSaveFileName(
            self,
            "Gコードを保存",
            default_path,
            "G-Code Files (*.nc *.gcode);;All Files (*)",
        )
        if save_path:
            if not os.path.splitext(save_path)[1]:
                save_path += ".nc"
            try:
                with open(save_path, 'w', encoding='utf-8') as f:
                    f.write(gcode_str)
                QMessageBox.information(self, "保存完了", f"Gコードを保存しました:\n{save_path}")
            except Exception as e:
                QMessageBox.critical(self, "保存エラー", f"Gコード保存に失敗しました:\n{e}")

    def _cleanup_temp_files(self):
        if getattr(self, '_cleaned_up', False):
            return
        for fpath in getattr(self, '_cleanup_files', []):
            if fpath and os.path.exists(fpath):
                try:
                    os.remove(fpath)
                except OSError:
                    pass
        cdir = getattr(self, '_cleanup_dir', None)
        if cdir and os.path.isdir(cdir):
            shutil.rmtree(cdir, ignore_errors=True)
        self._cleaned_up = True
        try:
            atexit.unregister(self._cleanup_temp_files)
        except Exception:
            pass

    def closeEvent(self, event):
        self._cleanup_temp_files()
        super().closeEvent(event)


def main():
    if not PYSIDE6_AVAILABLE:
        print("エラー: PySide6 がインストールされていません。")
        print("以下のコマンドでインストールしてください:")
        print("  sudo apt update && sudo apt install -y python3-pyside6.qtwidgets")
        sys.exit(1)

    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")

    # CLI 引数の処理 (JSON設定ファイル or 2つのDXFファイル)
    kwargs = {}
    if len(sys.argv) == 2 and sys.argv[1].endswith('.json'):
        # JSONファイルから設定をロード
        with open(sys.argv[1], 'r', encoding='utf-8') as f:
            data = json.load(f)
        cleanup_dir = data.pop('_cleanup_dir', None)
        cleanup_files = list(data.pop('_cleanup_files', None) or [])
        if cleanup_dir or cleanup_files:
            cleanup_files.append(os.path.abspath(sys.argv[1]))
            data['cleanup_dir'] = cleanup_dir
            data['cleanup_files'] = cleanup_files
        kwargs = data
    elif len(sys.argv) >= 3:
        kwargs['root_file'] = sys.argv[1]
        kwargs['tip_file'] = sys.argv[2]
    else:
        # デフォルトファイル探索
        for p in ['temp_foam_Plank_Root.dxf', 'temp_foam_TEPart_Center.dxf']:
            if os.path.exists(p):
                kwargs['root_file'] = os.path.abspath(p)
                kwargs['tip_file'] = os.path.abspath(p)
                if 'TEPart' in p:
                    kwargs['target_type'] = "TE Part"
                break

    window = PySideFoamCutterWindow(**kwargs)
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
