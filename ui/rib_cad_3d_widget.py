"""
rib_cad_3d_widget.py - Qtネイティブ QPainter による 3D CAD メッシュビューポート

PySide6 + NumPy による高速な 3D 透視投影レンダラー。
OpenGL等の外部依存なしに、単体リブの 3D 押し出しモデルおよび翼全体の 3D アセンブリを
滑らかなオービット回転、パン、ズームでリアルタイムプレビューします。
"""

import numpy as np
import trimesh
from PySide6.QtCore import Qt, QPointF, QRectF, QLineF
from PySide6.QtGui import (
    QPainter, QColor, QPen, QBrush, QFont, QPolygonF,
    QLinearGradient
)
from PySide6.QtWidgets import QWidget


class RibCAD3DWidget(QWidget):
    """
    Foam CAM / Fin CAD と完全に同一の操作体系を持つ
    Qtネイティブ QPainter 3D CAD メッシュビューポート。
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

        # カメラ状態 (Foam CAM / Fin CAD と整合)
        self.azim = -45.0       # 水平方位角 (度, 0~360)
        self.elev = 25.0        # 仰角 (度, -89.5~89.5)
        self.dist = 1200.0      # カメラ距離 (mm)
        self.target_dist = 1200.0
        self.pan_x = 0.0        # スクリーンパン X (px)
        self.pan_y = 0.0        # スクリーンパン Y (px)
        self.center = np.array([0.0, 0.0, 0.0])  # 注視中心点 (mm)

        # 表示フラグ
        self.show_solid = True
        self.show_wireframe = False
        self.show_ribs = True
        self.show_spars = True
        self.show_skins = False  # スキンは初期状態でOFF (骨組みが見えやすいように)
        self.show_stringers = True
        self.show_axes = True

        # 表示モード: 'single' (単体リブ/パーツ) または 'full_wing' (翼全体)
        self.view_mode = 'single'
        self.model_title = "3D Preview"

        # 単体パーツデータ
        self.single_mesh = None
        self.single_color = QColor(56, 189, 248)  # エレクトリックシアン
        self.single_edges = None
        self.single_aux_meshes = []  # [(mesh, color, alpha, edges), ...] 例: スパーパイプ

        # 翼全体パーツデータ: dict of list of (mesh, color, alpha, edges)
        # categories: 'ribs', 'spars', 'skins', 'stringers'
        self.full_wing_parts = {
            'ribs': [],
            'spars': [],
            'skins': [],
            'stringers': [],
        }

        # 3D 空間上の補助線 (LineStrings): [(pts_Nx3, color, width, style), ...]
        self.aux_lines = []

        # マウスドラッグ状態
        self._orbit_active = False
        self._pan_active = False
        self._last_mouse_pos = None
        self._is_dragging = False

    # --- データ設定 API ---

    def clear(self):
        """表示データをクリア"""
        self.single_mesh = None
        self.single_edges = None
        self.single_aux_meshes = []
        for cat in self.full_wing_parts:
            self.full_wing_parts[cat] = []
        self.aux_lines = []
        self.update()

    def set_single_model(self, mesh: trimesh.Trimesh, color_rgba=None, title="Single Model",
                         aux_meshes=None, aux_lines=None):
        """
        普段の2Dプレビューのモデルを 3D 表示するためのデータを設定。
        """
        self.view_mode = 'single'
        self.model_title = title
        self.single_mesh = mesh
        if color_rgba is not None:
            self.single_color = QColor(int(color_rgba[0]), int(color_rgba[1]), int(color_rgba[2]))
        else:
            self.single_color = QColor(56, 189, 248)

        if mesh is not None and hasattr(mesh, 'edges_unique'):
            self.single_edges = mesh.edges_unique
        else:
            self.single_edges = None

        self.single_aux_meshes = []
        if aux_meshes:
            for m, col, alp in aux_meshes:
                edges = m.edges_unique if hasattr(m, 'edges_unique') else None
                self.single_aux_meshes.append((m, col, alp, edges))

        self.aux_lines = aux_lines or []
        self._recompute_bounds_and_fit()
        self.update()

    def set_full_wing_models(self, scene_geoms: dict, title="Full Wing Assembly", aux_lines=None):
        """
        設計中の翼全体の 3D モデル（scene_geoms 辞書）を設定。
        """
        self.view_mode = 'full_wing'
        self.model_title = title
        self.aux_lines = aux_lines or []

        for cat in self.full_wing_parts:
            self.full_wing_parts[cat] = []

        if not scene_geoms:
            self.update()
            return

        # カテゴリ分類と色分け
        for name, mesh in scene_geoms.items():
            if mesh is None or not hasattr(mesh, 'vertices') or len(mesh.vertices) == 0:
                continue

            edges = mesh.edges_unique if hasattr(mesh, 'edges_unique') and len(mesh.faces) < 15000 else None
            lower_name = name.lower()

            if 'carbon' in lower_name:
                col = np.array([34, 197, 94])   # Emerald Green
                cat = 'ribs'
                alp = 255
            elif 'rib' in lower_name or 'balsa' in lower_name:
                col = np.array([56, 189, 248])  # Electric Cyan
                cat = 'ribs'
                alp = 255
            elif 'spar' in lower_name or 'pipe' in lower_name or 'bolt' in lower_name or 'sleeve' in lower_name or 'connector' in lower_name:
                if 'main' in lower_name:
                    col = np.array([100, 116, 139])  # Slate Carbon
                elif 'front' in lower_name:
                    col = np.array([245, 158, 11])   # Amber / Gold
                elif 'rear' in lower_name:
                    col = np.array([59, 130, 246])   # Royal Blue
                else:
                    col = np.array([148, 163, 184])  # Silver Slate
                cat = 'spars'
                alp = 255
            elif 'skin' in lower_name or 'plank' in lower_name or 'film' in lower_name:
                col = np.array([241, 245, 249])      # Semi-transparent White
                cat = 'skins'
                alp = 120
            elif 'stringer' in lower_name or 'cap' in lower_name:
                col = np.array([217, 119, 6])        # Wood Amber
                cat = 'stringers'
                alp = 255
            elif 'wire' in lower_name or 'xbrace' in lower_name:
                col = np.array([239, 68, 68])        # Red
                cat = 'stringers'
                alp = 255
            else:
                col = np.array([148, 163, 184])
                cat = 'spars'
                alp = 255

            self.full_wing_parts[cat].append((mesh, col, alp, edges))

        self._recompute_bounds_and_fit()
        self.update()

    def _recompute_bounds_and_fit(self):
        """注視点中心とカメラ距離を自動フィット"""
        all_verts = []
        if self.view_mode == 'single':
            if self.single_mesh is not None:
                all_verts.append(self.single_mesh.vertices)
            for m, _, _, _ in self.single_aux_meshes:
                all_verts.append(m.vertices)
        else:
            for cat, parts in self.full_wing_parts.items():
                for m, _, _, _ in parts:
                    all_verts.append(m.vertices)

        if not all_verts:
            self.center = np.array([0.0, 0.0, 0.0])
            self.target_dist = 1200.0
            return

        v_cat = np.vstack(all_verts)
        min_b = np.min(v_cat, axis=0)
        max_b = np.max(v_cat, axis=0)
        self.center = (min_b + max_b) * 0.5
        diag = float(np.linalg.norm(max_b - min_b))
        self.target_dist = max(150.0, diag * 1.35)
        self.dist = self.target_dist
        self.pan_x = 0.0
        self.pan_y = 0.0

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

    # --- 表示トグル ---

    def set_show_solid(self, val: bool):
        self.show_solid = val
        self.update()

    def set_show_wireframe(self, val: bool):
        self.show_wireframe = val
        self.update()

    def set_show_ribs(self, val: bool):
        self.show_ribs = val
        self.update()

    def set_show_spars(self, val: bool):
        self.show_spars = val
        self.update()

    def set_show_skins(self, val: bool):
        self.show_skins = val
        self.update()

    def set_show_stringers(self, val: bool):
        self.show_stringers = val
        self.update()

    # --- マウス・操作イベント ---

    def mousePressEvent(self, event):
        pos = event.position() if hasattr(event, 'position') else event.pos()
        self._last_mouse_pos = QPointF(pos.x(), pos.y())
        self._is_dragging = True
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
                # ターンテーブル回転 (右ドラッグでモデルが右旋回)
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
        self._is_dragging = False
        if event.button() == Qt.LeftButton:
            self._orbit_active = False
            self.setCursor(Qt.ArrowCursor)
            self.update()
            event.accept()
        elif event.button() in (Qt.RightButton, Qt.MiddleButton):
            self._pan_active = False
            self.setCursor(Qt.ArrowCursor)
            self.update()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() in (Qt.LeftButton, Qt.MiddleButton):
            self.fit_to_content()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        factor = 0.88 if delta > 0 else 1.14
        self.dist = float(np.clip(self.dist * factor, 20.0, 50000.0))
        self.update()
        event.accept()

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key_R:
            self.fit_to_content()
            event.accept()
        elif key == Qt.Key_1:
            self.set_isometric_view()
            event.accept()
        elif key == Qt.Key_2:
            self.set_top_view()
            event.accept()
        elif key == Qt.Key_3:
            self.set_front_view()
            event.accept()
        elif key == Qt.Key_4:
            self.set_side_view()
            event.accept()
        elif key == Qt.Key_S:
            self.set_show_solid(not self.show_solid)
            event.accept()
        elif key == Qt.Key_W:
            self.set_show_wireframe(not self.show_wireframe)
            event.accept()
        elif key in (Qt.Key_Plus, Qt.Key_Equal):
            self.dist = float(np.clip(self.dist * 0.88, 20.0, 50000.0))
            self.update()
            event.accept()
        elif key in (Qt.Key_Minus, Qt.Key_Underscore):
            self.dist = float(np.clip(self.dist * 1.14, 20.0, 50000.0))
            self.update()
            event.accept()
        else:
            super().keyPressEvent(event)

    # --- 3D透視投影数学演算 ---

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
            return np.empty((0, 2)), np.empty(0)
        d = pts - self.center
        xc = d @ cam_u
        yc = d @ cam_v
        zc = self.dist + d @ cam_w
        zc = np.maximum(zc, 1.0)
        f = (height * 0.5) / np.tan(np.radians(22.5))  # FOV 45 deg
        xs = width * 0.5 + self.pan_x + (xc / zc) * f
        ys = height * 0.5 + self.pan_y - (yc / zc) * f
        return np.column_stack([xs, ys]), zc

    # --- レンダリング処理 ---

    def paintEvent(self, event):
        painter = QPainter(self)
        self.draw(painter, self.width(), self.height())

    def draw(self, painter: QPainter, w: int, h: int):
        painter.setRenderHint(QPainter.Antialiasing, True)

        # 1. 背景グラデーション (Dark Slate CAD Theme)
        grad = QLinearGradient(0, 0, 0, h)
        grad.setColorAt(0.0, QColor(15, 23, 42))   # #0f172a
        grad.setColorAt(1.0, QColor(3, 7, 18))     # #030712
        painter.fillRect(0, 0, w, h, grad)

        # 収集する描画パーツリスト: [(mesh, base_col, alpha, edges), ...]
        mesh_parts = []
        if self.view_mode == 'single':
            if self.single_mesh is not None:
                base_c = np.array([self.single_color.red(), self.single_color.green(), self.single_color.blue()])
                mesh_parts.append((self.single_mesh, base_c, 255, self.single_edges))
            for m, col, alp, edges in self.single_aux_meshes:
                mesh_parts.append((m, col, alp, edges))
        else:
            if self.show_ribs:
                mesh_parts.extend(self.full_wing_parts['ribs'])
            if self.show_spars:
                mesh_parts.extend(self.full_wing_parts['spars'])
            if self.show_skins:
                mesh_parts.extend(self.full_wing_parts['skins'])
            if self.show_stringers:
                mesh_parts.extend(self.full_wing_parts['stringers'])

        if not mesh_parts and not self.aux_lines:
            painter.setPen(QColor(148, 163, 184))
            painter.setFont(QFont('Sans-serif', 11))
            msg = '3Dモデルが生成されていません\nリブを選択するか「Update 3D」を押してください' if self.view_mode == 'single' else '翼全体の3Dモデルが生成されていません\n「Update Full Wing」を押してください'
            painter.drawText(QRectF(0, 0, w, h), Qt.AlignCenter, msg)
            self._draw_hud(painter, w, h, 0, 0)
            return

        cam_u, cam_v, cam_w = self._get_camera_basis()

        # 平行光源 (右上前方)
        light_dir = np.array([0.4, -0.6, 0.7])
        light_dir /= np.linalg.norm(light_dir)

        total_faces_count = sum(len(m.faces) for m, _, _, _ in mesh_parts if hasattr(m, 'faces'))
        total_verts_count = sum(len(m.vertices) for m, _, _, _ in mesh_parts if hasattr(m, 'vertices'))

        # スマートLOD: ドラッグ中で面数が 8,000 面を超える巨大モデルの場合はワイヤーフレームで 60FPS レンダリング
        use_fast_drag = self._is_dragging and total_faces_count > 8000
        should_render_solid = self.show_solid and not use_fast_drag

        # 2. ソリッドメッシュ描画 (画面空間バックフェイスカリング + 深度ソート)
        if should_render_solid:
            # 描画対象ポリゴンを全パーツ集約して深度ソート
            all_rendered_faces = []
            for m, base_col, alpha, _ in mesh_parts:
                if not hasattr(m, 'faces') or len(m.faces) == 0:
                    continue
                v = m.vertices
                f = m.faces
                s_pts, zc_all = self._project(v, w, h, cam_u, cam_v, cam_w)

                # 画面空間での正確な外積チェック (2D Backface Culling)
                p0 = s_pts[f[:, 0]]
                p1 = s_pts[f[:, 1]]
                p2 = s_pts[f[:, 2]]
                cross2d = (p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1]) - (p1[:, 1] - p0[:, 1]) * (p2[:, 0] - p0[:, 0])
                front_mask = cross2d < 0
                valid_idx = np.where(front_mask)[0]

                if len(valid_idx) == 0:
                    continue

                f_zc = (zc_all[f[valid_idx, 0]] + zc_all[f[valid_idx, 1]] + zc_all[f[valid_idx, 2]]) / 3.0
                normals = m.face_normals[valid_idx] if hasattr(m, 'face_normals') else np.zeros((len(valid_idx), 3))
                diffuse = np.maximum(0.28, np.abs(normals @ light_dir))

                for i, idx in enumerate(valid_idx):
                    face = f[idx]
                    poly_pts = (
                        (s_pts[face[0], 0], s_pts[face[0], 1]),
                        (s_pts[face[1], 0], s_pts[face[1], 1]),
                        (s_pts[face[2], 0], s_pts[face[2], 1]),
                    )
                    all_rendered_faces.append((f_zc[i], poly_pts, base_col, alpha, diffuse[i]))

            if all_rendered_faces:
                # 遠い順 (大 -> 小) にソートして奥から描画
                all_rendered_faces.sort(key=lambda item: item[0], reverse=True)

                # 最大描画数制限（万が一の過負荷防止）
                max_faces = 15000 if not self._is_dragging else 6000
                faces_to_draw = all_rendered_faces if len(all_rendered_faces) <= max_faces else all_rendered_faces[-max_faces:]

                for _, poly_pts, base_col, alpha, val in faces_to_draw:
                    poly = QPolygonF([
                        QPointF(poly_pts[0][0], poly_pts[0][1]),
                        QPointF(poly_pts[1][0], poly_pts[1][1]),
                        QPointF(poly_pts[2][0], poly_pts[2][1]),
                    ])
                    cr = int(np.clip(base_col[0] * val, 0, 255))
                    cg = int(np.clip(base_col[1] * val, 0, 255))
                    cb = int(np.clip(base_col[2] * val, 0, 255))
                    painter.setBrush(QBrush(QColor(cr, cg, cb, alpha)))
                    painter.setPen(QPen(QColor(cr, cg, cb, alpha), 0.7))
                    painter.drawPolygon(poly)

        # 3. ワイヤーフレーム描画 (個別トグル または ドラッグ時ファストパス)
        if self.show_wireframe or use_fast_drag or (not self.show_solid):
            wire_pen = QPen(QColor(148, 163, 184, 180), 0.9, Qt.SolidLine)
            painter.setPen(wire_pen)

            for m, base_col, _, edges in mesh_parts:
                if edges is None:
                    # エッジ未キャッシュの場合は faces から抽出
                    if hasattr(m, 'faces') and len(m.faces) > 0:
                        edges = m.edges_unique
                if edges is None or len(edges) == 0:
                    continue

                # 巨大メッシュの場合は間引き
                step = 1
                if len(edges) > 8000:
                    step = 2 if len(edges) < 20000 else 3

                s_pts, _ = self._project(m.vertices, w, h, cam_u, cam_v, cam_w)
                e_sub = edges[::step]
                p0 = s_pts[e_sub[:, 0]]
                p1 = s_pts[e_sub[:, 1]]
                lines = [QLineF(p0[i, 0], p0[i, 1], p1[i, 0], p1[i, 1]) for i in range(len(e_sub))]
                painter.drawLines(lines)

        # 4. 補助線 (スパー軸、弦長ライン、アライメント線等)
        if self.aux_lines:
            for pts, col, width, style in self.aux_lines:
                if pts is not None and len(pts) > 1:
                    s_line, _ = self._project(pts, w, h, cam_u, cam_v, cam_w)
                    painter.setPen(QPen(QColor(col), width, style))
                    for i in range(len(s_line) - 1):
                        painter.drawLine(QPointF(s_line[i, 0], s_line[i, 1]), QPointF(s_line[i+1, 0], s_line[i+1, 1]))

        # 5. 左下 3D 座標軸インジケーター (XYZ Triad)
        if self.show_axes:
            self._draw_axes_triad(painter, w, h, cam_u, cam_v)

        # 6. HUD 情報オーバーレイ
        self._draw_hud(painter, w, h, total_verts_count, total_faces_count)

    def _draw_axes_triad(self, painter: QPainter, w: int, h: int, cam_u, cam_v):
        """左下に 3D XYZ 座標軸インジケーターを描画"""
        triad_cx, triad_cy = 65.0, h - 65.0
        triad_len = 38.0
        axes_world = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])
        colors = [QColor(239, 68, 68), QColor(34, 197, 94), QColor(56, 189, 248)]
        labels = ['X (Chord)', 'Y (Span)', 'Z (Up)']

        for ax, col, lbl in zip(axes_world, colors, labels):
            x2d = triad_cx + triad_len * np.dot(ax, cam_u)
            y2d = triad_cy - triad_len * np.dot(ax, cam_v)
            painter.setPen(QPen(col, 2.0))
            painter.drawLine(QPointF(triad_cx, triad_cy), QPointF(x2d, y2d))
            painter.setFont(QFont('Monospace', 8, QFont.Bold))
            painter.drawText(QPointF(x2d + 3, y2d + 3), lbl)

    def _draw_hud(self, painter: QPainter, w: int, h: int, n_verts: int, n_faces: int):
        """左上と右上にモデル情報およびショートカットヒントを描画"""
        # 左上: タイトル & メッシュ統計
        painter.setPen(QColor(248, 250, 252))
        painter.setFont(QFont('Sans-serif', 10, QFont.Bold))
        painter.drawText(14, 24, self.model_title)

        if n_faces > 0:
            painter.setFont(QFont('Monospace', 8))
            painter.setPen(QColor(148, 163, 184))
            stat_str = f"Verts: {n_verts:,} | Faces: {n_faces:,} | Azim: {self.azim:.1f}° | Elev: {self.elev:.1f}°"
            painter.drawText(14, 40, stat_str)

        # 右上: 操作案内
        painter.setFont(QFont('Sans-serif', 8))
        painter.setPen(QColor(148, 163, 184))
        hint = "Left-drag: Orbit | Middle/Right-drag: Pan | Wheel: Zoom | Dbl-click / R: Fit | 1-4: Views | S/W: Solid/Wire"
        painter.drawText(QRectF(w - 620, 10, 606, 20), Qt.AlignRight, hint)
