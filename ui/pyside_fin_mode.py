#!/usr/bin/env python3
"""
PySide6 (Qt6) による翼端フィン設計ジェネレーター (Wingtip Fin Generator)
ホーナーチップ (Horner)、ウイングレット (Winglet)、エンド板、ドーム形状の3Dモデリング
高速 3D CAD メッシュビューポート搭載 (STL / OBJ / GLB / flow5 出力対応)
"""

import sys
import os
import json
import numpy as np

try:
    from PySide6.QtCore import Qt, QPointF, QRectF, QTimer
    from PySide6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
        QFormLayout, QLabel, QLineEdit, QDoubleSpinBox, QSpinBox, QComboBox,
        QCheckBox, QPushButton, QGroupBox, QScrollArea, QFileDialog,
        QMessageBox, QSplitter, QFrame, QStackedWidget
    )
    from PySide6.QtGui import (
        QFont, QColor, QPainter, QPen, QBrush, QPolygonF, QLinearGradient
    )
    PYSIDE6_AVAILABLE = True
except ImportError:
    PYSIDE6_AVAILABLE = False

from core.fin_engine import WingtipFinEngine


class FinCAD3DWidget(QWidget):
    """
    Qtネイティブ QPainter による 3D メッシュ CAD ビューポート。
    外部OpenGL/VTK等に依存せず、純粋なPySide6 + NumPyベクトル演算により、
    バックフェイスカリング＆深度ソートで滑らかな360度オービット回転、パン、ズームを実現。
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

        # カメラ状態
        self.azim = -45.0       # 水平方位角 (度, 0~360)
        self.elev = 25.0        # 仰角 (度, -89.5~89.5)
        self.dist = 1200.0      # カメラ距離 (mm)
        self.target_dist = 1200.0
        self.pan_x = 0.0        # スクリーンパン X (px)
        self.pan_y = 0.0        # スクリーンパン Y (px)
        self.center = np.array([100.0, 200.0, 0.0])  # 注視中心点 (mm)

        # 表示フラグ
        self.show_solid = True
        self.show_wireframe = False
        self.show_main_wing = True
        self.show_spar_line = True

        # メッシュデータ
        self.fin_mesh = None
        self.main_mesh = None
        self.fin_color = QColor(56, 189, 248)  # デフォルト: エレクトリックシアン
        self.style_name = "Horner Upward"

        # マウスドラッグ状態
        self._orbit_active = False
        self._pan_active = False
        self._last_mouse_pos = None

    def set_data(self, fin_mesh, main_mesh=None, color_rgba=None, style_name="Fin"):
        """3Dメッシュデータを更新"""
        self.fin_mesh = fin_mesh
        self.main_mesh = main_mesh
        self.style_name = style_name
        if color_rgba is not None:
            self.fin_color = QColor(int(color_rgba[0]), int(color_rgba[1]), int(color_rgba[2]))

        if fin_mesh is None:
            self.update()
            return

        verts_list = [fin_mesh.vertices]
        if main_mesh is not None:
            verts_list.append(main_mesh.vertices)
        all_v = np.vstack(verts_list)

        min_b = np.min(all_v, axis=0)
        max_b = np.max(all_v, axis=0)
        self.center = (min_b + max_b) * 0.5

        diag = float(np.linalg.norm(max_b - min_b))
        self.target_dist = max(300.0, diag * 1.45)
        if self.dist == 1200.0 or self.dist < 50.0:
            self.dist = self.target_dist

        self.update()

    # --- 視点プリセット ---
    def set_isometric_view(self):
        self.azim = -45.0
        self.elev = 25.0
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

    # --- 表示切替 ---
    def set_show_solid(self, show: bool):
        self.show_solid = show
        self.update()

    def set_show_wireframe(self, show: bool):
        self.show_wireframe = show
        self.update()

    def set_show_main_wing(self, show: bool):
        self.show_main_wing = show
        self.update()

    def set_show_spar_line(self, show: bool):
        self.show_spar_line = show
        self.update()

    # --- マウス操作 (ターンテーブル反転仕様) ---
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
                # ユーザー好みのターンテーブル操作感 (右ドラッグでモデルが右旋回)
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
    def _get_camera_basis(self):
        theta = np.radians(self.azim)
        phi = np.radians(self.elev)
        cam_dir = np.array([
            np.cos(phi) * np.sin(theta),
            -np.cos(phi) * np.cos(theta),
            np.sin(phi)
        ])
        cam_w = -cam_dir / np.linalg.norm(cam_dir)
        up_world = np.array([0.0, 0.0, 1.0])
        if abs(np.dot(cam_w, up_world)) > 0.999:
            up_world = np.array([0.0, 1.0, 0.0])
        cam_u = np.cross(cam_w, up_world)
        cam_u /= np.linalg.norm(cam_u)
        cam_v = np.cross(cam_u, cam_w)
        return cam_u, cam_v, cam_w

    def _project(self, pts: np.ndarray, width: float, height: float, cam_u, cam_v, cam_w):
        if pts is None or len(pts) == 0:
            return np.empty((0, 2)), np.empty((0,))
        d = pts - self.center
        xc = d @ cam_u
        yc = d @ cam_v
        zc = self.dist + d @ cam_w
        zc = np.maximum(zc, 1.0)
        f = (height * 0.5) / np.tan(np.radians(22.5))  # FOV 45 deg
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

        if self.fin_mesh is None:
            painter.setPen(QColor(148, 163, 184))
            painter.setFont(QFont('Sans-serif', 11))
            painter.drawText(QRectF(0, 0, w, h), Qt.AlignCenter, '3Dモデルが生成されていません\n「3Dプレビュー更新」を押してください')
            return

        cam_u, cam_v, cam_w = self._get_camera_basis()

        # 2. メッシュ合成（深度ソートのため結合）
        mesh_parts = []
        if self.show_main_wing and self.main_mesh is not None:
            mesh_parts.append((self.main_mesh, np.array([100, 116, 139, 180])))  # 半透明グレー
        if self.fin_mesh is not None:
            fc = self.fin_color
            mesh_parts.append((self.fin_mesh, np.array([fc.red(), fc.green(), fc.blue(), 255])))

        if len(mesh_parts) > 0:
            v_all = []
            f_all = []
            colors_all = []
            offset = 0

            for m, col in mesh_parts:
                v_all.append(m.vertices)
                f_all.append(m.faces + offset)
                c_part = np.tile(col, (len(m.faces), 1))
                colors_all.append(c_part)
                offset += len(m.vertices)

            combined_v = np.vstack(v_all)
            combined_f = np.vstack(f_all)
            combined_c = np.vstack(colors_all)

            # 法線ベクトル計算
            v0 = combined_v[combined_f[:, 0]]
            v1 = combined_v[combined_f[:, 1]]
            v2 = combined_f[combined_f[:, 2]]
            normals = np.cross(v1 - v0, v2 - v0)
            n_len = np.linalg.norm(normals, axis=1, keepdims=True)
            n_len[n_len == 0] = 1.0
            normals /= n_len

            # 投影計算
            s_pts, zc_all = self._project(combined_v, w, h, cam_u, cam_v, cam_w)
            f_zc = (zc_all[combined_f[:, 0]] + zc_all[combined_f[:, 1]] + zc_all[combined_f[:, 2]]) / 3.0

            # バックフェイスカリング (カメラに向いている面のみ抽出)
            front_mask = (normals @ cam_w) < 0.08
            valid_idx = np.where(front_mask)[0]

            # 深度ソート (奥から手前へペインターアルゴリズム)
            sorted_order = valid_idx[np.argsort(f_zc[valid_idx])[::-1]]

            # 平行光源 (右上前方)
            light_dir = np.array([0.4, -0.5, 0.77])
            light_dir /= np.linalg.norm(light_dir)
            diffuse = np.maximum(0.0, np.abs(normals @ light_dir))
            intensity = 0.35 + 0.65 * diffuse

            # ソリッドポリゴン描画
            if self.show_solid:
                painter.setPen(Qt.NoPen)
                for idx in sorted_order:
                    face = combined_f[idx]
                    pts2d = s_pts[face]
                    poly = QPolygonF([
                        QPointF(pts2d[0, 0], pts2d[0, 1]),
                        QPointF(pts2d[1, 0], pts2d[1, 1]),
                        QPointF(pts2d[2, 0], pts2d[2, 1])
                    ])
                    val = intensity[idx]
                    bc = combined_c[idx]
                    cr = int(np.clip(bc[0] * val, 0, 255))
                    cg = int(np.clip(bc[1] * val, 0, 255))
                    cb = int(np.clip(bc[2] * val, 0, 255))
                    painter.setBrush(QBrush(QColor(cr, cg, cb, int(bc[3]))))
                    painter.drawPolygon(poly)

            # ワイヤーフレーム描画
            if self.show_wireframe:
                painter.setBrush(Qt.NoBrush)
                pen_wire = QPen(QColor(226, 232, 240, 70), 0.8)
                painter.setPen(pen_wire)
                for idx in sorted_order:
                    face = combined_f[idx]
                    pts2d = s_pts[face]
                    poly = QPolygonF([
                        QPointF(pts2d[0, 0], pts2d[0, 1]),
                        QPointF(pts2d[1, 0], pts2d[1, 1]),
                        QPointF(pts2d[2, 0], pts2d[2, 1])
                    ])
                    painter.drawPolygon(poly)

        # 3. スパーライン (Main Spar Line)
        if self.show_spar_line and self.fin_mesh is not None:
            spar_list = []
            if self.show_main_wing and self.main_mesh is not None and 'spar_line' in self.main_mesh.metadata:
                spar_list.append(self.main_mesh.metadata['spar_line'])
            if 'spar_line' in self.fin_mesh.metadata:
                spar_list.append(self.fin_mesh.metadata['spar_line'])

            if len(spar_list) > 0:
                spar_all = np.vstack(spar_list)
                s_spar, _ = self._project(spar_all, w, h, cam_u, cam_v, cam_w)
                pen_spar = QPen(QColor(239, 68, 68), 2.2, Qt.DashLine)
                painter.setPen(pen_spar)
                for i in range(len(s_spar) - 1):
                    painter.drawLine(QPointF(s_spar[i, 0], s_spar[i, 1]),
                                     QPointF(s_spar[i + 1, 0], s_spar[i + 1, 1]))

        # 4. 左下 3D 座標軸インジケーター (XYZ Triad)
        triad_cx, triad_cy = 65.0, h - 65.0
        triad_len = 38.0
        axes_world = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])
        colors = [QColor(239, 68, 68), QColor(34, 197, 94), QColor(56, 189, 248)]
        labels = ['X (Chord)', 'Y (Span)', 'Z (Height)']

        for ax, col, lbl in zip(axes_world, colors, labels):
            x2d = triad_cx + triad_len * np.dot(ax, cam_u)
            y2d = triad_cy - triad_len * np.dot(ax, cam_v)
            painter.setPen(QPen(col, 2.0))
            painter.drawLine(QPointF(triad_cx, triad_cy), QPointF(x2d, y2d))
            painter.setFont(QFont('Monospace', 8, QFont.Bold))
            painter.drawText(QPointF(x2d + 3, y2d + 3), lbl)

        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(QColor(255, 255, 255, 220)))
        painter.drawEllipse(QPointF(triad_cx, triad_cy), 2.5, 2.5)

        # 5. 左上 凡例 & スペック表示 (HUD Card)
        card_w, card_h = 240, 72
        painter.setBrush(QBrush(QColor(15, 23, 42, 210)))
        painter.setPen(QPen(QColor(51, 65, 85, 180), 1.0))
        painter.drawRoundedRect(QRectF(12, 12, card_w, card_h), 6, 6)

        painter.setFont(QFont('Sans-serif', 9, QFont.Bold))
        painter.setPen(QColor(226, 232, 240))
        painter.drawText(24, 30, f"Style: {self.style_name}")

        painter.setFont(QFont('Sans-serif', 8))
        painter.setPen(QColor(148, 163, 184))
        if self.fin_mesh is not None:
            v_fin = self.fin_mesh.vertices
            span_val = v_fin[:, 1].max() - v_fin[:, 1].min()
            chord_val = v_fin[:, 0].max() - v_fin[:, 0].min()
            height_val = v_fin[:, 2].max() - v_fin[:, 2].min()
            painter.drawText(24, 48, f"Span (Y): {span_val:.1f} mm | Height (Z): {height_val:.1f} mm")
            painter.drawText(24, 66, f"Root/Max Chord: {chord_val:.1f} mm")

        # 6. 右下 操作ヒント & カメラステータス
        zoom_pct = int((self.target_dist / max(1.0, self.dist)) * 100)
        hud_info = f"Azim: {self.azim:.0f}° | Elev: {self.elev:.0f}° | Zoom: {zoom_pct}%"
        painter.setFont(QFont('Monospace', 8))
        painter.setPen(QColor(148, 163, 184))
        painter.drawText(QRectF(w - 280, h - 35, 268, 16), Qt.AlignRight, hud_info)
        painter.setFont(QFont('Sans-serif', 8))
        painter.drawText(QRectF(w - 360, h - 20, 348, 16), Qt.AlignRight, "左ドラッグ: 回転 | 右ドラッグ: 移動 | ホイール: ズーム")


class PySideWingtipFinWindow(QMainWindow):
    """PySide6版 翼端フィン設計ウィンドウ"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("WingGenerator - Wingtip Fin Generator (PySide6 CAD)")
        self.resize(1380, 890)
        self.setMinimumSize(1100, 750)

        self.engine = WingtipFinEngine()

        self.colors_dict = {
            "Styrofoam (Blue)": [56, 189, 248, 255],
            "Carbon Fiber (Black)": [30, 41, 59, 255],
            "Glossy White": [248, 250, 252, 255],
            "Aerodynamic Yellow": [250, 204, 21, 255],
            "Racing Red": [239, 68, 68, 255],
            "Emerald Green": [16, 185, 129, 255]
        }

        self.current_fin_mesh = None
        self.current_main_mesh = None
        self._popups = []

        self._setup_ui()
        self._on_style_changed(self.cb_style.currentText())
        self.update_preview()

    def _setup_ui(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QHBoxLayout(central_widget)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(10)

        splitter = QSplitter(Qt.Horizontal)
        main_layout.addWidget(splitter)

        # ==========================================
        # 左パネル: パラメータ設定 (スクロール可能)
        # ==========================================
        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QFrame.NoFrame)
        left_scroll.setMinimumWidth(380)

        left_content = QWidget()
        self.left_vbox = QVBoxLayout(left_content)
        self.left_vbox.setContentsMargins(4, 4, 10, 4)
        self.left_vbox.setSpacing(10)

        title_lbl = QLabel("Wingtip Fin Parameters")
        title_lbl.setFont(QFont("Arial", 14, QFont.Bold))
        title_lbl.setStyleSheet("color: #0f172a; margin-bottom: 4px;")
        self.left_vbox.addWidget(title_lbl)

        # --- 1. 基本設定 ---
        grp_base = QGroupBox("翼端フィン基本設定 (Base Settings)")
        lay_base = QFormLayout(grp_base)
        lay_base.setContentsMargins(10, 12, 10, 10)
        lay_base.setSpacing(8)

        # 翼型DATブラウズ
        h_af = QHBoxLayout()
        self.txt_airfoil = QLineEdit()
        self.txt_airfoil.setPlaceholderText("未選択 (デフォルト翼型)")
        btn_af_browse = QPushButton("参照...")
        btn_af_browse.clicked.connect(lambda: self._browse_dat(self.txt_airfoil))
        h_af.addWidget(self.txt_airfoil)
        h_af.addWidget(btn_af_browse)
        lay_base.addRow("Tip Airfoil (.dat):", h_af)

        self.sb_chord_root = QDoubleSpinBox()
        self.sb_chord_root.setRange(10.0, 3000.0)
        self.sb_chord_root.setValue(200.0)
        self.sb_chord_root.setSuffix(" mm")
        lay_base.addRow("Root Chord:", self.sb_chord_root)

        self.sb_span = QDoubleSpinBox()
        self.sb_span.setRange(10.0, 5000.0)
        self.sb_span.setValue(250.0)
        self.sb_span.setSuffix(" mm")
        lay_base.addRow("Span / Height:", self.sb_span)

        self.sb_sweep = QDoubleSpinBox()
        self.sb_sweep.setRange(-45.0, 85.0)
        self.sb_sweep.setValue(30.0)
        self.sb_sweep.setSuffix(" deg")
        lay_base.addRow("Sweep Angle:", self.sb_sweep)

        self.sb_taper = QDoubleSpinBox()
        self.sb_taper.setRange(0.01, 1.0)
        self.sb_taper.setSingleStep(0.05)
        self.sb_taper.setValue(0.10)
        lay_base.addRow("Taper Ratio:", self.sb_taper)

        self.sb_slices = QSpinBox()
        self.sb_slices.setRange(5, 100)
        self.sb_slices.setValue(20)
        lay_base.addRow("Resolution (Slices):", self.sb_slices)

        self.cb_side = QComboBox()
        self.cb_side.addItems(["Right (右翼端)", "Left (左翼端)"])
        lay_base.addRow("Wing Side:", self.cb_side)

        self.left_vbox.addWidget(grp_base)

        # --- 2. スタイル選択 & 条件付きパラメータ ---
        grp_style = QGroupBox("フィンスタイル & 形状 (Style & Shape)")
        lay_style = QVBoxLayout(grp_style)
        lay_style.setContentsMargins(10, 12, 10, 10)
        lay_style.setSpacing(8)

        f_style_combo = QHBoxLayout()
        f_style_combo.addWidget(QLabel("Fin Style:"))
        self.cb_style = QComboBox()
        self.cb_style.addItems([
            "Horner Upward", "Horner Downward", "Symmetrical",
            "Flat / Standard", "Round Dome", "Winglet"
        ])
        self.cb_style.currentTextChanged.connect(self._on_style_changed)
        f_style_combo.addWidget(self.cb_style)
        lay_style.addLayout(f_style_combo)

        # 動的パラメータ切替エリア
        # A. Horner Parameters
        self.frame_horner = QFrame()
        lay_horner = QFormLayout(self.frame_horner)
        lay_horner.setContentsMargins(0, 4, 0, 0)
        self.sb_horner_pwr = QDoubleSpinBox()
        self.sb_horner_pwr.setRange(0.5, 6.0)
        self.sb_horner_pwr.setValue(2.0)
        self.sb_horner_pwr.setSingleStep(0.1)
        lay_horner.addRow("Horner Power:", self.sb_horner_pwr)

        self.sb_curve_pwr = QDoubleSpinBox()
        self.sb_curve_pwr.setRange(0.5, 6.0)
        self.sb_curve_pwr.setValue(2.0)
        self.sb_curve_pwr.setSingleStep(0.1)
        lay_horner.addRow("Curve Power:", self.sb_curve_pwr)
        lay_style.addWidget(self.frame_horner)

        # B. Standard / Winglet Parameters
        self.frame_standard = QFrame()
        lay_std = QFormLayout(self.frame_standard)
        lay_std.setContentsMargins(0, 4, 0, 0)
        self.sb_cant = QDoubleSpinBox()
        self.sb_cant.setRange(-85.0, 85.0)
        self.sb_cant.setValue(45.0)
        self.sb_cant.setSuffix(" deg")
        lay_std.addRow("Dihedral / Cant:", self.sb_cant)

        self.sb_twist = QDoubleSpinBox()
        self.sb_twist.setRange(-30.0, 30.0)
        self.sb_twist.setValue(-2.0)
        self.sb_twist.setSuffix(" deg")
        lay_std.addRow("Twist / Washout:", self.sb_twist)

        self.sb_thick_scale = QDoubleSpinBox()
        self.sb_thick_scale.setRange(0.1, 5.0)
        self.sb_thick_scale.setValue(1.0)
        self.sb_thick_scale.setSingleStep(0.1)
        lay_std.addRow("Thickness Scale:", self.sb_thick_scale)

        self.sb_spar_pct = QDoubleSpinBox()
        self.sb_spar_pct.setRange(5.0, 95.0)
        self.sb_spar_pct.setValue(40.0)
        self.sb_spar_pct.setSuffix(" %")
        lay_std.addRow("Spar Rot Center:", self.sb_spar_pct)
        lay_style.addWidget(self.frame_standard)

        # C. Winglet Specific Parameters
        self.frame_winglet = QFrame()
        lay_wlet = QFormLayout(self.frame_winglet)
        lay_wlet.setContentsMargins(0, 4, 0, 0)
        self.sb_wlet_flat = QDoubleSpinBox()
        self.sb_wlet_flat.setRange(0.0, 1000.0)
        self.sb_wlet_flat.setValue(50.0)
        self.sb_wlet_flat.setSuffix(" mm")
        lay_wlet.addRow("Flat Width:", self.sb_wlet_flat)

        self.sb_wlet_bend = QDoubleSpinBox()
        self.sb_wlet_bend.setRange(5.0, 1000.0)
        self.sb_wlet_bend.setValue(50.0)
        self.sb_wlet_bend.setSuffix(" mm")
        lay_wlet.addRow("Bend Radius:", self.sb_wlet_bend)

        self.sb_wlet_height = QDoubleSpinBox()
        self.sb_wlet_height.setRange(10.0, 2000.0)
        self.sb_wlet_height.setValue(150.0)
        self.sb_wlet_height.setSuffix(" mm")
        lay_wlet.addRow("Winglet Height:", self.sb_wlet_height)
        lay_style.addWidget(self.frame_winglet)

        self.left_vbox.addWidget(grp_style)

        # --- 3. 主翼リファレンス ---
        grp_main = QGroupBox("主翼リファレンス (Main Wing Reference)")
        lay_main = QFormLayout(grp_main)
        lay_main.setContentsMargins(10, 12, 10, 10)
        lay_main.setSpacing(8)

        h_maf = QHBoxLayout()
        self.txt_main_airfoil = QLineEdit()
        self.txt_main_airfoil.setPlaceholderText("未選択 (Tipと同じ)")
        btn_maf_browse = QPushButton("参照...")
        btn_maf_browse.clicked.connect(lambda: self._browse_dat(self.txt_main_airfoil))
        h_maf.addWidget(self.txt_main_airfoil)
        h_maf.addWidget(btn_maf_browse)
        lay_main.addRow("Main Airfoil (.dat):", h_maf)

        self.sb_main_span = QDoubleSpinBox()
        self.sb_main_span.setRange(50.0, 10000.0)
        self.sb_main_span.setValue(500.0)
        self.sb_main_span.setSuffix(" mm")
        lay_main.addRow("Main Span:", self.sb_main_span)

        self.sb_main_chord = QDoubleSpinBox()
        self.sb_main_chord.setRange(50.0, 5000.0)
        self.sb_main_chord.setValue(300.0)
        self.sb_main_chord.setSuffix(" mm")
        lay_main.addRow("Main Root Chord:", self.sb_main_chord)

        self.sb_main_sweep = QDoubleSpinBox()
        self.sb_main_sweep.setRange(-45.0, 85.0)
        self.sb_main_sweep.setValue(15.0)
        self.sb_main_sweep.setSuffix(" deg")
        lay_main.addRow("Main Sweep Angle:", self.sb_main_sweep)

        self.sb_main_spar_r = QDoubleSpinBox()
        self.sb_main_spar_r.setRange(5.0, 95.0)
        self.sb_main_spar_r.setValue(40.0)
        self.sb_main_spar_r.setSuffix(" %")
        lay_main.addRow("Main Root Spar:", self.sb_main_spar_r)

        self.sb_main_spar_t = QDoubleSpinBox()
        self.sb_main_spar_t.setRange(5.0, 95.0)
        self.sb_main_spar_t.setValue(40.0)
        self.sb_main_spar_t.setSuffix(" %")
        lay_main.addRow("Main Tip Spar:", self.sb_main_spar_t)

        self.left_vbox.addWidget(grp_main)

        # --- 4. 外観カラー ---
        grp_color = QGroupBox("外観カラー (Appearance)")
        lay_color = QHBoxLayout(grp_color)
        lay_color.addWidget(QLabel("Color Preset:"))
        self.cb_color = QComboBox()
        self.cb_color.addItems(list(self.colors_dict.keys()))
        self.cb_color.currentTextChanged.connect(lambda: self.update_preview())
        lay_color.addWidget(self.cb_color)
        self.left_vbox.addWidget(grp_color)

        # --- 5. 設定保存・読込 ---
        h_cfg = QHBoxLayout()
        btn_load_cfg = QPushButton("設定読込 (JSON)")
        btn_load_cfg.setStyleSheet("padding: 6px; background-color: #334155; color: #f8fafc;")
        btn_load_cfg.clicked.connect(self.load_config)
        btn_save_cfg = QPushButton("設定保存 (JSON)")
        btn_save_cfg.setStyleSheet("padding: 6px; background-color: #334155; color: #f8fafc;")
        btn_save_cfg.clicked.connect(self.save_config)
        h_cfg.addWidget(btn_load_cfg)
        h_cfg.addWidget(btn_save_cfg)
        self.left_vbox.addLayout(h_cfg)

        # --- 更新ボタン ---
        btn_update = QPushButton("3Dプレビュー更新 (Update)")
        btn_update.setFont(QFont("Arial", 11, QFont.Bold))
        btn_update.setStyleSheet("padding: 10px; background-color: #0284c7; color: white; border-radius: 6px;")
        btn_update.clicked.connect(self.update_preview)
        self.left_vbox.addWidget(btn_update)

        # --- 6. 3Dモデルエクスポート ---
        grp_export = QGroupBox("3Dモデル エクスポート (Fin Only)")
        lay_exp = QVBoxLayout(grp_export)
        lay_exp.setSpacing(6)

        btn_stl = QPushButton("Export STL (3Dプリント用)")
        btn_stl.setStyleSheet("padding: 6px; background-color: #16a34a; color: white; font-weight: bold;")
        btn_stl.clicked.connect(lambda: self.export_model("stl"))
        lay_exp.addWidget(btn_stl)

        btn_obj = QPushButton("Export OBJ (3D CAD / CG用)")
        btn_obj.setStyleSheet("padding: 6px; background-color: #ea580c; color: white; font-weight: bold;")
        btn_obj.clicked.connect(lambda: self.export_model("obj"))
        lay_exp.addWidget(btn_obj)

        btn_glb = QPushButton("Export GLB (glTF 2.0 Web / Viewer用)")
        btn_glb.setStyleSheet("padding: 6px; background-color: #9333ea; color: white; font-weight: bold;")
        btn_glb.clicked.connect(lambda: self.export_model("glb"))
        lay_exp.addWidget(btn_glb)

        btn_flow5 = QPushButton("Export to flow5 (空力解析 TXT)")
        btn_flow5.setStyleSheet("padding: 6px; background-color: #0f172a; color: #38bdf8; font-weight: bold;")
        btn_flow5.clicked.connect(self.export_flow5)
        lay_exp.addWidget(btn_flow5)

        self.left_vbox.addWidget(grp_export)

        # ランチャーへ戻るボタン
        btn_launcher = QPushButton("← ランチャー画面に戻る")
        btn_launcher.setStyleSheet("padding: 6px; background-color: #64748b; color: white;")
        btn_launcher.clicked.connect(self.return_to_launcher)
        self.left_vbox.addWidget(btn_launcher)

        left_scroll.setWidget(left_content)
        splitter.addWidget(left_scroll)

        # ==========================================
        # 右パネル: 3D CAD ビューポート
        # ==========================================
        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(4)

        # 3D ビューポートインスタンス
        self.cad_3d_view = FinCAD3DWidget(self)

        # 3Dツールバー
        t3d_bar = self._create_3d_toolbar(self.cad_3d_view, is_popup=False)
        right_layout.addLayout(t3d_bar)
        right_layout.addWidget(self.cad_3d_view)

        splitter.addWidget(right_widget)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 7)

    def _create_3d_toolbar(self, view_3d, is_popup=False):
        """3Dビュー操作ツールバーを生成"""
        bar = QHBoxLayout()
        bar.setSpacing(6)
        bar.setContentsMargins(6, 4, 6, 4)

        btn_iso = QPushButton("等角図 (Iso)")
        btn_iso.setToolTip("アイソメトリック斜視図")
        btn_iso.setStyleSheet("padding: 4px 8px; font-size: 11px;")
        btn_iso.clicked.connect(view_3d.set_isometric_view)
        bar.addWidget(btn_iso)

        btn_top = QPushButton("上面 (Top)")
        btn_top.setToolTip("上面視点 (XY平面)")
        btn_top.setStyleSheet("padding: 4px 8px; font-size: 11px;")
        btn_top.clicked.connect(view_3d.set_top_view)
        bar.addWidget(btn_top)

        btn_front = QPushButton("正面 (Front)")
        btn_front.setToolTip("正面視点 (XZ平面)")
        btn_front.setStyleSheet("padding: 4px 8px; font-size: 11px;")
        btn_front.clicked.connect(view_3d.set_front_view)
        bar.addWidget(btn_front)

        btn_side = QPushButton("側面 (Side)")
        btn_side.setToolTip("側面視点 (YZ平面 / 翼型断面)")
        btn_side.setStyleSheet("padding: 4px 8px; font-size: 11px;")
        btn_side.clicked.connect(view_3d.set_side_view)
        bar.addWidget(btn_side)

        btn_fit = QPushButton("全体フィット")
        btn_fit.setToolTip("全体を視界に収める (ダブルクリックでも可)")
        btn_fit.setStyleSheet("padding: 4px 8px; font-size: 11px;")
        btn_fit.clicked.connect(view_3d.fit_to_content)
        bar.addWidget(btn_fit)

        bar.addSpacing(10)

        chk_solid = QCheckBox("ソリッド")
        chk_solid.setChecked(view_3d.show_solid)
        chk_solid.setStyleSheet("color: #e2e8f0; font-size: 11px;")
        chk_solid.toggled.connect(view_3d.set_show_solid)
        bar.addWidget(chk_solid)

        chk_wire = QCheckBox("ワイヤーフレーム")
        chk_wire.setChecked(view_3d.show_wireframe)
        chk_wire.setStyleSheet("color: #e2e8f0; font-size: 11px;")
        chk_wire.toggled.connect(view_3d.set_show_wireframe)
        bar.addWidget(chk_wire)

        chk_main = QCheckBox("主翼リファレンス")
        chk_main.setChecked(view_3d.show_main_wing)
        chk_main.setStyleSheet("color: #e2e8f0; font-size: 11px;")
        chk_main.toggled.connect(view_3d.set_show_main_wing)
        bar.addWidget(chk_main)

        chk_spar = QCheckBox("スパーライン")
        chk_spar.setChecked(view_3d.show_spar_line)
        chk_spar.setStyleSheet("color: #e2e8f0; font-size: 11px;")
        chk_spar.toggled.connect(view_3d.set_show_spar_line)
        bar.addWidget(chk_spar)

        bar.addStretch()

        if not is_popup:
            btn_pop = QPushButton("別ウィンドウで開く")
            btn_pop.setToolTip("3Dプレビューを別ウィンドウで独立表示")
            btn_pop.setStyleSheet("padding: 4px 10px; font-size: 11px; background-color: #334155; color: #f8fafc;")
            btn_pop.clicked.connect(self.show_3d_popup)
            bar.addWidget(btn_pop)

        return bar

    def _browse_dat(self, line_edit: QLineEdit):
        path, _ = QFileDialog.getOpenFileName(
            self, "翼型DATファイルの選択", "", "Airfoil DAT Files (*.dat *.txt);;All Files (*.*)"
        )
        if path:
            line_edit.setText(path)
            self.update_preview()

    def _on_style_changed(self, style_text: str):
        """フィンスタイル選択に応じた動的入力UIの切替"""
        is_horner = "Horner" in style_text
        is_winglet = (style_text == "Winglet")
        is_std = not is_horner and style_text != "Round Dome"

        self.frame_horner.setVisible(is_horner)
        self.frame_standard.setVisible(is_std)
        self.frame_winglet.setVisible(is_winglet)

    def get_ui_params(self):
        color_key = self.cb_color.currentText()
        c_rgba = self.colors_dict.get(color_key, [56, 189, 248, 255])
        wing_side = "Left" if "Left" in self.cb_side.currentText() else "Right"

        return {
            'airfoil_path': self.txt_airfoil.text().strip(),
            'span': self.sb_span.value(),
            'cant_angle': self.sb_cant.value(),
            'sweep_angle': self.sb_sweep.value(),
            'taper_ratio': self.sb_taper.value(),
            'twist_deg': self.sb_twist.value(),
            'thickness_scale': self.sb_thick_scale.value(),
            'chord_root': self.sb_chord_root.value(),
            'spar_pct': self.sb_spar_pct.value(),
            'style': self.cb_style.currentText(),
            'color_rgba': c_rgba,
            'hoerner_power': self.sb_horner_pwr.value(),
            'curve_power': self.sb_curve_pwr.value(),
            'y_slices': self.sb_slices.value(),
            'wing_side': wing_side,

            # Winglet params
            'winglet_w_flat': self.sb_wlet_flat.value(),
            'winglet_r_bend': self.sb_wlet_bend.value(),
            'winglet_h_up': self.sb_wlet_height.value(),

            # Main wing params
            'main_span': self.sb_main_span.value(),
            'main_chord_root': self.sb_main_chord.value(),
            'main_sweep': self.sb_main_sweep.value(),
            'main_airfoil_path': self.txt_main_airfoil.text().strip(),
            'main_spar_pct_root': self.sb_main_spar_r.value(),
            'main_spar_pct_tip': self.sb_main_spar_t.value()
        }

    def update_preview(self):
        """パラメータに基づき3Dメッシュを再生成してビューポートに反映"""
        try:
            params = self.get_ui_params()
            self.current_fin_mesh = self.engine.generate_fin_mesh(params)
            self.current_main_mesh = self.engine.generate_main_wing_mesh(params)

            self.cad_3d_view.set_data(
                self.current_fin_mesh,
                self.current_main_mesh,
                color_rgba=params['color_rgba'],
                style_name=params['style']
            )
        except Exception as e:
            QMessageBox.warning(self, "3Dプレビュー生成エラー", f"3Dメッシュの生成に失敗しました:\n{str(e)}")

    def export_model(self, file_type: str):
        """STL / OBJ / GLB ファイルへのエクスポート"""
        if self.current_fin_mesh is None:
            self.update_preview()
            if self.current_fin_mesh is None:
                QMessageBox.warning(self, "エラー", "エクスポート可能な3Dメッシュがありません。")
                return

        path, _ = QFileDialog.getSaveFileName(
            self, f"翼端フィンモデルの保存 ({file_type.upper()})",
            f"Wingtip_Fin.{file_type}",
            f"{file_type.upper()} Files (*.{file_type})"
        )
        if not path:
            return
        if not path.endswith(f".{file_type}"):
            path += f".{file_type}"

        try:
            params = self.get_ui_params()
            mesh = self.engine.generate_fin_mesh(params)
            mesh.export(path, file_type=file_type)
            QMessageBox.information(self, "エクスポート完了", f"3Dモデルを正常に出力しました:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "エクスポート失敗", f"3Dモデルの出力に失敗しました:\n{str(e)}")

    def export_flow5(self):
        """flow5 翼定義テキストのエクスポート"""
        if self.current_fin_mesh is None:
            self.update_preview()

        sections = self.current_fin_mesh.metadata.get('flow5_sections', []) if self.current_fin_mesh else []
        if not sections:
            QMessageBox.warning(self, "エラー", "flow5用の断面データが見つかりません。")
            return

        path, _ = QFileDialog.getSaveFileName(
            self, "flow5用 翼定義テキストの保存",
            "Wingtip_Fin.txt",
            "Text Files (*.txt);;All Files (*.*)"
        )
        if not path:
            return
        if not path.endswith(".txt"):
            path += ".txt"

        try:
            with open(path, 'w', encoding='utf-8') as f:
                f.write("Wingtip_Fin\n")
                f.write("// Y_span      Chord      Offset_X   Dihedral   Twist      Foil_Name\n")
                for s in sections:
                    y_span = s['y_span'] / 1000.0
                    chord = s['chord'] / 1000.0
                    offset = s['offset_x'] / 1000.0
                    dihedral = s['dihedral']
                    twist = s['twist']
                    foil = s['airfoil']
                    f.write(f"   {y_span:.4f}      {chord:.4f}      {offset:.4f}      {dihedral:.2f}      {twist:.2f}      {foil}\n")
            QMessageBox.information(self, "エクスポート完了", f"flow5 テキストを保存しました:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "エクスポート失敗", f"flow5 出力に失敗しました:\n{str(e)}")

    def save_config(self):
        """UIパラメータをJSON形式で保存"""
        path, _ = QFileDialog.getSaveFileName(
            self, "翼端フィン設定の保存", "wingtip_fin_config.json", "JSON Files (*.json)"
        )
        if not path:
            return
        if not path.endswith(".json"):
            path += ".json"

        try:
            params = self.get_ui_params()
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(params, f, indent=2, ensure_ascii=False)
            QMessageBox.information(self, "保存完了", f"設定を保存しました:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "保存失敗", f"設定の保存に失敗しました:\n{str(e)}")

    def load_config(self):
        """JSON形式の設定ファイルを読み込み"""
        path, _ = QFileDialog.getOpenFileName(
            self, "翼端フィン設定の読込", "", "JSON Files (*.json);;All Files (*.*)"
        )
        if not path:
            return

        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)

            if 'airfoil_path' in data: self.txt_airfoil.setText(data['airfoil_path'])
            if 'span' in data: self.sb_span.setValue(float(data['span']))
            if 'chord_root' in data: self.sb_chord_root.setValue(float(data['chord_root']))
            if 'sweep_angle' in data: self.sb_sweep.setValue(float(data['sweep_angle']))
            if 'taper_ratio' in data: self.sb_taper.setValue(float(data['taper_ratio']))
            if 'y_slices' in data: self.sb_slices.setValue(int(data['y_slices']))
            if 'style' in data: self.cb_style.setCurrentText(data['style'])
            if 'hoerner_power' in data: self.sb_horner_pwr.setValue(float(data['hoerner_power']))
            if 'curve_power' in data: self.sb_curve_pwr.setValue(float(data['curve_power']))
            if 'cant_angle' in data: self.sb_cant.setValue(float(data['cant_angle']))
            if 'twist_deg' in data: self.sb_twist.setValue(float(data['twist_deg']))
            if 'thickness_scale' in data: self.sb_thick_scale.setValue(float(data['thickness_scale']))
            if 'spar_pct' in data: self.sb_spar_pct.setValue(float(data['spar_pct']))
            if 'winglet_w_flat' in data: self.sb_wlet_flat.setValue(float(data['winglet_w_flat']))
            if 'winglet_r_bend' in data: self.sb_wlet_bend.setValue(float(data['winglet_r_bend']))
            if 'winglet_h_up' in data: self.sb_wlet_height.setValue(float(data['winglet_h_up']))
            if 'main_span' in data: self.sb_main_span.setValue(float(data['main_span']))
            if 'main_chord_root' in data: self.sb_main_chord.setValue(float(data['main_chord_root']))
            if 'main_sweep' in data: self.sb_main_sweep.setValue(float(data['main_sweep']))
            if 'main_airfoil_path' in data: self.txt_main_airfoil.setText(data['main_airfoil_path'])

            self.update_preview()
            QMessageBox.information(self, "読込完了", "設定を正常に読み込みました。")
        except Exception as e:
            QMessageBox.critical(self, "読込失敗", f"設定の読込に失敗しました:\n{str(e)}")

    def show_3d_popup(self):
        """3Dプレビューを別ウィンドウで独立表示"""
        if self.current_fin_mesh is None:
            self.update_preview()
            if self.current_fin_mesh is None:
                QMessageBox.warning(self, "エラー", "3Dメッシュを生成できませんでした。")
                return

        popup = QMainWindow(self)
        popup.setWindowTitle("Wingtip Fin 3D Preview (Pop-out CAD)")
        popup.resize(1000, 750)

        central = QWidget(popup)
        vbox = QVBoxLayout(central)
        vbox.setContentsMargins(4, 4, 4, 4)
        vbox.setSpacing(4)

        popup_view = FinCAD3DWidget(central)
        params = self.get_ui_params()
        popup_view.set_data(
            self.current_fin_mesh,
            self.current_main_mesh,
            color_rgba=params['color_rgba'],
            style_name=params['style']
        )

        bar = self._create_3d_toolbar(popup_view, is_popup=True)
        vbox.addLayout(bar)
        vbox.addWidget(popup_view)

        popup.setCentralWidget(central)
        popup.show()
        self._popups.append(popup)

    def return_to_launcher(self):
        self.close()
        # メインランチャーを再起動
        import subprocess
        launcher_script = os.path.join(os.path.dirname(os.path.dirname(__file__)), "main.py")
        subprocess.Popen([sys.executable, launcher_script])


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    win = PySideWingtipFinWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
