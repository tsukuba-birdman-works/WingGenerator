#include "winggen/project.h"

#include <json.hpp>

#include <algorithm>
#include <cmath>
#include <fstream>
#include <sstream>
#include <stdexcept>
#include <unordered_map>

namespace winggen {

namespace {
using json = nlohmann::json;

void flatten_json(const json& j, std::unordered_map<std::string, json>& out) {
    if (!j.is_object()) return;
    for (auto it = j.begin(); it != j.end(); ++it) {
        if (it.value().is_object()) {
            flatten_json(it.value(), out);
        } else {
            out[it.key()] = it.value();
        }
    }
}

std::string get_str(const std::unordered_map<std::string, json>& m,
                    const std::string& k, const std::string& def = "") {
    auto it = m.find(k);
    if (it == m.end() || it->second.is_null()) return def;
    if (it->second.is_string()) return it->second.get<std::string>();
    if (it->second.is_number()) return it->second.dump();
    if (it->second.is_boolean()) return it->second.get<bool>() ? "true" : "false";
    return def;
}

bool get_bool(const std::unordered_map<std::string, json>& m,
              const std::string& k, bool def = false) {
    auto it = m.find(k);
    if (it == m.end() || it->second.is_null()) return def;
    if (it->second.is_boolean()) return it->second.get<bool>();
    if (it->second.is_number()) return it->second.get<double>() != 0.0;
    if (it->second.is_string()) {
        std::string s = it->second.get<std::string>();
        if (s == "true" || s == "True" || s == "1") return true;
        if (s == "false" || s == "False" || s == "0" || s.empty()) return false;
    }
    return def;
}

std::optional<double> get_opt_double(const std::unordered_map<std::string, json>& m,
                                     const std::string& k) {
    auto it = m.find(k);
    if (it == m.end() || it->second.is_null()) return std::nullopt;
    if (it->second.is_number()) return it->second.get<double>();
    if (it->second.is_string()) {
        std::string s = it->second.get<std::string>();
        // Trim whitespace
        size_t a = s.find_first_not_of(" \t\r\n");
        if (a == std::string::npos) return std::nullopt;
        size_t b = s.find_last_not_of(" \t\r\n");
        s = s.substr(a, b - a + 1);
        if (s.empty()) return std::nullopt;
        try {
            return std::stod(s);
        } catch (...) {
            return std::nullopt;
        }
    }
    return std::nullopt;
}

double get_double(const std::unordered_map<std::string, json>& m,
                  const std::string& k, double def = 0.0) {
    auto v = get_opt_double(m, k);
    return v.has_value() ? *v : def;
}

int get_int(const std::unordered_map<std::string, json>& m,
            const std::string& k, int def = 0) {
    auto v = get_opt_double(m, k);
    return v.has_value() ? static_cast<int>(std::llround(*v)) : def;
}

std::vector<double> parse_csv_doubles(const std::string& s) {
    std::vector<double> out;
    std::stringstream ss(s);
    std::string tok;
    while (std::getline(ss, tok, ',')) {
        size_t a = tok.find_first_not_of(" \t\r\n");
        if (a == std::string::npos) continue;
        size_t b = tok.find_last_not_of(" \t\r\n");
        try {
            out.push_back(std::stod(tok.substr(a, b - a + 1)));
        } catch (...) {}
    }
    return out;
}
}  // namespace

bool is_center_wing(const std::string& wing_type) {
    return wing_type == "Center" || wing_type == "中央" ||
           wing_type == "center" || wing_type == "Center (中央)";
}

ProjectConfig load_project_json(const std::string& filepath) {
    std::ifstream ifs(filepath);
    if (!ifs) {
        throw std::runtime_error("Cannot open project JSON: " + filepath);
    }
    json root;
    ifs >> root;

    std::unordered_map<std::string, json> m;
    flatten_json(root, m);

    ProjectConfig c;
    c.wing_name = get_str(m, "wing_name", "wing");
    c.file1_path = get_str(m, "file1_path", "");
    c.file2_path = get_str(m, "file2_path", "");
    c.wing_span = get_double(m, "wing_span", 0.0);
    c.joint_length = get_double(m, "joint_length", 0.0);
    c.joint_dihedral_deg = get_double(m, "joint_dihedral_deg", 0.0);
    c.rib_interval = get_double(m, "rib_interval", 200.0);
    c.wing_type = get_str(m, "wing_type", "Right");
    c.center_rib_mode = get_str(m, "center_rib_mode", "通常");
    c.base_aoa = get_double(m, "base_aoa", 0.0);

    c.chord_root = get_double(m, "chord_root", 1000.0);
    c.chord_tip = get_double(m, "chord_tip", 1000.0);
    c.spar_pos_root = get_double(m, "spar_pos_root", 30.0);
    c.spar_pos_tip = get_double(m, "spar_pos_tip", 30.0);
    c.washout_root = get_double(m, "washout_root", 0.0);
    c.washout_tip = get_double(m, "washout_tip", 0.0);
    c.washout_exp = get_double(m, "washout_exp", 1.0);

    c.le_interp_active = get_bool(m, "le_interp_active", false);
    c.le_interp_range = get_double(m, "le_interp_range", 10.0);
    c.le_interp_divisions = get_int(m, "le_interp_divisions", 50);

    c.spar_hole_dia = get_double(m, "spar_hole_dia", 0.0);
    c.spar_hole_dv = get_double(m, "spar_hole_dv", 0.0);
    c.spar_hole_dia_root = get_opt_double(m, "spar_hole_dia_root");
    c.spar_hole_dia_tip = get_opt_double(m, "spar_hole_dia_tip");
    c.spar_hole_dv_root = get_opt_double(m, "spar_hole_dv_root");
    c.spar_hole_dv_tip = get_opt_double(m, "spar_hole_dv_tip");

    c.front_spar_dia = get_double(m, "front_spar_dia", -1.0);
    c.front_spar_dx_root = get_opt_double(m, "front_spar_dx_root");
    if (!c.front_spar_dx_root) c.front_spar_dx_root = get_opt_double(m, "front_spar_dx");
    c.front_spar_dx_tip = get_opt_double(m, "front_spar_dx_tip");
    if (!c.front_spar_dx_tip) c.front_spar_dx_tip = get_opt_double(m, "front_spar_dx");
    c.front_spar_dy_root = get_opt_double(m, "front_spar_dy_root");
    if (!c.front_spar_dy_root) c.front_spar_dy_root = get_opt_double(m, "front_spar_dy");
    c.front_spar_dy_tip = get_opt_double(m, "front_spar_dy_tip");
    if (!c.front_spar_dy_tip) c.front_spar_dy_tip = get_opt_double(m, "front_spar_dy");

    c.front_spar2_dia = get_double(m, "front_spar2_dia", -1.0);
    c.front_spar2_dx_root = get_opt_double(m, "front_spar2_dx_root");
    if (!c.front_spar2_dx_root) c.front_spar2_dx_root = get_opt_double(m, "front_spar2_dx");
    c.front_spar2_dx_tip = get_opt_double(m, "front_spar2_dx_tip");
    if (!c.front_spar2_dx_tip) c.front_spar2_dx_tip = get_opt_double(m, "front_spar2_dx");
    c.front_spar2_dy_root = get_opt_double(m, "front_spar2_dy_root");
    if (!c.front_spar2_dy_root) c.front_spar2_dy_root = get_opt_double(m, "front_spar2_dy");
    c.front_spar2_dy_tip = get_opt_double(m, "front_spar2_dy_tip");
    if (!c.front_spar2_dy_tip) c.front_spar2_dy_tip = get_opt_double(m, "front_spar2_dy");

    c.rear_spar_dia = get_double(m, "rear_spar_dia", -1.0);
    c.rear_spar_inner_dia = get_double(m, "rear_spar_inner_dia", -1.0);
    c.rear_spar_dx_root = get_opt_double(m, "rear_spar_dx_root");
    if (!c.rear_spar_dx_root) c.rear_spar_dx_root = get_opt_double(m, "rear_spar_dx");
    c.rear_spar_dx_tip = get_opt_double(m, "rear_spar_dx_tip");
    if (!c.rear_spar_dx_tip) c.rear_spar_dx_tip = get_opt_double(m, "rear_spar_dx");
    c.rear_spar_dy_root = get_opt_double(m, "rear_spar_dy_root");
    if (!c.rear_spar_dy_root) c.rear_spar_dy_root = get_opt_double(m, "rear_spar_dy");
    c.rear_spar_dy_tip = get_opt_double(m, "rear_spar_dy_tip");
    if (!c.rear_spar_dy_tip) c.rear_spar_dy_tip = get_opt_double(m, "rear_spar_dy");

    auto parse_bolt = [&](const std::string& pfx) -> BoltSpec {
        BoltSpec b;
        auto dx = get_opt_double(m, pfx + "_dx");
        auto dy = get_opt_double(m, pfx + "_dy");
        auto dia = get_opt_double(m, pfx + "_dia");
        if (dx && dy && dia && *dia > 0.0) {
            b.dx = *dx;
            b.dy = *dy;
            b.dia = *dia;
        }
        return b;
    };
    c.root_bolt1 = parse_bolt("root_bolt1");
    c.root_bolt2 = parse_bolt("root_bolt2");
    c.tip_bolt1 = parse_bolt("tip_bolt1");
    c.tip_bolt2 = parse_bolt("tip_bolt2");

    c.plank_start = get_double(m, "plank_start", 0.0);
    c.plank_end = get_double(m, "plank_end", 0.0);
    c.plank_part_start = get_double(m, "plank_part_start", c.plank_start);
    c.plank_part_end = get_double(m, "plank_part_end", c.plank_end);
    c.plank_thick = get_double(m, "plank_thick", 0.0);
    c.plank_stepped_act = get_bool(m, "plank_stepped_act", false);

    for (char zc : std::string("ABCDE")) {
        std::string zp = std::string("plank_zone_") + zc;
        PlankZoneSpec z;
        z.name = std::string(1, zc);
        z.active = get_bool(m, zp + "_act", false);
        std::string tstr = get_str(m, zp + "_type", "立体切り出し");
        z.type = (tstr.find("シート") != std::string::npos || tstr == "sheet" || tstr == "Sheet")
                     ? "sheet" : "solid";
        z.start = get_double(m, zp + "_start", 0.0);
        z.end = get_double(m, zp + "_end", 0.0);
        z.thick = get_double(m, zp + "_thick", 0.0);
        z.linear = get_bool(m, zp + "_linear", false);
        if (z.active) c.plank_zones.push_back(z);
    }

    c.te_cut = get_double(m, "te_cut", 0.0);
    c.te_overlap = get_double(m, "te_overlap", 10.0);
    c.te_cap_thick = get_double(m, "te_cap_thick", 0.0);
    c.te_cap_uf_act = get_bool(m, "te_cap_uf_act", false);
    c.te_cap_uf_w = get_double(m, "te_cap_uf_w", 0.0);
    c.te_cap_ur_act = get_bool(m, "te_cap_ur_act", false);
    c.te_cap_ur_w = get_double(m, "te_cap_ur_w", 0.0);
    c.te_cap_lf_act = get_bool(m, "te_cap_lf_act", false);
    c.te_cap_lf_w = get_double(m, "te_cap_lf_w", 0.0);
    c.te_cap_lr_act = get_bool(m, "te_cap_lr_act", false);
    c.te_cap_lr_w = get_double(m, "te_cap_lr_w", 0.0);

    c.te_balsa_act = get_bool(m, "te_balsa_act", false);
    c.te_balsa_start = get_double(m, "te_balsa_start", -90.0);
    c.te_balsa_end = get_double(m, "te_balsa_end", 90.0);
    c.te_balsa_thick = get_double(m, "te_balsa_thick", 1.0);

    c.rc1_act = get_bool(m, "rc1_act", false);
    c.rc1_recess = get_bool(m, "rc1_recess", true);
    c.rc1_start = get_double(m, "rc1_start", 0.0);
    c.rc1_end = get_double(m, "rc1_end", 0.0);
    c.rc1_thick = get_double(m, "rc1_thick", 0.0);

    c.rc2_act = get_bool(m, "rc2_act", false);
    c.rc2_recess = get_bool(m, "rc2_recess", true);
    c.rc2_start = get_double(m, "rc2_start", 0.0);
    c.rc2_end = get_double(m, "rc2_end", 0.0);
    c.rc2_thick = get_double(m, "rc2_thick", 0.0);

    c.rib_thick = get_double(m, "rib_thick", 7.0);
    c.root_rib_thick = get_double(m, "root_rib_thick", 10.0);
    c.tip_rib_thick = get_double(m, "tip_rib_thick", 10.0);
    c.rib_extrude_align = get_str(m, "rib_extrude_align", "中心に合わせる");

    c.base_truss_angle = get_double(m, "base_truss_angle", 60.0);
    c.beam_width = get_double(m, "beam_width", 15.0);
    c.edge_beam_width = get_double(m, "edge_beam_width", 25.0);
    c.margin_outer = get_double(m, "margin_outer", 15.0);
    c.margin_outer_edge = get_double(m, "margin_outer_edge", 25.0);
    c.margin_spar = get_double(m, "margin_spar", 15.0);
    c.margin_bolt = get_double(m, "margin_bolt", 20.0);
    c.min_hole_dia = get_double(m, "min_hole_dia", 3.0);
    c.truss_front_n = get_int(m, "truss_front_n", 3);
    c.truss_rear_n = get_int(m, "truss_rear_n", 3);
    c.truss_fillet = get_double(m, "truss_fillet", 5.0);
    c.safe_margin_var = get_bool(m, "safe_margin_var", true);
    c.truss_scale_front = parse_csv_doubles(get_str(m, "truss_scale_front", ""));
    c.truss_scale_rear = parse_csv_doubles(get_str(m, "truss_scale_rear", ""));
    c.tabs_active = get_bool(m, "tabs_active", true);
    c.truss_tab_width = get_double(m, "truss_tab_width", 4.0);

    // X-brace & Diagonal spars & Rear cutoff
    c.rear_spar_cutoff_act = get_bool(m, "rear_spar_cutoff_act", false);
    c.rear_spar_cutoff_start = get_double(m, "rear_spar_cutoff_start", 500.0);
    c.rear_spar_main_conn = get_double(m, "rear_spar_main_conn", 800.0);

    c.xbrace_dia = get_double(m, "xbrace_dia", 0.0);
    c.xbrace_wire_dia = get_double(m, "xbrace_wire_dia", 1.0);
    c.xbrace_offset = get_double(m, "xbrace_offset", 0.0);
    for (char zc : std::string("abc")) {
        auto ys = get_opt_double(m, std::string("xb_start_") + zc);
        auto ye = get_opt_double(m, std::string("xb_end_") + zc);
        if (ys && ye) {
            c.xb_zones.push_back({*ys, *ye, c.xbrace_offset});
        }
    }
    for (int idx : {1, 2}) {
        std::string pfx = "diag" + std::to_string(idx);
        if (get_bool(m, pfx + "_active", false)) {
            double ym = get_double(m, pfx + "_y_main", 0.0);
            double yr = get_double(m, pfx + "_y_rear", 0.0);
            if (std::abs(yr - ym) > 1e-6) {
                c.diag_spars.push_back({idx, ym, yr});
            }
        }
    }
    for (int idx = 1; idx <= 4; ++idx) {
        std::string pfx = "conn" + std::to_string(idx);
        std::string ctype = get_str(m, pfx + "_type", "なし");
        auto cy = get_opt_double(m, pfx + "_y");
        if (cy && ctype != "なし" && ctype != "None" && !ctype.empty()) {
            c.connectors.push_back({idx, ctype, *cy});
        }
    }
    for (int idx = 0; idx < 2; ++idx) {
        std::string pfx = "js" + std::to_string(idx + 1);
        auto& js = c.joint_sleeves[idx];
        js.active = get_bool(m, pfx + "_act", false);
        js.type = get_str(m, pfx + "_type", "Foam+Cap");
        js.start = get_double(m, pfx + "_start", 0.0);
        js.end = get_double(m, pfx + "_end", 0.0);
        js.out_dia = get_double(m, pfx + "_out_dia", 110.0);
        js.t1 = get_double(m, pfx + "_t1", 3.0);
        js.t2 = get_double(m, pfx + "_t2", 0.5);
    }

    // Carbon ribs & Spar balsa & Rib cap widths
    c.cr_root_in_act = get_bool(m, "cr_root_in_act", false);
    c.cr_root_out_act = get_bool(m, "cr_root_out_act", false);
    c.cr_root_out_te = get_bool(m, "cr_root_out_te", false);
    c.cr_tip_in_act = get_bool(m, "cr_tip_in_act", false);
    c.cr_tip_out_act = get_bool(m, "cr_tip_out_act", false);
    c.cr_tip_out_te = get_bool(m, "cr_tip_out_te", false);
    c.cr_thick = get_double(m, "cr_thick", 0.3);
    c.cr_start = get_double(m, "cr_start", 0.0);
    c.cr_end = get_double(m, "cr_end", 100.0);

    c.main_spar_balsa_act = get_bool(m, "main_spar_balsa_act", false);
    c.main_spar_balsa_od = get_double(m, "main_spar_balsa_od", 130.0);
    c.rear_spar_balsa_act = get_bool(m, "rear_spar_balsa_act", false);
    c.rear_spar_balsa_od = get_double(m, "rear_spar_balsa_od", 20.0);
    c.spar_balsa_thick = get_double(m, "spar_balsa_thick", 1.0);
    c.rc1_width = get_double(m, "rc1_width", 5.0);
    c.rc2_width = get_double(m, "rc2_width", 5.0);

    // Export3D flags & materials
    auto& e3 = c.export3d;
    e3.ribs = get_bool(m, "export_ribs", true);
    e3.carbon_ribs = get_bool(m, "export_carbon_ribs", true);
    e3.main_spar = get_bool(m, "export_main_spar", true);
    e3.rear_spar = get_bool(m, "export_rear_spar", true);
    e3.front_spar = get_bool(m, "export_front_spar", false);
    e3.plank = get_bool(m, "export_plank", true);
    e3.plank_sheet = get_bool(m, "export_plank_sheet", true);
    e3.te = get_bool(m, "export_te", true);
    e3.te_balsa = get_bool(m, "export_te_balsa", true);
    e3.spar_balsa = get_bool(m, "export_spar_balsa", true);
    e3.te_caps = get_bool(m, "export_te_caps", true);
    e3.rib_caps = get_bool(m, "export_rib_caps", true);
    e3.stringers = get_bool(m, "export_stringers", true);
    e3.connectors = get_bool(m, "export_connectors", true);
    e3.diag_spars = get_bool(m, "export_diag_spars", true);
    e3.xbrace_wires = get_bool(m, "export_xbrace_wires", true);
    e3.joint_sleeves = get_bool(m, "export_joint_sleeves", true);
    e3.film = get_bool(m, "export_film", true);

    e3.mat_ribs = get_str(m, "mat_ribs", e3.mat_ribs);
    e3.mat_carbon_ribs = get_str(m, "mat_carbon_ribs", e3.mat_carbon_ribs);
    e3.mat_main_spar = get_str(m, "mat_main_spar", e3.mat_main_spar);
    e3.mat_rear_spar = get_str(m, "mat_rear_spar", e3.mat_rear_spar);
    e3.mat_front_spar = get_str(m, "mat_front_spar", e3.mat_front_spar);
    e3.mat_plank = get_str(m, "mat_plank", e3.mat_plank);
    e3.mat_plank_sheet = get_str(m, "mat_plank_sheet", e3.mat_plank_sheet);
    e3.mat_te = get_str(m, "mat_te", e3.mat_te);
    e3.mat_te_balsa = get_str(m, "mat_te_balsa", e3.mat_te_balsa);
    e3.mat_spar_balsa = get_str(m, "mat_spar_balsa", e3.mat_spar_balsa);
    e3.mat_te_caps = get_str(m, "mat_te_caps", e3.mat_te_caps);
    e3.mat_rib_caps = get_str(m, "mat_rib_caps", e3.mat_rib_caps);
    e3.mat_stringers = get_str(m, "mat_stringers", e3.mat_stringers);
    e3.mat_connectors = get_str(m, "mat_connectors", e3.mat_connectors);
    e3.mat_diag_spars = get_str(m, "mat_diag_spars", e3.mat_diag_spars);
    e3.mat_xbrace_wires = get_str(m, "mat_xbrace_wires", e3.mat_xbrace_wires);
    e3.mat_js_foam = get_str(m, "mat_js_foam", e3.mat_js_foam);
    if (e3.mat_js_foam.empty() || e3.mat_js_foam == "Styrofoam (Blue)") {
        e3.mat_js_foam = "Urethane Foam (Yellow)";
    }
    e3.mat_js_cap = get_str(m, "mat_js_cap", e3.mat_js_cap);
    e3.mat_js_skin = get_str(m, "mat_js_skin", e3.mat_js_skin);
    e3.mat_film = get_str(m, "mat_film", e3.mat_film);

    // Full-span stringers A..E
    for (char sc : std::string("ABCDE")) {
        std::string pfx = std::string("str_") + sc;
        if (!get_bool(m, pfx + "_active", false)) continue;
        auto pos = get_opt_double(m, pfx + "_pos");
        if (!pos) continue;
        StringerSpec st;
        st.name = std::string(1, sc);
        st.active = true;
        st.plank_int = get_bool(m, pfx + "_plank_int", false);
        st.pos = *pos;
        st.w = get_double(m, pfx + "_w", 5.0);
        st.d = get_double(m, pfx + "_d", 4.0);
        st.cap_t = get_double(m, pfx + "_cap_t", 0.0);
        st.cap_w = get_double(m, pfx + "_cap_w", 0.0);
        st.is_local = false;
        c.stringers.push_back(st);
    }
    // Local stringers 1..6
    for (int i = 1; i <= 6; ++i) {
        std::string pfx = "lstr_" + std::to_string(i);
        if (!get_bool(m, pfx + "_active", false)) continue;
        auto pos = get_opt_double(m, pfx + "_pos");
        if (!pos) continue;
        StringerSpec st;
        st.name = "L" + std::to_string(i);
        st.active = true;
        st.plank_int = get_bool(m, pfx + "_plank_int", false);
        st.pos = *pos;
        st.w = get_double(m, pfx + "_w", 5.0);
        st.d = get_double(m, pfx + "_d", 4.0);
        st.cap_t = get_double(m, pfx + "_cap_t", 0.0);
        st.cap_w = get_double(m, pfx + "_cap_w", 0.0);
        st.is_local = true;
        auto ys = get_opt_double(m, pfx + "_y_start");
        auto ye = get_opt_double(m, pfx + "_y_end");
        if (ys) { st.has_y_start = true; st.y_start = *ys; }
        if (ye) { st.has_y_end = true; st.y_end = *ye; }
        c.stringers.push_back(st);
    }

    c.y_positions = compute_rib_y_positions(c.wing_span, c.rib_interval, c.wing_type, c.center_rib_mode);
    return c;
}

Poly2D load_dat_airfoil(const std::string& filepath) {
    std::ifstream ifs(filepath);
    if (!ifs) {
        throw std::runtime_error("Cannot open airfoil .dat file: " + filepath);
    }
    Poly2D pts;
    std::string line;
    bool first = true;
    while (std::getline(ifs, line)) {
        if (first && line.size() >= 3 &&
            static_cast<unsigned char>(line[0]) == 0xEF &&
            static_cast<unsigned char>(line[1]) == 0xBB &&
            static_cast<unsigned char>(line[2]) == 0xBF) {
            line = line.substr(3);
        }
        first = false;
        std::istringstream iss(line);
        double x, y;
        if (iss >> x >> y) {
            pts.push_back({x, y});
        }
    }
    return pts;
}

std::vector<double> compute_rib_y_positions(double span, double interval,
                                            const std::string& wing_type,
                                            const std::string& center_rib_mode) {
    std::vector<double> out;
    if (span <= 0.0 || interval <= 0.0) return out;
    if (is_center_wing(wing_type)) {
        double half_span = span / 2.0;
        bool no_center = (center_rib_mode == "なし" || center_rib_mode == "None" ||
                          center_rib_mode == "none" || center_rib_mode == "off" ||
                          center_rib_mode == "False" || center_rib_mode == "false");
        std::vector<double> y_half;
        if (no_center) {
            double first_y = interval / 2.0;
            if (first_y >= half_span - 1e-3) {
                y_half.push_back(half_span);
            } else {
                y_half.push_back(std::round(first_y * 1e4) / 1e4);
                double curr = first_y;
                while (curr + interval < half_span - 1e-3) {
                    curr += interval;
                    y_half.push_back(std::round(curr * 1e4) / 1e4);
                }
                if (std::abs(y_half.back() - half_span) > 1e-3) {
                    if ((half_span - y_half.back()) < 1.0 && y_half.size() > 1) {
                        y_half.back() = half_span;
                    } else {
                        y_half.push_back(half_span);
                    }
                }
            }
            for (auto it = y_half.rbegin(); it != y_half.rend(); ++it) out.push_back(-(*it));
            for (double y : y_half) out.push_back(y);
            return out;
        } else {
            double rem = std::fmod(half_span, interval);
            if (rem < 1e-3 || std::abs(interval - rem) < 1e-3) {
                for (double y = 0.0; y <= half_span + 1e-3; y += interval) y_half.push_back(y);
            } else {
                y_half.push_back(0.0);
                double curr = 0.0;
                while (curr + interval < half_span - 1e-3) {
                    curr += interval;
                    y_half.push_back(std::round(curr * 1e4) / 1e4);
                }
                if (std::abs(y_half.back() - half_span) > 1e-3) {
                    if ((half_span - y_half.back()) < 1.0 && y_half.size() > 1) {
                        y_half.back() = half_span;
                    } else {
                        y_half.push_back(half_span);
                    }
                }
            }
            for (auto it = y_half.rbegin(); it != y_half.rend(); ++it) {
                if (*it > 0.0) out.push_back(-(*it));
            }
            out.push_back(0.0);
            for (double y : y_half) {
                if (y > 0.0) out.push_back(y);
            }
            return out;
        }
    } else {
        double rem = std::fmod(span, interval);
        if (rem < 1e-3 || std::abs(interval - rem) < 1e-3) {
            for (double y = 0.0; y <= span + 1e-3; y += interval) out.push_back(y);
        } else {
            double edge = (rem + interval) / 2.0;
            out.push_back(0.0);
            if (span > edge) {
                out.push_back(edge);
                double curr = edge;
                while (curr + interval < span - edge + 1e-3) {
                    curr += interval;
                    out.push_back(curr);
                }
            }
            if (std::abs(out.back() - span) > 1e-3) {
                out.push_back(span);
            }
        }
        return out;
    }
}

double get_rib_thickness_at_index(const ProjectConfig& cfg, int rib_index) {
    int total = static_cast<int>(cfg.y_positions.size());
    if (total <= 0) return cfg.rib_thick;
    if (is_center_wing(cfg.wing_type)) {
        bool is_tip = (rib_index == 0) || (rib_index == total - 1);
        bool is_root = std::abs(cfg.y_positions[static_cast<size_t>(rib_index)]) < 1e-3;
        if (is_tip) return cfg.tip_rib_thick;
        if (is_root) return cfg.root_rib_thick;
        return cfg.rib_thick;
    } else {
        if (rib_index == 0) return cfg.root_rib_thick;
        if (rib_index == total - 1) return cfg.tip_rib_thick;
        return cfg.rib_thick;
    }
}

std::pair<double, double> get_rib_extrude_range(double y_local, int rib_index, int total_ribs,
                                                double thickness, const std::string& align_mode,
                                                const std::string& wing_type) {
    if (align_mode == "根に合わせる") {
        if (is_center_wing(wing_type)) {
            if (std::abs(y_local) < 1e-3) return {y_local - thickness / 2.0, y_local + thickness / 2.0};
            if (y_local > 0.0) return {y_local, y_local + thickness};
            return {y_local - thickness, y_local};
        } else {
            if (rib_index == total_ribs - 1) return {y_local - thickness, y_local};
            return {y_local, y_local + thickness};
        }
    } else if (align_mode == "端に合わせる") {
        if (is_center_wing(wing_type)) {
            if (std::abs(y_local) < 1e-3) return {y_local - thickness / 2.0, y_local + thickness / 2.0};
            if (y_local > 0.0) return {y_local - thickness, y_local};
            return {y_local, y_local + thickness};
        } else {
            if (rib_index == 0) return {y_local, y_local + thickness};
            return {y_local - thickness, y_local};
        }
    }
    return {y_local - thickness / 2.0, y_local + thickness / 2.0};
}

std::pair<double, double> get_main_spar_dia_at_y(const ProjectConfig& cfg, double y_local) {
    double t = 0.0;
    if (is_center_wing(cfg.wing_type)) {
        double half_span = cfg.wing_span > 0.0 ? cfg.wing_span / 2.0 : 1.0;
        t = std::clamp(std::abs(y_local) / half_span, 0.0, 1.0);
    } else if (cfg.wing_span > 0.0) {
        t = std::clamp(y_local / cfg.wing_span, 0.0, 1.0);
    }
    double d_root = cfg.spar_hole_dia_root.value_or(cfg.spar_hole_dia);
    double d_tip = cfg.spar_hole_dia_tip.value_or(d_root);
    double dv_root = cfg.spar_hole_dv_root.value_or(cfg.spar_hole_dv);
    double dv_tip = cfg.spar_hole_dv_tip.value_or(dv_root);
    return {d_root * (1.0 - t) + d_tip * t, dv_root * (1.0 - t) + dv_tip * t};
}

std::vector<StringerSpec> filter_stringers_for_y(const std::vector<StringerSpec>& all_st,
                                                 double y_local, const std::string& wing_type) {
    std::vector<StringerSpec> out;
    bool center = is_center_wing(wing_type);
    double y_eval = center ? std::abs(y_local) : y_local;
    constexpr double tol = 1e-3;
    for (const auto& st : all_st) {
        if (!st.active) continue;
        if (!st.is_local) {
            out.push_back(st);
            continue;
        }
        if (st.has_y_start && st.has_y_end) {
            double lo = std::min(st.y_start, st.y_end);
            double hi = std::max(st.y_start, st.y_end);
            if (lo - tol <= y_eval && y_eval <= hi + tol) out.push_back(st);
        } else if (st.has_y_start) {
            if (y_eval >= st.y_start - tol) out.push_back(st);
        } else if (st.has_y_end) {
            if (y_eval <= st.y_end + tol) out.push_back(st);
        } else {
            out.push_back(st);
        }
    }
    return out;
}

std::vector<XBraceZoneSpec> get_effective_xb_zones(const ProjectConfig& cfg) {
    bool center = is_center_wing(cfg.wing_type);
    std::vector<XBraceZoneSpec> parsed;
    for (const auto& z : cfg.xb_zones) {
        if (cfg.rear_spar_cutoff_act && cfg.rear_spar_cutoff_start < cfg.rear_spar_main_conn &&
            (std::abs(z.start) > cfg.rear_spar_main_conn + 1e-6 ||
             std::abs(z.end) > cfg.rear_spar_main_conn + 1e-6)) {
            continue;
        }
        parsed.push_back(z);
    }
    std::vector<XBraceZoneSpec> out;
    for (const auto& z : parsed) {
        out.push_back(z);
        if (center && z.start >= -1e-6 && z.end >= -1e-6 && std::max(z.start, z.end) > 1e-6) {
            bool has_mirror = false;
            for (const auto& oz : parsed) {
                if (std::abs(oz.start + z.end) < 1e-4 && std::abs(oz.end + z.start) < 1e-4) {
                    has_mirror = true;
                    break;
                }
            }
            if (!has_mirror) out.push_back({-z.end, -z.start, z.offset});
        }
    }
    return out;
}

std::vector<DiagSparSpec> get_effective_diag_spars(const ProjectConfig& cfg) {
    bool center = is_center_wing(cfg.wing_type);
    std::vector<DiagSparSpec> parsed;
    for (const auto& d : cfg.diag_spars) {
        if (std::abs(d.y_rear - d.y_main) <= 1e-6) continue;
        if (cfg.rear_spar_cutoff_act && cfg.rear_spar_cutoff_start < cfg.rear_spar_main_conn &&
            std::abs(d.y_rear) > cfg.rear_spar_main_conn + 1e-6) {
            continue;
        }
        parsed.push_back(d);
    }
    std::vector<DiagSparSpec> out;
    for (const auto& d : parsed) {
        out.push_back(d);
        if (center && d.y_main >= -1e-6 && d.y_rear >= -1e-6 && std::max(d.y_main, d.y_rear) > 1e-6) {
            bool has_mirror = false;
            for (const auto& od : parsed) {
                if (std::abs(od.y_main + d.y_main) < 1e-4 && std::abs(od.y_rear + d.y_rear) < 1e-4) {
                    has_mirror = true;
                    break;
                }
            }
            if (!has_mirror) out.push_back({d.idx, -d.y_main, -d.y_rear});
        }
    }
    return out;
}

std::vector<EffectiveConnector> get_effective_connectors(const ProjectConfig& cfg) {
    bool center = is_center_wing(cfg.wing_type);
    double span_limit = center ? (cfg.wing_span * 0.5) : cfg.wing_span;
    bool cutoff_ok = cfg.rear_spar_cutoff_act && (cfg.rear_spar_cutoff_start < cfg.rear_spar_main_conn);

    struct RawConn { int idx; double y; std::string type; };
    std::vector<RawConn> parsed;
    for (const auto& cn : cfg.connectors) {
        if (!center && cn.y <= 0.0) continue;
        if (span_limit > 0.0 && std::abs(cn.y) > span_limit + 1e-6) continue;
        if (cutoff_ok && std::abs(cn.y) > cfg.rear_spar_main_conn + 1e-6) continue;
        std::string ct = cn.type.empty() ? "V(root-up)" : cn.type;
        parsed.push_back({cn.idx, cn.y, ct});
    }

    std::vector<EffectiveConnector> out;
    for (const auto& p : parsed) {
        out.push_back({p.idx, p.y, p.type, p.y < 0.0});
        if (center && p.y > 1e-6) {
            bool dup = false;
            for (const auto& q : parsed) {
                if (std::abs(q.y + p.y) < 1e-4) { dup = true; break; }
            }
            if (!dup) {
                out.push_back({p.idx, -p.y, p.type, true});
            }
        }
    }
    return out;
}

JointDihedralCheckResult check_joint_dihedral_protrusion(const ProjectConfig& cfg) {
    JointDihedralCheckResult res;
    if (is_center_wing(cfg.wing_type)) return res;

    double y_root = cfg.y_positions.empty() ? 0.0 : cfg.y_positions.front();
    auto [d0, dv0] = get_main_spar_dia_at_y(cfg, y_root);
    double rh0 = d0 * 0.5;
    double rv0 = (dv0 > 0.0) ? (dv0 * 0.5) : rh0;
    if (rh0 <= 1e-6 || rv0 <= 1e-6) return res;

    constexpr double kPi = 3.14159265358979323846;
    double th = cfg.joint_dihedral_deg * (kPi / 180.0);
    double ct = std::cos(th);
    double st = std::sin(th);

    // Exact max radial distance of straight MainSpar ellipse (rh0*cos(phi), y, rv0*sin(phi))
    // from tilted root-side spar axis a = (0, cos(th), -sin(th))
    auto max_r_at_y = [&](double y_val) -> double {
        double best = 0.0;
        constexpr int N_PHI = 72;
        for (int k = 0; k < N_PHI; ++k) {
            double phi = (2.0 * kPi * k) / N_PHI;
            double u = rh0 * std::cos(phi);
            double w = y_val * st + rv0 * std::sin(phi) * ct;
            best = std::max(best, std::hypot(u, w));
        }
        return best;
    };

    double y_spar_min = -std::max(0.0, cfg.joint_length);
    double max_active_js_od = 0.0;
    double deepest_sleeve_y = 0.0;

    for (int j = 0; j < 2; ++j) {
        const auto& js = cfg.joint_sleeves[j];
        if (!js.active || js.out_dia <= 1e-3 || std::abs(js.end - js.start) < 1e-3) continue;
        double ys = std::min(js.start, js.end);
        double ye = std::max(js.start, js.end);
        if (ys >= -1e-3) continue;  // Not in joint (Y < 0) region

        max_active_js_od = std::max(max_active_js_od, js.out_dia);
        deepest_sleeve_y = std::min(deepest_sleeve_y, ys);
        double r_out = js.out_dia * 0.5;

        // Sample MainSpar over [-joint_length, 0] (or [ys, min(ye, 0)] if joint_length == 0)
        double y_lo = (cfg.joint_length > 1e-3) ? y_spar_min : ys;
        double y_hi = 0.0;
        double max_r_in = 0.0;
        constexpr int N_Y = 80;
        constexpr int N_PHI = 72;
        for (int iy = 0; iy <= N_Y; ++iy) {
            double yv = y_lo + (y_hi - y_lo) * (static_cast<double>(iy) / N_Y);
            for (int k = 0; k < N_PHI; ++k) {
                double phi = (2.0 * kPi * k) / N_PHI;
                double s_ax = yv * ct - rv0 * std::sin(phi) * st;
                if (s_ax < ys - 1e-6 || s_ax > ye + 1e-6) continue;
                double u = rh0 * std::cos(phi);
                double w = yv * st + rv0 * std::sin(phi) * ct;
                max_r_in = std::max(max_r_in, std::hypot(u, w));
            }
        }

        double excess = max_r_in - r_out;
        if (excess > 1e-3) {
            res.has_protrusion = true;
            res.sleeve_protrudes[j] = true;
            res.sleeve_excess_mm[j] = excess;
            res.sleeve_req_od_mm[j] = 2.0 * max_r_in;
            res.max_excess_mm = std::max(res.max_excess_mm, excess);
            res.required_od_mm = std::max(res.required_od_mm, 2.0 * max_r_in);

            char buf[256];
            std::snprintf(buf, sizeof(buf),
                          "警告: 接合部%d (外径 %.1fmm) から主桁が %.2fmm はみ出しています (必要外径 >= %.1fmm)",
                          j + 1, js.out_dia, excess, 2.0 * max_r_in);
            res.warnings.emplace_back(buf);
        }
    }

    // Also check straight MainSpar tip at Y = -joint_length against largest active sleeve OD
    // (root-side spar inner bore) if joint extends deeper than sleeves.
    if (cfg.joint_length > 1e-3 && max_active_js_od > 1e-3 && y_spar_min < deepest_sleeve_y - 1.0) {
        double max_r_tip = max_r_at_y(y_spar_min);
        double excess = max_r_tip - max_active_js_od * 0.5;
        if (excess > 1e-3) {
            res.has_protrusion = true;
            res.max_excess_mm = std::max(res.max_excess_mm, excess);
            res.required_od_mm = std::max(res.required_od_mm, 2.0 * max_r_tip);

            char buf[256];
            std::snprintf(buf, sizeof(buf),
                          "警告: 接合部先端 (Y=-%.0fmm) で主桁が根側桁内径 (D%.1fmm) から %.2fmm はみ出しています (必要内径 >= %.1fmm)",
                          cfg.joint_length, max_active_js_od, excess, 2.0 * max_r_tip);
            res.warnings.emplace_back(buf);
        }
    }

    return res;
}

SolverPathsConfig& global_solver_paths() {
    static SolverPathsConfig s_cfg;
    return s_cfg;
}

bool load_solver_paths_json(const std::string& filepath) {
    std::ifstream ifs(filepath);
    if (!ifs) return false;
    try {
        nlohmann::json j;
        ifs >> j;
        auto& cfg = global_solver_paths();
        if (j.contains("ccx_path") && j["ccx_path"].is_string()) cfg.ccx_path = j["ccx_path"].get<std::string>();
        if (j.contains("xfoil_path") && j["xfoil_path"].is_string()) cfg.xfoil_path = j["xfoil_path"].get<std::string>();
        return true;
    } catch (...) {
        return false;
    }
}

bool save_solver_paths_json(const std::string& filepath) {
    try {
        const auto& cfg = global_solver_paths();
        nlohmann::json j = {
            {"ccx_path", cfg.ccx_path},
            {"xfoil_path", cfg.xfoil_path}
        };
        std::ofstream ofs(filepath);
        if (!ofs) return false;
        ofs << j.dump(2) << "\n";
        return ofs.good();
    } catch (...) {
        return false;
    }
}

namespace {
std::string find_executable_portable(const std::string& custom_path,
                                     const std::vector<std::string>& names) {
    namespace fs = std::filesystem;
    std::error_code ec;
    if (!custom_path.empty()) {
        fs::path cp(custom_path);
        if (fs::exists(cp, ec) && !fs::is_directory(cp, ec)) {
            return cp.string();
        }
    }
    // Check local tools/ directory first
    for (const auto& nm : names) {
        fs::path tp = fs::path("tools") / nm;
        if (fs::exists(tp, ec) && !fs::is_directory(tp, ec)) {
            return fs::absolute(tp, ec).string();
        }
    }
    // Scan system PATH
    const char* path_env = std::getenv("PATH");
    if (path_env && path_env[0]) {
#ifdef _WIN32
        constexpr char kSep = ';';
#else
        constexpr char kSep = ':';
#endif
        std::stringstream ss(path_env);
        std::string dir;
        while (std::getline(ss, dir, kSep)) {
            if (dir.empty()) continue;
            for (const auto& nm : names) {
                fs::path cand = fs::path(dir) / nm;
                if (fs::exists(cand, ec) && !fs::is_directory(cand, ec)) {
                    return cand.string();
                }
            }
        }
    }
    return {};
}
}  // namespace

std::string resolve_ccx_executable() {
    return find_executable_portable(
        global_solver_paths().ccx_path,
        {
#ifdef _WIN32
            "ccx.exe", "ccx_static.exe", "ccx_MT.exe", "ccx"
#else
            "ccx", "ccx_static", "ccx_MT"
#endif
        });
}

std::string resolve_xfoil_executable() {
    return find_executable_portable(
        global_solver_paths().xfoil_path,
        {
#ifdef _WIN32
            "xfoil.exe", "xfoil"
#else
            "xfoil"
#endif
        });
}

}  // namespace winggen
