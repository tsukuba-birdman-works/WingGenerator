#pragma once

#include "winggen/fea_engine.h"
#include "winggen/jig_engine.h"
#include "winggen/param_store.h"
#include "winggen/pipe_cutline.h"
#include "winggen/project.h"
#include "winggen/weight_engine.h"

#include <imgui.h>
#include <string>
#include <unordered_map>
#include <vector>

namespace winggen {

struct BatchExportSelectionState {
    std::unordered_map<std::string, bool> dxf_sel;
    std::unordered_map<std::string, bool> cnc_sel;

    bool req_export_dxf = false;
    bool req_export_single_dxf = false;
    bool req_export_stl = false;
    bool req_export_glb = false;
    bool req_export_gcode = false;
    bool req_send_to_nester = false;
    bool req_open_foam_cam = false;
    int foam_start_idx = 0;
    int foam_end_idx = 1;

    bool is_dxf_selected(const std::string& key, bool def = true) const {
        auto it = dxf_sel.find(key);
        return (it != dxf_sel.end()) ? it->second : def;
    }
    bool is_cnc_selected(const std::string& key, bool def = true) const {
        auto it = cnc_sel.find(key);
        return (it != cnc_sel.end()) ? it->second : def;
    }
};

// Renders the full multi-tab batch_mode parameter UI backed directly by ParamStore.
// Returns true if any parameter was modified (caller should refresh ProjectConfig & regenerate).
bool draw_batch_param_tabs(ParamStore& store, const ProjectConfig& cfg,
                           BatchExportSelectionState& export_sel, std::string& status_msg);

// Renders the scrollable Rib List table (Index, Y, Chord, AoA, Thick).
// Returns true if the user clicked a different rib_index.
bool draw_rib_list_table(const ProjectConfig& cfg, int& rib_index);

// Renders the interactive 2D Wing Planform view (LE/TE, spars, ribs, X-brace wires, jigs).
void draw_planform_viewport(const ProjectConfig& cfg, const ParamStore& store, int selected_rib_idx);

// Renders the 2D Jig preview viewport (jig selector bar + split/monolithic toggle + outline + engraving).
// Returns true if split_mode was toggled (caller should rebuild jigs).
bool draw_jig_viewport(const std::vector<JigResult>& jigs, int& selected_jig_idx, ParamStore& store);

// Renders the Weight & Density editor + Breakdown + Station Specs table.
// Returns true if any density/material property changed (caller should rebuild weight).
bool draw_weight_viewport(const WeightSummary& ws, const ProjectConfig& cfg,
                          WeightMaterialProps& mprops, std::string& status_msg);

// Renders the 2D Rib FEA & Aerodynamic Cp Analysis tab.
void draw_fea_viewport(const RibResult& rib, const ProjectConfig& cfg, int rib_index,
                       FeaSettings& fcfg, FeaResult& fres, float& disp_scale,
                       std::string& status_msg);

struct PipeCutlineTabState {
    int mode = 0;  // 0 = Auto-extracted wing pipes, 1 = Manual single/double-end
    bool dirty = true;
    int selected_idx = 0;
    std::vector<PipeCutPartSpec> parts;
    std::vector<PipeCutlineResult> results;

    // Manual input state
    char manual_name[64] = "Custom_Pipe";
    double manual_cut_dia = 20.0;
    bool manual_double_ended = true;
    double manual_join_dia_a = 48.6;
    double manual_angle_a = 45.0;
    double manual_join_dia_b = 48.6;
    double manual_angle_b = 60.0;
    double manual_center_length = 120.0;
    double manual_phase_deg = 0.0;
    double manual_margin_mm = 10.0;
    PipeCutlineResult manual_result;
    bool manual_dirty = true;

    // 2D CAD preview camera
    double cam_cx = 0.0;
    double cam_cy = 0.0;
    double cam_scale = 2.0;
    bool need_fit = true;
    bool show_planform = true;

    // Output scaling (shared by DXF & PDF exports; compensates paper thickness / printer drift)
    bool export_scale_uniform = true;
    double export_scale_x = 1.0;
    double export_scale_y = 1.0;

    // 1:1 Printable PDF layout options
    int pdf_paper_preset = 0;  // 0=A4, 1=A3, 2=B4, 3=B5, 4=Letter, 5=Custom
    PipePdfExportOptions pdf_opt;
};

// Renders the Pipe Cutline (相貫線展開図) tab with auto wing extraction, manual mode, 2D preview, and DXF export.
// Returns true if the caller should re-extract wing pipe parts.
bool draw_pipe_cutline_viewport(const ProjectConfig& cfg, PipeCutlineTabState& st, std::string& status_msg);

}  // namespace winggen
