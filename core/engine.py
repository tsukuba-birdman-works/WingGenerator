import math
import os
import traceback
import numpy as np
import warnings

# GEOS(Shapely)内部の微小なトポロジー計算エラーの警告を非表示にする
warnings.filterwarnings("ignore", category=RuntimeWarning)

try:
    import ezdxf
except ImportError:
    ezdxf = None

try:
    from shapely.geometry import Polygon, Point, LineString
    from shapely.ops import unary_union, split
    from shapely.affinity import scale
    SHAPELY_AVAILABLE = True
except ImportError:
    SHAPELY_AVAILABLE = False


from dataclasses import dataclass, field
from typing import NamedTuple, List, Dict, Any, Tuple

@dataclass
class RibParameters:
    file1: str
    file2: str
    blend_ratio: float
    chord: float
    spar_pct: float
    washout_deg: float
    spar_hole_dia: float
    spar_hole_dv: float
    rear_dx: float
    rear_dy: float
    rear_dia: float
    front_dx: float
    front_dy: float
    front_dia: float
    truss_angle: float
    truss_front_n: int
    truss_rear_n: int

    beam_width: float
    margin_spar: float
    margin_bolt: float
    margin_outer: float
    truss_fillet: float
    min_hole_dia: float
    xb_t_list: List[float]
    x_dia: float
    plank_start: float
    plank_end: float
    plank_part_start: float
    plank_part_end: float
    plank_thick: float
    stringers_data: List[Dict[str, Any]]
    te_cut: float
    apply_safe_margin: bool
    le_interp_active: bool
    le_interp_range: float
    le_interp_divisions: int
    te_cap_uf_act: bool
    te_cap_uf_w: float
    te_cap_ur_act: bool
    te_cap_ur_w: float
    te_cap_lf_act: bool
    te_cap_lf_w: float
    te_cap_lr_act: bool
    te_cap_lr_w: float
    te_cap_thick: float
    rc1_act: bool
    rc1_start: float
    rc1_end: float
    rc1_thick: float
    rc2_act: bool
    rc2_start: float
    rc2_end: float
    rc2_thick: float
    rc1_recess: bool = True
    rc2_recess: bool = True
    te_balsa_act: bool = False
    te_balsa_start: float = -90.0
    te_balsa_end: float = 90.0
    te_balsa_thick: float = 1.0
    is_carbon: bool = False
    cr_start: float = 0.0
    cr_end: float = 100.0
    bolt1_dx: float = 0.0
    truss_scale_front_list: List[float] = field(default_factory=list)
    truss_scale_rear_list: List[float] = field(default_factory=list)
    bolt1_dy: float = 0.0
    bolt1_dia: float = 0.0
    bolt2_dx: float = 0.0
    bolt2_dy: float = 0.0
    bolt2_dia: float = 0.0
    diag_params_list: List[Dict[str, Any]] = field(default_factory=list)
    xb_rel_pts: Optional[List[Tuple[float, float]]] = None
    fast_mode: bool = False
    tabs_active: bool = True
    truss_tab_width: float = 4.0
    te_overlap: float = 10.0
    plank_zones: Optional[List[Dict[str, Any]]] = None
    plank_stepped_act: bool = False
    spar_rot_deg: Optional[float] = None
    main_spar_balsa_act: bool = False
    main_spar_balsa_od: float = 0.0
    rear_spar_balsa_act: bool = False
    rear_spar_balsa_od: float = 0.0
    spar_balsa_thick: float = 1.0
    front2_dx: float = 0.0
    front2_dy: float = 0.0
    front2_dia: float = -1.0
    rear_rel_C1: Optional[Tuple[float, float]] = None
    rear_rel_C2: Optional[Tuple[float, float]] = None
    rear_slot_thick: float = 0.0

class RibGenerationResult(NamedTuple):
    final_rib_mod: Any
    c_m: Any
    hole_m: Any
    c_r: Any
    hole_r: Any
    c_f: Any
    hole_f: Any
    final_truss_holes: List[Any]
    xb_r_active: List[Any]
    active_xb_centers: List[Any]
    xb_r_skipped: List[Any]
    skipped_xb_centers: List[Any]
    warnings_list: List[str]
    plank_poly_rot: Any
    te_part_coords: Any
    c_b1: Any
    hole_b1: Any
    c_b2: Any
    hole_b2: Any
    diag_poly_pts_list: List[Any]
    final_rib_orig: Any
    stringer_pts_list: List[Any]
    te_cap_pts_list: List[Any]
    rc_cap_pts_list: List[Any]
    tab_centers: Any = None
    te_balsa_pts: Any = None
    te_balsa_holes: Any = None
    spar_hole_dia: float = 0.0
    spar_hole_dv: float = 0.0
    plank_thick: float = 0.0
    sheet_poly_rot: Any = None
    spar_balsa_parts: Any = None
    c_f2: Any = None
    hole_f2: Any = None
    stringer_cap_pts_list: Any = None
    chord_line: Any = None


# ==========================================
# 1. コアロジック層 (Rib Engine)
# ==========================================
class RibGeneratorEngine:
    def __init__(self):
        self.dxf_cache = {}

    def load_dat(self, filepath):
        pts = []
        with open(filepath, 'r', encoding='utf-8-sig') as f:
            for line in f:
                parts = line.strip().split()
                if len(parts) >= 2:
                    try:
                        x, y = float(parts[0]), float(parts[1])
                        pts.append([x, y])
                    except ValueError:
                        continue
        return np.array(pts)

    def load_dxf_polygons(self, filepath: str) -> List[Dict[str, Any]]:
        """
        外部 DXF ファイルから閉じた 2D ポリゴン群（穴付き）を抽出する。
        LINE / ARC / CIRCLE / LWPOLYLINE / POLYLINE / SPLINE / ELLIPSE に対応。
        戻り値: [{'exterior': np.ndarray(Nx2), 'holes': [np.ndarray(Mx2), ...]}, ...]
        """
        if ezdxf is None or not SHAPELY_AVAILABLE or not filepath or not os.path.exists(filepath):
            return []
        try:
            mtime = os.path.getmtime(filepath)
        except OSError:
            mtime = 0.0
        cache_key = ('dxf_polys', os.path.abspath(filepath), mtime)
        if cache_key in self.dxf_cache:
            return self.dxf_cache[cache_key]

        try:
            from ezdxf import path as ezpath
            from shapely.ops import linemerge, polygonize

            doc = ezdxf.readfile(filepath)
            msp = doc.modelspace()

            open_lines = []
            closed_rings = []

            for e in msp:
                t = e.dxftype()
                if t in ('TEXT', 'MTEXT', 'DIMENSION', 'POINT', 'HATCH', 'INSERT'):
                    continue
                try:
                    p_ez = ezpath.make_path(e)
                    pts = [(round(float(v.x), 3), round(float(v.y), 3)) for v in p_ez.flattening(0.1)]
                except Exception:
                    continue
                if len(pts) < 2:
                    continue
                if len(pts) >= 4 and np.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 0.05:
                    poly = Polygon(pts).buffer(0)
                    if not poly.is_empty and poly.area > 0.05:
                        closed_rings.append(poly)
                else:
                    open_lines.append(LineString(pts))

            if open_lines:
                merged = linemerge(open_lines)
                mlist = list(merged.geoms) if hasattr(merged, 'geoms') else [merged]
                for ln in mlist:
                    coords = list(ln.coords)
                    if len(coords) >= 4 and np.hypot(coords[0][0] - coords[-1][0], coords[0][1] - coords[-1][1]) < 0.05:
                        poly = Polygon(coords).buffer(0)
                        if not poly.is_empty and poly.area > 0.05:
                            closed_rings.append(poly)

            # Fallback to polygonize if linemerge found no closed loops (e.g. T-junctions)
            if not closed_rings and open_lines:
                noded = unary_union(open_lines)
                for poly in polygonize(noded):
                    p0 = poly.buffer(0)
                    if not p0.is_empty and p0.area > 0.05:
                        closed_rings.append(p0)

            if not closed_rings:
                self.dxf_cache[cache_key] = []
                return []

            # Even-odd containment nesting -> reconstruct solid polygons with interior holes
            closed_rings.sort(key=lambda pg: -pg.area)
            depths = []
            for i, pg in enumerate(closed_rings):
                rp = pg.representative_point()
                d = sum(1 for j, q in enumerate(closed_rings) if j != i and q.area > pg.area and q.contains(rp))
                depths.append(d)

            even_polys = [pg for pg, d in zip(closed_rings, depths) if d % 2 == 0]
            odd_polys = [pg for pg, d in zip(closed_rings, depths) if d % 2 == 1]
            even_u = unary_union(even_polys).buffer(0) if even_polys else Polygon()
            odd_u = unary_union(odd_polys).buffer(0) if odd_polys else Polygon()
            result_geom = even_u.difference(odd_u).buffer(0) if (not odd_u.is_empty and not even_u.is_empty) else even_u

            out = []
            if not result_geom.is_empty:
                geoms = list(result_geom.geoms) if getattr(result_geom, 'geom_type', '') == 'MultiPolygon' else [result_geom]
                for g in geoms:
                    if getattr(g, 'geom_type', '') == 'Polygon' and g.area > 0.05:
                        ext = np.array(g.exterior.coords, dtype=float)
                        holes = [np.array(ir.coords, dtype=float) for ir in g.interiors if len(ir.coords) >= 3]
                        out.append({'exterior': ext, 'holes': holes})

            self.dxf_cache[cache_key] = out
            return out
        except Exception as exc:
            print(f"DXF polygons load error ({filepath}): {exc}")
            return []

    @staticmethod
    def get_custom_part_extrude_range(span_y: float, thickness: float, align_mode: str = '中心に合わせる',
                                      wing_type: str = 'Right') -> Tuple[float, float]:
        """外部 DXF パーツのスパン方向押し出し区間 [y_start, y_end] を計算する。"""
        is_center = wing_type in ('Center', '中央', 'center', 'Center (中央)')
        t = max(float(thickness), 0.01)
        y = float(span_y)
        mode = str(align_mode or '中心に合わせる')
        if '根' in mode:
            if is_center and y < 0:
                return y - t, y
            return y, y + t
        elif '端' in mode:
            if is_center and y < 0:
                return y, y + t
            return y - t, y
        else:
            return y - t / 2.0, y + t / 2.0

    def load_dxf_profile(self, filepath):
        if ezdxf is None or not filepath or not os.path.exists(filepath):
            return None
        if filepath in self.dxf_cache:
            return self.dxf_cache[filepath]
            
        try:
            doc = ezdxf.readfile(filepath)
            msp = doc.modelspace()
            pts = []
            lines = []
            
            for entity in msp:
                if entity.dxftype() in ('LWPOLYLINE', 'POLYLINE'):
                    pts = [p[:2] for p in entity.get_points()]
                    break
                elif entity.dxftype() == 'LINE':
                    lines.append((entity.dxf.start[:2], entity.dxf.end[:2]))
            
            if not pts and lines:
                pts.append(list(lines[0][0]))
                pts.append(list(lines[0][1]))
                lines.pop(0)
                while lines:
                    last_pt = pts[-1]
                    found = False
                    for i, l in enumerate(lines):
                        if np.linalg.norm(np.array(l[0]) - np.array(last_pt)) < 1e-4:
                            pts.append(list(l[1]))
                            lines.pop(i)
                            found = True
                            break
                        elif np.linalg.norm(np.array(l[1]) - np.array(last_pt)) < 1e-4:
                            pts.append(list(l[0]))
                            lines.pop(i)
                            found = True
                            break
                    if not found:
                        break

            if not pts: return None
            pts = np.array(pts)
            max_x = np.max(pts[:, 0])
            min_y = np.min(pts[:, 1])
            pts[:, 0] -= max_x
            pts[:, 1] -= min_y
            
            self.dxf_cache[filepath] = pts
            return pts
        except:
            return None

    def resample_airfoil(self, points, target_count=300):
        if len(points) == 0:
            return points
        pts = np.asarray(points, dtype=float)
        if len(pts) < 4 or target_count < 4:
            return self.resample_curve(pts, target_count)
        le_idx = int(np.argmin(pts[:, 0]))
        if 0 < le_idx < len(pts) - 1:
            n_upper = target_count // 2 + 1
            n_lower = target_count - n_upper + 1
            upper_res = self.resample_curve(pts[:le_idx + 1], n_upper)
            lower_res = self.resample_curve(pts[le_idx:], n_lower)
            return np.vstack((upper_res, lower_res[1:]))
        return self.resample_curve(pts, target_count)

    def resample_curve(self, pts, n):
        if len(pts) == 0: return pts
        dists = np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))
        dists = np.insert(dists, 0, 0)
        if dists[-1] == 0:
            return np.tile(pts[0], (n, 1))
        targets = np.linspace(0, dists[-1], n)
        return np.column_stack([
            np.interp(targets, dists, pts[:, 0]),
            np.interp(targets, dists, pts[:, 1])
        ])

    def resample_te_polygon(self, te_poly, P_u_rot_te=None, P_l_rot_te=None, num_lower=50, num_cut=10, num_upper=50):
        if te_poly is None or getattr(te_poly, 'is_empty', True):
            return np.array([])
        if getattr(te_poly, 'geom_type', '') == 'MultiPolygon':
            te_poly = max(te_poly.geoms, key=lambda a: a.area)
        if getattr(te_poly, 'geom_type', '') != 'Polygon' or not hasattr(te_poly, 'exterior'):
            return np.array([])
            
        c = np.array(te_poly.exterior.coords)
        if len(c) < 4:
            return c
            
        poly = Polygon(c)
        if not poly.exterior.is_ccw:
            c = c[::-1]
            
        if P_u_rot_te is not None and P_l_rot_te is not None:
            idx_u = int(np.argmin(np.linalg.norm(c[:-1] - P_u_rot_te, axis=1)))
            idx_l = int(np.argmin(np.linalg.norm(c[:-1] - P_l_rot_te, axis=1)))
            n = len(c) - 1
            if (idx_l + 1) % n == idx_u:
                cut_idx = idx_l
            elif (idx_u + 1) % n == idx_l:
                cut_idx = idx_u
            else:
                mid_x = (c[:-1, 0] + c[1:, 0]) / 2.0
                dy = np.abs(c[1:, 1] - c[:-1, 1])
                cut_idx = int(np.argmin(mid_x - 5.0 * dy))
        else:
            mid_x = (c[:-1, 0] + c[1:, 0]) / 2.0
            dy = np.abs(c[1:, 1] - c[:-1, 1])
            cut_idx = int(np.argmin(mid_x - 5.0 * dy))
            
        p_lower = c[cut_idx]
        p_upper = c[cut_idx + 1]
        
        outer_pts = np.vstack([c[cut_idx+1:], c[1:cut_idx+1]])
        
        cut_vec = p_upper - p_lower
        te_dir = np.array([cut_vec[1], -cut_vec[0]])
        cut_mid = (p_upper + p_lower) / 2.0
        if np.dot(te_dir, np.mean(outer_pts, axis=0) - cut_mid) < 0:
            te_dir = -te_dir
        norm_te_dir = np.linalg.norm(te_dir)
        if norm_te_dir > 1e-6:
            te_dir = te_dir / norm_te_dir
            
        proj = outer_pts.dot(te_dir)
        te_idx = int(np.argmax(proj))
        
        upper_pts = outer_pts[:te_idx+1]
        lower_pts = outer_pts[te_idx:]
        cut_edge = np.array([p_lower, p_upper])
        
        res_upper = self.resample_curve(upper_pts, num_upper + 1)
        res_lower = self.resample_curve(lower_pts, num_lower + 1)
        res_cut   = self.resample_curve(cut_edge,  num_cut + 1)
        
        combined = np.vstack([
            res_lower[:-1],
            res_cut[:-1],
            res_upper[:-1],
            res_lower[0]
        ])
        return combined


    def get_loop_curve(self, u_x, u_y, l_x, l_y, chord):
        l_x_rev = l_x[::-1]
        l_y_rev = l_y[::-1]
        
        x_all = np.concatenate((l_x_rev[:-1], u_x))
        y_all = np.concatenate((l_y_rev[:-1], u_y))
        
        s_all = np.zeros_like(x_all)
        n_lower = len(l_x_rev) - 1
        s_all[:n_lower] = -(x_all[:n_lower] / chord) * 100.0
        s_all[n_lower:] = (x_all[n_lower:] / chord) * 100.0
        
        # s_all が単調増加になるように強制する (微小なブレ対策)
        for i in range(1, len(s_all)):
            if s_all[i] <= s_all[i-1]:
                s_all[i] = s_all[i-1] + 1e-6
                
        dx = np.gradient(x_all)
        dy = np.gradient(y_all)
        norm = np.sqrt(dx**2 + dy**2)
        norm[norm == 0] = 1.0
        nx = dy / norm
        ny = -dx / norm
        
        return x_all, y_all, s_all, nx, ny, n_lower

    def get_slice_curve(self, x_all, y_all, s_all, nx, ny, min_p, max_p):
        mask = (s_all > min_p) & (s_all < max_p)
        if not np.any(mask) and not (s_all[0] <= min_p <= s_all[-1] or s_all[0] <= max_p <= s_all[-1]):
            return np.array([]), np.array([]), np.array([]), np.array([])
            
        s_slice = [min_p] + list(s_all[mask]) + [max_p]
        s_slice = sorted(list(set(s_slice)))
        
        x_slice = np.interp(s_slice, s_all, x_all)
        y_slice = np.interp(s_slice, s_all, y_all)
        nx_slice = np.interp(s_slice, s_all, nx)
        ny_slice = np.interp(s_slice, s_all, ny)
        
        # normalize nx, ny
        norm = np.sqrt(nx_slice**2 + ny_slice**2)
        norm[norm == 0] = 1.0
        nx_slice /= norm
        ny_slice /= norm
        
        return x_slice, y_slice, nx_slice, ny_slice

    @staticmethod
    def diff_intervals(intervals: List[Any], cut_intervals: List[Any]) -> List[Any]:
        """
        intervals: list of [s, e, data]
        cut_intervals: list of (cs, ce)
        Returns list of [s, e, data] where cut_intervals have been removed (1D Boolean difference).
        """
        res = list(intervals)
        for cs, ce in cut_intervals:
            next_res = []
            for s, e, data in res:
                ov_s = max(s, cs)
                ov_e = min(e, ce)
                if ov_s < ov_e - 1e-5:
                    if s < ov_s - 1e-5:
                        next_res.append([s, ov_s, data])
                    if ov_e < e - 1e-5:
                        next_res.append([ov_e, e, data])
                else:
                    next_res.append([s, e, data])
            res = next_res
        return res

    @staticmethod
    def check_plank_zone_warnings(zones: Optional[List[Dict[str, Any]]]) -> List[str]:
        """
        シート区間同士が重複している場合に警告メッセージリストを生成して返す。
        """
        if not zones:
            return []
        active_sheets = []
        for idx, z in enumerate(zones):
            act = z.get('act', True)
            if isinstance(act, str):
                act = act.strip().lower() in ('true', '1', 'yes')
            s_val = float(z.get('start', 0.0) or 0.0)
            e_val = float(z.get('end', 0.0) or 0.0)
            z_type = z.get('type', 'solid')
            if z_type in ('シート', 'sheet'):
                z_type = 'sheet'
            else:
                z_type = 'solid'
            if act and e_val > s_val and z_type == 'sheet':
                active_sheets.append({
                    'name': z.get('name', chr(ord('A') + idx)),
                    'start': min(s_val, e_val),
                    'end': max(s_val, e_val),
                })

        warnings = []
        for i in range(len(active_sheets)):
            for j in range(i + 1, len(active_sheets)):
                s1, s2 = active_sheets[i], active_sheets[j]
                ov_st = max(s1['start'], s2['start'])
                ov_en = min(s1['end'], s2['end'])
                if ov_st < ov_en - 1e-4:
                    warnings.append(
                        f"プランク警告: シート区間同士が重複しています (区間 {s1['name']} と 区間 {s2['name']}: {ov_st:.1f}%〜{ov_en:.1f}%)"
                    )
        return warnings

    @staticmethod
    def resolve_plank_zones(zones: Optional[List[Dict[str, Any]]], default_thick: float = 3.0) -> List[Dict[str, Any]]:
        """
        アクティブなプランク区間（コード方向）を抽出し、属性（立体切り出し / シート）ごとに
        同属性同士の優先度（下の区間 A<B が優先）および線形遷移を解決した区間リストを返す。
        立体切り出しとシートは同一 chord 区間に共存可能（2Dブーリアン差分により、
        立体切り出し側がシート厚分だけ削られて接着しろが形成される）。
        """
        if not zones:
            return []

        def resolve_subset(active_subset):
            if not active_subset:
                return []
            resolved = []
            for z in active_subset:
                cuts = []
                for other in active_subset:
                    if other is not z and other['row_idx'] > z['row_idx']:
                        cuts.append((other['start'], other['end']))
                initial = [[z['start'], z['end'], z]]
                pieces = RibGeneratorEngine.diff_intervals(initial, cuts)
                for s_sub, e_sub, orig_z in pieces:
                    zc = dict(orig_z)
                    zc['orig_start'] = orig_z['start']
                    zc['orig_end'] = orig_z['end']
                    zc['start'] = s_sub
                    zc['end'] = e_sub
                    resolved.append(zc)
            resolved.sort(key=lambda p: p['start'])

            # 線形遷移区間の境界厚さを解決
            for i, z in enumerate(resolved):
                if z.get('linear', False):
                    ts = None
                    for j in range(i - 1, -1, -1):
                        if not resolved[j].get('linear', False):
                            ts = float(resolved[j].get('thick', default_thick))
                            break
                    if ts is None:
                        for j in range(i + 1, len(resolved)):
                            if not resolved[j].get('linear', False):
                                ts = float(resolved[j].get('thick', default_thick))
                                break
                    if ts is None: ts = float(z.get('thick', default_thick))

                    te = None
                    for j in range(i + 1, len(resolved)):
                        if not resolved[j].get('linear', False):
                            te = float(resolved[j].get('thick', default_thick))
                            break
                    if te is None:
                        for j in range(i - 1, -1, -1):
                            if not resolved[j].get('linear', False):
                                te = float(resolved[j].get('thick', default_thick))
                                break
                    if te is None: te = float(z.get('thick', default_thick))

                    orig_s = z.get('orig_start', z['start'])
                    orig_e = z.get('orig_end', z['end'])
                    orig_span = orig_e - orig_s
                    if orig_span > 1e-6:
                        u_s = (z['start'] - orig_s) / orig_span
                        u_e = (z['end'] - orig_s) / orig_span
                        z['t_start'] = ts * (1.0 - u_s) + te * u_s
                        z['t_end'] = ts * (1.0 - u_e) + te * u_e
                    else:
                        z['t_start'] = ts
                        z['t_end'] = te
                else:
                    th = float(z.get('thick', default_thick))
                    z['t_start'] = th
                    z['t_end'] = th
            return resolved

        active_solids = []
        active_sheets = []
        for idx, z in enumerate(zones):
            act = z.get('act', True)
            if isinstance(act, str):
                act = act.strip().lower() in ('true', '1', 'yes')
            s_val = float(z.get('start', 0.0) or 0.0)
            e_val = float(z.get('end', 0.0) or 0.0)
            if act and e_val > s_val:
                z_type = z.get('type', 'solid')
                if z_type in ('シート', 'sheet'):
                    z_type = 'sheet'
                else:
                    z_type = 'solid'
                item = {
                    'name': z.get('name', chr(ord('A') + idx)),
                    'row_idx': idx,
                    'type': z_type,
                    'start': min(s_val, e_val),
                    'end': max(s_val, e_val),
                    'thick': float(z.get('thick', default_thick) or 0.0),
                    'linear': bool(z.get('linear', False))
                }
                if z_type == 'sheet':
                    active_sheets.append(item)
                else:
                    active_solids.append(item)

        resolved_solids = resolve_subset(active_solids)
        resolved_sheets = resolve_subset(active_sheets)

        return resolved_solids + resolved_sheets

    @staticmethod
    def get_plank_thickness_at_s(zones: Optional[List[Dict[str, Any]]], s: float, default_thick: float = 0.0) -> float:
        """
        コード方向輪郭位置 s (% chord, [-100, 100]) におけるプランク局所厚さを返す。
        立体切り出しとシートが重複する場合は外形からの最大深さ max(solid, sheet) を返す。
        """
        if not zones:
            return default_thick
        if len(zones) > 0 and 't_start' in zones[0]:
            resolved = zones
        else:
            resolved = RibGeneratorEngine.resolve_plank_zones(zones, default_thick)
        solids = [z for z in resolved if z.get('type', 'solid') == 'solid']
        sheets = [z for z in resolved if z.get('type', 'solid') == 'sheet']
        t_sol = RibGeneratorEngine.eval_plank_thickness_limit(solids, s, side='right')
        t_sht = RibGeneratorEngine.eval_plank_thickness_limit(sheets, s, side='right')
        return max(t_sol, t_sht)

    @staticmethod
    def eval_plank_thickness_limit(resolved: List[Dict[str, Any]], s: float, side: str = 'right') -> float:
        """
        輪郭位置 s (% chord) における左右極限の厚さを評価する。
        side='left' (s - eps) または side='right' (s + eps)。
        線形遷移区間内や連続区間では左右極限が一致するため段差が発生せず、
        非線形区間の境界のみで段差（垂直な崖）を形成できる。
        """
        eps = 1e-7
        s_eval = (s - eps) if side == 'left' else (s + eps)
        for z in resolved:
            if z['start'] <= s_eval <= z['end']:
                if z.get('linear', False):
                    span = z['end'] - z['start']
                    u = (s_eval - z['start']) / span if span > 1e-6 else 0.0
                    return z['t_start'] * (1.0 - u) + z['t_end'] * u
                else:
                    return z['thick']
        return 0.0

    def get_smoothed_guideline(self, x_orig, y_orig, chord, plank_start, plank_end, plank_thick, is_upper, plank_zones=None, plank_stepped_act=False):
        s_orig = (x_orig / chord) * 100.0
        if not is_upper:
            s_orig = -s_orig

        resolved = self.resolve_plank_zones(plank_zones, plank_thick) if (plank_stepped_act and plank_zones) else []
        if resolved:
            min_p = min(z['start'] for z in resolved)
            max_p = max(z['end'] for z in resolved)
        else:
            min_p = min(plank_start, plank_end)
            max_p = max(plank_start, plank_end)

        ramp_pct = 5.0 
        t_smooth = np.zeros_like(x_orig)

        for i, s in enumerate(s_orig):
            if min_p <= s <= max_p:
                if resolved:
                    t_smooth[i] = self.get_plank_thickness_at_s(resolved, s, plank_thick)
                else:
                    t_smooth[i] = plank_thick
            elif s < min_p and s >= min_p - ramp_pct:
                t_base = self.get_plank_thickness_at_s(resolved, min_p, plank_thick) if resolved else plank_thick
                t_smooth[i] = t_base * (s - (min_p - ramp_pct)) / ramp_pct
            elif s > max_p and s <= max_p + ramp_pct:
                t_base = self.get_plank_thickness_at_s(resolved, max_p, plank_thick) if resolved else plank_thick
                t_smooth[i] = t_base * ((max_p + ramp_pct) - s) / ramp_pct
            else:
                t_smooth[i] = 0.0

        dx = np.gradient(x_orig)
        dy = np.gradient(y_orig)
        norm = np.sqrt(dx**2 + dy**2)
        norm[norm == 0] = 1.0
        tx = dx / norm
        ty = dy / norm
        nx, ny = (ty, -tx) if is_upper else (-ty, tx)

        x_guide = x_orig + nx * t_smooth
        y_guide = y_orig + ny * t_smooth

        for i in range(1, len(x_guide)):
            if x_guide[i] <= x_guide[i-1]: 
                x_guide[i] = x_guide[i-1] + 1e-5

        return x_guide, y_guide

    def apply_plank_offset(self, u_x, u_y, l_x, l_y, start_pct, end_pct, part_start_pct, part_end_pct, thickness, chord, plank_zones=None, plank_stepped_act=False):
        resolved = self.resolve_plank_zones(plank_zones, thickness) if (plank_stepped_act and plank_zones) else []
        if not resolved:
            if thickness == 0 or start_pct == end_pct:
                return u_x, u_y, l_x, l_y, [], []
            resolved = [{
                'name': 'A',
                'start': min(start_pct, end_pct),
                'end': max(start_pct, end_pct),
                'thick': thickness,
                'linear': False,
                't_start': thickness,
                't_end': thickness,
                'type': 'solid'
            }]

        x_all, y_all, s_all, nx, ny, _ = self.get_loop_curve(u_x, u_y, l_x, l_y, chord)

        part_min_p = min(part_start_pct, part_end_pct)
        part_max_p = max(part_start_pct, part_end_pct)

        solid_resolved = [z for z in resolved if z.get('type', 'solid') == 'solid']
        sheet_resolved = [z for z in resolved if z.get('type', 'solid') == 'sheet']

        boundary_pts = set()
        for z in resolved:
            boundary_pts.add(z['start'])
            boundary_pts.add(z['end'])
            if z.get('linear', False):
                # 線形遷移区間を細かく分割サンプリングしてポリゴン角ばりや解像度不足を防止
                span = z['end'] - z['start']
                n_sub = max(10, int(span / 0.1))
                for sub_s in np.linspace(z['start'], z['end'], n_sub):
                    boundary_pts.add(float(sub_s))

        boundary_pts.add(part_min_p)
        boundary_pts.add(part_max_p)

        s_new = []
        sorted_extras = sorted(list(boundary_pts))
        for i in range(len(s_all) - 1):
            s1, s2 = s_all[i], s_all[i+1]
            s_new.append(s1)
            for b in sorted_extras:
                if s1 < b < s2:
                    s_new.append(b)
        s_new.append(s_all[-1])
        s_new = np.array(sorted(list(set(s_new))))

        x_new = np.interp(s_new, s_all, x_all)
        y_new = np.interp(s_new, s_all, y_all)
        nx_new = np.interp(s_new, s_all, nx)
        ny_new = np.interp(s_new, s_all, ny)

        norm = np.sqrt(nx_new**2 + ny_new**2)
        norm[norm == 0] = 1.0
        nx_new /= norm
        ny_new /= norm

        # リブ外形のオフセット（立体切り出し・シートの最大侵入深さ）
        res_x, res_y = [], []
        n_pts = len(s_new)
        for i in range(n_pts):
            s_val = s_new[i]
            t_sol_l = self.eval_plank_thickness_limit(solid_resolved, s_val, side='left')
            t_sol_r = self.eval_plank_thickness_limit(solid_resolved, s_val, side='right')
            t_sht_l = self.eval_plank_thickness_limit(sheet_resolved, s_val, side='left')
            t_sht_r = self.eval_plank_thickness_limit(sheet_resolved, s_val, side='right')

            t_l = max(t_sol_l, t_sht_l)
            t_r = max(t_sol_r, t_sht_r)

            if i == 0:
                res_x.append(x_new[0] + nx_new[0] * t_r)
                res_y.append(y_new[0] + ny_new[0] * t_r)
            elif i == n_pts - 1:
                res_x.append(x_new[-1] + nx_new[-1] * t_l)
                res_y.append(y_new[-1] + ny_new[-1] * t_l)
            else:
                if abs(t_l - t_r) > 1e-4:
                    res_x.append(x_new[i] + nx_new[i] * t_l)
                    res_y.append(y_new[i] + ny_new[i] * t_l)
                    res_x.append(x_new[i] + nx_new[i] * t_r)
                    res_y.append(y_new[i] + ny_new[i] * t_r)
                else:
                    res_x.append(x_new[i] + nx_new[i] * t_r)
                    res_y.append(y_new[i] + ny_new[i] * t_r)

        res_x, res_y = np.array(res_x), np.array(res_y)
        le_idx = np.argmin(res_x)
        l_x_mod, l_y_mod = res_x[:le_idx+1][::-1], res_y[:le_idx+1][::-1]
        u_x_mod, u_y_mod = res_x[le_idx:], res_y[le_idx:]

        # フォームカッター用プランクポリゴン（立体切り出し - シートの2Dブーリアン差分）
        # シートと重なる領域はシート厚分だけ削り込んで接着しろ（段差）を形成
        plank_poly_pts = []
        if solid_resolved:
            foam_mask = []
            for s_val in s_new:
                tl_sol = self.eval_plank_thickness_limit(solid_resolved, s_val, side='left')
                tr_sol = self.eval_plank_thickness_limit(solid_resolved, s_val, side='right')
                tl_sht = self.eval_plank_thickness_limit(sheet_resolved, s_val, side='left')
                tr_sht = self.eval_plank_thickness_limit(sheet_resolved, s_val, side='right')
                th_l = max(0.0, tl_sol - tl_sht)
                th_r = max(0.0, tr_sol - tr_sht)
                in_part = (part_min_p - 1e-6 <= s_val <= part_max_p + 1e-6)
                foam_mask.append(in_part and max(th_l, th_r) > 1e-4)

            part_indices = np.where(foam_mask)[0]
            if len(part_indices) >= 2:
                p_x_out, p_y_out = [], []
                p_x_in, p_y_in = [], []
                n_pi = len(part_indices)
                for idx in range(n_pi):
                    orig_i = part_indices[idx]
                    s_val = s_new[orig_i]
                    out_l = self.eval_plank_thickness_limit(sheet_resolved, s_val, side='left')
                    out_r = self.eval_plank_thickness_limit(sheet_resolved, s_val, side='right')
                    in_l = max(self.eval_plank_thickness_limit(solid_resolved, s_val, side='left'), out_l)
                    in_r = max(self.eval_plank_thickness_limit(solid_resolved, s_val, side='right'), out_r)

                    if idx == 0:
                        p_x_out.append(x_new[orig_i] + nx_new[orig_i] * out_r)
                        p_y_out.append(y_new[orig_i] + ny_new[orig_i] * out_r)
                        p_x_in.append(x_new[orig_i] + nx_new[orig_i] * in_r)
                        p_y_in.append(y_new[orig_i] + ny_new[orig_i] * in_r)
                    elif idx == n_pi - 1:
                        p_x_out.append(x_new[orig_i] + nx_new[orig_i] * out_l)
                        p_y_out.append(y_new[orig_i] + ny_new[orig_i] * out_l)
                        p_x_in.append(x_new[orig_i] + nx_new[orig_i] * in_l)
                        p_y_in.append(y_new[orig_i] + ny_new[orig_i] * in_l)
                    else:
                        if abs(out_l - out_r) > 1e-4:
                            p_x_out.append(x_new[orig_i] + nx_new[orig_i] * out_l)
                            p_y_out.append(y_new[orig_i] + ny_new[orig_i] * out_l)
                            p_x_out.append(x_new[orig_i] + nx_new[orig_i] * out_r)
                            p_y_out.append(y_new[orig_i] + ny_new[orig_i] * out_r)
                        else:
                            p_x_out.append(x_new[orig_i] + nx_new[orig_i] * out_r)
                            p_y_out.append(y_new[orig_i] + ny_new[orig_i] * out_r)

                        if abs(in_l - in_r) > 1e-4:
                            p_x_in.append(x_new[orig_i] + nx_new[orig_i] * in_l)
                            p_y_in.append(y_new[orig_i] + ny_new[orig_i] * in_l)
                            p_x_in.append(x_new[orig_i] + nx_new[orig_i] * in_r)
                            p_y_in.append(y_new[orig_i] + ny_new[orig_i] * in_r)
                        else:
                            p_x_in.append(x_new[orig_i] + nx_new[orig_i] * in_r)
                            p_y_in.append(y_new[orig_i] + ny_new[orig_i] * in_r)

                p_x = np.concatenate([p_x_out, np.array(p_x_in)[::-1], [p_x_out[0]]])
                p_y = np.concatenate([p_y_out, np.array(p_y_in)[::-1], [p_y_out[0]]])
                plank_poly_pts = np.column_stack((p_x, p_y))

        # シートポリゴン（翼表面外形からシート厚までの領域）
        sheet_poly_pts = []
        if sheet_resolved:
            sheet_mask = []
            for s_val in s_new:
                tl_sht = self.eval_plank_thickness_limit(sheet_resolved, s_val, side='left')
                tr_sht = self.eval_plank_thickness_limit(sheet_resolved, s_val, side='right')
                sheet_mask.append(max(tl_sht, tr_sht) > 1e-4)

            s_indices = np.where(sheet_mask)[0]
            if len(s_indices) >= 2:
                # 連続区間ごとにポリゴン化
                breaks = np.where(np.diff(s_indices) > 1)[0]
                starts = np.insert(s_indices[breaks + 1], 0, s_indices[0])
                ends = np.append(s_indices[breaks], s_indices[-1])

                sheet_polys = []
                for st_idx, en_idx in zip(starts, ends):
                    seg_indices = [idx for idx in s_indices if st_idx <= idx <= en_idx]
                    if len(seg_indices) < 2:
                        continue
                    s_x_out = x_new[seg_indices]
                    s_y_out = y_new[seg_indices]
                    s_x_in, s_y_in = [], []
                    n_seg = len(seg_indices)
                    for k in range(n_seg):
                        orig_i = seg_indices[k]
                        s_val = s_new[orig_i]
                        t_l = self.eval_plank_thickness_limit(sheet_resolved, s_val, side='left')
                        t_r = self.eval_plank_thickness_limit(sheet_resolved, s_val, side='right')
                        if k == 0:
                            s_x_in.append(x_new[orig_i] + nx_new[orig_i] * t_r)
                            s_y_in.append(y_new[orig_i] + ny_new[orig_i] * t_r)
                        elif k == n_seg - 1:
                            s_x_in.append(x_new[orig_i] + nx_new[orig_i] * t_l)
                            s_y_in.append(y_new[orig_i] + ny_new[orig_i] * t_l)
                        else:
                            if abs(t_l - t_r) > 1e-4:
                                s_x_in.append(x_new[orig_i] + nx_new[orig_i] * t_l)
                                s_y_in.append(y_new[orig_i] + ny_new[orig_i] * t_l)
                                s_x_in.append(x_new[orig_i] + nx_new[orig_i] * t_r)
                                s_y_in.append(y_new[orig_i] + ny_new[orig_i] * t_r)
                            else:
                                s_x_in.append(x_new[orig_i] + nx_new[orig_i] * t_r)
                                s_y_in.append(y_new[orig_i] + ny_new[orig_i] * t_r)

                    sp_x = np.concatenate([s_x_out, np.array(s_x_in)[::-1], [s_x_out[0]]])
                    sp_y = np.concatenate([s_y_out, np.array(s_y_in)[::-1], [s_y_out[0]]])
                    sheet_polys.append(np.column_stack((sp_x, sp_y)))

                if len(sheet_polys) == 1:
                    sheet_poly_pts = sheet_polys[0]
                elif len(sheet_polys) > 1:
                    sheet_poly_pts = sheet_polys

        return u_x_mod, u_y_mod, l_x_mod, l_y_mod, plank_poly_pts, sheet_poly_pts

    @staticmethod
    def compute_rib_y_positions(span: float, interval: float, wing_type: str = 'Right', center_rib_mode: str = '通常') -> List[float]:
        """翼長・リブ区間長・翼種別・中央翼センターリブ設定からリブの Y 座標リストを計算する。"""
        if span <= 0 or interval <= 0:
            return []
        is_center = wing_type in ('Center', '中央', 'center', 'Center (中央)')
        if is_center:
            half_span = span / 2.0
            no_center = str(center_rib_mode or '通常').strip() in ('なし', 'None', 'none', 'off', 'False', 'false')
            if no_center:
                # センターリブなし: 中央跨ぎの間隔を interval に保つため ±interval/2 から開始して外側へ詰める
                first_y = interval / 2.0
                if first_y >= half_span - 1e-3:
                    y_half = [float(half_span)]
                else:
                    y_half = [round(first_y, 4)]
                    curr = first_y
                    while curr + interval < half_span - 1e-3:
                        curr += interval
                        y_half.append(round(curr, 4))
                    if abs(y_half[-1] - half_span) > 1e-3:
                        if (half_span - y_half[-1]) < 1.0 and len(y_half) > 1:
                            y_half[-1] = float(half_span)
                        else:
                            y_half.append(float(half_span))
                y_left = [-float(y) for y in reversed(y_half)]
                y_right = [float(y) for y in y_half]
                return y_left + y_right
            else:
                rem = half_span % interval
                if rem < 1e-3 or abs(interval - rem) < 1e-3:
                    y_half = list(np.arange(0, half_span + 1e-3, interval))
                else:
                    y_half = [0.0]
                    curr = 0.0
                    while curr + interval < half_span - 1e-3:
                        curr += interval
                        y_half.append(round(curr, 4))
                    if abs(y_half[-1] - half_span) > 1e-3:
                        if (half_span - y_half[-1]) < 1.0 and len(y_half) > 1:
                            y_half[-1] = float(half_span)
                        else:
                            y_half.append(float(half_span))
                y_left = [-float(y) for y in reversed(y_half) if y > 0]
                y_right = [float(y) for y in y_half if y > 0]
                return y_left + [0.0] + y_right
        else:
            y_pos = []
            rem = span % interval
            if rem < 1e-3 or abs(interval - rem) < 1e-3:
                y_pos = list(np.arange(0, span + 1e-3, interval))
            else:
                edge = (rem + interval) / 2.0
                y_pos.append(0.0)
                if span > edge:
                    y_pos.append(edge)
                    curr = edge
                    while curr + interval < span - edge + 1e-3:
                        curr += interval
                        y_pos.append(curr)
                if abs(y_pos[-1] - span) > 1e-3:
                    y_pos.append(span)
            return [float(y) for y in y_pos]

    @staticmethod
    def filter_stringers_for_y(stringers_data: Optional[List[Dict[str, Any]]], y_local: float, wing_type: str = 'Right') -> List[Dict[str, Any]]:
        """指定スパン位置 y_local に有効なストリンガーのみを抽出する（全スパン＋局所ストリンガー両対応）。"""
        if not stringers_data:
            return []
        is_center = wing_type in ('Center', '中央', 'center', 'Center (中央)')
        tol = 1e-3
        filtered = []
        for idx, st in enumerate(stringers_data):
            ys_raw = st.get('y_start', None)
            ye_raw = st.get('y_end', None)
            ys = None
            ye = None
            if ys_raw not in (None, ''):
                try:
                    ys = float(ys_raw)
                except (ValueError, TypeError):
                    ys = None
            if ye_raw not in (None, ''):
                try:
                    ye = float(ye_raw)
                except (ValueError, TypeError):
                    ye = None

            if ys is not None and ye is not None:
                lo, hi = (ys, ye) if ys <= ye else (ye, ys)
                y_eval = abs(y_local) if (is_center and lo >= 0.0) else y_local
                if not (lo - tol <= y_eval <= hi + tol):
                    continue
            elif ys is not None:
                y_eval = abs(y_local) if (is_center and ys >= 0.0) else y_local
                if y_eval < ys - tol:
                    continue
            elif ye is not None:
                y_eval = abs(y_local) if (is_center and ye >= 0.0) else y_local
                if y_eval > ye + tol:
                    continue

            item = dict(st)
            if 'id' not in item or not item['id']:
                item['id'] = f"str_idx_{idx}"
            filtered.append(item)
        return filtered

    def apply_stringer_grooves(self, rib_poly, u_x_orig, u_y_orig, l_x_orig, l_y_orig, chord, spar_x, spar_y, R_mat, stringers_data, plank_start, plank_end, plank_thick, plank_zones=None, plank_stepped_act=False):
        if not stringers_data or not SHAPELY_AVAILABLE:
            return rib_poly, [], []
            
        x_all, y_all, s_all, nx, ny, n_lower = self.get_loop_curve(u_x_orig, u_y_orig, l_x_orig, l_y_orig, chord)
        arc_all = np.zeros_like(x_all)
        if len(x_all) > 1:
            arc_all[1:] = np.cumsum(np.hypot(np.diff(x_all), np.diff(y_all)))
        groove_polys = []
        groove_pts_list = []
        cap_pts_list = []
        
        min_p = min(plank_start, plank_end)
        max_p = max(plank_start, plank_end)
        
        for st in stringers_data:
            p = st['pos']
            width = st['w']
            depth = st['d']
            cap_t = max(0.0, float(st.get('cap_t', 0.0) or 0.0))
            cap_w_raw = float(st.get('cap_w', 0.0) or 0.0)
            total_depth = depth + cap_t
            dxf_pts = st.get('dxf_pts')
                
            P_orig_x = np.interp(p, s_all, x_all)
            P_orig_y = np.interp(p, s_all, y_all)
            nx_interp = np.interp(p, s_all, nx)
            ny_interp = np.interp(p, s_all, ny)
            
            norm = np.sqrt(nx_interp**2 + ny_interp**2)
            if norm == 0: norm = 1.0
            nx_interp /= norm
            ny_interp /= norm
            
            P_orig = np.array([P_orig_x, P_orig_y])
            vec_n = np.array([nx_interp, ny_interp])
            vec_t_loop = np.array([-ny_interp, nx_interp])
            
            vec_t_LE = vec_t_loop if p < 0 else -vec_t_loop

            # 実弧長に基づき LE 側端点の輪郭パラメータ s_le を求め、幅区間の内側全体でプランク厚さを評価する
            arc_te = float(np.interp(p, s_all, arc_all))
            if p > 0:
                arc_le = max(float(arc_all[0]), arc_te - width)
                s_le = float(np.interp(arc_le, arc_all, s_all))
            elif p < 0:
                arc_le = min(float(arc_all[-1]), arc_te + width)
                s_le = float(np.interp(arc_le, arc_all, s_all))
            else:
                s_le = p

            lo_s = min(p, s_le)
            hi_s = max(p, s_le)
            span_s = hi_s - lo_s
            if span_s > 1e-4:
                eps_s = min(0.05, span_s * 0.1)
                eval_samples = [lo_s + eps_s, 0.5 * (lo_s + hi_s), hi_s - eps_s]
            else:
                eval_samples = [p]

            if plank_stepped_act and plank_zones:
                local_t = max(self.get_plank_thickness_at_s(plank_zones, sv, plank_thick) for sv in eval_samples)
            else:
                is_offset = any(min_p <= sv <= max_p for sv in eval_samples)
                local_t = plank_thick if is_offset else 0.0
            
            eps_out = 5.0
            eps_TE = 1e-3
            ext_int = min(local_t * 0.5, 1.0) if local_t > 0 else 0.0
            cap_poly_pts = None
            cap_groove_pts = None
            
            if dxf_pts is not None and len(dxf_pts) >= 3:
                poly_pts = []
                stringer_poly_pts = []
                stringer_int_poly_pts = []
                P_surf = P_orig + vec_n * local_t
                for pt in dxf_pts:
                    dx, dy = pt[0], pt[1]
                    dy_body = dy + cap_t
                    mapped_st = P_surf - dx * vec_t_LE + dy_body * vec_n
                    stringer_poly_pts.append(mapped_st)
                    
                    dy_int = -ext_int if dy <= 0.001 else dy_body
                    mapped_int = P_surf - dx * vec_t_LE + dy_int * vec_n
                    stringer_int_poly_pts.append(mapped_int)
                    
                    dy_cut = -eps_out if dy <= 0.001 else dy_body
                    dx_cut = eps_TE if dx >= -0.001 else dx
                    mapped = P_surf - dx_cut * vec_t_LE + dy_cut * vec_n
                    poly_pts.append(mapped)
                if cap_t > 1e-6:
                    dxs = [pt[0] for pt in dxf_pts]
                    min_dx, max_dx = min(dxs), max(dxs)
                    dxf_w = max_dx - min_dx
                    eff_cap_w = cap_w_raw if cap_w_raw > 1e-6 else dxf_w
                    if eff_cap_w > 1e-4:
                        mid_dx = 0.5 * (min_dx + max_dx)
                        c_lo = mid_dx - 0.5 * eff_cap_w
                        c_hi = mid_dx + 0.5 * eff_cap_w
                        cap_poly_pts = [
                            P_surf - c_hi * vec_t_LE,
                            P_surf - c_hi * vec_t_LE + cap_t * vec_n,
                            P_surf - c_lo * vec_t_LE + cap_t * vec_n,
                            P_surf - c_lo * vec_t_LE,
                        ]
                        cap_groove_pts = [
                            P_surf - (c_hi + eps_TE) * vec_t_LE - eps_out * vec_n,
                            P_surf - (c_hi + eps_TE) * vec_t_LE + cap_t * vec_n,
                            P_surf - (c_lo - eps_TE) * vec_t_LE + cap_t * vec_n,
                            P_surf - (c_lo - eps_TE) * vec_t_LE - eps_out * vec_n,
                        ]
            else:
                P_surf = P_orig + vec_n * local_t
                u_t = vec_t_LE
                n_in = vec_n
                if p != 0 and abs(s_le - p) > 1e-4:
                    P_le_orig = np.array([np.interp(s_le, s_all, x_all), np.interp(s_le, s_all, y_all)])
                    n_le = np.array([np.interp(s_le, s_all, nx), np.interp(s_le, s_all, ny)])
                    n_le_norm = np.linalg.norm(n_le)
                    if n_le_norm > 0:
                        n_le = n_le / n_le_norm
                    P_surf_LE = P_le_orig + n_le * local_t
                    chord_vec = P_surf_LE - P_surf
                    chord_len = np.linalg.norm(chord_vec)
                    if chord_len > 1e-6:
                        u_t = chord_vec / chord_len
                        cand_n = np.array([-u_t[1], u_t[0]])
                        n_in = cand_n if np.dot(cand_n, vec_n) >= 0 else -cand_n

                P_TE_out = P_surf - n_in * eps_out - u_t * eps_TE
                P_TE_in  = P_surf + n_in * total_depth - u_t * eps_TE
                P_LE_in  = P_surf + n_in * total_depth + u_t * width
                P_LE_out = P_surf - n_in * eps_out + u_t * width
                poly_pts = [P_TE_out, P_TE_in, P_LE_in, P_LE_out]
                
                S_TE_out = P_surf + n_in * cap_t
                S_TE_in  = P_surf + n_in * total_depth
                S_LE_in  = P_surf + n_in * total_depth + u_t * width
                S_LE_out = P_surf + n_in * cap_t       + u_t * width
                stringer_poly_pts = [S_TE_out, S_TE_in, S_LE_in, S_LE_out]
                
                if cap_t > 1e-6:
                    eff_cap_w = cap_w_raw if cap_w_raw > 1e-6 else width
                    cap_u0 = 0.5 * (width - eff_cap_w)
                    cap_u1 = 0.5 * (width + eff_cap_w)
                    C_TE_out = P_surf                + u_t * cap_u0
                    C_TE_in  = P_surf + n_in * cap_t + u_t * cap_u0
                    C_LE_in  = P_surf + n_in * cap_t + u_t * cap_u1
                    C_LE_out = P_surf                + u_t * cap_u1
                    cap_poly_pts = [C_TE_out, C_TE_in, C_LE_in, C_LE_out]
                    cap_groove_pts = [
                        P_surf - n_in * eps_out + u_t * (cap_u0 - eps_TE),
                        P_surf + n_in * cap_t   + u_t * (cap_u0 - eps_TE),
                        P_surf + n_in * cap_t   + u_t * (cap_u1 + eps_TE),
                        P_surf - n_in * eps_out + u_t * (cap_u1 + eps_TE),
                    ]
                
                S_TE_int = P_surf - n_in * ext_int
                S_LE_int = P_surf - n_in * ext_int + u_t * width
                stringer_int_poly_pts = [S_TE_int, S_TE_in, S_LE_in, S_LE_int]
                
            rot_pts = [(pt - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y] for pt in poly_pts]
            rot_st_pts = [(pt - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y] for pt in stringer_poly_pts]
            rot_st_int_pts = [(pt - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y] for pt in stringer_int_poly_pts]
            rot_cap_pts = (
                np.array([(pt - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y] for pt in cap_poly_pts])
                if cap_poly_pts is not None else None
            )
            st['rot_int_pts'] = np.array(rot_st_int_pts)
            st['rot_cap_pts'] = rot_cap_pts
            
            try:
                gp = Polygon(rot_pts).buffer(0)
                if gp.is_valid and not gp.is_empty:
                    groove_polys.append(gp)
                    groove_pts_list.append(np.array(rot_st_pts))
                    cap_pts_list.append(rot_cap_pts)
                if cap_groove_pts is not None:
                    rot_cg = [(pt - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y] for pt in cap_groove_pts]
                    cgp = Polygon(rot_cg).buffer(0)
                    if cgp.is_valid and not cgp.is_empty:
                        groove_polys.append(cgp)
            except Exception: pass
                
        if groove_polys:
            try:
                from core.cpp_bridge import cpp_poly_difference
                cpp_rib = cpp_poly_difference(rib_poly, groove_polys)
                if cpp_rib is not None and not cpp_rib.is_empty:
                    rib_poly = cpp_rib
                else:
                    safe_union = unary_union(groove_polys).buffer(0)
                    rib_poly = rib_poly.buffer(0).difference(safe_union).buffer(0)
                if getattr(rib_poly, 'geom_type', '') == 'MultiPolygon':
                    rib_poly = max(rib_poly.geoms, key=lambda a: a.area)
            except Exception: pass
                
        return rib_poly, groove_pts_list, cap_pts_list

    def apply_rib_caps(self, rib_poly, u_x_orig, u_y_orig, l_x_orig, l_y_orig, chord, spar_x, spar_y, R_mat,
                       rc1_act, rc1_start, rc1_end, rc1_thick,
                       rc2_act, rc2_start, rc2_end, rc2_thick,
                       rc1_recess=True, rc2_recess=True):
        if not SHAPELY_AVAILABLE:
            return rib_poly, ([], []), []
            
        x_all, y_all, s_all, nx, ny, n_lower = self.get_loop_curve(u_x_orig, u_y_orig, l_x_orig, l_y_orig, chord)
        
        cap_pts1, cap_pts2 = [], []
        cutters = []
        
        caps_info = [
            (rc1_act, rc1_start, rc1_end, rc1_thick, rc1_recess),
            (rc2_act, rc2_start, rc2_end, rc2_thick, rc2_recess)
        ]

        for idx, (act, start_pct, end_pct, cap_thick, recess) in enumerate(caps_info):
            if not act or start_pct == end_pct: continue
            
            min_p = min(start_pct, end_pct)
            max_p = max(start_pct, end_pct)
            t = max(cap_thick, 0.05) if cap_thick > 0 else 0.05

            # 上下面にまたがり後縁近くまで一周するキャップ（例: -100%〜100%）は、
            # 1つの閉環ポリゴンにすると後縁で自己交差・中空穴欠落（リブ全体が黒く塗りつぶされる/削り潰される）を
            # 起こすため、前縁 s=0 で下面区間・上面区間の2つの単純開ストリップに分割して生成する。
            if min_p < 0.0 < max_p and (max_p - min_p) >= 180.0:
                sub_ranges = [(min_p, 0.0), (0.0, max_p)]
            else:
                sub_ranges = [(min_p, max_p)]

            for seg_min, seg_max in sub_ranges:
                x_surf, y_surf, nx_surf, ny_surf = self.get_slice_curve(x_all, y_all, s_all, nx, ny, seg_min, seg_max)
                if len(x_surf) < 2: continue

                if recess:
                    cap_outer = []
                    cap_inner = []
                    cutter_outer = []
                    cutter_inner = []
                    for i in range(len(x_surf)):
                        p = np.array([x_surf[i], y_surf[i]])
                        n = np.array([nx_surf[i], ny_surf[i]])
                        p_in = p + n * t

                        xi = p[0]
                        yu = float(np.interp(xi, u_x_orig, u_y_orig))
                        yl = float(np.interp(xi, l_x_orig, l_y_orig))
                        if abs(yu - yl) < 1e-4:
                            is_upper = (ny_surf[i] < 0.0)
                        else:
                            is_upper = abs(p[1] - yu) < abs(p[1] - yl)

                        # Determine active recessed cap thicknesses on upper and lower surfaces at station xi
                        s_u = +(xi / chord) * 100.0
                        s_l = -(xi / chord) * 100.0
                        t_u = 0.0
                        for (ak, sk, ek, tk, rk) in caps_info:
                            if ak and rk and min(sk, ek) <= s_u <= max(sk, ek):
                                t_u = max(t_u, max(float(tk), 0.05))
                        t_l = 0.0
                        for (ak, sk, ek, tk, rk) in caps_info:
                            if ak and rk and min(sk, ek) <= s_l <= max(sk, ek):
                                t_l = max(t_l, max(float(tk), 0.05))

                        # クランピング: 後縁端等で上下キャップ同士や反対側の翼型輪郭と交差しないよう内側の線に収める
                        if t_u > 0 and t_l > 0:
                            y_lim = (yu * t_l + yl * t_u) / (t_u + t_l)
                            if is_upper:
                                if p_in[1] < y_lim: p_in[1] = y_lim
                            else:
                                if p_in[1] > y_lim: p_in[1] = y_lim
                        elif is_upper:
                            if p_in[1] < yl: p_in[1] = yl
                        else:
                            if p_in[1] > yu: p_in[1] = yu

                        cap_outer.append(p)
                        cap_inner.append(p_in)
                        cutter_outer.append(p - n * 2.0)
                        cutter_inner.append(p_in)
                    cap_geom = cap_outer + cap_inner[::-1]
                    cutter_geom = cutter_outer + cutter_inner[::-1]
                    
                    rot_cap = [(pt - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y] for pt in cap_geom]
                    rot_cutter = [(pt - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y] for pt in cutter_geom]
                    try:
                        c_poly = Polygon(rot_cutter).buffer(0)
                        if c_poly.is_valid and not c_poly.is_empty:
                            cutters.append(c_poly)
                    except Exception:
                        pass
                else:
                    in_bound, cap_surf = [], []
                    for i in range(len(x_surf)):
                        p = np.array([x_surf[i], y_surf[i]])
                        n = np.array([nx_surf[i], ny_surf[i]])
                        in_bound.append(p - n * 0.1)
                        cap_surf.append(p - n * (0.1 + t))
                    cap_geom = cap_surf + in_bound[::-1]
                    rot_cap = [(pt - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y] for pt in cap_geom]
                
                try:
                    cap_poly = Polygon(rot_cap).buffer(0)
                    if not cap_poly.is_empty:
                        if getattr(cap_poly, 'geom_type', '') == 'MultiPolygon': 
                            for cp in cap_poly.geoms:
                                if cp.area > 1e-4:
                                    if idx == 0: cap_pts1.append(np.array(cp.exterior.coords))
                                    else: cap_pts2.append(np.array(cp.exterior.coords))
                        else:
                            if cap_poly.area > 1e-4:
                                if idx == 0: cap_pts1.append(np.array(cap_poly.exterior.coords))
                                else: cap_pts2.append(np.array(cap_poly.exterior.coords))
                except Exception: pass
            
        if cutters and rib_poly is not None:
            try:
                cur_rib = rib_poly.buffer(0)
                orig_area = cur_rib.area
                used_cpp_rc = False
                try:
                    from core.cpp_bridge import cpp_poly_difference
                    cpp_rc = cpp_poly_difference(cur_rib, cutters)
                    if cpp_rc is not None and not cpp_rc.is_empty:
                        if getattr(cpp_rc, 'geom_type', '') == 'MultiPolygon':
                            cpp_rc = max(cpp_rc.geoms, key=lambda a: a.area)
                        if getattr(cpp_rc, 'geom_type', '') == 'Polygon' and cpp_rc.area > max(orig_area * 0.01, 1e-3):
                            cur_rib = cpp_rc
                            used_cpp_rc = True
                except Exception:
                    pass
                if not used_cpp_rc:
                    for c_poly in cutters:
                        next_rib = cur_rib.difference(c_poly).buffer(0)
                        if getattr(next_rib, 'geom_type', '') == 'MultiPolygon':
                            next_rib = max(next_rib.geoms, key=lambda a: a.area)
                        if not next_rib.is_empty and next_rib.area > 1e-3:
                            cur_rib = next_rib
                rib_poly = cur_rib
            except Exception: pass

        return rib_poly, (cap_pts1, cap_pts2), cutters

    def apply_te_balsa(self, rib_poly, u_x_orig, u_y_orig, l_x_orig, l_y_orig, chord, spar_x, spar_y, R_mat,
                       te_balsa_act, te_balsa_start, te_balsa_end, te_cut):
        if not SHAPELY_AVAILABLE or not te_balsa_act:
            return rib_poly, []

        s1 = float(te_balsa_start)
        s2 = float(te_balsa_end)
        if s1 == s2:
            return rib_poly, []

        # Determine TE cut points
        if te_cut > 0:
            u_pts_rev = np.column_stack((u_x_orig[::-1], u_y_orig[::-1]))
            dist_u = np.zeros(len(u_pts_rev))
            dist_u[1:] = np.cumsum(np.linalg.norm(np.diff(u_pts_rev, axis=0), axis=1))

            l_pts_rev = np.column_stack((l_x_orig[::-1], l_y_orig[::-1]))
            dist_l = np.zeros(len(l_pts_rev))
            dist_l[1:] = np.cumsum(np.linalg.norm(np.diff(l_pts_rev, axis=0), axis=1))

            p_cut_u = np.array([float(np.interp(te_cut, dist_u, u_pts_rev[:, 0])),
                                float(np.interp(te_cut, dist_u, u_pts_rev[:, 1]))])
            p_cut_l = np.array([float(np.interp(te_cut, dist_l, l_pts_rev[:, 0])),
                                float(np.interp(te_cut, dist_l, l_pts_rev[:, 1]))])
        else:
            p_cut_u = np.array([float(u_x_orig[-1]), float(u_y_orig[-1])])
            p_cut_l = np.array([float(l_x_orig[-1]), float(l_y_orig[-1])])

        # Determine lower and upper surface targets
        if s1 <= 0 and s2 >= 0:
            pct_low = abs(s1)
            pct_up = abs(s2)
        elif s2 <= 0 and s1 >= 0:
            pct_low = abs(s2)
            pct_up = abs(s1)
        else:
            pct_low = abs(s1)
            pct_up = abs(s2)

        x_up_target = min(p_cut_u[0], (pct_up / 100.0) * chord)
        y_up = float(np.interp(x_up_target, u_x_orig, u_y_orig))
        p_up = np.array([x_up_target, y_up])

        x_low_target = min(p_cut_l[0], (pct_low / 100.0) * chord)
        y_low = float(np.interp(x_low_target, l_x_orig, l_y_orig))
        p_low = np.array([x_low_target, y_low])

        u_mid = [[float(u_x_orig[i]), float(u_y_orig[i])] for i in range(len(u_x_orig))
                 if x_up_target < u_x_orig[i] < p_cut_u[0]]
        l_mid = [[float(l_x_orig[i]), float(l_y_orig[i])] for i in range(len(l_x_orig) - 1, -1, -1)
                 if x_low_target < l_x_orig[i] < p_cut_l[0]]

        balsa_pts = [p_up]
        balsa_pts.extend(u_mid)
        balsa_pts.append(p_cut_u)
        if te_cut > 0 or np.linalg.norm(p_cut_u - p_cut_l) > 1e-4:
            balsa_pts.append(p_cut_l)
        balsa_pts.extend(l_mid)
        balsa_pts.append(p_low)
        balsa_pts.append(p_up) # Ensure closed loop for preview and polyline

        balsa_pts = np.array(balsa_pts)
        rot_balsa = (balsa_pts - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y]

        try:
            poly = Polygon(rot_balsa).buffer(0)
            if poly.is_empty or poly.area < 1e-3:
                return rib_poly, []
        except Exception:
            return rib_poly, []

        return rib_poly, rot_balsa

    def apply_te_caps(self, rib_poly, u_x_orig, u_y_orig, l_x_orig, l_y_orig, te_cut, cap_thick, spar_x, spar_y, R_mat,
                      uf_act, uf_w, ur_act, ur_w, lf_act, lf_w, lr_act, lr_w,
                      te_overlap=10.0, chord=1000.0,
                      rc1_act=False, rc1_start=0.0, rc1_end=0.0, rc1_thick=0.0, rc1_recess=False,
                      rc2_act=False, rc2_start=0.0, rc2_end=0.0, rc2_thick=0.0, rc2_recess=False):
        if not SHAPELY_AVAILABLE or te_cut <= 0:
            return rib_poly, [], []
            
        u_pts_rev = np.column_stack((u_x_orig[::-1], u_y_orig[::-1]))
        dist_u = np.zeros(len(u_pts_rev))
        dist_u[1:] = np.cumsum(np.linalg.norm(np.diff(u_pts_rev, axis=0), axis=1))
        
        l_pts_rev = np.column_stack((l_x_orig[::-1], l_y_orig[::-1]))
        dist_l = np.zeros(len(l_pts_rev))
        dist_l[1:] = np.cumsum(np.linalg.norm(np.diff(l_pts_rev, axis=0), axis=1))

        groove_polys = []
        cap_pts_list = []
        
        # 後縁材の前縁側位置（te_cut + te_overlap）
        te_front_edge = te_cut + float(te_overlap)
        t = max(cap_thick, 0.1) if cap_thick > 0 else 0.1
        
        def build_cap(pts_rev, dist_arr, is_upper):
            f_act = uf_act if is_upper else lf_act
            f_w = uf_w if is_upper else lf_w
            r_act = ur_act if is_upper else lr_act
            r_w = ur_w if is_upper else lr_w
            
            zones = []
            if f_act and f_w > 0:
                zones.append((te_front_edge, max(0.0, te_front_edge - f_w), True))
            if r_act and r_w > 0:
                zones.append((r_w, 0.0, False))
            
            for start_d, end_d, is_front in zones:
                if start_d <= 0 or start_d <= end_d: continue
                
                p_start = np.array([np.interp(start_d, dist_arr, pts_rev[:, 0]), np.interp(start_d, dist_arr, pts_rev[:, 1])])
                p_end = np.array([np.interp(end_d, dist_arr, pts_rev[:, 0]), np.interp(end_d, dist_arr, pts_rev[:, 1])])
                
                mask = (dist_arr < start_d) & (dist_arr > end_d)
                inner_pts = pts_rev[mask][::-1]
                
                surf_pts = [p_start]
                if len(inner_pts) > 0: surf_pts.extend(inner_pts)
                surf_pts.append(p_end)
                surf_pts = self.resample_curve(np.array(surf_pts), 20)
                
                n_pts = len(surf_pts)
                in_bound, out_bound, cap_surf = [], [], []
                eps_out = 5.0
                
                # 弧長に沿った比率（前縁側: 1.0, 後縁先端: 0.0）
                cum_d = np.zeros(n_pts)
                cum_d[1:] = np.cumsum(np.linalg.norm(np.diff(surf_pts, axis=0), axis=1))
                tot_d = cum_d[-1]
                t_ratio = 1.0 - (cum_d / tot_d) if tot_d > 1e-6 else np.linspace(1.0, 0.0, n_pts)

                for i in range(n_pts):
                    p = surf_pts[i]
                    if i < n_pts - 1: v = surf_pts[i+1] - p
                    else: v = p - surf_pts[i-1]
                    
                    n = np.array([-v[1], v[0]])
                    n = n / np.linalg.norm(n) if np.linalg.norm(n) > 0 else np.array([0, 1])
                    
                    if is_upper: n = -n if n[1] < 0 else n
                    else: n = -n if n[1] > 0 else n
                        
                    s_pct = (p[0] / chord) * 100.0 if is_upper else -(p[0] / chord) * 100.0
                    rc_offset = 0.0
                    for (rc_act_i, rc_s, rc_e, rc_th, rc_rec) in [
                        (rc1_act, rc1_start, rc1_end, rc1_thick, rc1_recess),
                        (rc2_act, rc2_start, rc2_end, rc2_thick, rc2_recess)
                    ]:
                        if rc_act_i and rc_rec:
                            if min(rc_s, rc_e) <= s_pct <= max(rc_s, rc_e):
                                rc_offset = max(rc_offset, max(float(rc_th), 0.05))

                    if is_front and cap_thick > 0:
                        p_in = p - n * (rc_offset + cap_thick)
                        xi = p[0]
                        yu = float(np.interp(xi, u_x_orig, u_y_orig))
                        yl = float(np.interp(xi, l_x_orig, l_y_orig))
                        if is_upper and p_in[1] < yl:
                            p_in[1] = yl
                        elif not is_upper and p_in[1] > yu:
                            p_in[1] = yu

                        in_bound.append(p_in)
                        cap_surf.append(p - n * rc_offset)
                        out_bound.append(p + n * eps_out)
                    elif not is_front and cap_thick > 0:
                        # 後縁後ろキャップ: 前縁側は cap_thick 彫り込み、後縁端では 0 となるテーパー彫り込み
                        local_cut = cap_thick * float(t_ratio[i])
                        p_in = p - n * (rc_offset + local_cut)
                        xi = p[0]
                        yu = float(np.interp(xi, u_x_orig, u_y_orig))
                        yl = float(np.interp(xi, l_x_orig, l_y_orig))
                        ymid = 0.5 * (yu + yl)
                        if is_upper:
                            if p_in[1] < yl: p_in[1] = yl
                            if ur_act and lr_act and p_in[1] < ymid: p_in[1] = ymid
                        else:
                            if p_in[1] > yu: p_in[1] = yu
                            if ur_act and lr_act and p_in[1] > ymid: p_in[1] = ymid

                        in_bound.append(p_in)
                        cap_surf.append(p - n * rc_offset)
                        out_bound.append(p + n * eps_out)
                    else:
                        # 後縁側または厚さ0の場合は表面から0.1mm外側に厚みを持たせて浮かせる
                        in_bound.append(p + n * 0.1)
                        cap_surf.append(p + n * (0.1 + t))
                        out_bound.append(p + n * eps_out)
                
                rot_pts = [(pt - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y] for pt in in_bound + out_bound[::-1]]
                cap_geom = cap_surf + in_bound[::-1]
                rot_cap = [(pt - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y] for pt in cap_geom]
                
                try:
                    gp = Polygon(rot_pts).buffer(0)
                    if gp.is_valid and not gp.is_empty:
                        if cap_thick > 0: groove_polys.append(gp)
                        cap_pts_list.append(np.array(rot_cap))
                except Exception: pass
                
        build_cap(u_pts_rev, dist_u, True); build_cap(l_pts_rev, dist_l, False)
        if groove_polys:
            try:
                rib_poly = rib_poly.buffer(0).difference(unary_union(groove_polys).buffer(0)).buffer(0)
                if getattr(rib_poly, 'geom_type', '') == 'MultiPolygon':
                    rib_poly = max(rib_poly.geoms, key=lambda a: a.area)
            except Exception: pass
            if getattr(rib_poly, 'geom_type', '') == 'MultiPolygon': rib_poly = max(rib_poly.geoms, key=lambda a: a.area)
        return rib_poly, cap_pts_list, groove_polys

    def find_intersection(self, x_start, y_start, slope, curve_x, curve_y, x_dir):
        x_end = np.min(curve_x) if x_dir == -1 else np.max(curve_x)
        eps = -0.1 if x_dir == -1 else 0.1
        if (x_dir == -1 and x_start + eps < x_end) or (x_dir == 1 and x_start + eps > x_end):
            return x_end, y_start + slope * (x_end - x_start)
            
        x_ray = np.linspace(x_start + eps, x_end, 500)
        y_ray = y_start + slope * (x_ray - x_start)
        diff = y_ray - np.interp(x_ray, curve_x, curve_y)
        
        signs = np.sign(diff)
        sign_changes = np.where(np.diff(signs) != 0)[0]
        
        if len(sign_changes) > 0:
            idx = sign_changes[0]
            x1, x2 = x_ray[idx], x_ray[idx+1]
            y1, y2 = diff[idx], diff[idx+1]
            x_int = x1 - y1 * (x2 - x1) / (y2 - y1) if y2 != y1 else x1
            return x_int, y_start + slope * (x_int - x_start)
        return x_end, y_start + slope * (x_end - x_start)

    def get_start_x(self, center_x, center_y, R_h_prot, R_v_prot, angle_deg, x_dir, start_upper, u_x, u_y, l_x, l_y, x_bound):
        x_curr = center_x
        to_upper = not start_upper
        if x_dir == 1:
            m = np.tan(np.radians(angle_deg)) if to_upper else -np.tan(np.radians(angle_deg))
        else:
            m = -np.tan(np.radians(angle_deg)) if to_upper else np.tan(np.radians(angle_deg))
        
        step = 0.5 * x_dir
        R_eff = np.sqrt((R_h_prot**2) * (m**2) + R_v_prot**2) / np.sqrt(m**2 + 1)
        while (x_dir == 1 and x_curr < x_bound) or (x_dir == -1 and x_curr > x_bound):
            y_curr = np.interp(x_curr, u_x, u_y) if start_upper else np.interp(x_curr, l_x, l_y)
            dist = abs(m * center_x - center_y - m * x_curr + y_curr) / np.sqrt(m**2 + 1)
            x_at_cy = x_curr + (center_y - y_curr) / m if m != 0 else x_curr
            
            if dist >= R_eff:
                if x_dir == 1 and x_at_cy >= center_x + R_h_prot: return x_curr
                if x_dir == -1 and x_at_cy <= center_x - R_h_prot: return x_curr
            x_curr += step
        return x_curr

    def generate_zigzag_raw(self, x_start, n_segments, x_dir, angle_deg, start_upper, u_x, u_y, l_x, l_y, x_bound):
        lines = []
        if n_segments <= 0: return lines
        cx = x_start
        cy = np.interp(cx, u_x, u_y) if start_upper else np.interp(cx, l_x, l_y)
        to_upper = not start_upper
        
        for _ in range(n_segments):
            if x_dir == 1:
                slope = np.tan(np.radians(angle_deg)) if to_upper else -np.tan(np.radians(angle_deg))
            else:
                slope = -np.tan(np.radians(angle_deg)) if to_upper else np.tan(np.radians(angle_deg))
                
            curve_x, curve_y = (u_x, u_y) if to_upper else (l_x, l_y)
            nx, ny = self.find_intersection(cx, cy, slope, curve_x, curve_y, x_dir)
            
            if abs(nx - cx) < 1.0 or (x_dir == 1 and nx > x_bound - 1.0) or (x_dir == -1 and nx < x_bound + 1.0):
                lines.append([(cx, cy), (nx, ny)])
                break
                
            lines.append([(cx, cy), (nx, ny)])
            cx, cy = nx, ny
            to_upper = not to_upper
        return lines

    def cut_polygon_by_line(self, poly, p1, p2, keep_side):
        try:
            poly = poly.buffer(0)
            if poly.is_empty: return poly
            p1, p2 = np.array(p1), np.array(p2)
            vec = p2 - p1
            length = np.linalg.norm(vec)
            if length == 0: return poly
            vec = vec / length
            
            extended_line = LineString([p1 - vec * 100000, p2 + vec * 100000])
            result = split(poly, extended_line)
        except Exception:
            return poly 

        geoms = list(result.geoms) if hasattr(result, 'geoms') else []
        if len(geoms) <= 1: return poly
            
        best_poly, best_val = None, -float('inf') if keep_side == 'right' else float('inf')
        for g in geoms:
            if getattr(g, 'geom_type', '') == 'Polygon':
                if (keep_side == 'right' and g.centroid.x > best_val) or (keep_side == 'left' and g.centroid.x < best_val):
                    best_val, best_poly = g.centroid.x, g
        return best_poly if best_poly else poly

    def process_blocks_sharp(self, blocks_f, blocks_r, R_mat, spar_x, spar_y, inner_poly, beam_width):
        sharp_polys = []
        if not inner_poly: return sharp_polys
        try: inner_poly = inner_poly.buffer(0)
        except Exception: return sharp_polys
        
        def process_side(blocks, is_rear):
            for b in blocks:
                if len(b) > 1:
                    rb = [( (np.array(l[0])-[spar_x, spar_y]).dot(R_mat.T)+[spar_x, spar_y], 
                            (np.array(l[1])-[spar_x, spar_y]).dot(R_mat.T)+[spar_x, spar_y] ) for l in b]
                    
                    c1, c2 = ('right', 'left') if is_rear else ('left', 'right')
                    canvas = self.cut_polygon_by_line(inner_poly, rb[0][0], rb[0][1], c1)
                    canvas = self.cut_polygon_by_line(canvas, rb[-1][0], rb[-1][1], c2)
                    
                    webs = []
                    for l in rb[1:-1]:
                        p1, p2 = np.array(l[0]), np.array(l[1])
                        vec = p2 - p1
                        if np.linalg.norm(vec) > 0:
                            vec = vec / np.linalg.norm(vec)
                            w_line = LineString([p1 - vec * 10000, p2 + vec * 10000])
                            try: webs.append(w_line.buffer(beam_width / 2.0).buffer(0))
                            except Exception: pass
                            
                    if webs: 
                        try:
                            safe_webs = unary_union(webs).buffer(0)
                            canvas = canvas.buffer(0).difference(safe_webs).buffer(0)
                        except Exception: pass
                    
                    polys = [p for p in ([canvas] if getattr(canvas, 'geom_type', '') == 'Polygon' else list(getattr(canvas, 'geoms', [])))
                             if getattr(p, 'geom_type', '') == 'Polygon' and p.area > 5.0]
                    polys.sort(key=lambda p: abs(p.centroid.x - spar_x))
                    for idx, p in enumerate(polys):
                        sharp_polys.append((p, is_rear, idx))

        process_side(blocks_f, is_rear=False)
        process_side(blocks_r, is_rear=True)
        return sharp_polys

    def interpolate_leading_edge(self, u_x, u_y, l_x, l_y, chord, rng_pct, divisions):
        import scipy.interpolate
        
        x_thresh = (rng_pct / 100.0) * chord
        
        u_mask = u_x <= x_thresh
        l_mask = l_x <= x_thresh
        
        l_x_sub = l_x[l_mask][::-1]
        l_y_sub = l_y[l_mask][::-1]
        
        u_x_sub = u_x[u_mask][1:]
        u_y_sub = u_y[u_mask][1:]
        
        x_sub = np.concatenate((l_x_sub, u_x_sub))
        y_sub = np.concatenate((l_y_sub, u_y_sub))
        
        if len(x_sub) < 4:
            return u_x, u_y, l_x, l_y
            
        dx = np.diff(x_sub)
        dy = np.diff(y_sub)
        dist = np.sqrt(dx**2 + dy**2)
        t = np.concatenate(([0], np.cumsum(dist)))
        if t[-1] == 0: return u_x, u_y, l_x, l_y
        t /= t[-1]
        
        spline_x = scipy.interpolate.CubicSpline(t, x_sub)
        spline_y = scipy.interpolate.CubicSpline(t, y_sub)
        
        t_new = np.linspace(0, 1, int(divisions))
        x_new = spline_x(t_new)
        y_new = spline_y(t_new)
        
        le_idx = np.argmin(x_new)
        
        new_l_x = x_new[:le_idx+1][::-1]
        new_l_y = y_new[:le_idx+1][::-1]
        
        new_u_x = x_new[le_idx:]
        new_u_y = y_new[le_idx:]
        
        final_u_x = np.concatenate((new_u_x, u_x[~u_mask]))
        final_u_y = np.concatenate((new_u_y, u_y[~u_mask]))
        
        final_l_x = np.concatenate((new_l_x, l_x[~l_mask]))
        final_l_y = np.concatenate((new_l_y, l_y[~l_mask]))
        
        return final_u_x, final_u_y, final_l_x, final_l_y

    @staticmethod
    def _build_slanted_circle_slot_poly(C1: np.ndarray, C2: np.ndarray, radius: float, thickness: float):
        """斜め円柱が厚み区間を通過する際の長穴カプセルポリゴンを生成する。"""
        L_C = float(np.linalg.norm(C2 - C1))
        if L_C < 1e-5:
            return Point(C1).buffer(radius).buffer(0)
        u_c = (C2 - C1) / L_C
        if thickness <= 1e-5:
            S = 0.0
        else:
            S = radius * (np.sqrt(L_C**2 + thickness**2) / thickness - 1.0)
        E1 = C1 - u_c * S
        E2 = C2 + u_c * S
        return LineString([E1, E2]).buffer(radius).buffer(0)

    def generate_single_rib(self, p: RibParameters) -> RibGenerationResult:
        file1 = p.file1
        file2 = p.file2
        blend_ratio = p.blend_ratio
        chord = p.chord
        spar_pct = p.spar_pct
        washout_deg = p.washout_deg
        spar_hole_dia = p.spar_hole_dia
        spar_hole_dv = p.spar_hole_dv
        rear_dx = p.rear_dx
        rear_dy = p.rear_dy
        rear_dia = p.rear_dia
        front_dx = p.front_dx
        front_dy = p.front_dy
        front_dia = p.front_dia
        front2_dx = float(getattr(p, 'front2_dx', 0.0) or 0.0)
        front2_dy = float(getattr(p, 'front2_dy', 0.0) or 0.0)
        front2_dia = float(getattr(p, 'front2_dia', -1.0) if getattr(p, 'front2_dia', None) is not None else -1.0)
        truss_angle = p.truss_angle
        truss_front_n = p.truss_front_n
        truss_rear_n = p.truss_rear_n
        truss_scale_front_list = p.truss_scale_front_list
        truss_scale_rear_list = p.truss_scale_rear_list
        beam_width = p.beam_width
        margin_spar = p.margin_spar
        margin_bolt = p.margin_bolt
        margin_outer = p.margin_outer
        truss_fillet = p.truss_fillet
        min_hole_dia = p.min_hole_dia
        xb_t_list = p.xb_t_list
        x_dia = p.x_dia
        plank_start = p.plank_start
        plank_end = p.plank_end
        plank_part_start = p.plank_part_start
        plank_part_end = p.plank_part_end
        plank_thick = p.plank_thick
        stringers_data = p.stringers_data
        te_cut = p.te_cut
        te_overlap = getattr(p, 'te_overlap', 10.0)
        apply_safe_margin = p.apply_safe_margin
        te_cap_uf_act = p.te_cap_uf_act
        te_cap_uf_w = p.te_cap_uf_w
        te_cap_ur_act = p.te_cap_ur_act
        te_cap_ur_w = p.te_cap_ur_w
        te_cap_lf_act = p.te_cap_lf_act
        te_cap_lf_w = p.te_cap_lf_w
        te_cap_lr_act = p.te_cap_lr_act
        te_cap_lr_w = p.te_cap_lr_w
        te_cap_thick = p.te_cap_thick
        rc1_act = p.rc1_act
        rc1_start = p.rc1_start
        rc1_end = p.rc1_end
        rc1_thick = p.rc1_thick
        rc2_act = p.rc2_act
        rc2_start = p.rc2_start
        rc2_end = p.rc2_end
        rc2_thick = p.rc2_thick
        te_balsa_act = p.te_balsa_act
        te_balsa_start = p.te_balsa_start
        te_balsa_end = p.te_balsa_end
        te_balsa_thick = p.te_balsa_thick
        main_spar_balsa_act = getattr(p, 'main_spar_balsa_act', False)
        main_spar_balsa_od = float(getattr(p, 'main_spar_balsa_od', 0.0) or 0.0)
        rear_spar_balsa_act = getattr(p, 'rear_spar_balsa_act', False)
        rear_spar_balsa_od = float(getattr(p, 'rear_spar_balsa_od', 0.0) or 0.0)
        is_carbon = p.is_carbon
        cr_start = getattr(p, 'cr_start', 0.0)
        cr_end = getattr(p, 'cr_end', 100.0)
        bolt1_dx = p.bolt1_dx
        bolt1_dy = p.bolt1_dy
        bolt1_dia = p.bolt1_dia
        bolt2_dx = p.bolt2_dx
        bolt2_dy = p.bolt2_dy
        bolt2_dia = p.bolt2_dia
        diag_params_list = p.diag_params_list
        fast_mode = p.fast_mode
        tabs_active = p.tabs_active
        truss_tab_width = p.truss_tab_width
        
        tab_centers = []
        warnings_list = []
        plank_zones_raw = getattr(p, 'plank_zones', None)
        if plank_zones_raw:
            warnings_list.extend(self.check_plank_zone_warnings(plank_zones_raw))
        pts1 = self.load_dat(file1)
        pts2 = self.load_dat(file2)

        n_pts = 300
        blended = self.resample_airfoil(pts1, n_pts) * (1.0 - blend_ratio) + self.resample_airfoil(pts2, n_pts) * blend_ratio
        scaled = blended * chord

        le_idx = np.argmin(scaled[:, 0])
        u_x_orig, u_y_orig = scaled[:le_idx+1, 0][::-1], scaled[:le_idx+1, 1][::-1]
        l_x_orig, l_y_orig = scaled[le_idx:, 0], scaled[le_idx:, 1]
        
        if p.le_interp_active:
            u_x_orig, u_y_orig, l_x_orig, l_y_orig = self.interpolate_leading_edge(
                u_x_orig, u_y_orig, l_x_orig, l_y_orig, chord, p.le_interp_range, p.le_interp_divisions
            )
        
        spar_x = chord * (spar_pct / 100.0)
        spar_y = (np.interp(spar_x, u_x_orig, u_y_orig) + np.interp(spar_x, l_x_orig, l_y_orig)) / 2.0

        # 正の迎角 (washout_deg) で前縁が上がる (頭上げ) 幾何回転
        w_theta = np.radians(-washout_deg)
        R_mat = np.array([[np.cos(w_theta), -np.sin(w_theta)], [np.sin(w_theta), np.cos(w_theta)]])
        
        scaled_orig = np.vstack((
            np.column_stack((u_x_orig[::-1], u_y_orig[::-1])),
            np.column_stack((l_x_orig[1:], l_y_orig[1:]))
        ))
        final_rib_orig = (scaled_orig - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y]
        chord_line_unrot = np.array([[0.0, 0.0], [float(chord), 0.0]], dtype=float)
        chord_line_rot = (chord_line_unrot - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y]

        u_x_mod, u_y_mod, l_x_mod, l_y_mod, plank_poly_unrot, sheet_poly_unrot = self.apply_plank_offset(
            u_x_orig, u_y_orig, l_x_orig, l_y_orig,
            plank_start, plank_end, plank_part_start, plank_part_end, plank_thick, chord,
            plank_zones=getattr(p, 'plank_zones', None),
            plank_stepped_act=getattr(p, 'plank_stepped_act', False)
        )
        
        scaled_mod = np.vstack((
            np.column_stack((u_x_mod[::-1], u_y_mod[::-1])),
            np.column_stack((l_x_mod[1:], l_y_mod[1:]))
        ))
        final_rib_mod = (scaled_mod - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y]

        plank_poly_rot = []
        if len(plank_poly_unrot) > 0:
            plank_poly_rot = (plank_poly_unrot - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y]

        sheet_poly_rot = []
        if len(sheet_poly_unrot) > 0:
            if isinstance(sheet_poly_unrot, list) and len(sheet_poly_unrot) > 0 and isinstance(sheet_poly_unrot[0], (list, np.ndarray)) and len(np.shape(sheet_poly_unrot[0])) == 2:
                sheet_poly_rot = [(np.array(sp) - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y] for sp in sheet_poly_unrot]
            else:
                sheet_poly_rot = (np.array(sheet_poly_unrot) - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y]

        P_u_rot, P_l_rot = None, None
        P_u_rot_te, P_l_rot_te = None, None
        if te_cut > 0:
            u_pts_rev = np.column_stack((u_x_orig[::-1], u_y_orig[::-1]))
            dist_u = np.zeros(len(u_pts_rev))
            dist_u[1:] = np.cumsum(np.linalg.norm(np.diff(u_pts_rev, axis=0), axis=1))
            
            l_pts_rev = np.column_stack((l_x_orig[::-1], l_y_orig[::-1]))
            dist_l = np.zeros(len(l_pts_rev))
            dist_l[1:] = np.cumsum(np.linalg.norm(np.diff(l_pts_rev, axis=0), axis=1))
            
            cut_u_x = np.interp(te_cut, dist_u, u_pts_rev[:, 0])
            cut_u_y = np.interp(te_cut, dist_u, u_pts_rev[:, 1])
            cut_l_x = np.interp(te_cut, dist_l, l_pts_rev[:, 0])
            cut_l_y = np.interp(te_cut, dist_l, l_pts_rev[:, 1])
            
            P_u_rot = (np.array([cut_u_x, cut_u_y]) - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y]
            P_l_rot = (np.array([cut_l_x, cut_l_y]) - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y]

            te_cut_overlap = te_cut + te_overlap
            cut_u_x_te = np.interp(te_cut_overlap, dist_u, u_pts_rev[:, 0])
            cut_u_y_te = np.interp(te_cut_overlap, dist_u, u_pts_rev[:, 1])
            cut_l_x_te = np.interp(te_cut_overlap, dist_l, l_pts_rev[:, 0])
            cut_l_y_te = np.interp(te_cut_overlap, dist_l, l_pts_rev[:, 1])

            P_u_rot_te = (np.array([cut_u_x_te, cut_u_y_te]) - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y]
            P_l_rot_te = (np.array([cut_l_x_te, cut_l_y_te]) - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y]

        # スパー・ボルト穴は取り付け迎角 (spar_rot_deg = base_aoa) のみで回転し、ねじり下げ (washout) では回転しない
        spar_rot = p.spar_rot_deg if p.spar_rot_deg is not None else washout_deg
        s_theta = np.radians(-spar_rot)
        R_spar = np.array([[np.cos(s_theta), -np.sin(s_theta)], [np.sin(s_theta), np.cos(s_theta)]])

        c_m = np.array([spar_x, spar_y])
        c_b1 = np.array([bolt1_dx, bolt1_dy]).dot(R_spar.T) + c_m
        c_b2 = np.array([bolt2_dx, bolt2_dy]).dot(R_spar.T) + c_m
        c_f = np.array([front_dx, front_dy]).dot(R_spar.T) + c_m
        c_f2 = np.array([front2_dx, front2_dy]).dot(R_spar.T) + c_m
        c_r = np.array([rear_dx, rear_dy]).dot(R_spar.T) + c_m

        stringer_pts_list = []
        stringer_cap_pts_list = []
        te_cap_pts_list = []
        rc_cap_pts_list = []
        te_balsa_pts = None

        if SHAPELY_AVAILABLE:
            try: final_rib_mod_poly = Polygon(final_rib_mod).buffer(0)
            except: final_rib_mod_poly = None
            
            for st in stringers_data:
                st['dxf_pts'] = self.load_dxf_profile(st['dxf_path']) if st['use_dxf'] else None
                
            if final_rib_mod_poly:
                final_rib_mod_poly, stringer_pts_list, stringer_cap_pts_list = self.apply_stringer_grooves(
                    final_rib_mod_poly, u_x_orig, u_y_orig, l_x_orig, l_y_orig, 
                    chord, spar_x, spar_y, R_mat, stringers_data,
                    plank_start, plank_end, plank_thick,
                    plank_zones=getattr(p, 'plank_zones', None),
                    plank_stepped_act=getattr(p, 'plank_stepped_act', False)
                )

            # Integrate stringers into plank polygon if requested
            if len(plank_poly_rot) > 0 and len(stringer_pts_list) > 0:
                try:
                    plank_sh = Polygon(plank_poly_rot).buffer(0)
                    for st, st_pts in zip(stringers_data, stringer_pts_list):
                        if st.get('plank_int', False):
                            int_pts = st.get('rot_int_pts')
                            pts_to_use = int_pts if (int_pts is not None and len(int_pts) >= 3) else st_pts
                            if len(pts_to_use) >= 3:
                                st_sh = Polygon(pts_to_use).buffer(0)
                                if plank_sh.intersects(st_sh):
                                    un = plank_sh.union(st_sh).buffer(0)
                                elif plank_sh.buffer(0.05).intersects(st_sh):
                                    st_exp = st_sh.buffer(0.05, join_style='mitre')
                                    un = plank_sh.union(st_exp).buffer(0)
                                else:
                                    un = None
                                
                                if un is not None and not un.is_empty:
                                    if getattr(un, 'geom_type', '') == 'MultiPolygon':
                                        un = max(un.geoms, key=lambda a: a.area)
                                    if getattr(un, 'geom_type', '') == 'Polygon':
                                        un = un.simplify(1e-4, preserve_topology=True)
                                        plank_sh = Polygon(un.exterior)
                    if getattr(plank_sh, 'geom_type', '') == 'Polygon' and not plank_sh.is_empty:
                        coords = np.array(plank_sh.exterior.coords)
                        if len(coords) >= 2:
                            filt = [coords[0]]
                            for pt in coords[1:]:
                                if np.linalg.norm(pt - filt[-1]) > 1e-4:
                                    filt.append(pt)
                            if len(filt) > 1 and np.linalg.norm(filt[-1] - filt[0]) > 1e-4:
                                filt.append(filt[0])
                            coords = np.array(filt)
                        plank_poly_rot = coords
                except Exception:
                    pass
            
            rc_cutters = []
            if final_rib_mod_poly and (rc1_act or rc2_act):
                rc1_recess = getattr(p, 'rc1_recess', True)
                rc2_recess = getattr(p, 'rc2_recess', True)
                final_rib_mod_poly, rc_cap_pts_tuple, rc_cutters = self.apply_rib_caps(
                    final_rib_mod_poly, u_x_orig, u_y_orig, l_x_orig, l_y_orig,
                    chord, spar_x, spar_y, R_mat,
                    rc1_act, rc1_start, rc1_end, rc1_thick,
                    rc2_act, rc2_start, rc2_end, rc2_thick,
                    rc1_recess=rc1_recess, rc2_recess=rc2_recess
                )
                rc_cap_pts_list = rc_cap_pts_tuple
            else:
                rc_cap_pts_list = ([], [])

            te_groove_polys = []
            if final_rib_mod_poly and (te_cap_uf_act or te_cap_ur_act or te_cap_lf_act or te_cap_lr_act):
                final_rib_mod_poly, te_cap_pts_list, te_groove_polys = self.apply_te_caps(
                    final_rib_mod_poly, u_x_orig, u_y_orig, l_x_orig, l_y_orig,
                    te_cut, te_cap_thick, spar_x, spar_y, R_mat,
                    te_cap_uf_act, te_cap_uf_w, te_cap_ur_act, te_cap_ur_w,
                    te_cap_lf_act, te_cap_lf_w, te_cap_lr_act, te_cap_lr_w,
                    te_overlap=te_overlap, chord=chord,
                    rc1_act=rc1_act, rc1_start=rc1_start, rc1_end=rc1_end, rc1_thick=rc1_thick,
                    rc1_recess=getattr(p, 'rc1_recess', True),
                    rc2_act=rc2_act, rc2_start=rc2_start, rc2_end=rc2_end, rc2_thick=rc2_thick,
                    rc2_recess=getattr(p, 'rc2_recess', True)
                )

            if final_rib_mod_poly and te_balsa_act and not is_carbon:
                _, te_balsa_pts = self.apply_te_balsa(
                    final_rib_mod_poly, u_x_orig, u_y_orig, l_x_orig, l_y_orig,
                    chord, spar_x, spar_y, R_mat,
                    te_balsa_act, te_balsa_start, te_balsa_end, te_cut
                )
                # 後縁バルサにもリブ外形（リブキャップ削り・後縁カーボンキャップ削り・プランク段差等）を反映
                if te_balsa_pts is not None and len(te_balsa_pts) >= 3:
                    try:
                        b_poly = Polygon(te_balsa_pts).buffer(0).intersection(final_rib_mod_poly.buffer(0)).buffer(0)
                        if getattr(b_poly, 'geom_type', '') == 'MultiPolygon':
                            b_poly = max(b_poly.geoms, key=lambda a: a.area)
                        if not b_poly.is_empty and b_poly.area > 1e-3:
                            te_balsa_pts = np.array(b_poly.exterior.coords)
                        else:
                            te_balsa_pts = None
                    except Exception:
                        pass
            
            te_part_coords = []
            if final_rib_mod_poly and P_u_rot is not None and P_l_rot is not None:
                main_poly = self.cut_polygon_by_line(final_rib_mod_poly, P_u_rot, P_l_rot, 'left')
                orig_airfoil_poly = Polygon(final_rib_orig).buffer(0)
                te_poly = self.cut_polygon_by_line(orig_airfoil_poly, P_u_rot_te, P_l_rot_te, 'right')
                final_rib_mod_poly = main_poly

                # 後縁材にリブキャップ削りおよび後縁キャップ削りを適用
                # Windows の GEOS 差異等で単一 unary_union が自己交差して te_poly を消滅させるのを防ぐため、
                # 1つずつ順次減算し、GeometryCollection 対応および面積崩壊ガードを適用する。
                all_te_cutters = []
                if rc_cutters:
                    all_te_cutters.extend(rc_cutters)
                if te_groove_polys:
                    all_te_cutters.extend(te_groove_polys)

                def _extract_largest_poly(geom):
                    if geom is None or getattr(geom, 'is_empty', True):
                        return None
                    gtype = getattr(geom, 'geom_type', '')
                    if gtype == 'Polygon':
                        return geom
                    if gtype in ('MultiPolygon', 'GeometryCollection'):
                        polys = [g for g in geom.geoms if getattr(g, 'geom_type', '') == 'Polygon' and not g.is_empty]
                        if polys:
                            return max(polys, key=lambda a: a.area)
                    return None

                te_poly = _extract_largest_poly(te_poly)
                if all_te_cutters and te_poly is not None:
                    orig_te_area = te_poly.area
                    used_cpp_te = False
                    try:
                        from core.cpp_bridge import cpp_poly_difference
                        cpp_te = cpp_poly_difference(te_poly, all_te_cutters)
                        cpp_te_poly = _extract_largest_poly(cpp_te)
                        if cpp_te_poly is not None and cpp_te_poly.area > max(orig_te_area * 0.01, 1e-3):
                            te_poly = cpp_te_poly
                            used_cpp_te = True
                    except Exception:
                        pass
                    if not used_cpp_te:
                        for cutter in all_te_cutters:
                            try:
                                c_clean = cutter.buffer(0)
                                if c_clean.is_empty:
                                    continue
                                cand = te_poly.buffer(0).difference(c_clean).buffer(0)
                                cand_poly = _extract_largest_poly(cand)
                                if cand_poly is not None and cand_poly.area > max(orig_te_area * 0.01, 1e-3):
                                    te_poly = cand_poly
                            except Exception:
                                pass
                if te_poly is not None and not te_poly.is_empty and hasattr(te_poly, 'exterior'):
                    # キャップ彫り込み等がある場合、等間隔リサンプリングで段差が斜めに寝るのを防ぐため、
                    # te_poly の正確な外周座標をそのまま使用する
                    te_part_coords = np.array(te_poly.exterior.coords)
                    
            # Removed vertical spar tab logic as it is replaced by E-shape supports in cam_engine.py

            if final_rib_mod_poly and getattr(final_rib_mod_poly, 'geom_type', '') == 'MultiPolygon':
                final_rib_mod_poly = max(final_rib_mod_poly.geoms, key=lambda a: a.area)
            final_rib_mod = np.array(final_rib_mod_poly.exterior.coords) if final_rib_mod_poly and not final_rib_mod_poly.is_empty and hasattr(final_rib_mod_poly, 'exterior') else []
        else:
            te_part_coords = []
            final_rib_mod_poly = None

        u_x_guide, u_y_guide = self.get_smoothed_guideline(
            u_x_orig, u_y_orig, chord, plank_start, plank_end, plank_thick, True,
            plank_zones=getattr(p, 'plank_zones', None),
            plank_stepped_act=getattr(p, 'plank_stepped_act', False)
        )
        l_x_guide, l_y_guide = self.get_smoothed_guideline(
            l_x_orig, l_y_orig, chord, plank_start, plank_end, plank_thick, False,
            plank_zones=getattr(p, 'plank_zones', None),
            plank_stepped_act=getattr(p, 'plank_stepped_act', False)
        )
        
        scaled_guide = np.vstack((
            np.column_stack((u_x_guide[::-1], u_y_guide[::-1])),
            np.column_stack((l_x_guide[1:], l_y_guide[1:]))
        ))
        final_rib_guide = (scaled_guide - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y]

        inner_poly_canvas = None
        if SHAPELY_AVAILABLE and final_rib_mod_poly:
            try:
                # プランク段差やストリンガー溝の凹凸がトラス三角形の辺に転写されて形が崩れるのを防ぐため、
                # 滑らかな元翼型 (final_rib_orig) のオフセットをトラスベースキャンバスとして使用し、
                # プランク段差・ストリンガー溝への食い込みは後段の相似縮小 (gouges 回避) で三角形を保ったまま回避する。
                temp_canvas = Polygon(final_rib_orig).buffer(-margin_outer).buffer(0)
                if temp_canvas.is_empty:
                    temp_canvas = final_rib_mod_poly.buffer(-margin_outer).buffer(0)

                if temp_canvas.is_empty:
                    warnings_list.append("Outer Margin is too large! Trusses cannot be generated.")
                elif getattr(temp_canvas, 'geom_type', '') == 'MultiPolygon':
                    inner_poly_canvas = max(temp_canvas.geoms, key=lambda a: a.area)
                elif getattr(temp_canvas, 'geom_type', '') == 'Polygon':
                    inner_poly_canvas = temp_canvas
            except Exception:
                warnings_list.append("Error calculating inner truss canvas.")

        minx_guide = min(np.min(u_x_guide), np.min(l_x_guide))
        maxx_guide = max(np.max(u_x_guide), np.max(l_x_guide))
        
        dh_prot = spar_hole_dia/2.0 + margin_spar
        dv_prot = spar_hole_dv/2.0 + margin_spar if spar_hole_dv >= 0 else dh_prot

        start_x_f = self.get_start_x(spar_x, spar_y, dh_prot, dv_prot, truss_angle, -1, False, u_x_guide, u_y_guide, l_x_guide, l_y_guide, minx_guide)
        b_f_ideal = self.generate_zigzag_raw(start_x_f, truss_front_n + 1, -1, truss_angle, False, u_x_guide, u_y_guide, l_x_guide, l_y_guide, minx_guide)
        blocks_f = [b_f_ideal] if b_f_ideal else []

        start_x_r = self.get_start_x(spar_x, spar_y, dh_prot, dv_prot, truss_angle, 1, True, u_x_guide, u_y_guide, l_x_guide, l_y_guide, maxx_guide)
        b_r_ideal = self.generate_zigzag_raw(start_x_r, truss_rear_n + 1, 1, truss_angle, True, u_x_guide, u_y_guide, l_x_guide, l_y_guide, maxx_guide)
        blocks_r = [b_r_ideal] if b_r_ideal else []
        
        if inner_poly_canvas and P_u_rot is not None and P_l_rot is not None:
            inner_poly_canvas = self.cut_polygon_by_line(inner_poly_canvas, P_u_rot, P_l_rot, 'left')
            
        h_polys_sharp = self.process_blocks_sharp(blocks_f, blocks_r, R_mat, spar_x, spar_y, inner_poly_canvas, beam_width)

        active_xbs, skipped_xbs, active_obs_list = [], [], []
        diag_poly_pts_list = []

        hole_r_poly = None
        is_slotted_rear = False
        if rear_dia > 0 and len(c_r) >= 2 and SHAPELY_AVAILABLE:
            r_rear = rear_dia / 2.0
            rel_c1 = getattr(p, 'rear_rel_C1', None)
            rel_c2 = getattr(p, 'rear_rel_C2', None)
            slot_t = float(getattr(p, 'rear_slot_thick', 0.0) or 0.0)
            if rel_c1 is not None and rel_c2 is not None and slot_t > 1e-5:
                C1_r = c_m + np.array(rel_c1, dtype=float)
                C2_r = c_m + np.array(rel_c2, dtype=float)
                if np.linalg.norm(C2_r - C1_r) >= 1e-5:
                    hole_r_poly = self._build_slanted_circle_slot_poly(C1_r, C2_r, r_rear, slot_t)
                    if hole_r_poly is not None and not hole_r_poly.is_empty:
                        is_slotted_rear = True
            if hole_r_poly is None or hole_r_poly.is_empty:
                hole_r_poly = Point(c_r).buffer(r_rear).buffer(0)
        
        if SHAPELY_AVAILABLE:
            def safe_buffer_obs(geom_pt, radius):
                try:
                    b = geom_pt.buffer(radius).buffer(0)
                    if not b.is_empty and b.is_valid: return b
                except: pass
                return None

            if bolt1_dia >= 0:
                b_b1 = safe_buffer_obs(Point(c_b1), bolt1_dia/2.0 + margin_bolt)
                if b_b1: active_obs_list.append(b_b1)
            if bolt2_dia >= 0:
                b_b2 = safe_buffer_obs(Point(c_b2), bolt2_dia/2.0 + margin_bolt)
                if b_b2: active_obs_list.append(b_b2)
            if spar_hole_dia >= 0:
                # 楕円穴ポリゴンを生成（margin_spar分膨らませる）
                theta_c = np.linspace(0, 2 * np.pi, 100)
                dh = spar_hole_dia
                dv = spar_hole_dv if spar_hole_dv >= 0 else dh
                ellipse_m = np.column_stack((c_m[0] + dh/2*np.cos(theta_c), c_m[1] + dv/2*np.sin(theta_c)))
                b_m = safe_buffer_obs(Polygon(ellipse_m), margin_spar)
                if b_m: active_obs_list.append(b_m)
            if front_dia > 0:
                b_f = safe_buffer_obs(Point(c_f), front_dia/2.0 + margin_spar)
                if b_f: active_obs_list.append(b_f)
            if front2_dia > 0:
                b_f2 = safe_buffer_obs(Point(c_f2), front2_dia/2.0 + margin_spar)
                if b_f2: active_obs_list.append(b_f2)
            if rear_dia >= 0:
                if is_slotted_rear and hole_r_poly is not None:
                    b_r = safe_buffer_obs(hole_r_poly, margin_spar)
                else:
                    b_r = safe_buffer_obs(Point(c_r), rear_dia/2.0 + margin_spar)
                if b_r: active_obs_list.append(b_r)

            # 後縁バルサ領域＋外形マージン分をトラス障害物へ追加（重なったトラスを縮小または削除）
            if te_balsa_pts is not None and len(te_balsa_pts) >= 3:
                try:
                    tb_poly = Polygon(te_balsa_pts).buffer(0)
                    if not tb_poly.is_empty:
                        b_tb = safe_buffer_obs(tb_poly, max(0.0, margin_outer))
                        if b_tb:
                            active_obs_list.append(b_tb)
                except Exception:
                    pass
            
            if x_dia >= 0:
                if getattr(p, 'xb_rel_pts', None):
                    xb_centers_abs = [np.array([c_m[0] + float(rx), c_m[1] + float(rz)], dtype=float) for (rx, rz) in p.xb_rel_pts]
                else:
                    # フォールバック (単体リブモード): リアスパ上面〜主桁最短点
                    p_r_top = np.array([c_r[0], c_r[1] + rear_dia / 2.0], dtype=float)
                    a_m = max(spar_hole_dia / 2.0, 1e-6)
                    b_m = max(spar_hole_dv / 2.0, 1e-6)
                    dx_m = float(p_r_top[0] - c_m[0])
                    dz_m = float(p_r_top[1] - c_m[1])
                    if abs(a_m - b_m) < 1e-9:
                        d_mr = math.hypot(dx_m, dz_m)
                        if d_mr > 1e-9:
                            p_m_attach = np.array([c_m[0] + a_m * dx_m / d_mr, c_m[1] + a_m * dz_m / d_mr], dtype=float)
                        else:
                            p_m_attach = np.array([c_m[0] + a_m, c_m[1]], dtype=float)
                    else:
                        th = math.atan2(dz_m / b_m, dx_m / a_m)
                        for _ in range(16):
                            st, ct_v = math.sin(th), math.cos(th)
                            g = (b_m * b_m - a_m * a_m) * st * ct_v + a_m * dx_m * st - b_m * dz_m * ct_v
                            gp = (b_m * b_m - a_m * a_m) * (ct_v * ct_v - st * st) + a_m * dx_m * ct_v + b_m * dz_m * st
                            if abs(gp) < 1e-12:
                                break
                            step = max(-0.5, min(0.5, g / gp))
                            th -= step
                            if abs(step) < 1e-12:
                                break
                        p_m_attach = np.array([c_m[0] + a_m * math.cos(th), c_m[1] + b_m * math.sin(th)], dtype=float)
                    xb_centers_abs = [p_m_attach * (1.0 - t) + p_r_top * t for t in xb_t_list]
                if xb_centers_abs:
                    for ct in xb_centers_abs:
                        try:
                            xb_poly = Point(ct).buffer(x_dia/2.0).buffer(0)
                            xb_obs = Point(ct).buffer(x_dia/2.0 + margin_outer).buffer(0)
                            if xb_poly.is_valid and xb_obs.is_valid:
                                xb = {'abs_ct': ct, 'poly': xb_poly, 'obs': xb_obs}
                                is_contained = False
                                for p, _, _ in h_polys_sharp:
                                    try:
                                        if p.contains(xb_poly):
                                            is_contained = True
                                            break
                                    except: pass
                                if is_contained: skipped_xbs.append(xb) 
                                else: active_xbs.append(xb); active_obs_list.append(xb_obs)
                        except: pass
            
            if diag_params_list:
                for diag_params in diag_params_list:
                    try:
                        if 'C1' in diag_params and 'C2' in diag_params:
                            C1 = np.array(diag_params['C1'])
                            C2 = np.array(diag_params['C2'])
                            R_diag = diag_params['R']
                            t_thick = diag_params['t']
                        elif 'rel_C1' in diag_params and 'rel_C2' in diag_params:
                            C1 = c_m + np.array(diag_params['rel_C1'])
                            C2 = c_m + np.array(diag_params['rel_C2'])
                            R_diag = diag_params['R']
                            t_thick = diag_params['t']
                        else:
                            vec = c_r - c_m
                            dist_L = np.linalg.norm(vec)
                            if dist_L <= 0:
                                continue
                            u = vec / dist_L
                            P_start = c_m + u * (spar_hole_dia / 2.0)
                            P_end = c_r - u * (rear_dia / 2.0 - diag_params['R'])
                            
                            t1 = diag_params['t1']
                            t2 = diag_params['t2']
                            R_diag = diag_params['R']
                            t_thick = diag_params['t']
                            
                            C1 = P_start + t1 * (P_end - P_start)
                            C2 = P_start + t2 * (P_end - P_start)
                        
                        diag_poly = self._build_slanted_circle_slot_poly(C1, C2, R_diag, t_thick)
                            
                        if diag_poly and diag_poly.is_valid and not diag_poly.is_empty:
                            if getattr(diag_poly, 'geom_type', '') == 'Polygon':
                                diag_pts = np.array(diag_poly.exterior.coords)
                            elif getattr(diag_poly, 'geom_type', '') == 'MultiPolygon':
                                diag_poly = max(diag_poly.geoms, key=lambda a: a.area)
                                diag_pts = np.array(diag_poly.exterior.coords)
                            else:
                                diag_pts = []
                            
                            if len(diag_pts) > 0:
                                diag_poly_pts_list.append(diag_pts)
                            
                            diag_obs = diag_poly.buffer(margin_outer).buffer(0)
                            if not diag_obs.is_empty:
                                active_obs_list.append(diag_obs)
                    except Exception:
                        pass

            if final_rib_mod_poly and inner_poly_canvas is not None:
                try:
                    poly_c = inner_poly_canvas
                    poly_a = final_rib_mod_poly.buffer(-margin_outer).buffer(0)
                    if P_u_rot is not None and P_l_rot is not None:
                        poly_a = self.cut_polygon_by_line(poly_a, P_u_rot, P_l_rot, 'left')

                    if not poly_c.is_empty and not poly_a.is_empty:
                        gouges = poly_c.difference(poly_a).buffer(0)
                        for g in (gouges.geoms if getattr(gouges, 'geom_type', '') in ('MultiPolygon', 'GeometryCollection') else [gouges]):
                            if getattr(g, 'geom_type', '') == 'Polygon' and g.area > 0.1 and g.area < poly_c.area * 0.45:
                                active_obs_list.append(g.simplify(0.05).buffer(0))
                except Exception:
                    pass

        final_sharp_polys = []
        if not fast_mode and active_obs_list and SHAPELY_AVAILABLE:
            cleaned_obs = []
            for o in active_obs_list:
                try:
                    c_o = o.buffer(0).simplify(0.01).buffer(0)
                    if not c_o.is_empty and getattr(c_o, 'geom_type', '') in ('Polygon', 'MultiPolygon'): 
                        cleaned_obs.append(c_o)
                except: pass
                
            for raw_p, is_rear, b_idx in h_polys_sharp:
                try: p = raw_p.buffer(0)
                except: continue
                
                if getattr(p, 'geom_type', '') == 'MultiPolygon': p = max(p.geoms, key=lambda a: a.area)
                if p.is_empty or getattr(p, 'geom_type', '') != 'Polygon': continue

                hit_obs = []
                for obs in cleaned_obs:
                    try:
                        if p.intersection(obs).area > 0.1: hit_obs.append(obs)
                    except Exception:
                        hit_obs.append(obs)

                if not hit_obs:
                    final_sharp_polys.append((p, is_rear, b_idx))
                    continue

                best_scaled_p = None
                best_scaled_area = 0
                
                coords = list(p.exterior.coords)
                anchors = [Point(c) for c in coords]
                try: anchors.append(p.centroid)
                except: pass
                
                for i in range(len(coords)-1):
                    mx = (coords[i][0] + coords[i+1][0]) / 2.0
                    my = (coords[i][1] + coords[i+1][1]) / 2.0
                    anchors.append(Point(mx, my))
                
                try:
                    obs_union = unary_union(hit_obs)
                    obs_center = obs_union.centroid
                except:
                    obs_center = Point(0, 0)
                
                def get_dist(anchor):
                    try: return anchor.distance(obs_center)
                    except: return 0.0
                anchors.sort(key=get_dist, reverse=True)

                best_k = 0.05
                for anchor in anchors:
                    low = max(0.05, best_k)
                    high = 1.0
                    ans_k = None
                    ans_poly = None
                    
                    while high - low > 0.01:
                        mid = (low + high) / 2.0
                        try:
                            p_scaled = scale(p, xfact=mid, yfact=mid, origin=anchor).buffer(0)
                            if p_scaled.is_empty or getattr(p_scaled, 'geom_type', '') != 'Polygon':
                                high = mid
                                continue
                            
                            intersects = False
                            for o in hit_obs:
                                try:
                                    if p_scaled.intersection(o).area > 0.1:
                                        intersects = True
                                        break
                                except Exception:
                                    intersects = True
                                    break
                            
                            if intersects:
                                high = mid
                            else:
                                low = mid
                                ans_k = mid
                                ans_poly = p_scaled
                        except Exception:
                            high = mid
                    
                    if ans_poly and ans_k and ans_poly.area > best_scaled_area:
                        if min_hole_dia > 0:
                            try:
                                core = ans_poly.buffer(-min_hole_dia / 2.0).buffer(0)
                                if not core.is_empty and getattr(core, 'geom_type', '') in ('Polygon', 'MultiPolygon'):
                                    best_scaled_area = ans_poly.area
                                    best_scaled_p = ans_poly
                                    best_k = ans_k
                            except Exception: pass
                        else:
                            best_scaled_area = ans_poly.area
                            best_scaled_p = ans_poly
                            best_k = ans_k 

                if best_scaled_p and best_scaled_area > 5.0:
                    final_sharp_polys.append((best_scaled_p, is_rear, b_idx))
        else:
            final_sharp_polys = h_polys_sharp

        final_truss_holes = []
        if SHAPELY_AVAILABLE:
            def add_truss_hole_with_tabs(poly):
                if not tabs_active or not poly or poly.is_empty:
                    final_truss_holes.append(np.array(poly.exterior.coords))
                    return
                try:
                    coords = list(poly.exterior.coords)
                    if len(coords) < 3:
                        final_truss_holes.append(np.array(poly.exterior.coords))
                        return
                        
                    pts = np.array(coords)
                    for i in range(len(pts) - 1):
                        p1 = pts[i]
                        p2 = pts[i+1]
                        segment_len = np.sqrt(np.sum((p2 - p1)**2))
                        if segment_len >= 4.0 * truss_tab_width:
                            p_mid = (p1 + p2) / 2.0
                            tab_centers.append((float(p_mid[0]), float(p_mid[1])))
                    
                    final_truss_holes.append(np.array(poly.exterior.coords))
                except Exception:
                    final_truss_holes.append(np.array(poly.exterior.coords))

            for p_data in final_sharp_polys:
                try:
                    p, is_rear, b_idx = p_data
                    p_clean = p.buffer(0)
                    if p_clean.is_empty: continue
                    
                    scale_list = truss_scale_rear_list if is_rear else truss_scale_front_list
                    factor = scale_list[b_idx] if b_idx < len(scale_list) else 1.0
                    if factor != 1.0:
                        r_approx = math.sqrt(p_clean.area / math.pi)
                        offset_val = r_approx * (1.0 - factor)
                        p_clean = p_clean.buffer(-offset_val).buffer(0)
                        if p_clean.is_empty: continue

                    if truss_fillet > 0:
                        rp = p_clean.buffer(-truss_fillet).buffer(truss_fillet).buffer(0)
                        if getattr(rp, 'geom_type', '') == 'Polygon' and rp.area > 0.1:
                            if not fast_mode and min_hole_dia > 0 and rp.buffer(-min_hole_dia / 2.0).is_empty:
                                continue
                            add_truss_hole_with_tabs(rp)
                        elif getattr(rp, 'geom_type', '') == 'MultiPolygon':
                            for sub_p in rp.geoms:
                                if sub_p.area > 0.1:
                                    if not fast_mode and min_hole_dia > 0 and sub_p.buffer(-min_hole_dia / 2.0).is_empty:
                                        continue
                                    add_truss_hole_with_tabs(sub_p)
                    else:
                        if not fast_mode and min_hole_dia > 0 and p_clean.buffer(-min_hole_dia / 2.0).is_empty:
                            continue
                        add_truss_hole_with_tabs(p_clean)
                except Exception:
                    pass

        if SHAPELY_AVAILABLE and final_rib_mod_poly:
            try:
                poly_mod = Polygon(final_rib_mod).buffer(0)
                if not poly_mod.is_valid:
                    warnings_list.append("Rib shape self-intersects! (Check Plank/Stringer settings)")
            except:
                warnings_list.append("Rib shape is invalid!")

        theta_c = np.linspace(0, 2 * np.pi, 100)
        hole_m = np.column_stack((c_m[0] + spar_hole_dia/2*np.cos(theta_c), c_m[1] + spar_hole_dv/2*np.sin(theta_c))) if spar_hole_dia > 0 and len(c_m) >= 2 else []
        if is_slotted_rear and hole_r_poly is not None and not hole_r_poly.is_empty:
            _rp = max(hole_r_poly.geoms, key=lambda a: a.area) if getattr(hole_r_poly, 'geom_type', '') == 'MultiPolygon' else hole_r_poly
            hole_r = np.array(_rp.exterior.coords) if getattr(_rp, 'geom_type', '') == 'Polygon' else []
        else:
            hole_r = np.column_stack((c_r[0] + rear_dia/2*np.cos(theta_c), c_r[1] + rear_dia/2*np.sin(theta_c))) if rear_dia > 0 and len(c_r) >= 2 else []
        hole_f = np.column_stack((c_f[0] + front_dia/2*np.cos(theta_c), c_f[1] + front_dia/2*np.sin(theta_c))) if front_dia > 0 and len(c_f) >= 2 else []
        hole_f2 = np.column_stack((c_f2[0] + front2_dia/2*np.cos(theta_c), c_f2[1] + front2_dia/2*np.sin(theta_c))) if front2_dia > 0 and len(c_f2) >= 2 else []
        hole_b1 = np.column_stack((c_b1[0] + bolt1_dia/2*np.cos(theta_c), c_b1[1] + bolt1_dia/2*np.sin(theta_c))) if bolt1_dia > 0 and len(c_b1) >= 2 else []
        hole_b2 = np.column_stack((c_b2[0] + bolt2_dia/2*np.cos(theta_c), c_b2[1] + bolt2_dia/2*np.sin(theta_c))) if bolt2_dia > 0 and len(c_b2) >= 2 else []
        
        xb_r_active = [np.column_stack((xb['abs_ct'][0] + x_dia/2*np.cos(theta_c), xb['abs_ct'][1] + x_dia/2*np.sin(theta_c))) for xb in active_xbs if len(xb['abs_ct']) >= 2] if x_dia > 0 else []
        xb_r_skipped = [np.column_stack((xb['abs_ct'][0] + x_dia/2*np.cos(theta_c), xb['abs_ct'][1] + x_dia/2*np.sin(theta_c))) for xb in skipped_xbs if len(xb['abs_ct']) >= 2] if x_dia > 0 else []

        # --- Hole Boundary Collision Check ---
        if SHAPELY_AVAILABLE and final_rib_mod_poly:
            try:
                poly_mod = Polygon(final_rib_mod).buffer(0)
                
                def check_hole(pts, name):
                    if len(pts) > 0:
                        try:
                            h_poly = Polygon(pts)
                            # 完全に中(within)でもなく、完全に外(disjoint)でもない場合(境界と交差・一部はみ出し)
                            if not h_poly.within(poly_mod) and not h_poly.disjoint(poly_mod):
                                warnings_list.append(f"WARNING: {name} intersects rib boundary!")
                        except:
                            pass
                            
                check_hole(hole_m, "Main Spar")
                check_hole(hole_r, "Rear Spar")
                check_hole(hole_f, "Align Spar 1")
                check_hole(hole_f2, "Align Spar 2")
                check_hole(hole_b1, "Bolt 1")
                check_hole(hole_b2, "Bolt 2")
                
                for i, xb_pts in enumerate(xb_r_active):
                    check_hole(xb_pts, f"X-Brace({i+1})")
            except Exception:
                pass

        # --- Carbon Rib Range Slicing & Hole Clipping ---
        if SHAPELY_AVAILABLE and is_carbon and final_rib_mod_poly:
            try:
                s1 = float(cr_start)
                s2 = float(cr_end)
                is_full = (s1 == 0.0 and s2 >= 100.0) or (s1 <= -100.0 and s2 >= 100.0)
                if not is_full and s1 != s2:
                    if (s1 < 0 and s2 > 0) or (s2 < 0 and s1 > 0):
                        # TE balsa style: rear region from lower |s1| and upper |s2| to TE
                        pct_low = abs(s1) if s1 < 0 else abs(s2)
                        pct_up = abs(s2) if s1 < 0 else abs(s1)
                        x_low = min(chord, (pct_low / 100.0) * chord)
                        x_up = min(chord, (pct_up / 100.0) * chord)
                        y_up = float(np.interp(x_up, u_x_orig, u_y_orig))
                        y_low = float(np.interp(x_low, l_x_orig, l_y_orig))
                        box = np.array([
                            [x_up, y_up + 50.0],
                            [chord * 2.0, y_up + 50.0],
                            [chord * 2.0, y_low - 50.0],
                            [x_low, y_low - 50.0]
                        ])
                    else:
                        # Chord interval style: from min(s1, s2) to max(s1, s2)
                        pct_s = min(abs(s1), abs(s2))
                        pct_e = max(abs(s1), abs(s2))
                        x_s = min(chord, (pct_s / 100.0) * chord)
                        x_e = min(chord, (pct_e / 100.0) * chord)
                        y_s_up = float(np.interp(x_s, u_x_orig, u_y_orig))
                        y_s_low = float(np.interp(x_s, l_x_orig, l_y_orig))
                        y_e_up = float(np.interp(x_e, u_x_orig, u_y_orig))
                        y_e_low = float(np.interp(x_e, l_x_orig, l_y_orig))
                        x_s_box = -chord * 0.5 if pct_s <= 0.0 else x_s
                        x_e_box = chord * 2.0 if pct_e >= 100.0 else x_e
                        box = np.array([
                            [x_s_box, y_s_up + 50.0],
                            [x_e_box, y_e_up + 50.0],
                            [x_e_box, y_e_low - 50.0],
                            [x_s_box, y_s_low - 50.0]
                        ])
                    rot_box = (box - [spar_x, spar_y]).dot(R_mat.T) + [spar_x, spar_y]
                    cutter_poly = Polygon(rot_box).buffer(0)

                    c_poly = Polygon(final_rib_mod).buffer(0).intersection(cutter_poly).buffer(0)
                    if getattr(c_poly, 'geom_type', '') == 'MultiPolygon':
                        c_poly = max(c_poly.geoms, key=lambda a: a.area)

                    if not c_poly.is_empty and c_poly.area > 1e-3:
                        # 1. Truss holes
                        kept_truss = []
                        for th in final_truss_holes:
                            if len(th) < 3: continue
                            th_poly = Polygon(th).buffer(0)
                            if th_poly.is_empty: continue
                            if th_poly.within(c_poly):
                                kept_truss.append(th)
                            elif th_poly.intersects(c_poly):
                                c_poly = c_poly.difference(th_poly).buffer(0)
                                if getattr(c_poly, 'geom_type', '') == 'MultiPolygon':
                                    c_poly = max(c_poly.geoms, key=lambda a: a.area)

                        if hasattr(c_poly, 'interiors') and len(c_poly.interiors) > 0:
                            for interior in c_poly.interiors:
                                if len(interior.coords) >= 3:
                                    kept_truss.append(np.array(interior.coords))
                            c_poly = Polygon(c_poly.exterior).buffer(0)

                        final_truss_holes = kept_truss

                        # 2. Spar and bolt holes (circles)
                        def filter_circle_hole(h_pts, dia):
                            nonlocal c_poly
                            if dia <= 0 or len(h_pts) < 3:
                                return []
                            h_p = Polygon(h_pts).buffer(0)
                            if h_p.within(c_poly):
                                return h_pts
                            elif h_p.intersects(c_poly):
                                c_poly = c_poly.difference(h_p).buffer(0)
                                if getattr(c_poly, 'geom_type', '') == 'MultiPolygon':
                                    c_poly = max(c_poly.geoms, key=lambda a: a.area)
                                return []
                            else:
                                return []

                        hole_m = filter_circle_hole(hole_m, spar_hole_dia)
                        hole_f = filter_circle_hole(hole_f, front_dia)
                        hole_f2 = filter_circle_hole(hole_f2, front2_dia)
                        hole_r = filter_circle_hole(hole_r, rear_dia)
                        hole_b1 = filter_circle_hole(hole_b1, bolt1_dia)
                        hole_b2 = filter_circle_hole(hole_b2, bolt2_dia)

                        # 3. Diagonal spar holes
                        kept_diag = []
                        for dp in diag_poly_pts_list:
                            if len(dp) < 3: continue
                            dp_poly = Polygon(dp).buffer(0)
                            if dp_poly.within(c_poly):
                                kept_diag.append(dp)
                            elif dp_poly.intersects(c_poly):
                                c_poly = c_poly.difference(dp_poly).buffer(0)
                                if getattr(c_poly, 'geom_type', '') == 'MultiPolygon':
                                    c_poly = max(c_poly.geoms, key=lambda a: a.area)
                        diag_poly_pts_list = kept_diag

                        # 4. X-brace holes
                        kept_xb = []
                        kept_xb_centers = []
                        raw_xb_centers = [xb['abs_ct'] for xb in active_xbs]
                        for xbp, xbc in zip(xb_r_active, raw_xb_centers):
                            if len(xbp) < 3: continue
                            xb_poly = Polygon(xbp).buffer(0)
                            if xb_poly.within(c_poly):
                                kept_xb.append(xbp)
                                kept_xb_centers.append(xbc)
                            elif xb_poly.intersects(c_poly):
                                c_poly = c_poly.difference(xb_poly).buffer(0)
                                if getattr(c_poly, 'geom_type', '') == 'MultiPolygon':
                                    c_poly = max(c_poly.geoms, key=lambda a: a.area)
                        xb_r_active = kept_xb
                        active_xbs = [{'abs_ct': ct} for ct in kept_xb_centers]

                        if hasattr(c_poly, 'interiors') and len(c_poly.interiors) > 0:
                            for interior in c_poly.interiors:
                                if len(interior.coords) >= 3:
                                    final_truss_holes.append(np.array(interior.coords))
                            c_poly = Polygon(c_poly.exterior).buffer(0)

                        final_rib_mod = np.array(c_poly.exterior.coords)
                    else:
                        final_rib_mod = np.array([])
                        final_truss_holes = []
                        hole_m = []
                        hole_f = []
                        hole_f2 = []
                        hole_r = []
                        hole_b1 = []
                        hole_b2 = []
                        diag_poly_pts_list = []
                        xb_r_active = []
                        active_xbs = []

                    plank_poly_rot = []
                    te_part_coords = []
                    te_cap_pts_list = []
                    rc_cap_pts_list = ([], [])
            except Exception:
                pass

        # --- TE Balsa Hole Cutting ---
        te_balsa_holes = []
        if SHAPELY_AVAILABLE and te_balsa_pts is not None and len(te_balsa_pts) >= 3:
            try:
                balsa_poly = Polygon(te_balsa_pts).buffer(0)
                balsa_cutters = []
                # 1. Straight / Slanted rear spar hole
                if rear_dia > 0 and len(hole_r) >= 3:
                    balsa_cutters.append(Polygon(hole_r).buffer(0))
                elif rear_dia > 0 and len(c_r) >= 2:
                    balsa_cutters.append(Point(c_r).buffer(rear_dia / 2.0).buffer(0))
                # 2. Diagonal / Cutoff slanted rear spar holes
                for dp in diag_poly_pts_list:
                    if len(dp) >= 3:
                        balsa_cutters.append(Polygon(dp).buffer(0))
                # 3. X-brace holes
                for xbp in xb_r_active:
                    if len(xbp) >= 3:
                        balsa_cutters.append(Polygon(xbp).buffer(0))
                
                if balsa_cutters:
                    cutter_union = unary_union(balsa_cutters).buffer(0)
                    if balsa_poly.intersects(cutter_union):
                        balsa_diff = balsa_poly.difference(cutter_union).buffer(0)
                        if getattr(balsa_diff, 'geom_type', '') == 'MultiPolygon':
                            balsa_diff = max(balsa_diff.geoms, key=lambda a: a.area)
                        
                        if not balsa_diff.is_empty and balsa_diff.area > 1e-3:
                            te_balsa_pts = np.array(balsa_diff.exterior.coords)
                            te_balsa_holes = [np.array(interior.coords) for interior in balsa_diff.interiors if len(interior.coords) >= 3]
                        else:
                            te_balsa_pts = None
                            te_balsa_holes = []
            except Exception:
                pass

        # --- Spar Hole Balsa Rings (桁穴バルサ: 主桁・リアスパ) ---
        spar_balsa_parts = []
        if SHAPELY_AVAILABLE and not is_carbon and len(final_rib_mod) >= 3:
            try:
                rib_clip_poly = Polygon(final_rib_mod).buffer(0)
                if not rib_clip_poly.is_empty and rib_clip_poly.area > 1e-3:
                    bolt_cutters = []
                    for bh in (hole_b1, hole_b2):
                        if bh is not None and len(bh) >= 3:
                            bp = Polygon(bh).buffer(0)
                            if not bp.is_empty:
                                bolt_cutters.append(bp)
                    bolt_union = unary_union(bolt_cutters).buffer(0) if bolt_cutters else None

                    def _build_spar_balsa_ring(kind_label, center_pt, od_val, hole_pts, hole_dia=0.0):
                        if od_val <= 0 or center_pt is None or len(center_pt) < 2:
                            return
                        if hole_pts is None or len(hole_pts) < 3:
                            return
                        inner_poly = Polygon(hole_pts).buffer(0)
                        if inner_poly.is_empty:
                            return
                        if kind_label == 'rear' and is_slotted_rear and hole_dia > 0 and od_val > hole_dia:
                            outer_circle = inner_poly.buffer((od_val - hole_dia) / 2.0, resolution=48).buffer(0)
                        else:
                            outer_circle = Point(float(center_pt[0]), float(center_pt[1])).buffer(od_val / 2.0, resolution=48).buffer(0)
                        ring = outer_circle.difference(inner_poly).buffer(0)
                        if bolt_union is not None and not bolt_union.is_empty:
                            ring = ring.difference(bolt_union).buffer(0)
                        clipped = ring.intersection(rib_clip_poly).buffer(0)
                        if clipped.is_empty:
                            return
                        geoms = list(clipped.geoms) if getattr(clipped, 'geom_type', '') == 'MultiPolygon' else [clipped]
                        for g in geoms:
                            if getattr(g, 'geom_type', '') == 'Polygon' and g.area > 0.1:
                                ext = np.array(g.exterior.coords)
                                ints = [np.array(ir.coords) for ir in g.interiors if len(ir.coords) >= 3]
                                spar_balsa_parts.append({
                                    'kind': kind_label,
                                    'exterior': ext,
                                    'holes': ints,
                                })

                    if main_spar_balsa_act and spar_hole_dia > 0:
                        _build_spar_balsa_ring('main', c_m, main_spar_balsa_od, hole_m, spar_hole_dia)
                    if rear_spar_balsa_act and rear_dia > 0:
                        _build_spar_balsa_ring('rear', c_r, rear_spar_balsa_od, hole_r, rear_dia)
            except Exception:
                pass

        return RibGenerationResult(
            final_rib_mod, c_m, hole_m, c_r, hole_r, c_f, hole_f, final_truss_holes, 
            xb_r_active, [xb['abs_ct'] for xb in active_xbs], xb_r_skipped, [xb['abs_ct'] for xb in skipped_xbs], 
            warnings_list, plank_poly_rot, te_part_coords, c_b1, hole_b1, c_b2, hole_b2, 
            diag_poly_pts_list, final_rib_orig, stringer_pts_list, te_cap_pts_list, rc_cap_pts_list,
            tab_centers, te_balsa_pts, te_balsa_holes, spar_hole_dia, spar_hole_dv, plank_thick,
            sheet_poly_rot, spar_balsa_parts, c_f2, hole_f2, stringer_cap_pts_list, chord_line_rot
        )

    @staticmethod
    def get_rib_extrude_range(y_local: float, rib_index: int, total_ribs: int, thickness: float,
                               align_mode: str = '中心に合わせる', wing_type: str = 'Right',
                               joint_length: float = 0.0) -> Tuple[float, float]:
        """
        リブの配置位置 y_local と板厚 thickness から、押し出し区間 [y_start, y_end] (local座標系) を計算する。

        align_mode:
          - '根に合わせる' (1): リブ位置から端に押し出す。端リブは端にはみ出せないため根側に押し出す。
          - '端に合わせる' (2): リブ位置から根に押し出す。根リブは根にはみ出せないため端側に押し出す。
          - '中心に合わせる' (3, デフォルト): リブ位置から両側に押し出す ([y - t/2, y + t/2])。
                                           根リブは端に、端リブは根に押し出す。
        """
        is_center = wing_type in ('Center', '中央', 'center', 'Center (中央)')

        if is_center:
            is_left_tip = (rib_index == 0)
            is_right_tip = (rib_index == total_ribs - 1)
            is_center_rib = (abs(y_local) < 1e-3)

            if is_left_tip:
                # 左翼端: 外側にはみ出せないため、根（中央+Y方向）へ押し出す
                return y_local, y_local + thickness
            elif is_right_tip:
                # 右翼端: 外側にはみ出せないため、根（中央-Y方向）へ押し出す
                return y_local - thickness, y_local
            elif is_center_rib:
                # 中央リブ: 左右対称に中心振り分け
                return -thickness / 2.0, thickness / 2.0
            else:
                if align_mode == '根に合わせる':
                    if y_local > 0:
                        return y_local, y_local + thickness
                    else:
                        return y_local - thickness, y_local
                elif align_mode == '端に合わせる':
                    if y_local > 0:
                        return y_local - thickness, y_local
                    else:
                        return y_local, y_local + thickness
                else:
                    return y_local - thickness / 2.0, y_local + thickness / 2.0
        else:
            is_root = (rib_index == 0)
            is_tip = (rib_index == total_ribs - 1)

            if is_root:
                # 根リブ: 根側にはみ出せないため端側に押し出す
                return y_local, y_local + thickness
            elif is_tip:
                # 端リブ: 端側にはみ出せないため根側に押し出す
                return y_local - thickness, y_local
            else:
                if align_mode == '根に合わせる':
                    return y_local, y_local + thickness
                elif align_mode == '端に合わせる':
                    return y_local - thickness, y_local
                else:
                    return y_local - thickness / 2.0, y_local + thickness / 2.0

    @staticmethod
    def get_rib_thickness_at_index(
        p: Dict[str, Any],
        rib_index: int,
        total_ribs: int,
        y_local: Optional[float] = None,
    ) -> float:
        """リブ位置に応じたリブ厚を返す（翼根/翼端エンドリブの個別設定に対応、未設定時は rib_thick）。"""
        try:
            t_std = float(p.get('rib_thick', 5.0) or 5.0)
        except (ValueError, TypeError):
            t_std = 5.0

        wing_type = p.get('wing_type', 'Right')
        is_center = wing_type in ('Center', '中央', 'center', 'Center (中央)')
        if is_center:
            is_tip = (rib_index == 0) or (total_ribs > 0 and rib_index == total_ribs - 1)
            if y_local is None:
                y_pos_list = p.get('y_positions', [])
                y_val = float(y_pos_list[rib_index]) if 0 <= rib_index < len(y_pos_list) else 1.0
            else:
                y_val = float(y_local)
            is_root = abs(y_val) < 1e-3
        else:
            is_root = (rib_index == 0)
            is_tip = (total_ribs > 0 and rib_index == total_ribs - 1)

        def _opt_pos(val) -> Optional[float]:
            if val in (None, ''):
                return None
            try:
                f = float(val)
                return f if f > 0.0 else None
            except (ValueError, TypeError):
                return None

        if is_root:
            v = _opt_pos(p.get('root_rib_thick'))
            if v is not None:
                return v
        if is_tip:
            v = _opt_pos(p.get('tip_rib_thick'))
            if v is not None:
                return v
        return t_std

    @staticmethod
    def get_carbon_rib_extrude_range(
        y_local: float,
        rib_index: int,
        total_ribs: int,
        t_rib: float,
        c_thick: float,
        align_mode: str = '中心に合わせる',
        wing_type: str = 'Right',
        loc: str = 'root',
        pos: str = 'rootside',
    ) -> Tuple[float, float]:
        """通常リブの押し出し区間と表裏配置 (rootside/tipside, 互換: inner/outer) からカーボンリブの実際の押し出し区間 [y_s, y_e] を返す。"""
        y_std_start, y_std_end = RibGeneratorEngine.get_rib_extrude_range(
            y_local, rib_index, total_ribs, t_rib, align_mode, wing_type
        )
        is_center = wing_type in ('Center', '中央', 'center', 'Center (中央)')
        pos_l = str(pos or 'rootside').lower()
        if pos_l in ('rootside', 'tipside'):
            if is_center and y_local < -1e-3:
                # 中央翼の左半翼 (Y < 0): 翼根側 (Y=0方向) は +Y 端、翼端側は -Y 端
                y_3d = y_std_end if pos_l == 'rootside' else (y_std_start - c_thick)
            else:
                # 通常翼・中央翼右半翼 (Y >= 0): 翼根側 (Y=0方向) は -Y 端、翼端側は +Y 端
                y_3d = (y_std_start - c_thick) if pos_l == 'rootside' else y_std_end
            return y_3d, y_3d + c_thick
        # Legacy inner/outer compatibility
        if is_center and rib_index == 0:
            y_3d = y_std_end if pos_l == 'inner' else (y_std_start - c_thick)
        elif is_center and rib_index == total_ribs - 1:
            y_3d = (y_std_start - c_thick) if pos_l == 'inner' else y_std_end
        elif loc == 'root':
            y_3d = y_std_end if pos_l == 'inner' else (y_std_start - c_thick)
        elif loc == 'tip':
            y_3d = (y_std_start - c_thick) if pos_l == 'inner' else y_std_end
        else:
            y_3d = y_std_end if pos_l == 'inner' else (y_std_start - c_thick)
        return y_3d, y_3d + c_thick

    @staticmethod
    def get_te_balsa_extrude_range(
        y_local: float,
        rib_index: int,
        total_ribs: int,
        t_rib: float,
        balsa_thick: float,
        align_mode: str = '中心に合わせる',
        wing_type: str = 'Right',
        side: str = 'rootside',
    ) -> Tuple[float, float]:
        """通常リブの押し出し区間とサンドイッチ側 (rootside/tipside) から後縁バルサの実押し出し区間 [y_s, y_e] を返す。"""
        y_std_start, y_std_end = RibGeneratorEngine.get_rib_extrude_range(
            y_local, rib_index, total_ribs, t_rib, align_mode, wing_type
        )
        is_center = wing_type in ('Center', '中央', 'center', 'Center (中央)')
        side_l = str(side or 'rootside').lower()
        if is_center and y_local < -1e-3:
            y_3d = y_std_end if side_l == 'rootside' else (y_std_start - balsa_thick)
        else:
            y_3d = (y_std_start - balsa_thick) if side_l == 'rootside' else y_std_end
        return y_3d, y_3d + balsa_thick

    def generate_te_balsa_side_at_y(
        self,
        p: Dict[str, Any],
        y_local: float,
        rib_index: int,
        side: str = 'rootside',
    ) -> Tuple[Any, List[Any], Any, float, float]:
        """指定した側 (rootside/tipside) の押し出し中心断面における後縁バルサ形状 (pts, holes, c_m, y_s, y_e) を生成する。"""
        y_list = p.get('y_positions', [])
        total_ribs = len(y_list)
        t_rib = self.get_rib_thickness_at_index(p, rib_index, total_ribs, y_local)
        balsa_thick = float(p.get('te_balsa_thick', 1.0) or 1.0)
        y_s, y_e = self.get_te_balsa_extrude_range(
            y_local, rib_index, total_ribs, t_rib, balsa_thick,
            p.get('rib_extrude_align', '中心に合わせる'),
            p.get('wing_type', 'Right'),
            side=side,
        )
        p_fast = dict(p)
        p_fast['fast_mode'] = True
        res = self.generate_rib_at_y(
            p_fast, y_local, rib_index, balsa_thick,
            is_carbon=False,
            extrude_range_override=(y_s, y_e),
        )
        pts = getattr(res, 'te_balsa_pts', None)
        holes = getattr(res, 'te_balsa_holes', None) or []
        return pts, holes, res.c_m, y_s, y_e

    @staticmethod
    def get_jig_extrude_range(jy_local: float, thickness: float,
                               align_mode: str = '中心に合わせる', wing_type: str = 'Right',
                               span_min: float = -1e9, span_max: float = 1e9) -> Tuple[float, float]:
        """
        ジグの配置位置 jy_local と厚み thickness から、押し出し区間 [y_start, y_end] を計算する。
        """
        is_center = wing_type in ('Center', '中央', 'center', 'Center (中央)')

        if is_center:
            is_center_jig = (abs(jy_local) < 1e-3)
            if is_center_jig:
                y_s, y_e = -thickness / 2.0, thickness / 2.0
            elif align_mode == '根に合わせる':
                if jy_local > 0:
                    y_s, y_e = jy_local, jy_local + thickness
                else:
                    y_s, y_e = jy_local - thickness, jy_local
            elif align_mode == '端に合わせる':
                if jy_local > 0:
                    y_s, y_e = jy_local - thickness, jy_local
                else:
                    y_s, y_e = jy_local, jy_local + thickness
            else:
                y_s, y_e = jy_local - thickness / 2.0, jy_local + thickness / 2.0
        else:
            if align_mode == '根に合わせる':
                y_s, y_e = jy_local, jy_local + thickness
            elif align_mode == '端に合わせる':
                y_s, y_e = jy_local - thickness, jy_local
            else:
                y_s, y_e = jy_local - thickness / 2.0, jy_local + thickness / 2.0

        if y_s < span_min:
            y_s, y_e = span_min, span_min + thickness
        if y_e > span_max:
            y_s, y_e = span_max - thickness, span_max

        return y_s, y_e

    @staticmethod
    def get_main_spar_dia_at_y(p: Dict[str, Any], y: float) -> Tuple[float, float]:
        """
        根リブ基準の Y 座標における主桁外径 (dh, dv) を線形補間/補外して計算する。
        - y = 0.0 (翼根): dh_root, dv_root
        - y = wing_span (翼端): dh_tip, dv_tip
        - y < 0 (接合部領域): 翼根〜翼端と同じ傾きで補外 (extrapolation)
        - Center 翼: y = 0.0 が中央 (翼根)、y = ±wing_span/2 が翼端
        """
        is_center = p.get('wing_type') in ('Center', '中央', 'center', 'Center (中央)')
        span = float(p.get('wing_span', 0.0) or 0.0)

        dh_root = float(p.get('spar_hole_dia_root', p.get('spar_hole_dia', 0.0)) or 0.0)
        dh_tip = float(p.get('spar_hole_dia_tip', 0.0) or 0.0)
        if dh_tip <= 0:
            dh_tip = dh_root

        dv_root = float(p.get('spar_hole_dv_root', p.get('spar_hole_dv', 0.0)) or 0.0)
        if dv_root <= 0:
            dv_root = dh_root
        dv_tip = float(p.get('spar_hole_dv_tip', 0.0) or 0.0)
        if dv_tip <= 0:
            if (p.get('spar_hole_dv_root', 0.0) or 0.0) > 0 or (p.get('spar_hole_dv', 0.0) or 0.0) > 0:
                dv_tip = dv_root
            else:
                dv_tip = dh_tip

        if span <= 1e-6:
            return dh_root, dv_root

        if is_center:
            half_span = span / 2.0
            t = abs(y) / half_span if half_span > 0 else 0.0
        else:
            # 根リブ基準: y=0 で t=0, y=span で t=1.0
            # y < 0 (接合部) では t < 0 となり、同じ傾きで線形補外される
            t = y / span

        dh = dh_root + (dh_tip - dh_root) * t
        dv = dv_root + (dv_tip - dv_root) * t
        return dh, dv

    @staticmethod
    def get_plank_thickness_at_y(p: Dict[str, Any], y: float, default_thick: float = 3.0) -> float:
        """
        後方互換用：プランクの代表厚さ (mm) を返す。
        """
        plank_zones = p.get('plank_zones')
        if plank_zones:
            active = [z for z in plank_zones if z.get('act', True)]
            if active:
                return max(float(z.get('thick', default_thick) or 0.0) for z in active)
        return float(p.get('plank_thick', default_thick) or default_thick)

    @staticmethod
    def get_effective_connectors(p: Dict[str, Any]) -> List[Tuple[float, str, bool]]:
        """
        有効なコネクタ一覧 [(y_c, conn_type, is_neg_side), ...] を返す。
        中央翼 (Center) で片側 (y > 0) に指定されたコネクタは両側 (+y, -y) へミラー展開し、
        負側 (y < 0) や 0 の明示指定はそのまま保持する（2D平面形・3Dモデル共通）。
        """
        is_center = p.get('wing_type') in ('Center', '中央', 'center', 'Center (中央)')
        cutoff_act = bool(p.get('rear_spar_cutoff_act', False))
        try:
            y_co = float(p.get('rear_spar_cutoff_start', 500.0) or 500.0)
            y_cn = float(p.get('rear_spar_main_conn', 800.0) or 800.0)
        except (ValueError, TypeError):
            y_co, y_cn = 500.0, 800.0
        span = float(p.get('wing_span', 0.0) or 0.0)
        span_limit = (span / 2.0) if is_center else span

        raw_list = list(p.get('connectors') or [])
        if not raw_list:
            for c_idx in range(1, 5):
                yv = p.get(f'conn{c_idx}_y', None)
                if yv not in (None, ''):
                    try:
                        raw_list.append((float(yv), str(p.get(f'conn{c_idx}_type', 'V(root-up)') or 'V(root-up)')))
                    except (ValueError, TypeError):
                        pass

        parsed: List[Tuple[float, str]] = []
        for item in raw_list:
            if not item or len(item) < 2 or item[0] in (None, ''):
                continue
            try:
                y_val = float(item[0])
            except (ValueError, TypeError):
                continue
            if not is_center and y_val <= 0.0:
                continue
            if span_limit > 0 and abs(y_val) > span_limit + 1e-6:
                continue
            if cutoff_act and y_co < y_cn and abs(y_val) > y_cn + 1e-6:
                continue
            parsed.append((y_val, str(item[1] or 'V(root-up)')))

        out: List[Tuple[float, str, bool]] = []
        explicit_ys = [y for y, _ in parsed]
        for y_val, c_type in parsed:
            out.append((y_val, c_type, y_val < 0.0))
            if is_center and y_val > 1e-6:
                if not any(abs(ey + y_val) < 1e-4 for ey in explicit_ys):
                    out.append((-y_val, c_type, True))
        return out

    @staticmethod
    def get_effective_diag_spars(p: Dict[str, Any]) -> List[Tuple[int, float, float]]:
        """
        有効な斜めコネクタ (diag1 / diag2) 一覧 [(diag_idx, Y_m, Y_r), ...] を返す。
        中央翼 (Center) で片側 (Y_m >= 0 かつ Y_r >= 0) に指定されたものは両側 (+, -) へミラー展開し、
        負側を含む明示指定はそのまま保持する（リブ穴・ジグ・2D平面形・3Dモデル共通）。
        """
        is_center = p.get('wing_type') in ('Center', '中央', 'center', 'Center (中央)')
        cutoff_act = bool(p.get('rear_spar_cutoff_act', False))
        try:
            y_co = float(p.get('rear_spar_cutoff_start', 500.0) or 500.0)
            y_cn = float(p.get('rear_spar_main_conn', 800.0) or 800.0)
        except (ValueError, TypeError):
            y_co, y_cn = 500.0, 800.0

        raw_diags: List[Tuple[int, float, float]] = []
        for idx in (1, 2):
            if not bool(p.get(f'diag{idx}_active', False)):
                continue
            try:
                ym = float(p.get(f'diag{idx}_y_main', 0.0) or 0.0)
                yr = float(p.get(f'diag{idx}_y_rear', 0.0) or 0.0)
            except (ValueError, TypeError):
                continue
            if abs(yr - ym) <= 1e-6:
                continue
            if cutoff_act and y_co < y_cn and abs(yr) > y_cn + 1e-6:
                continue
            raw_diags.append((idx, ym, yr))

        out: List[Tuple[int, float, float]] = []
        for idx, ym, yr in raw_diags:
            out.append((idx, ym, yr))
            if is_center and ym >= -1e-6 and yr >= -1e-6 and max(ym, yr) > 1e-6:
                has_mirror = any(
                    abs(oym + ym) < 1e-4 and abs(oyr + yr) < 1e-4
                    for _, oym, oyr in raw_diags
                )
                if not has_mirror:
                    out.append((idx, -ym, -yr))
        return out

    @staticmethod
    def get_effective_xb_zones(p: Dict[str, Any]) -> List[Tuple[float, float, float]]:
        """
        有効な X ブレース区間一覧 [(y_s, y_e, offset), ...] を返す。
        中央翼 (Center) で片側 (y_s >= 0 かつ y_e >= 0) に指定された区間は
        反対側 (-y_e, -y_s, offset) へミラー展開し、負側を含む明示指定はそのまま保持する。
        """
        is_center = p.get('wing_type') in ('Center', '中央', 'center', 'Center (中央)')
        cutoff_act = bool(p.get('rear_spar_cutoff_act', False))
        try:
            y_co = float(p.get('rear_spar_cutoff_start', 500.0) or 500.0)
            y_cn = float(p.get('rear_spar_main_conn', 800.0) or 800.0)
        except (ValueError, TypeError):
            y_co, y_cn = 500.0, 800.0

        parsed: List[Tuple[float, float, float]] = []
        for item in (p.get('xb_zones') or []):
            if not item or len(item) < 3 or item[0] is None or item[1] is None:
                continue
            try:
                y_s = float(item[0])
                y_e = float(item[1])
                off = float(item[2] or 0.0)
            except (ValueError, TypeError):
                continue
            if cutoff_act and y_co < y_cn and (abs(y_s) > y_cn + 1e-6 or abs(y_e) > y_cn + 1e-6):
                continue
            parsed.append((y_s, y_e, off))

        out: List[Tuple[float, float, float]] = []
        for y_s, y_e, off in parsed:
            out.append((y_s, y_e, off))
            if is_center and y_s >= -1e-6 and y_e >= -1e-6 and max(y_s, y_e) > 1e-6:
                has_mirror = any(
                    abs(os_ + y_e) < 1e-4 and abs(oe_ + y_s) < 1e-4
                    for os_, oe_, _ in parsed
                )
                if not has_mirror:
                    out.append((-y_e, -y_s, off))
        return out

    def get_local_params(self, p: Dict[str, Any], y_local: float, y_mid_global: Optional[float] = None) -> Tuple[float, float, float, float, float, float]:
        is_center = p.get('wing_type') in ('Center', '中央', 'center', 'Center (中央)')
        # 根リブ基準: y_local がそのまま根リブからの距離 (Center翼の場合は中心からの距離)
        y_global = y_local
        y_check = y_mid_global if y_mid_global is not None else y_global
        wing_span = float(p.get('wing_span', 0.0) or 0.0)
        chord_root = float(p.get('chord_root', 1000.0) or 1000.0)
        chord_tip = float(p.get('chord_tip', 1000.0) or 1000.0)
        spar_pos_root = float(p.get('spar_pos_root', 30.0) or 30.0)
        spar_pos_tip = float(p.get('spar_pos_tip', 30.0) or 30.0)
        if is_center:
            half_span = wing_span / 2.0 if wing_span > 0 else 1.0
            t = min(max(abs(y_local) / half_span, 0.0), 1.0)
        else:
            t = y_local / wing_span if wing_span > 0 else 0
        chord = max(chord_root * (1 - t) + chord_tip * t, 1.0)  # Prevent extremely small/zero chords
        # Chord-weighted interpolation factor so LE, TE, and blended airfoil surfaces are strictly linear in 3D
        w_foil = (t * chord_tip) / chord
        spar_pct = spar_pos_root * (1 - w_foil) + spar_pos_tip * w_foil
        base_aoa = float(p.get('base_aoa', 0.0) or 0.0)
        washout_root = float(p.get('washout_root', 0.0) or 0.0)
        washout_tip = float(p.get('washout_tip', 0.0) or 0.0)
        washout_exp = float(p.get('washout_exp', 1.0) or 1.0)
        local_washout = washout_root + (washout_tip - washout_root) * (t ** washout_exp)
        # 正の迎角 (base_aoa) からねじり下げ (local_washout) を差し引いた局所幾何迎角
        local_aoa = base_aoa - local_washout
        
        xb_t_list = []
        x_dia = 0.0
        for start, end, offset in self.get_effective_xb_zones(p):
            # Wire 1: Main (start - offset) to Rear (end)
            m1_y = start - offset
            r1_y = end
            if (m1_y <= y_check <= r1_y) or (r1_y <= y_check <= m1_y):
                t1 = (y_check - m1_y) / (r1_y - m1_y) if r1_y != m1_y else 0.5
                xb_t_list.append(t1)
                x_dia = p['xbrace_dia']

            # Wire 2: Main (end + offset) to Rear (start)
            m2_y = end + offset
            r2_y = start
            if (m2_y <= y_check <= r2_y) or (r2_y <= y_check <= m2_y):
                t2 = (y_check - m2_y) / (r2_y - m2_y) if r2_y != m2_y else 0.5
                xb_t_list.append(t2)
                x_dia = p['xbrace_dia']

        return chord, spar_pct, local_aoa, t, xb_t_list, x_dia

    def compute_xbrace_wire_intersections_at_y(self, p: Dict[str, Any], y_check: float) -> List[Tuple[float, float]]:
        """3D Xブレースワイヤー実軌道（export_3d.py と完全一致）と Y=y_check 平面の交点 (dx, dz) を返す。"""
        eff_xb_zones = self.get_effective_xb_zones(p)
        if not eff_xb_zones:
            return []
        r_conn = float(p.get('rear_spar_dia', 0.0) or 0.0) / 2.0
        wire_radius = float(p.get('xbrace_wire_dia', 2.0) or 2.0) / 2.0
        eff_conns = self.get_effective_connectors(p)

        is_center = p.get('wing_type') in ('Center', '中央', 'center', 'Center (中央)')
        wing_span = float(p.get('wing_span', 0.0) or 0.0)
        half_span = (wing_span / 2.0 if wing_span > 0 else 1.0) if is_center else (wing_span if wing_span > 0 else 1.0)
        base_aoa = float(p.get('base_aoa', 0.0) or 0.0)
        s_th = math.radians(-base_aoa)
        cs_s, sn_s = math.cos(s_th), math.sin(s_th)

        rdx_r = p.get('rear_spar_dx_root'); rdx_r = p.get('rear_spar_dx') if rdx_r is None else rdx_r
        rdx_t = p.get('rear_spar_dx_tip');  rdx_t = p.get('rear_spar_dx') if rdx_t is None else rdx_t
        rdy_r = p.get('rear_spar_dy_root'); rdy_r = p.get('rear_spar_dy') if rdy_r is None else rdy_r
        rdy_t = p.get('rear_spar_dy_tip');  rdy_t = p.get('rear_spar_dy') if rdy_t is None else rdy_t
        if None in (rdx_r, rdx_t, rdy_r, rdy_t):
            return []
        rdx_r, rdx_t, rdy_r, rdy_t = float(rdx_r), float(rdx_t), float(rdy_r), float(rdy_t)

        def rear_pt_at(yv):
            t = min(max(abs(yv) / half_span, 0.0), 1.0) if is_center else (yv / half_span)
            dx = rdx_r * (1.0 - t) + rdx_t * t
            dy = rdy_r * (1.0 - t) + rdy_t * t
            return np.array([dx * cs_s - dy * sn_s, float(yv), dx * sn_s + dy * cs_s], dtype=float)

        def find_nearest_conn(y_target):
            best = None
            best_d = 3.0 * r_conn + wire_radius + 5.0
            for cy, ctype, is_neg in eff_conns:
                d = abs(float(cy) - float(y_target))
                if d <= best_d:
                    best_d = d
                    best = (float(cy), str(ctype), bool(is_neg))
            return best

        def closest_on_main(dh_val, dv_val, tx, tz):
            a_m = max(dh_val / 2.0 + wire_radius, 1e-6)
            b_m = max(dv_val / 2.0 + wire_radius, 1e-6)
            if abs(a_m - b_m) < 1e-9:
                dm = math.hypot(tx, tz)
                return (a_m * tx / dm, a_m * tz / dm) if dm > 1e-9 else (a_m, 0.0)
            th = math.atan2(tz / b_m, tx / a_m)
            for _ in range(16):
                st, ct_v = math.sin(th), math.cos(th)
                g = (b_m * b_m - a_m * a_m) * st * ct_v + a_m * tx * st - b_m * tz * ct_v
                gp = (b_m * b_m - a_m * a_m) * (ct_v * ct_v - st * st) + a_m * tx * ct_v + b_m * tz * st
                if abs(gp) < 1e-12:
                    break
                step = max(-0.5, min(0.5, g / gp))
                th -= step
                if abs(step) < 1e-12:
                    break
            return a_m * math.cos(th), b_m * math.sin(th)

        hits = []
        for y_s, y_e, offset in eff_xb_zones:
            y_m_s = y_s - offset
            y_m_e = y_e + offset
            # Quick spanwise reject
            in1 = (y_m_s <= y_check <= y_e) or (y_e <= y_check <= y_m_s)
            in2 = (y_m_e <= y_check <= y_s) or (y_s <= y_check <= y_m_e)
            if not (in1 or in2):
                continue

            p_rear_s = rear_pt_at(y_s)
            p_rear_e = rear_pt_at(y_e)
            rear_attach = []
            for y_end, p_r_end in ((y_s, p_rear_s), (y_e, p_rear_e)):
                nearest = find_nearest_conn(y_end)
                if nearest is not None:
                    cy, ctype, is_neg_side = nearest
                    p_rc = rear_pt_at(cy)
                    x_wrap = float(p_rc[0]) - r_conn - wire_radius * 2.5
                    if ctype.startswith("V"):
                        s_lower = ctype.lower()
                        inner_up = not ("root-down" in s_lower or "in-down" in s_lower or "out-up" in s_lower)
                        y_in = (cy + r_conn) if is_neg_side else (cy - r_conn)
                        y_out = (cy - r_conn) if is_neg_side else (cy + r_conn)
                        y_up = y_in if inner_up else y_out
                        y_dn = y_out if inner_up else y_in
                        _, dv_up = self.get_main_spar_dia_at_y(p, y_up)
                        _, dv_dn = self.get_main_spar_dia_at_y(p, y_dn)
                        p_r_up = rear_pt_at(y_up)
                        p_r_dn = rear_pt_at(y_dn)
                        t_u = (x_wrap - float(p_r_up[0])) / (-float(p_r_up[0])) if abs(float(p_r_up[0])) > 1e-6 else 0.0
                        t_d = (x_wrap - float(p_r_dn[0])) / (-float(p_r_dn[0])) if abs(float(p_r_dn[0])) > 1e-6 else 0.0
                        z_u = float(p_r_up[2]) + t_u * ((dv_up / 2.0 - r_conn) - float(p_r_up[2]))
                        z_d = float(p_r_dn[2]) + t_d * ((-dv_dn / 2.0 + r_conn) - float(p_r_dn[2]))
                        rear_attach.append(np.array([x_wrap, float(p_r_end[1]), max(z_u, z_d) + r_conn + wire_radius], dtype=float))
                    else:
                        _, dv_c = self.get_main_spar_dia_at_y(p, cy)
                        p_end_dn = np.array([0.0, cy, -dv_c / 2.0 + r_conn], dtype=float)
                        vp = p_rc - p_end_dn
                        vl = float(np.linalg.norm(vp))
                        up = vp / vl if vl > 1e-6 else np.array([1.0, 0.0, 0.0])
                        cw = p_rc - up * (r_conn + wire_radius * 2.5)
                        rear_attach.append(np.array([cw[0], float(p_r_end[1]), cw[2] + r_conn + wire_radius], dtype=float))
                else:
                    ve = p_r_end - np.array([0.0, p_r_end[1], 0.0])
                    vl = float(np.linalg.norm(ve))
                    ue = ve / vl if vl > 1e-6 else np.array([1.0, 0.0, 0.0])
                    cw = p_r_end - ue * (r_conn + wire_radius * 2.5)
                    rear_attach.append(np.array([cw[0], float(p_r_end[1]), cw[2] + r_conn + wire_radius], dtype=float))

            p_c1, p_c2 = rear_attach[1], rear_attach[0]
            if in1:
                dh_s, dv_s = self.get_main_spar_dia_at_y(p, y_m_s)
                mx1, mz1 = closest_on_main(dh_s, dv_s, float(p_c1[0]), float(p_c1[2]))
                p_m1 = np.array([mx1, y_m_s, mz1], dtype=float)
                t1 = (y_check - y_m_s) / (p_c1[1] - y_m_s) if abs(p_c1[1] - y_m_s) > 1e-6 else 0.5
                wp = p_m1 + t1 * (p_c1 - p_m1)
                hits.append((float(wp[0]), float(wp[2])))
            if in2:
                dh_e, dv_e = self.get_main_spar_dia_at_y(p, y_m_e)
                mx2, mz2 = closest_on_main(dh_e, dv_e, float(p_c2[0]), float(p_c2[2]))
                p_m2 = np.array([mx2, y_m_e, mz2], dtype=float)
                t2 = (y_check - y_m_e) / (p_c2[1] - y_m_e) if abs(p_c2[1] - y_m_e) > 1e-6 else 0.5
                wp = p_m2 + t2 * (p_c2 - p_m2)
                hits.append((float(wp[0]), float(wp[2])))
        return hits

    def generate_rib_at_y(self, p: Dict[str, Any], y_local: float, rib_index: int, thickness: float, is_carbon: bool = False, te_cut_override: float = None, extrude_range_override: Optional[Tuple[float, float]] = None) -> Tuple[Any, ...]:
        is_center = p.get('wing_type') in ('Center', '中央', 'center', 'Center (中央)')
        wing_type = p.get('wing_type', 'Right')
        total_ribs = len(p.get('y_positions', []))

        # 押し出し基準モードの取得 (根リブ基準: y_local_s, y_local_e がそのまま根リブ基準の区間)
        align_mode = p.get('rib_extrude_align', '中心に合わせる')
        if extrude_range_override is not None:
            y_local_s, y_local_e = float(extrude_range_override[0]), float(extrude_range_override[1])
            if y_local_s > y_local_e:
                y_local_s, y_local_e = y_local_e, y_local_s
        else:
            y_local_s, y_local_e = self.get_rib_extrude_range(y_local, rib_index, total_ribs, thickness, align_mode, wing_type)
        y_global_s = y_local_s
        y_global_e = y_local_e
        y_global_mid = (y_global_s + y_global_e) / 2.0
        y_global = y_global_mid

        # 押出し基準にかかわらず、リブ中心位置 y_global_mid でブレース・桁・空力断面を統一評価する
        chord, spar_pct, washout, blend, xb_t_list, x_dia = self.get_local_params(p, y_global_mid, y_mid_global=y_global_mid)
        angle = p['truss_angles_dict'].get(rib_index, p['base_truss_angle'])
        if is_center:
            is_tip = (rib_index == 0) or (rib_index == len(p['y_positions']) - 1)
            is_root = abs(y_local) < 1e-3
        else:
            is_root, is_tip = (rib_index == 0), (rib_index == len(p['y_positions']) - 1)
        
        active_margin = p['margin_outer_edge'] if is_root or is_tip else p['margin_outer']
        active_beam = p['edge_beam_width'] if is_root or is_tip else p['beam_width']
        
        b1 = p['root_bolt1'] if is_root else (p['tip_bolt1'] if is_tip else (0,0,-1.0))
        b2 = p['root_bolt2'] if is_root else (p['tip_bolt2'] if is_tip else (0,0,-1.0))
        if None in b1: b1 = (0.0, 0.0, -1.0)
        if None in b2: b2 = (0.0, 0.0, -1.0)

        te_cut_val = float(te_cut_override if te_cut_override is not None else p.get('te_cut', 0.0))

        diag_params = []
        for _, d_ym, d_yr in self.get_effective_diag_spars(p):
            lo_d, hi_d = min(d_ym, d_yr), max(d_ym, d_yr)
            if lo_d <= y_global_e and y_global_s <= hi_d:
                Y1 = max(lo_d, min(hi_d, y_global_s))
                Y2 = max(lo_d, min(hi_d, y_global_e))
                t1 = (Y1 - d_ym) / (d_yr - d_ym)
                t2 = (Y2 - d_ym) / (d_yr - d_ym)
                diag_params.append({'t1': t1, 't2': t2, 'R': p['rear_spar_dia'] / 2.0, 't': thickness})

        # Calculate interpolated positions for spars
        front_dx_root = p.get('front_spar_dx_root')
        if front_dx_root is None: front_dx_root = p.get('front_spar_dx')
        front_dx_tip = p.get('front_spar_dx_tip')
        if front_dx_tip is None: front_dx_tip = p.get('front_spar_dx')
        front_dy_root = p.get('front_spar_dy_root')
        if front_dy_root is None: front_dy_root = p.get('front_spar_dy')
        front_dy_tip = p.get('front_spar_dy_tip')
        if front_dy_tip is None: front_dy_tip = p.get('front_spar_dy')
        
        if None in (front_dx_root, front_dx_tip, front_dy_root, front_dy_tip):
            p['front_spar_dia'] = -1.0
            front_dx_root = front_dx_tip = front_dy_root = front_dy_tip = 0.0
        else:
            try:
                front_dx_root = float(front_dx_root)
                front_dx_tip = float(front_dx_tip)
                front_dy_root = float(front_dy_root)
                front_dy_tip = float(front_dy_tip)
            except (ValueError, TypeError):
                p['front_spar_dia'] = -1.0
                front_dx_root = front_dx_tip = front_dy_root = front_dy_tip = 0.0

        front_dx = front_dx_root * (1 - blend) + front_dx_tip * blend
        front_dy = front_dy_root * (1 - blend) + front_dy_tip * blend

        front2_dx_root = p.get('front_spar2_dx_root')
        if front2_dx_root is None: front2_dx_root = p.get('front_spar2_dx')
        front2_dx_tip = p.get('front_spar2_dx_tip')
        if front2_dx_tip is None: front2_dx_tip = p.get('front_spar2_dx')
        front2_dy_root = p.get('front_spar2_dy_root')
        if front2_dy_root is None: front2_dy_root = p.get('front_spar2_dy')
        front2_dy_tip = p.get('front_spar2_dy_tip')
        if front2_dy_tip is None: front2_dy_tip = p.get('front_spar2_dy')
        try:
            front2_dia_val = float(p.get('front_spar2_dia', -1.0))
        except (ValueError, TypeError):
            front2_dia_val = -1.0
        if front2_dia_val <= 0 or None in (front2_dx_root, front2_dx_tip, front2_dy_root, front2_dy_tip):
            front2_dia_val = -1.0
            front2_dx = front2_dy = 0.0
        else:
            try:
                front2_dx = float(front2_dx_root) * (1 - blend) + float(front2_dx_tip) * blend
                front2_dy = float(front2_dy_root) * (1 - blend) + float(front2_dy_tip) * blend
            except (ValueError, TypeError):
                front2_dia_val = -1.0
                front2_dx = front2_dy = 0.0

        rear_dx_root = p.get('rear_spar_dx_root')
        if rear_dx_root is None: rear_dx_root = p.get('rear_spar_dx')
        rear_dx_tip = p.get('rear_spar_dx_tip')
        if rear_dx_tip is None: rear_dx_tip = p.get('rear_spar_dx')
        rear_dy_root = p.get('rear_spar_dy_root')
        if rear_dy_root is None: rear_dy_root = p.get('rear_spar_dy')
        rear_dy_tip = p.get('rear_spar_dy_tip')
        if rear_dy_tip is None: rear_dy_tip = p.get('rear_spar_dy')

        if None in (rear_dx_root, rear_dx_tip, rear_dy_root, rear_dy_tip):
            p['rear_spar_dia'] = -1.0
            rear_dx_root = rear_dx_tip = rear_dy_root = rear_dy_tip = 0.0
        else:
            try:
                rear_dx_root = float(rear_dx_root)
                rear_dx_tip = float(rear_dx_tip)
                rear_dy_root = float(rear_dy_root)
                rear_dy_tip = float(rear_dy_tip)
            except (ValueError, TypeError):
                p['rear_spar_dia'] = -1.0
                rear_dx_root = rear_dx_tip = rear_dy_root = rear_dy_tip = 0.0

        rear_dx = rear_dx_root * (1 - blend) + rear_dx_tip * blend
        rear_dy = rear_dy_root * (1 - blend) + rear_dy_tip * blend
        
        rear_dia = p['rear_spar_dia']
        cutoff_y_limit = None
        base_aoa_s = float(p.get('base_aoa', 0.0) or 0.0)
        s_theta_s = np.radians(-base_aoa_s)
        R_spar_s = np.array([[np.cos(s_theta_s), -np.sin(s_theta_s)], [np.sin(s_theta_s), np.cos(s_theta_s)]])
        if p.get('rear_spar_cutoff_act', False):
            try:
                y_start_cutoff = float(p.get('rear_spar_cutoff_start', 500.0))
            except (ValueError, TypeError):
                y_start_cutoff = 500.0
            try:
                y_conn = float(p.get('rear_spar_main_conn', 800.0))
            except (ValueError, TypeError):
                y_conn = 800.0

            if y_start_cutoff < y_conn:
                y_positions = p.get('y_positions', [])
                cutoff_y_locals = [y for y in y_positions if y <= y_start_cutoff]
                if cutoff_y_locals:
                    last_y_local = cutoff_y_locals[-1]
                    y_start_actual = last_y_local
                    _, _, _, last_blend, _, _ = self.get_local_params(p, last_y_local)
                    rdx_s = rear_dx_root * (1 - last_blend) + rear_dx_tip * last_blend
                    rdy_s = rear_dy_root * (1 - last_blend) + rear_dy_tip * last_blend
                    delta_s = np.array([rdx_s, rdy_s]).dot(R_spar_s.T)
                    X_start = delta_s[0]
                    Z_start = delta_s[1]
                else:
                    y_start_actual = y_start_cutoff
                    _, _, _, last_blend, _, _ = self.get_local_params(p, max(0.0, y_start_cutoff))
                    rdx_s = rear_dx_root * (1 - last_blend) + rear_dx_tip * last_blend
                    rdy_s = rear_dy_root * (1 - last_blend) + rear_dy_tip * last_blend
                    delta_s = np.array([rdx_s, rdy_s]).dot(R_spar_s.T)
                    X_start = delta_s[0]
                    Z_start = delta_s[1]
                cutoff_y_limit = y_start_actual

                if y_global_mid > y_start_actual:
                    rear_dia = -1.0
                    rear_dx = 0.0
                    rear_dy = 0.0

                    # 打ち切り区間（y_start_actual < y_global < y_conn）に位置するリブには斜めリアスパ穴とトラス回避を生成
                    if y_global_s < y_conn and y_global_e > y_start_actual and p.get('rear_spar_dia', 0.0) > 0 and y_conn > y_start_actual:
                        Y1 = max(y_start_actual, min(y_conn, y_global_s))
                        Y2 = max(y_start_actual, min(y_conn, y_global_e))

                        alpha1 = (y_conn - Y1) / (y_conn - y_start_actual)
                        alpha2 = (y_conn - Y2) / (y_conn - y_start_actual)

                        dh_conn, _ = self.get_main_spar_dia_at_y(p, y_conn)
                        r_main_conn = dh_conn / 2.0
                        norm_xz = float(np.hypot(X_start, Z_start))
                        X_conn = (X_start / norm_xz * r_main_conn) if norm_xz > 1e-6 else r_main_conn
                        Z_conn = (Z_start / norm_xz * r_main_conn) if norm_xz > 1e-6 else 0.0

                        rel_C1 = (alpha1 * X_start + (1.0 - alpha1) * X_conn, alpha1 * Z_start + (1.0 - alpha1) * Z_conn)
                        rel_C2 = (alpha2 * X_start + (1.0 - alpha2) * X_conn, alpha2 * Z_start + (1.0 - alpha2) * Z_conn)

                        diag_params.append({
                            'rel_C1': rel_C1,
                            'rel_C2': rel_C2,
                            'R': p['rear_spar_dia'] / 2.0,
                            't': thickness
                        })


        rear_rel_C1 = None
        rear_rel_C2 = None
        rear_slot_thick = 0.0
        if rear_dia > 0 and (abs(rear_dx_tip - rear_dx_root) > 1e-6 or abs(rear_dy_tip - rear_dy_root) > 1e-6):
            y_r_s, y_r_e = y_global_s, y_global_e
            if cutoff_y_limit is not None:
                y_r_s = min(y_r_s, cutoff_y_limit)
                y_r_e = min(y_r_e, cutoff_y_limit)
            if is_center and y_r_s < 0.0 < y_r_e:
                y_r_s = 0.0
                y_r_e = max(abs(y_global_s), abs(y_global_e))
            rear_slot_thick = abs(y_r_e - y_r_s)
            if rear_slot_thick > 1e-5:
                def _rel_rear_at_y(y_val: float) -> Tuple[float, float]:
                    _, _, _, b_val, _, _ = self.get_local_params(p, y_val, y_mid_global=y_val)
                    rdx_v = rear_dx_root * (1.0 - b_val) + rear_dx_tip * b_val
                    rdy_v = rear_dy_root * (1.0 - b_val) + rear_dy_tip * b_val
                    d_v = np.array([rdx_v, rdy_v]).dot(R_spar_s.T)
                    return (float(d_v[0]), float(d_v[1]))
                rear_rel_C1 = _rel_rear_at_y(y_r_s)
                rear_rel_C2 = _rel_rear_at_y(y_r_e)

        te_balsa_act = p.get('te_balsa_act', False)
        main_spar_balsa_act = bool(p.get('main_spar_balsa_act', False)) and not is_carbon
        rear_spar_balsa_act = bool(p.get('rear_spar_balsa_act', False)) and not is_carbon
        if te_balsa_act or main_spar_balsa_act or rear_spar_balsa_act:
            def _is_act(val):
                if isinstance(val, bool): return val
                if isinstance(val, (int, float)): return val != 0
                if isinstance(val, str): return val.strip().lower() in ('true', '1', 'yes')
                return False

            root_carbon_active = (
                _is_act(p.get('cr_root_in_act')) or
                _is_act(p.get('cr_root_out_act')) or
                any(c.get('loc') == 'root' and _is_act(c.get('act')) for c in p.get('carbon_rib_configs', []))
            )
            tip_carbon_active = (
                _is_act(p.get('cr_tip_in_act')) or
                _is_act(p.get('cr_tip_out_act')) or
                any(c.get('loc') == 'tip' and _is_act(c.get('act')) for c in p.get('carbon_rib_configs', []))
            )

            if (is_root and root_carbon_active) or (is_tip and tip_carbon_active):
                te_balsa_act = False
                main_spar_balsa_act = False
                rear_spar_balsa_act = False

        dh_local, dv_local = self.get_main_spar_dia_at_y(p, y_global_mid)
        stepped_act = p.get('plank_stepped_act', False)
        if isinstance(stepped_act, str):
            stepped_act = stepped_act.strip().lower() in ('true', '1', 'yes')
        plank_zones = p.get('plank_zones')
        active_zones = self.resolve_plank_zones(plank_zones, float(p.get('plank_thick', 3.0) or 3.0)) if (stepped_act and plank_zones) else []
        if active_zones:
            p_start = min(z['start'] for z in active_zones)
            p_end = max(z['end'] for z in active_zones)
            p_thick = max(z['thick'] for z in active_zones)
        else:
            p_start = float(p.get('plank_start', -10.0))
            p_end = float(p.get('plank_end', 65.0))
            p_thick = float(p.get('plank_thick', 3.0))

        chord_tip_val = float(p.get('chord_tip', chord) or chord)
        airfoil_blend = (blend * chord_tip_val) / max(chord, 1.0)
        params_obj = RibParameters(
            file1=p['file1'], file2=p['file2'], blend_ratio=airfoil_blend, chord=chord, spar_pct=spar_pct, washout_deg=washout,
            spar_hole_dia=dh_local, spar_hole_dv=dv_local, rear_dx=rear_dx, rear_dy=rear_dy, rear_dia=rear_dia,
            front_dx=front_dx, front_dy=front_dy, front_dia=p['front_spar_dia'],
            front2_dx=front2_dx, front2_dy=front2_dy, front2_dia=front2_dia_val,
            truss_angle=angle, truss_front_n=p['truss_front_n'], truss_rear_n=p['truss_rear_n'],
            truss_scale_front_list=[float(x) for x in str(p.get('truss_scale_front', '')).split(',') if x.strip()],
            truss_scale_rear_list=[float(x) for x in str(p.get('truss_scale_rear', '')).split(',') if x.strip()],
            beam_width=active_beam, margin_spar=p['margin_spar'], margin_bolt=p['margin_bolt'], margin_outer=active_margin,
            truss_fillet=p['truss_fillet'], min_hole_dia=p['min_hole_dia'], xb_t_list=xb_t_list, x_dia=x_dia,
            plank_start=p_start, plank_end=p_end,
            plank_part_start=float(p.get('plank_part_start', p_start) if p.get('plank_part_start') not in (None, '') else p_start),
            plank_part_end=float(p.get('plank_part_end', p_end) if p.get('plank_part_end') not in (None, '') else p_end),
            plank_thick=p_thick, stringers_data=self.filter_stringers_for_y(p.get('stringers_data', []), y_local, wing_type), te_cut=te_cut_val,
            te_overlap=float(p.get('te_overlap', 10.0)),
            apply_safe_margin=p['safe_margin_var'],
            te_cap_uf_act=bool(p.get('te_cap_uf_act', False)), te_cap_uf_w=float(p.get('te_cap_uf_w', 10.0)),
            te_cap_ur_act=bool(p.get('te_cap_ur_act', False)), te_cap_ur_w=float(p.get('te_cap_ur_w', 15.0)),
            te_cap_lf_act=bool(p.get('te_cap_lf_act', False)), te_cap_lf_w=float(p.get('te_cap_lf_w', 10.0)),
            te_cap_lr_act=bool(p.get('te_cap_lr_act', False)), te_cap_lr_w=float(p.get('te_cap_lr_w', 15.0)),
            te_cap_thick=float(p.get('te_cap_thick', 0.25)),
            rc1_act=bool(p.get('rc1_act', False)), rc1_start=float(p.get('rc1_start', 0.0)), rc1_end=float(p.get('rc1_end', 0.0)), rc1_thick=float(p.get('rc1_thick', 1.0)),
            rc1_recess=bool(p.get('rc1_recess', True)),
            rc2_act=bool(p.get('rc2_act', False)), rc2_start=float(p.get('rc2_start', 0.0)), rc2_end=float(p.get('rc2_end', 0.0)), rc2_thick=float(p.get('rc2_thick', 1.0)),
            rc2_recess=bool(p.get('rc2_recess', True)),
            te_balsa_act=te_balsa_act,
            te_balsa_start=float(p.get('te_balsa_start', -90.0)),
            te_balsa_end=float(p.get('te_balsa_end', 90.0)),
            te_balsa_thick=float(p.get('te_balsa_thick', 1.0)),
            is_carbon=is_carbon,
            cr_start=float(p.get('cr_start', 0.0) if p.get('cr_start') not in (None, '') else 0.0),
            cr_end=float(p.get('cr_end', 100.0) if p.get('cr_end') not in (None, '') else 100.0),
            bolt1_dx=b1[0], bolt1_dy=b1[1], bolt1_dia=b1[2],
            bolt2_dx=b2[0], bolt2_dy=b2[1], bolt2_dia=b2[2],
            diag_params_list=diag_params,
            xb_rel_pts=self.compute_xbrace_wire_intersections_at_y(p, y_global_mid) if xb_t_list else None,
            fast_mode=p.get('fast_mode', False),
            tabs_active=p.get('tabs_active', True),
            truss_tab_width=float(p.get('truss_tab_width', '4.0')),
            le_interp_active=p.get('le_interp_active', False),
            le_interp_range=float(p.get('le_interp_range', 10.0)),
            le_interp_divisions=int(p.get('le_interp_divisions', 50)),
            plank_zones=active_zones if stepped_act else None,
            plank_stepped_act=bool(stepped_act),
            spar_rot_deg=float(p.get('base_aoa', 0.0) or 0.0),
            main_spar_balsa_act=main_spar_balsa_act,
            main_spar_balsa_od=float(p.get('main_spar_balsa_od', 0.0) or 0.0),
            rear_spar_balsa_act=rear_spar_balsa_act,
            rear_spar_balsa_od=float(p.get('rear_spar_balsa_od', 0.0) or 0.0),
            spar_balsa_thick=float(p.get('spar_balsa_thick', 1.0) or 1.0),
            rear_rel_C1=rear_rel_C1,
            rear_rel_C2=rear_rel_C2,
            rear_slot_thick=rear_slot_thick,
        )
        
        res = self.generate_single_rib(params_obj)
        # エンドリブのカーボンリブ (RootSide / TipSide) は、積層時にズレが生じないよう
        # コア材（スタイロ）リブのトラス穴位置 (c_m 基準) と完全一致させる
        if is_carbon and not getattr(params_obj, 'fast_mode', False):
            try:
                core_thick = self.get_rib_thickness_at_index(p, rib_index, total_ribs, y_local)
                core_res = self.generate_rib_at_y(p, y_local, rib_index, core_thick, is_carbon=False)
                if len(res.c_m) >= 2 and len(core_res.c_m) >= 2:
                    d_cm = np.array(res.c_m, dtype=float) - np.array(core_res.c_m, dtype=float)
                    safe_inner = None
                    if SHAPELY_AVAILABLE and res.final_rib_mod is not None and len(res.final_rib_mod) >= 3:
                        safe_inner = Polygon(res.final_rib_mod).buffer(-1.0).buffer(0)
                    synced_holes = []
                    for h in (core_res.final_truss_holes or []):
                        h_arr = np.asarray(h, dtype=float)
                        if len(h_arr) < 3:
                            continue
                        sh = h_arr + d_cm
                        if safe_inner is not None and not safe_inner.is_empty:
                            hp = Polygon(sh).buffer(0)
                            if not safe_inner.contains(hp):
                                cl = hp.intersection(safe_inner).buffer(0)
                                if getattr(cl, 'geom_type', '') == 'MultiPolygon':
                                    cl = max(cl.geoms, key=lambda a: a.area)
                                if getattr(cl, 'geom_type', '') == 'Polygon' and cl.area > 5.0:
                                    synced_holes.append(np.array(cl.exterior.coords))
                                continue
                        synced_holes.append(sh)
                    synced_tabs = [(float(tb[0] + d_cm[0]), float(tb[1] + d_cm[1])) for tb in (core_res.tab_centers or [])]
                    res = res._replace(final_truss_holes=synced_holes, tab_centers=synced_tabs)
            except Exception:
                pass
        if stepped_act and plank_zones:
            sheet_warns = self.check_plank_zone_warnings(plank_zones)
            if sheet_warns:
                res = res._replace(warnings_list=list(res.warnings_list) + sheet_warns)
        return res

    def export_dxf(self, filepath, origin, rib_pts, c_m, d_m, c_f, d_f, c_r, d_r, truss_holes, xb_centers, d_xb, plank_poly, te_part, c_b1, d_b1, hole_b1, c_b2, d_b2, hole_b2, diag_poly_pts_list, te_cap_pts_list=None, rc_cap_pts_list=None, jig_pts=None, doc=None, msp=None, offset=(0,0), layer_flags=None, te_balsa_pts=None, te_balsa_holes=None, hole_m=None, spar_balsa_parts=None, c_f2=None, d_f2=-1.0, hole_r=None, chord_line=None):
        if ezdxf is None: raise ImportError("ezdxf is required.")
        if layer_flags is None:
            layer_flags = {}

        save_required = False
        if doc is None or msp is None:
            doc = ezdxf.new('R2010')
            msp = doc.modelspace()
            save_required = True

        try:
            doc.layers.add(name='RIB_OUTLINE', color=7)
            doc.layers.add(name='HOLES', color=1)
            doc.layers.add(name='TRUSS', color=2)
            doc.layers.add(name='PLANK', color=3)
            doc.layers.add(name='TE_PART', color=4)
            doc.layers.add(name='JIG_OUTLINE', color=5)
            doc.layers.add(name='TE_CAPS', color=6)
            doc.layers.add(name='RIB_CAPS', color=5)
            doc.layers.add(name='TE_BALSA', color=3)
            doc.layers.add(name='SPAR_BALSA', color=3)
            doc.layers.add(name='CHORD_LINE', color=8)
        except Exception:
            try:
                doc.layers.new(name='RIB_OUTLINE', dxfattribs={'color': 7})
                doc.layers.new(name='HOLES', dxfattribs={'color': 1})
                doc.layers.new(name='TRUSS', dxfattribs={'color': 2})
                doc.layers.new(name='PLANK', dxfattribs={'color': 3})
                doc.layers.new(name='TE_PART', dxfattribs={'color': 4})
                doc.layers.new(name='JIG_OUTLINE', dxfattribs={'color': 5})
                doc.layers.new(name='TE_CAPS', dxfattribs={'color': 6})
                doc.layers.new(name='RIB_CAPS', dxfattribs={'color': 5})
                doc.layers.new(name='TE_BALSA', dxfattribs={'color': 3})
                doc.layers.new(name='SPAR_BALSA', dxfattribs={'color': 3})
                doc.layers.new(name='CHORD_LINE', dxfattribs={'color': 8})
            except Exception:
                pass

        origin_pt = np.array(origin)
        def shift(p): return (float(p[0] - origin_pt[0] + offset[0]), float(p[1] - origin_pt[1] + offset[1]))
        def shift_poly(poly): return [(float(pt[0] - origin_pt[0] + offset[0]), float(pt[1] - origin_pt[1] + offset[1])) for pt in poly]
        
        if layer_flags.get('dxf_layer_rib_outline', True):
            if len(rib_pts) > 0: msp.add_lwpolyline(shift_poly(rib_pts), close=True, dxfattribs={'layer': 'RIB_OUTLINE'})
        
        if layer_flags.get('dxf_layer_holes', True):
            if hole_m is not None and len(hole_m) >= 3:
                msp.add_lwpolyline(shift_poly(hole_m), close=True, dxfattribs={'layer': 'HOLES'})
            elif d_m >= 0:
                msp.add_circle(center=shift(c_m), radius=d_m/2.0, dxfattribs={'layer': 'HOLES'})
            if d_f >= 0: msp.add_circle(center=shift(c_f), radius=d_f/2.0, dxfattribs={'layer': 'HOLES'})
            if d_f2 > 0 and c_f2 is not None and len(c_f2) >= 2: msp.add_circle(center=shift(c_f2), radius=d_f2/2.0, dxfattribs={'layer': 'HOLES'})
            if d_r >= 0:
                is_slotted_r = False
                if hole_r is not None and len(hole_r) >= 3 and len(c_r) >= 2:
                    pts_r_arr = np.asarray(hole_r, dtype=float)
                    radii_r = np.hypot(pts_r_arr[:, 0] - float(c_r[0]), pts_r_arr[:, 1] - float(c_r[1]))
                    if np.max(np.abs(radii_r - d_r / 2.0)) > 0.02:
                        is_slotted_r = True
                if is_slotted_r:
                    msp.add_lwpolyline(shift_poly(hole_r), close=True, dxfattribs={'layer': 'HOLES'})
                else:
                    msp.add_circle(center=shift(c_r), radius=d_r/2.0, dxfattribs={'layer': 'HOLES'})
            if d_b1 >= 0: msp.add_circle(center=shift(c_b1), radius=d_b1/2.0, dxfattribs={'layer': 'HOLES'})
            if d_b2 >= 0: msp.add_circle(center=shift(c_b2), radius=d_b2/2.0, dxfattribs={'layer': 'HOLES'})
            for diag_poly_pts in diag_poly_pts_list:
                if len(diag_poly_pts) > 0: msp.add_lwpolyline(shift_poly(diag_poly_pts), close=True, dxfattribs={'layer': 'HOLES'})

        if layer_flags.get('dxf_layer_truss', True):
            for c in xb_centers: msp.add_circle(center=shift(c), radius=d_xb/2.0, dxfattribs={'layer': 'TRUSS'})
            for h in truss_holes: msp.add_lwpolyline(shift_poly(h), close=True, dxfattribs={'layer': 'TRUSS'})

        if layer_flags.get('dxf_layer_plank', True):
            if len(plank_poly) > 0: msp.add_lwpolyline(shift_poly(plank_poly), close=True, dxfattribs={'layer': 'PLANK'})

        if layer_flags.get('dxf_layer_te_part', True):
            if len(te_part) > 0: msp.add_lwpolyline(shift_poly(te_part), close=True, dxfattribs={'layer': 'TE_PART'})
            if te_cap_pts_list is not None:
                for cap_pts in te_cap_pts_list:
                    if len(cap_pts) > 0: msp.add_lwpolyline(shift_poly(cap_pts), close=True, dxfattribs={'layer': 'TE_CAPS'})
            if rc_cap_pts_list is not None:
                for cap_pts in rc_cap_pts_list[0] + rc_cap_pts_list[1]:
                    if len(cap_pts) > 0: msp.add_lwpolyline(shift_poly(cap_pts), close=True, dxfattribs={'layer': 'RIB_CAPS'})

        if layer_flags.get('dxf_layer_te_balsa', True):
            if te_balsa_pts is not None and len(te_balsa_pts) > 0:
                msp.add_lwpolyline(shift_poly(te_balsa_pts), close=True, dxfattribs={'layer': 'TE_BALSA'})
            if te_balsa_holes is not None:
                for bh in te_balsa_holes:
                    if len(bh) > 0:
                        msp.add_lwpolyline(shift_poly(bh), close=True, dxfattribs={'layer': 'TE_BALSA'})

        if layer_flags.get('dxf_layer_spar_balsa', True) and spar_balsa_parts:
            for sb in spar_balsa_parts:
                ext = sb.get('exterior')
                if ext is not None and len(ext) >= 3:
                    msp.add_lwpolyline(shift_poly(ext), close=True, dxfattribs={'layer': 'SPAR_BALSA'})
                for bh in sb.get('holes', []):
                    if bh is not None and len(bh) >= 3:
                        msp.add_lwpolyline(shift_poly(bh), close=True, dxfattribs={'layer': 'SPAR_BALSA'})

        if layer_flags.get('dxf_layer_jig_outline', True):
            if jig_pts is not None and len(jig_pts) > 0: msp.add_lwpolyline(shift_poly(jig_pts), close=True, dxfattribs={'layer': 'JIG_OUTLINE'})

        if layer_flags.get('dxf_layer_chord_line', True):
            if chord_line is not None and len(chord_line) >= 2:
                msp.add_line(shift(chord_line[0]), shift(chord_line[1]), dxfattribs={'layer': 'CHORD_LINE'})

        if save_required:
            doc.saveas(filepath)

    def export_single_poly_dxf(self, filepath, poly_pts, origin, doc=None, msp=None, offset=(0,0), layer='OUTLINE', color=7):
        if ezdxf is None: raise ImportError("ezdxf is required.")
        
        save_required = False
        if doc is None or msp is None:
            doc = ezdxf.new('R2010')
            msp = doc.modelspace()
            save_required = True

        if layer not in doc.layers:
            try:
                doc.layers.new(name=layer, dxfattribs={'color': color})
            except Exception:
                try:
                    doc.layers.add(name=layer, color=color)
                except Exception:
                    pass

        pts = []
        for p in poly_pts:
            pts.append((float(p[0] - origin[0] + offset[0]), float(p[1] - origin[1] + offset[1])))
            
        if len(pts) > 0:
            msp.add_lwpolyline(pts, close=True, dxfattribs={'layer': layer})
            
        if save_required:
            doc.saveas(filepath)
        
    def generate_split_jig_at_y(self, p, y_local: float, c_m, d_m, dv_m, c_f, d_f, c_r, d_r, te_x_arr, te_y_arr, j_idx=0, wing_name="", diag_slot_infos=None, c_f2=None, d_f2=-1.0):
        """
        分割ジグ（ベースプレート＋各支持部F/M/R/TE＋ジグ足2個）を生成。
        各支持部を分割し、ベースプレートの標準グリッド穴（φ4.2）にネジ止め固定。
        ジグ足（169x75, スロット9x30）をベースプレート下面のスロット（145.5mm, 835.5mm）に嵌合。
        """
        import numpy as np

        def _safe_f(val, def_v=0.0):
            try:
                if val is None or val == "":
                    return float(def_v)
                return float(val)
            except Exception:
                return float(def_v)

        t_jig = _safe_f(p.get('jig_thickness'), 9.0)
        base_height = _safe_f(p.get('jig_base_height'), 100.0)

        # ベースプレート諸元 (default_params.jsonから取得可能、初期値は画像に完全準拠)
        L_bp = _safe_f(p.get('jig_base_plate_length'), 900.0)
        H_bp = _safe_f(p.get('jig_base_plate_height'), 60.0)
        hole_dia = _safe_f(p.get('jig_base_hole_dia'), 4.2)
        hole_r = hole_dia / 2.0
        hole_start_x = _safe_f(p.get('jig_base_hole_start_x'), 20.0)
        hole_pitch_x = _safe_f(p.get('jig_base_hole_pitch_x'), 40.0)
        hole_y1_rel = _safe_f(p.get('jig_base_hole_y1'), 20.0)
        hole_y2_rel = _safe_f(p.get('jig_base_hole_y2'), 40.0)
        s1_center_rel = _safe_f(p.get('jig_base_slot1_x'), 145.5)
        s2_center_rel = _safe_f(p.get('jig_base_slot2_x'), 835.5)
        slot_w = _safe_f(p.get('jig_base_slot_width'), t_jig)
        slot_d = _safe_f(p.get('jig_base_slot_depth'), 30.0)

        # ジグ足諸元
        foot_w = _safe_f(p.get('jig_foot_width'), 169.0)
        foot_h = _safe_f(p.get('jig_foot_height'), 75.0)
        foot_slot_w = _safe_f(p.get('jig_foot_slot_width'), t_jig)
        foot_slot_d = _safe_f(p.get('jig_foot_slot_depth'), 30.0)

        # ピラー形状
        angle_deg = _safe_f(p.get('jig_pillar_angle'), 75.0)
        wall_thick = _safe_f(p.get('jig_wall_thickness'), 15.0)
        stopper_h = _safe_f(p.get('jig_te_stopper_height'), 10.0)
        text_h = _safe_f(p.get('jig_text_height'), 10.0)
        main_depth_pct = max(5.0, min(300.0, _safe_f(p.get('jig_main_spar_depth_pct'), 60.0)))
        rear_depth_pct = max(5.0, min(300.0, _safe_f(p.get('jig_rear_spar_depth_pct'), 100.0)))
        align_depth_pct = max(5.0, min(300.0, _safe_f(p.get('jig_align_spar_depth_pct'), 100.0)))

        from shapely.geometry import Polygon, Point, LineString, box
        from shapely.ops import unary_union
        from core.stroke_font import text_to_strokes

        diag_polys = []
        diag_capsules = []
        if diag_slot_infos:
            for dinfo in diag_slot_infos:
                try:
                    C1 = np.array(dinfo['C1'], dtype=float)
                    C2 = np.array(dinfo['C2'], dtype=float)
                    R_diag = float(dinfo['R'])
                    t_d = float(dinfo['t'])
                    L_C = float(np.linalg.norm(C2 - C1))
                    if L_C < 1e-5:
                        E1, E2 = C1.copy(), C1.copy()
                        dp = Point(C1).buffer(R_diag, resolution=24).buffer(0)
                    else:
                        u_c = (C2 - C1) / L_C
                        S = R_diag * (np.sqrt(L_C**2 + t_d**2) / t_d - 1.0) if t_d > 1e-5 else 0.0
                        E1 = C1 - u_c * S
                        E2 = C2 + u_c * S
                        dp = LineString([E1, E2]).buffer(R_diag, resolution=24).buffer(0)
                    if dp and not dp.is_empty:
                        if getattr(dp, 'geom_type', '') == 'MultiPolygon':
                            dp = max(dp.geoms, key=lambda a: a.area)
                        if getattr(dp, 'geom_type', '') == 'Polygon':
                            diag_polys.append(dp)
                            diag_capsules.append({'poly': dp, 'E1': E1, 'E2': E2, 'R': R_diag})
                except Exception:
                    pass

        # 最低点（翼型・スパー・斜めコネクタ・後縁）の評価
        all_ys = [c_m[1] - dv_m / 2.0]
        if d_f >= 0:
            all_ys.append(c_f[1] - d_f / 2.0)
        if d_f2 > 0 and c_f2 is not None:
            all_ys.append(c_f2[1] - d_f2 / 2.0)
        if d_r >= 0:
            all_ys.append(c_r[1] - d_r / 2.0)
        for dp in diag_polys:
            all_ys.append(float(dp.bounds[1]))
        if len(te_y_arr) > 0:
            all_ys.extend([float(y) for y in te_y_arr])
        min_feature_y = min(all_ys) if all_ys else (c_m[1] - 50.0)

        # ベースプレート下面が翼型最下点より十分下（+20mmマージン）に来るよう安全クランプ
        min_req_drop = (c_m[1] - min_feature_y) + 20.0
        eff_base_height = max(base_height, min_req_drop)

        # 座標系の基準位置
        bp_y0 = c_m[1] - eff_base_height
        bp_y1 = bp_y0 + H_bp
        y_h1 = bp_y0 + hole_y1_rel
        y_h2 = bp_y0 + hole_y2_rel

        # ベースプレート標準穴グリッド (21組 = 42穴)
        if (
            abs(L_bp - 900.0) < 1.0
            and abs(hole_pitch_x - 40.0) < 0.1
            and abs(hole_start_x - 20.0) < 0.1
            and abs(s1_center_rel - 145.5) < 0.1
            and abs(s2_center_rel - 835.5) < 0.1
        ):
            grid_rel = [20.0, 60.0, 100.0, 200.0, 240.0, 280.0, 320.0, 360.0, 400.0, 440.0, 480.0, 520.0, 560.0, 600.0, 640.0, 680.0, 720.0, 760.0, 800.0, 860.0, 880.0]
        else:
            grid_rel = []
            cur_x = hole_start_x
            while cur_x <= L_bp - hole_start_x:
                if not (abs(cur_x - s1_center_rel) < slot_w / 2.0 + 15.0 or abs(cur_x - s2_center_rel) < slot_w / 2.0 + 15.0):
                    grid_rel.append(cur_x)
                cur_x += hole_pitch_x

        # ベースプレート開始X: 真ん中付近のベース固定穴(標準L=900mmではxr=440mm)の直上に主桁中心(c_m)を0としてオフセット
        ref_hole_rel = min(grid_rel, key=lambda xr: abs(xr - L_bp * 0.5)) if grid_rel else (L_bp * 0.5)
        chord_offset = _safe_f(p.get('jig_base_chord_offset'), 0.0)
        bp_x0 = c_m[0] - ref_hole_rel + chord_offset
        bp_x1 = bp_x0 + L_bp

        # スロット中心 (ワールド座標)
        s1_cx = bp_x0 + s1_center_rel
        s2_cx = bp_x0 + s2_center_rel

        bp_holes = []
        for xr in grid_rel:
            bp_holes.append((bp_x0 + xr, y_h1, hole_r))
            bp_holes.append((bp_x0 + xr, y_h2, hole_r))

        # ベースプレートポリゴン (組立位置)
        s1_l, s1_r = s1_cx - slot_w / 2.0, s1_cx + slot_w / 2.0
        s2_l, s2_r = s2_cx - slot_w / 2.0, s2_cx + slot_w / 2.0
        bp_poly_assembled = [
            (bp_x0, bp_y1),
            (bp_x1, bp_y1),
            (bp_x1, bp_y0),
            (s2_r, bp_y0),
            (s2_r, bp_y0 + slot_d),
            (s2_l, bp_y0 + slot_d),
            (s2_l, bp_y0),
            (s1_r, bp_y0),
            (s1_r, bp_y0 + slot_d),
            (s1_l, bp_y0 + slot_d),
            (s1_l, bp_y0),
            (bp_x0, bp_y0),
            (bp_x0, bp_y1)
        ]

        # ジグ足 (単体ポリゴン: (0, 0)基準)
        foot_poly_unit = [
            (0.0, foot_h),
            (foot_w/2.0 - foot_slot_w/2.0, foot_h),
            (foot_w/2.0 - foot_slot_w/2.0, foot_h - foot_slot_d),
            (foot_w/2.0 + foot_slot_w/2.0, foot_h - foot_slot_d),
            (foot_w/2.0 + foot_slot_w/2.0, foot_h),
            (foot_w, foot_h),
            (foot_w, 0.0),
            (0.0, 0.0),
            (0.0, foot_h)
        ]

        # 組立時のジグ足位置 (ベースプレート下面スロットに90度直交で嵌合)
        # 側面図（XY平面）では板厚(slot_w)分の矩形断面として現れる
        # スロット同士（深さ各30mm）が嵌合するため、ベースプレート上端とジグ足上端が揃う (flush)
        foot_top_y = bp_y1
        foot_bot_y = bp_y1 - foot_h
        foot1_poly_assembled = [
            (s1_l, foot_top_y),
            (s1_r, foot_top_y),
            (s1_r, foot_bot_y),
            (s1_l, foot_bot_y),
            (s1_l, foot_top_y)
        ]
        foot2_poly_assembled = [
            (s2_l, foot_top_y),
            (s2_r, foot_top_y),
            (s2_r, foot_bot_y),
            (s2_l, foot_bot_y),
            (s2_l, foot_top_y)
        ]

        # --- 各支持部の生成 ---
        wname = str(wing_name or p.get('wing_name', '')).strip()
        j_label = f"No.{j_idx+1}"
        coord_label = f"{y_local:.0f}mm"

        # スロット溝 (ワールド座標)
        s1_l, s1_r = s1_cx - slot_w / 2.0, s1_cx + slot_w / 2.0
        s2_l, s2_r = s2_cx - slot_w / 2.0, s2_cx + slot_w / 2.0
        slot_intervals = [(s1_l, s1_r), (s2_l, s2_r)]

        # スロット溝回避のための局所ピラー角度調整ヘルパー (90度超えのオーバーハングも許容)
        def _adjust_pillar_for_slots(top_l, top_r, base_l, base_r, cx):
            limit_l = None
            limit_r = None
            for sl, sr in slot_intervals:
                if cx <= sl:
                    if limit_r is None or sl < limit_r:
                        limit_r = sl
                    if base_r > sl:
                        base_r = sl
                elif cx >= sr:
                    if limit_l is None or sr > limit_l:
                        limit_l = sr
                    if base_l < sr:
                        base_l = sr
                elif sl < cx < sr:
                    if cx <= (sl + sr) / 2.0:
                        if limit_r is None or sl < limit_r:
                            limit_r = sl
                        base_r = min(base_r, sl)
                    else:
                        if limit_l is None or sr > limit_l:
                            limit_l = sr
                        base_l = max(base_l, sr)
            return base_l, base_r, limit_l, limit_r

        # 支持部の4つのボルト穴選択ヘルパー (一番遠い2列×上下2穴 = 計4穴、スロット境界を厳守)
        def _select_4_farthest_holes(base_l, base_r, center_hint=None, limit_l=None, limit_r=None):
            all_cols = [bp_x0 + xr for xr in grid_rel]
            cand_cols = [c for c in all_cols if base_l + 8.0 <= c <= base_r - 8.0]
            if limit_l is not None:
                cand_cols = [c for c in cand_cols if c >= limit_l + 8.0]
            if limit_r is not None:
                cand_cols = [c for c in cand_cols if c <= limit_r - 8.0]

            if len(cand_cols) >= 2:
                col_left = min(cand_cols)
                col_right = max(cand_cols)
            elif len(cand_cols) == 1:
                c0 = cand_cols[0]
                allowed = [c for c in all_cols if (limit_l is None or c >= limit_l + 8.0) and (limit_r is None or c <= limit_r - 8.0) and c != c0]
                sorted_cols = sorted(allowed, key=lambda c: abs(c - c0))
                c1 = sorted_cols[0] if sorted_cols else c0
                col_left = min(c0, c1)
                col_right = max(c0, c1)
            else:
                cx = center_hint if center_hint is not None else (base_l + base_r) / 2.0
                allowed = [c for c in all_cols if (limit_l is None or c >= limit_l + 8.0) and (limit_r is None or c <= limit_r - 8.0)]
                sorted_cols = sorted(allowed, key=lambda c: abs(c - cx))
                c0 = sorted_cols[0] if sorted_cols else all_cols[0]
                c1 = sorted_cols[1] if len(sorted_cols) > 1 else c0
                col_left = min(c0, c1)
                col_right = max(c0, c1)

            holes = [
                (col_left, y_h1, hole_r),
                (col_left, y_h2, hole_r),
                (col_right, y_h1, hole_r),
                (col_right, y_h2, hole_r)
            ]
            return holes, col_left, col_right

        # CNC彫り込み文字のボルト穴・境界回避ヘルパー (文字高固定・穴完全回避・部品ポリゴン内完全収容)
        def _safe_text_pos(holes, pref_x, pref_y, text, th, poly_pts):
            from shapely.geometry import Polygon, box, LineString
            from core.stroke_font import get_text_bounds

            poly_obj = Polygon(poly_pts)
            safe_area = poly_obj.buffer(-1.5)

            def is_valid(cx, cy, t_str, h_val):
                bx0, bx1, by0, by1 = get_text_bounds(t_str, cx, cy, char_height=h_val, align="center")
                t_box = box(bx0, by0, bx1, by1)
                if not safe_area.contains(t_box):
                    return False
                for hx, hy, hr in holes:
                    if (bx0 - hr - 2.0 <= hx <= bx1 + hr + 2.0) and (by0 - hr - 2.0 <= hy <= by1 + hr + 2.0):
                        return False
                return True

            if is_valid(pref_x, pref_y, text, th):
                return pref_x, pref_y, text, th

            text_candidates = [
                text,
                text.replace('\n', ' ')
            ]
            words = text.replace('\n', ' ').split()
            if len(words) >= 4:
                text_candidates.append(words[0] + '\n' + ' '.join(words[1:-1]) + '\n' + words[-1])

            part_min_x = min(p[0] for p in poly_pts)
            part_max_x = max(p[0] for p in poly_pts)
            part_min_y = min(p[1] for p in poly_pts)
            part_max_y = max(p[1] for p in poly_pts)

            y_steps = [
                pref_y,
                (part_min_y + part_max_y) / 2.0,
                pref_y - 10.0,
                pref_y + 10.0,
                0.0, 5.0, 10.0, 15.0, 20.0, 25.0, -10.0, -20.0
            ]

            for test_h in [th, max(6.0, th * 0.85), max(6.0, th * 0.70)]:
                for t_cand in text_candidates:
                    for y_test in y_steps:
                        if part_min_y + test_h < y_test < part_max_y - test_h:
                            h_line = LineString([(part_min_x - 10, y_test), (part_max_x + 10, y_test)])
                            inter = h_line.intersection(safe_area)
                            if not inter.is_empty:
                                if inter.geom_type == 'LineString':
                                    cx_slice = (inter.bounds[0] + inter.bounds[2]) / 2.0
                                    if is_valid(cx_slice, y_test, t_cand, test_h):
                                        return cx_slice, y_test, t_cand, test_h
                                    if is_valid((cx_slice + inter.bounds[2]) / 2.0, y_test, t_cand, test_h):
                                        return (cx_slice + inter.bounds[2]) / 2.0, y_test, t_cand, test_h
                                    if is_valid((cx_slice + inter.bounds[0]) / 2.0, y_test, t_cand, test_h):
                                        return (cx_slice + inter.bounds[0]) / 2.0, y_test, t_cand, test_h
                                elif inter.geom_type == 'MultiLineString':
                                    for line_seg in inter.geoms:
                                        cx_seg = (line_seg.bounds[0] + line_seg.bounds[2]) / 2.0
                                        if is_valid(cx_seg, y_test, t_cand, test_h):
                                            return cx_seg, y_test, t_cand, test_h

            return pref_x, pref_y, text, th

        raw_supports = []

        # 1. 位置合わせスパ支持部 (前縁側: F / 後縁側: R')
        for c_sp, d_sp in [(c_f, d_f), (c_f2, d_f2)]:
            if c_sp is None or len(c_sp) < 2 or d_sp <= 0:
                continue
            if c_sp[0] <= c_m[0]:
                sp_name = "F" if not any(s['name'] == 'F' for s in raw_supports) else "F'"
            else:
                sp_name = "R'" if not any(s['name'] == "R'" for s in raw_supports) else "R'2"

            f_notch_bot = c_sp[1] - d_sp / 2.0
            f_top_y = f_notch_bot + d_sp * (align_depth_pct / 100.0)
            f_top_l = c_sp[0] - d_sp / 2.0 - wall_thick
            f_top_r = c_sp[0] + d_sp / 2.0 + wall_thick
            dy_f = f_top_y - bp_y1
            dx_f = dy_f / np.tan(np.radians(angle_deg)) if dy_f > 0 else 0.0

            f_base_l = f_top_l - dx_f
            f_base_r = f_top_r + dx_f
            f_base_l, f_base_r, f_lim_l, f_lim_r = _adjust_pillar_for_slots(f_top_l, f_top_r, f_base_l, f_base_r, c_sp[0])

            f_holes, col_l, col_r = _select_4_farthest_holes(f_base_l, f_base_r, center_hint=c_sp[0], limit_l=f_lim_l, limit_r=f_lim_r)
            f_base_l = min(f_base_l, col_l - 15.0)
            f_base_r = max(f_base_r, col_r + 15.0)
            if f_lim_l is not None:
                f_base_l = max(f_base_l, f_lim_l)
            if f_lim_r is not None:
                f_base_r = min(f_base_r, f_lim_r)

            f_pts = [
                (f_base_l, bp_y0),
                (f_base_l, bp_y1),
                (f_top_l, f_top_y),
                (c_sp[0] - d_sp/2.0, f_top_y),
                (c_sp[0] - d_sp/2.0, f_notch_bot),
                (c_sp[0] + d_sp/2.0, f_notch_bot),
                (c_sp[0] + d_sp/2.0, f_top_y),
                (f_top_r, f_top_y),
                (f_base_r, bp_y1),
                (f_base_r, bp_y0),
                (f_base_l, bp_y0)
            ]
            f_text = f"{wname}\n{j_label} {sp_name}\n{coord_label}"
            f_text_y = (max(bp_y1, y_h2 + 15.0) + f_notch_bot) / 2.0 if f_notch_bot > y_h2 + 25.0 else (max(bp_y1, y_h2 + 15.0) + f_top_y) / 2.0
            tx_f, ty_f, f_text, f_th = _safe_text_pos(f_holes, (col_l + col_r) / 2.0, f_text_y, f_text, text_h, f_pts)
            f_strokes = text_to_strokes(f_text, tx_f, ty_f, char_height=f_th, align='center')
            f_text_pos = (tx_f, ty_f)
            raw_supports.append({
                'name': sp_name,
                'poly': f_pts,
                'holes': f_holes,
                'text': f_text,
                'text_pos': f_text_pos,
                'text_height': f_th,
                'strokes': f_strokes,
                'base_x_range': (f_base_l, f_base_r),
                'spar_c': c_sp,
                'spar_d': d_sp,
                'cutters': [{
                    'open': box(c_sp[0] - d_sp / 2.0, f_notch_bot, c_sp[0] + d_sp / 2.0, f_top_y + 500.0),
                    'closed': Point(c_sp).buffer(d_sp / 2.0, resolution=24).buffer(0),
                }],
            })

        # 2. 主桁支持部 (M)
        if d_m >= 0:
            m_notch_bot = c_m[1] - dv_m / 2.0
            m_top_y = m_notch_bot + dv_m * (main_depth_pct / 100.0)
            m_top_l = c_m[0] - d_m / 2.0 - wall_thick
            m_top_r = c_m[0] + d_m / 2.0 + wall_thick
            dy_m = m_top_y - bp_y1
            dx_m = dy_m / np.tan(np.radians(angle_deg)) if dy_m > 0 else 0.0

            m_base_l = m_top_l - dx_m
            m_base_r = m_top_r + dx_m
            m_base_l, m_base_r, m_lim_l, m_lim_r = _adjust_pillar_for_slots(m_top_l, m_top_r, m_base_l, m_base_r, c_m[0])

            m_holes, col_l, col_r = _select_4_farthest_holes(m_base_l, m_base_r, center_hint=c_m[0], limit_l=m_lim_l, limit_r=m_lim_r)
            m_base_l = min(m_base_l, col_l - 15.0)
            m_base_r = max(m_base_r, col_r + 15.0)
            if m_lim_l is not None:
                m_base_l = max(m_base_l, m_lim_l)
            if m_lim_r is not None:
                m_base_r = min(m_base_r, m_lim_r)

            m_notch_bot = c_m[1] - dv_m / 2.0
            m_pts = [
                (m_base_l, bp_y0),
                (m_base_l, bp_y1),
                (m_top_l, m_top_y),
                (c_m[0] - d_m/2.0, m_top_y),
                (c_m[0] - d_m/2.0, m_notch_bot),
                (c_m[0] + d_m/2.0, m_notch_bot),
                (c_m[0] + d_m/2.0, m_top_y),
                (m_top_r, m_top_y),
                (m_base_r, bp_y1),
                (m_base_r, bp_y0),
                (m_base_l, bp_y0)
            ]
            m_text = f"{wname} {j_label} M {coord_label}"
            m_text_y = (y_h2 + 8.0 + m_notch_bot) / 2.0
            tx_m, ty_m, m_text, m_th = _safe_text_pos(m_holes, c_m[0], m_text_y, m_text, text_h, m_pts)
            m_strokes = text_to_strokes(m_text, tx_m, ty_m, char_height=m_th, align='center')
            m_text_pos = (tx_m, ty_m)
            raw_supports.append({
                'name': 'M',
                'poly': m_pts,
                'holes': m_holes,
                'text': m_text,
                'text_pos': m_text_pos,
                'text_height': m_th,
                'strokes': m_strokes,
                'base_x_range': (m_base_l, m_base_r),
                'spar_c': c_m,
                'spar_d': d_m,
                'spar_dv': dv_m,
                'cutters': [{
                    'open': box(c_m[0] - d_m / 2.0, m_notch_bot, c_m[0] + d_m / 2.0, m_top_y + 500.0),
                    'closed': Polygon([(c_m[0] + d_m / 2.0 * np.cos(a), c_m[1] + dv_m / 2.0 * np.sin(a)) for a in np.linspace(0, 2 * np.pi, 48)]).buffer(0),
                }],
            })

        # 3. 後桁支持部 (R)
        if d_r >= 0:
            r_notch_bot = c_r[1] - d_r / 2.0
            r_top_y = r_notch_bot + d_r * (rear_depth_pct / 100.0)
            r_top_l = c_r[0] - d_r / 2.0 - wall_thick
            r_top_r = c_r[0] + d_r / 2.0 + wall_thick
            dy_r = r_top_y - bp_y1
            dx_r = dy_r / np.tan(np.radians(angle_deg)) if dy_r > 0 else 0.0

            r_base_l = r_top_l - dx_r
            r_base_r = r_top_r + dx_r
            r_base_l, r_base_r, r_lim_l, r_lim_r = _adjust_pillar_for_slots(r_top_l, r_top_r, r_base_l, r_base_r, c_r[0])

            r_holes, col_l, col_r = _select_4_farthest_holes(r_base_l, r_base_r, center_hint=c_r[0], limit_l=r_lim_l, limit_r=r_lim_r)
            r_base_l = min(r_base_l, col_l - 15.0)
            r_base_r = max(r_base_r, col_r + 15.0)
            if r_lim_l is not None:
                r_base_l = max(r_base_l, r_lim_l)
            if r_lim_r is not None:
                r_base_r = min(r_base_r, r_lim_r)

            r_notch_bot = c_r[1] - d_r / 2.0
            r_pts = [
                (r_base_l, bp_y0),
                (r_base_l, bp_y1),
                (r_top_l, r_top_y),
                (c_r[0] - d_r/2.0, r_top_y),
                (c_r[0] - d_r/2.0, r_notch_bot),
                (c_r[0] + d_r/2.0, r_notch_bot),
                (c_r[0] + d_r/2.0, r_top_y),
                (r_top_r, r_top_y),
                (r_base_r, bp_y1),
                (r_base_r, bp_y0),
                (r_base_l, bp_y0)
            ]
            r_text = f"{wname} {j_label}\nR {coord_label}"
            if r_notch_bot > y_h2 + 25.0:
                r_text_y = (y_h2 + 10.0 + r_notch_bot) / 2.0
            else:
                r_text_y = (max(bp_y1, y_h2 + 15.0) + r_top_y) / 2.0
            tx_r, ty_r, r_text, r_th = _safe_text_pos(r_holes, (col_l + col_r) / 2.0, r_text_y, r_text, text_h, r_pts)
            r_strokes = text_to_strokes(r_text, tx_r, ty_r, char_height=r_th, align='center')
            r_text_pos = (tx_r, ty_r)
            raw_supports.append({
                'name': 'R',
                'poly': r_pts,
                'holes': r_holes,
                'text': r_text,
                'text_pos': r_text_pos,
                'text_height': r_th,
                'strokes': r_strokes,
                'base_x_range': (r_base_l, r_base_r),
                'spar_c': c_r,
                'spar_d': d_r,
                'cutters': [{
                    'open': box(c_r[0] - d_r / 2.0, r_notch_bot, c_r[0] + d_r / 2.0, r_top_y + 500.0),
                    'closed': Point(c_r).buffer(d_r / 2.0, resolution=24).buffer(0),
                }],
            })

        # 3.5 斜めリアスパ・斜めコネクタ支持部 (R / R2) - ジグ厚を考慮した長穴受け溝
        has_std_r = any(s['name'] == 'R' for s in raw_supports)
        for d_idx, dcap in enumerate(diag_capsules):
            diag_poly = dcap['poly']
            E1_d, E2_d, R_d = dcap['E1'], dcap['E2'], dcap['R']
            d_min_x, d_min_y, d_max_x, d_max_y = diag_poly.bounds
            d_cx = (d_min_x + d_max_x) / 2.0
            d_cy = (d_min_y + d_max_y) / 2.0
            d_h = max(d_max_y - d_min_y, 2.0 * R_d)
            rp_top_y = d_min_y + d_h * (rear_depth_pct / 100.0)
            rp_top_l = d_min_x - wall_thick
            rp_top_r = d_max_x + wall_thick
            dy_rp = rp_top_y - bp_y1
            dx_rp = dy_rp / np.tan(np.radians(angle_deg)) if dy_rp > 0 else 0.0

            rp_base_l_raw = rp_top_l - dx_rp
            rp_base_r_raw = rp_top_r + dx_rp
            rp_base_l, rp_base_r, rp_lim_l, rp_lim_r = _adjust_pillar_for_slots(
                rp_top_l, rp_top_r, rp_base_l_raw, rp_base_r_raw, d_cx
            )
            rp_holes, col_l, col_r = _select_4_farthest_holes(
                rp_base_l, rp_base_r, center_hint=d_cx, limit_l=rp_lim_l, limit_r=rp_lim_r
            )
            rp_base_l = min(rp_base_l, col_l - 15.0)
            rp_base_r = max(rp_base_r, col_r + 15.0)
            if rp_lim_l is not None:
                rp_base_l = max(rp_base_l, rp_lim_l)
            if rp_lim_r is not None:
                rp_base_r = min(rp_base_r, rp_lim_r)

            pillar_poly = Polygon([
                (rp_base_l, bp_y0),
                (rp_base_l, bp_y1),
                (rp_top_l, rp_top_y),
                (rp_top_r, rp_top_y),
                (rp_base_r, bp_y1),
                (rp_base_r, bp_y0),
                (rp_base_l, bp_y0),
            ]).buffer(0)

            def _make_diag_open_cutter(y_cut_top: float):
                n_steps = 1 if float(np.linalg.norm(E2_d - E1_d)) < 1e-5 else 25
                ts_sw = np.linspace(0.0, 1.0, n_steps)
                up_boxes = [
                    box(float(c_pt[0] - R_d), float(c_pt[1]), float(c_pt[0] + R_d), float(y_cut_top))
                    for c_pt in (E1_d + tv * (E2_d - E1_d) for tv in ts_sw)
                ]
                return unary_union([diag_poly] + up_boxes).buffer(0)

            slot_cutter = _make_diag_open_cutter(rp_top_y + 10.0)
            rp_geom = pillar_poly.difference(slot_cutter).buffer(0)
            if getattr(rp_geom, 'geom_type', '') == 'MultiPolygon':
                rp_geom = max(rp_geom.geoms, key=lambda a: a.area)
            if rp_geom.is_empty or getattr(rp_geom, 'geom_type', '') != 'Polygon':
                continue
            rp_pts = list(rp_geom.exterior.coords)

            if not has_std_r:
                rp_name = "R" if d_idx == 0 else f"R{d_idx + 1}"
            else:
                rp_name = f"R{d_idx + 2}"
            rp_text = f"{wname} {j_label}\n{rp_name} {coord_label}"
            if d_min_y > y_h2 + 25.0:
                rp_text_y = (y_h2 + 10.0 + d_min_y) / 2.0
            else:
                rp_text_y = (max(bp_y1, y_h2 + 15.0) + rp_top_y) / 2.0
            tx_rp, ty_rp, rp_text, rp_th = _safe_text_pos(rp_holes, (col_l + col_r) / 2.0, rp_text_y, rp_text, text_h, rp_pts)
            rp_strokes = text_to_strokes(rp_text, tx_rp, ty_rp, char_height=rp_th, align='center')
            raw_supports.append({
                'name': rp_name,
                'poly': rp_pts,
                'holes': rp_holes,
                'text': rp_text,
                'text_pos': (tx_rp, ty_rp),
                'text_height': rp_th,
                'strokes': rp_strokes,
                'base_x_range': (rp_base_l, rp_base_r),
                'cutters': [{
                    'open': _make_diag_open_cutter(rp_top_y + 500.0),
                    'closed': diag_poly,
                }],
            })

        # 4. 後縁支持部 (TE)
        if len(te_x_arr) >= 2:
            te_top_l = float(te_x_arr[0])
            te_top_y_l = float(te_y_arr[0])
            stopper_top = float(te_y_arr[-1]) + stopper_h
            stopper_end_x = float(te_x_arr[-1]) + wall_thick
            dy_te = te_top_y_l - bp_y1
            dx_te = dy_te / np.tan(np.radians(angle_deg)) if dy_te > 0 else 0.0
            te_base_l_raw = te_top_l - dx_te
            te_base_r_raw = stopper_end_x
            te_cx = (te_top_l + stopper_end_x) / 2.0

            te_base_l, te_base_r, te_lim_l, te_lim_r = _adjust_pillar_for_slots(
                te_top_l, stopper_end_x, te_base_l_raw, te_base_r_raw, te_cx
            )
            te_holes, col_l, col_r = _select_4_farthest_holes(
                te_base_l, te_base_r, center_hint=te_cx, limit_l=te_lim_l, limit_r=te_lim_r
            )
            te_base_l = min(te_base_l, col_l - 15.0)
            te_base_r = max(te_base_r, col_r + 15.0)
            if te_lim_l is not None:
                te_base_l = max(te_base_l, te_lim_l)
            if te_lim_r is not None:
                te_base_r = min(te_base_r, te_lim_r)

            te_pts = [
                (te_base_l, bp_y0),
                (te_base_l, bp_y1),
            ]
            for tx, ty in zip(te_x_arr, te_y_arr):
                te_pts.append((float(tx), float(ty)))

            te_pts.extend([
                (float(te_x_arr[-1]), float(stopper_top)),
                (float(stopper_end_x), float(stopper_top)),
            ])
            if abs(te_base_r - stopper_end_x) > 1e-3:
                te_pts.append((te_base_r, min(float(stopper_top), bp_y1)))
            te_pts.extend([
                (te_base_r, bp_y0),
                (te_base_l, bp_y0)
            ])
            te_text = f"{wname} {j_label}\nTE {coord_label}"
            if te_base_r - col_r >= 45.0:
                te_text_x = min(col_r + 40.0, (col_r + 15.0 + te_base_r) / 2.0)
                te_text_y = (y_h1 + y_h2) / 2.0
            else:
                te_text_x = (col_l + col_r) / 2.0
                te_text_y = (y_h2 + 15.0 + stopper_top) / 2.0
            tx_te, ty_te, te_text, te_th = _safe_text_pos(te_holes, te_text_x, te_text_y, te_text, text_h, te_pts)
            te_strokes = text_to_strokes(te_text, tx_te, ty_te, char_height=te_th, align='center')
            te_text_pos = (tx_te, ty_te)
            te_open_pts = [(float(tx), float(ty)) for tx, ty in zip(te_x_arr, te_y_arr)] + [
                (float(te_x_arr[-1]), float(stopper_top) + 500.0),
                (float(te_x_arr[0]), float(stopper_top) + 500.0),
            ]
            te_open_poly = Polygon(te_open_pts).buffer(0)
            te_cutters = [{'open': te_open_poly, 'closed': Polygon()}] if (te_open_poly and te_open_poly.is_valid and not te_open_poly.is_empty) else []
            raw_supports.append({
                'name': 'TE',
                'poly': te_pts,
                'holes': te_holes,
                'text': te_text,
                'text_pos': te_text_pos,
                'text_height': te_th,
                'strokes': te_strokes,
                'base_x_range': (te_base_l, te_base_r),
                'cutters': te_cutters,
            })

        # --- 支持部重複判定と統合 (Merging Pass) ---
        raw_supports.sort(key=lambda s: s['base_x_range'][0])
        merged_list = []
        for s in raw_supports:
            if not merged_list:
                merged_list.append(s)
                continue
            prev = merged_list[-1]

            # スロット溝を跨ぐ部材同士は絶対に統合しない（スロット溝を開放維持するため）
            has_slot_between = False
            for sl, sr in slot_intervals:
                if prev['base_x_range'][1] <= sl + 0.5 and s['base_x_range'][0] >= sr - 0.5:
                    has_slot_between = True
                    break

            poly_prev = Polygon(prev['poly'])
            poly_curr = Polygon(s['poly'])

            overlap = False
            if not has_slot_between:
                if poly_prev.intersects(poly_curr):
                    try:
                        if poly_prev.intersection(poly_curr).area > 1e-2:
                            overlap = True
                    except Exception:
                        overlap = True
                if not overlap:
                    # ベースフットプリントの重複または近接 (<= 5mm)
                    if prev['base_x_range'][1] >= s['base_x_range'][0] - 5.0:
                        overlap = True

            if overlap:
                merged_cutters = list(prev.get('cutters', [])) + list(s.get('cutters', []))
                try:
                    u_geom = unary_union([poly_prev, poly_curr]).buffer(0)
                    if getattr(u_geom, 'geom_type', '') == 'MultiPolygon':
                        u_geom = unary_union([poly_prev.buffer(0.5), poly_curr.buffer(0.5)]).buffer(-0.5)
                    for c_item in merged_cutters:
                        c_open = c_item.get('open')
                        if c_open is None or c_open.is_empty:
                            continue
                        cand = u_geom.difference(c_open).buffer(0)
                        if not cand.is_empty and getattr(cand, 'geom_type', '') == 'Polygon':
                            u_geom = cand
                        elif not cand.is_empty and getattr(cand, 'geom_type', '') == 'MultiPolygon':
                            biggest = max(cand.geoms, key=lambda g: g.area)
                            if biggest.area > u_geom.area * 0.85:
                                u_geom = biggest
                    u_geom = u_geom.simplify(0.01)
                    if getattr(u_geom, 'geom_type', '') == 'MultiPolygon':
                        u_geom = max(u_geom.geoms, key=lambda g: g.area)
                    merged_poly = list(u_geom.exterior.coords)
                except Exception:
                    merged_poly = list(unary_union([poly_prev.convex_hull, poly_curr.convex_hull]).exterior.coords)

                merged_base_l = min(prev['base_x_range'][0], s['base_x_range'][0])
                merged_base_r = max(prev['base_x_range'][1], s['base_x_range'][1])
                order = ['F', "F'", 'M', 'R', 'R2', "R'", "R'2", 'TE']
                names = list(set(prev['name'].split('+') + s['name'].split('+')))
                names.sort(key=lambda x: order.index(x) if x in order else 99)
                merged_name = "+".join(names)

                # 統合後の部材内で一番遠い4つのボルト穴を選択
                merged_holes, col_l, col_r = _select_4_farthest_holes(merged_base_l, merged_base_r)
                merged_base_l = min(merged_base_l, col_l - 15.0)
                merged_base_r = max(merged_base_r, col_r + 15.0)

                merged_text = f"{wname} {j_label}\n{merged_name} {coord_label}"
                if 'TE' in merged_name and merged_base_r - col_r >= 45.0:
                    tx = min(col_r + 40.0, (col_r + 15.0 + merged_base_r) / 2.0)
                    ty = (y_h1 + y_h2) / 2.0
                else:
                    tx = (col_l + col_r) / 2.0
                    m_top_y = max(pt[1] for pt in merged_poly)
                    ty = (max(bp_y1, y_h2 + 15.0) + m_top_y) / 2.0
                m_tx, m_ty, merged_text, m_th = _safe_text_pos(merged_holes, tx, ty, merged_text, text_h, merged_poly)
                tx, ty = m_tx, m_ty
                merged_strokes = text_to_strokes(merged_text, tx, ty, char_height=m_th, align='center')

                merged_list[-1] = {
                    'name': merged_name,
                    'poly': merged_poly,
                    'holes': merged_holes,
                    'text': merged_text,
                    'text_pos': (tx, ty),
                    'text_height': m_th,
                    'strokes': merged_strokes,
                    'base_x_range': (merged_base_l, merged_base_r),
                    'cutters': merged_cutters,
                }
            else:
                merged_list.append(s)

        supports = {s['name']: s for s in merged_list}

        # --- 板取り配置 (Cut Layout: Image 1 / Test_jig.dxf 準拠) ---
        y_row_supports = 260.0
        y_row_bp = 140.0
        y_row_feet = 20.0

        cut_polys = []
        cut_holes = []
        cut_texts = []

        # 支持部 (F, M, R, TE または統合部材) を1行目に配置
        for s_key, s_data in supports.items():
            if s_data.get('poly'):
                dy_shift = y_row_supports - bp_y0
                dx_shift = -bp_x0
                s_poly_cut = [(pt[0] + dx_shift, pt[1] + dy_shift) for pt in s_data['poly']]
                s_holes_cut = [(h[0] + dx_shift, h[1] + dy_shift, h[2]) for h in s_data['holes']]
                s_strokes_cut = []
                for s_pts in s_data.get('strokes', []):
                    s_strokes_cut.append([(p[0] + dx_shift, p[1] + dy_shift) for p in s_pts])
                s_text_cut = {
                    'text': s_data['text'],
                    'pos': (s_data['text_pos'][0] + dx_shift, s_data['text_pos'][1] + dy_shift),
                    'height': s_data['text_height'],
                    'part': s_key,
                    'strokes': s_strokes_cut
                }
                cut_polys.append({'name': f"Support_{s_key}", 'pts': s_poly_cut})
                cut_holes.extend(s_holes_cut)
                cut_texts.append(s_text_cut)

        # ベースプレートを2行目に配置
        bp_dy_cut = y_row_bp - bp_y0
        bp_dx_cut = -bp_x0
        bp_poly_cut = [(pt[0] + bp_dx_cut, pt[1] + bp_dy_cut) for pt in bp_poly_assembled]
        bp_holes_cut = [(h[0] + bp_dx_cut, h[1] + bp_dy_cut, h[2]) for h in bp_holes]
        cut_polys.append({'name': "Base_Plate", 'pts': bp_poly_cut})
        cut_holes.extend(bp_holes_cut)

        # ジグ足 2個を3行目に配置
        foot1_cut = [(pt[0] + s1_center_rel - foot_w/2.0, pt[1] + y_row_feet) for pt in foot_poly_unit]
        foot2_cut = [(pt[0] + s2_center_rel - foot_w/2.0, pt[1] + y_row_feet) for pt in foot_poly_unit]
        cut_polys.append({'name': "Jig_Foot_1", 'pts': foot1_cut})
        cut_polys.append({'name': "Jig_Foot_2", 'pts': foot2_cut})

        return {
            'base_plate': {
                'poly': bp_poly_assembled,
                'holes': bp_holes,
                'origin': (bp_x0, bp_y0),
                'length': L_bp,
                'height': H_bp,
                'slot1': (s1_cx, bp_y0, slot_w, slot_d),
                'slot2': (s2_cx, bp_y0, slot_w, slot_d)
            },
            'jig_feet': [
                {'poly': foot1_poly_assembled, 'center_x': s1_cx},
                {'poly': foot2_poly_assembled, 'center_x': s2_cx}
            ],
            'supports': supports,
            'diag_polys': [np.array(dp.exterior.coords) for dp in diag_polys],
            'split_layout': {
                'polys': cut_polys,
                'holes': cut_holes,
                'texts': cut_texts
            }
        }

    def generate_jig_at_y(self, p, y_local: float, return_full=False, j_idx=0, wing_name=""):
        import numpy as np
        from shapely.geometry import Polygon, box, Point, LineString
        from shapely.ops import unary_union
        
        def _safe_float(val, def_val=0.0):
            try:
                if val is None or val == "":
                    return float(def_val)
                return float(val)
            except Exception:
                return float(def_val)

        t_jig = _safe_float(p.get('jig_thickness'), 20.0)
        align_mode = p.get('jig_extrude_align', '中心に合わせる')
        wing_type = p.get('wing_type', 'Right')
        y_j_s, y_j_e = self.get_jig_extrude_range(y_local, t_jig, align_mode, wing_type)
        y_mid_jig = (y_j_s + y_j_e) / 2.0

        chord, spar_pct, washout, t, xb_t_list, x_dia = self.get_local_params(p, y_mid_jig)
        
        te_cut = _safe_float(p.get('te_cut'), 0.0)
        d_m, dv_m = self.get_main_spar_dia_at_y(p, y_mid_jig)
        raw_d_r = _safe_float(p.get('rear_spar_dia'), 0.0)
        d_r = raw_d_r
        d_f = _safe_float(p.get('front_spar_dia'), 0.0)
        
        front_dx_root = _safe_float(p.get('front_spar_dx_root', p.get('front_spar_dx', 0.0)))
        front_dx_tip = _safe_float(p.get('front_spar_dx_tip', p.get('front_spar_dx', 0.0)))
        front_dy_root = _safe_float(p.get('front_spar_dy_root', p.get('front_spar_dy', 0.0)))
        front_dy_tip = _safe_float(p.get('front_spar_dy_tip', p.get('front_spar_dy', 0.0)))
        front_dx = front_dx_root * (1 - t) + front_dx_tip * t
        front_dy = front_dy_root * (1 - t) + front_dy_tip * t

        d_f2 = _safe_float(p.get('front_spar2_dia'), -1.0)
        if d_f2 > 0:
            front2_dx_root = _safe_float(p.get('front_spar2_dx_root', p.get('front_spar2_dx', 0.0)))
            front2_dx_tip = _safe_float(p.get('front_spar2_dx_tip', p.get('front_spar2_dx', 0.0)))
            front2_dy_root = _safe_float(p.get('front_spar2_dy_root', p.get('front_spar2_dy', 0.0)))
            front2_dy_tip = _safe_float(p.get('front_spar2_dy_tip', p.get('front_spar2_dy', 0.0)))
            front2_dx = front2_dx_root * (1 - t) + front2_dx_tip * t
            front2_dy = front2_dy_root * (1 - t) + front2_dy_tip * t
        else:
            d_f2 = -1.0
            front2_dx = 0.0
            front2_dy = 0.0

        rear_dx_root = _safe_float(p.get('rear_spar_dx_root', p.get('rear_spar_dx', 0.0)))
        rear_dx_tip = _safe_float(p.get('rear_spar_dx_tip', p.get('rear_spar_dx', 0.0)))
        rear_dy_root = _safe_float(p.get('rear_spar_dy_root', p.get('rear_spar_dy', 0.0)))
        rear_dy_tip = _safe_float(p.get('rear_spar_dy_tip', p.get('rear_spar_dy', 0.0)))
        rear_dx = rear_dx_root * (1 - t) + rear_dx_tip * t
        rear_dy = rear_dy_root * (1 - t) + rear_dy_tip * t
        orig_rear_dx = rear_dx
        orig_rear_dy = rear_dy
        
        # 根リブ基準: y_local がそのまま根リブからの位置
        y_global = y_local
        diag_specs = []
        cutoff_y_limit_jig = None
        base_aoa_s = _safe_float(p.get('base_aoa'), 0.0)
        s_theta_s = np.radians(-base_aoa_s)
        R_spar_s = np.array([[np.cos(s_theta_s), -np.sin(s_theta_s)], [np.sin(s_theta_s), np.cos(s_theta_s)]])

        if p.get('rear_spar_cutoff_act', False):
            y_start = _safe_float(p.get('rear_spar_cutoff_start'), 500.0)
            y_conn = _safe_float(p.get('rear_spar_main_conn'), 800.0)
            if y_start < y_conn:
                y_positions = p.get('y_positions', [])
                cutoff_y_locals = [y for y in y_positions if y <= y_start]
                if cutoff_y_locals:
                    y_start_actual = float(cutoff_y_locals[-1])
                else:
                    y_start_actual = float(y_start)
                cutoff_y_limit_jig = y_start_actual
                _, _, _, last_blend, _, _ = self.get_local_params(p, max(0.0, y_start_actual))
                rdx_s = rear_dx_root * (1 - last_blend) + rear_dx_tip * last_blend
                rdy_s = rear_dy_root * (1 - last_blend) + rear_dy_tip * last_blend
                delta_s = np.array([rdx_s, rdy_s]).dot(R_spar_s.T)
                X_start = float(delta_s[0])
                Z_start = float(delta_s[1])

                if y_mid_jig > y_start_actual:
                    d_r = -1.0
                    rear_dx = 0.0
                    rear_dy = 0.0
                    if y_j_s < y_conn and y_j_e > y_start_actual and raw_d_r > 0 and y_conn > y_start_actual:
                        Y1 = max(y_start_actual, min(y_conn, y_j_s))
                        Y2 = max(y_start_actual, min(y_conn, y_j_e))
                        alpha1 = (y_conn - Y1) / (y_conn - y_start_actual)
                        alpha2 = (y_conn - Y2) / (y_conn - y_start_actual)
                        dh_conn_j, _ = self.get_main_spar_dia_at_y(p, y_conn)
                        r_main_conn_j = dh_conn_j / 2.0
                        norm_xz_j = float(np.hypot(X_start, Z_start))
                        X_conn_j = (X_start / norm_xz_j * r_main_conn_j) if norm_xz_j > 1e-6 else r_main_conn_j
                        Z_conn_j = (Z_start / norm_xz_j * r_main_conn_j) if norm_xz_j > 1e-6 else 0.0
                        diag_specs.append({
                            'rel_C1': (alpha1 * X_start + (1.0 - alpha1) * X_conn_j, alpha1 * Z_start + (1.0 - alpha1) * Z_conn_j),
                            'rel_C2': (alpha2 * X_start + (1.0 - alpha2) * X_conn_j, alpha2 * Z_start + (1.0 - alpha2) * Z_conn_j),
                            'R': raw_d_r / 2.0,
                            't': max(abs(Y2 - Y1), 1e-3),
                        })

        # ジグの厚みと押出基準を考慮した斜めリアスパの長穴判定 (27_4.json等)
        is_c_jig = wing_type in ('Center', '中央', 'center', 'Center (中央)')
        slanted_rear_spec = None
        if d_r > 0 and t_jig > 1e-5 and (abs(rear_dx_tip - rear_dx_root) > 1e-6 or abs(rear_dy_tip - rear_dy_root) > 1e-6):
            y_r_s, y_r_e = y_j_s, y_j_e
            if cutoff_y_limit_jig is not None:
                y_r_s = min(y_r_s, cutoff_y_limit_jig)
                y_r_e = min(y_r_e, cutoff_y_limit_jig)
            if is_c_jig and y_r_s < 0.0 < y_r_e:
                y_r_s = 0.0
                y_r_e = max(abs(y_j_s), abs(y_j_e))
            rear_slot_thick = abs(y_r_e - y_r_s)
            if rear_slot_thick > 1e-5:
                def _rel_rear_at_y_jig(y_val: float) -> Tuple[float, float]:
                    _, _, _, b_val, _, _ = self.get_local_params(p, y_val, y_mid_global=y_val)
                    rdx_v = rear_dx_root * (1.0 - b_val) + rear_dx_tip * b_val
                    rdy_v = rear_dy_root * (1.0 - b_val) + rear_dy_tip * b_val
                    d_v = np.array([rdx_v, rdy_v]).dot(R_spar_s.T)
                    return (float(d_v[0]), float(d_v[1]))
                r_rel_C1 = _rel_rear_at_y_jig(y_r_s)
                r_rel_C2 = _rel_rear_at_y_jig(y_r_e)
                if np.hypot(r_rel_C2[0] - r_rel_C1[0], r_rel_C2[1] - r_rel_C1[1]) >= 1e-4:
                    slanted_rear_spec = {
                        'rel_C1': r_rel_C1,
                        'rel_C2': r_rel_C2,
                        'R': d_r / 2.0,
                        't': rear_slot_thick,
                        'is_slanted_rear': True,
                    }
                    if p.get('jig_split_mode', True):
                        diag_specs.append(slanted_rear_spec)
                        d_r = -1.0

        # 単独設定の斜めコネクタ (diag1_active / diag2_active) にも対応 (中央翼ミラー展開含む)
        if raw_d_r > 0:
            for _, ym, yr in self.get_effective_diag_spars(p):
                lo_d, hi_d = min(ym, yr), max(ym, yr)
                if lo_d <= y_j_e and y_j_s <= hi_d:
                    Y1 = max(lo_d, min(hi_d, y_j_s))
                    Y2 = max(lo_d, min(hi_d, y_j_e))
                    t1 = (Y1 - ym) / (yr - ym)
                    t2 = (Y2 - ym) / (yr - ym)
                    diag_specs.append({
                        't1': t1,
                        't2': t2,
                        'R': raw_d_r / 2.0,
                        't': max(abs(Y2 - Y1), 1e-3),
                    })

        try:
            f1 = p.get('file1') or p.get('file1_path', '')
            f2 = p.get('file2') or p.get('file2_path', '')
            pts1 = self.load_dat(f1)
            pts2 = self.load_dat(f2)
            if len(pts1) == 0 or len(pts2) == 0:
                print(f"Jig generation error at Y={y_local}: Missing valid dat files")
                return None
                
            n_pts = 300
            chord_tip_val = float(p.get('chord_tip', chord) or chord)
            w_foil = (t * chord_tip_val) / max(chord, 1.0)
            blended = self.resample_airfoil(pts1, n_pts) * (1.0 - w_foil) + self.resample_airfoil(pts2, n_pts) * w_foil
            scaled = blended * chord
            
            le_idx = np.argmin(scaled[:, 0])
            u_x_orig, u_y_orig = scaled[:le_idx+1, 0][::-1], scaled[:le_idx+1, 1][::-1]
            l_x_orig, l_y_orig = scaled[le_idx:, 0], scaled[le_idx:, 1]

            if p.get('le_interp_active', False):
                u_x_orig, u_y_orig, l_x_orig, l_y_orig = self.interpolate_leading_edge(
                    u_x_orig, u_y_orig, l_x_orig, l_y_orig, chord,
                    float(p.get('le_interp_range', 10.0)), int(p.get('le_interp_divisions', 50))
                )

            spar_x = chord * (spar_pct / 100.0)
            spar_y_pre = (np.interp(spar_x, u_x_orig, u_y_orig) + np.interp(spar_x, l_x_orig, l_y_orig)) / 2.0

            w_theta = np.radians(-washout)
            R_mat = np.array([[np.cos(w_theta), -np.sin(w_theta)], [np.sin(w_theta), np.cos(w_theta)]])

            scaled_orig = np.vstack((
                np.column_stack((u_x_orig[::-1], u_y_orig[::-1])),
                np.column_stack((l_x_orig[1:], l_y_orig[1:]))
            ))
            rotated = (scaled_orig - [spar_x, spar_y_pre]).dot(R_mat.T) + [spar_x, spar_y_pre]

            le_idx = np.argmin(rotated[:, 0])
            u_x, u_y = rotated[:le_idx+1, 0][::-1], rotated[:le_idx+1, 1][::-1]
            l_x, l_y = rotated[le_idx:, 0], rotated[le_idx:, 1]
            
            base_aoa_val = _safe_float(p.get('base_aoa'), 0.0)
            s_theta = np.radians(-base_aoa_val)
            R_spar = np.array([[np.cos(s_theta), -np.sin(s_theta)], [np.sin(s_theta), np.cos(s_theta)]])
            c_m = np.array([spar_x, spar_y_pre])
            c_r = np.array([rear_dx, rear_dy]).dot(R_spar.T) + c_m
            c_f = np.array([front_dx, front_dy]).dot(R_spar.T) + c_m
            c_f2 = np.array([front2_dx, front2_dy]).dot(R_spar.T) + c_m
            c_r_orig = np.array([orig_rear_dx, orig_rear_dy]).dot(R_spar.T) + c_m
            diag_slot_infos = []
            for ds in diag_specs:
                if 'rel_C1' in ds and 'rel_C2' in ds:
                    diag_slot_infos.append({
                        'C1': c_m + np.array(ds['rel_C1']),
                        'C2': c_m + np.array(ds['rel_C2']),
                        'R': ds['R'],
                        't': ds['t'],
                    })
                elif 't1' in ds and 't2' in ds:
                    vec_mr = c_r_orig - c_m
                    dist_mr = float(np.linalg.norm(vec_mr))
                    if dist_mr > 0:
                        u_mr = vec_mr / dist_mr
                        P_s = c_m + u_mr * (d_m / 2.0)
                        P_e = c_r_orig - u_mr * (raw_d_r / 2.0 - ds['R'])
                        diag_slot_infos.append({
                            'C1': P_s + ds['t1'] * (P_e - P_s),
                            'C2': P_s + ds['t2'] * (P_e - P_s),
                            'R': ds['R'],
                            't': ds['t'],
                        })
            
        except Exception as e:
            print(f"Jig generation error at Y={y_local}: {e}")
            return None

        # Early calculation of TE coordinates
        te_overlap = float(p.get('te_overlap', 10.0))
        te_pad_width = te_cut + te_overlap
        
        if te_pad_width > 0:
            l_pts_rev = np.column_stack((l_x_orig[::-1], l_y_orig[::-1]))
            dist_l = np.zeros(len(l_pts_rev))
            dist_l[1:] = np.cumsum(np.linalg.norm(np.diff(l_pts_rev, axis=0), axis=1))
            
            cut_l_x_te = float(np.interp(te_pad_width, dist_l, l_pts_rev[:, 0]))
            cut_l_y_te = float(np.interp(te_pad_width, dist_l, l_pts_rev[:, 1]))
            
            mask = (dist_l < te_pad_width) & (dist_l > 0)
            inner_pts = l_pts_rev[mask][::-1]
            
            pad_pts_orig = [[cut_l_x_te, cut_l_y_te]]
            if len(inner_pts) > 0:
                pad_pts_orig.extend(inner_pts.tolist())
            pad_pts_orig.append(l_pts_rev[0].tolist())
            
            pad_pts_orig = np.array(pad_pts_orig)
            rotated_pad_pts = (pad_pts_orig - [spar_x, spar_y_pre]).dot(R_mat.T) + [spar_x, spar_y_pre]
            
            te_x_arr = rotated_pad_pts[:, 0]
            te_y_arr = rotated_pad_pts[:, 1]
        else:
            te_x_arr = np.array([])
            te_y_arr = np.array([])

        if p.get('jig_split_mode', True):
            split_res = self.generate_split_jig_at_y(
                p, y_global, c_m, d_m, dv_m, c_f, d_f, c_r, d_r,
                te_x_arr, te_y_arr, j_idx=j_idx, wing_name=wing_name,
                diag_slot_infos=diag_slot_infos, c_f2=c_f2, d_f2=d_f2
            )
            jig_pts = split_res['base_plate']['poly']
            if return_full:
                return {
                    'jig_pts': jig_pts,
                    'split_jig': split_res,
                    'split_layout': split_res['split_layout'],
                    'base_plate': split_res['base_plate'],
                    'jig_feet': split_res['jig_feet'],
                    'supports': split_res['supports'],
                    'diag_polys': split_res.get('diag_polys', []),
                    'wing_pts': rotated.tolist(),
                    'c_m': c_m.tolist(),
                    'd_m': d_m,
                    'dv_m': dv_m,
                    'c_f': c_f.tolist(),
                    'd_f': d_f,
                    'c_f2': c_f2.tolist(),
                    'd_f2': d_f2,
                    'c_r': c_r.tolist(),
                    'd_r': d_r,
                    'y_local': y_local,
                    'y_global': y_global,
                    'j_idx': j_idx,
                    'wing_name': wing_name
                }
            return jig_pts

        # Calculate Base Y
        base_height = float(p.get('jig_base_height', 100.0))
        base_y = c_m[1] - base_height
        jig_wall_thickness = float(p.get('jig_wall_thickness', 10.0))
        
        # Calculate Stopper End X
        stopper_height = float(p.get('jig_te_stopper_height', 10.0))
        if stopper_height > 0 and len(te_x_arr) >= 2:
            stopper_back_x = te_x_arr[-1] + jig_wall_thickness
        elif len(te_x_arr) >= 2:
            stopper_back_x = te_x_arr[-1]
        else:
            stopper_back_x = c_m[0]
            
        # Calculate Slot Centers based on the smallest rib's chordwise midpoint
        chord_root = float(p.get('chord_root', 200.0))
        chord_tip = float(p.get('chord_tip', 200.0))
        if chord_tip <= chord_root:
            min_chord = chord_tip
            spar_pos_min = float(p.get('spar_pos_tip', 30.0))
        else:
            min_chord = chord_root
            spar_pos_min = float(p.get('spar_pos_root', 30.0))
            
        spar_x_min = min_chord * spar_pos_min / 100.0
        slot_center_from_le_min = min_chord / 2.0
        slot_offset_from_spar = slot_center_from_le_min - spar_x_min
        
        slot_center_x = c_m[0] + slot_offset_from_spar
        
        slot_interval = float(p.get('jig_slot_interval', 100.0))
        slot_width = float(p.get('jig_slot_width', 3.0))
        slot_depth = float(p.get('jig_slot_depth', 10.0))
        slot1_x = slot_center_x - slot_interval / 2.0
        slot2_x = slot_center_x + slot_interval / 2.0
        
        # Define base limits
        left_candidates = [(c_m[0] - d_m/2.0) - jig_wall_thickness]
        if d_f > 0:
            left_candidates.append((c_f[0] - d_f/2.0) - jig_wall_thickness)
        if d_f2 > 0 and c_f2 is not None:
            left_candidates.append((c_f2[0] - d_f2/2.0) - jig_wall_thickness)
        front_pillar_left = min(left_candidates)
        slot1_left = slot1_x - slot_width / 2.0
        base_start_x = min(front_pillar_left, slot1_left - jig_wall_thickness)

        # User constraint: jig ends at trailing edge support, unless slot2 or align spar 2 extends further
        slot2_right = slot2_x + slot_width / 2.0
        right_candidates = [stopper_back_x, slot2_right + jig_wall_thickness]
        if d_f2 > 0 and c_f2 is not None:
            right_candidates.append((c_f2[0] + d_f2/2.0) + jig_wall_thickness)
        base_end_x = max(right_candidates)
        
        # Create base poly
        base_thickness = float(p.get('jig_base_thickness', 25.0))
        base_poly = box(base_start_x, base_y, base_end_x, base_y + base_thickness)
        
        angle_deg = float(p.get('jig_pillar_angle', 90.0))
        main_depth_pct = max(5.0, min(300.0, _safe_float(p.get('jig_main_spar_depth_pct'), 60.0)))
        rear_depth_pct = max(5.0, min(300.0, _safe_float(p.get('jig_rear_spar_depth_pct'), 100.0)))
        align_depth_pct = max(5.0, min(300.0, _safe_float(p.get('jig_align_spar_depth_pct'), 100.0)))
        clearances = []
        
        # Helper to create a trapezoidal pillar for a spar
        def create_pillar(c, d, dv=None, depth_pct=60.0):
            if dv is None or dv <= 0: dv = d
            box_w = d + 2.0 * jig_wall_thickness
            box_top_y = (c[1] - dv / 2.0) + dv * (depth_pct / 100.0)
            
            box_left = c[0] - box_w / 2.0
            box_right = c[0] + box_w / 2.0
            
            # Pillar polygon
            dy_down = box_top_y - (base_y + base_thickness)
            if angle_deg < 90.0 and dy_down > 0:
                dx_down = dy_down / np.tan(np.radians(angle_deg))
            else:
                dx_down = 0.0
                
            pillar_pts = [
                (box_left, box_top_y),
                (box_right, box_top_y),
                (box_right + dx_down, base_y + base_thickness),
                (box_right + dx_down, base_y),
                (box_left - dx_down, base_y),
                (box_left - dx_down, base_y + base_thickness),
            ]
            
            # Clearance polygon to subtract from thick base_poly
            y_top = base_y + max(base_thickness, 1000.0)
            dy_up = y_top - box_top_y
            if angle_deg < 90.0 and dy_up > 0:
                dx_up = dy_up / np.tan(np.radians(angle_deg))
            else:
                dx_up = 0.0
                
            clearance_pts = [
                (box_left - dx_up, y_top),
                (box_left, box_top_y),
                (box_right, box_top_y),
                (box_right + dx_up, y_top),
                (box_right + dx_up, y_top + 1000.0),
                (box_left - dx_up, y_top + 1000.0)
            ]
            clearances.append(Polygon(clearance_pts))
            
            return Polygon(pillar_pts)
        
        # Create Solid Pillars
        pillars = []
        if d_f > 0: pillars.append(create_pillar(c_f, d_f, depth_pct=align_depth_pct))
        if d_f2 > 0 and c_f2 is not None: pillars.append(create_pillar(c_f2, d_f2, depth_pct=align_depth_pct))
        if d_m >= 0: pillars.append(create_pillar(c_m, d_m, dv_m, depth_pct=main_depth_pct))
        slanted_r_cut = None
        if d_r >= 0:
            if slanted_rear_spec is not None:
                C1_r = c_m + np.array(slanted_rear_spec['rel_C1'], dtype=float)
                C2_r = c_m + np.array(slanted_rear_spec['rel_C2'], dtype=float)
                R_sr = float(slanted_rear_spec['R'])
                t_sr = float(slanted_rear_spec['t'])
                dp_sr = self._build_slanted_circle_slot_poly(C1_r, C2_r, R_sr, t_sr)
                if dp_sr and not dp_sr.is_empty:
                    L_C_sr = float(np.linalg.norm(C2_r - C1_r))
                    u_sr = (C2_r - C1_r) / L_C_sr
                    S_sr = R_sr * (np.sqrt(L_C_sr**2 + t_sr**2) / t_sr - 1.0)
                    E1_sr, E2_sr = C1_r - u_sr * S_sr, C2_r + u_sr * S_sr
                    sr_w = float(dp_sr.bounds[2] - dp_sr.bounds[0])
                    sr_h = float(dp_sr.bounds[3] - dp_sr.bounds[1])
                    sr_cx = float((dp_sr.bounds[0] + dp_sr.bounds[2]) / 2.0)
                    sr_cy = float((dp_sr.bounds[1] + dp_sr.bounds[3]) / 2.0)
                    pillars.append(create_pillar((sr_cx, sr_cy), sr_w, dv=sr_h, depth_pct=rear_depth_pct))
                    slanted_r_cut = unary_union([dp_sr] + [
                        box(float(pt[0] - R_sr), float(pt[1]), float(pt[0] + R_sr), float(dp_sr.bounds[3] + max(sr_h, R_sr * 2.0) * 3.0))
                        for pt in (E1_sr + tv * (E2_sr - E1_sr) for tv in np.linspace(0.0, 1.0, 25))
                    ]).buffer(0)
                else:
                    pillars.append(create_pillar(c_r, d_r, depth_pct=rear_depth_pct))
            else:
                pillars.append(create_pillar(c_r, d_r, depth_pct=rear_depth_pct))
        
        frame = unary_union(pillars) if pillars else Polygon()
        
        if len(te_x_arr) >= 2:
            # TE solid block from base up to the tracing curve
            te_block_pts = [(te_x_arr[0], base_y)]
            te_block_pts.extend(list(zip(te_x_arr, te_y_arr)))
            te_block_pts.append((te_x_arr[-1], base_y))
            te_block_pts.append((te_x_arr[0], base_y)) # Close
            te_block = Polygon(te_block_pts).buffer(0)
            frame = frame.union(te_block)
            
            # Add TE Stopper wall
            if stopper_height > 0:
                stopper_front_x = te_x_arr[-1]
                stopper_top_y = te_y_arr[-1] + stopper_height
                stopper_poly = box(stopper_front_x, base_y, stopper_back_x, stopper_top_y)
                frame = frame.union(stopper_poly)
                
            # TE Clearance logic to prevent thick base bar from burying TE support
            y_top = base_y + max(base_thickness, 1000.0)
            dy_up_te = y_top - te_y_arr[0]
            if angle_deg < 90.0 and dy_up_te > 0:
                dx_up_te = dy_up_te / np.tan(np.radians(angle_deg))
            else:
                dx_up_te = 0.0
                
            te_clearance_pts = [(te_x_arr[0] - dx_up_te, y_top), (te_x_arr[0], te_y_arr[0])]
            te_clearance_pts.extend(list(zip(te_x_arr, te_y_arr)))
            
            if stopper_height > 0:
                dy_up_stopper = y_top - stopper_top_y
                if angle_deg < 90.0 and dy_up_stopper > 0:
                    dx_up_stopper = dy_up_stopper / np.tan(np.radians(angle_deg))
                else:
                    dx_up_stopper = 0.0
                
                te_clearance_pts.append((stopper_front_x, stopper_top_y))
                te_clearance_pts.append((stopper_back_x, stopper_top_y))
                te_clearance_pts.append((stopper_back_x + dx_up_stopper, y_top))
            else:
                dy_up_te_right = y_top - te_y_arr[-1]
                if angle_deg < 90.0 and dy_up_te_right > 0:
                    dx_up_te_right = dy_up_te_right / np.tan(np.radians(angle_deg))
                else:
                    dx_up_te_right = 0.0
                te_clearance_pts.append((te_x_arr[-1] + dx_up_te_right, y_top))
                
            te_clearance_pts.append((te_x_arr[0] - dx_up_te, y_top)) # close
            te_clearance_poly = Polygon(te_clearance_pts).buffer(0)
            clearances.append(te_clearance_poly)
            
        # Now that ALL clearances (pillars + TE) are collected, process the base
        if clearances:
            base_poly = base_poly.difference(unary_union(clearances))
            
        # Union with solid base
        frame = frame.union(base_poly)
            
        # Cut spar holes (Rectangular boxes, width d, bottom at c_y - d/2)
        if d_f > 0:
            f_cut = box(c_f[0] - d_f/2.0, c_f[1] - d_f/2.0, c_f[0] + d_f/2.0, c_f[1] + d_f * 3.0)
            frame = frame.difference(f_cut)

        if d_f2 > 0 and c_f2 is not None:
            f2_cut = box(c_f2[0] - d_f2/2.0, c_f2[1] - d_f2/2.0, c_f2[0] + d_f2/2.0, c_f2[1] + d_f2 * 3.0)
            frame = frame.difference(f2_cut)
            
        if d_m >= 0:
            dv = dv_m if dv_m >= 0 else d_m
            m_cut = box(c_m[0] - d_m/2.0, c_m[1] - dv/2.0, c_m[0] + d_m/2.0, c_m[1] + dv * 3.0)
            frame = frame.difference(m_cut)
            
        if d_r >= 0:
            if slanted_r_cut is not None and not slanted_r_cut.is_empty:
                frame = frame.difference(slanted_r_cut)
            else:
                r_cut = box(c_r[0] - d_r/2.0, c_r[1] - d_r/2.0, c_r[0] + d_r/2.0, c_r[1] + d_r * 3.0)
                frame = frame.difference(r_cut)
            
        # Slots on the base plate
        s1 = box(slot1_x - slot_width/2.0, base_y - 1.0, slot1_x + slot_width/2.0, base_y + slot_depth)
        s2 = box(slot2_x - slot_width/2.0, base_y - 1.0, slot2_x + slot_width/2.0, base_y + slot_depth)
        frame = frame.difference(s1.union(s2))

        # Extract polygon coordinates
        jig_pts = None
        if getattr(frame, 'geom_type', '') == 'Polygon':
            jig_pts = list(frame.exterior.coords)
        elif getattr(frame, 'geom_type', '') == 'MultiPolygon':
            largest = max(frame.geoms, key=lambda a: a.area)
            jig_pts = list(largest.exterior.coords)
        elif getattr(frame, 'geom_type', '') == 'GeometryCollection':
            polys = [g for g in frame.geoms if getattr(g, 'geom_type', '') == 'Polygon']
            if polys:
                largest = max(polys, key=lambda a: a.area)
                jig_pts = list(largest.exterior.coords)
            
        if return_full:
            return {
                'jig_pts': jig_pts,
                'wing_pts': rotated.tolist(),
                'c_m': c_m.tolist(),
                'd_m': d_m,
                'dv_m': dv_m,
                'c_f': c_f.tolist(),
                'd_f': d_f,
                'c_f2': c_f2.tolist() if c_f2 is not None else [],
                'd_f2': d_f2,
                'c_r': c_r.tolist(),
                'd_r': d_r
            }
        return jig_pts
