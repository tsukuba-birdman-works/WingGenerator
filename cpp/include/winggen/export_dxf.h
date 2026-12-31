#pragma once

#include "winggen/jig_engine.h"
#include "winggen/project.h"
#include "winggen/rib_engine.h"

#include <string>
#include <vector>

namespace winggen {

struct DxfExportOptions {
    bool layer_rib_outline = true;
    bool layer_holes = true;
    bool layer_truss = true;
    bool layer_plank = true;
    bool layer_te_part = true;
    bool layer_te_balsa = true;
    bool layer_stringers = true;
    bool layer_caps = true;
    bool layer_xbrace = true;
    bool layer_chord_line = false;
};

// Export a single rib to an ASCII R12/R2000-compatible DXF file (LWPOLYLINEs on named layers)
bool export_rib_dxf(const std::string& filepath,
                    const RibResult& rib,
                    const DxfExportOptions& opts = {});

// Export all ribs of a wing into out_dir as <wing_name>_rib_00.dxf ...
int export_wing_dxf_dir(const std::string& out_dir,
                        const ProjectConfig& cfg,
                        const std::vector<RibResult>& ribs,
                        const DxfExportOptions& opts = {});

// Export a single jig (outline + CNC engraving strokes) to DXF
bool export_jig_dxf(const std::string& filepath, const JigResult& jig);

// Export all ribs + all jigs neatly nested onto a single All-in-One DXF sheet
bool export_all_in_one_dxf(const std::string& filepath,
                           const ProjectConfig& cfg,
                           const std::vector<RibResult>& ribs,
                           const std::vector<JigResult>& jigs,
                           const DxfExportOptions& opts = {});

}  // namespace winggen
