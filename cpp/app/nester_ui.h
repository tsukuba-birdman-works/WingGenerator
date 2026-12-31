#pragma once

#include "launcher_ui.h"
#include "winggen/gcode_nester.h"

#include <optional>
#include <string>
#include <vector>

namespace winggen {

struct NesterUndoSnapshot {
    NesterBedConfig bed;
    std::vector<NestedGCodePart> parts;
    int selected_idx = -1;
    int next_part_id = 1;
    std::string label;
};

struct GCodeNesterState {
    NesterBedConfig bed;
    std::vector<NestedGCodePart> parts;
    std::vector<Vec2> collision_points;
    std::vector<bool> trans_collisions;
    std::vector<Vec2> trans_collision_pts;
    int next_part_id = 1;
    int selected_idx = -1;
    int selected_trans_idx = -1;
    int dragging_trans_cp = -1;
    Vec2 drag_trans_cp_orig{0.0, 0.0};
    bool show_right_tower = true;

    // CAD-style 2D canvas right-click context menu state (distinguishes click vs pan drag)
    bool rclick_pressed = false;
    double rclick_press_x = 0.0;
    double rclick_press_y = 0.0;
    Vec2 ctx_world{0.0, 0.0};
    int ctx_hit_part = -1;
    int ctx_hit_bed_vtx = -1;
    int ctx_hit_bed_edge = -1;
    int ctx_hit_trans_leg = -1;
    int ctx_hit_trans_cp = -1;

    // Active right-pane tab: 0 = 2D Layout, 1 = 3D Simulation
    int active_view_tab = 0;

    // 2D Viewport camera (world coords in mm)
    double cam_cx = 900.0;
    double cam_cy = 450.0;
    double cam_scale = 0.55;  // px per mm
    bool need_fit = true;
    bool show_rapids = true;
    bool show_bboxes = true;
    bool show_cut_order = true;
    bool snap_grid = false;
    double snap_step_mm = 5.0;
    bool snap_angle = false;
    double snap_angle_deg = 15.0;

    // 2D Canvas drag state
    bool dragging_part = false;
    double drag_start_tx = 0.0;
    double drag_start_ty = 0.0;
    double drag_start_wx = 0.0;
    double drag_start_wy = 0.0;

    // Blender-style modal R-key rotation state
    bool rotating_modal = false;
    double rot_modal_orig_deg = 0.0;
    double rot_modal_pivot_wx = 0.0;
    double rot_modal_pivot_wy = 0.0;
    double rot_modal_start_ang = 0.0;
    std::string rot_modal_num_buf;

    // CAD-style arbitrary polygon bed drawing / vertex editing state
    bool drawing_bed_poly = false;
    std::string poly_coord_buf;        // Live keyboard coord input e.g. "300,200" or "@100,0"
    double new_vtx_x = 0.0;
    double new_vtx_y = 0.0;
    int dragging_bed_vtx = -1;
    Vec2 drag_bed_vtx_orig{0.0, 0.0};

    // 3D Simulation state
    std::vector<SimSegment3D> sim_segs;
    bool sim_dirty = true;
    bool sim_playing = false;
    double sim_time_s = 0.0;
    double sim_total_s = 0.0;
    float sim_speed = 20.0f;
    bool sim_show_rapids = true;
    bool sim_show_remaining = true;

    // 3D Orbit camera (degrees & world center)
    double cam3_yaw_deg = -40.0;
    double cam3_pitch_deg = 32.0;
    double cam3_dist = 1800.0;
    double cam3_tx = 900.0;
    double cam3_ty = 450.0;
    double cam3_tz = 0.0;
    bool sim_need_fit = true;

    std::string status_msg;
    std::string error_msg;

    // Undo / Redo history (Ctrl+Z / Ctrl+Y / Ctrl+Shift+Z)
    std::vector<NesterUndoSnapshot> undo_stack;
    std::vector<NesterUndoSnapshot> redo_stack;
    std::optional<NesterUndoSnapshot> pending_undo_snap;

    NesterUndoSnapshot capture_snapshot(const std::string& label = "") const;
    void push_undo(const std::string& label);
    void push_undo_snapshot(NesterUndoSnapshot snap);
    bool undo();
    bool redo();

    void mark_layout_dirty();

    bool add_gcode_text(const std::string& gcode_text,
                        const std::string& name,
                        const std::string& source_path = "");

    bool add_gcode_file(const std::string& filepath);

    bool load_nester_bundle_file(const std::string& filepath, bool replace_existing = true);

    int add_gcode_directory(const std::string& dirpath);

    void clear_all();
};

LauncherAction draw_gcode_nester_mode(int win_w, int win_h, float menu_h,
                                      GCodeNesterState& state);

}  // namespace winggen
