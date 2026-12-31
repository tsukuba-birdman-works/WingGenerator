#pragma once

#include "gl_viewport3d.h"
#include "winggen/foam_engine.h"
#include "winggen/full_wing_engine.h"
#include "winggen/param_store.h"
#include "winggen/project.h"
#include "winggen/rib_engine.h"

#include <string>
#include <vector>

namespace winggen {

enum class AppMode {
    Launcher = 0,
    Batch = 1,
    FullWing = 2,
    FoamCam = 3,
    GCodeNester = 4,
};

struct LauncherAction {
    bool switch_mode = false;
    AppMode next_mode = AppMode::Launcher;
    std::string open_json_path;
    std::string launch_glb_viewer_path;
    std::string send_foam_gcode;
    std::string send_foam_name;
    double send_foam_kerf = 1.5;
    double send_foam_span = 800.0;
    double send_foam_wire_dist = 1000.0;
    std::string status_msg;
};

struct FullWingState {
    std::vector<WingPanelSpec> panels;
    bool mirror_left = true;
    bool initialized = false;
    bool built = false;
    double last_build_ms = 0.0;
    size_t part_count = 0;
    size_t tri_count = 0;
    std::vector<ScenePart3D> last_parts;
    std::string status_msg;
};

struct FoamCamState {
    // Source mode: 0 = DXF Profiles (Python default), 1 = Project JSON Rib Stations
    int source_mode = 0;

    // DXF profile paths & cached profiles
    std::string root_dxf_path;
    std::string tip_dxf_path;
    std::string center_dxf_path;
    std::string orig_root_dxf_path;
    std::string orig_tip_dxf_path;
    double target_thickness = 0.0;
    std::string wing_name_override;
    Poly2D root_profile;
    Poly2D tip_profile;

    // Project JSON mode (optional convenience)
    std::string json_path;
    ParamStore store;
    ProjectConfig cfg;
    RibEngine engine;
    int root_idx = 0;
    int tip_idx = 1;
    int target_idx = 0;  // 0=Plank, 1=Airfoil, 2=TE Part
    bool loaded = false;
    RibResult root_rib;
    RibResult tip_rib;

    // Foam CAM settings & computed trajectory / G-code
    FoamSettings fs;
    FoamTrajectory traj;
    FoamResult last_result;
    bool has_result = false;
    bool need_recompute = false;

    // 2D CAD Viewport state
    int view_axis = 0;           // 0 = Left Tower (XY), 1 = Right Tower (AZ)
    int active_tab = 0;          // 0 = 2D CAD, 1 = 3D Ruled Surface, 2 = G-Code
    double cam_cx = 0.0;
    double cam_cy = 0.0;
    double cam_scale = 1.5;      // px per mm
    bool need_fit_2d = true;
    bool dragging_entry = false;
    bool dragging_start = false;
    double drag_start_orig_shift = 0.0;
    Poly2D drag_start_ref_traj;

    // 3D Ruled Surface Viewport state (matches Python FoamCAD3DWidget)
    double cam3_azim = 38.0;
    double cam3_elev = 26.0;
    double cam3_dist = 1600.0;
    double cam3_target_dist = 1600.0;
    double cam3_pan_x = 0.0;
    double cam3_pan_y = 0.0;
    bool need_fit_3d = true;
    bool show_ruled_lines = true;
    bool show_machine_path = true;
    bool show_block_box = true;
    bool launched_from_batch = false;

    std::string status_msg;
};

// Load a Python-compatible foam_config.json into FoamCamState (for --foam-config CLI launch)
bool load_foam_config_json(FoamCamState& st, const std::string& cfg_path);

// Initialize FoamCamState directly from C++ Batch Mode project & selected start/end rib indices
void init_foam_cam_from_batch(FoamCamState& st, const ProjectConfig& cfg,
                              const ParamStore& store, int start_idx, int end_idx);

// Render the centered Mode Selection Launcher screen.
LauncherAction draw_launcher_screen(int win_w, int win_h, float menu_h,
                                    const std::vector<std::string>& presets,
                                    const std::string& status_msg);

// Render the Full Wing Multi-Panel 3D Assembly mode (left controls + right GPU 3D viewport).
LauncherAction draw_full_wing_mode(int win_w, int win_h, float menu_h,
                                   const std::vector<std::string>& presets,
                                   FullWingState& state,
                                   GLViewport3D& vp3d);

// Render the 4-Axis Hot-Wire Foam Cutter CAM mode (left controls + right 2D contour & G-code preview).
LauncherAction draw_foam_cam_mode(int win_w, int win_h, float menu_h,
                                  const std::vector<std::string>& presets,
                                  FoamCamState& state);

// Spawn the standalone winggen_viewer binary in the background for an external .glb/.gltf file.
bool launch_external_glb_viewer(const std::string& exe_dir, const std::string& glb_path);

}  // namespace winggen
