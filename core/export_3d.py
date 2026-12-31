import math
import numpy as np

class Wing3DBuilder:
    """
    UIから受け取ったパラメータを元に、翼全体の3Dモデルを構築するクラス。
    """
    def __init__(self, engine, params):
        self.engine = engine
        self.p = params

    def _collect_geometry_data(self, progress_callback=None):
        """
        3Dジオメトリデータを収集する共通処理。
        戻り値: (scene_rib_data, other_meshes, part_colors, rib_orig_pts_list, te_span_mm)
        """
        from .materials import AVAILABLE_MATERIALS, MATERIAL_PBR_PROPERTIES

        scene_rib_data = []
        main_spar_centers, front_spar_centers, front_spar2_centers, rear_spar_centers = [], [], [], []
        plank_curves, te_curves, film_curves = [], [], []
        plank_sheet_curves = {}
        stringer_segments = {}
        stringer_last_rib = {}
        stringer_order = []
        stringer_cap_segments = {}
        stringer_cap_last_rib = {}
        stringer_cap_order = []
        te_cap_curves = []
        rib_orig_pts_list = []  # 各リブのオフセットなし翻型輪郭点列（両面テープ計算用）
        rib_truss_reduction_pcts = []
        sum_before_truss_area_mm2 = 0.0
        sum_truss_area_mm2 = 0.0
        other_meshes = {}

        is_center = self.p.get('wing_type') in ('Center', '中央', 'center', 'Center (中央)')
        total_ribs = len(self.p.get('y_positions', []))
        total_steps = max(1, total_ribs + 5)

        # 1. 通常リブのジオメトリ情報を生成 (根リブ基準)
        for i, y_local in enumerate(self.p['y_positions']):
            if progress_callback:
                progress_callback(i + 1, total_steps, f"リブ生成中 ({i+1}/{total_ribs})...")
            t_this = self.engine.get_rib_thickness_at_index(self.p, i, total_ribs, y_local)
            res, c_m, y_mid_rib, y_start, thick = self._generate_rib_at_y(y_local, i, t_this)

            # 連続スパン要素 (外皮・桁・ストリンガー等) は押し出し基準に依存せず y_local の真の翼断面でロフトする
            if abs(y_local - y_mid_rib) > 1e-4:
                p_loft = self.p.copy()
                p_loft['fast_mode'] = True
                res_loft = self.engine.generate_rib_at_y(
                    p_loft, y_local, i, t_this,
                    extrude_range_override=(y_local, y_local)
                )
                c_m_loft = res_loft.c_m
            else:
                res_loft = res
                c_m_loft = c_m
            y_loft = y_local

            # Ribs
            rel_outline = self._to_rel(res[0], c_m)
            hole_f2 = getattr(res, 'hole_f2', None)
            base_holes = [res[2], res[4], res[6], res[16], res[18]] + ([hole_f2] if hole_f2 is not None and len(hole_f2) > 0 else [])
            rel_holes = [self._to_rel(h, c_m) for h in base_holes + res[7] + res[8] + res[19] if len(h) > 0]
            scene_rib_data.append((y_start, thick, rel_outline, rel_holes, 'Ribs'))

            # リブごとのトラスによる面積削減率を計算 (トラス以外の穴を除いた実面積を基準)
            try:
                if len(res[0]) >= 3:
                    from shapely.geometry import Polygon as ShPolygon
                    from shapely.ops import unary_union as sh_unary_union
                    poly_outer = ShPolygon(res[0]).buffer(0)
                    if not poly_outer.is_empty and poly_outer.area > 1e-6:
                        non_truss_holes = [h for h in base_holes + list(res[8]) + list(res[19]) if h is not None and len(h) >= 3]
                        nt_polys = [p_h for p_h in (ShPolygon(h).buffer(0) for h in non_truss_holes) if not p_h.is_empty]
                        poly_before = poly_outer.difference(sh_unary_union(nt_polys)).buffer(0) if nt_polys else poly_outer
                        area_before = float(poly_before.area)
                        if area_before > 1e-6:
                            truss_holes_list = [h for h in (res[7] or []) if h is not None and len(h) >= 3]
                            t_polys = [p_t for p_t in (ShPolygon(h).buffer(0) for h in truss_holes_list) if not p_t.is_empty]
                            if t_polys:
                                poly_after = poly_before.difference(sh_unary_union(t_polys)).buffer(0)
                                area_truss = max(0.0, area_before - float(poly_after.area))
                            else:
                                area_truss = 0.0
                            rib_truss_reduction_pcts.append(area_truss / area_before * 100.0)
                            sum_before_truss_area_mm2 += area_before
                            sum_truss_area_mm2 += area_truss
            except Exception:
                pass

            # オフセットなし元翻型輪郭（final_rib_orig = res[20]）
            orig_pts = np.array(res.final_rib_orig)
            if len(orig_pts) >= 2:
                rib_orig_pts_list.append(orig_pts)

            # Spars (翼スパン位置 y_loft で不変ロフト)
            main_spar_centers.append([0.0, y_loft, 0.0])
            if self.p['front_spar_dia'] > 0 and len(res_loft[6]) > 0: front_spar_centers.append([res_loft[5][0] - c_m_loft[0], y_loft, res_loft[5][1] - c_m_loft[1]])
            c_f2_loft = getattr(res_loft, 'c_f2', None)
            hole_f2_loft = getattr(res_loft, 'hole_f2', None)
            if float(self.p.get('front_spar2_dia', -1.0) or -1.0) > 0 and c_f2_loft is not None and hole_f2_loft is not None and len(hole_f2_loft) > 0:
                front_spar2_centers.append([c_f2_loft[0] - c_m_loft[0], y_loft, c_f2_loft[1] - c_m_loft[1]])
            # リアスパは打ち切り開始点以前のみ rear_spar_centers に追加する
            # （打ち切り区間の斜めコネクタは _generate_diag_connector_mesh で独立生成）
            if self.p['rear_spar_dia'] > 0:
                y_global_rib = y_local
                cutoff_active = self.p.get('rear_spar_cutoff_act', False)
                y_start_cutoff = self.p.get('rear_spar_cutoff_start', 500.0)
                if not cutoff_active:
                    if len(res_loft[4]) > 0:
                        rear_spar_centers.append([res_loft[3][0] - c_m_loft[0], y_loft, res_loft[3][1] - c_m_loft[1]])
                elif y_global_rib <= y_start_cutoff:
                    rear_spar_centers.append([res_loft[3][0] - c_m_loft[0], y_loft, res_loft[3][1] - c_m_loft[1]])


            # Bolt Spacers
            bolt_inner = self.p.get('bolt_spacer_inner_dia', 3.0) / 2.0
            bolt_len = self.p.get('bolt_spacer_length', 10.0)

            if is_center:
                is_tip = (i == 0) or (i == len(self.p['y_positions']) - 1)
                is_root = abs(y_local) < 1e-3
            else:
                is_root = (i == 0)
                is_tip = (i == len(self.p['y_positions']) - 1)
            b1 = self.p.get('root_bolt1', (0,0,0)) if is_root else (self.p.get('tip_bolt1', (0,0,0)) if is_tip else (0,0,0))
            b2 = self.p.get('root_bolt2', (0,0,0)) if is_root else (self.p.get('tip_bolt2', (0,0,0)) if is_tip else (0,0,0))
            
            if b1 and len(b1) >= 3 and b1[0] is not None and b1[1] is not None and b1[2] is not None and b1[2] > 0:
                bolt1_outer = b1[2] / 2.0
                cx, cy = res.c_b1[0] - c_m[0], res.c_b1[1] - c_m[1]
                y_center = y_start + thick / 2.0
                actual_len1 = min(bolt_len, thick)
                p_start = [cx, y_center - actual_len1/2.0, cy]
                p_end = [cx, y_center + actual_len1/2.0, cy]
                spacer_mesh = Wing3DExporter.generate_pipe_mesh([p_start, p_end], bolt1_outer, bolt_inner)
                if spacer_mesh:
                    other_meshes[f"Bolt1_Spacer_{i}"] = spacer_mesh

            if b2 and len(b2) >= 3 and b2[0] is not None and b2[1] is not None and b2[2] is not None and b2[2] > 0:
                bolt2_outer = b2[2] / 2.0
                cx, cy = res.c_b2[0] - c_m[0], res.c_b2[1] - c_m[1]
                y_center = y_start + thick / 2.0
                actual_len2 = min(bolt_len, thick)
                p_start = [cx, y_center - actual_len2/2.0, cy]
                p_end = [cx, y_center + actual_len2/2.0, cy]
                spacer_mesh = Wing3DExporter.generate_pipe_mesh([p_start, p_end], bolt2_outer, bolt_inner)
                if spacer_mesh:
                    other_meshes[f"Bolt2_Spacer_{i}"] = spacer_mesh
                    
            # Skins (連続スパン要素は y_loft = y_local にて生成)
            if len(res_loft[13]) > 0: plank_curves.append(np.insert(self._to_rel(res_loft[13], c_m_loft), 1, y_loft, axis=1))
            raw_sheet = getattr(res_loft, 'sheet_poly_rot', None)
            if raw_sheet is not None and len(raw_sheet) > 0:
                if isinstance(raw_sheet, np.ndarray) and raw_sheet.ndim == 2:
                    sheet_segs = [raw_sheet]
                else:
                    sheet_segs = [np.asarray(s) for s in raw_sheet if s is not None and len(s) > 0]
                for s_idx, s_pts in enumerate(sheet_segs):
                    if len(s_pts) > 0:
                        plank_sheet_curves.setdefault(s_idx, []).append(
                            np.insert(self._to_rel(s_pts, c_m_loft), 1, y_loft, axis=1)
                        )
            if len(res_loft[14]) > 0: te_curves.append(np.insert(self._to_rel(res_loft[14], c_m_loft), 1, y_loft, axis=1))
            if len(res_loft[20]) > 0: film_curves.append(np.insert(self._to_rel(res_loft[20], c_m_loft), 1, y_loft, axis=1))

            # Stringers (全スパン＋局所ストリンガー対応: IDベースで連続区間ごとにロフト)
            wing_type = self.p.get('wing_type', 'Right')
            active_s_data = self.engine.filter_stringers_for_y(self.p.get('stringers_data', []), y_local, wing_type)
            cap_pts_at_rib = getattr(res_loft, 'stringer_cap_pts_list', None) or []
            for idx, st_pts in enumerate(res_loft[21]):
                if idx < len(active_s_data):
                    st_info = active_s_data[idx]
                    if st_info.get('plank_int', False):
                        continue
                    sid = st_info.get('id', f"str_idx_{idx}")
                else:
                    sid = f"str_idx_{idx}"
                curve_3d = np.insert(self._to_rel(st_pts, c_m_loft), 1, y_loft, axis=1)
                if sid not in stringer_segments:
                    stringer_segments[sid] = [[curve_3d]]
                    stringer_order.append(sid)
                elif stringer_last_rib.get(sid) == i - 1:
                    stringer_segments[sid][-1].append(curve_3d)
                else:
                    stringer_segments[sid].append([curve_3d])
                stringer_last_rib[sid] = i

                if idx < len(cap_pts_at_rib):
                    c_pts = cap_pts_at_rib[idx]
                    if c_pts is not None and len(c_pts) >= 3:
                        cap_curve_3d = np.insert(self._to_rel(c_pts, c_m_loft), 1, y_loft, axis=1)
                        if sid not in stringer_cap_segments:
                            stringer_cap_segments[sid] = [[cap_curve_3d]]
                            stringer_cap_order.append(sid)
                        elif stringer_cap_last_rib.get(sid) == i - 1:
                            stringer_cap_segments[sid][-1].append(cap_curve_3d)
                        else:
                            stringer_cap_segments[sid].append([cap_curve_3d])
                        stringer_cap_last_rib[sid] = i

            # TE Caps
            if not te_cap_curves: te_cap_curves = [[] for _ in res_loft[22]]
            for idx, cap_pts in enumerate(res_loft[22]):
                if idx < len(te_cap_curves): te_cap_curves[idx].append(np.insert(self._to_rel(cap_pts, c_m_loft), 1, y_loft, axis=1))

            # Rib Caps
            if self.p['export_rib_caps']:
                rc1_pts, rc2_pts = res[23]
                if self.p['rc1_act'] and self.p['rc1_width'] > 0:
                    y_start_rc = y_start + thick/2.0 - self.p['rc1_width']/2.0
                    for pts in rc1_pts: scene_rib_data.append((y_start_rc, self.p['rc1_width'], self._to_rel(pts, c_m), [], 'Rib_Cap'))
                if self.p['rc2_act'] and self.p['rc2_width'] > 0:
                    y_start_rc = y_start + thick/2.0 - self.p['rc2_width']/2.0
                    for pts in rc2_pts: scene_rib_data.append((y_start_rc, self.p['rc2_width'], self._to_rel(pts, c_m), [], 'Rib_Cap'))

            # TE Balsa (RootSide / TipSide サンドイッチ2枚をそれぞれの実断面で別形状生成)
            if self.p.get('export_te_balsa', True) and self.p.get('te_balsa_act', False):
                te_balsa_pts = getattr(res, 'te_balsa_pts', None)
                if te_balsa_pts is not None and len(te_balsa_pts) > 0:
                    balsa_thick = float(self.p.get('te_balsa_thick', 1.0))
                    for side in ('rootside', 'tipside'):
                        b_pts, b_holes, b_cm, b_ys, b_ye = self.engine.generate_te_balsa_side_at_y(
                            self.p, y_local, i, side=side
                        )
                        if b_pts is not None and len(b_pts) >= 3:
                            rel_b = self._to_rel(b_pts, b_cm)
                            rel_bh = [self._to_rel(bh, b_cm) for bh in (b_holes or []) if len(bh) >= 3]
                            scene_rib_data.append((b_ys, b_ye - b_ys, rel_b, rel_bh, 'TE_Balsa'))

            # Spar Hole Balsa (桁穴バルサ)
            if self.p.get('export_spar_balsa', True) and (self.p.get('main_spar_balsa_act', False) or self.p.get('rear_spar_balsa_act', False)):
                spar_balsa_parts = getattr(res, 'spar_balsa_parts', None) or []
                sb_thick = float(self.p.get('spar_balsa_thick', 1.0) or 1.0)
                if sb_thick > 0:
                    for sb in spar_balsa_parts:
                        ext = sb.get('exterior')
                        if ext is not None and len(ext) >= 3:
                            rel_ext = self._to_rel(ext, c_m)
                            rel_holes = [self._to_rel(h, c_m) for h in sb.get('holes', []) if h is not None and len(h) >= 3]
                            scene_rib_data.append((y_start - sb_thick, sb_thick, rel_ext, rel_holes, 'Spar_Balsa'))
                            scene_rib_data.append((y_start + thick, sb_thick, rel_ext, rel_holes, 'Spar_Balsa'))

        # 2. カーボンリブのジオメトリ情報を生成
        if progress_callback:
            progress_callback(total_ribs + 1, total_steps, "カーボンリブ生成中...")
        if self.p['export_carbon_ribs']:
            self._generate_carbon_ribs_data(scene_rib_data)

        # 3. 各パーツのメッシュを生成 (根リブ基準: 根リブ Y=0.0。接合部長がある場合は根リブから内側 -joint_length に延伸)
        if progress_callback:
            progress_callback(total_ribs + 2, total_steps, "桁・パイプメッシュ生成中...")
        joint_len = float(self.p.get('joint_length', 0.0) or 0.0)
        if not is_center and joint_len > 0:
            main_spar_centers.insert(0, [0.0, -joint_len, 0.0])
        if self.p['export_main_spar']:
            outer_radii = []
            inner_radii = []
            dh_root, dv_root = self.engine.get_main_spar_dia_at_y(self.p, 0.0)
            inner_val = float(self.p.get('main_spar_inner_dia', 0.0) or 0.0)
            wall_thick_h = (dh_root - inner_val) / 2.0 if inner_val > 0 else 1.0
            wall_thick_v = (dv_root - inner_val) / 2.0 if inner_val > 0 else 1.0
            if wall_thick_h <= 0: wall_thick_h = 1.0
            if wall_thick_v <= 0: wall_thick_v = 1.0
            for pt in main_spar_centers:
                dh_i, dv_i = self.engine.get_main_spar_dia_at_y(self.p, pt[1])
                outer_radii.append((dh_i / 2.0, dv_i / 2.0))
                inner_radii.append((max(0.1, dh_i / 2.0 - wall_thick_h), max(0.1, dv_i / 2.0 - wall_thick_v)))
            other_meshes["Main_Spar"] = Wing3DExporter.generate_pipe_mesh(main_spar_centers, outer_radii, inner_radii)
        if self.p['export_front_spar']:
            inner = self.p.get('front_spar_inner_dia', self.p['front_spar_dia'] - 2.0) / 2.0
            other_meshes["Front_Spar"] = Wing3DExporter.generate_pipe_mesh(front_spar_centers, self.p['front_spar_dia'] / 2.0, inner)
            f2_dia = float(self.p.get('front_spar2_dia', -1.0) or -1.0)
            if f2_dia > 0 and len(front_spar2_centers) >= 2:
                f2_in_raw = float(self.p.get('front_spar2_inner_dia', -1.0) if self.p.get('front_spar2_inner_dia') not in (None, '') else -1.0)
                inner2 = (f2_in_raw / 2.0) if f2_in_raw > 0 else max(0.0, f2_dia / 2.0 - 1.0)
                other_meshes["Front_Spar_2"] = Wing3DExporter.generate_pipe_mesh(front_spar2_centers, f2_dia / 2.0, inner2)
        if self.p['export_rear_spar']:
            inner = self.p.get('rear_spar_inner_dia', self.p['rear_spar_dia'] - 2.0) / 2.0
            other_meshes["Rear_Spar"] = Wing3DExporter.generate_pipe_mesh(rear_spar_centers, self.p['rear_spar_dia'] / 2.0, inner)
        if progress_callback:
            progress_callback(total_ribs + 3, total_steps, "外皮・ストリンガー生成中...")
        if self.p['export_plank']: other_meshes["Plank_Skin"] = Wing3DExporter.generate_lofted_surface(plank_curves)
        if self.p.get('export_plank_sheet', self.p.get('export_plank', True)) and plank_sheet_curves:
            if len(plank_sheet_curves) == 1:
                only_curves = next(iter(plank_sheet_curves.values()))
                sheet_mesh = Wing3DExporter.generate_lofted_surface(only_curves)
                if sheet_mesh is not None:
                    other_meshes["Plank_Sheet"] = sheet_mesh
            else:
                for s_idx, s_curves in sorted(plank_sheet_curves.items()):
                    sheet_mesh = Wing3DExporter.generate_lofted_surface(s_curves)
                    if sheet_mesh is not None:
                        other_meshes[f"Plank_Sheet_{s_idx}"] = sheet_mesh
        if self.p['export_te']: other_meshes["TE_Skin"] = Wing3DExporter.generate_lofted_surface(te_curves)
        if self.p['export_film']: other_meshes["Film_Skin"] = Wing3DExporter.generate_lofted_surface(film_curves)
        if self.p['export_stringers']:
            str_mesh_idx = 0
            for sid in stringer_order:
                for seg_curves in stringer_segments.get(sid, []):
                    if len(seg_curves) >= 2:
                        other_meshes[f"Stringer_{str_mesh_idx}"] = Wing3DExporter.generate_lofted_surface(seg_curves)
                        str_mesh_idx += 1
            str_cap_mesh_idx = 0
            for sid in stringer_cap_order:
                for seg_curves in stringer_cap_segments.get(sid, []):
                    if len(seg_curves) >= 2:
                        other_meshes[f"Stringer_Cap_{str_cap_mesh_idx}"] = Wing3DExporter.generate_lofted_surface(seg_curves)
                        str_cap_mesh_idx += 1
        if self.p['export_te_caps']:
            for i, c_curves in enumerate(te_cap_curves):
                if len(c_curves) >= 2: other_meshes[f"TE_Cap_{i}"] = Wing3DExporter.generate_lofted_surface(c_curves)

        if progress_callback:
            progress_callback(total_ribs + 4, total_steps, "コネクタ・ブレース生成中...")
        if self.p['export_connectors']: self._generate_connector_meshes(other_meshes, main_spar_centers, rear_spar_centers)
        if self.p['export_diag_spars']: self._generate_diag_spar_meshes(other_meshes, main_spar_centers, rear_spar_centers)
        if self.p['export_xbrace_wires']: self._generate_xbrace_meshes(other_meshes, rear_spar_centers)
        if self.p.get('export_joint_sleeves', True): self._generate_joint_sleeves(other_meshes)
        # 斜めコネクタ：リアスパ打ち切り点から主桶接続点への一本パイプ（リブ位置で分割されない赤レイヤー）
        if self.p.get('rear_spar_cutoff_act', False) and self.p['export_rear_spar']:
            self._generate_diag_connector_mesh(other_meshes, rear_spar_centers)

        # 4. 色情報を定義
        def get_mat_props(mat_key, default_rgba=[200, 200, 200, 255], default_mat_name=None):
            mat_name = self.p.get(mat_key) or default_mat_name or ''
            rgba = AVAILABLE_MATERIALS.get(mat_name, default_rgba)
            pbr = MATERIAL_PBR_PROPERTIES.get(mat_name, (0.1, 0.5)) # default metallic, roughness
            return (rgba, pbr[0], pbr[1])

        part_colors = {
            'Ribs': get_mat_props('mat_ribs'),
            'Main_Spar': get_mat_props('mat_main_spar', [30,30,30,255]),
            'Front_Spar': get_mat_props('mat_front_spar', [30,30,30,255]),
            'Front_Spar_2': get_mat_props('mat_front_spar', [30,30,30,255]),
            'Rear_Spar': get_mat_props('mat_rear_spar', [30,30,30,255]),
            'Diag_Connector': get_mat_props('mat_rear_spar', [30,30,30,255]),  # リアスパと同素材
            'Plank_Skin': get_mat_props('mat_plank'),
            'Plank_Sheet': get_mat_props('mat_plank_sheet', [240, 240, 240, 255], 'Ethylene Sheet (White)'),
            'TE_Skin': get_mat_props('mat_te'),
            'Connector': get_mat_props('mat_connectors', [30,30,30,255]),
            'Stringer_Cap': get_mat_props('mat_te_caps', [30, 30, 30, 255]),
            'Stringer': get_mat_props('mat_stringers'),
            'XBraceWire': get_mat_props('mat_xbrace_wires'),
            'Diag_Spar': get_mat_props('mat_diag_spars', [30,30,30,255]),
            'CarbonRibs': get_mat_props('mat_carbon_ribs', [30,30,30,255]),
            'CarbonRibs_Inner': get_mat_props('mat_carbon_ribs', [30,30,30,255]),
            'CarbonRibs_Outer': get_mat_props('mat_carbon_ribs', [30,30,30,255]),
            'CarbonRibs_RootSide': get_mat_props('mat_carbon_ribs', [30,30,30,255]),
            'CarbonRibs_TipSide': get_mat_props('mat_carbon_ribs', [30,30,30,255]),
            'TE_Cap': get_mat_props('mat_te_caps', [30,30,30,255]),
            'Rib_Cap': get_mat_props('mat_rib_caps', [30,30,30,255]),
            'TE_Balsa': get_mat_props('mat_te_balsa', [205, 170, 125, 255]),
            'Spar_Balsa': get_mat_props('mat_spar_balsa', [205, 170, 125, 255]),
            'JointSleeve_Cap': get_mat_props('mat_js_cap', [30, 30, 30, 255]),
            'JointSleeve_Foam': get_mat_props('mat_js_foam', [100, 100, 255, 255]),
            'JointSleeve_Skin': get_mat_props('mat_js_skin', [30, 30, 30, 255]),
            'Film_Skin': get_mat_props('mat_film', [250, 250, 255, 80])
        }

        # 外部 DXF パーツ (リブと平行配置)
        if self.p.get('export_custom_parts', True):
            self._generate_custom_dxf_parts_meshes(other_meshes, part_colors)

        te_span_mm = self.p.get('wing_span', 0.0)
        self._last_truss_stats = {
            'rib_truss_reduction_pcts': rib_truss_reduction_pcts,
            'rib_truss_avg_reduction_pct': float(np.mean(rib_truss_reduction_pcts)) if rib_truss_reduction_pcts else 0.0,
            'rib_truss_area_cm2': sum_truss_area_mm2 / 100.0,
            'rib_before_truss_area_cm2': sum_before_truss_area_mm2 / 100.0,
        }
        return scene_rib_data, other_meshes, part_colors, rib_orig_pts_list, te_span_mm

    def _generate_custom_dxf_parts_meshes(self, other_meshes, part_colors):
        """外部 DXF 図面をリブと平行な平面に押し出し配置して other_meshes / part_colors へ追加する。"""
        parts = self.p.get('custom_dxf_parts', [])
        if not parts:
            return
        try:
            import os
            import trimesh
            from shapely.geometry import Polygon
            from core.materials import AVAILABLE_MATERIALS, MATERIAL_PBR_PROPERTIES
        except ImportError:
            return
        wing_type = self.p.get('wing_type', 'Right')
        for idx, cp in enumerate(parts):
            if not isinstance(cp, dict) or not cp.get('active', True):
                continue
            dxf_path = str(cp.get('dxf_path', '')).strip()
            if not dxf_path or not os.path.exists(dxf_path):
                continue
            thick = float(cp.get('thickness', 3.0) or 0.0)
            if thick <= 0:
                continue
            polys_data = self.engine.load_dxf_polygons(dxf_path)
            if not polys_data:
                continue
            ox = float(cp.get('x', 0.0) or 0.0)
            oy = float(cp.get('y', 0.0) or 0.0)
            rot_deg = float(cp.get('rotation', 0.0) or 0.0)
            span_y = float(cp.get('span_y', 0.0) or 0.0)
            align_mode = str(cp.get('extrude_align', '中心に合わせる') or '中心に合わせる')
            y_start, y_end = self.engine.get_custom_part_extrude_range(span_y, thick, align_mode, wing_type)
            actual_t = max(y_end - y_start, 0.01)

            r_th = np.radians(rot_deg)
            cos_r, sin_r = float(np.cos(r_th)), float(np.sin(r_th))
            base_aoa = float(self.p.get('base_aoa', 0.0) or 0.0)
            s_th = np.radians(-base_aoa)
            cos_s, sin_s = float(np.cos(s_th)), float(np.sin(s_th))

            def _rot_pt(px, py):
                fpx, fpy = float(px), float(py)
                rx = fpx * cos_r - fpy * sin_r
                ry = fpx * sin_r + fpy * cos_r
                tx, ty = rx + ox, ry + oy
                return (tx * cos_s - ty * sin_s, tx * sin_s + ty * cos_s)

            part_meshes = []
            for pd in polys_data:
                ext = pd.get('exterior')
                if ext is None or len(ext) < 3:
                    continue
                ext_s = [_rot_pt(pt[0], pt[1]) for pt in ext]
                holes_s = [
                    [_rot_pt(pt[0], pt[1]) for pt in h]
                    for h in pd.get('holes', []) if h is not None and len(h) >= 3
                ]
                try:
                    poly = Polygon(ext_s, holes=holes_s).buffer(0)
                    if poly.is_empty:
                        continue
                    geoms = list(poly.geoms) if poly.geom_type == 'MultiPolygon' else [poly]
                    for g in geoms:
                        if g.geom_type == 'Polygon' and g.area > 0.05:
                            m = trimesh.creation.extrude_polygon(g, height=actual_t)
                            v = m.vertices.copy()
                            m.vertices = np.column_stack([v[:, 0], v[:, 2] + y_start, v[:, 1]])
                            m.invert()  # Y/Z軸入れ替えによる鏡映反転（面の裏返り）を補正
                            part_meshes.append(m)
                except Exception:
                    continue

            if not part_meshes:
                continue
            combined = trimesh.util.concatenate(part_meshes) if len(part_meshes) > 1 else part_meshes[0]
            raw_name = str(cp.get('name', f'Part_{idx + 1}')).strip()
            safe_name = ''.join(ch if (ch.isalnum() or ch in ('_', '-')) else '_' for ch in raw_name) or f'Part_{idx + 1}'
            mesh_key = f"CustomPart_{idx + 1}_{safe_name}"
            other_meshes[mesh_key] = combined

            mat_name = str(cp.get('material', 'Carbon (Gloss)'))
            rgba = AVAILABLE_MATERIALS.get(mat_name, [200, 200, 200, 255])
            pbr = MATERIAL_PBR_PROPERTIES.get(mat_name, (0.1, 0.5))
            part_colors[mesh_key] = (rgba, pbr[0], pbr[1])

    def build_geometry(self, progress_callback=None):
        """
        3Dジオメトリを構築し、メモリ上の辞書形式で返す。
        ファイルへの書き出しは行わない。3Dエクスポートと100%同一の正確な幾何形状を生成する。

        Returns
        -------
        scene_geoms : dict {name: trimesh.Trimesh}
        analytics   : dict {
            'rib_perimeters_mm': List[float],  各リブ翻型周長 [mm]
            'te_span_mm': float,               翼スパン長 [mm]
            'main_spar_span_mm': float,        主桦スパン長 [mm]
        }
        """
        scene_rib_data, other_meshes, part_colors, rib_orig_pts_list, te_span_mm = self._collect_geometry_data(progress_callback=progress_callback)
        is_left = self.p['wing_type'] == "Left"
        rib_data_to_export = [d for d in scene_rib_data if d[-1] != 'Ribs' or self.p.get('export_ribs', True)]

        total_steps = len(self.p.get('y_positions', [])) + 5
        if progress_callback:
            progress_callback(total_steps, total_steps, "3Dシーン合成中...")

        scene_geoms = Wing3DExporter.build_scene_geoms(
            rib_data_to_export, other_meshes, is_left_wing=is_left, part_colors=part_colors,
            params=self.p
        )

        # リブ周長を計算（オフセットなし翻型輪郭）
        rib_perimeters_mm = []
        for pts in rib_orig_pts_list:
            diffs = np.diff(pts, axis=0)
            perim = float(np.sum(np.linalg.norm(diffs, axis=1)))
            perim += float(np.linalg.norm(pts[-1] - pts[0]))  # 閉じる
            rib_perimeters_mm.append(perim)

        # 主桦スパン長
        main_spar_mesh = scene_geoms.get('Main_Spar')
        if main_spar_mesh is not None and hasattr(main_spar_mesh, 'bounds'):
            b = main_spar_mesh.bounds
            ms_span_mm = float(b[1][1] - b[0][1])
        else:
            ms_span_mm = self.p.get('wing_span', 0.0) + self.p.get('joint_length', 0.0)

        analytics = {
            'rib_perimeters_mm': rib_perimeters_mm,
            'te_span_mm': te_span_mm,
            'main_spar_span_mm': ms_span_mm,
            **getattr(self, '_last_truss_stats', {}),
        }
        return scene_geoms, analytics

    def build_and_export(self, filepath, progress_callback=None):
        import os
        ext = os.path.splitext(filepath)[1].lower()
        scene_rib_data, other_meshes, part_colors, _rib_orig, _te_span = self._collect_geometry_data(progress_callback=progress_callback)
        is_left = self.p['wing_type'] == "Left"
        rib_data_to_export = [d for d in scene_rib_data if d[-1] != 'Ribs' or self.p.get('export_ribs', True)]
        total_steps = len(self.p.get('y_positions', [])) + 5
        if ext in ('.step', '.stp', '.iges', '.igs', '.brep'):
            if progress_callback:
                progress_callback(total_steps, total_steps, f"CAD ソリッド ({ext.upper()}) 書き出し中...")
            self._export_step_brep(filepath, rib_data_to_export, is_left_wing=is_left)
            return
        if progress_callback:
            progress_callback(total_steps, total_steps, f"3Dシーン ({ext.upper()}) 保存中...")
        Wing3DExporter.export_3d_scene(filepath, rib_data_to_export, other_meshes, is_left_wing=is_left, part_colors=part_colors, params=self.p)

    def _export_step_brep(self, filepath, rib_data_to_export, is_left_wing=False):
        """
        gmsh (OpenCASCADE) を用いて、FreeCAD / Fusion 360 等の 3D CAD で直接編集可能な
        B-Rep ソリッド STEP (.step / .stp) / IGES (.igs) / BREP ファイルを書き出す。
        対象: リブ・カーボンリブ・後縁バルサ・桁穴バルサ・リブキャップ・外部DXFパーツ・主桁・前桁・後桁 (単位: mm)。
        """
        import os
        import glob
        import importlib.util
        from shapely.geometry import Polygon

        gmsh = None
        try:
            import gmsh as _gmsh
            gmsh = _gmsh
        except ImportError:
            for p_gmsh in glob.glob(os.path.expanduser("~/.local/lib/python*/site-packages/gmsh.py")):
                try:
                    spec = importlib.util.spec_from_file_location("gmsh", p_gmsh)
                    _gmsh = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(_gmsh)
                    gmsh = _gmsh
                    break
                except Exception:
                    continue
        if gmsh is None:
            raise RuntimeError(
                "STEP / IGES 出力には gmsh (OpenCASCADE) が必要です。\n"
                "pip install gmsh を実行するか、3MF / STL / OBJ 形式をご利用ください。"
            )

        was_init = gmsh.isInitialized()
        if not was_init:
            gmsh.initialize()
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add("WingGenerator_STEP")
            occ = gmsh.model.occ

            def _add_loop_on_y(pts_2d, y_val, simplify_tol=0.2):
                poly = Polygon(pts_2d).buffer(0).simplify(simplify_tol, preserve_topology=True)
                if poly.is_empty or poly.geom_type != 'Polygon':
                    return None
                coords = list(poly.exterior.coords)[:-1]
                if len(coords) < 3:
                    return None
                p_tags = [occ.addPoint(float(x), float(y_val), float(z)) for x, z in coords]
                l_tags = [occ.addLine(p_tags[i], p_tags[(i + 1) % len(p_tags)]) for i in range(len(p_tags))]
                return occ.addCurveLoop(l_tags)

            def _extrude_planar(ext_pts, hole_pts_list, y_start, thick, simplify_tol=0.2):
                if thick <= 1e-4 or ext_pts is None or len(ext_pts) < 3:
                    return
                ext_loop = _add_loop_on_y(ext_pts, y_start, simplify_tol=simplify_tol)
                if ext_loop is None:
                    return
                hole_loops = []
                for h in (hole_pts_list or []):
                    if h is not None and len(h) >= 3:
                        hl = _add_loop_on_y(h, y_start, simplify_tol=max(0.12, simplify_tol * 0.75))
                        if hl is not None:
                            hole_loops.append(hl)
                try:
                    surf = occ.addPlaneSurface([ext_loop] + hole_loops)
                    occ.extrude([(2, surf)], 0.0, float(thick), 0.0)
                except Exception:
                    pass

            # 1. リブ・カーボンリブ・後縁バルサ・桁穴バルサ・リブキャップ
            for y_s, thick, ext, holes, kind in rib_data_to_export:
                if str(kind).endswith('_Cutter'):
                    continue
                _extrude_planar(ext, holes, float(y_s), float(thick), simplify_tol=0.2)

            # 2. 外部 DXF パーツ
            wing_type = self.p.get('wing_type', 'Right')
            base_aoa = float(self.p.get('base_aoa', 0.0) or 0.0)
            s_th = np.radians(-base_aoa)
            cos_s, sin_s = float(np.cos(s_th)), float(np.sin(s_th))

            if self.p.get('export_custom_parts', True):
                for cp in self.p.get('custom_dxf_parts', []):
                    if not isinstance(cp, dict) or not cp.get('active', True):
                        continue
                    dxf_path = str(cp.get('dxf_path', '')).strip()
                    if not dxf_path or not os.path.exists(dxf_path):
                        continue
                    thick = float(cp.get('thickness', 3.0) or 0.0)
                    if thick <= 0:
                        continue
                    polys_data = self.engine.load_dxf_polygons(dxf_path)
                    ox = float(cp.get('x', 0.0) or 0.0)
                    oy = float(cp.get('y', 0.0) or 0.0)
                    r_th = np.radians(float(cp.get('rotation', 0.0) or 0.0))
                    cos_r, sin_r = float(np.cos(r_th)), float(np.sin(r_th))
                    span_y = float(cp.get('span_y', 0.0) or 0.0)
                    ys, ye = self.engine.get_custom_part_extrude_range(
                        span_y, thick, cp.get('extrude_align', '中心に合わせる'), wing_type
                    )

                    def _rot_pt(px, py):
                        fpx, fpy = float(px), float(py)
                        rx = fpx * cos_r - fpy * sin_r
                        ry = fpx * sin_r + fpy * cos_r
                        tx, ty = rx + ox, ry + oy
                        return (tx * cos_s - ty * sin_s, tx * sin_s + ty * cos_s)

                    for pd in polys_data:
                        ext = pd.get('exterior')
                        if ext is None or len(ext) < 3:
                            continue
                        ext_r = [_rot_pt(pt[0], pt[1]) for pt in ext]
                        holes_r = [[_rot_pt(pt[0], pt[1]) for pt in h] for h in pd.get('holes', []) if h is not None and len(h) >= 3]
                        _extrude_planar(ext_r, holes_r, ys, ye - ys, simplify_tol=0.15)

            # 3. 主桁・前桁・後桁 (解析的円筒 / テーパー円錐台パイプ)
            y_positions = self.p.get('y_positions', [])
            is_center = wing_type in ('Center', '中央', 'center', 'Center (中央)')
            if len(y_positions) >= 2:
                joint_len = float(self.p.get('joint_length', 0.0) or 0.0)
                y0_ms = float(y_positions[0]) if is_center else -joint_len
                y1_ms = float(y_positions[-1])

                def _add_pipe_occ(p_start, p_end, r_out_0, r_out_1, r_in_0, r_in_1):
                    dv = np.array(p_end, dtype=float) - np.array(p_start, dtype=float)
                    if np.linalg.norm(dv) < 1e-3 or r_out_0 <= 0 or r_out_1 <= 0:
                        return
                    try:
                        if abs(r_out_0 - r_out_1) < 1e-4:
                            outer_tag = occ.addCylinder(p_start[0], p_start[1], p_start[2], dv[0], dv[1], dv[2], r_out_0)
                        else:
                            outer_tag = occ.addCone(p_start[0], p_start[1], p_start[2], dv[0], dv[1], dv[2], r_out_0, r_out_1)
                        if r_in_0 > 0.1 and r_in_1 > 0.1 and r_in_0 < r_out_0 - 0.05 and r_in_1 < r_out_1 - 0.05:
                            if abs(r_in_0 - r_in_1) < 1e-4:
                                inner_tag = occ.addCylinder(p_start[0], p_start[1], p_start[2], dv[0], dv[1], dv[2], r_in_0)
                            else:
                                inner_tag = occ.addCone(p_start[0], p_start[1], p_start[2], dv[0], dv[1], dv[2], r_in_0, r_in_1)
                            occ.cut([(3, outer_tag)], [(3, inner_tag)])
                    except Exception:
                        pass

                if self.p.get('export_main_spar', True):
                    dh0, _ = self.engine.get_main_spar_dia_at_y(self.p, y0_ms)
                    dh1, _ = self.engine.get_main_spar_dia_at_y(self.p, y1_ms)
                    r_in = float(self.p.get('main_spar_inner_dia', 0.0) or 0.0) / 2.0
                    if is_center and y0_ms < 0 < y1_ms:
                        dh_c, _ = self.engine.get_main_spar_dia_at_y(self.p, 0.0)
                        _add_pipe_occ((0.0, y0_ms, 0.0), (0.0, 0.0, 0.0), dh0 / 2.0, dh_c / 2.0, r_in, r_in)
                        _add_pipe_occ((0.0, 0.0, 0.0), (0.0, y1_ms, 0.0), dh_c / 2.0, dh1 / 2.0, r_in, r_in)
                    else:
                        _add_pipe_occ((0.0, y0_ms, 0.0), (0.0, y1_ms, 0.0), dh0 / 2.0, dh1 / 2.0, r_in, r_in)

                def _rot_spar(dx, dy):
                    return (dx * cos_s - dy * sin_s, dx * sin_s + dy * cos_s)

                f_dia = float(self.p.get('front_spar_dia', -1.0) or -1.0)
                if self.p.get('export_front_spar', True) and f_dia > 0:
                    fdx = float(self.p.get('front_spar_dx', 0.0) or 0.0)
                    fdy = float(self.p.get('front_spar_dy', 0.0) or 0.0)
                    fx, fz = _rot_spar(fdx, fdy)
                    f_in = float(self.p.get('front_spar_inner_dia', 0.0) or 0.0) / 2.0
                    _add_pipe_occ((fx, float(y_positions[0]), fz), (fx, float(y_positions[-1]), fz), f_dia / 2.0, f_dia / 2.0, f_in, f_in)
                f2_dia = float(self.p.get('front_spar2_dia', -1.0) or -1.0)
                if self.p.get('export_front_spar', True) and f2_dia > 0:
                    f2dx = float(self.p.get('front_spar2_dx', 0.0) or 0.0)
                    f2dy = float(self.p.get('front_spar2_dy', 0.0) or 0.0)
                    f2x, f2z = _rot_spar(f2dx, f2dy)
                    f2_in = float(self.p.get('front_spar2_inner_dia', 0.0) or 0.0) / 2.0
                    _add_pipe_occ((f2x, float(y_positions[0]), f2z), (f2x, float(y_positions[-1]), f2z), f2_dia / 2.0, f2_dia / 2.0, f2_in, f2_in)

                r_dia = float(self.p.get('rear_spar_dia', -1.0) or -1.0)
                if self.p.get('export_rear_spar', True) and r_dia > 0:
                    rdx0 = float(self.p.get('rear_spar_dx_root', self.p.get('rear_spar_dx', 0.0)) or 0.0)
                    rdy0 = float(self.p.get('rear_spar_dy_root', self.p.get('rear_spar_dy', 0.0)) or 0.0)
                    rdx1 = float(self.p.get('rear_spar_dx_tip', self.p.get('rear_spar_dx', 0.0)) or 0.0)
                    rdy1 = float(self.p.get('rear_spar_dy_tip', self.p.get('rear_spar_dy', 0.0)) or 0.0)
                    rx0, rz0 = _rot_spar(rdx0, rdy0)
                    rx1, rz1 = _rot_spar(rdx1, rdy1)
                    r_in = float(self.p.get('rear_spar_inner_dia', 0.0) or 0.0) / 2.0
                    if is_center:
                        _add_pipe_occ((rx1, float(y_positions[0]), rz1), (rx0, 0.0, rz0), r_dia / 2.0, r_dia / 2.0, r_in, r_in)
                        _add_pipe_occ((rx0, 0.0, rz0), (rx1, float(y_positions[-1]), rz1), r_dia / 2.0, r_dia / 2.0, r_in, r_in)
                    else:
                        _add_pipe_occ((rx0, float(y_positions[0]), rz0), (rx1, float(y_positions[-1]), rz1), r_dia / 2.0, r_dia / 2.0, r_in, r_in)

            if is_left_wing:
                all_vols = occ.getEntities(3)
                if all_vols:
                    occ.mirror(all_vols, 0.0, 1.0, 0.0, 0.0)

            occ.synchronize()
            gmsh.write(filepath)
        finally:
            try:
                gmsh.model.remove()
            except Exception:
                pass
            if not was_init:
                gmsh.finalize()

    def _generate_rib_at_y(self, y_local, rib_index, thickness, is_carbon=False, te_cut_override=None, extrude_range_override=None):
        res = self.engine.generate_rib_at_y(
            self.p, y_local, rib_index, thickness, is_carbon, te_cut_override,
            extrude_range_override=extrude_range_override,
        )
        wing_type = self.p.get('wing_type', 'Right')
        total_ribs = len(self.p['y_positions'])
        align_mode = self.p.get('rib_extrude_align', '中心に合わせる')

        if extrude_range_override is not None:
            y_global_start, y_global_end = float(extrude_range_override[0]), float(extrude_range_override[1])
        else:
            # 根リブ基準: y_s, y_e がそのまま根リブからの区間
            y_global_start, y_global_end = self.engine.get_rib_extrude_range(y_local, rib_index, total_ribs, thickness, align_mode, wing_type)

        y_ext = (y_global_start + y_global_end) / 2.0

        return res, res.c_m, y_ext, y_global_start, (y_global_end - y_global_start)

    def _generate_carbon_ribs_data(self, scene_rib_data):
        c_thick = self.p['cr_thick']
        wing_type = self.p.get('wing_type', 'Right')
        total_ribs = len(self.p['y_positions'])
        align_mode = self.p.get('rib_extrude_align', '中心に合わせる')

        for cconf in self.p['carbon_rib_configs']:
            if not cconf['act']: continue
            idx = cconf['idx']
            if idx >= total_ribs: continue
            y_local = self.p['y_positions'][idx]
            t_end_rib = self.engine.get_rib_thickness_at_index(self.p, idx, total_ribs, y_local)
            pos = cconf.get('pos', 'inner')

            y_3d, y_3d_end = self.engine.get_carbon_rib_extrude_range(
                y_local, idx, total_ribs, t_end_rib, c_thick, align_mode, wing_type,
                loc=cconf.get('loc', 'root'), pos=pos,
            )

            te_cut_override = self.p['te_cut'] if cconf['te'] else 0.0
            res, c_m, _, _, _ = self._generate_rib_at_y(
                y_local, idx, c_thick, is_carbon=True, te_cut_override=te_cut_override,
                extrude_range_override=(y_3d, y_3d_end),
            )
            
            rel_outline = self._to_rel(res[0], c_m)
            hole_f2 = getattr(res, 'hole_f2', None)
            base_holes = [res[2], res[4], res[6], res[16], res[18]] + ([hole_f2] if hole_f2 is not None and len(hole_f2) > 0 else [])
            rel_holes = [self._to_rel(h, c_m) for h in base_holes + res[7] + res[8] + res[19] if len(h) > 0]
            pos_l = str(pos or 'rootside').lower()
            if pos_l == 'rootside':
                cr_mat_key = 'CarbonRibs_RootSide'
            elif pos_l == 'tipside':
                cr_mat_key = 'CarbonRibs_TipSide'
            else:
                cr_mat_key = 'CarbonRibs_Inner' if pos_l == 'inner' else 'CarbonRibs_Outer'
            scene_rib_data.append((y_3d, c_thick, rel_outline, rel_holes, cr_mat_key))

    def _get_rear_cutoff_segment(self, rear_spar_centers):
        """
        リアスパ打ち切りが有効な場合、斜めリアスパ（Diag_Connector）の
        始点 p_cutoff と終点 p_conn（主桁接続点）を返す。無効なら (None, None)。
        rear_spar_centers が空（例: 打ち切り開始 Y=0 で翼根から斜め開始）でも
        core/engine.py と同じ式で p_cutoff を正確に算出する。
        """
        if not self.p.get('rear_spar_cutoff_act', False):
            return None, None
        try:
            y_start_cutoff = float(self.p.get('rear_spar_cutoff_start', 500.0))
        except (ValueError, TypeError):
            y_start_cutoff = 500.0
        try:
            y_conn = float(self.p.get('rear_spar_main_conn', 800.0))
        except (ValueError, TypeError):
            y_conn = 800.0
        if y_start_cutoff >= y_conn or self.p.get('rear_spar_dia', 0.0) <= 0:
            return None, None

        if len(rear_spar_centers) > 0:
            p_cutoff = np.array(rear_spar_centers[-1], dtype=float)
        else:
            rear_dx_root = self.p.get('rear_spar_dx_root')
            if rear_dx_root is None: rear_dx_root = self.p.get('rear_spar_dx', 0.0)
            rear_dx_tip = self.p.get('rear_spar_dx_tip')
            if rear_dx_tip is None: rear_dx_tip = self.p.get('rear_spar_dx', 0.0)
            rear_dy_root = self.p.get('rear_spar_dy_root')
            if rear_dy_root is None: rear_dy_root = self.p.get('rear_spar_dy', 0.0)
            rear_dy_tip = self.p.get('rear_spar_dy_tip')
            if rear_dy_tip is None: rear_dy_tip = self.p.get('rear_spar_dy', 0.0)
            try:
                rdx_r, rdx_t = float(rear_dx_root), float(rear_dx_tip)
                rdy_r, rdy_t = float(rear_dy_root), float(rear_dy_tip)
            except (ValueError, TypeError):
                return None, None

            y_positions = self.p.get('y_positions', [])
            cutoff_y_locals = [y for y in y_positions if y <= y_start_cutoff]
            y_start_actual = float(cutoff_y_locals[-1]) if cutoff_y_locals else float(y_start_cutoff)
            _, _, _, last_blend, _, _ = self.engine.get_local_params(self.p, max(0.0, y_start_actual))
            rdx_s = rdx_r * (1.0 - last_blend) + rdx_t * last_blend
            rdy_s = rdy_r * (1.0 - last_blend) + rdy_t * last_blend
            base_aoa_s = float(self.p.get('base_aoa', 0.0) or 0.0)
            s_theta_s = np.radians(-base_aoa_s)
            R_spar_s = np.array([[np.cos(s_theta_s), -np.sin(s_theta_s)], [np.sin(s_theta_s), np.cos(s_theta_s)]])
            delta_s = np.array([rdx_s, rdy_s]).dot(R_spar_s.T)
            p_cutoff = np.array([float(delta_s[0]), y_start_actual, float(delta_s[1])], dtype=float)

        dh_conn, _ = self.engine.get_main_spar_dia_at_y(self.p, y_conn)
        r_main_conn = dh_conn / 2.0
        norm_xz = float(np.hypot(p_cutoff[0], p_cutoff[2]))
        x_cn = (p_cutoff[0] / norm_xz * r_main_conn) if norm_xz > 1e-6 else r_main_conn
        z_cn = (p_cutoff[2] / norm_xz * r_main_conn) if norm_xz > 1e-6 else 0.0
        p_conn = np.array([x_cn, y_conn, z_cn], dtype=float)
        return p_cutoff, p_conn

    def _build_effective_rear_path(self, rear_spar_centers):
        """直線リアスパ＋打ち切り斜めリアスパを繋いだ有効リアスパ中心線点列を返す。"""
        path = [np.array(pt, dtype=float) for pt in rear_spar_centers]
        p_cutoff, p_conn = self._get_rear_cutoff_segment(rear_spar_centers)
        if p_cutoff is not None and p_conn is not None:
            if not path or np.linalg.norm(path[-1] - p_cutoff) > 1e-4:
                path.append(p_cutoff)
            if np.linalg.norm(path[-1] - p_conn) > 1e-4:
                path.append(p_conn)
        return path

    def _generate_connector_meshes(self, meshes, main_spar_centers, rear_spar_centers):
        eff_rear = self._build_effective_rear_path(rear_spar_centers)
        eff_conns = self.engine.get_effective_connectors(self.p)
        if self.p['rear_spar_dia'] <= 0 or not eff_conns or len(eff_rear) < 2: return
        
        def get_rear_pt(y_val):
            for i in range(len(eff_rear)-1):
                pA = eff_rear[i]
                pB = eff_rear[i+1]
                if pA[1] <= y_val <= pB[1]:
                    t = (y_val - pA[1]) / (pB[1] - pA[1]) if pB[1] != pA[1] else 0
                    return pA + t * (pB - pA)
            if y_val < eff_rear[0][1]: return eff_rear[0].copy()
            return eff_rear[-1].copy()

        r_conn = self.p['rear_spar_dia'] / 2.0

        # Construct solid representation of main and rear spars for boolean difference
        main_radii = [self.engine.get_main_spar_dia_at_y(self.p, pt[1])[0] / 2.0 for pt in main_spar_centers]
        solid_main = Wing3DExporter.generate_swept_mesh(main_spar_centers, main_radii)
        solid_rear = Wing3DExporter.generate_swept_mesh([pt.tolist() for pt in eff_rear], r_conn)
        sub_meshes = [m for m in [solid_main, solid_rear] if m is not None]

        for i, (y_c, conn_type, is_neg_side) in enumerate(eff_conns):
            if str(conn_type).startswith("V"):
                offset = r_conn
                # root-up (or legacy In-up / Out-down): inner (root side) connects to upper spar surface
                # root-down (or legacy In-down / Out-up): inner (root side) connects to lower spar surface
                s_lower = str(conn_type).lower()
                if "root-down" in s_lower or "in-down" in s_lower or "out-up" in s_lower:
                    inner_goes_up = False
                else:
                    inner_goes_up = True
                
                if is_neg_side:
                    y_inner = y_c + offset
                    y_outer = y_c - offset
                else:
                    y_inner = y_c - offset
                    y_outer = y_c + offset
                
                y_up = y_inner if inner_goes_up else y_outer
                y_down = y_outer if inner_goes_up else y_inner
                
                # --- Upper Pipe ---
                dh_up, dv_up = self.engine.get_main_spar_dia_at_y(self.p, y_up)
                p_rear_center_up = get_rear_pt(y_up)
                p_end_upper = np.array([0.0, y_up, dv_up / 2.0 - r_conn])
                
                # --- Lower Pipe ---
                dh_down, dv_down = self.engine.get_main_spar_dia_at_y(self.p, y_down)
                p_rear_center_down = get_rear_pt(y_down)
                p_end_lower = np.array([0.0, y_down, -dv_down / 2.0 + r_conn])
                
                inner = self.p.get('rear_spar_inner_dia', r_conn*2 - 2.0) / 2.0
                # リアスパー中心軸から主桁内部までパイプを生成し、ブーリアン差分で両スパーとの重複を除去
                conn_lower = Wing3DExporter.generate_pipe_mesh([p_rear_center_down, p_end_lower], r_conn, inner)
                conn_upper = Wing3DExporter.generate_pipe_mesh([p_rear_center_up, p_end_upper], r_conn, inner)
                
                if conn_lower and sub_meshes:
                    conn_lower = Wing3DExporter.blender_difference(conn_lower, sub_meshes)
                if conn_upper and sub_meshes:
                    conn_upper = Wing3DExporter.blender_difference(conn_upper, sub_meshes)
                    
                meshes[f"Connector_{i}_lower"] = conn_lower
                meshes[f"Connector_{i}_upper"] = conn_upper
                
            else:  # Y-Shape
                dh_c, dv_c = self.engine.get_main_spar_dia_at_y(self.p, y_c)
                p_rear_center = get_rear_pt(y_c)
                p_end_lower = np.array([0.0, y_c, -dv_c / 2.0 + r_conn])
                p_end_upper = np.array([0.0, y_c, dv_c / 2.0 - r_conn])
                
                # 1. リアスパー中心軸から主桁下面へのパイプ（主桁・リアスパーとブーリアンで交差除去）
                inner = self.p.get('rear_spar_inner_dia', r_conn*2 - 2.0) / 2.0
                conn_lower = Wing3DExporter.generate_pipe_mesh([p_rear_center, p_end_lower], r_conn, inner)
                # 2. その中間点から主桁上面へのパイプ
                p_mid = (p_rear_center + p_end_lower) / 2.0
                conn_upper = Wing3DExporter.generate_pipe_mesh([p_mid, p_end_upper], r_conn, inner)
                
                if conn_lower and sub_meshes:
                    conn_lower = Wing3DExporter.blender_difference(conn_lower, sub_meshes)
                if conn_upper and sub_meshes:
                    conn_upper = Wing3DExporter.blender_difference(conn_upper, sub_meshes)
                    
                meshes[f"Connector_{i}_lower"] = conn_lower
                meshes[f"Connector_{i}_upper"] = conn_upper

    def _generate_diag_spar_meshes(self, meshes, main_spar_centers, rear_spar_centers):
        eff_rear = self._build_effective_rear_path(rear_spar_centers)
        if len(eff_rear) < 2: return
        def get_rear_pt(y_val):
            for i in range(len(eff_rear)-1):
                pA, pB = eff_rear[i], eff_rear[i+1]
                if pA[1] <= y_val <= pB[1]:
                    t = (y_val - pA[1]) / (pB[1] - pA[1]) if pB[1] != pA[1] else 0
                    return pA + t * (pB - pA)
            if y_val < eff_rear[0][1]: return eff_rear[0].copy()
            return eff_rear[-1].copy()

        r_rear = self.p['rear_spar_dia'] / 2.0
        
        # Construct solid representation of main and rear spars for boolean difference
        main_radii = [self.engine.get_main_spar_dia_at_y(self.p, pt[1])[0] / 2.0 for pt in main_spar_centers]
        solid_main = Wing3DExporter.generate_swept_mesh(main_spar_centers, main_radii)
        solid_rear = Wing3DExporter.generate_swept_mesh([pt.tolist() for pt in eff_rear], r_rear)
        sub_meshes = [m for m in [solid_main, solid_rear] if m is not None]

        eff_diags = self.engine.get_effective_diag_spars(self.p)
        R_diag = self.p['rear_spar_dia'] / 2.0
        seen_diag_idx = set()
        for i, Y_m, Y_r in eff_diags:
            if R_diag <= 0: continue
            dh_m, _ = self.engine.get_main_spar_dia_at_y(self.p, Y_m)
            R_main_m = dh_m / 2.0
            p_m, p_r = np.array([0.0, Y_m, 0.0]), get_rear_pt(Y_r)
            vec_xz = np.array([p_r[0] - p_m[0], 0.0, p_r[2] - p_m[2]])
            dist_xz = np.linalg.norm(vec_xz)
            if dist_xz > 1e-5:
                u_xz = vec_xz / dist_xz
                # 中心線始点は主桁表面 (p_m + u_xz * R_main_m)、終点はリアスパ側 (p_r - u_xz * (r_rear - R_diag))
                p_start = p_m + u_xz * R_main_m
                p_end = p_r - u_xz * (r_rear - R_diag)
                vec_pipe = p_end - p_start
                L_pipe = float(np.linalg.norm(vec_pipe))
                if L_pipe > 1e-5:
                    u_pipe = vec_pipe / L_pipe
                    ext_main = min(R_main_m * 0.9, R_diag * 2.5)
                    p_mesh_start = p_start - u_pipe * ext_main
                    inner = self.p.get('rear_spar_inner_dia', R_diag*2 - 2.0) / 2.0
                    diag_mesh = Wing3DExporter.generate_pipe_mesh([p_mesh_start, p_end], R_diag, inner)
                    if diag_mesh and sub_meshes:
                        diag_mesh = Wing3DExporter.blender_difference(diag_mesh, sub_meshes)
                    mesh_key = f"Diag_Spar_{i}" if i not in seen_diag_idx else f"Diag_Spar_{i}_mirror"
                    seen_diag_idx.add(i)
                    meshes[mesh_key] = diag_mesh

    def _generate_xbrace_meshes(self, meshes, rear_spar_centers):
        eff_rear = self._build_effective_rear_path(rear_spar_centers)
        if not self.p['export_xbrace_wires'] or len(eff_rear) < 2: return

        def get_rear_pt(y_val):
            for i in range(len(eff_rear)-1):
                pA = eff_rear[i]
                pB = eff_rear[i+1]
                if pA[1] <= y_val <= pB[1]:
                    t = (y_val - pA[1]) / (pB[1] - pA[1]) if pB[1] != pA[1] else 0
                    return pA + t * (pB - pA)
            if y_val < eff_rear[0][1]: return eff_rear[0].copy()
            return eff_rear[-1].copy()

        r_conn = self.p['rear_spar_dia'] / 2.0
        wire_radius = self.p.get('xbrace_wire_dia', 2.0) / 2.0  # ケブラー線の太さ
        wire_idx = 0
        main_wraps = set()
        conn_wraps = set()
        eff_conns = self.engine.get_effective_connectors(self.p)
        eff_xb_zones = self.engine.get_effective_xb_zones(self.p)

        def _find_nearest_conn(y_target):
            best = None
            best_d = 3.0 * r_conn + wire_radius + 5.0
            for cy, ctype, is_neg in eff_conns:
                d = abs(float(cy) - float(y_target))
                if d <= best_d:
                    best_d = d
                    best = (float(cy), str(ctype), bool(is_neg))
            return best

        for y_s, y_e, offset in eff_xb_zones:
            p_rear_s, p_rear_e = get_rear_pt(y_s), get_rear_pt(y_e)
            y_m_s, y_m_e = p_rear_s[1] - offset, p_rear_e[1] + offset

            # 主桁巻き付けリング (楕円トーラス、局所主桁形状に密着)
            for y_val in (y_m_s, y_m_e):
                y_key = round(float(y_val), 3)
                if y_key not in main_wraps:
                    dh, dv = self.engine.get_main_spar_dia_at_y(self.p, y_val)
                    a_w = dh / 2.0 + wire_radius
                    b_w = dv / 2.0 + wire_radius
                    n_loop = 48
                    th = np.linspace(0.0, 2.0 * np.pi, n_loop, endpoint=False)
                    loop_m = np.column_stack([a_w * np.cos(th), np.full(n_loop, float(y_val)), b_w * np.sin(th)])
                    wrap_m = Wing3DExporter.generate_closed_torus_mesh(loop_m, wire_radius, sections=12)
                    if wrap_m:
                        meshes[f"XBraceWire_WrapM_{wire_idx}"] = wrap_m
                    main_wraps.add(y_key)
                    wire_idx += 1

            # リアスパ側の巻き付けリング: Vコネクタ/Yコネクタの実パイプ位置に正確に巻き付ける
            rear_attach_pts = []
            for y_end, p_r_end in ((y_s, p_rear_s), (y_e, p_rear_e)):
                nearest = _find_nearest_conn(y_end)
                if nearest is not None:
                    cy, ctype, is_neg_side = nearest
                    p_rc = get_rear_pt(cy)
                    c_key = round(cy, 3)
                    x_wrap = float(p_rc[0]) - r_conn - wire_radius * 2.5

                    if ctype.startswith("V"):
                        s_lower = ctype.lower()
                        inner_goes_up = not ("root-down" in s_lower or "in-down" in s_lower or "out-up" in s_lower)
                        y_in = (cy + r_conn) if is_neg_side else (cy - r_conn)
                        y_out = (cy - r_conn) if is_neg_side else (cy + r_conn)
                        y_up = y_in if inner_goes_up else y_out
                        y_dn = y_out if inner_goes_up else y_in

                        _, dv_up = self.engine.get_main_spar_dia_at_y(self.p, y_up)
                        _, dv_dn = self.engine.get_main_spar_dia_at_y(self.p, y_dn)
                        p_r_up = get_rear_pt(y_up)
                        p_r_dn = get_rear_pt(y_dn)
                        z_end_up = dv_up / 2.0 - r_conn
                        z_end_dn = -dv_dn / 2.0 + r_conn

                        t_up = (x_wrap - float(p_r_up[0])) / (0.0 - float(p_r_up[0])) if abs(float(p_r_up[0])) > 1e-6 else 0.0
                        t_dn = (x_wrap - float(p_r_dn[0])) / (0.0 - float(p_r_dn[0])) if abs(float(p_r_dn[0])) > 1e-6 else 0.0
                        z_up = float(p_r_up[2]) + t_up * (z_end_up - float(p_r_up[2]))
                        z_dn = float(p_r_dn[2]) + t_dn * (z_end_dn - float(p_r_dn[2]))

                        if c_key not in conn_wraps:
                            wrap_c = Wing3DExporter.generate_two_circle_wrap_torus(
                                x_wrap, (y_up, z_up), (y_dn, z_dn), r_conn + wire_radius, wire_radius
                            )
                            if wrap_c:
                                meshes[f"XBraceWire_WrapC_{wire_idx}"] = wrap_c
                            conn_wraps.add(c_key)
                            wire_idx += 1
                        z_attach = max(z_up, z_dn) + r_conn + wire_radius
                        rear_attach_pts.append(np.array([x_wrap, float(p_r_end[1]), z_attach], dtype=float))
                    else:
                        # Yコネクタ: リアスパ中心から主桁下面へ伸びる実パイプ軸に垂直なトーラスを配置
                        _, dv_c = self.engine.get_main_spar_dia_at_y(self.p, cy)
                        p_end_dn = np.array([0.0, cy, -dv_c / 2.0 + r_conn], dtype=float)
                        vec_pipe = p_rc - p_end_dn
                        n_len = float(np.linalg.norm(vec_pipe))
                        u_pipe = vec_pipe / n_len if n_len > 1e-6 else np.array([1.0, 0.0, 0.0])
                        c_wrap = p_rc - u_pipe * (r_conn + wire_radius * 2.5)
                        if c_key not in conn_wraps:
                            wrap_c = Wing3DExporter.generate_circle_torus_mesh(
                                c_wrap, u_pipe, r_conn + wire_radius, wire_radius
                            )
                            if wrap_c:
                                meshes[f"XBraceWire_WrapC_{wire_idx}"] = wrap_c
                            conn_wraps.add(c_key)
                            wire_idx += 1
                        rear_attach_pts.append(np.array([c_wrap[0], float(p_r_end[1]), c_wrap[2] + r_conn + wire_radius], dtype=float))
                else:
                    vec_e = p_r_end - np.array([0.0, p_r_end[1], 0.0])
                    n_len = float(np.linalg.norm(vec_e))
                    u_e = vec_e / n_len if n_len > 1e-6 else np.array([1.0, 0.0, 0.0])
                    c_wrap = p_r_end - u_e * (r_conn + wire_radius * 2.5)
                    c_key = round(float(p_r_end[1]), 3)
                    if c_key not in conn_wraps:
                        wrap_c = Wing3DExporter.generate_circle_torus_mesh(
                            c_wrap, u_e, r_conn + wire_radius, wire_radius
                        )
                        if wrap_c:
                            meshes[f"XBraceWire_WrapC_{wire_idx}"] = wrap_c
                        conn_wraps.add(c_key)
                        wire_idx += 1
                    rear_attach_pts.append(np.array([c_wrap[0], float(p_r_end[1]), c_wrap[2] + r_conn + wire_radius], dtype=float))

            # 翼断面上でリアスパ上面から距離が最小となる主桁表面点へ対角線に張る X ブレースワイヤー
            def _closest_on_main_spar(dh_val, dv_val, target_x, target_z):
                a_m = max(dh_val / 2.0 + wire_radius, 1e-6)
                b_m = max(dv_val / 2.0 + wire_radius, 1e-6)
                if abs(a_m - b_m) < 1e-9:
                    d_mr = math.hypot(target_x, target_z)
                    if d_mr > 1e-9:
                        return a_m * target_x / d_mr, a_m * target_z / d_mr
                    return a_m, 0.0
                th = math.atan2(target_z / b_m, target_x / a_m)
                for _ in range(16):
                    st, ct_v = math.sin(th), math.cos(th)
                    g = (b_m * b_m - a_m * a_m) * st * ct_v + a_m * target_x * st - b_m * target_z * ct_v
                    gp = (b_m * b_m - a_m * a_m) * (ct_v * ct_v - st * st) + a_m * target_x * ct_v + b_m * target_z * st
                    if abs(gp) < 1e-12:
                        break
                    step = max(-0.5, min(0.5, g / gp))
                    th -= step
                    if abs(step) < 1e-12:
                        break
                return a_m * math.cos(th), b_m * math.sin(th)

            dh_s, dv_s = self.engine.get_main_spar_dia_at_y(self.p, y_m_s)
            dh_e, dv_e = self.engine.get_main_spar_dia_at_y(self.p, y_m_e)
            p_c1 = rear_attach_pts[1]
            p_c2 = rear_attach_pts[0]
            mx1, mz1 = _closest_on_main_spar(dh_s, dv_s, float(p_c1[0]), float(p_c1[2]))
            mx2, mz2 = _closest_on_main_spar(dh_e, dv_e, float(p_c2[0]), float(p_c2[2]))
            p_m1 = np.array([mx1, y_m_s, mz1], dtype=float)
            p_m2 = np.array([mx2, y_m_e, mz2], dtype=float)

            meshes[f"XBraceWire_{wire_idx}"] = Wing3DExporter.generate_swept_mesh([p_m1, p_c1], wire_radius); wire_idx += 1
            meshes[f"XBraceWire_{wire_idx}"] = Wing3DExporter.generate_swept_mesh([p_c2, p_m2], wire_radius); wire_idx += 1

    def _generate_diag_connector_mesh(self, meshes, rear_spar_centers):
        """
        リアスパ打ち切りコネクタを一本の直線パイプとして生成する。

        打ち切り開始点の3D座標（rear_spar_centers の末端点、または翼根から斜め開始時は
        打ち切り開始 Y 位置のリアスパ座標）から、主桁上の接続点 (0, y_conn, 0) への
        パイプを1本生成する。リブ位置で分割されないため完全に直線となる。
        """
        p_cutoff, p_conn = self._get_rear_cutoff_segment(rear_spar_centers)
        if p_cutoff is None or p_conn is None:
            return

        y_conn_global = float(p_conn[1])
        r_pipe = self.p['rear_spar_dia'] / 2.0
        dh_conn, _ = self.engine.get_main_spar_dia_at_y(self.p, y_conn_global)
        R_main = dh_conn / 2.0
        inner = self.p.get('rear_spar_inner_dia', self.p['rear_spar_dia'] - 2.0) / 2.0

        # パイプの方向ベクトル（打ち切り点 → 主桁接続点）
        vec = p_conn - p_cutoff
        length = np.linalg.norm(vec)
        if length < 1e-5:
            return  # 距離が短すぎる場合はスキップ

        u = vec / length

        # 始点: 直線リアスパ本体がある場合はリアスパ管内に埋まらないようオフセット、
        # 翼根から斜め開始（直線リアスパなし）の場合は p_cutoff からそのまま開始
        p_start = (p_cutoff + u * r_pipe) if len(rear_spar_centers) >= 2 else p_cutoff

        # 終点 p_conn は主桁表面のため、メッシュ生成時のみ主桁内部へわずかに延長して Boolean 差分で密着トリム
        if np.linalg.norm(p_conn - p_start) < 1e-5:
            return
        ext_main = min(R_main * 0.9, r_pipe * 2.5)
        p_mesh_end = p_conn + u * ext_main

        diag_mesh = Wing3DExporter.generate_pipe_mesh([p_start.tolist(), p_mesh_end.tolist()], r_pipe, inner)

        # Boolean差分: 主桁・リアスパとの交差部分を除去してきれいな接合にする
        solid_main = Wing3DExporter.generate_swept_mesh(
            [[0.0, 0.0, 0.0], [0.0, y_conn_global + max(R_main * 2.0, ext_main + r_pipe * 2.0), 0.0]],
            [self.engine.get_main_spar_dia_at_y(self.p, 0.0)[0] / 2.0, R_main],
        )
        solid_rear = Wing3DExporter.generate_swept_mesh(rear_spar_centers, r_pipe) if len(rear_spar_centers) >= 2 else None
        sub_meshes = [m for m in [solid_main, solid_rear] if m is not None]

        if diag_mesh and sub_meshes:
            diag_mesh = Wing3DExporter.blender_difference(diag_mesh, sub_meshes)

        meshes['Diag_Connector'] = diag_mesh

    def _generate_joint_sleeves(self, meshes):
        joint_sleeves = self.p.get('joint_sleeves', [])
        if not joint_sleeves: return

        import trimesh
        import numpy as np

        is_center = self.p.get('wing_type') in ('Center', '中央', 'center', 'Center (中央)')
        joint_len = float(self.p.get('joint_length', 0.0) or 0.0)
        R_in = self.p['spar_hole_dia'] / 2.0

        for i, js in enumerate(joint_sleeves):
            y_start = js['start']
            y_end = js['end']
            if y_start >= y_end:
                y_start, y_end = y_end, y_start

            L = y_end - y_start
            if L <= 0: continue

            R_out = js['out_dia'] / 2.0
            t1 = js['t1']
            t2 = js['t2']

            # 根リブ基準 (Y=0 が根リブ。接合部領域は負の値 [-joint_len, 0]、翼本体側は正の値)
            y_s_actual = y_start
            y_e_actual = y_end

            dh_s, dv_s = self.engine.get_main_spar_dia_at_y(self.p, y_s_actual)
            dh_e, dv_e = self.engine.get_main_spar_dia_at_y(self.p, y_e_actual)
            r_in_s = (dh_s / 2.0, dv_s / 2.0)
            r_in_e = (dh_e / 2.0, dv_e / 2.0)
            r_in_full = [r_in_s, r_in_e]

            if R_out <= max(r_in_s[0], r_in_s[1], r_in_e[0], r_in_e[1]): continue

            # 楕円対応のパイプ生成ヘルパー (内径楕円、外径真円に対応)
            # generate_pipe_mesh は Y 軸に沿ってパイプを生成する
            def place_elliptical_pipe(r_in_tuple_or_list, r_out_tuple_or_list, height, y_center):
                if height <= 0: return None
                pts = [[0.0, y_center - height/2.0, 0.0], [0.0, y_center + height/2.0, 0.0]]
                return Wing3DExporter.generate_pipe_mesh(pts, r_out_tuple_or_list, r_in_tuple_or_list)

            js_type = js.get('type', 'Foam+Cap')
            r_out_circ = (R_out, R_out)
            y_mid = (y_s_actual + y_e_actual) / 2.0

            if js_type == 'Carbon Cylinder':
                # Type 2: Just carbon cloth, inner = Ellipse, outer = Circle
                skin_mesh = place_elliptical_pipe(r_in_full, r_out_circ, L, y_mid)
                if skin_mesh: meshes[f"JointSleeve_Skin_{i}"] = skin_mesh
            else:
                # Type 1: Foam + Caps
                r_skin_in_circ = (R_out - t2, R_out - t2)
                
                # 1. Skin (Outer cylinder) - 完全な真円チューブ
                skin_mesh = place_elliptical_pipe(r_skin_in_circ, r_out_circ, L, y_mid)
                if skin_mesh: meshes[f"JointSleeve_Skin_{i}"] = skin_mesh

                # 2. Caps (CFRP Plates) - 内側楕円、外側真円
                if t1 > 0:
                    cap_s_mid = y_s_actual + t1 / 2.0
                    dh_cs, dv_cs = self.engine.get_main_spar_dia_at_y(self.p, cap_s_mid)
                    cap_s = place_elliptical_pipe((dh_cs / 2.0, dv_cs / 2.0), r_out_circ, t1, cap_s_mid)
                    if cap_s: meshes[f"JointSleeve_CapS_{i}"] = cap_s

                    cap_e_mid = y_e_actual - t1 / 2.0
                    dh_ce, dv_ce = self.engine.get_main_spar_dia_at_y(self.p, cap_e_mid)
                    cap_e = place_elliptical_pipe((dh_ce / 2.0, dv_ce / 2.0), r_out_circ, t1, cap_e_mid)
                    if cap_e: meshes[f"JointSleeve_CapE_{i}"] = cap_e

                # 3. Foam (Core) - 内側楕円、外側真円
                foam_L = L - 2 * t1
                if foam_L > 0 and R_out - t2 > max(dh_s/2.0, dv_s/2.0, dh_e/2.0, dv_e/2.0):
                    dh_fs, dv_fs = self.engine.get_main_spar_dia_at_y(self.p, y_s_actual + t1)
                    dh_fe, dv_fe = self.engine.get_main_spar_dia_at_y(self.p, y_e_actual - t1)
                    r_in_foam = [(dh_fs / 2.0, dv_fs / 2.0), (dh_fe / 2.0, dv_fe / 2.0)]
                    foam_mesh = place_elliptical_pipe(r_in_foam, r_skin_in_circ, foam_L, y_mid)
                    if foam_mesh: meshes[f"JointSleeve_Foam_{i}"] = foam_mesh
                    if foam_mesh: meshes[f"JointSleeve_Foam_{i}"] = foam_mesh

            # 中央翼の場合、正の側のスリーブを負の側（左翼側）にも対称配置
            if is_center and y_start >= 0 and y_end > 0:
                y_center_c = -(y_start + y_end) / 2.0
                dh_cs_c, dv_cs_c = self.engine.get_main_spar_dia_at_y(self.p, -(y_start + t1 / 2.0))
                dh_ce_c, dv_ce_c = self.engine.get_main_spar_dia_at_y(self.p, -(y_end - t1 / 2.0))
                r_in_full_c = [(dh_cs_c / 2.0, dv_cs_c / 2.0), (dh_ce_c / 2.0, dv_ce_c / 2.0)]
                if js_type == 'Carbon Cylinder':
                    skin_mesh_c = place_elliptical_pipe(r_in_full_c, r_out_circ, L, y_center_c)
                    if skin_mesh_c: meshes[f"JointSleeve_Skin_{i}_L"] = skin_mesh_c
                else:
                    skin_mesh_c = place_elliptical_pipe(r_skin_in_circ, r_out_circ, L, y_center_c)
                    if skin_mesh_c: meshes[f"JointSleeve_Skin_{i}_L"] = skin_mesh_c
                    if t1 > 0:
                        cap_s_c = place_elliptical_pipe((dh_cs_c / 2.0, dv_cs_c / 2.0), r_out_circ, t1, -(y_start + t1 / 2.0))
                        if cap_s_c: meshes[f"JointSleeve_CapS_{i}_L"] = cap_s_c
                        cap_e_c = place_elliptical_pipe((dh_ce_c / 2.0, dv_ce_c / 2.0), r_out_circ, t1, -(y_end - t1 / 2.0))
                        if cap_e_c: meshes[f"JointSleeve_CapE_{i}_L"] = cap_e_c
                    if foam_L > 0 and R_out - t2 > max(dh_s/2.0, dv_s/2.0, dh_e/2.0, dv_e/2.0):
                        dh_fs_c, dv_fs_c = self.engine.get_main_spar_dia_at_y(self.p, -(y_start + t1))
                        dh_fe_c, dv_fe_c = self.engine.get_main_spar_dia_at_y(self.p, -(y_end - t1))
                        r_in_foam_c = [(dh_fs_c / 2.0, dv_fs_c / 2.0), (dh_fe_c / 2.0, dv_fe_c / 2.0)]
                        foam_mesh_c = place_elliptical_pipe(r_in_foam_c, r_skin_in_circ, foam_L, y_center_c)
                        if foam_mesh_c: meshes[f"JointSleeve_Foam_{i}_L"] = foam_mesh_c
    def _to_rel(self, pts, c_m):
        return np.array(pts) - c_m if pts is not None and len(pts) > 0 else []


class Wing3DExporter:
    @staticmethod
    def build_scene_geoms(rib_data_list, other_meshes=None, is_left_wing=False, part_colors=None, params=None):
        """
        リブデータとother_meshesからジオメトリ辞書を構築して返す。
        ファイルへの書き出しは行わない。
        """

        try:
            import trimesh
            from shapely.geometry import Polygon
        except ImportError:
            raise ImportError("trimesh and shapely are required for 3D export.")

        if other_meshes is None: other_meshes = {}
        if part_colors is None:
            part_colors = {}
        if params is None:
            params = {}
        meshes = []
        last_err = ""

        min_y = min(d[0] for d in rib_data_list) if rib_data_list else 0.0
        max_y = max(d[0] for d in rib_data_list) if rib_data_list else 0.0

        for data in rib_data_list:
            if len(data) == 4:
                y_global, thickness, ext_pts, holes = data
                mat_key = 'Ribs'
            else:
                y_global, thickness, ext_pts, holes, mat_key = data

            if len(ext_pts) < 3: continue
            try:
                poly = Polygon(ext_pts).buffer(0)
                for h in holes:
                    if len(h) >= 3:
                        hp = Polygon(h).buffer(0)
                        if poly.intersects(hp):
                            poly = poly.difference(hp).buffer(0)

                if poly.is_empty: continue
                polys_to_extrude = [poly] if getattr(poly, 'geom_type', '') == 'Polygon' else list(getattr(poly, 'geoms', []))

                for p in polys_to_extrude:
                    if p.is_empty or getattr(p, 'geom_type', '') != 'Polygon': continue
                    try:
                        p_simp = p.simplify(0.01, preserve_topology=True).buffer(0)
                        if getattr(p_simp, 'geom_type', '') != 'Polygon': p_simp = p

                        mesh = trimesh.creation.extrude_polygon(p_simp, height=thickness)
                        swap_yz = np.array([
                            [1, 0, 0, 0],
                            [0, 0, 1, 0],
                            [0, 1, 0, 0],
                            [0, 0, 0, 1]
                        ])
                        mesh.apply_transform(swap_yz)
                        mesh.apply_translation([0, y_global, 0])
                        meshes.append((mesh, mat_key))

                    except Exception as e: last_err = str(e); print("Extrude Error:", e)

                if mat_key in ['Ribs', 'CarbonRibs', 'CarbonRibs_Inner', 'CarbonRibs_Outer', 'CarbonRibs_RootSide', 'CarbonRibs_TipSide']:
                    try:
                        from shapely.geometry import box
                        # カッターは後縁材のスロット加工用。穴（トラス穴・肉抜き穴）を含めると
                        # ブーリアン演算でメッシュ破綻の原因になるため、外郭のみを使用する
                        p_outer = Polygon(ext_pts).buffer(0)
                        if getattr(p_outer, 'geom_type', '') == 'MultiPolygon':
                            p_outer = max(p_outer.geoms, key=lambda a: a.area)
                        p_outer_simp = p_outer.simplify(0.05, preserve_topology=True).buffer(0)
                        inflated_p = p_outer_simp.buffer(1.0, resolution=2).simplify(0.1, preserve_topology=True)
                        minx, miny, maxx, maxy = p_outer_simp.bounds
                        # 前縁側(minx)と後縁側(maxx)を伸ばして後縁ブロックとCoplanarになるのを防ぐ
                        bbox = box(minx - 2.0, -9999, maxx + 2.0, 9999)
                        inflated_p = inflated_p.intersection(bbox)

                        # 端のリブ（ルートまたは翼端）の場合、Y軸方向にカッターを少し（2mm）伸ばしてCoplanarを回避する
                        cutter_height = thickness
                        cutter_y = y_global
                        if abs(y_global - min_y) < 1.0:
                            cutter_height += 2.0
                            cutter_y -= 2.0
                        if abs(y_global + thickness - max_y) < 1.0 or abs(y_global - max_y) < 1.0:
                            cutter_height += 2.0

                        cutter_mesh = trimesh.creation.extrude_polygon(inflated_p, height=cutter_height)
                        swap_yz = np.array([
                            [1, 0, 0, 0],
                            [0, 0, 1, 0],
                            [0, 1, 0, 0],
                            [0, 0, 0, 1]
                        ])
                        cutter_mesh.apply_transform(swap_yz)
                        cutter_mesh.apply_translation([0, cutter_y, 0])
                        meshes.append((cutter_mesh, mat_key + "_Cutter"))
                    except Exception as e:
                        print("Cutter extrude error:", e)

            except Exception as e: last_err = str(e); print("Extrude Error:", e)

        scene_geoms = {}

        try:
            from trimesh.visual.material import PBRMaterial
        except ImportError:
            PBRMaterial = None

        def apply_color(mesh_obj, color_props):
            if isinstance(color_props, tuple) and len(color_props) == 3:
                color_rgba, metallic, roughness = color_props
            else:
                color_rgba, metallic, roughness = color_props, 0.1, 0.5

            mesh_obj.visual.face_colors = color_rgba
            if PBRMaterial:
                a_mode = 'BLEND' if color_rgba[3] < 255 else 'OPAQUE'
                mesh_obj.visual.material = PBRMaterial(baseColorFactor=color_rgba, metallicFactor=metallic, roughnessFactor=roughness, doubleSided=True, alphaMode=a_mode)

        ribs_m_list = [m for m, k in meshes if k == 'Ribs']
        if ribs_m_list:
            ribs_mesh = trimesh.util.concatenate(ribs_m_list)
            c = part_colors.get('Ribs', ([200, 200, 200, 255], 0.1, 0.5))
            apply_color(ribs_mesh, c)
            scene_geoms['Ribs'] = ribs_mesh

        carbon_m_list = []
        for cr_key in ('CarbonRibs', 'CarbonRibs_Inner', 'CarbonRibs_Outer', 'CarbonRibs_RootSide', 'CarbonRibs_TipSide'):
            cr_list = [m for m, k in meshes if k == cr_key]
            if cr_list:
                carbon_m_list.extend(cr_list)
                cr_mesh = trimesh.util.concatenate(cr_list)
                c = part_colors.get(cr_key, part_colors.get('CarbonRibs', ([30, 30, 30, 255], 0.2, 0.1)))
                apply_color(cr_mesh, c)
                scene_geoms[cr_key] = cr_mesh

        rc_m_list = [m for m, k in meshes if k == 'Rib_Cap']
        if rc_m_list:
            rc_mesh = trimesh.util.concatenate(rc_m_list)
            c = part_colors.get('Rib_Cap', ([30, 30, 30, 255], 0.2, 0.1))
            apply_color(rc_mesh, c)
            scene_geoms['Rib_Cap'] = rc_mesh

        te_balsa_m_list = [m for m, k in meshes if k == 'TE_Balsa']
        if te_balsa_m_list:
            balsa_mesh = trimesh.util.concatenate(te_balsa_m_list)
            c = part_colors.get('TE_Balsa', ([205, 170, 125, 255], 0.0, 0.8))
            apply_color(balsa_mesh, c)
            scene_geoms['TE_Balsa'] = balsa_mesh

        spar_balsa_m_list = [m for m, k in meshes if k == 'Spar_Balsa']
        if spar_balsa_m_list:
            sb_mesh = trimesh.util.concatenate(spar_balsa_m_list)
            c = part_colors.get('Spar_Balsa', ([205, 170, 125, 255], 0.0, 0.8))
            apply_color(sb_mesh, c)
            scene_geoms['Spar_Balsa'] = sb_mesh

        cutter_pairs = [(m, k) for m, k in meshes if k in ['Ribs_Cutter', 'CarbonRibs_Cutter', 'CarbonRibs_Inner_Cutter', 'CarbonRibs_Outer_Cutter', 'CarbonRibs_RootSide_Cutter', 'CarbonRibs_TipSide_Cutter']]
        if not cutter_pairs:
            cutter_pairs = [(m, 'Ribs_Cutter') for m in ribs_m_list] + [(m, 'CarbonRibs_Cutter') for m in carbon_m_list]
        for name, m in other_meshes.items():
            if m is not None:
                if name == "TE_Skin" and cutter_pairs:
                    extended_subs = []
                    balsa_thick = float(params.get('te_balsa_thick', 1.0))
                    balsa_extra = (2.0 * balsa_thick) if params.get('te_balsa_act', False) else 0.0
                    for sub, k in cutter_pairs:
                        try:
                            sub_ext = sub.copy()
                            y_min, y_max = sub_ext.bounds[:, 1]
                            y_center = (y_min + y_max) / 2.0
                            t = y_max - y_min
                            if t > 1e-5:
                                extra_w = (2.0 + balsa_extra) if k == 'Ribs_Cutter' else 2.0
                                scale = (t + extra_w) / t
                                t1 = np.eye(4)
                                t1[1, 3] = -y_center
                                s_mat = np.eye(4)
                                s_mat[1, 1] = scale # Y方向のみ拡大
                                t2 = np.eye(4)
                                t2[1, 3] = y_center
                                mat = t2 @ s_mat @ t1
                                sub_ext.apply_transform(mat)
                            extended_subs.append(sub_ext)
                        except Exception as e:
                            print("Scaling sub error:", e)
                            extended_subs.append(sub)
                    m = Wing3DExporter.blender_difference(m, extended_subs, solver='EXACT')
                c = [200, 200, 200, 255]
                for k, v in part_colors.items():
                    if name.startswith(k):
                        c = v
                        break
                apply_color(m, c)
                scene_geoms[name] = m

        if not scene_geoms:
            msg = "No valid 3D meshes could be generated."
            if last_err: msg += f"\nLast Error: {last_err}"
            raise ValueError(msg)

        # 左羼の場合は、Y軸（スパン方向）を反転させて左右対称にする
        if is_left_wing:
            mirror_mat = np.eye(4)
            mirror_mat[1, 1] = -1
            for m in scene_geoms.values():
                m.apply_transform(mirror_mat)
                m.faces = np.fliplr(m.faces)

        return scene_geoms

    @staticmethod
    def export_3d_scene(filepath, rib_data_list, other_meshes=None, is_left_wing=False, part_colors=None, params=None):
        """build_scene_geomsでジオメトリを構築したのちファイルに書き出す"""
        import trimesh
        import os
        import numpy as np
        scene_geoms = Wing3DExporter.build_scene_geoms(
            rib_data_list, other_meshes, is_left_wing=is_left_wing, part_colors=part_colors, params=params
        )
        scene = trimesh.Scene(geometry=scene_geoms)

        # GLTF/GLB formats strictly require units in meters. Since Ribgenerator uses mm,
        # we scale the scene by 0.001 to convert mm to meters before exporting to glb.
        ext = os.path.splitext(filepath)[1].lower()
        if ext in ['.glb', '.gltf']:
            scale_matrix = np.eye(4)
            scale_matrix[0, 0] = 0.001
            scale_matrix[1, 1] = 0.001
            scale_matrix[2, 2] = 0.001
            scene.apply_transform(scale_matrix)

        scene.export(filepath)

    @staticmethod
    def generate_swept_mesh(points_3d, radius, sections=16):
        if len(points_3d) < 2: return None
        try:
            import trimesh
            def _get_r(r_item):
                if isinstance(r_item, (tuple, list)):
                    return float(r_item[0])
                return float(r_item)

            is_r_list = isinstance(radius, (list, tuple)) and len(radius) == len(points_3d)
            if not is_r_list:
                r_val = _get_r(radius)
                if r_val <= 0: return None
                p1 = np.array(points_3d[0])
                p2 = np.array(points_3d[-1])
                vec = p2 - p1
                dist = np.linalg.norm(vec)
                if dist < 1e-6: return None
                mesh = trimesh.creation.cylinder(radius=r_val, height=dist, sections=sections)
                rot = trimesh.geometry.align_vectors([0, 0, 1], vec / dist)
                rot[:3, 3] = (p1 + p2) / 2.0
                mesh.apply_transform(rot)
                return mesh

            # Variable radius swept solid along points_3d
            vertices = []
            faces = []
            for i in range(len(points_3d)):
                p1 = np.array(points_3d[i], dtype=float)
                r_i = _get_r(radius[i])
                if r_i <= 0: r_i = 1e-3
                if i < len(points_3d) - 1:
                    direction = np.array(points_3d[i+1], dtype=float) - p1
                else:
                    direction = p1 - np.array(points_3d[i-1], dtype=float)
                if np.linalg.norm(direction) < 1e-6:
                    direction = np.array([0, 1, 0])
                v_ref = np.array([0, 0, 1]) if np.abs(np.dot(direction / np.linalg.norm(direction), [0,0,1])) < 0.9 else np.array([0, 1, 0])
                u = np.cross(direction, v_ref)
                u /= np.linalg.norm(u)
                v = np.cross(direction, u)
                v /= np.linalg.norm(v)

                for j in range(sections):
                    angle = 2 * np.pi * j / sections
                    vertices.append(p1 + r_i * np.cos(angle) * u + r_i * np.sin(angle) * v)

            # Side faces
            for i in range(len(points_3d) - 1):
                for j in range(sections):
                    p_idx = i * sections + j
                    p_next_idx = i * sections + (j + 1) % sections
                    s_idx = (i + 1) * sections + j
                    s_next_idx = (i + 1) * sections + (j + 1) % sections
                    faces.append([p_idx, p_next_idx, s_idx])
                    faces.append([p_next_idx, s_next_idx, s_idx])

            # Start cap (pointing outwards: -Y)
            p_start_center = len(vertices)
            vertices.append(np.array(points_3d[0], dtype=float))
            for j in range(sections):
                p_idx = j
                p_next_idx = (j + 1) % sections
                faces.append([p_start_center, p_next_idx, p_idx])

            # End cap (pointing outwards: +Y)
            p_end_center = len(vertices)
            vertices.append(np.array(points_3d[-1], dtype=float))
            start_offset = (len(points_3d) - 1) * sections
            for j in range(sections):
                p_idx = start_offset + j
                p_next_idx = start_offset + (j + 1) % sections
                faces.append([p_end_center, p_idx, p_next_idx])

            return trimesh.Trimesh(vertices=vertices, faces=faces)
        except Exception as e:
            print("Swept Mesh Error:", e)
            return None

    @staticmethod
    def generate_pipe_mesh(points_3d, outer_radius, inner_radius, sections=32):
        """
        指定された3D点の経路に沿って、端が閉じていない中空のパイプメッシュを生成します。
        outer_radius / inner_radius は (rx, ry) タプルまたは各点ごとのリストに対応します。
        """
        def _get_rad_pair(rad_item):
            if isinstance(rad_item, (tuple, list)):
                return float(rad_item[0]), float(rad_item[1])
            return float(rad_item), float(rad_item)

        is_out_list = isinstance(outer_radius, list) and len(outer_radius) == len(points_3d)
        is_in_list = isinstance(inner_radius, list) and len(inner_radius) == len(points_3d)

        rx_out_0, ry_out_0 = _get_rad_pair(outer_radius[0]) if is_out_list else _get_rad_pair(outer_radius)
        rx_in_0, ry_in_0 = _get_rad_pair(inner_radius[0]) if is_in_list else _get_rad_pair(inner_radius)

        if len(points_3d) < 2 or rx_out_0 <= rx_in_0 or ry_out_0 <= ry_in_0 or rx_in_0 < 0 or ry_in_0 < 0:
            return None
        try:
            import trimesh
            vertices = []
            
            # パイプの各セクションの頂点を生成
            for i in range(len(points_3d)):
                p1 = np.array(points_3d[i], dtype=float)
                rx_out, ry_out = _get_rad_pair(outer_radius[i]) if is_out_list else _get_rad_pair(outer_radius)
                rx_in, ry_in = _get_rad_pair(inner_radius[i]) if is_in_list else _get_rad_pair(inner_radius)

                # パイプの方向ベクトルを計算
                if i < len(points_3d) - 1:
                    direction = np.array(points_3d[i+1], dtype=float) - p1
                else: # 最後の点
                    direction = p1 - np.array(points_3d[i-1], dtype=float)

                if np.linalg.norm(direction) < 1e-6:
                    direction = np.array([0, 1, 0]) # デフォルト方向

                # 断面を定義するための基底ベクトルを計算
                v_ref = np.array([0, 0, 1]) if np.abs(np.dot(direction / np.linalg.norm(direction), [0,0,1])) < 0.9 else np.array([0, 1, 0])
                u = np.cross(direction, v_ref)
                u /= np.linalg.norm(u)
                v = np.cross(direction, u)
                v /= np.linalg.norm(v)

                # 円周上の頂点を計算
                for j in range(sections):
                    angle = 2 * np.pi * j / sections
                    # 外側と内側の頂点を追加
                    vertices.append(p1 + rx_out * np.cos(angle) * u + ry_out * np.sin(angle) * v)
                    vertices.append(p1 + rx_in * np.cos(angle) * u + ry_in * np.sin(angle) * v)

            faces = []
            # パイプの側面（外側と内側）の面を生成
            for i in range(len(points_3d) - 1):
                for j in range(sections):
                    p_idx = (i * sections + j) * 2
                    p_next_idx = (i * sections + (j + 1) % sections) * 2
                    s_idx = ((i + 1) * sections + j) * 2
                    s_next_idx = ((i + 1) * sections + (j + 1) % sections) * 2

                    # 外側の面 (法線が外を向くように)
                    faces.append([p_idx, p_next_idx, s_idx])
                    faces.append([p_next_idx, s_next_idx, s_idx])
                    # 内側の面（法線が内側=空洞側を向くように順序を逆にする）
                    faces.append([p_idx + 1, s_idx + 1, p_next_idx + 1])
                    faces.append([p_next_idx + 1, s_idx + 1, s_next_idx + 1])

            # パイプの端に円環状のメッシュを追加して蓋をする
            # 始点の蓋 (法線が外= -Y 方向を向くように)
            for j in range(sections):
                p_idx = j * 2
                p_next_idx = ((j + 1) % sections) * 2
                faces.append([p_idx, p_idx + 1, p_next_idx])
                faces.append([p_next_idx, p_idx + 1, p_next_idx + 1])

            # 終点の蓋 (法線が外= +Y 方向を向くように)
            start_offset = (len(points_3d) - 1) * sections * 2
            for j in range(sections):
                p_idx = start_offset + j * 2
                p_next_idx = start_offset + ((j + 1) % sections) * 2
                faces.append([p_idx, p_next_idx, p_idx + 1])
                faces.append([p_next_idx, p_next_idx + 1, p_idx + 1])

            return trimesh.Trimesh(vertices=vertices, faces=faces)
        except Exception as e:
            print(f"Pipe Mesh Error: {e}")
            return None

    @staticmethod
    def generate_torus_mesh(center, major_radius, minor_radius, major_sections=32, minor_sections=16):
        """指定された中心と半径でトーラスメッシュを生成する。"""
        try:
            import trimesh
            torus = trimesh.creation.torus(
                major_radius=major_radius,
                minor_radius=minor_radius,
                major_sections=major_sections,
                minor_sections=minor_sections
            )
            # Y軸周りに90度回転させて、XY平面に平行なトーラスにする
            rot = trimesh.transformations.rotation_matrix(np.pi / 2, [1, 0, 0])
            torus.apply_transform(rot)
            torus.apply_translation(center)
            return torus
        except Exception as e:
            print(f"Torus Mesh Error: {e}")
            return None

    @staticmethod
    def generate_closed_torus_mesh(loop_pts_3d, wire_radius, sections=12):
        """閉じた3Dループに沿ってねじれのない水密なチューブ（トーラス）メッシュを生成する。"""
        try:
            import trimesh
            pts = np.asarray(loop_pts_3d, dtype=float)
            if len(pts) < 3 or wire_radius <= 1e-6:
                return None
            # 重複終点を除去
            if np.linalg.norm(pts[0] - pts[-1]) < 1e-6:
                pts = pts[:-1]
            n = len(pts)
            if n < 3:
                return None

            # ループ平面の代表法線（Newell 法）を使って安定したねじれのない基底を構築
            normal = np.zeros(3, dtype=float)
            for i in range(n):
                p0 = pts[i]
                p1 = pts[(i + 1) % n]
                normal[0] += (p0[1] - p1[1]) * (p0[2] + p1[2])
                normal[1] += (p0[2] - p1[2]) * (p0[0] + p1[0])
                normal[2] += (p0[0] - p1[0]) * (p0[1] + p1[1])
            n_norm = float(np.linalg.norm(normal))
            if n_norm < 1e-9:
                normal = np.array([1.0, 0.0, 0.0])
            else:
                normal /= n_norm

            angles = np.linspace(0.0, 2.0 * np.pi, sections, endpoint=False)
            cos_a = np.cos(angles)
            sin_a = np.sin(angles)

            verts = []
            for i in range(n):
                p_prev = pts[(i - 1) % n]
                p_curr = pts[i]
                p_next = pts[(i + 1) % n]
                t1 = p_curr - p_prev
                t2 = p_next - p_curr
                l1 = float(np.linalg.norm(t1))
                l2 = float(np.linalg.norm(t2))
                tang = (t1 / l1 if l1 > 1e-9 else np.zeros(3)) + (t2 / l2 if l2 > 1e-9 else np.zeros(3))
                tl = float(np.linalg.norm(tang))
                if tl < 1e-9:
                    tang = np.array([0.0, 1.0, 0.0])
                else:
                    tang /= tl
                # 断面基底: binormal = normal, radial = normalize(cross(tang, normal))
                rad = np.cross(tang, normal)
                rl = float(np.linalg.norm(rad))
                if rl < 1e-9:
                    rad = np.array([0.0, 0.0, 1.0])
                else:
                    rad /= rl
                bvec = np.cross(rad, tang)
                bl = float(np.linalg.norm(bvec))
                if bl > 1e-9:
                    bvec /= bl
                for j in range(sections):
                    verts.append(p_curr + wire_radius * (cos_a[j] * rad + sin_a[j] * bvec))

            faces = []
            for i in range(n):
                ni = (i + 1) % n
                row0 = i * sections
                row1 = ni * sections
                for j in range(sections):
                    nj = (j + 1) % sections
                    faces.append([row0 + j, row1 + j, row1 + nj])
                    faces.append([row0 + j, row1 + nj, row0 + nj])

            mesh = trimesh.Trimesh(vertices=np.asarray(verts, dtype=float), faces=np.asarray(faces, dtype=int))
            mesh.fix_normals()
            return mesh
        except Exception as e:
            print(f"Closed Torus Mesh Error: {e}")
            return None

    @staticmethod
    def generate_circle_torus_mesh(center, normal_vec, r_major, wire_radius, n_loop=32, sections=12):
        """法線 normal_vec に垂直な円形トーラスを生成する。"""
        n_vec = np.asarray(normal_vec, dtype=float)
        nl = float(np.linalg.norm(n_vec))
        if nl < 1e-9:
            n_vec = np.array([1.0, 0.0, 0.0])
        else:
            n_vec = n_vec / nl
        ref = np.array([0.0, 0.0, 1.0]) if abs(float(np.dot(n_vec, [0.0, 0.0, 1.0]))) < 0.9 else np.array([0.0, 1.0, 0.0])
        u = np.cross(n_vec, ref)
        u /= float(np.linalg.norm(u))
        v = np.cross(n_vec, u)
        th = np.linspace(0.0, 2.0 * np.pi, n_loop, endpoint=False)
        c = np.asarray(center, dtype=float)
        loop = np.array([c + r_major * (math.cos(a) * u + math.sin(a) * v) for a in th], dtype=float)
        return Wing3DExporter.generate_closed_torus_mesh(loop, wire_radius, sections=sections)

    @staticmethod
    def generate_two_circle_wrap_torus(x_const, c1_yz, c2_yz, r_path, wire_radius, arc_pts=16, sections=12):
        """平面 x=x_const 上の 2 つの等半径円 c1_yz, c2_yz を正確に包むカプセル（スタジアム）型トーラスを生成する。"""
        y1, z1 = float(c1_yz[0]), float(c1_yz[1])
        y2, z2 = float(c2_yz[0]), float(c2_yz[1])
        dy, dz = y2 - y1, z2 - z1
        dist = math.hypot(dy, dz)
        if dist < 1e-6:
            return Wing3DExporter.generate_circle_torus_mesh([x_const, y1, z1], [1.0, 0.0, 0.0], r_path, wire_radius)
        base_ang = math.atan2(dz, dy)
        pts = []
        # c2 側の半円 (base_ang - pi/2 -> base_ang + pi/2)
        for i in range(arc_pts + 1):
            a = base_ang - 0.5 * math.pi + math.pi * i / arc_pts
            pts.append([x_const, y2 + r_path * math.cos(a), z2 + r_path * math.sin(a)])
        # c1 側の半円 (base_ang + pi/2 -> base_ang + 3*pi/2)
        for i in range(arc_pts + 1):
            a = base_ang + 0.5 * math.pi + math.pi * i / arc_pts
            pts.append([x_const, y1 + r_path * math.cos(a), z1 + r_path * math.sin(a)])
        return Wing3DExporter.generate_closed_torus_mesh(pts, wire_radius, sections=sections)

    @staticmethod
    def generate_stadium_torus_mesh(center, normal_vec, offset_y, r_pipe, wire_radius, num_pts=16):
        """
        指定された方向(normal_vec)に法線を持つスタジアム型（または円形）のトーラスを生成する。
        offset_y=0 の場合は円形トーラスになる。
        """
        try:
            import trimesh
            import shapely.geometry as sg
            
            circle = sg.Point(0, 0).buffer(wire_radius)
            r_path = r_pipe + wire_radius
            
            path_pts = []
            # Right semicircle
            for i in range(num_pts + 1):
                angle = -np.pi/2 + np.pi * i / num_pts
                path_pts.append([0.0, offset_y + r_path * np.cos(angle), r_path * np.sin(angle)])
                
            # Left semicircle
            for i in range(num_pts + 1):
                angle = np.pi/2 + np.pi * i / num_pts
                path_pts.append([0.0, -offset_y + r_path * np.cos(angle), r_path * np.sin(angle)])
                
            path_pts.append(path_pts[0])
            path = np.array(path_pts)
            
            mesh = trimesh.creation.sweep_polygon(circle, path)
            
            # normal_vecに合うように回転（デフォルトの法線はX軸 [1, 0, 0]）
            n_vec = np.array(normal_vec)
            if np.linalg.norm(n_vec) > 1e-6:
                n_vec = n_vec / np.linalg.norm(n_vec)
                rot = trimesh.geometry.align_vectors([1, 0, 0], n_vec)
                mesh.apply_transform(rot)
                
            mesh.apply_translation(center)
            return mesh
        except Exception as e:
            print(f"Stadium Torus Mesh Error: {e}")
            return None

    @staticmethod
    def generate_lofted_surface(curves_3d):
        if len(curves_3d) < 2: return None
        try:
            import trimesh
            from shapely.geometry import Polygon
            
            valid_curves = [c for c in curves_3d if len(c) >= 3]
            if len(valid_curves) < 2: return None

            # Ensure all curves are closed beforehand to determine true max_len
            for i in range(len(valid_curves)):
                if np.linalg.norm(valid_curves[i][0] - valid_curves[i][-1]) > 1e-5:
                    valid_curves[i] = np.vstack([valid_curves[i], valid_curves[i][0]])

            all_same_len = len(valid_curves) > 0 and all(len(c) == len(valid_curves[0]) for c in valid_curves)

            if not all_same_len:
                # Remove collinear points to preserve exact polygonal corners (essential for TE_Skin / Planks)
                for i in range(len(valid_curves)):
                    c = valid_curves[i]
                    simplified = [c[0]]
                    for j in range(1, len(c)-1):
                        v1 = c[j] - simplified[-1]
                        v2 = c[j+1] - c[j]
                        n1 = np.linalg.norm(v1)
                        n2 = np.linalg.norm(v2)
                        if n1 > 1e-5 and n2 > 1e-5:
                            cos_th = np.clip(np.dot(v1, v2) / (n1 * n2), -1.0, 1.0)
                            if np.arccos(cos_th) > 1e-3: # Not strictly collinear
                                simplified.append(c[j])
                    simplified.append(c[-1])
                    valid_curves[i] = np.array(simplified)

                max_len = max(len(c) for c in valid_curves)
                all_same_len = all(len(c) == max_len for c in valid_curves)
            else:
                max_len = len(valid_curves[0])

            def resample_closed(curve, n):
                dist = np.cumsum(np.linalg.norm(np.diff(curve, axis=0), axis=1))
                dist = np.insert(dist, 0, 0)
                if dist[-1] == 0: return np.tile(curve[0], (n, 1))
                target = np.linspace(0, dist[-1], n)
                corners = []
                for i in range(1, len(curve)-1):
                    v1 = curve[i] - curve[i-1]
                    v2 = curve[i+1] - curve[i]
                    n1 = np.linalg.norm(v1)
                    n2 = np.linalg.norm(v2)
                    if n1 > 1e-5 and n2 > 1e-5:
                        cos_th = np.clip(np.dot(v1, v2) / (n1 * n2), -1.0, 1.0)
                        if np.arccos(cos_th) > 0.5:
                            corners.append(dist[i])
                
                for c_dist in corners:
                    idx = np.argmin(np.abs(target - c_dist))
                    if idx == 0 or idx == n - 1: continue
                    if c_dist <= target[idx-1]: continue
                    if c_dist >= target[idx+1]: continue
                    target[idx] = c_dist
                    
                return np.array([np.interp(target, dist, curve[:, i]) for i in range(3)]).T
            
            aligned_curves = []
            for i, c in enumerate(valid_curves):
                if all_same_len:
                    c_res = c
                else:
                    # Foam cutter uses a large target_count (>=100) to ensure corners aren't skipped.
                    # We use max(max_len, 50) here to guarantee enough resolution for corner protection.
                    c_res = resample_closed(c, max(max_len, 50))
                    
                if np.linalg.norm(c_res[0] - c_res[-1]) > 1e-5:
                    c_res = np.vstack([c_res, c_res[0]])
                    
                if i > 0 and not all_same_len:
                    prev_c = aligned_curves[-1]
                    
                    # Use centroid-based alignment to ignore global translation (e.g. from sweep/dihedral)
                    prev_cent = np.mean(prev_c[:-1], axis=0)
                    curr_cent = np.mean(c_res[:-1], axis=0)
                    prev_local = prev_c[:-1] - prev_cent
                    curr_local = c_res[:-1] - curr_cent
                    
                    min_dist_sum = float('inf')
                    best_roll = 0
                    for j in range(len(curr_local)):
                        shifted = np.roll(curr_local, -j, axis=0)
                        dist_sum = np.sum(np.linalg.norm(prev_local - shifted, axis=1))
                        if dist_sum < min_dist_sum:
                            min_dist_sum, best_roll = dist_sum, j
                    shifted_core = np.roll(c_res[:-1], -best_roll, axis=0)
                    c_res = np.vstack([shifted_core, shifted_core[0]])
                    
                aligned_curves.append(c_res)
                
            vertices = np.vstack(aligned_curves)
            faces = []
            pts_per_curve = len(aligned_curves[0])
            
            for i in range(len(aligned_curves) - 1):
                offset1 = i * pts_per_curve
                offset2 = (i + 1) * pts_per_curve
                for j in range(pts_per_curve - 1):
                    p1 = offset1 + j
                    p2 = offset1 + j + 1
                    p3 = offset2 + j
                    p4 = offset2 + j + 1
                    faces.append([p1, p2, p3])
                    faces.append([p3, p2, p4])
                
            mesh = trimesh.Trimesh(vertices=vertices, faces=faces)
            
            # 両端に蓋をする
            def make_cap(curve_3d, flip_normal=False):
                poly_2d = Polygon(curve_3d[:, [0, 2]]).buffer(0)
                if poly_2d.is_empty: return None
                try:
                    v, f = trimesh.creation.triangulate_polygon(poly_2d)
                    v_3d = np.zeros((len(v), 3))
                    v_3d[:, 0] = v[:, 0]
                    v_3d[:, 1] = curve_3d[0, 1]
                    v_3d[:, 2] = v[:, 1]
                    if flip_normal: f = np.fliplr(f)
                    return trimesh.Trimesh(vertices=v_3d, faces=f)
                except:
                    return None

            cap1 = make_cap(aligned_curves[0], flip_normal=False)
            cap2 = make_cap(aligned_curves[-1], flip_normal=True)
            
            meshes = [mesh]
            if cap1: meshes.append(cap1)
            if cap2: meshes.append(cap2)
            
            final_mesh = trimesh.util.concatenate(meshes)
            try:
                final_mesh.merge_vertices()
                final_mesh.remove_unreferenced_vertices()
                trimesh.repair.fix_winding(final_mesh)
                trimesh.repair.fix_normals(final_mesh)
            except:
                pass
            try:
                if final_mesh.volume < 0:
                    final_mesh.faces = np.fliplr(final_mesh.faces)
            except:
                pass
            return final_mesh
        except Exception as e:
            print("Lofted Surface Error:", e)
            return None

    @staticmethod
    def blender_difference(base_mesh, subtract_meshes, solver='EXACT'):
        """
        Performs a boolean difference using Blender: base_mesh - union(subtract_meshes)
        """
        import tempfile
        import subprocess
        import trimesh
        import os
        
        if not base_mesh or len(base_mesh.vertices) == 0:
            return base_mesh
            
        valid_subtract = [m for m in subtract_meshes if m is not None and len(m.vertices) > 0]
        if not valid_subtract:
            return base_mesh
            
        try:
            base_mesh.merge_vertices()
            base_mesh.remove_unreferenced_vertices()
            if base_mesh.volume < 0:
                base_mesh.faces = np.fliplr(base_mesh.faces)
        except:
            pass

        for m in valid_subtract:
            try:
                m.merge_vertices()
                m.remove_unreferenced_vertices()
                if m.volume < 0:
                    m.faces = np.fliplr(m.faces)
            except:
                pass

        # Fast path: C++20 Manifold native backend (libwinggen_core) if built;
        # falls through transparently to Blender subprocess when unavailable or non-manifold.
        try:
            from core.cpp_bridge import cpp_mesh_difference
            cpp_res = cpp_mesh_difference(base_mesh, valid_subtract)
            if cpp_res is not None and len(cpp_res.vertices) >= 4 and len(cpp_res.faces) >= 4:
                base_vol = abs(float(getattr(base_mesh, 'volume', 0.0)))
                res_vol = abs(float(getattr(cpp_res, 'volume', 0.0)))
                if base_vol <= 1e-3 or res_vol >= base_vol * 0.01:
                    return cpp_res
        except Exception:
            pass

        temp_dir = tempfile.gettempdir()
        base_path = os.path.join(temp_dir, f"base_{id(base_mesh)}.stl")
        sub_paths = []
        
        try:
            base_mesh.export(base_path)
            groups = []
            group_bounds = []
            pad = 1.0
            for idx, m in enumerate(valid_subtract):
                p = os.path.join(temp_dir, f"sub_{id(base_mesh)}_{idx}.stl")
                m.export(p)
                sub_paths.append(p)
                bmin, bmax = m.bounds[0] - pad, m.bounds[1] + pad
                placed = False
                for gi, gb_list in enumerate(group_bounds):
                    if not any(np.all(bmin <= ob_max) and np.all(ob_min <= bmax) for ob_min, ob_max in gb_list):
                        groups[gi].append(p)
                        gb_list.append((bmin, bmax))
                        placed = True
                        break
                if not placed:
                    groups.append([p])
                    group_bounds.append([(bmin, bmax)])

            out_path = os.path.join(temp_dir, f"out_{id(base_mesh)}.stl")
            if os.path.exists(out_path):
                os.remove(out_path)

            # Write Python script for Blender (AABB 非重なりグループごとに順次 DIFFERENCE 適用)
            script_lines = [
                "import bpy",
                "import os",
                "bpy.ops.object.select_all(action='SELECT')",
                "bpy.ops.object.delete(use_global=True)",
                f"if hasattr(bpy.ops.wm, 'stl_import'): bpy.ops.wm.stl_import(filepath={repr(base_path)})",
                f"else: bpy.ops.import_mesh.stl(filepath={repr(base_path)})",
                "bpy.ops.object.make_single_user(type='ALL', object=True, obdata=True)",
                "base_obj = bpy.data.objects[0]",
                "bpy.ops.object.select_all(action='DESELECT')",
                "base_obj.select_set(True)",
                "bpy.context.view_layer.objects.active = base_obj",
                "bpy.ops.object.mode_set(mode='EDIT')",
                "bpy.ops.mesh.select_all(action='SELECT')",
                "bpy.ops.mesh.remove_doubles()",
                "bpy.ops.mesh.normals_make_consistent(inside=False)",
                "bpy.ops.object.mode_set(mode='OBJECT')",
            ]
            for g_paths in groups:
                for p in g_paths:
                    script_lines.append(f"if hasattr(bpy.ops.wm, 'stl_import'): bpy.ops.wm.stl_import(filepath={repr(p)})")
                    script_lines.append(f"else: bpy.ops.import_mesh.stl(filepath={repr(p)})")
                script_lines.extend([
                    "bpy.ops.object.make_single_user(type='ALL', object=True, obdata=True)",
                    "sub_objs = [o for o in bpy.data.objects if o != base_obj]",
                    "if len(sub_objs) > 1:",
                    "    bpy.ops.object.select_all(action='DESELECT')",
                    "    for other in sub_objs:",
                    "        other.select_set(True)",
                    "    bpy.context.view_layer.objects.active = sub_objs[0]",
                    "    bpy.ops.object.join()",
                    "    joined_sub = bpy.context.view_layer.objects.active",
                    "    bpy.ops.object.mode_set(mode='EDIT')",
                    "    bpy.ops.mesh.select_all(action='SELECT')",
                    "    bpy.ops.mesh.remove_doubles()",
                    "    bpy.ops.mesh.normals_make_consistent(inside=False)",
                    "    bpy.ops.object.mode_set(mode='OBJECT')",
                    "elif len(sub_objs) == 1:",
                    "    joined_sub = sub_objs[0]",
                    "else:",
                    "    joined_sub = None",
                    "if joined_sub is not None:",
                    "    bpy.ops.object.select_all(action='DESELECT')",
                    "    base_obj.select_set(True)",
                    "    bpy.context.view_layer.objects.active = base_obj",
                    "    backup_mesh = base_obj.data.copy()",
                    "    applied_ok = False",
                    f"    for _try_solver in ('{solver}', 'FAST', 'FLOAT'):",
                    "        try:",
                    "            mod = base_obj.modifiers.new(name='Boolean', type='BOOLEAN')",
                    "            mod.object = joined_sub",
                    "            mod.operation = 'DIFFERENCE'",
                    "            mod.solver = _try_solver",
                    "            bpy.ops.object.modifier_apply(modifier=mod.name)",
                    "            if len(base_obj.data.polygons) > 0:",
                    "                applied_ok = True",
                    "                break",
                    "        except Exception:",
                    "            pass",
                    "        for _m in list(base_obj.modifiers):",
                    "            base_obj.modifiers.remove(_m)",
                    "        old_data = base_obj.data",
                    "        base_obj.data = backup_mesh.copy()",
                    "        if old_data != backup_mesh and old_data.users == 0:",
                    "            bpy.data.meshes.remove(old_data)",
                    "    if not applied_ok:",
                    "        old_data = base_obj.data",
                    "        base_obj.data = backup_mesh",
                    "        if old_data != backup_mesh and old_data.users == 0:",
                    "            bpy.data.meshes.remove(old_data)",
                    "    elif backup_mesh.users == 0:",
                    "        bpy.data.meshes.remove(backup_mesh)",
                    "    bpy.ops.object.select_all(action='DESELECT')",
                    "    joined_sub.select_set(True)",
                    "    bpy.ops.object.delete()",
                ])
            script_lines.extend([
                "bpy.ops.object.select_all(action='DESELECT')",
                "base_obj.select_set(True)",
                "bpy.context.view_layer.objects.active = base_obj",
                "bpy.ops.object.mode_set(mode='EDIT')",
                "bpy.ops.mesh.select_all(action='SELECT')",
                "bpy.ops.mesh.normals_make_consistent(inside=False)",
                "bpy.ops.object.mode_set(mode='OBJECT')",
                f"if hasattr(bpy.ops.wm, 'stl_export'): bpy.ops.wm.stl_export(filepath={repr(out_path)}, export_selected_objects=True)",
                f"else: bpy.ops.export_mesh.stl(filepath={repr(out_path)}, use_selection=True)"
            ])
            
            script_path = os.path.join(temp_dir, f"run_bool_{id(base_mesh)}.py")
            with open(script_path, "w", encoding="utf-8") as f:
                f.write("\n".join(script_lines))
                
            # Run blender in background
            sub_kwargs = dict(capture_output=True, text=True, encoding="utf-8", errors="replace")
            if os.name == "nt":
                sub_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            res_proc = subprocess.run(
                ["blender", "--background", "--factory-startup", "--python-exit-code", "1", "--python", script_path],
                **sub_kwargs
            )
            if res_proc.returncode != 0:
                print("Blender Boolean Subprocess Error:", res_proc.stderr)
            if os.path.exists(out_path):
                result = trimesh.load(out_path)
                if isinstance(result, trimesh.Scene):
                    if len(result.geometry) > 0:
                        result = trimesh.util.concatenate(list(result.geometry.values()))
                    else:
                        result = trimesh.Trimesh()
                if not hasattr(result, 'vertices') or len(result.vertices) < 4 or len(result.faces) < 4:
                    return base_mesh
                try:
                    result.merge_vertices()
                    result.remove_unreferenced_vertices()
                except:
                    pass

                # Filter out boolean difference artifacts:
                # Any valid piece of (base_mesh - subtract) must lie within base_mesh bounds.
                # Inverted shells (volume < 0) or detached tool artifacts extending outside
                # base_mesh must be discarded so extra ribs/tool remnants don't stick to base_mesh.
                try:
                    comps = result.split(only_watertight=False)
                    if len(comps) > 1:
                        margin = max(float(np.max(base_mesh.extents)) * 0.05, 5.0)
                        b_min = base_mesh.bounds[0] - margin
                        b_max = base_mesh.bounds[1] + margin
                        valid_comps = []
                        for c in comps:
                            if len(c.faces) < 4:
                                continue
                            if np.any(c.bounds[0] < b_min) or np.any(c.bounds[1] > b_max):
                                continue
                            if getattr(c, 'volume', 0.0) < -1e-4:
                                continue
                            valid_comps.append(c)
                        if valid_comps:
                            result = trimesh.util.concatenate(valid_comps)
                except Exception as e:
                    print("Boolean result filter error:", e)

                # Guard against silently wiped-out or inverted boolean results (e.g. Windows Blender EXACT solver)
                try:
                    if len(result.vertices) < 4 or len(result.faces) < 4:
                        return base_mesh
                    base_vol = abs(float(getattr(base_mesh, 'volume', 0.0)))
                    res_vol = float(getattr(result, 'volume', 0.0))
                    if res_vol < -1e-4:
                        result.faces = np.fliplr(result.faces)
                        res_vol = -res_vol
                    if base_vol > 1e-3 and res_vol < base_vol * 0.01:
                        return base_mesh
                except Exception:
                    pass

                return result
            else:
                return base_mesh
        except Exception as e:
            print("Blender Boolean Error:", e)
            return base_mesh
        finally:
            # Clean up temp files
            for p in [base_path, out_path] + sub_paths:
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except:
                        pass
            script_p = os.path.join(temp_dir, f"run_bool_{id(base_mesh)}.py")
            if os.path.exists(script_p):
                try:
                    os.remove(script_p)
                except:
                    pass