#pragma once

#include "winggen/geom2d.h"

#include <optional>
#include <string>
#include <utility>
#include <vector>

namespace winggen {

struct PlankZoneSpec {
    std::string name;
    bool active = false;
    std::string type = "solid";  // "solid" or "sheet"
    double start = 0.0;
    double end = 0.0;
    double thick = 0.0;
    bool linear = false;
};

struct StringerSpec {
    std::string name;
    bool active = false;
    bool plank_int = false;
    double pos = 0.0;
    double w = 5.0;
    double d = 4.0;
    double cap_t = 0.0;
    double cap_w = 0.0;
    bool is_local = false;
    double y_start = 0.0;
    double y_end = 0.0;
    bool has_y_start = false;
    bool has_y_end = false;
};

struct BoltSpec {
    double dx = 0.0;
    double dy = 0.0;
    double dia = -1.0;
};

struct XBraceZoneSpec {
    double start = 0.0;
    double end = 0.0;
    double offset = 0.0;
};

struct DiagSparSpec {
    int idx = 1;
    double y_main = 0.0;
    double y_rear = 0.0;
};

struct ConnectorSpec {
    int idx = 1;
    std::string type = "なし";  // "Y", "V(root-up)", "V(tip-up)"
    double y = 0.0;
};

struct JointSleeveSpec {
    bool active = false;
    std::string type = "Foam+Cap";
    double start = 0.0;
    double end = 0.0;
    double out_dia = 110.0;
    double t1 = 3.0;
    double t2 = 0.5;
};

struct Export3DFlags {
    bool ribs = true;
    bool carbon_ribs = true;
    bool main_spar = true;
    bool rear_spar = true;
    bool front_spar = false;
    bool plank = true;
    bool plank_sheet = true;
    bool te = true;
    bool te_balsa = true;
    bool spar_balsa = true;
    bool te_caps = true;
    bool rib_caps = true;
    bool stringers = true;
    bool connectors = true;
    bool diag_spars = true;
    bool xbrace_wires = true;
    bool joint_sleeves = true;
    bool film = true;

    std::string mat_ribs = "Styrofoam (Blue)";
    std::string mat_carbon_ribs = "Carbon (Gloss)";
    std::string mat_main_spar = "Carbon (Gloss)";
    std::string mat_rear_spar = "Carbon (Gloss)";
    std::string mat_front_spar = "Carbon (Gloss)";
    std::string mat_plank = "Styrofoam (Blue)";
    std::string mat_plank_sheet = "Ethylene Sheet (White)";
    std::string mat_te = "Styrofoam (Blue)";
    std::string mat_te_balsa = "Wood (Brown)";
    std::string mat_spar_balsa = "Wood (Brown)";
    std::string mat_te_caps = "Carbon (Gloss)";
    std::string mat_rib_caps = "Carbon (Gloss)";
    std::string mat_stringers = "Wood (Brown)";
    std::string mat_connectors = "Carbon (Gloss)";
    std::string mat_diag_spars = "Carbon (Gloss)";
    std::string mat_xbrace_wires = "Kevlar (Yellow)";
    std::string mat_js_foam = "Urethane Foam (Yellow)";
    std::string mat_js_cap = "Carbon (Gloss)";
    std::string mat_js_skin = "Carbon (Gloss)";
    std::string mat_film = "OPP Film (Clear)";
};

struct ProjectConfig {
    // Paths & Layout
    std::string wing_name;
    std::string file1_path;
    std::string file2_path;
    double wing_span = 0.0;
    double joint_length = 0.0;
    double joint_dihedral_deg = 0.0;  // 途中上反角 (根元 Y=0; 主桁は直線のまま、ジョイントスリーブのみ根側桁軸に合わせる)
    double rib_interval = 200.0;
    std::string wing_type = "Right";
    std::string center_rib_mode = "通常";
    double base_aoa = 0.0;

    // Root / Tip airfoils
    double chord_root = 1000.0;
    double chord_tip = 1000.0;
    double spar_pos_root = 30.0;
    double spar_pos_tip = 30.0;
    double washout_root = 0.0;
    double washout_tip = 0.0;
    double washout_exp = 1.0;

    // Leading edge interpolation
    bool le_interp_active = false;
    double le_interp_range = 10.0;
    int le_interp_divisions = 50;

    // Main spar
    double spar_hole_dia = 0.0;
    double spar_hole_dv = 0.0;
    std::optional<double> spar_hole_dia_root;
    std::optional<double> spar_hole_dia_tip;
    std::optional<double> spar_hole_dv_root;
    std::optional<double> spar_hole_dv_tip;

    // Front spars
    double front_spar_dia = -1.0;
    std::optional<double> front_spar_dx_root;
    std::optional<double> front_spar_dx_tip;
    std::optional<double> front_spar_dy_root;
    std::optional<double> front_spar_dy_tip;

    double front_spar2_dia = -1.0;
    std::optional<double> front_spar2_dx_root;
    std::optional<double> front_spar2_dx_tip;
    std::optional<double> front_spar2_dy_root;
    std::optional<double> front_spar2_dy_tip;

    // Rear spar
    double rear_spar_dia = -1.0;
    double rear_spar_inner_dia = -1.0;
    std::optional<double> rear_spar_dx_root;
    std::optional<double> rear_spar_dx_tip;
    std::optional<double> rear_spar_dy_root;
    std::optional<double> rear_spar_dy_tip;

    // Bolts
    BoltSpec root_bolt1, root_bolt2;
    BoltSpec tip_bolt1, tip_bolt2;

    // Plank & TE
    double plank_start = 0.0;
    double plank_end = 0.0;
    double plank_part_start = 0.0;
    double plank_part_end = 0.0;
    double plank_thick = 0.0;
    bool plank_stepped_act = false;
    std::vector<PlankZoneSpec> plank_zones;

    double te_cut = 0.0;
    double te_overlap = 10.0;
    double te_cap_thick = 0.0;
    bool te_cap_uf_act = false; double te_cap_uf_w = 0.0;
    bool te_cap_ur_act = false; double te_cap_ur_w = 0.0;
    bool te_cap_lf_act = false; double te_cap_lf_w = 0.0;
    bool te_cap_lr_act = false; double te_cap_lr_w = 0.0;

    bool te_balsa_act = false;
    double te_balsa_start = -90.0;
    double te_balsa_end = 90.0;
    double te_balsa_thick = 1.0;

    // Rib caps
    bool rc1_act = false; bool rc1_recess = true;
    double rc1_start = 0.0; double rc1_end = 0.0; double rc1_thick = 0.0;
    bool rc2_act = false; bool rc2_recess = true;
    double rc2_start = 0.0; double rc2_end = 0.0; double rc2_thick = 0.0;

    // Rib thickness & alignment
    double rib_thick = 7.0;
    double root_rib_thick = 10.0;
    double tip_rib_thick = 10.0;
    std::string rib_extrude_align = "中心に合わせる";

    // Truss & margins
    double base_truss_angle = 60.0;
    double beam_width = 15.0;
    double edge_beam_width = 25.0;
    double margin_outer = 15.0;
    double margin_outer_edge = 25.0;
    double margin_spar = 15.0;
    double margin_bolt = 20.0;
    double min_hole_dia = 3.0;
    int truss_front_n = 3;
    int truss_rear_n = 3;
    double truss_fillet = 5.0;
    bool safe_margin_var = true;
    std::vector<double> truss_scale_front;
    std::vector<double> truss_scale_rear;
    bool tabs_active = true;
    double truss_tab_width = 4.0;

    // X-brace & Diagonal spars & Rear cutoff
    double xbrace_dia = 0.0;
    double xbrace_wire_dia = 1.0;
    double xbrace_offset = 0.0;
    std::vector<XBraceZoneSpec> xb_zones;
    std::vector<DiagSparSpec> diag_spars;
    std::vector<ConnectorSpec> connectors;
    JointSleeveSpec joint_sleeves[2];
    bool rear_spar_cutoff_act = false;
    double rear_spar_cutoff_start = 500.0;
    double rear_spar_main_conn = 800.0;

    // Carbon ribs & Spar balsa
    bool cr_root_in_act = false;
    bool cr_root_out_act = false;
    bool cr_root_out_te = false;
    bool cr_tip_in_act = false;
    bool cr_tip_out_act = false;
    bool cr_tip_out_te = false;
    double cr_thick = 0.3;
    double cr_start = 0.0;
    double cr_end = 100.0;

    bool main_spar_balsa_act = false;
    double main_spar_balsa_od = 130.0;
    bool rear_spar_balsa_act = false;
    double rear_spar_balsa_od = 20.0;
    double spar_balsa_thick = 1.0;

    // Rib cap width for 3D extrusion
    double rc1_width = 5.0;
    double rc2_width = 5.0;

    // Export3D toggles & materials
    Export3DFlags export3d;

    // Stringers
    std::vector<StringerSpec> stringers;

    // Computed Y positions
    std::vector<double> y_positions;
};

bool is_center_wing(const std::string& wing_type);
ProjectConfig load_project_json(const std::string& filepath);
Poly2D load_dat_airfoil(const std::string& filepath);

std::vector<double> compute_rib_y_positions(double span, double interval,
                                            const std::string& wing_type = "Right",
                                            const std::string& center_rib_mode = "通常");

double get_rib_thickness_at_index(const ProjectConfig& cfg, int rib_index);
std::pair<double, double> get_rib_extrude_range(double y_local, int rib_index, int total_ribs,
                                                double thickness, const std::string& align_mode,
                                                const std::string& wing_type);
std::pair<double, double> get_main_spar_dia_at_y(const ProjectConfig& cfg, double y_local);
std::vector<StringerSpec> filter_stringers_for_y(const std::vector<StringerSpec>& all_st,
                                                 double y_local, const std::string& wing_type);
struct EffectiveConnector {
    int idx = 0;
    double y = 0.0;
    std::string type;
    bool is_neg_side = false;
};

std::vector<XBraceZoneSpec> get_effective_xb_zones(const ProjectConfig& cfg);
std::vector<DiagSparSpec> get_effective_diag_spars(const ProjectConfig& cfg);
std::vector<EffectiveConnector> get_effective_connectors(const ProjectConfig& cfg);

struct JointDihedralCheckResult {
    bool has_protrusion = false;
    double max_excess_mm = 0.0;
    double required_od_mm = 0.0;
    bool sleeve_protrudes[2] = {false, false};
    double sleeve_excess_mm[2] = {0.0, 0.0};
    double sleeve_req_od_mm[2] = {0.0, 0.0};
    std::vector<std::string> warnings;
};

JointDihedralCheckResult check_joint_dihedral_protrusion(const ProjectConfig& cfg);

struct SolverPathsConfig {
    std::string ccx_path;    // Custom CalculiX (ccx) path (empty = auto-detect)
    std::string xfoil_path;  // Custom XFOIL path (empty = auto-detect)
};

SolverPathsConfig& global_solver_paths();
bool load_solver_paths_json(const std::string& filepath = "solver_paths.json");
bool save_solver_paths_json(const std::string& filepath = "solver_paths.json");
std::string resolve_ccx_executable();
std::string resolve_xfoil_executable();

}  // namespace winggen
