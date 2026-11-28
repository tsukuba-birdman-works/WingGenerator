import os
import numpy as np

class WingDXFExporter:
    """
    UIから受け取ったパラメータを元に、翼全体のDXFファイルを一括で生成・保存するクラス。
    """
    def __init__(self, engine, params):
        self.engine = engine
        self.p = params

    def export_all_ribs(self, dir_path):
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
            'dxf_layer_jig_outline': self.p.get('dxf_layer_jig_outline', True)
        }
        selections = self.p.get('dxf_selections', {})
        has_selections = bool(selections)
        output_target = self.p.get('dxf_output_target', 'すべて')

        export_ribs = output_target in ('すべて', 'All', 'リブ', 'リブのみ', 'Ribs', 'Ribs only', 'リブ全種')
        export_carbon = output_target in ('すべて', 'All', 'リブ全種', 'カーボン', 'カーボンのみ', 'Carbon', 'Carbon only')
        export_jigs = output_target in ('すべて', 'All', 'ジグ', 'ジグのみ', 'Jigs', 'Jigs only')
        export_te_balsa = output_target in ('すべて', 'All', 'バルサ', 'バルサのみ', '後縁バルサ', 'TE Balsa')
        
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
        if export_ribs:
            for i, y_local in enumerate(self.p['y_positions']):
                key = f"rib___{i}"
                if has_selections and not selections.get(key, False):
                    continue
                    
                res = self._generate_rib_at_y(y_local, i, self.p['rib_thick'])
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
                    
                te_cut_override = self.p['te_cut'] if cconf.get('te', False) else 0.0
                res = self._generate_rib_at_y(y_local, idx, self.p['cr_thick'], is_carbon=True, te_cut_override=te_cut_override)
                
                y_global = y_local
                filename = f"{prefix}CarbonRib_{cconf['loc'].capitalize()}_{cconf['pos'].capitalize()}_Y{y_global:.1f}mm.dxf"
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
                            
                        y_local = jy
                        y_global = y_local
                        jig_pts = self.engine.generate_jig_at_y(self.p, y_local)
                        if jig_pts:
                            filename = f"{prefix}Jig_No.{j_idx}_Y{y_global:.1f}mm.dxf"
                            filepath = os.path.join(dir_path, filename)
                            
                            if all_in_one:
                                if jig_pts and len(jig_pts) > 0:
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

        # 4. 後縁バルサのエクスポート (TE Balsa)
        if self.p.get('te_balsa_act', False) and export_te_balsa:
            root_cr = any(c.get('loc') == 'root' and c.get('act') for c in self.p.get('carbon_rib_configs', []))
            tip_cr = any(c.get('loc') == 'tip' and c.get('act') for c in self.p.get('carbon_rib_configs', []))
            center_idx = int(np.argmin([abs(y) for y in self.p['y_positions']])) if is_center else 0

            for i, y_local in enumerate(self.p['y_positions']):
                key = f"te_balsa_{i}"
                if has_selections and not selections.get(key, False):
                    continue
                is_root = (i == center_idx) if is_center else (i == 0)
                is_tip = (i == 0 or i == len(self.p['y_positions']) - 1) if is_center else (i == len(self.p['y_positions']) - 1)
                if (is_root and root_cr) or (is_tip and tip_cr):
                    continue

                res = self._generate_rib_at_y(y_local, i, self.p['rib_thick'])
                te_balsa_pts = getattr(res, 'te_balsa_pts', None)
                if te_balsa_pts is None or len(te_balsa_pts) < 3:
                    continue
                te_balsa_holes = getattr(res, 'te_balsa_holes', None) or []

                y_global = y_local
                filename = f"{prefix}TE_Balsa_No.{i}_Y{y_global:.1f}mm.dxf"
                filepath = os.path.join(dir_path, filename)

                if all_in_one:
                    local_min_y = min(p[1] for p in te_balsa_pts)
                    local_max_y = max(p[1] for p in te_balsa_pts)
                    origin_pt = res[1] if hasattr(res, '__getitem__') else (0.0, 0.0)
                    if is_first:
                        offset_y = 0.0
                        is_first = False
                    else:
                        offset_y = current_y - gap_y - local_max_y + origin_pt[1]
                    offset = (0, offset_y)
                    current_y = local_min_y - origin_pt[1] + offset_y
                else:
                    offset = (0, 0)
                    origin_pt = res[1] if hasattr(res, '__getitem__') else (0.0, 0.0)

                self._export_te_balsa_dxf(filepath, te_balsa_pts, te_balsa_holes, origin=origin_pt, doc=doc, msp=msp, offset=offset)
                exported_count += 1

        if all_in_one and exported_count > 0:
            all_filepath = os.path.join(dir_path, f"{prefix}All_in_One.dxf")
            doc.saveas(all_filepath)
            
        return exported_count

    def _generate_rib_at_y(self, y_local, rib_index, thickness, is_carbon=False, te_cut_override=None):
        p_copy = self.p.copy()
        p_copy['tabs_active'] = False
        return self.engine.generate_rib_at_y(p_copy, y_local, rib_index, thickness, is_carbon, te_cut_override)

    def _export_single_dxf(self, filepath, res, jig_pts=None, doc=None, msp=None, offset=(0,0), layer_flags=None):
        te_balsa_pts = getattr(res, 'te_balsa_pts', None)
        te_balsa_holes = getattr(res, 'te_balsa_holes', None)
        d_m = getattr(res, 'spar_hole_dia', self.p.get('spar_hole_dia', 0.0)) if len(res[2]) > 0 else -1.0
        d_f = self.p['front_spar_dia'] if len(res[6]) > 0 else -1.0
        d_r = self.p['rear_spar_dia'] if len(res[4]) > 0 else -1.0
        d_b1 = self.p['root_bolt1'][2] if len(res[16]) > 0 else -1.0
        d_b2 = self.p['root_bolt2'][2] if len(res[18]) > 0 else -1.0
        self.engine.export_dxf(filepath, res[1], res[0], res[1], d_m, 
                               res[5], d_f, res[3], d_r, 
                               res[7], res[9], self.p['xbrace_dia'], res[13], res[14], 
                               res[15], d_b1, res[16], 
                               res[17], d_b2, res[18], res[19], res[22], res[23], 
                               jig_pts=jig_pts, doc=doc, msp=msp, offset=offset, layer_flags=layer_flags,
                               te_balsa_pts=te_balsa_pts, te_balsa_holes=te_balsa_holes)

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