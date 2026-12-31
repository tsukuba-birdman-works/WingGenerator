#pragma once

#include "winggen/geom2d.h"
#include "winggen/param_store.h"
#include "winggen/project.h"
#include "winggen/rib_engine.h"

#include <string>
#include <vector>

namespace winggen {

struct JigHole {
    double x = 0.0;
    double y = 0.0;
    double r = 2.1;
};

struct SplitJigSupport {
    std::string name;                  // "F", "F2", "M", "R", "TE"
    Poly2D outline;                    // Support contour in assembled world coords
    std::vector<JigHole> bolt_holes;   // 4 matched φ4.2 bolt holes
    std::vector<Poly2D> engravings;    // CNC single-line stroke text
    std::string text;
};

struct SplitJigData {
    Poly2D base_plate;                 // 900x60 base plate with 2 bottom slots
    std::vector<JigHole> base_holes;   // Standard 42-hole φ4.2 grid
    Poly2D foot1_assembled;            // Cross-section at slot 1
    Poly2D foot2_assembled;            // Cross-section at slot 2
    Poly2D foot_unit;                  // 169x75 foot profile with top slot (for DXF cutting)
    std::vector<SplitJigSupport> supports;
};

struct JigSettings {
    std::vector<double> y_positions;
    bool split_mode = true;
    std::string extrude_align = "中心に合わせる";
    double thickness = 9.0;
    double base_height = 100.0;
    double base_thickness = 25.0;
    double base_chord_offset = 0.0;
    double wall_thickness = 15.0;
    double pillar_angle_deg = 75.0;
    double main_spar_depth_pct = 60.0;
    double rear_spar_depth_pct = 100.0;
    double align_spar_depth_pct = 100.0;
    double te_stopper_height = 10.0;
    double slot_interval = 100.0;
    double slot_width = 3.0;
    double slot_depth = 10.0;

    // Split jig defaults (matching core/engine.py:generate_split_jig_at_y)
    double bp_length = 900.0;
    double bp_height = 60.0;
    double bp_hole_dia = 4.2;
    double bp_hole_start_x = 20.0;
    double bp_hole_pitch_x = 40.0;
    double bp_hole_y1 = 20.0;
    double bp_hole_y2 = 40.0;
    double bp_slot1_x = 145.5;
    double bp_slot2_x = 835.5;
    double bp_slot_width = 0.0;        // <=0 uses thickness
    double bp_slot_depth = 30.0;
    double bp_cf_offset = 108.10;
    double bp_cm_offset = 408.10;
    double foot_width = 169.0;
    double foot_height = 75.0;
    double foot_slot_width = 0.0;      // <=0 uses thickness
    double foot_slot_depth = 30.0;
    double text_height = 10.0;
};

struct JigResult {
    double y_pos = 0.0;
    int jig_idx = 0;
    bool is_joint_only = false;
    bool is_split = true;
    Poly2D outline;                    // Monolithic outline (or base_plate in split mode)
    SplitJigData split;                // Populated when is_split == true
    Poly2D ref_airfoil;                // Reference airfoil at y_pos (for overlay)
    std::vector<Poly2D> ref_holes;     // Reference spar circles (for overlay)
    std::vector<Poly2D> engravings;    // CNC single-line stroke text (monolithic mode)
    std::string label;
};

JigSettings load_jig_settings(const ParamStore& store);
JigResult generate_jig_at_y(const ProjectConfig& cfg, const JigSettings& js,
                            RibEngine& engine, double y_jig, int j_idx = 0);
std::vector<JigResult> generate_all_jigs(const ProjectConfig& cfg, const JigSettings& js,
                                         RibEngine& engine);

}  // namespace winggen
