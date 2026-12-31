#pragma once

#include "winggen/export_3d.h"
#include "winggen/project.h"
#include "winggen/rib_engine.h"
#include "winggen/weight_engine.h"

#include <array>
#include <string>
#include <unordered_map>
#include <vector>

namespace winggen {

// Legacy simple panel spec (kept for backward compatibility with existing tests)
struct WingPanelSpec {
    std::string json_path;
    double dihedral_deg = 0.0;
};

// Dihedral assembly mode matching Python FullWingAssemblyEngine
enum class DihedralMode {
    Disabled = 0,       // 0 deg flat
    Discontinuous = 1,  // Rigid panel tilt at each joint (absolute dihedral)
    Continuous = 2,     // Smooth arc curve with tangent continuity across joints
};

// Placement mode for outer wing sections
enum class WingSideMode {
    Center = 0,  // Center wing centered at Y=0
    Both = 1,    // Symmetric R & L
    Right = 2,   // Right wing only (+Y)
    Left = 3,    // Left wing only (-Y)
};

struct FullWingSectionSpec {
    bool is_center = false;
    std::string name;
    std::string json_path;
    WingSideMode side_mode = WingSideMode::Both;
    double dihedral_deg = 0.0;
};

struct FullWingBoltOptions {
    bool show_joint_bolts = true;
    int head_type = 0;  // 0 = hex (六角ボルト), 1 = socket (六角穴付き)
    int head_side = 0;  // 0 = root (Root->Tip), 1 = tip (Tip->Root)
};

enum class WingtipFinSource {
    None = 0,
    Import3D = 1,          // .step / .stp / .stl / .obj / .glb
    WingtipGenerator = 2,  // Placeholder (currently unimplemented)
};

struct WingtipFinSpec {
    WingtipFinSource source = WingtipFinSource::None;
    std::string model_path;
    WingSideMode side_mode = WingSideMode::Both;  // Both / Right / Left
    bool attach_to_wingtip = true;                // Auto-attach origin to outermost wingtip (Y, Z)
    bool follow_dihedral = true;                  // Align fin frame with outermost wingtip dihedral angle
    bool uniform_scale = true;
    std::array<double, 3> scale{1.0, 1.0, 1.0};      // X, Y, Z scale factors (KiCad-style)
    std::array<double, 3> rot_deg{0.0, 0.0, 0.0};    // X (Roll), Y (Pitch), Z (Yaw) deg
    std::array<double, 3> offset_mm{0.0, 0.0, 0.0};  // X, Y, Z offset in mm
};

struct FullWingAssemblyConfig {
    DihedralMode dihedral_mode = DihedralMode::Discontinuous;
    FullWingBoltOptions bolts;
    FullWingSectionSpec center;
    std::vector<FullWingSectionSpec> wings;
    WingtipFinSpec wingtip_fin;
};

// Resolved single-instance placement of a wing panel in global coordinates
struct FullWingPlacement {
    std::string panel_id;
    std::string label;
    int section_idx = 0;
    int side = 1;  // 0 = center, +1 = right, -1 = left
    bool mirror_y = false;
    double dihedral_deg = 0.0;
    double dihedral_start_deg = 0.0;
    DihedralMode dihedral_mode = DihedralMode::Discontinuous;
    double span = 0.0;
    std::array<double, 3> attach_xyz{0.0, 0.0, 0.0};
    std::array<double, 3> tip_xyz{0.0, 0.0, 0.0};        // Right tip for center wing
    std::array<double, 3> tip_left_xyz{0.0, 0.0, 0.0};   // Left tip for center wing
    std::string json_path;
    ProjectConfig cfg;
};

struct FullWingJointSummaryRow {
    std::string panel;
    double dihedral_start_deg = 0.0;
    double dihedral_deg = 0.0;
    double root_y = 0.0;
    double root_z = 0.0;
    double tip_y = 0.0;
    double tip_z = 0.0;
};

// 2D drawing primitives for Front View (Y-Z) and Top View (Y-X)
struct FullWing2DPoly {
    std::vector<std::array<double, 2>> pts;  // (u, v) in mm
    std::array<uint8_t, 4> fill{75, 220, 165, 50};
    std::array<uint8_t, 4> border{75, 220, 165, 220};
    float width = 1.5f;
    std::string layer;  // "翼外形", "主桁", "リアスパ", "コネクタ", "斜めコネクタ", "リブ", "Xブレース"
};

struct FullWing2DLine {
    std::vector<std::array<double, 2>> pts;
    std::array<uint8_t, 4> color{200, 210, 225, 220};
    float width = 1.4f;
    bool dashed = false;
    std::string layer;
};

struct FullWing2DMarker {
    double u = 0.0;
    double v = 0.0;
    std::array<uint8_t, 4> color{255, 200, 60, 255};
    std::string label;
    std::string layer = "接合部";
};

struct FullWing2DViewPack {
    std::vector<FullWing2DPoly> polys;
    std::vector<FullWing2DLine> lines;
    std::vector<FullWing2DMarker> markers;
};

struct FullWingBoltMatch {
    std::string joint_id;
    std::string joint_label;
    std::string slot;
    std::string iso_name;  // e.g. "M4", "M5", "M6"
    double nominal_dia = 4.0;
    double radial_err_mm = 0.0;
    double angle_err_deg = 0.0;
    bool misaligned = false;
    std::array<double, 3> p_root_face{0.0, 0.0, 0.0};
    std::array<double, 3> p_tip_face{0.0, 0.0, 0.0};
    std::array<double, 3> axis_out{0.0, 1.0, 0.0};
};

struct FullWingBoltAnalysis {
    std::vector<FullWingBoltMatch> bolts;
    std::vector<std::string> warnings;
};

struct FullWing2DAssemblyResult {
    std::vector<FullWingPlacement> placements;
    std::vector<FullWingJointSummaryRow> joints;
    double projected_span_mm = 0.0;
    double max_tip_z_mm = 0.0;
    FullWing2DViewPack front;  // (u=Y, v=Z)
    FullWing2DViewPack top;    // (u=Y, v=-X, LE up)
    FullWingBoltAnalysis bolt_analysis;
    std::vector<std::string> lr_auto_fixed_notes;  // Notes when mixed Left/Right JSONs were auto-normalized
    std::string fin_status;
};

struct FullWingPanelWeightRow {
    std::string section_name;
    int count = 1;  // 2 for symmetric R&L, 1 for Center/Right/Left
    double single_g = 0.0;
    double total_g = 0.0;
    double ribs_g = 0.0;
    double spars_g = 0.0;
    double plank_te_g = 0.0;
    double other_g = 0.0;
    double area_m2 = 0.0;
    WeightSummary detail;
};

struct FullWingWeightResult {
    std::vector<FullWingPanelWeightRow> panels;
    double total_g = 0.0;
    double total_area_m2 = 0.0;
    double total_ribs_g = 0.0;
    double total_spars_g = 0.0;
    double total_plank_te_g = 0.0;
    double total_other_g = 0.0;
};

// Load a 3D mesh for a wingtip fin (.stl, .obj, .glb, .step/.stp)
bool load_wingtip_3d_mesh(const std::string& filepath, Mesh3D& out_mesh, std::string* err_out = nullptr);

// Resolve panel placements from an assembly config
std::vector<FullWingPlacement> resolve_full_wing_placements(const FullWingAssemblyConfig& cfg);

// Assemble 2D Front & Top views, joint coordinate summary, and joint bolt alignment check
FullWing2DAssemblyResult assemble_full_wing_2d(const FullWingAssemblyConfig& cfg);

// Assemble 3D full wing scene using a per-json_path local 3D mesh cache for fast dihedral/bolt updates
std::vector<ScenePart3D> assemble_full_wing_3d(
    const FullWingAssemblyConfig& cfg,
    std::unordered_map<std::string, std::vector<ScenePart3D>>& local_3d_cache);

// Calculate per-section and total full-wing weight breakdown
FullWingWeightResult calculate_full_wing_weights(const FullWingAssemblyConfig& cfg,
                                                 const WeightMaterialProps& mprops);

// Save / load full wing assembly configuration JSON (compatible with Python PySideFullWingWindow)
bool save_full_wing_config_json(const std::string& filepath, const FullWingAssemblyConfig& cfg,
                                std::string* err_out = nullptr);
bool load_full_wing_config_json(const std::string& filepath, FullWingAssemblyConfig& out_cfg,
                                std::string* err_out = nullptr);

// Export full wing Top View planform to DXF or SVG
bool export_full_wing_planform_dxf(const std::string& filepath, const FullWing2DViewPack& top);
bool export_full_wing_planform_svg(const std::string& filepath, const FullWing2DViewPack& top);

// Legacy helper: assemble multiple wing panels into a single global 3D scene
std::vector<ScenePart3D> build_full_wing_3d(const std::vector<WingPanelSpec>& panels,
                                            bool mirror_left = true);

}  // namespace winggen
