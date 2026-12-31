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
    QLinearGradient, QImage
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

        # Zバッファレンダリング用プリマージ済みフラット配列キャッシュ
        self._render_cache = None
        self._render_cache_key = None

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
        self._invalidate_render_cache()
        self.update()

    def _invalidate_render_cache(self):
        self._render_cache = None
        self._render_cache_key = None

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
        self._invalidate_render_cache()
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
        is_te_part = ('te_skin' in lower_name) or ('te_part' in lower_name) or (lower_name.startswith('te') and 'cap' not in lower_name and 'balsa' not in lower_name)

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
        elif 'custompart' in lower_name:
            col_cat = np.array([244, 63, 94])    # Rose / Coral (外部DXFパーツ)
            cat = 'ribs'
            alp_cat = 255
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
        elif 'spar' in lower_name or 'pipe' in lower_name or 'bolt' in lower_name or 'washer' in lower_name or 'locknut' in lower_name or 'sleeve' in lower_name or 'connector' in lower_name:
            if 'main' in lower_name:
                col_cat = np.array([100, 116, 139])  # Slate Carbon
            elif 'front' in lower_name:
                col_cat = np.array([245, 158, 11])   # Amber / Gold
            elif 'rear' in lower_name:
                col_cat = np.array([59, 130, 246])   # Royal Blue
            elif 'diag' in lower_name:
                col_cat = np.array([168, 85, 247])   # Violet
            elif 'springwasher' in lower_name:
                col_cat = np.array([234, 179, 8])    # Gold (ばね座金)
            elif 'flatwasher' in lower_name:
                col_cat = np.array([226, 232, 240])  # Bright Silver (平座金)
            elif 'locknut' in lower_name:
                col_cat = np.array([96, 165, 250])   # Steel Blue (ロックナット)
            elif 'jointbolt' in lower_name:
                col_cat = np.array([203, 213, 225])  # Stainless Silver (接合ボルト)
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
        self._invalidate_render_cache()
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
        self._invalidate_render_cache()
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

    def set_aircraft_front_view(self):
        """航空機正面図（前縁 -X 側からスパン Y と上下 Z・上反角を正面視）"""
        self.azim = -90.0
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
        self._invalidate_render_cache()
        self.update()

    def set_show_spars(self, val: bool):
        self.show_spars = val
        self._invalidate_render_cache()
        self.update()

    def set_show_skins(self, val: bool):
        self.show_skins = val
        self._invalidate_render_cache()
        self.update()

    def set_show_stringers(self, val: bool):
        self.show_stringers = val
        self._invalidate_render_cache()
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

    # --- Zバッファレンダリング用メッシュキャッシュ & ラスタライザ ---

    def _collect_mesh_parts(self):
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
        return mesh_parts

    @staticmethod
    def _pack_flat_batch(items):
        if not items:
            return None
        v_list, f_list, n_list, c_list, a_list, b_list = [], [], [], [], [], []
        v_off = 0
        for m, base_col, alpha, bias in items:
            v = np.asarray(m.vertices, dtype=np.float32)
            f = np.asarray(m.faces, dtype=np.int32)
            if len(v) == 0 or len(f) == 0:
                continue
            n_f = len(f)
            fn = np.asarray(m.face_normals, dtype=np.float32) if hasattr(m, 'face_normals') and len(m.face_normals) == n_f else np.zeros((n_f, 3), dtype=np.float32)
            v_list.append(v)
            f_list.append(f + v_off)
            n_list.append(fn)
            c_arr = np.asarray(base_col, dtype=np.float32)[:3]
            c_list.append(np.broadcast_to(c_arr, (n_f, 3)).copy())
            a_list.append(np.full(n_f, int(alpha), dtype=np.uint8))
            # 1/z に掛ける微小バイアス (平面重なり Z-fighting 防止用: bias=12 -> +0.12%)
            b_list.append(np.full(n_f, 1.0 + float(bias) * 1e-4, dtype=np.float32))
            v_off += len(v)
        if not v_list:
            return None
        return {
            'V': np.vstack(v_list),
            'F': np.vstack(f_list),
            'N': np.vstack(n_list),
            'C': np.vstack(c_list),
            'A': np.concatenate(a_list),
            'B': np.concatenate(b_list),
        }

    def _ensure_render_cache(self, mesh_parts):
        cache_key = (
            self.view_mode, self.render_style,
            self.show_ribs, self.show_spars, self.show_skins, self.show_stringers,
            len(mesh_parts)
        )
        if self._render_cache is not None and self._render_cache_key == cache_key:
            return self._render_cache

        opaque_items = []
        trans_items = []
        total_v = 0
        total_f = 0
        for m, base_col, alpha, _, bias in mesh_parts:
            if not hasattr(m, 'faces') or len(m.faces) == 0:
                continue
            total_v += len(m.vertices)
            total_f += len(m.faces)
            if int(alpha) >= 250:
                opaque_items.append((m, base_col, alpha, bias))
            else:
                trans_items.append((m, base_col, alpha, bias))

        self._render_cache = {
            'opaque': self._pack_flat_batch(opaque_items),
            'trans': self._pack_flat_batch(trans_items),
            'total_v': total_v,
            'total_f': total_f,
        }
        self._render_cache_key = cache_key
        return self._render_cache

    def _rasterize_batch(self, batch, rw: int, rh: int, scale: float, cam_u, cam_v, cam_w,
                         double_sided: bool = False, min_area: float = 0.05):
        """
        透視投影正確な 64bit パック 1/z 深度バッファ (np.maximum.at) による
        ピクセル単位ソフトウェアラスタライザ。
        戻り値: (zf_buf_uint64, rgb_uint8, alpha_uint8)
        """
        V = batch['V']
        F = batch['F']
        N = batch['N']
        C = batch['C']
        A = batch['A']
        B = batch['B']

        center = self.center.astype(np.float32)
        cu = cam_u.astype(np.float32)
        cv = cam_v.astype(np.float32)
        cw = cam_w.astype(np.float32)

        d = V - center
        xc = d @ cu
        yc = d @ cv
        zc = np.float32(self.dist) + (d @ cw)

        # ニアプレーン判定 (カメラ背後の頂点を含む三角形を除外)
        f0, f1, f2 = F[:, 0], F[:, 1], F[:, 2]
        z0_raw, z1_raw, z2_raw = zc[f0], zc[f1], zc[f2]
        near_ok = (z0_raw > 2.0) & (z1_raw > 2.0) & (z2_raw > 2.0)

        zc_safe = np.maximum(zc, np.float32(2.0))
        iz_all = np.float32(1.0) / zc_safe
        f_len = np.float32((rh * 0.5) / np.tan(np.radians(22.5)))
        xs = np.float32(rw * 0.5 + self.pan_x * scale) + xc * (f_len * iz_all)
        ys = np.float32(rh * 0.5 + self.pan_y * scale) - yc * (f_len * iz_all)

        x0, y0 = xs[f0], ys[f0]
        x1, y1 = xs[f1], ys[f1]
        x2, y2 = xs[f2], ys[f2]

        area2 = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
        min_x = np.minimum(np.minimum(x0, x1), x2)
        max_x = np.maximum(np.maximum(x0, x1), x2)
        min_y = np.minimum(np.minimum(y0, y1), y2)
        max_y = np.maximum(np.maximum(y0, y1), y2)

        min_a2 = np.float32(2.0 * min_area)
        if double_sided:
            vis = near_ok & (np.abs(area2) > min_a2) & (max_x >= 0) & (min_x < rw) & (max_y >= 0) & (min_y < rh)
        else:
            vis = near_ok & (area2 < -min_a2) & (max_x >= 0) & (min_x < rw) & (max_y >= 0) & (min_y < rh)

        idx = np.nonzero(vis)[0]
        zf_buf = np.zeros(rw * rh, dtype=np.uint64)
        if len(idx) == 0:
            return zf_buf, np.empty((0, 3), dtype=np.uint8), np.empty(0, dtype=np.uint8)

        # カメラ基準の2灯CADライティング (キーライト右上前方 + 環境フィル)
        l_key = (0.45 * cu + 0.55 * cv - 0.70 * cw)
        l_key /= np.linalg.norm(l_key)
        l_fill = (-0.50 * cu - 0.25 * cv - 0.83 * cw)
        l_fill /= np.linalg.norm(l_fill)
        n_vis = N[idx]
        nd_key = np.abs(n_vis @ l_key)
        nd_fill = np.abs(n_vis @ l_fill)
        shade = np.clip(0.24 + 0.64 * nd_key + 0.18 * nd_fill, 0.22, 1.05)
        rgb = np.clip(C[idx] * shade[:, None], 0.0, 255.0).astype(np.uint8)
        alp = A[idx]

        x0, y0 = x0[idx], y0[idx]
        x1, y1 = x1[idx], y1[idx]
        x2, y2 = x2[idx], y2[idx]
        b_mult = B[idx]
        iz0 = iz_all[f0[idx]] * b_mult
        iz1 = iz_all[f1[idx]] * b_mult
        iz2 = iz_all[f2[idx]] * b_mult
        inv_area = np.float32(1.0) / area2[idx]

        ix0 = np.clip(np.floor(min_x[idx]).astype(np.int32), 0, rw - 1)
        ix1 = np.clip(np.ceil(max_x[idx]).astype(np.int32), 0, rw - 1)
        iy0 = np.clip(np.floor(min_y[idx]).astype(np.int32), 0, rh - 1)
        iy1 = np.clip(np.ceil(max_y[idx]).astype(np.int32), 0, rh - 1)

        bw = ix1 - ix0 + 1
        bh = iy1 - iy0 + 1
        bbox_pix = bw * bh

        # 1) 極小三角形 (<= 4px): 重心スプラット
        tiny = bbox_pix <= 4
        if np.any(tiny):
            ti = np.nonzero(tiny)[0].astype(np.uint64)
            cx = np.clip(np.round((x0[tiny] + x1[tiny] + x2[tiny]) * np.float32(1.0 / 3.0)).astype(np.int32), 0, rw - 1)
            cy = np.clip(np.round((y0[tiny] + y1[tiny] + y2[tiny]) * np.float32(1.0 / 3.0)).astype(np.int32), 0, rh - 1)
            ciz = ((iz0[tiny] + iz1[tiny] + iz2[tiny]) * np.float32(1.0 / 3.0)).astype(np.float32)
            packed = (ciz.view(np.uint32).astype(np.uint64) << np.uint64(32)) | (ti + np.uint64(1))
            np.maximum.at(zf_buf, cy * rw + cx, packed)

        # 2) 中サイズ三角形 (4 < bbox_pix <= 4096): キャッシュ効率の良いチャンク一括ラスタライズ
        med = (~tiny) & (bbox_pix <= 4096)
        if np.any(med):
            mi_all = np.nonzero(med)[0]
            c_all = bbox_pix[mi_all]
            c_sum = np.cumsum(c_all)
            chunk_pix = 280000
            start_i = 0
            n_m = len(mi_all)
            while start_i < n_m:
                target = (c_sum[start_i - 1] if start_i > 0 else 0) + chunk_pix
                end_i = int(np.searchsorted(c_sum, target, side='right'))
                if end_i <= start_i:
                    end_i = start_i + 1
                mi = mi_all[start_i:end_i]
                counts = c_all[start_i:end_i]
                total_p = int(counts.sum())
                tri_rep = np.repeat(mi, counts)
                starts = np.cumsum(counts) - counts
                local_k = np.arange(total_p, dtype=np.int32) - np.repeat(starts, counts)
                bw_rep = np.repeat(bw[mi], counts)
                px = np.repeat(ix0[mi], counts) + (local_k % bw_rep)
                py = np.repeat(iy0[mi], counts) + (local_k // bw_rep)

                pxf = px.astype(np.float32) + np.float32(0.5)
                pyf = py.astype(np.float32) + np.float32(0.5)

                tx0, ty0 = x0[tri_rep], y0[tri_rep]
                tx1, ty1 = x1[tri_rep], y1[tri_rep]
                tx2, ty2 = x2[tri_rep], y2[tri_rep]
                ia = inv_area[tri_rep]

                w0 = ((tx1 - pxf) * (ty2 - pyf) - (ty1 - pyf) * (tx2 - pxf)) * ia
                w1 = ((tx2 - pxf) * (ty0 - pyf) - (ty2 - pyf) * (tx0 - pxf)) * ia
                inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w0 + w1 <= 1.0001)
                if np.any(inside):
                    tri_in = tri_rep[inside]
                    w0_i = w0[inside]
                    w1_i = w1[inside]
                    iz_in = (w0_i * iz0[tri_in] + w1_i * iz1[tri_in] + (np.float32(1.0) - w0_i - w1_i) * iz2[tri_in]).astype(np.float32)
                    pix_in = py[inside] * rw + px[inside]
                    packed = (iz_in.view(np.uint32).astype(np.uint64) << np.uint64(32)) | (tri_in.astype(np.uint64) + np.uint64(1))
                    np.maximum.at(zf_buf, pix_in, packed)
                start_i = end_i

        # 3) 大サイズ三角形 (> 4096px: 長尺スパーやスキン等): 三角形単位メッシュグリッド
        large = bbox_pix > 4096
        if np.any(large):
            for li in np.nonzero(large)[0]:
                xs_l = np.arange(ix0[li], ix1[li] + 1, dtype=np.float32) + np.float32(0.5)
                ys_l = np.arange(iy0[li], iy1[li] + 1, dtype=np.float32) + np.float32(0.5)
                gx, gy = np.meshgrid(xs_l, ys_l)
                ia = inv_area[li]
                w0 = ((x1[li] - gx) * (y2[li] - gy) - (y1[li] - gy) * (x2[li] - gx)) * ia
                w1 = ((x2[li] - gx) * (y0[li] - gy) - (y2[li] - gy) * (x0[li] - gx)) * ia
                mask = (w0 >= -1e-4) & (w1 >= -1e-4) & (w0 + w1 <= 1.0001)
                if np.any(mask):
                    w0_m, w1_m = w0[mask], w1[mask]
                    iz_l = (w0_m * iz0[li] + w1_m * iz1[li] + (np.float32(1.0) - w0_m - w1_m) * iz2[li]).astype(np.float32)
                    py_l, px_l = np.nonzero(mask)
                    pix_l = (iy0[li] + py_l) * rw + (ix0[li] + px_l)
                    packed = (iz_l.view(np.uint32).astype(np.uint64) << np.uint64(32)) | np.uint64(li + 1)
                    np.maximum.at(zf_buf, pix_l, packed)

        return zf_buf, rgb, alp

    def _render_solid_zbuffer(self, cache, w: int, h: int, cam_u, cam_v, cam_w, scale: float, min_area: float = 0.05):
        rw = max(64, int(round(w * scale)))
        rh = max(64, int(round(h * scale)))
        eff_scale = rw / float(max(w, 1))

        # Fast path: C++20 native Z-buffer rasterizer (libwinggen_core) if built
        try:
            from core.cpp_bridge import cpp_rasterize_3d
            cpp_img = cpp_rasterize_3d(
                cache['opaque'], cache['trans'],
                rw, rh, eff_scale,
                self.center, cam_u, cam_v, cam_w,
                self.dist, self.pan_x, self.pan_y,
                min_area=min_area,
            )
            if cpp_img is not None:
                return cpp_img
        except Exception:
            pass

        img = np.zeros((rh * rw, 4), dtype=np.uint8)
        opaque_iz_u32 = np.zeros(rh * rw, dtype=np.uint32)

        # Pass 1: 不透明メッシュ (Zバッファ厳密隠面消去)
        if cache['opaque'] is not None:
            zf_op, rgb_op, _ = self._rasterize_batch(
                cache['opaque'], rw, rh, eff_scale, cam_u, cam_v, cam_w, double_sided=False, min_area=min_area
            )
            hit_op = zf_op != 0
            if np.any(hit_op):
                tri_idx = ((zf_op[hit_op] & np.uint64(0xFFFFFFFF)) - np.uint64(1)).astype(np.int32)
                img[hit_op, :3] = rgb_op[tri_idx]
                img[hit_op, 3] = 255
                opaque_iz_u32[hit_op] = (zf_op[hit_op] >> np.uint64(32)).astype(np.uint32)

        # Pass 2: 半透明メッシュ (フィルム / スキン等: 不透明パーツとの前後関係をZテストして合成)
        if cache['trans'] is not None:
            zf_tr, rgb_tr, alp_tr = self._rasterize_batch(
                cache['trans'], rw, rh, eff_scale, cam_u, cam_v, cam_w, double_sided=True, min_area=min_area
            )
            hit_tr = zf_tr != 0
            if np.any(hit_tr):
                tr_iz_u32 = (zf_tr[hit_tr] >> np.uint64(32)).astype(np.uint32)
                vis_tr = tr_iz_u32 > opaque_iz_u32[hit_tr]
                if np.any(vis_tr):
                    pix_vis = np.nonzero(hit_tr)[0][vis_tr]
                    tri_tr = ((zf_tr[pix_vis] & np.uint64(0xFFFFFFFF)) - np.uint64(1)).astype(np.int32)
                    src_rgb = rgb_tr[tri_tr].astype(np.float32)
                    src_a = alp_tr[tri_tr].astype(np.float32) / 255.0
                    dst_rgb = img[pix_vis, :3].astype(np.float32)
                    dst_a = img[pix_vis, 3].astype(np.float32) / 255.0
                    out_a = src_a + dst_a * (1.0 - src_a)
                    safe_a = np.maximum(out_a, 1e-6)
                    out_rgb = (src_rgb * src_a[:, None] + dst_rgb * (dst_a * (1.0 - src_a))[:, None]) / safe_a[:, None]
                    img[pix_vis, :3] = np.clip(out_rgb, 0.0, 255.0).astype(np.uint8)
                    img[pix_vis, 3] = np.clip(out_a * 255.0, 0.0, 255.0).astype(np.uint8)

        return np.ascontiguousarray(img.reshape(rh, rw, 4))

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

        mesh_parts = self._collect_mesh_parts()
        if not mesh_parts and not self.aux_lines:
            painter.setPen(QColor(148, 163, 184) if is_dark else QColor(71, 85, 105))
            painter.setFont(QFont('Sans-serif', 11))
            msg = '3Dモデルが生成されていません\nリブを選択するか「Update 3D」を押してください' if self.view_mode == 'single' else '翼全体の3Dモデルが生成されていません\n「Update Full Wing」を押してください'
            painter.drawText(QRectF(0, 0, w, h), Qt.AlignCenter, msg)
            self._draw_hud(painter, w, h, 0, 0)
            return

        cam_u, cam_v, cam_w = self._get_camera_basis()
        cache = self._ensure_render_cache(mesh_parts)
        total_faces_count = cache['total_f']
        total_verts_count = cache['total_v']

        is_moving = self._is_interacting or self._is_dragging
        should_render_solid = (self.render_style != 'wireframe') and self.show_solid
        should_render_wire = (self.render_style == 'wireframe') or self.show_wireframe or (not self.show_solid)

        # 2. ピクセル単位 Z-Buffer ソリッド描画
        #    操作中もワイヤーフレームへ落とさず、適応解像度 (約400px幅) でZバッファ付きソリッドを高速描画し、
        #    操作停止後 (120ms) に自動で 1.0x フル解像度へ切り替える
        if should_render_solid and w > 0 and h > 0:
            use_cpp_r = False
            try:
                from core.cpp_bridge import is_cpp_rasterizer_available
                use_cpp_r = is_cpp_rasterizer_available()
            except Exception:
                use_cpp_r = False

            if is_moving and total_faces_count > 3000:
                if use_cpp_r:
                    # C++20 ネイティブラスタライザ使用時はドラッグ中も高解像度を維持
                    render_scale = 0.85 if total_faces_count > 200000 else 1.0
                    min_area = 0.15 if total_faces_count > 200000 else 0.05
                else:
                    target_w = 400.0 if total_faces_count > 12000 else 540.0
                    render_scale = min(0.65, max(0.32, target_w / float(max(w, 1))))
                    min_area = 0.45 if total_faces_count > 12000 else 0.15
            else:
                render_scale = 1.0
                min_area = 0.025

            img_rgba = self._render_solid_zbuffer(cache, w, h, cam_u, cam_v, cam_w, render_scale, min_area=min_area)
            rh, rw = img_rgba.shape[:2]
            qimg = QImage(img_rgba.data, rw, rh, rw * 4, QImage.Format_RGBA8888)
            if rw != w or rh != h:
                painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
                painter.drawImage(QRectF(0, 0, w, h), qimg)
            else:
                painter.drawImage(0, 0, qimg)

        # 3. ワイヤーフレーム描画 (ワイヤーフレームスタイル または Wireframe トグルON時のみ)
        if should_render_wire:
            if not is_dark:
                wire_pen = QPen(QColor(30, 41, 59, 220), 0.9, Qt.SolidLine)
            elif self.render_style == 'wireframe':
                wire_pen = QPen(QColor(203, 213, 225, 220), 0.9, Qt.SolidLine)
            else:
                wire_pen = QPen(QColor(148, 163, 184, 150), 0.7, Qt.SolidLine)
            painter.setPen(wire_pen)

            all_lines = []
            for m, base_col, _, edges, _ in mesh_parts:
                if edges is None:
                    if hasattr(m, 'faces') and len(m.faces) > 0:
                        edges = m.edges_unique
                if edges is None or len(edges) == 0:
                    continue

                if is_moving and total_faces_count > 10000 and len(edges) > 400:
                    step = max(1, len(edges) // 160)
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
            status_tag = " [INTERACTIVE]" if (self._is_interacting or self._is_dragging) and n_faces > 3000 else " [Z-BUF]"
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
