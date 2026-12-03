"""
RibCAD2DWidget - 超軽量・高レスポンスな 2D CAD プレビューウィジェット
Matplotlibの代わりに QPainter を使用して 60FPS の滑らかな描画、パン、ズームを実現。
"""

import os
import re
import math
import xml.sax.saxutils as _xml_escape
import numpy as np
from PySide6.QtCore import Qt, QPointF, QRectF, Signal
from PySide6.QtGui import (
    QPainter, QColor, QPen, QBrush, QFont, QFontMetrics, QPainterPath, QPolygonF, QImage
)
from PySide6.QtWidgets import QWidget


class RibCAD2DWidget(QWidget):
    """
    QPainter ベースの 2D CAD / CAM プレビューウィジェット。
    - パン (中ボタン/右ボタンドラッグ)
    - ズーム (マウスホイール、カーソル位置中心)
    - 視点リセット (ダブルクリック / reset_view)
    - レイヤー表示・非表示機能 (凡例クリック / ポップアップメニュー連動)
    - 適応型CADグリッド、原点軸、スケールバー、凡例、警告バナー
    """
    layers_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

        # 視点パラメータ (ワールド座標系: mm, +X=右, +Y=上)
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.scale = 2.0  # pixels per mm
        self.user_zoomed = False

        # パン操作用状態
        self.is_panning = False
        self.last_mouse_pos = None
        self.cursor_world_x = 0.0
        self.cursor_world_y = 0.0

        # 描画エンティティ
        self.entities = []
        self.title = ""
        self.warnings = []
        self.x_label = "X (mm)"
        self.y_label = "Y (mm)"
        self.custom_limits = None  # (xlim, ylim)

        # レイヤー表示・非表示管理
        self.hidden_layers = set()
        self.legend_rect = None
        self.legend_items_rects = []
        self.hovered_legend_label = None

        # 表示設定
        self.show_grid = True
        self.show_axes = True
        self.show_legend = True
        self.show_ruler = True
        self.current_grid_step = 100.0
        self._export_size = None

        # カラーパレット (ダークCADスタイル)
        self.bg_theme = 'dark'
        self.bg_color = QColor("#18181b")        # zinc-900
        self.grid_color = QColor(255, 255, 255, 18)
        self.axis_color = QColor(148, 163, 184, 90) # slate-400
        self.origin_color = QColor("#ef4444")     # red-500
        self.text_color = QColor("#e2e8f0")       # slate-200
        self.subtext_color = QColor("#94a3b8")    # slate-400

    def set_background_theme(self, theme: str, custom_color=None):
        """
        2Dビューポートの背景色・グリッド色・テキスト色をテーマに合わせて更新:
        - 'dark'   : ダークスレート (#18181b)
        - 'gray'   : ニュートラルCADグレー (#374151)
        - 'light'  : スタジオライトホワイト (#f8fafc)
        - 'navy'   : ブループリント紺 (#0d1b2a)
        - 'custom' : 任意色
        """
        self.bg_theme = str(theme).lower()
        if self.bg_theme == 'gray':
            self.bg_color = QColor("#374151")
            self.grid_color = QColor(255, 255, 255, 25)
            self.axis_color = QColor(203, 213, 225, 120)
            self.text_color = QColor("#f9fafb")
            self.subtext_color = QColor("#d1d5db")
        elif self.bg_theme == 'light':
            self.bg_color = QColor("#f8fafc")
            self.grid_color = QColor(0, 0, 0, 18)
            self.axis_color = QColor(71, 85, 105, 120)
            self.text_color = QColor("#0f172a")
            self.subtext_color = QColor("#475569")
        elif self.bg_theme == 'navy':
            self.bg_color = QColor("#0d1b2a")
            self.grid_color = QColor(255, 255, 255, 20)
            self.axis_color = QColor(148, 163, 184, 90)
            self.text_color = QColor("#e2e8f0")
            self.subtext_color = QColor("#94a3b8")
        elif self.bg_theme == 'custom' and custom_color is not None:
            c = QColor(custom_color)
            self.bg_color = c
            is_dark = (c.red() * 0.299 + c.green() * 0.587 + c.blue() * 0.114) < 130
            if is_dark:
                self.grid_color = QColor(255, 255, 255, 25)
                self.axis_color = QColor(203, 213, 225, 100)
                self.text_color = QColor("#f8fafc")
                self.subtext_color = QColor("#cbd5e1")
            else:
                self.grid_color = QColor(0, 0, 0, 20)
                self.axis_color = QColor(51, 65, 85, 120)
                self.text_color = QColor("#0f172a")
                self.subtext_color = QColor("#475569")
        else:
            # dark (デフォルト)
            self.bg_color = QColor("#18181b")
            self.grid_color = QColor(255, 255, 255, 18)
            self.axis_color = QColor(148, 163, 184, 90)
            self.text_color = QColor("#e2e8f0")
            self.subtext_color = QColor("#94a3b8")
        self.update()

    # ==========================================
    # 座標変換 (World <-> Screen)
    # ==========================================
    def _viewport_size(self):
        if getattr(self, '_export_size', None):
            return self._export_size
        return (self.width(), self.height())

    def world_to_screen(self, x: float, y: float):
        """ワールド座標 (mm) をスクリーン座標 (px) に変換"""
        w, h = self._viewport_size()
        sx = w / 2.0 + (x - self.pan_x) * self.scale
        sy = h / 2.0 - (y - self.pan_y) * self.scale
        return sx, sy

    def screen_to_world(self, sx: float, sy: float):
        """スクリーン座標 (px) をワールド座標 (mm) に変換"""
        w, h = self._viewport_size()
        wx = (sx - w / 2.0) / self.scale + self.pan_x
        wy = -(sy - h / 2.0) / self.scale + self.pan_y
        return wx, wy

    # ==========================================
    # エンティティ追加 API
    # ==========================================
    def clear(self):
        """描画エンティティを全クリア"""
        self.entities.clear()
        self.title = ""
        self.warnings.clear()
        self.custom_limits = None

    def add_polyline(self, pts, color, width=1.5, style=Qt.SolidLine, alpha=1.0, label=None, width_mm=None):
        """折れ線・輪郭線を追加"""
        if pts is None or len(pts) < 2:
            return
        pts_arr = np.asarray(pts, dtype=np.float64)
        if pts_arr.ndim != 2 or pts_arr.shape[1] < 2:
            return
        c = QColor(color)
        if alpha < 1.0:
            c.setAlphaF(alpha)
        pen = (
            QPen(c, max(2.0, width), style, Qt.RoundCap, Qt.RoundJoin)
            if width_mm is not None
            else QPen(c, width, style)
        )
        self.entities.append({
            'type': 'polyline',
            'pts': pts_arr,
            'pen': pen,
            'width_mm': float(width_mm) if width_mm is not None else None,
            'label': label
        })

    def add_polygon(self, pts, fill_color, border_color=None, border_width=1.0, alpha=1.0, label=None):
        """塗りつぶしポリゴン（切削幅など）を追加"""
        if pts is None or len(pts) < 3:
            return
        pts_arr = np.asarray(pts, dtype=np.float64)
        if pts_arr.ndim != 2 or pts_arr.shape[1] < 2:
            return
        fc = QColor(fill_color)
        if alpha < 1.0:
            fc.setAlphaF(alpha)
        pen = Qt.NoPen
        if border_color:
            bc = QColor(border_color)
            pen = QPen(bc, border_width)
        self.entities.append({
            'type': 'polygon',
            'pts': pts_arr,
            'brush': QBrush(fc),
            'pen': pen,
            'label': label
        })

    def add_marker(self, x: float, y: float, shape='+', color='#ef4444', size=8, width=1.5, fill_color=None, label=None):
        """マーカー（原点、穴中心、タブ位置など）を追加"""
        c = QColor(color)
        pen = QPen(c, width)
        brush = QBrush(QColor(fill_color)) if fill_color else Qt.NoBrush
        self.entities.append({
            'type': 'marker',
            'x': float(x),
            'y': float(y),
            'shape': shape,
            'size': size,
            'pen': pen,
            'brush': brush,
            'label': label
        })

    def add_arrow(self, p1, p2, color='#ef4444', width=1.5, head_size=9, label=None):
        """切削方向矢印を追加"""
        dx = float(p2[0] - p1[0])
        dy = float(p2[1] - p1[1])
        length = math.hypot(dx, dy)
        if length < 1e-4:
            return
        self.entities.append({
            'type': 'arrow',
            'p1': (float(p1[0]), float(p1[1])),
            'p2': (float(p2[0]), float(p2[1])),
            'dx': dx / length,
            'dy': dy / length,
            'pen': QPen(QColor(color), width),
            'brush': QBrush(QColor(color)),
            'head_size': head_size,
            'label': label
        })

    def add_circle(self, cx: float, cy: float, r: float, color='#ef4444', width=1.0, fill_color=None, label=None):
        """ワールド座標 (cx, cy) に半径 r の円（穴など）を追加"""
        pen = QPen(QColor(color), width)
        brush = QBrush(QColor(fill_color)) if fill_color else Qt.NoBrush
        self.entities.append({
            'type': 'circle',
            'cx': float(cx),
            'cy': float(cy),
            'r': float(r),
            'pen': pen,
            'brush': brush,
            'label': label
        })

    def add_text(self, x: float, y: float, text: str, color='#ffffff', size=9, align='center', bold=True, label=None, strokes=None, stroke_width_mm=None):
        """ワールド座標 (x, y) にテキスト注記を追加（複数行対応 / strokes単線ベクターフォント対応）"""
        pen = QPen(QColor(color), 1.0)
        self.entities.append({
            'type': 'text',
            'x': float(x),
            'y': float(y),
            'text': str(text),
            'color': QColor(color),
            'pen': pen,
            'brush': QBrush(QColor(color)),
            'size': int(size),
            'align': align,
            'bold': bold,
            'label': label,
            'strokes': strokes,
            'stroke_width_mm': float(stroke_width_mm) if stroke_width_mm is not None else None
        })

    def set_title(self, title: str):
        self.title = title

    def set_warnings(self, warnings):
        self.warnings = list(warnings) if warnings else []

    def set_labels(self, x_label="X (mm)", y_label="Y (mm)"):
        self.x_label = x_label
        self.y_label = y_label

    def set_custom_limits(self, xlim, ylim):
        self.custom_limits = (xlim, ylim)

    # ==========================================
    # レイヤー表示・非表示 API
    # ==========================================
    def toggle_layer(self, label: str):
        """指定レイヤーの表示・非表示をトグル"""
        if not label:
            return
        if label in self.hidden_layers:
            self.hidden_layers.remove(label)
        else:
            self.hidden_layers.add(label)
        self.layers_changed.emit()
        self.update()

    def set_layer_visible(self, label: str, visible: bool):
        """指定レイヤーの表示状態を設定"""
        if not label:
            return
        if visible:
            self.hidden_layers.discard(label)
        else:
            self.hidden_layers.add(label)
        self.layers_changed.emit()
        self.update()

    def is_layer_visible(self, label: str) -> bool:
        """指定レイヤーが表示中かどうか"""
        return label not in self.hidden_layers

    def show_all_layers(self):
        """全レイヤーを表示"""
        if self.hidden_layers:
            self.hidden_layers.clear()
            self.layers_changed.emit()
            self.update()

    def hide_all_layers(self):
        """全レイヤーを非表示"""
        for e in self.entities:
            lbl = e.get('label')
            if lbl:
                self.hidden_layers.add(lbl)
        self.layers_changed.emit()
        self.update()

    def get_available_layers(self):
        """現在登録されているレイヤー名（ラベル）の一覧を登録順で取得"""
        layers = []
        for e in self.entities:
            lbl = e.get('label')
            if lbl and lbl not in layers:
                layers.append(lbl)
        return layers

    def _is_entity_visible(self, e):
        """エンティティが表示対象かどうか判定"""
        lbl = e.get('label')
        if lbl and lbl in self.hidden_layers:
            return False
        return True

    # ==========================================
    # 視点自動調整 (Fit to Data)
    # ==========================================
    def fit_to_data(self, margin=0.88):
        """全エンティティが画面内に収まるよう pan と scale を自動計算"""
        if self.custom_limits:
            (xmin, xmax), (ymin, ymax) = self.custom_limits
        else:
            all_pts = []
            for e in self.entities:
                if e['type'] in ('polyline', 'polygon'):
                    all_pts.append(e['pts'])
                elif e['type'] == 'marker':
                    all_pts.append(np.array([[e['x'], e['y']]]))
                elif e['type'] == 'arrow':
                    all_pts.append(np.array([e['p1'], e['p2']]))
                elif e['type'] == 'circle':
                    cx, cy, r = e['cx'], e['cy'], e['r']
                    all_pts.append(np.array([[cx - r, cy - r], [cx + r, cy + r]]))
                elif e['type'] == 'text':
                    if e.get('strokes'):
                        s_pts = [p for stroke in e['strokes'] for p in stroke]
                        if s_pts:
                            all_pts.append(np.array(s_pts))
                        else:
                            all_pts.append(np.array([[e['x'], e['y']]]))
                    else:
                        all_pts.append(np.array([[e['x'], e['y']]]))

            if not all_pts:
                self.pan_x = 0.0
                self.pan_y = 0.0
                self.scale = 2.0
                self.update()
                return

            stacked = np.vstack(all_pts)
            xmin, ymin = np.min(stacked[:, 0]), np.min(stacked[:, 1])
            xmax, ymax = np.max(stacked[:, 0]), np.max(stacked[:, 1])

        range_x = max(float(xmax - xmin), 1.0)
        range_y = max(float(ymax - ymin), 1.0)
        self.pan_x = (float(xmin) + float(xmax)) / 2.0
        self.pan_y = (float(ymin) + float(ymax)) / 2.0

        vw, vh = self._viewport_size()
        w = max(vw, 100)
        h = max(vh, 100)
        scale_x = (w * margin) / range_x
        scale_y = (h * margin) / range_y
        self.scale = max(min(scale_x, scale_y), 0.01)
        self.update()

    def reset_view(self):
        """視点ズームをリセットして再フィット"""
        self.user_zoomed = False
        self.custom_limits = None
        self.fit_to_data()

    # ==========================================
    # マウス操作イベント
    # ==========================================
    def wheelEvent(self, event):
        """カーソル位置中心のマウスホイールズーム"""
        factor = 1.15 if event.angleDelta().y() > 0 else 1.0 / 1.15
        new_scale = max(min(self.scale * factor, 150.0), 0.005)

        # カーソル下のワールド座標を維持
        mx = event.position().x()
        my = event.position().y()
        wx, wy = self.screen_to_world(mx, my)

        self.scale = new_scale
        self.pan_x = wx - (mx - self.width() / 2.0) / self.scale
        self.pan_y = wy + (my - self.height() / 2.0) / self.scale
        self.user_zoomed = True
        self.update()

    def mousePressEvent(self, event):
        # 凡例クリックによるレイヤートグル (左クリック)
        if event.button() == Qt.LeftButton and self.show_legend:
            pos = event.position()
            for rect, lbl in self.legend_items_rects:
                if rect.contains(pos):
                    self.toggle_layer(lbl)
                    event.accept()
                    return

        """中ボタン / 右ボタン でパン開始"""
        if event.button() in (Qt.MiddleButton, Qt.RightButton) or (event.button() == Qt.LeftButton and event.modifiers() & (Qt.ShiftModifier | Qt.ControlModifier)):
            self.is_panning = True
            self.last_mouse_pos = event.position()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()

    def mouseMoveEvent(self, event):
        """パン操作 & カーソル座標追従 & 凡例ホバー処理"""
        pos = event.position()
        self.cursor_world_x, self.cursor_world_y = self.screen_to_world(pos.x(), pos.y())

        # 凡例ホバー判定
        hovered_lbl = None
        if self.show_legend and not self.is_panning:
            for rect, lbl in self.legend_items_rects:
                if rect.contains(pos):
                    hovered_lbl = lbl
                    break

        if hovered_lbl != self.hovered_legend_label:
            self.hovered_legend_label = hovered_lbl
            if hovered_lbl is not None:
                self.setCursor(Qt.PointingHandCursor)
            elif not self.is_panning:
                self.setCursor(Qt.ArrowCursor)
            self.update()

        if self.is_panning and self.last_mouse_pos is not None:
            dx = pos.x() - self.last_mouse_pos.x()
            dy = pos.y() - self.last_mouse_pos.y()
            self.pan_x -= dx / self.scale
            self.pan_y += dy / self.scale
            self.last_mouse_pos = pos
            self.user_zoomed = True
            self.update()
        else:
            self.update()

    def leaveEvent(self, event):
        """ウィジェット外へマウスが出たときのホバー解除"""
        if self.hovered_legend_label is not None:
            self.hovered_legend_label = None
            self.setCursor(Qt.ArrowCursor)
            self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.is_panning:
            self.is_panning = False
            self.last_mouse_pos = None
            self.setCursor(Qt.ArrowCursor)
            event.accept()

    def mouseDoubleClickEvent(self, event):
        """ダブルクリックで視点フィット"""
        self.reset_view()
        event.accept()

    # ==========================================
    # 描画メイン (paintEvent)
    # ==========================================
    def paintEvent(self, event):
        painter = QPainter(self)
        self._render_to_painter(painter)
        painter.end()

    def _render_to_painter(self, painter: QPainter):
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        # 1. 背景
        w, h = self._viewport_size()
        painter.fillRect(QRectF(0, 0, w, h), self.bg_color)

        # 2. グリッド & 原点軸
        if self.show_grid:
            self._draw_grid_and_axes(painter)

        # 3. エンティティ描画 (ポリゴン -> ポリライン -> マーカー -> 矢印)
        self._draw_entities(painter)

        # 4. HUD オーバレイ (タイトル、警告、凡例、ルーラー、座標情報)
        self._draw_hud(painter)

    def _draw_grid_and_axes(self, painter: QPainter):
        """適応型CADグリッドと座標軸の描画（キリのいい 1, 5, 10 体系 & 目盛りラベル付き）"""
        w, h = self._viewport_size()
        wx_min, wy_max = self.screen_to_world(0, 0)
        wx_max, wy_min = self.screen_to_world(w, h)

        # 画面ピクセル長が 50px〜150px になるキリの良いグリッド幅を決定 (1, 5, 10 体系: 1, 5, 10, 50, 100, 500...)
        target_step_px = 80.0
        target_step_mm = target_step_px / max(self.scale, 1e-4)

        exp = math.floor(math.log10(max(target_step_mm, 1e-3)))
        base = target_step_mm / (10 ** exp)
        if base < 2.2:
            step = 1.0 * (10 ** exp)
        elif base < 7.0:
            step = 5.0 * (10 ** exp)
        else:
            step = 10.0 * (10 ** exp)

        self.current_grid_step = step

        # 原点軸のスクリーン座標
        sx_origin, sy_origin = self.world_to_screen(0, 0)

        # グリッド描画
        painter.setPen(QPen(self.grid_color, 1.0, Qt.SolidLine))
        start_x = math.floor(wx_min / step) * step
        curr_x = start_x
        while curr_x <= wx_max + step * 0.1:
            sx, _ = self.world_to_screen(curr_x, 0)
            painter.drawLine(int(sx), 0, int(sx), h)
            curr_x += step

        start_y = math.floor(wy_min / step) * step
        curr_y = start_y
        while curr_y <= wy_max + step * 0.1:
            _, sy = self.world_to_screen(0, curr_y)
            painter.drawLine(0, int(sy), w, int(sy))
            curr_y += step

        # 原点軸 (X=0, Y=0)
        if self.show_axes:
            axis_pen = QPen(self.axis_color, 1.2, Qt.DashLine)
            painter.setPen(axis_pen)
            if 0 <= sx_origin <= w:
                painter.drawLine(int(sx_origin), 0, int(sx_origin), h)
            if 0 <= sy_origin <= h:
                painter.drawLine(0, int(sy_origin), w, int(sy_origin))

        # 目盛り数値ラベル (X軸・Y軸)
        label_color = QColor(self.subtext_color)
        label_color.setAlpha(150)
        painter.setPen(label_color)
        painter.setFont(QFont("Arial", 8))
        fm = painter.fontMetrics()

        # X目盛りラベル (X軸交差付近、または画面下端付近に配置)
        lbl_y = int(min(max(sy_origin + 14, 25), h - 28))
        curr_x = start_x
        while curr_x <= wx_max + step * 0.1:
            sx, _ = self.world_to_screen(curr_x, 0)
            in_hud_x = (sx < 290 and lbl_y > h - 45)
            in_title_x = (sx < 220 and lbl_y < 55)
            if 30 <= sx <= w - 30 and not in_hud_x and not in_title_x:
                val_str = f"{int(round(curr_x))}" if step >= 1.0 else f"{curr_x:.1f}"
                tw = fm.horizontalAdvance(val_str)
                painter.drawText(int(sx - tw / 2.0), lbl_y, val_str)
            curr_x += step

        # Y目盛りラベル (Y軸交差付近、または画面左端付近に配置)
        lbl_x = int(min(max(sx_origin - 6, 35), w - 35))
        curr_y = start_y
        while curr_y <= wy_max + step * 0.1:
            _, sy = self.world_to_screen(0, curr_y)
            in_hud_y = (lbl_x < 290 and sy > h - 45)
            in_title_y = (lbl_x < 220 and sy < 55)
            is_origin = (abs(curr_y) < step * 0.1) and (0 <= sx_origin <= w and 0 <= sy_origin <= h)
            if 25 <= sy <= h - 25 and not in_hud_y and not in_title_y and not is_origin:
                val_str = f"{int(round(curr_y))}" if step >= 1.0 else f"{curr_y:.1f}"
                tw = fm.horizontalAdvance(val_str)
                painter.drawText(int(lbl_x - tw), int(sy + fm.ascent() / 2.0 - 1), val_str)
            curr_y += step

    def _draw_entities(self, painter: QPainter):
        """全CAD要素の高速ベクター描画"""
        # 第一パス: 塗りつぶしポリゴン
        for e in self.entities:
            if not self._is_entity_visible(e):
                continue
            if e['type'] == 'polygon':
                pts = e['pts']
                poly = QPolygonF()
                for i in range(len(pts)):
                    sx, sy = self.world_to_screen(pts[i, 0], pts[i, 1])
                    poly.append(QPointF(sx, sy))
                painter.setPen(e['pen'])
                painter.setBrush(e['brush'])
                painter.drawPolygon(poly)

        # 第二パス: 折れ線 (輪郭線・穴・切削パス)
        for e in self.entities:
            if not self._is_entity_visible(e):
                continue
            if e['type'] == 'polyline':
                pts = e['pts']
                if len(pts) < 2:
                    continue
                path = QPainterPath()
                sx, sy = self.world_to_screen(pts[0, 0], pts[0, 1])
                path.moveTo(sx, sy)
                for i in range(1, len(pts)):
                    sx, sy = self.world_to_screen(pts[i, 0], pts[i, 1])
                    path.lineTo(sx, sy)
                w_mm = e.get('width_mm')
                if w_mm is not None and w_mm > 0:
                    pen = QPen(e['pen'])
                    pen.setWidthF(max(0.8, w_mm * self.scale))
                    pen.setCapStyle(Qt.RoundCap)
                    pen.setJoinStyle(Qt.RoundJoin)
                    painter.setPen(pen)
                else:
                    painter.setPen(e['pen'])
                painter.setBrush(Qt.NoBrush)
                painter.drawPath(path)

        # 第三パス: マーカー (中心点、タブ、切削開始点など)
        for e in self.entities:
            if not self._is_entity_visible(e):
                continue
            if e['type'] == 'marker':
                sx, sy = self.world_to_screen(e['x'], e['y'])
                s = e['size']
                painter.setPen(e['pen'])
                painter.setBrush(e['brush'])
                shape = e['shape']
                if shape in ('+', 'cross'):
                    painter.drawLine(int(sx - s), int(sy), int(sx + s), int(sy))
                    painter.drawLine(int(sx), int(sy - s), int(sx), int(sy + s))
                elif shape == 'x':
                    painter.drawLine(int(sx - s), int(sy - s), int(sx + s), int(sy + s))
                    painter.drawLine(int(sx - s), int(sy + s), int(sx + s), int(sy - s))
                elif shape in ('o', 'circle'):
                    painter.drawEllipse(QPointF(sx, sy), s, s)
                elif shape in ('s', 'square'):
                    painter.drawRect(QRectF(sx - s, sy - s, s * 2, s * 2))

        # 第四パス: 矢印 (切削方向)
        for e in self.entities:
            if not self._is_entity_visible(e):
                continue
            if e['type'] == 'arrow':
                p1x, p1y = self.world_to_screen(*e['p1'])
                p2x, p2y = self.world_to_screen(*e['p2'])
                painter.setPen(e['pen'])
                painter.drawLine(QPointF(p1x, p1y), QPointF(p2x, p2y))

                # 矢尻の描画 (p2位置)
                hs = e['head_size']
                dx = e['dx']
                dy = -e['dy']  # スクリーンY反転
                # 法線ベクトル
                nx, ny = -dy, dx
                tip = QPointF(p2x, p2y)
                b1 = QPointF(p2x - hs * dx + (hs * 0.45) * nx, p2y - hs * dy + (hs * 0.45) * ny)
                b2 = QPointF(p2x - hs * dx - (hs * 0.45) * nx, p2y - hs * dy - (hs * 0.45) * ny)
                arrow_poly = QPolygonF([tip, b1, b2])
                painter.setBrush(e['brush'])
                painter.drawPolygon(arrow_poly)

        # 第五パス: 実スケール円 (ネジ穴など)
        for e in self.entities:
            if not self._is_entity_visible(e):
                continue
            if e['type'] == 'circle':
                sx, sy = self.world_to_screen(e['cx'], e['cy'])
                r_px = max(1.0, e['r'] * self.scale)
                painter.setPen(e['pen'])
                painter.setBrush(e['brush'])
                painter.drawEllipse(QPointF(sx, sy), r_px, r_px)

        # 第六パス: テキスト注記 (ジグ刻印など)
        for e in self.entities:
            if not self._is_entity_visible(e):
                continue
            if e['type'] == 'text':
                strokes = e.get('strokes')
                if strokes:
                    # 単線ベクターストロークフォント（頂点・線分データ）
                    # ワールド座標系（mm）で定義されており、エンドミル径そのままの切削幅で描画する
                    sw_mm = e.get('stroke_width_mm')
                    tool_w_px = max(0.8, (sw_mm if (sw_mm is not None and sw_mm > 0) else 2.0) * self.scale)
                    pen = QPen(e['color'], tool_w_px, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
                    painter.setPen(pen)
                    painter.setBrush(Qt.NoBrush)
                    path = QPainterPath()
                    for stroke in strokes:
                        if len(stroke) >= 2:
                            sx0, sy0 = self.world_to_screen(stroke[0][0], stroke[0][1])
                            path.moveTo(sx0, sy0)
                            for pt in stroke[1:]:
                                sx1, sy1 = self.world_to_screen(pt[0], pt[1])
                                path.lineTo(sx1, sy1)
                    painter.drawPath(path)
                else:
                    sx, sy = self.world_to_screen(e['x'], e['y'])
                    # スケールに応じた可読フォントサイズ（ズームしても潰れない適応サイズ）
                    font_pt = max(7, min(14, int(e['size'] * (self.scale ** 0.35))))
                    font = QFont("Arial", font_pt, QFont.Bold if e.get('bold', True) else QFont.Normal)
                    painter.setFont(font)
                    painter.setPen(e['color'])
                    fm = QFontMetrics(font)

                    lines = e['text'].split('\n')
                    line_h = fm.lineSpacing()
                    total_h = len(lines) * line_h
                    start_sy = sy - total_h / 2.0 + fm.ascent()

                    for l_idx, line in enumerate(lines):
                        ly = start_sy + l_idx * line_h
                        lw = fm.horizontalAdvance(line)
                        if e.get('align') == 'center':
                            lx = sx - lw / 2.0
                        elif e.get('align') == 'right':
                            lx = sx - lw
                        else:
                            lx = sx
                        painter.drawText(QPointF(lx, ly), line)

    def _draw_hud(self, painter: QPainter):
        """タイトル、警告バナー、スケールバー、凡例を描画"""
        w, h = self._viewport_size()

        # タイトル (左上)
        if self.title:
            painter.setFont(QFont("Arial", 11, QFont.Bold))
            painter.setPen(self.text_color)
            painter.drawText(16, 26, self.title)

        # 軸ラベル (左上サブタイトル)
        painter.setFont(QFont("Arial", 8))
        painter.setPen(self.subtext_color)
        sub_info = f"Axes: {self.x_label} / {self.y_label}"
        painter.drawText(16, 42, sub_info)

        # 警告バナー (上部中央)
        if self.warnings:
            warn_text = "⚠️ " + " / ".join(self.warnings)
            painter.setFont(QFont("Arial", 10, QFont.Bold))
            fm = painter.fontMetrics()
            tw = fm.horizontalAdvance(warn_text)
            rect_w = tw + 28
            rx = (w - rect_w) / 2.0
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(220, 38, 38, 220))
            painter.drawRoundedRect(QRectF(rx, 10, rect_w, 28), 6, 6)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(QRectF(rx, 10, rect_w, 28), Qt.AlignCenter, warn_text)

        # スケールバー & カーソル座標 & グリッド幅 (左下)
        if self.show_ruler:
            step = getattr(self, 'current_grid_step', 100.0)
            ruler_mm = step
            ruler_px = ruler_mm * self.scale
            by = h - 18
            bx = 16
            painter.setPen(QPen(self.subtext_color, 2))
            painter.drawLine(bx, by, int(bx + ruler_px), by)
            painter.drawLine(bx, by - 4, bx, by + 4)
            painter.drawLine(int(bx + ruler_px), by - 4, int(bx + ruler_px), by + 4)
            painter.setFont(QFont("Arial", 8))
            painter.setPen(self.subtext_color)
            step_str = f"{ruler_mm:.0f} mm" if ruler_mm >= 1.0 else f"{ruler_mm:.1f} mm"
            painter.drawText(int(bx + ruler_px + 8), by + 4, step_str)

            coord_str = f"X: {self.cursor_world_x:+.1f} mm  |  Y: {self.cursor_world_y:+.1f} mm  |  Grid: {step_str}  (Zoom: {self.scale * 100:.0f}%)"
            painter.drawText(bx, by - 12, coord_str)

        # 凡例 (右上) - インタラクティブレイヤー切り替え対応
        self.legend_items_rects = []
        if self.show_legend:
            labels_dict = {}
            for e in self.entities:
                lbl = e.get('label')
                if lbl and lbl not in labels_dict:
                    labels_dict[lbl] = e

            if labels_dict:
                painter.setFont(QFont("Arial", 8))
                fm = painter.fontMetrics()
                item_h = 20
                max_w = 0
                for lbl in labels_dict.keys():
                    max_w = max(max_w, fm.horizontalAdvance(lbl))

                # チェックボックス(14px) + アイコン(16px) + 余白
                box_w = max_w + 68
                box_h = len(labels_dict) * item_h + 14
                box_x = w - box_w - 14
                box_y = 14
                self.legend_rect = QRectF(box_x, box_y, box_w, box_h)

                # 半透明背景
                painter.setPen(QPen(QColor(63, 63, 70, 160), 1))
                painter.setBrush(QBrush(QColor(24, 24, 27, 215)))
                painter.drawRoundedRect(self.legend_rect, 6, 6)

                curr_y = box_y + 8
                for lbl, e in labels_dict.items():
                    item_rect = QRectF(box_x + 3, curr_y, box_w - 6, item_h)
                    self.legend_items_rects.append((item_rect, lbl))

                    is_visible = self.is_layer_visible(lbl)
                    is_hovered = (self.hovered_legend_label == lbl)

                    # ホバー時ハイライト
                    if is_hovered:
                        painter.setPen(Qt.NoPen)
                        painter.setBrush(QColor(255, 255, 255, 28))
                        painter.drawRoundedRect(item_rect, 3, 3)

                    center_y = curr_y + item_h / 2.0

                    # 1. チェックボックス描画 (幅11px, 高さ11px)
                    chk_size = 11.0
                    chk_x = box_x + 8.0
                    chk_y = center_y - chk_size / 2.0
                    chk_rect = QRectF(chk_x, chk_y, chk_size, chk_size)

                    if is_visible:
                        painter.setPen(QPen(QColor("#3b82f6"), 1.2))
                        painter.setBrush(QBrush(QColor("#2563eb")))
                        painter.drawRoundedRect(chk_rect, 2, 2)
                        # 白のチェックマーク ✓
                        painter.setPen(QPen(QColor("#ffffff"), 1.6))
                        p_check = QPainterPath()
                        p_check.moveTo(chk_x + 2.5, chk_y + 5.5)
                        p_check.lineTo(chk_x + 4.8, chk_y + 8.2)
                        p_check.lineTo(chk_x + 8.5, chk_y + 2.8)
                        painter.drawPath(p_check)
                    else:
                        painter.setPen(QPen(QColor("#71717a"), 1.2))
                        painter.setBrush(QBrush(QColor("#27272a")))
                        painter.drawRoundedRect(chk_rect, 2, 2)

                    # 2. アイコン描画
                    ix = box_x + 25.0
                    alpha_factor = 1.0 if is_visible else 0.30

                    icon_pen = QPen(e.get('pen', QColor(e.get('color', '#ffffff'))))
                    col = icon_pen.color()
                    col.setAlphaF(max(0.0, min(1.0, col.alphaF() * alpha_factor)))
                    icon_pen.setColor(col)

                    if e['type'] == 'polyline':
                        painter.setPen(icon_pen)
                        painter.drawLine(QPointF(ix, center_y), QPointF(ix + 14.0, center_y))
                    elif e['type'] == 'polygon':
                        icon_brush = QBrush(e.get('brush', Qt.NoBrush))
                        b_col = icon_brush.color()
                        b_col.setAlphaF(max(0.0, min(1.0, b_col.alphaF() * alpha_factor)))
                        icon_brush.setColor(b_col)
                        painter.setPen(icon_pen)
                        painter.setBrush(icon_brush)
                        painter.drawRect(QRectF(ix, center_y - 4.0, 14.0, 8.0))
                    elif e['type'] == 'circle':
                        painter.setPen(icon_pen)
                        painter.setBrush(e.get('brush', Qt.NoBrush))
                        painter.drawEllipse(QRectF(ix + 3.0, center_y - 3.5, 7.0, 7.0))
                    elif e['type'] == 'text':
                        painter.setPen(icon_pen)
                        t_font = QFont("Arial", 8, QFont.Bold)
                        painter.setFont(t_font)
                        painter.drawText(QRectF(ix, center_y - 6.0, 14.0, 12.0), Qt.AlignCenter, "T")
                    elif e['type'] == 'marker':
                        m_brush = QBrush(e.get('brush', Qt.NoBrush))
                        b_col = m_brush.color()
                        b_col.setAlphaF(max(0.0, min(1.0, b_col.alphaF() * alpha_factor)))
                        m_brush.setColor(b_col)
                        painter.setPen(icon_pen)
                        painter.setBrush(m_brush)
                        painter.drawEllipse(QRectF(ix + 3.0, center_y - 3.5, 7.0, 7.0))
                    elif e['type'] == 'arrow':
                        painter.setPen(icon_pen)
                        painter.drawLine(QPointF(ix, center_y), QPointF(ix + 14.0, center_y))

                    # 3. ラベルテキスト描画
                    text_x = box_x + 44.0
                    text_y = center_y + 4.0
                    if is_visible:
                        painter.setPen(self.text_color)
                        painter.drawText(QPointF(text_x, text_y), lbl)
                    else:
                        # 非表示時はグレーアウト & 取り消し線
                        painter.setPen(QColor(130, 130, 138))
                        painter.drawText(QPointF(text_x, text_y), lbl)
                        text_w = fm.horizontalAdvance(lbl)
                        painter.setPen(QPen(QColor(130, 130, 138), 1.0))
                        painter.drawLine(QPointF(text_x, center_y), QPointF(text_x + text_w, center_y))

                    curr_y += item_h
        else:
            self.legend_rect = None

    # ==========================================
    # 2D 図面書き出し API (DXF / PNG / SVG)
    # ==========================================
    def _visible_entities(self):
        return [
            e for e in self.entities
            if not (e.get('label') and e.get('label') in self.hidden_layers)
        ]

    def _compute_visible_bounds(self):
        xs, ys = [], []
        for e in self._visible_entities():
            et = e.get('type')
            if et in ('polyline', 'polygon'):
                pts = e['pts']
                if len(pts) > 0:
                    xs.extend(pts[:, 0].tolist())
                    ys.extend(pts[:, 1].tolist())
            elif et == 'circle':
                xs.extend([e['cx'] - e['r'], e['cx'] + e['r']])
                ys.extend([e['cy'] - e['r'], e['cy'] + e['r']])
            elif et == 'marker':
                xs.append(e['x'])
                ys.append(e['y'])
            elif et == 'arrow':
                xs.extend([e['p1'][0], e['p2'][0]])
                ys.extend([e['p1'][1], e['p2'][1]])
            elif et == 'text':
                xs.append(e['x'])
                ys.append(e['y'])
        if not xs or not ys:
            return (-100.0, -100.0, 100.0, 100.0)
        return (float(min(xs)), float(min(ys)), float(max(xs)), float(max(ys)))

    def export_png(self, filepath: str, width: int = 2800, height: int = 1400):
        """現在描画されている2D図面を高解像度 PNG として書き出す。"""
        saved_state = (self.pan_x, self.pan_y, self.scale, self._export_size)
        try:
            self._export_size = (int(width), int(height))
            self.fit_to_data(margin=0.88)
            img = QImage(int(width), int(height), QImage.Format_ARGB32)
            img.fill(self.bg_color)
            painter = QPainter(img)
            self._render_to_painter(painter)
            painter.end()
            if not img.save(filepath, "PNG"):
                raise IOError(f"PNG保存に失敗しました: {filepath}")
        finally:
            self.pan_x, self.pan_y, self.scale, self._export_size = saved_state
            self.update()

    def export_dxf(self, filepath: str):
        """現在描画されている2D図面を 1:1 (mm) スケールの DXF として書き出す。"""
        import ezdxf

        doc = ezdxf.new('R2010')
        msp = doc.modelspace()
        if 'DASHED' not in doc.linetypes:
            try:
                doc.linetypes.add('DASHED', pattern=[0.6, 0.4, -0.2], description='Dashed')
            except Exception:
                pass

        xmin, ymin, xmax, ymax = self._compute_visible_bounds()
        span_diag = max(math.hypot(xmax - xmin, ymax - ymin), 10.0)
        marker_r = max(2.0, min(15.0, span_diag * 0.004))

        def _sanitize_layer(label):
            if not label:
                return "PLANFORM"
            # Remove parenthesized Japanese or illegal DXF layer chars while keeping readability
            clean = re.sub(r'[<>\\/"\':;?*|=,\s]+', '_', str(label).strip())
            clean = re.sub(r'_+', '_', clean).strip('_')
            return clean[:60] if clean else "PLANFORM"

        def _ensure_layer(layer_name, qcolor: QColor):
            if layer_name not in doc.layers:
                try:
                    rgb = (qcolor.red(), qcolor.green(), qcolor.blue())
                    lay = doc.layers.add(layer_name)
                    lay.rgb = rgb
                except Exception:
                    try:
                        doc.layers.add(layer_name)
                    except Exception:
                        pass

        for e in self._visible_entities():
            et = e.get('type')
            layer_name = _sanitize_layer(e.get('label'))
            pen = e.get('pen')
            brush = e.get('brush')
            qcol = QColor("#e2e8f0")
            if isinstance(pen, QPen) and pen.style() != Qt.NoPen:
                qcol = pen.color()
            elif isinstance(brush, QBrush) and brush.style() != Qt.NoBrush:
                qcol = brush.color()
            _ensure_layer(layer_name, qcol)

            dxf_attr = {'layer': layer_name}
            if isinstance(pen, QPen) and pen.style() in (Qt.DashLine, Qt.DashDotLine, Qt.DotLine) and 'DASHED' in doc.linetypes:
                dxf_attr['linetype'] = 'DASHED'

            if et == 'polygon':
                pts = [(float(pt[0]), float(pt[1])) for pt in e['pts']]
                if len(pts) >= 3:
                    msp.add_lwpolyline(pts, close=True, dxfattribs=dxf_attr)
            elif et == 'polyline':
                pts = [(float(pt[0]), float(pt[1])) for pt in e['pts']]
                if len(pts) >= 2:
                    msp.add_lwpolyline(pts, close=False, dxfattribs=dxf_attr)
            elif et == 'circle':
                msp.add_circle((float(e['cx']), float(e['cy'])), float(e['r']), dxfattribs=dxf_attr)
            elif et == 'marker':
                mx, my = float(e['x']), float(e['y'])
                sh = e.get('shape', '+')
                if sh == 'x':
                    msp.add_line((mx - marker_r, my - marker_r), (mx + marker_r, my + marker_r), dxfattribs=dxf_attr)
                    msp.add_line((mx - marker_r, my + marker_r), (mx + marker_r, my - marker_r), dxfattribs=dxf_attr)
                elif sh == 'o':
                    msp.add_circle((mx, my), marker_r, dxfattribs=dxf_attr)
                else:
                    msp.add_line((mx - marker_r, my), (mx + marker_r, my), dxfattribs=dxf_attr)
                    msp.add_line((mx, my - marker_r), (mx, my + marker_r), dxfattribs=dxf_attr)
            elif et == 'text':
                strokes = e.get('strokes')
                if strokes:
                    for st in strokes:
                        if len(st) >= 2:
                            msp.add_lwpolyline([(float(p[0]), float(p[1])) for p in st], close=False, dxfattribs=dxf_attr)
                elif e.get('text'):
                    mt = msp.add_mtext(str(e['text']), dxfattribs={'layer': layer_name, 'char_height': max(5.0, span_diag * 0.008)})
                    mt.set_location((float(e['x']), float(e['y'])))

        doc.saveas(filepath)

    def export_svg(self, filepath: str, width: int = 2400, height: int = 1200):
        """現在描画されている2D図面をベクター SVG として書き出す。"""
        xmin, ymin, xmax, ymax = self._compute_visible_bounds()
        range_x = max(xmax - xmin, 1.0)
        range_y = max(ymax - ymin, 1.0)
        cx = 0.5 * (xmin + xmax)
        cy = 0.5 * (ymin + ymax)
        margin = 0.88
        scale = min((width * margin) / range_x, (height * margin) / range_y)

        def to_svg(x, y):
            return (width / 2.0 + (x - cx) * scale, height / 2.0 - (y - cy) * scale)

        def qcol_hex(c: QColor):
            return f"#{c.red():02x}{c.green():02x}{c.blue():02x}"

        lines = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
            f'  <rect x="0" y="0" width="{width}" height="{height}" fill="{qcol_hex(self.bg_color)}"/>',
        ]

        # Origin axes
        ox, oy = to_svg(0.0, 0.0)
        ax_col = qcol_hex(self.axis_color)
        if 0 <= ox <= width:
            lines.append(f'  <line x1="{ox:.2f}" y1="0" x2="{ox:.2f}" y2="{height}" stroke="{ax_col}" stroke-opacity="0.45" stroke-width="1.2" stroke-dasharray="6,4"/>')
        if 0 <= oy <= height:
            lines.append(f'  <line x1="0" y1="{oy:.2f}" x2="{width}" y2="{oy:.2f}" stroke="{ax_col}" stroke-opacity="0.45" stroke-width="1.2" stroke-dasharray="6,4"/>')

        for e in self._visible_entities():
            et = e.get('type')
            if et == 'polygon':
                pts_str = " ".join(f"{sx:.2f},{sy:.2f}" for sx, sy in (to_svg(pt[0], pt[1]) for pt in e['pts']))
                brush = e.get('brush', Qt.NoBrush)
                pen = e.get('pen', Qt.NoPen)
                fill_hex = qcol_hex(brush.color()) if isinstance(brush, QBrush) and brush.style() != Qt.NoBrush else "none"
                fill_op = f"{brush.color().alphaF():.3f}" if isinstance(brush, QBrush) and brush.style() != Qt.NoBrush else "0"
                stroke_hex = qcol_hex(pen.color()) if isinstance(pen, QPen) and pen.style() != Qt.NoPen else "none"
                stroke_w = f"{max(0.6, pen.widthF()):.2f}" if isinstance(pen, QPen) and pen.style() != Qt.NoPen else "0"
                lines.append(f'  <polygon points="{pts_str}" fill="{fill_hex}" fill-opacity="{fill_op}" stroke="{stroke_hex}" stroke-width="{stroke_w}"/>')
            elif et == 'polyline':
                pts_str = " ".join(f"{sx:.2f},{sy:.2f}" for sx, sy in (to_svg(pt[0], pt[1]) for pt in e['pts']))
                pen = e['pen']
                dash = ' stroke-dasharray="8,4"' if pen.style() in (Qt.DashLine, Qt.DashDotLine, Qt.DotLine) else ''
                w_mm = e.get('width_mm')
                if w_mm is not None and w_mm > 0:
                    stroke_w = max(0.8, w_mm * scale)
                    cap_attrs = ' stroke-linecap="round" stroke-linejoin="round"'
                else:
                    stroke_w = max(0.8, pen.widthF())
                    cap_attrs = ''
                lines.append(f'  <polyline points="{pts_str}" fill="none" stroke="{qcol_hex(pen.color())}" stroke-opacity="{pen.color().alphaF():.3f}" stroke-width="{stroke_w:.2f}"{cap_attrs}{dash}/>')
            elif et == 'text':
                strokes = e.get('strokes')
                if strokes:
                    sw_mm = e.get('stroke_width_mm')
                    sw_px = max(0.8, (sw_mm if (sw_mm is not None and sw_mm > 0) else 2.0) * scale)
                    col_hex = qcol_hex(e['color'])
                    for st in strokes:
                        if len(st) >= 2:
                            pts_str = " ".join(f"{sx:.2f},{sy:.2f}" for sx, sy in (to_svg(pt[0], pt[1]) for pt in st))
                            lines.append(f'  <polyline points="{pts_str}" fill="none" stroke="{col_hex}" stroke-width="{sw_px:.2f}" stroke-linecap="round" stroke-linejoin="round"/>')
            elif et == 'circle':
                sx, sy = to_svg(e['cx'], e['cy'])
                sr = max(0.5, e['r'] * scale)
                pen = e['pen']
                lines.append(f'  <circle cx="{sx:.2f}" cy="{sy:.2f}" r="{sr:.2f}" fill="none" stroke="{qcol_hex(pen.color())}" stroke-width="{max(0.8, pen.widthF()):.2f}"/>')
            elif et == 'marker':
                sx, sy = to_svg(e['x'], e['y'])
                sz = float(e.get('size', 6))
                col = qcol_hex(e['pen'].color())
                sh = e.get('shape', '+')
                if sh == 'x':
                    lines.append(f'  <line x1="{sx-sz:.2f}" y1="{sy-sz:.2f}" x2="{sx+sz:.2f}" y2="{sy+sz:.2f}" stroke="{col}" stroke-width="1.5"/>')
                    lines.append(f'  <line x1="{sx-sz:.2f}" y1="{sy+sz:.2f}" x2="{sx+sz:.2f}" y2="{sy-sz:.2f}" stroke="{col}" stroke-width="1.5"/>')
                elif sh == 'o':
                    lines.append(f'  <circle cx="{sx:.2f}" cy="{sy:.2f}" r="{sz/2:.2f}" fill="none" stroke="{col}" stroke-width="1.5"/>')
                else:
                    lines.append(f'  <line x1="{sx-sz:.2f}" y1="{sy:.2f}" x2="{sx+sz:.2f}" y2="{sy:.2f}" stroke="{col}" stroke-width="1.5"/>')
                    lines.append(f'  <line x1="{sx:.2f}" y1="{sy-sz:.2f}" x2="{sx:.2f}" y2="{sy+sz:.2f}" stroke="{col}" stroke-width="1.5"/>')

        if self.title:
            lines.append(f'  <text x="24" y="38" fill="{qcol_hex(self.text_color)}" font-family="Arial, sans-serif" font-size="22" font-weight="bold">{_xml_escape.escape(self.title)}</text>')
        lines.append('</svg>')
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write("\n".join(lines))

    def export_drawing(self, filepath: str):
        """拡張子 (.dxf / .png / .svg) に応じて2D図面を書き出す。"""
        ext = os.path.splitext(filepath)[1].lower()
        if ext == '.dxf':
            self.export_dxf(filepath)
        elif ext == '.svg':
            self.export_svg(filepath)
        elif ext in ('.png', '.jpg', '.jpeg'):
            self.export_png(filepath)
        else:
            self.export_dxf(filepath + '.dxf')
