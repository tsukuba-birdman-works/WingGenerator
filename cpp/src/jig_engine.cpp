#include "winggen/jig_engine.h"
#include "winggen/stroke_font.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <limits>
#include <optional>
#include <set>
#include <sstream>

namespace winggen {

namespace {
constexpr double kPi = 3.14159265358979323846;

Poly2D make_box(double x0, double y0, double x1, double y1) {
    return {{x0, y0}, {x1, y0}, {x1, y1}, {x0, y1}, {x0, y0}};
}

std::pair<double, double> get_jig_extrude_range(double jy_local, double thickness,
                                                const std::string& align_mode,
                                                const std::string& wing_type) {
    bool is_center = is_center_wing(wing_type);
    double y_s = jy_local - thickness * 0.5;
    double y_e = jy_local + thickness * 0.5;

    if (is_center) {
        if (std::abs(jy_local) < 1e-3) {
            y_s = -thickness * 0.5;
            y_e =  thickness * 0.5;
        } else if (align_mode == "根に合わせる") {
            if (jy_local > 0.0) { y_s = jy_local;             y_e = jy_local + thickness; }
            else                { y_s = jy_local - thickness; y_e = jy_local;             }
        } else if (align_mode == "端に合わせる") {
            if (jy_local > 0.0) { y_s = jy_local - thickness; y_e = jy_local;             }
            else                { y_s = jy_local;             y_e = jy_local + thickness; }
        }
    } else {
        if (align_mode == "根に合わせる") {
            y_s = jy_local;
            y_e = jy_local + thickness;
        } else if (align_mode == "端に合わせる") {
            y_s = jy_local - thickness;
            y_e = jy_local;
        }
    }
    return {y_s, y_e};
}

struct DiagSlotInfo {
    Vec2 c1;
    Vec2 c2;
    double r = 0.0;
    double t = 0.0;
};

struct DiagCapsule {
    Poly2D poly;
    Vec2 e1;
    Vec2 e2;
    double r = 0.0;
};

struct RawSupport {
    std::string name;
    Poly2D poly;
    std::vector<JigHole> holes;
    std::string text;
    std::vector<Poly2D> strokes;
    double base_l = 0.0;
    double base_r = 0.0;
    std::vector<Poly2D> open_cutters;
};

Poly2D make_diag_open_cutter(const DiagCapsule& cap, double y_cut_top) {
    std::vector<Poly2D> parts;
    parts.push_back(cap.poly);
    double len = norm(cap.e2 - cap.e1);
    int n_steps = (len < 1e-5) ? 1 : 25;
    for (int i = 0; i < n_steps; ++i) {
        double tv = (n_steps == 1) ? 0.0 : (static_cast<double>(i) / (n_steps - 1));
        Vec2 cpt = cap.e1 + (cap.e2 - cap.e1) * tv;
        parts.push_back(make_box(cpt.x - cap.r, cpt.y, cpt.x + cap.r, y_cut_top));
    }
    auto uni = poly_union(parts);
    Poly2D best;
    double best_a = 0.0;
    for (const auto& p : uni) {
        double a = poly_area(p);
        if (a > best_a) { best_a = a; best = p; }
    }
    return best;
}

std::vector<DiagCapsule> build_diag_capsules(const std::vector<DiagSlotInfo>& infos) {
    std::vector<DiagCapsule> out;
    for (const auto& d : infos) {
        if (d.r <= 1e-4) continue;
        double lc = norm(d.c2 - d.c1);
        Vec2 e1 = d.c1, e2 = d.c2;
        Poly2D dp;
        if (lc < 1e-5) {
            e1 = e2 = d.c1;
            dp = make_circle(d.c1, d.r, 48);
        } else {
            Vec2 uc = (d.c2 - d.c1) / lc;
            double s = (d.t > 1e-5) ? (d.r * (std::hypot(lc, d.t) / d.t - 1.0)) : 0.0;
            e1 = d.c1 - uc * s;
            e2 = d.c2 + uc * s;
            dp = make_capsule(e1, e2, d.r, 24);
        }
        if (dp.size() >= 3 && poly_area(dp) > 1e-3) {
            out.push_back({std::move(dp), e1, e2, d.r});
        }
    }
    return out;
}

}  // namespace

JigSettings load_jig_settings(const ParamStore& store) {
    JigSettings js;
    std::string ys = store.get_str("jig_y_positions", "");
    std::stringstream ss(ys);
    std::string tok;
    while (std::getline(ss, tok, ',')) {
        try { js.y_positions.push_back(std::stod(tok)); } catch (...) {}
    }
    js.split_mode = store.get_bool("jig_split_mode", true);
    js.extrude_align = store.get_str("jig_extrude_align", "中心に合わせる");
    js.thickness = store.get_double("jig_thickness", 9.0);
    js.base_height = store.get_double("jig_base_height", 100.0);
    js.base_thickness = store.get_double("jig_base_thickness", 25.0);
    js.base_chord_offset = store.get_double("jig_base_chord_offset", 0.0);
    js.wall_thickness = store.get_double("jig_wall_thickness", 15.0);
    js.pillar_angle_deg = store.get_double("jig_pillar_angle", 75.0);
    js.main_spar_depth_pct = store.get_double("jig_main_spar_depth_pct", 60.0);
    js.rear_spar_depth_pct = store.get_double("jig_rear_spar_depth_pct", 100.0);
    js.align_spar_depth_pct = store.get_double("jig_align_spar_depth_pct", 100.0);
    js.te_stopper_height = store.get_double("jig_te_stopper_height", 10.0);
    js.slot_interval = store.get_double("jig_slot_interval", 100.0);
    js.slot_width = store.get_double("jig_slot_width", 3.0);
    js.slot_depth = store.get_double("jig_slot_depth", 10.0);

    js.bp_length = store.get_double("jig_base_plate_length", 900.0);
    js.bp_height = store.get_double("jig_base_plate_height", 60.0);
    js.bp_hole_dia = store.get_double("jig_base_hole_dia", 4.2);
    js.bp_hole_start_x = store.get_double("jig_base_hole_start_x", 20.0);
    js.bp_hole_pitch_x = store.get_double("jig_base_hole_pitch_x", 40.0);
    js.bp_hole_y1 = store.get_double("jig_base_hole_y1", 20.0);
    js.bp_hole_y2 = store.get_double("jig_base_hole_y2", 40.0);
    js.bp_slot1_x = store.get_double("jig_base_slot1_x", 145.5);
    js.bp_slot2_x = store.get_double("jig_base_slot2_x", 835.5);
    js.bp_slot_width = store.get_double("jig_base_slot_width", 0.0);
    js.bp_slot_depth = store.get_double("jig_base_slot_depth", 30.0);
    js.bp_cf_offset = store.get_double("jig_base_cf_offset", 108.10);
    js.bp_cm_offset = store.get_double("jig_base_cm_offset", 408.10);
    js.foot_width = store.get_double("jig_foot_width", 169.0);
    js.foot_height = store.get_double("jig_foot_height", 75.0);
    js.foot_slot_width = store.get_double("jig_foot_slot_width", 0.0);
    js.foot_slot_depth = store.get_double("jig_foot_slot_depth", 30.0);
    js.text_height = store.get_double("jig_text_height", 10.0);
    return js;
}

namespace {

SplitJigData build_split_jig(const ProjectConfig& cfg, const JigSettings& js,
                             double y_jig, int j_idx,
                             const Vec2& c_m, double d_m, double dv_m,
                             const Vec2& c_f, double d_f,
                             const Vec2& c_f2, double d_f2,
                             const Vec2& c_r, double d_r,
                             const Poly2D& te_curve,
                             const std::vector<DiagCapsule>& diag_capsules) {
    SplitJigData sd;
    double t_jig = js.thickness;
    double L_bp = js.bp_length;
    double H_bp = js.bp_height;
    double hole_r = js.bp_hole_dia * 0.5;
    double slot_w = (js.bp_slot_width > 1e-3) ? js.bp_slot_width : t_jig;
    double slot_d = js.bp_slot_depth;
    double foot_w = js.foot_width;
    double foot_h = js.foot_height;
    double foot_slot_w = (js.foot_slot_width > 1e-3) ? js.foot_slot_width : t_jig;
    double foot_slot_d = js.foot_slot_depth;

    double angle_deg = js.pillar_angle_deg;
    double tan_ang = (angle_deg < 89.9) ? std::tan(std::clamp(angle_deg, 20.0, 89.9) * kPi / 180.0) : 1e9;
    double wall = std::max(js.wall_thickness, 4.0);
    double stopper_h = js.te_stopper_height;
    double main_depth_pct = std::clamp(js.main_spar_depth_pct, 5.0, 300.0);
    double rear_depth_pct = std::clamp(js.rear_spar_depth_pct, 5.0, 300.0);
    double align_depth_pct = std::clamp(js.align_spar_depth_pct, 5.0, 300.0);

    // Lowest feature Y for safe base drop (matches core/engine.py L3995-4012)
    double min_y = c_m.y - dv_m * 0.5;
    if (d_f > 0.0) min_y = std::min(min_y, c_f.y - d_f * 0.5);
    if (d_f2 > 0.0) min_y = std::min(min_y, c_f2.y - d_f2 * 0.5);
    if (d_r > 0.0) min_y = std::min(min_y, c_r.y - d_r * 0.5);
    for (const auto& dc : diag_capsules) {
        double bx0, by0, bx1, by1;
        poly_bounds(dc.poly, bx0, by0, bx1, by1);
        min_y = std::min(min_y, by0);
    }
    for (const auto& pt : te_curve) min_y = std::min(min_y, pt.y);

    double min_req_drop = (c_m.y - min_y) + 20.0;
    double eff_base_h = std::max(js.base_height, min_req_drop);

    double bp_y0 = c_m.y - eff_base_h;
    double bp_y1 = bp_y0 + H_bp;
    double y_h1 = bp_y0 + js.bp_hole_y1;
    double y_h2 = bp_y0 + js.bp_hole_y2;

    // Standard 21-column (42-hole) φ4.2 grid matching core/engine.py L4019-4035
    std::vector<double> grid_rel;
    if (std::abs(L_bp - 900.0) < 1.0 && std::abs(js.bp_hole_pitch_x - 40.0) < 0.1 &&
        std::abs(js.bp_hole_start_x - 20.0) < 0.1 &&
        std::abs(js.bp_slot1_x - 145.5) < 0.1 && std::abs(js.bp_slot2_x - 835.5) < 0.1) {
        grid_rel = {20, 60, 100, 200, 240, 280, 320, 360, 400, 440, 480,
                    520, 560, 600, 640, 680, 720, 760, 800, 860, 880};
    } else {
        for (double cx = js.bp_hole_start_x; cx <= L_bp - js.bp_hole_start_x + 1e-6; cx += js.bp_hole_pitch_x) {
            if (std::abs(cx - js.bp_slot1_x) >= slot_w * 0.5 + 15.0 &&
                std::abs(cx - js.bp_slot2_x) >= slot_w * 0.5 + 15.0) {
                grid_rel.push_back(cx);
            }
        }
    }

    // Reference X = 0 directly above the middle base-plate hole (xr=440mm for standard L=900mm)
    double ref_hole_rel = L_bp * 0.5;
    if (!grid_rel.empty()) {
        ref_hole_rel = *std::min_element(grid_rel.begin(), grid_rel.end(),
            [L_bp](double a, double b) {
                return std::abs(a - L_bp * 0.5) < std::abs(b - L_bp * 0.5);
            });
    }
    double bp_x0 = c_m.x - ref_hole_rel + js.base_chord_offset;
    double bp_x1 = bp_x0 + L_bp;

    double s1_cx = bp_x0 + js.bp_slot1_x;
    double s2_cx = bp_x0 + js.bp_slot2_x;
    double s1_l = s1_cx - slot_w * 0.5, s1_r = s1_cx + slot_w * 0.5;
    double s2_l = s2_cx - slot_w * 0.5, s2_r = s2_cx + slot_w * 0.5;

    for (double xr : grid_rel) {
        sd.base_holes.push_back({bp_x0 + xr, y_h1, hole_r});
        sd.base_holes.push_back({bp_x0 + xr, y_h2, hole_r});
    }

    // Base plate contour (900x60 with 2 bottom slots)
    sd.base_plate = {
        {bp_x0, bp_y1}, {bp_x1, bp_y1}, {bp_x1, bp_y0},
        {s2_r, bp_y0}, {s2_r, bp_y0 + slot_d}, {s2_l, bp_y0 + slot_d}, {s2_l, bp_y0},
        {s1_r, bp_y0}, {s1_r, bp_y0 + slot_d}, {s1_l, bp_y0 + slot_d}, {s1_l, bp_y0},
        {bp_x0, bp_y0}, {bp_x0, bp_y1}
    };

    // Jig foot unit profile (169x75 with top slot) + assembled cross-sections
    sd.foot_unit = {
        {0.0, foot_h},
        {foot_w * 0.5 - foot_slot_w * 0.5, foot_h},
        {foot_w * 0.5 - foot_slot_w * 0.5, foot_h - foot_slot_d},
        {foot_w * 0.5 + foot_slot_w * 0.5, foot_h - foot_slot_d},
        {foot_w * 0.5 + foot_slot_w * 0.5, foot_h},
        {foot_w, foot_h}, {foot_w, 0.0}, {0.0, 0.0}, {0.0, foot_h}
    };
    double foot_top_y = bp_y1;
    double foot_bot_y = bp_y1 - foot_h;
    sd.foot1_assembled = make_box(s1_l, foot_bot_y, s1_r, foot_top_y);
    sd.foot2_assembled = make_box(s2_l, foot_bot_y, s2_r, foot_top_y);

    // Slot avoidance helper (matches _adjust_pillar_for_slots)
    std::pair<double, double> slots[2] = {{s1_l, s1_r}, {s2_l, s2_r}};
    auto adjust_for_slots = [&](double& base_l, double& base_r, double cx,
                                std::optional<double>& lim_l, std::optional<double>& lim_r) {
        lim_l.reset(); lim_r.reset();
        for (auto [sl, sr] : slots) {
            if (cx <= sl) {
                if (!lim_r || sl < *lim_r) lim_r = sl;
                if (base_r > sl) base_r = sl;
            } else if (cx >= sr) {
                if (!lim_l || sr > *lim_l) lim_l = sr;
                if (base_l < sr) base_l = sr;
            } else {
                if (cx <= 0.5 * (sl + sr)) {
                    if (!lim_r || sl < *lim_r) lim_r = sl;
                    base_r = std::min(base_r, sl);
                } else {
                    if (!lim_l || sr > *lim_l) lim_l = sr;
                    base_l = std::max(base_l, sr);
                }
            }
        }
    };

    // Select 4 farthest bolt holes (2 columns x 2 rows) matching core/engine.py:_select_4_farthest_holes
    auto select_4_holes = [&](double base_l, double base_r, double cx,
                              std::optional<double> lim_l, std::optional<double> lim_r,
                              double& col_l, double& col_r) -> std::vector<JigHole> {
        std::vector<double> all_cols;
        for (double xr : grid_rel) all_cols.push_back(bp_x0 + xr);
        std::vector<double> cand;
        for (double col : all_cols) {
            if (col < base_l + 8.0 || col > base_r - 8.0) continue;
            if (lim_l && col < *lim_l + 8.0) continue;
            if (lim_r && col > *lim_r - 8.0) continue;
            cand.push_back(col);
        }
        if (cand.size() >= 2) {
            col_l = cand.front();
            col_r = cand.back();
        } else if (cand.size() == 1) {
            double c0 = cand[0];
            std::vector<double> allowed;
            for (double col : all_cols) {
                if (std::abs(col - c0) < 1e-6) continue;
                if (lim_l && col < *lim_l + 8.0) continue;
                if (lim_r && col > *lim_r - 8.0) continue;
                allowed.push_back(col);
            }
            if (!allowed.empty()) {
                double c1 = *std::min_element(allowed.begin(), allowed.end(),
                    [c0](double a, double b) { return std::abs(a - c0) < std::abs(b - c0); });
                col_l = std::min(c0, c1);
                col_r = std::max(c0, c1);
            } else {
                col_l = col_r = c0;
            }
        } else {
            std::vector<double> valid;
            for (double col : all_cols) {
                if (lim_l && col < *lim_l + 8.0) continue;
                if (lim_r && col > *lim_r - 8.0) continue;
                valid.push_back(col);
            }
            std::sort(valid.begin(), valid.end(), [&](double a, double b) {
                return std::abs(a - cx) < std::abs(b - cx);
            });
            if (valid.size() >= 2) {
                col_l = std::min(valid[0], valid[1]);
                col_r = std::max(valid[0], valid[1]);
            } else if (valid.size() == 1) {
                col_l = col_r = valid[0];
            } else if (!all_cols.empty()) {
                col_l = col_r = all_cols.front();
            } else {
                col_l = cx - 20.0; col_r = cx + 20.0;
            }
        }
        std::vector<JigHole> hs;
        hs.push_back({col_l, y_h1, hole_r});
        hs.push_back({col_l, y_h2, hole_r});
        if (std::abs(col_r - col_l) > 1e-3) {
            hs.push_back({col_r, y_h1, hole_r});
            hs.push_back({col_r, y_h2, hole_r});
        }
        return hs;
    };

    std::string wname = cfg.wing_name.empty() ? "WING" : cfg.wing_name;
    auto make_label = [&](const std::string& part_tag) {
        char buf[96];
        std::snprintf(buf, sizeof(buf), "%s No.%d %s %.0fmm",
                      wname.c_str(), j_idx + 1, part_tag.c_str(), y_jig);
        return std::string(buf);
    };

    std::vector<RawSupport> raw_supports;

    auto add_spar_support = [&](const std::string& name, const Vec2& c, double d, double dv, double depth_pct) {
        if (d <= 0.0) return;
        if (dv <= 0.0) dv = d;
        double notch_bot = c.y - dv * 0.5;
        double top_y = notch_bot + dv * (depth_pct / 100.0);
        double top_l = c.x - d * 0.5 - wall;
        double top_r = c.x + d * 0.5 + wall;
        double dy = top_y - bp_y1;
        double dx = (angle_deg < 89.9 && dy > 0.0) ? (dy / tan_ang) : 0.0;

        double base_l = top_l - dx;
        double base_r = top_r + dx;
        std::optional<double> lim_l, lim_r;
        adjust_for_slots(base_l, base_r, c.x, lim_l, lim_r);

        double col_l = 0.0, col_r = 0.0;
        auto holes = select_4_holes(base_l, base_r, c.x, lim_l, lim_r, col_l, col_r);
        base_l = std::min(base_l, col_l - 15.0);
        base_r = std::max(base_r, col_r + 15.0);
        if (lim_l) base_l = std::max(base_l, *lim_l);
        if (lim_r) base_r = std::min(base_r, *lim_r);

        RawSupport sup;
        sup.name = name;
        sup.poly = {
            {base_l, bp_y0}, {base_l, bp_y1},
            {top_l, top_y}, {c.x - d * 0.5, top_y},
            {c.x - d * 0.5, notch_bot}, {c.x + d * 0.5, notch_bot},
            {c.x + d * 0.5, top_y}, {top_r, top_y},
            {base_r, bp_y1}, {base_r, bp_y0}, {base_l, bp_y0}
        };
        sup.holes = std::move(holes);
        sup.text = make_label(name);
        double th = std::min(js.text_height, 7.0);
        double tx = 0.5 * (col_l + col_r) - (sup.text.size() * th * 0.32);
        double ty = std::max(y_h2 + 6.0, 0.5 * (y_h2 + notch_bot) - th * 0.5);
        sup.strokes = generate_stroke_text(sup.text, tx, ty, th);
        sup.base_l = base_l;
        sup.base_r = base_r;
        sup.open_cutters.push_back(make_box(c.x - d * 0.5, notch_bot, c.x + d * 0.5, top_y + 500.0));
        raw_supports.push_back(std::move(sup));
    };

    // 1. Align spars (F / F' / R' / R'2) matching core/engine.py L4242-4250
    auto has_name = [&](const std::string& nm) {
        for (const auto& s : raw_supports) if (s.name == nm) return true;
        return false;
    };
    for (auto [csp, dsp] : std::vector<std::pair<Vec2, double>>{{c_f, d_f}, {c_f2, d_f2}}) {
        if (dsp <= 0.0) continue;
        std::string sp_name = (csp.x <= c_m.x)
            ? (has_name("F") ? "F'" : "F")
            : (has_name("R'") ? "R'2" : "R'");
        add_spar_support(sp_name, csp, dsp, dsp, align_depth_pct);
    }

    // 2. Main spar (M)
    add_spar_support("M", c_m, d_m, dv_m, main_depth_pct);

    // 3. Rear spar (R)
    add_spar_support("R", c_r, d_r, d_r, rear_depth_pct);

    // 3.5 Slanted rear spar / diagonal connector supports (R / R2) matching core/engine.py L4423-4504
    bool has_std_r = has_name("R");
    for (size_t di = 0; di < diag_capsules.size(); ++di) {
        const auto& dcap = diag_capsules[di];
        double d_min_x, d_min_y, d_max_x, d_max_y;
        poly_bounds(dcap.poly, d_min_x, d_min_y, d_max_x, d_max_y);
        double d_cx = 0.5 * (d_min_x + d_max_x);
        double d_h = std::max(d_max_y - d_min_y, 2.0 * dcap.r);
        double rp_top_y = d_min_y + d_h * (rear_depth_pct / 100.0);
        double rp_top_l = d_min_x - wall;
        double rp_top_r = d_max_x + wall;
        double dy_rp = rp_top_y - bp_y1;
        double dx_rp = (angle_deg < 89.9 && dy_rp > 0.0) ? (dy_rp / tan_ang) : 0.0;

        double rp_base_l = rp_top_l - dx_rp;
        double rp_base_r = rp_top_r + dx_rp;
        std::optional<double> lim_l, lim_r;
        adjust_for_slots(rp_base_l, rp_base_r, d_cx, lim_l, lim_r);

        double col_l = 0.0, col_r = 0.0;
        auto holes = select_4_holes(rp_base_l, rp_base_r, d_cx, lim_l, lim_r, col_l, col_r);
        rp_base_l = std::min(rp_base_l, col_l - 15.0);
        rp_base_r = std::max(rp_base_r, col_r + 15.0);
        if (lim_l) rp_base_l = std::max(rp_base_l, *lim_l);
        if (lim_r) rp_base_r = std::min(rp_base_r, *lim_r);

        Poly2D pillar_poly = {
            {rp_base_l, bp_y0}, {rp_base_l, bp_y1},
            {rp_top_l, rp_top_y}, {rp_top_r, rp_top_y},
            {rp_base_r, bp_y1}, {rp_base_r, bp_y0}, {rp_base_l, bp_y0}
        };
        Poly2D slot_cut = make_diag_open_cutter(dcap, rp_top_y + 10.0);
        Poly2D rp_geom = poly_difference_largest(pillar_poly, {slot_cut});
        if (rp_geom.size() < 3 || poly_area(rp_geom) < 1e-2) continue;

        std::string rp_name = (!has_std_r)
            ? (di == 0 ? "R" : ("R" + std::to_string(di + 1)))
            : ("R" + std::to_string(di + 2));

        RawSupport sup;
        sup.name = rp_name;
        sup.poly = std::move(rp_geom);
        sup.holes = std::move(holes);
        sup.text = make_label(rp_name);
        double th = std::min(js.text_height, 7.0);
        double tx = 0.5 * (col_l + col_r) - (sup.text.size() * th * 0.32);
        double ty = std::max(y_h2 + 6.0, 0.5 * (y_h2 + d_min_y) - th * 0.5);
        sup.strokes = generate_stroke_text(sup.text, tx, ty, th);
        sup.base_l = rp_base_l;
        sup.base_r = rp_base_r;
        sup.open_cutters.push_back(make_diag_open_cutter(dcap, rp_top_y + 500.0));
        raw_supports.push_back(std::move(sup));
    }

    // 4. TE Support (matches core/engine.py L4506-4574)
    if (te_curve.size() >= 2) {
        double te_top_l = te_curve.front().x;
        double te_top_y_l = te_curve.front().y;
        double te_back_x = te_curve.back().x;
        double stopper_top = te_curve.back().y + stopper_h;
        double stop_back_x = (stopper_h > 0.0) ? (te_back_x + wall) : te_back_x;
        double dy_te = te_top_y_l - bp_y1;
        double dx_te = (angle_deg < 89.9 && dy_te > 0.0) ? (dy_te / tan_ang) : 0.0;

        double base_l = te_top_l - dx_te;
        double base_r = stop_back_x;
        double te_cx = 0.5 * (te_top_l + stop_back_x);
        std::optional<double> lim_l, lim_r;
        adjust_for_slots(base_l, base_r, te_cx, lim_l, lim_r);

        double col_l = 0.0, col_r = 0.0;
        auto holes = select_4_holes(base_l, base_r, te_cx, lim_l, lim_r, col_l, col_r);
        base_l = std::min(base_l, col_l - 15.0);
        base_r = std::max(base_r, col_r + 15.0);
        if (lim_l) base_l = std::max(base_l, *lim_l);
        if (lim_r) base_r = std::min(base_r, *lim_r);

        Poly2D te_pts;
        te_pts.push_back({base_l, bp_y0});
        te_pts.push_back({base_l, bp_y1});
        for (const auto& pt : te_curve) te_pts.push_back(pt);
        if (stopper_h > 0.0) {
            te_pts.push_back({te_back_x, stopper_top});
            te_pts.push_back({stop_back_x, stopper_top});
        }
        if (std::abs(base_r - stop_back_x) > 1e-3) {
            te_pts.push_back({base_r, std::min(stopper_top, bp_y1)});
        }
        te_pts.push_back({base_r, bp_y0});
        te_pts.push_back({base_l, bp_y0});

        Poly2D te_open = te_curve;
        te_open.push_back({te_back_x, stopper_top + 500.0});
        te_open.push_back({te_top_l, stopper_top + 500.0});
        te_open.push_back(te_curve.front());

        RawSupport sup;
        sup.name = "TE";
        sup.poly = poly_clean(te_pts);
        sup.holes = std::move(holes);
        sup.text = make_label("TE");
        double th = std::min(js.text_height, 7.0);
        double tx = 0.5 * (col_l + col_r) - (sup.text.size() * th * 0.32);
        sup.strokes = generate_stroke_text(sup.text, tx, y_h2 + 6.0, th);
        sup.base_l = base_l;
        sup.base_r = base_r;
        if (poly_area(te_open) > 1e-2) sup.open_cutters.push_back(std::move(te_open));
        raw_supports.push_back(std::move(sup));
    }

    // --- Support overlap detection & Merging Pass (matches core/engine.py L4576-4670) ---
    std::sort(raw_supports.begin(), raw_supports.end(),
              [](const RawSupport& a, const RawSupport& b) { return a.base_l < b.base_l; });

    const std::vector<std::string> name_order = {"F", "F'", "M", "R", "R2", "R'", "R'2", "TE"};
    auto split_plus = [](const std::string& s) {
        std::vector<std::string> out;
        std::stringstream ss(s);
        std::string item;
        while (std::getline(ss, item, '+')) if (!item.empty()) out.push_back(item);
        return out;
    };

    std::vector<RawSupport> merged;
    for (auto& curr : raw_supports) {
        if (merged.empty()) {
            merged.push_back(std::move(curr));
            continue;
        }
        RawSupport& prev = merged.back();

        // Never merge supports across a base-plate foot slot
        bool has_slot_between = false;
        for (auto [sl, sr] : slots) {
            if (prev.base_r <= sl + 0.5 && curr.base_l >= sr - 0.5) {
                has_slot_between = true;
                break;
            }
        }

        bool overlap = false;
        if (!has_slot_between) {
            if (poly_intersection_area(prev.poly, curr.poly) > 1e-2) {
                overlap = true;
            } else if (prev.base_r >= curr.base_l - 5.0) {
                overlap = true;
            }
        }

        if (overlap) {
            std::vector<Poly2D> merged_cutters = prev.open_cutters;
            merged_cutters.insert(merged_cutters.end(), curr.open_cutters.begin(), curr.open_cutters.end());

            auto uni = poly_union({prev.poly, curr.poly});
            Poly2D u_geom;
            if (uni.size() == 1) {
                u_geom = uni[0];
            } else {
                // Bridge small <=5mm gap cleanly
                Poly2D p_buf = poly_offset_largest(prev.poly, 3.0, JoinStyle::Miter);
                Poly2D c_buf = poly_offset_largest(curr.poly, 3.0, JoinStyle::Miter);
                auto uni2 = poly_union({p_buf, c_buf});
                if (!uni2.empty()) {
                    Poly2D biggest;
                    double ba = 0.0;
                    for (const auto& g : uni2) { double a = poly_area(g); if (a > ba) { ba = a; biggest = g; } }
                    u_geom = poly_offset_largest(biggest, -3.0, JoinStyle::Miter);
                }
            }
            if (u_geom.size() < 3) {
                // Fallback to largest piece of union
                double ba = 0.0;
                for (const auto& g : uni) { double a = poly_area(g); if (a > ba) { ba = a; u_geom = g; } }
            }

            // Re-apply open spar cutters so notches remain open after union
            for (const auto& c_open : merged_cutters) {
                if (c_open.size() < 3) continue;
                double cur_a = poly_area(u_geom);
                Poly2D cand = poly_difference_largest(u_geom, {c_open});
                if (cand.size() >= 3 && poly_area(cand) > cur_a * 0.85) {
                    u_geom = std::move(cand);
                }
            }

            double merged_l = std::min(prev.base_l, curr.base_l);
            double merged_r = std::max(prev.base_r, curr.base_r);

            // Merge names in canonical order
            std::set<std::string> nset;
            for (const auto& t : split_plus(prev.name)) nset.insert(t);
            for (const auto& t : split_plus(curr.name)) nset.insert(t);
            std::vector<std::string> nvec(nset.begin(), nset.end());
            std::sort(nvec.begin(), nvec.end(), [&](const std::string& a, const std::string& b) {
                auto ia = std::find(name_order.begin(), name_order.end(), a) - name_order.begin();
                auto ib = std::find(name_order.begin(), name_order.end(), b) - name_order.begin();
                return ia < ib;
            });
            std::string merged_name;
            for (size_t i = 0; i < nvec.size(); ++i) {
                if (i > 0) merged_name += "+";
                merged_name += nvec[i];
            }

            // Re-select 4 farthest bolt holes within merged footprint (respecting slots)
            std::optional<double> m_lim_l, m_lim_r;
            double m_cx = 0.5 * (merged_l + merged_r);
            for (auto [sl, sr] : slots) {
                if (merged_r <= sl + 1.0) { if (!m_lim_r || sl < *m_lim_r) m_lim_r = sl; }
                if (merged_l >= sr - 1.0) { if (!m_lim_l || sr > *m_lim_l) m_lim_l = sr; }
            }
            double col_l = 0.0, col_r = 0.0;
            auto m_holes = select_4_holes(merged_l, merged_r, m_cx, m_lim_l, m_lim_r, col_l, col_r);
            merged_l = std::min(merged_l, col_l - 15.0);
            merged_r = std::max(merged_r, col_r + 15.0);

            std::string m_text = make_label(merged_name);
            double th = std::min(js.text_height, 7.0);
            double tx = 0.5 * (col_l + col_r) - (m_text.size() * th * 0.32);
            double ty = y_h2 + 8.0;

            prev.name = std::move(merged_name);
            prev.poly = std::move(u_geom);
            prev.holes = std::move(m_holes);
            prev.text = m_text;
            prev.strokes = generate_stroke_text(m_text, tx, ty, th);
            prev.base_l = merged_l;
            prev.base_r = merged_r;
            prev.open_cutters = std::move(merged_cutters);
        } else {
            merged.push_back(std::move(curr));
        }
    }

    for (auto& m : merged) {
        SplitJigSupport sup;
        sup.name = std::move(m.name);
        sup.outline = std::move(m.poly);
        sup.bolt_holes = std::move(m.holes);
        sup.engravings = std::move(m.strokes);
        sup.text = std::move(m.text);
        sd.supports.push_back(std::move(sup));
    }

    return sd;
}

}  // namespace

JigResult generate_jig_at_y(const ProjectConfig& cfg, const JigSettings& js,
                            RibEngine& engine, double y_jig, int j_idx) {
    JigResult res;
    res.y_pos = y_jig;
    res.jig_idx = j_idx;
    res.is_split = js.split_mode;
    char lbuf[64];
    std::snprintf(lbuf, sizeof(lbuf), "%s Y=%.0f",
                  cfg.wing_name.empty() ? "WING" : cfg.wing_name.c_str(), y_jig);
    res.label = lbuf;

    bool center = is_center_wing(cfg.wing_type);
    double half_span = std::max(center ? (cfg.wing_span * 0.5) : cfg.wing_span, 1.0);
    double y_lo = center ? (-cfg.wing_span * 0.5) : 0.0;
    double y_hi = center ? (cfg.wing_span * 0.5) : cfg.wing_span;
    res.is_joint_only = (y_jig < y_lo - 1e-3 || y_jig > y_hi + 1e-3);

    // Evaluate at extrusion midpoint y_mid_jig (matches core/engine.py L4755-4758)
    auto [y_j_s, y_j_e] = get_jig_extrude_range(y_jig, js.thickness, js.extrude_align, cfg.wing_type);
    double y_mid_jig = 0.5 * (y_j_s + y_j_e);
    RibResult ref_rib = engine.generate_rib_at_y_range(cfg, y_mid_jig, 1, y_j_s, y_j_e, false, true, -1.0);

    Vec2 c_m = ref_rib.c_m;
    Vec2 c_f = ref_rib.c_f;
    Vec2 c_f2 = ref_rib.c_f2;
    Vec2 c_r = ref_rib.c_r;

    auto [d_m, dv_m_raw] = get_main_spar_dia_at_y(cfg, y_mid_jig);
    double dv_m = (dv_m_raw > 0.0) ? dv_m_raw : d_m;
    double raw_d_r = cfg.rear_spar_dia;
    double d_f = (ref_rib.hole_f.empty() ? -1.0 : cfg.front_spar_dia);
    double d_f2 = (ref_rib.hole_f2.empty() ? -1.0 : cfg.front_spar2_dia);
    double d_r = (raw_d_r > 0.0 ? raw_d_r : -1.0);

    // Compute rotated spar offsets (matching core/engine.py L4786-4890)
    Mat2 R_spar = Mat2::rotation_deg(-cfg.base_aoa);
    double rear_dx_root = cfg.rear_spar_dx_root.value_or(0.0);
    double rear_dx_tip  = cfg.rear_spar_dx_tip.value_or(rear_dx_root);
    double rear_dy_root = cfg.rear_spar_dy_root.value_or(0.0);
    double rear_dy_tip  = cfg.rear_spar_dy_tip.value_or(rear_dy_root);

    auto rel_rear_at_y = [&](double y_val) -> Vec2 {
        double b = center ? std::clamp(std::abs(y_val) / half_span, 0.0, 1.0)
                          : (y_val / half_span);
        double rdx = rear_dx_root * (1.0 - b) + rear_dx_tip * b;
        double rdy = rear_dy_root * (1.0 - b) + rear_dy_tip * b;
        return R_spar.apply_vec({rdx, rdy});
    };
    Vec2 c_r_orig = c_m + rel_rear_at_y(y_mid_jig);
    if (d_r > 0.0) c_r = c_r_orig;

    // Collect diagonal / slanted rear spar slot infos (matches core/engine.py L4803-4890)
    std::vector<DiagSlotInfo> diag_slot_infos;
    std::optional<double> cutoff_y_limit;

    if (cfg.rear_spar_cutoff_act && cfg.rear_spar_cutoff_start < cfg.rear_spar_main_conn) {
        double y_start = cfg.rear_spar_cutoff_start;
        double y_conn = cfg.rear_spar_main_conn;
        double y_start_actual = y_start;
        for (double yp : cfg.y_positions) {
            if (yp <= y_start + 1e-6) y_start_actual = yp;
        }
        cutoff_y_limit = y_start_actual;
        Vec2 delta_s = rel_rear_at_y(std::max(0.0, y_start_actual));

        if (std::abs(y_mid_jig) > y_start_actual) {
            d_r = -1.0;
            double ya = std::abs(y_j_s), yb = std::abs(y_j_e);
            double y_seg_lo = std::min(ya, yb), y_seg_hi = std::max(ya, yb);
            if (y_seg_lo < y_conn && y_seg_hi > y_start_actual && raw_d_r > 0.0 && y_conn > y_start_actual) {
                double Y1 = std::clamp(y_seg_lo, y_start_actual, y_conn);
                double Y2 = std::clamp(y_seg_hi, y_start_actual, y_conn);
                double alpha1 = (y_conn - Y1) / (y_conn - y_start_actual);
                double alpha2 = (y_conn - Y2) / (y_conn - y_start_actual);
                double r_main_cn = get_main_spar_dia_at_y(cfg, y_conn).first * 0.5;
                double n_xz = norm(delta_s);
                Vec2 p_conn = (n_xz > 1e-6) ? (delta_s * (r_main_cn / n_xz)) : Vec2{r_main_cn, 0.0};
                Vec2 rel1 = delta_s * alpha1 + p_conn * (1.0 - alpha1);
                Vec2 rel2 = delta_s * alpha2 + p_conn * (1.0 - alpha2);
                diag_slot_infos.push_back({c_m + rel1, c_m + rel2, raw_d_r * 0.5, std::max(std::abs(Y2 - Y1), 1e-3)});
            }
        }
    }

    // Slanted rear spar slot when rear_dx/dy varies along span (matches core/engine.py L4843-4874)
    if (d_r > 0.0 && js.thickness > 1e-5 &&
        (std::abs(rear_dx_tip - rear_dx_root) > 1e-6 || std::abs(rear_dy_tip - rear_dy_root) > 1e-6)) {
        double y_r_s = y_j_s, y_r_e = y_j_e;
        if (cutoff_y_limit) {
            y_r_s = std::min(y_r_s, *cutoff_y_limit);
            y_r_e = std::min(y_r_e, *cutoff_y_limit);
        }
        if (center && y_r_s < 0.0 && y_r_e > 0.0) {
            y_r_s = 0.0;
            y_r_e = std::max(std::abs(y_j_s), std::abs(y_j_e));
        }
        double rear_slot_t = std::abs(y_r_e - y_r_s);
        if (rear_slot_t > 1e-5) {
            Vec2 r1 = rel_rear_at_y(y_r_s);
            Vec2 r2 = rel_rear_at_y(y_r_e);
            if (norm(r2 - r1) >= 1e-4) {
                if (js.split_mode) {
                    diag_slot_infos.push_back({c_m + r1, c_m + r2, d_r * 0.5, rear_slot_t});
                    d_r = -1.0;
                }
            }
        }
    }

    // Standalone diagonal spars intersecting jig thickness [y_j_s, y_j_e] (matches core/engine.py L4876-4890, L4949-4962)
    if (raw_d_r > 0.0) {
        Vec2 vec_mr = c_r_orig - c_m;
        double dist_mr = norm(vec_mr);
        if (dist_mr > 1e-6) {
            Vec2 u_mr = vec_mr / dist_mr;
            Vec2 P_s = c_m + u_mr * (d_m * 0.5);
            Vec2 P_e = c_r_orig;
            for (const auto& ds : get_effective_diag_spars(cfg)) {
                double lo_d = std::min(ds.y_main, ds.y_rear);
                double hi_d = std::max(ds.y_main, ds.y_rear);
                if (lo_d <= y_j_e && y_j_s <= hi_d && std::abs(ds.y_rear - ds.y_main) > 1e-6) {
                    double Y1 = std::clamp(y_j_s, lo_d, hi_d);
                    double Y2 = std::clamp(y_j_e, lo_d, hi_d);
                    double t1 = (Y1 - ds.y_main) / (ds.y_rear - ds.y_main);
                    double t2 = (Y2 - ds.y_main) / (ds.y_rear - ds.y_main);
                    diag_slot_infos.push_back({
                        P_s + (P_e - P_s) * t1,
                        P_s + (P_e - P_s) * t2,
                        raw_d_r * 0.5,
                        std::max(std::abs(Y2 - Y1), 1e-3)
                    });
                }
            }
        }
    }

    auto diag_capsules = build_diag_capsules(diag_slot_infos);

    if (d_m > 0.0) res.ref_holes.push_back(make_ellipse(c_m, d_m * 0.5, dv_m * 0.5, 0.0, 64));
    if (d_f > 0.0) res.ref_holes.push_back(make_circle(c_f, d_f * 0.5, 48));
    if (d_f2 > 0.0) res.ref_holes.push_back(make_circle(c_f2, d_f2 * 0.5, 48));
    if (d_r > 0.0) res.ref_holes.push_back(make_circle(c_r, d_r * 0.5, 48));
    for (const auto& dc : diag_capsules) res.ref_holes.push_back(dc.poly);
    res.ref_airfoil = ref_rib.final_rib_orig;

    // Lower airfoil curve near TE (te_cut + te_overlap)
    Poly2D te_curve;
    double te_pad_width = cfg.te_cut + cfg.te_overlap;
    if (te_pad_width > 0.0 && ref_rib.final_rib_orig.size() >= 6) {
        const auto& af = ref_rib.final_rib_orig;
        size_t le_idx = 0;
        for (size_t i = 1; i < af.size(); ++i) {
            if (af[i].x < af[le_idx].x) le_idx = i;
        }
        Poly2D l_rev;
        for (size_t i = af.size(); i-- > le_idx;) l_rev.push_back(af[i]);
        if (l_rev.size() >= 2) {
            std::vector<double> dist_l(l_rev.size(), 0.0);
            std::vector<double> lx(l_rev.size()), ly(l_rev.size());
            lx[0] = l_rev[0].x; ly[0] = l_rev[0].y;
            for (size_t i = 1; i < l_rev.size(); ++i) {
                dist_l[i] = dist_l[i - 1] + dist(l_rev[i], l_rev[i - 1]);
                lx[i] = l_rev[i].x; ly[i] = l_rev[i].y;
            }
            Vec2 p_front{interp1d(te_pad_width, dist_l, lx), interp1d(te_pad_width, dist_l, ly)};
            te_curve.push_back(p_front);
            for (size_t i = l_rev.size(); i-- > 1;) {
                if (dist_l[i] < te_pad_width && dist_l[i] > 0.0) te_curve.push_back(l_rev[i]);
            }
            te_curve.push_back(l_rev[0]);
        }
    }

    if (js.split_mode) {
        res.split = build_split_jig(cfg, js, y_jig, j_idx,
                                    c_m, d_m, dv_m, c_f, d_f, c_f2, d_f2, c_r, d_r,
                                    te_curve, diag_capsules);
        res.outline = res.split.base_plate;
        return res;
    }

    // Monolithic jig mode (matches core/engine.py:generate_jig_at_y L4970-5230)
    double base_y = c_m.y - js.base_height;
    double wall = std::max(js.wall_thickness, 2.0);
    double base_thick = js.base_thickness;
    double angle_deg = js.pillar_angle_deg;
    double tan_ang = (angle_deg < 89.9) ? std::tan(std::clamp(angle_deg, 20.0, 89.9) * kPi / 180.0) : 1e9;

    double stopper_height = js.te_stopper_height;
    double stopper_back_x = c_m.x;
    if (te_curve.size() >= 2) {
        stopper_back_x = (stopper_height > 0.0) ? (te_curve.back().x + wall) : te_curve.back().x;
    }

    double min_chord = (cfg.chord_tip <= cfg.chord_root) ? cfg.chord_tip : cfg.chord_root;
    double spar_pos_min = (cfg.chord_tip <= cfg.chord_root) ? cfg.spar_pos_tip : cfg.spar_pos_root;
    double spar_x_min = min_chord * spar_pos_min / 100.0;
    double slot_center_x = c_m.x + (min_chord * 0.5 - spar_x_min);
    double slot1_x = slot_center_x - js.slot_interval * 0.5;
    double slot2_x = slot_center_x + js.slot_interval * 0.5;

    double front_pillar_left = (c_m.x - d_m * 0.5) - wall;
    if (d_f > 0.0) front_pillar_left = std::min(front_pillar_left, (c_f.x - d_f * 0.5) - wall);
    if (d_f2 > 0.0) front_pillar_left = std::min(front_pillar_left, (c_f2.x - d_f2 * 0.5) - wall);

    double slot1_left = slot1_x - js.slot_width * 0.5;
    double slot2_right = slot2_x + js.slot_width * 0.5;
    double base_start_x = res.is_joint_only
        ? (c_m.x - d_m * 0.5 - wall - 30.0)
        : std::min(front_pillar_left, slot1_left - wall);
    double base_end_x = res.is_joint_only
        ? (c_m.x + d_m * 0.5 + wall + 30.0)
        : std::max(stopper_back_x, slot2_right + wall);
    if (d_f2 > 0.0) base_end_x = std::max(base_end_x, c_f2.x + d_f2 * 0.5 + wall);

    Poly2D base_poly = make_box(base_start_x, base_y, base_end_x, base_y + base_thick);

    double main_depth_pct = std::clamp(js.main_spar_depth_pct, 5.0, 300.0);
    double rear_depth_pct = std::clamp(js.rear_spar_depth_pct, 5.0, 300.0);
    double align_depth_pct = std::clamp(js.align_spar_depth_pct, 5.0, 300.0);

    std::vector<Poly2D> pillars;
    std::vector<Poly2D> clearances;

    auto create_pillar = [&](Vec2 c, double d, double dv, double depth_pct) {
        if (dv <= 0.0) dv = d;
        double box_w = d + 2.0 * wall;
        double box_top_y = (c.y - dv * 0.5) + dv * (depth_pct / 100.0);
        double box_left = c.x - box_w * 0.5;
        double box_right = c.x + box_w * 0.5;

        double dy_down = box_top_y - (base_y + base_thick);
        double dx_down = (angle_deg < 89.9 && dy_down > 0.0) ? (dy_down / tan_ang) : 0.0;

        pillars.push_back({
            {box_left, box_top_y}, {box_right, box_top_y},
            {box_right + dx_down, base_y + base_thick}, {box_right + dx_down, base_y},
            {box_left - dx_down, base_y}, {box_left - dx_down, base_y + base_thick},
            {box_left, box_top_y}
        });

        double y_top = base_y + std::max(base_thick, 1000.0);
        double dy_up = y_top - box_top_y;
        double dx_up = (angle_deg < 89.9 && dy_up > 0.0) ? (dy_up / tan_ang) : 0.0;
        clearances.push_back({
            {box_left - dx_up, y_top}, {box_left, box_top_y}, {box_right, box_top_y},
            {box_right + dx_up, y_top}, {box_right + dx_up, y_top + 1000.0},
            {box_left - dx_up, y_top + 1000.0}, {box_left - dx_up, y_top}
        });
    };

    if (d_f > 0.0) create_pillar(c_f, d_f, d_f, align_depth_pct);
    if (d_f2 > 0.0) create_pillar(c_f2, d_f2, d_f2, align_depth_pct);
    if (d_m > 0.0) create_pillar(c_m, d_m, dv_m, main_depth_pct);
    if (d_r > 0.0) create_pillar(c_r, d_r, d_r, rear_depth_pct);
    for (const auto& dc : diag_capsules) {
        double bx0, by0, bx1, by1;
        poly_bounds(dc.poly, bx0, by0, bx1, by1);
        create_pillar({0.5 * (bx0 + bx1), 0.5 * (by0 + by1)}, bx1 - bx0, by1 - by0, rear_depth_pct);
    }

    if (te_curve.size() >= 2) {
        Poly2D te_block;
        te_block.push_back({te_curve.front().x, base_y});
        for (const auto& pt : te_curve) te_block.push_back(pt);
        te_block.push_back({te_curve.back().x, base_y});
        te_block.push_back({te_curve.front().x, base_y});
        pillars.push_back(std::move(te_block));

        double stopper_front_x = te_curve.back().x;
        double stopper_top_y = te_curve.back().y + stopper_height;
        if (stopper_height > 0.0) {
            pillars.push_back(make_box(stopper_front_x, base_y, stopper_back_x, stopper_top_y));
        }

        double y_top = base_y + std::max(base_thick, 1000.0);
        double dy_up_te = y_top - te_curve.front().y;
        double dx_up_te = (angle_deg < 89.9 && dy_up_te > 0.0) ? (dy_up_te / tan_ang) : 0.0;
        Poly2D te_clr;
        te_clr.push_back({te_curve.front().x - dx_up_te, y_top});
        for (const auto& pt : te_curve) te_clr.push_back(pt);
        if (stopper_height > 0.0) {
            double dy_s = y_top - stopper_top_y;
            double dx_s = (angle_deg < 89.9 && dy_s > 0.0) ? (dy_s / tan_ang) : 0.0;
            te_clr.push_back({stopper_front_x, stopper_top_y});
            te_clr.push_back({stopper_back_x, stopper_top_y});
            te_clr.push_back({stopper_back_x + dx_s, y_top});
        } else {
            double dy_r = y_top - te_curve.back().y;
            double dx_r = (angle_deg < 89.9 && dy_r > 0.0) ? (dy_r / tan_ang) : 0.0;
            te_clr.push_back({te_curve.back().x + dx_r, y_top});
        }
        te_clr.push_back({te_curve.front().x - dx_up_te, y_top});
        clearances.push_back(std::move(te_clr));
    }

    if (!clearances.empty()) {
        Poly2D trimmed_base = poly_difference_largest(base_poly, clearances);
        if (!trimmed_base.empty()) base_poly = std::move(trimmed_base);
    }

    std::vector<Poly2D> all_solid = pillars;
    all_solid.push_back(base_poly);
    auto unified = poly_union(all_solid);
    Poly2D frame;
    double best_a = 0.0;
    for (const auto& u : unified) {
        double a = poly_area(u);
        if (a > best_a) { best_a = a; frame = u; }
    }

    std::vector<Poly2D> spar_cuts;
    if (d_f > 0.0)  spar_cuts.push_back(make_box(c_f.x - d_f * 0.5, c_f.y - d_f * 0.5, c_f.x + d_f * 0.5, c_f.y + d_f * 3.0));
    if (d_f2 > 0.0) spar_cuts.push_back(make_box(c_f2.x - d_f2 * 0.5, c_f2.y - d_f2 * 0.5, c_f2.x + d_f2 * 0.5, c_f2.y + d_f2 * 3.0));
    if (d_m > 0.0)  spar_cuts.push_back(make_box(c_m.x - d_m * 0.5, c_m.y - dv_m * 0.5, c_m.x + d_m * 0.5, c_m.y + dv_m * 3.0));
    if (d_r > 0.0)  spar_cuts.push_back(make_box(c_r.x - d_r * 0.5, c_r.y - d_r * 0.5, c_r.x + d_r * 0.5, c_r.y + d_r * 3.0));
    for (const auto& dc : diag_capsules) {
        double bx0, by0, bx1, by1;
        poly_bounds(dc.poly, bx0, by0, bx1, by1);
        spar_cuts.push_back(make_diag_open_cutter(dc, by1 + 200.0));
    }

    if (!res.is_joint_only && js.slot_width > 0.1 && js.slot_depth > 0.1) {
        spar_cuts.push_back(make_box(slot1_x - js.slot_width * 0.5, base_y - 1.0, slot1_x + js.slot_width * 0.5, base_y + js.slot_depth));
        spar_cuts.push_back(make_box(slot2_x - js.slot_width * 0.5, base_y - 1.0, slot2_x + js.slot_width * 0.5, base_y + js.slot_depth));
    }

    res.outline = poly_difference_largest(frame, spar_cuts);

    double text_h = std::min(10.0, std::max(5.0, (base_thick - js.slot_depth) * 0.55));
    double text_x = base_start_x + 15.0;
    double text_y = base_y + js.slot_depth + (base_thick - js.slot_depth - text_h) * 0.5;
    res.engravings = generate_stroke_text(res.label, text_x, text_y, text_h);
    return res;
}

std::vector<JigResult> generate_all_jigs(const ProjectConfig& cfg, const JigSettings& js,
                                         RibEngine& engine) {
    std::vector<JigResult> out;
    out.reserve(js.y_positions.size());
    for (size_t i = 0; i < js.y_positions.size(); ++i) {
        out.push_back(generate_jig_at_y(cfg, js, engine, js.y_positions[i], static_cast<int>(i)));
    }
    return out;
}

}  // namespace winggen
