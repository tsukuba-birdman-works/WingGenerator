import os
import numpy as np

class WingDXFExporter:
    """
    UIから受け取ったパラメータを元に、翼全体のDXFファイルを一括で生成・保存するクラス。
    """
    def __init__(self, engine, params):
        self.engine = engine
        self.p = params

    def export_all_ribs(self, dir_path, progress_callback=None):
        """すべての通常リブ、カーボンリブ、ジグ、後縁バルサのDXFファイルを指定されたディレクトリに保存する。"""
        import ezdxf
        exported_count = 0
        wing_name = self.p.get('wing_name', '').strip().replace('/', '_').replace('\\', '_')
        prefix = f"{wing_name}_" if wing_name else ""
        
        all_in_one = self.p.get('dxf_all_in_one', False)
        layer_flags = {
            'dxf_layer_rib_outline': self.p.get('dxf_layer_rib_outline', True),
            'dxf_layer_holes': self.p.get('dxf_layer_holes', True),
            'dxf_layer_truss': self.p.get('dxf_layer_truss', True),
            'dxf_layer_plank': self.p.get('dxf_layer_plank', True),
            'dxf_layer_te_part': self.p.get('dxf_layer_te_part', True),
            'dxf_layer_te_balsa': self.p.get('dxf_layer_te_balsa', True),
            'dxf_layer_spar_balsa': self.p.get('dxf_layer_spar_balsa', True),
            'dxf_layer_jig_outline': self.p.get('dxf_layer_jig_outline', True),
            'dxf_layer_chord_line': self.p.get('dxf_layer_chord_line', True)
        }
        selections = self.p.get('dxf_selections', {})
        has_selections = bool(selections)
        output_target = self.p.get('dxf_output_target', 'すべて')

        export_ribs = output_target in ('すべて', 'All', 'リブ', 'リブのみ', 'Ribs', 'Ribs only', 'リブ全種')
        export_carbon = output_target in ('すべて', 'All', 'リブ全種', 'カーボン', 'カーボンのみ', 'Carbon', 'Carbon only')
        export_jigs = output_target in ('すべて', 'All', 'ジグ', 'ジグのみ', 'Jigs', 'Jigs only')
        export_te_balsa = output_target in ('すべて', 'All', 'バルサ', 'バルサのみ', '後縁バルサ', '後縁バルサのみ', 'TE Balsa')
        export_spar_balsa = output_target in ('すべて', 'All', 'バルサ', 'バルサのみ', '桁穴バルサ', '桁穴バルサのみ', 'Spar Balsa')
        
        # 見積もり総数
        total_items = 0
        if export_ribs:
            total_items += len(self.p.get('y_positions', []))
        if export_carbon:
            total_items += len([c for c in self.p.get('carbon_rib_configs', []) if c.get('act')])
        if export_jigs:
            jig_str = self.p.get('jig_y_positions', '')
            if jig_str:
                total_items += len([v for v in str(jig_str).split(',') if v.strip()])
        if export_te_balsa and self.p.get('te_balsa_act', False):
            total_items += len(self.p.get('y_positions', [])) * 2
        if export_spar_balsa and (self.p.get('main_spar_balsa_act', False) or self.p.get('rear_spar_balsa_act', False)):
            total_items += len(self.p.get('y_positions', []))
        total_items = max(1, total_items)

        doc = None
        msp = None
        current_y = 0.0
        gap_y = 20.0
        is_first = True
        
        if all_in_one:
            try:
                doc = ezdxf.new('R2010')
                msp = doc.modelspace()
            except Exception as e:
                print(f"ezdxf is required: {e}")
                return 0

        is_center = self.p.get('wing_type') in ('Center', '中央', 'center', 'Center (中央)')
        # 根リブ基準: y_local がそのまま根リブからの位置
        effective_joint = 0.0

        # 1. 通常リブのエクスポート
        total_ribs = len(self.p['y_positions'])
        if export_ribs:
            for i, y_local in enumerate(self.p['y_positions']):
                key = f"rib___{i}"
                if has_selections and not selections.get(key, False):
                    continue
                if progress_callback:
                    progress_callback(exported_count + 1, total_items, f"DXF リブ {i+1} 出力中...")
                    
                t_this = self.engine.get_rib_thickness_at_index(self.p, i, total_ribs, y_local)
                res = self._generate_rib_at_y(y_local, i, t_this)
                y_global = y_local
                filename = f"{prefix}No.{i}_Y{y_global:.1f}mm.dxf"
                filepath = os.path.join(dir_path, filename)
                
                if all_in_one:
                    pts = res[0] # rib_pts
                    origin_pt = res[1]
                    if len(pts) > 0:
                        local_min_y = min(p[1] for p in pts)
                        local_max_y = max(p[1] for p in pts)
                        if is_first:
                            offset_y = 0.0
                            is_first = False
                        else:
                            offset_y = current_y - gap_y - local_max_y + origin_pt[1]
                        offset = (0, offset_y)
                        current_y = local_min_y - origin_pt[1] + offset_y
                    else:
                        offset = (0, 0)
                else:
                    offset = (0, 0)

                self._export_single_dxf(filepath, res, jig_pts=None, doc=doc, msp=msp, offset=offset, layer_flags=layer_flags)
                exported_count += 1

        # 2. カーボンリブのエクスポート
        if export_carbon:
            for cconf in self.p.get('carbon_rib_configs', []):
                if not cconf.get('act', False): continue
                idx, y_local = cconf['idx'], self.p['y_positions'][cconf['idx']]
                key = f"carbon_{cconf['loc']}_{cconf['pos']}_{idx}"
                if has_selections and not selections.get(key, False):
                    continue
                if progress_callback:
                    progress_callback(exported_count + 1, total_items, f"DXF カーボンリブ 出力中...")
                    
                te_cut_override = self.p['te_cut'] if cconf.get('te', False) else 0.0
                t_end_rib = self.engine.get_rib_thickness_at_index(self.p, idx, total_ribs, y_local)
                extrude_rng = self.engine.get_carbon_rib_extrude_range(
                    y_local, idx, total_ribs,
                    t_end_rib, self.p['cr_thick'],
                    self.p.get('rib_extrude_align', '中心に合わせる'),
                    self.p.get('wing_type', 'Right'),
                    loc=cconf.get('loc', 'root'), pos=cconf.get('pos', 'inner'),
                )
                res = self._generate_rib_at_y(
                    y_local, idx, self.p['cr_thick'], is_carbon=True,
                    te_cut_override=te_cut_override, extrude_range_override=extrude_rng,
                )
                
                y_global = y_local
                pos_raw = str(cconf.get('pos', 'rootside')).lower()
                pos_tag = 'RootSide' if pos_raw == 'rootside' else ('TipSide' if pos_raw == 'tipside' else pos_raw.capitalize())
                filename = f"{prefix}CarbonRib_{cconf['loc'].capitalize()}_{pos_tag}_Y{y_global:.1f}mm.dxf"
                filepath = os.path.join(dir_path, filename)
                
                if all_in_one:
                    pts = res[0]
                    origin_pt = res[1]
                    if len(pts) > 0:
                        local_min_y = min(p[1] for p in pts)
                        local_max_y = max(p[1] for p in pts)
                        if is_first:
                            offset_y = 0.0
                            is_first = False
                        else:
                            offset_y = current_y - gap_y - local_max_y + origin_pt[1]
                        offset = (0, offset_y)
                        current_y = local_min_y - origin_pt[1] + offset_y
                    else:
                        offset = (0, 0)
                else:
                    offset = (0, 0)

                self._export_single_dxf(filepath, res, jig_pts=None, doc=doc, msp=msp, offset=offset, layer_flags=layer_flags)
                exported_count += 1

        # 3. ジグのエクスポート
        if export_jigs:
            jig_str = self.p.get('jig_y_positions', '')
            if jig_str:
                try:
                    jigs = [float(v.strip()) for v in str(jig_str).split(',') if v.strip()]
                    for j_idx, jy in enumerate(jigs):
                        key = f"jig_{j_idx}"
                        if has_selections and not selections.get(key, False):
                            continue
                        if progress_callback:
                            progress_callback(exported_count + 1, total_items, f"DXF ジグ {j_idx+1} 出力中...")
                            
                        y_local = jy
                        y_global = y_local
                        res_jig = self.engine.generate_jig_at_y(
                            self.p, y_local, return_full=True, j_idx=j_idx, wing_name=self.p.get('wing_name', '')
                        )
                        if res_jig:
                            split_layout = res_jig.get('split_layout')
                            if split_layout and split_layout.get('polys'):
                                cut_polys = split_layout.get('polys', [])
                                cut_holes = split_layout.get('holes', [])
                                cut_texts = split_layout.get('texts', [])

                                all_xs = [pt[0] for poly in cut_polys for pt in poly['pts']]
                                all_ys = [pt[1] for poly in cut_polys for pt in poly['pts']]
                                if not all_xs:
                                    continue
                                min_x, max_x = min(all_xs), max(all_xs)
                                min_y, max_y = min(all_ys), max(all_ys)

                                filename = f"{prefix}Jig_No.{j_idx + 1}_Y{y_global:.1f}mm.dxf"
                                filepath = os.path.join(dir_path, filename)

                                cur_doc = doc if all_in_one else ezdxf.new('R2010')
                                cur_msp = msp if all_in_one else cur_doc.modelspace()

                                for lname, lcolor in [('OUTLINE', 7), ('HOLES', 1), ('TEXT', 2)]:
                                    if lname not in cur_doc.layers:
                                        try:
                                            cur_doc.layers.new(name=lname, dxfattribs={'color': lcolor})
                                        except Exception:
                                            pass

                                if all_in_one:
                                    if is_first:
                                        offset_y = 0.0
                                        is_first = False
                                    else:
                                        offset_y = current_y - gap_y - max_y
                                    offset = (-min_x, offset_y)
                                    current_y = min_y + offset_y
                                else:
                                    offset = (-min_x, -min_y)

                                for poly in cut_polys:
                                    pts_off = [(p[0] + offset[0], p[1] + offset[1]) for p in poly['pts']]
                                    cur_msp.add_lwpolyline(pts_off, close=True, dxfattribs={'layer': 'OUTLINE'})

                                for h in cut_holes:
                                    cur_msp.add_circle((h[0] + offset[0], h[1] + offset[1]), h[2], dxfattribs={'layer': 'HOLES'})

                                for t in cut_texts:
                                    strokes = t.get('strokes')
                                    if strokes:
                                        for s_pts in strokes:
                                            s_off = [(p[0] + offset[0], p[1] + offset[1]) for p in s_pts]
                                            cur_msp.add_lwpolyline(s_off, dxfattribs={'layer': 'TEXT'})
                                    else:
                                        txt = cur_msp.add_mtext(t['text'], dxfattribs={
                                            'layer': 'TEXT',
                                            'char_height': t.get('height', 8.0),
                                            'attachment_point': 5
                                        })
                                        txt.set_location((t['pos'][0] + offset[0], t['pos'][1] + offset[1]))

                                if not all_in_one:
                                    cur_doc.saveas(filepath)
                                exported_count += 1
                            else:
                                jig_pts = res_jig.get('jig_pts', [])
                                if jig_pts:
                                    filename = f"{prefix}Jig_No.{j_idx + 1}_Y{y_global:.1f}mm.dxf"
                                    filepath = os.path.join(dir_path, filename)
                                    if all_in_one:
                                        if len(jig_pts) > 0:
                                            local_min_y = min(p[1] for p in jig_pts)
                                            local_max_y = max(p[1] for p in jig_pts)
                                            origin_y = 0.0
                                            if is_first:
                                                offset_y = 0.0
                                                is_first = False
                                            else:
                                                offset_y = current_y - gap_y - local_max_y + origin_y
                                            offset = (0, offset_y)
                                            current_y = local_min_y - origin_y + offset_y
                                        else:
                                            offset = (0, 0)
                                    else:
                                        offset = (0, 0)
                                    self.engine.export_single_poly_dxf(filepath, jig_pts, (0, 0), doc=doc, msp=msp, offset=offset, layer='JIG_OUTLINE', color=5)
                                    exported_count += 1
                except Exception as e:
                    print(f"Error exporting jigs: {e}")

        # 4. 後縁バルサのエクスポート (TE Balsa: RootSide / TipSide サンドイッチ2枚別形状)
        if self.p.get('te_balsa_act', False) and export_te_balsa:
            root_cr = any(c.get('loc') == 'root' and c.get('act') for c in self.p.get('carbon_rib_configs', []))
            tip_cr = any(c.get('loc') == 'tip' and c.get('act') for c in self.p.get('carbon_rib_configs', []))

            for i, y_local in enumerate(self.p['y_positions']):
                is_root = (abs(y_local) < 1e-3) if is_center else (i == 0)
                is_tip = (i == 0 or i == len(self.p['y_positions']) - 1) if is_center else (i == len(self.p['y_positions']) - 1)
                if (is_root and root_cr) or (is_tip and tip_cr):
                    continue

                for side, side_tag in (('rootside', 'RootSide'), ('tipside', 'TipSide')):
                    key_side = f"te_balsa_{i}_{side}"
                    key_legacy = f"te_balsa_{i}"
                    if has_selections:
                        if key_side in selections:
                            if not selections.get(key_side, False):
                                continue
                        elif not selections.get(key_legacy, False):
                            continue
                    if progress_callback:
                        progress_callback(exported_count + 1, total_items, f"DXF 後縁バルサ {i+1} ({side_tag}) 出力中...")

                    te_balsa_pts, te_balsa_holes, c_m, y_s, y_e = self.engine.generate_te_balsa_side_at_y(
                        self.p, y_local, i, side=side
                    )
                    if te_balsa_pts is None or len(te_balsa_pts) < 3:
                        continue

                    y_mid = 0.5 * (y_s + y_e)
                    filename = f"{prefix}TE_Balsa_No.{i}_{side_tag}_Y{y_mid:.1f}mm.dxf"
                    filepath = os.path.join(dir_path, filename)

                    origin_pt = c_m if c_m is not None else (0.0, 0.0)
                    if all_in_one:
                        local_min_y = min(pt[1] for pt in te_balsa_pts)
                        local_max_y = max(pt[1] for pt in te_balsa_pts)
                        if is_first:
                            offset_y = 0.0
                            is_first = False
                        else:
                            offset_y = current_y - gap_y - local_max_y + origin_pt[1]
                        offset = (0, offset_y)
                        current_y = local_min_y - origin_pt[1] + offset_y
                    else:
                        offset = (0, 0)

                    self._export_te_balsa_dxf(filepath, te_balsa_pts, te_balsa_holes, origin=origin_pt, doc=doc, msp=msp, offset=offset)
                    exported_count += 1

        # 5. 桁穴バルサのエクスポート (Spar Hole Balsa)
        if (self.p.get('main_spar_balsa_act', False) or self.p.get('rear_spar_balsa_act', False)) and export_spar_balsa:
            root_cr = any(c.get('loc') == 'root' and c.get('act') for c in self.p.get('carbon_rib_configs', []))
            tip_cr = any(c.get('loc') == 'tip' and c.get('act') for c in self.p.get('carbon_rib_configs', []))

            for i, y_local in enumerate(self.p['y_positions']):
                key = f"spar_balsa_{i}"
                if has_selections and not selections.get(key, False):
                    continue
                is_root = (abs(y_local) < 1e-3) if is_center else (i == 0)
                is_tip = (i == 0 or i == len(self.p['y_positions']) - 1) if is_center else (i == len(self.p['y_positions']) - 1)
                if (is_root and root_cr) or (is_tip and tip_cr):
                    continue
                if progress_callback:
                    progress_callback(exported_count + 1, total_items, f"DXF 桁穴バルサ {i+1} 出力中...")

                res = self._generate_rib_at_y(y_local, i, self.engine.get_rib_thickness_at_index(self.p, i, total_ribs, y_local))
                sb_parts = getattr(res, 'spar_balsa_parts', None) or []
                if not sb_parts:
                    continue

                y_global = y_local
                filename = f"{prefix}Spar_Balsa_No.{i}_Y{y_global:.1f}mm.dxf"
                filepath = os.path.join(dir_path, filename)
                origin_pt = res[1] if hasattr(res, '__getitem__') else (0.0, 0.0)

                if all_in_one:
                    all_ys = [pt[1] for sb in sb_parts for pt in sb['exterior']]
                    local_min_y = min(all_ys)
                    local_max_y = max(all_ys)
                    if is_first:
                        offset_y = 0.0
                        is_first = False
                    else:
                        offset_y = current_y - gap_y - local_max_y + origin_pt[1]
                    offset = (0, offset_y)
                    current_y = local_min_y - origin_pt[1] + offset_y
                else:
                    offset = (0, 0)

                self._export_spar_balsa_dxf(filepath, sb_parts, origin=origin_pt, doc=doc, msp=msp, offset=offset)
                exported_count += 1

        if all_in_one and exported_count > 0:
            all_filepath = os.path.join(dir_path, f"{prefix}All_in_One.dxf")
            doc.saveas(all_filepath)
            
        return exported_count

    def _generate_rib_at_y(self, y_local, rib_index, thickness, is_carbon=False, te_cut_override=None, extrude_range_override=None):
        p_copy = self.p.copy()
        p_copy['tabs_active'] = False
        return self.engine.generate_rib_at_y(
            p_copy, y_local, rib_index, thickness, is_carbon, te_cut_override,
            extrude_range_override=extrude_range_override,
        )

    def _export_single_dxf(self, filepath, res, jig_pts=None, doc=None, msp=None, offset=(0,0), layer_flags=None):
        te_balsa_pts = getattr(res, 'te_balsa_pts', None)
        te_balsa_holes = getattr(res, 'te_balsa_holes', None)
        spar_balsa_parts = getattr(res, 'spar_balsa_parts', None)
        d_m = getattr(res, 'spar_hole_dia', self.p.get('spar_hole_dia', 0.0)) if len(res[2]) > 0 else -1.0
        d_f = self.p['front_spar_dia'] if len(res[6]) > 0 else -1.0
        hole_f2 = getattr(res, 'hole_f2', None)
        c_f2 = getattr(res, 'c_f2', None)
        d_f2 = float(self.p.get('front_spar2_dia', -1.0) or -1.0) if (hole_f2 is not None and len(hole_f2) > 0) else -1.0
        d_r = self.p['rear_spar_dia'] if len(res[4]) > 0 else -1.0
        if len(res[16]) >= 3 and len(res[15]) >= 2:
            pts_b1 = np.asarray(res[16], dtype=float)
            d_b1 = float(2.0 * np.mean(np.hypot(pts_b1[:, 0] - float(res[15][0]), pts_b1[:, 1] - float(res[15][1]))))
        else:
            d_b1 = self.p['root_bolt1'][2] if len(res[16]) > 0 else -1.0
        if len(res[18]) >= 3 and len(res[17]) >= 2:
            pts_b2 = np.asarray(res[18], dtype=float)
            d_b2 = float(2.0 * np.mean(np.hypot(pts_b2[:, 0] - float(res[17][0]), pts_b2[:, 1] - float(res[17][1]))))
        else:
            d_b2 = self.p['root_bolt2'][2] if len(res[18]) > 0 else -1.0
        self.engine.export_dxf(filepath, res[1], res[0], res[1], d_m, 
                               res[5], d_f, res[3], d_r, 
                               res[7], res[9], self.p['xbrace_dia'], res[13], res[14], 
                               res[15], d_b1, res[16], 
                               res[17], d_b2, res[18], res[19], res[22], res[23], 
                               jig_pts=jig_pts, doc=doc, msp=msp, offset=offset, layer_flags=layer_flags,
                               te_balsa_pts=te_balsa_pts, te_balsa_holes=te_balsa_holes,
                               hole_m=res[2], spar_balsa_parts=spar_balsa_parts,
                               c_f2=c_f2, d_f2=d_f2, hole_r=res[4],
                               chord_line=getattr(res, 'chord_line', None))

    def _export_te_balsa_dxf(self, filepath, te_balsa_pts, te_balsa_holes, origin=(0,0), doc=None, msp=None, offset=(0,0)):
        import ezdxf
        save_required = False
        if doc is None or msp is None:
            doc = ezdxf.new('R2010')
            msp = doc.modelspace()
            save_required = True

        if 'TE_BALSA' not in doc.layers:
            try:
                doc.layers.new(name='TE_BALSA', dxfattribs={'color': 3})
            except Exception:
                try:
                    doc.layers.add(name='TE_BALSA', color=3)
                except Exception:
                    pass

        origin_pt = (float(origin[0]), float(origin[1]))
        def shift_poly(poly):
            return [(float(pt[0] - origin_pt[0] + offset[0]), float(pt[1] - origin_pt[1] + offset[1])) for pt in poly]

        if te_balsa_pts is not None and len(te_balsa_pts) > 0:
            msp.add_lwpolyline(shift_poly(te_balsa_pts), close=True, dxfattribs={'layer': 'TE_BALSA'})
        if te_balsa_holes is not None:
            for bh in te_balsa_holes:
                if len(bh) > 0:
                    msp.add_lwpolyline(shift_poly(bh), close=True, dxfattribs={'layer': 'TE_BALSA'})

        if save_required:
            doc.saveas(filepath)

    def _export_spar_balsa_dxf(self, filepath, spar_balsa_parts, origin=(0,0), doc=None, msp=None, offset=(0,0)):
        import ezdxf
        save_required = False
        if doc is None or msp is None:
            doc = ezdxf.new('R2010')
            msp = doc.modelspace()
            save_required = True

        if 'SPAR_BALSA' not in doc.layers:
            try:
                doc.layers.new(name='SPAR_BALSA', dxfattribs={'color': 3})
            except Exception:
                try:
                    doc.layers.add(name='SPAR_BALSA', color=3)
                except Exception:
                    pass

        origin_pt = (float(origin[0]), float(origin[1]))
        def shift_poly(poly):
            return [(float(pt[0] - origin_pt[0] + offset[0]), float(pt[1] - origin_pt[1] + offset[1])) for pt in poly]

        for sb in spar_balsa_parts:
            ext = sb.get('exterior')
            if ext is not None and len(ext) >= 3:
                msp.add_lwpolyline(shift_poly(ext), close=True, dxfattribs={'layer': 'SPAR_BALSA'})
            for bh in sb.get('holes', []):
                if bh is not None and len(bh) >= 3:
                    msp.add_lwpolyline(shift_poly(bh), close=True, dxfattribs={'layer': 'SPAR_BALSA'})

        if save_required:
            doc.saveas(filepath)