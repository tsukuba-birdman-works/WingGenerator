import os
import sys
import glob
import importlib.util
import subprocess
import csv
import numpy as np

def _import_gmsh():
    try:
        import gmsh as _gmsh
        return _gmsh
    except ImportError:
        local_pattern = os.path.expanduser("~/.local/lib/python*/site-packages/gmsh.py")
        for path in sorted(glob.glob(local_pattern), reverse=True):
            try:
                spec = importlib.util.spec_from_file_location("gmsh", path)
                if spec and spec.loader:
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    sys.modules["gmsh"] = mod
                    return mod
            except Exception:
                continue
        return None

gmsh = _import_gmsh()
from shapely.geometry import Polygon, Point, LineString
from shapely.ops import nearest_points

def calc_polygon_inertia(pts):
    """
    Calculate area, centroid, and moments of inertia (Ixx, Iyy) about the centroid
    for an arbitrary polygon given as a list/array of (X, Y) points.
    Assumes points are ordered along the perimeter.
    """
    if len(pts) < 3:
        return 0, 0, 0, 0, 0
    
    pts = np.array(pts)
    if not np.allclose(pts[0], pts[-1]):
        pts = np.vstack((pts, pts[0]))
        
    x = pts[:, 0]
    y = pts[:, 1]
    
    # Shoelace formula for area
    a = x[:-1] * y[1:] - x[1:] * y[:-1]
    A = 0.5 * np.sum(a)
    if A == 0:
        return 0, 0, 0, 0, 0
        
    # Centroid
    Cx = np.sum((x[:-1] + x[1:]) * a) / (6.0 * A)
    Cy = np.sum((y[:-1] + y[1:]) * a) / (6.0 * A)
    
    # Moments of inertia about origin
    I_x = np.sum((y[:-1]**2 + y[:-1]*y[1:] + y[1:]**2) * a) / 12.0
    I_y = np.sum((x[:-1]**2 + x[:-1]*x[1:] + x[1:]**2) * a) / 12.0
    
    # Parallel axis theorem to get moments about centroid
    I_xx = abs(I_x - A * Cy**2)
    I_yy = abs(I_y - A * Cx**2)
    
    return abs(A), Cx, Cy, I_xx, I_yy

class RibFEAEngine:
    def __init__(self, work_dir="."):
        self.work_dir = work_dir
        self.lift_dist = None
        self.mesh_data = {}

    def load_lift_csv(self, filepath: str):
        """
        Loads CSV with columns: x_c, p_upper, p_lower
        """
        data = []
        with open(filepath, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            cols = reader.fieldnames
            xc_col = next((c for c in cols if 'x' in c.lower()), cols[0])
            pu_col = next((c for c in cols if 'up' in c.lower()), cols[1])
            pl_col = next((c for c in cols if 'low' in c.lower()), cols[2])
            
            for row in reader:
                try:
                    data.append({
                        'x_c': float(row[xc_col]),
                        'p_upper': float(row[pu_col]),
                        'p_lower': float(row[pl_col])
                    })
                except ValueError:
                    continue
        
        data.sort(key=lambda d: d['x_c'])
        self.lift_dist = {
            'x_c': np.array([d['x_c'] for d in data]),
            'p_upper': np.array([d['p_upper'] for d in data]),
            'p_lower': np.array([d['p_lower'] for d in data])
        }
        return self.lift_dist

    def interpolate_pressure(self, x_c, is_upper):
        if self.lift_dist is None:
            return 0.0
        p_arr = self.lift_dist['p_upper'] if is_upper else self.lift_dist['p_lower']
        return np.interp(x_c, self.lift_dist['x_c'], p_arr)

    def _shapely_to_gmsh(self, polygon: Polygon, mesh_size=2.0, plank_poly=None):
        if gmsh is None:
            raise ImportError("gmsh library is required for FEA mesh generation. Please install it with: pip install gmsh")
        if gmsh.isInitialized():
            gmsh.finalize()
        try:
            gmsh.initialize(interruptible=False)
        except TypeError:
            gmsh.initialize()
        try:
            return self._build_gmsh_mesh(polygon, mesh_size, plank_poly)
        finally:
            if gmsh.isInitialized():
                gmsh.finalize()

    def _build_gmsh_mesh(self, polygon: Polygon, mesh_size=2.0, plank_poly=None):
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("Rib")

        def add_ring(ring):
            coords = list(ring.coords)
            
            cleaned_coords = []
            for x, y in coords:
                if not cleaned_coords:
                    cleaned_coords.append((x, y))
                else:
                    if np.hypot(x - cleaned_coords[-1][0], y - cleaned_coords[-1][1]) > 1e-3:
                        cleaned_coords.append((x, y))
            
            if len(cleaned_coords) > 1 and np.hypot(cleaned_coords[0][0] - cleaned_coords[-1][0], cleaned_coords[0][1] - cleaned_coords[-1][1]) < 1e-3:
                cleaned_coords.pop()
                
            if len(cleaned_coords) < 3:
                return None, []
                
            pt_tags = [gmsh.model.occ.addPoint(x, y, 0, mesh_size) for x, y in cleaned_coords]
            line_tags = []
            for i in range(len(pt_tags)):
                try:
                    line_tags.append(gmsh.model.occ.addLine(pt_tags[i], pt_tags[(i+1)%len(pt_tags)]))
                except Exception:
                    pass
                    
            if not line_tags: return None, []
            
            try:
                cl = gmsh.model.occ.addCurveLoop(line_tags)
                return cl, line_tags
            except Exception:
                return None, []

        def build_surface(poly):
            cl_outer, outer_lines = add_ring(poly.exterior)
            if cl_outer is None:
                return [], [], []
            s_outer = gmsh.model.occ.addPlaneSurface([cl_outer])
            holes_lines = []
            hole_surfs = []
            for interior in poly.interiors:
                cl, lines = add_ring(interior)
                if cl is not None:
                    hole_surfs.append((2, gmsh.model.occ.addPlaneSurface([cl])))
                    holes_lines.extend(lines)
            if hole_surfs:
                cut_out, _ = gmsh.model.occ.cut([(2, s_outer)], hole_surfs, removeObject=True, removeTool=True)
                surfs = [dt for dt in cut_out if dt[0] == 2]
            else:
                surfs = [(2, s_outer)]
            return surfs, outer_lines, holes_lines

        rib_dimtags, outer_lines_rib, holes_lines = build_surface(polygon)
        plank_dimtags = []
        if plank_poly is not None and not plank_poly.is_empty:
            p_geoms = list(plank_poly.geoms) if getattr(plank_poly, 'geom_type', '') == 'MultiPolygon' else [plank_poly]
            for pg in p_geoms:
                if getattr(pg, 'geom_type', '') == 'Polygon' and pg.area > 0.1:
                    ps, _, _ = build_surface(pg)
                    plank_dimtags.extend(ps)

        if rib_dimtags and plank_dimtags:
            out, out_map = gmsh.model.occ.fragment(rib_dimtags, plank_dimtags)
            n_rib_in = len(rib_dimtags)
            plank_surfs_set = set()
            for m_list in out_map[n_rib_in:]:
                for dim, tag in m_list:
                    if dim == 2:
                        plank_surfs_set.add(tag)
            rib_surfs = []
            for m_list in out_map[:n_rib_in]:
                for dim, tag in m_list:
                    if dim == 2 and tag not in plank_surfs_set and tag not in rib_surfs:
                        rib_surfs.append(tag)
            plank_surfs = sorted(plank_surfs_set)
        else:
            rib_surfs = [tag for dim, tag in rib_dimtags if dim == 2]
            plank_surfs = [tag for dim, tag in plank_dimtags if dim == 2]

        gmsh.model.occ.synchronize()

        # Verify each surface actually lies inside the rib/plank domain (reject any accidental hole discs)
        if rib_surfs:
            verified_rib = []
            for t in rib_surfs:
                try:
                    cx, cy, _ = gmsh.model.occ.getCenterOfMass(2, t)
                    if polygon.buffer(1e-2).contains(Point(cx, cy)):
                        verified_rib.append(t)
                except Exception:
                    verified_rib.append(t)
            if verified_rib:
                rib_surfs = verified_rib

        if rib_surfs:
            gmsh.model.addPhysicalGroup(2, rib_surfs, 1, name="RIB_SOLID")
        if plank_surfs:
            gmsh.model.addPhysicalGroup(2, plank_surfs, 2, name="PLANK_SOLID")
            
        # Physical groups for boundaries (simplified, just grab all boundaries of rib)
        if rib_surfs:
            bnd = gmsh.model.getBoundary([(2, t) for t in rib_surfs])
            bnd_tags = [t[1] for t in bnd]
            if bnd_tags:
                gmsh.model.addPhysicalGroup(1, bnd_tags, 3, name="RibBoundary")
            
        gmsh.model.mesh.generate(2)

        # リブ/プランク界面の一致節点を結合して適合メッシュ化する。
        # (fragment で界面曲線が統合されない場合、同一座標の二重節点が残り、プランクがリブに
        #  数点でしか接続されず点荷重的な応力特異点が発生するため)
        try:
            gmsh.model.mesh.removeDuplicateNodes()
        except Exception:
            pass

        nodeTags, nodeCoords, _ = gmsh.model.mesh.getNodes()
        coords = np.array(nodeCoords).reshape(-1, 3)
        # Round to 6 decimals to match the .inp writer (:.6f) so rounded-zero slivers are caught
        tag_to_xy = {int(t): (round(float(c[0]), 6), round(float(c[1]), 6)) for t, c in zip(nodeTags, coords)}
        
        # Collect elements by physical group (filter zero-area slivers & enforce CCW positive Jacobian)
        tri_tags_rib, tri_nodes_rib = [], []
        tri_tags_plank, tri_nodes_plank = [], []
        
        def get_elems(phys_tag):
            try:
                ent = gmsh.model.getEntitiesForPhysicalGroup(2, phys_tag)
            except Exception:
                ent = []
            t_tags, t_nodes = [], []
            for e in ent:
                elemTypes, elemTags, elemNodeTags = gmsh.model.mesh.getElements(2, e)
                for etype, etags, enodes in zip(elemTypes, elemTags, elemNodeTags):
                    if etype == 2:
                        tris_arr = np.array(enodes, dtype=np.int64).reshape(-1, 3)
                        for etag, tri in zip(etags, tris_arr):
                            n0, n1, n2 = int(tri[0]), int(tri[1]), int(tri[2])
                            if n0 == n1 or n1 == n2 or n2 == n0:
                                continue
                            p0 = tag_to_xy.get(n0)
                            p1 = tag_to_xy.get(n1)
                            p2 = tag_to_xy.get(n2)
                            if p0 is None or p1 is None or p2 is None:
                                continue
                            det = (p1[0] - p0[0]) * (p2[1] - p0[1]) - (p2[0] - p0[0]) * (p1[1] - p0[1])
                            if abs(det) < 1e-4:
                                continue
                            # Gmsh outputs CW (det < 0); generate_fea_model flips (n0, n2, n1) to CCW for CalculiX.
                            if det > 0.0:
                                tri = np.array([n0, n2, n1], dtype=np.int64)
                            t_tags.append(etag)
                            t_nodes.append(tri)
            return t_tags, t_nodes

        tri_tags_rib, tri_nodes_rib = get_elems(1)
        tri_tags_plank, tri_nodes_plank = get_elems(2)
        
        # Determine outer and hole nodes geometrically
        aero_poly = polygon
        if plank_poly is not None and not plank_poly.is_empty:
            aero_poly = polygon.union(plank_poly)
            
        outer_line = aero_poly.exterior
        hole_lines = aero_poly.interiors
        
        outer_nodes_set = set()
        hole_nodes_set = set()
        
        for tag, (x, y, z) in zip(nodeTags, coords):
            pt = Point(x, y)
            if outer_line.distance(pt) < 1e-3:
                outer_nodes_set.add(tag)
            else:
                for h in hole_lines:
                    if h.distance(pt) < 1e-3:
                        hole_nodes_set.add(tag)
                        break

        # Determine used nodes
        used_nodes_set = set(np.array(tri_nodes_rib).flatten()) if len(tri_nodes_rib) > 0 else set()
        if len(tri_nodes_plank) > 0:
            used_nodes_set.update(np.array(tri_nodes_plank).flatten())
            
        self.mesh_data = {
            'nodeTags': np.array(nodeTags),
            'nodeCoords': coords,
            'triTagsRib': np.array(tri_tags_rib),
            'triNodesRib': np.array(tri_nodes_rib),
            'triTagsPlank': np.array(tri_tags_plank),
            'triNodesPlank': np.array(tri_nodes_plank),
            'triTags': np.array(tri_tags_rib + tri_tags_plank),
            'triNodes': np.array(tri_nodes_rib + tri_nodes_plank),
            'outerNodes': outer_nodes_set.intersection(used_nodes_set),
            'holeNodes': hole_nodes_set.intersection(used_nodes_set),
            'aeroOuterCoords': np.array(aero_poly.exterior.coords)
        }

        return self.mesh_data

    @staticmethod
    def _match_rib_cap_edges(tri_nodes, outer_set, node_tags, node_coords, cap_polys):
        """Return unique outer boundary edges aligned with the given rib cap polygons."""
        from collections import Counter

        if tri_nodes is None or len(tri_nodes) == 0 or not outer_set or not cap_polys:
            return []

        edge_counts = Counter()
        for tri in tri_nodes:
            a, b, c = int(tri[0]), int(tri[1]), int(tri[2])
            for u, v in ((a, b), (b, c), (c, a)):
                edge_counts[(min(u, v), max(u, v))] += 1

        tag_to_xy = {
            int(t): np.asarray(c[:2], dtype=float)
            for t, c in zip(node_tags, node_coords)
        }
        bnd_edges = [
            (u, v) for (u, v), cnt in edge_counts.items()
            if cnt == 1 and u in outer_set and v in outer_set and u in tag_to_xy and v in tag_to_xy
        ]
        if not bnd_edges:
            return []

        prepared = []
        for pts in cap_polys:
            if pts is None or len(pts) < 3:
                continue
            try:
                poly = Polygon(pts).buffer(0)
            except Exception:
                continue
            if poly.is_empty:
                continue
            polys = list(poly.geoms) if getattr(poly, 'geom_type', '') == 'MultiPolygon' else [poly]
            for pg in polys:
                ext = np.asarray(pg.exterior.coords, dtype=float)
                if len(ext) < 3:
                    continue
                segs = []
                for i in range(len(ext) - 1):
                    d = ext[i + 1] - ext[i]
                    sl = float(np.hypot(d[0], d[1]))
                    if sl >= 0.4:
                        segs.append((ext[i], ext[i + 1], d / sl))
                if segs:
                    prepared.append((pg.buffer(0.55), segs))

        if not prepared:
            return []

        matched = []
        for u, v in bnd_edges:
            pu = tag_to_xy[u]
            pv = tag_to_xy[v]
            d_e = pv - pu
            len_e = float(np.hypot(d_e[0], d_e[1]))
            if len_e <= 1e-6:
                continue
            u_e = d_e / len_e
            pm = 0.5 * (pu + pv)
            pt_u, pt_v, pt_m = Point(pu[0], pu[1]), Point(pv[0], pv[1]), Point(pm[0], pm[1])

            for buf, segs in prepared:
                if not (buf.covers(pt_u) and buf.covers(pt_v) and buf.covers(pt_m)):
                    continue
                # Find nearest tangent segment of cap polygon to prevent grabbing vertical cut-wall edges
                best_d2 = float('inf')
                best_tan = None
                for a_p, b_p, t_vec in segs:
                    ab = b_p - a_p
                    ab2 = float(np.dot(ab, ab))
                    t_proj = float(np.clip(np.dot(pm - a_p, ab) / max(ab2, 1e-12), 0.0, 1.0))
                    proj = a_p + t_proj * ab
                    d2 = float(np.dot(pm - proj, pm - proj))
                    if d2 < best_d2:
                        best_d2 = d2
                        best_tan = t_vec
                if best_tan is not None and abs(float(np.dot(u_e, best_tan))) >= 0.7:
                    matched.append((u, v))
                    break

        return matched

    @staticmethod
    def _upgrade_mesh_to_order2(node_tags, node_coords, tri_nodes, fixed_nodes, outer_nodes):
        """1次三角形メッシュ各辺の中点を生成して 2次要素 (S6 / CPS6 / B32 / T3D3) 用節点・要素を構築する。"""
        coord_map = {int(t): np.asarray(c, dtype=float) for t, c in zip(node_tags, node_coords)}
        max_nid = int(np.max(node_tags)) if len(node_tags) > 0 else 0
        edge_mid = {}
        new_nodes = []
        tri_nodes_o2 = []

        for tri in tri_nodes:
            a, b, c = int(tri[0]), int(tri[1]), int(tri[2])
            # CalculiX は (n0, n2, n1) の反時計回り順で書き出すため辺もその順に対応させる
            n1, n2, n3 = a, c, b
            mids = []
            for u, v in ((n1, n2), (n2, n3), (n3, n1)):
                k = (min(u, v), max(u, v))
                mid_id = edge_mid.get(k)
                if mid_id is None:
                    max_nid += 1
                    mid_xy = 0.5 * (coord_map[u] + coord_map[v])
                    mid_id = max_nid
                    edge_mid[k] = mid_id
                    coord_map[mid_id] = mid_xy
                    new_nodes.append((mid_id, mid_xy))
                mids.append(mid_id)
            tri_nodes_o2.append((n1, n2, n3, mids[0], mids[1], mids[2]))

        fixed_set = set(int(n) for n in fixed_nodes)
        outer_set = set(int(n) for n in outer_nodes)
        for (u, v), mid_id in edge_mid.items():
            if u in fixed_set and v in fixed_set:
                fixed_set.add(mid_id)
            if u in outer_set and v in outer_set:
                outer_set.add(mid_id)

        if new_nodes:
            extra_tags = np.array([nid for nid, _ in new_nodes], dtype=node_tags.dtype)
            extra_coords = np.array([c for _, c in new_nodes], dtype=float)
            all_tags = np.concatenate([node_tags, extra_tags])
            all_coords = np.vstack([node_coords, extra_coords])
        else:
            all_tags = node_tags
            all_coords = node_coords

        return all_tags, all_coords, tri_nodes_o2, edge_mid, sorted(fixed_set), outer_set

    def generate_fea_model(
        self,
        polygon: Polygon,
        spar_centers: list,
        chord: float,
        material_props: dict,
        thickness: float,
        mesh_size=2.0,
        stringer_pts_list=None,
        stringer_params=None,
        plank_poly=None,
        plank_params=None,
        spar_hole_polygons=None,
        chord_ref_pts=None,
        rib_cap_pts_list=None,
        rib_cap_params=None,
        adhesive_params=None,
        analysis_type: str = 'static',
        buckle_modes: int = 5,
        buckle_mode_dim: str = '3d',
        element_order: int = 1,
        stringer_brace_z: bool = True,
    ):
        self._shapely_to_gmsh(polygon, mesh_size, plank_poly)
        self.mesh_data['ribCapTags'] = []
        self.mesh_data['ribCapNodePairs'] = []
        self.mesh_data['sparAdhesiveSprings'] = {}
        self.mesh_data['aeroNodalLoads'] = {}
        self.mesh_data['aeroLoadMode'] = None
        plank_sec_thick = float(thickness)

        inp_path = os.path.join(self.work_dir, "rib_fea.inp")
        
        E = material_props.get('E', 15.0)
        nu = material_props.get('nu', 0.3)

        fixed_nodes = []

        # 1. スパー穴ポリゴンが渡された場合は実輪郭との距離で厳密に固定節点を特定 (楕円穴・近接トラス誤固定防止)
        if spar_hole_polygons:
            spar_exteriors = []
            for h_pts in spar_hole_polygons:
                if h_pts is not None and len(h_pts) >= 3:
                    try:
                        p_h = Polygon(h_pts).buffer(0)
                        if not p_h.is_empty:
                            spar_exteriors.append(p_h.exterior)
                    except Exception:
                        pass
            if spar_exteriors:
                tol = max(1.5, mesh_size * 0.75)
                for tag, coord in zip(self.mesh_data['nodeTags'], self.mesh_data['nodeCoords']):
                    if tag in self.mesh_data['holeNodes']:
                        pt = Point(coord[0], coord[1])
                        if any(ext.distance(pt) < tol for ext in spar_exteriors):
                            fixed_nodes.append(tag)

        # 2. フォールバック: スパー中心との距離判定
        if not fixed_nodes:
            for sx, sy in spar_centers:
                dists = []
                hole_tags = []
                for tag, coord in zip(self.mesh_data['nodeTags'], self.mesh_data['nodeCoords']):
                    if tag in self.mesh_data['holeNodes']:
                        dists.append(np.hypot(coord[0]-sx, coord[1]-sy))
                        hole_tags.append(tag)
                
                if dists:
                    min_dist = min(dists)
                    for d, tag in zip(dists, hole_tags):
                        # 5mm tolerance for mesh polygonization
                        if d < min_dist + 5.0:
                            fixed_nodes.append(tag)
                        
        fixed_nodes = list(set(fixed_nodes))

        is_buckle = (str(analysis_type or 'static').lower() == 'buckle')
        is_shell = bool(is_buckle and str(buckle_mode_dim or '3d').lower() == '3d')
        use_order2 = bool(int(element_order or 1) == 2)

        write_node_tags = self.mesh_data['nodeTags']
        write_node_coords = self.mesh_data['nodeCoords']
        tri_nodes_arr = self.mesh_data['triNodes']
        edge_mid_map = {}

        if use_order2 and len(tri_nodes_arr) > 0:
            (
                write_node_tags,
                write_node_coords,
                tri_nodes_write,
                edge_mid_map,
                fixed_nodes_inp,
                _,
            ) = self._upgrade_mesh_to_order2(
                write_node_tags,
                write_node_coords,
                tri_nodes_arr,
                fixed_nodes,
                self.mesh_data['outerNodes'],
            )
            used_node_tags = set(int(nid) for tri in tri_nodes_write for nid in tri)
        else:
            tri_nodes_write = [(int(n[0]), int(n[2]), int(n[1])) for n in tri_nodes_arr]
            fixed_nodes_inp = sorted(int(n) for n in fixed_nodes)
            used_node_tags = set(int(nid) for nid in tri_nodes_arr.flatten()) if len(tri_nodes_arr) > 0 else set()

        elem_type_2d = ("S6" if use_order2 else "S3") if is_shell else ("CPS6" if use_order2 else "CPS3")
        section_kw_2d = "*SHELL SECTION" if is_shell else "*SOLID SECTION"

        self.mesh_data['analysisType'] = 'buckle' if is_buckle else 'static'
        self.mesh_data['isShell'] = is_shell
        self.mesh_data['elementOrder'] = 2 if use_order2 else 1

        with open(inp_path, "w") as f:
            f.write("*HEADING\nRib FEA\n")
            f.write("*NODE, NSET=NALL\n")

            for tag, c in zip(write_node_tags, write_node_coords):
                if int(tag) in used_node_tags:
                    f.write(f"{int(tag)}, {c[0]:.6f}, {c[1]:.6f}, {c[2]:.6f}\n")

            f.write(f"*ELEMENT, TYPE={elem_type_2d}, ELSET=EALL\n")
            for tag, nodes in zip(self.mesh_data['triTags'], tri_nodes_write):
                f.write(f"{int(tag)}, " + ", ".join(str(int(n)) for n in nodes) + "\n")

            if fixed_nodes_inp:
                f.write("*NSET, NSET=FIXED\n")
                for i in range(0, len(fixed_nodes_inp), 16):
                    f.write(", ".join(map(str, fixed_nodes_inp[i:i+16])) + "\n")

            f.write("*MATERIAL, NAME=MAT_RIB\n")
            f.write("*ELASTIC\n")
            f.write(f"{E}, {nu}\n")

            if len(self.mesh_data['triTagsPlank']) > 0:
                E_plank = plank_params.get('E', 15.0) if plank_params else 15.0
                if is_shell and plank_params and plank_params.get('enabled', False):
                    # シェル曲げ剛性が過大(width^3)になるのを防ぎつつ面内膜剛性 (E * width) を厳密保存
                    plank_w = float(plank_params.get('width', thickness) or thickness)
                    E_plank_eff = float(E_plank) * (plank_w / max(float(thickness), 1e-6))
                    plank_sec_thick = float(thickness)
                else:
                    E_plank_eff = float(E_plank)
                    plank_sec_thick = (
                        float(plank_params.get('width', 100.0))
                        if (plank_params and plank_params.get('enabled', False))
                        else float(thickness)
                    )
                f.write("*MATERIAL, NAME=MAT_PLANK\n")
                f.write("*ELASTIC\n")
                f.write(f"{E_plank_eff:.6f}, {nu}\n")

            if len(self.mesh_data['triTagsRib']) > 0:
                f.write("*ELSET, ELSET=EALL_RIB\n")
                for i in range(0, len(self.mesh_data['triTagsRib']), 16):
                    f.write(", ".join(map(str, self.mesh_data['triTagsRib'][i:i+16])) + "\n")

            if len(self.mesh_data['triTagsPlank']) > 0:
                f.write("*ELSET, ELSET=EALL_PLANK\n")
                for i in range(0, len(self.mesh_data['triTagsPlank']), 16):
                    f.write(", ".join(map(str, self.mesh_data['triTagsPlank'][i:i+16])) + "\n")

            if len(self.mesh_data['triTagsRib']) > 0:
                f.write(f"{section_kw_2d}, ELSET=EALL_RIB, MATERIAL=MAT_RIB\n")
                f.write(f"{thickness}\n")

            if len(self.mesh_data['triTagsPlank']) > 0:
                f.write(f"{section_kw_2d}, ELSET=EALL_PLANK, MATERIAL=MAT_PLANK\n")
                f.write(f"{plank_sec_thick}\n")
            
            # Model-level definitions (Elements, Springs, Materials, etc.) must go before *STEP
            max_elem_tag = 0
            if len(self.mesh_data['triTags']) > 0:
                max_elem_tag = int(np.max(self.mesh_data['triTags']))
            
            if stringer_pts_list and stringer_params and stringer_params.get('enabled', False):
                E_str = stringer_params.get('E', 10000.0)
                L = stringer_params.get('span_L', 1000.0)
                a = abs(stringer_params.get('rib_pos_a', 500.0))
                b = L - a
                if a > 0 and b > 0:
                    for i, pts in enumerate(stringer_pts_list):
                        if len(pts) > 2:
                            A, Cx, Cy, Ixx, Iyy = calc_polygon_inertia(pts)
                            if Ixx > 0 and Iyy > 0:
                                ky_total = (3 * E_str * Ixx * L**3) / (a**3 * b**3)
                                kx_total = (3 * E_str * Iyy * L**3) / (a**3 * b**3)
                                
                                # Find nodes on this stringer's boundary
                                str_poly = Polygon(pts).buffer(mesh_size * 0.5)
                                str_nodes = []
                                for tag, c in zip(self.mesh_data['nodeTags'], self.mesh_data['nodeCoords']):
                                    if tag in self.mesh_data['outerNodes'] or tag in self.mesh_data['holeNodes']:
                                        if str_poly.contains(Point(c[0], c[1])):
                                            str_nodes.append(tag)
                                            
                                if len(str_nodes) > 0:
                                    kx_node = kx_total / len(str_nodes)
                                    ky_node = ky_total / len(str_nodes)

                                    spr_x_elems = []
                                    spr_y_elems = []
                                    spr_z_elems = []
                                    kz_node = 0.0
                                    if is_shell and stringer_brace_z and A > 0.0:
                                        kz_total = float(E_str) * float(A) * (1.0 / a + 1.0 / b)
                                        kz_node = kz_total / len(str_nodes)

                                    for n_tag in str_nodes:
                                        max_elem_tag += 1
                                        spr_x_elems.append((max_elem_tag, int(n_tag)))
                                        max_elem_tag += 1
                                        spr_y_elems.append((max_elem_tag, int(n_tag)))
                                        if kz_node > 0.0:
                                            max_elem_tag += 1
                                            spr_z_elems.append((max_elem_tag, int(n_tag)))

                                    f.write(f"*ELEMENT, TYPE=SPRING1, ELSET=STR_SPR_X_{i}\n")
                                    for eid, nid in spr_x_elems:
                                        f.write(f"{eid}, {nid}\n")
                                    f.write(f"*SPRING, ELSET=STR_SPR_X_{i}\n")
                                    f.write("1\n")
                                    f.write(f"{kx_node:.6e}\n")

                                    f.write(f"*ELEMENT, TYPE=SPRING1, ELSET=STR_SPR_Y_{i}\n")
                                    for eid, nid in spr_y_elems:
                                        f.write(f"{eid}, {nid}\n")
                                    f.write(f"*SPRING, ELSET=STR_SPR_Y_{i}\n")
                                    f.write("2\n")
                                    f.write(f"{ky_node:.6e}\n")

                                    if spr_z_elems:
                                        f.write(f"*ELEMENT, TYPE=SPRING1, ELSET=STR_SPR_Z_{i}\n")
                                        for eid, nid in spr_z_elems:
                                            f.write(f"{eid}, {nid}\n")
                                        f.write(f"*SPRING, ELSET=STR_SPR_Z_{i}\n")
                                        f.write("3\n")
                                        f.write(f"{kz_node:.6e}\n")

            rib_cap_tags_all = []
            rib_cap_pairs_all = []
            if rib_cap_params and rib_cap_params.get('enabled', False) and rib_cap_pts_list:
                # Normalize 2-tuple (rc1_list, rc2_list) or flat list of cap polygons
                cap_groups = []
                if isinstance(rib_cap_pts_list, tuple) and len(rib_cap_pts_list) == 2:
                    t1 = float(rib_cap_params.get('rc1_thick', rib_cap_params.get('thick', 0.2)))
                    w1 = float(rib_cap_params.get('rc1_width', rib_cap_params.get('width', 6.0)))
                    t2 = float(rib_cap_params.get('rc2_thick', rib_cap_params.get('thick', 0.2)))
                    w2 = float(rib_cap_params.get('rc2_width', rib_cap_params.get('width', 6.0)))
                    cap_groups = [
                        (rib_cap_pts_list[0], t1, w1, t1 * w1),
                        (rib_cap_pts_list[1], t2, w2, t2 * w2),
                    ]
                else:
                    t0 = float(rib_cap_params.get('thick', 0.2))
                    w0 = float(rib_cap_params.get('width', 6.0))
                    cap_groups = [
                        (rib_cap_pts_list, t0, w0, t0 * w0)
                    ]

                E_cap = float(rib_cap_params.get('E', 100000.0))
                nu_cap = float(rib_cap_params.get('nu', nu))
                seen_cap_edges = set()
                rc_el_sections = []
                for g_idx, (polys_g, t_g, w_g, area_g) in enumerate(cap_groups):
                    if not polys_g or area_g <= 0.0:
                        continue
                    edges_g = self._match_rib_cap_edges(
                        self.mesh_data['triNodes'],
                        self.mesh_data['outerNodes'],
                        self.mesh_data['nodeTags'],
                        self.mesh_data['nodeCoords'],
                        polys_g,
                    )
                    el_items = []
                    for u, v in edges_g:
                        key_e = (min(u, v), max(u, v))
                        if key_e in seen_cap_edges:
                            continue
                        seen_cap_edges.add(key_e)
                        max_elem_tag += 1
                        if use_order2:
                            mid_id = edge_mid_map.get(key_e)
                            if mid_id is not None:
                                el_items.append((max_elem_tag, u, mid_id, v))
                            else:
                                continue
                        else:
                            el_items.append((max_elem_tag, u, v))
                        rib_cap_tags_all.append(max_elem_tag)
                        rib_cap_pairs_all.append((u, v))
                    if el_items:
                        rc_el_sections.append((g_idx, t_g, w_g, area_g, el_items))

                if rc_el_sections:
                    f.write("*MATERIAL, NAME=MAT_RIBCAP\n*ELASTIC\n")
                    f.write(f"{E_cap}, {nu_cap}\n")
                    if is_shell:
                        cap_elem_type = "B32" if use_order2 else "B31"
                    else:
                        cap_elem_type = "T3D3" if use_order2 else "T3D2"
                    for g_idx, t_g, w_g, area_g, el_items in rc_el_sections:
                        elset_name = f"EALL_RIBCAP_{g_idx}"
                        f.write(f"*ELEMENT, TYPE={cap_elem_type}, ELSET={elset_name}\n")
                        for item in el_items:
                            f.write(", ".join(map(str, item)) + "\n")
                        if is_shell:
                            # 1-axis=(0,0,1) が幅 w_g (スパン方向), 2-axis が径方向厚み t_g
                            f.write(f"*BEAM SECTION, ELSET={elset_name}, MATERIAL=MAT_RIBCAP, SECTION=RECT\n")
                            f.write(f"{w_g:.6f}, {t_g:.6f}\n0.0, 0.0, 1.0\n")
                        else:
                            f.write(f"*SOLID SECTION, ELSET={elset_name}, MATERIAL=MAT_RIBCAP\n")
                            f.write(f"{area_g:.6f}\n")
                    f.write("*ELSET, ELSET=EALL_RIBCAP\n")
                    for i in range(0, len(rib_cap_tags_all), 16):
                        f.write(", ".join(map(str, rib_cap_tags_all[i:i+16])) + "\n")

            self.mesh_data['ribCapTags'] = rib_cap_tags_all
            self.mesh_data['ribCapNodePairs'] = rib_cap_pairs_all

            # Compliant Spar Adhesive Layer (elastic SPRING1 proportional to tributary arc area)
            # Replaces rigid Dirichlet clamping (u=v=0) to avoid boundary stress singularities/divergence.
            adh_cfg = adhesive_params if adhesive_params is not None else {'enabled': True, 'E': 5.0, 'thick': 1.0}
            adh_enabled = bool(adh_cfg.get('enabled', True))
            adh_E = float(adh_cfg.get('E', 5.0) or 0.0)
            adh_thick = float(adh_cfg.get('thick', 1.0) or 0.0)
            spar_adhesive_springs = {}

            if fixed_nodes and adh_enabled and adh_E > 0.0 and adh_thick > 0.0:
                from collections import Counter
                fixed_set = set(int(n) for n in fixed_nodes)
                tag_to_xy_fix = {
                    int(t): np.asarray(c[:2], dtype=float)
                    for t, c in zip(self.mesh_data['nodeTags'], self.mesh_data['nodeCoords'])
                    if int(t) in fixed_set
                }
                hole_edge_counts = Counter()
                for tri in self.mesh_data['triNodes']:
                    a_n, b_n, c_n = int(tri[0]), int(tri[1]), int(tri[2])
                    for u_e, v_e in ((a_n, b_n), (b_n, c_n), (c_n, a_n)):
                        hole_edge_counts[(min(u_e, v_e), max(u_e, v_e))] += 1

                trib_arc_len = {nid: 0.0 for nid in fixed_set}
                for (u_e, v_e), cnt in hole_edge_counts.items():
                    if cnt == 1 and u_e in fixed_set and v_e in fixed_set:
                        pu, pv = tag_to_xy_fix.get(u_e), tag_to_xy_fix.get(v_e)
                        if pu is not None and pv is not None:
                            arc_l = float(np.hypot(pv[0] - pu[0], pv[1] - pu[1]))
                            trib_arc_len[u_e] += 0.5 * arc_l
                            trib_arc_len[v_e] += 0.5 * arc_l

                k_per_area = adh_E / adh_thick  # MPa/mm = N/mm^3
                adh_x_elems = []
                adh_y_elems = []
                for nid in sorted(fixed_set):
                    eff_arc = trib_arc_len[nid] if trib_arc_len[nid] > 1e-6 else float(mesh_size)
                    k_node = k_per_area * max(eff_arc, 0.1 * float(mesh_size)) * float(thickness)
                    max_elem_tag += 1
                    adh_x_elems.append((max_elem_tag, nid, k_node))
                    max_elem_tag += 1
                    adh_y_elems.append((max_elem_tag, nid, k_node))
                    spar_adhesive_springs[nid] = (k_node, k_node)

                for eid, nid, k_node in adh_x_elems:
                    f.write(f"*ELEMENT, TYPE=SPRING1, ELSET=ADH_SPR_X_{nid}\n{eid}, {nid}\n")
                    f.write(f"*SPRING, ELSET=ADH_SPR_X_{nid}\n1\n{k_node:.6e}\n")
                for eid, nid, k_node in adh_y_elems:
                    f.write(f"*ELEMENT, TYPE=SPRING1, ELSET=ADH_SPR_Y_{nid}\n{eid}, {nid}\n")
                    f.write(f"*SPRING, ELSET=ADH_SPR_Y_{nid}\n2\n{k_node:.6e}\n")

            self.mesh_data['sparAdhesiveSprings'] = spar_adhesive_springs

            if is_buckle:
                n_modes = max(1, int(buckle_modes or 5))
                f.write(f"*STEP\n*BUCKLE\n{n_modes}\n*BOUNDARY\n")
            else:
                f.write("*STEP\n*STATIC\n*BOUNDARY\n")

            if is_shell:
                # 3Dシェル座屈: スパー穴周縁のみZ変位・面外回転(DOF 3-5)を拘束し、リブ本体は面外(Z)座屈を許容
                if fixed_nodes_inp:
                    if spar_adhesive_springs:
                        f.write("FIXED, 3, 5, 0.0\n")
                    else:
                        f.write("FIXED, 1, 5, 0.0\n")
                else:
                    f.write("NALL, 3, 5, 0.0\n")
            else:
                # 平面応力/面内座屈: SPRING1併用時の特異化防止と面内拘束のため全節点Z=0
                f.write("NALL, 3, 3, 0.0\n")
                if fixed_nodes_inp and not spar_adhesive_springs:
                    f.write("FIXED, 1, 2, 0.0\n")
            
            if self.lift_dist is not None:
                from collections import defaultdict
                outer_nodes_set = set(int(t) for t in self.mesh_data['outerNodes'])
                tag_to_xy = {
                    int(tag): np.asarray(c[:2], dtype=float)
                    for tag, c in zip(self.mesh_data['nodeTags'], self.mesh_data['nodeCoords'])
                }
                outer_coords = [tag_to_xy[tag] for tag in outer_nodes_set if tag in tag_to_xy]
                if outer_coords:
                    x_min_idx = np.argmin([c[0] for c in outer_coords])
                    x_max_idx = np.argmax([c[0] for c in outer_coords])
                    x_le, y_le = outer_coords[x_min_idx][:2]
                    x_te, y_te = outer_coords[x_max_idx][:2]

                    if chord_ref_pts is not None and len(chord_ref_pts) >= 3:
                        ref_arr = np.asarray(chord_ref_pts, dtype=float)[:, :2]
                        le_pt = ref_arr[np.argmin(ref_arr[:, 0])][:2]
                        te_pt = ref_arr[np.argmax(ref_arr[:, 0])][:2]
                        raw_ref = ref_arr
                    else:
                        le_pt = np.array([x_le, y_le], dtype=float)
                        te_pt = np.array([x_te, y_te], dtype=float)
                        raw_ref = self.mesh_data.get('aeroOuterCoords')
                        if raw_ref is None or len(raw_ref) < 3:
                            raw_ref = np.array(polygon.exterior.coords)

                    chord_vec = te_pt - le_pt
                    chord_len2 = float(np.dot(chord_vec, chord_vec))
                    chord_len = float(np.sqrt(chord_len2)) if chord_len2 > 1e-12 else 1.0
                    chord_unit = chord_vec / chord_len
                    chord_up = np.array([-chord_unit[1], chord_unit[0]], dtype=float)

                    # Deduplicate zero-length consecutive points and ensure closed airfoil reference loop
                    cleaned_ref = []
                    for pt in np.asarray(raw_ref, dtype=float)[:, :2]:
                        if not cleaned_ref or np.hypot(pt[0] - cleaned_ref[-1][0], pt[1] - cleaned_ref[-1][1]) > 1e-6:
                            cleaned_ref.append(pt)
                    if len(cleaned_ref) >= 2 and np.hypot(cleaned_ref[0][0] - cleaned_ref[-1][0], cleaned_ref[0][1] - cleaned_ref[-1][1]) > 1e-6:
                        cleaned_ref.append(cleaned_ref[0].copy())
                    ref_coords = np.asarray(cleaned_ref, dtype=float)

                    signed_area = 0.5 * np.sum(
                        ref_coords[:-1, 0] * ref_coords[1:, 1]
                        - ref_coords[1:, 0] * ref_coords[:-1, 1]
                    )
                    orient_sign = 1.0 if signed_area > 0 else -1.0  # CCW: (vy, -vx), CW: (-vy, vx)

                    P1 = ref_coords[:-1]
                    P2 = ref_coords[1:]
                    V = P2 - P1
                    seg_len = np.hypot(V[:, 0], V[:, 1])
                    valid_seg = seg_len > 1e-6
                    P1, V, seg_len = P1[valid_seg], V[valid_seg], seg_len[valid_seg]
                    C2 = np.maximum(V[:, 0] ** 2 + V[:, 1] ** 2, 1e-12)
                    N_seg = np.column_stack((orient_sign * V[:, 1] / seg_len, -orient_sign * V[:, 0] / seg_len))

                    def get_airfoil_outward_normal(px, py, preferred_dir=None):
                        if len(P1) == 0:
                            return (0.0, 1.0)
                        w_x = px - P1[:, 0]
                        w_y = py - P1[:, 1]
                        t_proj = np.clip((w_x * V[:, 0] + w_y * V[:, 1]) / C2, 0.0, 1.0)
                        dx = px - (P1[:, 0] + t_proj * V[:, 0])
                        dy = py - (P1[:, 1] + t_proj * V[:, 1])
                        dists = np.hypot(dx, dy)
                        if preferred_dir is not None:
                            dots = N_seg[:, 0] * preferred_dir[0] + N_seg[:, 1] * preferred_dir[1]
                            mask = dots > 0.1
                            if np.any(mask):
                                masked_idx = np.flatnonzero(mask)
                                best_idx = int(masked_idx[int(np.argmin(dists[mask]))])
                                return (float(N_seg[best_idx, 0]), float(N_seg[best_idx, 1]))
                        best_idx = int(np.argmin(dists))
                        return (float(N_seg[best_idx, 0]), float(N_seg[best_idx, 1]))

                    # Collect exterior boundary edges of (polygon U plank_poly) along with opposite interior vertex,
                    # owning element tag and CalculiX edge face label (written corner order is (a, c, b)).
                    edge_opp = defaultdict(list)
                    for e_tag, tri in zip(self.mesh_data['triTags'], self.mesh_data['triNodes']):
                        a, b, c_n = int(tri[0]), int(tri[1]), int(tri[2])
                        # written: w1=a, w2=c, w3=b
                        # CalculiX 2D (CPS3/CPS6) edge faces: P1: w1-w2 (a-c), P2: w2-w3 (c-b), P3: w3-w1 (b-a)
                        for u, v, opp, face in ((a, c_n, b, 1), (c_n, b, a, 2), (b, a, c_n, 3)):
                            edge_opp[(min(u, v), max(u, v))].append((opp, int(e_tag), face))

                    outer_edges = [
                        (u, v, info[0][0], info[0][1], info[0][2]) for (u, v), info in edge_opp.items()
                        if len(info) == 1 and u in outer_nodes_set and v in outer_nodes_set
                    ]

                    plank_tag_set = set(int(t) for t in self.mesh_data.get('triTagsPlank', []))
                    plank_t_sec = float(plank_sec_thick or thickness)

                    # 辺圧力 (*DLOAD Pn) を使うか: 平面応力要素 (CPS3/CPS6) では分布荷重として要素内で整合積分され、
                    # 節点集中荷重による応力特異点 (特に 2次要素の角節点) を防ぐ。シェル座屈は整合節点荷重。
                    use_edge_pressure = bool(
                        getattr(self, 'use_edge_pressure', True) and not is_shell and outer_edges
                    )
                    edge_dloads = []  # (elem_tag, face, P_ccx)
                    edge_force_list = []  # (u, v, f_vec) 辺合力
                    nodal_forces = defaultdict(lambda: [0.0, 0.0])
                    if outer_edges:
                        # Edge-wise integration projected onto airfoil-normal direction:
                        # avoids sideways loads and 2*depth force overcounting on stringer/step sidewalls.
                        for u, v, opp, e_tag, face in outer_edges:
                            pu = tag_to_xy.get(u)
                            pv = tag_to_xy.get(v)
                            po = tag_to_xy.get(opp)
                            if pu is None or pv is None or po is None:
                                continue
                            de = pv - pu
                            len_e = float(np.hypot(de[0], de[1]))
                            if len_e <= 1e-6:
                                continue
                            n_edge = np.array([-de[1], de[0]], dtype=float) / len_e
                            if np.dot(n_edge, po - pu) > 0.0:
                                n_edge = -n_edge

                            pm = 0.5 * (pu + pv)
                            nx, ny = get_airfoil_outward_normal(pm[0], pm[1], preferred_dir=n_edge)
                            proj = max(0.0, float(n_edge[0] * nx + n_edge[1] * ny))
                            eff_len = len_e * proj
                            if eff_len <= 1e-9:
                                continue

                            if chord_len2 > 1e-6:
                                x_c = float(np.clip(np.dot(pm - le_pt, chord_vec) / chord_len2, 0.0, 1.0))
                            else:
                                x_c = float(np.clip(pm[0] / max(chord, 1e-6), 0.0, 1.0))

                            is_upper = (nx * chord_up[0] + ny * chord_up[1]) >= 0.0
                            p_val = self.interpolate_pressure(x_c, is_upper)
                            force_mag = (p_val if is_upper else -p_val) * eff_len * thickness

                            if use_edge_pressure:
                                # CalculiX 辺圧力: 正値 = 要素内向き。力 = P * len * t_sec を辺法線方向に作用。
                                t_sec = plank_t_sec if e_tag in plank_tag_set else float(thickness)
                                p_ccx = -force_mag / max(len_e * t_sec, 1e-12)
                                if abs(p_ccx) > 1e-12:
                                    edge_dloads.append((e_tag, face, p_ccx))
                                f_vec = force_mag * n_edge  # 表示用等価節点力 (辺法線方向)
                            else:
                                f_vec = force_mag * np.array([nx, ny], dtype=float)
                            edge_force_list.append((u, v, f_vec))
                            nodal_forces[u][0] += 0.5 * f_vec[0]
                            nodal_forces[u][1] += 0.5 * f_vec[1]
                            nodal_forces[v][0] += 0.5 * f_vec[0]
                            nodal_forces[v][1] += 0.5 * f_vec[1]
                    else:
                        outer_coords_arr = np.array(outer_coords)
                        for tag, c in zip(self.mesh_data['nodeTags'], self.mesh_data['nodeCoords']):
                            t_int = int(tag)
                            if t_int in outer_nodes_set:
                                if chord_len2 > 1e-6:
                                    x_c = float(np.clip(np.dot(np.array([c[0], c[1]]) - le_pt, chord_vec) / chord_len2, 0.0, 1.0))
                                else:
                                    x_c = float(np.clip(c[0] / max(chord, 1e-6), 0.0, 1.0))
                                nx, ny = get_airfoil_outward_normal(c[0], c[1])
                                is_upper = (nx * chord_up[0] + ny * chord_up[1]) >= 0.0
                                p_val = self.interpolate_pressure(x_c, is_upper)
                                dists = np.hypot(outer_coords_arr[:, 0] - c[0], outer_coords_arr[:, 1] - c[1])
                                sorted_dists = np.sort(dists)
                                trib_len = 0.5 * (sorted_dists[1] + sorted_dists[2]) if len(sorted_dists) > 2 else mesh_size
                                force_mag = (p_val if is_upper else -p_val) * trib_len * thickness
                                nodal_forces[t_int][0] = force_mag * nx
                                nodal_forces[t_int][1] = force_mag * ny

                    # 表示用 (荷重矢印) の等価節点力を保持
                    self.mesh_data['aeroNodalLoads'] = {
                        int(k): [float(fv[0]), float(fv[1])] for k, fv in nodal_forces.items()
                    }
                    self.mesh_data['aeroLoadMode'] = 'edge_pressure' if use_edge_pressure else 'nodal'

                    if use_edge_pressure:
                        f.write("** Aero pressure as distributed edge loads (avoids nodal-force stress singularities)\n")
                        f.write("*DLOAD\n")
                        for e_tag, face, p_ccx in edge_dloads:
                            f.write(f"{e_tag}, P{face}, {p_ccx:.8e}\n")
                    else:
                        cload_forces = defaultdict(lambda: [0.0, 0.0])
                        if use_order2 and edge_mid_map and edge_force_list:
                            # 2次要素の整合節点力: 角 1/6, 中間 2/3 (角節点への集中を回避)
                            for u, v, f_vec in edge_force_list:
                                mid = edge_mid_map.get((min(u, v), max(u, v)))
                                if mid is None:
                                    for k in (u, v):
                                        cload_forces[k][0] += 0.5 * f_vec[0]
                                        cload_forces[k][1] += 0.5 * f_vec[1]
                                    continue
                                for k, w in ((u, 1.0 / 6.0), (v, 1.0 / 6.0), (mid, 2.0 / 3.0)):
                                    cload_forces[k][0] += w * f_vec[0]
                                    cload_forces[k][1] += w * f_vec[1]
                        else:
                            cload_forces = nodal_forces
                        f.write("*CLOAD\n")
                        for tag_int in sorted(cload_forces.keys()):
                            force_x, force_y = cload_forces[tag_int]
                            if abs(force_x) > 1e-6:
                                f.write(f"{tag_int}, 1, {force_x:.6f}\n")
                            if abs(force_y) > 1e-6:
                                f.write(f"{tag_int}, 2, {force_y:.6f}\n")
                            
            if fixed_nodes_inp and not spar_adhesive_springs:
                f.write("*NODE PRINT, NSET=FIXED\nRF\n")
            f.write("*NODE PRINT, NSET=NALL\nU\n")
            if is_buckle:
                f.write("*NODE FILE\nU\n*END STEP\n")
            else:
                f.write("*EL PRINT, ELSET=EALL\nS\n")
                if rib_cap_tags_all:
                    f.write("*EL PRINT, ELSET=EALL_RIBCAP\nS\n")
                f.write("*NODE FILE\nU\n*EL FILE\nS\n*END STEP\n")
            
        return inp_path
    def parse_inp_loads(self, filepath):
        loads = {}
        in_cload = False
        with open(filepath, 'r') as f:
            for line in f:
                line = line.strip()
                if line.startswith('*CLOAD'):
                    in_cload = True
                    continue
                if in_cload:
                    if line.startswith('*'):
                        in_cload = False
                        continue
                    parts = line.split(',')
                    if len(parts) >= 3:
                        tag = int(parts[0])
                        dof = int(parts[1])
                        val = float(parts[2])
                        if tag not in loads:
                            loads[tag] = [0.0, 0.0]
                        if dof == 1: loads[tag][0] += val
                        elif dof == 2: loads[tag][1] += val
        if not loads and self.mesh_data.get('aeroNodalLoads'):
            # 辺圧力 (*DLOAD) モード: 表示用の等価節点力を返す
            loads = {int(k): [float(v[0]), float(v[1])] for k, v in self.mesh_data['aeroNodalLoads'].items()}
        return loads

    def parse_dat_results(self, filepath):
        disp = {}
        stress = {}
        rf = {}
        
        mode = None
        with open(filepath, 'r') as f:
            for line in f:
                line = line.strip()
                if line.startswith("displacements"):
                    mode = "disp"
                    continue
                elif line.startswith("stresses"):
                    mode = "stress"
                    continue
                elif line.startswith("forces"):
                    mode = "rf"
                    continue
                    
                if not line:
                    continue
                    
                parts = line.split()
                if mode == "disp" and len(parts) >= 4:
                    try:
                        tag = int(parts[0])
                        dx = float(parts[1])
                        dy = float(parts[2])
                        dz = float(parts[3])
                        disp[tag] = (dx, dy, dz)
                    except ValueError:
                        pass
                elif mode == "rf" and len(parts) >= 4:
                    try:
                        tag = int(parts[0])
                        rfx = float(parts[1])
                        rfy = float(parts[2])
                        rf[tag] = (rfx, rfy)
                    except ValueError:
                        pass
                elif mode == "stress" and len(parts) >= 8:
                    try:
                        elem = int(parts[0])
                        ip = int(parts[1])
                        sxx = float(parts[2])
                        syy = float(parts[3])
                        sxy = float(parts[5])
                        
                        # Calculate von mises (approx for plane stress)
                        vm = np.sqrt(sxx**2 + syy**2 - sxx*syy + 3*sxy**2)
                        
                        if elem not in stress:
                            stress[elem] = []
                        stress[elem].append(vm)
                    except ValueError:
                        pass
                        
        # Average stress per element
        for k in stress:
            stress[k] = sum(stress[k]) / len(stress[k])

        # Recover adhesive reaction forces from compliant spar springs when not fixed via *BOUNDARY
        for nid, (kx, ky) in self.mesh_data.get('sparAdhesiveSprings', {}).items():
            if nid in disp:
                ux_i, uy_i, _ = disp[nid]
                rf[nid] = (-float(kx) * float(ux_i), -float(ky) * float(uy_i))
            
        return disp, stress, rf

    def parse_buckle_dat_results(self, filepath):
        """CalculiX *BUCKLE 出力 (.dat) から座屈固有値 (lambda) と各座屈モード形状を抽出する。"""
        import re

        pre_disp = {}
        pre_rf = {}
        buckling_factors = []  # [(mode_no, factor), ...]
        modes_disp = {}        # {mode_no: {nid: (dx, dy, dz), ...}}

        section = "pre"
        sub_mode = None
        current_mode_no = None

        with open(filepath, "r") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line:
                    continue

                if "B U C K L I N G" in line and "O U T P U T" in line:
                    section = "factors"
                    sub_mode = None
                    continue

                if "E I G E N V A L U E" in line and "N U M B E R" in line:
                    m = re.search(r"N\s*U\s*M\s*B\s*E\s*R\s+(\d+)", line)
                    if m:
                        current_mode_no = int(m.group(1))
                        modes_disp.setdefault(current_mode_no, {})
                        section = "mode"
                        sub_mode = None
                    continue

                if line.startswith("displacements"):
                    sub_mode = "disp"
                    continue
                if line.startswith("forces"):
                    sub_mode = "rf"
                    continue
                if line.startswith("stresses"):
                    sub_mode = None
                    continue

                parts = line.split()
                if section == "factors" and len(parts) == 2:
                    try:
                        m_no = int(parts[0])
                        fac = float(parts[1])
                        buckling_factors.append((m_no, fac))
                    except ValueError:
                        pass
                elif section == "pre":
                    if sub_mode == "disp" and len(parts) >= 4:
                        try:
                            pre_disp[int(parts[0])] = (float(parts[1]), float(parts[2]), float(parts[3]))
                        except ValueError:
                            pass
                    elif sub_mode == "rf" and len(parts) >= 4:
                        try:
                            pre_rf[int(parts[0])] = (float(parts[1]), float(parts[2]))
                        except ValueError:
                            pass
                elif section == "mode" and current_mode_no is not None and sub_mode == "disp" and len(parts) >= 4:
                    try:
                        modes_disp[current_mode_no][int(parts[0])] = (
                            float(parts[1]),
                            float(parts[2]),
                            float(parts[3]),
                        )
                    except ValueError:
                        pass

        # Step 1 静的予応力変位からスパー接着層の反力を復元
        for nid, (kx, ky) in self.mesh_data.get("sparAdhesiveSprings", {}).items():
            if nid in pre_disp:
                ux_i, uy_i, _ = pre_disp[nid]
                pre_rf[nid] = (-float(kx) * float(ux_i), -float(ky) * float(uy_i))

        factor_map = {m_no: fac for m_no, fac in buckling_factors}
        modes = {}
        for m_no in sorted(set(factor_map.keys()) | set(modes_disp.keys())):
            dmap = modes_disp.get(m_no, {})
            max_uxy = 0.0
            max_uz = 0.0
            max_tot = 0.0
            for dx, dy, dz in dmap.values():
                uxy = float(np.hypot(dx, dy))
                az = abs(float(dz))
                tot = float(np.sqrt(dx * dx + dy * dy + dz * dz))
                if uxy > max_uxy:
                    max_uxy = uxy
                if az > max_uz:
                    max_uz = az
                if tot > max_tot:
                    max_tot = tot
            kind = "out_of_plane" if (max_tot > 0.0 and max_uz >= 0.5 * max_tot) else "in_plane"
            modes[m_no] = {
                "mode_no": m_no,
                "factor": factor_map.get(m_no, 0.0),
                "disp": dmap,
                "max_uxy": max_uxy,
                "max_uz": max_uz,
                "max_tot": max_tot,
                "kind": kind,
            }

        return {
            "buckling_factors": buckling_factors,
            "modes": modes,
            "pre_disp": pre_disp,
            "pre_rf": pre_rf,
        }
