"""
fea_cad_widget.py - Qtネイティブ QPainter による FEA 解析結果 2D CAD ビューポート

Matplotlib の FigureCanvas / colorbar による再描画毎のサイズ縮小バグを解消し、
6万要素以上の FEM メッシュコンター図、変形前後比較、空力荷重・反力ベクトル、
カラーバー、ホバー応力/変位インスペクタを 60FPS・滑らかなパン/ズームで高速描画します。
"""

import math
import numpy as np
from PySide6.QtCore import Qt, QPointF, QRectF, QTimer
from PySide6.QtGui import (
    QPainter, QColor, QPen, QBrush, QFont, QPainterPath,
    QTransform, QLinearGradient, QPixmap
)
from PySide6.QtWidgets import QWidget


def _build_jet_lut(n: int = 128):
    """Matplotlib Jet 同等のカラーマップ LUT (0..n-1) を生成"""
    lut = []
    for i in range(n):
        v = i / max(1, n - 1)
        r = min(max(1.5 - abs(4.0 * v - 3.0), 0.0), 1.0)
        g = min(max(1.5 - abs(4.0 * v - 2.0), 0.0), 1.0)
        b = min(max(1.5 - abs(4.0 * v - 1.0), 0.0), 1.0)
        lut.append(QColor(int(r * 255), int(g * 255), int(b * 255)))
    return lut


def _build_plasma_lut(n: int = 64):
    """Plasma 風カラーマップ LUT (パープル -> マゼンタ -> オレンジ -> イエロー)"""
    stops = [
        (0.00, (13, 8, 135)),
        (0.25, (126, 3, 168)),
        (0.50, (204, 71, 120)),
        (0.75, (248, 149, 64)),
        (1.00, (240, 249, 33)),
    ]
    lut = []
    for i in range(n):
        t = i / max(1, n - 1)
        c0, c1 = stops[0], stops[-1]
        for k in range(len(stops) - 1):
            if stops[k][0] <= t <= stops[k + 1][0]:
                c0, c1 = stops[k], stops[k + 1]
                break
        span = max(c1[0] - c0[0], 1e-6)
        u = (t - c0[0]) / span
        r = int(c0[1][0] + u * (c1[1][0] - c0[1][0]))
        g = int(c0[1][1] + u * (c1[1][1] - c0[1][1]))
        b = int(c0[1][2] + u * (c1[1][2] - c0[1][2]))
        lut.append(QColor(r, g, b))
    return lut


_JET_LUT = _build_jet_lut(64)
_PLASMA_LUT = _build_plasma_lut(64)


class FEACanvasWidget(QWidget):
    """
    QPainter ベースの PySide6 ネイティブ FEA 結果ビューポート。
    - 再描画してもプロットエリアが縮まない固定 HUD & カラーバーレイアウト
    - QPainterPath カラーバケットによる高速 FEM コンター描画
    - ホイールズーム (カーソル中心)、ドラッグパン、ダブルクリック/R で全体フィット
    - マウスホバーによる節点変位・ミーゼス応力リアルタイム計測
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

        # 視点パラメータ (ワールド座標 mm: +X=右, +Y=上)
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.scale = 1.0  # pixels per mm
        self.user_zoomed = False

        # マウス操作
        self.is_panning = False
        self.last_mouse_pos = None
        self.cursor_world_x = 0.0
        self.cursor_world_y = 0.0
        self.hover_info = ""
        self._hover_active = False
        self._hover_screen_pos = None
        self._hover_node_screen = None
        self._hover_lines = []
        self._hover_accent = QColor(56, 189, 248)
        self._tri_centroids = None
        self._max_stress_pt = None

        # カラーテーマ (RibCAD2DWidget と統一感のあるダークCADテーマ)
        self.bg_color = QColor("#0f172a")        # slate-900
        self.grid_color = QColor(255, 255, 255, 16)
        self.axis_color = QColor(148, 163, 184, 80)
        self.text_color = QColor("#f8fafc")
        self.subtext_color = QColor("#94a3b8")

        # データ状態
        self.has_data = False
        self.analysis_mode = 'static'  # 'static' | 'buckle'
        self.coords = None
        self.tri_idx = None
        self.element_stress = None
        self.ux = None
        self.uy = None
        self.uz = None
        self.loads = {}
        self.rf = {}
        self.node_tags = None
        self.tag_to_idx = {}
        self.node_stress = None
        self.c_m = None
        self.c_r = None
        self.chord = 100.0
        self.max_d = 0.0
        self.max_s = 0.0
        self.min_sf = float('inf')

        # 座屈表示用メタ
        self.buckle_mode_no = 1
        self.buckle_factor = 1.0
        self.buckle_kind = 'out_of_plane'
        self.buckle_z_proj = True
        self.buckle_load_factor_g = None
        self.buckle_z_ratio = 0.0

        # 表示オプション
        self.disp_scale_mode = "Auto (15%)"
        self.disp_scale_val = 1.0
        self.fix_color = False
        self.show_rf_arrows = True
        self.allow_stress = 10.0
        self.mat_summary = ""
        self.vmax_s = 1.0
        self.rf_vmax = 1.0

        # 描画キャッシュ (ワールド座標系 QPainterPath)
        self._orig_mesh_path = None
        self._contour_buckets = []   # [(QColor, QPainterPath), ...]
        self._rib_cap_path = None
        self.rib_cap_pairs = []
        self._def_coords = None
        self._aero_arrows_out = []   # [(x1, y1, x2, y2), ...]
        self._aero_arrows_in = []    # [(x1, y1, x2, y2), ...] (pivot='tip')
        self._rf_arrows = []         # [(x1, y1, x2, y2), ...]
        self._rf_scatter = []        # [(x, y, mag), ...]
        self._exceed_pts = None      # Nx2 array

        # Limit Exceeded 点滅用タイマー & インタラクティブデバウンス
        self.blink_visible = True
        self._blink_timer = QTimer(self)
        self._blink_timer.timeout.connect(self._on_blink_tick)

        self._cached_pixmap = None
        self._cached_pixmap_key = None
        self._contour_cache_key = None
        self._is_interacting = False
        self._interact_timer = QTimer(self)
        self._interact_timer.setSingleShot(True)
        self._interact_timer.timeout.connect(self._on_interact_end)

    # ==========================================
    # 座標変換 (World <-> Screen)
    # ==========================================
    def _plot_center_x(self) -> float:
        # 右側カラーバー用の余白を確保しても描画エリア自体は一切縮まない
        right_margin = 90.0 if self.has_data else 0.0
        return max((self.width() - right_margin) * 0.5, 40.0)

    def world_to_screen(self, x: float, y: float):
        sx = self._plot_center_x() + (x - self.pan_x) * self.scale
        sy = self.height() * 0.5 - (y - self.pan_y) * self.scale
        return sx, sy

    def screen_to_world(self, sx: float, sy: float):
        wx = (sx - self._plot_center_x()) / self.scale + self.pan_x
        wy = -(sy - self.height() * 0.5) / self.scale + self.pan_y
        return wx, wy

    def _world_transform(self) -> QTransform:
        t = QTransform()
        t.translate(self._plot_center_x(), self.height() * 0.5)
        t.scale(self.scale, -self.scale)
        t.translate(-self.pan_x, -self.pan_y)
        return t

    # ==========================================
    # データ設定 & キャッシュ構築
    # ==========================================
    def set_results(self, coords, tri_idx, element_stress, ux, uy, loads, rf,
                    node_tags, node_stress, c_m, c_r, chord,
                    allow_stress=10.0, disp_scale_mode="Auto (15%)",
                    fix_color=False, show_rf_arrows=True, mat_summary="",
                    rib_cap_pairs=None, reset_view=True,
                    analysis_mode='static', uz=None, buckle_meta=None,
                    buckle_z_proj=True):
        """解析結果（静的応力 または 座屈モード）をセットし、描画用 QPainterPath キャッシュを構築"""
        self.analysis_mode = str(analysis_mode or 'static')
        self.coords = np.asarray(coords, dtype=float)
        self.tri_idx = np.asarray(tri_idx, dtype=np.int32)
        self.element_stress = np.asarray(element_stress, dtype=float)
        self.ux = np.asarray(ux, dtype=float)
        self.uy = np.asarray(uy, dtype=float)
        self.uz = np.asarray(uz, dtype=float) if uz is not None else np.zeros_like(self.ux)
        self.loads = loads or {}
        self.rf = rf or {}
        self.rib_cap_pairs = list(rib_cap_pairs) if rib_cap_pairs else []
        self.node_tags = np.asarray(node_tags)
        self.tag_to_idx = {int(t): i for i, t in enumerate(self.node_tags)}
        self.node_stress = np.asarray(node_stress, dtype=float)
        self.c_m = c_m
        self.c_r = c_r
        self.chord = float(chord) if chord > 0 else 100.0
        self.allow_stress = float(allow_stress)
        self.disp_scale_mode = str(disp_scale_mode)
        self.fix_color = bool(fix_color)
        self.show_rf_arrows = bool(show_rf_arrows)
        self.mat_summary = mat_summary or ""
        self.buckle_z_proj = bool(buckle_z_proj)
        self.has_data = len(self.coords) > 0 and len(self.tri_idx) > 0

        if self.analysis_mode == 'buckle':
            bm = buckle_meta or {}
            self.buckle_mode_no = int(bm.get('mode_no', 1))
            self.buckle_factor = float(bm.get('factor', 0.0))
            self.buckle_kind = str(bm.get('kind', 'out_of_plane'))
            self.buckle_load_factor_g = bm.get('load_factor_g', None)
            self.buckle_z_ratio = float(bm.get('z_ratio', 0.0))
            self.max_d = float(np.max(np.sqrt(self.ux**2 + self.uy**2 + self.uz**2))) if len(self.ux) > 0 else 1.0
            self.max_s = float(np.max(self.element_stress)) if len(self.element_stress) > 0 else 1.0
            self.min_sf = self.buckle_factor
        else:
            self.max_d = float(np.max(np.hypot(self.ux, self.uy))) if len(self.ux) > 0 else 0.0
            self.max_s = float(np.max(self.element_stress)) if len(self.element_stress) > 0 else 0.0
            self.min_sf = self.allow_stress / self.max_s if self.max_s > 0 else float('inf')

        # 元メッシュワイヤーフレームの QPainterPath を構築 (ユニークエッジ重複排除)
        self._build_orig_mesh_path()
        self._contour_cache_key = None

        # 表示オプションに基づくコンター・矢印キャッシュ構築
        self._rebuild_visual_caches()

        if reset_view or not self.user_zoomed:
            self.fit_to_data()
        else:
            self.update()

    def update_display_options(self, disp_scale_mode: str, fix_color: bool,
                               show_rf_arrows: bool, allow_stress: float,
                               buckle_z_proj: bool = None):
        """CalculiX の再計算なしで倍率・カラー・矢印表示を即座に切り替え"""
        if not self.has_data:
            return
        self.disp_scale_mode = str(disp_scale_mode)
        self.fix_color = bool(fix_color)
        self.show_rf_arrows = bool(show_rf_arrows)
        self.allow_stress = float(allow_stress)
        if buckle_z_proj is not None:
            self.buckle_z_proj = bool(buckle_z_proj)
        if self.analysis_mode == 'static':
            self.min_sf = self.allow_stress / self.max_s if self.max_s > 0 else float('inf')
        self._rebuild_visual_caches()
        self.update()

    def _build_orig_mesh_path(self):
        """元形状の三角形ワイヤーフレームパスを1回だけ構築"""
        if not self.has_data:
            self._orig_mesh_path = None
            return
        tri = self.tri_idx
        e0 = tri[:, [0, 1]]
        e1 = tri[:, [1, 2]]
        e2 = tri[:, [2, 0]]
        edges = np.vstack([e0, e1, e2])
        edges = np.sort(edges, axis=1)
        edges = np.unique(edges, axis=0)

        p = QPainterPath()
        pts = self.coords
        # 視認性・速度最適化のため、非常に密なメッシュ時は代表メッシュ線を間引くのではなく全ユニーク辺を追加
        x0 = pts[edges[:, 0], 0]
        y0 = pts[edges[:, 0], 1]
        x1 = pts[edges[:, 1], 0]
        y1 = pts[edges[:, 1], 1]
        for i in range(len(edges)):
            p.moveTo(float(x0[i]), float(y0[i]))
            p.lineTo(float(x1[i]), float(y1[i]))
        self._orig_mesh_path = p

    def _resolve_disp_scale(self) -> float:
        mode = self.disp_scale_mode
        mult = None
        if "1x" in mode:
            mult = 1.0
        elif "2x" in mode:
            mult = 2.0
        elif "5x" in mode:
            mult = 5.0
        elif "10x" in mode:
            mult = 10.0
        elif "20x" in mode:
            mult = 20.0
        elif "50x" in mode:
            mult = 50.0

        if self.analysis_mode == 'buckle':
            if mult is not None:
                return (self.chord * 0.02 * mult) / max(self.max_d, 1e-6)
            return (self.chord * 0.15) / self.max_d if self.max_d > 1e-6 else 1.0

        if mult is not None:
            return mult
        return (self.chord * 0.15) / self.max_d if self.max_d > 1e-6 else 1.0

    def _rebuild_visual_caches(self):
        """現在の倍率・カラー設定に合わせてコンター・ベクトルキャッシュを再構築"""
        if not self.has_data:
            return

        self.disp_scale_val = self._resolve_disp_scale()
        if self.analysis_mode == 'buckle':
            self.vmax_s = 1.0
        elif self.fix_color:
            self.vmax_s = max(self.allow_stress, 1e-3)
        else:
            p98 = float(np.percentile(self.element_stress, 98)) if len(self.element_stress) > 0 else 0.0
            self.vmax_s = max(p98, self.allow_stress * 0.1, 1e-6)

        new_ckey = (
            self.analysis_mode,
            bool(self.buckle_z_proj),
            round(self.disp_scale_val, 6),
            round(self.vmax_s, 6),
        )
        if self._contour_cache_key != new_ckey or self._def_coords is None:
            def_c = self.coords[:, :2].copy()
            def_c[:, 0] += self.ux * self.disp_scale_val
            def_c[:, 1] += self.uy * self.disp_scale_val
            if self.analysis_mode == 'buckle' and self.buckle_z_proj and self.uz is not None:
                # 2.5D 斜め投影: 面外座屈モード(±Z)を斜め上・右にオフセットして立体的に可視化
                def_c[:, 0] += 0.35 * self.uz * self.disp_scale_val
                def_c[:, 1] += 0.68 * self.uz * self.disp_scale_val
            self._def_coords = def_c
            if len(self.tri_idx) > 0:
                self._tri_centroids = def_c[self.tri_idx].mean(axis=1)
                if self.analysis_mode != 'buckle' and len(self.element_stress) == len(self.tri_idx):
                    max_ei = int(np.argmax(self.element_stress))
                    self._max_stress_pt = self._tri_centroids[max_ei].copy()
                else:
                    self._max_stress_pt = None
            else:
                self._tri_centroids = None
                self._max_stress_pt = None

            # コンター色を量子化して QPainterPath を構築
            n_lut = len(_JET_LUT)
            norm_s = np.clip(self.element_stress / self.vmax_s, 0.0, 1.0)
            bin_idx = (norm_s * (n_lut - 1)).astype(np.int32)

            buckets = {}
            tri = self.tri_idx
            x = def_c[:, 0]
            y = def_c[:, 1]

            for b_id in np.unique(bin_idx):
                idxs = np.where(bin_idx == b_id)[0]
                path = QPainterPath()
                for ei in idxs:
                    i0, i1, i2 = tri[ei, 0], tri[ei, 1], tri[ei, 2]
                    path.moveTo(float(x[i0]), float(y[i0]))
                    path.lineTo(float(x[i1]), float(y[i1]))
                    path.lineTo(float(x[i2]), float(y[i2]))
                    path.closeSubpath()
                buckets[int(b_id)] = (_JET_LUT[int(b_id)], path)

            self._contour_buckets = [buckets[k] for k in sorted(buckets.keys())]

            if self.rib_cap_pairs:
                cap_p = QPainterPath()
                for u_tag, v_tag in self.rib_cap_pairs:
                    iu = self.tag_to_idx.get(int(u_tag))
                    iv = self.tag_to_idx.get(int(v_tag))
                    if iu is not None and iv is not None:
                        cap_p.moveTo(float(x[iu]), float(y[iu]))
                        cap_p.lineTo(float(x[iv]), float(y[iv]))
                self._rib_cap_path = cap_p
            else:
                self._rib_cap_path = None

            # 空力荷重ベクトルキャッシュ
            self._aero_arrows_out = []
            self._aero_arrows_in = []
            if self.loads:
                mean_x = float(np.mean(def_c[:, 0]))
                mean_y = float(np.mean(def_c[:, 1]))
                drawn_pts = []
                raw_out = []
                raw_in = []
                max_f = 0.0

                for tag, force in self.loads.items():
                    idx = self.tag_to_idx.get(int(tag))
                    if idx is None:
                        continue
                    mag = math.hypot(force[0], force[1])
                    if mag <= 1e-4:
                        continue
                    cx, cy = float(def_c[idx, 0]), float(def_c[idx, 1])
                    if any(math.hypot(cx - px, cy - py) < 15.0 for px, py in drawn_pts):
                        continue
                    drawn_pts.append((cx, cy))
                    max_f = max(max_f, mag)
                    dx_c = cx - mean_x
                    dy_c = cy - mean_y
                    if (force[0] * dx_c + force[1] * dy_c) < 0:
                        raw_in.append((cx, cy, force[0], force[1]))
                    else:
                        raw_out.append((cx, cy, force[0], force[1]))

                arrow_scale = (self.chord * 0.14) / max_f if max_f > 1e-9 else 1.0
                for cx, cy, fx, fy in raw_out:
                    self._aero_arrows_out.append((cx, cy, cx + fx * arrow_scale, cy + fy * arrow_scale))
                for cx, cy, fx, fy in raw_in:
                    # pivot='tip': 矢印先端が (cx, cy) に突き刺さる向き
                    self._aero_arrows_in.append((cx - fx * arrow_scale, cy - fy * arrow_scale, cx, cy))

            self._contour_cache_key = new_ckey

        def_c = self._def_coords

        # 反力ベクトル / 散点キャッシュ
        self._rf_arrows = []
        self._rf_scatter = []
        self.rf_vmax = 1.0
        if self.rf:
            def _inward_shift(cx, cy, shift_dist=3.0):
                best_c = None
                min_d = float('inf')
                for c in (self.c_m, self.c_r):
                    if c is not None and len(c) >= 2:
                        d = math.hypot(cx - c[0], cy - c[1])
                        if d < min_d:
                            min_d = d
                            best_c = c
                if best_c is not None:
                    dx, dy = best_c[0] - cx, best_c[1] - cy
                    m = math.hypot(dx, dy)
                    if m > 1e-6:
                        return cx + shift_dist * (dx / m), cy + shift_dist * (dy / m)
                return cx, cy

            if self.show_rf_arrows:
                drawn_rf = []
                raw_rf = []
                max_rf = 0.0
                for tag, force in self.rf.items():
                    idx = self.tag_to_idx.get(int(tag))
                    if idx is None:
                        continue
                    mag = math.hypot(force[0], force[1])
                    if mag <= 1e-4:
                        continue
                    cx, cy = float(def_c[idx, 0]), float(def_c[idx, 1])
                    if any(math.hypot(cx - px, cy - py) < 8.0 for px, py in drawn_rf):
                        continue
                    drawn_rf.append((cx, cy))
                    sx, sy = _inward_shift(cx, cy, 3.0)
                    max_rf = max(max_rf, mag)
                    raw_rf.append((sx, sy, force[0], force[1]))
                rf_scale = (self.chord * 0.12) / max_rf if max_rf > 1e-9 else 1.0
                for sx, sy, fx, fy in raw_rf:
                    self._rf_arrows.append((sx, sy, sx + fx * rf_scale, sy + fy * rf_scale))
            else:
                for tag, force in self.rf.items():
                    idx = self.tag_to_idx.get(int(tag))
                    if idx is None:
                        continue
                    mag = math.hypot(force[0], force[1])
                    if mag <= 1e-4:
                        continue
                    cx, cy = float(def_c[idx, 0]), float(def_c[idx, 1])
                    sx, sy = _inward_shift(cx, cy, 3.0)
                    self._rf_scatter.append((sx, sy, mag))
                    self.rf_vmax = max(self.rf_vmax, mag)

        # 許容応力超過節点 (静的解析時のみ)
        if self.analysis_mode == 'static':
            exceed_idx = np.where(self.node_stress >= self.allow_stress)[0]
            if len(exceed_idx) > 0:
                self._exceed_pts = def_c[exceed_idx]
                self.blink_visible = True
                if not self._blink_timer.isActive():
                    self._blink_timer.start(500)
            else:
                self._exceed_pts = None
                if self._blink_timer.isActive():
                    self._blink_timer.stop()
        else:
            self._exceed_pts = None
            if self._blink_timer.isActive():
                self._blink_timer.stop()

        self._cached_pixmap_key = None

    def _on_blink_tick(self):
        if self._exceed_pts is not None:
            self.blink_visible = not self.blink_visible
            self.update()

    def _on_interact_end(self):
        self._is_interacting = False
        self.update()

    def stop_timers(self):
        if self._blink_timer.isActive():
            self._blink_timer.stop()
        if self._interact_timer.isActive():
            self._interact_timer.stop()

    # ==========================================
    # 視点自動フィット
    # ==========================================
    def fit_to_data(self, margin=0.82):
        if not self.has_data:
            self.pan_x = 0.0
            self.pan_y = 0.0
            self.scale = 1.0
            self.update()
            return

        pts_list = [self.coords[:, :2]]
        if self._def_coords is not None:
            pts_list.append(self._def_coords)
        if self._aero_arrows_out:
            arr = np.array(self._aero_arrows_out)
            pts_list.append(arr[:, :2])
            pts_list.append(arr[:, 2:])
        if self._aero_arrows_in:
            arr = np.array(self._aero_arrows_in)
            pts_list.append(arr[:, :2])
            pts_list.append(arr[:, 2:])

        stacked = np.vstack(pts_list)
        xmin, ymin = float(np.min(stacked[:, 0])), float(np.min(stacked[:, 1]))
        xmax, ymax = float(np.max(stacked[:, 0])), float(np.max(stacked[:, 1]))

        range_x = max(xmax - xmin, 1.0)
        range_y = max(ymax - ymin, 1.0)
        self.pan_x = (xmin + xmax) * 0.5
        self.pan_y = (ymin + ymax) * 0.5

        w_avail = max(self.width() - 100, 120)
        h_avail = max(self.height() - 70, 120)
        self.scale = max(min((w_avail * margin) / range_x, (h_avail * margin) / range_y), 0.01)
        self.user_zoomed = False
        self.update()

    # ==========================================
    # マウス / キー操作イベント
    # ==========================================
    def wheelEvent(self, event):
        factor = 1.15 if event.angleDelta().y() > 0 else 1.0 / 1.15
        new_scale = max(min(self.scale * factor, 150.0), 0.01)
        mx, my = event.position().x(), event.position().y()
        wx, wy = self.screen_to_world(mx, my)
        self.scale = new_scale
        self.pan_x = wx - (mx - self._plot_center_x()) / self.scale
        self.pan_y = wy + (my - self.height() * 0.5) / self.scale
        self.user_zoomed = True
        self._is_interacting = True
        self._interact_timer.start(140)
        self.update()

    def mousePressEvent(self, event):
        if event.button() in (Qt.LeftButton, Qt.MiddleButton, Qt.RightButton):
            self.is_panning = True
            self._is_interacting = True
            self.last_mouse_pos = event.position()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()

    def mouseMoveEvent(self, event):
        pos = event.position()
        self.cursor_world_x, self.cursor_world_y = self.screen_to_world(pos.x(), pos.y())

        if self.is_panning and self.last_mouse_pos is not None:
            dx = pos.x() - self.last_mouse_pos.x()
            dy = pos.y() - self.last_mouse_pos.y()
            self.pan_x -= dx / self.scale
            self.pan_y += dy / self.scale
            self.last_mouse_pos = pos
            self.user_zoomed = True
            self._is_interacting = True
            self._interact_timer.start(140)
            self.update()
        else:
            # カーソル最寄り節点の変位・応力を高速検索 (ホバーはQPixmap再利用で0.5ms描画)
            self.hover_info = ""
            self._hover_active = False
            self._hover_lines = []
            if self.has_data and self._def_coords is not None and len(self._def_coords) > 0:
                d2 = (self._def_coords[:, 0] - self.cursor_world_x) ** 2 + (self._def_coords[:, 1] - self.cursor_world_y) ** 2
                nearest = int(np.argmin(d2))
                thresh = max(14.0 / self.scale, 10.0)
                if d2[nearest] <= thresh ** 2:
                    self._hover_active = True
                    self._hover_screen_pos = QPointF(pos.x(), pos.y())
                    nx_s, ny_s = self.world_to_screen(float(self._def_coords[nearest, 0]), float(self._def_coords[nearest, 1]))
                    self._hover_node_screen = QPointF(nx_s, ny_s)
                    if self.analysis_mode == 'buckle':
                        uz_v = float(self.uz[nearest]) if self.uz is not None else 0.0
                        uxy_v = float(math.hypot(self.ux[nearest], self.uy[nearest]))
                        amp_v = float(self.node_stress[nearest])
                        self.hover_info = f" | Mode |φ|={amp_v:.3f} (XY={uxy_v:.3f}, Z={uz_v:+.3f})"
                        self._hover_lines = [
                            f"Mode |φ| : {amp_v:.3f}",
                            f"XY={uxy_v:.3f}, Z={uz_v:+.3f}",
                        ]
                        self._hover_accent = QColor(56, 189, 248)
                    else:
                        ux_v = float(self.ux[nearest])
                        uy_v = float(self.uy[nearest])
                        u_mag = float(math.hypot(ux_v, uy_v))
                        # カーソル直下の三角形要素応力を検索（HUDのMax Stressと完全一致させる）
                        sig_elem = None
                        if self._tri_centroids is not None and len(self._tri_centroids) == len(self.element_stress):
                            td2 = (
                                (self._tri_centroids[:, 0] - self.cursor_world_x) ** 2
                                + (self._tri_centroids[:, 1] - self.cursor_world_y) ** 2
                            )
                            k_cand = min(24, len(td2))
                            cand_ids = np.argpartition(td2, k_cand - 1)[:k_cand]
                            px_w, py_w = self.cursor_world_x, self.cursor_world_y
                            hit_ei = -1
                            for ei in cand_ids:
                                t = self.tri_idx[ei]
                                x0, y0 = self._def_coords[t[0]]
                                x1, y1 = self._def_coords[t[1]]
                                x2, y2 = self._def_coords[t[2]]
                                d0 = (x1 - x0) * (py_w - y0) - (y1 - y0) * (px_w - x0)
                                d1 = (x2 - x1) * (py_w - y1) - (y2 - y1) * (px_w - x1)
                                d2_e = (x0 - x2) * (py_w - y2) - (y0 - y2) * (px_w - x2)
                                if (d0 >= -1e-9 and d1 >= -1e-9 and d2_e >= -1e-9) or (d0 <= 1e-9 and d1 <= 1e-9 and d2_e <= 1e-9):
                                    hit_ei = int(ei)
                                    break
                            if hit_ei < 0:
                                best_ei = int(cand_ids[int(np.argmin(td2[cand_ids]))])
                                if td2[best_ei] <= thresh ** 2:
                                    hit_ei = best_ei
                            if hit_ei >= 0:
                                sig_elem = float(self.element_stress[hit_ei])
                                cx_s, cy_s = self.world_to_screen(float(self._tri_centroids[hit_ei, 0]), float(self._tri_centroids[hit_ei, 1]))
                                self._hover_node_screen = QPointF(cx_s, cy_s)

                        sig_node = float(self.node_stress[nearest])
                        sig = sig_elem if sig_elem is not None else sig_node
                        ratio = (sig / self.allow_stress * 100.0) if self.allow_stress > 1e-9 else 0.0
                        sf_str = f"{self.allow_stress / sig:.2f}" if sig > 1e-9 else "∞"
                        self.hover_info = f" | Disp: {u_mag:.3f} mm | Von Mises: {sig:.4f} MPa ({ratio:.1f}%)"
                        self._hover_lines = [
                            f"Von Mises : {sig:.4f} MPa ({ratio:.1f}%)",
                            f"安全率 SF : {sf_str}  (許容 {self.allow_stress:g} MPa)",
                            f"変位 |u|  : {u_mag:.3f} mm  ({ux_v:+.2f}, {uy_v:+.2f})",
                        ]
                        if ratio >= 100.0:
                            self._hover_accent = QColor(239, 68, 68)
                        elif ratio >= 75.0:
                            self._hover_accent = QColor(251, 191, 36)
                        else:
                            self._hover_accent = QColor(56, 189, 248)
            self.update()

    def leaveEvent(self, event):
        self._hover_active = False
        self.hover_info = ""
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.is_panning:
            self.is_panning = False
            self.last_mouse_pos = None
            self.setCursor(Qt.ArrowCursor)
            self._interact_timer.start(100)
            event.accept()

    def mouseDoubleClickEvent(self, event):
        self.fit_to_data()
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_R:
            self.fit_to_data()
            event.accept()
        else:
            super().keyPressEvent(event)

    # ==========================================
    # 描画 (paintEvent - オフスクリーンキャッシュ + 動的オーバーレイ)
    # ==========================================
    def _ensure_static_pixmap(self, w: int, h: int):
        key = (w, h, round(self.pan_x, 4), round(self.pan_y, 4), round(self.scale, 6), self._is_interacting)
        if self._cached_pixmap is not None and self._cached_pixmap_key == key:
            return

        pix = QPixmap(max(w, 1), max(h, 1))
        painter = QPainter(pix)
        aa = not self._is_interacting
        painter.setRenderHint(QPainter.Antialiasing, aa)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        painter.fillRect(0, 0, w, h, self.bg_color)
        self._draw_grid(painter, w, h)

        if not self.has_data:
            painter.setPen(self.subtext_color)
            painter.setFont(QFont("Sans-serif", 11))
            painter.drawText(
                QRectF(0, 0, w, h), Qt.AlignCenter,
                "Lift Dist CSV を選択し、「Run Analysis」を押して解析を実行してください"
            )
            painter.end()
            self._cached_pixmap = pix
            self._cached_pixmap_key = key
            return

        painter.save()
        painter.setTransform(self._world_transform())

        if self._orig_mesh_path is not None and not self._is_interacting:
            orig_pen = QPen(QColor(148, 163, 184, 50), 0.6)
            orig_pen.setCosmetic(True)
            painter.setPen(orig_pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(self._orig_mesh_path)

        for col, path in self._contour_buckets:
            c = QColor(col.red(), col.green(), col.blue(), 235)
            p = QPen(c, 0.7)
            p.setCosmetic(True)
            painter.setPen(p)
            painter.setBrush(QBrush(c))
            painter.drawPath(path)

        if self._rib_cap_path is not None:
            rc_pen = QPen(QColor(52, 211, 153, 240), 2.8)
            rc_pen.setCosmetic(True)
            painter.setPen(rc_pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(self._rib_cap_path)

        painter.restore()

        self._draw_static_vectors(painter)
        self._draw_static_hud(painter, w, h)
        painter.end()

        self._cached_pixmap = pix
        self._cached_pixmap_key = key

    def paintEvent(self, event):
        w, h = self.width(), self.height()
        self._ensure_static_pixmap(w, h)

        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._cached_pixmap)

        if self.has_data:
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setRenderHint(QPainter.TextAntialiasing, True)
            # 最大応力位置の常時 MAX マーカー（HUD の Max Stress 箇所を一目で特定可能に）
            if self.analysis_mode != 'buckle' and self._max_stress_pt is not None:
                mx_s, my_s = self.world_to_screen(float(self._max_stress_pt[0]), float(self._max_stress_pt[1]))
                if -20 <= mx_s <= w + 20 and -20 <= my_s <= h + 20:
                    painter.setPen(QPen(QColor(255, 50, 80), 2.4))
                    painter.setBrush(QColor(255, 50, 80, 45))
                    painter.drawEllipse(QPointF(mx_s, my_s), 8.0, 8.0)
                    painter.drawLine(QPointF(mx_s - 11.0, my_s), QPointF(mx_s + 11.0, my_s))
                    painter.drawLine(QPointF(mx_s, my_s - 11.0), QPointF(mx_s, my_s + 11.0))
                    max_lbl = f"MAX {self.max_s:.3f} MPa"
                    mf = QFont("Monospace", 8)
                    mf.setBold(True)
                    painter.setFont(mf)
                    fm_m = painter.fontMetrics()
                    lw = fm_m.horizontalAdvance(max_lbl) + 10
                    lh = fm_m.height() + 4
                    lx = min(mx_s + 12.0, w - lw - 10.0)
                    ly = max(10.0, my_s - lh - 6.0)
                    painter.setPen(QPen(QColor(255, 50, 80), 1.3))
                    painter.setBrush(QColor(15, 23, 42, 225))
                    painter.drawRoundedRect(QRectF(lx, ly, lw, lh), 4.0, 4.0)
                    painter.setPen(QColor(255, 130, 145))
                    painter.drawText(int(lx + 5), int(ly + fm_m.ascent() + 2), max_lbl)

            # 点滅する超過警告マーカー
            if self._exceed_pts is not None and self.blink_visible:
                r = 5.0
                painter.setPen(QPen(QColor(239, 68, 68), 2.4))
                for pt in self._exceed_pts:
                    sx, sy = self.world_to_screen(float(pt[0]), float(pt[1]))
                    painter.drawLine(QPointF(sx - r, sy - r), QPointF(sx + r, sy + r))
                    painter.drawLine(QPointF(sx - r, sy + r), QPointF(sx + r, sy - r))

            # マウスオーバー箇所のハイライトマーカー＋フローティング応力ツールチップ
            if self._hover_active and self._hover_lines and self._hover_screen_pos is not None:
                if self._hover_node_screen is not None:
                    painter.setPen(QPen(self._hover_accent, 2.2))
                    painter.setBrush(QColor(self._hover_accent.red(), self._hover_accent.green(), self._hover_accent.blue(), 60))
                    painter.drawEllipse(self._hover_node_screen, 5.5, 5.5)

                tip_font = QFont("Monospace", 9)
                tip_font.setBold(True)
                painter.setFont(tip_font)
                fm = painter.fontMetrics()
                pad_x, pad_y = 10, 7
                line_h = fm.height() + 3
                box_w = max(fm.horizontalAdvance(ln) for ln in self._hover_lines) + pad_x * 2
                box_h = line_h * len(self._hover_lines) + pad_y * 2 - 2

                tx = self._hover_screen_pos.x() + 16.0
                ty = self._hover_screen_pos.y() - box_h - 14.0
                if tx + box_w > w - 12:
                    tx = self._hover_screen_pos.x() - box_w - 16.0
                if ty < 12:
                    ty = self._hover_screen_pos.y() + 18.0
                tx = max(8.0, min(tx, w - box_w - 8.0))
                ty = max(8.0, min(ty, h - box_h - 26.0))

                bg_col = QColor(15, 23, 42, 235) if getattr(self, "theme_mode", "dark") != "light" else QColor(255, 255, 255, 242)
                fg_col = QColor(241, 245, 249) if getattr(self, "theme_mode", "dark") != "light" else QColor(15, 23, 42)
                painter.setPen(QPen(self._hover_accent, 1.6))
                painter.setBrush(bg_col)
                painter.drawRoundedRect(QRectF(tx, ty, box_w, box_h), 6.0, 6.0)

                for li, ln in enumerate(self._hover_lines):
                    if li == 0:
                        painter.setPen(self._hover_accent)
                        tip_font.setBold(True)
                    else:
                        painter.setPen(fg_col)
                        tip_font.setBold(False)
                    painter.setFont(tip_font)
                    painter.drawText(int(tx + pad_x), int(ty + pad_y + fm.ascent() + li * line_h), ln)

            # リアルタイムカーソル座標・ノードインスペクタ
            painter.setFont(QFont("Monospace", 8))
            painter.setPen(self.subtext_color)
            coord_str = f"X={self.cursor_world_x:.1f}mm, Y={self.cursor_world_y:.1f}mm{self.hover_info}"
            painter.drawText(14, h - 10, coord_str)

        painter.end()

    def _draw_grid(self, painter: QPainter, w: int, h: int):
        min_wx, max_wy = self.screen_to_world(0, 0)
        max_wx, min_wy = self.screen_to_world(w, h)
        target_world = 80.0 / max(self.scale, 1e-6)
        exp = math.floor(math.log10(max(target_world, 1e-6)))
        frac = target_world / (10 ** exp)
        if frac < 2.2:
            step = 1.0 * (10 ** exp)
        elif frac < 7.0:
            step = 5.0 * (10 ** exp)
        else:
            step = 10.0 * (10 ** exp)

        painter.setPen(QPen(self.grid_color, 1.0))
        x = math.floor(min_wx / step) * step
        while x <= max_wx:
            sx, _ = self.world_to_screen(x, 0)
            painter.drawLine(QPointF(sx, 0), QPointF(sx, h))
            x += step

        y = math.floor(min_wy / step) * step
        while y <= max_wy:
            _, sy = self.world_to_screen(0, y)
            painter.drawLine(QPointF(0, sy), QPointF(w, sy))
            y += step

        # 原点軸
        ox, oy = self.world_to_screen(0, 0)
        painter.setPen(QPen(self.axis_color, 1.0, Qt.DashLine))
        if 0 <= ox <= w:
            painter.drawLine(QPointF(ox, 0), QPointF(ox, h))
        if 0 <= oy <= h:
            painter.drawLine(QPointF(0, oy), QPointF(w, oy))

    def _draw_arrow_screen(self, painter: QPainter, x1: float, y1: float, x2: float, y2: float,
                           color: QColor, width: float = 1.6, head_len: float = 7.5):
        dx = x2 - x1
        dy = y2 - y1
        length = math.hypot(dx, dy)
        if length < 1.5:
            return
        ux, uy = dx / length, dy / length
        painter.setPen(QPen(color, width))
        painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))

        hl = min(head_len, length * 0.55)
        hw = hl * 0.45
        bx, by = x2 - ux * hl, y2 - uy * hl
        px, py = -uy * hw, ux * hw
        painter.setBrush(QBrush(color))
        painter.setPen(Qt.NoPen)
        painter.drawPolygon([
            QPointF(x2, y2),
            QPointF(bx + px, by + py),
            QPointF(bx - px, by - py),
        ])

    def _draw_static_vectors(self, painter: QPainter):
        # 空力荷重 (マゼンタ)
        aero_col = QColor(232, 121, 249, 220)  # fuchsia-400
        for x1, y1, x2, y2 in self._aero_arrows_out:
            sx1, sy1 = self.world_to_screen(x1, y1)
            sx2, sy2 = self.world_to_screen(x2, y2)
            self._draw_arrow_screen(painter, sx1, sy1, sx2, sy2, aero_col, width=1.5, head_len=7.0)

        for x1, y1, x2, y2 in self._aero_arrows_in:
            sx1, sy1 = self.world_to_screen(x1, y1)
            sx2, sy2 = self.world_to_screen(x2, y2)
            self._draw_arrow_screen(painter, sx1, sy1, sx2, sy2, aero_col, width=1.5, head_len=7.0)

        # スパー反力 (矢印 or Plasma 散点)
        if self.show_rf_arrows:
            rf_col = QColor(251, 146, 60, 235)  # orange-400
            for x1, y1, x2, y2 in self._rf_arrows:
                sx1, sy1 = self.world_to_screen(x1, y1)
                sx2, sy2 = self.world_to_screen(x2, y2)
                self._draw_arrow_screen(painter, sx1, sy1, sx2, sy2, rf_col, width=2.0, head_len=8.5)
        else:
            n_p = len(_PLASMA_LUT)
            for x, y, mag in self._rf_scatter:
                sx, sy = self.world_to_screen(x, y)
                t = min(max(mag / max(self.rf_vmax, 1e-6), 0.0), 1.0)
                col = _PLASMA_LUT[int(t * (n_p - 1))]
                painter.setPen(QPen(QColor(15, 23, 42), 1.0))
                painter.setBrush(QBrush(col))
                painter.drawEllipse(QPointF(sx, sy), 4.5, 4.5)

    def _draw_static_hud(self, painter: QPainter, w: int, h: int):
        # 1. 上部中央〜左の統計タイトル
        mat_txt = f" | {self.mat_summary}" if self.mat_summary else ""
        if self.analysis_mode == 'buckle':
            kind_lbl = "Out-of-Plane 面外" if self.buckle_kind == "out_of_plane" else "In-Plane 面内"
            fac = self.buckle_factor
            g_str = ""
            if self.buckle_load_factor_g is not None and fac > 0.0:
                g_cr = float(self.buckle_load_factor_g) * fac
                g_str = f" (Cr. Load ≈ {g_cr:.2f} G under {float(self.buckle_load_factor_g):g} G)"
            elif fac < 0.0:
                g_str = " (Reverse Load Mode / 逆荷重側)"
            if fac >= 1.0:
                status_str = f"OK (Buckling SF = {fac:.3f} >= 1.0)"
                line1_col = self.text_color
            elif fac > 0.0:
                status_str = f"CRITICAL (Buckling SF = {fac:.3f} < 1.0 - 座屈発生領域!)"
                line1_col = QColor(248, 113, 113)
            else:
                status_str = f"Reverse Mode (λ = {fac:.3f})"
                line1_col = self.text_color
            line1 = f"Buckling Mode #{self.buckle_mode_no} [{kind_lbl}] | λ = {fac:.3f}{g_str}"
            proj_lbl = "2.5D Z-Proj" if self.buckle_z_proj else "XY Planform"
            line2 = f"{status_str} | View: {proj_lbl}{mat_txt}"
            cbar_title = "Mode Amplitude |φ|"
        else:
            sf_str = f"{self.min_sf:.2f}" if math.isfinite(self.min_sf) else "inf"
            line1 = f"Max Disp: {self.max_d:.3f} mm (Scale: {self.disp_scale_val:.2f}x) | Max Stress: {self.max_s:.3f} MPa"
            line2 = f"Allowable: {self.allow_stress:.1f} MPa (Min SF: {sf_str}){mat_txt}"
            line1_col = self.text_color
            cbar_title = "Von Mises Stress (MPa)"

        painter.setFont(QFont("Sans-serif", 10, QFont.Bold))
        painter.setPen(line1_col)
        painter.drawText(14, 24, line1)
        painter.setFont(QFont("Sans-serif", 9))
        painter.setPen(self.subtext_color)
        painter.drawText(14, 42, line2)

        # 2. 右側固定カラーバー (Von Mises Stress) - プロット空間を侵食しない
        bar_w = 16.0
        bar_h = max(min(h - 140.0, 340.0), 120.0)
        bar_x = w - 76.0
        bar_y = (h - bar_h) * 0.5

        grad = QLinearGradient(0, bar_y + bar_h, 0, bar_y)
        for idx, c in enumerate(_JET_LUT[::4]):
            stop = idx / max(1, len(_JET_LUT[::4]) - 1)
            grad.setColorAt(stop, c)
        grad.setColorAt(1.0, _JET_LUT[-1])

        painter.fillRect(QRectF(bar_x, bar_y, bar_w, bar_h), grad)
        painter.setPen(QPen(QColor(148, 163, 184, 150), 1.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(QRectF(bar_x, bar_y, bar_w, bar_h))

        fmt = ".3f" if self.vmax_s < 0.5 else (".1f" if self.vmax_s >= 10.0 else ".2f")
        painter.setFont(QFont("Monospace", 8))
        painter.setPen(self.text_color)
        for k in range(6):
            frac = k / 5.0
            val = self.vmax_s * frac
            ty = bar_y + bar_h * (1.0 - frac)
            painter.drawLine(QPointF(bar_x + bar_w, ty), QPointF(bar_x + bar_w + 4, ty))
            painter.drawText(QRectF(bar_x + bar_w + 6, ty - 7, 56, 14), Qt.AlignLeft | Qt.AlignVCenter, f"{val:{fmt}}")

        painter.save()
        painter.translate(bar_x - 10, bar_y + bar_h * 0.5)
        painter.rotate(-90)
        painter.setFont(QFont("Sans-serif", 8, QFont.Bold))
        painter.setPen(self.subtext_color)
        painter.drawText(QRectF(-80, -10, 160, 16), Qt.AlignCenter, cbar_title)
        painter.restore()

        # 3. 左下凡例
        leg_items = [
            (QColor(148, 163, 184, 140), "Original Mesh"),
            (QColor(232, 121, 249), "Aero Load"),
        ]
        if self.show_rf_arrows:
            leg_items.append((QColor(251, 146, 60), "Adhesive RF"))
        elif self._rf_scatter:
            leg_items.append((QColor(248, 149, 64), f"RF Stress (max {self.rf_vmax:.1f}N)"))
        if self._exceed_pts is not None:
            leg_items.append((QColor(239, 68, 68), "Limit Exceeded!"))
        if self.rib_cap_pairs:
            leg_items.append((QColor(52, 211, 153), "Rib Cap"))

        lx = 14.0
        ly = h - 38.0
        painter.setFont(QFont("Sans-serif", 8))
        for col, lbl in leg_items:
            painter.fillRect(QRectF(lx, ly, 10, 10), col)
            painter.setPen(self.subtext_color)
            painter.drawText(QPointF(lx + 14, ly + 9), lbl)
            lx += 14 + len(lbl) * 7 + 14

        # 右下操作ヒント
        painter.setFont(QFont("Sans-serif", 8))
        painter.setPen(self.subtext_color)
        hint = "Drag: Pan | Wheel: Zoom | Dbl-click / R: Fit | Hover node for Stress/Disp"
        painter.drawText(QRectF(w - 500, h - 22, 486, 16), Qt.AlignRight, hint)
