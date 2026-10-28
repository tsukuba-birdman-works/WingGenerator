#!/usr/bin/env python3

import os
import numpy as np

try:
    import ezdxf
except ImportError:
    ezdxf = None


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

        target_distances = np.linspace(0, distances[-1], target_count)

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

        for idx in corner_indices:
            c_dist = distances[idx]
            t_idx = np.argmin(np.abs(target_distances - c_dist))
            if t_idx > 0 and c_dist <= target_distances[t_idx-1]: continue
            if t_idx < target_count - 1 and c_dist >= target_distances[t_idx+1]: continue
            target_distances[t_idx] = c_dist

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
                
                d_start = distances[start_i]
                d_end = distances[end_i]
                
                t_mask = (target_distances >= d_start) & (target_distances <= d_end)
                t_segment = target_distances[t_mask]
                
                if len(t_segment) == 0:
                    continue
                    
                seg_points = points[start_i:end_i+1]
                seg_dists = distances[start_i:end_i+1]
                
                unique_idx = np.unique(seg_dists, return_index=True)[1]
                seg_dists = seg_dists[unique_idx]
                seg_points = seg_points[unique_idx]
                
                if len(seg_points) < 2:
                    x_interp[t_mask] = seg_points[0, 0]
                    y_interp[t_mask] = seg_points[0, 1]
                elif len(seg_points) < 4:
                    x_interp[t_mask] = np.interp(t_segment, seg_dists, seg_points[:, 0])
                    y_interp[t_mask] = np.interp(t_segment, seg_dists, seg_points[:, 1])
                else:
                    try:
                        spline_x = make_interp_spline(seg_dists, seg_points[:, 0], k=3)
                        spline_y = make_interp_spline(seg_dists, seg_points[:, 1], k=3)
                        x_interp[t_mask] = spline_x(t_segment)
                        y_interp[t_mask] = spline_y(t_segment)
                    except Exception:
                        x_interp[t_mask] = np.interp(t_segment, seg_dists, seg_points[:, 0])
                        y_interp[t_mask] = np.interp(t_segment, seg_dists, seg_points[:, 1])
                        
            return np.column_stack((x_interp, y_interp))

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

    def _apply_kerf_offset(self, points, kerf):
        if kerf == 0 or len(points) < 2:
            return points
        offset_points = np.zeros_like(points)
        n_pts = len(points)
        
        is_closed = np.linalg.norm(points[0] - points[-1]) < 1e-3

        if is_closed and n_pts >= 4:
            x = points[:, 0]
            y = points[:, 1]
            is_ccw = np.sum(x[:-1] * y[1:] - x[1:] * y[:-1]) > 0
            # For closed loop exterior cutting, kerf offset must expand outwards into the waste material.
            # In Cartesian coords:
            # - For CCW polygon, left normal (+n) points INWARDS. Thus outward expansion requires -n (-kerf).
            # - For CW polygon, left normal (+n) points OUTWARDS. Thus outward expansion requires +n (+kerf).
            eff_kerf = -kerf if is_ccw else kerf
            offset = eff_kerf / 2.0
        else:
            offset = kerf / 2.0

        for i in range(n_pts):
            if is_closed:
                p0 = points[(i - 1) % (n_pts - 1)] if i == 0 else points[i - 1]
                p1 = points[i]
                p2 = points[(i + 1) % (n_pts - 1)] if i == n_pts - 1 else points[i + 1]
            else:
                p0 = points[i-1] if i > 0 else points[i]
                p1 = points[i]
                p2 = points[i+1] if i < n_pts-1 else points[i]

            t1 = p1 - p0
            t2 = p2 - p1
            
            n1, n2 = np.linalg.norm(t1), np.linalg.norm(t2)
            if n1 < 1e-10 and n2 < 1e-10:
                offset_points[i] = p1
                continue
                
            t1 = t1 / n1 if n1 > 1e-10 else t2 / n2
            t2 = t2 / n2 if n2 > 1e-10 else t1

            t = t1 + t2
            nt = np.linalg.norm(t)
            t = t / nt if nt > 1e-10 else t1

            n = np.array([-t[1], t[0]])
            offset_points[i] = p1 + n * offset
            
        if is_closed:
            offset_points[-1] = offset_points[0]
            
        return offset_points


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

    def _extend_open_path(self, path, ext_dist=2.0):
        if len(path) < 2:
            return path
        v_start = path[0] - path[1]
        n_start = np.linalg.norm(v_start)
        p_start = path[0] + (v_start / n_start) * ext_dist if n_start > 1e-6 else path[0]

        v_end = path[-1] - path[-2]
        n_end = np.linalg.norm(v_end)
        p_end = path[-1] + (v_end / n_end) * ext_dist if n_end > 1e-6 else path[-1]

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

                len_in = max(self._get_path_length(in1), self._get_path_length(in2))
                max_in = max(len(in1), len(in2), int(len_in / 0.5))

                len_out = max(self._get_path_length(out1), self._get_path_length(out2))
                max_out = max(len(out1), len(out2), int(len_out / 0.5))

                in1_res = self._resample_points(in1, max_in, smooth=smooth_curves)
                in2_res = self._resample_points(in2, max_in, smooth=smooth_curves)
                out1_res = self._resample_points(out1, max_out, smooth=smooth_curves)
                out2_res = self._resample_points(out2, max_out, smooth=smooth_curves)

                # Kerf offset: inner path towards cavity (+kerf), outer path towards air (-kerf)
                in1_kerf = self._apply_kerf_offset(in1_res, kerf)
                in2_kerf = self._apply_kerf_offset(in2_res, kerf)
                out1_kerf = self._apply_kerf_offset(out1_res, -kerf)
                out2_kerf = self._apply_kerf_offset(out2_res, -kerf)

                ext_d = max(kerf, 2.0)
                in1_ext = self._extend_open_path(in1_kerf, ext_dist=ext_d)
                in2_ext = self._extend_open_path(in2_kerf, ext_dist=ext_d)
                out1_ext = self._extend_open_path(out1_kerf, ext_dist=ext_d)
                out2_ext = self._extend_open_path(out2_kerf, ext_dist=ext_d)

                # Sequence: inner (upper->LE->lower) -> straight jump to upper start -> outer (upper->LE->lower)
                pts1 = np.vstack([in1_ext, [in1_ext[0]], out1_ext])
                pts2 = np.vstack([in2_ext, [in2_ext[0]], out2_ext])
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
            len1 = self._get_path_length(pts1)
            len2 = self._get_path_length(pts2)
            density_pts = int(max(len1, len2) / 0.5)
            max_pts = max(len(pts1), len(pts2), density_pts)

            pts1 = self._shift_path(self._resample_points(pts1, max_pts, smooth=smooth_curves), shift_pct)
            pts2 = self._shift_path(self._resample_points(pts2, max_pts, smooth=smooth_curves), shift_pct)

            pts1 = self._apply_kerf_offset(pts1, kerf)
            pts2 = self._apply_kerf_offset(pts2, kerf)
        else:
            max_pts = len(pts1)
        margin = (wire_l - block_w) / 2.0
        
        xy_traj, az_traj = [], []
        foam_xy, foam_az = [], [] 
        
        for i in range(max_pts):
            x_s, y_s = pts1[i][0], pts1[i][1]
            u_s, v_s = pts2[i][0], pts2[i][1]

            x_t = x_s - (u_s - x_s) * (margin / block_w)
            y_t = y_s - (v_s - y_s) * (margin / block_w)
            u_t = u_s + (u_s - x_s) * (margin / block_w)
            v_t = v_s + (v_s - y_s) * (margin / block_w)

            xy_traj.append([x_t, y_t])
            az_traj.append([u_t, v_t])
            foam_xy.append([x_s, y_s])
            foam_az.append([u_s, v_s])
            
        return np.array(xy_traj), np.array(az_traj), np.array(foam_xy), np.array(foam_az)

    def generate_gcode_string(self, traj_xy, traj_az, foam_xy, foam_az, ex, ey, axes, target_f, spindle_mode, s_value, two_axis=False):
        ax_lh, ax_lv, ax_rh, ax_rv = axes
        cmd_m = "M4" if "M4" in spindle_mode else "M3"

        if two_axis:
            # 2-DOF Hot Wire Foam Cutter (Horizontal & Vertical, typically X & Y)
            ax_h = ax_lh if ax_lh else "X"
            ax_v = ax_lv if ax_lv else "Y"

            gcode = [
                "; 2-Axis (2-DOF) Hot Wire Foam Cutter G-Code",
                "G21 ; Set units to millimeters",
                "G90 ; Absolute positioning",
                f"G0 {ax_h}{ex:.3f} {ax_v}{ey:.3f} ; Move to Entry Point",
                f"{cmd_m} S{s_value} ; Wire heat ON ({spindle_mode})"
            ]

            dlh, dlv = traj_xy[0][0] - ex, traj_xy[0][1] - ey
            d_ctrl = np.sqrt(dlh**2 + dlv**2)
            d_foam = np.sqrt((foam_xy[0][0] - ex)**2 + (foam_xy[0][1] - ey)**2)
            f_cmd = target_f if d_foam <= 1e-5 else min(target_f * (d_ctrl / d_foam), target_f * 5.0)

            gcode.append(f"G1 {ax_h}{traj_xy[0][0]:.3f} {ax_v}{traj_xy[0][1]:.3f} F{f_cmd:.1f} ; Lead-in")

            for i in range(1, len(traj_xy)):
                val_h, val_v = traj_xy[i]
                gcode.append(f"G1 {ax_h}{val_h:.3f} {ax_v}{val_v:.3f} F{target_f:.1f}")

            dlh_out, dlv_out = ex - traj_xy[-1][0], ey - traj_xy[-1][1]
            d_ctrl_out = np.sqrt(dlh_out**2 + dlv_out**2)
            d_foam_out = np.sqrt((ex - foam_xy[-1][0])**2 + (ey - foam_xy[-1][1])**2)
            f_cmd_out = target_f if d_foam_out <= 1e-5 else min(target_f * (d_ctrl_out / d_foam_out), target_f * 5.0)

            gcode.append(f"G1 {ax_h}{ex:.3f} {ax_v}{ey:.3f} F{f_cmd_out:.1f} ; Lead-out")
            gcode.append("M5 ; Wire heat OFF")
            gcode.append("M30 ; End of program")

            return "\n".join(gcode)

        gcode = [
            "G21 ; Set units to millimeters", 
            "G90 ; Absolute positioning", 
            f"G0 {ax_lh}{ex:.3f} {ax_lv}{ey:.3f} {ax_rh}{ex:.3f} {ax_rv}{ey:.3f} ; Move to Entry Point",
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
            gcode.append(f"G1 {ax_lh}{val_lh:.3f} {ax_lv}{val_lv:.3f} {ax_rh}{val_rh:.3f} {ax_rv}{val_rv:.3f} F{f_cmd:.1f}")
            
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