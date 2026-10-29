import os
import logging
import numpy as np
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

class _AspectWarningFilter(logging.Filter):
    def filter(self, record):
        return "fixed data aspect with adjustable data limits" not in record.getMessage()

_aspect_filter = _AspectWarningFilter()
logging.getLogger('matplotlib.axes._base').addFilter(_aspect_filter)
logging.getLogger('matplotlib').addFilter(_aspect_filter)
from core.fea_engine import RibFEAEngine
from ui.fea_window import FEAWindow
from core.engine import RibGeneratorEngine, RibParameters, RibGenerationResult
from utils.config import ConfigHelper
from core.export_3d import Wing3DExporter, Wing3DBuilder
from core.export_dxf import WingDXFExporter
from ui.base_mode import BaseRibGeneratorGUI

# ==========================================
# 一括生成モードGUI
# ==========================================
class RibGeneratorGUI_Batch(BaseRibGeneratorGUI):

    def __init__(self, root):
        super().__init__(root)
        self.root.title("WingGenerator - Ver.1.0.0 (Batch Wing Mode)")
        self.root.geometry("1450x920")
        self.root.minsize(1200, 750)
        from core.engine import RibGeneratorEngine
        self.engine = RibGeneratorEngine()
        from ui.param_spec import BATCH_PARAMS
        from ui.ui_builder import ParameterManager, UIBuilder
        self.pm = ParameterManager(self, BATCH_PARAMS)
        self.ui_builder = UIBuilder(self.pm)
        self.str_vars = {}
        for name in ["A", "B", "C", "D", "E"]:
            import tkinter as tk
            self.str_vars[name] = {'active': tk.BooleanVar(value=False), 'plank_int': tk.BooleanVar(value=False), 'pos': tk.StringVar(), 'w': tk.StringVar(), 'd': tk.StringVar(), 'use_dxf': tk.BooleanVar(), 'dxf': tk.StringVar()}
        

        import tkinter as tk
        self.y_positions = []
        self.truss_angles_dict = {}
        self.current_rib_idx = tk.IntVar(value=0)
        self.local_truss_angle = tk.StringVar(value="60.0")
        self.last_warnings = []
        self.is_updating_ui = False
        self.preview_items = []
        self.user_zoomed = False
        self.saved_view_limits = None
        self._pan_start = None
        self._pan_xlim = None
        self._pan_ylim = None
        self._last_selected_rib_idx = None
        self.create_widgets()
        self.calculate_y_positions()

    def get_all_vars(self):
        v = self.pm.get_all_vars().copy()
        for name in ["A", "B", "C", "D", "E"]:
            for key in ['active', 'plank_int', 'pos', 'w', 'd', 'use_dxf', 'dxf']:
                v[f'str_{name}_{key}'] = self.str_vars[name][key]
        if hasattr(self, 'get_cam_vars'):
            v.update(self.get_cam_vars())
        return v

    def save_config(self):
        super().save_config("Batch")

    def _get_builder_params(self):
        """3DビルダーやDXFエクスポーターに渡すためのパラメータを辞書として収集・整理する"""

        import tkinter as tk
        xb_zones = []
        xb_offset = self.safe_float(getattr(self, 'xbrace_offset', tk.StringVar(value='0.0')))
        for s_var, e_var in [(self.xb_start_a, self.xb_end_a), (self.xb_start_b, self.xb_end_b), (self.xb_start_c, self.xb_end_c)]:
            try:
                s_str, e_str = s_var.get().strip(), e_var.get().strip()
                if s_str and e_str:
                    xb_zones.append((float(s_str), float(e_str), xb_offset))
            except Exception:
                pass

        # Joint Sleeves
        joint_sleeves = []
        for i in [1, 2]:
            act_var = getattr(self, f'js{i}_act', tk.BooleanVar(value=False))
            if act_var.get():
                joint_sleeves.append({
                    'type': getattr(self, f'js{i}_type', tk.StringVar(value='Foam+Cap')).get(),
                    'start': self.safe_float(getattr(self, f'js{i}_start')),
                    'end': self.safe_float(getattr(self, f'js{i}_end')),
                    'out_dia': self.safe_float(getattr(self, f'js{i}_out_dia')),
                    't1': self.safe_float(getattr(self, f'js{i}_t1')),
                    't2': self.safe_float(getattr(self, f'js{i}_t2')),
                })

        # Connectors
        connectors = []
        for y_v, t_v in zip([self.conn1_y, self.conn2_y, self.conn3_y, self.conn4_y], 
                            [self.conn1_type, self.conn2_type, self.conn3_type, self.conn4_type]):
            y_str = y_v.get().strip()
            if y_str:
                try: connectors.append((float(y_str), t_v.get().strip()))
                except ValueError: pass

        # Carbon Rib Configs
        carbon_rib_configs = [
            {'loc': 'root', 'pos': 'inner', 'idx': 0, 'act': getattr(self, 'cr_root_in_act', tk.BooleanVar(value=False)).get(), 'te': True},
            {'loc': 'root', 'pos': 'outer', 'idx': 0, 'act': getattr(self, 'cr_root_out_act', tk.BooleanVar(value=False)).get(), 'te': getattr(self, 'cr_root_out_te', tk.BooleanVar(value=False)).get()},
            {'loc': 'tip', 'pos': 'inner', 'idx': len(self.y_positions)-1, 'act': getattr(self, 'cr_tip_in_act', tk.BooleanVar(value=False)).get(), 'te': True},
            {'loc': 'tip', 'pos': 'outer', 'idx': len(self.y_positions)-1, 'act': getattr(self, 'cr_tip_out_act', tk.BooleanVar(value=False)).get(), 'te': getattr(self, 'cr_tip_out_te', tk.BooleanVar(value=False)).get()},
        ]

        # Diagonal Spars
        diag1_ym, diag1_yr = self.safe_float(self.diag1_y_main), self.safe_float(self.diag1_y_rear)
        diag2_ym, diag2_yr = self.safe_float(self.diag2_y_main), self.safe_float(self.diag2_y_rear)

        # Tab Support params handling for compatibility
        truss_tab_width = self.safe_float(self.truss_tab_width, 4.0)
        ms_tab_w = self.safe_float(self.main_spar_support_w, 4.0) if hasattr(self, 'main_spar_support_w') else 4.0
        ms_tab_d = self.safe_float(self.main_spar_support_h, 10.0) if hasattr(self, 'main_spar_support_h') else 10.0
        ms_tab_thick = self.safe_float(self.main_spar_support_thick, 3.0) if hasattr(self, 'main_spar_support_thick') else 3.0
        
        wing_name = getattr(self, 'wing_name', tk.StringVar(value='')).get().strip().replace('/', '_').replace('\\', '_')

        return {
            'file1': os.path.abspath(self.file1_path.get()) if self.file1_path.get() else '', 
            'file2': os.path.abspath(self.file2_path.get()) if self.file2_path.get() else '', 
            'y_positions': self.y_positions,
            'truss_angles_dict': getattr(self, 'truss_angles_dict', {}), 'stringers_data': getattr(self, 'get_stringers_data', lambda: [])(),
            'wing_type': getattr(self, 'wing_type', tk.StringVar(value="Linear")).get(),
            'wing_name': wing_name,
            **{k: self.safe_float(getattr(self, k)) for k in ['joint_length', 'wing_span', 'chord_root', 'chord_tip', 'spar_pos_root', 'spar_pos_tip', 'washout_root', 'washout_tip', 'base_aoa', 'plank_start', 'plank_end', 'plank_thick', 'plank_part_start', 'plank_part_end', 'te_cut', 'te_overlap', 'beam_width', 'edge_beam_width', 'margin_spar', 'margin_bolt', 'margin_outer', 'margin_outer_edge', 'base_truss_angle', 'truss_fillet', 'min_hole_dia', 'xbrace_offset', 'rib_thick', 'cr_thick', 'te_cap_thick', 'rc1_start', 'rc1_end', 'rc1_thick', 'rc1_width', 'rc2_start', 'rc2_end', 'rc2_thick', 'rc2_width', 'te_balsa_start', 'te_balsa_end', 'te_balsa_thick', 'le_interp_range', 'le_interp_divisions'] if hasattr(self, k)},
            **{k: self.safe_float(getattr(self, k), default=None) for k in ['front_spar_dx', 'front_spar_dy', 'front_spar_dx_root', 'front_spar_dy_root', 'front_spar_dx_tip', 'front_spar_dy_tip', 'rear_spar_dx_root', 'rear_spar_dy_root', 'rear_spar_dx_tip', 'rear_spar_dy_tip', 'rear_spar_dx', 'rear_spar_dy'] if hasattr(self, k)},
            **{k: self.safe_float(getattr(self, k), default=-1.0) for k in ['spar_hole_dia', 'spar_hole_dv', 'front_spar_dia', 'rear_spar_dia', 'xbrace_dia', 'xbrace_wire_dia'] if hasattr(self, k)},
            **{k: self.safe_int(getattr(self, k)) for k in ['truss_front_n', 'truss_rear_n'] if hasattr(self, k)},
            **{k: self.pm.vars[k].get() for k in ['safe_margin_var', 'truss_scale_front', 'truss_scale_rear', 'te_cap_uf_act', 'te_cap_lf_act', 'te_cap_ur_act', 'te_cap_lr_act', 'rc1_act', 'rc2_act', 'te_balsa_act', 'diag1_active', 'diag2_active', 'jig_y_positions', 'jig_base_height', 'jig_base_thickness', 'jig_wall_thickness', 'jig_pillar_angle', 'jig_te_stopper_height', 'jig_slot_interval', 'jig_slot_width', 'jig_slot_depth', 'dxf_layer_rib_outline', 'dxf_layer_holes', 'dxf_layer_truss', 'dxf_layer_plank', 'dxf_layer_te_part', 'dxf_layer_te_balsa', 'dxf_layer_jig_outline', 'dxf_all_in_one', 'le_interp_active', 'rear_spar_cutoff_act', 'cr_root_in_act', 'cr_root_out_act', 'cr_tip_in_act', 'cr_tip_out_act'] if k in self.pm.vars},
            **{k: float(self.pm.vars[k].get()) for k in ['rear_spar_cutoff_start', 'rear_spar_main_conn'] if k in self.pm.vars and str(self.pm.vars[k].get()).replace('.', '', 1).isdigit()},
            'dxf_selections': {k: v.get() for k, v in getattr(self, 'dxf_selection_vars', {}).items()},
            'cnc_selections': {k: v.get() for k, v in getattr(self, 'cnc_selection_vars', {}).items()},
            **{k: getattr(self, k).get() for k in ['export_main_spar', 'export_front_spar', 'export_rear_spar', 'export_plank', 'export_te', 'export_connectors', 'export_stringers', 'export_xbrace_wires', 'export_diag_spars', 'export_carbon_ribs', 'export_te_caps', 'export_rib_caps', 'export_te_balsa', 'export_film', 'export_joint_sleeves'] if hasattr(self, k)},
            **{f'mat_{k}': getattr(self, f'mat_{k}').get() for k in ['ribs', 'main_spar', 'front_spar', 'rear_spar', 'plank', 'te', 'connectors', 'stringers', 'xbrace_wires', 'diag_spars', 'carbon_ribs', 'te_caps', 'rib_caps', 'te_balsa', 'film', 'js_cap', 'js_foam', 'js_skin'] if hasattr(self, f'mat_{k}')},
            'main_spar_inner_dia': self.safe_float(self.main_spar_inner_dia),
            'front_spar_inner_dia': self.safe_float(self.front_spar_inner_dia),
            'rear_spar_inner_dia': self.safe_float(self.rear_spar_inner_dia),
            'xbrace_wire_dia': getattr(self, 'safe_float')(getattr(self, 'xbrace_wire_dia', tk.StringVar(value="28.0"))),
            'bolt_spacer_inner_dia': self.safe_float(getattr(self, 'bolt_spacer_inner_dia', tk.StringVar(value="4.0"))),
            'bolt_spacer_length': self.safe_float(getattr(self, 'bolt_spacer_length', tk.StringVar(value="10.0"))),
            'root_bolt1': (self.safe_float(self.root_bolt1_dx, default=None), self.safe_float(self.root_bolt1_dy, default=None), self.safe_float(self.root_bolt1_dia, default=-1.0)) if hasattr(self, 'root_bolt1_dx') else (0,0,-1.0),
            'root_bolt2': (self.safe_float(self.root_bolt2_dx, default=None), self.safe_float(self.root_bolt2_dy, default=None), self.safe_float(self.root_bolt2_dia, default=-1.0)) if hasattr(self, 'root_bolt2_dx') else (0,0,-1.0),
            'tip_bolt1': (self.safe_float(self.tip_bolt1_dx, default=None), self.safe_float(self.tip_bolt1_dy, default=None), self.safe_float(self.tip_bolt1_dia, default=-1.0)) if hasattr(self, 'tip_bolt1_dx') else (0,0,-1.0),
            'tip_bolt2': (self.safe_float(self.tip_bolt2_dx, default=None), self.safe_float(self.tip_bolt2_dy, default=None), self.safe_float(self.tip_bolt2_dia, default=-1.0)) if hasattr(self, 'tip_bolt2_dx') else (0,0,-1.0),
            'xb_zones': xb_zones, 'connectors': connectors, 'carbon_rib_configs': carbon_rib_configs, 'joint_sleeves': joint_sleeves,
            'diag1_y_main': diag1_ym, 'diag1_y_rear': diag1_yr, 'diag1_range': (min(diag1_ym, diag1_yr), max(diag1_ym, diag1_yr)) if abs(diag1_yr - diag1_ym) > 1e-5 else (-1,-1),
            'diag2_y_main': diag2_ym, 'diag2_y_rear': diag2_yr, 'diag2_range': (min(diag2_ym, diag2_yr), max(diag2_ym, diag2_yr)) if abs(diag2_yr - diag2_ym) > 1e-5 else (-1,-1),
            'te_cap_uf_w': getattr(self, 'safe_float')(getattr(self, 'te_cap_uf_w', tk.StringVar(value="0.0"))), 
            'te_cap_lf_w': getattr(self, 'safe_float')(getattr(self, 'te_cap_lf_w', tk.StringVar(value="0.0"))),
            'te_cap_ur_w': getattr(self, 'safe_float')(getattr(self, 'te_cap_ur_w', tk.StringVar(value="0.0"))),
            'te_cap_lr_w': getattr(self, 'safe_float')(getattr(self, 'te_cap_lr_w', tk.StringVar(value="0.0"))),
            'tabs_active': getattr(self, 'tabs_active', tk.BooleanVar(value=False)).get(),
            'truss_tab_width': truss_tab_width,
            'main_spar_support_w': ms_tab_w,
            'main_spar_support_h': ms_tab_d,
            'main_spar_support_thick': ms_tab_thick,
            'tab_thickness': getattr(self, 'safe_float')(getattr(self, 'tab_thickness', tk.StringVar(value="3.0")), 3.0),
            'outer_tab_width': getattr(self, 'safe_float')(getattr(self, 'outer_tab_width', tk.StringVar(value="6.0")), 6.0),
            'outer_tab_interval': getattr(self, 'safe_float')(getattr(self, 'outer_tab_interval', tk.StringVar(value="100.0")), 100.0),
            'tab_angle_deg': getattr(self, 'safe_float')(getattr(self, 'tab_angle_deg', tk.StringVar(value="45.0")), 45.0),
            'tab_exclusion_stringer': getattr(self, 'safe_float')(getattr(self, 'tab_exclusion_stringer', tk.StringVar(value="10.0")), 10.0),
            'tab_exclusion_le_te': getattr(self, 'safe_float')(getattr(self, 'tab_exclusion_le_te', tk.StringVar(value="30.0")), 30.0),
            'cam_tool_dia': getattr(self, 'safe_float')(getattr(self, 'cam_tool_dia', tk.StringVar(value="2.0")), 2.0),
            'cam_mat_thick': getattr(self, 'safe_float')(getattr(self, 'cam_mat_thick', tk.StringVar(value="10.0")), 10.0),
            'cam_safe_z': getattr(self, 'safe_float')(getattr(self, 'cam_safe_z', tk.StringVar(value="5.0")), 5.0),
            'cam_feed_rate': getattr(self, 'safe_float')(getattr(self, 'cam_feed_rate', tk.StringVar(value="2000")), 2000.0),
            'cam_spindle_speed': getattr(self, 'safe_float')(getattr(self, 'cam_spindle_speed', tk.StringVar(value="12000")), 12000.0),
            'cam_extra_depth': getattr(self, 'safe_float')(getattr(self, 'cam_extra_depth', tk.StringVar(value="0.5")), 0.5),
            'cam_milling_dir': getattr(self, 'cam_milling_dir', tk.StringVar(value="Conventional (Outer CW)")).get(),
            'spar_bridge_padding': getattr(self, 'safe_float')(getattr(self, 'spar_bridge_padding', tk.StringVar(value="0.5")), 0.5),
            'spar_bridge_thickness': getattr(self, 'safe_float')(getattr(self, 'spar_bridge_thickness', tk.StringVar(value="3.0")), 3.0),
        }

    def create_widgets(self):
        import tkinter as tk
        from tkinter import ttk
        
        main_pane = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        main_pane.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        # Left side: Options Notebook
        left_frame = ttk.Frame(main_pane, width=540)
        main_pane.add(left_frame, weight=0)

        notebook = ttk.Notebook(left_frame)
        notebook.pack(fill=tk.BOTH, expand=True)
        
        self.ui_builder.build_tabs(notebook, self.pm)
        
        # Append custom panels
        self.create_stringers_ui(self.pm.obj.tabs_frames['プランク・後縁'])
        if hasattr(self, 'create_cam_ui'):
            self.create_cam_ui(notebook)
            

        

        if '翼全体' in self.pm.obj.tabs_frames:
            ttk.Button(self.pm.obj.tabs_frames['翼全体'], text="Generate Positions", command=self.calculate_y_positions).pack(fill=tk.X, padx=10, pady=5)

        if 'Xブレース' in self.pm.obj.groups_frames:
            ttk.Button(self.pm.obj.groups_frames['Xブレース'], text="自動設定", command=self.auto_set_xbrace_zones).grid(row=99, column=0, columnspan=4, pady=5)
            
        if 'CNC' in self.pm.obj.tabs_frames:
            self.create_cnc_selection_ui(self.pm.obj.tabs_frames['CNC'])
            ttk.Button(self.pm.obj.tabs_frames['CNC'], text="Export G-Code", command=self.export_gcode_all).pack(fill=tk.X, padx=10, pady=5)
            
        if 'Foam' in self.pm.obj.tabs_frames:
            f_tab = self.pm.obj.tabs_frames['Foam']
            lf = ttk.LabelFrame(f_tab, text="切り出し範囲")
            lf.pack(fill=tk.X, padx=10, pady=5)
            
            ttk.Label(lf, text="開始リブ:").grid(row=0, column=0, padx=5, pady=2, sticky="e")
            self.combo_foam_start = ttk.Combobox(lf, state="readonly", width=25)
            self.combo_foam_start.grid(row=0, column=1, padx=5, pady=2, sticky="w")
            
            ttk.Label(lf, text="終了リブ:").grid(row=1, column=0, padx=5, pady=2, sticky="e")
            self.combo_foam_end = ttk.Combobox(lf, state="readonly", width=25)
            self.combo_foam_end.grid(row=1, column=1, padx=5, pady=2, sticky="w")
            
            ttk.Button(f_tab, text="Foam CAMを開く (Tkinter)", command=self.open_in_foam_cam).pack(fill=tk.X, padx=10, pady=5)
            ttk.Button(f_tab, text="Foam CAMを開く (PySide6 実験版)", command=self.open_in_foam_cam_pyside).pack(fill=tk.X, padx=10, pady=5)
            
        if 'DXF' in self.pm.obj.tabs_frames:
            self.create_dxf_selection_ui(self.pm.obj.tabs_frames['DXF'])
            ttk.Button(self.pm.obj.tabs_frames['DXF'], text="Export DXF", command=self.export_dxf).pack(fill=tk.X, padx=10, pady=5)

        # Add Export Buttons to Export3D tab
        if 'Export3D' in self.pm.obj.tabs_frames:
            ttk.Button(self.pm.obj.tabs_frames['Export3D'], text="Export 3D Models (GLB)", command=self.export_obj).pack(fill=tk.X, padx=10, pady=5)
            ttk.Button(self.pm.obj.tabs_frames['Export3D'], text="Export Weight Report (Tkinter)", command=self.open_weight_window).pack(fill=tk.X, padx=10, pady=5)
            ttk.Button(self.pm.obj.tabs_frames['Export3D'], text="Export Weight Report (PySide6 実験版)", command=self.open_weight_window_pyside).pack(fill=tk.X, padx=10, pady=5)
            
        # Add Load/Save config to top of left_frame
        f_top = ttk.Frame(left_frame)
        f_top.pack(fill=tk.X, side=tk.TOP, before=notebook)
        ttk.Button(f_top, text="Load Config", command=self.load_config).pack(side=tk.LEFT, expand=True, fill=tk.X)
        ttk.Button(f_top, text="Save Config", command=self.save_config).pack(side=tk.LEFT, expand=True, fill=tk.X)

        # Right side: Preview
        right_frame = ttk.Frame(main_pane)
        main_pane.add(right_frame, weight=1)

        lf_preview = ttk.LabelFrame(right_frame, text="Rib Preview")
        lf_preview.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        
        control_frame = ttk.Frame(lf_preview)
        control_frame.pack(fill=tk.X, padx=5, pady=5)
        
        ttk.Label(control_frame, text="Select Rib:").pack(side=tk.LEFT, padx=5)
        self.combo_rib = ttk.Combobox(control_frame, state="readonly", width=30)
        self.combo_rib.pack(side=tk.LEFT, padx=5, fill=tk.X, expand=True)
        self.combo_rib.bind("<<ComboboxSelected>>", self.on_rib_select_fast)

        ttk.Label(control_frame, text="View:").pack(side=tk.LEFT, padx=(6, 2))
        self.preview_mode_var = tk.StringVar(value="Auto (Tab)")
        self.combo_preview_mode = ttk.Combobox(control_frame, textvariable=self.preview_mode_var,
                                               values=["Auto (Tab)", "Standard", "Tabs & Supports", "CNC Toolpath"],
                                               state="readonly", width=14)
        self.combo_preview_mode.pack(side=tk.LEFT, padx=2)
        self.combo_preview_mode.bind("<<ComboboxSelected>>", lambda e: self.update_preview_full())
        
        ttk.Button(control_frame, text="Generate ALL", command=lambda: self.update_preview_full()).pack(side=tk.LEFT, padx=5)
        ttk.Button(control_frame, text="Run FEA", command=self.open_fea_window).pack(side=tk.LEFT, padx=5)
        
        angle_frame = ttk.Frame(lf_preview)
        angle_frame.pack(fill=tk.X, padx=5, pady=3)
        ttk.Label(angle_frame, text="Local Angle Override:").pack(side=tk.LEFT, padx=5)
        ttk.Entry(angle_frame, textvariable=self.local_truss_angle, width=10).pack(side=tk.LEFT, padx=5)
        ttk.Button(angle_frame, text="Apply Local Angle", command=self.apply_local_angle_full).pack(side=tk.LEFT, padx=5)

        ttk.Separator(angle_frame, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=8, pady=2)
        ttk.Label(angle_frame, text="Zoom:").pack(side=tk.LEFT, padx=(2, 2))
        ttk.Button(angle_frame, text="＋", width=3, command=self.zoom_in).pack(side=tk.LEFT, padx=1)
        ttk.Button(angle_frame, text="－", width=3, command=self.zoom_out).pack(side=tk.LEFT, padx=1)
        ttk.Button(angle_frame, text="Reset View", command=self.reset_view).pack(side=tk.LEFT, padx=3)
        ttk.Label(angle_frame, text="(Wheel: Zoom | Right/Shift-drag: Pan | Dbl-click: Reset)", font=("", 8), foreground="gray").pack(side=tk.LEFT, padx=4)
        
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        self.fig = Figure(figsize=(7, 6), dpi=100)
        self.ax = self.fig.add_subplot(111)
        self.canvas = FigureCanvasTkAgg(self.fig, master=lf_preview)
        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)

        self.canvas.mpl_connect('scroll_event', self.on_canvas_scroll)
        self.canvas.mpl_connect('button_press_event', self.on_canvas_press)
        self.canvas.mpl_connect('motion_notify_event', self.on_canvas_drag)
        self.canvas.mpl_connect('button_release_event', self.on_canvas_release)
        
        for name, var in self.pm.vars.items():
            if hasattr(var, 'trace_add'):
                try:
                    var.trace_add("write", lambda *args: self.update_preview_fast())
                except: pass

        if hasattr(self, 'str_vars'):
            for d in self.str_vars.values():
                for var in d.values():
                    if hasattr(var, 'trace_add'):
                        try:
                            var.trace_add("write", lambda *args: self.update_preview_fast())
                        except: pass

        if hasattr(self, 'get_cam_vars'):
            for var in self.get_cam_vars().values():
                if hasattr(var, 'trace_add'):
                    try:
                        var.trace_add("write", lambda *args: self.update_preview_fast())
                    except: pass

        self.active_tab_name = ""

        def _on_tab_changed(e):
            if not hasattr(self, 'combo_rib'): return
            current_tab_id = e.widget.select()
            current_tab_name = e.widget.tab(current_tab_id, "text")
            self.active_tab_name = current_tab_name
            prev_tab = getattr(self, '_prev_tab_name', None)
            
            # Track relevant params for calculating positions
            jig_val = self.pm.vars.get('jig_y_positions').get() if 'jig_y_positions' in self.pm.vars else ''
            cr_states = (
                getattr(self, 'cr_root_in_act', tk.BooleanVar(value=False)).get(),
                getattr(self, 'cr_root_out_act', tk.BooleanVar(value=False)).get(),
                getattr(self, 'cr_tip_in_act', tk.BooleanVar(value=False)).get(),
                getattr(self, 'cr_tip_out_act', tk.BooleanVar(value=False)).get(),
            )
            curr_p = (
                self.safe_float(self.wing_span),
                self.safe_float(self.rib_interval),
                self.safe_float(self.joint_length),
                jig_val,
                cr_states
            )
            last_p = getattr(self, '_last_calc_params', None)
            
            # Recalculate if params changed upon tab switch
            if last_p != curr_p:
                self.calculate_y_positions()
                self._last_calc_params = curr_p
                self.update_preview_full()
            elif prev_tab != current_tab_name:
                self.update_preview_fast()
            
            self._prev_tab_name = current_tab_name

        notebook.bind("<<NotebookTabChanged>>", _on_tab_changed)

    def browse_file(self, var, is_dxf=False):
        super().browse_file(var, is_dxf)
        self.update_preview_full()

    def calculate_y_positions(self):
        if getattr(self, 'is_updating_ui', False): return
        try:
            span, interval, joint = self.safe_float(self.wing_span), self.safe_float(self.rib_interval), self.safe_float(self.joint_length)
            if span <= 0 or interval <= 0: self.y_positions, self.combo_rib['values'] = [], []; return
            
            y_pos = []
            rem = span % interval
            if rem < 1e-3 or abs(interval - rem) < 1e-3: y_pos = list(np.arange(0, span + 1e-3, interval))
            else:
                edge = (rem + interval) / 2.0; y_pos.append(0.0)
                if span > edge:
                    y_pos.append(edge); curr = edge
                    while curr + interval < span - edge + 1e-3: curr += interval; y_pos.append(curr)
                if abs(y_pos[-1] - span) > 1e-3: y_pos.append(span)
                    
            self.y_positions = y_pos
            
            items = []
            for i, y in enumerate(self.y_positions):
                items.append({'type': 'rib', 'idx': i, 'y_local': y, 'label': f"Rib {i} (Y={y + joint:.1f}mm)"})
                
            if self.cr_root_in_act.get() and len(self.y_positions) > 0: items.append({'type': 'carbon', 'loc': 'root', 'pos': 'inner', 'idx': 0, 'y_local': self.y_positions[0], 'label': f"C-Rib Root Inner (Y={self.y_positions[0] + joint:.1f}mm)"})
            if self.cr_root_out_act.get() and len(self.y_positions) > 0: items.append({'type': 'carbon', 'loc': 'root', 'pos': 'outer', 'idx': 0, 'y_local': self.y_positions[0], 'label': f"C-Rib Root Outer (Y={self.y_positions[0] + joint:.1f}mm)"})
            if self.cr_tip_in_act.get() and len(self.y_positions) > 0: items.append({'type': 'carbon', 'loc': 'tip', 'pos': 'inner', 'idx': len(self.y_positions)-1, 'y_local': self.y_positions[-1], 'label': f"C-Rib Tip Inner (Y={self.y_positions[-1] + joint:.1f}mm)"})
            if self.cr_tip_out_act.get() and len(self.y_positions) > 0: items.append({'type': 'carbon', 'loc': 'tip', 'pos': 'outer', 'idx': len(self.y_positions)-1, 'y_local': self.y_positions[-1], 'label': f"C-Rib Tip Outer (Y={self.y_positions[-1] + joint:.1f}mm)"})

            # Add TE Balsa items if active
            te_balsa_active = self.pm.vars.get('te_balsa_act').get() if 'te_balsa_act' in self.pm.vars else False
            if te_balsa_active and len(self.y_positions) > 0:
                root_cr = self.cr_root_in_act.get() or self.cr_root_out_act.get()
                tip_cr = self.cr_tip_in_act.get() or self.cr_tip_out_act.get()
                for i, y in enumerate(self.y_positions):
                    is_root = (i == 0)
                    is_tip = (i == len(self.y_positions) - 1)
                    if (is_root and root_cr) or (is_tip and tip_cr):
                        continue
                    items.append({'type': 'te_balsa', 'idx': i, 'y_local': y, 'label': f"TE Balsa {i} (Y={y + joint:.1f}mm)"})
            
            
            try:
                jig_str = self.pm.vars.get('jig_y_positions').get() if 'jig_y_positions' in self.pm.vars else ''
                if jig_str:
                    jigs = [float(v.strip()) for v in jig_str.split(',') if v.strip()]
                    for j_idx, jy in enumerate(jigs):
                        # Find closest rib index (or just assign a dummy idx)
                        # We use idx to get truss_angles_dict.
                        # It's better to find closest rib index to use its truss angle.
                        closest_idx = 0
                        min_dist = 99999
                        for r_idx, ry in enumerate(self.y_positions):
                            if abs(ry - jy) < min_dist:
                                min_dist = abs(ry - jy)
                                closest_idx = r_idx
                        items.append({'type': 'jig', 'idx': closest_idx, 'jig_idx': j_idx, 'y_local': jy, 'label': f"Jig {j_idx} (Y={jy + joint:.1f}mm)"})
            except Exception as e: print("Jig preview extraction error:", e)

            self.preview_items = items
            c_values = [item['label'] for item in items]
            self.combo_rib['values'] = c_values
            
            if hasattr(self, 'combo_foam_start'):
                rib_only_values = [item['label'] for item in items if item['type'] == 'rib']
                self.combo_foam_start['values'] = rib_only_values
                self.combo_foam_end['values'] = rib_only_values
                if rib_only_values:
                    if self.combo_foam_start.current() < 0: self.combo_foam_start.current(0)
                    if self.combo_foam_end.current() < 0: self.combo_foam_end.current(len(rib_only_values)-1)
            
            if len(c_values) > 0:
                current = self.current_rib_idx.get()
                if current >= len(c_values): current = len(c_values) - 1
                self.combo_rib.current(current); self.current_rib_idx.set(current)
                    
            self.on_rib_select_fast(None)
            self.update_dxf_selection_ui()
            self.update_cnc_selection_ui()
        except Exception: pass

    def create_dxf_selection_ui(self, parent):
        import tkinter as tk
        from tkinter import ttk
        
        frame = ttk.LabelFrame(parent, text="Rib/Jig Export Selection")
        frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        # Select/Deselect All Buttons
        btn_frame = tk.Frame(frame)
        btn_frame.pack(fill=tk.X, padx=5, pady=2)
        ttk.Button(btn_frame, text="Select All", command=lambda: self._set_all_dxf_selection(True)).pack(side="left", padx=2)
        ttk.Button(btn_frame, text="Deselect All", command=lambda: self._set_all_dxf_selection(False)).pack(side="left", padx=2)
        
        canvas = tk.Canvas(frame)
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        self.dxf_scrollable_frame = ttk.Frame(canvas)
        
        self.dxf_scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(
                scrollregion=canvas.bbox("all")
            )
        )
        
        canvas.create_window((0, 0), window=self.dxf_scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        
        self.dxf_selection_vars = {}

    def _set_all_dxf_selection(self, state):
        for var in self.dxf_selection_vars.values():
            var.set(state)
        
    def update_dxf_selection_ui(self):
        import tkinter as tk
        from tkinter import ttk
        if not hasattr(self, 'dxf_scrollable_frame'): return
        
        for widget in self.dxf_scrollable_frame.winfo_children():
            widget.destroy()
            
        prev_selections = {k: v.get() for k, v in self.dxf_selection_vars.items()}
        self.dxf_selection_vars.clear()
        
        if hasattr(self, 'preview_items'):
            for item in self.preview_items:
                if item['type'] == 'jig':
                    key = f"jig_{item['jig_idx']}"
                elif item['type'] == 'carbon':
                    key = f"carbon_{item['loc']}_{item['pos']}_{item['idx']}"
                else:
                    key = f"rib___{item['idx']}"
                var = tk.BooleanVar(value=prev_selections.get(key, True))
                self.dxf_selection_vars[key] = var
                ttk.Checkbutton(self.dxf_scrollable_frame, text=item['label'], variable=var).pack(anchor="w", padx=5)

    def create_cnc_selection_ui(self, parent):
        import tkinter as tk
        from tkinter import ttk

        frame = ttk.LabelFrame(parent, text="Rib/Jig CNC Export Selection")
        frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        # Select/Deselect All Buttons
        btn_frame = tk.Frame(frame)
        btn_frame.pack(fill=tk.X, padx=5, pady=2)
        ttk.Button(btn_frame, text="Select All", command=lambda: self._set_all_cnc_selection(True)).pack(side="left", padx=2)
        ttk.Button(btn_frame, text="Deselect All", command=lambda: self._set_all_cnc_selection(False)).pack(side="left", padx=2)

        canvas = tk.Canvas(frame)
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        self.cnc_scrollable_frame = ttk.Frame(canvas)

        self.cnc_scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(
                scrollregion=canvas.bbox("all")
            )
        )

        canvas.create_window((0, 0), window=self.cnc_scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)

        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self.cnc_selection_vars = {}

    def _set_all_cnc_selection(self, state):
        for var in self.cnc_selection_vars.values():
            var.set(state)

    def update_cnc_selection_ui(self):
        import tkinter as tk
        from tkinter import ttk
        if not hasattr(self, 'cnc_scrollable_frame'): return

        for widget in self.cnc_scrollable_frame.winfo_children():
            widget.destroy()

        prev_selections = {k: v.get() for k, v in self.cnc_selection_vars.items()}
        self.cnc_selection_vars.clear()

        if hasattr(self, 'preview_items'):
            for item in self.preview_items:
                if item['type'] == 'jig':
                    key = f"jig_{item['jig_idx']}"
                elif item['type'] == 'carbon':
                    key = f"carbon_{item['loc']}_{item['pos']}_{item['idx']}"
                elif item['type'] == 'te_balsa':
                    key = f"te_balsa_{item['idx']}"
                else:
                    key = f"rib___{item['idx']}"
                var = tk.BooleanVar(value=prev_selections.get(key, True))
                self.cnc_selection_vars[key] = var
                ttk.Checkbutton(self.cnc_scrollable_frame, text=item['label'], variable=var).pack(anchor="w", padx=5)

    def open_in_foam_cam(self):
        idx_start = self.combo_foam_start.current()
        idx_end = self.combo_foam_end.current()
        if idx_start < 0 or idx_end < 0: return messagebox.showerror("Error", "Please select valid start and end ribs.")
        if not self.file1_path.get() or not self.file2_path.get(): return messagebox.showerror("Error", "Please load Airfoil profiles first.")
        
        target = self.foam_target.get()
        
        def get_poly(idx):
            y_local = self.y_positions[idx]
            t_rib = self.safe_float(self.rib_thick)
            p = self._get_builder_params()
            p['fast_mode'] = True
            res = self.engine.generate_rib_at_y(p, y_local, idx, t_rib)
            poly = res.plank_poly_rot if target == "Plank" else res.te_part_coords
            return poly, res.c_m

        try:
            poly1, c_m1 = get_poly(idx_start)
            poly2, c_m2 = get_poly(idx_end)
            
            if len(poly1) == 0 or len(poly2) == 0:
                messagebox.showerror("Error", f"Could not extract {target} polygon. Ensure its settings (Thickness/TE Cut) are configured.")
                return
                
            if idx_start <= idx_end:
                poly_root, c_m_root, poly_tip, c_m_tip = poly1, c_m1, poly2, c_m2
            else:
                poly_root, c_m_root, poly_tip, c_m_tip = poly2, c_m2, poly1, c_m1
                idx_start, idx_end = idx_end, idx_start
                
            temp_root = os.path.abspath(f"temp_foam_{target.replace(' ', '')}_Root.dxf")
            temp_tip = os.path.abspath(f"temp_foam_{target.replace(' ', '')}_Tip.dxf")
            
            self.engine.export_single_poly_dxf(temp_root, poly_root, c_m_root)
            self.engine.export_single_poly_dxf(temp_tip, poly_tip, c_m_tip)

            temp_center = None
            use_simplify_te = False
            if target == "TE Part":
                use_simplify_te = getattr(self, 'foam_simplify_te', tk.BooleanVar(value=True)).get()
                y_center = (self.y_positions[idx_start] + self.y_positions[idx_end]) / 2.0
                closest_idx = int(np.argmin([abs(y - y_center) for y in self.y_positions]))
                t_rib = self.safe_float(self.rib_thick)
                p = self._get_builder_params()
                p['fast_mode'] = True
                res_center = self.engine.generate_rib_at_y(p, y_center, closest_idx, t_rib)
                poly_center = res_center.te_part_coords
                c_m_center = res_center.c_m
                if len(poly_center) > 0:
                    temp_center = os.path.abspath(f"temp_foam_{target.replace(' ', '')}_Center.dxf")
                    self.engine.export_single_poly_dxf(temp_center, poly_center, c_m_center)
            
            calc_width = abs(self.y_positions[idx_end] - self.y_positions[idx_start])
            if calc_width < 1.0: calc_width = 910.0
            
            from ui.foam_mode import FoamCutterGUI
            top = tk.Toplevel(self.root)
            
            t_thick = self.safe_float(self.plank_thick) if target == "Plank" else self.safe_float(self.rib_thick)
            use_custom_plank = getattr(self, 'foam_custom_plank_path', tk.BooleanVar(value=True)).get() if target == "Plank" else False
            
            root_f = temp_center if (use_simplify_te and temp_center) else temp_root
            tip_f = temp_center if (use_simplify_te and temp_center) else temp_tip

            FoamCutterGUI(
                top, 
                root_file=root_f, tip_file=tip_f, block_width=calc_width, wing_type=self.wing_type.get(),
                target_type=target, target_thickness=t_thick,
                cut_kerf=self.safe_float(self.foam_cut_kerf, 1.5),
                wire_dist=self.safe_float(self.foam_wire_dist, 1000.0),
                offset_x=self.safe_float(self.foam_offset_x, 0.0),
                offset_y=self.safe_float(self.foam_offset_y, 0.0),
                entry_x=self.safe_float(self.foam_entry_x, 0.0),
                entry_y=self.safe_float(self.foam_entry_y, 0.0),
                feedrate=self.safe_float(self.foam_feedrate, 100.0),
                custom_plank_path=use_custom_plank,
                simplify_te=use_simplify_te,
                center_file=temp_center,
                orig_root_file=temp_root,
                orig_tip_file=temp_tip
            )
            
        except Exception as e:
            messagebox.showerror("Error", str(e), parent=self.root)

    def open_in_foam_cam_pyside(self):
        """PySide6版 Foam CAM を別プロセスとして起動"""
        import subprocess, sys, tempfile, json
        try:
            import PySide6
        except ImportError:
            messagebox.showinfo(
                "PySide6 未インストール",
                "PySide6 がインストールされていません。\nターミナルで以下を実行してください:\n\n"
                "  sudo apt update && sudo apt install -y python3-pyside6.qtwidgets",
                parent=self.root
            )
            return

        idx_start = self.combo_foam_start.current()
        idx_end = self.combo_foam_end.current()
        if idx_start < 0 or idx_end < 0: return messagebox.showerror("Error", "Please select valid start and end ribs.", parent=self.root)
        if not self.file1_path.get() or not self.file2_path.get(): return messagebox.showerror("Error", "Please load Airfoil profiles first.", parent=self.root)

        target = self.foam_target.get()
        def get_poly(idx):
            y_local = self.y_positions[idx]
            t_rib = self.safe_float(self.rib_thick)
            p = self._get_builder_params()
            p['fast_mode'] = True
            res = self.engine.generate_rib_at_y(p, y_local, idx, t_rib)
            poly = res.plank_poly_rot if target == "Plank" else res.te_part_coords
            return poly, res.c_m

        try:
            poly1, c_m1 = get_poly(idx_start)
            poly2, c_m2 = get_poly(idx_end)
            if len(poly1) == 0 or len(poly2) == 0:
                messagebox.showerror("Error", f"Could not extract {target} polygon. Ensure its settings (Thickness/TE Cut) are configured.", parent=self.root)
                return

            if idx_start <= idx_end:
                poly_root, c_m_root, poly_tip, c_m_tip = poly1, c_m1, poly2, c_m2
            else:
                poly_root, c_m_root, poly_tip, c_m_tip = poly2, c_m2, poly1, c_m1
                idx_start, idx_end = idx_end, idx_start

            temp_root = os.path.abspath(f"temp_foam_{target.replace(' ', '')}_Root.dxf")
            temp_tip = os.path.abspath(f"temp_foam_{target.replace(' ', '')}_Tip.dxf")

            self.engine.export_single_poly_dxf(temp_root, poly_root, c_m_root)
            self.engine.export_single_poly_dxf(temp_tip, poly_tip, c_m_tip)

            temp_center = None
            use_simplify_te = False
            if target == "TE Part":
                use_simplify_te = getattr(self, 'foam_simplify_te', tk.BooleanVar(value=True)).get()
                y_center = (self.y_positions[idx_start] + self.y_positions[idx_end]) / 2.0
                closest_idx = int(np.argmin([abs(y - y_center) for y in self.y_positions]))
                t_rib = self.safe_float(self.rib_thick)
                p = self._get_builder_params()
                p['fast_mode'] = True
                res_center = self.engine.generate_rib_at_y(p, y_center, closest_idx, t_rib)
                poly_center = res_center.te_part_coords
                c_m_center = res_center.c_m
                if len(poly_center) > 0:
                    temp_center = os.path.abspath(f"temp_foam_{target.replace(' ', '')}_Center.dxf")
                    self.engine.export_single_poly_dxf(temp_center, poly_center, c_m_center)

            calc_width = abs(self.y_positions[idx_end] - self.y_positions[idx_start])
            if calc_width < 1.0: calc_width = 910.0

            t_thick = self.safe_float(self.plank_thick) if target == "Plank" else self.safe_float(self.rib_thick)
            use_custom_plank = getattr(self, 'foam_custom_plank_path', tk.BooleanVar(value=True)).get() if target == "Plank" else False

            root_f = temp_center if (use_simplify_te and temp_center) else temp_root
            tip_f = temp_center if (use_simplify_te and temp_center) else temp_tip

            cfg = {
                'root_file': root_f, 'tip_file': tip_f, 'block_width': calc_width,
                'wing_type': self.wing_type.get(), 'target_type': target, 'target_thickness': t_thick,
                'cut_kerf': self.safe_float(self.foam_cut_kerf, 1.5),
                'wire_dist': self.safe_float(self.foam_wire_dist, 1000.0),
                'offset_x': self.safe_float(self.foam_offset_x, 0.0),
                'offset_y': self.safe_float(self.foam_offset_y, 0.0),
                'entry_x': self.safe_float(self.foam_entry_x, 0.0),
                'entry_y': self.safe_float(self.foam_entry_y, 0.0),
                'feedrate': self.safe_float(self.foam_feedrate, 100.0),
                'custom_plank_path': use_custom_plank,
                'simplify_te': use_simplify_te,
                'center_file': temp_center,
                'orig_root_file': temp_root,
                'orig_tip_file': temp_tip
            }

            tmp = tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False, encoding='utf-8')
            json.dump(cfg, tmp, ensure_ascii=False)
            tmp.close()

            subprocess.Popen([sys.executable, "-m", "ui.pyside_foam_mode", tmp.name])
        except Exception as e:
            messagebox.showerror("Error", f"Failed to launch PySide6 Foam CAM:\n{e}", parent=self.root)

    def auto_set_xbrace_zones(self):
        vals = []
        for v in [self.conn1_y, self.conn2_y, self.conn3_y, self.conn4_y]:
            try:
                val_str = v.get().strip()
                if val_str: vals.append(float(val_str))
            except ValueError: pass
        vals.sort()
        if len(vals) >= 2:
            self.xb_start_a.set(str(vals[0])); self.xb_end_a.set(str(vals[1]))
            if len(vals) >= 3:
                self.xb_start_b.set(str(vals[1])); self.xb_end_b.set(str(vals[2]))
            else:
                self.xb_start_b.set(""); self.xb_end_b.set("")
            if len(vals) >= 4:
                self.xb_start_c.set(str(vals[2])); self.xb_end_c.set(str(vals[3]))
            else:
                self.xb_start_c.set(""); self.xb_end_c.set("")
        self.update_preview_full()

    def on_rib_select_fast(self, event):
        idx = self.combo_rib.current()
        if idx >= 0 and hasattr(self, 'preview_items') and idx < len(self.preview_items):
            prev_idx = getattr(self, '_last_selected_rib_idx', None)
            if prev_idx != idx:
                self.user_zoomed = False
                self.saved_view_limits = None
                self._last_selected_rib_idx = idx
            self.current_rib_idx.set(idx)
            angle = self.truss_angles_dict.get(self.preview_items[idx]['idx'], self.safe_float(self.base_truss_angle))
            was_updating = getattr(self, 'is_updating_ui', False)
            self.is_updating_ui = True; self.local_truss_angle.set(str(angle)); self.is_updating_ui = was_updating
            self.update_preview_fast()

    def on_rib_select_full(self, event):
        idx = self.combo_rib.current()
        if idx >= 0 and hasattr(self, 'preview_items') and idx < len(self.preview_items):
            prev_idx = getattr(self, '_last_selected_rib_idx', None)
            if prev_idx != idx:
                self.user_zoomed = False
                self.saved_view_limits = None
                self._last_selected_rib_idx = idx
            self.current_rib_idx.set(idx)
            angle = self.truss_angles_dict.get(self.preview_items[idx]['idx'], self.safe_float(self.base_truss_angle))
            was_updating = getattr(self, 'is_updating_ui', False)
            self.is_updating_ui = True; self.local_truss_angle.set(str(angle)); self.is_updating_ui = was_updating
            self.update_preview_full()

    def apply_local_angle_full(self, event=None):
        idx = self.current_rib_idx.get()
        if hasattr(self, 'preview_items') and idx < len(self.preview_items):
            real_idx = self.preview_items[idx]['idx']
            new_angle = self.safe_float(self.local_truss_angle)
            self.truss_angles_dict[real_idx] = new_angle; self.update_preview_full()

    def on_canvas_scroll(self, event):
        if event.inaxes != self.ax: return
        if event.xdata is None or event.ydata is None: return

        base_scale = 1.25
        if event.button == 'up':
            scale_factor = 1.0 / base_scale
        elif event.button == 'down':
            scale_factor = base_scale
        else:
            return

        cur_xlim = self.ax.get_xlim()
        cur_ylim = self.ax.get_ylim()

        xdata = event.xdata
        ydata = event.ydata

        new_width = (cur_xlim[1] - cur_xlim[0]) * scale_factor
        new_height = (cur_ylim[1] - cur_ylim[0]) * scale_factor

        x_span = cur_xlim[1] - cur_xlim[0]
        y_span = cur_ylim[1] - cur_ylim[0]
        rel_x = (cur_xlim[1] - xdata) / x_span if x_span != 0 else 0.5
        rel_y = (cur_ylim[1] - ydata) / y_span if y_span != 0 else 0.5

        new_xlim = [xdata - new_width * (1.0 - rel_x), xdata + new_width * rel_x]
        new_ylim = [ydata - new_height * (1.0 - rel_y), ydata + new_height * rel_y]

        self.ax.set_xlim(new_xlim)
        self.ax.set_ylim(new_ylim)
        self.saved_view_limits = (new_xlim, new_ylim)
        self.user_zoomed = True
        self.canvas.draw_idle()

    def on_canvas_press(self, event):
        if event.inaxes != self.ax: return
        if getattr(event, 'dblclick', False):
            self.reset_view()
            return

        is_pan = (event.button in (2, 3)) or (event.button == 1 and getattr(event, 'key', None) == 'shift')
        if is_pan:
            self._pan_start = (event.x, event.y)
            self._pan_xlim = self.ax.get_xlim()
            self._pan_ylim = self.ax.get_ylim()
            try:
                self.canvas.get_tk_widget().config(cursor="fleur")
            except Exception:
                pass

    def on_canvas_drag(self, event):
        if getattr(self, '_pan_start', None) is None: return
        if event.x is None or event.y is None: return

        bbox = self.ax.bbox
        if bbox.width <= 0 or bbox.height <= 0: return

        dx_px = event.x - self._pan_start[0]
        dy_px = event.y - self._pan_start[1]

        x_range = self._pan_xlim[1] - self._pan_xlim[0]
        y_range = self._pan_ylim[1] - self._pan_ylim[0]

        scale_x = x_range / bbox.width
        scale_y = y_range / bbox.height

        dx = dx_px * scale_x
        dy = dy_px * scale_y

        new_xlim = [self._pan_xlim[0] - dx, self._pan_xlim[1] - dx]
        new_ylim = [self._pan_ylim[0] - dy, self._pan_ylim[1] - dy]

        self.ax.set_xlim(new_xlim)
        self.ax.set_ylim(new_ylim)
        self.saved_view_limits = (new_xlim, new_ylim)
        self.user_zoomed = True
        self.canvas.draw_idle()

    def on_canvas_release(self, event):
        if getattr(self, '_pan_start', None) is not None:
            self.saved_view_limits = (self.ax.get_xlim(), self.ax.get_ylim())
            self.user_zoomed = True
            self._pan_start = None
            try:
                self.canvas.get_tk_widget().config(cursor="")
            except Exception:
                pass

    def zoom_in(self):
        self._zoom_relative(1.0 / 1.3)

    def zoom_out(self):
        self._zoom_relative(1.3)

    def _zoom_relative(self, scale_factor):
        cur_xlim = self.ax.get_xlim()
        cur_ylim = self.ax.get_ylim()
        cx = (cur_xlim[0] + cur_xlim[1]) / 2.0
        cy = (cur_ylim[0] + cur_ylim[1]) / 2.0
        new_w = (cur_xlim[1] - cur_xlim[0]) * scale_factor
        new_h = (cur_ylim[1] - cur_ylim[0]) * scale_factor
        new_xlim = [cx - new_w / 2.0, cx + new_w / 2.0]
        new_ylim = [cy - new_h / 2.0, cy + new_h / 2.0]
        self.ax.set_xlim(new_xlim)
        self.ax.set_ylim(new_ylim)
        self.saved_view_limits = (new_xlim, new_ylim)
        self.user_zoomed = True
        self.canvas.draw_idle()

    def reset_view(self):
        self.user_zoomed = False
        self.saved_view_limits = None
        self.update_preview_fast()

    def _apply_view_limits(self):
        if getattr(self, 'user_zoomed', False) and getattr(self, 'saved_view_limits', None):
            self.ax.set_xlim(self.saved_view_limits[0])
            self.ax.set_ylim(self.saved_view_limits[1])

    def get_local_params(self, y_local):
        p = self._get_builder_params()
        return self.engine.get_local_params(p, y_local)

    def update_preview_fast(self, *args): self.update_preview(fast_mode=True)
    def update_preview_full(self, *args): self.update_preview(fast_mode=False)

    def update_preview(self, fast_mode=False):
        if self.is_updating_ui: return
        if not self.file1_path.get() or not self.file2_path.get() or not hasattr(self, 'preview_items'): return
        item_idx = self.current_rib_idx.get()
        if item_idx >= len(self.preview_items): return
        
        item = self.preview_items[item_idx]
        is_carbon = (item['type'] == 'carbon')
        idx = item['idx']
        
        y_local = item['y_local']
        t_rib = self.safe_float(self.cr_thick) if is_carbon else self.safe_float(self.rib_thick)
        te_cut_val = self.safe_float(self.te_cut)
        
        if is_carbon:
            if item['loc'] == 'root' and item['pos'] == 'outer' and not self.cr_root_out_te.get(): te_cut_val = 0.0
            if item['loc'] == 'tip' and item['pos'] == 'outer' and not self.cr_tip_out_te.get(): te_cut_val = 0.0

        mode_setting = getattr(self, 'preview_mode_var', None)
        mode = mode_setting.get() if mode_setting else "Auto (Tab)"
        active_tab = getattr(self, 'active_tab_name', '')

        if mode == "Auto (Tab)":
            if active_tab == "Tabs & Supports":
                effective_mode = "tabs_supports"
            elif active_tab == "CNC":
                effective_mode = "cnc"
            else:
                effective_mode = "standard"
        elif mode == "Tabs & Supports":
            effective_mode = "tabs_supports"
        elif mode == "CNC Toolpath":
            effective_mode = "cnc"
        else:
            effective_mode = "standard"

        try:
            p = self._get_builder_params()
            p['fast_mode'] = fast_mode

            if effective_mode == "tabs_supports":
                self.draw_tabs_supports_plot(item, y_local, idx, is_carbon, te_cut_val, t_rib, p, fast_mode=fast_mode)
                return
            elif effective_mode == "cnc":
                self.draw_cnc_plot(item, y_local, idx, is_carbon, te_cut_val, t_rib, p, fast_mode=fast_mode)
                return
            
            if item.get('type') == 'te_balsa':
                res = self.engine.generate_rib_at_y(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val)
                self._cached_single_result = res
                self._cached_single_params = p
                self.last_warnings = res.warnings_list
                chord, spar_pct, washout, blend, local_xb_pct, x_dia = self.get_local_params(y_local)
                title = f"{item['label']} - Chord: {chord:.1f}mm, Washout: {washout:.2f}°" + (" [FAST PREVIEW]" if fast_mode else "")

                self.ax.clear(); self.ax.grid(True, linestyle='--', alpha=0.7); self.ax.set_aspect('equal', adjustable='datalim')
                if res.te_balsa_pts is not None and len(res.te_balsa_pts) > 0:
                    self.ax.plot(res.te_balsa_pts[:, 0], res.te_balsa_pts[:, 1], color='saddlebrown', linestyle='-', linewidth=2.5, label="TE Balsa Outline")
                if getattr(res, 'te_balsa_holes', None):
                    for bh in res.te_balsa_holes:
                        if len(bh) > 0:
                            self.ax.plot(bh[:, 0], bh[:, 1], color='crimson', linestyle='--', linewidth=1.5, label="Spar Cutout Hole")
                if res.final_rib_mod is not None and len(res.final_rib_mod) > 0:
                    self.ax.plot(res.final_rib_mod[:, 0], res.final_rib_mod[:, 1], color='steelblue', linestyle=':', linewidth=1.0, alpha=0.35, label="Rib Profile (Ref)")

                if res.te_balsa_pts is not None and len(res.te_balsa_pts) > 0 and not getattr(self, 'user_zoomed', False):
                    bx = res.te_balsa_pts[:, 0]
                    by = res.te_balsa_pts[:, 1]
                    pad_x = max((float(np.max(bx)) - float(np.min(bx))) * 0.15, 10.0)
                    pad_y = max((float(np.max(by)) - float(np.min(by))) * 0.25, 10.0)
                    self.ax.set_xlim([float(np.min(bx)) - pad_x, float(np.max(bx)) + pad_x])
                    self.ax.set_ylim([float(np.min(by)) - pad_y, float(np.max(by)) + pad_y])

                self.ax.set_title(title); self.ax.set_xlabel("X (mm)"); self.ax.set_ylabel("Y (mm)")
                handles, labels = self.ax.get_legend_handles_labels(); by_label = dict(zip(labels, handles)); self.ax.legend(by_label.values(), by_label.keys())
                self._apply_view_limits()
                self.canvas.draw()
                return

            if item.get('type') == 'jig':
                res_jig = self.engine.generate_jig_at_y(p, y_local, return_full=True)
                self.last_warnings = []
                chord, spar_pct, washout, blend, local_xb_pct, x_dia = self.get_local_params(y_local)
                title = f"{item['label']} - Chord: {chord:.1f}mm, Washout: {washout:.2f}°" + (" [FAST PREVIEW]" if fast_mode else "")
                
                dummy_pts = np.array([])
                c_m = np.array(res_jig['c_m']) if res_jig and 'c_m' in res_jig else dummy_pts
                c_f = np.array(res_jig['c_f']) if res_jig and 'c_f' in res_jig else dummy_pts
                c_r = np.array(res_jig['c_r']) if res_jig and 'c_r' in res_jig else dummy_pts
                
                def make_circle(c, d, dv=0):
                    if d <= 0 or len(c) < 2: return dummy_pts
                    ang = np.linspace(0, 2*np.pi, 60)
                    r_h = d / 2
                    r_v = (dv if dv > 0 else d) / 2
                    return np.column_stack((c[0] + r_h*np.cos(ang), c[1] + r_v*np.sin(ang)))
                
                h_m = make_circle(c_m, res_jig.get('d_m', 0) if res_jig else 0, res_jig.get('dv_m', 0) if res_jig else 0)
                h_f = make_circle(c_f, res_jig.get('d_f', 0) if res_jig else 0)
                h_r = make_circle(c_r, res_jig.get('d_r', 0) if res_jig else 0)
                
                jig_pts = np.array(res_jig.get('jig_pts', []) or []) if res_jig else dummy_pts
                wing_pts = np.array(res_jig.get('wing_pts', []) or []) if res_jig else dummy_pts
                
                # Pass empty rib_pts so the wing shape isn't drawn as "Rib Shape".
                # wing_pts is passed as the jig reference via jig context; jig_pts is the real outline.
                self.draw_plot(dummy_pts, c_m, h_m, c_r, h_r, c_f, h_f, [], [], [], [], [], [], dummy_pts, dummy_pts, dummy_pts, dummy_pts, dummy_pts, dummy_pts, [], None, title, jig_pts=jig_pts, jig_wing_pts=wing_pts)
            else:
                res = self.engine.generate_rib_at_y(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val)
                self._cached_single_result = res
                self._cached_single_params = p
                self.last_warnings = res.warnings_list
                chord, spar_pct, washout, blend, local_xb_pct, x_dia = self.get_local_params(y_local)
                angle = p['truss_angles_dict'].get(idx, p['base_truss_angle'])
                title = f"{item['label']} - Chord: {chord:.1f}mm, Washout: {washout:.2f}°, Truss: {angle:.1f}°" + (" [FAST PREVIEW]" if fast_mode else "")
                self.draw_plot(*res[:12], self.last_warnings, res.plank_poly_rot, res.te_part_coords, res.c_b1, res.hole_b1, res.c_b2, res.hole_b2, res.diag_poly_pts_list, res.final_rib_orig, title, res.te_cap_pts_list, res.rc_cap_pts_list, te_balsa_pts=res.te_balsa_pts, te_balsa_holes=getattr(res, 'te_balsa_holes', None))
        except Exception as e: print("Preview Error:", e)

    def draw_plot(self, rib_pts, c_m, h_m, c_r, h_r, c_f, h_f, t_holes, xb_act, xb_c_act, xb_skip, xb_c_skip, warnings_list, plank_poly, te_part, c_b1, hole_b1, c_b2, hole_b2, diag_poly_pts_list, final_rib_orig, title, te_cap_pts_list=None, rc_cap_pts_list=None, jig_pts=None, jig_wing_pts=None, te_balsa_pts=None, te_balsa_holes=None):
        self.ax.clear(); self.ax.grid(True, linestyle='--', alpha=0.7); self.ax.set_aspect('equal', adjustable='datalim')
        if len(rib_pts) > 0:
            self.ax.plot(rib_pts[:, 0], rib_pts[:, 1], 'b-', linewidth=2, label="Rib Shape")
        if final_rib_orig is not None and len(final_rib_orig) > 0:
            le = final_rib_orig[np.argmin(final_rib_orig[:, 0])]
            te = final_rib_orig[0]
            self.ax.plot([le[0], te[0]], [le[1], te[1]], 'k-.', linewidth=0.8, alpha=0.5, label="Chord Line")
        if self.safe_float(self.spar_hole_dia) > 0 and len(h_m) > 0: self.ax.plot(c_m[0], c_m[1], 'kx', markersize=6); self.ax.plot(h_m[:, 0], h_m[:, 1], 'r-', linewidth=1.5)
        if self.safe_float(self.front_spar_dia) > 0 and len(h_f) > 0: self.ax.plot(c_f[0], c_f[1], 'cx', markersize=6); self.ax.plot(h_f[:, 0], h_f[:, 1], 'c-', linewidth=1.5)
        if self.safe_float(self.rear_spar_dia) > 0 and len(h_r) > 0: self.ax.plot(c_r[0], c_r[1], 'mx', markersize=6); self.ax.plot(h_r[:, 0], h_r[:, 1], 'm-', linewidth=1.5)
        if len(hole_b1) > 0: self.ax.plot(c_b1[0], c_b1[1], 'kx', markersize=4); self.ax.plot(hole_b1[:, 0], hole_b1[:, 1], 'r-', linewidth=1.5)
        if len(hole_b2) > 0: self.ax.plot(c_b2[0], c_b2[1], 'kx', markersize=4); self.ax.plot(hole_b2[:, 0], hole_b2[:, 1], 'r-', linewidth=1.5)
        for h in t_holes: self.ax.plot(h[:, 0], h[:, 1], color='orange', linestyle='-', linewidth=1.5)
        for xb in xb_act: self.ax.plot(xb[:, 0], xb[:, 1], color='orange', linestyle='-', linewidth=1.5)
        for c in xb_c_act: self.ax.plot(c[0], c[1], marker='x', color='orange', markersize=6, label="X-Brace")
        for xb in xb_skip: self.ax.plot(xb[:, 0], xb[:, 1], color='gray', linestyle=':', linewidth=1.5)
        for diag_pts in diag_poly_pts_list:
            if len(diag_pts) > 0: self.ax.plot(diag_pts[:, 0], diag_pts[:, 1], color='purple', linestyle='-', linewidth=2, label="Diagonal Spar")
        if len(plank_poly) > 0: self.ax.plot(plank_poly[:, 0], plank_poly[:, 1], color='green', linestyle='-', linewidth=1.5, alpha=0.7, label="Plank Layer")
        if len(te_part) > 0: self.ax.plot(te_part[:, 0], te_part[:, 1], color='cyan', linestyle='-', linewidth=2, label="TE Part")
        if te_cap_pts_list is not None:
            drawn_te_cap = False
            for cap_pts in te_cap_pts_list:
                if len(cap_pts) > 0:
                    self.ax.plot(cap_pts[:, 0], cap_pts[:, 1], color='black', linestyle='-', linewidth=2, label="TE Cap" if not drawn_te_cap else "")
                    drawn_te_cap = True
        if rc_cap_pts_list is not None:
            drawn_rc_cap = False
            for cap_pts in rc_cap_pts_list[0] + rc_cap_pts_list[1]:
                if len(cap_pts) > 0:
                    self.ax.plot(cap_pts[:, 0], cap_pts[:, 1], color='darkgreen', linestyle='-', linewidth=2, label="Rib Cap" if not drawn_rc_cap else "")
                    drawn_rc_cap = True
        if te_balsa_pts is not None and len(te_balsa_pts) > 0:
            self.ax.plot(te_balsa_pts[:, 0], te_balsa_pts[:, 1], color='saddlebrown', linestyle='-', linewidth=1.5, label="TE Balsa")
        if te_balsa_holes is not None:
            for bh in te_balsa_holes:
                if len(bh) > 0:
                    self.ax.plot(bh[:, 0], bh[:, 1], color='saddlebrown', linestyle='--', linewidth=1.2)
        # Jig preview: draw wing reference shape faintly, then jig outline prominently
        if jig_wing_pts is not None and len(jig_wing_pts) > 0:
            self.ax.plot(jig_wing_pts[:, 0], jig_wing_pts[:, 1], color='steelblue', linestyle='--', linewidth=1.2, alpha=0.5, label="Wing Shape (ref)")
        if jig_pts is not None and len(jig_pts) > 0:
            jig_arr = np.array(jig_pts)
            self.ax.plot(jig_arr[:, 0], jig_arr[:, 1], color='red', linestyle='-', linewidth=2.5, label="Jig Outline")
        if warnings_list: self.ax.text(0.5, 0.95, "⚠️ " + " / ".join(warnings_list), transform=self.ax.transAxes, color='white', fontsize=12, fontweight='bold', ha='center', va='top', bbox=dict(facecolor='red', alpha=0.8, edgecolor='none', pad=5))
        self.ax.set_title(title); self.ax.set_xlabel("X (mm)"); self.ax.set_ylabel("Y (mm)")
        handles, labels = self.ax.get_legend_handles_labels(); by_label = dict(zip(labels, handles)); self.ax.legend(by_label.values(), by_label.keys())
        self._apply_view_limits()
        self.canvas.draw()

    def draw_tabs_supports_plot(self, item, y_local, idx, is_carbon, te_cut_val, t_rib, p, fast_mode=False):
        from core.cam_engine import SpindleCAMEngine
        cam = SpindleCAMEngine()
        self.ax.clear()
        self.ax.grid(True, linestyle='--', alpha=0.7)
        self.ax.set_aspect('equal', adjustable='datalim')

        if item.get('type') == 'te_balsa':
            res = self.engine.generate_rib_at_y(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val)
            self._cached_single_result = res
            self._cached_single_params = p
            te_balsa_pts = getattr(res, 'te_balsa_pts', None)
            te_balsa_holes = getattr(res, 'te_balsa_holes', None) or []
            cam_data = cam.compute_te_balsa_cam_data(te_balsa_pts, te_balsa_holes, p) if te_balsa_pts is not None else None
            origin_pt = cam_data['origin_pt'] if cam_data else np.array([0.0, 0.0])

            if te_balsa_pts is not None and len(te_balsa_pts) > 0:
                self.ax.plot(te_balsa_pts[:, 0], te_balsa_pts[:, 1], color='saddlebrown', linestyle='-', linewidth=2.5, label="TE Balsa Outline")
            if te_balsa_holes:
                for bh in te_balsa_holes:
                    if len(bh) > 0:
                        self.ax.plot(bh[:, 0], bh[:, 1], color='crimson', linestyle='--', linewidth=1.5, label="Spar Cutout Hole")

            if res.final_rib_mod is not None and len(res.final_rib_mod) > 0:
                self.ax.plot(res.final_rib_mod[:, 0], res.final_rib_mod[:, 1], color='steelblue', linestyle=':', linewidth=1.0, alpha=0.35, label="Rib Profile (Ref)")

            if cam_data and cam_data.get('outer_tab_centers'):
                for tx, ty in cam_data['outer_tab_centers']:
                    self.ax.plot(tx + origin_pt[0], ty + origin_pt[1], marker='s', markersize=8,
                                 color='gold', markeredgecolor='darkorange', markeredgewidth=1.5, linestyle='None',
                                 label=f"Tabs (w={cam_data['tab_width']:.1f}mm, t={cam_data['tab_thickness']:.1f}mm)")

            if te_balsa_pts is not None and len(te_balsa_pts) > 0 and not getattr(self, 'user_zoomed', False):
                bx = np.array(te_balsa_pts)[:, 0]
                by = np.array(te_balsa_pts)[:, 1]
                pad_x = max((float(np.max(bx)) - float(np.min(bx))) * 0.15, 10.0)
                pad_y = max((float(np.max(by)) - float(np.min(by))) * 0.25, 10.0)
                self.ax.set_xlim([float(np.min(bx)) - pad_x, float(np.max(bx)) + pad_x])
                self.ax.set_ylim([float(np.min(by)) - pad_y, float(np.max(by)) + pad_y])

            tab_stat = "ENABLED" if p.get('tabs_active', True) else "DISABLED"
            title = f"{item['label']} - TE Balsa Tabs & Supports [{tab_stat}] (1mm Balsa, ø2mm Tool)"
            warnings_list = cam_data.get('warnings', []) if cam_data else []
        elif item.get('type') == 'jig':
            res_jig = self.engine.generate_jig_at_y(p, y_local, return_full=True)
            jig_pts = res_jig.get('jig_pts', []) if res_jig else []
            c_m = res_jig.get('c_m', [0, 0]) if res_jig else [0, 0]
            wing_pts = res_jig.get('wing_pts', []) if res_jig else []

            cam_data = cam.compute_jig_cam_data(jig_pts, c_m, p) if jig_pts else None
            origin_pt = np.array(c_m)

            if wing_pts is not None and len(wing_pts) > 0:
                w_arr = np.array(wing_pts)
                self.ax.plot(w_arr[:, 0], w_arr[:, 1], color='steelblue', linestyle='--', linewidth=1.2, alpha=0.5, label="Wing Shape (Ref)")

            if jig_pts and len(jig_pts) > 0:
                j_arr = np.array(jig_pts)
                self.ax.plot(j_arr[:, 0], j_arr[:, 1], color='navy', linestyle='-', linewidth=2.5, label="Jig Outline")

            if cam_data and cam_data.get('outer_tab_centers'):
                for tx, ty in cam_data['outer_tab_centers']:
                    self.ax.plot(tx + origin_pt[0], ty + origin_pt[1], marker='s', markersize=8,
                                 color='gold', markeredgecolor='darkorange', markeredgewidth=1.5, linestyle='None',
                                 label=f"Outer Tabs (w={cam_data['outer_tab_w']:.1f}mm)")

            tab_stat = "ENABLED" if p.get('tabs_active', True) else "DISABLED"
            title = f"{item['label']} - Jig Tabs & Supports [{tab_stat}]"
            warnings_list = cam_data.get('warnings', []) if cam_data else []
        else:
            res = self.engine.generate_rib_at_y(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val)
            self._cached_single_result = res
            self._cached_single_params = p
            chord, spar_pct, washout, blend, local_xb_pct, x_dia = self.get_local_params(y_local)

            cam_data = cam.compute_rib_cam_data(res, p)
            origin_pt = cam_data['origin_pt']

            # 1. Chord line
            if res.final_rib_orig is not None and len(res.final_rib_orig) > 0:
                le = res.final_rib_orig[np.argmin(res.final_rib_orig[:, 0])]
                te = res.final_rib_orig[0]
                self.ax.plot([le[0], te[0]], [le[1], te[1]], 'k-.', linewidth=0.8, alpha=0.5, label="Chord Line")

            # 2. Original rib profile (faint reference)
            if res.final_rib_mod is not None and len(res.final_rib_mod) > 0:
                self.ax.plot(res.final_rib_mod[:, 0], res.final_rib_mod[:, 1], color='cornflowerblue',
                             linestyle=':', linewidth=1.2, alpha=0.7, label="Original Rib Profile")

            # 3. Supported Rib Outline
            poly_supp = cam_data.get('poly_rib_with_supports')
            if poly_supp and not poly_supp.is_empty:
                for g in (poly_supp.geoms if poly_supp.geom_type == 'MultiPolygon' else [poly_supp]):
                    ext_coords = np.array(g.exterior.coords) + origin_pt
                    self.ax.plot(ext_coords[:, 0], ext_coords[:, 1], color='navy', linewidth=2.2, label="Supported Rib Contour")
                    for interior in g.interiors:
                        int_coords = np.array(interior.coords) + origin_pt
                        self.ax.plot(int_coords[:, 0], int_coords[:, 1], color='navy', linestyle='--', linewidth=1.2, label="Support Gap Cutout")

            # 4. Snap Grooves (Lines where supports break off)
            if cam_data.get('snap_lines'):
                for s_line in cam_data['snap_lines']:
                    line_coords = np.array(s_line) + origin_pt
                    self.ax.plot(line_coords[:, 0], line_coords[:, 1], color='magenta', linestyle='--', linewidth=2.0, label="Support Snap Grooves")

            # 5. Inner Holes
            c_m = res.c_m
            d_m = float(p.get('spar_hole_dia', 0.0))
            if d_m > 0:
                ang = np.linspace(0, 2*np.pi, 60)
                hm = np.column_stack((c_m[0] + (d_m/2)*np.cos(ang), c_m[1] + (d_m/2)*np.sin(ang)))
                self.ax.plot(c_m[0], c_m[1], 'kx', markersize=6, label="Main Spar (CNC Origin)")
                self.ax.plot(hm[:, 0], hm[:, 1], 'r-', linewidth=1.5)

            d_f = float(p.get('front_spar_dia', 0.0))
            if d_f > 0 and len(res.hole_f) > 0:
                self.ax.plot(res.c_f[0], res.c_f[1], 'cx', markersize=6)
                self.ax.plot(res.hole_f[:, 0], res.hole_f[:, 1], 'c-', linewidth=1.5, label="Front Spar")

            d_r = float(p.get('rear_spar_dia', 0.0))
            if d_r > 0 and len(res.hole_r) > 0:
                self.ax.plot(res.c_r[0], res.c_r[1], 'mx', markersize=6)
                self.ax.plot(res.hole_r[:, 0], res.hole_r[:, 1], 'm-', linewidth=1.5, label="Rear Spar")

            if len(res.hole_b1) > 0:
                self.ax.plot(res.c_b1[0], res.c_b1[1], 'kx', markersize=4)
                self.ax.plot(res.hole_b1[:, 0], res.hole_b1[:, 1], 'r-', linewidth=1.5)
            if len(res.hole_b2) > 0:
                self.ax.plot(res.c_b2[0], res.c_b2[1], 'kx', markersize=4)
                self.ax.plot(res.hole_b2[:, 0], res.hole_b2[:, 1], 'r-', linewidth=1.5)

            for diag_pts in res.diag_poly_pts_list:
                if len(diag_pts) > 0:
                    self.ax.plot(diag_pts[:, 0], diag_pts[:, 1], color='purple', linestyle='-', linewidth=1.8, label="Diagonal Spar")
            for xb in res.xb_r_active:
                self.ax.plot(xb[:, 0], xb[:, 1], color='orange', linestyle='-', linewidth=1.5)
            for c in res.active_xb_centers:
                self.ax.plot(c[0], c[1], marker='x', color='orange', markersize=6, label="X-Brace")

            # 6. Truss Holes
            for h in res.final_truss_holes:
                if len(h) > 0:
                    self.ax.plot(h[:, 0], h[:, 1], color='darkorange', linestyle='-', linewidth=1.5, label="Truss Holes")

            # 7. Holding Tabs (Outer & Truss)
            if cam_data.get('outer_tab_centers'):
                for tx, ty in cam_data['outer_tab_centers']:
                    self.ax.plot(tx + origin_pt[0], ty + origin_pt[1], marker='s', markersize=8,
                                 color='gold', markeredgecolor='darkorange', markeredgewidth=1.5, linestyle='None',
                                 label=f"Outer Tabs (w={cam_data['outer_tab_w']:.1f}mm)")

            if cam_data.get('shifted_tab_centers'):
                for tx, ty in cam_data['shifted_tab_centers']:
                    self.ax.plot(tx + origin_pt[0], ty + origin_pt[1], marker='o', markersize=6,
                                 color='gold', markeredgecolor='crimson', markeredgewidth=1.2, linestyle='None',
                                 label=f"Truss Tabs (w={cam_data['tab_width']:.1f}mm)")

            tab_stat = "ENABLED" if p.get('tabs_active', True) else "DISABLED"
            title = f"{item['label']} - Tabs & Supports [{tab_stat}] (Outer: {cam_data['outer_tab_w']:.1f}mm, Truss: {cam_data['tab_width']:.1f}mm)"
            warnings_list = cam_data.get('warnings', [])

        if warnings_list:
            self.ax.text(0.5, 0.95, "⚠️ " + " / ".join(warnings_list), transform=self.ax.transAxes,
                         color='white', fontsize=12, fontweight='bold', ha='center', va='top',
                         bbox=dict(facecolor='red', alpha=0.8, edgecolor='none', pad=5))

        self.ax.set_title(title)
        self.ax.set_xlabel("X (mm)")
        self.ax.set_ylabel("Y (mm)")
        handles, labels = self.ax.get_legend_handles_labels()
        by_label = dict(zip(labels, handles))
        self.ax.legend(by_label.values(), by_label.keys(), loc='upper right')
        self._apply_view_limits()
        self.canvas.draw()

    def draw_cnc_plot(self, item, y_local, idx, is_carbon, te_cut_val, t_rib, p, fast_mode=False):
        from core.cam_engine import SpindleCAMEngine
        cam = SpindleCAMEngine()
        self.ax.clear()
        self.ax.grid(True, linestyle='--', alpha=0.7)
        self.ax.set_aspect('equal', adjustable='datalim')

        if item.get('type') == 'te_balsa':
            res = self.engine.generate_rib_at_y(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val)
            self._cached_single_result = res
            self._cached_single_params = p
            te_balsa_pts = getattr(res, 'te_balsa_pts', None)
            te_balsa_holes = getattr(res, 'te_balsa_holes', None) or []
            cam_data = cam.compute_te_balsa_cam_data(te_balsa_pts, te_balsa_holes, p) if te_balsa_pts is not None else None
            title_prefix = f"{item['label']} [1mm Balsa]"
        elif item.get('type') == 'jig':
            res_jig = self.engine.generate_jig_at_y(p, y_local, return_full=True)
            jig_pts = res_jig.get('jig_pts', []) if res_jig else []
            c_m = res_jig.get('c_m', [0, 0]) if res_jig else [0, 0]
            cam_data = cam.compute_jig_cam_data(jig_pts, c_m, p) if jig_pts else None
            title_prefix = f"{item['label']} [Jig]"
        else:
            res = self.engine.generate_rib_at_y(p, y_local, idx, t_rib, is_carbon=is_carbon, te_cut_override=te_cut_val)
            self._cached_single_result = res
            self._cached_single_params = p
            cam_data = cam.compute_rib_cam_data(res, p)
            title_prefix = f"{item['label']}"

        if not cam_data:
            self.ax.text(0.5, 0.5, "No CAM data available", transform=self.ax.transAxes, ha='center')
            self.canvas.draw()
            return

        tool_dia = cam_data['tool_dia']
        tool_radius = cam_data['tool_radius']
        cut_z = cam_data['cut_z']
        tab_z = cam_data['tab_z']
        safe_z = cam_data['safe_z']

        # 1. WCS Origin Crosshairs at (0, 0)
        self.ax.axhline(0, color='gray', linestyle=':', linewidth=0.7, alpha=0.6)
        self.ax.axvline(0, color='gray', linestyle=':', linewidth=0.7, alpha=0.6)
        self.ax.plot(0, 0, marker='+', markersize=14, color='red', markeredgewidth=2.0, label="CNC Origin (0,0)")

        # 2. Faint Silhouette of the Part
        if item.get('type') == 'te_balsa':
            poly_part = cam_data.get('poly_balsa')
        elif item.get('type') == 'jig':
            poly_part = cam_data.get('poly_jig')
        else:
            poly_part = cam_data.get('poly_rib_with_supports')

        if poly_part and not poly_part.is_empty:
            for g in (poly_part.geoms if poly_part.geom_type == 'MultiPolygon' else [poly_part]):
                ext = np.array(g.exterior.coords)
                self.ax.plot(ext[:, 0], ext[:, 1], color='steelblue', linestyle='--', linewidth=1.0, alpha=0.5, label="Part Outline (Ref)")
                for interior in g.interiors:
                    inte = np.array(interior.coords)
                    self.ax.plot(inte[:, 0], inte[:, 1], color='steelblue', linestyle=':', linewidth=0.8, alpha=0.4)

        if item.get('type') == 'te_balsa' and cam_data.get('wcs_holes'):
            for wh in cam_data['wcs_holes']:
                wh_arr = np.array(wh)
                self.ax.plot(wh_arr[:, 0], wh_arr[:, 1], color='crimson', linestyle=':', linewidth=0.9, alpha=0.6)

        # 3. Simulate Machine Motion & Toolpaths
        from shapely.geometry import LineString
        curr_pos = (0.0, 0.0)
        toolpaths = cam_data.get('toolpaths', [])

        for tp in toolpaths:
            path_3d = tp['path_3d']
            if not path_3d or len(path_3d) < 2:
                continue
            name = tp['name']
            start_pt = path_3d[0]

            # Rapid traverse (G0 at safe Z) from curr_pos to start_pt
            self.ax.plot([curr_pos[0], start_pt[0]], [curr_pos[1], start_pt[1]],
                         color='deepskyblue', linestyle=':', linewidth=1.2, alpha=0.85, label="Rapid Move (G0)")

            # Plunge marker (Green circle)
            self.ax.plot(start_pt[0], start_pt[1], marker='o', markersize=5,
                         color='limegreen', markeredgecolor='darkgreen', markeredgewidth=1.2,
                         linestyle='None', label="Plunge Point (G1)")

            # Cut swath (Semi-transparent tool diameter ribbon)
            pts_xy = np.array([[pt[0], pt[1]] for pt in path_3d])
            try:
                ls = LineString(pts_xy)
                swath = ls.buffer(tool_radius, cap_style=1)
                if getattr(swath, 'geom_type', '') == 'Polygon':
                    sw_c = np.array(swath.exterior.coords)
                    self.ax.fill(sw_c[:, 0], sw_c[:, 1], color='powderblue', alpha=0.25, label=f"Cut Swath (ø{tool_dia:.1f}mm)")
                elif getattr(swath, 'geom_type', '') == 'MultiPolygon':
                    for sg in swath.geoms:
                        sw_c = np.array(sg.exterior.coords)
                        self.ax.fill(sw_c[:, 0], sw_c[:, 1], color='powderblue', alpha=0.25, label=f"Cut Swath (ø{tool_dia:.1f}mm)")
            except Exception:
                pass

            # Segments colored by depth
            for k in range(len(path_3d) - 1):
                p1 = path_3d[k]
                p2 = path_3d[k+1]
                avg_z = (p1[2] + p2[2]) / 2.0
                x_seg = [p1[0], p2[0]]
                y_seg = [p1[1], p2[1]]

                if tp.get('specific_z') is not None:
                    self.ax.plot(x_seg, y_seg, color='magenta', linestyle='--', linewidth=2.0, label="Snap Groove Cut")
                elif avg_z > cut_z + 0.1:
                    self.ax.plot(x_seg, y_seg, color='orangered', linewidth=2.6, label=f"Tab Ramp Cut (Z={tab_z:.1f})")
                else:
                    self.ax.plot(x_seg, y_seg, color='navy', linewidth=1.8, label=f"Full Cut (Z={cut_z:.1f})")

            # Direction arrows along toolpath
            num_arrows = 3 if tp['is_outer'] and len(path_3d) > 20 else 1
            step = len(path_3d) // (num_arrows + 1)
            for a_i in range(1, num_arrows + 1):
                idx_a = a_i * step
                if 0 < idx_a < len(path_3d):
                    p_prev = path_3d[idx_a - 1]
                    p_curr = path_3d[idx_a]
                    dx, dy = p_curr[0] - p_prev[0], p_curr[1] - p_prev[1]
                    if np.hypot(dx, dy) > 1e-3:
                        self.ax.annotate('', xy=(p_curr[0], p_curr[1]), xytext=(p_prev[0], p_prev[1]),
                                         arrowprops=dict(arrowstyle="-|>", color='crimson', lw=1.5, mutation_scale=12))

            # Retract marker (Red X)
            end_pt = path_3d[-1]
            self.ax.plot(end_pt[0], end_pt[1], marker='x', markersize=5,
                         color='red', markeredgewidth=1.6, linestyle='None', label="Retract Point (G0)")

            curr_pos = (end_pt[0], end_pt[1])

        title = f"{title_prefix} - CNC Toolpath [Tool: ø{tool_dia:.1f}mm | Feed: {cam_data['feed_rate']:.0f} mm/min | {cam_data['milling_dir']}]"
        if cam_data.get('warnings'):
            self.ax.text(0.5, 0.95, "⚠️ " + " / ".join(cam_data['warnings']), transform=self.ax.transAxes,
                         color='white', fontsize=12, fontweight='bold', ha='center', va='top',
                         bbox=dict(facecolor='red', alpha=0.8, edgecolor='none', pad=5))

        self.ax.set_title(title)
        if item.get('type') == 'te_balsa':
            self.ax.set_xlabel("X relative to Stock Origin (mm)")
            self.ax.set_ylabel("Y relative to Stock Origin (mm)")
            if not getattr(self, 'user_zoomed', False):
                all_tp_pts = []
                for tp in cam_data.get('toolpaths', []):
                    all_tp_pts.extend([[pt[0], pt[1]] for pt in tp.get('path_3d', [])])
                if all_tp_pts:
                    tp_arr = np.array(all_tp_pts)
                    pad_x = max((float(np.max(tp_arr[:, 0])) - float(np.min(tp_arr[:, 0]))) * 0.15, 10.0)
                    pad_y = max((float(np.max(tp_arr[:, 1])) - float(np.min(tp_arr[:, 1]))) * 0.25, 10.0)
                    self.ax.set_xlim([float(np.min(tp_arr[:, 0])) - pad_x, float(np.max(tp_arr[:, 0])) + pad_x])
                    self.ax.set_ylim([float(np.min(tp_arr[:, 1])) - pad_y, float(np.max(tp_arr[:, 1])) + pad_y])
        else:
            self.ax.set_xlabel("X relative to Main Spar (mm)")
            self.ax.set_ylabel("Y relative to Main Spar (mm)")
        handles, labels = self.ax.get_legend_handles_labels()
        by_label = dict(zip(labels, handles))
        self.ax.legend(by_label.values(), by_label.keys(), loc='upper right')
        self._apply_view_limits()
        self.canvas.draw()
        
    def open_fea_window(self):
        if getattr(self, 'is_updating_ui', False): return
        if not hasattr(self, '_cached_single_result') or self._cached_single_result is None:
            messagebox.showerror("Error", "Please select a rib from the dropdown and ensure it previews correctly.", parent=self.root)
            return
            
        try:
            FEAWindow(self.root, self._cached_single_result, self._cached_single_params, work_dir=os.path.abspath("."))
        except Exception as e:
            messagebox.showerror("Error", f"Failed to open FEA: {e}", parent=self.root)
            import traceback
            traceback.print_exc()

    def export_dxf(self):
        f1, f2 = self.file1_path.get(), self.file2_path.get()
        if not f1 or not f2 or not os.path.exists(f1) or not os.path.exists(f2): return messagebox.showerror("Error", "Please select valid files.", parent=self.root)
        if not self.y_positions: return messagebox.showerror("Error", "No rib positions generated. Check span and interval.", parent=self.root)
            
        dir_path = filedialog.askdirectory(parent=self.root, title="Select Output Directory for Wing DXFs")
        if not dir_path: return

        try:
            # UIからすべてのパラメータを収集
            params = self._get_builder_params()

            # WingDXFExporterのインスタンスを作成し、エクスポートを実行
            exporter = WingDXFExporter(self.engine, params)
            exported_count = exporter.export_all_ribs(dir_path)

            messagebox.showinfo("Success", f"Exported {exported_count} ribs to:\n{dir_path}", parent=self.root)
        except Exception as e: messagebox.showerror("Export Error", str(e), parent=self.root)

    def open_weight_window(self):
        """重量計算ウインドウを開く"""
        try:
            params = self._get_builder_params()
        except Exception as e:
            params = {}
        from ui.weight_window import WeightWindow
        WeightWindow(self.root, self.engine, params)

    def open_weight_window_pyside(self):
        """PySide6版の重量計算ウインドウをスタンドアロンプロセスとして起動"""
        import subprocess, sys, tempfile, json
        try:
            import PySide6
        except ImportError:
            messagebox.showinfo(
                "PySide6 未インストール",
                "PySide6 がインストールされていません。\nターミナルで以下を実行してください:\n\n"
                "  sudo apt update && sudo apt install -y python3-pyside6.qtwidgets",
                parent=self.root
            )
            return

        try:
            params = self._get_builder_params()
            tmp = tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False, encoding='utf-8')
            json.dump(params, tmp, ensure_ascii=False)
            tmp.close()

            subprocess.Popen([sys.executable, "-m", "ui.pyside_weight_window", tmp.name])
        except Exception as e:
            messagebox.showerror("Error", f"Failed to launch PySide6 Weight Window:\n{e}", parent=self.root)

    def export_obj(self):
        f1, f2 = self.file1_path.get(), self.file2_path.get()
        if not f1 or not f2 or not os.path.exists(f1) or not os.path.exists(f2): return messagebox.showerror("Error", "Please select valid files.", parent=self.root)
        if not self.y_positions: return messagebox.showerror("Error", "No rib positions generated. Check span and interval.", parent=self.root)
            
        wing_name = getattr(self, 'wing_name', tk.StringVar(value='')).get().strip().replace('/', '_').replace('\\', '_')
        default_name = f"{wing_name}_Wing" if wing_name else "Wing"

        filepath = filedialog.asksaveasfilename(
            parent=self.root,
            title="Save 3D Model",
            defaultextension=".glb",
            filetypes=[("glTF Binary", "*.glb"), ("Wavefront OBJ", "*.obj")]
        )
        if not filepath: return
        if not os.path.splitext(filepath)[1]: filepath += '.glb'
        
        try:
            import trimesh
        except ImportError:
            return messagebox.showerror("Error", "trimesh library is required for 3D export.\nPlease run: pip install trimesh", parent=self.root)

        try:
            params = self._get_builder_params()
            params['tabs_active'] = False
            
            # Wing3DBuilderのインスタンスを作成し、エクスポートを実行
            builder = Wing3DBuilder(self.engine, params)
            builder.build_and_export(filepath)

            messagebox.showinfo("Success", f"Exported 3D Model to:\n{filepath}", parent=self.root)

        except Exception as e: messagebox.showerror("Export Error", str(e), parent=self.root)

    def export_gcode_all(self):
        f1, f2 = self.file1_path.get(), self.file2_path.get()
        if not f1 or not f2 or not os.path.exists(f1) or not os.path.exists(f2): return messagebox.showerror("Error", "Please select valid files.", parent=self.root)
        if not self.y_positions: return messagebox.showerror("Error", "No rib positions generated. Check span and interval.", parent=self.root)
            
        dir_path = filedialog.askdirectory(parent=self.root, title="Select Output Directory for Wing G-Codes")
        if not dir_path: return

        try:
            params = self._get_builder_params()
            from core.cam_engine import SpindleCAMEngine
            cam = SpindleCAMEngine()
            
            exported_count = 0
            all_warnings = []
            selections = params.get('cnc_selections', {})
            
            # 1. Export Normal Ribs G-code
            for i, y_local in enumerate(params['y_positions']):
                key = f"rib___{i}"
                if selections and not selections.get(key, True):
                    continue
                res = self.engine.generate_rib_at_y(params, y_local, i, params['rib_thick'])
                gcode_str, warnings = cam.generate_gcode(res, params)
                
                y_global = y_local + params['joint_length']
                filename = f"Rib_{i:02d}_Y{y_global:.1f}.gcode"
                filepath = os.path.join(dir_path, filename)
                
                with open(filepath, "w", encoding="utf-8") as f:
                    f.write(gcode_str)
                
                if warnings:
                    all_warnings.extend([f"Rib {i}: {w}" for w in warnings])
                exported_count += 1

            # 2. Export Carbon Ribs G-code
            for cconf in params['carbon_rib_configs']:
                if not cconf['act']: continue
                idx, y_local = cconf['idx'], params['y_positions'][cconf['idx']]
                key = f"carbon_{cconf['loc']}_{cconf['pos']}_{idx}"
                if selections and not selections.get(key, True):
                    continue
                
                te_cut_override = params['te_cut'] if cconf['te'] else 0.0
                res = self.engine.generate_rib_at_y(params, y_local, idx, params['cr_thick'], is_carbon=True, te_cut_override=te_cut_override)
                gcode_str, warnings = cam.generate_gcode(res, params)
                
                y_global = y_local + params['joint_length']
                filename = f"CarbonRib_{cconf['loc'].capitalize()}_{cconf['pos'].capitalize()}_Y{y_global:.1f}.gcode"
                filepath = os.path.join(dir_path, filename)
                
                with open(filepath, "w", encoding="utf-8") as f:
                    f.write(gcode_str)
                
                if warnings:
                    all_warnings.extend([f"CarbonRib {cconf['loc']}_{cconf['pos']}: {w}" for w in warnings])
                exported_count += 1

            # 3. Export Jigs G-code
            jig_str = params.get('jig_y_positions', '')
            if jig_str:
                joint = float(params.get('joint_length', 0.0))
                jigs = [float(v.strip()) for v in jig_str.split(',') if v.strip()]
                for j_idx, jy in enumerate(jigs):
                    key = f"jig_{j_idx}"
                    if selections and not selections.get(key, True):
                        continue
                    
                    res_jig = self.engine.generate_jig_at_y(params, jy, return_full=True)
                    if not res_jig or not res_jig.get('jig_pts'):
                        continue
                    
                    gcode_str, warnings = cam.generate_jig_gcode(res_jig['jig_pts'], res_jig['c_m'], params)
                    y_global = jy + joint
                    filename = f"Jig_{j_idx:02d}_Y{y_global:.1f}.gcode"
                    filepath = os.path.join(dir_path, filename)
                    
                    with open(filepath, "w", encoding="utf-8") as f:
                        f.write(gcode_str)
                    
                    if warnings:
                        all_warnings.extend([f"Jig {j_idx}: {w}" for w in warnings])
                    exported_count += 1

            # 4. Export TE Balsa G-code
            if params.get('te_balsa_act', False):
                root_cr = (
                    self.cr_root_in_act.get() or self.cr_root_out_act.get() or
                    any(c.get('loc') == 'root' and c.get('act') for c in params.get('carbon_rib_configs', []))
                )
                tip_cr = (
                    self.cr_tip_in_act.get() or self.cr_tip_out_act.get() or
                    any(c.get('loc') == 'tip' and c.get('act') for c in params.get('carbon_rib_configs', []))
                )

                for i, y_local in enumerate(params['y_positions']):
                    key = f"te_balsa_{i}"
                    if selections and not selections.get(key, True):
                        continue

                    is_root = (i == 0)
                    is_tip = (i == len(params['y_positions']) - 1)
                    if (is_root and root_cr) or (is_tip and tip_cr):
                        continue

                    res = self.engine.generate_rib_at_y(params, y_local, i, params['rib_thick'])
                    te_balsa_pts = getattr(res, 'te_balsa_pts', None)
                    if te_balsa_pts is None or len(te_balsa_pts) < 3:
                        continue

                    te_balsa_holes = getattr(res, 'te_balsa_holes', None) or []
                    gcode_str, warnings = cam.generate_te_balsa_gcode(te_balsa_pts, te_balsa_holes, params)

                    y_global = y_local + params['joint_length']
                    filename = f"TE_Balsa_{i:02d}_Y{y_global:.1f}.gcode"
                    filepath = os.path.join(dir_path, filename)

                    with open(filepath, "w", encoding="utf-8") as f:
                        f.write(gcode_str)

                    if warnings:
                        all_warnings.extend([f"TE Balsa {i}: {w}" for w in warnings])
                    exported_count += 1

            if all_warnings:
                msg = f"Exported {exported_count} G-code files with warnings:\n\n" + "\n".join(all_warnings[:20])
                if len(all_warnings) > 20:
                    msg += f"\n... and {len(all_warnings) - 20} more warnings."
                messagebox.showwarning("Export Warning", msg, parent=self.root)
            else:
                messagebox.showinfo("Success", f"Exported {exported_count} G-code files to:\n{dir_path}", parent=self.root)
        except Exception as e:
            import traceback
            traceback.print_exc()
            messagebox.showerror("Export Error", str(e), parent=self.root)
