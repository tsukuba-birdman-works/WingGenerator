#!/usr/bin/env python3

import os
import numpy as np

try:
    import ezdxf
except ImportError:
    ezdxf = None

try:
    from shapely.geometry import Polygon, LineString
    SHAPELY_AVAILABLE = True
except ImportError:
    SHAPELY_AVAILABLE = False


# ==========================================
# 1. コアロジック層
# ==========================================
class FoamCutterEngine:
    def __init__(self):
        self.cached_file1 = ""
        self.cached_mtime1 = 0
        self.cached_pts1 = None
        
        self.cached_file2 = ""
        self.cached_mtime2 = 0
        self.cached_pts2 = None

    def parse_dxf(self, filepath):
        if ezdxf is None:
            raise ImportError("ezdxf is required. Run: pip install ezdxf")
        doc = ezdxf.readfile(filepath)
        msp = doc.modelspace()
        
        paths = []
        for entity in msp.query('LWPOLYLINE LINE SPLINE ARC POLYLINE'):
            temp_points = []
            if entity.dxftype() in ['LWPOLYLINE', 'POLYLINE']:
                with entity.points() as pts:
                    for p in pts:
                        temp_points.append([p[0], p[1]])
                if entity.closed and len(temp_points) > 0:
                    temp_points.append(temp_points[0])
                    
            elif entity.dxftype() == 'LINE':
                temp_points.append([entity.dxf.start.x, entity.dxf.start.y])
                temp_points.append([entity.dxf.end.x, entity.dxf.end.y])
                
            elif entity.dxftype() in ['SPLINE', 'ARC']:
                try:
                    for p in entity.flattening(distance=0.05):
                        temp_points.append([p[0], p[1]])
                    if entity.dxftype() == 'SPLINE' and entity.closed and len(temp_points) > 0:
                        if not np.allclose(temp_points[0], temp_points[-1], atol=1e-5):
                            temp_points.append(temp_points[0])
                except AttributeError:
                    pass
            if temp_points:
                paths.append(temp_points)
        return self._chain_paths(paths)

    def _chain_paths(self, paths_list):
        if not paths_list:
            return np.array([])
        paths = [np.array(p) for p in paths_list]
        chained = list(paths.pop(0))
        while paths:
            end_pt = chained[-1]
            found_idx, reverse = -1, False
            min_dist = float('inf')
            for i, p in enumerate(paths):
                dist_start = np.linalg.norm(p[0] - end_pt)
                dist_end = np.linalg.norm(p[-1] - end_pt)
                if dist_start < min_dist:
                    min_dist, found_idx, reverse = dist_start, i, False
                if dist_end < min_dist:
                    min_dist, found_idx, reverse = dist_end, i, True
                    
            best_path = paths.pop(found_idx)
            if reverse:
                chained.extend(best_path[::-1])
            else:
                chained.extend(best_path)
                
        cleaned = [chained[0]]
        for pt in chained[1:]:
            if np.linalg.norm(np.array(pt) - np.array(cleaned[-1])) > 1e-4:
                cleaned.append(pt)
        return np.array(cleaned)
        
    def _get_path_length(self, points):
        if len(points) < 2: return 0
        return np.sum(np.linalg.norm(np.diff(points, axis=0), axis=1))

    def _resample_points(self, points, target_count, smooth=False):
        if len(points) < 2:
            return points

        diffs = np.diff(points, axis=0)
        distances = np.cumsum(np.linalg.norm(diffs, axis=1))
        distances = np.insert(distances, 0, 0)
        
        if distances[-1] == 0:
            return np.full((target_count, 2), points[0])

        total_dist = distances[-1]

        # 鋭角の角を検出して保護する（面取り防止）
        corner_indices = [0]
        for i in range(1, len(points)-1):
            v1 = points[i] - points[i-1]
            v2 = points[i+1] - points[i]
            n1 = np.linalg.norm(v1)
            n2 = np.linalg.norm(v2)
            if n1 > 1e-5 and n2 > 1e-5:
                cos_th = np.clip(np.dot(v1, v2) / (n1 * n2), -1.0, 1.0)
                if np.arccos(cos_th) > 0.5: # 約28度以上の折れ曲がり
                    corner_indices.append(i)
        corner_indices.append(len(points)-1)

        c_dists = [distances[idx] for idx in corner_indices]

        # 角の順序を完全に保証し、重なり・反転を防ぐターゲットインデックス計算
        best_t_indices = [int(np.round(cd / total_dist * (target_count - 1))) for cd in c_dists]
        for i in range(1, len(best_t_indices)):
            if best_t_indices[i] <= best_t_indices[i-1]:
                best_t_indices[i] = best_t_indices[i-1] + 1
        if best_t_indices[-1] > target_count - 1:
            best_t_indices[-1] = target_count - 1
            for i in range(len(best_t_indices)-2, -1, -1):
                if best_t_indices[i] >= best_t_indices[i+1]:
                    best_t_indices[i] = best_t_indices[i+1] - 1

        target_distances = np.zeros(target_count)
        for k in range(len(best_t_indices)-1):
            i_start = best_t_indices[k]
            i_end = best_t_indices[k+1]
            d_start = c_dists[k]
            d_end = c_dists[k+1]
            target_distances[i_start:i_end+1] = np.linspace(d_start, d_end, i_end - i_start + 1)

        if not smooth:
            x_interp = np.interp(target_distances, distances, points[:, 0])
            y_interp = np.interp(target_distances, distances, points[:, 1])
            return np.column_stack((x_interp, y_interp))
        else:
            from scipy.interpolate import make_interp_spline
            x_interp = np.zeros(target_count)
            y_interp = np.zeros(target_count)
            
            for k in range(len(corner_indices)-1):
                start_i = corner_indices[k]
                end_i = corner_indices[k+1]
                t_start = best_t_indices[k]
                t_end = best_t_indices[k+1]
                
                t_segment = target_distances[t_start:t_end+1]
                if len(t_segment) == 0:
                    continue

                seg_points = points[start_i:end_i+1]
                seg_dists = distances[start_i:end_i+1]
                
                unique_idx = np.unique(seg_dists, return_index=True)[1]
                seg_dists = seg_dists[unique_idx]
                seg_points = seg_points[unique_idx]
                
                if len(seg_points) < 4:
                    x_interp[t_start:t_end+1] = np.interp(t_segment, seg_dists, seg_points[:, 0])
                    y_interp[t_start:t_end+1] = np.interp(t_segment, seg_dists, seg_points[:, 1])
                else:
                    try:
                        spline_x = make_interp_spline(seg_dists, seg_points[:, 0], k=3)
                        spline_y = make_interp_spline(seg_dists, seg_points[:, 1], k=3)
                        x_interp[t_start:t_end+1] = spline_x(t_segment)
                        y_interp[t_start:t_end+1] = spline_y(t_segment)
                    except Exception:
                        x_interp[t_start:t_end+1] = np.interp(t_segment, seg_dists, seg_points[:, 0])
                        y_interp[t_start:t_end+1] = np.interp(t_segment, seg_dists, seg_points[:, 1])
                        
            return np.column_stack((x_interp, y_interp))

    def _resample_pair_synchronized(self, pts1, pts2, target_pitch=0.5, smooth=False):
        """
        4軸熱線CNC加工における Left/Right プロファイルの幾何特徴（コーナー、前縁、端点）を
        完全に同一のサンプルインデックスに同期させてリサンプリングする。
        これにより、テーパー翼や異形断面の切り出し時に熱線がコーナーを同時に通過し、
        タワー軌道の跳ね・スパイクやガタガタ、フォーム内の斜めえぐれを完全に根絶する。
        """
        if len(pts1) < 2 or len(pts2) < 2:
            return pts1, pts2

        is_closed_1 = np.linalg.norm(pts1[0] - pts1[-1]) < 1e-3
        is_closed_2 = np.linalg.norm(pts2[0] - pts2[-1]) < 1e-3
        is_closed = is_closed_1 and is_closed_2

        def extract_features(pts):
            feats = [0]
            # 鋭角コーナーの抽出 (40度以上の曲がり)
            for i in range(1, len(pts) - 1):
                v1 = pts[i] - pts[i - 1]
                v2 = pts[i + 1] - pts[i]
                n1 = np.linalg.norm(v1)
                n2 = np.linalg.norm(v2)
                if n1 > 1e-5 and n2 > 1e-5:
                    cos_th = np.clip(np.dot(v1, v2) / (n1 * n2), -1.0, 1.0)
                    if np.arccos(cos_th) >= 0.7:  # 約40.1度以上
                        feats.append(i)
            # 開パスの場合、前縁（最小X点）を同期基準点として追加
            if not is_closed:
                min_x_i = int(np.argmin(pts[:, 0]))
                if 2 < min_x_i < len(pts) - 3:
                    if not any(abs(min_x_i - f) <= 2 for f in feats):
                        feats.append(min_x_i)
            feats.append(len(pts) - 1)
            return sorted(list(set(feats)))

        f1 = extract_features(pts1)
        f2 = extract_features(pts2)

        d1 = np.insert(np.cumsum(np.linalg.norm(np.diff(pts1, axis=0), axis=1)), 0, 0)
        total_d1 = d1[-1] if d1[-1] > 1e-6 else 1.0
        s1 = d1 / total_d1

        d2 = np.insert(np.cumsum(np.linalg.norm(np.diff(pts2, axis=0), axis=1)), 0, 0)
        total_d2 = d2[-1] if d2[-1] > 1e-6 else 1.0
        s2 = d2 / total_d2

        matched_pairs = [(0, 0), (len(pts1) - 1, len(pts2) - 1)]

        # コーナー数が一致し、相対位置が順序通り対応している場合
        if len(f1) == len(f2) and all(abs(s1[f1[k]] - s2[f2[k]]) < 0.20 for k in range(len(f1))):
            for k in range(len(f1)):
                matched_pairs.append((f1[k], f2[k]))
        else:
            # コーナー数が異なる場合、近傍対応付けを行い、未対応コーナーは他方に補間点を生成して同期
            matched_2 = set()
            for idx1 in f1:
                if idx1 in (0, len(pts1) - 1):
                    continue
                pos1 = s1[idx1]
                cands = [idx2 for idx2 in f2 if idx2 not in matched_2 and idx2 not in (0, len(pts2) - 1)]
                if cands:
                    best_2 = min(cands, key=lambda idx2: abs(s2[idx2] - pos1))
                    if abs(s2[best_2] - pos1) < 0.08:
                        matched_pairs.append((idx1, best_2))
                        matched_2.add(best_2)
                        continue
                # pts2側に対応する弧長位置の点を同期ポイントとして設定
                idx2_interp = int(np.argmin(np.abs(s2 - pos1)))
                matched_pairs.append((idx1, idx2_interp))

            for idx2 in f2:
                if idx2 in matched_2 or idx2 in (0, len(pts2) - 1):
                    continue
                pos2 = s2[idx2]
                idx1_interp = int(np.argmin(np.abs(s1 - pos2)))
                matched_pairs.append((idx1_interp, idx2))

        pairs = sorted(list(set(matched_pairs)))
        clean_pairs = [pairs[0]]
        for p in pairs[1:]:
            if p[0] > clean_pairs[-1][0] and p[1] > clean_pairs[-1][1]:
                clean_pairs.append(p)
        if clean_pairs[-1] != (len(pts1) - 1, len(pts2) - 1):
            clean_pairs.append((len(pts1) - 1, len(pts2) - 1))

        new_p1, new_p2 = [], []
        for k in range(len(clean_pairs) - 1):
            i1_s, i1_e = clean_pairs[k][0], clean_pairs[k + 1][0]
            i2_s, i2_e = clean_pairs[k][1], clean_pairs[k + 1][1]

            seg1 = pts1[i1_s : i1_e + 1]
            seg2 = pts2[i2_s : i2_e + 1]

            l1 = np.sum(np.linalg.norm(np.diff(seg1, axis=0), axis=1))
            l2 = np.sum(np.linalg.norm(np.diff(seg2, axis=0), axis=1))
            len_seg = max(l1, l2)

            n_pts = max(2, int(np.round(len_seg / target_pitch)) + 1)

            d_seg1 = np.insert(np.cumsum(np.linalg.norm(np.diff(seg1, axis=0), axis=1)), 0, 0)
            d_seg2 = np.insert(np.cumsum(np.linalg.norm(np.diff(seg2, axis=0), axis=1)), 0, 0)

            t1 = np.linspace(0, d_seg1[-1], n_pts)
            t2 = np.linspace(0, d_seg2[-1], n_pts)

            # seg1 interpolation
            if not smooth or len(seg1) < 4:
                r1 = np.column_stack([np.interp(t1, d_seg1, seg1[:, 0]), np.interp(t1, d_seg1, seg1[:, 1])])
            else:
                try:
                    from scipy.interpolate import make_interp_spline
                    u_d, u_idx = np.unique(d_seg1, return_index=True)
                    u_seg = seg1[u_idx]
                    if len(u_seg) >= 4:
                        sp_x = make_interp_spline(u_d, u_seg[:, 0], k=3)
                        sp_y = make_interp_spline(u_d, u_seg[:, 1], k=3)
                        r1 = np.column_stack([sp_x(t1), sp_y(t1)])
                    else:
                        r1 = np.column_stack([np.interp(t1, d_seg1, seg1[:, 0]), np.interp(t1, d_seg1, seg1[:, 1])])
                except Exception:
                    r1 = np.column_stack([np.interp(t1, d_seg1, seg1[:, 0]), np.interp(t1, d_seg1, seg1[:, 1])])

            # seg2 interpolation
            if not smooth or len(seg2) < 4:
                r2 = np.column_stack([np.interp(t2, d_seg2, seg2[:, 0]), np.interp(t2, d_seg2, seg2[:, 1])])
            else:
                try:
                    from scipy.interpolate import make_interp_spline
                    u_d, u_idx = np.unique(d_seg2, return_index=True)
                    u_seg = seg2[u_idx]
                    if len(u_seg) >= 4:
                        sp_x = make_interp_spline(u_d, u_seg[:, 0], k=3)
                        sp_y = make_interp_spline(u_d, u_seg[:, 1], k=3)
                        r2 = np.column_stack([sp_x(t2), sp_y(t2)])
                    else:
                        r2 = np.column_stack([np.interp(t2, d_seg2, seg2[:, 0]), np.interp(t2, d_seg2, seg2[:, 1])])
                except Exception:
                    r2 = np.column_stack([np.interp(t2, d_seg2, seg2[:, 0]), np.interp(t2, d_seg2, seg2[:, 1])])

            if k == 0:
                new_p1.append(r1)
                new_p2.append(r2)
            else:
                new_p1.append(r1[1:])
                new_p2.append(r2[1:])

        return np.vstack(new_p1), np.vstack(new_p2)

    def _shift_path(self, pts, shift_pct):
        if len(pts) <= 1 or shift_pct == 0.0:
            return pts
        is_closed = np.linalg.norm(pts[0] - pts[-1]) < 1e-3
        idx = int((len(pts) - (1 if is_closed else 0)) * (shift_pct / 100.0))
        if idx == 0:
            return pts
        if is_closed:
            core = pts[:-1]
            shifted_core = np.roll(core, -idx, axis=0)
            return np.vstack((shifted_core, shifted_core[0]))
        else:
            return np.roll(pts, -idx, axis=0)

    def _apply_kerf_offset(self, points, kerf, target_count=None):
        if kerf == 0 or len(points) < 2:
            return points
        n_pts = len(points)
        is_closed = np.linalg.norm(points[0] - points[-1]) < 1e-3

        if is_closed and n_pts >= 4:
            if SHAPELY_AVAILABLE:
                try:
                    poly = Polygon(points)
                    if not poly.is_valid:
                        poly = poly.buffer(0)
                    x = points[:, 0]
                    y = points[:, 1]
                    is_ccw = np.sum(x[:-1] * y[1:] - x[1:] * y[:-1]) > 0
                    offset = abs(kerf / 2.0)
                    # 閉ループ外形切削：外側（切り落とし材側）へ拡張
                    buffered = poly.buffer(offset, join_style='mitre', mitre_limit=3.0)
                    if buffered.is_empty:
                        buffered = poly.buffer(offset, join_style='round')
                    if getattr(buffered, 'geom_type', '') == 'MultiPolygon':
                        buffered = max(buffered.geoms, key=lambda a: a.area)
                    if getattr(buffered, 'geom_type', '') == 'Polygon' and not buffered.is_empty:
                        coords = np.array(buffered.exterior.coords)
                        x_b, y_b = coords[:, 0], coords[:, 1]
                        b_is_ccw = np.sum(x_b[:-1] * y_b[1:] - x_b[1:] * y_b[:-1]) > 0
                        if b_is_ccw != is_ccw:
                            coords = coords[::-1]
                        if target_count is not None:
                            return self._resample_points(coords, target_count, smooth=False)
                        return coords
                except Exception:
                    pass

            eff_kerf = -kerf if is_ccw else kerf
            offset = eff_kerf / 2.0

            core = points[:-1]
            p0 = np.roll(core, 1, axis=0)
            p1 = core
            p2 = np.roll(core, -1, axis=0)

            t1 = p1 - p0
            t2 = p2 - p1

            n1 = np.linalg.norm(t1, axis=1, keepdims=True)
            n2 = np.linalg.norm(t2, axis=1, keepdims=True)
            n1[n1 < 1e-10] = 1.0
            n2[n2 < 1e-10] = 1.0
            u1 = t1 / n1
            u2 = t2 / n2

            t = u1 + u2
            nt = np.linalg.norm(t, axis=1, keepdims=True)
            nt[nt < 1e-10] = 1.0
            ut = t / nt

            n = np.column_stack([-ut[:, 1], ut[:, 0]])
            offset_core = p1 + n * offset
            return np.vstack([offset_core, [offset_core[0]]])
        else:
            if SHAPELY_AVAILABLE:
                try:
                    line = LineString(points)
                    offset = kerf / 2.0
                    off_geom = line.offset_curve(offset, join_style='mitre', mitre_limit=3.0)
                    if off_geom.is_empty:
                        off_geom = line.offset_curve(offset, join_style='round')
                    if getattr(off_geom, 'geom_type', '') == 'MultiLineString':
                        off_geom = max(off_geom.geoms, key=lambda g: g.length)
                    off_pts = np.array(off_geom.coords)
                    if len(off_pts) >= 2:
                        if np.linalg.norm(points[0] - off_pts[0]) > np.linalg.norm(points[0] - off_pts[-1]):
                            off_pts = off_pts[::-1]
                        if target_count is not None:
                            return self._resample_points(off_pts, target_count, smooth=False)
                        return off_pts
                except Exception:
                    pass

            offset = kerf / 2.0
            p0 = np.vstack([points[0:1], points[:-1]])
            p1 = points
            p2 = np.vstack([points[1:], points[-1:]])

            t1 = p1 - p0
            t2 = p2 - p1

            n1 = np.linalg.norm(t1, axis=1, keepdims=True)
            n2 = np.linalg.norm(t2, axis=1, keepdims=True)
            zero1 = (n1 < 1e-10)
            zero2 = (n2 < 1e-10)
            n1[zero1] = 1.0
            n2[zero2] = 1.0
            u1 = t1 / n1
            u2 = t2 / n2
            u1[zero1.flatten()] = u2[zero1.flatten()]
            u2[zero2.flatten()] = u1[zero2.flatten()]

            t = u1 + u2
            nt = np.linalg.norm(t, axis=1, keepdims=True)
            zero_t = (nt < 1e-10)
            nt[zero_t] = 1.0
            ut = t / nt
            ut[zero_t.flatten()] = u1[zero_t.flatten()]

            n = np.column_stack([-ut[:, 1], ut[:, 0]])
            return p1 + n * offset


    def find_optimal_rotation(self, f1, f2, ox=0.0, oy=0.0):
        if not f1 or not f2: return 0.0
        pts1 = self.parse_dxf(f1)
        pts2 = self.parse_dxf(f2)
        
        # Apply offsets BEFORE evaluating bounding box
        pts2[:, 0] += ox
        pts2[:, 1] += oy
        
        all_pts = np.vstack((pts1, pts2)).astype(float)
        cx = (np.min(all_pts[:, 0]) + np.max(all_pts[:, 0])) / 2.0
        cy = (np.min(all_pts[:, 1]) + np.max(all_pts[:, 1])) / 2.0
        all_pts -= np.array([cx, cy])

        min_height = float('inf')
        best_angle = 0.0
        # Check angles between -90 and 90 degrees with 0.5 degree precision
        for angle in np.arange(-90.0, 90.0, 0.5):
            rad = np.radians(angle)
            c, s = np.cos(rad), np.sin(rad)
            R = np.array([[c, -s], [s, c]])
            rotated = np.dot(all_pts, R.T)
            height = np.max(rotated[:, 1]) - np.min(rotated[:, 1])
            if height < min_height:
                min_height = height
                best_angle = angle

        return float(best_angle)

    def split_plank_surfaces(self, pts):
        """
        プランクの閉ポリゴンから、(outer_path, inner_path) を抽出する。
        両パスとも上面後端 -> 前縁 -> 下面後端 の順序に揃える。
        プランクとして認識できない場合は None を返す。
        """
        if len(pts) < 10:
            return None

        pts_clean = pts[:-1] if np.linalg.norm(pts[0] - pts[-1]) < 1e-4 else pts
        N = len(pts_clean)
        if N < 10:
            return None

        le_idx = np.argmin(pts_clean[:, 0])
        le_pt = pts_clean[le_idx]

        upper_segs = []
        lower_segs = []
        for i in range(N):
            mid_pt = (pts_clean[i] + pts_clean[(i + 1) % N]) / 2.0
            if mid_pt[1] >= le_pt[1]:
                upper_segs.append((i, mid_pt))
            else:
                lower_segs.append((i, mid_pt))

        if not upper_segs or not lower_segs:
            return None

        idx_u = max(upper_segs, key=lambda s: s[1][0])[0]
        idx_l = max(lower_segs, key=lambda s: s[1][0])[0]

        i1, i2 = min(idx_u, idx_l), max(idx_u, idx_l)
        path1 = pts_clean[i1 + 1 : i2 + 1]
        path2 = np.vstack([pts_clean[i2 + 1:], pts_clean[:i1 + 1]])

        if len(path1) < 2 or len(path2) < 2:
            return None

        min_x_1 = np.min(path1[:, 0])
        min_x_2 = np.min(path2[:, 0])
        if min_x_1 < min_x_2:
            outer_path, inner_path = path1, path2
        else:
            outer_path, inner_path = path2, path1

        if outer_path[0, 1] < outer_path[-1, 1]:
            outer_path = outer_path[::-1]
        if inner_path[0, 1] < inner_path[-1, 1]:
            inner_path = inner_path[::-1]

        # Plank validation: verify that the polygon is actually a hollow plank
        span_out = np.max(outer_path[:, 0]) - np.min(outer_path[:, 0])
        span_inn = np.max(inner_path[:, 0]) - np.min(inner_path[:, 0])
        if span_out < 10.0 or span_inn < 10.0:
            return None
        if min(span_out, span_inn) / max(span_out, span_inn) < 0.7:
            return None
        if abs(np.min(outer_path[:, 0]) - np.min(inner_path[:, 0])) > 15.0:
            return None
        gap_upper = np.linalg.norm(outer_path[0] - inner_path[0])
        gap_lower = np.linalg.norm(outer_path[-1] - inner_path[-1])
        if gap_upper > 15.0 or gap_lower > 15.0:
            return None

        return outer_path, inner_path

    def _extend_open_path(self, path, ext_dist=2.0, ref_ext=None):
        if len(path) < 2:
            return path
        v_start = path[0] - path[1]
        n_start = np.linalg.norm(v_start)
        u_start = (v_start / n_start) if n_start > 1e-6 else np.array([1.0, 0.0])
        d_start = ext_dist

        v_end = path[-1] - path[-2]
        n_end = np.linalg.norm(v_end)
        u_end = (v_end / n_end) if n_end > 1e-6 else np.array([1.0, 0.0])
        d_end = ext_dist

        if ref_ext is not None and len(ref_ext) >= 2:
            rv_s = ref_ext[0] - ref_ext[1]
            rn_s = np.linalg.norm(rv_s)
            if rn_s > 1e-6:
                ru_s = rv_s / rn_s
                if n_start <= 1e-6 or float(np.dot(u_start, ru_s)) < 0.5:
                    u_start = ru_s
                    d_start = max(0.5, float(np.dot(ref_ext[0] - path[0], ru_s)))
            rv_e = ref_ext[-1] - ref_ext[-2]
            rn_e = np.linalg.norm(rv_e)
            if rn_e > 1e-6:
                ru_e = rv_e / rn_e
                if n_end <= 1e-6 or float(np.dot(u_end, ru_e)) < 0.5:
                    u_end = ru_e
                    d_end = max(0.5, float(np.dot(ref_ext[-1] - path[-1], ru_e)))

        p_start = path[0] + u_start * d_start
        p_end = path[-1] + u_end * d_end
        return np.vstack([[p_start], path, [p_end]])

    def compute_trajectory(self, f1, f2, kerf, wire_l, block_w, ox, oy, shift_pct, auto_center=True, reverse_path=False, smooth_curves=False, rotation_angle=0.0, custom_plank_path=False):
        if not f1 or not f2:
            raise ValueError("Files not specified")

        mtime1 = os.path.getmtime(f1) if os.path.exists(f1) else 0
        if f1 != self.cached_file1 or mtime1 != self.cached_mtime1 or self.cached_pts1 is None:
            self.cached_pts1 = self.parse_dxf(f1)
            self.cached_file1, self.cached_mtime1 = f1, mtime1

        mtime2 = os.path.getmtime(f2) if os.path.exists(f2) else 0
        if f2 != self.cached_file2 or mtime2 != self.cached_mtime2 or self.cached_pts2 is None:
            self.cached_pts2 = self.parse_dxf(f2)
            self.cached_file2, self.cached_mtime2 = f2, mtime2

        pts1 = np.copy(self.cached_pts1)
        pts2 = np.copy(self.cached_pts2)

        is_custom_applied = False
        if custom_plank_path:
            split1 = self.split_plank_surfaces(pts1)
            split2 = self.split_plank_surfaces(pts2)
            if split1 is not None and split2 is not None:
                out1, in1 = split1
                out2, in2 = split2

                # Apply robust kerf offset to clean surfaces FIRST before resampling
                in1_kerf_raw = self._apply_kerf_offset(in1, kerf)
                in2_kerf_raw = self._apply_kerf_offset(in2, kerf)
                out1_kerf_raw = self._apply_kerf_offset(out1, -kerf)
                out2_kerf_raw = self._apply_kerf_offset(out2, -kerf)

                in1_kerf, in2_kerf = self._resample_pair_synchronized(in1_kerf_raw, in2_kerf_raw, target_pitch=0.5, smooth=smooth_curves)
                out1_kerf, out2_kerf = self._resample_pair_synchronized(out1_kerf_raw, out2_kerf_raw, target_pitch=0.5, smooth=smooth_curves)

                ext_d = max(kerf, 2.0)
                out1_ext = self._extend_open_path(out1_kerf, ext_dist=ext_d)
                out2_ext = self._extend_open_path(out2_kerf, ext_dist=ext_d)
                in1_ext = self._extend_open_path(in1_kerf, ext_dist=ext_d, ref_ext=out1_ext)
                in2_ext = self._extend_open_path(in2_kerf, ext_dist=ext_d, ref_ext=out2_ext)

                # Sequence: inner (upper->LE->lower) -> return to inner start (upper) -> step to outer start (upper) -> outer (upper->LE->lower) -> close lower edge -> overshoot 5mm
                diff_close1 = in1_ext[-1] - out1_ext[-1]
                norm_close1 = np.linalg.norm(diff_close1)
                u_close1 = diff_close1 / norm_close1 if norm_close1 > 1e-6 else np.array([0.0, 1.0])
                pt1_overshoot = in1_ext[-1] + u_close1 * 5.0

                diff_close2 = in2_ext[-1] - out2_ext[-1]
                norm_close2 = np.linalg.norm(diff_close2)
                u_close2 = diff_close2 / norm_close2 if norm_close2 > 1e-6 else np.array([0.0, 1.0])
                pt2_overshoot = in2_ext[-1] + u_close2 * 5.0

                pts1 = np.vstack([in1_ext, [in1_ext[0]], out1_ext, [in1_ext[-1]], [pt1_overshoot]])
                pts2 = np.vstack([in2_ext, [in2_ext[0]], out2_ext, [in2_ext[-1]], [pt2_overshoot]])
                is_custom_applied = True

        if reverse_path:
            pts1 = pts1[::-1]
            pts2 = pts2[::-1]

        if auto_center:
            all_pts = np.vstack((pts1, pts2))
            cx = (np.min(all_pts[:, 0]) + np.max(all_pts[:, 0])) / 2.0
            cy = (np.min(all_pts[:, 1]) + np.max(all_pts[:, 1])) / 2.0
            pts1 -= np.array([cx, cy])
            pts2 -= np.array([cx, cy])

        if rotation_angle != 0.0:
            rad = np.radians(rotation_angle)
            c, s = np.cos(rad), np.sin(rad)
            R = np.array([[c, -s], [s, c]])
            pts1 = np.dot(pts1, R.T)
            pts2 = np.dot(pts2, R.T)

        pts1[:, 0] += ox; pts1[:, 1] += oy
        pts2[:, 0] += ox; pts2[:, 1] += oy

        if not is_custom_applied:
            pts1 = self._apply_kerf_offset(pts1, kerf)
            pts2 = self._apply_kerf_offset(pts2, kerf)

            pts1, pts2 = self._resample_pair_synchronized(pts1, pts2, target_pitch=0.5, smooth=smooth_curves)
            if shift_pct != 0.0:
                pts1 = self._shift_path(pts1, shift_pct)
                pts2 = self._shift_path(pts2, shift_pct)
        else:
            max_pts = len(pts1)

        margin = (wire_l - block_w) / 2.0
        diff = (pts2 - pts1) * (margin / block_w)
        xy_traj = pts1 - diff
        az_traj = pts2 + diff
        foam_xy = np.copy(pts1)
        foam_az = np.copy(pts2)

        return xy_traj, az_traj, foam_xy, foam_az

    def generate_gcode_string(self, traj_xy, traj_az, foam_xy, foam_az, ex, ey, axes, target_f, spindle_mode, s_value, two_axis=False, custom_plank=False, start_move_cmd="G0", start_feed=None):
        ax_lh, ax_lv, ax_rh, ax_rv = axes
        cmd_m = "M4" if "M4" in spindle_mode else "M3"
        start_cmd = "G1" if str(start_move_cmd).upper().strip().startswith("G1") else "G0"
        if start_cmd == "G1":
            f_start = float(start_feed) if (start_feed is not None and float(start_feed) > 0) else target_f

        if two_axis:
            # 2-DOF Hot Wire Foam Cutter (Horizontal & Vertical, typically X & Y)
            ax_h = ax_lh if ax_lh else "X"
            ax_v = ax_lv if ax_lv else "Y"

            if start_cmd == "G1":
                move_start_line = f"G1 {ax_h}{ex:.3f} {ax_v}{ey:.3f} F{f_start:.1f} ; Move to Entry Point"
            else:
                move_start_line = f"G0 {ax_h}{ex:.3f} {ax_v}{ey:.3f} ; Move to Entry Point"

            gcode = [
                "; 2-Axis (2-DOF) Hot Wire Foam Cutter G-Code",
                "G21 ; Set units to millimeters",
                "G90 ; Absolute positioning",
                move_start_line,
                f"{cmd_m} S{s_value} ; Wire heat ON ({spindle_mode})"
            ]

            dlh, dlv = traj_xy[0][0] - ex, traj_xy[0][1] - ey
            d_ctrl = np.sqrt(dlh**2 + dlv**2)
            d_foam = np.sqrt((foam_xy[0][0] - ex)**2 + (foam_xy[0][1] - ey)**2)
            f_cmd = target_f if d_foam <= 1e-5 else min(target_f * (d_ctrl / d_foam), target_f * 5.0)

            gcode.append(f"G1 {ax_h}{traj_xy[0][0]:.3f} {ax_v}{traj_xy[0][1]:.3f} F{f_cmd:.1f} ; Lead-in")

            for i in range(1, len(traj_xy)):
                val_h, val_v = traj_xy[i]
                comment = ""
                if custom_plank:
                    d_step = np.hypot(traj_xy[i][0] - traj_xy[i-1][0], traj_xy[i][1] - traj_xy[i-1][1])
                    if d_step > 25.0:
                        comment = " ; Return to Upper Inner Start (G1)"
                    elif i == len(traj_xy) - 2:
                        comment = " ; Close lower edge (G1)"
                    elif i == len(traj_xy) - 1:
                        comment = " ; 5mm overshoot (G1, prevent melting)"
                gcode.append(f"G1 {ax_h}{val_h:.3f} {ax_v}{val_v:.3f} F{target_f:.1f}{comment}")

            if not custom_plank:
                dlh_out, dlv_out = ex - traj_xy[-1][0], ey - traj_xy[-1][1]
                d_ctrl_out = np.sqrt(dlh_out**2 + dlv_out**2)
                d_foam_out = np.sqrt((ex - foam_xy[-1][0])**2 + (ey - foam_xy[-1][1])**2)
                f_cmd_out = target_f if d_foam_out <= 1e-5 else min(target_f * (d_ctrl_out / d_foam_out), target_f * 5.0)
                gcode.append(f"G1 {ax_h}{ex:.3f} {ax_v}{ey:.3f} F{f_cmd_out:.1f} ; Lead-out")

            gcode.append("M5 ; Wire heat OFF")
            gcode.append("M30 ; End of program")

            return "\n".join(gcode)

        if start_cmd == "G1":
            move_start_line = f"G1 {ax_lh}{ex:.3f} {ax_lv}{ey:.3f} {ax_rh}{ex:.3f} {ax_rv}{ey:.3f} F{f_start:.1f} ; Move to Entry Point"
        else:
            move_start_line = f"G0 {ax_lh}{ex:.3f} {ax_lv}{ey:.3f} {ax_rh}{ex:.3f} {ax_rv}{ey:.3f} ; Move to Entry Point"

        gcode = [
            "G21 ; Set units to millimeters", 
            "G90 ; Absolute positioning", 
            move_start_line,
            f"{cmd_m} S{s_value} ; Wire heat ON ({spindle_mode})"
        ]
        
        dlh, dlv = traj_xy[0][0] - ex, traj_xy[0][1] - ey
        drh, drv = traj_az[0][0] - ex, traj_az[0][1] - ey
        d_ctrl = np.sqrt(dlh**2 + dlv**2 + drh**2 + drv**2)
        d_foam = np.sqrt((foam_xy[0][0] - ex)**2 + (foam_xy[0][1] - ey)**2)
        
        if d_foam > 1e-5:
            f_cmd = min(target_f * (d_ctrl / d_foam), target_f * 5.0) 
        else:
            f_cmd = target_f
            
        gcode.append(f"G1 {ax_lh}{traj_xy[0][0]:.3f} {ax_lv}{traj_xy[0][1]:.3f} {ax_rh}{traj_az[0][0]:.3f} {ax_rv}{traj_az[0][1]:.3f} F{f_cmd:.1f} ; Lead-in")
        
        for i in range(1, len(traj_xy)):
            dlh = traj_xy[i][0] - traj_xy[i-1][0]
            dlv = traj_xy[i][1] - traj_xy[i-1][1]
            drh = traj_az[i][0] - traj_az[i-1][0]
            drv = traj_az[i][1] - traj_az[i-1][1]
            d_ctrl = np.sqrt(dlh**2 + dlv**2 + drh**2 + drv**2)
            
            d_foam_l = np.sqrt((foam_xy[i][0] - foam_xy[i-1][0])**2 + (foam_xy[i][1] - foam_xy[i-1][1])**2)
            d_foam_r = np.sqrt((foam_az[i][0] - foam_az[i-1][0])**2 + (foam_az[i][1] - foam_az[i-1][1])**2)
            d_foam_max = max(d_foam_l, d_foam_r)
            
            if d_foam_max > 1e-5:
                f_cmd = min(target_f * (d_ctrl / d_foam_max), target_f * 5.0)
            else:
                f_cmd = target_f
            
            val_lh, val_lv = traj_xy[i]
            val_rh, val_rv = traj_az[i]
            comment = ""
            if custom_plank:
                if d_foam_max > 25.0:
                    comment = " ; Return to Upper Inner Start (G1)"
                elif i == len(traj_xy) - 2:
                    comment = " ; Close lower edge (G1)"
                elif i == len(traj_xy) - 1:
                    comment = " ; 5mm overshoot (G1, prevent melting)"
            gcode.append(f"G1 {ax_lh}{val_lh:.3f} {ax_lv}{val_lv:.3f} {ax_rh}{val_rh:.3f} {ax_rv}{val_rv:.3f} F{f_cmd:.1f}{comment}")
            
        if not custom_plank:
            dlh, dlv = ex - traj_xy[-1][0], ey - traj_xy[-1][1]
            drh, drv = ex - traj_az[-1][0], ey - traj_az[-1][1]
            d_ctrl = np.sqrt(dlh**2 + dlv**2 + drh**2 + drv**2)
            d_foam = np.sqrt((ex - foam_xy[-1][0])**2 + (ey - foam_xy[-1][1])**2)
            
            if d_foam > 1e-5:
                f_cmd = min(target_f * (d_ctrl / d_foam), target_f * 5.0)
            else:
                f_cmd = target_f
            
            gcode.append(f"G1 {ax_lh}{ex:.3f} {ax_lv}{ey:.3f} {ax_rh}{ex:.3f} {ax_rv}{ey:.3f} F{f_cmd:.1f} ; Lead-out")

        gcode.append("M5 ; Wire heat OFF")
        gcode.append("M30 ; End of program")
        
        return "\n".join(gcode)