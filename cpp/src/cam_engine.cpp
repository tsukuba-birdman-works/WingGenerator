#include "winggen/cam_engine.h"

#include <algorithm>
#include <cmath>
#include <fstream>
#include <iomanip>
#include <sstream>

namespace winggen {

namespace {

constexpr double kPi = 3.14159265358979323846;

Poly2D shift_poly(const Poly2D& poly, const Vec2& origin) {
    Poly2D out;
    out.reserve(poly.size());
    for (const auto& p : poly) out.push_back({p.x - origin.x, p.y - origin.y});
    return out;
}

std::vector<Vec2> shift_pts(const std::vector<Vec2>& pts, const Vec2& origin) {
    std::vector<Vec2> out;
    out.reserve(pts.size());
    for (const auto& p : pts) out.push_back({p.x - origin.x, p.y - origin.y});
    return out;
}

Poly2D orient_poly(Poly2D poly, bool want_ccw) {
    if (poly.size() < 3) return poly;
    bool is_ccw = (poly_signed_area(poly) > 0.0);
    if (is_ccw != want_ccw) std::reverse(poly.begin(), poly.end());
    if (dist(poly.front(), poly.back()) > 1e-6) poly.push_back(poly.front());
    return poly;
}

std::vector<double> compute_z_passes(double total_depth, double stepdown) {
    std::vector<double> zs;
    double sd = std::max(stepdown, 0.2);
    int n = std::max(1, static_cast<int>(std::ceil(total_depth / sd)));
    for (int i = 1; i <= n; ++i) {
        zs.push_back(-total_depth * (static_cast<double>(i) / static_cast<double>(n)));
    }
    return zs;
}

bool near_any_tab(const Vec2& pt, const std::vector<Vec2>& tabs, double half_w) {
    for (const auto& t : tabs) {
        if (dist(pt, t) <= half_w) return true;
    }
    return false;
}

// ============================================================
// G1 / G2 / G3 XY Primitive Fitting (matches Python SpindleCAMEngine)
// ============================================================
struct XYPrim {
    int cmd = 1;  // 1 = G1, 2 = G2 (CW), 3 = G3 (CCW)
    Vec2 end{};
    double cx = 0.0, cy = 0.0, r = 0.0;
};

// Solve 3x3 linear system A * x = b (Gaussian elimination with partial pivoting)
bool solve_3x3(double A[3][3], double b[3], double x[3]) {
    for (int col = 0; col < 3; ++col) {
        int piv = col;
        for (int r = col + 1; r < 3; ++r) {
            if (std::abs(A[r][col]) > std::abs(A[piv][col])) piv = r;
        }
        if (std::abs(A[piv][col]) < 1e-14) return false;
        if (piv != col) {
            for (int c = col; c < 3; ++c) std::swap(A[col][c], A[piv][c]);
            std::swap(b[col], b[piv]);
        }
        double inv = 1.0 / A[col][col];
        for (int r = col + 1; r < 3; ++r) {
            double f = A[r][col] * inv;
            for (int c = col + 1; c < 3; ++c) A[r][c] -= f * A[col][c];
            b[r] -= f * b[col];
        }
    }
    for (int r = 2; r >= 0; --r) {
        double s = b[r];
        for (int c = r + 1; c < 3; ++c) s -= A[r][c] * x[c];
        x[r] = s / A[r][r];
    }
    return std::isfinite(x[0]) && std::isfinite(x[1]) && std::isfinite(x[2]);
}

// Centroid-shifted Kasa least-squares circle fit on pts[i0..i1] inclusive
bool fit_circle_kasa(const std::vector<Vec2>& pts, size_t i0, size_t i1,
                     double& cx, double& cy, double& r) {
    if (i1 < i0 + 2) return false;
    size_t n = i1 - i0 + 1;
    double mx = 0.0, my = 0.0;
    for (size_t i = i0; i <= i1; ++i) { mx += pts[i].x; my += pts[i].y; }
    mx /= static_cast<double>(n);
    my /= static_cast<double>(n);

    double ATA[3][3] = {};
    double ATb[3] = {};
    for (size_t i = i0; i <= i1; ++i) {
        double x = pts[i].x - mx;
        double y = pts[i].y - my;
        double a0 = 2.0 * x, a1 = 2.0 * y, a2 = 1.0;
        double bv = x * x + y * y;
        double row[3] = {a0, a1, a2};
        for (int r0 = 0; r0 < 3; ++r0) {
            ATb[r0] += row[r0] * bv;
            for (int c0 = 0; c0 < 3; ++c0) ATA[r0][c0] += row[r0] * row[c0];
        }
    }
    double sol[3] = {};
    if (!solve_3x3(ATA, ATb, sol)) return false;
    double r2 = sol[0] * sol[0] + sol[1] * sol[1] + sol[2];
    if (!std::isfinite(r2) || r2 <= 1e-12) return false;
    cx = mx + sol[0];
    cy = my + sol[1];
    r = std::sqrt(r2);
    return true;
}

// Refine circle center along perpendicular bisector of p0->p1 so dist(c,p0) == dist(c,p1) exactly
bool refine_circle_endpoints(const std::vector<Vec2>& pts, size_t i0, size_t i1,
                             double cx0, double cy0,
                             double& cx, double& cy, double& r) {
    Vec2 p0 = pts[i0], p1 = pts[i1];
    double dx = p1.x - p0.x, dy = p1.y - p0.y;
    double L = std::hypot(dx, dy);
    if (L <= 1e-5) return false;
    double mx = 0.5 * (p0.x + p1.x), my = 0.5 * (p0.y + p1.y);
    double nx = -dy / L, ny = dx / L;
    double h = (cx0 - mx) * nx + (cy0 - my) * ny;
    double half_L = 0.5 * L;

    if (i1 > i0 + 1) {
        for (int it = 0; it < 4; ++it) {
            double ccx = mx + h * nx, ccy = my + h * ny;
            double rr = std::hypot(half_L, h);
            if (rr <= 1e-6) break;
            double num = 0.0, den = 0.0;
            bool bad = false;
            for (size_t k = i0 + 1; k < i1; ++k) {
                double rx = pts[k].x - ccx, ry = pts[k].y - ccy;
                double di = std::hypot(rx, ry);
                if (di <= 1e-9) { bad = true; break; }
                double res = di - rr;
                double jac = -(rx * nx + ry * ny) / di - (h / rr);
                num += jac * res;
                den += jac * jac;
            }
            if (bad || den <= 1e-12) break;
            double dh = std::clamp(-num / den, -2.0 * rr, 2.0 * rr);
            h += dh;
            if (std::abs(dh) < 1e-7) break;
        }
    }
    cx = mx + h * nx;
    cy = my + h * ny;
    r = std::hypot(half_L, h);
    return std::isfinite(cx) && std::isfinite(cy) && std::isfinite(r) && r > 1e-6;
}

std::vector<XYPrim> fit_xy_primitives(const std::vector<Vec2>& raw_pts,
                                      double arc_tol = 0.025,
                                      double line_tol = 0.005,
                                      double min_radius = 0.25,
                                      double max_radius = 10000.0) {
    std::vector<XYPrim> out;
    if (raw_pts.size() < 2) return out;

    // Deduplicate near-identical consecutive points
    std::vector<Vec2> pts;
    pts.reserve(raw_pts.size());
    pts.push_back(raw_pts.front());
    for (size_t i = 1; i + 1 < raw_pts.size(); ++i) {
        if (dist(raw_pts[i], pts.back()) > 1e-4) pts.push_back(raw_pts[i]);
    }
    if (dist(raw_pts.back(), pts.back()) <= 1e-4 && pts.size() >= 2) {
        pts.back() = raw_pts.back();
    } else if (dist(raw_pts.back(), pts.back()) > 1e-9) {
        pts.push_back(raw_pts.back());
    }
    size_t n = pts.size();
    if (n < 2) return out;

    // Full-circle fast path -> emit 2 exact 180-deg semicircular G2/G3 arcs
    if (n >= 8 && dist(pts.front(), pts.back()) < 1e-3) {
        double cx = 0, cy = 0, r = 0;
        if (fit_circle_kasa(pts, 0, n - 2, cx, cy, r) && r >= min_radius && r <= max_radius) {
            double max_err = 0.0;
            for (size_t i = 0; i < n - 1; ++i) {
                max_err = std::max(max_err, std::abs(std::hypot(pts[i].x - cx, pts[i].y - cy) - r));
            }
            if (max_err <= arc_tol) {
                bool all_pos = true, all_neg = true;
                double total_sw = 0.0, max_dth = 0.0;
                for (size_t i = 0; i < n - 1; ++i) {
                    size_t j = (i + 1) % (n - 1);
                    double vx = pts[i].x - cx, vy = pts[i].y - cy;
                    double wx = pts[j].x - cx, wy = pts[j].y - cy;
                    double dth = std::atan2(vx * wy - vy * wx, vx * wx + vy * wy);
                    if (dth <= 1e-4) all_pos = false;
                    if (dth >= -1e-4) all_neg = false;
                    total_sw += dth;
                    max_dth = std::max(max_dth, std::abs(dth));
                }
                if ((all_pos || all_neg) && max_dth < 0.55 && std::abs(std::abs(total_sw) - 2.0 * kPi) < 0.05) {
                    Vec2 p0 = pts.front();
                    Vec2 p_opp = {2.0 * cx - p0.x, 2.0 * cy - p0.y};
                    int cmd = (total_sw > 0.0) ? 3 : 2;
                    out.push_back({cmd, p_opp, cx, cy, r});
                    out.push_back({cmd, p0,    cx, cy, r});
                    return out;
                }
            }
        }
    }

    auto collinear_span = [&](size_t s) -> size_t {
        size_t best_j = s + 1;
        Vec2 pa = pts[s];
        for (size_t j = s + 2; j < n; ++j) {
            double vx = pts[j].x - pa.x, vy = pts[j].y - pa.y;
            double L = std::hypot(vx, vy);
            if (L <= 1e-9) break;
            double ux = vx / L, uy = vy / L;
            double nx = -uy, ny = ux;
            bool ok = true;
            double prev_proj = 0.0;
            for (size_t k = s + 1; k < j; ++k) {
                double dx = pts[k].x - pa.x, dy = pts[k].y - pa.y;
                double perp = std::abs(dx * nx + dy * ny);
                double proj = dx * ux + dy * uy;
                if (perp > line_tol || proj < prev_proj - 1e-4 || proj > L + 1e-4) {
                    ok = false;
                    break;
                }
                prev_proj = proj;
            }
            if (!ok) break;
            best_j = j;
        }
        return best_j;
    };

    auto try_fit_arc = [&](size_t s, size_t e, XYPrim& prim) -> bool {
        if (e < s + 2) return false;
        double cx0 = 0, cy0 = 0, r0 = 0;
        if (!fit_circle_kasa(pts, s, e, cx0, cy0, r0)) return false;
        double cx = 0, cy = 0, r = 0;
        if (!refine_circle_endpoints(pts, s, e, cx0, cy0, cx, cy, r)) return false;
        if (r < min_radius || r > max_radius) return false;

        // Check radial error & monotonic sweep <= 170 deg
        double total_sw = 0.0;
        int sign = 0;
        for (size_t k = s; k <= e; ++k) {
            double rk = std::hypot(pts[k].x - cx, pts[k].y - cy);
            if (std::abs(rk - r) > arc_tol) return false;
            if (k > s) {
                double vx = pts[k - 1].x - cx, vy = pts[k - 1].y - cy;
                double wx = pts[k].x - cx,     wy = pts[k].y - cy;
                double dth = std::atan2(vx * wy - vy * wx, vx * wx + vy * wy);
                if (std::abs(dth) < 1e-6) continue;
                int sgn = (dth > 0.0) ? 1 : -1;
                if (sign == 0) sign = sgn;
                else if (sign != sgn) return false;
                if (std::abs(dth) > 1.2) return false;
                total_sw += dth;
                if (std::abs(total_sw) > (170.0 * kPi / 180.0)) return false;
                // Check chord midpoint sagitta deviation too
                double mx = 0.5 * (pts[k - 1].x + pts[k].x), my = 0.5 * (pts[k - 1].y + pts[k].y);
                double rm = std::hypot(mx - cx, my - cy);
                if (std::abs(rm - r) > arc_tol * 2.5) return false;
            }
        }
        if (sign == 0 || std::abs(total_sw) < 0.03) return false;
        // Require arc to curve noticeably (sagitta > line_tol) so flat lines stay G1
        double sagitta = r * (1.0 - std::cos(0.5 * std::abs(total_sw)));
        if (sagitta <= line_tol) return false;

        prim.cmd = (sign > 0) ? 3 : 2;
        prim.end = pts[e];
        prim.cx = cx;
        prim.cy = cy;
        prim.r = r;
        return true;
    };

    size_t i = 0;
    while (i + 1 < n) {
        size_t line_j = collinear_span(i);
        // Try extending a circular arc greedily from i
        size_t best_arc_j = i;
        XYPrim best_arc{};
        size_t max_e = std::min(n - 1, i + 120);
        for (size_t e = i + 2; e <= max_e; ++e) {
            XYPrim cand{};
            if (try_fit_arc(i, e, cand)) {
                best_arc_j = e;
                best_arc = cand;
            } else if (best_arc_j > i && e > best_arc_j + 2) {
                break;
            }
        }
        if (best_arc_j >= i + 3 && best_arc_j > line_j) {
            out.push_back(best_arc);
            i = best_arc_j;
        } else {
            out.push_back({1, pts[line_j], 0.0, 0.0, 0.0});
            i = line_j;
        }
    }
    return out;
}

void emit_xy_segment_fitted(std::ostringstream& g, const std::vector<Vec2>& seg_pts,
                            double feed, double& total_mm, int& lines) {
    if (seg_pts.size() < 2) return;
    auto prims = fit_xy_primitives(seg_pts);
    Vec2 cur = seg_pts.front();
    for (const auto& pr : prims) {
        if (pr.cmd == 1) {
            g << "G1 X" << pr.end.x << " Y" << pr.end.y << " F" << feed << "\n";
            total_mm += dist(cur, pr.end);
        } else {
            double iv = pr.cx - cur.x;
            double jv = pr.cy - cur.y;
            g << (pr.cmd == 3 ? "G3" : "G2")
              << " X" << pr.end.x << " Y" << pr.end.y
              << " I" << iv << " J" << jv << " F" << feed << "\n";
            double a0 = std::atan2(cur.y - pr.cy, cur.x - pr.cx);
            double a1 = std::atan2(pr.end.y - pr.cy, pr.end.x - pr.cx);
            double da = a1 - a0;
            if (pr.cmd == 3 && da <= 0.0) da += 2.0 * kPi;
            if (pr.cmd == 2 && da >= 0.0) da -= 2.0 * kPi;
            total_mm += std::abs(da) * pr.r;
        }
        cur = pr.end;
        ++lines;
    }
}

void emit_closed_path(std::ostringstream& g, const Poly2D& path,
                      const std::vector<double>& z_passes,
                      double safe_z, double feed, double plunge,
                      bool use_tabs, const std::vector<Vec2>& tab_centers,
                      double tab_w, double z_tab_top,
                      double& total_mm, int& lines) {
    if (path.size() < 3) return;
    g << "G0 Z" << safe_z << "\n"; ++lines;
    g << "G0 X" << path[0].x << " Y" << path[0].y << "\n"; ++lines;

    for (double z_cut : z_passes) {
        bool tab_on_pass = use_tabs && !tab_centers.empty() && (z_cut < z_tab_top);
        g << "G1 Z" << z_cut << " F" << plunge << "\n"; ++lines;

        if (!tab_on_pass) {
            emit_xy_segment_fitted(g, path, feed, total_mm, lines);
        } else {
            // Split path into continuous non-tab / tab runs so each run still gets G2/G3 arc fitting
            bool in_tab = false;
            std::vector<Vec2> run;
            run.push_back(path[0]);
            for (size_t i = 1; i < path.size(); ++i) {
                Vec2 mid = (path[i - 1] + path[i]) * 0.5;
                bool seg_tab = near_any_tab(mid, tab_centers, tab_w * 0.5);
                if (seg_tab != in_tab) {
                    if (run.size() >= 2) emit_xy_segment_fitted(g, run, feed, total_mm, lines);
                    run.clear();
                    run.push_back(path[i - 1]);
                    if (seg_tab) {
                        g << "G1 Z" << z_tab_top << " F" << feed << "\n"; ++lines;
                    } else {
                        g << "G1 Z" << z_cut << " F" << plunge << "\n"; ++lines;
                    }
                    in_tab = seg_tab;
                }
                run.push_back(path[i]);
            }
            if (run.size() >= 2) emit_xy_segment_fitted(g, run, feed, total_mm, lines);
        }
    }
    g << "G0 Z" << safe_z << "\n"; ++lines;
}

void emit_open_stroke(std::ostringstream& g, const Poly2D& stroke,
                      double z_depth, double safe_z, double feed, double plunge,
                      double& total_mm, int& lines) {
    if (stroke.size() < 2) return;
    g << "G0 Z" << safe_z << "\n"; ++lines;
    g << "G0 X" << stroke[0].x << " Y" << stroke[0].y << "\n"; ++lines;
    g << "G1 Z" << z_depth << " F" << plunge << "\n"; ++lines;
    emit_xy_segment_fitted(g, stroke, feed, total_mm, lines);
    g << "G0 Z" << safe_z << "\n"; ++lines;
}

}  // namespace

CamSettings load_cam_settings(const ParamStore& store) {
    CamSettings cs;
    cs.tool_dia = store.get_double("cam_tool_dia", 2.0);
    cs.mat_thick = store.get_double("cam_mat_thick", 10.0);
    cs.safe_z = store.get_double("cam_safe_z", 5.0);
    cs.feed_rate = store.get_double("cam_feed_rate", 1000.0);
    cs.spindle_speed = store.get_double("cam_spindle_speed", 5000.0);
    cs.extra_depth = store.get_double("cam_extra_depth", 0.5);
    std::string mdir = store.get_str("cam_milling_dir", "Climb");
    cs.climb_milling = (mdir.find("Conventional") == std::string::npos);

    cs.tabs_active = store.get_bool("tabs_active", true);
    cs.tab_width = store.get_double("truss_tab_width", 4.0);
    cs.tab_thickness = store.get_double("tab_thickness", 3.0);

    cs.jig_stepdown = store.get_double("jig_cam_stepdown", 2.0);
    cs.jig_marking_act = store.get_bool("jig_cam_marking_act", true);
    cs.jig_marking_depth = store.get_double("jig_cam_marking_depth", 0.5);
    cs.jig_marking_feed = store.get_double("jig_cam_marking_feed", 1500.0);
    return cs;
}

CamResult generate_rib_gcode(const RibResult& rib, const CamSettings& cs, const std::string& job_name) {
    CamResult res;
    std::ostringstream g;
    g << std::fixed << std::setprecision(3);

    double r_tool = std::max(cs.tool_dia * 0.5, 0.05);
    double total_depth = cs.mat_thick + cs.extra_depth;
    double z_tab_top = -(cs.mat_thick - cs.tab_thickness);
    auto z_passes = compute_z_passes(total_depth, cs.stepdown);

    // Align WCS origin to main spar center c_m = (0, 0), matching Python SpindleCAMEngine
    const Vec2 origin = rib.c_m;
    const auto tabs_wcs = shift_pts(rib.tab_centers, origin);

    // Header (standardized comments for G-code Nester metadata validation)
    g << "; WingGenerator C++20 3-Axis CNC G-code: " << job_name << "\n";
    g << "; Tool: Endmill " << cs.tool_dia << "mm diameter\n";
    g << "; Material Thickness: " << cs.mat_thick << "mm\n";
    g << "; Cut Feed: F" << cs.feed_rate << ", Spindle Speed: S" << static_cast<int>(std::llround(cs.spindle_speed)) << "\n";
    g << "G21 (Millimeters)\nG90 (Absolute)\nG17\n";
    g << "G0 Z" << cs.safe_z << "\n";
    g << "M3 S" << static_cast<int>(std::llround(cs.spindle_speed)) << "\n";
    res.line_count = 9;

    // Climb milling: inner cutouts CW, outer contour CCW
    bool inner_ccw = !cs.climb_milling;
    bool outer_ccw = cs.climb_milling;

    // 1. Spar, Bolt & X-brace holes (inward offset, shifted to c_m = (0,0))
    std::vector<const Poly2D*> holes = {
        &rib.hole_m, &rib.hole_r, &rib.hole_f, &rib.hole_f2, &rib.hole_b1, &rib.hole_b2
    };
    for (const auto& xb : rib.xb_r_active) holes.push_back(&xb);
    for (const auto& dp : rib.diag_poly_pts_list) holes.push_back(&dp);

    g << "(--- Spar / Bolt / X-Brace Holes ---)\n"; ++res.line_count;
    for (const Poly2D* hp : holes) {
        if (!hp || hp->size() < 3) continue;
        Poly2D off = poly_offset_largest(shift_poly(*hp, origin), -r_tool, JoinStyle::Round);
        if (off.size() >= 3) {
            emit_closed_path(g, orient_poly(off, inner_ccw), z_passes,
                             cs.safe_z, cs.feed_rate, cs.plunge_rate,
                             false, {}, 0.0, 0.0, res.total_cut_mm, res.line_count);
        }
    }

    // 2. Truss cutouts (inward offset + holding tabs)
    g << "(--- Truss Cutouts ---)\n"; ++res.line_count;
    for (const auto& th : rib.final_truss_holes) {
        Poly2D off = poly_offset_largest(shift_poly(th, origin), -r_tool, JoinStyle::Round);
        if (off.size() >= 3) {
            emit_closed_path(g, orient_poly(off, inner_ccw), z_passes,
                             cs.safe_z, cs.feed_rate, cs.plunge_rate,
                             cs.tabs_active, tabs_wcs, cs.tab_width, z_tab_top,
                             res.total_cut_mm, res.line_count);
        }
    }

    // 3. Outer rib contour (outward offset)
    if (rib.final_rib_mod.size() >= 3) {
        g << "(--- Outer Rib Contour ---)\n"; ++res.line_count;
        Poly2D off = poly_offset_largest(shift_poly(rib.final_rib_mod, origin), r_tool, JoinStyle::Round);
        if (off.size() >= 3) {
            emit_closed_path(g, orient_poly(off, outer_ccw), z_passes,
                             cs.safe_z, cs.feed_rate, cs.plunge_rate,
                             false, {}, 0.0, 0.0, res.total_cut_mm, res.line_count);
        }
    }

    g << "G0 Z" << cs.safe_z << "\nM5\nG0 X0.000 Y0.000\nM30\n";
    res.line_count += 4;
    res.gcode = g.str();
    res.est_time_min = (cs.feed_rate > 1e-3) ? (res.total_cut_mm / cs.feed_rate) : 0.0;
    return res;
}

CamResult generate_jig_gcode(const JigResult& jig, const CamSettings& cs) {
    CamResult res;
    std::ostringstream g;
    g << std::fixed << std::setprecision(3);

    double r_tool = std::max(cs.tool_dia * 0.5, 0.05);
    double total_depth = cs.mat_thick + cs.extra_depth;
    auto z_passes = compute_z_passes(total_depth, cs.jig_stepdown);
    bool inner_ccw = !cs.climb_milling;
    bool outer_ccw = cs.climb_milling;

    g << "; WingGenerator C++20 Jig CNC G-code: " << jig.label << "\n";
    g << "; Tool: Endmill " << cs.tool_dia << "mm diameter\n";
    g << "; Material Thickness: " << cs.mat_thick << "mm\n";
    g << "; Cut Feed: F" << cs.feed_rate << ", Spindle Speed: S" << static_cast<int>(std::llround(cs.spindle_speed)) << "\n";
    g << "G21\nG90\nG17\nG0 Z" << cs.safe_z << "\nM3 S" << static_cast<int>(std::llround(cs.spindle_speed)) << "\n";
    res.line_count = 9;

    // 1. Engraving pass
    if (cs.jig_marking_act) {
        g << "(--- Jig Engraving Pass ---)\n"; ++res.line_count;
        if (jig.is_split) {
            for (const auto& sup : jig.split.supports) {
                for (const auto& st : sup.engravings) {
                    emit_open_stroke(g, st, -cs.jig_marking_depth, cs.safe_z,
                                     cs.jig_marking_feed, cs.plunge_rate,
                                     res.total_cut_mm, res.line_count);
                }
            }
        } else {
            for (const auto& st : jig.engravings) {
                emit_open_stroke(g, st, -cs.jig_marking_depth, cs.safe_z,
                                 cs.jig_marking_feed, cs.plunge_rate,
                                 res.total_cut_mm, res.line_count);
            }
        }
    }

    // 2. Bolt holes & Outer profiles
    if (jig.is_split) {
        g << "(--- Split Jig Bolt Holes ---)\n"; ++res.line_count;
        for (const auto& bh : jig.split.base_holes) {
            if (bh.r > r_tool + 0.05) {
                Poly2D h = make_circle({bh.x, bh.y}, bh.r - r_tool, 20);
                emit_closed_path(g, orient_poly(h, inner_ccw), z_passes,
                                 cs.safe_z, cs.feed_rate, cs.plunge_rate,
                                 false, {}, 0.0, 0.0, res.total_cut_mm, res.line_count);
            }
        }
        g << "(--- Split Jig Base Plate ---)\n"; ++res.line_count;
        Poly2D bp_off = poly_offset_largest(jig.split.base_plate, r_tool, JoinStyle::Round);
        emit_closed_path(g, orient_poly(bp_off, outer_ccw), z_passes,
                         cs.safe_z, cs.feed_rate, cs.plunge_rate,
                         false, {}, 0.0, 0.0, res.total_cut_mm, res.line_count);

        g << "(--- Split Jig Supports ---)\n"; ++res.line_count;
        for (const auto& sup : jig.split.supports) {
            Poly2D so = poly_offset_largest(sup.outline, r_tool, JoinStyle::Round);
            emit_closed_path(g, orient_poly(so, outer_ccw), z_passes,
                             cs.safe_z, cs.feed_rate, cs.plunge_rate,
                             false, {}, 0.0, 0.0, res.total_cut_mm, res.line_count);
        }
    } else if (jig.outline.size() >= 3) {
        g << "(--- Monolithic Jig Profile ---)\n"; ++res.line_count;
        Poly2D jo = poly_offset_largest(jig.outline, r_tool, JoinStyle::Round);
        emit_closed_path(g, orient_poly(jo, outer_ccw), z_passes,
                         cs.safe_z, cs.feed_rate, cs.plunge_rate,
                         false, {}, 0.0, 0.0, res.total_cut_mm, res.line_count);
    }

    g << "G0 Z" << cs.safe_z << "\nM5\nG0 X0.000 Y0.000\nM30\n";
    res.line_count += 4;
    res.gcode = g.str();
    res.est_time_min = (cs.feed_rate > 1e-3) ? (res.total_cut_mm / cs.feed_rate) : 0.0;
    return res;
}

CamResult generate_te_balsa_gcode(const RibResult& rib, const CamSettings& cs,
                                  double balsa_thick_mm, const std::string& job_name) {
    CamResult res;
    if (rib.te_balsa_pts.size() < 3) return res;
    std::ostringstream g;
    g << std::fixed << std::setprecision(3);

    double r_tool = std::max(cs.tool_dia * 0.5, 0.05);
    double mat_t = std::max(balsa_thick_mm, 0.2);
    double total_depth = mat_t + cs.extra_depth;
    auto z_passes = compute_z_passes(total_depth, std::max(cs.stepdown, total_depth));
    bool inner_ccw = !cs.climb_milling;
    bool outer_ccw = cs.climb_milling;
    const Vec2 origin = rib.c_m;

    g << "; WingGenerator C++20 3-Axis CNC G-code (TE Balsa): " << job_name << "\n";
    g << "; Tool: Endmill " << cs.tool_dia << "mm diameter\n";
    g << "; Material Thickness: " << mat_t << "mm (Balsa Wood)\n";
    g << "; Cut Feed: F" << cs.feed_rate << ", Spindle Speed: S" << static_cast<int>(std::llround(cs.spindle_speed)) << "\n";
    g << "G21\nG90\nG17\nG0 Z" << cs.safe_z << "\nM3 S" << static_cast<int>(std::llround(cs.spindle_speed)) << "\n";
    res.line_count = 9;

    // Rear spar hole if inside TE balsa
    if (rib.hole_r.size() >= 3 && poly_intersection_area(rib.te_balsa_pts, rib.hole_r) > 1.0) {
        Poly2D off_h = poly_offset_largest(shift_poly(rib.hole_r, origin), -r_tool, JoinStyle::Round);
        if (off_h.size() >= 3) {
            g << "(--- TE Balsa Rear Spar Hole ---)\n"; ++res.line_count;
            emit_closed_path(g, orient_poly(off_h, inner_ccw), z_passes,
                             cs.safe_z, cs.feed_rate, cs.plunge_rate,
                             false, {}, 0.0, 0.0, res.total_cut_mm, res.line_count);
        }
    }

    // Outer contour (outward offset, shifted to c_m = (0,0))
    Poly2D off = poly_offset_largest(shift_poly(rib.te_balsa_pts, origin), r_tool, JoinStyle::Round);
    if (off.size() >= 3) {
        g << "(--- TE Balsa Outer Contour ---)\n"; ++res.line_count;
        emit_closed_path(g, orient_poly(off, outer_ccw), z_passes,
                         cs.safe_z, cs.feed_rate, cs.plunge_rate,
                         false, {}, 0.0, 0.0, res.total_cut_mm, res.line_count);
    }

    g << "G0 Z" << cs.safe_z << "\nM5\nM30\n";
    res.line_count += 3;
    res.gcode = g.str();
    res.est_time_min = (cs.feed_rate > 1e-3) ? (res.total_cut_mm / cs.feed_rate) : 0.0;
    return res;
}

bool write_gcode_file(const std::string& filepath, const std::string& gcode) {
    std::ofstream ofs(filepath);
    if (!ofs) return false;
    ofs << gcode;
    return ofs.good();
}

}  // namespace winggen
