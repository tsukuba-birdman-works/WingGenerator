"""
RibCAD2DWidget - 超軽量・高レスポンスな 2D CAD プレビューウィジェット
Matplotlibの代わりに QPainter を使用して 60FPS の滑らかな描画、パン、ズームを実現。
"""

import math
import numpy as np
from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import (
    QPainter, QColor, QPen, QBrush, QFont, QPainterPath, QPolygonF
)
from PySide6.QtWidgets import QWidget


class RibCAD2DWidget(QWidget):
    """
    QPainter ベースの 2D CAD / CAM プレビューウィジェット。
    - パン (中ボタン/右ボタンドラッグ)
    - ズーム (マウスホイール、カーソル位置中心)
    - 視点リセット (ダブルクリック / reset_view)
    - 適応型CADグリッド、原点軸、スケールバー、凡例、警告バナー
    """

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

        # 表示設定
        self.show_grid = True
        self.show_axes = True
        self.show_legend = True
        self.show_ruler = True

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
    def world_to_screen(self, x: float, y: float):
        """ワールド座標 (mm) をスクリーン座標 (px) に変換"""
        sx = self.width() / 2.0 + (x - self.pan_x) * self.scale
        sy = self.height() / 2.0 - (y - self.pan_y) * self.scale
        return sx, sy

    def screen_to_world(self, sx: float, sy: float):
        """スクリーン座標 (px) をワールド座標 (mm) に変換"""
        wx = (sx - self.width() / 2.0) / self.scale + self.pan_x
        wy = -(sy - self.height() / 2.0) / self.scale + self.pan_y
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

    def add_polyline(self, pts, color, width=1.5, style=Qt.SolidLine, alpha=1.0, label=None):
        """折れ線・輪郭線を追加"""
        if pts is None or len(pts) < 2:
            return
        pts_arr = np.asarray(pts, dtype=np.float64)
        if pts_arr.ndim != 2 or pts_arr.shape[1] < 2:
            return
        c = QColor(color)
        if alpha < 1.0:
            c.setAlphaF(alpha)
        self.entities.append({
            'type': 'polyline',
            'pts': pts_arr,
            'pen': QPen(c, width, style),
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

        w = max(self.width(), 100)
        h = max(self.height(), 100)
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
        """中ボタン / 右ボタン でパン開始"""
        if event.button() in (Qt.MiddleButton, Qt.RightButton) or (event.button() == Qt.LeftButton and event.modifiers() & (Qt.ShiftModifier | Qt.ControlModifier)):
            self.is_panning = True
            self.last_mouse_pos = event.position()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()

    def mouseMoveEvent(self, event):
        """パン操作 & カーソル座標追従"""
        pos = event.position()
        self.cursor_world_x, self.cursor_world_y = self.screen_to_world(pos.x(), pos.y())

        if self.is_panning and self.last_mouse_pos is not None:
            dx = pos.x() - self.last_mouse_pos.x()
            dy = pos.y() - self.last_mouse_pos.y()
            self.pan_x -= dx / self.scale
            self.pan_y += dy / self.scale
            self.last_mouse_pos = pos
            self.user_zoomed = True
            self.update()
        else:
            # カーソル座標表示を更新
            self.update()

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
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        # 1. 背景
        painter.fillRect(self.rect(), self.bg_color)

        # 2. グリッド & 原点軸
        if self.show_grid:
            self._draw_grid_and_axes(painter)

        # 3. エンティティ描画 (ポリゴン -> ポリライン -> マーカー -> 矢印)
        self._draw_entities(painter)

        # 4. HUD オーバレイ (タイトル、警告、凡例、ルーラー、座標情報)
        self._draw_hud(painter)

        painter.end()

    def _draw_grid_and_axes(self, painter: QPainter):
        """適応型CADグリッドと座標軸の描画"""
        w, h = self.width(), self.height()
        wx_min, wy_max = self.screen_to_world(0, 0)
        wx_max, wy_min = self.screen_to_world(w, h)

        # 画面ピクセル長が 40px〜100px になるグリッド幅を決定
        target_step_px = 60.0
        target_step_mm = target_step_px / max(self.scale, 1e-4)

        # キリの良い数値 (1, 2, 5 * 10^n)
        exp = math.floor(math.log10(max(target_step_mm, 1e-3)))
        base = target_step_mm / (10 ** exp)
        if base < 1.5:
            step = 1.0 * (10 ** exp)
        elif base < 3.5:
            step = 2.0 * (10 ** exp)
        elif base < 7.5:
            step = 5.0 * (10 ** exp)
        else:
            step = 10.0 * (10 ** exp)

        # グリッド描画
        painter.setPen(QPen(self.grid_color, 1.0, Qt.SolidLine))
        start_x = math.floor(wx_min / step) * step
        curr_x = start_x
        while curr_x <= wx_max:
            sx, _ = self.world_to_screen(curr_x, 0)
            painter.drawLine(int(sx), 0, int(sx), h)
            curr_x += step

        start_y = math.floor(wy_min / step) * step
        curr_y = start_y
        while curr_y <= wy_max:
            _, sy = self.world_to_screen(0, curr_y)
            painter.drawLine(0, int(sy), w, int(sy))
            curr_y += step

        # 原点軸 (X=0, Y=0)
        if self.show_axes:
            axis_pen = QPen(self.axis_color, 1.0, Qt.DashLine)
            painter.setPen(axis_pen)
            sx_origin, sy_origin = self.world_to_screen(0, 0)
            if 0 <= sx_origin <= w:
                painter.drawLine(int(sx_origin), 0, int(sx_origin), h)
            if 0 <= sy_origin <= h:
                painter.drawLine(0, int(sy_origin), w, int(sy_origin))

    def _draw_entities(self, painter: QPainter):
        """全CAD要素の高速ベクター描画"""
        # 第一パス: 塗りつぶしポリゴン
        for e in self.entities:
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
                painter.setPen(e['pen'])
                painter.setBrush(Qt.NoBrush)
                painter.drawPath(path)

        # 第三パス: マーカー (中心点、タブ、切削開始点など)
        for e in self.entities:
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

    def _draw_hud(self, painter: QPainter):
        """タイトル、警告バナー、スケールバー、凡例を描画"""
        w, h = self.width(), self.height()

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

        # スケールバー & カーソル座標 (左下)
        if self.show_ruler:
            # 50mm または 100mm のバー長をピクセル換算
            ruler_mm = 100.0 if self.scale * 100.0 <= 250.0 else 50.0
            ruler_px = ruler_mm * self.scale
            by = h - 18
            bx = 16
            painter.setPen(QPen(self.subtext_color, 2))
            painter.drawLine(bx, by, int(bx + ruler_px), by)
            painter.drawLine(bx, by - 4, bx, by + 4)
            painter.drawLine(int(bx + ruler_px), by - 4, int(bx + ruler_px), by + 4)
            painter.setFont(QFont("Arial", 8))
            painter.setPen(self.subtext_color)
            painter.drawText(int(bx + ruler_px + 8), by + 4, f"{ruler_mm:.0f} mm")

            coord_str = f"X: {self.cursor_world_x:+.1f} mm  |  Y: {self.cursor_world_y:+.1f} mm  (Zoom: {self.scale * 100:.0f}%)"
            painter.drawText(bx, by - 12, coord_str)

        # 凡例 (右上)
        if self.show_legend:
            labels_dict = {}
            for e in self.entities:
                lbl = e.get('label')
                if lbl and lbl not in labels_dict:
                    labels_dict[lbl] = e

            if labels_dict:
                painter.setFont(QFont("Arial", 8))
                fm = painter.fontMetrics()
                item_h = 18
                max_w = 0
                for lbl in labels_dict.keys():
                    max_w = max(max_w, fm.horizontalAdvance(lbl))
                box_w = max_w + 36
                box_h = len(labels_dict) * item_h + 12
                box_x = w - box_w - 14
                box_y = 14

                # 半透明背景
                painter.setPen(QPen(QColor(63, 63, 70, 160), 1))
                painter.setBrush(QBrush(QColor(24, 24, 27, 210)))
                painter.drawRoundedRect(QRectF(box_x, box_y, box_w, box_h), 4, 4)

                # 各項目描画
                curr_y = box_y + 16
                for lbl, e in labels_dict.items():
                    # アイコン描画
                    ix = box_x + 8
                    iy = curr_y - 4
                    if e['type'] == 'polyline':
                        painter.setPen(e['pen'])
                        painter.drawLine(ix, iy, ix + 14, iy)
                    elif e['type'] == 'polygon':
                        painter.setPen(e['pen'])
                        painter.setBrush(e['brush'])
                        painter.drawRect(ix, iy - 4, 14, 8)
                    elif e['type'] == 'marker':
                        painter.setPen(e['pen'])
                        painter.setBrush(e.get('brush', Qt.NoBrush))
                        painter.drawEllipse(ix + 7, iy, 4, 4)
                    elif e['type'] == 'arrow':
                        painter.setPen(e['pen'])
                        painter.drawLine(ix, iy, ix + 14, iy)

                    painter.setPen(self.text_color)
                    painter.drawText(ix + 20, curr_y, lbl)
                    curr_y += item_h
