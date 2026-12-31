#include "winggen/weight_engine.h"
#include "winggen/geom2d.h"

#include <json.hpp>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <iomanip>

namespace winggen {

namespace {

constexpr double kPi = 3.14159265358979323846;

double poly_perimeter(const Poly2D& poly) {
    if (poly.size() < 2) return 0.0;
    double len = 0.0;
    for (size_t i = 0; i < poly.size(); ++i) {
        len += dist(poly[i], poly[(i + 1) % poly.size()]);
    }
    return len;
}

}  // namespace

bool load_weight_preset_json(const std::string& filepath, WeightMaterialProps& props) {
    try {
        std::ifstream ifs(filepath);
        if (!ifs) return false;
        nlohmann::json j = nlohmann::json::parse(ifs);
        auto get_d = [&](const char* key, double& dst) {
            if (j.contains(key) && j[key].is_number()) dst = j[key].get<double>();
        };
        get_d("foam_volume_density", props.foam_volume_density);
        get_d("foam_skin_area_density", props.foam_skin_area_density);
        get_d("sheet_plank_volume_density", props.sheet_plank_volume_density);
        get_d("main_spar_weight_g", props.main_spar_weight_g);
        get_d("main_spar_linear_density", props.main_spar_linear_density);
        get_d("carbon_tube_volume_density", props.carbon_tube_volume_density);
        get_d("stringer_volume_density", props.stringer_volume_density);
        get_d("xbrace_linear_density", props.xbrace_linear_density);
        get_d("carbon_rib_area_density", props.carbon_rib_area_density);
        get_d("carbon_rib_adhesive_density", props.carbon_rib_adhesive_density);
        get_d("carbon_cap_area_density", props.carbon_cap_area_density);
        get_d("carbon_cap_adhesive_density", props.carbon_cap_adhesive_density);
        get_d("film_area_density", props.film_area_density);
        get_d("te_balsa_volume_density", props.te_balsa_volume_density);
        get_d("tape_linear_density", props.tape_linear_density);
        if (j.contains("main_spar_mode") && j["main_spar_mode"].is_string()) {
            std::string m = j["main_spar_mode"].get<std::string>();
            props.main_spar_use_linear = (m == "linear_density" || m == "計算");
        }
        return true;
    } catch (...) {
        return false;
    }
}

bool save_weight_preset_json(const std::string& filepath, const WeightMaterialProps& props) {
    try {
        nlohmann::json j;
        j["foam_volume_density"] = props.foam_volume_density;
        j["foam_skin_area_density"] = props.foam_skin_area_density;
        j["sheet_plank_volume_density"] = props.sheet_plank_volume_density;
        j["main_spar_mode"] = props.main_spar_use_linear ? "linear_density" : "固定重量";
        j["main_spar_weight_g"] = props.main_spar_weight_g;
        j["main_spar_linear_density"] = props.main_spar_linear_density;
        j["carbon_tube_volume_density"] = props.carbon_tube_volume_density;
        j["stringer_volume_density"] = props.stringer_volume_density;
        j["xbrace_linear_density"] = props.xbrace_linear_density;
        j["carbon_rib_area_density"] = props.carbon_rib_area_density;
        j["carbon_rib_adhesive_density"] = props.carbon_rib_adhesive_density;
        j["carbon_cap_area_density"] = props.carbon_cap_area_density;
        j["carbon_cap_adhesive_density"] = props.carbon_cap_adhesive_density;
        j["film_area_density"] = props.film_area_density;
        j["te_balsa_volume_density"] = props.te_balsa_volume_density;
        j["tape_linear_density"] = props.tape_linear_density;
        std::ofstream ofs(filepath);
        if (!ofs) return false;
        ofs << j.dump(2) << "\n";
        return ofs.good();
    } catch (...) {
        return false;
    }
}

WeightSummary estimate_wing_weight(const ProjectConfig& cfg,
                                   const ParamStore& store,
                                   const std::vector<RibResult>& ribs,
                                   const WeightMaterialProps& props) {
    WeightSummary ws;
    if (ribs.empty() || ribs.size() != cfg.y_positions.size()) return ws;

    const double rho_foam = props.foam_volume_density * 1e-3;         // g/mm^3
    const double rho_sheet = props.sheet_plank_volume_density * 1e-3; // g/mm^3
    const double rho_balsa = props.te_balsa_volume_density * 1e-3;    // g/mm^3
    const double rho_str = props.stringer_volume_density * 1e-3;      // g/mm^3
    const double rho_cfrp = props.carbon_tube_volume_density * 1e-3;  // g/mm^3

    double y_min = cfg.y_positions.front();
    double y_max = cfg.y_positions.back();
    double span_mm = std::max(1.0, std::abs(y_max - y_min));
    double y_mid = 0.5 * (y_min + y_max);
    bool center = is_center_wing(cfg.wing_type);
    double half_span = center ? (cfg.wing_span * 0.5) : cfg.wing_span;

    // Wing planform area (trapezoidal)
    ws.mean_chord_mm = 0.5 * (cfg.chord_root + cfg.chord_tip);
    ws.wing_area_m2 = ws.mean_chord_mm * span_mm * 1e-6;
    ws.aspect_ratio = (ws.mean_chord_mm > 1e-6) ? (span_mm / ws.mean_chord_mm) : 0.0;

    // 1. Foam Ribs + Per-Station Specs
    double ribs_w = 0.0, ribs_wx = 0.0, ribs_wy = 0.0;
    double tape_len_mm = 0.0;
    ws.stations.reserve(ribs.size());
    for (size_t i = 0; i < ribs.size(); ++i) {
        const auto& r = ribs[i];
        double y_loc = cfg.y_positions[i];
        double t_span = (half_span > 1e-6) ? std::clamp(std::abs(y_loc) / half_span, 0.0, 1.0) : 0.0;
        double chord = std::max(cfg.chord_root * (1.0 - t_span) + cfg.chord_tip * t_span, 1.0);
        double w_foil = (t_span * cfg.chord_tip) / chord;
        double spar_pct = cfg.spar_pos_root * (1.0 - w_foil) + cfg.spar_pos_tip * w_foil;
        double washout = cfg.washout_tip * t_span;
        double aoa = cfg.base_aoa - washout;
        auto [dh, dv] = get_main_spar_dia_at_y(cfg, y_loc);
        double thick = get_rib_thickness_at_index(cfg, static_cast<int>(i));

        double orig_area = poly_area(r.final_rib_orig);
        double net_area = poly_area(r.final_rib_mod);
        for (const auto& th : r.final_truss_holes) net_area -= poly_area(th);
        if (!r.hole_m.empty())  net_area -= poly_area(r.hole_m);
        if (!r.hole_r.empty())  net_area -= poly_area(r.hole_r);
        if (!r.hole_f.empty())  net_area -= poly_area(r.hole_f);
        if (!r.hole_f2.empty()) net_area -= poly_area(r.hole_f2);
        if (!r.hole_b1.empty()) net_area -= poly_area(r.hole_b1);
        if (!r.hole_b2.empty()) net_area -= poly_area(r.hole_b2);
        for (const auto& xb : r.xb_r_active) net_area -= poly_area(xb);
        net_area = std::max(0.0, net_area);

        double vol_w = net_area * thick * rho_foam;
        // Melted foam skin on perimeter edges (hot-wire / CNC surface skin)
        double skin_area_m2 = poly_perimeter(r.final_rib_mod) * thick * 1e-6;
        double skin_w = skin_area_m2 * props.foam_skin_area_density * 0.25;
        double w = vol_w + skin_w;

        Vec2 cent = poly_centroid(r.final_rib_mod);
        ribs_w += w;
        ribs_wx += w * (cent.x - r.c_m.x);
        ribs_wy += w * y_loc;

        tape_len_mm += poly_perimeter(r.final_rib_orig);

        StationSpecRow sr;
        sr.index = static_cast<int>(i);
        sr.y_mm = y_loc;
        sr.chord_mm = chord;
        sr.spar_pct = spar_pct;
        sr.aoa_deg = aoa;
        sr.washout_deg = washout;
        sr.main_spar_dh = dh;
        sr.main_spar_dv = (dv > 0.0) ? dv : dh;
        sr.rib_thick_mm = thick;
        sr.orig_area_mm2 = orig_area;
        sr.net_area_mm2 = net_area;
        sr.cutout_pct = (orig_area > 1e-6) ? std::clamp((1.0 - net_area / orig_area) * 100.0, 0.0, 100.0) : 0.0;
        sr.est_rib_weight_g = w;
        ws.stations.push_back(sr);
    }
    if (ribs_w > 0.0) {
        ws.items.push_back({"リブ (Ribs)", "ribs",
                            std::to_string(ribs.size()) + " 枚",
                            ribs_w, ribs_wx / ribs_w, ribs_wy / ribs_w});
    }

    // 2. Main Spar
    double spar_len = span_mm + (center ? 0.0 : cfg.joint_length);
    double spar_w = 0.0;
    std::string spar_detail;
    if (props.main_spar_use_linear) {
        spar_w = props.main_spar_linear_density * (spar_len * 1e-3);
        spar_detail = "線密度 " + std::to_string(static_cast<int>(std::round(props.main_spar_linear_density))) + " g/m";
    } else {
        double fixed_w = (props.main_spar_weight_g > 0.0)
                             ? props.main_spar_weight_g
                             : store.get_double("main_spar_weight_g", 0.0);
        if (fixed_w > 0.0) {
            spar_w = fixed_w;
            spar_detail = "固定重量指定";
        } else {
            auto [d0, dv0] = get_main_spar_dia_at_y(cfg, y_min);
            auto [d1, dv1] = get_main_spar_dia_at_y(cfg, y_max);
            double d_avg = 0.5 * (d0 + d1);
            double wall = 1.5;
            double area_mm2 = kPi * std::max(1.0, d_avg - wall) * wall;
            spar_w = area_mm2 * spar_len * rho_cfrp;
            spar_detail = "肉厚推定 (t=1.5mm)";
        }
    }
    if (spar_w > 0.0) {
        ws.items.push_back({"主桁 (Main Spar)", "main_spar", spar_detail, spar_w, 0.0, y_mid});
    }

    // 3. Rear Spar & Connectors
    if (cfg.rear_spar_dia > 0.0) {
        double d_out = cfg.rear_spar_dia;
        double d_in = (cfg.rear_spar_inner_dia >= 0.0)
                          ? cfg.rear_spar_inner_dia
                          : store.get_double("rear_spar_inner_dia", std::max(0.0, d_out - 2.0));
        double cs_area = 0.25 * kPi * std::max(0.0, d_out * d_out - d_in * d_in);
        double rs_w = cs_area * span_mm * rho_cfrp;
        double rx = 0.5 * ((ribs.front().c_r.x - ribs.front().c_m.x) + (ribs.back().c_r.x - ribs.back().c_m.x));
        ws.items.push_back({"リアスパ (Rear Spar)", "rear_spar",
                            "OD=" + std::to_string(static_cast<int>(std::round(d_out))) + "mm",
                            rs_w, rx, y_mid});

        auto eff_conns = get_effective_connectors(cfg);
        if (!eff_conns.empty()) {
            double conn_len_each = std::max(50.0, std::abs(rx));
            double conn_w = cs_area * conn_len_each * 2.0 * static_cast<double>(eff_conns.size()) * rho_cfrp;
            ws.items.push_back({"コネクタ (Connectors)", "connector",
                                std::to_string(eff_conns.size()) + " 箇所",
                                conn_w, rx * 0.5, y_mid});
        }
    }

    // 4. X-Brace Wires
    auto xb_zones = get_effective_xb_zones(cfg);
    if (!xb_zones.empty() && props.xbrace_linear_density > 0.0) {
        double rx = 0.5 * ((ribs.front().c_r.x - ribs.front().c_m.x) + (ribs.back().c_r.x - ribs.back().c_m.x));
        double total_wire_mm = 0.0;
        for (const auto& z : xb_zones) {
            double dy = std::abs((z.end + z.offset) - (z.start - z.offset));
            total_wire_mm += 2.0 * std::hypot(dy, rx);
        }
        double xbw = props.xbrace_linear_density * (total_wire_mm * 1e-3);
        ws.items.push_back({"Xブレース (X-Brace)", "xbrace",
                            std::to_string(xb_zones.size()) + " 区間",
                            xbw, rx * 0.5, y_mid});
    }

    // 5. Plank (Foam + Skin or Sheet)
    double p_a0 = poly_area(ribs.front().plank_poly_rot);
    double p_a1 = poly_area(ribs.back().plank_poly_rot);
    if (p_a0 > 1.0 || p_a1 > 1.0) {
        double vol = 0.5 * (p_a0 + p_a1) * span_mm;
        double surf_m2 = 0.5 * (poly_perimeter(ribs.front().plank_poly_rot) +
                                poly_perimeter(ribs.back().plank_poly_rot)) * span_mm * 1e-6;
        double pw = vol * rho_foam + surf_m2 * props.foam_skin_area_density;
        if (!ribs.front().sheet_polys_rot.empty()) {
            double sa0 = 0.0, sa1 = 0.0;
            for (const auto& sp : ribs.front().sheet_polys_rot) sa0 += poly_area(sp);
            for (const auto& sp : ribs.back().sheet_polys_rot)  sa1 += poly_area(sp);
            pw = 0.5 * (sa0 + sa1) * span_mm * rho_sheet;
        }
        Vec2 pc = poly_centroid(ribs.front().plank_poly_rot);
        ws.items.push_back({"プランク (Plank)", "plank", "全スパン",
                            pw, pc.x - ribs.front().c_m.x, y_mid});
    }

    // 6. Trailing Edge Part
    double te_a0 = poly_area(ribs.front().te_part_coords);
    double te_a1 = poly_area(ribs.back().te_part_coords);
    if (te_a0 > 1.0 || te_a1 > 1.0) {
        double tew = 0.5 * (te_a0 + te_a1) * span_mm * rho_foam;
        Vec2 tc = poly_centroid(ribs.front().te_part_coords);
        ws.items.push_back({"後縁材 (TE)", "te", "フォーム材",
                            tew, tc.x - ribs.front().c_m.x, y_mid});
    }

    // 7. Stringers
    if (!ribs.front().stringer_polys.empty()) {
        double sa0 = 0.0, sa1 = 0.0, sx = 0.0;
        for (const auto& sp : ribs.front().stringer_polys) {
            double a = poly_area(sp);
            sa0 += a;
            sx += a * (poly_centroid(sp).x - ribs.front().c_m.x);
        }
        for (const auto& sp : ribs.back().stringer_polys) sa1 += poly_area(sp);
        double sw = 0.5 * (sa0 + sa1) * span_mm * rho_str;
        ws.items.push_back({"ストリンガー (Stringers)", "stringer",
                            std::to_string(ribs.front().stringer_polys.size()) + " 本",
                            sw, (sa0 > 1e-6 ? sx / sa0 : 0.0), y_mid});
    }

    // 8. TE Balsa
    if (cfg.te_balsa_act) {
        double tbw = 0.0, tbx = 0.0, tby = 0.0;
        for (size_t i = 0; i < ribs.size(); ++i) {
            double a = poly_area(ribs[i].te_balsa_pts);
            if (a > 1.0) {
                double w = a * cfg.te_balsa_thick * rho_balsa;
                tbw += w;
                tbx += w * (poly_centroid(ribs[i].te_balsa_pts).x - ribs[i].c_m.x);
                tby += w * cfg.y_positions[i];
            }
        }
        if (tbw > 0.0) {
            ws.items.push_back({"後縁バルサ (TE Balsa)", "te_balsa", "バルサ補強",
                                tbw, tbx / tbw, tby / tbw});
        }
    }

    // 9. Carbon Ribs
    int n_cr = (cfg.cr_root_in_act ? 1 : 0) + (cfg.cr_root_out_act ? 1 : 0) +
               (cfg.cr_tip_in_act ? 1 : 0) + (cfg.cr_tip_out_act ? 1 : 0);
    if (n_cr > 0) {
        double cr_area_m2 = poly_area(ribs.front().final_rib_mod) * 1e-6;
        double cr_ad = props.carbon_rib_area_density + props.carbon_rib_adhesive_density;
        double crw = static_cast<double>(n_cr) * cr_area_m2 * cr_ad;
        ws.items.push_back({"カーボンリブ (C-Ribs)", "carbon_ribs",
                            std::to_string(n_cr) + " 面",
                            crw, 0.0, y_mid});
    }

    // 10. Carbon Caps (Rib Caps + TE Caps + Stringer Caps)
    {
        double cap_area_m2 = 0.0;
        for (size_t i = 0; i < ribs.size(); ++i) {
            double w1 = cfg.rc1_width;
            double w2 = cfg.rc2_width;
            for (const auto& cp : ribs[i].rc1_cap_polys) cap_area_m2 += (poly_perimeter(cp) * 0.5) * w1 * 1e-6;
            for (const auto& cp : ribs[i].rc2_cap_polys) cap_area_m2 += (poly_perimeter(cp) * 0.5) * w2 * 1e-6;
        }
        for (const auto& tc : ribs.front().te_cap_polys) {
            cap_area_m2 += (poly_perimeter(tc) * 0.5) * span_mm * 1e-6;
        }
        if (cap_area_m2 > 1e-6) {
            double cap_w = cap_area_m2 * (props.carbon_cap_area_density + props.carbon_cap_adhesive_density);
            ws.items.push_back({"カーボンキャップ (C-Caps)", "carbon_caps", "リブ/TEキャップ",
                                cap_w, 0.0, y_mid});
        }
    }

    // 11. Outer Skin Film (top + bottom surface)
    double film_w = ws.wing_area_m2 * 2.05 * props.film_area_density;
    ws.items.push_back({"外皮フィルム (Film)", "film",
                        std::to_string(static_cast<int>(std::round(props.film_area_density))) + " g/m^2",
                        film_w, 0.1 * cfg.chord_root, y_mid});

    // 12. Double-Sided Tape (analytical)
    if (props.tape_linear_density > 0.0 && tape_len_mm > 0.0) {
        double tape_w = props.tape_linear_density * (tape_len_mm * 1e-3);
        ws.items.push_back({"両面テープ (Tape)", "tape", "リブ外周貼付",
                            tape_w, 0.1 * cfg.chord_root, y_mid});
    }

    // 13. Joint Sleeves (Outer cloth t2 + End plates t1 trimmed to r_out-t2 + Urethane foam core)
    {
        double js_w = 0.0, js_wy = 0.0;
        int js_cnt = 0;
        double rho_urethane = 0.045 * 1e-3;  // 45 kg/m^3 -> g/mm^3
        for (int j = 0; j < 2; ++j) {
            const auto& js = cfg.joint_sleeves[j];
            if (!js.active || std::abs(js.end - js.start) < 1e-3 || js.out_dia <= 0.0) continue;
            double ys = std::min(js.start, js.end);
            double ye = std::max(js.start, js.end);
            double L = ye - ys;
            double ym = 0.5 * (ys + ye);
            double r_out = js.out_dia * 0.5;
            auto [dh, dv] = get_main_spar_dia_at_y(cfg, ym);
            double rh = dh * 0.5;
            double rv = (dv > 0.0) ? (dv * 0.5) : rh;
            double spar_area = kPi * rh * rv;
            double w_one = 0.0;
            if (js.type == "Carbon Cylinder") {
                double cs = std::max(0.0, kPi * r_out * r_out - spar_area);
                w_one = cs * L * rho_cfrp;
            } else {
                double t2 = std::clamp(js.t2, 0.0, r_out * 0.5);
                double r_mid = std::max(0.5, r_out - t2);
                double t1 = std::clamp(js.t1, 0.0, L * 0.5);
                double skin_area = std::max(0.0, kPi * (r_out * r_out - r_mid * r_mid));
                double ring_area = std::max(0.0, kPi * r_mid * r_mid - spar_area);
                double foam_L = std::max(0.0, L - 2.0 * t1);
                w_one = (skin_area * L + ring_area * (2.0 * t1)) * rho_cfrp
                      + (ring_area * foam_L) * rho_urethane;
            }
            if (w_one > 0.0) {
                js_w += w_one;
                js_wy += w_one * ym;
                js_cnt++;
                if (center && ys >= 0.0 && ye > 0.0) {
                    js_w += w_one;
                    js_wy += w_one * (-ym);
                    js_cnt++;
                }
            }
        }
        if (js_w > 0.0) {
            ws.items.push_back({"ジョイントスリーブ (Joint Sleeves)", "joint_sleeve",
                                std::to_string(js_cnt) + " 箇所",
                                js_w, 0.0, js_wy / js_w});
        }
    }

    // Aggregate total weight & CG
    double tot = 0.0, sum_x = 0.0, sum_y = 0.0;
    for (const auto& it : ws.items) {
        tot += it.weight_g;
        sum_x += it.weight_g * it.cg_x_mm;
        sum_y += it.weight_g * it.cg_y_mm;
    }
    ws.total_weight_g = tot;
    if (tot > 1e-9) {
        ws.cg_x_mm = sum_x / tot;
        ws.cg_y_mm = sum_y / tot;
    }
    ws.wing_loading_g_m2 = (ws.wing_area_m2 > 1e-6) ? (tot / ws.wing_area_m2) : 0.0;
    return ws;
}

bool export_weight_csv(const std::string& filepath, const WeightSummary& ws) {
    std::ofstream ofs(filepath);
    if (!ofs) return false;
    ofs << "Part,Category,Detail,Weight_g,Ratio_pct,CG_X_mm,CG_Y_mm\n";
    ofs << std::fixed << std::setprecision(2);
    for (const auto& it : ws.items) {
        double pct = (ws.total_weight_g > 1e-6) ? (it.weight_g / ws.total_weight_g * 100.0) : 0.0;
        ofs << "\"" << it.name << "\"," << it.category << ",\"" << it.detail << "\","
            << it.weight_g << "," << pct << "," << it.cg_x_mm << "," << it.cg_y_mm << "\n";
    }
    ofs << "TOTAL,total,All," << ws.total_weight_g << ",100.00," << ws.cg_x_mm << "," << ws.cg_y_mm << "\n";
    return ofs.good();
}

bool export_station_specs_csv(const std::string& filepath, const std::vector<StationSpecRow>& stations) {
    std::ofstream ofs(filepath);
    if (!ofs) return false;
    ofs << "RibIdx,Y_mm,Chord_mm,SparPos_pct,AoA_deg,Washout_deg,MainSpar_Dh_mm,MainSpar_Dv_mm,RibThick_mm,OrigArea_mm2,NetArea_mm2,Cutout_pct,EstWeight_g\n";
    ofs << std::fixed << std::setprecision(3);
    for (const auto& s : stations) {
        ofs << s.index << "," << s.y_mm << "," << s.chord_mm << "," << s.spar_pct << ","
            << s.aoa_deg << "," << s.washout_deg << "," << s.main_spar_dh << "," << s.main_spar_dv << ","
            << s.rib_thick_mm << "," << s.orig_area_mm2 << "," << s.net_area_mm2 << ","
            << s.cutout_pct << "," << s.est_rib_weight_g << "\n";
    }
    return ofs.good();
}

}  // namespace winggen
