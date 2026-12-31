#include "winggen/gcode_nester.h"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <fstream>
#include <iomanip>
#include <limits>
#include <numeric>
#include <regex>
#include <sstream>

namespace winggen {

namespace {
constexpr double kPi = 3.14159265358979323846;

std::string trim_str(const std::string& s) {
    size_t a = 0;
    while (a < s.size() && std::isspace(static_cast<unsigned char>(s[a]))) ++a;
    size_t b = s.size();
    while (b > a && std::isspace(static_cast<unsigned char>(s[b - 1]))) --b;
    return s.substr(a, b - a);
}

std::optional<double> regex_first_double(const std::string& text, const std::regex& re) {
    std::smatch m;
    if (std::regex_search(text, m, re) && m.size() >= 2) {
        try {
            return std::stod(m[1].str());
        } catch (...) {
            return std::nullopt;
        }
    }
    return std::nullopt;
}

GCodeParsedLine parse_single_line(const std::string& raw_line) {
    GCodeParsedLine pl;
    pl.raw = raw_line;

    std::string code;
    std::string comment;
    bool in_paren = false;
    for (size_t i = 0; i < raw_line.size(); ++i) {
        char c = raw_line[i];
        if (!in_paren && c == ';') {
            if (!comment.empty()) comment += " ";
            comment += raw_line.substr(i + 1);
            break;
        }
        if (c == '(') {
            in_paren = true;
            if (!comment.empty()) comment += " ";
            continue;
        }
        if (c == ')' && in_paren) {
            in_paren = false;
            continue;
        }
        if (in_paren) {
            comment.push_back(c);
        } else {
            code.push_back(c);
        }
    }
    pl.comment = trim_str(comment);

    size_t i = 0;
    while (i < code.size()) {
        while (i < code.size() && std::isspace(static_cast<unsigned char>(code[i]))) ++i;
        if (i >= code.size()) break;
        char ch = code[i];
        if (std::isalpha(static_cast<unsigned char>(ch))) {
            char letter = static_cast<char>(std::toupper(static_cast<unsigned char>(ch)));
            size_t start = i;
            ++i;
            while (i < code.size() && std::isspace(static_cast<unsigned char>(code[i]))) ++i;
            size_t num_start = i;
            if (i < code.size() && (code[i] == '+' || code[i] == '-')) ++i;
            bool has_digit = false;
            while (i < code.size() && (std::isdigit(static_cast<unsigned char>(code[i])) || code[i] == '.')) {
                if (std::isdigit(static_cast<unsigned char>(code[i]))) has_digit = true;
                ++i;
            }
            if (has_digit) {
                std::string num_s = code.substr(num_start, i - num_start);
                try {
                    double v = std::stod(num_s);
                    pl.words.push_back({letter, v, code.substr(start, i - start)});
                } catch (...) {}
            }
        } else {
            ++i;
        }
    }
    return pl;
}

int word_priority(char letter) {
    switch (letter) {
        case 'N': return 1;
        case 'G': return 2;
        case 'X': return 3;
        case 'Y': return 4;
        case 'Z': return 5;
        case 'A': return 6;
        case 'B': return 7;
        case 'C': return 8;
        case 'I': return 9;
        case 'J': return 10;
        case 'K': return 11;
        case 'R': return 12;
        case 'F': return 13;
        case 'S': return 14;
        case 'T': return 15;
        case 'M': return 16;
        default:  return 50;
    }
}

void set_or_insert_word(std::vector<GCodeWord>& words, char letter, double val, int precision = 3) {
    std::ostringstream oss;
    oss << letter << std::fixed << std::setprecision(precision) << val;
    for (auto& w : words) {
        if (w.letter == letter) {
            w.value = val;
            w.raw = oss.str();
            return;
        }
    }
    int prio = word_priority(letter);
    auto it = words.begin();
    while (it != words.end() && word_priority(it->letter) <= prio) ++it;
    words.insert(it, {letter, val, oss.str()});
}

void tessellate_arc(std::vector<GCodeSegment2D>& out,
                    const Vec2& p0, double z0,
                    const Vec2& p1, double z1,
                    double i_off, double j_off,
                    double feed, bool cw) {
    double cx = p0.x + i_off;
    double cy = p0.y + j_off;
    double r = std::hypot(i_off, j_off);
    if (r < 1e-6) {
        out.push_back({p0, p1, z0, z1, feed, false});
        return;
    }
    double a0 = std::atan2(p0.y - cy, p0.x - cx);
    double a1 = std::atan2(p1.y - cy, p1.x - cx);
    double da = a1 - a0;
    bool full_circle = (std::hypot(p1.x - p0.x, p1.y - p0.y) < 1e-4);
    if (full_circle) {
        da = cw ? (-2.0 * kPi) : (2.0 * kPi);
    } else if (cw) {
        if (da >= 0.0) da -= 2.0 * kPi;
    } else {
        if (da <= 0.0) da += 2.0 * kPi;
    }
    int steps = std::max(8, std::min(72, static_cast<int>(std::ceil(std::abs(da) / (kPi / 20.0)))));
    Vec2 prev = p0;
    double prev_z = z0;
    for (int s = 1; s <= steps; ++s) {
        double frac = static_cast<double>(s) / static_cast<double>(steps);
        double ang = a0 + da * frac;
        Vec2 cur = (s == steps && !full_circle) ? p1 : Vec2{cx + r * std::cos(ang), cy + r * std::sin(ang)};
        double cur_z = z0 + (z1 - z0) * frac;
        out.push_back({prev, cur, prev_z, cur_z, feed, false});
        prev = cur;
        prev_z = cur_z;
    }
}

bool is_program_end_line(const GCodeParsedLine& pl) {
    for (const auto& w : pl.words) {
        if (w.letter == 'M') {
            int m = static_cast<int>(std::llround(w.value));
            if (m == 30 || m == 2 || m == 5) return true;
        }
    }
    return false;
}

bool is_pure_header_line(const GCodeParsedLine& pl) {
    if (pl.words.empty()) return false;
    for (const auto& w : pl.words) {
        if (w.letter == 'G') {
            int g = static_cast<int>(std::llround(w.value));
            if (g == 20 || g == 21 || g == 90 || g == 17 || g == 54) continue;
            return false;
        } else if (w.letter == 'M') {
            int m = static_cast<int>(std::llround(w.value));
            if (m == 3 || m == 4) continue;
            return false;
        } else if (w.letter == 'S') {
            continue;
        } else {
            return false;
        }
    }
    return true;
}

// Exact squared distance between 2D line segments AB and CD, plus closest midpoint
double seg_seg_dist2(const Vec2& a, const Vec2& b, const Vec2& c, const Vec2& d, Vec2* mid_out = nullptr) {
    Vec2 u{b.x - a.x, b.y - a.y};
    Vec2 v{d.x - c.x, d.y - c.y};
    Vec2 w{a.x - c.x, a.y - c.y};
    double a_dot = u.x * u.x + u.y * u.y;
    double b_dot = u.x * v.x + u.y * v.y;
    double c_dot = v.x * v.x + v.y * v.y;
    double d_dot = u.x * w.x + u.y * w.y;
    double e_dot = v.x * w.x + v.y * w.y;
    double D = a_dot * c_dot - b_dot * b_dot;

    double sN, sD = D;
    double tN, tD = D;
    constexpr double kEps = 1e-12;

    if (D < kEps) {
        sN = 0.0;
        sD = 1.0;
        tN = e_dot;
        tD = c_dot;
    } else {
        sN = (b_dot * e_dot - c_dot * d_dot);
        tN = (a_dot * e_dot - b_dot * d_dot);
        if (sN < 0.0) {
            sN = 0.0;
            tN = e_dot;
            tD = c_dot;
        } else if (sN > sD) {
            sN = sD;
            tN = e_dot + b_dot;
            tD = c_dot;
        }
    }

    if (tN < 0.0) {
        tN = 0.0;
        if (-d_dot < 0.0) {
            sN = 0.0;
        } else if (-d_dot > a_dot) {
            sN = sD;
        } else {
            sN = -d_dot;
            sD = a_dot;
        }
    } else if (tN > tD) {
        tN = tD;
        if ((-d_dot + b_dot) < 0.0) {
            sN = 0.0;
        } else if ((-d_dot + b_dot) > a_dot) {
            sN = sD;
        } else {
            sN = (-d_dot + b_dot);
            sD = a_dot;
        }
    }

    double sc = (std::abs(sN) < kEps) ? 0.0 : (sN / sD);
    double tc = (std::abs(tN) < kEps) ? 0.0 : (tN / tD);
    Vec2 p_ab{a.x + sc * u.x, a.y + sc * u.y};
    Vec2 p_cd{c.x + tc * v.x, c.y + tc * v.y};
    if (mid_out) {
        *mid_out = {0.5 * (p_ab.x + p_cd.x), 0.5 * (p_ab.y + p_cd.y)};
    }
    double dx = p_ab.x - p_cd.x;
    double dy = p_ab.y - p_cd.y;
    return dx * dx + dy * dy;
}

bool point_in_poly_ray(const Vec2& pt, const Poly2D& poly) {
    size_t n = poly.size();
    if (n < 3) return false;
    bool inside = false;
    for (size_t i = 0, j = n - 1; i < n; j = i++) {
        const Vec2& pi = poly[i];
        const Vec2& pj = poly[j];
        if (((pi.y > pt.y) != (pj.y > pt.y)) &&
            (pt.x < (pj.x - pi.x) * (pt.y - pi.y) / ((pj.y - pi.y) + 1e-18) + pi.x)) {
            inside = !inside;
        }
    }
    return inside;
}

bool seg_inside_polygon_with_margin(const Vec2& a, const Vec2& b, const Poly2D& poly, double min_clear) {
    size_t n = poly.size();
    if (n < 3) return false;
    Vec2 mid{0.5 * (a.x + b.x), 0.5 * (a.y + b.y)};
    if (!point_in_poly_ray(a, poly) || !point_in_poly_ray(b, poly) || !point_in_poly_ray(mid, poly)) {
        return false;
    }
    double r = std::max(0.0, min_clear);
    double r2 = r * r;
    for (size_t i = 0; i < n; ++i) {
        const Vec2& e0 = poly[i];
        const Vec2& e1 = poly[(i + 1) % n];
        double d2 = seg_seg_dist2(a, b, e0, e1);
        if (d2 < r2 - 1e-9) return false;
    }
    return true;
}

}  // namespace

Poly2D effective_bed_polygon(const NesterBedConfig& bed) {
    if (bed.use_polygon && bed.polygon.size() >= 3) {
        return bed.polygon;
    }
    return {
        {0.0, 0.0},
        {bed.width_mm, 0.0},
        {bed.width_mm, bed.height_mm},
        {0.0, bed.height_mm}
    };
}

void bed_bounds(const NesterBedConfig& bed, double& x0, double& y0, double& x1, double& y1) {
    if (bed.use_polygon && !bed.polygon.empty()) {
        poly_bounds(bed.polygon, x0, y0, x1, y1);
        if (x1 - x0 < 10.0) { x0 = 0.0; x1 = std::max(100.0, bed.width_mm); }
        if (y1 - y0 < 10.0) { y0 = 0.0; y1 = std::max(100.0, bed.height_mm); }
    } else {
        x0 = 0.0; y0 = 0.0;
        x1 = std::max(10.0, bed.width_mm);
        y1 = std::max(10.0, bed.height_mm);
    }
}

NestedGCodePart parse_gcode_part(const std::string& gcode_text,
                                 const std::string& name,
                                 const std::string& source_path) {
    NestedGCodePart part;
    part.name = name;
    part.source_path = source_path;
    part.raw_gcode = gcode_text;

    static const std::regex re_thick(R"((?:material\s*thickness|mat_?thick|thickness)\s*[:=]\s*([0-9]+(?:\.[0-9]+)?))", std::regex::icase);
    static const std::regex re_depth(R"(\bdepth\s*[:=]\s*([0-9]+(?:\.[0-9]+)?))", std::regex::icase);
    static const std::regex re_tool(R"((?:endmill|tool\s*dia(?:meter)?|tool)\s*[:=]?\s*(?:[^\d\s]{1,3}\s*)?([0-9]+(?:\.[0-9]+)?)\s*mm)", std::regex::icase);
    static const std::regex re_feed(R"((?:cut\s*feed|feed(?:\s*rate)?)\s*[:=]\s*f?([0-9]+(?:\.[0-9]+)?))", std::regex::icase);
    static const std::regex re_spindle(R"((?:spindle(?:\s*speed)?)\s*[:=]\s*s?([0-9]+(?:\.[0-9]+)?))", std::regex::icase);

    // Pre-scan for Foam Cutter G-code (2-DOF or 4-Axis XYAZ/XYUV)
    bool saw_a_word = false, saw_u_word = false, saw_v_word = false;
    bool saw_z_word = false, saw_z_with_xy = false, saw_foam_comment = false;
    bool saw_neg_z = false;
    {
        std::istringstream pre_ss(gcode_text);
        std::string pline;
        while (std::getline(pre_ss, pline)) {
            if (!pline.empty() && pline.back() == '\r') pline.pop_back();
            GCodeParsedLine pl = parse_single_line(pline);
            if (!pl.comment.empty()) {
                std::string lc = pl.comment;
                for (char& ch : lc) ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
                if (lc.find("hot wire") != std::string::npos ||
                    lc.find("wire heat") != std::string::npos ||
                    lc.find("foam") != std::string::npos ||
                    lc.find("2-dof") != std::string::npos ||
                    lc.find("lead-in") != std::string::npos) {
                    saw_foam_comment = true;
                }
            }
            bool lx = false, ly = false, lz = false;
            for (const auto& w : pl.words) {
                if (w.letter == 'A') saw_a_word = true;
                else if (w.letter == 'U') saw_u_word = true;
                else if (w.letter == 'V') saw_v_word = true;
                else if (w.letter == 'X') lx = true;
                else if (w.letter == 'Y') ly = true;
                else if (w.letter == 'Z') {
                    lz = true;
                    saw_z_word = true;
                    if (w.value < -1e-4) saw_neg_z = true;
                }
            }
            if ((lx || ly) && lz) saw_z_with_xy = true;
        }
    }

    if (saw_a_word && saw_z_with_xy) {
        part.meta.is_foam_gcode = true;
        part.meta.is_4axis_foam = true;
        part.meta.ax_lh = 'X'; part.meta.ax_lv = 'Y';
        part.meta.ax_rh = 'A'; part.meta.ax_rv = 'Z';
    } else if (saw_u_word && saw_v_word) {
        part.meta.is_foam_gcode = true;
        part.meta.is_4axis_foam = true;
        part.meta.ax_lh = 'X'; part.meta.ax_lv = 'Y';
        part.meta.ax_rh = 'U'; part.meta.ax_rv = 'V';
    } else if (saw_foam_comment || (!saw_z_word && !saw_neg_z)) {
        part.meta.is_foam_gcode = true;
        part.meta.is_4axis_foam = false;
    }

    std::istringstream iss(gcode_text);
    std::string line;

    double cur_x = 0.0, cur_y = 0.0, cur_z = part.meta.is_foam_gcode ? 0.0 : 5.0;
    double cur_rx = 0.0, cur_ry = 0.0;
    double cur_feed = part.meta.is_foam_gcode ? 100.0 : 1000.0;
    bool has_xy = false;
    bool has_rxy = false;
    bool abs_mode = true;
    int modal_motion = 0;  // 0=G0, 1=G1, 2=G2, 3=G3
    double max_z = -1e9;
    double min_z = 1e9;
    std::optional<double> fallback_spindle;
    std::optional<double> fallback_feed;
    std::optional<double> comment_depth;

    while (std::getline(iss, line)) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        GCodeParsedLine pl = parse_single_line(line);

        if (!pl.comment.empty()) {
            if (!part.meta.mat_thick_mm) part.meta.mat_thick_mm = regex_first_double(pl.comment, re_thick);
            if (!comment_depth) comment_depth = regex_first_double(pl.comment, re_depth);
            if (!part.meta.tool_dia_mm) part.meta.tool_dia_mm = regex_first_double(pl.comment, re_tool);
            if (!part.meta.feed_rate) part.meta.feed_rate = regex_first_double(pl.comment, re_feed);
            if (!part.meta.spindle_rpm) part.meta.spindle_rpm = regex_first_double(pl.comment, re_spindle);
        }

        std::optional<double> wx, wy, wz, wrx, wry, wi, wj, wf;
        bool has_m3 = false;
        std::optional<double> ws;
        for (const auto& w : pl.words) {
            if (w.letter == 'G') {
                int g = static_cast<int>(std::llround(w.value));
                if (g == 0 || g == 1 || g == 2 || g == 3) modal_motion = g;
                else if (g == 90) abs_mode = true;
                else if (g == 91) abs_mode = false;
            } else if (w.letter == 'M') {
                int m = static_cast<int>(std::llround(w.value));
                if (m == 3 || m == 4) {
                    has_m3 = true;
                    part.meta.spindle_cmd = (m == 4) ? "M4" : "M3";
                }
            } else if (w.letter == part.meta.ax_lh) wx = w.value;
            else if (w.letter == part.meta.ax_lv) wy = w.value;
            else if (part.meta.is_4axis_foam && w.letter == part.meta.ax_rh) wrx = w.value;
            else if (part.meta.is_4axis_foam && w.letter == part.meta.ax_rv) wry = w.value;
            else if (!part.meta.is_foam_gcode && w.letter == 'Z') wz = w.value;
            else if (w.letter == 'I') wi = w.value;
            else if (w.letter == 'J') wj = w.value;
            else if (w.letter == 'F') wf = w.value;
            else if (w.letter == 'S') ws = w.value;
        }

        if (ws && (has_m3 || !fallback_spindle)) fallback_spindle = *ws;
        if (wf && *wf > 1e-3) cur_feed = *wf;

        if (part.meta.is_foam_gcode) {
            if (wx || wy || wrx || wry) {
                double nx = wx ? (abs_mode ? *wx : cur_x + *wx) : cur_x;
                double ny = wy ? (abs_mode ? *wy : cur_y + *wy) : cur_y;
                double nrx = wrx ? (abs_mode ? *wrx : cur_rx + *wrx) : cur_rx;
                double nry = wry ? (abs_mode ? *wry : cur_ry + *wry) : cur_ry;
                bool is_entry_move = (modal_motion == 0) ||
                    (pl.comment.find("Move to Entry") != std::string::npos);
                if (has_xy) {
                    part.segments.push_back({{cur_x, cur_y}, {nx, ny}, 0.0, 0.0, cur_feed, is_entry_move});
                    if (!is_entry_move && wf && !fallback_feed) fallback_feed = *wf;
                }
                if (part.meta.is_4axis_foam && has_rxy) {
                    part.segments_r.push_back({{cur_rx, cur_ry}, {nrx, nry}, 0.0, 0.0, cur_feed, is_entry_move});
                }
                cur_x = nx; cur_y = ny; has_xy = true;
                if (part.meta.is_4axis_foam) { cur_rx = nrx; cur_ry = nry; has_rxy = true; }
            }
        } else {
            double prev_z = cur_z;
            double next_z = wz ? (abs_mode ? *wz : (cur_z + *wz)) : cur_z;
            if (wz) {
                max_z = std::max(max_z, next_z);
                min_z = std::min(min_z, next_z);
            }

            if (wx || wy || wi || wj) {
                double nx = wx ? (abs_mode ? *wx : cur_x + *wx) : cur_x;
                double ny = wy ? (abs_mode ? *wy : cur_y + *wy) : cur_y;
                if (has_xy) {
                    if (modal_motion == 0) {
                        part.segments.push_back({{cur_x, cur_y}, {nx, ny}, prev_z, next_z, cur_feed, true});
                    } else if (modal_motion == 1) {
                        part.segments.push_back({{cur_x, cur_y}, {nx, ny}, prev_z, next_z, cur_feed, false});
                        if (wf && next_z <= 0.0 && !fallback_feed) fallback_feed = *wf;
                    } else if (modal_motion == 2 || modal_motion == 3) {
                        tessellate_arc(part.segments, {cur_x, cur_y}, prev_z, {nx, ny}, next_z,
                                       wi.value_or(0.0), wj.value_or(0.0), cur_feed, modal_motion == 2);
                        if (wf && next_z <= 0.0 && !fallback_feed) fallback_feed = *wf;
                    }
                }
                cur_x = nx;
                cur_y = ny;
                has_xy = true;
            } else if (wz && has_xy && std::abs(next_z - prev_z) > 1e-5) {
                // Pure Z plunge or retract (recorded for 3D simulation)
                bool is_r = (modal_motion == 0 || next_z > prev_z);
                part.segments.push_back({{cur_x, cur_y}, {cur_x, cur_y}, prev_z, next_z, cur_feed, is_r});
            }
            cur_z = next_z;
        }

        part.parsed_lines.push_back(std::move(pl));
    }

    if (!part.meta.spindle_rpm && fallback_spindle) part.meta.spindle_rpm = fallback_spindle;
    if (!part.meta.feed_rate && fallback_feed) part.meta.feed_rate = fallback_feed;
    if (!part.meta.is_foam_gcode && !part.meta.mat_thick_mm) {
        if (comment_depth) part.meta.mat_thick_mm = comment_depth;
        else if (min_z < 0.0 && min_z > -1e6) part.meta.mat_thick_mm = -min_z;
    }
    if (!part.meta.is_foam_gcode && max_z > 0.0 && max_z < 1e6) part.meta.safe_z_mm = max_z;

    double x0 = std::numeric_limits<double>::infinity();
    double y0 = std::numeric_limits<double>::infinity();
    double x1 = -std::numeric_limits<double>::infinity();
    double y1 = -std::numeric_limits<double>::infinity();
    bool has_cut = false;
    auto expand_segs = [&](const std::vector<GCodeSegment2D>& segs, bool cut_only) {
        for (const auto& s : segs) {
            if (cut_only && s.is_rapid) continue;
            if (cut_only) has_cut = true;
            x0 = std::min({x0, s.p0.x, s.p1.x});
            y0 = std::min({y0, s.p0.y, s.p1.y});
            x1 = std::max({x1, s.p0.x, s.p1.x});
            y1 = std::max({y1, s.p0.y, s.p1.y});
        }
    };
    expand_segs(part.segments, true);
    if (part.meta.is_4axis_foam) expand_segs(part.segments_r, true);
    if (!has_cut) {
        expand_segs(part.segments, false);
        if (part.meta.is_4axis_foam) expand_segs(part.segments_r, false);
    }
    if (std::isfinite(x0)) {
        part.local_min = {x0, y0};
        part.local_max = {x1, y1};
        part.local_center = {0.5 * (x0 + x1), 0.5 * (y0 + y1)};
    }
    return part;
}

std::optional<NestedGCodePart> load_gcode_part_file(const std::string& filepath,
                                                    std::string* err_out) {
    std::ifstream ifs(filepath);
    if (!ifs.is_open()) {
        if (err_out) *err_out = "ファイルを開けません: " + filepath;
        return std::nullopt;
    }
    std::ostringstream oss;
    oss << ifs.rdbuf();
    std::string content = oss.str();
    if (content.empty()) {
        if (err_out) *err_out = "Gコードファイルが空です: " + filepath;
        return std::nullopt;
    }
    size_t slash = filepath.find_last_of("/\\");
    std::string fname = (slash == std::string::npos) ? filepath : filepath.substr(slash + 1);
    return parse_gcode_part(content, fname, filepath);
}

NesterValidation check_metadata_compatible(const GCodeMetadata& ref,
                                           const GCodeMetadata& cand,
                                           const std::string& cand_name,
                                           NesterMachineMode mode) {
    NesterValidation v;
    std::ostringstream err;
    auto fmt1 = [](double x) {
        std::ostringstream o;
        o << std::fixed << std::setprecision(1) << x;
        return o.str();
    };

    if (mode == NesterMachineMode::FoamCutter) {
        if (!cand.is_foam_gcode) {
            v.ok = false;
            v.error_msg = "フライス用Gコードはフォームカッターモードに混在できません (" + cand_name + ")";
            return v;
        }
        if (ref.is_4axis_foam != cand.is_4axis_foam) {
            v.ok = false;
            err << "軸数不一致 (基準=" << (ref.is_4axis_foam ? "4軸" : "2軸")
                << " vs " << cand_name << "=" << (cand.is_4axis_foam ? "4軸" : "2軸") << ")";
        }
        if (ref.is_4axis_foam && cand.is_4axis_foam &&
            (ref.ax_lh != cand.ax_lh || ref.ax_lv != cand.ax_lv ||
             ref.ax_rh != cand.ax_rh || ref.ax_rv != cand.ax_rv)) {
            if (!v.ok) err << " / ";
            v.ok = false;
            err << "軸名不一致 (" << ref.ax_lh << ref.ax_lv << ref.ax_rh << ref.ax_rv
                << " vs " << cand.ax_lh << cand.ax_lv << cand.ax_rh << cand.ax_rv << ")";
        }
        if (ref.spindle_rpm && cand.spindle_rpm && std::abs(*ref.spindle_rpm - *cand.spindle_rpm) > 1.0) {
            if (!v.ok) err << " / ";
            v.ok = false;
            err << "電熱線出力 S 不一致 (基準=S" << static_cast<int>(std::llround(*ref.spindle_rpm))
                << " vs " << cand_name << "=S" << static_cast<int>(std::llround(*cand.spindle_rpm)) << ")";
        }
        v.error_msg = err.str();
        return v;
    }

    if (cand.is_foam_gcode) {
        v.ok = false;
        v.error_msg = "フォームカッター用Gコードです。フォームカッターモードに切り替えてください (" + cand_name + ")";
        return v;
    }

    if (ref.mat_thick_mm && cand.mat_thick_mm) {
        if (std::abs(*ref.mat_thick_mm - *cand.mat_thick_mm) > 0.05) {
            v.ok = false;
            err << "厚さ不一致 (基準=" << fmt1(*ref.mat_thick_mm)
                << "mm vs " << cand_name << "=" << fmt1(*cand.mat_thick_mm) << "mm)";
        }
    } else if (ref.mat_thick_mm.has_value() != cand.mat_thick_mm.has_value()) {
        v.ok = false;
        err << "厚さメタデータ欠損 (" << cand_name << ")";
    }

    if (ref.spindle_rpm && cand.spindle_rpm) {
        if (std::abs(*ref.spindle_rpm - *cand.spindle_rpm) > 1.0) {
            if (!v.ok) err << " / ";
            v.ok = false;
            err << "回転数不一致 (基準=S" << static_cast<int>(std::llround(*ref.spindle_rpm))
                << " vs " << cand_name << "=S" << static_cast<int>(std::llround(*cand.spindle_rpm)) << ")";
        }
    } else if (ref.spindle_rpm.has_value() != cand.spindle_rpm.has_value()) {
        if (!v.ok) err << " / ";
        v.ok = false;
        err << "回転数メタデータ欠損 (" << cand_name << ")";
    }

    if (ref.feed_rate && cand.feed_rate) {
        if (std::abs(*ref.feed_rate - *cand.feed_rate) > 1.0) {
            if (!v.ok) err << " / ";
            v.ok = false;
            err << "切削送り速度不一致 (基準=F" << fmt1(*ref.feed_rate)
                << " vs " << cand_name << "=F" << fmt1(*cand.feed_rate) << ")";
        }
    } else if (ref.feed_rate.has_value() != cand.feed_rate.has_value()) {
        if (!v.ok) err << " / ";
        v.ok = false;
        err << "送り速度メタデータ欠損 (" << cand_name << ")";
    }

    if (ref.tool_dia_mm && cand.tool_dia_mm) {
        if (std::abs(*ref.tool_dia_mm - *cand.tool_dia_mm) > 0.05) {
            if (!v.ok) err << " / ";
            v.ok = false;
            err << "工具径不一致 (基準=" << fmt1(*ref.tool_dia_mm)
                << "mm vs " << cand_name << "=" << fmt1(*cand.tool_dia_mm) << "mm)";
        }
    }

    v.error_msg = err.str();
    return v;
}

Vec2 transform_part_point(const NestedGCodePart& part, const Vec2& pt) {
    double rad = part.rot_deg * kPi / 180.0;
    double c = std::cos(rad);
    double s = std::sin(rad);
    double rx = pt.x - part.local_center.x;
    double ry = pt.y - part.local_center.y;
    if (part.mirror_x) rx = -rx;
    if (part.mirror_y) ry = -ry;
    return {
        part.local_center.x + (rx * c - ry * s) + part.tx,
        part.local_center.y + (rx * s + ry * c) + part.ty
    };
}

void update_nester_layout_status(std::vector<NestedGCodePart>& parts,
                                 const NesterBedConfig& bed,
                                 std::vector<Vec2>* collision_pts_out) {
    if (collision_pts_out) collision_pts_out->clear();

    struct WorldSeg {
        Vec2 a, b;
        double min_x, max_x, min_y, max_y;
    };
    std::vector<std::vector<WorldSeg>> part_cut_segs(parts.size());

    double ref_tool_dia = (bed.machine_mode == NesterMachineMode::FoamCutter)
                              ? std::max(0.0, bed.foam_kerf_mm)
                              : 2.0;
    if (bed.machine_mode == NesterMachineMode::Milling) {
        for (const auto& p : parts) {
            if (p.visible && p.meta.tool_dia_mm && *p.meta.tool_dia_mm > 0.0) {
                ref_tool_dia = *p.meta.tool_dia_mm;
                break;
            }
        }
    }
    double tool_r = 0.5 * ref_tool_dia;

    // 1. Transform cutting segments & compute world bounds + out-of-bounds (including tool radius / kerf)
    for (size_t i = 0; i < parts.size(); ++i) {
        auto& p = parts[i];
        p.out_of_bounds = false;
        p.overlapping = false;
        double x0 = std::numeric_limits<double>::infinity();
        double y0 = std::numeric_limits<double>::infinity();
        double x1 = -std::numeric_limits<double>::infinity();
        double y1 = -std::numeric_limits<double>::infinity();

        auto& wsegs = part_cut_segs[i];
        wsegs.reserve(p.segments.size() + p.segments_r.size());
        auto add_segs = [&](const std::vector<GCodeSegment2D>& src) {
            for (const auto& seg : src) {
                if (seg.is_rapid) continue;
                if (std::hypot(seg.p1.x - seg.p0.x, seg.p1.y - seg.p0.y) < 1e-6) continue;
                Vec2 a = transform_part_point(p, seg.p0);
                Vec2 b = transform_part_point(p, seg.p1);
                double smin_x = std::min(a.x, b.x);
                double smax_x = std::max(a.x, b.x);
                double smin_y = std::min(a.y, b.y);
                double smax_y = std::max(a.y, b.y);
                wsegs.push_back({a, b, smin_x, smax_x, smin_y, smax_y});
                x0 = std::min(x0, smin_x);
                y0 = std::min(y0, smin_y);
                x1 = std::max(x1, smax_x);
                y1 = std::max(y1, smax_y);
            }
        };
        add_segs(p.segments);
        if (p.meta.is_4axis_foam) add_segs(p.segments_r);
        if (wsegs.empty()) {
            Vec2 c0 = transform_part_point(p, p.local_min);
            Vec2 c1 = transform_part_point(p, p.local_max);
            x0 = std::min(c0.x, c1.x);
            y0 = std::min(c0.y, c1.y);
            x1 = std::max(c0.x, c1.x);
            y1 = std::max(c0.y, c1.y);
        }
        p.world_min = {x0, y0};
        p.world_max = {x1, y1};
        if (p.visible) {
            constexpr double eps = 0.05;
            if (bed.use_polygon && bed.polygon.size() >= 3) {
                double req_edge = std::max(0.0, tool_r - eps);
                if (!wsegs.empty()) {
                    for (const auto& s : wsegs) {
                        if (!seg_inside_polygon_with_margin(s.a, s.b, bed.polygon, req_edge)) {
                            p.out_of_bounds = true;
                            break;
                        }
                    }
                } else {
                    Vec2 c0{x0, y0}, c1{x1, y0}, c2{x1, y1}, c3{x0, y1};
                    if (!seg_inside_polygon_with_margin(c0, c1, bed.polygon, req_edge) ||
                        !seg_inside_polygon_with_margin(c1, c2, bed.polygon, req_edge) ||
                        !seg_inside_polygon_with_margin(c2, c3, bed.polygon, req_edge) ||
                        !seg_inside_polygon_with_margin(c3, c0, bed.polygon, req_edge)) {
                        p.out_of_bounds = true;
                    }
                }
            } else {
                if (x0 - tool_r < -eps || y0 - tool_r < -eps ||
                    x1 + tool_r > bed.width_mm + eps || y1 + tool_r > bed.height_mm + eps) {
                    p.out_of_bounds = true;
                }
            }
        }
    }

    // 2. True trajectory-to-trajectory collision detection:
    // Required centerline distance >= tool_dia + collision_margin_mm
    double req_dist = std::max(0.0, ref_tool_dia + std::max(0.0, bed.collision_margin_mm));
    double req_dist2 = req_dist * req_dist;

    for (size_t i = 0; i < parts.size(); ++i) {
        if (!parts[i].visible || part_cut_segs[i].empty()) continue;
        for (size_t j = i + 1; j < parts.size(); ++j) {
            if (!parts[j].visible || part_cut_segs[j].empty()) continue;

            // Broad-phase inflated AABB check
            if (parts[i].world_max.x + req_dist < parts[j].world_min.x ||
                parts[j].world_max.x + req_dist < parts[i].world_min.x ||
                parts[i].world_max.y + req_dist < parts[j].world_min.y ||
                parts[j].world_max.y + req_dist < parts[i].world_min.y) {
                continue;
            }

            // Compute overlap region of the two inflated AABBs to filter candidate segments
            double ox0 = std::max(parts[i].world_min.x, parts[j].world_min.x) - req_dist;
            double ox1 = std::min(parts[i].world_max.x, parts[j].world_max.x) + req_dist;
            double oy0 = std::max(parts[i].world_min.y, parts[j].world_min.y) - req_dist;
            double oy1 = std::min(parts[i].world_max.y, parts[j].world_max.y) + req_dist;

            std::vector<const WorldSeg*> cand_i, cand_j;
            for (const auto& s : part_cut_segs[i]) {
                if (s.max_x >= ox0 && s.min_x <= ox1 && s.max_y >= oy0 && s.min_y <= oy1) {
                    cand_i.push_back(&s);
                }
            }
            if (cand_i.empty()) continue;
            for (const auto& s : part_cut_segs[j]) {
                if (s.max_x >= ox0 && s.min_x <= ox1 && s.max_y >= oy0 && s.min_y <= oy1) {
                    cand_j.push_back(&s);
                }
            }
            if (cand_j.empty()) continue;

            // Narrow-phase exact segment-to-segment distance
            bool collided = false;
            double best_d2 = req_dist2;
            Vec2 best_mid{0.0, 0.0};
            for (const WorldSeg* si : cand_i) {
                for (const WorldSeg* sj : cand_j) {
                    if (si->max_x + req_dist < sj->min_x || sj->max_x + req_dist < si->min_x ||
                        si->max_y + req_dist < sj->min_y || sj->max_y + req_dist < si->min_y) {
                        continue;
                    }
                    Vec2 mid;
                    double d2 = seg_seg_dist2(si->a, si->b, sj->a, sj->b, &mid);
                    if (d2 < best_d2) {
                        best_d2 = d2;
                        best_mid = mid;
                        collided = true;
                    }
                }
            }

            if (collided) {
                parts[i].overlapping = true;
                parts[j].overlapping = true;
                if (collision_pts_out) {
                    collision_pts_out->push_back(best_mid);
                }
            }
        }
    }
}

void auto_nest_parts(std::vector<NestedGCodePart>& parts,
                     const NesterBedConfig& bed,
                     std::vector<Vec2>* collision_pts_out) {
    double gap = std::max(0.0, bed.part_gap_mm);
    double ref_tool_dia = 2.0;
    for (const auto& p : parts) {
        if (p.visible && p.meta.tool_dia_mm && *p.meta.tool_dia_mm > 0.0) {
            ref_tool_dia = *p.meta.tool_dia_mm;
            break;
        }
    }
    double eff_gap = std::max(gap, ref_tool_dia + bed.collision_margin_mm + 1.0);

    std::vector<size_t> order;
    for (size_t i = 0; i < parts.size(); ++i) {
        if (parts[i].visible) order.push_back(i);
    }

    double bx0 = 0.0, by0 = 0.0, bx1 = bed.width_mm, by1 = bed.height_mm;
    bed_bounds(bed, bx0, by0, bx1, by1);
    double bed_w = std::max(10.0, bx1 - bx0);
    double bed_h = std::max(10.0, by1 - by0);

    for (size_t idx : order) {
        auto& p = parts[idx];
        double w = p.local_max.x - p.local_min.x;
        double h = p.local_max.y - p.local_min.y;
        if (bed.allow_90deg_auto &&
            w > bed_w - 2.0 * eff_gap &&
            h <= bed_w - 2.0 * eff_gap &&
            w <= bed_h - 2.0 * eff_gap) {
            p.rot_deg = 90.0;
        }
    }

    auto part_dims = [](const NestedGCodePart& p) -> Vec2 {
        NestedGCodePart tmp = p;
        tmp.tx = 0.0;
        tmp.ty = 0.0;
        double x0 = 1e18, y0 = 1e18, x1 = -1e18, y1 = -1e18;
        for (const auto& s : tmp.segments) {
            if (s.is_rapid) continue;
            Vec2 a = transform_part_point(tmp, s.p0);
            Vec2 b = transform_part_point(tmp, s.p1);
            x0 = std::min({x0, a.x, b.x});
            y0 = std::min({y0, a.y, b.y});
            x1 = std::max({x1, a.x, b.x});
            y1 = std::max({y1, a.y, b.y});
        }
        if (x0 > x1) return {0.0, 0.0};
        return {x1 - x0, y1 - y0};
    };

    std::sort(order.begin(), order.end(), [&](size_t a, size_t b) {
        return part_dims(parts[a]).y > part_dims(parts[b]).y;
    });

    if (bed.use_polygon && bed.polygon.size() >= 3) {
        double tool_r = 0.5 * ref_tool_dia;
        double step = std::clamp(std::min(bed_w, bed_h) / 45.0, 8.0, 30.0);
        struct PlacedBox { double x0, y0, x1, y1; };
        std::vector<PlacedBox> placed;

        for (size_t idx : order) {
            auto& p = parts[idx];
            p.tx = 0.0;
            p.ty = 0.0;
            std::vector<std::pair<Vec2, Vec2>> base_segs;
            double x0 = 1e18, y0 = 1e18, x1 = -1e18, y1 = -1e18;
            for (const auto& s : p.segments) {
                if (s.is_rapid) continue;
                Vec2 a = transform_part_point(p, s.p0);
                Vec2 b = transform_part_point(p, s.p1);
                if (std::hypot(b.x - a.x, b.y - a.y) < 1e-6) continue;
                base_segs.push_back({a, b});
                x0 = std::min({x0, a.x, b.x});
                y0 = std::min({y0, a.y, b.y});
                x1 = std::max({x1, a.x, b.x});
                y1 = std::max({y1, a.y, b.y});
            }
            if (x0 > x1) continue;
            double pw = x1 - x0;
            double ph = y1 - y0;

            bool found = false;
            for (double cy = by0 + tool_r + 1.0; cy + ph <= by1 - tool_r + 1e-3 && !found; cy += step) {
                for (double cx = bx0 + tool_r + 1.0; cx + pw <= bx1 - tool_r + 1e-3; cx += step) {
                    bool box_ov = false;
                    for (const auto& pb : placed) {
                        if (!(cx + pw + eff_gap <= pb.x0 || pb.x1 + eff_gap <= cx ||
                              cy + ph + eff_gap <= pb.y0 || pb.y1 + eff_gap <= cy)) {
                            box_ov = true;
                            break;
                        }
                    }
                    if (box_ov) continue;

                    double dx = cx - x0;
                    double dy = cy - y0;
                    bool ok_in = true;
                    for (const auto& bs : base_segs) {
                        Vec2 wa{bs.first.x + dx, bs.first.y + dy};
                        Vec2 wb{bs.second.x + dx, bs.second.y + dy};
                        if (!seg_inside_polygon_with_margin(wa, wb, bed.polygon, tool_r)) {
                            ok_in = false;
                            break;
                        }
                    }
                    if (ok_in) {
                        p.tx = dx;
                        p.ty = dy;
                        placed.push_back({cx, cy, cx + pw, cy + ph});
                        found = true;
                        break;
                    }
                }
            }
            if (!found) {
                p.tx = bx0 + eff_gap - x0;
                p.ty = by0 + eff_gap - y0;
            }
        }
    } else {
        double cur_x = eff_gap;
        double cur_y = eff_gap;
        double shelf_h = 0.0;

        for (size_t idx : order) {
            auto& p = parts[idx];
            p.tx = 0.0;
            p.ty = 0.0;
            double x0 = 1e18, y0 = 1e18, x1 = -1e18, y1 = -1e18;
            for (const auto& s : p.segments) {
                if (s.is_rapid) continue;
                Vec2 a = transform_part_point(p, s.p0);
                Vec2 b = transform_part_point(p, s.p1);
                x0 = std::min({x0, a.x, b.x});
                y0 = std::min({y0, a.y, b.y});
                x1 = std::max({x1, a.x, b.x});
                y1 = std::max({y1, a.y, b.y});
            }
            if (x0 > x1) continue;
            double pw = x1 - x0;
            double ph = y1 - y0;

            if (cur_x > eff_gap && cur_x + pw + eff_gap > bed.width_mm) {
                cur_x = eff_gap;
                cur_y += shelf_h + eff_gap;
                shelf_h = 0.0;
            }
            p.tx = cur_x - x0;
            p.ty = cur_y - y0;
            cur_x += pw + eff_gap;
            shelf_h = std::max(shelf_h, ph);
        }
    }

    update_nester_layout_status(parts, bed, collision_pts_out);
}

std::string transform_part_gcode(const NestedGCodePart& part,
                                 bool strip_header,
                                 bool strip_footer) {
    double rad = part.rot_deg * kPi / 180.0;
    double cos_t = std::cos(rad);
    double sin_t = std::sin(rad);
    bool has_rot = std::abs(std::fmod(part.rot_deg, 360.0)) > 1e-6;
    bool has_mirror = (part.mirror_x || part.mirror_y);
    bool odd_mirror = (part.mirror_x != part.mirror_y);
    bool has_trans = (std::abs(part.tx) > 1e-6 || std::abs(part.ty) > 1e-6);

    double cur_x = 0.0, cur_y = 0.0;
    double cur_rx = 0.0, cur_ry = 0.0;
    bool abs_mode = true;
    const bool is_foam = part.meta.is_foam_gcode;
    const bool is_4ax = (is_foam && part.meta.is_4axis_foam);
    const char ax_lh = part.meta.ax_lh;
    const char ax_lv = part.meta.ax_lv;
    const char ax_rh = part.meta.ax_rh;
    const char ax_rv = part.meta.ax_rv;

    std::ostringstream out;
    bool passed_first_motion = false;

    for (const auto& pl : part.parsed_lines) {
        if (strip_footer && is_program_end_line(pl)) continue;
        if (strip_header && !passed_first_motion && is_pure_header_line(pl)) continue;
        // In Foam mode, strip standalone initial "Move to Entry Point" rapid because the Nester transition handles entry
        if (strip_header && is_foam && !passed_first_motion &&
            pl.comment.find("Move to Entry") != std::string::npos) {
            continue;
        }

        if (pl.words.empty()) {
            if (!strip_header || passed_first_motion || !pl.comment.empty()) {
                if (!pl.raw.empty()) out << pl.raw << "\n";
            }
            continue;
        }

        std::vector<GCodeWord> words = pl.words;
        int ix = -1, iy = -1, irx = -1, iry = -1, ii = -1, ij = -1;
        for (int k = 0; k < static_cast<int>(words.size()); ++k) {
            char L = words[k].letter;
            if (L == 'G') {
                int g = static_cast<int>(std::llround(words[k].value));
                if (g == 90) abs_mode = true;
                else if (g == 91) abs_mode = false;
                else if (odd_mirror && (g == 2 || g == 3)) {
                    // Odd reflection reverses arc handedness: G2 <-> G3
                    int ng = (g == 2) ? 3 : 2;
                    words[k].value = static_cast<double>(ng);
                    words[k].raw = "G" + std::to_string(ng);
                }
            } else if (L == ax_lh) ix = k;
            else if (L == ax_lv) iy = k;
            else if (is_4ax && L == ax_rh) irx = k;
            else if (is_4ax && L == ax_rv) iry = k;
            else if (L == 'I') ii = k;
            else if (L == 'J') ij = k;
        }

        bool has_xy = (ix >= 0 || iy >= 0);
        bool has_rxy = (irx >= 0 || iry >= 0);
        bool has_ij = (ii >= 0 || ij >= 0);
        if (has_xy || has_rxy) passed_first_motion = true;

        double raw_x = (ix >= 0) ? words[ix].value : cur_x;
        double raw_y = (iy >= 0) ? words[iy].value : cur_y;
        if (ix >= 0) cur_x = abs_mode ? words[ix].value : (cur_x + words[ix].value);
        if (iy >= 0) cur_y = abs_mode ? words[iy].value : (cur_y + words[iy].value);

        double raw_rx = (irx >= 0) ? words[irx].value : cur_rx;
        double raw_ry = (iry >= 0) ? words[iry].value : cur_ry;
        if (irx >= 0) cur_rx = abs_mode ? words[irx].value : (cur_rx + words[irx].value);
        if (iry >= 0) cur_ry = abs_mode ? words[iry].value : (cur_ry + words[iry].value);

        if (abs_mode && (has_rot || has_mirror || has_trans) && (has_xy || has_rxy || has_ij)) {
            if (has_xy) {
                if (has_rot || has_mirror) {
                    Vec2 tr = transform_part_point(part, {raw_x, raw_y});
                    set_or_insert_word(words, ax_lh, tr.x, 3);
                    set_or_insert_word(words, ax_lv, tr.y, 3);
                } else {
                    if (ix >= 0) set_or_insert_word(words, ax_lh, raw_x + part.tx, 3);
                    if (iy >= 0) set_or_insert_word(words, ax_lv, raw_y + part.ty, 3);
                }
            }
            if (has_rxy) {
                if (has_rot || has_mirror) {
                    Vec2 tr = transform_part_point(part, {raw_rx, raw_ry});
                    set_or_insert_word(words, ax_rh, tr.x, 3);
                    set_or_insert_word(words, ax_rv, tr.y, 3);
                } else {
                    if (irx >= 0) set_or_insert_word(words, ax_rh, raw_rx + part.tx, 3);
                    if (iry >= 0) set_or_insert_word(words, ax_rv, raw_ry + part.ty, 3);
                }
            }
            if (has_ij && (has_rot || has_mirror)) {
                double raw_i = (ii >= 0) ? words[ii].value : 0.0;
                double raw_j = (ij >= 0) ? words[ij].value : 0.0;
                if (part.mirror_x) raw_i = -raw_i;
                if (part.mirror_y) raw_j = -raw_j;
                double new_i = raw_i * cos_t - raw_j * sin_t;
                double new_j = raw_i * sin_t + raw_j * cos_t;
                set_or_insert_word(words, 'I', new_i, 3);
                set_or_insert_word(words, 'J', new_j, 3);
            }
        }

        for (size_t k = 0; k < words.size(); ++k) {
            if (k > 0) out << ' ';
            out << words[k].raw;
        }
        if (!pl.comment.empty()) {
            out << " ; " << pl.comment;
        }
        out << "\n";
    }
    return out.str();
}

void ensure_nester_transitions(NesterBedConfig& bed, size_t visible_part_count) {
    size_t need = visible_part_count + 1;
    if (bed.transitions.size() < need) {
        bed.transitions.resize(need);
    } else if (bed.transitions.size() > need) {
        bed.transitions.resize(need);
    }
}

Poly2D sample_transition_path(const Vec2& p_start, const Vec2& p_end, const NesterTransitionPath& tr) {
    if (tr.type == TransitionCurveType::Straight || tr.control_points.empty()) {
        return {p_start, p_end};
    }
    if (tr.type == TransitionCurveType::Polyline) {
        Poly2D out;
        out.reserve(tr.control_points.size() + 2);
        out.push_back(p_start);
        for (const auto& cp : tr.control_points) out.push_back(cp);
        out.push_back(p_end);
        return out;
    }

    // Bezier curve (De Casteljau evaluation over {p_start, cp..., p_end})
    std::vector<Vec2> ctrl;
    ctrl.reserve(tr.control_points.size() + 2);
    ctrl.push_back(p_start);
    for (const auto& cp : tr.control_points) ctrl.push_back(cp);
    ctrl.push_back(p_end);

    int samples = std::clamp(tr.bezier_samples, 8, 128);
    Poly2D out;
    out.reserve(static_cast<size_t>(samples) + 1);
    std::vector<Vec2> work(ctrl.size());
    for (int s = 0; s <= samples; ++s) {
        double t = static_cast<double>(s) / static_cast<double>(samples);
        work = ctrl;
        for (size_t k = work.size() - 1; k >= 1; --k) {
            for (size_t i = 0; i < k; ++i) {
                work[i] = {
                    work[i].x + (work[i + 1].x - work[i].x) * t,
                    work[i].y + (work[i + 1].y - work[i].y) * t
                };
            }
        }
        out.push_back(work[0]);
    }
    return out;
}

NesterTransitionPath auto_route_transition_path(const Vec2& p_start,
                                                const Vec2& p_end,
                                                const std::vector<NestedGCodePart>& parts,
                                                int ignore_part_a,
                                                int ignore_part_b,
                                                const NesterBedConfig& bed,
                                                TransitionCurveType desired_type) {
    NesterTransitionPath tr;
    tr.type = (desired_type == TransitionCurveType::Straight) ? TransitionCurveType::Bezier : desired_type;

    double pad = std::max(8.0, bed.foam_kerf_mm + bed.collision_margin_mm + 6.0);
    double bx0 = 0.0, by0 = 0.0, bx1 = bed.width_mm, by1 = bed.height_mm;
    bed_bounds(bed, bx0, by0, bx1, by1);

    // Collect combined AABB of any intervening visible parts that the straight segment crosses
    double obs_y0 = 1e18, obs_y1 = -1e18;
    bool has_obs = false;
    double sx0 = std::min(p_start.x, p_end.x) - pad;
    double sx1 = std::max(p_start.x, p_end.x) + pad;
    double sy0 = std::min(p_start.y, p_end.y) - pad;
    double sy1 = std::max(p_start.y, p_end.y) + pad;

    for (int i = 0; i < static_cast<int>(parts.size()); ++i) {
        if (!parts[static_cast<size_t>(i)].visible || i == ignore_part_a || i == ignore_part_b) continue;
        const auto& p = parts[static_cast<size_t>(i)];
        if (p.world_max.x < sx0 || p.world_min.x > sx1 ||
            p.world_max.y < sy0 || p.world_min.y > sy1) {
            continue;
        }
        obs_y0 = std::min(obs_y0, p.world_min.y - pad);
        obs_y1 = std::max(obs_y1, p.world_max.y + pad);
        has_obs = true;
    }

    if (!has_obs) {
        // Gentle offset curve even with no obstacle so user has 2 draggable handles ready
        Vec2 d = p_end - p_start;
        double L = std::hypot(d.x, d.y);
        Vec2 n = (L > 1e-4) ? Vec2{-d.y / L, d.x / L} : Vec2{0.0, 1.0};
        double h = std::clamp(L * 0.12, 10.0, 35.0);
        Vec2 c1{p_start.x + d.x * 0.33 + n.x * h, p_start.y + d.y * 0.33 + n.y * h};
        Vec2 c2{p_start.x + d.x * 0.67 + n.x * h, p_start.y + d.y * 0.67 + n.y * h};
        tr.control_points = {c1, c2};
        return tr;
    }

    // Choose upper or lower clearance corridor (whichever is shorter & inside bed)
    double mid_y = 0.5 * (p_start.y + p_end.y);
    double y_up = std::min(by1 - 5.0, obs_y1);
    double y_dn = std::max(by0 + 5.0, obs_y0);
    double cost_up = std::abs(y_up - p_start.y) + std::abs(y_up - p_end.y);
    double cost_dn = std::abs(y_dn - p_start.y) + std::abs(y_dn - p_end.y);
    double route_y = (cost_up <= cost_dn) ? y_up : y_dn;
    if (std::abs(route_y - mid_y) < 5.0) route_y = (y_up - mid_y > mid_y - y_dn) ? y_up : y_dn;

    double x1 = p_start.x + (p_end.x - p_start.x) * 0.25;
    double x2 = p_start.x + (p_end.x - p_start.x) * 0.75;
    tr.control_points = {{x1, route_y}, {x2, route_y}};
    return tr;
}

PartEndpointsWorld part_endpoints_world(const NestedGCodePart& part) {
    PartEndpointsWorld ep;
    Vec2 le = part.local_center, lx = part.local_center;
    bool found_l = false;
    for (const auto& s : part.segments) {
        if (s.is_rapid) continue;
        if (!found_l) { le = s.p0; found_l = true; }
        lx = s.p1;
    }
    if (!found_l && !part.segments.empty()) {
        le = part.segments.front().p0;
        lx = part.segments.back().p1;
    }
    ep.l_entry = transform_part_point(part, le);
    ep.l_exit  = transform_part_point(part, lx);

    if (part.meta.is_4axis_foam && !part.segments_r.empty()) {
        Vec2 re = part.local_center, rx = part.local_center;
        bool found_r = false;
        for (const auto& s : part.segments_r) {
            if (s.is_rapid) continue;
            if (!found_r) { re = s.p0; found_r = true; }
            rx = s.p1;
        }
        if (!found_r) {
            re = part.segments_r.front().p0;
            rx = part.segments_r.back().p1;
        }
        ep.r_entry = transform_part_point(part, re);
        ep.r_exit  = transform_part_point(part, rx);
    } else {
        ep.r_entry = ep.l_entry;
        ep.r_exit  = ep.l_exit;
    }
    return ep;
}

std::vector<bool> check_transition_collisions(const std::vector<NestedGCodePart>& parts,
                                              const NesterBedConfig& bed,
                                              std::vector<Vec2>* hit_pts_out) {
    if (hit_pts_out) hit_pts_out->clear();
    std::vector<int> vis;
    for (int i = 0; i < static_cast<int>(parts.size()); ++i) {
        if (parts[static_cast<size_t>(i)].visible) vis.push_back(i);
    }
    size_t n_legs = vis.size() + 1;
    std::vector<bool> hits(n_legs, false);
    if (vis.empty()) return hits;

    double req_d = std::max(0.5, 0.5 * bed.foam_kerf_mm + std::max(0.0, bed.collision_margin_mm));
    double req_d2 = req_d * req_d;

    // Precompute cutting segments for each visible part
    std::vector<std::vector<std::pair<Vec2, Vec2>>> part_segs(vis.size());
    for (size_t vi = 0; vi < vis.size(); ++vi) {
        const auto& p = parts[static_cast<size_t>(vis[vi])];
        for (const auto& s : p.segments) {
            if (s.is_rapid) continue;
            if (std::hypot(s.p1.x - s.p0.x, s.p1.y - s.p0.y) < 1e-6) continue;
            part_segs[vi].push_back({transform_part_point(p, s.p0), transform_part_point(p, s.p1)});
        }
    }

    // Only check inter-part legs (1 .. vis.size()-1); Origin->#1 and #N->Origin are not drawn/assumed
    for (size_t leg = 1; leg < vis.size(); ++leg) {
        Vec2 p_start = part_endpoints_world(parts[static_cast<size_t>(vis[leg - 1])]).l_exit;
        Vec2 p_end   = part_endpoints_world(parts[static_cast<size_t>(vis[leg])]).l_entry;
        int skip_a = static_cast<int>(leg - 1);
        int skip_b = static_cast<int>(leg);

        NesterTransitionPath tr = (leg < bed.transitions.size()) ? bed.transitions[leg] : NesterTransitionPath{};
        Poly2D poly = sample_transition_path(p_start, p_end, tr);
        if (poly.size() < 2) continue;

        bool hit_leg = false;
        for (size_t vi = 0; vi < vis.size() && !hit_leg; ++vi) {
            if (static_cast<int>(vi) == skip_a || static_cast<int>(vi) == skip_b) continue;
            const auto& p = parts[static_cast<size_t>(vis[vi])];
            for (size_t k = 0; k + 1 < poly.size() && !hit_leg; ++k) {
                Vec2 a = poly[k], b = poly[k + 1];
                if (std::max(a.x, b.x) + req_d < p.world_min.x || std::min(a.x, b.x) - req_d > p.world_max.x ||
                    std::max(a.y, b.y) + req_d < p.world_min.y || std::min(a.y, b.y) - req_d > p.world_max.y) {
                    continue;
                }
                for (const auto& ps : part_segs[vi]) {
                    Vec2 mid;
                    if (seg_seg_dist2(a, b, ps.first, ps.second, &mid) < req_d2) {
                        hit_leg = true;
                        if (hit_pts_out) hit_pts_out->push_back(mid);
                        break;
                    }
                }
            }
        }
        hits[leg] = hit_leg;
    }
    return hits;
}

std::string export_merged_gcode(const std::vector<NestedGCodePart>& parts,
                                const NesterBedConfig& bed) {
    std::vector<const NestedGCodePart*> active;
    for (const auto& p : parts) {
        if (p.visible && !p.parsed_lines.empty()) active.push_back(&p);
    }
    if (active.empty()) return "";

    const GCodeMetadata& ref = active[0]->meta;
    auto sanitize_attr_name = [](const std::string& s) {
        std::string out;
        out.reserve(s.size());
        for (char ch : s) {
            if (ch == '"' || ch == '\r' || ch == '\n') out.push_back('_');
            else out.push_back(ch);
        }
        return out;
    };

    if (bed.machine_mode == NesterMachineMode::FoamCutter) {
        const bool is_4ax = ref.is_4axis_foam;
        const char ax_lh = ref.ax_lh, ax_lv = ref.ax_lv, ax_rh = ref.ax_rh, ax_rv = ref.ax_rv;
        const std::string sp_cmd = ref.spindle_cmd.empty() ? "M3" : ref.spindle_cmd;
        const double s_val = ref.spindle_rpm.value_or(1000.0);

        std::ostringstream g;
        g << std::fixed << std::setprecision(3);
        g << "; ========================================================\n";
        g << "; WingGenerator C++20 G-code Nester (Merged Foam Cutter Program)\n";
        g << "; WINGGEN_NESTER_PROJECT_V1\n";
        g << "; NESTER_BED mode=foam width=" << bed.width_mm
          << " height=" << bed.height_mm
          << " gap=" << bed.part_gap_mm
          << " margin=" << bed.collision_margin_mm
          << " kerf=" << bed.foam_kerf_mm
          << " travel_f=" << bed.foam_travel_feed
          << " span=" << bed.foam_block_span_mm
          << " wire_dist=" << bed.foam_wire_dist_mm
          << " wire_on=" << (bed.foam_wire_always_on ? 1 : 0)
          << " ret_home=" << (bed.foam_return_home ? 1 : 0)
          << " poly_mode=" << (bed.use_polygon ? 1 : 0);
        if (!bed.polygon.empty()) {
            g << " poly=\"";
            for (size_t i = 0; i < bed.polygon.size(); ++i) {
                if (i > 0) g << ";";
                g << bed.polygon[i].x << "," << bed.polygon[i].y;
            }
            g << "\"";
        }
        g << "\n";

        // Embed editable transition paths so reloading the merged G-code restores every curve
        for (size_t ti = 0; ti < bed.transitions.size(); ++ti) {
            const auto& tr = bed.transitions[ti];
            if (tr.type == TransitionCurveType::Straight && tr.control_points.empty() && !tr.use_g0_rapid && tr.feed_mm_min <= 0.0) {
                continue;
            }
            g << "; NESTER_TRANS idx=" << ti
              << " type=" << static_cast<int>(tr.type)
              << " g0=" << (tr.use_g0_rapid ? 1 : 0)
              << " feed=" << tr.feed_mm_min
              << " samples=" << tr.bezier_samples
              << " pts=\"";
            for (size_t k = 0; k < tr.control_points.size(); ++k) {
                if (k > 0) g << ";";
                g << tr.control_points[k].x << "," << tr.control_points[k].y;
            }
            g << "\"\n";
        }

        g << "; Parts: " << active.size() << " | Mode: " << (is_4ax ? "4-Axis Hot Wire" : "2-DOF Hot Wire")
          << " | Bed: " << std::setprecision(1) << bed.width_mm << " x " << bed.height_mm << " mm\n";
        g << "; ========================================================\n";
        g << std::setprecision(3);
        g << "G21 ; Set units to millimeters\n";
        g << "G90 ; Absolute positioning\n";
        if (is_4ax) {
            g << "G0 " << ax_lh << "0.000 " << ax_lv << "0.000 "
              << ax_rh << "0.000 " << ax_rv << "0.000 ; Start at Home\n";
        } else {
            g << "G0 " << ax_lh << "0.000 " << ax_lv << "0.000 ; Start at Home\n";
        }
        if (bed.foam_wire_always_on) {
            g << sp_cmd << " S" << std::setprecision(1) << s_val << " ; Wire heat ON\n";
        }
        g << std::setprecision(3) << "\n";

        auto emit_transition = [&](size_t leg_idx,
                                   const Vec2& l0, const Vec2& l1,
                                   const Vec2& r0, const Vec2& r1,
                                   const std::string& label) {
            NesterTransitionPath tr = (leg_idx < bed.transitions.size()) ? bed.transitions[leg_idx] : NesterTransitionPath{};
            Poly2D pts = sample_transition_path(l0, l1, tr);
            if (pts.size() < 2) return;
            double feed = (tr.feed_mm_min > 1e-3) ? tr.feed_mm_min : std::max(10.0, bed.foam_travel_feed);
            const char* cname = (tr.type == TransitionCurveType::Bezier) ? "Bezier"
                              : (tr.type == TransitionCurveType::Polyline ? "Polyline" : "Straight");
            g << "; --- Transition " << leg_idx << ": " << label << " (" << cname << ") ---\n";

            // Compute cumulative arc length for smooth 4-axis R-offset blending
            std::vector<double> cum(pts.size(), 0.0);
            for (size_t k = 1; k < pts.size(); ++k) cum[k] = cum[k - 1] + dist(pts[k - 1], pts[k]);
            double tot_l = std::max(cum.back(), 1e-6);
            Vec2 d_start = r0 - l0;
            Vec2 d_end   = r1 - l1;

            for (size_t k = 1; k < pts.size(); ++k) {
                double u = cum[k] / tot_l;
                Vec2 lp = pts[k];
                Vec2 rp = lp + d_start * (1.0 - u) + d_end * u;
                if (tr.use_g0_rapid) {
                    if (is_4ax) {
                        g << "G0 " << ax_lh << lp.x << " " << ax_lv << lp.y
                          << " " << ax_rh << rp.x << " " << ax_rv << rp.y << "\n";
                    } else {
                        g << "G0 " << ax_lh << lp.x << " " << ax_lv << lp.y << "\n";
                    }
                } else {
                    if (is_4ax) {
                        g << "G1 " << ax_lh << lp.x << " " << ax_lv << lp.y
                          << " " << ax_rh << rp.x << " " << ax_rv << rp.y
                          << " F" << std::setprecision(1) << feed << std::setprecision(3) << "\n";
                    } else {
                        g << "G1 " << ax_lh << lp.x << " " << ax_lv << lp.y
                          << " F" << std::setprecision(1) << feed << std::setprecision(3) << "\n";
                    }
                }
            }
        };

        Vec2 cur_l{0.0, 0.0}, cur_r{0.0, 0.0};
        for (size_t i = 0; i < active.size(); ++i) {
            const auto& p = *active[i];
            PartEndpointsWorld ep = part_endpoints_world(p);
            emit_transition(i, cur_l, ep.l_entry, cur_r, ep.r_entry,
                            (i == 0 ? "Home -> " : (active[i - 1]->name + " -> ")) + p.name);

            if (!bed.foam_wire_always_on) {
                g << sp_cmd << " S" << std::setprecision(1) << s_val << " ; Wire heat ON\n" << std::setprecision(3);
            }
            g << "; --------------------------------------------------------\n";
            g << "; PART " << (i + 1) << "/" << active.size() << ": " << p.name
              << " (dX=" << std::setprecision(2) << p.tx
              << ", dY=" << p.ty << ", Rot=" << p.rot_deg
              << " deg, FlipX=" << (p.mirror_x ? "Y" : "N")
              << ", FlipY=" << (p.mirror_y ? "Y" : "N") << ")\n";
            g << std::setprecision(6);
            g << "; NESTER_PART_BEGIN name=\"" << sanitize_attr_name(p.name) << "\""
              << " tx=" << p.tx << " ty=" << p.ty
              << " rot=" << p.rot_deg
              << " mx=" << (p.mirror_x ? 1 : 0)
              << " my=" << (p.mirror_y ? 1 : 0)
              << " cx=" << p.local_center.x
              << " cy=" << p.local_center.y
              << " is4ax=" << (is_4ax ? 1 : 0)
              << " ax=\"" << ax_lh << ax_lv << ax_rh << ax_rv << "\""
              << " visible=1\n";
            g << "; --------------------------------------------------------\n";
            g << std::setprecision(3);
            g << transform_part_gcode(p, /*strip_header=*/true, /*strip_footer=*/true);
            g << "; NESTER_PART_END\n";
            if (!bed.foam_wire_always_on) {
                g << "M5 ; Wire heat OFF\n";
            }
            g << "\n";
            cur_l = ep.l_exit;
            cur_r = ep.r_exit;
        }

        if (bed.foam_return_home) {
            emit_transition(active.size(), cur_l, {0.0, 0.0}, cur_r, {0.0, 0.0},
                            active.back()->name + " -> Home");
        }

        g << "; --- Program End ---\n";
        g << "M5 ; Wire heat OFF\n";
        g << "M30 ; End of program\n";
        return g.str();
    }

    double safe_z = std::max(bed.safe_z_mm, ref.safe_z_mm);

    std::ostringstream g;
    g << std::fixed << std::setprecision(3);
    g << "; ========================================================\n";
    g << "; WingGenerator C++20 G-code Nester (Merged Milling Program)\n";
    g << "; WINGGEN_NESTER_PROJECT_V1\n";
    g << "; NESTER_BED width=" << bed.width_mm
      << " height=" << bed.height_mm
      << " gap=" << bed.part_gap_mm
      << " margin=" << bed.collision_margin_mm
      << " safe_z=" << bed.safe_z_mm
      << " poly_mode=" << (bed.use_polygon ? 1 : 0);
    if (!bed.polygon.empty()) {
        g << " poly=\"";
        for (size_t i = 0; i < bed.polygon.size(); ++i) {
            if (i > 0) g << ";";
            g << bed.polygon[i].x << "," << bed.polygon[i].y;
        }
        g << "\"";
    }
    g << "\n";
    g << "; Parts: " << active.size()
      << " | Bed: " << std::setprecision(1) << bed.width_mm << " x " << bed.height_mm << " mm\n";
    if (ref.tool_dia_mm) {
        g << "; Tool: Endmill " << *ref.tool_dia_mm << "mm diameter\n";
    }
    if (ref.mat_thick_mm) {
        g << "; Material Thickness: " << *ref.mat_thick_mm << "mm\n";
    }
    if (ref.feed_rate || ref.spindle_rpm) {
        g << "; Cut Feed: F" << ref.feed_rate.value_or(1000.0)
          << ", Spindle Speed: S" << static_cast<int>(std::llround(ref.spindle_rpm.value_or(5000.0))) << "\n";
    }
    g << "; ========================================================\n";
    g << std::setprecision(3);
    g << "G21 ; Units: Millimeters\n";
    g << "G90 ; Coordinate system: Absolute\n";
    g << "G17 ; Plane selection: XY\n";
    g << "G0 Z" << safe_z << " ; Safe clearance height\n";
    if (ref.spindle_rpm) {
        g << "M3 S" << static_cast<int>(std::llround(*ref.spindle_rpm)) << " ; Spindle ON\n";
    }
    g << "\n";

    for (size_t i = 0; i < active.size(); ++i) {
        const auto& p = *active[i];
        g << "; --------------------------------------------------------\n";
        g << "; PART " << (i + 1) << "/" << active.size() << ": " << p.name
          << " (dX=" << std::setprecision(2) << p.tx
          << ", dY=" << p.ty << ", Rot=" << p.rot_deg
          << " deg, FlipX=" << (p.mirror_x ? "Y" : "N")
          << ", FlipY=" << (p.mirror_y ? "Y" : "N") << ")\n";
        g << std::setprecision(6);
        g << "; NESTER_PART_BEGIN name=\"" << sanitize_attr_name(p.name) << "\""
          << " tx=" << p.tx << " ty=" << p.ty
          << " rot=" << p.rot_deg
          << " mx=" << (p.mirror_x ? 1 : 0)
          << " my=" << (p.mirror_y ? 1 : 0)
          << " cx=" << p.local_center.x
          << " cy=" << p.local_center.y
          << " visible=1\n";
        g << "; --------------------------------------------------------\n";
        g << std::setprecision(3);
        g << transform_part_gcode(p, /*strip_header=*/true, /*strip_footer=*/true);
        g << "; NESTER_PART_END\n";
        g << "G0 Z" << safe_z << " ; Retract after part " << (i + 1) << "\n\n";
    }

    g << "; --- Program End ---\n";
    g << "G0 Z" << safe_z << " ; Final retract\n";
    g << "M5 ; Spindle OFF\n";
    g << "M30 ; End of program\n";
    return g.str();
}

namespace {

bool parse_kv_double(const std::string& line, const std::string& key, double& out) {
    std::string pat = key + "=";
    size_t pos = line.find(pat);
    if (pos == std::string::npos) return false;
    pos += pat.size();
    char* endp = nullptr;
    double v = std::strtod(line.c_str() + pos, &endp);
    if (endp == line.c_str() + pos) return false;
    out = v;
    return true;
}

bool parse_kv_int(const std::string& line, const std::string& key, int& out) {
    double v = 0.0;
    if (!parse_kv_double(line, key, v)) return false;
    out = static_cast<int>(std::llround(v));
    return true;
}

std::string parse_kv_quoted(const std::string& line, const std::string& key) {
    std::string pat = key + "=\"";
    size_t pos = line.find(pat);
    if (pos == std::string::npos) return "";
    pos += pat.size();
    size_t endq = line.find('"', pos);
    if (endq == std::string::npos) return line.substr(pos);
    return line.substr(pos, endq - pos);
}

std::string inverse_transform_part_gcode_block(const std::string& block_text,
                                               double tx, double ty, double rot_deg,
                                               bool mirror_x, bool mirror_y,
                                               double cx, double cy,
                                               bool is_4ax = false,
                                               char ax_lh = 'X', char ax_lv = 'Y',
                                               char ax_rh = 'A', char ax_rv = 'Z') {
    double rad = -rot_deg * kPi / 180.0;
    double cos_t = std::cos(rad);
    double sin_t = std::sin(rad);
    bool has_rot = std::abs(std::fmod(rot_deg, 360.0)) > 1e-6;
    bool has_mirror = (mirror_x || mirror_y);
    bool odd_mirror = (mirror_x != mirror_y);
    bool has_trans = (std::abs(tx) > 1e-6 || std::abs(ty) > 1e-6);

    auto inv_pt = [&](double wx, double wy) -> Vec2 {
        double dx = wx - tx - cx;
        double dy = wy - ty - cy;
        double rx = dx * cos_t - dy * sin_t;
        double ry = dx * sin_t + dy * cos_t;
        if (mirror_x) rx = -rx;
        if (mirror_y) ry = -ry;
        return {cx + rx, cy + ry};
    };

    double cur_wx = 0.0, cur_wy = 0.0;
    double cur_wrx = 0.0, cur_wry = 0.0;
    bool abs_mode = true;

    std::istringstream iss(block_text);
    std::ostringstream out;
    std::string raw_line;
    while (std::getline(iss, raw_line)) {
        if (!raw_line.empty() && raw_line.back() == '\r') raw_line.pop_back();
        GCodeParsedLine pl = parse_single_line(raw_line);
        if (pl.words.empty()) {
            if (!raw_line.empty()) out << raw_line << "\n";
            continue;
        }
        std::vector<GCodeWord> words = pl.words;
        int ix = -1, iy = -1, irx = -1, iry = -1, ii = -1, ij = -1;
        for (int k = 0; k < static_cast<int>(words.size()); ++k) {
            char L = words[k].letter;
            if (L == 'G') {
                int g = static_cast<int>(std::llround(words[k].value));
                if (g == 90) abs_mode = true;
                else if (g == 91) abs_mode = false;
                else if (odd_mirror && (g == 2 || g == 3)) {
                    int ng = (g == 2) ? 3 : 2;
                    words[k].value = static_cast<double>(ng);
                    words[k].raw = "G" + std::to_string(ng);
                }
            } else if (L == ax_lh) ix = k;
            else if (L == ax_lv) iy = k;
            else if (is_4ax && L == ax_rh) irx = k;
            else if (is_4ax && L == ax_rv) iry = k;
            else if (L == 'I') ii = k;
            else if (L == 'J') ij = k;
        }

        bool has_xy = (ix >= 0 || iy >= 0);
        bool has_rxy = (irx >= 0 || iry >= 0);
        bool has_ij = (ii >= 0 || ij >= 0);
        double wx = (ix >= 0) ? words[ix].value : cur_wx;
        double wy = (iy >= 0) ? words[iy].value : cur_wy;
        if (ix >= 0) cur_wx = abs_mode ? words[ix].value : (cur_wx + words[ix].value);
        if (iy >= 0) cur_wy = abs_mode ? words[iy].value : (cur_wy + words[iy].value);

        double wrx = (irx >= 0) ? words[irx].value : cur_wrx;
        double wry = (iry >= 0) ? words[iry].value : cur_wry;
        if (irx >= 0) cur_wrx = abs_mode ? words[irx].value : (cur_wrx + words[irx].value);
        if (iry >= 0) cur_wry = abs_mode ? words[iry].value : (cur_wry + words[iry].value);

        if (abs_mode && (has_rot || has_mirror || has_trans) && (has_xy || has_rxy || has_ij)) {
            if (has_xy) {
                if (has_rot || has_mirror) {
                    Vec2 lp = inv_pt(wx, wy);
                    set_or_insert_word(words, ax_lh, lp.x, 3);
                    set_or_insert_word(words, ax_lv, lp.y, 3);
                } else {
                    if (ix >= 0) set_or_insert_word(words, ax_lh, wx - tx, 3);
                    if (iy >= 0) set_or_insert_word(words, ax_lv, wy - ty, 3);
                }
            }
            if (has_rxy) {
                if (has_rot || has_mirror) {
                    Vec2 lp = inv_pt(wrx, wry);
                    set_or_insert_word(words, ax_rh, lp.x, 3);
                    set_or_insert_word(words, ax_rv, lp.y, 3);
                } else {
                    if (irx >= 0) set_or_insert_word(words, ax_rh, wrx - tx, 3);
                    if (iry >= 0) set_or_insert_word(words, ax_rv, wry - ty, 3);
                }
            }
            if (has_ij && (has_rot || has_mirror)) {
                double wi = (ii >= 0) ? words[ii].value : 0.0;
                double wj = (ij >= 0) ? words[ij].value : 0.0;
                double ri = wi * cos_t - wj * sin_t;
                double rj = wi * sin_t + wj * cos_t;
                if (mirror_x) ri = -ri;
                if (mirror_y) rj = -rj;
                set_or_insert_word(words, 'I', ri, 3);
                set_or_insert_word(words, 'J', rj, 3);
            }
        }

        for (size_t k = 0; k < words.size(); ++k) {
            if (k > 0) out << ' ';
            out << words[k].raw;
        }
        if (!pl.comment.empty()) {
            out << " ; " << pl.comment;
        }
        out << "\n";
    }
    return out.str();
}

}  // namespace

bool is_nester_bundle_gcode(const std::string& gcode_text) {
    return gcode_text.find("WINGGEN_NESTER_PROJECT_V1") != std::string::npos &&
           gcode_text.find("NESTER_PART_BEGIN") != std::string::npos;
}

bool load_nester_bundle_gcode(const std::string& gcode_text,
                              NesterBedConfig& bed_out,
                              std::vector<NestedGCodePart>& parts_out,
                              std::string* err_out) {
    if (!is_nester_bundle_gcode(gcode_text)) {
        if (err_out) *err_out = "G-code Nester の埋め込みレイアウト情報が見つかりません。";
        return false;
    }

    NesterBedConfig bed = bed_out;
    bed.transitions.clear();
    std::vector<NestedGCodePart> loaded_parts;
    std::ostringstream shared_hdr;

    std::istringstream iss(gcode_text);
    std::string line;
    bool seen_first_part = false;
    bool in_part = false;
    std::string cur_name;
    double cur_tx = 0.0, cur_ty = 0.0, cur_rot = 0.0, cur_cx = 0.0, cur_cy = 0.0;
    int cur_mx = 0, cur_my = 0, cur_vis = 1, cur_is4ax = 0;
    char cur_ax_lh = 'X', cur_ax_lv = 'Y', cur_ax_rh = 'A', cur_ax_rv = 'Z';
    std::ostringstream cur_block;

    while (std::getline(iss, line)) {
        if (!line.empty() && line.back() == '\r') line.pop_back();

        if (!seen_first_part && line.find("NESTER_BED") != std::string::npos) {
            bed.machine_mode = (line.find("mode=foam") != std::string::npos)
                                   ? NesterMachineMode::FoamCutter
                                   : NesterMachineMode::Milling;
            parse_kv_double(line, "width", bed.width_mm);
            parse_kv_double(line, "height", bed.height_mm);
            parse_kv_double(line, "gap", bed.part_gap_mm);
            parse_kv_double(line, "margin", bed.collision_margin_mm);
            parse_kv_double(line, "safe_z", bed.safe_z_mm);
            parse_kv_double(line, "kerf", bed.foam_kerf_mm);
            parse_kv_double(line, "travel_f", bed.foam_travel_feed);
            parse_kv_double(line, "span", bed.foam_block_span_mm);
            parse_kv_double(line, "wire_dist", bed.foam_wire_dist_mm);
            int wo = 1, rh = 1;
            if (parse_kv_int(line, "wire_on", wo)) bed.foam_wire_always_on = (wo != 0);
            if (parse_kv_int(line, "ret_home", rh)) bed.foam_return_home = (rh != 0);
            int pm = 0;
            if (parse_kv_int(line, "poly_mode", pm)) bed.use_polygon = (pm != 0);
            std::string pstr = parse_kv_quoted(line, "poly");
            if (!pstr.empty()) {
                bed.polygon.clear();
                std::istringstream pss(pstr);
                std::string tok;
                while (std::getline(pss, tok, ';')) {
                    size_t comma = tok.find(',');
                    if (comma != std::string::npos) {
                        try {
                            double px = std::stod(tok.substr(0, comma));
                            double py = std::stod(tok.substr(comma + 1));
                            bed.polygon.push_back({px, py});
                        } catch (...) {}
                    }
                }
            }
            continue;
        }

        if (!seen_first_part && line.find("NESTER_TRANS") != std::string::npos) {
            int tidx = -1, ttype = 0, tg0 = 0, tsamp = 24;
            double tfeed = 0.0;
            if (parse_kv_int(line, "idx", tidx) && tidx >= 0 && tidx < 1024) {
                parse_kv_int(line, "type", ttype);
                parse_kv_int(line, "g0", tg0);
                parse_kv_double(line, "feed", tfeed);
                parse_kv_int(line, "samples", tsamp);
                NesterTransitionPath tr;
                tr.type = static_cast<TransitionCurveType>(std::clamp(ttype, 0, 2));
                tr.use_g0_rapid = (tg0 != 0);
                tr.feed_mm_min = tfeed;
                tr.bezier_samples = std::clamp(tsamp, 8, 128);
                std::string pts_s = parse_kv_quoted(line, "pts");
                if (!pts_s.empty()) {
                    std::istringstream pss(pts_s);
                    std::string tok;
                    while (std::getline(pss, tok, ';')) {
                        size_t comma = tok.find(',');
                        if (comma != std::string::npos) {
                            try {
                                tr.control_points.push_back({std::stod(tok.substr(0, comma)), std::stod(tok.substr(comma + 1))});
                            } catch (...) {}
                        }
                    }
                }
                if (bed.transitions.size() <= static_cast<size_t>(tidx)) {
                    bed.transitions.resize(static_cast<size_t>(tidx) + 1);
                }
                bed.transitions[static_cast<size_t>(tidx)] = std::move(tr);
            }
            continue;
        }

        if (line.find("NESTER_PART_BEGIN") != std::string::npos) {
            seen_first_part = true;
            in_part = true;
            cur_name = parse_kv_quoted(line, "name");
            if (cur_name.empty()) cur_name = "Part_" + std::to_string(loaded_parts.size() + 1);
            cur_tx = cur_ty = cur_rot = cur_cx = cur_cy = 0.0;
            cur_mx = cur_my = 0;
            cur_vis = 1;
            cur_is4ax = 0;
            cur_ax_lh = 'X'; cur_ax_lv = 'Y'; cur_ax_rh = 'A'; cur_ax_rv = 'Z';
            parse_kv_double(line, "tx", cur_tx);
            parse_kv_double(line, "ty", cur_ty);
            parse_kv_double(line, "rot", cur_rot);
            parse_kv_int(line, "mx", cur_mx);
            parse_kv_int(line, "my", cur_my);
            parse_kv_double(line, "cx", cur_cx);
            parse_kv_double(line, "cy", cur_cy);
            parse_kv_int(line, "visible", cur_vis);
            parse_kv_int(line, "is4ax", cur_is4ax);
            std::string ax_s = parse_kv_quoted(line, "ax");
            if (ax_s.size() >= 4) {
                cur_ax_lh = ax_s[0]; cur_ax_lv = ax_s[1];
                cur_ax_rh = ax_s[2]; cur_ax_rv = ax_s[3];
            }
            cur_block.str("");
            cur_block.clear();
            continue;
        }

        if (in_part && line.find("NESTER_PART_END") != std::string::npos) {
            in_part = false;
            std::string local_body = inverse_transform_part_gcode_block(
                cur_block.str(), cur_tx, cur_ty, cur_rot, cur_mx != 0, cur_my != 0, cur_cx, cur_cy,
                cur_is4ax != 0, cur_ax_lh, cur_ax_lv, cur_ax_rh, cur_ax_rv);
            std::string full_part_gcode = shared_hdr.str() + local_body + "M5\nM30\n";
            NestedGCodePart part = parse_gcode_part(full_part_gcode, cur_name);
            part.tx = cur_tx;
            part.ty = cur_ty;
            part.rot_deg = cur_rot;
            part.mirror_x = (cur_mx != 0);
            part.mirror_y = (cur_my != 0);
            part.visible = (cur_vis != 0);

            // Compensate any sub-micron local_center drift so repeated save/load is 100% drift-free
            Vec2 d{cur_cx - part.local_center.x, cur_cy - part.local_center.y};
            if (std::hypot(d.x, d.y) > 1e-6 && std::hypot(d.x, d.y) < 1.0) {
                double rad = cur_rot * kPi / 180.0;
                double c = std::cos(rad), s = std::sin(rad);
                double mdx = part.mirror_x ? -d.x : d.x;
                double mdy = part.mirror_y ? -d.y : d.y;
                double rdx = mdx * c - mdy * s;
                double rdy = mdx * s + mdy * c;
                part.tx += (d.x - rdx);
                part.ty += (d.y - rdy);
            }

            loaded_parts.push_back(std::move(part));
            continue;
        }

        if (in_part) {
            // Skip decorative separator comments inserted right after NESTER_PART_BEGIN
            if (line.rfind("; ----", 0) == 0) continue;
            cur_block << line << "\n";
        } else if (!seen_first_part) {
            // Preserve shared machining metadata & modal header for each restored part
            if (line.find("WINGGEN_NESTER_PROJECT_V1") != std::string::npos) continue;
            if (line.find("Parts:") != std::string::npos && line.find("Bed:") != std::string::npos) continue;
            if (line.rfind("; ----", 0) == 0 || line.rfind("; PART ", 0) == 0) continue;
            if (line.find("; --- Transition") != std::string::npos) continue;
            if (bed.machine_mode == NesterMachineMode::FoamCutter && line.find("Start at Home") != std::string::npos) continue;
            shared_hdr << line << "\n";
        }
    }

    if (loaded_parts.empty()) {
        if (err_out) *err_out = "結合Gコード内に有効なパーツが見つかりませんでした。";
        return false;
    }

    ensure_nester_transitions(bed, loaded_parts.size());
    bed_out = bed;
    parts_out = std::move(loaded_parts);
    return true;
}

std::pair<Vec2, Vec2> part_entry_exit_world(const NestedGCodePart& part) {
    PartEndpointsWorld ep = part_endpoints_world(part);
    return {ep.l_entry, ep.l_exit};
}

double compute_inter_part_rapid_distance(const std::vector<NestedGCodePart>& parts) {
    double total = 0.0;
    Vec2 cur{0.0, 0.0};
    for (const auto& p : parts) {
        if (!p.visible) continue;
        auto [en, ex] = part_entry_exit_world(p);
        total += std::hypot(en.x - cur.x, en.y - cur.y);
        cur = ex;
    }
    return total;
}

void optimize_cutting_order(std::vector<NestedGCodePart>& parts,
                            double* before_dist_out,
                            double* after_dist_out) {
    double before_d = compute_inter_part_rapid_distance(parts);
    if (before_dist_out) *before_dist_out = before_d;

    std::vector<int> vis_idx;
    std::vector<int> hid_idx;
    for (int i = 0; i < static_cast<int>(parts.size()); ++i) {
        if (parts[static_cast<size_t>(i)].visible) vis_idx.push_back(i);
        else hid_idx.push_back(i);
    }

    const int n = static_cast<int>(vis_idx.size());
    if (n <= 1) {
        if (after_dist_out) *after_dist_out = before_d;
        return;
    }

    std::vector<Vec2> entry(n), exit_pt(n);
    for (int i = 0; i < n; ++i) {
        auto [en, ex] = part_entry_exit_world(parts[static_cast<size_t>(vis_idx[i])]);
        entry[i] = en;
        exit_pt[i] = ex;
    }

    std::vector<double> d0(n, 0.0);
    std::vector<double> dist_mat(static_cast<size_t>(n * n), 0.0);
    for (int i = 0; i < n; ++i) {
        d0[i] = std::hypot(entry[i].x, entry[i].y);
        for (int j = 0; j < n; ++j) {
            dist_mat[static_cast<size_t>(i * n + j)] =
                std::hypot(entry[j].x - exit_pt[i].x, entry[j].y - exit_pt[i].y);
        }
    }

    auto eval_order = [&](const std::vector<int>& ord) -> double {
        if (ord.empty()) return 0.0;
        double s = d0[ord[0]];
        for (size_t k = 0; k + 1 < ord.size(); ++k) {
            s += dist_mat[static_cast<size_t>(ord[k] * n + ord[k + 1])];
        }
        return s;
    };

    std::vector<int> best_ord(n);
    for (int i = 0; i < n; ++i) best_ord[i] = i;
    double best_cost = eval_order(best_ord);

    if (n <= 14) {
        // Exact Asymmetric Held-Karp DP: global mathematical minimum
        const size_t n_masks = 1ULL << n;
        const double kInf = 1e30;
        std::vector<double> dp(n_masks * static_cast<size_t>(n), kInf);
        std::vector<int8_t> parent(n_masks * static_cast<size_t>(n), -1);

        for (int i = 0; i < n; ++i) {
            dp[(1ULL << i) * n + i] = d0[i];
        }
        for (size_t mask = 1; mask < n_masks; ++mask) {
            for (int last = 0; last < n; ++last) {
                if (!(mask & (1ULL << last))) continue;
                double cur_c = dp[mask * n + last];
                if (cur_c >= kInf * 0.5) continue;
                for (int nxt = 0; nxt < n; ++nxt) {
                    if (mask & (1ULL << nxt)) continue;
                    size_t nmask = mask | (1ULL << nxt);
                    double cand = cur_c + dist_mat[static_cast<size_t>(last * n + nxt)];
                    if (cand < dp[nmask * n + nxt]) {
                        dp[nmask * n + nxt] = cand;
                        parent[nmask * n + nxt] = static_cast<int8_t>(last);
                    }
                }
            }
        }
        size_t full_mask = n_masks - 1;
        int best_last = 0;
        double dp_best = kInf;
        for (int i = 0; i < n; ++i) {
            if (dp[full_mask * n + i] < dp_best) {
                dp_best = dp[full_mask * n + i];
                best_last = i;
            }
        }
        if (dp_best < best_cost - 1e-6) {
            std::vector<int> ord(n);
            size_t m = full_mask;
            int cur = best_last;
            for (int k = n - 1; k >= 0; --k) {
                ord[k] = cur;
                int prev = parent[m * n + cur];
                m ^= (1ULL << cur);
                cur = prev;
            }
            best_ord = std::move(ord);
            best_cost = dp_best;
        }
    } else {
        // Multi-start Nearest-Neighbor + Or-opt (1 & 2 block relocate) + pairwise swap
        for (int start = 0; start < n; ++start) {
            std::vector<bool> used(n, false);
            std::vector<int> ord;
            ord.reserve(n);
            ord.push_back(start);
            used[start] = true;
            for (int step = 1; step < n; ++step) {
                int last = ord.back();
                int best_j = -1;
                double best_d = 1e30;
                for (int j = 0; j < n; ++j) {
                    if (used[j]) continue;
                    double d = dist_mat[static_cast<size_t>(last * n + j)];
                    if (d < best_d) { best_d = d; best_j = j; }
                }
                ord.push_back(best_j);
                used[best_j] = true;
            }

            // Local search (Or-opt relocate length 1 & 2 + swap)
            double cur_cost = eval_order(ord);
            bool improved = true;
            while (improved) {
                improved = false;
                for (int blk = 1; blk <= 2; ++blk) {
                    for (int i = 0; i + blk <= n; ++i) {
                        for (int ins = 0; ins <= n - blk; ++ins) {
                            if (ins == i) continue;
                            std::vector<int> cand;
                            cand.reserve(n);
                            for (int k = 0; k < n; ++k) {
                                if (k >= i && k < i + blk) continue;
                                cand.push_back(ord[k]);
                            }
                            cand.insert(cand.begin() + ins, ord.begin() + i, ord.begin() + i + blk);
                            double c = eval_order(cand);
                            if (c + 1e-6 < cur_cost) {
                                ord = std::move(cand);
                                cur_cost = c;
                                improved = true;
                                break;
                            }
                        }
                        if (improved) break;
                    }
                    if (improved) break;
                }
                if (!improved) {
                    for (int i = 0; i < n; ++i) {
                        for (int j = i + 1; j < n; ++j) {
                            std::swap(ord[i], ord[j]);
                            double c = eval_order(ord);
                            if (c + 1e-6 < cur_cost) {
                                cur_cost = c;
                                improved = true;
                                break;
                            }
                            std::swap(ord[i], ord[j]);
                        }
                        if (improved) break;
                    }
                }
            }

            if (cur_cost < best_cost - 1e-6) {
                best_cost = cur_cost;
                best_ord = std::move(ord);
            }
        }
    }

    std::vector<NestedGCodePart> reordered;
    reordered.reserve(parts.size());
    for (int idx : best_ord) {
        reordered.push_back(std::move(parts[static_cast<size_t>(vis_idx[idx])]));
    }
    for (int idx : hid_idx) {
        reordered.push_back(std::move(parts[static_cast<size_t>(idx)]));
    }
    parts = std::move(reordered);

    if (after_dist_out) *after_dist_out = compute_inter_part_rapid_distance(parts);
}

std::vector<SimSegment3D> build_merged_simulation_3d(const std::vector<NestedGCodePart>& parts,
                                                     const NesterBedConfig& bed,
                                                     double rapid_feed_mm_min) {
    std::vector<SimSegment3D> out;

    if (bed.machine_mode == NesterMachineMode::FoamCutter) {
        double cum_t = 0.0;
        auto push_foam = [&](const Vec2& l0, const Vec2& l1, const Vec2& r0, const Vec2& r1,
                             double feed, bool rapid, int p_idx, bool is_trans) {
            double ll = dist(l0, l1);
            double lr = dist(r0, r1);
            double len = std::max(ll, lr);
            if (len < 1e-6) return;
            double f = rapid ? std::max(rapid_feed_mm_min, 500.0) : std::max(feed, 10.0);
            double dt = (len / f) * 60.0;
            cum_t += dt;
            SimSegment3D seg;
            seg.x0 = l0.x; seg.y0 = l0.y; seg.z0 = 0.0;
            seg.x1 = l1.x; seg.y1 = l1.y; seg.z1 = 0.0;
            seg.rx0 = r0.x; seg.ry0 = r0.y;
            seg.rx1 = r1.x; seg.ry1 = r1.y;
            seg.length_mm = len;
            seg.duration_s = dt;
            seg.cum_time_s = cum_t;
            seg.part_index = p_idx;
            seg.is_rapid = rapid;
            seg.is_foam = true;
            seg.is_transition = is_trans;
            out.push_back(seg);
        };

        auto push_trans = [&](size_t leg_idx, const Vec2& l0, const Vec2& l1,
                              const Vec2& r0, const Vec2& r1, int p_idx) {
            NesterTransitionPath tr = (leg_idx < bed.transitions.size()) ? bed.transitions[leg_idx] : NesterTransitionPath{};
            Poly2D pts = sample_transition_path(l0, l1, tr);
            if (pts.size() < 2) return;
            double feed = (tr.feed_mm_min > 1e-3) ? tr.feed_mm_min : std::max(10.0, bed.foam_travel_feed);
            std::vector<double> cum(pts.size(), 0.0);
            for (size_t k = 1; k < pts.size(); ++k) cum[k] = cum[k - 1] + dist(pts[k - 1], pts[k]);
            double tot_l = std::max(cum.back(), 1e-6);
            Vec2 ds = r0 - l0, de = r1 - l1;
            Vec2 prev_l = pts[0], prev_r = r0;
            for (size_t k = 1; k < pts.size(); ++k) {
                double u = cum[k] / tot_l;
                Vec2 lp = pts[k];
                Vec2 rp = lp + ds * (1.0 - u) + de * u;
                push_foam(prev_l, lp, prev_r, rp, feed, tr.use_g0_rapid, p_idx, true);
                prev_l = lp;
                prev_r = rp;
            }
        };

        Vec2 cur_l{0.0, 0.0}, cur_r{0.0, 0.0};
        size_t vis_k = 0;
        for (int pi = 0; pi < static_cast<int>(parts.size()); ++pi) {
            const auto& p = parts[static_cast<size_t>(pi)];
            if (!p.visible || p.segments.empty()) continue;
            PartEndpointsWorld ep = part_endpoints_world(p);
            // Skip drawing/simulating Origin -> #1 (only inter-part transitions #1->#2, #2->#3, ...)
            if (vis_k > 0) {
                push_trans(vis_k, cur_l, ep.l_entry, cur_r, ep.r_entry, pi);
            }

            bool has_r = (p.meta.is_4axis_foam && p.segments_r.size() == p.segments.size());
            for (size_t si = 0; si < p.segments.size(); ++si) {
                const auto& sl = p.segments[si];
                if (sl.is_rapid) continue;
                Vec2 l0 = transform_part_point(p, sl.p0);
                Vec2 l1 = transform_part_point(p, sl.p1);
                Vec2 r0 = has_r ? transform_part_point(p, p.segments_r[si].p0) : l0;
                Vec2 r1 = has_r ? transform_part_point(p, p.segments_r[si].p1) : l1;
                push_foam(l0, l1, r0, r1, sl.feed, false, pi, false);
            }
            cur_l = ep.l_exit;
            cur_r = ep.r_exit;
            ++vis_k;
        }
        return out;
    }

    double safe_z = bed.safe_z_mm;
    for (const auto& p : parts) {
        if (p.visible) safe_z = std::max(safe_z, p.meta.safe_z_mm);
    }

    double cur_x = 0.0, cur_y = 0.0, cur_z = safe_z;
    bool has_started = false;
    double cum_t = 0.0;

    auto push_seg = [&](double x0, double y0, double z0,
                        double x1, double y1, double z1,
                        double feed, bool rapid, int p_idx) {
        double len = std::sqrt((x1 - x0) * (x1 - x0) + (y1 - y0) * (y1 - y0) + (z1 - z0) * (z1 - z0));
        if (len < 1e-6) return;
        double f = rapid ? std::max(rapid_feed_mm_min, 500.0) : std::max(feed, 50.0);
        double dt = (len / f) * 60.0;
        cum_t += dt;
        SimSegment3D seg;
        seg.x0 = x0; seg.y0 = y0; seg.z0 = z0;
        seg.x1 = x1; seg.y1 = y1; seg.z1 = z1;
        seg.length_mm = len;
        seg.duration_s = dt;
        seg.cum_time_s = cum_t;
        seg.part_index = p_idx;
        seg.is_rapid = rapid;
        out.push_back(seg);
    };

    for (int pi = 0; pi < static_cast<int>(parts.size()); ++pi) {
        const auto& p = parts[static_cast<size_t>(pi)];
        if (!p.visible || p.segments.empty()) continue;

        Vec2 first_xy = transform_part_point(p, p.segments.front().p0);
        if (!has_started) {
            // Start directly at the first part's entry XY (no line drawn from (0,0))
            cur_x = first_xy.x;
            cur_y = first_xy.y;
            cur_z = safe_z;
            has_started = true;
        } else {
            // Safe retract & rapid travel between parts
            if (cur_z < safe_z - 1e-3) {
                push_seg(cur_x, cur_y, cur_z, cur_x, cur_y, safe_z, rapid_feed_mm_min, true, pi);
                cur_z = safe_z;
            }
            push_seg(cur_x, cur_y, cur_z, first_xy.x, first_xy.y, safe_z, rapid_feed_mm_min, true, pi);
            cur_x = first_xy.x;
            cur_y = first_xy.y;
        }
        double first_z = p.segments.front().z0;
        if (std::abs(first_z - cur_z) > 1e-4) {
            push_seg(cur_x, cur_y, cur_z, cur_x, cur_y, first_z, 500.0, first_z > cur_z, pi);
            cur_z = first_z;
        }

        for (const auto& s : p.segments) {
            Vec2 a = transform_part_point(p, s.p0);
            Vec2 b = transform_part_point(p, s.p1);
            if (std::hypot(a.x - cur_x, a.y - cur_y) > 1e-3 || std::abs(s.z0 - cur_z) > 1e-3) {
                push_seg(cur_x, cur_y, cur_z, a.x, a.y, s.z0, s.feed, true, pi);
            }
            push_seg(a.x, a.y, s.z0, b.x, b.y, s.z1, s.feed, s.is_rapid, pi);
            cur_x = b.x;
            cur_y = b.y;
            cur_z = s.z1;
        }

        // Retract after part
        if (cur_z < safe_z - 1e-3) {
            push_seg(cur_x, cur_y, cur_z, cur_x, cur_y, safe_z, rapid_feed_mm_min, true, pi);
            cur_z = safe_z;
        }
    }
    return out;
}

}  // namespace winggen
