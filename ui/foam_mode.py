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

from core.foam_engine import FoamCutterEngine


# ==========================================
# 2. UI層
# ==========================================
class FoamCutterGUI:
    def __init__(self, root, root_file=None, tip_file=None, block_width=None, wing_type=None,
                 target_type="Plank", target_thickness=0.0, cut_kerf=1.5, wire_dist=1000.0,
                 offset_x=0.0, offset_y=0.0, entry_x=0.0, entry_y=0.0, feedrate=100.0,
                 custom_plank_path=None, simplify_te=None, center_file=None,
                 orig_root_file=None, orig_tip_file=None):
        self.root = root
        self.root.title("WingGenerator - Ver.1.0.0 (4-Axis Foam Cutter CAM)")
        self.root.geometry("1200x880")
        self.root.minsize(1050, 750)
        
        self.engine = FoamCutterEngine()
        
        self.target_type = target_type
        self.target_thickness = target_thickness

        self.center_profile_path = center_file
        self.orig_root_profile_path = orig_root_file if orig_root_file else root_file
        self.orig_tip_profile_path = orig_tip_file if orig_tip_file else tip_file

        self.root_profile_path = tk.StringVar(value=root_file if root_file else "")
        self.tip_profile_path = tk.StringVar(value=tip_file if tip_file else "")
        self.kerf_width = tk.DoubleVar(value=cut_kerf)
        self.wire_dist = tk.DoubleVar(value=wire_dist)
        self.block_width = tk.DoubleVar(value=block_width if block_width else 910.0)
        self.feedrate = tk.DoubleVar(value=feedrate) 
        
        self.offset_x = tk.DoubleVar(value=offset_x)
        self.offset_y = tk.DoubleVar(value=offset_y)
        self.entry_x = tk.DoubleVar(value=entry_x)
        self.entry_y = tk.DoubleVar(value=entry_y)
        
        self.axis_lh = tk.StringVar(value="X")
        self.axis_lv = tk.StringVar(value="Y")
        self.axis_rh = tk.StringVar(value="A")
        self.axis_rv = tk.StringVar(value="Z")
        
        self.spindle_mode = tk.StringVar(value="M3")
        self.s_value = tk.DoubleVar(value=83.0) 

        self.wing_type = tk.StringVar(value=wing_type if wing_type else "Right")
        self.view_axis = tk.StringVar(value="LEFT")
        self.start_shift_pct = tk.DoubleVar(value=0.0)
        self.auto_center = tk.BooleanVar(value=False)
        if target_type == "TE Part":
            self.custom_plank_path = tk.BooleanVar(value=False)
            self.simplify_te = tk.BooleanVar(value=True if simplify_te is None else simplify_te)
        elif target_type == "Plank":
            self.custom_plank_path = tk.BooleanVar(value=True if custom_plank_path is None else custom_plank_path)
            self.simplify_te = tk.BooleanVar(value=False)
        else:
            self.custom_plank_path = tk.BooleanVar(value=False if custom_plank_path is None else custom_plank_path)
            self.simplify_te = tk.BooleanVar(value=False if simplify_te is None else simplify_te)

        self.trajectory_xy = None
        self.trajectory_az = None
        self.foam_xy = None
        self.foam_az = None
        self.dragging_entry = False
        self.user_zoomed = False
        self.saved_view_limits = None
        self._pan_start = None
        self._pan_xlim = None
        self._pan_ylim = None

        self.create_widgets()

    def create_widgets(self):
        cf = tk.Frame(self.root)
        cf.grid(row=0, column=0, padx=10, pady=10, sticky="n")

        # --- Header Info ---
        header_text = f"Target: {self.target_type}"
        if self.target_thickness > 0:
            header_text += f" (Thickness: {self.target_thickness:.1f} mm)"
        tk.Label(cf, text=header_text, font=("Helvetica", 11, "bold"), fg="#2c3e50").pack(fill="x", pady=(0, 10))

        # --- File Section ---
        ff = tk.LabelFrame(cf, text="Profiles", font=("Helvetica", 10, "bold"))
        ff.pack(fill="x", pady=5, ipadx=5, ipady=5)

        tk.Label(ff, text="Root [.dxf]:").grid(row=0, column=0, sticky="e", pady=2)
        tk.Entry(ff, textvariable=self.root_profile_path, width=25).grid(row=0, column=1)
        tk.Button(ff, text="Browse", command=lambda: self.browse_file(self.root_profile_path)).grid(row=0, column=2, padx=2)

        tk.Label(ff, text="Tip [.dxf]:").grid(row=1, column=0, sticky="e", pady=2)
        tk.Entry(ff, textvariable=self.tip_profile_path, width=25).grid(row=1, column=1)
        tk.Button(ff, text="Browse", command=lambda: self.browse_file(self.tip_profile_path)).grid(row=1, column=2, padx=2)

        # --- Settings Section ---
        pf = tk.LabelFrame(cf, text="Machine & Cut Settings", font=("Helvetica", 10, "bold"))
        pf.pack(fill="x", pady=5, ipadx=5, ipady=5)

        params = [
            ("Kerf / 溶け幅 (mm):", self.kerf_width),
            ("Wire Dist / 電熱線距離 (mm):", self.wire_dist),
            ("Block Width / 材料幅 (mm):", self.block_width),
            ("Feedrate / 送り速度:", self.feedrate)
        ]
        for i, (label, var) in enumerate(params):
            tk.Label(pf, text=label).grid(row=i, column=0, sticky="e", padx=5, pady=2)
            tk.Entry(pf, textvariable=var, width=10).grid(row=i, column=1, sticky="w")

        tk.Label(pf, text="Offset (X, Y):").grid(row=4, column=0, sticky="e", padx=5, pady=2)
        of = tk.Frame(pf)
        of.grid(row=4, column=1, sticky="w")
        tk.Entry(of, textvariable=self.offset_x, width=5).pack(side="left")
        tk.Entry(of, textvariable=self.offset_y, width=5).pack(side="left", padx=5)

        tk.Label(pf, text="Entry (X, Y):").grid(row=5, column=0, sticky="e", padx=5, pady=2)
        ef = tk.Frame(pf)
        ef.grid(row=5, column=1, sticky="w")
        tk.Entry(ef, textvariable=self.entry_x, width=5).pack(side="left")
        tk.Entry(ef, textvariable=self.entry_y, width=5).pack(side="left", padx=5)

        tk.Label(pf, text="Start Point:").grid(row=6, column=0, sticky="e", padx=5, pady=2)
        sf = tk.Frame(pf)
        sf.grid(row=6, column=1, sticky="w")
        self.scale_shift = tk.Scale(sf, variable=self.start_shift_pct, from_=0, to=100, 
                                    orient="horizontal", length=120, showvalue=False, command=self.on_slider_move)
        self.scale_shift.pack(side="left")
        self.lbl_pct = tk.Label(sf, text="0%")
        self.lbl_pct.pack(side="left")

        self.reverse_path = tk.BooleanVar(value=False)
        tk.Checkbutton(pf, text="Reverse Direction", variable=self.reverse_path, command=self.update_preview).grid(row=7, column=1, sticky="w", pady=2)
        

        tk.Label(pf, text="Rotation (deg):").grid(row=8, column=0, sticky="e", padx=5, pady=2)
        rf = tk.Frame(pf)
        rf.grid(row=8, column=1, sticky="w")
        self.rotation_angle = tk.DoubleVar(value=0.0)
        tk.Entry(rf, textvariable=self.rotation_angle, width=5).pack(side="left")
        tk.Button(rf, text="Auto Optimize", command=self.optimize_rotation).pack(side="left", padx=5)
        self.rotation_angle.trace_add("write", lambda *args: self.update_preview())

        self.smooth_curves = tk.BooleanVar(value=False)
        tk.Checkbutton(pf, text="Smooth Curves", variable=self.smooth_curves, command=self.update_preview).grid(row=9, column=1, sticky="w", pady=2)

        self.chk_custom_plank = tk.Checkbutton(pf, text="Custom Plank Path / プランク専用パス", variable=self.custom_plank_path, command=self.update_preview)
        self.chk_custom_plank.grid(row=10, column=1, sticky="w", pady=2)
        if self.target_type == "TE Part":
            self.chk_custom_plank.config(state="disabled")

        self.chk_simplify_te = tk.Checkbutton(pf, text="Simplify TE (2-DOF) / 後縁材簡略化", variable=self.simplify_te, command=self.on_simplify_te_toggled)
        self.chk_simplify_te.grid(row=11, column=1, sticky="w", pady=2)
        if self.target_type == "Plank":
            self.chk_simplify_te.config(state="disabled")

        # --- G-Code Config ---
        gcf = tk.LabelFrame(cf, text="G-Code Output", font=("Helvetica", 10, "bold"))
        gcf.pack(fill="x", pady=5, ipadx=5, ipady=5)

        tk.Label(gcf, text="Axes (Lh, Lv, Rh, Rv):").grid(row=0, column=0, sticky="e", padx=5, pady=2)
        af = tk.Frame(gcf)
        af.grid(row=0, column=1, sticky="w")
        tk.Entry(af, textvariable=self.axis_lh, width=3).pack(side="left", padx=1)
        tk.Entry(af, textvariable=self.axis_lv, width=3).pack(side="left", padx=1)
        tk.Entry(af, textvariable=self.axis_rh, width=3).pack(side="left", padx=1)
        tk.Entry(af, textvariable=self.axis_rv, width=3).pack(side="left", padx=1)
        for var in [self.axis_lh, self.axis_lv, self.axis_rh, self.axis_rv]:
            var.trace_add("write", lambda *args: self.draw_plot())

        tk.Label(gcf, text="Spindle:").grid(row=1, column=0, sticky="e", padx=5, pady=2)
        hf = tk.Frame(gcf)
        hf.grid(row=1, column=1, sticky="w")
        tk.OptionMenu(hf, self.spindle_mode, "M3", "M4 (Dynamic/Laser)").pack(side="left")
        tk.Label(hf, text=" S:").pack(side="left")
        tk.Entry(hf, textvariable=self.s_value, width=4).pack(side="left")

        tk.Label(gcf, text="Wing Type:").grid(row=2, column=0, sticky="e", padx=5, pady=2)
        wt_frame = tk.Frame(gcf)
        wt_frame.grid(row=2, column=1, sticky="w")
        tk.Radiobutton(wt_frame, text="Right", variable=self.wing_type, value="Right").pack(side="left")
        tk.Radiobutton(wt_frame, text="Left", variable=self.wing_type, value="Left").pack(side="left", padx=5)
        self.wing_type.trace_add("write", lambda *args: self.update_preview())

        # --- Actions ---
        af = tk.Frame(cf)
        af.pack(fill="x", pady=10)
        tk.Button(af, text="2D Preview", command=self.update_preview, bg="lightgreen", width=30).pack(pady=3)
        tk.Button(af, text="3D View (Ruled Surface)", command=self.show_3d_preview, bg="plum", width=30).pack(pady=3)
        tk.Button(af, text="Generate G-Code", command=self.generate_gcode, bg="lightblue", width=30).pack(pady=3)

        prev_f = tk.Frame(self.root)
        prev_f.grid(row=0, column=1, padx=10, pady=10, sticky="nsew")
        self.root.columnconfigure(1, weight=1)
        self.root.rowconfigure(0, weight=1)

        tf = tk.Frame(prev_f)
        tf.pack(side="top", fill="x", pady=5)
        tk.Radiobutton(tf, text="Left Tower", variable=self.view_axis, value="LEFT", command=self.draw_plot).pack(side="left")
        tk.Radiobutton(tf, text="Right Tower", variable=self.view_axis, value="RIGHT", command=self.draw_plot).pack(side="left", padx=10)

        tk.Label(tf, text="| Zoom:").pack(side="left", padx=(10, 2))
        tk.Button(tf, text="＋", width=2, command=self.zoom_in).pack(side="left", padx=1)
        tk.Button(tf, text="－", width=2, command=self.zoom_out).pack(side="left", padx=1)
        tk.Button(tf, text="Reset", command=self.reset_view).pack(side="left", padx=2)
        tk.Label(tf, text="(Wheel: Zoom / Right-drag: Pan)", font=("", 8), fg="gray").pack(side="left", padx=4)

        self.fig = Figure(figsize=(5, 5), dpi=100)
        self.ax = self.fig.add_subplot(111)
        self.canvas = FigureCanvasTkAgg(self.fig, master=prev_f)
        self.canvas.get_tk_widget().pack(side="top", fill="both", expand=True)

        self.canvas.mpl_connect('scroll_event', self.on_mouse_scroll)
        self.canvas.mpl_connect('button_press_event', self.on_mouse_press)
        self.canvas.mpl_connect('motion_notify_event', self.on_mouse_drag)
        self.canvas.mpl_connect('button_release_event', self.on_mouse_release)
        
        if self.root_profile_path.get() and self.tip_profile_path.get():
            self.root.after(200, self.update_preview)


    def optimize_rotation(self):
        root_path = self.root_profile_path.get()
        tip_path = self.tip_profile_path.get()
        f1, f2 = (tip_path, root_path) if self.wing_type.get() == "Right" else (root_path, tip_path)
        try:
            ox = float(self.offset_x.get())
            oy = float(self.offset_y.get())
            opt_angle = self.engine.find_optimal_rotation(f1, f2, ox, oy)
            self.rotation_angle.set(round(opt_angle, 1))
            self.update_preview()
        except Exception as e:
            print(f"Optimization error: {e}")

    def browse_file(self, var):
        f = filedialog.askopenfilename(parent=self.root, filetypes=[("DXF Files", "*.dxf")])
        if f:
            var.set(f)
            basename = os.path.basename(f)
            if "TEPart" in basename:
                self.target_type = "TE Part"
                self.custom_plank_path.set(False)
                if hasattr(self, 'chk_custom_plank'):
                    self.chk_custom_plank.config(state="disabled")
                if hasattr(self, 'chk_simplify_te'):
                    self.chk_simplify_te.config(state="normal")
            elif "Plank" in basename:
                self.target_type = "Plank"
                self.simplify_te.set(False)
                if hasattr(self, 'chk_simplify_te'):
                    self.chk_simplify_te.config(state="disabled")
                if hasattr(self, 'chk_custom_plank'):
                    self.chk_custom_plank.config(state="normal")
            self.update_preview()

    def on_simplify_te_toggled(self):
        if self.simplify_te.get():
            self.custom_plank_path.set(False)
            if getattr(self, 'center_profile_path', None) and os.path.exists(self.center_profile_path):
                self.root_profile_path.set(self.center_profile_path)
                self.tip_profile_path.set(self.center_profile_path)
        else:
            if getattr(self, 'orig_root_profile_path', None) and self.orig_root_profile_path:
                self.root_profile_path.set(self.orig_root_profile_path)
            if getattr(self, 'orig_tip_profile_path', None) and self.orig_tip_profile_path:
                self.tip_profile_path.set(self.orig_tip_profile_path)
        self.update_preview()

    def on_slider_move(self, val):
        self.lbl_pct.config(text=f"{int(float(val))}%")
        self.update_preview()

    def on_mouse_scroll(self, event):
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

        xdata, ydata = event.xdata, event.ydata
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

    def on_mouse_press(self, event):
        if event.inaxes != self.ax: return
        if getattr(event, 'dblclick', False):
            self.reset_view()
            return

        is_pan = (event.button in (2, 3)) or (event.button == 1 and getattr(event, 'key', None) == 'shift')
        if is_pan:
            self._pan_start = (event.x, event.y)
            self._pan_xlim = self.ax.get_xlim()
            self._pan_ylim = self.ax.get_ylim()
            try: self.canvas.get_tk_widget().config(cursor="fleur")
            except Exception: pass
            return

        if event.xdata is not None and event.button == 1:
            ex_px = self.ax.transData.transform((self.entry_x.get(), self.entry_y.get()))
            if np.linalg.norm(ex_px - np.array([event.x, event.y])) < 15:
                self.dragging_entry = True

    def on_mouse_drag(self, event):
        if getattr(self, '_pan_start', None) is not None and event.x is not None and event.y is not None:
            bbox = self.ax.bbox
            if bbox.width > 0 and bbox.height > 0:
                dx_px = event.x - self._pan_start[0]
                dy_px = event.y - self._pan_start[1]
                x_range = self._pan_xlim[1] - self._pan_xlim[0]
                y_range = self._pan_ylim[1] - self._pan_ylim[0]
                dx = dx_px * (x_range / bbox.width)
                dy = dy_px * (y_range / bbox.height)
                new_xlim = [self._pan_xlim[0] - dx, self._pan_xlim[1] - dx]
                new_ylim = [self._pan_ylim[0] - dy, self._pan_ylim[1] - dy]
                self.ax.set_xlim(new_xlim)
                self.ax.set_ylim(new_ylim)
                self.saved_view_limits = (new_xlim, new_ylim)
                self.user_zoomed = True
                self.canvas.draw_idle()
            return

        if not self.dragging_entry or event.xdata is None: return
        self.entry_x.set(round(event.xdata, 1))
        self.entry_y.set(round(event.ydata, 1))
        self.draw_plot()

    def on_mouse_release(self, event):
        self.dragging_entry = False
        if getattr(self, '_pan_start', None) is not None:
            self.saved_view_limits = (self.ax.get_xlim(), self.ax.get_ylim())
            self.user_zoomed = True
            self._pan_start = None
            try: self.canvas.get_tk_widget().config(cursor="")
            except Exception: pass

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
        self.draw_plot()

    def update_preview(self):
        root_path = self.root_profile_path.get()
        tip_path = self.tip_profile_path.get()
        
        f1, f2 = (tip_path, root_path) if self.wing_type.get() == "Right" else (root_path, tip_path)
        if self.simplify_te.get():
            f2 = f1

        try:
            self.trajectory_xy, self.trajectory_az, self.foam_xy, self.foam_az = self.engine.compute_trajectory(
                f1, f2, self.kerf_width.get(),
                self.wire_dist.get(), self.block_width.get(),
                self.offset_x.get(), self.offset_y.get(), self.start_shift_pct.get(),
                auto_center=False, reverse_path=self.reverse_path.get(), smooth_curves=self.smooth_curves.get(), rotation_angle=self.rotation_angle.get(),
                custom_plank_path=self.custom_plank_path.get()
            )
            self.draw_plot()
        except Exception as e:
            print(f"Error: {e}")

    def draw_plot(self):
        if self.trajectory_xy is None or self.trajectory_az is None: return
        self.ax.clear()
        self.ax.grid(True, linestyle='--', alpha=0.7)
        self.ax.set_aspect('equal', adjustable='datalim')
        
        ex, ey = self.entry_x.get(), self.entry_y.get()
        ax_names = [v.get().upper().strip() for v in [self.axis_lh, self.axis_lv, self.axis_rh, self.axis_rv]]
        is_simplified = self.simplify_te.get()
        title_suffix = " [2-DOF]" if is_simplified else ""

        if self.view_axis.get() == "LEFT":
            machine_traj, foam_traj = self.trajectory_xy, self.foam_xy
            color_m, color_f = 'b-', 'c--'
            self.ax.set(title=f"Left Tower ({ax_names[0]}{ax_names[1]}){title_suffix}", xlabel=ax_names[0], ylabel=ax_names[1])
        else:
            machine_traj, foam_traj = self.trajectory_az, self.foam_az
            color_m, color_f = 'g-', 'm--'
            self.ax.set(title=f"Right Tower ({ax_names[2]}{ax_names[3]}){title_suffix}", xlabel=ax_names[2], ylabel=ax_names[3])
            
        self.ax.plot(machine_traj[:, 0], machine_traj[:, 1], color_m, linewidth=1.5, label="Machine Trajectory")
        self.ax.plot(foam_traj[:, 0], foam_traj[:, 1], color_f, linewidth=1.5, label="Foam Cut Profile")
        
        # Add a prominent directional arrow near the cut start point
        if len(machine_traj) > 5:
            p_start = machine_traj[0]
            idx_target = min(len(machine_traj) - 1, max(10, int(len(machine_traj) * 0.05)))
            p_target = machine_traj[idx_target]
            self.ax.annotate('', xy=p_target, xytext=p_start,
                             arrowprops=dict(arrowstyle="-|>", color='red', lw=3, mutation_scale=25))

        self.ax.plot([ex, machine_traj[0, 0]], [ey, machine_traj[0, 1]], color='orange', linestyle='--', label="Lead In")
        self.ax.plot(machine_traj[0, 0], machine_traj[0, 1], 'ro', markersize=6, label="Cut Start")
        self.ax.plot(ex, ey, 'gX', markersize=10, label="Entry/Exit Point")
        self.ax.legend()
        if getattr(self, 'user_zoomed', False) and getattr(self, 'saved_view_limits', None):
            self.ax.set_xlim(self.saved_view_limits[0])
            self.ax.set_ylim(self.saved_view_limits[1])
        self.canvas.draw()

    # --- 新規追加: 3Dプレビュー機能 ---
    def show_3d_preview(self):
        if self.foam_xy is None or self.foam_az is None:
            self.update_preview()
            if self.foam_xy is None:
                messagebox.showerror("Error", "Could not compute 3D trajectory. Please check your files.", parent=self.root)
                return

        top = tk.Toplevel(self.root)
        top.transient(self.root)
        top.lift()
        top.title("3D Ruled Surface Preview")
        top.geometry("1000x750")
        top.minsize(800, 600)

        fig = Figure(figsize=(8, 6), dpi=100)
        # projection='3d' で3D描画用の軸を作成
        ax = fig.add_subplot(111, projection='3d')

        bw_half = self.block_width.get() / 2.0
        wd_half = self.wire_dist.get() / 2.0

        # 材料の左面と右面の座標（コード方向）
        chord_l, z_l = self.foam_xy[:, 0], self.foam_xy[:, 1]
        chord_r, z_r = self.foam_az[:, 0], self.foam_az[:, 1]
        
        # タワー（マシン）の軌道
        mach_chord_l, mach_z_l = self.trajectory_xy[:, 0], self.trajectory_xy[:, 1]
        mach_chord_r, mach_z_r = self.trajectory_az[:, 0], self.trajectory_az[:, 1]
        
        # 3D空間のX軸をワイヤー方向（左右）、Y軸をコード方向（前後）とする
        x_3d_l = np.full_like(chord_l, -bw_half)
        x_3d_r = np.full_like(chord_r, bw_half)
        
        x_3d_mach_l = np.full_like(mach_chord_l, -wd_half)
        x_3d_mach_r = np.full_like(mach_chord_r, wd_half)

        # 軌道の輪郭線を描画
        ax.plot(x_3d_mach_l, mach_chord_l, mach_z_l, 'c--', linewidth=1.5, alpha=0.7, label="Left Tower (XY)")
        ax.plot(x_3d_mach_r, mach_chord_r, mach_z_r, 'm--', linewidth=1.5, alpha=0.7, label="Right Tower (AZ)")
        ax.plot(x_3d_l, chord_l, z_l, 'b-', linewidth=2, label="Left Foam Cut")
        ax.plot(x_3d_r, chord_r, z_r, 'g-', linewidth=2, label="Right Foam Cut")

        # ワイヤーの軌跡（線織面 / Ruled Surface）を描画
        # 重くなりすぎないように100〜150本程度に間引く
        step = max(1, len(chord_l) // 150)
        for i in range(0, len(chord_l), step):
            # タワー間のワイヤー全体を薄く描画
            ax.plot([x_3d_mach_l[i], x_3d_mach_r[i]], [mach_chord_l[i], mach_chord_r[i]], [mach_z_l[i], mach_z_r[i]], color='gray', alpha=0.2)
            # 材料内部のワイヤーを少し濃く描画
            ax.plot([x_3d_l[i], x_3d_r[i]], [chord_l[i], chord_r[i]], [z_l[i], z_r[i]], color='black', alpha=0.4)

        # カット開始地点
        ax.plot([x_3d_mach_l[0]], [mach_chord_l[0]], [mach_z_l[0]], 'ro')
        ax.plot([x_3d_mach_r[0]], [mach_chord_r[0]], [mach_z_r[0]], 'ro')

        # 軸ラベルの設定 (直感的な方向にマッピング)
        ax.set_xlabel('Wire Axis (Left-Right) mm')
        ax.set_ylabel('Chord Axis (Front-Back) mm')
        ax.set_zlabel('Z (Vertical) mm')
        ax.set_title("Foam Block Cut Preview")
        ax.legend()

        # XYZの比率を1:1:1に近づけるためのスケーリング補正
        max_range = np.array([wd_half*2, mach_chord_l.max()-mach_chord_l.min(), mach_z_l.max()-mach_z_l.min()]).max() / 2.0
        mid_x = 0
        mid_y = (mach_chord_l.max()+mach_chord_l.min()) * 0.5
        mid_z = (mach_z_l.max()+mach_z_l.min()) * 0.5
        
        ax.set_xlim(mid_x - max_range, mid_x + max_range)
        ax.set_ylim(mid_y - max_range, mid_y + max_range)
        ax.set_zlim(mid_z - max_range, mid_z + max_range)

        canvas = FigureCanvasTkAgg(fig, master=top)
        canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        canvas.draw()
    # ----------------------------------

    def generate_gcode(self):
        if self.trajectory_xy is None:
            messagebox.showerror("Error", "Preview trajectory first.", parent=self.root)
            return
            
        axes = [v.get().upper().strip() for v in [self.axis_lh, self.axis_lv, self.axis_rh, self.axis_rv]]
        
        gcode_str = self.engine.generate_gcode_string(
            self.trajectory_xy, self.trajectory_az, 
            self.foam_xy, self.foam_az,
            self.entry_x.get(), self.entry_y.get(), axes,
            target_f=self.feedrate.get(),
            spindle_mode=self.spindle_mode.get(),
            s_value=self.s_value.get(),
            two_axis=self.simplify_te.get()
        )

        save_path = filedialog.asksaveasfilename(parent=self.root, defaultextension=".nc", filetypes=[("G-Code", "*.nc *.gcode")])
        if save_path:
            if not os.path.splitext(save_path)[1]: save_path += ".nc"
            with open(save_path, 'w') as f:
                f.write(gcode_str)
            messagebox.showinfo("Success", f"Saved to:\n{save_path}", parent=self.root)