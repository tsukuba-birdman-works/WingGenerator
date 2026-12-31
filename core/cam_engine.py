import numpy as np
import math
from shapely.geometry import Polygon, Point, LineString
from shapely.geometry.polygon import orient
from shapely.ops import unary_union, nearest_points
from typing import List, Dict, Any, Tuple, Optional

class SpindleCAMEngine:
    def __init__(self):
        pass

    def resample_path(self, path: List[Tuple[float, float]], spacing: float = 1.0) -> List[Tuple[float, float]]:
        """Resample path to ensure points are spaced no further than `spacing` mm apart."""
        if len(path) < 2:
            return path
        new_path = [path[0]]
        for i in range(len(path) - 1):
            p1 = np.array(path[i])
            p2 = np.array(path[i+1])
            d = p2 - p1
            dist = np.linalg.norm(d)
            if dist <= spacing:
                new_path.append(path[i+1])
            else:
                n_segments = int(np.ceil(dist / spacing))
                for j in range(1, n_segments + 1):
                    pt = p1 + d * (j / n_segments)
                    new_path.append((float(pt[0]), float(pt[1])))
        return new_path

    @staticmethod
    def _fit_circle_kasa(pts: np.ndarray) -> Optional[Tuple[float, float, float]]:
        """Fit a circle (cx, cy, r) to 2D points using centroid-shifted Kasa least squares."""
        n = len(pts)
        if n < 3:
            return None
        mx = float(np.mean(pts[:, 0]))
        my = float(np.mean(pts[:, 1]))
        x = pts[:, 0] - mx
        y = pts[:, 1] - my
        A = np.column_stack([2.0 * x, 2.0 * y, np.ones(n, dtype=float)])
        b = x * x + y * y
        try:
            sol, _, rank, _ = np.linalg.lstsq(A, b, rcond=None)
        except np.linalg.LinAlgError:
            return None
        if rank < 3:
            return None
        a, b_c, c = float(sol[0]), float(sol[1]), float(sol[2])
        r2 = a * a + b_c * b_c + c
        if not np.isfinite(r2) or r2 <= 1e-12:
            return None
        return (mx + a, my + b_c, math.sqrt(r2))

    @staticmethod
    def _refine_circle_through_endpoints(
        p0: np.ndarray,
        p1: np.ndarray,
        pts_sub: np.ndarray,
        cx0: float,
        cy0: float,
    ) -> Optional[Tuple[float, float, float]]:
        """Refine circle center along the perpendicular bisector of p0->p1 so dist(c,p0)==dist(c,p1)."""
        dx = float(p1[0] - p0[0])
        dy = float(p1[1] - p0[1])
        L = math.hypot(dx, dy)
        if L <= 1e-5:
            return None
        mx = 0.5 * (float(p0[0]) + float(p1[0]))
        my = 0.5 * (float(p0[1]) + float(p1[1]))
        nx, ny = -dy / L, dx / L
        h = (cx0 - mx) * nx + (cy0 - my) * ny
        half_L = 0.5 * L

        inner = np.asarray(pts_sub[1:-1], dtype=float)
        if len(inner) > 0:
            for _ in range(4):
                cx = mx + h * nx
                cy = my + h * ny
                r = math.hypot(half_L, h)
                if r <= 1e-6:
                    break
                rx = inner[:, 0] - cx
                ry = inner[:, 1] - cy
                di = np.hypot(rx, ry)
                if np.any(di <= 1e-9):
                    break
                res = di - r
                jac = -(rx * nx + ry * ny) / di - (h / r)
                denom = float(np.dot(jac, jac))
                if denom <= 1e-12:
                    break
                dh = -float(np.dot(jac, res)) / denom
                dh = max(-2.0 * r, min(2.0 * r, dh))
                h += dh
                if abs(dh) < 1e-7:
                    break

        cx = mx + h * nx
        cy = my + h * ny
        r = math.hypot(half_L, h)
        if not np.isfinite(cx) or not np.isfinite(cy) or not np.isfinite(r) or r <= 1e-6:
            return None
        return (float(cx), float(cy), float(r))

    @staticmethod
    def _merge_collinear_xy_primitives(
        start_xy: Tuple[float, float],
        prims: List[Dict[str, Any]],
        line_tol: float = 0.005,
    ) -> List[Dict[str, Any]]:
        """Collapse consecutive collinear forward G1 primitives into a single G1 move."""
        cur_list = list(prims)
        while True:
            out: List[Dict[str, Any]] = []
            g1_pts: List[Tuple[float, float]] = []
            cur_xy = (float(start_xy[0]), float(start_xy[1]))

            for prim in cur_list:
                if prim.get('cmd') != 'G1':
                    out.append(prim)
                    g1_pts = []
                    end = prim['end']
                    cur_xy = (float(end[0]), float(end[1]))
                    continue

                end_xy = (float(prim['end'][0]), float(prim['end'][1]))
                if not g1_pts:
                    g1_pts = [cur_xy, end_xy]
                    out.append({'cmd': 'G1', 'end': end_xy})
                    cur_xy = end_xy
                    continue

                p_a = g1_pts[0]
                p_prev = g1_pts[-1]
                dx_tot = end_xy[0] - p_a[0]
                dy_tot = end_xy[1] - p_a[1]
                L_tot = math.hypot(dx_tot, dy_tot)
                dx_seg = end_xy[0] - p_prev[0]
                dy_seg = end_xy[1] - p_prev[1]
                dx_prev = p_prev[0] - g1_pts[-2][0]
                dy_prev = p_prev[1] - g1_pts[-2][1]

                can_merge = False
                if L_tot > 1e-9 and (dx_prev * dx_seg + dy_prev * dy_seg) > 0.0:
                    ux, uy = dx_tot / L_tot, dy_tot / L_tot
                    nx, ny = -uy, ux
                    can_merge = True
                    prev_proj = 0.0
                    for pk in g1_pts[1:]:
                        vx, vy = pk[0] - p_a[0], pk[1] - p_a[1]
                        proj = vx * ux + vy * uy
                        perp = abs(vx * nx + vy * ny)
                        if perp > line_tol or proj < prev_proj - 1e-9 or proj > L_tot + 1e-9:
                            can_merge = False
                            break
                        prev_proj = proj

                if can_merge:
                    out[-1]['end'] = end_xy
                    g1_pts.append(end_xy)
                else:
                    g1_pts = [cur_xy, end_xy]
                    out.append({'cmd': 'G1', 'end': end_xy})
                cur_xy = end_xy

            if len(out) >= len(cur_list):
                return out
            cur_list = out

    def _fit_xy_primitives(
        self,
        pts_2d: List[Tuple[float, float]],
        arc_tol: float = 0.025,
        line_tol: float = 0.005,
        min_radius: float = 0.25,
        max_radius: float = 10000.0,
    ) -> List[Dict[str, Any]]:
        """Fit a 2D polyline into exact/minimal G1 straight moves and G2/G3 circular arcs."""
        if not pts_2d or len(pts_2d) < 2:
            return []

        dedup: List[Tuple[float, float]] = [(float(pts_2d[0][0]), float(pts_2d[0][1]))]
        for pt in pts_2d[1:-1]:
            px, py = float(pt[0]), float(pt[1])
            if math.hypot(px - dedup[-1][0], py - dedup[-1][1]) > 1e-4:
                dedup.append((px, py))
        end_pt = (float(pts_2d[-1][0]), float(pts_2d[-1][1]))
        if math.hypot(end_pt[0] - dedup[-1][0], end_pt[1] - dedup[-1][1]) <= 1e-4 and len(dedup) >= 2:
            dedup[-1] = end_pt
        elif math.hypot(end_pt[0] - dedup[-1][0], end_pt[1] - dedup[-1][1]) > 1e-9:
            dedup.append(end_pt)

        n = len(dedup)
        if n < 2:
            return []

        pts = np.asarray(dedup, dtype=float)

        # Full-circle fast path -> emit 2 semicircular 180-deg G2/G3 arcs
        if n >= 8 and math.hypot(pts[-1, 0] - pts[0, 0], pts[-1, 1] - pts[0, 1]) < 1e-3:
            fit_full = self._fit_circle_kasa(pts[:-1])
            if fit_full is not None:
                cx, cy, r = fit_full
                if min_radius <= r <= max_radius:
                    verts = pts[:-1]
                    radii = np.hypot(verts[:, 0] - cx, verts[:, 1] - cy)
                    max_rad_err = float(np.max(np.abs(radii - r)))
                    if max_rad_err <= arc_tol:
                        v = verts - np.array([cx, cy])
                        v_next = np.roll(v, -1, axis=0)
                        cross = v[:, 0] * v_next[:, 1] - v[:, 1] * v_next[:, 0]
                        dot = v[:, 0] * v_next[:, 0] + v[:, 1] * v_next[:, 1]
                        dthetas = np.arctan2(cross, dot)
                        all_pos = bool(np.all(dthetas > 1e-4))
                        all_neg = bool(np.all(dthetas < -1e-4))
                        total_sw = float(np.sum(dthetas))
                        if (all_pos or all_neg) and float(np.max(np.abs(dthetas))) < 0.55 and abs(abs(total_sw) - 2.0 * math.pi) < 0.05:
                            p0 = (float(pts[0, 0]), float(pts[0, 1]))
                            p_opp = (2.0 * cx - p0[0], 2.0 * cy - p0[1])
                            cmd = 'G3' if total_sw > 0.0 else 'G2'
                            # Split fallback point slices near halfway around the circle
                            cum = np.concatenate([[0.0], np.cumsum(np.abs(dthetas))])
                            half_idx = int(np.argmin(np.abs(cum - math.pi)))
                            half_idx = max(1, min(n - 2, half_idx))
                            pts_h1 = [tuple(map(float, p)) for p in pts[:half_idx + 1]] + [p_opp]
                            pts_h2 = [p_opp] + [tuple(map(float, p)) for p in pts[half_idx:]]
                            return [
                                {'cmd': cmd, 'end': p_opp, 'cx': cx, 'cy': cy, 'r': r, 'pts': pts_h1},
                                {'cmd': cmd, 'end': p0, 'cx': cx, 'cy': cy, 'r': r, 'pts': pts_h2},
                            ]

        def _collinear_span(start_idx: int, tol: float, check_init_ray: bool) -> int:
            best_j = start_idx + 1
            p_a = pts[start_idx]
            p_b0 = pts[start_idx + 1]
            ray_vx = float(p_b0[0] - p_a[0])
            ray_vy = float(p_b0[1] - p_a[1])
            ray_L = math.hypot(ray_vx, ray_vy)
            use_ray = check_init_ray and ray_L >= 0.05
            if use_ray:
                ray_nx, ray_ny = -ray_vy / ray_L, ray_vx / ray_L

            for j in range(start_idx + 2, n):
                pj = pts[j]
                vx = float(pj[0] - p_a[0])
                vy = float(pj[1] - p_a[1])
                L = math.hypot(vx, vy)
                if L <= 1e-9:
                    break
                ux, uy = vx / L, vy / L
                nx, ny = -uy, ux
                if use_ray:
                    if abs(vx * ray_nx + vy * ray_ny) > tol:
                        break
                ok = True
                prev_proj = 0.0
                for k in range(start_idx + 1, j):
                    pk = pts[k]
                    dxk = float(pk[0] - p_a[0])
                    dyk = float(pk[1] - p_a[1])
                    proj = dxk * ux + dyk * uy
                    perp = abs(dxk * nx + dyk * ny)
                    if perp > tol or proj <= prev_proj - 1e-9 or proj >= L + 1e-9:
                        ok = False
                        break
                    prev_proj = proj
                if ok and (float(pj[0] - pts[j - 1][0]) * ux + float(pj[1] - pts[j - 1][1]) * uy) > 0.0:
                    best_j = j
                else:
                    break
            return best_j

        prims: List[Dict[str, Any]] = []
        i = 0
        while i < n - 1:
            j_exact = _collinear_span(i, 1e-4, check_init_ray=True)
            if j_exact >= i + 2:
                prims.append({'cmd': 'G1', 'end': (float(pts[j_exact, 0]), float(pts[j_exact, 1]))})
                i = j_exact
                continue

            j_line = _collinear_span(i, line_tol, check_init_ray=True)

            best_arc: Optional[Dict[str, Any]] = None
            sweep_sign = 0
            for j in range(i + 2, n):
                v_prev = pts[j - 1] - pts[j - 2]
                v_curr = pts[j] - pts[j - 1]
                lp = math.hypot(float(v_prev[0]), float(v_prev[1]))
                lc = math.hypot(float(v_curr[0]), float(v_curr[1]))
                if lp <= 1e-9 or lc <= 1e-9:
                    break
                dot_seg = float(v_prev[0] * v_curr[0] + v_prev[1] * v_curr[1])
                cross_seg = float(v_prev[0] * v_curr[1] - v_prev[1] * v_curr[0])
                if dot_seg <= 0.0:
                    break
                turn = math.atan2(cross_seg, dot_seg)
                if abs(turn) > 0.9:
                    break
                if abs(turn) > 0.015:
                    cur_sign = 1 if turn > 0.0 else -1
                    if sweep_sign == 0:
                        sweep_sign = cur_sign
                    elif cur_sign != sweep_sign:
                        break

                chord_vec = pts[j] - pts[i]
                chord_len = math.hypot(float(chord_vec[0]), float(chord_vec[1]))
                if chord_len > 2.0 * max_radius:
                    break
                if chord_len < 1e-3:
                    continue

                sub = pts[i:j + 1]
                fit0 = self._fit_circle_kasa(sub)
                if fit0 is None:
                    continue
                ref = self._refine_circle_through_endpoints(sub[0], sub[-1], sub, fit0[0], fit0[1])
                if ref is None:
                    continue
                cx, cy, r = ref
                if r < min_radius or r > max_radius:
                    continue

                # Vertex radial accuracy
                v_sub = sub - np.array([cx, cy])
                r_verts = np.hypot(v_sub[:, 0], v_sub[:, 1])
                if float(np.max(np.abs(r_verts - r))) > arc_tol:
                    continue

                # Chord midpoint radial accuracy
                mids = 0.5 * (sub[:-1] + sub[1:])
                r_mids = np.hypot(mids[:, 0] - cx, mids[:, 1] - cy)
                if float(np.max(np.abs(r_mids - r))) > max(arc_tol * 1.5, 0.04):
                    continue

                # Monotonic sweep check & <= ~180 deg cap
                v0 = v_sub[:-1]
                v1 = v_sub[1:]
                cr = v0[:, 0] * v1[:, 1] - v0[:, 1] * v1[:, 0]
                dt = v0[:, 0] * v1[:, 0] + v0[:, 1] * v1[:, 1]
                dth = np.arctan2(cr, dt)
                pos_ok = bool(np.all(dth > -1e-4) and np.any(dth > 1e-4))
                neg_ok = bool(np.all(dth < 1e-4) and np.any(dth < -1e-4))
                if not (pos_ok or neg_ok):
                    continue
                if float(np.max(np.abs(dth))) >= 0.75:
                    continue
                total_sw = float(np.sum(dth))
                if abs(total_sw) < 0.04 or abs(total_sw) > math.pi * 1.02:
                    continue

                # Genuinely curved (sagitta > line_tol)
                sagitta = r * (1.0 - math.cos(0.5 * min(abs(total_sw), math.pi)))
                if sagitta <= line_tol:
                    continue

                # Tangent agreement at start & end edges
                sw_sgn = 1.0 if total_sw > 0.0 else -1.0
                # Unit chord tangent at start & end
                t_start_exp = np.array([-sw_sgn * v_sub[0, 1], sw_sgn * v_sub[0, 0]], dtype=float)
                t_end_exp = np.array([-sw_sgn * v_sub[-1, 1], sw_sgn * v_sub[-1, 0]], dtype=float)
                e_start = sub[1] - sub[0]
                e_end = sub[-1] - sub[-2]
                ln_ts = float(np.linalg.norm(t_start_exp))
                ln_te = float(np.linalg.norm(t_end_exp))
                ln_es = float(np.linalg.norm(e_start))
                ln_ee = float(np.linalg.norm(e_end))
                if ln_ts <= 1e-9 or ln_te <= 1e-9 or ln_es <= 1e-9 or ln_ee <= 1e-9:
                    continue
                ang_s = abs(math.atan2(
                    float(t_start_exp[0] * e_start[1] - t_start_exp[1] * e_start[0]),
                    float(t_start_exp[0] * e_start[0] + t_start_exp[1] * e_start[1]),
                ))
                ang_e = abs(math.atan2(
                    float(t_end_exp[0] * e_end[1] - t_end_exp[1] * e_end[0]),
                    float(t_end_exp[0] * e_end[0] + t_end_exp[1] * e_end[1]),
                ))
                if ang_s > max(0.28, 0.65 * abs(float(dth[0])) + 0.10):
                    continue
                if ang_e > max(0.28, 0.65 * abs(float(dth[-1])) + 0.10):
                    continue

                best_arc = {
                    'j': j,
                    'cmd': 'G3' if total_sw > 0.0 else 'G2',
                    'end': (float(pts[j, 0]), float(pts[j, 1])),
                    'cx': cx,
                    'cy': cy,
                    'r': r,
                    'pts': [tuple(map(float, p)) for p in sub],
                }

            if best_arc is not None and best_arc['j'] > j_line:
                prims.append(best_arc)
                i = best_arc['j']
            else:
                prims.append({'cmd': 'G1', 'end': (float(pts[j_line, 0]), float(pts[j_line, 1]))})
                i = j_line

        return self._merge_collinear_xy_primitives((float(pts[0, 0]), float(pts[0, 1])), prims, line_tol=line_tol)

    @staticmethod
    def _simplify_3d_collinear(
        pts_3d: List[Tuple[float, float, float]],
        tol: float = 0.005,
    ) -> List[Tuple[float, float, float]]:
        """Collapse intermediate collinear 3D ramp points while preserving monotonic advance."""
        if len(pts_3d) <= 2:
            return list(pts_3d)
        pts = np.asarray(pts_3d, dtype=float)
        out = [tuple(map(float, pts[0]))]
        n = len(pts)
        i = 0
        while i < n - 1:
            best_j = i + 1
            pa = pts[i]
            for j in range(i + 2, n):
                pj = pts[j]
                v = pj - pa
                L = float(np.linalg.norm(v))
                if L <= 1e-9:
                    break
                u = v / L
                ok = True
                prev_proj = 0.0
                for k in range(i + 1, j):
                    dk = pts[k] - pa
                    proj = float(np.dot(dk, u))
                    perp = float(np.linalg.norm(dk - proj * u))
                    if perp > tol or proj <= prev_proj - 1e-9 or proj >= L + 1e-9:
                        ok = False
                        break
                    prev_proj = proj
                if ok and float(np.dot(pj - pts[j - 1], u)) > 0.0:
                    best_j = j
                else:
                    break
            out.append(tuple(map(float, pts[best_j])))
            i = best_j
        return out

    @staticmethod
    def _format_xy_primitive(
        cur_xy: Tuple[float, float],
        prim: Dict[str, Any],
        z_val: Optional[float],
        feed_rate: float,
        include_z: bool = True,
    ) -> Tuple[List[str], Tuple[float, float]]:
        """Format a fitted G1/G2/G3 XY primitive with RS-274-safe 3-decimal I/J matching."""
        z_str = f" Z{z_val:.3f}" if (include_z and z_val is not None) else ""
        x0 = round(float(cur_xy[0]), 3)
        y0 = round(float(cur_xy[1]), 3)
        x1 = round(float(prim['end'][0]), 3)
        y1 = round(float(prim['end'][1]), 3)
        cmd = prim['cmd']

        if cmd == 'G1':
            if x1 == x0 and y1 == y0:
                return [], (x0, y0)
            return [f"G1 X{x1:.3f} Y{y1:.3f}{z_str} F{feed_rate:.1f}"], (x1, y1)

        cx = float(prim['cx'])
        cy = float(prim['cy'])
        dx_e = x1 - x0
        dy_e = y1 - y0
        chord_L = math.hypot(dx_e, dy_e)
        if chord_L > 1e-4:
            mx = 0.5 * (x0 + x1)
            my = 0.5 * (y0 + y1)
            nx = -dy_e / chord_L
            ny = dx_e / chord_L
            h = (cx - mx) * nx + (cy - my) * ny
            cx = mx + h * nx
            cy = my + h * ny

        i_base = round(cx - x0, 3)
        j_base = round(cy - y0, 3)
        best_ij = None
        best_err = float('inf')
        best_r = 0.0
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                ic = round(i_base + di * 0.001, 3)
                jc = round(j_base + dj * 0.001, 3)
                r_s = math.hypot(ic, jc)
                r_e = math.hypot(dx_e - ic, dy_e - jc)
                err = abs(r_s - r_e)
                if err < best_err:
                    best_err = err
                    best_ij = (ic, jc)
                    best_r = r_s

        if best_ij is not None and best_r >= 0.05 and best_err <= 0.002 and (chord_L > 1e-4 or best_r >= 0.05):
            ic, jc = best_ij
            return [f"{cmd} X{x1:.3f} Y{y1:.3f}{z_str} I{ic:.3f} J{jc:.3f} F{feed_rate:.1f}"], (x1, y1)

        # Fallback to G1 along original arc vertices
        lines: List[str] = []
        pos = (x0, y0)
        for pt in prim.get('pts', [prim['end']])[1:]:
            px = round(float(pt[0]), 3)
            py = round(float(pt[1]), 3)
            if px != pos[0] or py != pos[1]:
                lines.append(f"G1 X{px:.3f} Y{py:.3f}{z_str} F{feed_rate:.1f}")
                pos = (px, py)
        return lines, pos

    def _emit_path_3d_gcode(
        self,
        path_3d: List[Tuple[float, float, float]],
        feed_rate: float,
        include_z: bool = True,
        raw_path: Optional[List[Tuple[float, float]]] = None,
        arc_tol: float = 0.025,
        line_tol: float = 0.005,
    ) -> List[str]:
        """Emit compact G1/G2/G3 blocks for a 3D pass, collapsing straight edges and fitting arcs."""
        if not path_3d or len(path_3d) < 2:
            return []

        cur_xy = (round(float(path_3d[0][0]), 3), round(float(path_3d[0][1]), 3))
        z_vals = [float(p[2]) for p in path_3d]
        z_min, z_max = min(z_vals), max(z_vals)
        lines: List[str] = []

        if z_max - z_min < 1e-4:
            z_const = z_vals[0]
            use_raw = (
                raw_path is not None
                and len(raw_path) >= 2
                and math.hypot(float(raw_path[0][0]) - float(path_3d[0][0]), float(raw_path[0][1]) - float(path_3d[0][1])) < 1e-3
                and math.hypot(float(raw_path[-1][0]) - float(path_3d[-1][0]), float(raw_path[-1][1]) - float(path_3d[-1][1])) < 1e-3
            )
            pts_2d = [(float(p[0]), float(p[1])) for p in raw_path] if use_raw else [(float(p[0]), float(p[1])) for p in path_3d]
            prims = self._fit_xy_primitives(pts_2d, arc_tol=arc_tol, line_tol=line_tol)
            for prim in prims:
                blk, cur_xy = self._format_xy_primitive(cur_xy, prim, z_const, feed_rate, include_z=include_z)
                lines.extend(blk)
            return lines

        # Z varies along the pass (e.g. holding-tab ramps): partition edges into flat-Z and varying-Z runs
        n_edges = len(path_3d) - 1
        e_idx = 0
        while e_idx < n_edges:
            is_flat = abs(float(path_3d[e_idx + 1][2]) - float(path_3d[e_idx][2])) < 1e-4
            run_end = e_idx + 1
            while run_end < n_edges:
                nxt_flat = abs(float(path_3d[run_end + 1][2]) - float(path_3d[run_end][2])) < 1e-4
                if nxt_flat != is_flat:
                    break
                run_end += 1

            sub_3d = path_3d[e_idx:run_end + 1]
            if is_flat:
                z_run = float(sub_3d[0][2])
                pts_2d = [(float(p[0]), float(p[1])) for p in sub_3d]
                prims = self._fit_xy_primitives(pts_2d, arc_tol=arc_tol, line_tol=line_tol)
                for prim in prims:
                    blk, cur_xy = self._format_xy_primitive(cur_xy, prim, z_run, feed_rate, include_z=include_z)
                    lines.extend(blk)
            else:
                ramp_pts = self._simplify_3d_collinear(sub_3d, tol=min(line_tol, 0.003))
                for pt in ramp_pts[1:]:
                    px = round(float(pt[0]), 3)
                    py = round(float(pt[1]), 3)
                    pz = float(pt[2])
                    z_str = f" Z{pz:.3f}" if include_z else ""
                    lines.append(f"G1 X{px:.3f} Y{py:.3f}{z_str} F{feed_rate:.1f}")
                    cur_xy = (px, py)

            e_idx = run_end

        return lines

    def get_z_at_point(self, x: float, y: float, tab_centers: List[Tuple[float, float]],
                       tab_width: float, cut_z: float, tab_z: float,
                       is_outer: bool, spar_x_coords: List[float], spar_y_shifted: float,
                       tab_angle_deg: float = 45.0) -> float:
        """Return the target Z height. If the tool is within the tab zone, lift towards tab_z using tab_angle_deg."""
        target_z = cut_z
        
        for tx, ty in tab_centers:
            dist = (x - tx)**2 + (y - ty)**2
            dist = dist ** 0.5
            w_half = tab_width / 2.0
            
            if dist < w_half:
                angle_rad = math.radians(tab_angle_deg)
                if angle_rad <= 0:
                    angle_rad = math.radians(90.0)
                
                # Ramp starts from the bottom (cut_z) at dist == w_half
                # and goes UP as dist approaches 0.
                ramp_distance = w_half - dist
                ramp_z = cut_z + (ramp_distance * math.tan(angle_rad))
                
                # Cap the height at tab_z (flat top)
                candidate_z = min(ramp_z, tab_z)
                target_z = max(target_z, candidate_z)
                
        return target_z

    def compute_rib_cam_data(self, rib_res, params: Dict[str, Any]) -> Dict[str, Any]:
        """
        Compute all CAM elements for a single rib:
        offset toolpaths, supports, snap lines, tab centers, and 3D paths (with Z ramps).
        """
        warnings = []

        # 1. Parse CAM parameters
        tool_dia = float(params.get('cam_tool_dia', '2.0'))
        tool_radius = tool_dia / 2.0
        mat_thick = float(params.get('cam_mat_thick', '10.0'))
        safe_z = float(params.get('cam_safe_z', '5.0'))
        feed_rate = float(params.get('cam_feed_rate', '2000'))
        spindle_speed = float(params.get('cam_spindle_speed', '12000'))
        extra_depth = float(params.get('cam_extra_depth', '0.5'))
        tab_thickness = float(params.get('tab_thickness', '3.0'))
        tab_width = float(params.get('truss_tab_width', '4.0'))
        outer_tab_w = float(params.get('outer_tab_width', '6.0'))
        outer_tab_interval = float(params.get('outer_tab_interval', '100.0'))
        tab_angle_deg = float(params.get('tab_angle_deg', '45.0'))
        tabs_active = bool(params.get('tabs_active', True))
        milling_dir = str(params.get('cam_milling_dir', 'Conventional')).strip()

        cut_z = -(mat_thick + extra_depth)
        tab_z = -mat_thick + tab_thickness
        if tab_z > 0.0:
            tab_z = 0.0

        origin_pt = np.array(rib_res.c_m)

        rib_pts = rib_res.final_rib_mod
        final_truss_holes = rib_res.final_truss_holes
        diag_poly_pts_list = rib_res.diag_poly_pts_list

        d_m = float(getattr(rib_res, 'spar_hole_dia', params.get('spar_hole_dia', '0.0')) or 0.0)
        dv_m = float(getattr(rib_res, 'spar_hole_dv', params.get('spar_hole_dv', d_m)) or d_m)
        if hasattr(rib_res, 'hole_m') and rib_res.hole_m is not None and len(rib_res.hole_m) >= 3:
            xs_m = [pt[0] - origin_pt[0] for pt in rib_res.hole_m]
            ys_m = [pt[1] - origin_pt[1] for pt in rib_res.hole_m]
            if d_m <= 0:
                d_m = max(xs_m) - min(xs_m)
            if dv_m <= 0:
                dv_m = max(ys_m) - min(ys_m)
        d_f = float(params.get('front_spar_dia', '0.0') or '0.0')
        d_f2 = float(params.get('front_spar2_dia', '0.0') or '0.0')
        d_r = float(params.get('rear_spar_dia', '0.0') or '0.0')

        d_b1 = float(params.get('bolt1_dia', '0.0') or '0.0')
        d_b2 = float(params.get('bolt2_dia', '0.0') or '0.0')
        # Batchモードでは params['bolt1_dia'] が単体リブ初期値(3.0mm等)のままになるため、
        # 実生成済みの hole_b1 / hole_b2 ジオメトリから正確な穴径を算出する
        if hasattr(rib_res, 'hole_b1') and rib_res.hole_b1 is not None and len(rib_res.hole_b1) >= 3 and len(rib_res.c_b1) >= 2:
            pts_b1 = np.asarray(rib_res.hole_b1, dtype=float)
            d_b1 = float(2.0 * np.mean(np.hypot(pts_b1[:, 0] - float(rib_res.c_b1[0]), pts_b1[:, 1] - float(rib_res.c_b1[1]))))
        if hasattr(rib_res, 'hole_b2') and rib_res.hole_b2 is not None and len(rib_res.hole_b2) >= 3 and len(rib_res.c_b2) >= 2:
            pts_b2 = np.asarray(rib_res.hole_b2, dtype=float)
            d_b2 = float(2.0 * np.mean(np.hypot(pts_b2[:, 0] - float(rib_res.c_b2[0]), pts_b2[:, 1] - float(rib_res.c_b2[1]))))
        d_xb = float(params.get('xbrace_dia', '0.0') or '0.0')

        raw_tab_centers = rib_res[24] if len(rib_res) > 24 else []
        shifted_tab_centers = [(float(pt[0] - origin_pt[0]), float(pt[1] - origin_pt[1])) for pt in raw_tab_centers]

        spar_x_coords = []
        c_f_shifted = None
        c_f2_shifted = None
        c_r_shifted = None
        if d_m > 0:
            r_m = d_m / 2.0
            spar_x_coords.extend([0.0, -r_m, r_m])
        if d_f > 0:
            c_f_shifted = rib_res.c_f - origin_pt
            spar_x_coords.append(float(c_f_shifted[0]))
        if d_f2 > 0 and getattr(rib_res, 'c_f2', None) is not None:
            c_f2_shifted = rib_res.c_f2 - origin_pt
            spar_x_coords.append(float(c_f2_shifted[0]))
        if d_r > 0:
            c_r_shifted = rib_res.c_r - origin_pt
            spar_x_coords.append(float(c_r_shifted[0]))

        inner_toolpaths = []
        outer_toolpaths = []

        def shift_path(pts):
            return [(float(pt[0] - origin_pt[0]), float(pt[1] - origin_pt[1])) for pt in pts]

        # 2. Process Inner Holes
        if hasattr(rib_res, 'hole_m') and rib_res.hole_m is not None and len(rib_res.hole_m) >= 3:
            shifted = shift_path(rib_res.hole_m)
            poly_m = Polygon(shifted)
            if not poly_m.is_valid:
                poly_m = poly_m.buffer(0)
            offset_poly = poly_m.buffer(-tool_radius, resolution=32)
            if offset_poly.is_empty:
                dia_str = f"{d_m:.2f}x{dv_m:.2f}" if abs(d_m - dv_m) > 1e-3 else f"{d_m:.2f}"
                warnings.append(f"Main Spar Hole (dia {dia_str}mm) is too small for tool (dia {tool_dia}mm)")
            else:
                for g in (offset_poly.geoms if offset_poly.geom_type == 'MultiPolygon' else [offset_poly]):
                    inner_toolpaths.append(("Main Spar Hole", list(g.exterior.coords), False, False, None))
        elif d_m > 0 and len(rib_res.hole_m) > 0:
            r_cut = (d_m / 2.0) - tool_radius
            if r_cut <= 0.05:
                warnings.append(f"Main Spar Hole (dia {d_m}mm) is too small for tool (dia {tool_dia}mm)")
            else:
                pts = [(r_cut * np.cos(t), r_cut * np.sin(t)) for t in np.linspace(0, 2*np.pi, 64)]
                inner_toolpaths.append(("Main Spar Hole", pts, False, False, None))

        if d_f > 0 and c_f_shifted is not None and len(rib_res.hole_f) > 0:
            r_cut = (d_f / 2.0) - tool_radius
            if r_cut <= 0.05:
                warnings.append(f"Align Spar 1 Hole (dia {d_f}mm) is too small for tool (dia {tool_dia}mm)")
            else:
                pts = [(c_f_shifted[0] + r_cut * np.cos(t), c_f_shifted[1] + r_cut * np.sin(t)) for t in np.linspace(0, 2*np.pi, 64)]
                inner_toolpaths.append(("Align Spar 1 Hole", pts, False, False, None))

        hole_f2 = getattr(rib_res, 'hole_f2', None)
        if d_f2 > 0 and c_f2_shifted is not None and hole_f2 is not None and len(hole_f2) > 0:
            r_cut = (d_f2 / 2.0) - tool_radius
            if r_cut <= 0.05:
                warnings.append(f"Align Spar 2 Hole (dia {d_f2}mm) is too small for tool (dia {tool_dia}mm)")
            else:
                pts = [(c_f2_shifted[0] + r_cut * np.cos(t), c_f2_shifted[1] + r_cut * np.sin(t)) for t in np.linspace(0, 2*np.pi, 64)]
                inner_toolpaths.append(("Align Spar 2 Hole", pts, False, False, None))

        if d_r > 0 and c_r_shifted is not None and len(rib_res.hole_r) > 0:
            pts_r_arr = np.asarray(rib_res.hole_r, dtype=float)
            radii_r = np.hypot(pts_r_arr[:, 0] - float(rib_res.c_r[0]), pts_r_arr[:, 1] - float(rib_res.c_r[1])) if len(rib_res.c_r) >= 2 else np.array([d_r / 2.0])
            if np.max(np.abs(radii_r - d_r / 2.0)) > 0.02:
                shifted_r = shift_path(rib_res.hole_r)
                poly_r = Polygon(shifted_r)
                if not poly_r.is_valid:
                    poly_r = poly_r.buffer(0)
                offset_poly_r = poly_r.buffer(-tool_radius, resolution=16)
                if offset_poly_r.is_empty:
                    warnings.append(f"Rear Spar Slot Hole is too narrow for tool (dia {tool_dia}mm)")
                else:
                    for g in (offset_poly_r.geoms if offset_poly_r.geom_type == 'MultiPolygon' else [offset_poly_r]):
                        inner_toolpaths.append(("Rear Spar Hole", list(g.exterior.coords), False, False, None))
            else:
                r_cut = (d_r / 2.0) - tool_radius
                if r_cut <= 0.05:
                    warnings.append(f"Rear Spar Hole (dia {d_r}mm) is too small for tool (dia {tool_dia}mm)")
                else:
                    pts = [(c_r_shifted[0] + r_cut * np.cos(t), c_r_shifted[1] + r_cut * np.sin(t)) for t in np.linspace(0, 2*np.pi, 64)]
                    inner_toolpaths.append(("Rear Spar Hole", pts, False, False, None))

        if d_b1 > 0 and len(rib_res.hole_b1) > 0:
            c_b1_shifted = rib_res.c_b1 - origin_pt
            r_cut = (d_b1 / 2.0) - tool_radius
            if r_cut <= 0.05:
                warnings.append(f"Bolt 1 Hole (dia {d_b1}mm) is too small for tool (dia {tool_dia}mm)")
            else:
                pts = [(c_b1_shifted[0] + r_cut * np.cos(t), c_b1_shifted[1] + r_cut * np.sin(t)) for t in np.linspace(0, 2*np.pi, 64)]
                inner_toolpaths.append(("Bolt 1 Hole", pts, False, False, None))

        if d_b2 > 0 and len(rib_res.hole_b2) > 0:
            c_b2_shifted = rib_res.c_b2 - origin_pt
            r_cut = (d_b2 / 2.0) - tool_radius
            if r_cut <= 0.05:
                warnings.append(f"Bolt 2 Hole (dia {d_b2}mm) is too small for tool (dia {tool_dia}mm)")
            else:
                pts = [(c_b2_shifted[0] + r_cut * np.cos(t), c_b2_shifted[1] + r_cut * np.sin(t)) for t in np.linspace(0, 2*np.pi, 64)]
                inner_toolpaths.append(("Bolt 2 Hole", pts, False, False, None))

        for i, ct in enumerate(rib_res.active_xb_centers):
            c_xb_shifted = ct - origin_pt
            r_cut = (d_xb / 2.0) - tool_radius
            if r_cut <= 0.05:
                warnings.append(f"X-Brace Hole {i} (dia {d_xb}mm) is too small for tool (dia {tool_dia}mm)")
            else:
                pts = [(c_xb_shifted[0] + r_cut * np.cos(t), c_xb_shifted[1] + r_cut * np.sin(t)) for t in np.linspace(0, 2*np.pi, 64)]
                inner_toolpaths.append((f"X-Brace Hole {i}", pts, False, False, None))

        for i, diag_poly_pts in enumerate(diag_poly_pts_list):
            if len(diag_poly_pts) > 0:
                shifted = shift_path(diag_poly_pts)
                poly = Polygon(shifted)
                if not poly.is_valid:
                    poly = poly.buffer(0)
                offset_poly = poly.buffer(-tool_radius, resolution=16)
                if offset_poly.is_empty:
                    warnings.append(f"Diagonal Spar Hole {i} is too narrow for tool (dia {tool_dia}mm)")
                else:
                    for g in (offset_poly.geoms if offset_poly.geom_type == 'MultiPolygon' else [offset_poly]):
                        inner_toolpaths.append((f"Diagonal Spar Hole {i}", list(g.exterior.coords), False, False, None))

        for i, h in enumerate(final_truss_holes):
            if len(h) > 0:
                shifted = shift_path(h)
                poly = Polygon(shifted)
                if not poly.is_valid:
                    poly = poly.buffer(0)
                offset_poly = poly.buffer(-tool_radius, resolution=16)
                if offset_poly.is_empty:
                    warnings.append(f"Truss Hole {i} is too narrow for tool (dia {tool_dia}mm)")
                else:
                    for g in (offset_poly.geoms if offset_poly.geom_type == 'MultiPolygon' else [offset_poly]):
                        inner_toolpaths.append((f"Truss Hole {i}", list(g.exterior.coords), False, True, None))

        # 3. Process Outer Contour with Spar Bridges & E-Supports
        poly_rib = None
        if len(rib_pts) > 0:
            shifted = shift_path(rib_pts)
            poly_rib = Polygon(shifted)
            if not poly_rib.is_valid:
                poly_rib = poly_rib.buffer(0)
        poly_rib_orig = poly_rib

        spar_bridge_padding = float(params.get('spar_bridge_padding', '10.0'))
        spar_bridge_thickness = float(params.get('spar_bridge_thickness', '2.0'))
        bridge_z = -mat_thick + spar_bridge_thickness
        if bridge_z > 0: bridge_z = 0.0

        bridge_polys = []
        e_shape_polys = []
        snap_lines = []
        if poly_rib and poly_rib.is_valid:
            for c_shifted, d_spar in [(c_f_shifted if d_f > 0 else None, d_f),
                                      (c_f2_shifted if d_f2 > 0 else None, d_f2),
                                      (c_r_shifted if d_r > 0 else None, d_r)]:
                if c_shifted is not None and d_spar > 0:
                    pt_s = Point(c_shifted[0], c_shifted[1])
                    if not poly_rib.contains(pt_s):
                        pad_r = (d_spar / 2.0) + spar_bridge_padding
                        circle_s = pt_s.buffer(pad_r)
                        
                        p_near, _ = nearest_points(poly_rib.exterior, pt_s)
                        vx, vy = p_near.x - pt_s.x, p_near.y - pt_s.y
                        dist = np.hypot(vx, vy)
                        
                        if dist > 0:
                            ux, uy = vx / dist, vy / dist
                            nx, ny = -uy, ux
                            ext = 2.0
                            p1 = (pt_s.x + nx * pad_r, pt_s.y + ny * pad_r)
                            p2 = (pt_s.x - nx * pad_r, pt_s.y - ny * pad_r)
                            p3 = (p_near.x - nx * pad_r + ux * ext, p_near.y - ny * pad_r + uy * ext)
                            p4 = (p_near.x + nx * pad_r + ux * ext, p_near.y + ny * pad_r + uy * ext)
                            
                            bridge_rect = Polygon([p1, p2, p3, p4])
                            bridge_full = unary_union([circle_s, bridge_rect])
                            bridge_polys.append(bridge_full)

            # Main Spar E-Shape Supports
            main_spar_support_w = float(params.get('main_spar_support_w', '2.0'))
            main_spar_support_h = float(params.get('main_spar_support_h', '5.0'))
            main_spar_support_thick = float(params.get('main_spar_support_thick', '2.0'))
            m_bridge_z = -mat_thick + main_spar_support_thick
            if m_bridge_z > 0: m_bridge_z = 0.0

            if d_m > 0:
                w = main_spar_support_w
                h_bar = main_spar_support_h
                minx, miny, maxx, maxy = poly_rib.bounds
                
                shifted_stringers = []
                if hasattr(rib_res, 'stringer_pts_list') and rib_res.stringer_pts_list:
                    for st_pts in rib_res.stringer_pts_list:
                        s_pts = [(float(pt[0] - origin_pt[0]), float(pt[1] - origin_pt[1])) for pt in st_pts]
                        shifted_stringers.append(Polygon(s_pts))
                        
                def find_clear_x(start_x, w_val, miny_v, maxy_v, stringer_polys, direction):
                    curr_x = start_x
                    while True:
                        leg_box = Polygon([
                            (curr_x - w_val/2, miny_v - 20), (curr_x + w_val/2, miny_v - 20),
                            (curr_x + w_val/2, maxy_v + 20), (curr_x - w_val/2, maxy_v + 20)
                        ])
                        min_dist = float('inf')
                        for sp in stringer_polys:
                            dist = leg_box.distance(sp)
                            if dist < min_dist:
                                min_dist = dist
                        if not stringer_polys or min_dist >= 2.0:
                            break
                        curr_x += direction * 0.5
                    return curr_x
                
                x_left = find_clear_x(-d_m/2.0, w, miny, maxy, shifted_stringers, -1)
                x_right = find_clear_x(d_m/2.0, w, miny, maxy, shifted_stringers, 1)
                x_coords = [x_left, 0.0, x_right]
                
                top_y_vals = []
                bot_y_vals = []
                for x in x_coords:
                    v_line = LineString([(x, miny - 10), (x, maxy + 10)])
                    inter = poly_rib.exterior.intersection(v_line)
                    if not inter.is_empty:
                        pts = []
                        if inter.geom_type == 'Point':
                            pts = [inter.y]
                        elif inter.geom_type in ['MultiPoint', 'GeometryCollection']:
                            pts = [p.y for p in inter.geoms if p.geom_type == 'Point']
                        if pts:
                            top_y_vals.append(max(pts))
                            bot_y_vals.append(min(pts))
                
                if len(top_y_vals) == 3:
                    slope_l = (top_y_vals[1] - top_y_vals[0]) / (x_coords[1] - x_coords[0]) if x_coords[1] != x_coords[0] else 0.0
                    slope_r = (top_y_vals[2] - top_y_vals[1]) / (x_coords[2] - x_coords[1]) if x_coords[2] != x_coords[1] else 0.0
                    
                    left_x = x_coords[0] - w/2
                    left_y_bot = top_y_vals[0] + h_bar - (w/2)*slope_l
                    left_y_top = left_y_bot + w
                    
                    right_x = x_coords[-1] + w/2
                    right_y_bot = top_y_vals[2] + h_bar + (w/2)*slope_r
                    right_y_top = right_y_bot + w
                    
                    bar_poly = Polygon([
                        (left_x, left_y_bot), (x_coords[1], top_y_vals[1] + h_bar), (right_x, right_y_bot),
                        (right_x, right_y_top), (x_coords[1], top_y_vals[1] + h_bar + w), (left_x, left_y_top)
                    ])
                    
                    leg_polys = []
                    for x, y_rib in zip(x_coords, top_y_vals):
                        leg_polys.append(Polygon([
                            (x - w/2, y_rib - 2.0), (x + w/2, y_rib - 2.0),
                            (x + w/2, y_rib + h_bar + w/2.0), (x - w/2, y_rib + h_bar + w/2.0)
                        ]))
                    e_poly_top = unary_union([bar_poly] + leg_polys).simplify(0.001)
                    e_shape_polys.append(e_poly_top)
                
                if len(bot_y_vals) == 3:
                    slope_l = (bot_y_vals[1] - bot_y_vals[0]) / (x_coords[1] - x_coords[0]) if x_coords[1] != x_coords[0] else 0.0
                    slope_r = (bot_y_vals[2] - bot_y_vals[1]) / (x_coords[2] - x_coords[1]) if x_coords[2] != x_coords[1] else 0.0
                    
                    left_x = x_coords[0] - w/2
                    left_y_top = bot_y_vals[0] - h_bar - (w/2)*slope_l
                    left_y_bot = left_y_top - w
                    
                    right_x = x_coords[-1] + w/2
                    right_y_top = bot_y_vals[2] - h_bar + (w/2)*slope_r
                    right_y_bot = right_y_top - w
                    
                    bar_poly = Polygon([
                        (left_x, left_y_top), (x_coords[1], bot_y_vals[1] - h_bar), (right_x, right_y_top),
                        (right_x, right_y_bot), (x_coords[1], bot_y_vals[1] - h_bar - w), (left_x, left_y_bot)
                    ])
                    
                    leg_polys = []
                    for x, y_rib in zip(x_coords, bot_y_vals):
                        leg_polys.append(Polygon([
                            (x - w/2, y_rib - h_bar - w/2.0), (x + w/2, y_rib - h_bar - w/2.0),
                            (x + w/2, y_rib + 2.0), (x - w/2, y_rib + 2.0)
                        ]))
                    e_poly_bot = unary_union([bar_poly] + leg_polys).simplify(0.001)
                    e_shape_polys.append(e_poly_bot)

            original_offset_poly = poly_rib.buffer(tool_radius, resolution=16)
            if bridge_polys:
                for b_poly in bridge_polys:
                    snap_geom = original_offset_poly.exterior.intersection(b_poly.buffer(0.1))
                    if snap_geom.geom_type == 'LineString' and not snap_geom.is_empty:
                        snap_lines.append(list(snap_geom.coords))
                        inner_toolpaths.append(("Spar Bridge Snap Line", list(snap_geom.coords), False, False, bridge_z))
                    elif snap_geom.geom_type == 'MultiLineString':
                        for g in snap_geom.geoms:
                            if not g.is_empty:
                                snap_lines.append(list(g.coords))
                                inner_toolpaths.append(("Spar Bridge Snap Line", list(g.coords), False, False, bridge_z))

            if e_shape_polys:
                for e_poly in e_shape_polys:
                    snap_geom = original_offset_poly.exterior.intersection(e_poly.buffer(0.1))
                    if snap_geom.geom_type == 'LineString' and not snap_geom.is_empty:
                        snap_lines.append(list(snap_geom.coords))
                        inner_toolpaths.append(("Main Spar E-Support Snap", list(snap_geom.coords), False, False, m_bridge_z))
                    elif snap_geom.geom_type == 'MultiLineString':
                        for g in snap_geom.geoms:
                            if not g.is_empty:
                                snap_lines.append(list(g.coords))
                                inner_toolpaths.append(("Main Spar E-Support Snap", list(g.coords), False, False, m_bridge_z))

            all_support_polys = bridge_polys + e_shape_polys
            if all_support_polys:
                poly_rib = unary_union([poly_rib] + all_support_polys)
                if poly_rib.geom_type == 'MultiPolygon':
                    poly_rib = max(poly_rib.geoms, key=lambda p: p.area)
                    
            offset_poly = poly_rib.buffer(tool_radius, resolution=16)
            if offset_poly.is_empty:
                warnings.append("Rib Outer Contour offset failed (shape collapsed)")
            else:
                for g in (offset_poly.geoms if offset_poly.geom_type == 'MultiPolygon' else [offset_poly]):
                    for interior in g.interiors:
                        inner_toolpaths.append(("Support Gap Cutout", list(interior.coords), True, False, None))
                    outer_toolpaths.append(("Rib Outer Contour", list(g.exterior.coords), True, True, None))
        else:
            all_support_polys = []

        # Sort inner toolpaths LE to TE
        def get_min_x(path_tuple):
            path = path_tuple[1]
            if not path: return float('inf')
            return min(pt[0] for pt in path)
        inner_toolpaths.sort(key=get_min_x)

        # Rotate outer toolpaths to start from max X
        for i in range(len(outer_toolpaths)):
            name, path, is_outer, has_tabs, spec_z = outer_toolpaths[i]
            if path and len(path) > 1:
                max_x_idx = max(range(len(path)-1), key=lambda idx: path[idx][0])
                if np.allclose(path[0], path[-1]):
                    path_core = path[:-1]
                else:
                    path_core = path
                rotated_path = path_core[max_x_idx:] + path_core[:max_x_idx]
                rotated_path.append(rotated_path[0])
                outer_toolpaths[i] = (name, rotated_path, is_outer, has_tabs, spec_z)

        # Enforce Milling Direction
        def is_ccw_path(path_list):
            if not path_list or len(path_list) < 3: return True
            area = 0
            for i in range(len(path_list)-1):
                area += (path_list[i+1][0] - path_list[i][0]) * (path_list[i+1][1] + path_list[i][1])
            return area < 0

        for i in range(len(outer_toolpaths)):
            name, path, is_outer, has_tabs, spec_z = outer_toolpaths[i]
            if path and len(path) > 2 and np.allclose(path[0], path[-1]):
                target_ccw = milling_dir.startswith('Climb')
                if is_ccw_path(path) != target_ccw:
                    outer_toolpaths[i] = (name, path[::-1], is_outer, has_tabs, spec_z)

        for i in range(len(inner_toolpaths)):
            name, path, is_outer, has_tabs, spec_z = inner_toolpaths[i]
            if path and len(path) > 2 and np.allclose(path[0], path[-1]):
                target_ccw = milling_dir.startswith('Conventional')
                if is_ccw_path(path) != target_ccw:
                    inner_toolpaths[i] = (name, path[::-1], is_outer, has_tabs, spec_z)

        # Exclusion Zones for Outer Tabs
        exclusion_zones_x = []
        excl_le_te = float(params.get('tab_exclusion_le_te', '30.0'))
        excl_str = float(params.get('tab_exclusion_stringer', '10.0'))

        if poly_rib and poly_rib.is_valid:
            bounds = poly_rib.bounds
            rib_min_x, rib_max_x = bounds[0], bounds[2]
            exclusion_zones_x.append((rib_min_x - 1000.0, rib_min_x + excl_le_te))
            exclusion_zones_x.append((rib_max_x - excl_le_te, rib_max_x + 1000.0))
            
        if hasattr(rib_res, 'stringer_pts_list') and rib_res.stringer_pts_list:
            for st_pts in rib_res.stringer_pts_list:
                s_pts = [(float(pt[0] - origin_pt[0]), float(pt[1] - origin_pt[1])) for pt in st_pts]
                if s_pts:
                    min_sx = min(p[0] for p in s_pts)
                    max_sx = max(p[0] for p in s_pts)
                    exclusion_zones_x.append((min_sx - excl_str, max_sx + excl_str))
                    
        if hasattr(rib_res, 'plank_poly_rot'):
            p_arr = rib_res.plank_poly_rot
            if len(p_arr) > 0:
                p_min_x = min(p[0] for p in p_arr) - origin_pt[0]
                p_max_x = max(p[0] for p in p_arr) - origin_pt[0]
                exclusion_zones_x.append((p_min_x - excl_str, p_min_x + excl_str))
                exclusion_zones_x.append((p_max_x - excl_str, p_max_x + excl_str))

        all_toolpaths_raw = inner_toolpaths + outer_toolpaths
        outer_tab_centers = []
        toolpaths = []

        for name, path, is_outer, has_tabs, specific_z in all_toolpaths_raw:
            dense_path = self.resample_path(path, spacing=1.0)
            if not dense_path: continue
            if np.allclose(dense_path[0], dense_path[-1]):
                dense_path[-1] = dense_path[0]
                
            current_tab_centers = shifted_tab_centers
            if is_outer and tabs_active and outer_tab_interval > 0:
                current_tab_centers = []
                path_len = len(dense_path)
                num_tabs = int(path_len / outer_tab_interval)
                if num_tabs > 0:
                    step = path_len // num_tabs
                    for t_idx in range(step // 2, path_len, step):
                        valid_pt = None
                        search_range = step // 2
                        for offset in range(search_range):
                            for sign in (1, -1):
                                test_idx = t_idx + sign * offset
                                if 0 <= test_idx < path_len:
                                    pt_x = dense_path[test_idx][0]
                                    in_exclusion = False
                                    for ex_min, ex_max in exclusion_zones_x:
                                        if ex_min <= pt_x <= ex_max:
                                            in_exclusion = True
                                            break
                                    if not in_exclusion:
                                        valid_pt = dense_path[test_idx]
                                        break
                            if valid_pt:
                                break
                        if valid_pt:
                            current_tab_centers.append((valid_pt[0], valid_pt[1]))
                outer_tab_centers = current_tab_centers

            cur_tab_w = outer_tab_w if is_outer else tab_width
            def get_target_z(x, y):
                if specific_z is not None:
                    return specific_z
                if has_tabs and tabs_active:
                    return self.get_z_at_point(x, y, current_tab_centers, cur_tab_w, cut_z, tab_z, is_outer, spar_x_coords, 0.0, tab_angle_deg)
                return cut_z

            path_3d = [(float(pt[0]), float(pt[1]), float(get_target_z(pt[0], pt[1]))) for pt in dense_path]
            toolpaths.append({
                'name': name,
                'raw_path': path,
                'dense_path': dense_path,
                'path_3d': path_3d,
                'is_outer': is_outer,
                'has_tabs': has_tabs,
                'specific_z': specific_z
            })

        return {
            'origin_pt': origin_pt,
            'tool_dia': tool_dia,
            'tool_radius': tool_radius,
            'mat_thick': mat_thick,
            'safe_z': safe_z,
            'cut_z': cut_z,
            'tab_z': tab_z,
            'feed_rate': feed_rate,
            'spindle_speed': spindle_speed,
            'extra_depth': extra_depth,
            'tab_thickness': tab_thickness,
            'tab_width': tab_width,
            'outer_tab_w': outer_tab_w,
            'outer_tab_interval': outer_tab_interval,
            'tab_angle_deg': tab_angle_deg,
            'tabs_active': tabs_active,
            'milling_dir': milling_dir,
            'poly_rib_orig': poly_rib_orig,
            'poly_rib_with_supports': poly_rib,
            'bridge_polys': bridge_polys,
            'e_shape_polys': e_shape_polys,
            'all_support_polys': all_support_polys,
            'snap_lines': snap_lines,
            'shifted_tab_centers': shifted_tab_centers,
            'outer_tab_centers': outer_tab_centers,
            'toolpaths': toolpaths,
            'warnings': warnings
        }

    def _add_concave_right_angle_dogbones(
        self,
        orig_poly: Polygon,
        offset_coords: List[Tuple[float, float]],
        tool_radius: float,
        angle_min_deg: float = 60.0,
        angle_max_deg: float = 100.0,
    ) -> Tuple[List[Tuple[float, float]], List[Tuple[float, float]]]:
        """
        ジグ部品の直角（および鋭角）な凹コーナーにドッグボーン（工具半径分コーナー頂点まで
        切り込む往復オーバーカット）をオフセット輪郭パスへ挿入する。
        戻り値: (dogboned_coords, dogbone_centers)
        """
        if orig_poly is None or orig_poly.is_empty or tool_radius <= 1e-4 or len(offset_coords) < 4:
            return offset_coords, []

        norm_poly = orig_poly if orig_poly.is_valid else orig_poly.buffer(0)
        if norm_poly.is_empty:
            return offset_coords, []

        poly_list = list(norm_poly.geoms) if norm_poly.geom_type == 'MultiPolygon' else [norm_poly]
        candidates = []
        for poly_part in poly_list:
            if poly_part.geom_type != 'Polygon' or poly_part.is_empty:
                continue
            ccw_poly = orient(poly_part, sign=1.0)
            raw_pts = list(ccw_poly.exterior.coords)[:-1]
            clean = []
            for pt in raw_pts:
                if not clean or math.hypot(pt[0] - clean[-1][0], pt[1] - clean[-1][1]) > 1e-4:
                    clean.append((float(pt[0]), float(pt[1])))
            if len(clean) > 1 and math.hypot(clean[0][0] - clean[-1][0], clean[0][1] - clean[-1][1]) <= 1e-4:
                clean.pop()
            n = len(clean)
            if n < 3:
                continue
            interior_guard = ccw_poly.buffer(-1e-3)
            for i in range(n):
                p_prev = np.array(clean[(i - 1) % n], dtype=float)
                p_cur = np.array(clean[i], dtype=float)
                p_next = np.array(clean[(i + 1) % n], dtype=float)
                e1 = p_cur - p_prev
                e2 = p_next - p_cur
                l1 = float(np.linalg.norm(e1))
                l2 = float(np.linalg.norm(e2))
                if l1 < 0.5 or l2 < 0.5:
                    continue
                u1 = e1 / l1
                u2 = e2 / l2
                cross = float(u1[0] * u2[1] - u1[1] * u2[0])
                if cross >= -1e-6:
                    continue
                v1 = -u1
                v2 = u2
                dot = max(-1.0, min(1.0, float(v1[0] * v2[0] + v1[1] * v2[1])))
                angle_deg = math.degrees(math.acos(dot))
                if not (angle_min_deg <= angle_deg <= angle_max_deg):
                    continue
                bis = v1 + v2
                bis_len = float(np.linalg.norm(bis))
                if bis_len < 1e-6:
                    continue
                u_out = bis / bis_len
                sin_h = math.sin(math.radians(angle_deg / 2.0))
                if sin_h < 1e-3:
                    continue
                p_off = p_cur + (tool_radius / sin_h) * u_out
                c_dog = p_cur + tool_radius * u_out
                if not interior_guard.is_empty and interior_guard.contains(Point(float(c_dog[0]), float(c_dog[1]))):
                    continue
                candidates.append((p_off, (float(c_dog[0]), float(c_dog[1]))))

        if not candidates:
            return offset_coords, []

        is_closed = len(offset_coords) > 2 and np.allclose(offset_coords[0], offset_coords[-1])
        ring = [(float(pt[0]), float(pt[1])) for pt in (offset_coords[:-1] if is_closed else offset_coords)]
        if len(ring) < 3:
            return offset_coords, []

        match_tol = max(0.25, tool_radius * 0.25)
        idx_to_cdog: Dict[int, Tuple[float, float]] = {}
        for p_off, c_dog in candidates:
            best_idx = -1
            best_dist = match_tol
            for k, rpt in enumerate(ring):
                if k in idx_to_cdog:
                    continue
                d = math.hypot(rpt[0] - p_off[0], rpt[1] - p_off[1])
                if d < best_dist:
                    best_dist = d
                    best_idx = k
            if best_idx >= 0:
                move_len = math.hypot(c_dog[0] - ring[best_idx][0], c_dog[1] - ring[best_idx][1])
                if move_len > 0.05:
                    idx_to_cdog[best_idx] = c_dog

        if not idx_to_cdog:
            return offset_coords, []

        new_ring = []
        dogbone_centers = []
        for k, rpt in enumerate(ring):
            new_ring.append(rpt)
            if k in idx_to_cdog:
                cd = idx_to_cdog[k]
                new_ring.append(cd)
                new_ring.append(rpt)
                dogbone_centers.append(cd)
        if is_closed:
            new_ring.append(new_ring[0])
        return new_ring, dogbone_centers

    def compute_jig_cam_data(self, jig_pts, c_m, params: Dict[str, Any], target_part: str = "All Layout") -> Dict[str, Any]:
        """Compute CAM toolpaths, tab positions, and 3D paths for a jig."""
        if isinstance(jig_pts, dict) and ('split_layout' in jig_pts or 'split_jig' in jig_pts or 'polys' in jig_pts):
            return self.compute_split_jig_cam_data(jig_pts, params, target_part=target_part)

        warnings = []
        tool_dia = float(params.get('cam_tool_dia', '2.0'))
        tool_radius = tool_dia / 2.0
        mat_thick = float(params.get('cam_mat_thick', '10.0'))
        safe_z = float(params.get('cam_safe_z', '5.0'))
        feed_rate = float(params.get('cam_feed_rate', '2000'))
        spindle_speed = float(params.get('cam_spindle_speed', '12000'))
        extra_depth = float(params.get('cam_extra_depth', '0.5'))
        tab_thickness = float(params.get('tab_thickness', '3.0'))
        outer_tab_w = float(params.get('outer_tab_width', '6.0'))
        outer_tab_interval = float(params.get('outer_tab_interval', '100.0'))
        tab_angle_deg = float(params.get('tab_angle_deg', '45.0'))
        tabs_active = bool(params.get('tabs_active', True))
        milling_dir = str(params.get('cam_milling_dir', 'Conventional')).strip()

        cut_z = -(mat_thick + extra_depth)
        tab_z = -mat_thick + tab_thickness
        if tab_z > 0.0:
            tab_z = 0.0

        origin_pt = np.array(c_m)

        def shift_path(pts):
            return [(float(pt[0] - origin_pt[0]), float(pt[1] - origin_pt[1])) for pt in pts]

        shifted = shift_path(jig_pts)
        poly_jig = Polygon(shifted)
        if not poly_jig.is_valid:
            poly_jig = poly_jig.buffer(0)

        offset_poly = poly_jig.buffer(tool_radius, resolution=16)
        if offset_poly.is_empty:
            warnings.append("Jig Outer Contour offset failed (shape collapsed)")
            return {
                'origin_pt': origin_pt, 'tool_dia': tool_dia, 'tool_radius': tool_radius,
                'mat_thick': mat_thick, 'safe_z': safe_z, 'cut_z': cut_z, 'tab_z': tab_z,
                'feed_rate': feed_rate, 'spindle_speed': spindle_speed, 'milling_dir': milling_dir,
                'tabs_active': tabs_active, 'outer_tab_w': outer_tab_w,
                'outer_tab_interval': outer_tab_interval, 'tab_angle_deg': tab_angle_deg,
                'poly_jig': poly_jig, 'outer_tab_centers': [], 'toolpaths': [], 'warnings': warnings
            }

        outer_toolpaths = []
        dogbone_centers_all = []
        for g in (offset_poly.geoms if offset_poly.geom_type == 'MultiPolygon' else [offset_poly]):
            raw_ring, db_centers = self._add_concave_right_angle_dogbones(poly_jig, list(g.exterior.coords), tool_radius)
            dogbone_centers_all.extend(db_centers)
            outer_toolpaths.append(("Jig Outer Contour", raw_ring, True, True, None))

        for i in range(len(outer_toolpaths)):
            name, path, is_outer, has_tabs, spec_z = outer_toolpaths[i]
            if path and len(path) > 2 and np.allclose(path[0], path[-1]):
                path_core = path[:-1]
                max_x_idx = max(range(len(path_core)), key=lambda k: path_core[k][0])
                rotated_path = path_core[max_x_idx:] + path_core[:max_x_idx]
                rotated_path.append(rotated_path[0])
                outer_toolpaths[i] = (name, rotated_path, is_outer, has_tabs, spec_z)

        def is_ccw_path(path_list):
            if not path_list or len(path_list) < 3: return True
            area = 0
            for k in range(len(path_list)-1):
                area += (path_list[k+1][0] - path_list[k][0]) * (path_list[k+1][1] + path_list[k][1])
            return area < 0

        for i in range(len(outer_toolpaths)):
            name, path, is_outer, has_tabs, spec_z = outer_toolpaths[i]
            if path and len(path) > 2 and np.allclose(path[0], path[-1]):
                target_ccw = milling_dir.startswith('Climb')
                if is_ccw_path(path) != target_ccw:
                    outer_toolpaths[i] = (name, path[::-1], is_outer, has_tabs, spec_z)

        outer_tab_centers = []
        toolpaths = []

        for name, raw_path, is_outer, has_tabs, specific_z in outer_toolpaths:
            dense_path = self.resample_path(raw_path, spacing=0.5)
            if len(dense_path) < 2:
                continue

            current_tab_centers = []
            if tabs_active and has_tabs and outer_tab_interval > 0:
                diffs = [np.linalg.norm(np.array(dense_path[k+1]) - np.array(dense_path[k])) for k in range(len(dense_path)-1)]
                total_len = sum(diffs)
                if total_len > outer_tab_interval:
                    num_tabs = max(2, int(total_len / outer_tab_interval))
                    seg_interval = total_len / num_tabs
                    curr_d = 0.0
                    target_d = seg_interval / 2.0
                    for k in range(len(dense_path)-1):
                        d = diffs[k]
                        while curr_d + d >= target_d and len(current_tab_centers) < num_tabs:
                            ratio = (target_d - curr_d) / d if d > 1e-6 else 0.0
                            pt = np.array(dense_path[k]) + ratio * (np.array(dense_path[k+1]) - np.array(dense_path[k]))
                            current_tab_centers.append((float(pt[0]), float(pt[1])))
                            target_d += seg_interval
                        curr_d += d
            outer_tab_centers = current_tab_centers

            def get_target_z(x, y):
                if specific_z is not None:
                    return specific_z
                if has_tabs and tabs_active:
                    return self.get_z_at_point(x, y, current_tab_centers, outer_tab_w, cut_z, tab_z, True, [], 0.0, tab_angle_deg)
                return cut_z

            path_3d = [(float(pt[0]), float(pt[1]), float(get_target_z(pt[0], pt[1]))) for pt in dense_path]
            toolpaths.append({
                'name': name,
                'raw_path': raw_path,
                'dense_path': dense_path,
                'path_3d': path_3d,
                'is_outer': is_outer,
                'has_tabs': has_tabs,
                'specific_z': specific_z
            })

        return {
            'origin_pt': origin_pt,
            'tool_dia': tool_dia,
            'tool_radius': tool_radius,
            'mat_thick': mat_thick,
            'safe_z': safe_z,
            'cut_z': cut_z,
            'tab_z': tab_z,
            'feed_rate': feed_rate,
            'spindle_speed': spindle_speed,
            'milling_dir': milling_dir,
            'tabs_active': tabs_active,
            'outer_tab_w': outer_tab_w,
            'outer_tab_interval': outer_tab_interval,
            'tab_angle_deg': tab_angle_deg,
            'poly_jig': poly_jig,
            'outer_tab_centers': outer_tab_centers,
            'toolpaths': toolpaths,
            'warnings': warnings
        }

    def generate_gcode(self, rib_res, params: Dict[str, Any], is_jig: bool = False) -> Tuple[str, List[str]]:
        """Generate 3-axis CNC router G-code for a single rib."""
        cam_data = self.compute_rib_cam_data(rib_res, params)
        warnings = cam_data['warnings']
        gcode = []

        gcode.append("; 3-Axis Spindle CNC Router G-Code Program")
        gcode.append(f"; Tool: Endmill {cam_data['tool_dia']}mm diameter")
        gcode.append(f"; Material Thickness: {cam_data['mat_thick']}mm (Styrofoam)")
        gcode.append(f"; Cut Feed: F{cam_data['feed_rate']:.1f}, Spindle Speed: S{cam_data['spindle_speed']:.0f}")
        gcode.append("G21 ; Units: Millimeters")
        gcode.append("G90 ; Coordinate system: Absolute")
        gcode.append("G17 ; Plane selection: XY")
        gcode.append(f"G0 Z{cam_data['safe_z']:.3f} ; Raise tool to safe clearance height")
        gcode.append(f"M3 S{cam_data['spindle_speed']:.0f} ; Spindle ON")

        for tp in cam_data['toolpaths']:
            name = tp['name']
            path_3d = tp['path_3d']
            if not path_3d:
                continue
            gcode.append(f"\n; --- Cutting {name} ---")
            start_pt = path_3d[0]
            gcode.append(f"G0 X{start_pt[0]:.3f} Y{start_pt[1]:.3f}")
            gcode.append(f"G1 Z2.000 F1000.0 ; Plunge to start height")
            gcode.append(f"G1 Z{start_pt[2]:.3f} F500.0 ; Plunge to cut depth")

            gcode.extend(self._emit_path_3d_gcode(
                path_3d, cam_data['feed_rate'], include_z=True, raw_path=tp.get('raw_path')
            ))

            gcode.append(f"G0 Z{cam_data['safe_z']:.3f} ; Retract")

        gcode.append("\n; --- Program End ---")
        gcode.append("M5 ; Spindle OFF")
        gcode.append("M30 ; End of program")

        return "\n".join(gcode), warnings

    def generate_jig_gcode(self, jig_pts, c_m, params: Dict[str, Any], target_part: str = "All Layout") -> Tuple[str, List[str]]:
        """Generate 3-axis CNC router G-code for a jig outline."""
        if isinstance(jig_pts, dict) and ('split_layout' in jig_pts or 'split_jig' in jig_pts or 'polys' in jig_pts):
            return self.generate_split_jig_gcode(jig_pts, params, target_part=target_part)

        cam_data = self.compute_jig_cam_data(jig_pts, c_m, params)
        warnings = cam_data['warnings']
        gcode = []

        gcode.append("; 3-Axis Spindle CNC Router G-Code Program (Jig)")
        gcode.append(f"; Tool: Endmill {cam_data['tool_dia']}mm diameter")
        gcode.append(f"; Material Thickness: {cam_data['mat_thick']}mm (Styrofoam)")
        gcode.append(f"; Cut Feed: F{cam_data['feed_rate']:.1f}, Spindle Speed: S{cam_data['spindle_speed']:.0f}")
        gcode.append("G21 ; Units: Millimeters")
        gcode.append("G90 ; Coordinate system: Absolute")
        gcode.append("G17 ; Plane selection: XY")
        gcode.append(f"G0 Z{cam_data['safe_z']:.3f} ; Raise tool to safe clearance height")
        gcode.append(f"M3 S{cam_data['spindle_speed']:.0f} ; Spindle ON")

        for tp in cam_data['toolpaths']:
            name = tp['name']
            path_3d = tp['path_3d']
            if not path_3d:
                continue
            gcode.append(f"\n; --- Cutting {name} ---")
            start_pt = path_3d[0]
            gcode.append(f"G0 X{start_pt[0]:.3f} Y{start_pt[1]:.3f}")
            gcode.append(f"G1 Z2.000 F1000.0 ; Plunge to start height")
            gcode.append(f"G1 Z{start_pt[2]:.3f} F500.0 ; Plunge to cut depth")

            gcode.extend(self._emit_path_3d_gcode(
                path_3d, cam_data['feed_rate'], include_z=True, raw_path=tp.get('raw_path')
            ))

            gcode.append(f"G0 Z{cam_data['safe_z']:.3f} ; Retract")

        gcode.append("\n; --- Program End ---")
        gcode.append("M5 ; Spindle OFF")
        gcode.append("M30 ; End of program")

        return "\n".join(gcode), warnings

    @staticmethod
    def _support_tokens(poly_name: str) -> List[str]:
        """Split a support polygon name like `Support_R'+TE` into uppercase tokens `[\"R'\", \"TE\"]`."""
        s = str(poly_name or '').strip()
        if not s.lower().startswith('support_'):
            return []
        body = s[8:]
        sep = '+' if '+' in body else '_'
        return [tok.strip().upper() for tok in body.split(sep) if tok.strip()]

    @staticmethod
    def _match_split_jig_target_polys(raw_polys: List[Dict[str, Any]], target_part: str) -> Tuple[List[Dict[str, Any]], str]:
        """Filter split-jig layout polygons for `target_part` without mixing distinct parts (e.g. R vs R')."""
        def _has_exact_token(poly_name: str, token: str) -> bool:
            tokens = SpindleCAMEngine._support_tokens(poly_name)
            return token.upper() in tokens

        def _fmt_display(polys: List[Dict[str, Any]], default_name: str) -> str:
            if not polys:
                return default_name
            if len(polys) == 1:
                return str(polys[0].get('name', default_name)).replace('_', ' ')
            return " / ".join(str(p.get('name', '')).replace('_', ' ') for p in polys)

        tp_raw = str(target_part or '').strip()
        tp_norm = tp_raw.lower()
        if (
            tp_norm in ['all', 'all layout', '全パーツ一括', '全パーツ一括 (all layout)', '']
            or 'all layout' in tp_norm
            or '全パーツ' in tp_norm
        ):
            return list(raw_polys), "All Layout"

        # 1. Exact polygon name match (e.g. "Support_R", "Support_R'", "Support_R'+TE", "Base_Plate", "Jig_Foot_1")
        exact = [p for p in raw_polys if str(p.get('name', '')).strip().lower() == tp_norm]
        if exact:
            return exact, _fmt_display(exact, tp_raw)

        # 2. Explicit merged support specs (e.g. "R'+TE", "R+TE")
        if "r'+te" in tp_norm or "rp+te" in tp_norm:
            selected_polys = [
                p for p in raw_polys
                if _has_exact_token(p.get('name', ''), "R'") and _has_exact_token(p.get('name', ''), 'TE')
            ]
            return selected_polys, _fmt_display(selected_polys, "Support R'+TE")

        if 'r+te' in tp_norm or 'r_te' in tp_norm:
            selected_polys = [
                p for p in raw_polys
                if _has_exact_token(p.get('name', ''), 'R') and _has_exact_token(p.get('name', ''), 'TE')
            ]
            return selected_polys, _fmt_display(selected_polys, "Support R+TE")

        # 3. Support token matching (check prime / numbered variants BEFORE base letters)
        token_matchers = [
            ("F'", ("support_f'", "support_fp", "支持部 f'", "f'", "fp"), "Support F'"),
            ("F",  ("support_f", "支持部 f", "前縁", "f"), "Support F"),
            ("M",  ("support_m", "支持部 m", "中央", "m"), "Support M"),
            ("R'2", ("support_r'2", "support_rp2", "支持部 r'2", "r'2", "rp2"), "Support R'2"),
            ("R'", ("support_r'", "support_rp", "支持部 r'", "r'", "rp"), "Support R'"),
            ("R2", ("support_r2", "支持部 r2", "r2"), "Support R2"),
            ("R",  ("support_r", "支持部 r", "後桁", "r"), "Support R"),
            ("TE", ("support_te", "支持部 te", "後縁", "te"), "Support TE"),
        ]
        for tok, aliases, default_label in token_matchers:
            if tp_norm in aliases:
                selected_polys = [p for p in raw_polys if _has_exact_token(p.get('name', ''), tok)]
                return selected_polys, _fmt_display(selected_polys, default_label)

        # 4. Base plate
        if 'base_plate' in tp_norm or 'ベースプレート' in tp_norm or tp_norm == 'base':
            selected_polys = [p for p in raw_polys if 'base_plate' in p['name'].lower() or 'base' in p['name'].lower()]
            return selected_polys, "Base Plate"

        # 5. Jig foot: output only a single foot (not a pair of two)
        if 'foot' in tp_norm or 'feet' in tp_norm or 'ジグ足' in tp_norm or '足' in tp_norm:
            foot_polys = [p for p in raw_polys if 'foot' in p['name'].lower() or 'feet' in p['name'].lower()]
            selected_polys = foot_polys[:1]
            return selected_polys, "Jig Foot"

        # 6. No match -> return empty rather than dumping the entire layout
        return [], tp_raw

    def compute_split_jig_cam_data(self, split_res: Dict[str, Any], params: Dict[str, Any], target_part: str = "All Layout") -> Dict[str, Any]:
        """
        Compute CAM toolpaths, tab positions, and 3D paths for a split jig.
        Supports all-in-one sheet nesting or part-by-part cutting (Support F, M, R, TE, Base Plate, Jig Feet).
        Multi-depth stepdown cutting, text marking engraving, and orbital hole boring.
        """
        warnings = []
        tool_dia = float(params.get('cam_tool_dia', '2.0'))
        tool_radius = tool_dia / 2.0
        mat_thick = float(params.get('cam_mat_thick', '9.0'))
        safe_z = float(params.get('cam_safe_z', '5.0'))
        feed_rate = float(params.get('cam_feed_rate', '2000'))
        spindle_speed = float(params.get('cam_spindle_speed', '12000'))
        extra_depth = float(params.get('cam_extra_depth', '0.5'))
        tab_thickness = float(params.get('tab_thickness', '3.0'))
        outer_tab_w = float(params.get('outer_tab_width', '6.0'))
        outer_tab_interval = float(params.get('outer_tab_interval', '80.0'))
        tab_angle_deg = float(params.get('tab_angle_deg', '45.0'))
        tabs_active = bool(params.get('tabs_active', True))
        milling_dir = str(params.get('cam_milling_dir', 'Conventional')).strip()

        stepdown = max(0.2, float(params.get('jig_cam_stepdown', 2.0)))
        raw_mark_act = params.get('jig_cam_marking_act', True)
        if isinstance(raw_mark_act, str):
            marking_act = raw_mark_act.strip().lower() not in ('false', '0', 'no', 'off')
        else:
            marking_act = bool(raw_mark_act)
        marking_depth = max(0.1, float(params.get('jig_cam_marking_depth', 0.5)))
        marking_feed = max(100.0, float(params.get('jig_cam_marking_feed', 1500.0)))

        cut_z = -(mat_thick + extra_depth)
        tab_z = -mat_thick + tab_thickness
        if tab_z > 0.0:
            tab_z = 0.0

        total_depth = mat_thick + extra_depth
        num_passes = max(1, int(math.ceil(total_depth / stepdown)))
        actual_dz = total_depth / num_passes
        z_passes = [-actual_dz * (i + 1) for i in range(num_passes)]
        z_passes[-1] = cut_z

        if isinstance(split_res, dict) and 'split_layout' in split_res:
            split_layout = split_res['split_layout']
        elif isinstance(split_res, dict) and 'polys' in split_res:
            split_layout = split_res
        elif isinstance(split_res, dict) and 'split_jig' in split_res and 'split_layout' in split_res['split_jig']:
            split_layout = split_res['split_jig']['split_layout']
        else:
            return self.compute_jig_cam_data(split_res.get('jig_pts', []), split_res.get('c_m', [0, 0]), params)

        raw_polys = split_layout.get('polys', [])
        all_holes = split_layout.get('holes', [])
        all_texts = split_layout.get('texts', [])

        # Filter target part
        selected_polys, part_display_name = self._match_split_jig_target_polys(raw_polys, target_part)

        if not selected_polys:
            warnings.append(f"No geometry found for target part '{target_part}'")
            return {
                'target_part': part_display_name, 'origin_pt': np.array([0.0, 0.0]),
                'tool_dia': tool_dia, 'tool_radius': tool_radius, 'mat_thick': mat_thick,
                'safe_z': safe_z, 'cut_z': cut_z, 'tab_z': tab_z, 'stepdown': stepdown,
                'num_passes': num_passes, 'z_passes': z_passes,
                'marking_depth': marking_depth, 'marking_feed': marking_feed,
                'feed_rate': feed_rate, 'spindle_speed': spindle_speed, 'milling_dir': milling_dir,
                'tabs_active': tabs_active, 'outer_tab_w': outer_tab_w, 'tab_angle_deg': tab_angle_deg,
                'wcs_polys': [], 'poly_jig': Polygon(), 'ref_polys': [], 'wcs_holes': [],
                'wcs_strokes': [], 'toolpaths': [], 'marking_toolpaths': [], 'hole_toolpaths': [],
                'contour_toolpaths': [], 'warnings': warnings
            }

        all_raw_pts = []
        for p in selected_polys:
            all_raw_pts.extend(p['pts'])
        arr = np.array(all_raw_pts)
        min_x, min_y = float(np.min(arr[:, 0])), float(np.min(arr[:, 1]))
        max_x, max_y = float(np.max(arr[:, 0])), float(np.max(arr[:, 1]))

        margin = tool_radius + 5.0
        origin_pt = np.array([min_x - margin, min_y - margin])
        origin_x, origin_y = origin_pt[0], origin_pt[1]

        def to_wcs(pts):
            return [(float(pt[0] - origin_x), float(pt[1] - origin_y)) for pt in pts]

        wcs_polys = []
        orig_shapely_polys = []
        for p in selected_polys:
            w_pts = to_wcs(p['pts'])
            poly = Polygon(w_pts)
            if not poly.is_valid:
                poly = poly.buffer(0)
            orig_poly = Polygon(p['pts'])
            if not orig_poly.is_valid:
                orig_poly = orig_poly.buffer(0)
            orig_shapely_polys.append(orig_poly)
            wcs_polys.append({
                'name': p['name'],
                'pts': w_pts,
                'poly': poly,
                'orig_poly': orig_poly
            })

        # Find contained holes
        contained_holes = []
        for h in all_holes:
            pt = Point(h[0], h[1])
            if any(op.contains(pt) or op.distance(pt) < 1e-3 for op in orig_shapely_polys):
                contained_holes.append((float(h[0] - origin_x), float(h[1] - origin_y), float(h[2])))

        # Find contained texts
        selected_poly_names = {str(p.get('name', '')).strip().lower() for p in selected_polys}
        contained_strokes = []
        for t in all_texts:
            t_part = t.get('part')
            if t_part:
                part_poly_name = f"support_{str(t_part).strip()}".lower()
                if part_poly_name in selected_poly_names:
                    for st in t.get('strokes', []):
                        contained_strokes.append(to_wcs(st))
                continue
            pt = Point(t['pos'][0], t['pos'][1])
            if any(op.contains(pt) or op.distance(pt) < 1e-3 for op in orig_shapely_polys):
                for st in t.get('strokes', []):
                    contained_strokes.append(to_wcs(st))

        # Helper for CCW
        def is_ccw_path(path_list):
            if not path_list or len(path_list) < 3: return True
            area = 0.0
            for k in range(len(path_list)-1):
                area += (path_list[k+1][0] - path_list[k][0]) * (path_list[k+1][1] + path_list[k][1])
            return area < 0.0

        # 1. Operation 1: Marking Toolpaths
        marking_toolpaths = []
        if marking_act:
            for st_idx, stroke in enumerate(contained_strokes):
                if len(stroke) < 2: continue
                path_3d = [(float(pt[0]), float(pt[1]), -marking_depth) for pt in stroke]
                marking_toolpaths.append({
                    'type': 'marking',
                    'name': f"Text Marking {st_idx+1}",
                    'raw_path': stroke,
                    'dense_path': stroke,
                    'path_3d': path_3d,
                    'feed_rate': marking_feed,
                    'z_cut': -marking_depth,
                    'is_outer': False,
                    'has_tabs': False,
                    'specific_z': -marking_depth
                })

        # 2. Operation 2: Bolt Holes
        hole_toolpaths = []
        for h_idx, (cx, cy, r_hole) in enumerate(contained_holes):
            r_cut = r_hole - tool_radius
            if r_cut < -0.05:
                warnings.append(f"Hole {h_idx+1} (ø{2*r_hole:.1f}mm) is smaller than tool diameter ({tool_dia}mm)")
                continue
            elif r_cut <= 0.05:
                # Plunge / peck drilling at center
                drill_passes = [[(cx, cy, zp)] for zp in z_passes]
                final_p3d = drill_passes[-1]
                hole_toolpaths.append({
                    'type': 'hole',
                    'name': f"Hole Drill {h_idx+1} (ø{2*r_hole:.1f}mm)",
                    'center': (cx, cy),
                    'radius': r_hole,
                    'raw_path': [(cx, cy)],
                    'path_3d': final_p3d,
                    'passes': drill_passes,
                    'feed_rate': feed_rate,
                    'z_cut': cut_z,
                    'is_outer': False,
                    'has_tabs': False,
                    'specific_z': None
                })
            else:
                # Orbital boring circle
                n_circle_pts = 32
                target_ccw = not milling_dir.startswith('Climb')
                angles = np.linspace(0, 2*np.pi, n_circle_pts)
                if not target_ccw:
                    angles = angles[::-1]
                circle_2d = [(cx + r_cut * np.cos(a), cy + r_cut * np.sin(a)) for a in angles]
                hole_passes_3d = []
                for zp in z_passes:
                    hole_passes_3d.append([(pt[0], pt[1], zp) for pt in circle_2d])
                final_p3d = hole_passes_3d[-1]
                hole_toolpaths.append({
                    'type': 'hole',
                    'name': f"Hole Bore {h_idx+1} (ø{2*r_hole:.1f}mm)",
                    'center': (cx, cy),
                    'radius': r_hole,
                    'raw_path': circle_2d,
                    'path_3d': final_p3d,
                    'passes': hole_passes_3d,
                    'feed_rate': feed_rate,
                    'z_cut': cut_z,
                    'is_outer': False,
                    'has_tabs': False,
                    'specific_z': None
                })

        # 3. Operation 3: Outer Contours
        contour_toolpaths = []
        for p_info in wcs_polys:
            poly = p_info['poly']
            p_name = p_info['name']
            offset_poly = poly.buffer(tool_radius, resolution=16)
            if offset_poly.is_empty:
                warnings.append(f"Contour offset failed for {p_name}")
                continue

            for g in (offset_poly.geoms if offset_poly.geom_type == 'MultiPolygon' else [offset_poly]):
                raw_contour, dogbone_centers = self._add_concave_right_angle_dogbones(poly, list(g.exterior.coords), tool_radius)
                if len(raw_contour) < 3: continue

                # Rotate start to Max X
                if np.allclose(raw_contour[0], raw_contour[-1]):
                    path_core = raw_contour[:-1]
                else:
                    path_core = raw_contour
                max_x_idx = max(range(len(path_core)), key=lambda k: path_core[k][0])
                rotated_path = path_core[max_x_idx:] + path_core[:max_x_idx]
                rotated_path.append(rotated_path[0])

                # Direction
                target_ccw = milling_dir.startswith('Climb')
                if is_ccw_path(rotated_path) != target_ccw:
                    rotated_path = rotated_path[::-1]

                dense_path = self.resample_path(rotated_path, spacing=0.5)
                if len(dense_path) < 2: continue

                # Tab centers calculation (avoid placing tabs directly on dogbone corners)
                current_tab_centers = []
                if tabs_active and outer_tab_interval > 0:
                    diffs = [np.linalg.norm(np.array(dense_path[k+1]) - np.array(dense_path[k])) for k in range(len(dense_path)-1)]
                    total_len = sum(diffs)
                    if total_len > 20.0:
                        num_tabs = max(2, int(round(total_len / outer_tab_interval)))
                        seg_interval = total_len / num_tabs
                        curr_d = 0.0
                        target_d = seg_interval / 2.0
                        tab_db_clear = outer_tab_w / 2.0 + tool_radius + 1.0
                        for k in range(len(dense_path)-1):
                            d = diffs[k]
                            while curr_d + d >= target_d and len(current_tab_centers) < num_tabs:
                                ratio = (target_d - curr_d) / d if d > 1e-6 else 0.0
                                pt = np.array(dense_path[k]) + ratio * (np.array(dense_path[k+1]) - np.array(dense_path[k]))
                                pt_xy = (float(pt[0]), float(pt[1]))
                                near_db = any(math.hypot(pt_xy[0] - dx, pt_xy[1] - dy) < tab_db_clear for dx, dy in dogbone_centers)
                                if not near_db:
                                    current_tab_centers.append(pt_xy)
                                target_d += seg_interval
                            curr_d += d

                # Generate multi-pass 3D contours
                contour_passes_3d = []
                for zp in z_passes:
                    if zp > tab_z or not tabs_active or not current_tab_centers:
                        pass_3d = [(float(pt[0]), float(pt[1]), float(zp)) for pt in dense_path]
                    else:
                        def get_target_z(x, y, cur_zp):
                            return self.get_z_at_point(x, y, current_tab_centers, outer_tab_w, cur_zp, tab_z, True, [], 0.0, tab_angle_deg)
                        pass_3d = [(float(pt[0]), float(pt[1]), float(get_target_z(pt[0], pt[1], zp))) for pt in dense_path]
                    contour_passes_3d.append(pass_3d)

                final_pass_3d = contour_passes_3d[-1]
                contour_toolpaths.append({
                    'type': 'contour',
                    'name': f"{p_name} Outer Contour",
                    'raw_path': rotated_path,
                    'dense_path': dense_path,
                    'path_3d': final_pass_3d,
                    'passes': contour_passes_3d,
                    'tab_centers': current_tab_centers,
                    'dogbone_centers': dogbone_centers,
                    'feed_rate': feed_rate,
                    'z_cut': cut_z,
                    'is_outer': True,
                    'has_tabs': tabs_active,
                    'specific_z': None
                })

        toolpaths = marking_toolpaths + hole_toolpaths + contour_toolpaths

        return {
            'target_part': part_display_name,
            'origin_pt': origin_pt,
            'tool_dia': tool_dia,
            'tool_radius': tool_radius,
            'mat_thick': mat_thick,
            'safe_z': safe_z,
            'cut_z': cut_z,
            'tab_z': tab_z,
            'stepdown': stepdown,
            'num_passes': num_passes,
            'z_passes': z_passes,
            'marking_act': marking_act,
            'marking_depth': marking_depth,
            'marking_feed': marking_feed,
            'feed_rate': feed_rate,
            'spindle_speed': spindle_speed,
            'milling_dir': milling_dir,
            'tabs_active': tabs_active,
            'outer_tab_w': outer_tab_w,
            'tab_angle_deg': tab_angle_deg,
            'wcs_polys': wcs_polys,
            'poly_jig': unary_union([p['poly'] for p in wcs_polys]),
            'ref_polys': [p['poly'] for p in wcs_polys],
            'wcs_holes': contained_holes,
            'wcs_strokes': contained_strokes,
            'toolpaths': toolpaths,
            'marking_toolpaths': marking_toolpaths,
            'hole_toolpaths': hole_toolpaths,
            'contour_toolpaths': contour_toolpaths,
            'warnings': warnings
        }

    def generate_split_jig_gcode(self, split_res: Dict[str, Any], params: Dict[str, Any], target_part: str = "All Layout") -> Tuple[str, List[str]]:
        """Generate 3-axis CNC router G-code for a split jig or part-by-part."""
        cam_data = self.compute_split_jig_cam_data(split_res, params, target_part=target_part)
        warnings = cam_data['warnings']
        gcode = []

        gcode.append("; ==============================================================================")
        gcode.append(f"; 3-Axis Spindle CNC Router G-Code Program (Split Jig)")
        gcode.append(f"; Target Part: {cam_data['target_part']}")
        gcode.append(f"; Tool: Endmill ø{cam_data['tool_dia']:.1f}mm diameter")
        gcode.append(f"; Material Thickness: {cam_data['mat_thick']:.1f}mm")
        gcode.append(f"; Cut Depth: Z{cam_data['cut_z']:.3f} (Stepdown: {cam_data['stepdown']:.2f}mm, {cam_data['num_passes']} passes)")
        if cam_data.get('marking_act', True):
            gcode.append(f"; Marking Depth: Z{-cam_data['marking_depth']:.3f} (Feed: F{cam_data['marking_feed']:.0f} mm/min)")
        else:
            gcode.append("; Marking: Disabled")
        gcode.append(f"; Cut Feed: F{cam_data['feed_rate']:.1f} mm/min, Spindle Speed: S{cam_data['spindle_speed']:.0f} RPM")
        gcode.append(f"; Milling Direction: {cam_data['milling_dir']}")
        gcode.append("; ==============================================================================")
        gcode.append("G21 ; Units: Millimeters")
        gcode.append("G90 ; Coordinate system: Absolute")
        gcode.append("G17 ; Plane selection: XY")
        gcode.append(f"G0 Z{cam_data['safe_z']:.3f} ; Raise to clearance safe height")
        gcode.append(f"M3 S{cam_data['spindle_speed']:.0f} ; Spindle ON\n")

        # Op 1: Marking
        if cam_data['marking_toolpaths']:
            gcode.append(f"; --- Operation 1: Text Marking Engraving (Z={-cam_data['marking_depth']:.3f}mm, F{cam_data['marking_feed']:.0f}) ---")
            for m_tp in cam_data['marking_toolpaths']:
                p3d = m_tp['path_3d']
                if len(p3d) < 2: continue
                start_pt = p3d[0]
                gcode.append(f"G0 X{start_pt[0]:.3f} Y{start_pt[1]:.3f}")
                gcode.append(f"G1 Z{-cam_data['marking_depth']:.3f} F{min(600.0, cam_data['marking_feed']):.1f} ; Plunge to marking depth")
                gcode.extend(self._emit_path_3d_gcode(
                    p3d, cam_data['marking_feed'], include_z=False, raw_path=None
                ))
                gcode.append(f"G0 Z{cam_data['safe_z']:.3f} ; Retract")
            gcode.append("")

        # Op 2: Holes
        if cam_data['hole_toolpaths']:
            gcode.append(f"; --- Operation 2: Bolt Holes (ø4.2mm, Multi-pass Boring) ---")
            for h_tp in cam_data['hole_toolpaths']:
                passes = h_tp.get('passes', [])
                if not passes: continue
                first_pt = passes[0][0]
                gcode.append(f"\n; Machining {h_tp['name']} at X{h_tp['center'][0]:.2f} Y{h_tp['center'][1]:.2f}")
                gcode.append(f"G0 X{first_pt[0]:.3f} Y{first_pt[1]:.3f}")
                for p_idx, h_pass in enumerate(passes):
                    zp = h_pass[0][2]
                    gcode.append(f"; Hole Pass {p_idx+1}/{len(passes)} (Z={zp:.3f})")
                    gcode.append(f"G1 Z{zp:.3f} F500.0 ; Plunge to pass depth")
                    gcode.extend(self._emit_path_3d_gcode(
                        h_pass, cam_data['feed_rate'], include_z=False, raw_path=h_tp.get('raw_path')
                    ))
                gcode.append(f"G0 Z{cam_data['safe_z']:.3f} ; Retract")
            gcode.append("")

        # Op 3: Outer Contours
        if cam_data['contour_toolpaths']:
            gcode.append(f"; --- Operation 3: Outer Contours Multi-Pass Profile Cutting ---")
            for c_tp in cam_data['contour_toolpaths']:
                passes = c_tp.get('passes', [])
                if not passes: continue
                first_pt = passes[0][0]
                gcode.append(f"\n; Cutting {c_tp['name']}")
                gcode.append(f"G0 X{first_pt[0]:.3f} Y{first_pt[1]:.3f}")
                gcode.append(f"G1 Z2.000 F1000.0 ; Approach stock surface")
                for p_idx, c_pass in enumerate(passes):
                    zp = cam_data['z_passes'][p_idx]
                    has_tab_ramps = (zp <= cam_data['tab_z']) and c_tp.get('has_tabs', False)
                    tab_note = f"with tabs (tab_z={cam_data['tab_z']:.2f})" if has_tab_ramps else "flat cut"
                    gcode.append(f"; Pass {p_idx+1}/{len(passes)} (Nominal Z={zp:.3f}, {tab_note})")
                    gcode.append(f"G1 Z{c_pass[0][2]:.3f} F500.0 ; Plunge to cut depth")
                    gcode.extend(self._emit_path_3d_gcode(
                        c_pass, cam_data['feed_rate'], include_z=True, raw_path=c_tp.get('raw_path')
                    ))
                gcode.append(f"G0 Z{cam_data['safe_z']:.3f} ; Retract")
            gcode.append("")

        # Footer
        gcode.append("; ==============================================================================")
        gcode.append("; Program End")
        gcode.append("; ==============================================================================")
        gcode.append("M5 ; Spindle OFF")
        gcode.append("M30 ; End of program")

        return "\n".join(gcode), warnings


    def compute_te_balsa_cam_data(self, te_balsa_pts, te_balsa_holes, params: Dict[str, Any]) -> Dict[str, Any]:
        """
        Compute CAM toolpaths, tab positions, and 3D paths for a TE Balsa part.
        Target: 1.0mm Balsa sheet, 2.0mm endmill.
        WCS Origin (0,0) is placed at the lower-left corner of the stock margin.
        """
        warnings = []
        tool_dia = float(params.get('cam_tool_dia', '2.0'))
        tool_radius = tool_dia / 2.0
        mat_thick = float(params.get('te_balsa_thick', '1.0'))
        safe_z = float(params.get('cam_safe_z', '5.0'))
        feed_rate = float(params.get('cam_feed_rate', '1200'))
        spindle_speed = float(params.get('cam_spindle_speed', '12000'))
        extra_depth = float(params.get('cam_extra_depth', '0.2'))
        tab_thickness = float(params.get('te_balsa_tab_thickness', '0.4'))
        tab_width = float(params.get('te_balsa_tab_width', '2.5'))
        tab_interval = float(params.get('te_balsa_tab_interval', '40.0'))
        tab_angle_deg = float(params.get('tab_angle_deg', '45.0'))
        tabs_active = bool(params.get('tabs_active', True))
        milling_dir = str(params.get('cam_milling_dir', 'Conventional')).strip()

        cut_z = -(mat_thick + extra_depth)
        tab_z = -mat_thick + tab_thickness
        if tab_z > 0.0:
            tab_z = 0.0

        if te_balsa_pts is None or len(te_balsa_pts) < 3:
            warnings.append("Invalid TE Balsa contour (fewer than 3 points)")
            return {
                'origin_pt': np.array([0.0, 0.0]), 'tool_dia': tool_dia, 'tool_radius': tool_radius,
                'mat_thick': mat_thick, 'safe_z': safe_z, 'cut_z': cut_z, 'tab_z': tab_z,
                'feed_rate': feed_rate, 'spindle_speed': spindle_speed, 'milling_dir': milling_dir,
                'tabs_active': tabs_active, 'tab_width': tab_width, 'tab_thickness': tab_thickness,
                'poly_balsa': Polygon(), 'wcs_holes': [], 'outer_tab_centers': [], 'toolpaths': [], 'warnings': warnings
            }

        # 1. Determine local bounding box and shift origin so that all cuts fall in X >= 0, Y >= 0 with margin
        all_pts = list(te_balsa_pts)
        if te_balsa_holes:
            for h in te_balsa_holes:
                if len(h) > 0:
                    all_pts.extend(h)
        all_arr = np.array(all_pts)
        min_x = float(np.min(all_arr[:, 0]))
        min_y = float(np.min(all_arr[:, 1]))
        margin = tool_radius + 5.0
        origin_pt = np.array([min_x - margin, min_y - margin])

        def to_wcs(pts):
            return [(float(pt[0] - origin_pt[0]), float(pt[1] - origin_pt[1])) for pt in pts]

        wcs_balsa_pts = to_wcs(te_balsa_pts)
        wcs_holes = [to_wcs(h) for h in (te_balsa_holes or []) if len(h) >= 3]

        poly_balsa = Polygon(wcs_balsa_pts)
        if not poly_balsa.is_valid:
            poly_balsa = poly_balsa.buffer(0)

        # 2. Toolpath generation: Holes first (Inside Offset: -tool_radius)
        inner_toolpaths = []
        for h_idx, hole_pts in enumerate(wcs_holes):
            poly_h = Polygon(hole_pts)
            if not poly_h.is_valid:
                poly_h = poly_h.buffer(0)
            h_offset = poly_h.buffer(-tool_radius, resolution=16)
            if h_offset.is_empty:
                warnings.append(f"Hole {h_idx+1} is too small for tool diameter ({tool_dia}mm)")
                continue
            for g in (h_offset.geoms if h_offset.geom_type == 'MultiPolygon' else [h_offset]):
                inner_toolpaths.append((f"TE Balsa Hole {h_idx+1}", list(g.exterior.coords), False, False, None))

        # 3. Toolpath generation: Outer contour (Outside Offset: +tool_radius)
        outer_toolpaths = []
        balsa_outer_offset = poly_balsa.buffer(tool_radius, resolution=16)
        if balsa_outer_offset.is_empty:
            warnings.append("TE Balsa outer contour offset failed (shape collapsed)")
        else:
            for g in (balsa_outer_offset.geoms if balsa_outer_offset.geom_type == 'MultiPolygon' else [balsa_outer_offset]):
                outer_toolpaths.append(("TE Balsa Outer Contour", list(g.exterior.coords), True, True, None))

        # 4. Rotate outer path starting point to Max X
        for i in range(len(outer_toolpaths)):
            name, path, is_outer, has_tabs, spec_z = outer_toolpaths[i]
            if path and len(path) > 2 and np.allclose(path[0], path[-1]):
                path_core = path[:-1]
                max_x_idx = max(range(len(path_core)), key=lambda k: path_core[k][0])
                rotated_path = path_core[max_x_idx:] + path_core[:max_x_idx]
                rotated_path.append(rotated_path[0])
                outer_toolpaths[i] = (name, rotated_path, is_outer, has_tabs, spec_z)

        # 5. Direction control (CW / CCW)
        def is_ccw_path(path_list):
            if not path_list or len(path_list) < 3: return True
            area = 0
            for k in range(len(path_list)-1):
                area += (path_list[k+1][0] - path_list[k][0]) * (path_list[k+1][1] + path_list[k][1])
            return area < 0

        # Conventional: Outer CW (is_ccw=False), Hole CCW (is_ccw=True)
        # Climb: Outer CCW (is_ccw=True), Hole CW (is_ccw=False)
        target_outer_ccw = milling_dir.startswith('Climb')
        target_inner_ccw = not target_outer_ccw

        for i in range(len(inner_toolpaths)):
            name, path, is_outer, has_tabs, spec_z = inner_toolpaths[i]
            if path and len(path) > 2 and np.allclose(path[0], path[-1]):
                if is_ccw_path(path) != target_inner_ccw:
                    inner_toolpaths[i] = (name, path[::-1], is_outer, has_tabs, spec_z)

        for i in range(len(outer_toolpaths)):
            name, path, is_outer, has_tabs, spec_z = outer_toolpaths[i]
            if path and len(path) > 2 and np.allclose(path[0], path[-1]):
                if is_ccw_path(path) != target_outer_ccw:
                    outer_toolpaths[i] = (name, path[::-1], is_outer, has_tabs, spec_z)

        # 6. Tab generation on outer contour
        all_ordered_paths = inner_toolpaths + outer_toolpaths
        outer_tab_centers = []
        toolpaths = []

        for name, raw_path, is_outer, has_tabs, specific_z in all_ordered_paths:
            dense_path = self.resample_path(raw_path, spacing=0.5)
            if len(dense_path) < 2:
                continue

            current_tab_centers = []
            if tabs_active and has_tabs and tab_interval > 0:
                diffs = [np.linalg.norm(np.array(dense_path[k+1]) - np.array(dense_path[k])) for k in range(len(dense_path)-1)]
                total_len = sum(diffs)
                if total_len > 15.0: # Only if length is reasonably large
                    num_tabs = max(2, int(round(total_len / tab_interval)))
                    seg_interval = total_len / num_tabs
                    curr_d = 0.0
                    target_d = seg_interval / 2.0
                    for k in range(len(dense_path)-1):
                        d = diffs[k]
                        while curr_d + d >= target_d and len(current_tab_centers) < num_tabs:
                            ratio = (target_d - curr_d) / d if d > 1e-6 else 0.0
                            pt = np.array(dense_path[k]) + ratio * (np.array(dense_path[k+1]) - np.array(dense_path[k]))
                            current_tab_centers.append((float(pt[0]), float(pt[1])))
                            target_d += seg_interval
                        curr_d += d
                    outer_tab_centers = current_tab_centers

            def get_target_z(x, y):
                if specific_z is not None:
                    return specific_z
                if has_tabs and tabs_active and current_tab_centers:
                    return self.get_z_at_point(x, y, current_tab_centers, tab_width, cut_z, tab_z, True, [], 0.0, tab_angle_deg)
                return cut_z

            path_3d = [(float(pt[0]), float(pt[1]), float(get_target_z(pt[0], pt[1]))) for pt in dense_path]
            toolpaths.append({
                'name': name,
                'raw_path': raw_path,
                'dense_path': dense_path,
                'path_3d': path_3d,
                'is_outer': is_outer,
                'has_tabs': has_tabs,
                'specific_z': specific_z
            })

        return {
            'origin_pt': origin_pt,
            'tool_dia': tool_dia,
            'tool_radius': tool_radius,
            'mat_thick': mat_thick,
            'safe_z': safe_z,
            'cut_z': cut_z,
            'tab_z': tab_z,
            'feed_rate': feed_rate,
            'spindle_speed': spindle_speed,
            'milling_dir': milling_dir,
            'tabs_active': tabs_active,
            'tab_width': tab_width,
            'tab_thickness': tab_thickness,
            'poly_balsa': poly_balsa,
            'wcs_holes': wcs_holes,
            'outer_tab_centers': outer_tab_centers,
            'toolpaths': toolpaths,
            'warnings': warnings
        }

    def generate_te_balsa_gcode(self, te_balsa_pts, te_balsa_holes, params: Dict[str, Any]) -> Tuple[str, List[str]]:
        """Generate 3-axis CNC router G-code for a single TE Balsa part."""
        cam_data = self.compute_te_balsa_cam_data(te_balsa_pts, te_balsa_holes, params)
        warnings = cam_data['warnings']
        gcode = []

        gcode.append("; 3-Axis Spindle CNC Router G-Code Program (TE Balsa)")
        gcode.append(f"; Tool: Endmill {cam_data['tool_dia']}mm diameter")
        gcode.append(f"; Material Thickness: {cam_data['mat_thick']}mm (Balsa Wood)")
        gcode.append(f"; Cut Feed: F{cam_data['feed_rate']:.1f}, Spindle Speed: S{cam_data['spindle_speed']:.0f}")
        gcode.append(f"; Cut Depth: Z{cam_data['cut_z']:.3f}")
        gcode.append("G21 ; Units: Millimeters")
        gcode.append("G90 ; Coordinate system: Absolute")
        gcode.append("G17 ; Plane selection: XY")
        gcode.append(f"G0 Z{cam_data['safe_z']:.3f} ; Raise tool to safe clearance height")
        gcode.append(f"M3 S{cam_data['spindle_speed']:.0f} ; Spindle ON")

        for tp in cam_data['toolpaths']:
            name = tp['name']
            path_3d = tp['path_3d']
            if not path_3d:
                continue
            gcode.append(f"\n; --- Cutting {name} ---")
            start_pt = path_3d[0]
            gcode.append(f"G0 X{start_pt[0]:.3f} Y{start_pt[1]:.3f}")
            gcode.append(f"G1 Z1.000 F800.0 ; Plunge to start height")
            gcode.append(f"G1 Z{start_pt[2]:.3f} F400.0 ; Plunge to cut depth")

            gcode.extend(self._emit_path_3d_gcode(
                path_3d, cam_data['feed_rate'], include_z=True, raw_path=tp.get('raw_path')
            ))

            gcode.append(f"G0 Z{cam_data['safe_z']:.3f} ; Retract")

        gcode.append("\n; --- Program End ---")
        gcode.append("M5 ; Spindle OFF")
        gcode.append("M30 ; End of program")

        return "\n".join(gcode), warnings

    def compute_spar_balsa_cam_data(self, spar_balsa_parts, params: Dict[str, Any]) -> Dict[str, Any]:
        """
        Compute CAM toolpaths, tab positions, and 3D paths for Spar Hole Balsa ring(s).
        WCS Origin (0,0) is placed at the lower-left corner of the stock margin.
        """
        warnings = []
        tool_dia = float(params.get('cam_tool_dia', '2.0'))
        tool_radius = tool_dia / 2.0
        mat_thick = float(params.get('spar_balsa_thick', '1.0') or '1.0')
        safe_z = float(params.get('cam_safe_z', '5.0'))
        feed_rate = float(params.get('cam_feed_rate', '1200'))
        spindle_speed = float(params.get('cam_spindle_speed', '12000'))
        extra_depth = float(params.get('cam_extra_depth', '0.2'))
        tab_thickness = float(params.get('te_balsa_tab_thickness', '0.4'))
        tab_width = float(params.get('te_balsa_tab_width', '2.5'))
        tab_interval = float(params.get('te_balsa_tab_interval', '40.0'))
        tab_angle_deg = float(params.get('tab_angle_deg', '45.0'))
        tabs_active = bool(params.get('tabs_active', True))
        milling_dir = str(params.get('cam_milling_dir', 'Conventional')).strip()

        cut_z = -(mat_thick + extra_depth)
        tab_z = -mat_thick + tab_thickness
        if tab_z > 0.0:
            tab_z = 0.0

        valid_parts = [sb for sb in (spar_balsa_parts or []) if sb.get('exterior') is not None and len(sb['exterior']) >= 3]
        if not valid_parts:
            warnings.append("No valid Spar Hole Balsa geometry")
            return {
                'origin_pt': np.array([0.0, 0.0]), 'tool_dia': tool_dia, 'tool_radius': tool_radius,
                'mat_thick': mat_thick, 'safe_z': safe_z, 'cut_z': cut_z, 'tab_z': tab_z,
                'feed_rate': feed_rate, 'spindle_speed': spindle_speed, 'milling_dir': milling_dir,
                'tabs_active': tabs_active, 'tab_width': tab_width, 'tab_thickness': tab_thickness,
                'ref_polys': [], 'wcs_holes': [], 'outer_tab_centers': [], 'toolpaths': [], 'warnings': warnings
            }

        all_pts = []
        for sb in valid_parts:
            all_pts.extend(sb['exterior'])
            for h in sb.get('holes', []):
                if h is not None and len(h) >= 3:
                    all_pts.extend(h)
        all_arr = np.array(all_pts)
        min_x = float(np.min(all_arr[:, 0]))
        min_y = float(np.min(all_arr[:, 1]))
        margin = tool_radius + 5.0
        origin_pt = np.array([min_x - margin, min_y - margin])

        def to_wcs(pts):
            return [(float(pt[0] - origin_pt[0]), float(pt[1] - origin_pt[1])) for pt in pts]

        ref_polys = []
        wcs_holes = []
        hole_paths_to_cut = []
        outer_paths_to_cut = []

        def is_ccw_path(path_list):
            if not path_list or len(path_list) < 3:
                return True
            area = 0.0
            for k in range(len(path_list) - 1):
                area += (path_list[k + 1][0] - path_list[k][0]) * (path_list[k + 1][1] + path_list[k][1])
            return area < 0

        target_outer_ccw = milling_dir.startswith('Climb')
        target_inner_ccw = not target_outer_ccw

        for p_idx, sb in enumerate(valid_parts):
            kind = sb.get('kind', 'spar')
            wcs_ext = to_wcs(sb['exterior'])
            poly_ext = Polygon(wcs_ext)
            if not poly_ext.is_valid:
                poly_ext = poly_ext.buffer(0)
            if poly_ext.is_empty:
                continue
            ref_polys.append(poly_ext)

            for h_idx, h in enumerate(sb.get('holes', [])):
                if h is None or len(h) < 3:
                    continue
                wh = to_wcs(h)
                wcs_holes.append(wh)
                try:
                    h_poly = Polygon(wh).buffer(0)
                    h_off = h_poly.buffer(-tool_radius, resolution=32)
                    if not h_off.is_empty:
                        geoms = [h_off] if h_off.geom_type == 'Polygon' else list(h_off.geoms)
                        for g in geoms:
                            if g.geom_type == 'Polygon' and g.area > 0.1:
                                pts = list(g.exterior.coords)
                                if len(pts) > 2 and np.allclose(pts[0], pts[-1]) and is_ccw_path(pts) != target_inner_ccw:
                                    pts = pts[::-1]
                                hole_paths_to_cut.append((f"SparBalsa_{kind}_{p_idx}_Hole_{h_idx}", pts, False, False, None))
                except Exception:
                    pass

            try:
                outer_off = poly_ext.buffer(tool_radius, resolution=32)
                if not outer_off.is_empty:
                    geoms = [outer_off] if outer_off.geom_type == 'Polygon' else list(outer_off.geoms)
                    for g in geoms:
                        if g.geom_type == 'Polygon' and g.area > 0.5:
                            pts = list(g.exterior.coords)
                            if len(pts) > 2 and np.allclose(pts[0], pts[-1]) and is_ccw_path(pts) != target_outer_ccw:
                                pts = pts[::-1]
                            outer_paths_to_cut.append((f"SparBalsa_{kind}_{p_idx}_Outer", pts, True, True, None))
            except Exception as e:
                warnings.append(f"Spar Hole Balsa outer offset error: {e}")

        paths_to_cut = hole_paths_to_cut + outer_paths_to_cut
        outer_tab_centers = []
        toolpaths = []

        for name, raw_path, is_outer, has_tabs, specific_z in paths_to_cut:
            dense_path = self.resample_path(raw_path, spacing=0.5)
            if len(dense_path) < 2:
                continue
            current_tab_centers = []

            if is_outer and has_tabs and tabs_active and len(dense_path) >= 2:
                diffs = np.linalg.norm(np.diff(dense_path, axis=0), axis=1)
                total_len = float(np.sum(diffs))
                if total_len > 15.0:
                    num_tabs = max(2, min(4, int(round(total_len / max(tab_interval, 20.0)))))
                    seg_interval = total_len / num_tabs
                    curr_d = 0.0
                    target_d = seg_interval / 2.0
                    for k in range(len(dense_path) - 1):
                        d = diffs[k]
                        while curr_d + d >= target_d and len(current_tab_centers) < num_tabs:
                            ratio = (target_d - curr_d) / d if d > 1e-6 else 0.0
                            pt = np.array(dense_path[k]) + ratio * (np.array(dense_path[k + 1]) - np.array(dense_path[k]))
                            current_tab_centers.append((float(pt[0]), float(pt[1])))
                            target_d += seg_interval
                        curr_d += d
                    outer_tab_centers.extend(current_tab_centers)

            def get_target_z(x, y):
                if specific_z is not None:
                    return specific_z
                if has_tabs and tabs_active and current_tab_centers:
                    return self.get_z_at_point(x, y, current_tab_centers, tab_width, cut_z, tab_z, True, [], 0.0, tab_angle_deg)
                return cut_z

            path_3d = [(float(pt[0]), float(pt[1]), float(get_target_z(pt[0], pt[1]))) for pt in dense_path]
            toolpaths.append({
                'name': name,
                'raw_path': raw_path,
                'dense_path': dense_path,
                'path_3d': path_3d,
                'is_outer': is_outer,
                'has_tabs': has_tabs,
                'specific_z': specific_z
            })

        return {
            'origin_pt': origin_pt,
            'tool_dia': tool_dia,
            'tool_radius': tool_radius,
            'mat_thick': mat_thick,
            'safe_z': safe_z,
            'cut_z': cut_z,
            'tab_z': tab_z,
            'feed_rate': feed_rate,
            'spindle_speed': spindle_speed,
            'milling_dir': milling_dir,
            'tabs_active': tabs_active,
            'tab_width': tab_width,
            'tab_thickness': tab_thickness,
            'ref_polys': ref_polys,
            'wcs_holes': wcs_holes,
            'outer_tab_centers': outer_tab_centers,
            'toolpaths': toolpaths,
            'warnings': warnings
        }

    def generate_spar_balsa_gcode(self, spar_balsa_parts, params: Dict[str, Any]) -> Tuple[str, List[str]]:
        """Generate 3-axis CNC router G-code for Spar Hole Balsa ring(s)."""
        cam_data = self.compute_spar_balsa_cam_data(spar_balsa_parts, params)
        warnings = cam_data['warnings']
        gcode = []

        gcode.append("; 3-Axis Spindle CNC Router G-Code Program (Spar Hole Balsa)")
        gcode.append(f"; Tool: Endmill {cam_data['tool_dia']}mm diameter")
        gcode.append(f"; Material Thickness: {cam_data['mat_thick']}mm (Balsa Wood)")
        gcode.append(f"; Cut Feed: F{cam_data['feed_rate']:.1f}, Spindle Speed: S{cam_data['spindle_speed']:.0f}")
        gcode.append(f"; Cut Depth: Z{cam_data['cut_z']:.3f}")
        gcode.append("G21 ; Units: Millimeters")
        gcode.append("G90 ; Coordinate system: Absolute")
        gcode.append("G17 ; Plane selection: XY")
        gcode.append(f"G0 Z{cam_data['safe_z']:.3f} ; Raise tool to safe clearance height")
        gcode.append(f"M3 S{cam_data['spindle_speed']:.0f} ; Spindle ON")

        for tp in cam_data['toolpaths']:
            name = tp['name']
            path_3d = tp['path_3d']
            if not path_3d:
                continue
            gcode.append(f"\n; --- Cutting {name} ---")
            start_pt = path_3d[0]
            gcode.append(f"G0 X{start_pt[0]:.3f} Y{start_pt[1]:.3f}")
            gcode.append(f"G1 Z1.000 F800.0 ; Plunge to start height")
            gcode.append(f"G1 Z{start_pt[2]:.3f} F400.0 ; Plunge to cut depth")

            gcode.extend(self._emit_path_3d_gcode(
                path_3d, cam_data['feed_rate'], include_z=True, raw_path=tp.get('raw_path')
            ))

            gcode.append(f"G0 Z{cam_data['safe_z']:.3f} ; Retract")

        gcode.append("\n; --- Program End ---")
        gcode.append("M5 ; Spindle OFF")
        gcode.append("M30 ; End of program")

        return "\n".join(gcode), warnings
