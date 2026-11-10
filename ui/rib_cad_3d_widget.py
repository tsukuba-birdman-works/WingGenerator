"""
rib_cad_3d_widget.py - Qtネイティブ QPainter による 3D CAD メッシュビューポート

PySide6 + NumPy による高速な 3D 透視投影レンダラー。
OpenGL等の外部依存なしに、単体リブの 3D 押し出しモデルおよび翼全体の 3D アセンブリを
滑らかなオービット回転、パン、ズームでリアルタイムプレビューします。
"""

import numpy as np
import trimesh
from PySide6.QtCore import Qt, QPointF, QRectF, QLineF, QTimer, Signal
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
    bg_theme_changed = Signal(str, object)  # (theme_name, custom_color)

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

        # 背景テーマ: 'dark' (デフォルト), 'gray' (CADグレー), 'light' (スタジオホワイト), 'navy' (設計紺), 'custom'
        self.bg_theme = 'dark'
        self.custom_bg_color = None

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

        # 表示スタイル:
        # 'category'  : 1. パーツごとにわかりやすい色分け (高コントラストCADカラー)
        # 'realistic' : 2. 実際のパーツの色 (3D outputのマテリアル定義を参照)
        # 'gray'      : 3. グレー (統一されたテクニカルCADクレイ)
        # 'wireframe' : 4. ワイヤーフレームのみ
        self.render_style = 'category'

        # 単体パーツデータ
        self.single_parts = []       # list of dict (複数パーツ構成モデル用)
        self.single_mesh = None
        self.single_color = QColor(56, 189, 248)  # エレクトリックシアン
        self.single_colors = {}
        self.single_edges = None
        self.single_aux_meshes = []  # list of dict

        # 翼全体パーツデータ: dict of list of dict
        # categories: 'ribs', 'spars', 'skins', 'stringers'
        self.full_wing_parts = {
            'ribs': [],
            'spars': [],
            'skins': [],
            'stringers': [],
        }

        # 3D 空間上の補助線 (LineStrings): [(pts_Nx3, color, width, style), ...]
        self.aux_lines = []

        # マウスドラッグ状態 & インタラクティブ高速追従
        self._orbit_active = False
        self._pan_active = False
        self._last_mouse_pos = None
        self._is_dragging = False
        self._is_interacting = False

        # 操作中の高FPS維持 & 停止後の自動高精細レンダリング用デバウンスタイマー
        self._interaction_timer = QTimer(self)
        self._interaction_timer.setSingleShot(True)
        self._interaction_timer.timeout.connect(self._on_interaction_timeout)

    def _start_interaction(self, debounce_ms=160):
        """操作開始時に呼び出し、高速追従モードを開始してデバウンスタイマーをリスタート"""
        self._is_interacting = True
        self._interaction_timer.start(debounce_ms)
        self.update()

    def _on_interaction_timeout(self):
        """操作停止後、自動的に高精細フルソリッド描画を実行"""
        self._is_interacting = False
        self.update()

    # --- スタイル切り替え API ---

    def set_render_style(self, style: str):
        """
        表示スタイルの切り替え:
        1. 'category'   : パーツごとにわかりやすい色分け (高コントラストCADカラー)
        2. 'realistic'  : 実際のパーツの色 (3D outputのマテリアル定義を参照)
        3. 'gray'       : グレー (統一されたテクニカルCADクレイ)
        4. 'wireframe'  : ワイヤーフレームのみ
        """
        key = str(style).lower()
        if 'cat' in key or 'part' in key or 'パーツ' in key or '1' in key:
            self.render_style = 'category'
            self.show_solid = True
            self.show_wireframe = False
        elif 'real' in key or 'mat' in key or '実' in key or '3d' in key or '2' in key:
            self.render_style = 'realistic'
            self.show_solid = True
            self.show_wireframe = False
        elif 'gray' in key or 'grey' in key or 'clay' in key or 'グレー' in key or '3' in key:
            self.render_style = 'gray'
            self.show_solid = True
            self.show_wireframe = False
        elif 'wire' in key or 'ワイヤー' in key or '4' in key:
            self.render_style = 'wireframe'
            self.show_solid = False
            self.show_wireframe = True
        else:
            self.render_style = 'category'
            self.show_solid = True
            self.show_wireframe = False
        self.update()

    def get_render_style(self) -> str:
        return self.render_style

    # --- 背景テーマ切り替え API ---

    def set_background_theme(self, theme: str, custom_color=None):
        """
        背景テーマの切り替え:
        - 'dark'   : ダークスレート (デフォルト)
        - 'gray'   : ニュートラルCADグレー (黒いカーボンパーツも水色パーツも最も見やすい推奨色)
        - 'light'  : スタジオライトホワイト (カーボンパーツが最高コントラストで明瞭に見える)
        - 'navy'   : ブループリント紺
        - 'custom' : 任意色 (custom_color で指定)
        """
        self.bg_theme = str(theme).lower()
        if custom_color is not None:
            self.custom_bg_color = QColor(custom_color)
        self.update()

    def get_background_theme(self) -> str:
        return self.bg_theme

    def _get_bg_colors(self):
        """現在の背景テーマに応じたグラデーション色 (top_color, bottom_color, is_dark) を返却"""
        th = getattr(self, 'bg_theme', 'dark')
        if th == 'gray':
            # ニュートラルCADグレー: 黒いカーボン材と淡色リブの両方が最高に見やすい
            return QColor(82, 88, 102), QColor(48, 54, 64), True
        elif th == 'light':
            # スタジオライトホワイト: 黒いカーボン材が最大コントラストで明瞭に見える
            return QColor(248, 250, 252), QColor(226, 232, 240), False
        elif th == 'navy':
            # ブループリント紺
            return QColor(30, 58, 95), QColor(15, 30, 50), True
        elif th == 'custom' and getattr(self, 'custom_bg_color', None) is not None:
            c = self.custom_bg_color
            top = c.lighter(115)
            bot = c.darker(125)
            is_dark = (c.red() * 0.299 + c.green() * 0.587 + c.blue() * 0.114) < 130
            return top, bot, is_dark
        else:
            # dark (デフォルト: ダークスレートCAD)
            return QColor(15, 23, 42), QColor(3, 7, 18), True

    # --- データ設定 API ---

    def clear(self):
        """表示データをクリア"""
        self.single_mesh = None
        self.single_edges = None
        self.single_colors = {}
        self.single_aux_meshes = []
        for cat in self.full_wing_parts:
            self.full_wing_parts[cat] = []
        self.aux_lines = []
        self.update()

    @staticmethod
    def _classify_mesh_part(name: str, mesh):
        """
        パーツ名とメッシュから、表示カテゴリ、各スタイルの色、および深度バイアスを判定する。
        """
        edges = mesh.edges_unique if hasattr(mesh, 'edges_unique') else None
        lower_name = name.lower()

        # 後縁材 (TE) の判定:
        # TE_Skin や TE_Part はスキン(外皮)ではなく通常パーツ(構造部材)として常時描画する
        is_te_part = (lower_name == 'te_skin') or ('te_part' in lower_name) or (lower_name.startswith('te') and 'cap' not in lower_name and 'balsa' not in lower_name)

        # 実際の外皮スキン（プランク外皮、フィルム）
        is_actual_skin = ('skin' in lower_name or 'plank' in lower_name or 'film' in lower_name) and not is_te_part

        # 表面積層パーツへの Depth Bias（描画深度バイアス）:
        # 画家のアルゴリズム（画素単位Zバッファを持たないQPainter）において、
        # リブ本体の大きなポリゴンが表面の薄い部材（キャップ・バルサ等）の上に誤って覆い被さるのを防止する
        depth_bias = 0.0

        # --- 1. カテゴリ別カラー (Style 1: 高コントラストCAD色分け) ---
        if is_te_part:
            col_cat = np.array([14, 165, 233])   # Vivid Sky Blue (後縁材: 通常パーツとして常時描画)
            cat = 'ribs'
            alp_cat = 255
        elif 'balsa' in lower_name:
            col_cat = np.array([217, 119, 6])    # Wood Amber (後縁バルサ)
            cat = 'ribs'
            alp_cat = 255
            depth_bias = 8.0
        elif 'cap' in lower_name:
            col_cat = np.array([30, 30, 30])     # Carbon Black (リブキャップ / TEキャップ)
            cat = 'ribs'
            alp_cat = 255
            depth_bias = 12.0
        elif 'carbon' in lower_name:
            col_cat = np.array([34, 197, 94])    # Emerald Green (カーボンリブ)
            cat = 'ribs'
            alp_cat = 255
            depth_bias = 6.0
        elif 'rib' in lower_name:
            col_cat = np.array([56, 189, 248])   # Electric Cyan (通常リブ)
            cat = 'ribs'
            alp_cat = 255
        elif 'stringer' in lower_name:
            col_cat = np.array([217, 119, 6])    # Wood Amber (ストリンガー)
            cat = 'stringers'
            alp_cat = 255
        elif 'wire' in lower_name or 'xbrace' in lower_name:
            col_cat = np.array([239, 68, 68])    # Red (Xブレース)
            cat = 'stringers'
            alp_cat = 255
        elif 'spar' in lower_name or 'pipe' in lower_name or 'bolt' in lower_name or 'sleeve' in lower_name or 'connector' in lower_name:
            if 'main' in lower_name:
                col_cat = np.array([100, 116, 139])  # Slate Carbon
            elif 'front' in lower_name:
                col_cat = np.array([245, 158, 11])   # Amber / Gold
            elif 'rear' in lower_name:
                col_cat = np.array([59, 130, 246])   # Royal Blue
            elif 'diag' in lower_name:
                col_cat = np.array([168, 85, 247])   # Violet
            else:
                col_cat = np.array([148, 163, 184])  # Silver Slate
            cat = 'spars'
            alp_cat = 255
        elif is_actual_skin:
            col_cat = np.array([241, 245, 249])      # Semi-transparent White (外皮スキン)
            cat = 'skins'
            alp_cat = 120
        else:
            col_cat = np.array([148, 163, 184])
            cat = 'spars'
            alp_cat = 255

        # --- 2. 実機マテリアル色 (Style 2: 3D output定義の正確な色) ---
        has_fc = hasattr(mesh, 'visual') and hasattr(mesh.visual, 'face_colors') and mesh.visual.face_colors is not None and len(mesh.visual.face_colors) > 0
        if has_fc:
            fc0 = mesh.visual.face_colors[0]
            col_real = np.array(fc0[:3], dtype=np.int32)
            alp_real = int(fc0[3])
        else:
            col_real = col_cat.copy()
            alp_real = 255

        # スキン・フィルム類の透過処理 (内部の骨組みが見えるように。後縁材は通常パーツなので完全不透明)
        if is_actual_skin and alp_real > 140:
            alp_real = 120

        # --- 3. テクニカルCADグレー (Style 3: 統一されたマットクレイ) ---
        if is_actual_skin:
            col_gray = np.array([220, 225, 235], dtype=np.int32)
            alp_gray = 110
        else:
            col_gray = np.array([185, 190, 200], dtype=np.int32)
            alp_gray = 255

        return {
            'name': name,
            'cat': cat,
            'mesh': mesh,
            'edges': edges,
            'depth_bias': depth_bias,
            'category': (col_cat, alp_cat),
            'realistic': (col_real, alp_real),
            'gray': (col_gray, alp_gray)
        }

    def set_single_model(self, model_or_geoms, color_rgba=None, title="Single Model",
                         aux_meshes=None, aux_lines=None, material_name=None):
        """
        普段の2Dプレビューのモデルを 3D 表示するためのデータを設定。
        model_or_geoms: ジオメトリ辞書 dict {name: trimesh.Trimesh} または 単体 trimesh.Trimesh
        """
        self.view_mode = 'single'
        self.model_title = title
        self.aux_lines = aux_lines or []
        self.single_parts = []
        self.single_mesh = None
        self.single_aux_meshes = []

        if isinstance(model_or_geoms, dict):
            for name, mesh in model_or_geoms.items():
                if mesh is None or not hasattr(mesh, 'vertices') or len(mesh.vertices) == 0:
                    continue
                part_item = self._classify_mesh_part(name, mesh)
                self.single_parts.append(part_item)
        else:
            self.single_mesh = model_or_geoms
            col_cat = np.array([56, 189, 248]) if color_rgba is None else np.array(color_rgba[:3], dtype=np.int32)
            alp_cat = 255 if color_rgba is None else int(color_rgba[3]) if len(color_rgba) > 3 else 255
            self.single_color = QColor(int(col_cat[0]), int(col_cat[1]), int(col_cat[2]))

            from core.materials import AVAILABLE_MATERIALS
            if material_name and material_name in AVAILABLE_MATERIALS:
                mat_rgba = AVAILABLE_MATERIALS[material_name]
                col_real = np.array(mat_rgba[:3], dtype=np.int32)
                alp_real = int(mat_rgba[3])
            elif color_rgba is not None:
                col_real = np.array(color_rgba[:3], dtype=np.int32)
                alp_real = alp_cat
            else:
                col_real = np.array([135, 206, 235], dtype=np.int32)
                alp_real = 255

            col_gray = np.array([185, 190, 200], dtype=np.int32)
            alp_gray = 255

            self.single_colors = {
                'category': (col_cat, alp_cat),
                'realistic': (col_real, alp_real),
                'gray': (col_gray, alp_gray)
            }

            if model_or_geoms is not None and hasattr(model_or_geoms, 'edges_unique'):
                self.single_edges = model_or_geoms.edges_unique
            else:
                self.single_edges = None

            if aux_meshes:
                for item in aux_meshes:
                    m = item[0]
                    edges = m.edges_unique if hasattr(m, 'edges_unique') else None
                    c_cat = np.array(item[1][:3], dtype=np.int32)
                    a_cat = int(item[2])
                    c_real = np.array(item[4][:3], dtype=np.int32) if len(item) > 4 else np.array([32, 34, 38], dtype=np.int32)
                    a_real = 255
                    c_gray = np.array([160, 165, 175], dtype=np.int32)
                    a_gray = 255
                    bias = float(item[3]) if len(item) > 3 else 0.0
                    self.single_aux_meshes.append({
                        'mesh': m,
                        'edges': edges,
                        'depth_bias': bias,
                        'category': (c_cat, a_cat),
                        'realistic': (c_real, a_real),
                        'gray': (c_gray, a_gray)
                    })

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

            part_item = self._classify_mesh_part(name, mesh)
            self.full_wing_parts[part_item['cat']].append(part_item)

        self._recompute_bounds_and_fit()
        self.update()

    def _recompute_bounds_and_fit(self):
        """注視点中心とカメラ距離を自動フィット"""
        all_verts = []
        if self.view_mode == 'single':
            if self.single_parts:
                for item in self.single_parts:
                    all_verts.append(item['mesh'].vertices)
            else:
                if self.single_mesh is not None:
                    all_verts.append(self.single_mesh.vertices)
                for item in self.single_aux_meshes:
                    all_verts.append(item['mesh'].vertices)
        else:
            for cat, parts in self.full_wing_parts.items():
                for item in parts:
                    all_verts.append(item['mesh'].vertices)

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
        self._start_interaction(160)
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
                self._start_interaction(160)
            elif self._pan_active:
                self.pan_x += dx
                self.pan_y += dy
                self._start_interaction(160)
        self._last_mouse_pos = curr_pos
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._is_dragging = False
        if event.button() == Qt.LeftButton:
            self._orbit_active = False
            self.setCursor(Qt.ArrowCursor)
            self._start_interaction(100)
            event.accept()
        elif event.button() in (Qt.RightButton, Qt.MiddleButton):
            self._pan_active = False
            self.setCursor(Qt.ArrowCursor)
            self._start_interaction(100)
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
        self._start_interaction(180)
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
        elif key == Qt.Key_C:
            styles = ['category', 'realistic', 'gray', 'wireframe']
            curr_idx = styles.index(self.render_style) if self.render_style in styles else 0
            self.set_render_style(styles[(curr_idx + 1) % len(styles)])
            event.accept()
        elif key == Qt.Key_B:
            themes = ['dark', 'gray', 'light', 'navy']
            curr_th = self.bg_theme if self.bg_theme in themes else 'dark'
            next_th = themes[(themes.index(curr_th) + 1) % len(themes)]
            self.set_background_theme(next_th)
            self.bg_theme_changed.emit(next_th, None)
            event.accept()
        elif key in (Qt.Key_Plus, Qt.Key_Equal):
            self.dist = float(np.clip(self.dist * 0.88, 20.0, 50000.0))
            self._start_interaction(180)
            event.accept()
        elif key in (Qt.Key_Minus, Qt.Key_Underscore):
            self.dist = float(np.clip(self.dist * 1.14, 20.0, 50000.0))
            self._start_interaction(180)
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

        # 1. 背景グラデーション (テーマ適応型)
        top_c, bot_c, is_dark = self._get_bg_colors()
        grad = QLinearGradient(0, 0, 0, h)
        grad.setColorAt(0.0, top_c)
        grad.setColorAt(1.0, bot_c)
        painter.fillRect(0, 0, w, h, grad)

        # 収集する描画パーツリスト: [(mesh, base_col, alpha, edges, depth_bias), ...]
        mesh_parts = []
        style = getattr(self, 'render_style', 'category')
        col_key = 'realistic' if style == 'realistic' else ('gray' if style == 'gray' else 'category')

        if self.view_mode == 'single':
            if self.single_parts:
                for item in self.single_parts:
                    base_c, alp = item[col_key]
                    mesh_parts.append((item['mesh'], base_c, alp, item['edges'], item.get('depth_bias', 0.0)))
            else:
                if self.single_mesh is not None:
                    base_c, alp = self.single_colors.get(col_key, (np.array([56, 189, 248]), 255))
                    mesh_parts.append((self.single_mesh, base_c, alp, self.single_edges, 0.0))
                for item in self.single_aux_meshes:
                    base_c, alp = item[col_key]
                    mesh_parts.append((item['mesh'], base_c, alp, item['edges'], item.get('depth_bias', 0.0)))
        else:
            cat_keys = []
            if self.show_ribs: cat_keys.append('ribs')
            if self.show_spars: cat_keys.append('spars')
            if self.show_skins: cat_keys.append('skins')
            if self.show_stringers: cat_keys.append('stringers')

            for c_k in cat_keys:
                for item in self.full_wing_parts[c_k]:
                    base_c, alp = item[col_key]
                    mesh_parts.append((item['mesh'], base_c, alp, item['edges'], item.get('depth_bias', 0.0)))

        if not mesh_parts and not self.aux_lines:
            painter.setPen(QColor(148, 163, 184) if is_dark else QColor(71, 85, 105))
            painter.setFont(QFont('Sans-serif', 11))
            msg = '3Dモデルが生成されていません\nリブを選択するか「Update 3D」を押してください' if self.view_mode == 'single' else '翼全体の3Dモデルが生成されていません\n「Update Full Wing」を押してください'
            painter.drawText(QRectF(0, 0, w, h), Qt.AlignCenter, msg)
            self._draw_hud(painter, w, h, 0, 0)
            return

        cam_u, cam_v, cam_w = self._get_camera_basis()

        # 平行光源 (右上前方)
        light_dir = np.array([0.4, -0.6, 0.7])
        light_dir /= np.linalg.norm(light_dir)

        total_faces_count = sum(len(m.faces) for m, _, _, _, _ in mesh_parts if hasattr(m, 'faces'))
        total_verts_count = sum(len(m.vertices) for m, _, _, _, _ in mesh_parts if hasattr(m, 'vertices'))

        # スマートLOD: 操作中(ドラッグ・ホイール・視点変更等)で面数が 8,000 面を超える巨大モデルの場合は
        # 100+ FPS の超高速ワイヤーフレームでヌルヌル追従し、操作停止後に高精細ソリッドを描画
        is_fast_mode = (self._is_interacting or self._is_dragging) and total_faces_count > 8000
        should_render_solid = (self.render_style != 'wireframe') and self.show_solid and not is_fast_mode
        should_render_wire = (self.render_style == 'wireframe') or self.show_wireframe or is_fast_mode or (not self.show_solid)

        # 2. ソリッドメッシュ描画 (画面空間バックフェイスカリング + 深度ソート + ベクトル化高速パイプライン)
        if should_render_solid:
            # 翼全体表示時は画面上 0.25px 未満の不可視な微小ポリゴン(リブ肉抜き穴の2mm厚側壁等)を除外
            min_area = 0.25 if self.view_mode == 'full_wing' else 0.0

            all_zc = []
            all_pts0 = []
            all_pts1 = []
            all_pts2 = []
            all_cr = []
            all_cg = []
            all_cb = []
            all_alpha = []

            for m, base_col, alpha, _, bias in mesh_parts:
                if not hasattr(m, 'faces') or len(m.faces) == 0:
                    continue
                v = m.vertices
                f = m.faces
                s_pts, zc_all = self._project(v, w, h, cam_u, cam_v, cam_w)

                # 画面空間での外積チェック (2D Backface & Sub-pixel Culling)
                p0 = s_pts[f[:, 0]]
                p1 = s_pts[f[:, 1]]
                p2 = s_pts[f[:, 2]]
                cross2d = (p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1]) - (p1[:, 1] - p0[:, 1]) * (p2[:, 0] - p0[:, 0])
                front_mask = cross2d < (-2.0 * min_area)
                valid_idx = np.where(front_mask)[0]

                if len(valid_idx) == 0:
                    continue

                f_zc = (zc_all[f[valid_idx, 0]] + zc_all[f[valid_idx, 1]] + zc_all[f[valid_idx, 2]]) / 3.0 - bias
                normals = m.face_normals[valid_idx] if hasattr(m, 'face_normals') else np.zeros((len(valid_idx), 3))
                diffuse = np.maximum(0.28, np.abs(normals @ light_dir))

                crs = np.clip(base_col[0] * diffuse, 0, 255).astype(np.int32)
                cgs = np.clip(base_col[1] * diffuse, 0, 255).astype(np.int32)
                cbs = np.clip(base_col[2] * diffuse, 0, 255).astype(np.int32)

                all_zc.append(f_zc)
                all_pts0.append(p0[valid_idx])
                all_pts1.append(p1[valid_idx])
                all_pts2.append(p2[valid_idx])
                all_cr.append(crs)
                all_cg.append(cgs)
                all_cb.append(cbs)
                all_alpha.append(np.full(len(valid_idx), alpha, dtype=np.int32))

            if all_zc:
                zc_arr = np.concatenate(all_zc)
                pts0_arr = np.concatenate(all_pts0)
                pts1_arr = np.concatenate(all_pts1)
                pts2_arr = np.concatenate(all_pts2)
                cr_arr = np.concatenate(all_cr)
                cg_arr = np.concatenate(all_cg)
                cb_arr = np.concatenate(all_cb)
                alpha_arr = np.concatenate(all_alpha)

                # 遠い順 (大 -> 小) にソートして奥から描画 (画家のアルゴリズム)
                order = np.argsort(-zc_arr)
                pts0_arr = pts0_arr[order]
                pts1_arr = pts1_arr[order]
                pts2_arr = pts2_arr[order]
                cr_arr = cr_arr[order]
                cg_arr = cg_arr[order]
                cb_arr = cb_arr[order]
                alpha_arr = alpha_arr[order]

                # 再利用 QPolygonF & ペン/ブラシキャッシュで描画ループを極限まで高速化
                pen_brush_cache = {}
                poly = QPolygonF([QPointF(), QPointF(), QPointF()])
                n_faces_drawn = len(order)

                for i in range(n_faces_drawn):
                    poly[0] = QPointF(pts0_arr[i, 0], pts0_arr[i, 1])
                    poly[1] = QPointF(pts1_arr[i, 0], pts1_arr[i, 1])
                    poly[2] = QPointF(pts2_arr[i, 0], pts2_arr[i, 1])
                    col_key = (int(cr_arr[i]), int(cg_arr[i]), int(cb_arr[i]), int(alpha_arr[i]))
                    pb = pen_brush_cache.get(col_key)
                    if pb is None:
                        c = QColor(col_key[0], col_key[1], col_key[2], col_key[3])
                        pb = (QPen(c, 0.7), QBrush(c))
                        pen_brush_cache[col_key] = pb
                    painter.setPen(pb[0])
                    painter.setBrush(pb[1])
                    painter.drawPolygon(poly)

        # 3. ワイヤーフレーム描画 (個別トグル または 操作時ファストパス または ワイヤーフレームスタイル)
        if should_render_wire:
            if not is_dark:
                wire_pen = QPen(QColor(30, 41, 59, 220), 0.9, Qt.SolidLine)
            elif self.render_style == 'wireframe':
                wire_pen = QPen(QColor(203, 213, 225, 220), 0.9, Qt.SolidLine)
            else:
                wire_pen = QPen(QColor(148, 163, 184, 180), 0.9, Qt.SolidLine)
            painter.setPen(wire_pen)

            all_lines = []
            for m, base_col, _, edges, _ in mesh_parts:
                if edges is None:
                    if hasattr(m, 'faces') and len(m.faces) > 0:
                        edges = m.edges_unique
                if edges is None or len(edges) == 0:
                    continue

                # 操作中ファストパス時はエッジを間引いて 100+ FPS を確保、静止時は全エッジ描画
                if is_fast_mode and len(edges) > 300:
                    step = max(1, len(edges) // 60)
                else:
                    step = 1

                s_pts, _ = self._project(m.vertices, w, h, cam_u, cam_v, cam_w)
                e_sub = edges[::step] if step > 1 else edges
                p0 = s_pts[e_sub[:, 0]]
                p1 = s_pts[e_sub[:, 1]]
                for i in range(len(e_sub)):
                    all_lines.append(QLineF(p0[i, 0], p0[i, 1], p1[i, 0], p1[i, 1]))

            if all_lines:
                painter.drawLines(all_lines)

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
        _, _, is_dark = self._get_bg_colors()
        title_col = QColor(248, 250, 252) if is_dark else QColor(15, 23, 42)
        sub_col = QColor(148, 163, 184) if is_dark else QColor(71, 85, 105)

        # 左上: タイトル & メッシュ統計
        painter.setPen(title_col)
        painter.setFont(QFont('Sans-serif', 10, QFont.Bold))
        painter.drawText(14, 24, self.model_title)

        if n_faces > 0:
            painter.setFont(QFont('Monospace', 8))
            painter.setPen(sub_col)
            status_tag = " [FAST 60+ FPS]" if (self._is_interacting or self._is_dragging) and n_faces > 8000 else ""
            style_labels = {
                'category': '1. Part Colors',
                'realistic': '2. Realistic (3D Output)',
                'gray': '3. CAD Clay Gray',
                'wireframe': '4. Wireframe'
            }
            lbl_style = style_labels.get(self.render_style, self.render_style)
            stat_str = f"Verts: {n_verts:,} | Faces: {n_faces:,} | Style: {lbl_style} | Azim: {self.azim:.1f}° | Elev: {self.elev:.1f}°{status_tag}"
            painter.drawText(14, 40, stat_str)

        # 右上: 操作案内
        painter.setFont(QFont('Sans-serif', 8))
        painter.setPen(sub_col)
        hint = "Left-drag: Orbit | Middle/Right-drag: Pan | Wheel: Zoom | Dbl-click / R: Fit | 1-4: Views | C: Style | B: BG Cycle"
        painter.drawText(QRectF(w - 710, 10, 696, 20), Qt.AlignRight, hint)
