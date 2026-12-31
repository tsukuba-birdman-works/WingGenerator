#pragma once

#include "winggen/geom2d.h"
#include "winggen/param_store.h"
#include "winggen/project.h"
#include "winggen/rib_engine.h"

#include <array>
#include <string>
#include <vector>

namespace winggen {

struct FoamSettings {
    double kerf = 1.5;
    double wire_dist = 1000.0;
    double block_width = 910.0;
    double offset_x = 0.0;
    double offset_y = 0.0;
    double entry_x = 0.0;
    double entry_y = 0.0;
    double feedrate = 100.0;
    double shift_pct = 0.0;              // 0..100% cut start shift
    double rotation_deg = 0.0;           // -180..180 deg
    bool auto_center = false;            // Matches Python PySideFoamCutterWindow (auto_center=False)
    bool reverse_path = false;
    bool smooth_curves = false;
    bool custom_plank_path = true;       // Special inner->outer plank hotwire path
    bool custom_te_path = false;         // Special TE path (starts/ends on thick front face)
    int te_thin_mode = 1;                // 0: Sharp TE overshoot, 1: Min thickness clamp (keep chord), 2: Trim thin TE below te_min_thick_mm
    double te_min_thick_mm = 2.0;        // Threshold thickness (mm) for mode 1 (clamp) / mode 2 (trim)
    double te_overshoot_mm = 5.0;        // Extra overshoot past sharp-TE kerf intersection for mode 0 (mm)
    bool simplify_te_2dof = false;       // 2-DOF mode (X/Y only)
    std::string wing_type = "Right";     // "Right" or "Left"
    std::string ax_lh = "X";
    std::string ax_lv = "Y";
    std::string ax_rh = "A";
    std::string ax_rv = "Z";
    std::string spindle_mode = "M3";     // "M3" or "M4 (Dynamic/Laser)"
    std::string start_move_cmd = "G0";   // "G0" or "G1"
    double start_feedrate = 100.0;
    double s_val = 1000.0;
    std::string target = "Plank";        // "Plank", "Airfoil", "TE Part"
};

struct FoamTrajectory {
    bool ok = false;
    std::string error_msg;
    bool custom_plank_applied = false;
    bool custom_te_applied = false;
    Poly2D traj_xy;   // Left tower machine trajectory (Lh, Lv)
    Poly2D traj_az;   // Right tower machine trajectory (Rh, Rv)
    Poly2D foam_xy;   // Left foam face profile
    Poly2D foam_az;   // Right foam face profile
    double block_width = 0.0;
    double wire_dist = 0.0;
};

struct FoamResult {
    bool ok = false;
    std::string error_msg;
    std::string gcode;
    int point_count = 0;
    double block_span = 0.0;
    double total_path_mm = 0.0;
    FoamTrajectory trajectory;
};

FoamSettings load_foam_settings(const ParamStore& store);

// Parse a 2D profile DXF (LWPOLYLINE, POLYLINE, LINE, ARC) into a single chained Poly2D
Poly2D parse_foam_dxf_profile(const std::string& filepath, std::string* err_out = nullptr);

// Find rotation angle (-90..+90 deg, 0.5 deg step) minimizing combined Y bounding box height
double find_optimal_foam_rotation(const Poly2D& pts1, const Poly2D& pts2,
                                  double ox = 0.0, double oy = 0.0);

// Compute shift_pct (0..100%) placing the closed-loop cut start at the thick front-face midpoint of a TE Part
double compute_te_front_shift_pct(const Poly2D& poly);

// Compute 4-axis/2-axis hotwire trajectories matching Python core/foam_engine.py
FoamTrajectory compute_foam_trajectory(const Poly2D& left_raw,
                                       const Poly2D& right_raw,
                                       const FoamSettings& fs);

// Generate 4-axis / 2-axis G-code string with exact 4-axis effective feedrate scaling
std::string generate_foam_gcode_string(const FoamTrajectory& tr, const FoamSettings& fs);

// Convenience wrapper: generate XYUV/XYAZ G-code between two rib stations
FoamResult generate_foam_xyuv_gcode(const RibResult& root_rib, double y0,
                                    const RibResult& tip_rib, double y1,
                                    const FoamSettings& fs);

}  // namespace winggen
