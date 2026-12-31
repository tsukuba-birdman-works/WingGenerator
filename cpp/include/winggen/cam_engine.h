#pragma once

#include "winggen/jig_engine.h"
#include "winggen/param_store.h"
#include "winggen/rib_engine.h"

#include <string>
#include <vector>

namespace winggen {

struct CamSettings {
    double tool_dia = 2.0;
    double mat_thick = 10.0;
    double safe_z = 5.0;
    double feed_rate = 1000.0;
    double plunge_rate = 300.0;
    double spindle_speed = 5000.0;
    double extra_depth = 0.5;
    double stepdown = 3.5;
    bool climb_milling = true;

    bool tabs_active = true;
    double tab_width = 4.0;
    double tab_thickness = 3.0;

    // Jig CNC specific
    double jig_stepdown = 2.0;
    bool jig_marking_act = true;
    double jig_marking_depth = 0.5;
    double jig_marking_feed = 1500.0;
};

struct CamResult {
    std::string gcode;
    double total_cut_mm = 0.0;
    double est_time_min = 0.0;
    int line_count = 0;
};

CamSettings load_cam_settings(const ParamStore& store);

// Generate 3-axis CNC G-code for a single rib (holes -> trusses with tabs -> outer profile)
CamResult generate_rib_gcode(const RibResult& rib, const CamSettings& cs, const std::string& job_name = "Rib");

// Generate 3-axis CNC G-code for a jig (engraving -> bolt holes -> outer profile(s))
CamResult generate_jig_gcode(const JigResult& jig, const CamSettings& cs);

// Generate 3-axis CNC G-code for a TE Balsa part (rear spar hole if inside -> outer profile)
CamResult generate_te_balsa_gcode(const RibResult& rib, const CamSettings& cs,
                                  double balsa_thick_mm = 1.0,
                                  const std::string& job_name = "TE_Balsa");

bool write_gcode_file(const std::string& filepath, const std::string& gcode);

}  // namespace winggen
