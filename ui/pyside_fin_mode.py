#!/usr/bin/env python3
"""
PySide6 (Qt6) による翼端フィン設計ジェネレーター (Wingtip Fin Generator)
ホーナーチップ (Horner)、ウイングレット (Winglet)、エンド板、ドーム形状の3Dモデリング
純粋なPySide6 QPainterによる超高速・滑らかな 3D CAD ワイヤーフレームビューポート
統一ダークモードUI & STL / OBJ / GLB / flow5 エクスポート対応
"""

import sys
import os
import json
import ctypes
import numpy as np

try:
    from PySide6.QtCore import Qt, QPointF, QLineF, QRectF
    from PySide6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
        QFormLayout, QLabel, QLineEdit, QDoubleSpinBox, QSpinBox, QComboBox,
        QCheckBox, QPushButton, QGroupBox, QScrollArea, QFileDialog,
        QMessageBox, QSplitter, QFrame
    )
    from PySide6.QtGui import (
        QFont, QColor, QPainter, QPen, QBrush, QLinearGradient,
        QWindow, QSurface, QOpenGLContext, QSurfaceFormat
    )
    PYSIDE6_AVAILABLE = True
except ImportError:
    PYSIDE6_AVAILABLE = False


class FinGLWindow(QWindow):
    """
    Qtネイティブ OpenGL によるハードウェア 3D メッシュ CAD ビューポート。
    24-bit Z-buffer、2面ライティング、Gouraud/Phongシェーディングにより、
    穴や鱗のない美しいソリッド曲面メッシュ、ワイヤーフレーム重畳、スパーラインを 60+ FPS で描画。
    """
    def __init__(self, parent_widget=None):
        super().__init__()
        self.parent_widget = parent_widget
        self.setSurfaceType(QSurface.OpenGLSurface)
        fmt = QSurfaceFormat()
        fmt.setDepthBufferSize(24)
        fmt.setSamples(4)
        self.setFormat(fmt)
        self.create()

        self.ctx = QOpenGLContext()
        self.ctx.setFormat(fmt)
        self.ctx.create()

        try:
            self.libgl = ctypes.CDLL('libGL.so.1')
            self.gl_ok = True
        except Exception as e:
            print("Failed to load libGL:", e)
            self.gl_ok = False

        # カメラ状態
        self.azim = -45.0       # 水平方位角 (度, 0~360)
        self.elev = 25.0        # 仰角 (度, -89.5~89.5)
        self.dist = 800.0       # カメラ距離 (mm)
        self.target_dist = 800.0
        self.center = np.array([100.0, 100.0, 0.0])
        self.initial_center = np.array([100.0, 100.0, 0.0])

        # 表示フラグ
        self.show_solid = True
        self.show_wireframe = False
        self.show_fin = True
        self.show_main_wing = True
        self.show_spar_line = True

        # マウスドラッグ状態
        self._orbit_active = False
        self._pan_active = False
        self._last_mouse_pos = None

        # メッシュデータ
        self.fin_mesh = None
        self.main_mesh = None
        self.fin_color = [0.22, 0.74, 0.97, 1.0]

    def set_data(self, fin_mesh, main_mesh=None, color_rgba=None):
        self.fin_mesh = fin_mesh
        self.main_mesh = main_mesh
        if color_rgba is not None:
            self.fin_color = [color_rgba[0]/255.0, color_rgba[1]/255.0, color_rgba[2]/255.0, 1.0]

        if fin_mesh is not None:
            verts_list = [fin_mesh.vertices]
            if main_mesh is not None:
                verts_list.append(main_mesh.vertices)
            all_v = np.vstack(verts_list)
            min_b = np.min(all_v, axis=0)
            max_b = np.max(all_v, axis=0)
            self.center = (min_b + max_b) * 0.5
            self.initial_center = self.center.copy()
            diag = float(np.linalg.norm(max_b - min_b))
            self.target_dist = max(300.0, diag * 1.5)
            self.dist = self.target_dist

        self.render_gl()

    def exposeEvent(self, event):
        if self.isExposed():
            self.render_gl()

    def resizeEvent(self, event):
        self.render_gl()

    def mousePressEvent(self, event):
        pos = event.position() if hasattr(event, 'position') else event.pos()
        self._last_mouse_pos = QPointF(pos.x(), pos.y())
        if event.button() == Qt.LeftButton:
            self._orbit_active = True
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
        elif event.button() in (Qt.MiddleButton, Qt.RightButton):
            # 中ボタン (ホイールクリック) または右ボタンドラッグで平行移動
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
                # ターンテーブル回転 (右ドラッグでモデルが右旋回)
                self.azim = (self.azim - dx * 0.45) % 360.0
                self.elev = float(np.clip(self.elev + dy * 0.45, -89.5, 89.5))
                self.render_gl()
            elif self._pan_active:
                # 視点平行移動 (画面平面基準で1:1マウス追従)
                theta = np.radians(self.azim)
                phi = np.radians(self.elev)
                cam_dir = np.array([np.cos(phi)*np.sin(theta), -np.cos(phi)*np.cos(theta), np.sin(phi)])
                forward = -cam_dir
                up = np.array([0.0, 0.0, 1.0])
                if abs(np.dot(forward, up)) > 0.99:
                    up = np.array([0.0, 1.0, 0.0])
                right = np.cross(forward, up)
                right /= np.linalg.norm(right)
                real_up = np.cross(right, forward)

                visible_h = 2.0 * self.dist * np.tan(np.radians(22.5))
                scale = visible_h / max(10.0, float(self.height()))
                self.center -= right * (dx * scale) - real_up * (dy * scale)
                self.render_gl()
        self._last_mouse_pos = curr_pos
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._orbit_active = False
            self.setCursor(Qt.ArrowCursor)
            event.accept()
        elif event.button() in (Qt.MiddleButton, Qt.RightButton):
            self._pan_active = False
            self.setCursor(Qt.ArrowCursor)
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        factor = 0.88 if delta > 0 else 1.14
        self.dist = float(np.clip(self.dist * factor, 30.0, 30000.0))
        self.render_gl()
        event.accept()

    def fit_to_content(self):
        self.dist = self.target_dist
        self.center = self.initial_center.copy()
        self.render_gl()

    def mouseDoubleClickEvent(self, event):
        self.fit_to_content()
        if event is not None:
            event.accept()

    def render_gl(self):
        if not self.isExposed() or not self.gl_ok:
            return
        self.ctx.makeCurrent(self)
        gl = self.libgl

        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return

        gl.glViewport(0, 0, w, h)
        # 背景色: CADダークブルー
        gl.glClearColor(ctypes.c_float(0.043), ctypes.c_float(0.06), ctypes.c_float(0.10), ctypes.c_float(1.0))
        gl.glClear(0x00004000 | 0x00000100) # COLOR_BUFFER_BIT | DEPTH_BUFFER_BIT
        gl.glEnable(0x0B71) # GL_DEPTH_TEST
        gl.glEnable(0x0BA1) # GL_NORMALIZE
        gl.glEnable(0x0B50) # GL_LIGHTING
        gl.glEnable(0x4000) # GL_LIGHT0
        gl.glLightModeli(0x0B52, 1) # GL_LIGHT_MODEL_TWO_SIDE

        # 平行光源
        light_pos = (ctypes.c_float * 4)(0.5, -0.7, 1.0, 0.0)
        gl.glLightfv(0x4000, 0x1203, light_pos)
        light_diff = (ctypes.c_float * 4)(0.88, 0.88, 0.88, 1.0)
        gl.glLightfv(0x4000, 0x1201, light_diff)
        light_amb = (ctypes.c_float * 4)(0.25, 0.25, 0.25, 1.0)
        gl.glLightfv(0x4000, 0x1200, light_amb)

        # 透視投影行列 (FOV 45°)
        gl.glMatrixMode(0x1701) # GL_PROJECTION
        gl.glLoadIdentity()
        aspect = max(0.01, w / float(h))
        fov = 45.0
        f = 1.0 / np.tan(np.radians(fov / 2.0))
        near = 10.0
        far = 30000.0
        proj = np.zeros((4, 4), dtype=np.float64)
        proj[0, 0] = f / aspect
        proj[1, 1] = f
        proj[2, 2] = (far + near) / (near - far)
        proj[2, 3] = -1.0
        proj[3, 2] = (2.0 * far * near) / (near - far)
        gl.glLoadMatrixd(proj.ctypes.data_as(ctypes.POINTER(ctypes.c_double)))

        # モデルビュー行列 (LookAt)
        gl.glMatrixMode(0x1700) # GL_MODELVIEW
        gl.glLoadIdentity()
        theta = np.radians(self.azim)
        phi = np.radians(self.elev)
        cam_dir = np.array([np.cos(phi)*np.sin(theta), -np.cos(phi)*np.cos(theta), np.sin(phi)])
        eye = self.center + cam_dir * self.dist

        forward = self.center - eye
        forward /= np.linalg.norm(forward)
        up = np.array([0.0, 0.0, 1.0])
        if abs(np.dot(forward, up)) > 0.99:
            up = np.array([0.0, 1.0, 0.0])
        right = np.cross(forward, up)
        right /= np.linalg.norm(right)
        real_up = np.cross(right, forward)

        m = np.identity(4, dtype=np.float64)
        m[0, :3] = right
        m[1, :3] = real_up
        m[2, :3] = -forward
        m[0, 3] = -np.dot(right, eye)
        m[1, 3] = -np.dot(real_up, eye)
        m[2, 3] = np.dot(forward, eye)
        m_col = m.T.copy()
        gl.glLoadMatrixd(m_col.ctypes.data_as(ctypes.POINTER(ctypes.c_double)))

        gl.glEnableClientState(0x8074) # GL_VERTEX_ARRAY
        gl.glEnableClientState(0x8075) # GL_NORMAL_ARRAY

        # 1. ソリッドメッシュ描画 (Z-buffer + 2面ライティング)
        if self.show_solid:
            gl.glEnable(0x8037) # GL_POLYGON_OFFSET_FILL
            gl.glPolygonOffset(ctypes.c_float(1.0), ctypes.c_float(1.0))

            # フィン
            if self.show_fin and self.fin_mesh is not None:
                vf = np.ascontiguousarray(self.fin_mesh.vertices, dtype=np.float64)
                ff = np.ascontiguousarray(self.fin_mesh.faces, dtype=np.uint32)
                nf = np.ascontiguousarray(self.fin_mesh.vertex_normals, dtype=np.float64)
                mat_f = (ctypes.c_float * 4)(*self.fin_color)
                gl.glMaterialfv(0x0408, 0x1602, mat_f) # GL_FRONT_AND_BACK, GL_AMBIENT_AND_DIFFUSE
                gl.glVertexPointer(3, 0x140A, 0, vf.ctypes.data_as(ctypes.c_void_p))
                gl.glNormalPointer(0x140A, 0, nf.ctypes.data_as(ctypes.c_void_p))
                gl.glDrawElements(0x0004, len(ff) * 3, 0x1405, ff.ctypes.data_as(ctypes.c_void_p))

            # 主翼リファレンス
            if self.show_main_wing and self.main_mesh is not None:
                vm = np.ascontiguousarray(self.main_mesh.vertices, dtype=np.float64)
                fm = np.ascontiguousarray(self.main_mesh.faces, dtype=np.uint32)
                nm = np.ascontiguousarray(self.main_mesh.vertex_normals, dtype=np.float64)
                mat_m = (ctypes.c_float * 4)(0.38, 0.45, 0.55, 1.0)
                gl.glMaterialfv(0x0408, 0x1602, mat_m)
                gl.glVertexPointer(3, 0x140A, 0, vm.ctypes.data_as(ctypes.c_void_p))
                gl.glNormalPointer(0x140A, 0, nm.ctypes.data_as(ctypes.c_void_p))
                gl.glDrawElements(0x0004, len(fm) * 3, 0x1405, fm.ctypes.data_as(ctypes.c_void_p))

            gl.glDisable(0x8037)

        # 2. ワイヤーフレーム描画 (グリッド線)
        if self.show_wireframe:
            gl.glDisable(0x0B50) # GL_LIGHTING
            gl.glPolygonMode(0x0408, 0x1B01) # GL_FRONT_AND_BACK, GL_LINE
            gl.glColor3f(ctypes.c_float(0.55), ctypes.c_float(0.68), ctypes.c_float(0.82))
            if self.show_fin and self.fin_mesh is not None:
                vf = np.ascontiguousarray(self.fin_mesh.vertices, dtype=np.float64)
                ff = np.ascontiguousarray(self.fin_mesh.faces, dtype=np.uint32)
                gl.glVertexPointer(3, 0x140A, 0, vf.ctypes.data_as(ctypes.c_void_p))
                gl.glDrawElements(0x0004, len(ff) * 3, 0x1405, ff.ctypes.data_as(ctypes.c_void_p))
            if self.show_main_wing and self.main_mesh is not None:
                vm = np.ascontiguousarray(self.main_mesh.vertices, dtype=np.float64)
                fm = np.ascontiguousarray(self.main_mesh.faces, dtype=np.uint32)
                gl.glVertexPointer(3, 0x140A, 0, vm.ctypes.data_as(ctypes.c_void_p))
                gl.glDrawElements(0x0004, len(fm) * 3, 0x1405, fm.ctypes.data_as(ctypes.c_void_p))
            gl.glPolygonMode(0x0408, 0x1B02) # GL_FRONT_AND_BACK, GL_FILL
            gl.glEnable(0x0B50)

        # 3. スパーライン (Amber色)
        if self.show_spar_line and self.fin_mesh is not None and 'spar_line' in self.fin_mesh.metadata:
            spar_pts = self.fin_mesh.metadata['spar_line']
            if spar_pts is not None and len(spar_pts) > 1:
                gl.glDisable(0x0B50)
                gl.glColor3f(ctypes.c_float(0.96), ctypes.c_float(0.62), ctypes.c_float(0.04))
                gl.glLineWidth(ctypes.c_float(2.5))
                gl.glBegin(0x0001) # GL_LINES
                for i in range(len(spar_pts) - 1):
                    p0, p1 = spar_pts[i], spar_pts[i+1]
                    gl.glVertex3d(ctypes.c_double(p0[0]), ctypes.c_double(p0[1]), ctypes.c_double(p0[2]))
                    gl.glVertex3d(ctypes.c_double(p1[0]), ctypes.c_double(p1[1]), ctypes.c_double(p1[2]))
                gl.glEnd()

        # 4. XYZ座標軸 (原点)
        gl.glDisable(0x0B50)
        gl.glLineWidth(ctypes.c_float(2.0))
        gl.glBegin(0x0001)
        # X: 赤
        gl.glColor3f(ctypes.c_float(0.94), ctypes.c_float(0.27), ctypes.c_float(0.27))
        gl.glVertex3d(ctypes.c_double(0.0), ctypes.c_double(0.0), ctypes.c_double(0.0))
        gl.glVertex3d(ctypes.c_double(50.0), ctypes.c_double(0.0), ctypes.c_double(0.0))
        # Y: 緑
        gl.glColor3f(ctypes.c_float(0.13), ctypes.c_float(0.77), ctypes.c_float(0.37))
        gl.glVertex3d(ctypes.c_double(0.0), ctypes.c_double(0.0), ctypes.c_double(0.0))
        gl.glVertex3d(ctypes.c_double(0.0), ctypes.c_double(50.0), ctypes.c_double(0.0))
        # Z: 青
        gl.glColor3f(ctypes.c_float(0.23), ctypes.c_float(0.51), ctypes.c_float(0.96))
        gl.glVertex3d(ctypes.c_double(0.0), ctypes.c_double(0.0), ctypes.c_double(0.0))
        gl.glVertex3d(ctypes.c_double(0.0), ctypes.c_double(0.0), ctypes.c_double(50.0))
        gl.glEnd()

        gl.glDisableClientState(0x8075)
        gl.glDisableClientState(0x8074)

        self.ctx.swapBuffers(self)
        if self.parent_widget is not None and hasattr(self.parent_widget, 'update_hud'):
            self.parent_widget.update_hud()


class FinCAD3DWidget(QWidget):
    """
    3D CAD メッシュビューポートコンテナ。
    OpenGL ウィンドウコンテナと操作 HUD を統合。
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # モデル情報ヘッダー
        self.info_label = QLabel("3D モデル未生成")
        self.info_label.setStyleSheet("background-color: #0b0f19; color: #38bdf8; font-weight: bold; font-size: 11px; padding: 4px 10px; border-bottom: 1px solid #1e293b;")
        layout.addWidget(self.info_label)

        # OpenGL 3D ウィンドウ
        self.gl_win = FinGLWindow(parent_widget=self)
        self.container = QWidget.createWindowContainer(self.gl_win, self)
        self.container.setFocusPolicy(Qt.StrongFocus)
        layout.addWidget(self.container, stretch=1)

        # 操作ヒントフッター
        self.hud_label = QLabel("【操作】左ドラッグ: 視点回転 | 中ボタンドラッグ: 平行移動 | ホイール: ズーム | ダブルクリック: 全体フィット")
        self.hud_label.setStyleSheet("background-color: #0b0f19; color: #94a3b8; font-size: 11px; padding: 4px 10px; border-top: 1px solid #1e293b;")
        layout.addWidget(self.hud_label)

    def set_data(self, fin_mesh, main_mesh=None, color_rgba=None, style_name="Fin"):
        self.gl_win.set_data(fin_mesh, main_mesh, color_rgba)
        if fin_mesh is not None:
            v_fin = fin_mesh.vertices
            span_val = v_fin[:, 1].max() - v_fin[:, 1].min()
            chord_val = v_fin[:, 0].max() - v_fin[:, 0].min()
            height_val = v_fin[:, 2].max() - v_fin[:, 2].min()
            self.info_label.setText(
                f"Style: {style_name} | Span (Y): {span_val:.1f} mm | Height (Z): {height_val:.1f} mm | Max Chord: {chord_val:.1f} mm"
            )
        else:
            self.info_label.setText("3D モデル未生成")
        self.update_hud()

    def update_hud(self):
        zoom_pct = int((self.gl_win.target_dist / max(1.0, self.gl_win.dist)) * 100)
        self.hud_label.setText(
            f"方位角: {self.gl_win.azim:.0f}° | 仰角: {self.gl_win.elev:.0f}° | ズーム: {zoom_pct}% | "
            "左ドラッグ: 回転 | 中ボタンドラッグ: 平行移動 | ホイール: ズーム | ダブルクリック: 全体フィット"
        )

    def set_isometric_view(self):
        self.gl_win.azim = -45.0
        self.gl_win.elev = 25.0
        self.gl_win.dist = self.gl_win.target_dist
        self.gl_win.center = self.gl_win.initial_center.copy()
        self.gl_win.render_gl()

    def set_top_view(self):
        self.gl_win.azim = 0.0
        self.gl_win.elev = 89.5
        self.gl_win.dist = self.gl_win.target_dist
        self.gl_win.center = self.gl_win.initial_center.copy()
        self.gl_win.render_gl()

    def set_front_view(self):
        self.gl_win.azim = 0.0
        self.gl_win.elev = 0.0
        self.gl_win.dist = self.gl_win.target_dist
        self.gl_win.center = self.gl_win.initial_center.copy()
        self.gl_win.render_gl()

    def set_side_view(self):
        self.gl_win.azim = 90.0
        self.gl_win.elev = 0.0
        self.gl_win.dist = self.gl_win.target_dist
        self.gl_win.center = self.gl_win.initial_center.copy()
        self.gl_win.render_gl()

    def fit_to_content(self):
        self.gl_win.fit_to_content()

    def set_show_solid(self, val: bool):
        self.gl_win.show_solid = val
        self.gl_win.render_gl()

    def set_show_wireframe(self, val: bool):
        self.gl_win.show_wireframe = val
        self.gl_win.render_gl()

    def set_show_fin(self, val: bool):
        self.gl_win.show_fin = val
        self.gl_win.render_gl()

    def set_show_main_wing(self, val: bool):
        self.gl_win.show_main_wing = val
        self.gl_win.render_gl()

    def set_show_spar_line(self, val: bool):
        self.gl_win.show_spar_line = val
        self.gl_win.render_gl()

    @property
    def show_solid(self):
        return self.gl_win.show_solid

    @property
    def show_wireframe(self):
        return self.gl_win.show_wireframe

    @property
    def show_fin(self):
        return self.gl_win.show_fin

    @property
    def show_main_wing(self):
        return self.gl_win.show_main_wing

    @property
    def show_spar_line(self):
        return self.gl_win.show_spar_line


from core.fin_engine import WingtipFinEngine


class PySideWingtipFinWindow(QMainWindow):
    """PySide6版 翼端フィン設計ウィンドウ (統一ダークモード)"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("WingGenerator - Wingtip Fin Generator (PySide6 CAD)")
        self.resize(1380, 890)
        self.setMinimumSize(1100, 750)

        self.engine = WingtipFinEngine()

        self.colors_dict = {
            "Styrofoam (Blue)": [56, 189, 248, 255],
            "Carbon Fiber (Black)": [148, 163, 184, 255],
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
        # ウィンドウ全体に統一ダークモードスタイルシートを適用
        self.setStyleSheet("""
            QMainWindow {
                background-color: #0b0f19;
            }
            QWidget {
                color: #e2e8f0;
                font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
            }
            QScrollArea {
                background-color: #0b0f19;
                border: none;
            }
            QGroupBox {
                background-color: #111827;
                border: 1px solid #1f2937;
                border-radius: 6px;
                margin-top: 14px;
                padding-top: 14px;
                font-weight: bold;
                color: #38bdf8;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                subcontrol-position: top left;
                left: 10px;
                padding: 0 4px;
            }
            QLabel {
                color: #cbd5e1;
                font-size: 11px;
            }
            QLineEdit, QDoubleSpinBox, QSpinBox, QComboBox {
                background-color: #1e293b;
                border: 1px solid #334155;
                border-radius: 4px;
                padding: 4px 6px;
                color: #f8fafc;
                font-size: 11px;
            }
            QLineEdit:focus, QDoubleSpinBox:focus, QSpinBox:focus, QComboBox:focus {
                border: 1px solid #38bdf8;
            }
            QComboBox QAbstractItemView {
                background-color: #1e293b;
                color: #f8fafc;
                selection-background-color: #0284c7;
                selection-color: #ffffff;
                border: 1px solid #334155;
            }
            QPushButton {
                background-color: #1e293b;
                color: #f8fafc;
                border: 1px solid #334155;
                border-radius: 4px;
                padding: 5px 10px;
                font-size: 11px;
            }
            QPushButton:hover {
                background-color: #334155;
                border-color: #475569;
            }
            QPushButton:pressed {
                background-color: #0f172a;
            }
            QCheckBox {
                color: #cbd5e1;
                font-size: 11px;
                spacing: 5px;
            }
            QCheckBox::indicator {
                width: 14px;
                height: 14px;
                border-radius: 3px;
                border: 1px solid #475569;
                background-color: #1e293b;
            }
            QCheckBox::indicator:checked {
                background-color: #0284c7;
                border: 1px solid #38bdf8;
            }
            QSplitter::handle {
                background-color: #1f2937;
                width: 2px;
            }
        """)

        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QHBoxLayout(central_widget)
        main_layout.setContentsMargins(8, 8, 8, 8)
        main_layout.setSpacing(8)

        splitter = QSplitter(Qt.Horizontal)
        main_layout.addWidget(splitter)

        # ==========================================
        # 左パネル: パラメータ設定 (スクロール可能)
        # ==========================================
        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QFrame.NoFrame)
        left_scroll.setMinimumWidth(390)

        left_content = QWidget()
        left_content.setStyleSheet("background-color: #0b0f19;")
        self.left_vbox = QVBoxLayout(left_content)
        self.left_vbox.setContentsMargins(4, 4, 10, 4)
        self.left_vbox.setSpacing(10)

        title_lbl = QLabel("Wingtip Fin Parameters")
        title_lbl.setFont(QFont("Arial", 14, QFont.Bold))
        title_lbl.setStyleSheet("color: #f8fafc; margin-bottom: 2px;")
        self.left_vbox.addWidget(title_lbl)

        # --- 1. 基本設定 ---
        grp_base = QGroupBox("Wingtip Fin Settings")
        lay_base = QFormLayout(grp_base)
        lay_base.setContentsMargins(10, 12, 10, 10)
        lay_base.setSpacing(8)

        h_af = QHBoxLayout()
        self.txt_airfoil = QLineEdit()
        self.txt_airfoil.setPlaceholderText("未選択 (デフォルト翼型)")
        btn_af_browse = QPushButton("Browse")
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
        lay_base.addRow("Fin Span / Height:", self.sb_span)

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
        self.cb_side.addItems(["Right", "Left"])
        lay_base.addRow("Wing Side:", self.cb_side)

        self.left_vbox.addWidget(grp_base)

        # --- 2. スタイル選択 & 条件付きパラメータ ---
        grp_style = QGroupBox("Fin Style / Curvature")
        lay_style = QVBoxLayout(grp_style)
        lay_style.setContentsMargins(10, 12, 10, 10)
        lay_style.setSpacing(8)

        f_style_combo = QHBoxLayout()
        f_style_combo.addWidget(QLabel("Style:"))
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
        grp_main = QGroupBox("Main Wing Section (Reference)")
        lay_main = QFormLayout(grp_main)
        lay_main.setContentsMargins(10, 12, 10, 10)
        lay_main.setSpacing(8)

        h_maf = QHBoxLayout()
        self.txt_main_airfoil = QLineEdit()
        self.txt_main_airfoil.setPlaceholderText("未選択 (Tipと同じ)")
        btn_maf_browse = QPushButton("Browse")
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
        grp_color = QGroupBox("Color Preset")
        lay_color = QHBoxLayout(grp_color)
        lay_color.addWidget(QLabel("Preset:"))
        self.cb_color = QComboBox()
        self.cb_color.addItems(list(self.colors_dict.keys()))
        self.cb_color.currentTextChanged.connect(lambda: self.update_preview())
        lay_color.addWidget(self.cb_color)
        self.left_vbox.addWidget(grp_color)

        # --- 5. 設定保存・読込 ---
        h_cfg = QHBoxLayout()
        btn_load_cfg = QPushButton("Load Config (JSON)")
        btn_load_cfg.clicked.connect(self.load_config)
        btn_save_cfg = QPushButton("Save Config (JSON)")
        btn_save_cfg.clicked.connect(self.save_config)
        h_cfg.addWidget(btn_load_cfg)
        h_cfg.addWidget(btn_save_cfg)
        self.left_vbox.addLayout(h_cfg)

        # --- 更新ボタン ---
        btn_update = QPushButton("Update 3D Preview (更新)")
        btn_update.setFont(QFont("Arial", 11, QFont.Bold))
        btn_update.setStyleSheet("""
            QPushButton {
                background-color: #0284c7;
                color: #ffffff;
                padding: 10px;
                border-radius: 5px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #0369a1;
            }
        """)
        btn_update.clicked.connect(self.update_preview)
        self.left_vbox.addWidget(btn_update)

        # --- 6. 3Dモデルエクスポート ---
        grp_export = QGroupBox("Export 3D Model (Fin Only)")
        lay_exp = QVBoxLayout(grp_export)
        lay_exp.setSpacing(6)

        btn_stl = QPushButton("Export STL (3Dプリント用)")
        btn_stl.setStyleSheet("background-color: #16a34a; color: white; font-weight: bold; padding: 7px;")
        btn_stl.clicked.connect(lambda: self.export_model("stl"))
        lay_exp.addWidget(btn_stl)

        btn_obj = QPushButton("Export OBJ (3D CAD / CG用)")
        btn_obj.setStyleSheet("background-color: #ea580c; color: white; font-weight: bold; padding: 7px;")
        btn_obj.clicked.connect(lambda: self.export_model("obj"))
        lay_exp.addWidget(btn_obj)

        btn_glb = QPushButton("Export GLB (glTF 2.0 Web用)")
        btn_glb.setStyleSheet("background-color: #9333ea; color: white; font-weight: bold; padding: 7px;")
        btn_glb.clicked.connect(lambda: self.export_model("glb"))
        lay_exp.addWidget(btn_glb)

        btn_flow5 = QPushButton("Export to flow5 (空力解析 TXT)")
        btn_flow5.setStyleSheet("background-color: #0f172a; color: #38bdf8; font-weight: bold; padding: 7px; border: 1px solid #38bdf8;")
        btn_flow5.clicked.connect(self.export_flow5)
        lay_exp.addWidget(btn_flow5)

        self.left_vbox.addWidget(grp_export)

        # ランチャーへ戻るボタン
        btn_launcher = QPushButton("← Return to Launcher")
        btn_launcher.setStyleSheet("background-color: #334155; color: #94a3b8; padding: 6px;")
        btn_launcher.clicked.connect(self.return_to_launcher)
        self.left_vbox.addWidget(btn_launcher)

        left_scroll.setWidget(left_content)
        splitter.addWidget(left_scroll)

        # ==========================================
        # 右パネル: 3D ワイヤーフレーム CAD ビューポート
        # ==========================================
        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(4)

        # 3D ビューポートインスタンス
        self.cad_3d_view = FinCAD3DWidget(self)

        # 3D ツールバー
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
        btn_iso.clicked.connect(view_3d.set_isometric_view)
        bar.addWidget(btn_iso)

        btn_top = QPushButton("上面 (Top)")
        btn_top.setToolTip("上面視点 (XY平面)")
        btn_top.clicked.connect(view_3d.set_top_view)
        bar.addWidget(btn_top)

        btn_front = QPushButton("正面 (Front)")
        btn_front.setToolTip("正面視点 (XZ平面)")
        btn_front.clicked.connect(view_3d.set_front_view)
        bar.addWidget(btn_front)

        btn_side = QPushButton("側面 (Side)")
        btn_side.setToolTip("側面視点 (YZ平面 / 翼型断面)")
        btn_side.clicked.connect(view_3d.set_side_view)
        bar.addWidget(btn_side)

        btn_fit = QPushButton("全体フィット")
        btn_fit.setToolTip("全体を視界に収める (ダブルクリックでも可)")
        btn_fit.clicked.connect(view_3d.fit_to_content)
        bar.addWidget(btn_fit)

        bar.addSpacing(10)

        chk_solid = QCheckBox("メッシュ (Solid)")
        chk_solid.setChecked(view_3d.show_solid)
        chk_solid.toggled.connect(view_3d.set_show_solid)
        bar.addWidget(chk_solid)

        chk_wire = QCheckBox("ワイヤーフレーム")
        chk_wire.setChecked(view_3d.show_wireframe)
        chk_wire.toggled.connect(view_3d.set_show_wireframe)
        bar.addWidget(chk_wire)

        chk_fin = QCheckBox("フィン")
        chk_fin.setChecked(view_3d.show_fin)
        chk_fin.toggled.connect(view_3d.set_show_fin)
        bar.addWidget(chk_fin)

        chk_main = QCheckBox("主翼リファレンス")
        chk_main.setChecked(view_3d.show_main_wing)
        chk_main.toggled.connect(view_3d.set_show_main_wing)
        bar.addWidget(chk_main)

        chk_spar = QCheckBox("スパーライン")
        chk_spar.setChecked(view_3d.show_spar_line)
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
            self, "Select Airfoil DAT file", "", "DAT Files (*.dat *.txt);;All Files (*.*)"
        )
        if path:
            line_edit.setText(path)
            self.update_preview()

    def _on_style_changed(self, style_text: str):
        is_horner = "Horner" in style_text
        is_winglet = (style_text == "Winglet")
        is_std = not is_horner and style_text != "Round Dome"

        self.frame_horner.setVisible(is_horner)
        self.frame_standard.setVisible(is_std)
        self.frame_winglet.setVisible(is_winglet)

    def get_ui_params(self):
        color_key = self.cb_color.currentText()
        c_rgba = self.colors_dict.get(color_key, [56, 189, 248, 255])
        wing_side = "Left" if self.cb_side.currentText() == "Left" else "Right"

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
            QMessageBox.warning(self, "Preview Error", f"Could not generate 3D preview:\n{str(e)}")

    def export_model(self, file_type: str):
        if self.current_fin_mesh is None:
            self.update_preview()
            if self.current_fin_mesh is None:
                QMessageBox.warning(self, "Error", "No 3D model available to export.")
                return

        path, _ = QFileDialog.getSaveFileName(
            self, f"Save Wingtip Fin Model ({file_type.upper()})",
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
            QMessageBox.information(self, "Export Successful", f"Saved 3D Model to:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "Export Error", f"Could not export 3D model:\n{str(e)}")

    def export_flow5(self):
        if self.current_fin_mesh is None:
            self.update_preview()

        sections = self.current_fin_mesh.metadata.get('flow5_sections', []) if self.current_fin_mesh else []
        if not sections:
            QMessageBox.warning(self, "Export Error", "No section data found. Please update preview first.")
            return

        path, _ = QFileDialog.getSaveFileName(
            self, "Save flow5 Wing Text File",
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
            QMessageBox.information(self, "Export Successful", f"flow5 import text saved to:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "Export Error", f"Failed to export flow5 data:\n{str(e)}")

    def save_config(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Config", "Wingtip_Fin_config.json", "JSON Files (*.json)"
        )
        if not path:
            return
        if not path.endswith(".json"):
            path += ".json"

        try:
            params = self.get_ui_params()
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(params, f, indent=2, ensure_ascii=False)
            QMessageBox.information(self, "Save Successful", f"Saved configuration to:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "Save Error", f"Could not save configuration:\n{str(e)}")

    def load_config(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Load Config", "", "JSON Files (*.json);;All Files (*.*)"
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
            QMessageBox.information(self, "Load Successful", "Configuration loaded successfully.")
        except Exception as e:
            QMessageBox.critical(self, "Load Error", f"Could not load configuration:\n{str(e)}")

    def show_3d_popup(self):
        """3Dプレビューを別ウィンドウで独立表示"""
        if self.current_fin_mesh is None:
            self.update_preview()
            if self.current_fin_mesh is None:
                QMessageBox.warning(self, "Error", "No 3D model available to display.")
                return

        popup = QMainWindow(self)
        popup.setWindowTitle("Wingtip Fin 3D CAD Mesh Preview (Pop-out)")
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
