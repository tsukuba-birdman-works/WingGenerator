#include "winggen/pipe_cutline.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <limits>
#include <sstream>

namespace fs = std::filesystem;

namespace winggen {

namespace {

constexpr double kPi = 3.14159265358979323846;

using V3 = std::array<double, 3>;

V3 operator+(const V3& a, const V3& b) { return {a[0] + b[0], a[1] + b[1], a[2] + b[2]}; }
V3 operator-(const V3& a, const V3& b) { return {a[0] - b[0], a[1] - b[1], a[2] - b[2]}; }
V3 operator*(const V3& a, double s) { return {a[0] * s, a[1] * s, a[2] * s}; }

double dot3(const V3& a, const V3& b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }
V3 cross3(const V3& a, const V3& b) {
    return {
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0]
    };
}
double norm3(const V3& a) { return std::sqrt(dot3(a, a)); }
V3 unit3(const V3& a) {
    double L = norm3(a);
    return (L > 1e-12) ? (a * (1.0 / L)) : V3{0.0, 0.0, 1.0};
}

std::string fmt_num(double v) {
    char buf[48];
    std::snprintf(buf, sizeof(buf), "%.2f", v);
    std::string s = buf;
    while (s.find('.') != std::string::npos && (s.back() == '0' || s.back() == '.')) {
        char last = s.back();
        s.pop_back();
        if (last == '.') break;
    }
    return s;
}

std::string sanitize_filename(const std::string& s) {
    std::string out;
    out.reserve(s.size());
    for (char ch : s) {
        if (ch == '/' || ch == '\\' || ch == ':' || ch == '*' || ch == '?' ||
            ch == '"' || ch == '<' || ch == '>' || ch == '|' || ch == ' ') {
            out.push_back('_');
        } else {
            out.push_back(ch);
        }
    }
    return out.empty() ? "pipe_cutline" : out;
}

// Solve exact 3D ray-elliptical-cylinder intersection:
// Ray: R(s) = base + s * dir
// Cylinder: centered at end.origin, axis = end.axis, cross-section axes (e_h, e_v) with radii (dia_h/2, dia_v/2)
// take_larger = true for End A (exit from joining pipe A), false for End B (entry into joining pipe B)
double solve_ray_cylinder(const V3& base, const V3& dir,
                          const PipeJoinEnd3D& end,
                          bool take_larger,
                          double fallback_s) {
    double ah = std::max(end.dia_h * 0.5, 0.1);
    double av = std::max(end.dia_v * 0.5, 0.1);
    V3 d0 = base - end.origin;

    double x0 = dot3(d0, end.e_h);
    double dx = dot3(dir, end.e_h);
    double z0 = dot3(d0, end.e_v);
    double dz = dot3(dir, end.e_v);

    double inv_ah2 = 1.0 / (ah * ah);
    double inv_av2 = 1.0 / (av * av);

    double A = dx * dx * inv_ah2 + dz * dz * inv_av2;
    double B = 2.0 * (x0 * dx * inv_ah2 + z0 * dz * inv_av2);
    double C = x0 * x0 * inv_ah2 + z0 * z0 * inv_av2 - 1.0;

    if (A < 1e-12) return fallback_s;
    double disc = B * B - 4.0 * A * C;
    if (disc < 0.0) disc = 0.0;  // Grazing tangent contact: clamp smoothly
    double sq = std::sqrt(disc);
    double s1 = (-B - sq) / (2.0 * A);
    double s2 = (-B + sq) / (2.0 * A);
    return take_larger ? std::max(s1, s2) : std::min(s1, s2);
}

// Build orthonormal cross-section frame (e_h, e_v) for a circular joining pipe of axis w
void make_circular_frame(const V3& w, V3& e_h, V3& e_v) {
    V3 uw = unit3(w);
    V3 ref = (std::abs(dot3(uw, {0.0, 0.0, 1.0})) < 0.9) ? V3{0.0, 0.0, 1.0} : V3{1.0, 0.0, 0.0};
    e_h = unit3(cross3(uw, ref));
    e_v = unit3(cross3(uw, e_h));
}

void build_frame_and_axes(PipeCutlineResult& res, double b, double y_min, double y_max) {
    double x_f = b * kPi;
    double x_a = b * kPi * 0.5;
    double y_mid = 0.5 * (y_min + y_max);

    res.frame_lines = {
        { x_f, y_max,  x_f, y_min},
        { x_f, y_min, -x_f, y_min},
        {-x_f, y_min, -x_f, y_max},
        {-x_f, y_max,  x_f, y_max},
        { 0.0, y_min,  0.0, y_max},
        {-x_f - 30.0, y_mid, x_f, y_mid}  // 30 mm left reference protrusion (matches generator.go)
    };
    res.axis_lines = {
        { x_a, y_max,  x_a, y_min},
        {-x_a, y_min, -x_a, y_max}
    };
    res.y_min = y_min;
    res.y_max = y_max;
    res.width = 2.0 * x_f;
    res.height = y_max - y_min;
}

}  // namespace

PipeCutlineResult calculate_single_end_cutline(double cut_dia,
                                               double join_dia,
                                               double angle_deg,
                                               const std::string& label,
                                               double top_margin_mm) {
    PipeCutlineResult res;
    res.name = label.empty() ? (fmt_num(cut_dia) + "-" + fmt_num(join_dia) + "-" + fmt_num(angle_deg)) : label;
    res.double_ended = false;
    res.cut_diameter = cut_dia;
    res.join_dia_a = join_dia;
    res.angle_a_deg = angle_deg;

    if (cut_dia <= 0.0 || join_dia <= 0.0) {
        res.error_msg = "直径には 0 より大きい数値を入力してください";
        return res;
    }
    if (cut_dia > join_dia + 1e-6) {
        res.error_msg = "切削径は接合径以下にしてください (切削 <= 接合)";
        return res;
    }
    if (angle_deg <= 0.0 || angle_deg > 90.0 + 1e-6) {
        res.error_msg = "接合角度は 0度より大きく90度以下にしてください (0 < 角度 <= 90)";
        return res;
    }

    double a = join_dia * 0.5;
    double b = cut_dia * 0.5;
    double theta = std::clamp(angle_deg, 0.1, 90.0) * kPi / 180.0;
    double sin_t = std::sin(theta);
    double cos_t = std::cos(theta);
    constexpr double dt = 1e-2;

    auto eval_y = [&](double ang) -> double {
        double s = b * std::sin(ang);
        double rad = std::max(0.0, a * a - s * s);
        return (std::sqrt(rad) + b * cos_t * std::cos(ang)) / sin_t;
    };

    double x = 0.0, x_old = 0.0;
    double y1_old = eval_y(0.0 + kPi * 0.5);
    double y2_old = eval_y(0.0 - kPi * 0.5);
    double y_max = std::max(y1_old, y2_old);
    double y_min = std::min(y1_old, y2_old);

    while (x < kPi - 1e-9) {
        x = std::min(kPi, x + dt);
        double y1 = eval_y(x + kPi * 0.5);
        double y2 = eval_y(x - kPi * 0.5);
        res.cut_lines_a.push_back({-b * x_old, y1_old, -b * x, y1});
        res.cut_lines_a.push_back({ b * x_old, y2_old,  b * x, y2});
        y_max = std::max({y_max, y1, y2});
        y_min = std::min({y_min, y1, y2});
        x_old = x;
        y1_old = y1;
        y2_old = y2;
    }

    double y_top = y_max + std::max(5.0, top_margin_mm);
    build_frame_and_axes(res, b, y_min, y_top);
    res.min_wall_len_mm = y_top - y_max;
    res.max_wall_len_mm = y_top - y_min;

    std::string txt = (label.empty() ? "" : (label + " | ")) +
                      fmt_num(cut_dia) + " [mm] - " + fmt_num(join_dia) + " [mm] - " + fmt_num(angle_deg) + " [deg]";
    res.texts.push_back({0.0, y_top - 5.0, 2.5, txt});
    res.ok = true;
    return res;
}

PipeCutlineResult calculate_double_end_cutline(double cut_dia,
                                               double join_dia_a, double angle_a_deg,
                                               double join_dia_b, double angle_b_deg,
                                               double center_length_mm,
                                               double phase_deg,
                                               const std::string& label) {
    PipeCutlineResult res;
    res.name = label.empty()
                   ? (fmt_num(cut_dia) + "_L" + fmt_num(center_length_mm) + "_double")
                   : label;
    res.double_ended = true;
    res.cut_diameter = cut_dia;
    res.join_dia_a = join_dia_a;
    res.angle_a_deg = angle_a_deg;
    res.join_dia_b = join_dia_b;
    res.angle_b_deg = angle_b_deg;
    res.center_length_mm = center_length_mm;

    if (cut_dia <= 0.0 || join_dia_a <= 0.0 || join_dia_b <= 0.0) {
        res.error_msg = "直径には 0 より大きい数値を入力してください";
        return res;
    }
    if (cut_dia > join_dia_a + 1e-6 || cut_dia > join_dia_b + 1e-6) {
        res.error_msg = "切削径は両端の接合径以下にしてください (切削 <= 接合)";
        return res;
    }
    if (angle_a_deg <= 0.0 || angle_a_deg > 90.0 + 1e-6 ||
        angle_b_deg <= 0.0 || angle_b_deg > 90.0 + 1e-6) {
        res.error_msg = "接合角度は 0度より大きく90度以下にしてください";
        return res;
    }
    if (center_length_mm <= 1.0) {
        res.error_msg = "中心間長さ L は 1 mm より大きくしてください";
        return res;
    }

    double b = cut_dia * 0.5;
    double a_a = join_dia_a * 0.5;
    double a_b = join_dia_b * 0.5;
    double th_a = std::clamp(angle_a_deg, 0.1, 90.0) * kPi / 180.0;
    double th_b = std::clamp(angle_b_deg, 0.1, 90.0) * kPi / 180.0;
    double ph = phase_deg * kPi / 180.0;

    auto eval_a = [&](double phi) -> double {
        double c = b * std::cos(phi);
        double rad = std::max(0.0, a_a * a_a - c * c);
        return (std::sqrt(rad) + b * std::cos(th_a) * std::sin(phi)) / std::sin(th_a);
    };
    auto eval_b = [&](double phi) -> double {
        double pb = phi - ph;
        double c = b * std::cos(pb);
        double rad = std::max(0.0, a_b * a_b - c * c);
        return center_length_mm - (std::sqrt(rad) + b * std::cos(th_b) * std::sin(pb)) / std::sin(th_b);
    };

    constexpr int kSteps = 360;
    double y_min = std::numeric_limits<double>::infinity();
    double y_max = -std::numeric_limits<double>::infinity();
    double min_wall = std::numeric_limits<double>::infinity();
    double max_wall = -std::numeric_limits<double>::infinity();

    double prev_x = -b * kPi;
    double prev_ya = eval_a(-kPi);
    double prev_yb = eval_b(-kPi);
    y_min = std::min(y_min, prev_ya);
    y_max = std::max(y_max, prev_yb);
    min_wall = std::min(min_wall, prev_yb - prev_ya);
    max_wall = std::max(max_wall, prev_yb - prev_ya);

    for (int i = 1; i <= kSteps; ++i) {
        double phi = -kPi + (2.0 * kPi * i) / static_cast<double>(kSteps);
        double x = b * phi;
        double ya = eval_a(phi);
        double yb = eval_b(phi);
        res.cut_lines_a.push_back({prev_x, prev_ya, x, ya});
        res.cut_lines_b.push_back({prev_x, prev_yb, x, yb});
        y_min = std::min({y_min, ya, yb});
        y_max = std::max({y_max, ya, yb});
        min_wall = std::min(min_wall, yb - ya);
        max_wall = std::max(max_wall, yb - ya);
        prev_x = x;
        prev_ya = ya;
        prev_yb = yb;
    }

    if (y_max <= y_min + 0.5) {
        res.error_msg = "中心間長さが短すぎて両端のカットラインが交差しています";
        return res;
    }

    build_frame_and_axes(res, b, y_min, y_max);
    res.min_wall_len_mm = min_wall;
    res.max_wall_len_mm = max_wall;

    double y_mid = 0.5 * (y_min + y_max);
    std::string hdr = (label.empty() ? "Double-End" : label) +
                      " | D" + fmt_num(cut_dia) + " L=" + fmt_num(center_length_mm) + "mm";
    std::string sub = "A:D" + fmt_num(join_dia_a) + "/" + fmt_num(angle_a_deg) + "deg  "
                      "B:D" + fmt_num(join_dia_b) + "/" + fmt_num(angle_b_deg) + "deg";
    res.texts.push_back({0.0, y_mid + 3.0, 2.4, hdr});
    res.texts.push_back({0.0, y_mid - 3.0, 2.0, sub});
    res.ok = true;
    return res;
}

PipeCutlineResult calculate_pipe_cutline(const PipeCutPartSpec& spec) {
    if (!spec.use_3d_exact) {
        if (spec.double_ended) {
            return calculate_double_end_cutline(
                spec.cut_diameter,
                spec.join_dia_a, spec.angle_a_deg,
                spec.join_dia_b, spec.angle_b_deg,
                spec.center_length_mm, spec.phase_deg, spec.name);
        }
        return calculate_single_end_cutline(
            spec.cut_diameter, spec.join_dia_a, spec.angle_a_deg,
            spec.name, spec.single_end_margin_mm);
    }

    // Exact 3D ray-cylinder intersection for wing pipes (handles eccentric offsets, elliptical main spar, 3D skew)
    PipeCutlineResult res;
    res.name = spec.name;
    res.double_ended = spec.double_ended;
    res.cut_diameter = spec.cut_diameter;
    res.join_dia_a = spec.join_dia_a;
    res.angle_a_deg = spec.angle_a_deg;
    res.join_dia_b = spec.join_dia_b;
    res.angle_b_deg = spec.angle_b_deg;

    V3 dv = spec.p_b - spec.p_a;
    double L = norm3(dv);
    if (L < 1.0 || spec.cut_diameter <= 0.0) {
        res.error_msg = "パイプ長さまたは直径が無効です";
        return res;
    }
    res.center_length_mm = L;
    V3 d = dv * (1.0 / L);
    double b = spec.cut_diameter * 0.5;

    // Construct circumferential frame (u, v) perpendicular to d, with v in plane of (d, end_a.axis)
    V3 wa = spec.end_a.enabled ? unit3(spec.end_a.axis) : V3{0.0, 1.0, 0.0};
    V3 u = cross3(d, wa);
    if (norm3(u) < 1e-6) {
        V3 ref = (std::abs(dot3(d, {0.0, 0.0, 1.0})) < 0.9) ? V3{0.0, 0.0, 1.0} : V3{1.0, 0.0, 0.0};
        u = cross3(d, ref);
    }
    u = unit3(u);
    V3 v = unit3(cross3(u, d));

    constexpr int kSteps = 360;
    double y_min = std::numeric_limits<double>::infinity();
    double y_max = -std::numeric_limits<double>::infinity();
    double min_wall = std::numeric_limits<double>::infinity();
    double max_wall = -std::numeric_limits<double>::infinity();

    auto sample_sa = [&](double phi) -> double {
        if (!spec.end_a.enabled) return 0.0;
        V3 base = spec.p_a + u * (b * std::cos(phi)) + v * (b * std::sin(phi));
        return solve_ray_cylinder(base, d, spec.end_a, /*take_larger=*/true, 0.0);
    };
    auto sample_sb = [&](double phi) -> double {
        if (!spec.end_b.enabled) return L;
        V3 base = spec.p_a + u * (b * std::cos(phi)) + v * (b * std::sin(phi));
        return solve_ray_cylinder(base, d, spec.end_b, /*take_larger=*/false, L);
    };

    double prev_x = -b * kPi;
    double prev_ya = sample_sa(-kPi);
    double prev_yb = spec.double_ended ? sample_sb(-kPi) : L;
    y_min = std::min(y_min, prev_ya);
    y_max = std::max(y_max, spec.double_ended ? prev_yb : prev_ya);
    min_wall = std::min(min_wall, prev_yb - prev_ya);
    max_wall = std::max(max_wall, prev_yb - prev_ya);

    for (int i = 1; i <= kSteps; ++i) {
        double phi = -kPi + (2.0 * kPi * i) / static_cast<double>(kSteps);
        double x = b * phi;
        double ya = sample_sa(phi);
        double yb = spec.double_ended ? sample_sb(phi) : L;
        res.cut_lines_a.push_back({prev_x, prev_ya, x, ya});
        if (spec.double_ended) {
            res.cut_lines_b.push_back({prev_x, prev_yb, x, yb});
            y_max = std::max(y_max, yb);
            min_wall = std::min(min_wall, yb - ya);
            max_wall = std::max(max_wall, yb - ya);
        } else {
            y_max = std::max(y_max, ya);
        }
        y_min = std::min(y_min, ya);
        prev_x = x;
        prev_ya = ya;
        prev_yb = yb;
    }

    if (!spec.double_ended) {
        double shift_y = -y_min;
        for (auto& l : res.cut_lines_a) { l.y1 += shift_y; l.y2 += shift_y; }
        y_max += shift_y;
        y_min = 0.0;
        double y_top = y_max + std::max(5.0, spec.single_end_margin_mm);
        build_frame_and_axes(res, b, y_min, y_top);
        res.min_wall_len_mm = y_top - y_max;
        res.max_wall_len_mm = y_top - y_min;
        std::string txt = spec.name + " | D" + fmt_num(spec.cut_diameter) +
                          " - D" + fmt_num(spec.join_dia_a) + " - " + fmt_num(spec.angle_a_deg) + "deg";
        res.texts.push_back({0.0, y_top - 5.0, 2.4, txt});
    } else {
        // Normalize bottom of template to Y=0 for tidy printing/CAD layout
        double shift_y = -y_min;
        for (auto& l : res.cut_lines_a) { l.y1 += shift_y; l.y2 += shift_y; }
        for (auto& l : res.cut_lines_b) { l.y1 += shift_y; l.y2 += shift_y; }
        y_max += shift_y;
        y_min = 0.0;

        build_frame_and_axes(res, b, y_min, y_max);
        res.min_wall_len_mm = min_wall;
        res.max_wall_len_mm = max_wall;

        double y_mid = 0.5 * (y_min + y_max);
        std::string hdr = spec.name + " | D" + fmt_num(spec.cut_diameter) +
                          " L=" + fmt_num(L) + "mm (wall " + fmt_num(min_wall) + "~" + fmt_num(max_wall) + ")";
        std::string sub = "A:" + spec.end_a.target_name + "(D" + fmt_num(spec.join_dia_a) + "/" + fmt_num(spec.angle_a_deg) + "deg)  "
                          "B:" + spec.end_b.target_name + "(D" + fmt_num(spec.join_dia_b) + "/" + fmt_num(spec.angle_b_deg) + "deg)";
        res.texts.push_back({0.0, y_mid + 3.0, 2.4, hdr});
        res.texts.push_back({0.0, y_mid - 3.0, 2.0, sub});
    }

    res.ok = true;
    return res;
}

std::vector<PipeCutPartSpec> extract_wing_pipe_parts(const ProjectConfig& cfg,
                                                     const std::vector<RibResult>& ribs) {
    std::vector<PipeCutPartSpec> out;
    if (cfg.y_positions.size() < 2) return out;

    double y_min = cfg.y_positions.front();
    double y_max = cfg.y_positions.back();
    if (y_min > y_max) std::swap(y_min, y_max);
    bool center = is_center_wing(cfg.wing_type);

    Mat2 R_spar_3d = Mat2::rotation_deg(-cfg.base_aoa);
    bool has_rear_cfg = (cfg.rear_spar_dia > 0.0 && cfg.rear_spar_dx_root && cfg.rear_spar_dx_tip &&
                         cfg.rear_spar_dy_root && cfg.rear_spar_dy_tip);

    auto rear_xz_at = [&](double y) -> std::pair<double, double> {
        if (has_rear_cfg) {
            double ty = 0.0;
            if (center) {
                double hs = cfg.wing_span > 0.0 ? cfg.wing_span * 0.5 : 1.0;
                ty = std::clamp(std::abs(y) / hs, 0.0, 1.0);
            } else if (cfg.wing_span > 0.0) {
                ty = std::clamp(y / cfg.wing_span, 0.0, 1.0);
            }
            double rdx = *cfg.rear_spar_dx_root * (1.0 - ty) + *cfg.rear_spar_dx_tip * ty;
            double rdy = *cfg.rear_spar_dy_root * (1.0 - ty) + *cfg.rear_spar_dy_tip * ty;
            Vec2 v = R_spar_3d.apply_vec({rdx, rdy});
            return {v.x, v.y};
        }
        if (ribs.size() >= 2 && !ribs.front().hole_r.empty() && !ribs.back().hole_r.empty()) {
            double t = (std::abs(y_max - y_min) > 1e-6) ? std::clamp((y - y_min) / (y_max - y_min), 0.0, 1.0) : 0.0;
            double x0 = ribs.front().c_r.x - ribs.front().c_m.x;
            double z0 = ribs.front().c_r.y - ribs.front().c_m.y;
            double x1 = ribs.back().c_r.x - ribs.back().c_m.x;
            double z1 = ribs.back().c_r.y - ribs.back().c_m.y;
            return {x0 * (1.0 - t) + x1 * t, z0 * (1.0 - t) + z1 * t};
        }
        return {200.0, 0.0};
    };

    // Rear spar axis unit vector at span y
    auto rear_axis_at = [&](double y) -> V3 {
        double y0 = std::max(y_min, y - 50.0);
        double y1 = std::min(y_max, y + 50.0);
        if (std::abs(y1 - y0) < 1.0) { y0 = y_min; y1 = y_max; }
        auto [x0, z0] = rear_xz_at(y0);
        auto [x1, z1] = rear_xz_at(y1);
        return unit3({x1 - x0, y1 - y0, z1 - z0});
    };

    auto angle_between_axes_deg = [](const V3& a, const V3& b) -> double {
        double c = std::clamp(std::abs(dot3(unit3(a), unit3(b))), 0.0, 1.0);
        return std::clamp(std::acos(c) * 180.0 / kPi, 1.0, 90.0);
    };

    auto make_main_spar_end = [&](double y, const V3& pipe_dir) -> PipeJoinEnd3D {
        auto [dh, dv] = get_main_spar_dia_at_y(cfg, y);
        if (dv <= 0.0) dv = dh;
        PipeJoinEnd3D e;
        e.enabled = (dh > 0.0);
        e.target_name = "MainSpar";
        e.origin = {0.0, y, 0.0};
        e.axis = {0.0, 1.0, 0.0};
        e.e_h = {1.0, 0.0, 0.0};
        e.e_v = {0.0, 0.0, 1.0};
        e.dia_h = dh;
        e.dia_v = dv;
        e.angle_deg = angle_between_axes_deg(pipe_dir, e.axis);
        return e;
    };

    auto make_rear_spar_end = [&](double y, const V3& pipe_dir) -> PipeJoinEnd3D {
        auto [rx, rz] = rear_xz_at(y);
        V3 rax = rear_axis_at(y);
        PipeJoinEnd3D e;
        e.enabled = (cfg.rear_spar_dia > 0.0);
        e.target_name = "RearSpar";
        e.origin = {rx, y, rz};
        e.axis = rax;
        make_circular_frame(rax, e.e_h, e.e_v);
        e.dia_h = cfg.rear_spar_dia;
        e.dia_v = cfg.rear_spar_dia;
        e.angle_deg = angle_between_axes_deg(pipe_dir, e.axis);
        return e;
    };

    // 1. Connectors (V-Shape Upper/Lower & Y-Shape Main/Branch) -> Double-Ended!
    if (cfg.rear_spar_dia > 0.0) {
        double r_conn = cfg.rear_spar_dia * 0.5;
        auto eff_conns = get_effective_connectors(cfg);
        for (size_t ci = 0; ci < eff_conns.size(); ++ci) {
            const auto& cn = eff_conns[ci];
            std::string ct_low = cn.type;
            std::transform(ct_low.begin(), ct_low.end(), ct_low.begin(),
                           [](unsigned char ch) { return static_cast<char>(std::tolower(ch)); });
            bool is_v = (!ct_low.empty() && ct_low[0] == 'v');

            auto push_conn = [&](const std::string& suffix, const V3& pa, const V3& pb,
                                 const PipeJoinEnd3D& ea, const PipeJoinEnd3D& eb) {
                PipeCutPartSpec sp;
                sp.name = "Conn_" + std::to_string(ci + 1) + "_" + suffix + "_Y" + fmt_num(cn.y);
                sp.category = "Connector";
                sp.cut_diameter = cfg.rear_spar_dia;
                sp.double_ended = true;
                sp.use_3d_exact = true;
                sp.p_a = pa;
                sp.p_b = pb;
                sp.end_a = ea;
                sp.end_b = eb;
                sp.join_dia_a = std::max(ea.dia_h, ea.dia_v);
                sp.angle_a_deg = ea.angle_deg;
                sp.join_dia_b = std::max(eb.dia_h, eb.dia_v);
                sp.angle_b_deg = eb.angle_deg;
                sp.center_length_mm = norm3(pb - pa);
                out.push_back(std::move(sp));
            };

            if (is_v) {
                bool inner_goes_up = !(ct_low.find("root-down") != std::string::npos ||
                                       ct_low.find("in-down") != std::string::npos ||
                                       ct_low.find("out-up") != std::string::npos);
                double y_inner = cn.is_neg_side ? (cn.y + r_conn) : (cn.y - r_conn);
                double y_outer = cn.is_neg_side ? (cn.y - r_conn) : (cn.y + r_conn);
                double y_up = inner_goes_up ? y_inner : y_outer;
                double y_dn = inner_goes_up ? y_outer : y_inner;

                auto [dh_u, dv_u] = get_main_spar_dia_at_y(cfg, y_up);
                double h_u = (dv_u > 0.0) ? dv_u : dh_u;
                auto [rx_u, rz_u] = rear_xz_at(y_up);
                V3 p_r_up = {rx_u, y_up, rz_u};
                V3 p_e_up = {0.0, y_up, h_u * 0.5 - r_conn};
                V3 dir_up = unit3(p_e_up - p_r_up);
                push_conn("V_Up", p_r_up, p_e_up,
                          make_rear_spar_end(y_up, dir_up),
                          make_main_spar_end(y_up, dir_up));

                auto [dh_d, dv_d] = get_main_spar_dia_at_y(cfg, y_dn);
                double h_d = (dv_d > 0.0) ? dv_d : dh_d;
                auto [rx_d, rz_d] = rear_xz_at(y_dn);
                V3 p_r_dn = {rx_d, y_dn, rz_d};
                V3 p_e_dn = {0.0, y_dn, -h_d * 0.5 + r_conn};
                V3 dir_dn = unit3(p_e_dn - p_r_dn);
                push_conn("V_Dn", p_r_dn, p_e_dn,
                          make_rear_spar_end(y_dn, dir_dn),
                          make_main_spar_end(y_dn, dir_dn));
            } else {
                // Y-Shape: Lower runs RearSpar -> MainSpar Bottom; Upper runs LowerMid -> MainSpar Top
                auto [dh_c, dv_c] = get_main_spar_dia_at_y(cfg, cn.y);
                double h_c = (dv_c > 0.0) ? dv_c : dh_c;
                auto [rx_c, rz_c] = rear_xz_at(cn.y);
                V3 p_r = {rx_c, cn.y, rz_c};
                V3 p_e_dn = {0.0, cn.y, -h_c * 0.5 + r_conn};
                V3 p_e_up = {0.0, cn.y,  h_c * 0.5 - r_conn};
                V3 p_mid  = (p_r + p_e_dn) * 0.5;

                V3 dir_dn = unit3(p_e_dn - p_r);
                push_conn("Y_Low", p_r, p_e_dn,
                          make_rear_spar_end(cn.y, dir_dn),
                          make_main_spar_end(cn.y, dir_dn));

                V3 dir_up = unit3(p_e_up - p_mid);
                PipeJoinEnd3D e_mid;
                e_mid.enabled = true;
                e_mid.target_name = "Y_Low";
                e_mid.origin = p_mid;
                e_mid.axis = dir_dn;
                make_circular_frame(dir_dn, e_mid.e_h, e_mid.e_v);
                e_mid.dia_h = cfg.rear_spar_dia;
                e_mid.dia_v = cfg.rear_spar_dia;
                e_mid.angle_deg = angle_between_axes_deg(dir_up, dir_dn);
                push_conn("Y_Up", p_mid, p_e_up,
                          e_mid,
                          make_main_spar_end(cn.y, dir_up));
            }
        }
    }

    // 2. Diagonal Spars (斜めコネクタ) -> Double-Ended (MainSpar OUTER surface @ y_main <-> RearSpar @ y_rear)
    // Matches core/export_3d.py _generate_diag_spar_meshes L965-975 exactly.
    if (cfg.rear_spar_dia > 0.0) {
        auto diags = get_effective_diag_spars(cfg);
        for (size_t di = 0; di < diags.size(); ++di) {
            const auto& d = diags[di];
            auto [rx, rz] = rear_xz_at(d.y_rear);
            V3 p_m = {0.0, d.y_main, 0.0};
            V3 p_r = {rx, d.y_rear, rz};
            double dist_xz = std::hypot(p_r[0], p_r[2]);
            V3 u_xz = (dist_xz > 1e-6) ? V3{p_r[0] / dist_xz, 0.0, p_r[2] / dist_xz} : V3{1.0, 0.0, 0.0};
            auto [dh_m, _dv_m] = get_main_spar_dia_at_y(cfg, d.y_main);
            double r_main_m = std::max(dh_m * 0.5, 0.0);

            V3 pa = p_m + u_xz * r_main_m;  // MainSpar outer surface at y_main
            V3 pb = p_r;                    // RearSpar center at y_rear
            V3 dir = unit3(pb - pa);

            PipeCutPartSpec sp;
            sp.name = "DiagSpar_" + std::to_string(di + 1) + "_Y" + fmt_num(d.y_main) + "-" + fmt_num(d.y_rear);
            sp.category = "DiagSpar";
            sp.cut_diameter = cfg.rear_spar_dia;
            sp.double_ended = true;
            sp.use_3d_exact = true;
            sp.p_a = pa;
            sp.p_b = pb;
            sp.end_a = make_main_spar_end(d.y_main, dir);
            sp.end_b = make_rear_spar_end(d.y_rear, dir);
            sp.join_dia_a = std::max(sp.end_a.dia_h, sp.end_a.dia_v);
            sp.angle_a_deg = sp.end_a.angle_deg;
            sp.join_dia_b = std::max(sp.end_b.dia_h, sp.end_b.dia_v);
            sp.angle_b_deg = sp.end_b.angle_deg;
            sp.center_length_mm = norm3(pb - pa);
            out.push_back(std::move(sp));
        }
    }

    // 3. Rear Spar -> Main Spar junctions:
    //    (a) Explicit cutoff (rear_spar_cutoff_act == true): double-ended diagonal cutoff segment.
    //    (b) Tapered/sloped rear spar (rear_spar_cutoff_act == false, e.g. 27_4.json) whose centerline
    //        enters/meets the Main Spar outer surface: single-ended cutline at the Main Spar junction.
    if (cfg.rear_spar_dia > 0.0 && (has_rear_cfg || (!ribs.empty() && !ribs.front().hole_r.empty()))) {
        if (cfg.rear_spar_cutoff_act && cfg.rear_spar_main_conn > cfg.rear_spar_cutoff_start + 1e-3) {
            std::vector<double> sides = center ? std::vector<double>{1.0, -1.0} : std::vector<double>{1.0};
            for (size_t si = 0; si < sides.size(); ++si) {
                double sgn_y = sides[si];
                double yc0 = sgn_y * cfg.rear_spar_cutoff_start;
                double yc1 = sgn_y * cfg.rear_spar_main_conn;
                auto [rx0, rz0] = rear_xz_at(yc0);
                double norm_xz = std::hypot(rx0, rz0);
                auto [dh_cn, _dv_cn] = get_main_spar_dia_at_y(cfg, yc1);
                double r_main_cn = std::max(dh_cn * 0.5, 0.0);
                double x_cn = (norm_xz > 1e-6) ? (rx0 / norm_xz * r_main_cn) : r_main_cn;
                double z_cn = (norm_xz > 1e-6) ? (rz0 / norm_xz * r_main_cn) : 0.0;

                V3 p_cutoff = {rx0, yc0, rz0};
                V3 p_conn   = {x_cn, yc1, z_cn};
                V3 dir = unit3(p_conn - p_cutoff);

                PipeCutPartSpec sp;
                sp.name = "RearSpar_Cutoff_Y" + fmt_num(yc0) + "-" + fmt_num(yc1);
                sp.category = "RearSpar";
                sp.cut_diameter = cfg.rear_spar_dia;
                sp.double_ended = true;
                sp.use_3d_exact = true;
                sp.p_a = p_cutoff;  // End A = junction with straight RearSpar at y_cutoff_start
                sp.p_b = p_conn;    // End B = junction with MainSpar outer surface at y_main_conn
                sp.end_a = make_rear_spar_end(yc0, dir);
                sp.end_b = make_main_spar_end(yc1, dir);
                sp.join_dia_a = std::max(sp.end_a.dia_h, sp.end_a.dia_v);
                sp.angle_a_deg = sp.end_a.angle_deg;
                sp.join_dia_b = std::max(sp.end_b.dia_h, sp.end_b.dia_v);
                sp.angle_b_deg = sp.end_b.angle_deg;
                sp.center_length_mm = norm3(p_conn - p_cutoff);
                out.push_back(std::move(sp));
            }
        } else {
            // Check if sloped rear spar enters/touches the Main Spar outer surface at either end
            auto ellipse_norm2 = [&](double y, double x, double z) -> double {
                auto [dh, dv] = get_main_spar_dia_at_y(cfg, y);
                if (dv <= 0.0) dv = dh;
                double rh = std::max(dh * 0.5, 0.5);
                double rv = std::max(dv * 0.5, 0.5);
                return (x * x) / (rh * rh) + (z * z) / (rv * rv);
            };

            auto check_sloped_segment = [&](double ya, double yb) {
                auto [xa, za] = rear_xz_at(ya);
                auto [xb, zb] = rear_xz_at(yb);
                double na = ellipse_norm2(ya, xa, za);
                double nb = ellipse_norm2(yb, xb, zb);
                // Require one end clearly outside Main Spar and the other inside/touching (<= 1.05)
                bool a_in = (na <= 1.05);
                bool b_in = (nb <= 1.05);
                if (a_in == b_in) return;

                double y_out = b_in ? ya : yb;
                double y_in  = b_in ? yb : ya;
                // Bisect for exact Main Spar outer surface crossing (ellipse_norm2 == 1.0)
                double lo = 0.0, hi = 1.0;
                for (int it = 0; it < 48; ++it) {
                    double mid = 0.5 * (lo + hi);
                    double ym = y_out + mid * (y_in - y_out);
                    auto [xm, zm] = rear_xz_at(ym);
                    if (ellipse_norm2(ym, xm, zm) > 1.0) lo = mid;
                    else hi = mid;
                }
                double t_hit = 0.5 * (lo + hi);
                double y_hit = y_out + t_hit * (y_in - y_out);
                auto [xh, zh] = rear_xz_at(y_hit);
                auto [xo, zo] = rear_xz_at(y_out);

                V3 p_hit = {xh, y_hit, zh};
                V3 p_out = {xo, y_out, zo};
                V3 dir = unit3(p_out - p_hit);  // Points outward from Main Spar along rear spar

                PipeCutPartSpec sp;
                sp.name = "RearSpar_MainConn_Y" + fmt_num(y_hit);
                sp.category = "RearSpar";
                sp.cut_diameter = cfg.rear_spar_dia;
                sp.double_ended = false;
                sp.use_3d_exact = true;
                sp.p_a = p_hit;  // End A = Main Spar junction
                sp.p_b = p_out;  // Outer flat end
                sp.end_a = make_main_spar_end(y_hit, dir);
                sp.join_dia_a = std::max(sp.end_a.dia_h, sp.end_a.dia_v);
                sp.angle_a_deg = sp.end_a.angle_deg;
                sp.center_length_mm = norm3(p_out - p_hit);
                out.push_back(std::move(sp));
            };

            if (center) {
                check_sloped_segment(0.0, y_max);
                check_sloped_segment(0.0, y_min);
            } else {
                check_sloped_segment(y_min, y_max);
            }
        }
    }

    return out;
}

namespace {

void write_dxf_header(std::ostringstream& d) {
    d << "0\nSECTION\n2\nHEADER\n"
      << "9\n$INSUNITS\n70\n4\n"
      << "0\nENDSEC\n"
      << "0\nSECTION\n2\nTABLES\n"
      << "0\nTABLE\n2\nLAYER\n70\n4\n"
      << "0\nLAYER\n2\nCUTLINE\n70\n0\n62\n4\n6\nCONTINUOUS\n"
      << "0\nLAYER\n2\nFRAME\n70\n0\n62\n7\n6\nCONTINUOUS\n"
      << "0\nLAYER\n2\nAXIS\n70\n0\n62\n2\n6\nCONTINUOUS\n"
      << "0\nLAYER\n2\nTEXT\n70\n0\n62\n3\n6\nCONTINUOUS\n"
      << "0\nENDTAB\n"
      << "0\nENDSEC\n"
      << "0\nSECTION\n2\nENTITIES\n";
}

void write_dxf_line(std::ostringstream& d, const char* layer,
                    double x1, double y1, double x2, double y2) {
    d << "0\nLINE\n8\n" << layer << "\n"
      << "10\n" << std::fixed << std::setprecision(4) << x1 << "\n"
      << "20\n" << y1 << "\n30\n0.0\n"
      << "11\n" << x2 << "\n"
      << "21\n" << y2 << "\n31\n0.0\n";
}

void write_dxf_text(std::ostringstream& d, const char* layer,
                    double x, double y, double h, const std::string& content) {
    d << "0\nTEXT\n8\n" << layer << "\n"
      << "10\n" << std::fixed << std::setprecision(4) << x << "\n"
      << "20\n" << y << "\n30\n0.0\n"
      << "40\n" << h << "\n"
      << "1\n" << content << "\n"
      << "72\n1\n"
      << "11\n" << x << "\n"
      << "21\n" << y << "\n31\n0.0\n"
      << "73\n2\n";
}

void write_cutline_entities(std::ostringstream& d, const PipeCutlineResult& res, double ox, double oy) {
    for (const auto& l : res.cut_lines_a) {
        write_dxf_line(d, "CUTLINE", l.x1 + ox, l.y1 + oy, l.x2 + ox, l.y2 + oy);
    }
    for (const auto& l : res.cut_lines_b) {
        write_dxf_line(d, "CUTLINE", l.x1 + ox, l.y1 + oy, l.x2 + ox, l.y2 + oy);
    }
    for (const auto& l : res.frame_lines) {
        write_dxf_line(d, "FRAME", l.x1 + ox, l.y1 + oy, l.x2 + ox, l.y2 + oy);
    }
    for (const auto& l : res.axis_lines) {
        write_dxf_line(d, "AXIS", l.x1 + ox, l.y1 + oy, l.x2 + ox, l.y2 + oy);
    }
    for (const auto& t : res.texts) {
        write_dxf_text(d, "TEXT", t.x + ox, t.y + oy, t.height, t.content);
    }
}

}  // namespace

PipeCutlineResult scale_pipe_cutline_result(const PipeCutlineResult& src,
                                            double scale_x,
                                            double scale_y) {
    PipeCutlineResult out = src;
    double sx = std::clamp(scale_x, 0.1, 10.0);
    double sy = std::clamp(scale_y, 0.1, 10.0);
    if (!out.ok || (std::abs(sx - 1.0) < 1e-9 && std::abs(sy - 1.0) < 1e-9)) {
        return out;
    }
    auto scale_segs = [&](std::vector<PipeCutSegment2D>& segs) {
        for (auto& s : segs) {
            s.x1 *= sx; s.y1 *= sy;
            s.x2 *= sx; s.y2 *= sy;
        }
    };
    scale_segs(out.cut_lines_a);
    scale_segs(out.cut_lines_b);
    scale_segs(out.frame_lines);
    scale_segs(out.axis_lines);
    for (auto& t : out.texts) {
        t.x *= sx;
        t.y *= sy;
    }
    out.y_min *= sy;
    out.y_max *= sy;
    out.width *= sx;
    out.height *= sy;
    out.min_wall_len_mm *= sy;
    out.max_wall_len_mm *= sy;
    return out;
}

std::string generate_pipe_cutline_dxf_string(const PipeCutlineResult& res) {
    if (!res.ok) return "";
    std::ostringstream d;
    write_dxf_header(d);
    write_cutline_entities(d, res, 0.0, 0.0);
    d << "0\nENDSEC\n0\nEOF\n";
    return d.str();
}

bool export_pipe_cutline_dxf(const std::string& filepath, const PipeCutlineResult& res) {
    std::string content = generate_pipe_cutline_dxf_string(res);
    if (content.empty()) return false;
    std::ofstream ofs(filepath);
    if (!ofs.is_open()) return false;
    ofs << content;
    return ofs.good();
}

bool export_all_pipe_cutlines_dxf(const std::string& filepath,
                                  const std::vector<PipeCutlineResult>& results) {
    std::ostringstream d;
    write_dxf_header(d);

    double cur_x = 0.0;
    double cur_y = 0.0;
    double row_h = 0.0;
    constexpr double kGapX = 45.0;  // Includes 30mm left reference protrusion clearance
    constexpr double kGapY = 20.0;
    constexpr double kMaxRowW = 260.0;  // Fits comfortably across A4 landscape sheets

    int written = 0;
    for (const auto& r : results) {
        if (!r.ok) continue;
        double item_w = r.width + 30.0;
        if (cur_x > 1e-3 && cur_x + item_w > kMaxRowW) {
            cur_x = 0.0;
            cur_y -= (row_h + kGapY);
            row_h = 0.0;
        }
        double ox = cur_x + r.width * 0.5 + 30.0;
        double oy = cur_y - r.y_max;
        write_cutline_entities(d, r, ox, oy);
        cur_x += item_w + kGapX;
        row_h = std::max(row_h, r.height);
        ++written;
    }

    if (written == 0) return false;
    d << "0\nENDSEC\n0\nEOF\n";
    std::ofstream ofs(filepath);
    if (!ofs.is_open()) return false;
    ofs << d.str();
    return ofs.good();
}

int export_pipe_cutlines_dir(const std::string& out_dir,
                             const std::string& prefix,
                             const std::vector<PipeCutlineResult>& results) {
    std::error_code ec;
    fs::create_directories(out_dir, ec);
    int cnt = 0;
    for (const auto& r : results) {
        if (!r.ok) continue;
        std::string fname = (prefix.empty() ? "" : (prefix + "_")) + sanitize_filename(r.name) + ".dxf";
        fs::path full = fs::path(out_dir) / fname;
        if (export_pipe_cutline_dxf(full.string(), r)) ++cnt;
    }
    return cnt;
}

namespace {

constexpr double kMmToPt = 72.0 / 25.4;

std::string pdf_escape_ascii(const std::string& s) {
    std::string out;
    out.reserve(s.size());
    for (unsigned char ch : s) {
        if (ch < 32 || ch > 126) continue;  // Helvetica standard WinAnsi ASCII
        if (ch == '(' || ch == ')' || ch == '\\') out.push_back('\\');
        out.push_back(static_cast<char>(ch));
    }
    return out;
}

// Clip a 2D segment to horizontal band [y_lo, y_hi] in template coordinates
bool clip_segment_y(PipeCutSegment2D s, double y_lo, double y_hi, PipeCutSegment2D& out) {
    double y1 = s.y1, y2 = s.y2;
    double x1 = s.x1, x2 = s.x2;
    if ((y1 < y_lo && y2 < y_lo) || (y1 > y_hi && y2 > y_hi)) return false;
    double dy = y2 - y1;
    if (std::abs(dy) > 1e-12) {
        if (y1 < y_lo) { double t = (y_lo - y1) / dy; x1 += t * (x2 - x1); y1 = y_lo; }
        else if (y1 > y_hi) { double t = (y_hi - y1) / dy; x1 += t * (x2 - x1); y1 = y_hi; }
        dy = y2 - y1;
        if (std::abs(dy) > 1e-12) {
            if (y2 < y_lo) { double t = (y_lo - y1) / dy; x2 = x1 + t * (x2 - x1); y2 = y_lo; }
            else if (y2 > y_hi) { double t = (y_hi - y1) / dy; x2 = x1 + t * (x2 - x1); y2 = y_hi; }
        }
    }
    if (y1 < y_lo - 1e-6 || y1 > y_hi + 1e-6 || y2 < y_lo - 1e-6 || y2 > y_hi + 1e-6) return false;
    out = {x1, y1, x2, y2};
    return true;
}

struct PdfTileItem {
    const PipeCutlineResult* res = nullptr;
    double x_lo = 0.0;
    double x_hi = 0.0;
    double y_lo = 0.0;
    double y_hi = 0.0;
    int tile_idx = 0;      // 1-based when tiled, 0 when untiled
    int tile_total = 0;
    bool has_bottom_splice = false;
    bool has_top_splice = false;
    double splice_bot_y = 0.0;
    double splice_top_y = 0.0;
};

struct PdfPlacedItem {
    PdfTileItem item;
    double page_x = 0.0;   // bottom-left of placed box in mm
    double page_y = 0.0;
    bool rot90 = false;    // false: (w=dx, h=dy), true: 90 deg CCW (w=dy, h=dx)
};

struct PdfPageLayout {
    double cur_x = 0.0;
    double cur_y = 0.0;
    double row_h = 0.0;
    std::vector<PdfPlacedItem> placed;
};

}  // namespace

int export_pipe_cutlines_pdf(const std::string& filepath,
                             const std::vector<PipeCutlineResult>& results,
                             const PipePdfExportOptions& opt,
                             std::string* err_out) {
    double sx = std::clamp(opt.scale_x, 0.1, 10.0);
    double sy = std::clamp(opt.scale_y, 0.1, 10.0);
    std::vector<PipeCutlineResult> scaled_storage;
    scaled_storage.reserve(results.size());
    std::vector<const PipeCutlineResult*> valid;
    for (const auto& r : results) {
        if (!r.ok) continue;
        scaled_storage.push_back(scale_pipe_cutline_result(r, sx, sy));
    }
    for (const auto& r : scaled_storage) valid.push_back(&r);
    if (valid.empty()) {
        if (err_out) *err_out = "出力可能なパイプ展開図がありません";
        return 0;
    }

    double base_w = std::max(opt.paper_w_mm, 50.0);
    double base_h = std::max(opt.paper_h_mm, 50.0);
    double short_s = std::min(base_w, base_h);
    double long_s  = std::max(base_w, base_h);

    bool landscape = false;
    if (opt.orientation == 2) {
        landscape = true;
    } else if (opt.orientation == 1) {
        landscape = false;
    } else {
        // Auto orientation: Portrait maximizes vertical length for tall wrap templates
        landscape = false;
    }
    double page_w = landscape ? long_s : short_s;
    double page_h = landscape ? short_s : long_s;

    double margin = std::clamp(opt.margin_mm, 0.0, std::min(page_w, page_h) * 0.35);
    double footer_h = opt.draw_scale_bar ? 11.0 : 0.0;
    double avail_w = page_w - 2.0 * margin;
    double avail_h = page_h - 2.0 * margin - footer_h;
    double gap = std::max(0.0, opt.part_gap_mm);

    if (avail_w < 20.0 || avail_h < 20.0) {
        if (err_out) *err_out = "余白が大きすぎて印字可能領域が確保できません";
        return 0;
    }

    // Build list of printable items (tiling long pipes cleanly when needed)
    std::vector<PdfTileItem> items;
    double max_span_dim = std::max(avail_w, avail_h);
    double overlap = std::clamp(opt.tile_overlap_mm, 0.0, max_span_dim * 0.25);

    for (const auto* r : valid) {
        double x_lo = -r->width * 0.5 - 30.0 * sx;  // Includes scaled 30mm left reference protrusion
        double x_hi =  r->width * 0.5;
        double tw = x_hi - x_lo;
        double th = r->y_max - r->y_min;

        bool fits_upright = (tw <= avail_w + 1e-6 && th <= avail_h + 1e-6);
        bool fits_rot90   = (th <= avail_w + 1e-6 && tw <= avail_h + 1e-6);

        if (fits_upright || fits_rot90) {
            PdfTileItem it;
            it.res = r;
            it.x_lo = x_lo; it.x_hi = x_hi;
            it.y_lo = r->y_min; it.y_hi = r->y_max;
            items.push_back(it);
        } else {
            if (!opt.allow_tiling) {
                if (err_out) {
                    *err_out = r->name + " (" + fmt_num(tw) + "x" + fmt_num(th) +
                               "mm) が印字可能領域 (" + fmt_num(avail_w) + "x" + fmt_num(avail_h) +
                               "mm) に収まりません。用紙を大きくするかタイリング分割を有効にしてください。";
                }
                return 0;
            }
            // Choose tiling length along the longer axis that can accommodate width tw
            double max_tile_h = (tw <= avail_w + 1e-6) ? avail_h : ((tw <= avail_h + 1e-6) ? avail_w : avail_h);
            if (tw > std::max(avail_w, avail_h) + 1e-6) {
                if (err_out) {
                    *err_out = r->name + " の展開幅 (" + fmt_num(tw) + "mm) が用紙幅を超えています";
                }
                return 0;
            }
            double step_h = std::max(20.0, max_tile_h - overlap);
            int n_tiles = std::max(1, static_cast<int>(std::ceil((th - overlap) / step_h)));
            double cur_y = r->y_min;
            for (int ti = 0; ti < n_tiles; ++ti) {
                double y0 = (ti == 0) ? r->y_min : std::max(r->y_min, cur_y - overlap);
                double y1 = std::min(r->y_max, y0 + max_tile_h);
                PdfTileItem it;
                it.res = r;
                it.x_lo = x_lo; it.x_hi = x_hi;
                it.y_lo = y0; it.y_hi = y1;
                it.tile_idx = ti + 1;
                it.tile_total = n_tiles;
                if (ti > 0) {
                    it.has_bottom_splice = true;
                    it.splice_bot_y = y0 + 0.5 * overlap;
                }
                if (ti + 1 < n_tiles && y1 < r->y_max - 1e-3) {
                    it.has_top_splice = true;
                    it.splice_top_y = y1 - 0.5 * overlap;
                }
                items.push_back(it);
                cur_y = y1;
                if (y1 >= r->y_max - 1e-6) break;
            }
            // Fix actual tile_total if loop ended early
            int actual_n = 0;
            for (auto it = items.rbegin(); it != items.rend() && it->res == r; ++it) ++actual_n;
            for (auto it = items.rbegin(); it != items.rend() && it->res == r; ++it) it->tile_total = actual_n;
        }
    }

    // Shelf-pack items onto pages (allows packing multiple tiles/parts side-by-side on the same sheet)
    std::vector<PdfPageLayout> pages;
    pages.push_back(PdfPageLayout{margin, margin + footer_h, 0.0, {}});

    auto try_place_on_page = [&](PdfPageLayout& pg, const PdfTileItem& it, bool rot90) -> bool {
        double iw = rot90 ? (it.y_hi - it.y_lo) : (it.x_hi - it.x_lo);
        double ih = rot90 ? (it.x_hi - it.x_lo) : (it.y_hi - it.y_lo);
        if (iw > avail_w + 1e-6 || ih > avail_h + 1e-6) return false;

        double px = pg.cur_x;
        double py = pg.cur_y;
        double rh = pg.row_h;
        if (px > margin + 1e-6 && px + iw > margin + avail_w + 1e-6) {
            px = margin;
            py += rh + gap;
            rh = 0.0;
        }
        if (py + ih > margin + footer_h + avail_h + 1e-6) return false;

        pg.placed.push_back({it, px, py, rot90});
        pg.cur_x = px + iw + gap;
        pg.cur_y = py;
        pg.row_h = std::max(rh, ih);
        return true;
    };

    for (const auto& it : items) {
        double tw = it.x_hi - it.x_lo;
        double th = it.y_hi - it.y_lo;
        bool pref_rot = (tw > avail_w + 1e-6 || th > avail_h + 1e-6);
        bool alt_rot  = !pref_rot;

        bool ok_placed = false;
        for (auto& pg : pages) {
            if (try_place_on_page(pg, it, pref_rot) || try_place_on_page(pg, it, alt_rot)) {
                ok_placed = true;
                break;
            }
        }
        if (!ok_placed) {
            pages.push_back(PdfPageLayout{margin, margin + footer_h, 0.0, {}});
            if (!try_place_on_page(pages.back(), it, pref_rot)) {
                try_place_on_page(pages.back(), it, alt_rot);
            }
        }
    }

    // Generate PDF 1.4 content streams (1 page per PdfPageLayout)
    int n_pages = static_cast<int>(pages.size());
    std::vector<std::string> streams;
    streams.reserve(static_cast<size_t>(n_pages));

    for (int pi = 0; pi < n_pages; ++pi) {
        const auto& pg = pages[static_cast<size_t>(pi)];
        std::ostringstream s;
        s << std::fixed << std::setprecision(3);

        auto pt = [](double mm) { return mm * kMmToPt; };

        // Subtle printable-area border guide (light gray dashed)
        s << "q 0.80 0.84 0.88 RG 0.25 w [2 3] 0 d "
          << pt(margin) << " " << pt(margin + footer_h) << " "
          << pt(avail_w) << " " << pt(avail_h) << " re S Q\n";

        // Draw each placed template / tile
        for (const auto& pl : pg.placed) {
            const auto& it = pl.item;
            const auto& r = *it.res;

            auto map_pt = [&](double lx, double ly) -> std::pair<double, double> {
                double dx = lx - it.x_lo;
                double dy = ly - it.y_lo;
                if (!pl.rot90) {
                    return {pl.page_x + dx, pl.page_y + dy};
                }
                double th = it.y_hi - it.y_lo;
                return {pl.page_x + (th - dy), pl.page_y + dx};
            };

            auto emit_segs = [&](const std::vector<PipeCutSegment2D>& segs,
                                 const char* color_cmd, double lw_pt, const char* dash_cmd) {
                s << "q " << color_cmd << " " << lw_pt << " w " << dash_cmd << "\n";
                for (const auto& seg : segs) {
                    PipeCutSegment2D c;
                    if (!clip_segment_y(seg, it.y_lo, it.y_hi, c)) continue;
                    auto [x1, y1] = map_pt(c.x1, c.y1);
                    auto [x2, y2] = map_pt(c.x2, c.y2);
                    s << pt(x1) << " " << pt(y1) << " m " << pt(x2) << " " << pt(y2) << " l S\n";
                }
                s << "Q\n";
            };

            // Frame lines (dark slate), Axis lines (dashed amber/gray), Cutlines A & B (crisp bold)
            emit_segs(r.frame_lines, "0.25 0.28 0.34 RG", 0.35, "[] 0 d");
            emit_segs(r.axis_lines,  "0.55 0.40 0.05 RG", 0.35, "[4 3] 0 d");
            emit_segs(r.cut_lines_a, "0.00 0.28 0.55 RG", 0.65, "[] 0 d");
            emit_segs(r.cut_lines_b, "0.00 0.45 0.22 RG", 0.65, "[] 0 d");

            // Tile border & splice match lines if this item is tiled
            if (it.tile_total > 1) {
                s << "q 0.85 0.15 0.15 RG 0.45 w [5 3] 0 d\n";
                if (it.has_bottom_splice) {
                    auto [x1, y1] = map_pt(it.x_lo, it.splice_bot_y);
                    auto [x2, y2] = map_pt(it.x_hi, it.splice_bot_y);
                    s << pt(x1) << " " << pt(y1) << " m " << pt(x2) << " " << pt(y2) << " l S\n";
                }
                if (it.has_top_splice) {
                    auto [x1, y1] = map_pt(it.x_lo, it.splice_top_y);
                    auto [x2, y2] = map_pt(it.x_hi, it.splice_top_y);
                    s << pt(x1) << " " << pt(y1) << " m " << pt(x2) << " " << pt(y2) << " l S\n";
                }
                s << "Q\n";
            }

            // Template label text
            auto draw_text = [&](double tx_mm, double ty_mm, double font_pt, const std::string& txt,
                                 const char* fill_cmd) {
                std::string esc = pdf_escape_ascii(txt);
                if (esc.empty()) return;
                s << "q " << fill_cmd << " BT /F1 " << font_pt << " Tf ";
                if (!pl.rot90) {
                    s << "1 0 0 1 " << pt(tx_mm) << " " << pt(ty_mm) << " Tm ";
                } else {
                    s << "0 1 -1 0 " << pt(tx_mm) << " " << pt(ty_mm) << " Tm ";
                }
                s << "(" << esc << ") Tj ET Q\n";
            };

            double mid_y = 0.5 * (it.y_lo + it.y_hi);
            std::string title = r.name;
            if (it.tile_total > 1) {
                title += " [Tile " + std::to_string(it.tile_idx) + "/" + std::to_string(it.tile_total) + "]";
            }
            auto [tx, ty] = map_pt(-r.width * 0.46, mid_y + 2.0);
            draw_text(tx, ty, 6.5, title, "0.10 0.12 0.16 rg");
            std::string sub = "D" + fmt_num(r.cut_diameter) + "mm";
            if (r.double_ended) sub += " L=" + fmt_num(r.center_length_mm) + "mm";
            else sub += " -> D" + fmt_num(r.join_dia_a) + "@" + fmt_num(r.angle_a_deg) + "deg";
            auto [sx, sy] = map_pt(-r.width * 0.46, mid_y - 2.2);
            draw_text(sx, sy, 5.5, sub, "0.25 0.28 0.34 rg");

            if (it.has_bottom_splice) {
                auto [mx, my] = map_pt(it.x_lo + 2.0, it.splice_bot_y + 1.2);
                draw_text(mx, my, 5.5, "MATCH LINE (Align Tile " + std::to_string(it.tile_idx - 1) + ")", "0.80 0.10 0.10 rg");
            }
            if (it.has_top_splice) {
                auto [mx, my] = map_pt(it.x_lo + 2.0, it.splice_top_y - 3.2);
                draw_text(mx, my, 5.5, "MATCH LINE (Align Tile " + std::to_string(it.tile_idx + 1) + ")", "0.80 0.10 0.10 rg");
            }
        }

        // Footer: 50mm 1:1 verification ruler + paper / margin / page info
        if (opt.draw_scale_bar) {
            double fy = margin + 2.5;
            double bar_x = margin;
            double bar_len = std::min(50.0, avail_w * 0.45);
            s << "q 0.10 0.12 0.16 RG 0.10 0.12 0.16 rg 0.5 w\n";
            s << pt(bar_x) << " " << pt(fy) << " m " << pt(bar_x + bar_len) << " " << pt(fy) << " l S\n";
            for (int mm = 0; mm <= static_cast<int>(bar_len + 0.1); mm += 10) {
                double tick_h = (mm == 0 || mm == 50) ? 3.2 : 2.0;
                s << pt(bar_x + mm) << " " << pt(fy) << " m "
                  << pt(bar_x + mm) << " " << pt(fy + tick_h) << " l S\n";
            }
            std::string scale_txt = "50mm Scale Check (Print at 100% / Actual Size)";
            s << "BT /F1 6.5 Tf 1 0 0 1 " << pt(bar_x) << " " << pt(fy + 4.2)
              << " Tm (" << pdf_escape_ascii(scale_txt) << ") Tj ET\n";

            std::string scale_lbl = (std::abs(sx - 1.0) < 1e-5 && std::abs(sy - 1.0) < 1e-5)
                                        ? "Scale 1:1"
                                        : ("Scale X:" + fmt_num(sx * 100.0) + "% Y:" + fmt_num(sy * 100.0) + "%");
            std::string info = "Page " + std::to_string(pi + 1) + "/" + std::to_string(n_pages) +
                               " | " + (opt.paper_label.empty() ? "Custom" : opt.paper_label) +
                               " (" + fmt_num(page_w) + "x" + fmt_num(page_h) + "mm)" +
                               " | Margin " + fmt_num(margin) + "mm | " + scale_lbl;
            double info_x = margin + bar_len + 12.0;
            if (info_x + 40.0 < page_w - margin) {
                s << "BT /F1 7.0 Tf 1 0 0 1 " << pt(info_x) << " " << pt(fy + 1.5)
                  << " Tm (" << pdf_escape_ascii(info) << ") Tj ET\n";
            }
            s << "Q\n";
        }

        streams.push_back(s.str());
    }

    // Assemble valid PDF 1.4 file with exact xref byte offsets
    // Object layout:
    //   1: Catalog
    //   2: Pages
    //   3: Font (Helvetica)
    //   4 + 2*i: Page object i
    //   5 + 2*i: Content stream object i
    std::ostringstream pdf;
    pdf << "%PDF-1.4\n%\xE2\xE3\xCF\xD3\n";
    std::vector<size_t> offsets;
    offsets.push_back(0);  // object 0 (free)

    auto begin_obj = [&](int id) {
        if (offsets.size() <= static_cast<size_t>(id)) offsets.resize(static_cast<size_t>(id) + 1, 0);
        offsets[static_cast<size_t>(id)] = static_cast<size_t>(pdf.tellp());
        pdf << id << " 0 obj\n";
    };

    begin_obj(1);
    pdf << "<< /Type /Catalog /Pages 2 0 R >>\nendobj\n";

    begin_obj(2);
    pdf << "<< /Type /Pages /Kids [";
    for (int i = 0; i < n_pages; ++i) pdf << (4 + 2 * i) << " 0 R ";
    pdf << "] /Count " << n_pages << " >>\nendobj\n";

    begin_obj(3);
    pdf << "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n";

    double pw_pt = page_w * kMmToPt;
    double ph_pt = page_h * kMmToPt;
    for (int i = 0; i < n_pages; ++i) {
        int page_id = 4 + 2 * i;
        int cont_id = 5 + 2 * i;
        begin_obj(page_id);
        pdf << std::fixed << std::setprecision(3)
            << "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 " << pw_pt << " " << ph_pt << "] "
            << "/Resources << /Font << /F1 3 0 R >> >> /Contents " << cont_id << " 0 R >>\nendobj\n";

        const std::string& strm = streams[static_cast<size_t>(i)];
        begin_obj(cont_id);
        pdf << "<< /Length " << strm.size() << " >>\nstream\n" << strm << "endstream\nendobj\n";
    }

    size_t xref_pos = static_cast<size_t>(pdf.tellp());
    pdf << "xref\n0 " << offsets.size() << "\n";
    pdf << "0000000000 65535 f \n";
    for (size_t id = 1; id < offsets.size(); ++id) {
        char buf[32];
        std::snprintf(buf, sizeof(buf), "%010zu 00000 n \n", offsets[id]);
        pdf << buf;
    }
    pdf << "trailer\n<< /Size " << offsets.size() << " /Root 1 0 R >>\n"
        << "startxref\n" << xref_pos << "\n%%EOF\n";

    std::ofstream ofs(filepath, std::ios::binary);
    if (!ofs.is_open()) {
        if (err_out) *err_out = "PDF ファイルを開けませんでした: " + filepath;
        return 0;
    }
    std::string data = pdf.str();
    ofs.write(data.data(), static_cast<std::streamsize>(data.size()));
    if (!ofs.good()) {
        if (err_out) *err_out = "PDF 書き込みエラー";
        return 0;
    }
    return n_pages;
}

}  // namespace winggen
