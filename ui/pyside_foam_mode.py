#!/usr/bin/env python3
"""
PySide6 (Qt6) によるフォームカッターCAM (Foam Cutter CAM)
4軸 / 2軸 熱線フォームカッター 軌道計算 & Gコード生成
ネイティブ QGraphicsView ハードウェア支援 2D CAD ベクタービューポート搭載
スタンドアロンデスクトップ実行対応
"""

import sys
import os
import json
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
        QFont, QColor, QPainter, QPen, QBrush, QPainterPath, QPolygonF
    )
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
    from matplotlib.figure import Figure
    PYSIDE6_AVAILABLE = True
except ImportError:
    PYSIDE6_AVAILABLE = False

from core.foam_engine import FoamCutterEngine


def _numpy_to_painter_path(pts: np.ndarray, is_closed: bool = False, jump_threshold: float = 25.0) -> QPainterPath:
    """NumPy (N, 2) 座標配列を QPainterPath に変換 (大きな不連続ジャンプの斜め線描画を自動防止)"""
    path = QPainterPath()
    if pts is None or len(pts) == 0:
        return path
    path.moveTo(float(pts[0, 0]), float(pts[0, 1]))
    for i in range(1, len(pts)):
        x, y = float(pts[i, 0]), float(pts[i, 1])
        px, py = float(pts[i - 1, 0]), float(pts[i - 1, 1])
        if np.hypot(x - px, y - py) > jump_threshold:
            path.moveTo(x, y)
        else:
            path.lineTo(x, y)
    if is_closed:
        path.closeSubpath()
    return path


class DirectionArrowItem(QGraphicsItem):
    """進行方向を示すコスメティック矢印 (ズーム倍率に依存せず一定ピクセルサイズを維持)"""
    def __init__(self, x: float = 0.0, y: float = 0.0, angle_deg: float = 0.0):
        super().__init__()
        self.setPos(x, y)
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
        painter.setBrush(QBrush(QColor(239, 68, 68)))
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
        self.hud_label.setText("X: +0.0 mm | Y: +0.0 mm | Zoom: 100%")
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

        self.lbl_legend_lead = QLabel("┄ アプローチパス (Lead In)", self.legend_frame)
        self.lbl_legend_lead.setStyleSheet("color: #f97316;")
        fl_leg.addWidget(self.lbl_legend_lead)

        self.lbl_legend_start = QLabel("● 切削開始点 (Cut Start)", self.legend_frame)
        self.lbl_legend_start.setStyleSheet("color: #ef4444;")
        fl_leg.addWidget(self.lbl_legend_start)

        self.lbl_legend_entry = QLabel("✕ エントリー点 (ドラッグ移動可)", self.legend_frame)
        self.lbl_legend_entry.setStyleSheet("color: #4ade80;")
        fl_leg.addWidget(self.lbl_legend_entry)

        self.legend_frame.show()

    def set_legend_info(self, tower_name: str, ax_h: str, ax_v: str, is_simplified: bool = False,
                        traj_color: str = "#22c55e", foam_color: str = "#38bdf8"):
        """凡例のタイトルと色を動的に更新"""
        suffix = " [2-DOF]" if is_simplified else ""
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

        w = x_end - x_start
        h = y_end - y_start
        span = max(w, h, 1.0)

        # 動的グリッド間隔 (1, 2, 5, 10, 20, 50, 100...)
        raw_step = span / 15.0
        order = 10 ** np.floor(np.log10(max(raw_step, 1e-4)))
        fraction = raw_step / order
        if fraction < 1.5:
            major_step = order
        elif fraction < 3.5:
            major_step = order * 2.0
        elif fraction < 7.5:
            major_step = order * 5.0
        else:
            major_step = order * 10.0
        minor_step = major_step / 5.0

        # マイナーグリッド (破線)
        pen_minor = QPen(QColor(36, 42, 50), 1.0, Qt.DotLine)
        pen_minor.setCosmetic(True)
        painter.setPen(pen_minor)

        x = np.floor(x_start / minor_step) * minor_step
        while x <= x_end:
            painter.drawLine(QPointF(x, y_start), QPointF(x, y_end))
            x += minor_step

        y = np.floor(y_start / minor_step) * minor_step
        while y <= y_end:
            painter.drawLine(QPointF(x_start, y), QPointF(x_end, y))
            y += minor_step

        # メジャーグリッド (実線)
        pen_major = QPen(QColor(48, 56, 68), 1.0, Qt.SolidLine)
        pen_major.setCosmetic(True)
        painter.setPen(pen_major)

        x = np.floor(x_start / major_step) * major_step
        while x <= x_end:
            painter.drawLine(QPointF(x, y_start), QPointF(x, y_end))
            x += major_step

        y = np.floor(y_start / major_step) * major_step
        while y <= y_end:
            painter.drawLine(QPointF(x_start, y), QPointF(x_end, y))
            y += major_step

        # 原点軸 (X=0: 赤, Y=0: 緑)
        pen_origin_x = QPen(QColor(239, 68, 68, 190), 1.5)
        pen_origin_x.setCosmetic(True)
        painter.setPen(pen_origin_x)
        painter.drawLine(QPointF(x_start, 0.0), QPointF(x_end, 0.0))

        pen_origin_y = QPen(QColor(34, 197, 94, 190), 1.5)
        pen_origin_y.setCosmetic(True)
        painter.setPen(pen_origin_y)
        painter.drawLine(QPointF(0.0, y_start), QPointF(0.0, y_end))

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
        self.hud_label.setText(f"X: {x_mm:+7.1f} mm | Y: {y_mm:+7.1f} mm | Zoom: {zoom_pct}%")
        self._position_overlays()


class PySideFoamCutterWindow(QMainWindow):
    """PySide6版 フォームカッターCAMウィンドウ"""

    def __init__(self, root_file=None, tip_file=None, block_width=None, wing_type=None,
                 target_type="Plank", target_thickness=0.0, cut_kerf=1.5, wire_dist=1000.0,
                 offset_x=0.0, offset_y=0.0, entry_x=0.0, entry_y=0.0, feedrate=100.0,
                 custom_plank_path=None, simplify_te=None, center_file=None,
                 orig_root_file=None, orig_tip_file=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("WingGenerator - 4-Axis Foam Cutter CAM (PySide6 CAD)")
        self.resize(1360, 890)
        self.setMinimumSize(1100, 750)

        self.engine = FoamCutterEngine()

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
        self.entry_handle = None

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

        self._setup_ui()

        # 初期ファイルが存在する場合は自動プレビュー
        if self.txt_root.text() and self.txt_tip.text():
            self.update_preview()

    def _setup_ui(self):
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
        bg_col = "#e8f4fd" if self.target_type == "Plank" else "#fef3e7"
        border_col = "#bee3f8" if self.target_type == "Plank" else "#feebc8"
        header_frame.setStyleSheet(f"QFrame {{ background-color: {bg_col}; border: 1px solid {border_col}; border-radius: 6px; padding: 6px; }}")
        hf_layout = QVBoxLayout(header_frame)
        hf_layout.setContentsMargins(8, 4, 8, 4)

        header_text = f"切り出し対象: {self.target_type}"
        if self.target_thickness > 0:
            header_text += f" (厚さ: {self.target_thickness:.1f} mm)"
        lbl_target = QLabel(header_text)
        lbl_target.setStyleSheet("font-weight: bold; font-size: 13px; color: #2c3e50;")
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
        init_sim = True if is_te else (False if self.init_simplify_te is None else self.init_simplify_te)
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
        self.sb_s_val.setRange(0.0, 1000.0)
        self.sb_s_val.setValue(83.0)
        h_spindle.addWidget(self.cb_spindle)
        h_spindle.addWidget(QLabel("S:"))
        h_spindle.addWidget(self.sb_s_val)
        fl_gc.addRow("熱線出力 (Spindle):", h_spindle)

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
        btn_gcode.setStyleSheet(
            "QPushButton { background-color: #2b78e4; color: white; font-weight: bold; font-size: 14px; border-radius: 5px; }"
            "QPushButton:hover { background-color: #1a62cb; }"
        )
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
        btn_zin.setFixedWidth(30)
        btn_zin.setToolTip("ズームイン")
        btn_zin.clicked.connect(self.zoom_in)

        btn_zout = QPushButton("－")
        btn_zout.setFixedWidth(30)
        btn_zout.setToolTip("ズームアウト")
        btn_zout.clicked.connect(self.zoom_out)

        btn_zfit = QPushButton("全体表示")
        btn_zfit.setFixedWidth(75)
        btn_zfit.setToolTip("全体が収まるように自動調整 (ダブルクリックでも可)")
        btn_zfit.clicked.connect(self.fit_view)

        btn_zrst = QPushButton("リセット")
        btn_zrst.setFixedWidth(65)
        btn_zrst.setToolTip("初期ズームと位置にリセット")
        btn_zrst.clicked.connect(self.reset_view)

        top_bar.addWidget(btn_zin)
        top_bar.addWidget(btn_zout)
        top_bar.addWidget(btn_zfit)
        top_bar.addWidget(btn_zrst)

        lbl_hint = QLabel("【操作】ホイール: ズーム / 右・中ボタンドラッグ: パン / ダブルクリック: 全体表示 / 緑Xドラッグ: Entry移動")
        lbl_hint.setStyleSheet("color: #64748b; font-size: 11px;")
        top_bar.addWidget(lbl_hint)
        top_bar.addStretch()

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

        # 3Dツールバー
        t3d_bar = QHBoxLayout()
        lbl_3d_hint = QLabel("ドラッグ: 3D回転 / ホイール: 拡大縮小")
        lbl_3d_hint.setStyleSheet("color: #718096; font-size: 11px;")
        t3d_bar.addWidget(lbl_3d_hint)
        t3d_bar.addStretch()

        btn_pop_3d = QPushButton("別ウィンドウで開く")
        btn_pop_3d.clicked.connect(self.show_3d_popup)
        t3d_bar.addWidget(btn_pop_3d)
        layout_3d.addLayout(t3d_bar)

        self.fig_3d = Figure(figsize=(6, 6), dpi=100)
        self.ax_3d = self.fig_3d.add_subplot(111, projection='3d')
        self.canvas_3d = FigureCanvasQTAgg(self.fig_3d)
        layout_3d.addWidget(self.canvas_3d)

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

        # アプローチ線の端点のみを更新
        if self.lead_in_line is not None:
            traj = self.trajectory_xy if self.view_axis == "LEFT" else self.trajectory_az
            if traj is not None and len(traj) > 0:
                self.lead_in_line.setLine(x, y, float(traj[0, 0]), float(traj[0, 1]))
        self.cad_view.viewport().update()

    def _on_entry_spinbox_changed(self):
        """スピンボックスからエントリー座標を変更した時の更新"""
        ex = self.sb_ex.value()
        ey = self.sb_ey.value()
        if self.entry_handle is not None:
            self.entry_handle.setPos(ex, ey)
        if self.lead_in_line is not None:
            traj = self.trajectory_xy if self.view_axis == "LEFT" else self.trajectory_az
            if traj is not None and len(traj) > 0:
                self.lead_in_line.setLine(ex, ey, float(traj[0, 0]), float(traj[0, 1]))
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

        if self.view_axis == "LEFT":
            machine_traj, foam_traj = self.trajectory_xy, self.foam_xy
            traj_color = QColor(34, 197, 94)    # ネオングリーン
            foam_color = QColor(56, 189, 248)   # エレクトリックシアン
            self.cad_view.set_legend_info("Left Tower", ax_lh, ax_lv, is_simplified, "#22c55e", "#38bdf8")
        else:
            machine_traj, foam_traj = self.trajectory_az, self.foam_az
            traj_color = QColor(245, 158, 11)   # アンバーゴールド
            foam_color = QColor(236, 72, 153)   # ネオンマゼンタ
            self.cad_view.set_legend_info("Right Tower", ax_rh, ax_rv, is_simplified, "#f59e0b", "#ec4899")

        # シーンアイテムを再構築
        scene = self.cad_view.cad_scene
        scene.clear()
        self.lead_in_line = None
        self.entry_handle = None

        # 1. フォーム切削形状 (破線)
        path_foam = _numpy_to_painter_path(foam_traj)
        foam_item = QGraphicsPathItem(path_foam)
        pen_foam = QPen(foam_color, 1.5, Qt.DashLine)
        pen_foam.setCosmetic(True)
        foam_item.setPen(pen_foam)
        foam_item.setZValue(10)
        scene.addItem(foam_item)

        # 2. マシン軌道 (実線)
        path_traj = _numpy_to_painter_path(machine_traj)
        traj_item = QGraphicsPathItem(path_traj)
        pen_traj = QPen(traj_color, 2.0, Qt.SolidLine)
        pen_traj.setCosmetic(True)
        traj_item.setPen(pen_traj)
        traj_item.setZValue(20)
        scene.addItem(traj_item)

        # 3. 進行方向を示す矢印 (開始点から約25mm進んだ位置に配置し、接線方向に向ける)
        if len(machine_traj) > 3:
            diffs = np.diff(machine_traj, axis=0)
            seg_lens = np.hypot(diffs[:, 0], diffs[:, 1])
            cum_lens = np.insert(np.cumsum(seg_lens), 0, 0.0)
            total_len = cum_lens[-1]
            if total_len > 1.0:
                target_dist = min(25.0, total_len * 0.20)
                idx = int(np.searchsorted(cum_lens, target_dist))
                idx = max(1, min(len(machine_traj) - 2, idx))
                pos = machine_traj[idx]

                t_vec = machine_traj[idx + 1] - machine_traj[idx - 1]
                if np.hypot(t_vec[0], t_vec[1]) < 1e-6:
                    t_vec = machine_traj[idx + 1] - machine_traj[idx]
                if np.hypot(t_vec[0], t_vec[1]) > 1e-6:
                    angle_deg = float(np.degrees(np.arctan2(t_vec[1], t_vec[0])))
                    arrow_item = DirectionArrowItem(float(pos[0]), float(pos[1]), angle_deg)
                    scene.addItem(arrow_item)

        # 4. 切削開始点 (赤丸バッジ)
        start_x, start_y = float(machine_traj[0, 0]), float(machine_traj[0, 1])
        start_marker = StartPointMarkerItem(start_x, start_y)
        scene.addItem(start_marker)

        # 5. アプローチパス (オレンジ破線)
        self.lead_in_line = QGraphicsLineItem(ex, ey, start_x, start_y)
        pen_lead = QPen(QColor(249, 115, 22), 1.5, Qt.DashLine)
        pen_lead.setCosmetic(True)
        self.lead_in_line.setPen(pen_lead)
        self.lead_in_line.setZValue(30)
        scene.addItem(self.lead_in_line)

        # 6. エントリー点ハンドル (緑Xドラッグ可能)
        self.entry_handle = EntryHandleItem(ex, ey, on_moved=self._on_entry_handle_moved)
        scene.addItem(self.entry_handle)

        # 初回または未ズーム時は全体が収まるよう自動調整
        if not getattr(self.cad_view, 'has_user_transformed', False):
            self.cad_view.fit_to_content(path_traj.boundingRect())

    def draw_3d_plot(self):
        """3D 線織面プレビュー (タブ選択時のみ実行)"""
        if self.foam_xy is None or self.foam_az is None:
            return

        self.ax_3d.clear()
        bw_half = self.sb_block_w.value() / 2.0
        wd_half = self.sb_wire_dist.value() / 2.0

        chord_l, z_l = self.foam_xy[:, 0], self.foam_xy[:, 1]
        chord_r, z_r = self.foam_az[:, 0], self.foam_az[:, 1]
        mach_l_x, mach_l_y = self.trajectory_xy[:, 0], self.trajectory_xy[:, 1]
        mach_r_x, mach_r_y = self.trajectory_az[:, 0], self.trajectory_az[:, 1]

        x_3d_l = np.full_like(chord_l, -bw_half)
        x_3d_r = np.full_like(chord_r, bw_half)
        x_3d_mach_l = np.full_like(mach_l_x, -wd_half)
        x_3d_mach_r = np.full_like(mach_r_x, wd_half)

        # 軌道の輪郭線
        self.ax_3d.plot(x_3d_mach_l, mach_l_x, mach_l_y, 'c--', linewidth=1.5, alpha=0.7, label="Left Tower (XY)")
        self.ax_3d.plot(x_3d_mach_r, mach_r_x, mach_r_y, 'm--', linewidth=1.5, alpha=0.7, label="Right Tower (AZ)")
        self.ax_3d.plot(x_3d_l, chord_l, z_l, 'b-', linewidth=2, label="Left Foam Cut")
        self.ax_3d.plot(x_3d_r, chord_r, z_r, 'g-', linewidth=2, label="Right Foam Cut")

        # 線織面 (Ruled Surface) の描画
        step = max(1, len(chord_l) // 120)
        for i in range(0, len(chord_l), step):
            self.ax_3d.plot([x_3d_mach_l[i], x_3d_mach_r[i]], [mach_l_x[i], mach_r_x[i]], [mach_l_y[i], mach_r_y[i]], color='gray', alpha=0.2)
            self.ax_3d.plot([x_3d_l[i], x_3d_r[i]], [chord_l[i], chord_r[i]], [z_l[i], z_r[i]], color='black', alpha=0.4)

        # カット開始点
        self.ax_3d.plot([x_3d_mach_l[0]], [mach_l_x[0]], [mach_l_y[0]], 'ro')
        self.ax_3d.plot([x_3d_mach_r[0]], [mach_r_x[0]], [mach_r_y[0]], 'ro')

        self.ax_3d.set_xlabel('Wire Axis (Left-Right) mm')
        self.ax_3d.set_ylabel('Chord Axis (Front-Back) mm')
        self.ax_3d.set_zlabel('Z (Vertical) mm')
        self.ax_3d.set_title("Foam Block Cut Preview")
        self.ax_3d.legend()

        max_range = np.array([wd_half*2, mach_l_x.max()-mach_l_x.min(), mach_l_y.max()-mach_l_y.min()]).max() / 2.0
        mid_x = 0
        mid_y = (mach_l_x.max() + mach_l_x.min()) * 0.5
        mid_z = (mach_l_y.max() + mach_l_y.min()) * 0.5
        self.ax_3d.set_xlim(mid_x - max_range, mid_x + max_range)
        self.ax_3d.set_ylim(mid_y - max_range, mid_y + max_range)
        self.ax_3d.set_zlim(mid_z - max_range, mid_z + max_range)

        self.canvas_3d.draw()

    def show_3d_popup(self):
        """3Dプレビューを別ウィンドウで独立表示"""
        if self.foam_xy is None or self.foam_az is None:
            self.update_preview()
            if self.foam_xy is None:
                QMessageBox.warning(self, "エラー", "3D軌道を計算できませんでした。")
                return

        popup = QMainWindow(self)
        popup.setWindowTitle("3D Ruled Surface Preview (Pop-out)")
        popup.resize(950, 750)

        fig = Figure(figsize=(8, 6), dpi=100)
        ax = fig.add_subplot(111, projection='3d')
        canvas = FigureCanvasQTAgg(fig)
        popup.setCentralWidget(canvas)

        bw_half = self.sb_block_w.value() / 2.0
        wd_half = self.sb_wire_dist.value() / 2.0
        chord_l, z_l = self.foam_xy[:, 0], self.foam_xy[:, 1]
        chord_r, z_r = self.foam_az[:, 0], self.foam_az[:, 1]
        mach_l_x, mach_l_y = self.trajectory_xy[:, 0], self.trajectory_xy[:, 1]
        mach_r_x, mach_r_y = self.trajectory_az[:, 0], self.trajectory_az[:, 1]

        x_3d_l = np.full_like(chord_l, -bw_half)
        x_3d_r = np.full_like(chord_r, bw_half)
        x_3d_mach_l = np.full_like(mach_l_x, -wd_half)
        x_3d_mach_r = np.full_like(mach_r_x, wd_half)

        ax.plot(x_3d_mach_l, mach_l_x, mach_l_y, 'c--', linewidth=1.5, alpha=0.7, label="Left Tower (XY)")
        ax.plot(x_3d_mach_r, mach_r_x, mach_r_y, 'm--', linewidth=1.5, alpha=0.7, label="Right Tower (AZ)")
        ax.plot(x_3d_l, chord_l, z_l, 'b-', linewidth=2, label="Left Foam Cut")
        ax.plot(x_3d_r, chord_r, z_r, 'g-', linewidth=2, label="Right Foam Cut")

        step = max(1, len(chord_l) // 150)
        for i in range(0, len(chord_l), step):
            ax.plot([x_3d_mach_l[i], x_3d_mach_r[i]], [mach_l_x[i], mach_r_x[i]], [mach_l_y[i], mach_r_y[i]], color='gray', alpha=0.2)
            ax.plot([x_3d_l[i], x_3d_r[i]], [chord_l[i], chord_r[i]], [z_l[i], z_r[i]], color='black', alpha=0.4)

        ax.plot([x_3d_mach_l[0]], [mach_l_x[0]], [mach_l_y[0]], 'ro')
        ax.plot([x_3d_mach_r[0]], [mach_r_x[0]], [mach_r_y[0]], 'ro')

        ax.set_xlabel('Wire Axis (Left-Right) mm')
        ax.set_ylabel('Chord Axis (Front-Back) mm')
        ax.set_zlabel('Z (Vertical) mm')
        ax.set_title("Foam Block Cut Preview")
        ax.legend()

        max_range = np.array([wd_half*2, mach_l_x.max()-mach_l_x.min(), mach_l_y.max()-mach_l_y.min()]).max() / 2.0
        mid_x = 0
        mid_y = (mach_l_x.max() + mach_l_x.min()) * 0.5
        mid_z = (mach_l_y.max() + mach_l_y.min()) * 0.5
        ax.set_xlim(mid_x - max_range, mid_x + max_range)
        ax.set_ylim(mid_y - max_range, mid_y + max_range)
        ax.set_zlim(mid_z - max_range, mid_z + max_range)

        popup.show()
        canvas.draw()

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

        gcode_str = self.engine.generate_gcode_string(
            self.trajectory_xy, self.trajectory_az,
            self.foam_xy, self.foam_az,
            self.sb_ex.value(), self.sb_ey.value(), axes,
            target_f=self.sb_feed.value(),
            spindle_mode=self.cb_spindle.currentText(),
            s_value=self.sb_s_val.value(),
            two_axis=self.chk_simplify_te.isChecked()
        )

        save_path, _ = QFileDialog.getSaveFileName(self, "Gコードを保存", "", "G-Code Files (*.nc *.gcode)")
        if save_path:
            if not os.path.splitext(save_path)[1]:
                save_path += ".nc"
            try:
                with open(save_path, 'w', encoding='utf-8') as f:
                    f.write(gcode_str)
                QMessageBox.information(self, "保存完了", f"Gコードを保存しました:\n{save_path}")
            except Exception as e:
                QMessageBox.critical(self, "保存エラー", f"Gコード保存に失敗しました:\n{e}")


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
