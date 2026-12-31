#include "winggen/rib_engine.h"

#include <algorithm>
#include <cmath>
#include <limits>
#include <set>

namespace winggen {

namespace {

struct ResolvedZone {
    std::string name;
    std::string type;  // "solid" or "sheet"
    double start = 0.0;
    double end = 0.0;
    double thick = 0.0;
    bool linear = false;
    double t_start = 0.0;
    double t_end = 0.0;
};

struct LoopCurve {
    std::vector<double> x, y, s, nx, ny;
    size_t n_lower = 0;
};

LoopCurve get_loop_curve(const std::vector<double>& u_x, const std::vector<double>& u_y,
                         const std::vector<double>& l_x, const std::vector<double>& l_y,
                         double chord) {
    LoopCurve lc;
    size_t nl = l_x.size();
    size_t nu = u_x.size();
    if (nl == 0 || nu == 0) return lc;

    lc.n_lower = (nl > 0) ? (nl - 1) : 0;
    lc.x.reserve(lc.n_lower + nu);
    lc.y.reserve(lc.n_lower + nu);

    // l_x[::-1][:-1]
    for (size_t i = nl - 1; i > 0; --i) {
        lc.x.push_back(l_x[i]);
        lc.y.push_back(l_y[i]);
    }
    for (size_t i = 0; i < nu; ++i) {
        lc.x.push_back(u_x[i]);
        lc.y.push_back(u_y[i]);
    }

    size_t n = lc.x.size();
    lc.s.resize(n, 0.0);
    for (size_t i = 0; i < lc.n_lower; ++i) {
        lc.s[i] = -(lc.x[i] / chord) * 100.0;
    }
    for (size_t i = lc.n_lower; i < n; ++i) {
        lc.s[i] = (lc.x[i] / chord) * 100.0;
    }
    for (size_t i = 1; i < n; ++i) {
        if (lc.s[i] <= lc.s[i - 1]) lc.s[i] = lc.s[i - 1] + 1e-6;
    }

    auto dx = gradient1d(lc.x);
    auto dy = gradient1d(lc.y);
    lc.nx.resize(n);
    lc.ny.resize(n);
    for (size_t i = 0; i < n; ++i) {
        double nm = std::hypot(dx[i], dy[i]);
        if (nm == 0.0) nm = 1.0;
        lc.nx[i] = dy[i] / nm;
        lc.ny[i] = -dx[i] / nm;
    }
    return lc;
}

void get_slice_curve(const LoopCurve& lc, double min_p, double max_p,
                     std::vector<double>& x_out, std::vector<double>& y_out,
                     std::vector<double>& nx_out, std::vector<double>& ny_out) {
    x_out.clear(); y_out.clear(); nx_out.clear(); ny_out.clear();
    if (lc.s.empty()) return;

    std::vector<double> s_slice;
    bool any_in = false;
    for (double sv : lc.s) {
        if (sv > min_p && sv < max_p) {
            s_slice.push_back(sv);
            any_in = true;
        }
    }
    if (!any_in && !(lc.s.front() <= min_p && min_p <= lc.s.back()) &&
        !(lc.s.front() <= max_p && max_p <= lc.s.back())) {
        return;
    }
    s_slice.push_back(min_p);
    s_slice.push_back(max_p);
    std::sort(s_slice.begin(), s_slice.end());
    s_slice.erase(std::unique(s_slice.begin(), s_slice.end(),
                              [](double a, double b) { return std::abs(a - b) < 1e-12; }),
                  s_slice.end());

    size_t n = s_slice.size();
    x_out.resize(n); y_out.resize(n); nx_out.resize(n); ny_out.resize(n);
    for (size_t i = 0; i < n; ++i) {
        double sv = s_slice[i];
        x_out[i] = interp1d(sv, lc.s, lc.x);
        y_out[i] = interp1d(sv, lc.s, lc.y);
        double nxi = interp1d(sv, lc.s, lc.nx);
        double nyi = interp1d(sv, lc.s, lc.ny);
        double nm = std::hypot(nxi, nyi);
        if (nm == 0.0) nm = 1.0;
        nx_out[i] = nxi / nm;
        ny_out[i] = nyi / nm;
    }
}

std::vector<ResolvedZone> resolve_plank_zones(const std::vector<PlankZoneSpec>& zones) {
    std::vector<ResolvedZone> res;
    for (const auto& z : zones) {
        if (!z.active) continue;
        if (z.end <= z.start + 1e-6) continue;
        double s = z.start;
        double e = z.end;
        if (z.thick <= 0.0 && !z.linear) continue;
        ResolvedZone rz;
        rz.name = z.name;
        rz.type = z.type;
        rz.start = s;
        rz.end = e;
        rz.thick = z.thick;
        rz.linear = z.linear;
        rz.t_start = z.thick;
        rz.t_end = z.thick;
        res.push_back(rz);
    }
    // Resolve linear transition zones from adjacent non-linear zones
    for (size_t i = 0; i < res.size(); ++i) {
        if (!res[i].linear) continue;
        double ts = 0.0, te = 0.0;
        for (size_t j = 0; j < res.size(); ++j) {
            if (i == j || res[j].linear || res[j].type != res[i].type) continue;
            if (std::abs(res[j].end - res[i].start) < 1e-3) ts = std::max(ts, res[j].thick);
            if (std::abs(res[j].start - res[i].end) < 1e-3) te = std::max(te, res[j].thick);
        }
        res[i].t_start = ts;
        res[i].t_end = te;
    }
    return res;
}

double eval_plank_thickness_limit(const std::vector<ResolvedZone>& zones, double s_val, bool right_side) {
    double best = 0.0;
    constexpr double eps = 1e-6;
    for (const auto& z : zones) {
        bool in_zone = right_side ? (z.start - eps <= s_val && s_val < z.end - eps)
                                  : (z.start + eps < s_val && s_val <= z.end + eps);
        if (!in_zone) continue;
        double t = z.thick;
        if (z.linear) {
            double span = z.end - z.start;
            double r = (span > 1e-9) ? std::clamp((s_val - z.start) / span, 0.0, 1.0) : 0.0;
            t = z.t_start * (1.0 - r) + z.t_end * r;
        }
        if (t > best) best = t;
    }
    return best;
}

double get_plank_thickness_at_s(const std::vector<ResolvedZone>& zones, double s_val) {
    return eval_plank_thickness_limit(zones, s_val, true);
}

void interpolate_leading_edge(std::vector<double>& u_x, std::vector<double>& u_y,
                              std::vector<double>& l_x, std::vector<double>& l_y,
                              double chord, double rng_pct, int divisions) {
    double x_thresh = (rng_pct / 100.0) * chord;

    std::vector<double> l_x_sub, l_y_sub, l_x_rest, l_y_rest;
    for (size_t i = 0; i < l_x.size(); ++i) {
        if (l_x[i] <= x_thresh) {
            l_x_sub.push_back(l_x[i]);
            l_y_sub.push_back(l_y[i]);
        } else {
            l_x_rest.push_back(l_x[i]);
            l_y_rest.push_back(l_y[i]);
        }
    }
    std::reverse(l_x_sub.begin(), l_x_sub.end());
    std::reverse(l_y_sub.begin(), l_y_sub.end());

    std::vector<double> u_x_sub, u_y_sub, u_x_rest, u_y_rest;
    bool first_u = true;
    for (size_t i = 0; i < u_x.size(); ++i) {
        if (u_x[i] <= x_thresh) {
            if (!first_u) {
                u_x_sub.push_back(u_x[i]);
                u_y_sub.push_back(u_y[i]);
            }
            first_u = false;
        } else {
            u_x_rest.push_back(u_x[i]);
            u_y_rest.push_back(u_y[i]);
        }
    }

    std::vector<double> x_sub = l_x_sub;
    x_sub.insert(x_sub.end(), u_x_sub.begin(), u_x_sub.end());
    std::vector<double> y_sub = l_y_sub;
    y_sub.insert(y_sub.end(), u_y_sub.begin(), u_y_sub.end());

    if (x_sub.size() < 4 || divisions < 4) return;

    std::vector<double> t(x_sub.size(), 0.0);
    for (size_t i = 1; i < x_sub.size(); ++i) {
        t[i] = t[i - 1] + std::hypot(x_sub[i] - x_sub[i - 1], y_sub[i] - y_sub[i - 1]);
    }
    if (t.back() <= 1e-12) return;
    double t_max = t.back();
    for (double& v : t) v /= t_max;

    std::vector<double> t_new(static_cast<size_t>(divisions));
    for (int i = 0; i < divisions; ++i) {
        t_new[static_cast<size_t>(i)] = static_cast<double>(i) / static_cast<double>(divisions - 1);
    }
    auto x_new = cubic_spline_eval(t, x_sub, t_new);
    auto y_new = cubic_spline_eval(t, y_sub, t_new);

    size_t le_idx = static_cast<size_t>(
        std::distance(x_new.begin(), std::min_element(x_new.begin(), x_new.end())));

    std::vector<double> new_l_x, new_l_y;
    for (size_t i = le_idx + 1; i-- > 0;) {
        new_l_x.push_back(x_new[i]);
        new_l_y.push_back(y_new[i]);
    }
    new_l_x.insert(new_l_x.end(), l_x_rest.begin(), l_x_rest.end());
    new_l_y.insert(new_l_y.end(), l_y_rest.begin(), l_y_rest.end());

    std::vector<double> new_u_x(x_new.begin() + static_cast<std::ptrdiff_t>(le_idx), x_new.end());
    std::vector<double> new_u_y(y_new.begin() + static_cast<std::ptrdiff_t>(le_idx), y_new.end());
    new_u_x.insert(new_u_x.end(), u_x_rest.begin(), u_x_rest.end());
    new_u_y.insert(new_u_y.end(), u_y_rest.begin(), u_y_rest.end());

    u_x = std::move(new_u_x);
    u_y = std::move(new_u_y);
    l_x = std::move(new_l_x);
    l_y = std::move(new_l_y);
}

void build_rev_arc_dist(const std::vector<double>& xs, const std::vector<double>& ys,
                        Poly2D& pts_rev, std::vector<double>& dists) {
    size_t n = xs.size();
    pts_rev.resize(n);
    dists.assign(n, 0.0);
    for (size_t i = 0; i < n; ++i) {
        pts_rev[i] = {xs[n - 1 - i], ys[n - 1 - i]};
        if (i > 0) dists[i] = dists[i - 1] + dist(pts_rev[i], pts_rev[i - 1]);
    }
}

Vec2 interp_poly_at_dist(double d, const std::vector<double>& dists, const Poly2D& pts) {
    std::vector<double> xs(pts.size()), ys(pts.size());
    for (size_t i = 0; i < pts.size(); ++i) { xs[i] = pts[i].x; ys[i] = pts[i].y; }
    return {interp1d(d, dists, xs), interp1d(d, dists, ys)};
}

void get_smoothed_guideline(const std::vector<double>& x_orig, const std::vector<double>& y_orig,
                            double chord, double plank_start, double plank_end, double plank_thick,
                            bool is_upper, const std::vector<ResolvedZone>& resolved,
                            std::vector<double>& x_guide, std::vector<double>& y_guide) {
    size_t n = x_orig.size();
    x_guide.resize(n);
    y_guide.resize(n);
    if (n == 0) return;

    double min_p = std::min(plank_start, plank_end);
    double max_p = std::max(plank_start, plank_end);
    if (!resolved.empty()) {
        min_p = std::numeric_limits<double>::infinity();
        max_p = -std::numeric_limits<double>::infinity();
        for (const auto& z : resolved) {
            min_p = std::min(min_p, z.start);
            max_p = std::max(max_p, z.end);
        }
    }

    constexpr double ramp_pct = 5.0;
    std::vector<double> t_smooth(n, 0.0);
    for (size_t i = 0; i < n; ++i) {
        double s = (x_orig[i] / chord) * 100.0;
        if (!is_upper) s = -s;
        if (min_p <= s && s <= max_p) {
            t_smooth[i] = !resolved.empty() ? get_plank_thickness_at_s(resolved, s) : plank_thick;
        } else if (s < min_p && s >= min_p - ramp_pct) {
            double tb = !resolved.empty() ? get_plank_thickness_at_s(resolved, min_p) : plank_thick;
            t_smooth[i] = tb * (s - (min_p - ramp_pct)) / ramp_pct;
        } else if (s > max_p && s <= max_p + ramp_pct) {
            double tb = !resolved.empty() ? get_plank_thickness_at_s(resolved, max_p) : plank_thick;
            t_smooth[i] = tb * ((max_p + ramp_pct) - s) / ramp_pct;
        }
    }

    auto dx = gradient1d(x_orig);
    auto dy = gradient1d(y_orig);
    for (size_t i = 0; i < n; ++i) {
        double nm = std::hypot(dx[i], dy[i]);
        if (nm == 0.0) nm = 1.0;
        double tx = dx[i] / nm;
        double ty = dy[i] / nm;
        double nx = is_upper ? ty : -ty;
        double ny = is_upper ? -tx : tx;
        x_guide[i] = x_orig[i] + nx * t_smooth[i];
        y_guide[i] = y_orig[i] + ny * t_smooth[i];
    }
    for (size_t i = 1; i < n; ++i) {
        if (x_guide[i] <= x_guide[i - 1]) x_guide[i] = x_guide[i - 1] + 1e-5;
    }
}

Vec2 find_ray_intersection(double x_start, double y_start, double slope,
                           const std::vector<double>& curve_x, const std::vector<double>& curve_y,
                           int x_dir) {
    double x_end = (x_dir == -1) ? *std::min_element(curve_x.begin(), curve_x.end())
                                 : *std::max_element(curve_x.begin(), curve_x.end());
    double eps = (x_dir == -1) ? -0.1 : 0.1;
    if ((x_dir == -1 && x_start + eps < x_end) || (x_dir == 1 && x_start + eps > x_end)) {
        return {x_end, y_start + slope * (x_end - x_start)};
    }

    constexpr int N = 500;
    double x0 = x_start + eps;
    double prev_x = x0;
    double prev_diff = (y_start + slope * (x0 - x_start)) - interp1d(x0, curve_x, curve_y);
    int prev_sign = (prev_diff > 0.0) ? 1 : ((prev_diff < 0.0) ? -1 : 0);

    for (int i = 1; i < N; ++i) {
        double xr = x0 + (x_end - x0) * (static_cast<double>(i) / static_cast<double>(N - 1));
        double yr = y_start + slope * (xr - x_start);
        double df = yr - interp1d(xr, curve_x, curve_y);
        int sg = (df > 0.0) ? 1 : ((df < 0.0) ? -1 : 0);
        if (sg != prev_sign) {
            double x_int = (df != prev_diff) ? (prev_x - prev_diff * (xr - prev_x) / (df - prev_diff)) : prev_x;
            return {x_int, y_start + slope * (x_int - x_start)};
        }
        prev_x = xr;
        prev_diff = df;
        prev_sign = sg;
    }
    return {x_end, y_start + slope * (x_end - x_start)};
}

double get_truss_start_x(double center_x, double center_y, double R_h_prot, double R_v_prot,
                         double angle_deg, int x_dir, bool start_upper,
                         const std::vector<double>& u_x, const std::vector<double>& u_y,
                         const std::vector<double>& l_x, const std::vector<double>& l_y,
                         double x_bound) {
    constexpr double kPi = 3.14159265358979323846;
    double x_curr = center_x;
    bool to_upper = !start_upper;
    double tan_a = std::tan(angle_deg * (kPi / 180.0));
    double m = (x_dir == 1) ? (to_upper ? tan_a : -tan_a) : (to_upper ? -tan_a : tan_a);

    double step = 0.5 * static_cast<double>(x_dir);
    double R_eff = std::sqrt((R_h_prot * R_h_prot) * (m * m) + R_v_prot * R_v_prot) / std::sqrt(m * m + 1.0);
    while ((x_dir == 1 && x_curr < x_bound) || (x_dir == -1 && x_curr > x_bound)) {
        double y_curr = start_upper ? interp1d(x_curr, u_x, u_y) : interp1d(x_curr, l_x, l_y);
        double d = std::abs(m * center_x - center_y - m * x_curr + y_curr) / std::sqrt(m * m + 1.0);
        double x_at_cy = (std::abs(m) > 1e-12) ? (x_curr + (center_y - y_curr) / m) : x_curr;
        if (d >= R_eff) {
            if (x_dir == 1 && x_at_cy >= center_x + R_h_prot) return x_curr;
            if (x_dir == -1 && x_at_cy <= center_x - R_h_prot) return x_curr;
        }
        x_curr += step;
    }
    return x_curr;
}

using Seg2D = std::pair<Vec2, Vec2>;

std::vector<Seg2D> generate_zigzag_raw(double x_start, int n_segments, int x_dir, double angle_deg,
                                       bool start_upper,
                                       const std::vector<double>& u_x, const std::vector<double>& u_y,
                                       const std::vector<double>& l_x, const std::vector<double>& l_y,
                                       double x_bound) {
    constexpr double kPi = 3.14159265358979323846;
    std::vector<Seg2D> lines;
    if (n_segments <= 0) return lines;

    double cx = x_start;
    double cy = start_upper ? interp1d(cx, u_x, u_y) : interp1d(cx, l_x, l_y);
    bool to_upper = !start_upper;
    double tan_a = std::tan(angle_deg * (kPi / 180.0));

    for (int k = 0; k < n_segments; ++k) {
        double slope = (x_dir == 1) ? (to_upper ? tan_a : -tan_a) : (to_upper ? -tan_a : tan_a);
        const auto& curve_x = to_upper ? u_x : l_x;
        const auto& curve_y = to_upper ? u_y : l_y;
        Vec2 nxt = find_ray_intersection(cx, cy, slope, curve_x, curve_y, x_dir);
        lines.push_back({{cx, cy}, nxt});
        if (std::abs(nxt.x - cx) < 1.0 ||
            (x_dir == 1 && nxt.x > x_bound - 1.0) ||
            (x_dir == -1 && nxt.x < x_bound + 1.0)) {
            break;
        }
        cx = nxt.x;
        cy = nxt.y;
        to_upper = !to_upper;
    }
    return lines;
}

struct SharpTrussCell {
    Poly2D poly;
    bool is_rear = false;
    int b_idx = 0;
};

std::vector<SharpTrussCell> process_blocks_sharp(
    const std::vector<std::vector<Seg2D>>& blocks_f,
    const std::vector<std::vector<Seg2D>>& blocks_r,
    const Mat2& R_mat, const Vec2& spar_pivot,
    const Poly2D& inner_poly, double beam_width) {
    std::vector<SharpTrussCell> sharp;
    if (inner_poly.size() < 3) return sharp;

    auto process_side = [&](const std::vector<std::vector<Seg2D>>& blocks, bool is_rear) {
        for (const auto& b : blocks) {
            if (b.size() <= 1) continue;
            std::vector<Seg2D> rb;
            rb.reserve(b.size());
            for (const auto& seg : b) {
                rb.push_back({R_mat.apply_around(seg.first, spar_pivot),
                              R_mat.apply_around(seg.second, spar_pivot)});
            }

            Poly2D canvas = cut_polygon_by_line(inner_poly, rb.front().first, rb.front().second, is_rear);
            canvas = cut_polygon_by_line(canvas, rb.back().first, rb.back().second, !is_rear);
            if (canvas.size() < 3) continue;

            std::vector<Poly2D> webs;
            for (size_t i = 1; i + 1 < rb.size(); ++i) {
                Vec2 p1 = rb[i].first, p2 = rb[i].second;
                Vec2 v = p2 - p1;
                double l = norm(v);
                if (l > 1e-9) {
                    v = v / l;
                    webs.push_back(make_capsule(p1 - v * 10000.0, p2 + v * 10000.0, beam_width * 0.5, 8));
                }
            }

            std::vector<Poly2D> cells = webs.empty()
                ? std::vector<Poly2D>{canvas}
                : poly_difference_all(canvas, webs);

            std::vector<Poly2D> valid;
            for (auto& c : cells) {
                if (poly_area(c) > 5.0) valid.push_back(std::move(c));
            }
            std::sort(valid.begin(), valid.end(), [&](const Poly2D& a, const Poly2D& b) {
                return std::abs(poly_centroid(a).x - spar_pivot.x) <
                       std::abs(poly_centroid(b).x - spar_pivot.x);
            });
            for (size_t idx = 0; idx < valid.size(); ++idx) {
                sharp.push_back({std::move(valid[idx]), is_rear, static_cast<int>(idx)});
            }
        }
    };

    process_side(blocks_f, false);
    process_side(blocks_r, true);
    return sharp;
}

Poly2D build_slanted_circle_slot_poly(const Vec2& C1, const Vec2& C2, double radius, double thickness) {
    double L_C = dist(C1, C2);
    if (L_C < 1e-5) return make_circle(C1, radius, 48);
    Vec2 u_c = (C2 - C1) / L_C;
    double S = (thickness <= 1e-5) ? 0.0 : radius * (std::hypot(L_C, thickness) / thickness - 1.0);
    return make_capsule(C1 - u_c * S, C2 + u_c * S, radius, 24);
}

}  // namespace

const Poly2D& RibEngine::get_airfoil_cached(const std::string& filepath) {
    auto it = airfoil_cache_.find(filepath);
    if (it != airfoil_cache_.end()) return it->second;
    auto [ins, _] = airfoil_cache_.emplace(filepath, load_dat_airfoil(filepath));
    return ins->second;
}

RibResult RibEngine::generate_single_rib(const RibParams& p) {
    RibResult res;
    res.spar_hole_dia = p.spar_hole_dia;
    res.spar_hole_dv = p.spar_hole_dv;
    res.plank_thick = p.plank_thick;

    const Poly2D& pts1 = get_airfoil_cached(p.file1);
    const Poly2D& pts2 = get_airfoil_cached(p.file2);

    constexpr int n_pts = 300;
    auto resample_airfoil_sync = [](const Poly2D& pts, int target_count) -> Poly2D {
        if (pts.size() < 4 || target_count < 4) return resample_curve(pts, target_count);
        size_t le = 0;
        for (size_t i = 1; i < pts.size(); ++i) {
            if (pts[i].x < pts[le].x) le = i;
        }
        if (le > 0 && le + 1 < pts.size()) {
            int n_upper = target_count / 2 + 1;
            int n_lower = target_count - n_upper + 1;
            Poly2D up_in(pts.begin(), pts.begin() + static_cast<std::ptrdiff_t>(le + 1));
            Poly2D lo_in(pts.begin() + static_cast<std::ptrdiff_t>(le), pts.end());
            Poly2D up_res = resample_curve(up_in, n_upper);
            Poly2D lo_res = resample_curve(lo_in, n_lower);
            Poly2D out;
            out.reserve(static_cast<size_t>(target_count));
            out.insert(out.end(), up_res.begin(), up_res.end());
            out.insert(out.end(), lo_res.begin() + 1, lo_res.end());
            return out;
        }
        return resample_curve(pts, target_count);
    };
    Poly2D r1 = resample_airfoil_sync(pts1, n_pts);
    Poly2D r2 = resample_airfoil_sync(pts2, n_pts);

    Poly2D scaled(n_pts);
    for (int i = 0; i < n_pts; ++i) {
        scaled[static_cast<size_t>(i)] = {
            (r1[static_cast<size_t>(i)].x * (1.0 - p.blend_ratio) +
             r2[static_cast<size_t>(i)].x * p.blend_ratio) * p.chord,
            (r1[static_cast<size_t>(i)].y * (1.0 - p.blend_ratio) +
             r2[static_cast<size_t>(i)].y * p.blend_ratio) * p.chord
        };
    }

    // Split into upper & lower from leading edge
    size_t le_idx = 0;
    for (size_t i = 1; i < scaled.size(); ++i) {
        if (scaled[i].x < scaled[le_idx].x) le_idx = i;
    }

    std::vector<double> u_x_orig, u_y_orig, l_x_orig, l_y_orig;
    for (size_t i = le_idx + 1; i-- > 0;) {
        u_x_orig.push_back(scaled[i].x);
        u_y_orig.push_back(scaled[i].y);
    }
    for (size_t i = le_idx; i < scaled.size(); ++i) {
        l_x_orig.push_back(scaled[i].x);
        l_y_orig.push_back(scaled[i].y);
    }

    if (p.le_interp_active) {
        interpolate_leading_edge(u_x_orig, u_y_orig, l_x_orig, l_y_orig,
                                 p.chord, p.le_interp_range, p.le_interp_divisions);
    }

    double spar_x = p.chord * (p.spar_pct / 100.0);
    double spar_y = 0.5 * (interp1d(spar_x, u_x_orig, u_y_orig) +
                           interp1d(spar_x, l_x_orig, l_y_orig));
    Vec2 spar_pivot{spar_x, spar_y};

    Mat2 R_mat = Mat2::rotation_deg(-p.washout_deg);

    // Original outer airfoil polygon
    Poly2D scaled_orig;
    scaled_orig.reserve(u_x_orig.size() + l_x_orig.size());
    for (size_t i = u_x_orig.size(); i-- > 0;) scaled_orig.push_back({u_x_orig[i], u_y_orig[i]});
    for (size_t i = 1; i < l_x_orig.size(); ++i) scaled_orig.push_back({l_x_orig[i], l_y_orig[i]});

    res.final_rib_orig.reserve(scaled_orig.size());
    for (const auto& pt : scaled_orig) res.final_rib_orig.push_back(R_mat.apply_around(pt, spar_pivot));
    res.chord_le = R_mat.apply_around({0.0, 0.0}, spar_pivot);
    res.chord_te = R_mat.apply_around({p.chord, 0.0}, spar_pivot);

    // ------------------------------------------------------------
    // Plank offset
    // ------------------------------------------------------------
    std::vector<ResolvedZone> resolved_stepped;
    if (p.plank_stepped_act && !p.plank_zones.empty()) {
        resolved_stepped = resolve_plank_zones(p.plank_zones);
    }
    std::vector<ResolvedZone> resolved = resolved_stepped;
    if (resolved.empty() && p.plank_thick > 0.0 && p.plank_start != p.plank_end) {
        ResolvedZone rz;
        rz.name = "A";
        rz.type = "solid";
        rz.start = std::min(p.plank_start, p.plank_end);
        rz.end = std::max(p.plank_start, p.plank_end);
        rz.thick = p.plank_thick;
        rz.t_start = p.plank_thick;
        rz.t_end = p.plank_thick;
        resolved.push_back(rz);
    }

    LoopCurve lc = get_loop_curve(u_x_orig, u_y_orig, l_x_orig, l_y_orig, p.chord);
    std::vector<double> u_x_mod = u_x_orig, u_y_mod = u_y_orig;
    std::vector<double> l_x_mod = l_x_orig, l_y_mod = l_y_orig;

    if (!resolved.empty()) {
        std::vector<ResolvedZone> solid_z, sheet_z;
        for (const auto& z : resolved) {
            if (z.type == "sheet") sheet_z.push_back(z);
            else solid_z.push_back(z);
        }

        double part_min_p = std::min(p.plank_part_start, p.plank_part_end);
        double part_max_p = std::max(p.plank_part_start, p.plank_part_end);

        std::set<double> extras;
        for (const auto& z : resolved) {
            extras.insert(z.start);
            extras.insert(z.end);
            if (z.linear) {
                int n_sub = std::max(10, static_cast<int>((z.end - z.start) / 0.1));
                for (int k = 0; k < n_sub; ++k) {
                    double sv = z.start + (z.end - z.start) * (static_cast<double>(k) / static_cast<double>(n_sub - 1));
                    extras.insert(sv);
                }
            }
        }
        extras.insert(part_min_p);
        extras.insert(part_max_p);

        std::vector<double> s_new;
        s_new.reserve(lc.s.size() + extras.size());
        for (size_t i = 0; i + 1 < lc.s.size(); ++i) {
            double s1 = lc.s[i], s2 = lc.s[i + 1];
            s_new.push_back(s1);
            for (double b : extras) {
                if (s1 < b && b < s2) s_new.push_back(b);
            }
        }
        s_new.push_back(lc.s.back());
        std::sort(s_new.begin(), s_new.end());
        s_new.erase(std::unique(s_new.begin(), s_new.end(),
                                [](double a, double b) { return std::abs(a - b) < 1e-12; }),
                    s_new.end());

        size_t ns = s_new.size();
        std::vector<double> xn(ns), yn(ns), nxn(ns), nyn(ns);
        for (size_t i = 0; i < ns; ++i) {
            xn[i] = interp1d(s_new[i], lc.s, lc.x);
            yn[i] = interp1d(s_new[i], lc.s, lc.y);
            double nxi = interp1d(s_new[i], lc.s, lc.nx);
            double nyi = interp1d(s_new[i], lc.s, lc.ny);
            double nm = std::hypot(nxi, nyi);
            if (nm == 0.0) nm = 1.0;
            nxn[i] = nxi / nm;
            nyn[i] = nyi / nm;
        }

        std::vector<double> rx, ry;
        rx.reserve(ns + 16);
        ry.reserve(ns + 16);
        for (size_t i = 0; i < ns; ++i) {
            double sv = s_new[i];
            double tl = std::max(eval_plank_thickness_limit(solid_z, sv, false),
                                 eval_plank_thickness_limit(sheet_z, sv, false));
            double tr = std::max(eval_plank_thickness_limit(solid_z, sv, true),
                                 eval_plank_thickness_limit(sheet_z, sv, true));
            if (i == 0) {
                rx.push_back(xn[0] + nxn[0] * tr);
                ry.push_back(yn[0] + nyn[0] * tr);
            } else if (i + 1 == ns) {
                rx.push_back(xn[i] + nxn[i] * tl);
                ry.push_back(yn[i] + nyn[i] * tl);
            } else if (std::abs(tl - tr) > 1e-4) {
                rx.push_back(xn[i] + nxn[i] * tl);
                ry.push_back(yn[i] + nyn[i] * tl);
                rx.push_back(xn[i] + nxn[i] * tr);
                ry.push_back(yn[i] + nyn[i] * tr);
            } else {
                rx.push_back(xn[i] + nxn[i] * tr);
                ry.push_back(yn[i] + nyn[i] * tr);
            }
        }

        size_t mod_le = static_cast<size_t>(std::distance(rx.begin(), std::min_element(rx.begin(), rx.end())));
        l_x_mod.clear(); l_y_mod.clear();
        for (size_t i = mod_le + 1; i-- > 0;) { l_x_mod.push_back(rx[i]); l_y_mod.push_back(ry[i]); }
        u_x_mod.assign(rx.begin() + static_cast<std::ptrdiff_t>(mod_le), rx.end());
        u_y_mod.assign(ry.begin() + static_cast<std::ptrdiff_t>(mod_le), ry.end());

        // Plank polygon (foam cutter)
        if (!solid_z.empty()) {
            std::vector<size_t> pidx;
            for (size_t i = 0; i < ns; ++i) {
                double sv = s_new[i];
                double tl = std::max(0.0, eval_plank_thickness_limit(solid_z, sv, false) -
                                          eval_plank_thickness_limit(sheet_z, sv, false));
                double tr = std::max(0.0, eval_plank_thickness_limit(solid_z, sv, true) -
                                          eval_plank_thickness_limit(sheet_z, sv, true));
                bool in_part = (part_min_p - 1e-6 <= sv && sv <= part_max_p + 1e-6);
                if (in_part && std::max(tl, tr) > 1e-4) pidx.push_back(i);
            }
            if (pidx.size() >= 2) {
                Poly2D p_out, p_in;
                for (size_t k = 0; k < pidx.size(); ++k) {
                    size_t oi = pidx[k];
                    double sv = s_new[oi];
                    double out_l = eval_plank_thickness_limit(sheet_z, sv, false);
                    double out_r = eval_plank_thickness_limit(sheet_z, sv, true);
                    double in_l = std::max(eval_plank_thickness_limit(solid_z, sv, false), out_l);
                    double in_r = std::max(eval_plank_thickness_limit(solid_z, sv, true), out_r);
                    if (k == 0) {
                        p_out.push_back({xn[oi] + nxn[oi] * out_r, yn[oi] + nyn[oi] * out_r});
                        p_in.push_back({xn[oi] + nxn[oi] * in_r, yn[oi] + nyn[oi] * in_r});
                    } else if (k + 1 == pidx.size()) {
                        p_out.push_back({xn[oi] + nxn[oi] * out_l, yn[oi] + nyn[oi] * out_l});
                        p_in.push_back({xn[oi] + nxn[oi] * in_l, yn[oi] + nyn[oi] * in_l});
                    } else {
                        if (std::abs(out_l - out_r) > 1e-4) {
                            p_out.push_back({xn[oi] + nxn[oi] * out_l, yn[oi] + nyn[oi] * out_l});
                            p_out.push_back({xn[oi] + nxn[oi] * out_r, yn[oi] + nyn[oi] * out_r});
                        } else {
                            p_out.push_back({xn[oi] + nxn[oi] * out_r, yn[oi] + nyn[oi] * out_r});
                        }
                        if (std::abs(in_l - in_r) > 1e-4) {
                            p_in.push_back({xn[oi] + nxn[oi] * in_l, yn[oi] + nyn[oi] * in_l});
                            p_in.push_back({xn[oi] + nxn[oi] * in_r, yn[oi] + nyn[oi] * in_r});
                        } else {
                            p_in.push_back({xn[oi] + nxn[oi] * in_r, yn[oi] + nyn[oi] * in_r});
                        }
                    }
                }
                Poly2D plank_unrot = p_out;
                for (auto it = p_in.rbegin(); it != p_in.rend(); ++it) plank_unrot.push_back(*it);
                res.plank_poly_rot.reserve(plank_unrot.size());
                for (const auto& pt : plank_unrot) {
                    res.plank_poly_rot.push_back(R_mat.apply_around(pt, spar_pivot));
                }
            }
        }
    }

    Poly2D scaled_mod;
    scaled_mod.reserve(u_x_mod.size() + l_x_mod.size());
    for (size_t i = u_x_mod.size(); i-- > 0;) scaled_mod.push_back({u_x_mod[i], u_y_mod[i]});
    for (size_t i = 1; i < l_x_mod.size(); ++i) scaled_mod.push_back({l_x_mod[i], l_y_mod[i]});

    Poly2D rib_poly;
    rib_poly.reserve(scaled_mod.size());
    for (const auto& pt : scaled_mod) rib_poly.push_back(R_mat.apply_around(pt, spar_pivot));
    rib_poly = poly_clean(rib_poly);

    // ------------------------------------------------------------
    // Stringer grooves (including independent cap width)
    // ------------------------------------------------------------
    if (!p.stringers.empty() && !rib_poly.empty()) {
        std::vector<double> arc_all(lc.x.size(), 0.0);
        for (size_t i = 1; i < lc.x.size(); ++i) {
            arc_all[i] = arc_all[i - 1] + std::hypot(lc.x[i] - lc.x[i - 1], lc.y[i] - lc.y[i - 1]);
        }
        double min_p = std::min(p.plank_start, p.plank_end);
        double max_p = std::max(p.plank_start, p.plank_end);

        std::vector<Poly2D> groove_polys;
        struct PendingStringer {
            Poly2D st_pts;
            Poly2D st_int_pts;
            bool plank_int = false;
        };
        std::vector<PendingStringer> pending_stringers;
        for (const auto& st : p.stringers) {
            if (!st.active) continue;
            double pos = st.pos;
            double width = st.w;
            double depth = st.d;
            double cap_t = std::max(0.0, st.cap_t);
            double cap_w_raw = st.cap_w;
            double total_depth = depth + cap_t;

            Vec2 P_orig{interp1d(pos, lc.s, lc.x), interp1d(pos, lc.s, lc.y)};
            double nxi = interp1d(pos, lc.s, lc.nx);
            double nyi = interp1d(pos, lc.s, lc.ny);
            double nm = std::hypot(nxi, nyi);
            if (nm == 0.0) nm = 1.0;
            Vec2 vec_n{nxi / nm, nyi / nm};
            Vec2 vec_t_loop{-vec_n.y, vec_n.x};
            Vec2 vec_t_LE = (pos < 0.0) ? vec_t_loop : -vec_t_loop;

            double arc_te = interp1d(pos, lc.s, arc_all);
            double s_le = pos;
            if (pos > 0.0) {
                double arc_le = std::max(arc_all.front(), arc_te - width);
                s_le = interp1d(arc_le, arc_all, lc.s);
            } else if (pos < 0.0) {
                double arc_le = std::min(arc_all.back(), arc_te + width);
                s_le = interp1d(arc_le, arc_all, lc.s);
            }

            double lo_s = std::min(pos, s_le);
            double hi_s = std::max(pos, s_le);
            double span_s = hi_s - lo_s;
            std::vector<double> eval_samples;
            if (span_s > 1e-4) {
                double eps_s = std::min(0.05, span_s * 0.1);
                eval_samples = {lo_s + eps_s, 0.5 * (lo_s + hi_s), hi_s - eps_s};
            } else {
                eval_samples = {pos};
            }

            double local_t = 0.0;
            if (p.plank_stepped_act && !resolved.empty()) {
                for (double sv : eval_samples) {
                    local_t = std::max(local_t, get_plank_thickness_at_s(resolved, sv));
                }
            } else {
                for (double sv : eval_samples) {
                    if (min_p <= sv && sv <= max_p) { local_t = p.plank_thick; break; }
                }
            }

            constexpr double eps_out = 5.0;
            constexpr double eps_TE = 1e-3;

            Vec2 P_surf = P_orig + vec_n * local_t;
            Vec2 u_t = vec_t_LE;
            Vec2 n_in = vec_n;
            if (pos != 0.0 && std::abs(s_le - pos) > 1e-4) {
                Vec2 P_le_orig{interp1d(s_le, lc.s, lc.x), interp1d(s_le, lc.s, lc.y)};
                Vec2 n_le{interp1d(s_le, lc.s, lc.nx), interp1d(s_le, lc.s, lc.ny)};
                double nln = norm(n_le);
                if (nln > 0.0) n_le = n_le / nln;
                Vec2 P_surf_LE = P_le_orig + n_le * local_t;
                Vec2 chord_vec = P_surf_LE - P_surf;
                double clen = norm(chord_vec);
                if (clen > 1e-6) {
                    u_t = chord_vec / clen;
                    Vec2 cand_n{-u_t.y, u_t.x};
                    n_in = (dot(cand_n, vec_n) >= 0.0) ? cand_n : -cand_n;
                }
            }

            Poly2D g_pts{
                R_mat.apply_around(P_surf - n_in * eps_out - u_t * eps_TE, spar_pivot),
                R_mat.apply_around(P_surf + n_in * total_depth - u_t * eps_TE, spar_pivot),
                R_mat.apply_around(P_surf + n_in * total_depth + u_t * width, spar_pivot),
                R_mat.apply_around(P_surf - n_in * eps_out + u_t * width, spar_pivot),
            };
            groove_polys.push_back(g_pts);

            PendingStringer ps;
            ps.st_pts = {
                R_mat.apply_around(P_surf + n_in * cap_t, spar_pivot),
                R_mat.apply_around(P_surf + n_in * total_depth, spar_pivot),
                R_mat.apply_around(P_surf + n_in * total_depth + u_t * width, spar_pivot),
                R_mat.apply_around(P_surf + n_in * cap_t + u_t * width, spar_pivot),
            };
            ps.plank_int = st.plank_int;
            if (st.plank_int) {
                double ext_int = (local_t > 0.0) ? std::min(local_t * 0.5, 1.0) : 0.0;
                ps.st_int_pts = {
                    R_mat.apply_around(P_surf - n_in * ext_int, spar_pivot),
                    R_mat.apply_around(P_surf + n_in * total_depth, spar_pivot),
                    R_mat.apply_around(P_surf + n_in * total_depth + u_t * width, spar_pivot),
                    R_mat.apply_around(P_surf - n_in * ext_int + u_t * width, spar_pivot),
                };
            }
            pending_stringers.push_back(std::move(ps));

            if (cap_t > 1e-6) {
                double eff_cap_w = (cap_w_raw > 1e-6) ? cap_w_raw : width;
                double cap_u0 = 0.5 * (width - eff_cap_w);
                double cap_u1 = 0.5 * (width + eff_cap_w);
                Poly2D cap_pts{
                    R_mat.apply_around(P_surf + u_t * cap_u0, spar_pivot),
                    R_mat.apply_around(P_surf + n_in * cap_t + u_t * cap_u0, spar_pivot),
                    R_mat.apply_around(P_surf + n_in * cap_t + u_t * cap_u1, spar_pivot),
                    R_mat.apply_around(P_surf + u_t * cap_u1, spar_pivot),
                };
                res.stringer_cap_polys.push_back(cap_pts);

                Poly2D cg_pts{
                    R_mat.apply_around(P_surf - n_in * eps_out + u_t * (cap_u0 - eps_TE), spar_pivot),
                    R_mat.apply_around(P_surf + n_in * cap_t + u_t * (cap_u0 - eps_TE), spar_pivot),
                    R_mat.apply_around(P_surf + n_in * cap_t + u_t * (cap_u1 + eps_TE), spar_pivot),
                    R_mat.apply_around(P_surf - n_in * eps_out + u_t * (cap_u1 + eps_TE), spar_pivot),
                };
                groove_polys.push_back(cg_pts);
            }
        }
        if (!groove_polys.empty()) {
            Poly2D diff = poly_difference_largest(rib_poly, groove_polys);
            if (!diff.empty()) rib_poly = std::move(diff);
        }

        // Integrate stringers into plank polygon if plank_int is enabled;
        // integrated stringers are NOT added to res.stringer_polys (avoid duplicate drawing).
        Poly2D cur_plank = (res.plank_poly_rot.size() >= 3) ? poly_clean(res.plank_poly_rot) : Poly2D{};
        bool plank_modified = false;
        for (auto& ps : pending_stringers) {
            bool integrated = false;
            if (ps.plank_int && cur_plank.size() >= 3 && ps.st_int_pts.size() >= 3) {
                Poly2D sp_clean = poly_clean(ps.st_int_pts);
                if (sp_clean.size() >= 3) {
                    bool touches = (poly_intersection_area(cur_plank, sp_clean) > 1e-6);
                    Poly2D sp_use = sp_clean;
                    if (!touches) {
                        Poly2D p_exp = poly_offset_largest(cur_plank, 0.05, JoinStyle::Miter);
                        if (poly_intersection_area(p_exp, sp_clean) > 1e-6) {
                            touches = true;
                            Poly2D sp_exp = poly_offset_largest(sp_clean, 0.05, JoinStyle::Miter);
                            if (sp_exp.size() >= 3) sp_use = std::move(sp_exp);
                        }
                    }
                    if (touches) {
                        auto merged = poly_union({cur_plank, sp_use});
                        double best_a = 0.0;
                        for (auto& mp : merged) {
                            double a = poly_area(mp);
                            if (a > best_a) { best_a = a; cur_plank = std::move(mp); }
                        }
                        integrated = true;
                        plank_modified = true;
                    }
                }
            }
            if (!integrated) {
                res.stringer_polys.push_back(std::move(ps.st_pts));
            }
        }
        if (plank_modified && cur_plank.size() >= 3) {
            res.plank_poly_rot = std::move(cur_plank);
        }
    }

    // ------------------------------------------------------------
    // Rib caps (rc1, rc2)
    // ------------------------------------------------------------
    std::vector<Poly2D> rc_cutters;
    struct RcInfo { bool act; double s; double e; double t; bool recess; };
    RcInfo rcs[2] = {
        {p.rc1_act, p.rc1_start, p.rc1_end, p.rc1_thick, p.rc1_recess},
        {p.rc2_act, p.rc2_start, p.rc2_end, p.rc2_thick, p.rc2_recess}
    };
    if (!rib_poly.empty() && (p.rc1_act || p.rc2_act)) {
        for (int idx = 0; idx < 2; ++idx) {
            const auto& rc = rcs[idx];
            if (!rc.act || rc.s == rc.e) continue;
            double min_p = std::min(rc.s, rc.e);
            double max_p = std::max(rc.s, rc.e);
            double t = (rc.t > 0.0) ? std::max(rc.t, 0.05) : 0.05;

            std::vector<std::pair<double, double>> sub_ranges;
            if (min_p < 0.0 && max_p > 0.0 && (max_p - min_p) >= 180.0) {
                sub_ranges = {{min_p, 0.0}, {0.0, max_p}};
            } else {
                sub_ranges = {{min_p, max_p}};
            }

            for (auto [seg_min, seg_max] : sub_ranges) {
                std::vector<double> xs, ys, nxs, nys;
                get_slice_curve(lc, seg_min, seg_max, xs, ys, nxs, nys);
                if (xs.size() < 2) continue;

                Poly2D cap_poly_unrot;
                if (rc.recess) {
                    Poly2D cap_out, cap_in, cut_out, cut_in;
                    for (size_t i = 0; i < xs.size(); ++i) {
                        Vec2 pt{xs[i], ys[i]};
                        Vec2 nv{nxs[i], nys[i]};
                        Vec2 p_in = pt + nv * t;

                        double xi = pt.x;
                        double yu = interp1d(xi, u_x_orig, u_y_orig);
                        double yl = interp1d(xi, l_x_orig, l_y_orig);
                        bool is_upper = (std::abs(yu - yl) < 1e-4)
                                            ? (nv.y < 0.0)
                                            : (std::abs(pt.y - yu) < std::abs(pt.y - yl));

                        double s_u = (xi / p.chord) * 100.0;
                        double s_l = -(xi / p.chord) * 100.0;
                        double t_u = 0.0, t_l = 0.0;
                        for (const auto& rk : rcs) {
                            if (rk.act && rk.recess) {
                                double lo = std::min(rk.s, rk.e), hi = std::max(rk.s, rk.e);
                                if (lo <= s_u && s_u <= hi) t_u = std::max(t_u, std::max(rk.t, 0.05));
                                if (lo <= s_l && s_l <= hi) t_l = std::max(t_l, std::max(rk.t, 0.05));
                            }
                        }
                        if (t_u > 0.0 && t_l > 0.0) {
                            double y_lim = (yu * t_l + yl * t_u) / (t_u + t_l);
                            if (is_upper && p_in.y < y_lim) p_in.y = y_lim;
                            if (!is_upper && p_in.y > y_lim) p_in.y = y_lim;
                        } else if (is_upper) {
                            if (p_in.y < yl) p_in.y = yl;
                        } else {
                            if (p_in.y > yu) p_in.y = yu;
                        }

                        cap_out.push_back(pt);
                        cap_in.push_back(p_in);
                        cut_out.push_back(pt - nv * 2.0);
                        cut_in.push_back(p_in);
                    }
                    cap_poly_unrot = cap_out;
                    for (auto it = cap_in.rbegin(); it != cap_in.rend(); ++it) cap_poly_unrot.push_back(*it);

                    Poly2D rot_cut;
                    rot_cut.reserve(cut_out.size() + cut_in.size());
                    for (const auto& q : cut_out) rot_cut.push_back(R_mat.apply_around(q, spar_pivot));
                    for (auto it = cut_in.rbegin(); it != cut_in.rend(); ++it)
                        rot_cut.push_back(R_mat.apply_around(*it, spar_pivot));
                    Poly2D cleaned = poly_clean(rot_cut);
                    if (!cleaned.empty()) rc_cutters.push_back(std::move(cleaned));
                } else {
                    Poly2D in_b, cap_s;
                    for (size_t i = 0; i < xs.size(); ++i) {
                        Vec2 pt{xs[i], ys[i]};
                        Vec2 nv{nxs[i], nys[i]};
                        in_b.push_back(pt - nv * 0.1);
                        cap_s.push_back(pt - nv * (0.1 + t));
                    }
                    cap_poly_unrot = cap_s;
                    for (auto it = in_b.rbegin(); it != in_b.rend(); ++it) cap_poly_unrot.push_back(*it);
                }

                Poly2D rot_cap;
                rot_cap.reserve(cap_poly_unrot.size());
                for (const auto& q : cap_poly_unrot) rot_cap.push_back(R_mat.apply_around(q, spar_pivot));
                Poly2D cleaned_cap = poly_clean(rot_cap);
                if (poly_area(cleaned_cap) > 1e-4) {
                    if (idx == 0) res.rc1_cap_polys.push_back(std::move(cleaned_cap));
                    else res.rc2_cap_polys.push_back(std::move(cleaned_cap));
                }
            }
        }
        if (!rc_cutters.empty()) {
            double orig_area = poly_area(rib_poly);
            Poly2D diff = poly_difference_largest(rib_poly, rc_cutters);
            if (!diff.empty() && poly_area(diff) > std::max(orig_area * 0.01, 1e-3)) {
                rib_poly = std::move(diff);
            }
        }
    }

    // ------------------------------------------------------------
    // TE caps
    // ------------------------------------------------------------
    std::vector<Poly2D> te_groove_polys;
    Poly2D u_pts_rev, l_pts_rev;
    std::vector<double> dist_u, dist_l;
    build_rev_arc_dist(u_x_orig, u_y_orig, u_pts_rev, dist_u);
    build_rev_arc_dist(l_x_orig, l_y_orig, l_pts_rev, dist_l);

    if (!rib_poly.empty() && p.te_cut > 0.0 &&
        (p.te_cap_uf_act || p.te_cap_ur_act || p.te_cap_lf_act || p.te_cap_lr_act)) {
        double te_front_edge = p.te_cut + p.te_overlap;
        double t_eff = (p.te_cap_thick > 0.0) ? std::max(p.te_cap_thick, 0.1) : 0.1;

        auto build_te_cap = [&](const Poly2D& pts_rev, const std::vector<double>& dist_arr, bool is_upper) {
            bool f_act = is_upper ? p.te_cap_uf_act : p.te_cap_lf_act;
            double f_w = is_upper ? p.te_cap_uf_w : p.te_cap_lf_w;
            bool r_act = is_upper ? p.te_cap_ur_act : p.te_cap_lr_act;
            double r_w = is_upper ? p.te_cap_ur_w : p.te_cap_lr_w;

            struct Zone { double start_d; double end_d; bool is_front; };
            std::vector<Zone> zones;
            if (f_act && f_w > 0.0) zones.push_back({te_front_edge, std::max(0.0, te_front_edge - f_w), true});
            if (r_act && r_w > 0.0) zones.push_back({r_w, 0.0, false});

            for (const auto& z : zones) {
                if (z.start_d <= 0.0 || z.start_d <= z.end_d) continue;
                Vec2 p_start = interp_poly_at_dist(z.start_d, dist_arr, pts_rev);
                Vec2 p_end = interp_poly_at_dist(z.end_d, dist_arr, pts_rev);

                Poly2D raw_surf;
                raw_surf.push_back(p_start);
                for (size_t i = pts_rev.size(); i-- > 0;) {
                    if (dist_arr[i] < z.start_d && dist_arr[i] > z.end_d) {
                        raw_surf.push_back(pts_rev[i]);
                    }
                }
                raw_surf.push_back(p_end);
                Poly2D surf = resample_curve(raw_surf, 20);
                size_t np = surf.size();

                std::vector<double> cum_d(np, 0.0);
                for (size_t i = 1; i < np; ++i) cum_d[i] = cum_d[i - 1] + dist(surf[i], surf[i - 1]);
                double tot_d = cum_d.back();

                Poly2D in_b, out_b, cap_s;
                constexpr double eps_out = 5.0;
                for (size_t i = 0; i < np; ++i) {
                    Vec2 pt = surf[i];
                    Vec2 v = (i + 1 < np) ? (surf[i + 1] - pt) : (pt - surf[i - 1]);
                    Vec2 nv{-v.y, v.x};
                    double nm = norm(nv);
                    nv = (nm > 0.0) ? (nv / nm) : Vec2{0.0, 1.0};
                    if (is_upper && nv.y < 0.0) nv = -nv;
                    if (!is_upper && nv.y > 0.0) nv = -nv;

                    double s_pct = is_upper ? (pt.x / p.chord) * 100.0 : -(pt.x / p.chord) * 100.0;
                    double rc_offset = 0.0;
                    for (const auto& rk : rcs) {
                        if (rk.act && rk.recess) {
                            double lo = std::min(rk.s, rk.e), hi = std::max(rk.s, rk.e);
                            if (lo <= s_pct && s_pct <= hi) {
                                rc_offset = std::max(rc_offset, std::max(rk.t, 0.05));
                            }
                        }
                    }

                    double t_ratio = (tot_d > 1e-6) ? (1.0 - cum_d[i] / tot_d)
                                                    : (1.0 - static_cast<double>(i) / static_cast<double>(np - 1));
                    if (z.is_front && p.te_cap_thick > 0.0) {
                        Vec2 p_in = pt - nv * (rc_offset + p.te_cap_thick);
                        double yu = interp1d(pt.x, u_x_orig, u_y_orig);
                        double yl = interp1d(pt.x, l_x_orig, l_y_orig);
                        if (is_upper && p_in.y < yl) p_in.y = yl;
                        if (!is_upper && p_in.y > yu) p_in.y = yu;
                        in_b.push_back(p_in);
                        cap_s.push_back(pt - nv * rc_offset);
                        out_b.push_back(pt + nv * eps_out);
                    } else if (!z.is_front && p.te_cap_thick > 0.0) {
                        double local_cut = p.te_cap_thick * t_ratio;
                        Vec2 p_in = pt - nv * (rc_offset + local_cut);
                        double yu = interp1d(pt.x, u_x_orig, u_y_orig);
                        double yl = interp1d(pt.x, l_x_orig, l_y_orig);
                        double ymid = 0.5 * (yu + yl);
                        if (is_upper) {
                            if (p_in.y < yl) p_in.y = yl;
                            if (p.te_cap_ur_act && p.te_cap_lr_act && p_in.y < ymid) p_in.y = ymid;
                        } else {
                            if (p_in.y > yu) p_in.y = yu;
                            if (p.te_cap_ur_act && p.te_cap_lr_act && p_in.y > ymid) p_in.y = ymid;
                        }
                        in_b.push_back(p_in);
                        cap_s.push_back(pt - nv * rc_offset);
                        out_b.push_back(pt + nv * eps_out);
                    } else {
                        in_b.push_back(pt + nv * 0.1);
                        cap_s.push_back(pt + nv * (0.1 + t_eff));
                        out_b.push_back(pt + nv * eps_out);
                    }
                }

                Poly2D rot_g, rot_c;
                for (const auto& q : in_b) rot_g.push_back(R_mat.apply_around(q, spar_pivot));
                for (auto it = out_b.rbegin(); it != out_b.rend(); ++it)
                    rot_g.push_back(R_mat.apply_around(*it, spar_pivot));
                for (const auto& q : cap_s) rot_c.push_back(R_mat.apply_around(q, spar_pivot));
                for (auto it = in_b.rbegin(); it != in_b.rend(); ++it)
                    rot_c.push_back(R_mat.apply_around(*it, spar_pivot));

                Poly2D gp = poly_clean(rot_g);
                if (!gp.empty()) {
                    if (p.te_cap_thick > 0.0) te_groove_polys.push_back(std::move(gp));
                    res.te_cap_polys.push_back(std::move(rot_c));
                }
            }
        };

        build_te_cap(u_pts_rev, dist_u, true);
        build_te_cap(l_pts_rev, dist_l, false);
        if (!te_groove_polys.empty()) {
            Poly2D diff = poly_difference_largest(rib_poly, te_groove_polys);
            if (!diff.empty()) rib_poly = std::move(diff);
        }
    }

    // ------------------------------------------------------------
    // TE balsa
    // ------------------------------------------------------------
    if (!rib_poly.empty() && p.te_balsa_act && !p.is_carbon && p.te_balsa_start != p.te_balsa_end) {
        Vec2 p_cut_u = (p.te_cut > 0.0) ? interp_poly_at_dist(p.te_cut, dist_u, u_pts_rev)
                                        : Vec2{u_x_orig.back(), u_y_orig.back()};
        Vec2 p_cut_l = (p.te_cut > 0.0) ? interp_poly_at_dist(p.te_cut, dist_l, l_pts_rev)
                                        : Vec2{l_x_orig.back(), l_y_orig.back()};
        double s1 = p.te_balsa_start, s2 = p.te_balsa_end;
        double pct_low = (s1 <= 0.0 && s2 >= 0.0) ? std::abs(s1) : ((s2 <= 0.0 && s1 >= 0.0) ? std::abs(s2) : std::abs(s1));
        double pct_up  = (s1 <= 0.0 && s2 >= 0.0) ? std::abs(s2) : ((s2 <= 0.0 && s1 >= 0.0) ? std::abs(s1) : std::abs(s2));

        double x_up = std::min(p_cut_u.x, (pct_up / 100.0) * p.chord);
        Vec2 p_up{x_up, interp1d(x_up, u_x_orig, u_y_orig)};
        double x_lo = std::min(p_cut_l.x, (pct_low / 100.0) * p.chord);
        Vec2 p_lo{x_lo, interp1d(x_lo, l_x_orig, l_y_orig)};

        Poly2D balsa;
        balsa.push_back(p_up);
        for (size_t i = 0; i < u_x_orig.size(); ++i) {
            if (x_up < u_x_orig[i] && u_x_orig[i] < p_cut_u.x) balsa.push_back({u_x_orig[i], u_y_orig[i]});
        }
        balsa.push_back(p_cut_u);
        if (p.te_cut > 0.0 || dist(p_cut_u, p_cut_l) > 1e-4) balsa.push_back(p_cut_l);
        for (size_t i = l_x_orig.size(); i-- > 0;) {
            if (x_lo < l_x_orig[i] && l_x_orig[i] < p_cut_l.x) balsa.push_back({l_x_orig[i], l_y_orig[i]});
        }
        balsa.push_back(p_lo);

        Poly2D rot_b;
        rot_b.reserve(balsa.size());
        for (const auto& q : balsa) rot_b.push_back(R_mat.apply_around(q, spar_pivot));
        Poly2D inter = poly_intersection_largest(rot_b, rib_poly);
        if (poly_area(inter) > 1e-3) res.te_balsa_pts = std::move(inter);
    }

    // ------------------------------------------------------------
    // TE cut (split main rib & trailing edge part)
    // ------------------------------------------------------------
    bool has_te_cut = false;
    Vec2 P_u_rot{}, P_l_rot{};
    if (!rib_poly.empty() && p.te_cut > 0.0) {
        has_te_cut = true;
        P_u_rot = R_mat.apply_around(interp_poly_at_dist(p.te_cut, dist_u, u_pts_rev), spar_pivot);
        P_l_rot = R_mat.apply_around(interp_poly_at_dist(p.te_cut, dist_l, l_pts_rev), spar_pivot);
        Vec2 P_u_rot_te = R_mat.apply_around(interp_poly_at_dist(p.te_cut + p.te_overlap, dist_u, u_pts_rev), spar_pivot);
        Vec2 P_l_rot_te = R_mat.apply_around(interp_poly_at_dist(p.te_cut + p.te_overlap, dist_l, l_pts_rev), spar_pivot);

        Poly2D main_poly = cut_polygon_by_line(rib_poly, P_u_rot, P_l_rot, false);
        if (!main_poly.empty()) rib_poly = std::move(main_poly);

        Poly2D te_poly = cut_polygon_by_line(poly_clean(res.final_rib_orig), P_u_rot_te, P_l_rot_te, true);
        if (!te_poly.empty()) {
            std::vector<Poly2D> all_te_cutters = rc_cutters;
            all_te_cutters.insert(all_te_cutters.end(), te_groove_polys.begin(), te_groove_polys.end());
            if (!all_te_cutters.empty()) {
                double orig_te_area = poly_area(te_poly);
                Poly2D te_diff = poly_difference_largest(te_poly, all_te_cutters);
                if (!te_diff.empty() && poly_area(te_diff) > std::max(orig_te_area * 0.01, 1e-3)) {
                    te_poly = std::move(te_diff);
                }
            }
            res.te_part_coords = std::move(te_poly);
        }
    }

    res.final_rib_mod = rib_poly;

    // ------------------------------------------------------------
    // Spar & Bolt holes (rotated by base_aoa = spar_rot_deg)
    // ------------------------------------------------------------
    Mat2 R_spar = Mat2::rotation_deg(-p.spar_rot_deg);
    res.c_m = spar_pivot;
    res.c_b1 = R_spar.apply_vec({p.bolt1_dx, p.bolt1_dy}) + res.c_m;
    res.c_b2 = R_spar.apply_vec({p.bolt2_dx, p.bolt2_dy}) + res.c_m;
    res.c_f  = R_spar.apply_vec({p.front_dx, p.front_dy}) + res.c_m;
    res.c_f2 = R_spar.apply_vec({p.front2_dx, p.front2_dy}) + res.c_m;
    res.c_r  = R_spar.apply_vec({p.rear_dx, p.rear_dy}) + res.c_m;

    if (p.spar_hole_dia > 0.0) {
        double rx = p.spar_hole_dia / 2.0;
        double ry = (p.spar_hole_dv > 0.0) ? (p.spar_hole_dv / 2.0) : rx;
        res.hole_m = make_ellipse(res.c_m, rx, ry, 0.0, 64);
    }
    bool is_slotted_rear = false;
    if (p.rear_dia > 0.0) {
        if (p.has_rear_slot && p.rear_slot_thick > 1e-5) {
            Vec2 C1_r = res.c_m + p.rear_rel_C1;
            Vec2 C2_r = res.c_m + p.rear_rel_C2;
            if (dist(C1_r, C2_r) >= 1e-5) {
                Poly2D slot = build_slanted_circle_slot_poly(C1_r, C2_r, p.rear_dia * 0.5, p.rear_slot_thick);
                if (slot.size() >= 3) {
                    res.hole_r = std::move(slot);
                    is_slotted_rear = true;
                }
            }
        }
        if (!is_slotted_rear) {
            res.hole_r = make_circle(res.c_r, p.rear_dia / 2.0, 48);
        }
    }
    if (p.front_dia > 0.0)  res.hole_f  = make_circle(res.c_f,  p.front_dia / 2.0, 48);
    if (p.front2_dia > 0.0) res.hole_f2 = make_circle(res.c_f2, p.front2_dia / 2.0, 48);
    if (p.bolt1_dia > 0.0)  res.hole_b1 = make_circle(res.c_b1, p.bolt1_dia / 2.0, 36);
    if (p.bolt2_dia > 0.0)  res.hole_b2 = make_circle(res.c_b2, p.bolt2_dia / 2.0, 36);

    // ------------------------------------------------------------
    // Truss cutouts, gouge-avoidance scaling, fillet, tabs & X-brace / Diag holes
    // ------------------------------------------------------------
    std::vector<double> u_x_guide, u_y_guide, l_x_guide, l_y_guide;
    get_smoothed_guideline(u_x_orig, u_y_orig, p.chord, p.plank_start, p.plank_end, p.plank_thick,
                           true, resolved_stepped, u_x_guide, u_y_guide);
    get_smoothed_guideline(l_x_orig, l_y_orig, p.chord, p.plank_start, p.plank_end, p.plank_thick,
                           false, resolved_stepped, l_x_guide, l_y_guide);

    Poly2D inner_poly_canvas;
    if (!rib_poly.empty()) {
        inner_poly_canvas = poly_offset_largest(poly_clean(res.final_rib_orig), -p.margin_outer, JoinStyle::Round);
        if (inner_poly_canvas.empty()) {
            inner_poly_canvas = poly_offset_largest(rib_poly, -p.margin_outer, JoinStyle::Round);
        }
        if (inner_poly_canvas.empty()) {
            res.warnings.push_back("Outer Margin is too large! Trusses cannot be generated.");
        } else if (has_te_cut) {
            inner_poly_canvas = cut_polygon_by_line(inner_poly_canvas, P_u_rot, P_l_rot, false);
        }
    }

    double minx_guide = std::min(*std::min_element(u_x_guide.begin(), u_x_guide.end()),
                                 *std::min_element(l_x_guide.begin(), l_x_guide.end()));
    double maxx_guide = std::max(*std::max_element(u_x_guide.begin(), u_x_guide.end()),
                                 *std::max_element(l_x_guide.begin(), l_x_guide.end()));

    double dh_prot = p.spar_hole_dia * 0.5 + p.margin_spar;
    double dv_prot = (p.spar_hole_dv >= 0.0) ? (p.spar_hole_dv * 0.5 + p.margin_spar) : dh_prot;

    std::vector<std::vector<Seg2D>> blocks_f, blocks_r;
    if (p.truss_front_n > 0) {
        double sx_f = get_truss_start_x(spar_x, spar_y, dh_prot, dv_prot, p.truss_angle, -1, false,
                                        u_x_guide, u_y_guide, l_x_guide, l_y_guide, minx_guide);
        auto bf = generate_zigzag_raw(sx_f, p.truss_front_n + 1, -1, p.truss_angle, false,
                                      u_x_guide, u_y_guide, l_x_guide, l_y_guide, minx_guide);
        if (!bf.empty()) blocks_f.push_back(std::move(bf));
    }
    if (p.truss_rear_n > 0) {
        double sx_r = get_truss_start_x(spar_x, spar_y, dh_prot, dv_prot, p.truss_angle, 1, true,
                                        u_x_guide, u_y_guide, l_x_guide, l_y_guide, maxx_guide);
        auto br = generate_zigzag_raw(sx_r, p.truss_rear_n + 1, 1, p.truss_angle, true,
                                      u_x_guide, u_y_guide, l_x_guide, l_y_guide, maxx_guide);
        if (!br.empty()) blocks_r.push_back(std::move(br));
    }

    auto h_polys_sharp = process_blocks_sharp(blocks_f, blocks_r, R_mat, spar_pivot,
                                              inner_poly_canvas, p.beam_width);

    // Build obstacle protection zones
    std::vector<Poly2D> active_obs_list;
    if (p.bolt1_dia >= 0.0) active_obs_list.push_back(make_circle(res.c_b1, p.bolt1_dia * 0.5 + p.margin_bolt, 48));
    if (p.bolt2_dia >= 0.0) active_obs_list.push_back(make_circle(res.c_b2, p.bolt2_dia * 0.5 + p.margin_bolt, 48));
    if (p.spar_hole_dia >= 0.0) {
        double rx = p.spar_hole_dia * 0.5;
        double ry = (p.spar_hole_dv >= 0.0) ? (p.spar_hole_dv * 0.5) : rx;
        Poly2D em = make_ellipse(res.c_m, rx, ry, 0.0, 64);
        Poly2D bm = poly_offset_largest(em, p.margin_spar, JoinStyle::Round);
        if (!bm.empty()) active_obs_list.push_back(std::move(bm));
    }
    if (p.front_dia > 0.0)  active_obs_list.push_back(make_circle(res.c_f,  p.front_dia * 0.5 + p.margin_spar, 48));
    if (p.front2_dia > 0.0) active_obs_list.push_back(make_circle(res.c_f2, p.front2_dia * 0.5 + p.margin_spar, 48));
    if (p.rear_dia >= 0.0) {
        if (is_slotted_rear && res.hole_r.size() >= 3) {
            Poly2D br = poly_offset_largest(res.hole_r, p.margin_spar, JoinStyle::Round);
            if (!br.empty()) active_obs_list.push_back(std::move(br));
        } else {
            active_obs_list.push_back(make_circle(res.c_r, p.rear_dia * 0.5 + p.margin_spar, 48));
        }
    }

    // Trailing-edge balsa + outer margin obstacle (shrinks or deletes overlapping trusses)
    if (res.te_balsa_pts.size() >= 3) {
        Poly2D tb_obs = (p.margin_outer > 1e-6)
            ? poly_offset_largest(res.te_balsa_pts, p.margin_outer)
            : res.te_balsa_pts;
        if (tb_obs.size() >= 3) active_obs_list.push_back(std::move(tb_obs));
    }

    // X-brace holes: rear spar top -> closest point on main spar outer surface
    if (p.x_dia > 0.0 && (!p.xb_rel_pts.empty() || !p.xb_t_list.empty())) {
        std::vector<Vec2> xb_centers;
        if (!p.xb_rel_pts.empty()) {
            xb_centers.reserve(p.xb_rel_pts.size());
            for (const auto& rel : p.xb_rel_pts) {
                xb_centers.push_back(res.c_m + rel);
            }
        } else {
            Vec2 p_r_top{res.c_r.x, res.c_r.y + std::max(0.0, p.rear_dia) * 0.5};
            double a_m = std::max(p.spar_hole_dia * 0.5, 1e-6);
            double b_m = std::max(p.spar_hole_dv * 0.5, 1e-6);
            double dx_m = p_r_top.x - res.c_m.x;
            double dz_m = p_r_top.y - res.c_m.y;
            Vec2 p_m_attach;
            if (std::abs(a_m - b_m) < 1e-9) {
                double d_mr = std::hypot(dx_m, dz_m);
                p_m_attach = (d_mr > 1e-9)
                    ? Vec2{res.c_m.x + a_m * dx_m / d_mr, res.c_m.y + a_m * dz_m / d_mr}
                    : Vec2{res.c_m.x + a_m, res.c_m.y};
            } else {
                double th = std::atan2(dz_m / b_m, dx_m / a_m);
                for (int it = 0; it < 16; ++it) {
                    double st = std::sin(th), ct_v = std::cos(th);
                    double g = (b_m * b_m - a_m * a_m) * st * ct_v + a_m * dx_m * st - b_m * dz_m * ct_v;
                    double gp = (b_m * b_m - a_m * a_m) * (ct_v * ct_v - st * st) + a_m * dx_m * ct_v + b_m * dz_m * st;
                    if (std::abs(gp) < 1e-12) break;
                    double step = std::clamp(g / gp, -0.5, 0.5);
                    th -= step;
                    if (std::abs(step) < 1e-12) break;
                }
                p_m_attach = Vec2{res.c_m.x + a_m * std::cos(th), res.c_m.y + b_m * std::sin(th)};
            }
            for (double xt : p.xb_t_list) {
                xb_centers.push_back(p_m_attach * (1.0 - xt) + p_r_top * xt);
            }
        }
        for (const Vec2& ct : xb_centers) {
            Poly2D xb_poly = make_circle(ct, p.x_dia * 0.5, 48);
            Poly2D xb_obs  = make_circle(ct, p.x_dia * 0.5 + p.margin_outer, 48);
            bool is_contained = false;
            for (const auto& cell : h_polys_sharp) {
                if (poly_contains(cell.poly, xb_poly)) {
                    is_contained = true;
                    break;
                }
            }
            if (is_contained) {
                res.xb_r_skipped.push_back(std::move(xb_poly));
                res.skipped_xb_centers.push_back(ct);
            } else {
                res.xb_r_active.push_back(std::move(xb_poly));
                res.active_xb_centers.push_back(ct);
                active_obs_list.push_back(std::move(xb_obs));
            }
        }
    }

    // Diagonal spar slots
    for (const auto& dp : p.diag_params) {
        Vec2 vec = res.c_r - res.c_m;
        double dist_L = norm(vec);
        if (dist_L <= 1e-9) continue;
        Vec2 u = vec / dist_L;
        Vec2 P_start = res.c_m + u * (p.spar_hole_dia * 0.5);
        Vec2 P_end = res.c_r - u * (std::max(0.0, p.rear_dia) * 0.5 - dp.R);
        Vec2 C1 = P_start + (P_end - P_start) * dp.t1;
        Vec2 C2 = P_start + (P_end - P_start) * dp.t2;
        Poly2D dpoly = build_slanted_circle_slot_poly(C1, C2, dp.R, dp.t);
        if (!dpoly.empty()) {
            res.diag_poly_pts_list.push_back(dpoly);
            Poly2D dobs = poly_offset_largest(dpoly, p.margin_outer, JoinStyle::Round);
            if (!dobs.empty()) active_obs_list.push_back(std::move(dobs));
        }
    }

    // Gouge boundary: poly_a = rib_poly offset inward by margin_outer (cut at TE)
    // Any protrusion of a truss cell outside poly_a corresponds to plank/stringer/TE gouges.
    Poly2D poly_a_safe;
    if (!rib_poly.empty() && !inner_poly_canvas.empty()) {
        poly_a_safe = poly_offset_largest(rib_poly, -p.margin_outer, JoinStyle::Round);
        if (has_te_cut && !poly_a_safe.empty()) {
            poly_a_safe = cut_polygon_by_line(poly_a_safe, P_u_rot, P_l_rot, false);
        }
        // Match Python L2398 guard: ignore gouge clamp if poly_a collapsed (< 55% of canvas) on ultra-thin tip ribs
        if (!poly_a_safe.empty() && poly_area(poly_a_safe) < poly_area(inner_poly_canvas) * 0.55) {
            poly_a_safe.clear();
        }
    }

    // Uniform triangle scaling around farthest anchor to avoid all obstacles cleanly
    std::vector<SharpTrussCell> final_sharp;
    if (!p.fast_mode && (!active_obs_list.empty() || !poly_a_safe.empty())) {
        for (const auto& cell : h_polys_sharp) {
            if (cell.poly.size() < 3) continue;
            std::vector<Poly2D> hit_obs;
            for (const auto& obs : active_obs_list) {
                if (poly_intersection_area(cell.poly, obs) > 0.1) {
                    hit_obs.push_back(obs);
                }
            }
            bool hits_gouge = false;
            if (!poly_a_safe.empty()) {
                auto chips = poly_difference_all(cell.poly, {poly_a_safe});
                for (auto& ch : chips) {
                    if (poly_area(ch) > 0.1) {
                        hit_obs.push_back(std::move(ch));
                        hits_gouge = true;
                    }
                }
            }
            if (hit_obs.empty()) {
                final_sharp.push_back(cell);
                continue;
            }

            // Build candidate anchors: vertices, centroid, edge midpoints
            std::vector<Vec2> anchors;
            anchors.reserve(cell.poly.size() * 2 + 1);
            for (const auto& pt : cell.poly) anchors.push_back(pt);
            anchors.push_back(poly_centroid(cell.poly));
            for (size_t i = 0; i + 1 < cell.poly.size(); ++i) {
                anchors.push_back((cell.poly[i] + cell.poly[i + 1]) * 0.5);
            }

            // Compute obstacle center
            Vec2 obs_center{0.0, 0.0};
            double wsum = 0.0;
            for (const auto& o : hit_obs) {
                double oa = poly_area(o);
                Vec2 oc = poly_centroid(o);
                obs_center = obs_center + oc * oa;
                wsum += oa;
            }
            if (wsum > 1e-9) obs_center = obs_center / wsum;

            std::sort(anchors.begin(), anchors.end(), [&](const Vec2& a, const Vec2& b) {
                return dist(a, obs_center) > dist(b, obs_center);
            });

            Poly2D best_p;
            double best_area = 0.0;
            double best_k = 0.05;

            for (const auto& anchor : anchors) {
                double low = std::max(0.05, best_k);
                double high = 1.0;
                double ans_k = 0.0;
                Poly2D ans_poly;

                while (high - low > 0.01) {
                    double mid = 0.5 * (low + high);
                    Poly2D ps = poly_scale(cell.poly, mid, anchor);
                    bool hit = false;
                    for (const auto& o : hit_obs) {
                        if (poly_intersection_area(ps, o) > 0.1) {
                            hit = true;
                            break;
                        }
                    }
                    if (!hit && hits_gouge && !poly_a_safe.empty()) {
                        auto rem = poly_difference_all(ps, {poly_a_safe});
                        double rem_a = 0.0;
                        for (const auto& r : rem) rem_a += poly_area(r);
                        if (rem_a > 0.1) hit = true;
                    }
                    if (hit) {
                        high = mid;
                    } else {
                        low = mid;
                        ans_k = mid;
                        ans_poly = std::move(ps);
                    }
                }

                if (!ans_poly.empty() && ans_k > 0.0) {
                    double a_area = poly_area(ans_poly);
                    if (a_area > best_area) {
                        bool ok = true;
                        if (p.min_hole_dia > 0.0) {
                            auto core = poly_offset_largest(ans_poly, -p.min_hole_dia * 0.5, JoinStyle::Round);
                            if (core.empty()) ok = false;
                        }
                        if (ok) {
                            best_area = a_area;
                            best_p = std::move(ans_poly);
                            best_k = ans_k;
                        }
                    }
                }
            }
            if (!best_p.empty() && best_area > 5.0) {
                final_sharp.push_back({std::move(best_p), cell.is_rear, cell.b_idx});
            }
        }
    } else {
        final_sharp = std::move(h_polys_sharp);
    }

    // Apply per-truss scale factor, corner fillet, min_hole_dia filter & tab centers
    auto add_truss_with_tabs = [&](const Poly2D& poly) {
        if (p.tabs_active && poly.size() >= 3) {
            for (size_t i = 0; i + 1 < poly.size(); ++i) {
                double slen = dist(poly[i], poly[i + 1]);
                if (slen >= 4.0 * p.truss_tab_width) {
                    res.tab_centers.push_back((poly[i] + poly[i + 1]) * 0.5);
                }
            }
        }
        res.final_truss_holes.push_back(poly);
    };

    constexpr double kPi = 3.14159265358979323846;
    for (const auto& cell : final_sharp) {
        Poly2D pc = poly_clean(cell.poly);
        if (pc.empty()) continue;

        const auto& slist = cell.is_rear ? p.truss_scale_rear : p.truss_scale_front;
        double factor = (cell.b_idx >= 0 && static_cast<size_t>(cell.b_idx) < slist.size())
                            ? slist[static_cast<size_t>(cell.b_idx)]
                            : 1.0;
        if (std::abs(factor - 1.0) > 1e-9) {
            double r_approx = std::sqrt(poly_area(pc) / kPi);
            double offset_val = r_approx * (1.0 - factor);
            pc = poly_offset_largest(pc, -offset_val, JoinStyle::Round);
            if (pc.empty()) continue;
        }

        if (p.truss_fillet > 0.0) {
            auto shrunk = poly_offset_all(pc, -p.truss_fillet, JoinStyle::Round);
            for (const auto& sp : shrunk) {
                auto expanded = poly_offset_all(sp, p.truss_fillet, JoinStyle::Round);
                for (const auto& rp : expanded) {
                    if (poly_area(rp) <= 0.1) continue;
                    if (!p.fast_mode && p.min_hole_dia > 0.0 &&
                        poly_offset_largest(rp, -p.min_hole_dia * 0.5, JoinStyle::Round).empty()) {
                        continue;
                    }
                    add_truss_with_tabs(rp);
                }
            }
        } else {
            if (!p.fast_mode && p.min_hole_dia > 0.0 &&
                poly_offset_largest(pc, -p.min_hole_dia * 0.5, JoinStyle::Round).empty()) {
                continue;
            }
            add_truss_with_tabs(pc);
        }
    }

    return res;
}

std::pair<double, double> RibEngine::get_sandwich_extrude_range(
    double y_local, int rib_index, int total_ribs, double t_rib, double sheet_thick,
    const std::string& align_mode, const std::string& wing_type, bool is_tipside) {
    auto [ys, ye] = get_rib_extrude_range(y_local, rib_index, total_ribs, t_rib, align_mode, wing_type);
    bool center = is_center_wing(wing_type);
    double y0 = 0.0;
    if (center && y_local < -1e-3) {
        // Center wing left half (Y < 0): RootSide is toward Y=0 (+Y), TipSide is toward -half_span (-Y)
        y0 = is_tipside ? (ys - sheet_thick) : ye;
    } else {
        // Normal wing & center wing right half (Y >= 0): RootSide is -Y, TipSide is +Y
        y0 = is_tipside ? ye : (ys - sheet_thick);
    }
    return {y0, y0 + sheet_thick};
}

void RibEngine::sync_carbon_rib_trusses_from_core(RibResult& cr_res, const RibResult& core_res) {
    Vec2 d_cm = cr_res.c_m - core_res.c_m;
    Poly2D safe_inner;
    if (cr_res.final_rib_mod.size() >= 3) {
        safe_inner = poly_offset_largest(cr_res.final_rib_mod, -1.0, JoinStyle::Round);
    }

    cr_res.final_truss_holes.clear();
    cr_res.final_truss_holes.reserve(core_res.final_truss_holes.size());
    for (const auto& h : core_res.final_truss_holes) {
        Poly2D shifted;
        shifted.reserve(h.size());
        for (const auto& pt : h) shifted.push_back(pt + d_cm);
        if (safe_inner.size() >= 3 && !poly_contains(safe_inner, shifted)) {
            Poly2D clipped = poly_intersection_largest(shifted, safe_inner);
            if (poly_area(clipped) > 5.0) {
                cr_res.final_truss_holes.push_back(std::move(clipped));
            }
        } else {
            cr_res.final_truss_holes.push_back(std::move(shifted));
        }
    }

    cr_res.tab_centers.clear();
    cr_res.tab_centers.reserve(core_res.tab_centers.size());
    for (const auto& tb : core_res.tab_centers) {
        cr_res.tab_centers.push_back(tb + d_cm);
    }
}

RibResult RibEngine::generate_rib_at_y(const ProjectConfig& cfg, double y_local, int rib_index) {
    int total_ribs = static_cast<int>(cfg.y_positions.size());
    double thickness = get_rib_thickness_at_index(cfg, rib_index);
    auto [ys, ye] = get_rib_extrude_range(y_local, rib_index, total_ribs, thickness,
                                          cfg.rib_extrude_align, cfg.wing_type);
    RibResult res = generate_rib_at_y_range(cfg, y_local, rib_index, ys, ye, false, false, -1.0);

    // Compute separate RootSide / TipSide TE Balsa shapes at their actual sandwich mid-planes
    if (cfg.te_balsa_act && res.te_balsa_pts.size() >= 3 && cfg.te_balsa_thick > 0.0) {
        auto [rs_ys, rs_ye] = get_sandwich_extrude_range(
            y_local, rib_index, total_ribs, thickness, cfg.te_balsa_thick,
            cfg.rib_extrude_align, cfg.wing_type, false);
        auto [ts_ys, ts_ye] = get_sandwich_extrude_range(
            y_local, rib_index, total_ribs, thickness, cfg.te_balsa_thick,
            cfg.rib_extrude_align, cfg.wing_type, true);
        RibResult r_rs = generate_rib_at_y_range(cfg, y_local, rib_index, rs_ys, rs_ye, false, true, -1.0);
        RibResult r_ts = generate_rib_at_y_range(cfg, y_local, rib_index, ts_ys, ts_ye, false, true, -1.0);
        res.te_balsa_rootside_pts = std::move(r_rs.te_balsa_pts);
        res.te_balsa_tipside_pts = std::move(r_ts.te_balsa_pts);
        res.te_balsa_rs_ys = rs_ys; res.te_balsa_rs_ye = rs_ye;
        res.te_balsa_ts_ys = ts_ys; res.te_balsa_ts_ye = ts_ye;
    }
    return res;
}

RibResult RibEngine::generate_rib_at_y_range(const ProjectConfig& cfg, double y_local, int rib_index,
                                             double ys, double ye, bool is_carbon,
                                             bool fast_mode, double te_cut_override) {
    int total_ribs = static_cast<int>(cfg.y_positions.size());
    double thickness = std::max(ye - ys, 1e-3);
    double y_mid = 0.5 * (ys + ye);

    bool center = is_center_wing(cfg.wing_type);
    double t = 0.0;
    if (center) {
        double half_span = cfg.wing_span > 0.0 ? cfg.wing_span / 2.0 : 1.0;
        t = std::clamp(std::abs(y_mid) / half_span, 0.0, 1.0);
    } else if (cfg.wing_span > 0.0) {
        t = y_mid / cfg.wing_span;
    }

    double chord = std::max(cfg.chord_root * (1.0 - t) + cfg.chord_tip * t, 1.0);
    // Chord-weighted blend factor so LE, TE, and lofted airfoil surfaces are strictly linear in 3D
    double w_foil = (t * cfg.chord_tip) / chord;
    double spar_pct = cfg.spar_pos_root * (1.0 - w_foil) + cfg.spar_pos_tip * w_foil;
    double local_washout = cfg.washout_root + (cfg.washout_tip - cfg.washout_root) * std::pow(std::max(0.0, t), cfg.washout_exp);
    double local_aoa = cfg.base_aoa - local_washout;

    bool is_root = false, is_tip = false;
    if (center) {
        is_tip = (rib_index == 0) || (rib_index == total_ribs - 1);
        is_root = std::abs(y_local) < 1e-3;
    } else {
        is_root = (rib_index == 0);
        is_tip = (rib_index == total_ribs - 1);
    }

    auto [ms_dia, ms_dv] = get_main_spar_dia_at_y(cfg, y_mid);

    RibParams rp;
    rp.file1 = cfg.file1_path;
    rp.file2 = cfg.file2_path;
    rp.blend_ratio = w_foil;
    rp.chord = chord;
    rp.spar_pct = spar_pct;
    rp.washout_deg = local_aoa;
    rp.spar_rot_deg = cfg.base_aoa;
    rp.spar_hole_dia = ms_dia;
    rp.spar_hole_dv = ms_dv;

    if (cfg.front_spar_dia > 0.0 && cfg.front_spar_dx_root && cfg.front_spar_dx_tip &&
        cfg.front_spar_dy_root && cfg.front_spar_dy_tip) {
        rp.front_dia = cfg.front_spar_dia;
        rp.front_dx = *cfg.front_spar_dx_root * (1.0 - t) + *cfg.front_spar_dx_tip * t;
        rp.front_dy = *cfg.front_spar_dy_root * (1.0 - t) + *cfg.front_spar_dy_tip * t;
    }
    if (cfg.front_spar2_dia > 0.0 && cfg.front_spar2_dx_root && cfg.front_spar2_dx_tip &&
        cfg.front_spar2_dy_root && cfg.front_spar2_dy_tip) {
        rp.front2_dia = cfg.front_spar2_dia;
        rp.front2_dx = *cfg.front_spar2_dx_root * (1.0 - t) + *cfg.front_spar2_dx_tip * t;
        rp.front2_dy = *cfg.front_spar2_dy_root * (1.0 - t) + *cfg.front_spar2_dy_tip * t;
    }
    if (cfg.rear_spar_dia > 0.0 && cfg.rear_spar_dx_root && cfg.rear_spar_dx_tip &&
        cfg.rear_spar_dy_root && cfg.rear_spar_dy_tip) {
        rp.rear_dia = cfg.rear_spar_dia;
        rp.rear_dx = *cfg.rear_spar_dx_root * (1.0 - t) + *cfg.rear_spar_dx_tip * t;
        rp.rear_dy = *cfg.rear_spar_dy_root * (1.0 - t) + *cfg.rear_spar_dy_tip * t;
        if (std::abs(*cfg.rear_spar_dx_tip - *cfg.rear_spar_dx_root) > 1e-6 ||
            std::abs(*cfg.rear_spar_dy_tip - *cfg.rear_spar_dy_root) > 1e-6) {
            double y_rs = ys, y_re = ye;
            if (cfg.rear_spar_cutoff_act) {
                y_rs = std::min(y_rs, cfg.rear_spar_cutoff_start);
                y_re = std::min(y_re, cfg.rear_spar_cutoff_start);
            }
            if (center && y_rs < 0.0 && y_re > 0.0) {
                y_rs = 0.0;
            }
            double st = std::abs(y_re - y_rs);
            if (st > 1e-5) {
                Mat2 R_sp = Mat2::rotation_deg(-cfg.base_aoa);
                auto rel_rear_at = [&](double yv) -> Vec2 {
                    double tv = 0.0;
                    if (center) {
                        double hs = cfg.wing_span > 0.0 ? cfg.wing_span * 0.5 : 1.0;
                        tv = std::clamp(std::abs(yv) / hs, 0.0, 1.0);
                    } else if (cfg.wing_span > 0.0) {
                        tv = std::clamp(yv / cfg.wing_span, 0.0, 1.0);
                    }
                    double rdx = *cfg.rear_spar_dx_root * (1.0 - tv) + *cfg.rear_spar_dx_tip * tv;
                    double rdy = *cfg.rear_spar_dy_root * (1.0 - tv) + *cfg.rear_spar_dy_tip * tv;
                    return R_sp.apply_vec({rdx, rdy});
                };
                rp.has_rear_slot = true;
                rp.rear_rel_C1 = rel_rear_at(y_rs);
                rp.rear_rel_C2 = rel_rear_at(y_re);
                rp.rear_slot_thick = st;
            }
        }
    }

    if (is_root) {
        rp.bolt1_dx = cfg.root_bolt1.dx; rp.bolt1_dy = cfg.root_bolt1.dy; rp.bolt1_dia = cfg.root_bolt1.dia;
        rp.bolt2_dx = cfg.root_bolt2.dx; rp.bolt2_dy = cfg.root_bolt2.dy; rp.bolt2_dia = cfg.root_bolt2.dia;
    } else if (is_tip) {
        rp.bolt1_dx = cfg.tip_bolt1.dx; rp.bolt1_dy = cfg.tip_bolt1.dy; rp.bolt1_dia = cfg.tip_bolt1.dia;
        rp.bolt2_dx = cfg.tip_bolt2.dx; rp.bolt2_dy = cfg.tip_bolt2.dy; rp.bolt2_dia = cfg.tip_bolt2.dia;
    }

    rp.le_interp_active = cfg.le_interp_active;
    rp.le_interp_range = cfg.le_interp_range;
    rp.le_interp_divisions = cfg.le_interp_divisions;

    rp.plank_start = cfg.plank_start;
    rp.plank_end = cfg.plank_end;
    rp.plank_part_start = cfg.plank_part_start;
    rp.plank_part_end = cfg.plank_part_end;
    rp.plank_thick = cfg.plank_thick;
    rp.plank_stepped_act = cfg.plank_stepped_act;
    rp.plank_zones = cfg.plank_zones;

    rp.stringers = filter_stringers_for_y(cfg.stringers, y_mid, cfg.wing_type);

    rp.te_cut = (te_cut_override >= 0.0) ? te_cut_override : cfg.te_cut;
    rp.is_carbon = is_carbon;
    rp.fast_mode = fast_mode;
    rp.te_overlap = cfg.te_overlap;
    rp.te_cap_thick = cfg.te_cap_thick;
    rp.te_cap_uf_act = cfg.te_cap_uf_act; rp.te_cap_uf_w = cfg.te_cap_uf_w;
    rp.te_cap_ur_act = cfg.te_cap_ur_act; rp.te_cap_ur_w = cfg.te_cap_ur_w;
    rp.te_cap_lf_act = cfg.te_cap_lf_act; rp.te_cap_lf_w = cfg.te_cap_lf_w;
    rp.te_cap_lr_act = cfg.te_cap_lr_act; rp.te_cap_lr_w = cfg.te_cap_lr_w;

    rp.rc1_act = cfg.rc1_act; rp.rc1_recess = cfg.rc1_recess;
    rp.rc1_start = cfg.rc1_start; rp.rc1_end = cfg.rc1_end; rp.rc1_thick = cfg.rc1_thick;
    rp.rc2_act = cfg.rc2_act; rp.rc2_recess = cfg.rc2_recess;
    rp.rc2_start = cfg.rc2_start; rp.rc2_end = cfg.rc2_end; rp.rc2_thick = cfg.rc2_thick;

    rp.te_balsa_act = cfg.te_balsa_act && !is_root && !is_tip;
    rp.te_balsa_start = cfg.te_balsa_start;
    rp.te_balsa_end = cfg.te_balsa_end;
    rp.te_balsa_thick = cfg.te_balsa_thick;

    // Truss & margins
    rp.truss_angle = cfg.base_truss_angle;
    rp.truss_front_n = cfg.truss_front_n;
    rp.truss_rear_n = cfg.truss_rear_n;
    rp.truss_scale_front = cfg.truss_scale_front;
    rp.truss_scale_rear = cfg.truss_scale_rear;
    rp.beam_width = (is_root || is_tip) ? cfg.edge_beam_width : cfg.beam_width;
    rp.margin_outer = (is_root || is_tip) ? cfg.margin_outer_edge : cfg.margin_outer;
    rp.margin_spar = cfg.margin_spar;
    rp.margin_bolt = cfg.margin_bolt;
    rp.truss_fillet = cfg.truss_fillet;
    rp.min_hole_dia = cfg.min_hole_dia;
    rp.tabs_active = cfg.tabs_active;
    rp.truss_tab_width = cfg.truss_tab_width;

    // X-brace intersections at y_mid (exact 3D wire endpoints matching export_3d.cpp)
    {
        auto eff_xb = get_effective_xb_zones(cfg);
        auto eff_conns = get_effective_connectors(cfg);
        double r_conn = std::max(cfg.rear_spar_dia * 0.5, 0.0);
        double wr = std::max(cfg.xbrace_wire_dia * 0.5, 0.25);
        Mat2 R_spar_cfg = Mat2::rotation_deg(-cfg.base_aoa);
        bool has_rear = (cfg.rear_spar_dia > 0.0 && cfg.rear_spar_dx_root && cfg.rear_spar_dx_tip &&
                         cfg.rear_spar_dy_root && cfg.rear_spar_dy_tip);

        auto rear_xz_at = [&](double y) -> Vec2 {
            if (!has_rear) return {0.0, 0.0};
            double ty = 0.0;
            if (center) {
                double hs = cfg.wing_span > 0.0 ? cfg.wing_span * 0.5 : 1.0;
                ty = std::clamp(std::abs(y) / hs, 0.0, 1.0);
            } else if (cfg.wing_span > 0.0) {
                ty = std::clamp(y / cfg.wing_span, 0.0, 1.0);
            }
            double rdx = *cfg.rear_spar_dx_root * (1.0 - ty) + *cfg.rear_spar_dx_tip * ty;
            double rdy = *cfg.rear_spar_dy_root * (1.0 - ty) + *cfg.rear_spar_dy_tip * ty;
            return R_spar_cfg.apply_vec({rdx, rdy});
        };

        auto closest_on_ellipse = [](double a, double b, double px, double pz) -> Vec2 {
            if (a <= 1e-6 || b <= 1e-6) return {0.0, 0.0};
            double th = std::atan2(pz * a, px * b);
            for (int it = 0; it < 20; ++it) {
                double st = std::sin(th), ct = std::cos(th);
                double g = (b * b - a * a) * st * ct + a * px * st - b * pz * ct;
                double gp = (b * b - a * a) * (ct * ct - st * st) + a * px * ct + b * pz * st;
                if (std::abs(gp) < 1e-12) break;
                double step = std::clamp(g / gp, -0.5, 0.5);
                th -= step;
                if (std::abs(step) < 1e-12) break;
            }
            return {a * std::cos(th), b * std::sin(th)};
        };

        auto find_nearest_conn = [&](double y_target) -> const EffectiveConnector* {
            const EffectiveConnector* best = nullptr;
            double best_d = 3.0 * r_conn + wr + 5.0;
            for (const auto& cn : eff_conns) {
                double d = std::abs(cn.y - y_target);
                if (d <= best_d) { best_d = d; best = &cn; }
            }
            return best;
        };

        auto rear_attach_at = [&](double y_end) -> Vec2 {
            const EffectiveConnector* nearest = find_nearest_conn(y_end);
            if (nearest) {
                double cy = nearest->y;
                Vec2 rc = rear_xz_at(cy);
                double x_wrap = rc.x - r_conn - wr * 2.5;
                if (!nearest->type.empty() && nearest->type[0] == 'V') {
                    std::string tl = nearest->type;
                    std::transform(tl.begin(), tl.end(), tl.begin(), ::tolower);
                    bool inner_up = (tl.find("root-down") == std::string::npos &&
                                     tl.find("in-down") == std::string::npos &&
                                     tl.find("out-up") == std::string::npos);
                    double y_in = nearest->is_neg_side ? (cy + r_conn) : (cy - r_conn);
                    double y_out = nearest->is_neg_side ? (cy - r_conn) : (cy + r_conn);
                    double y_up = inner_up ? y_in : y_out;
                    double y_dn = inner_up ? y_out : y_in;

                    auto [dh_u, dv_u_raw] = get_main_spar_dia_at_y(cfg, y_up);
                    auto [dh_d, dv_d_raw] = get_main_spar_dia_at_y(cfg, y_dn);
                    double dv_u = (dv_u_raw > 0.0) ? dv_u_raw : dh_u;
                    double dv_d = (dv_d_raw > 0.0) ? dv_d_raw : dh_d;
                    Vec2 r_u = rear_xz_at(y_up);
                    Vec2 r_d = rear_xz_at(y_dn);
                    double t_u = (std::abs(r_u.x) > 1e-6) ? ((x_wrap - r_u.x) / (-r_u.x)) : 0.0;
                    double t_d = (std::abs(r_d.x) > 1e-6) ? ((x_wrap - r_d.x) / (-r_d.x)) : 0.0;
                    double z_u = r_u.y + t_u * ((dv_u * 0.5 - r_conn) - r_u.y);
                    double z_d = r_d.y + t_d * ((-dv_d * 0.5 + r_conn) - r_d.y);
                    return {x_wrap, std::max(z_u, z_d) + r_conn + wr};
                } else {
                    auto [dh_c, dv_c_raw] = get_main_spar_dia_at_y(cfg, cy);
                    double dv_c = (dv_c_raw > 0.0) ? dv_c_raw : dh_c;
                    double px = rc.x, pz = rc.y - (-dv_c * 0.5 + r_conn);
                    double pl = std::hypot(px, pz);
                    double ux = (pl > 1e-6) ? (px / pl) : 1.0;
                    double uz = (pl > 1e-6) ? (pz / pl) : 0.0;
                    double cw_x = rc.x - ux * (r_conn + wr * 2.5);
                    double cw_z = rc.y - uz * (r_conn + wr * 2.5);
                    return {cw_x, cw_z + r_conn + wr};
                }
            } else {
                Vec2 r_e = rear_xz_at(y_end);
                double nv = std::hypot(r_e.x, r_e.y);
                double ux = (nv > 1e-6) ? (r_e.x / nv) : 1.0;
                double uz = (nv > 1e-6) ? (r_e.y / nv) : 0.0;
                double cw_x = r_e.x - ux * (r_conn + wr * 2.5);
                double cw_z = r_e.y - uz * (r_conn + wr * 2.5);
                return {cw_x, cw_z + r_conn + wr};
            }
        };

        for (const auto& z : eff_xb) {
            double y_m_s = z.start - z.offset;
            double y_m_e = z.end + z.offset;

            bool hit1 = (y_m_s <= y_mid && y_mid <= z.end) || (z.end <= y_mid && y_mid <= y_m_s);
            bool hit2 = (y_m_e <= y_mid && y_mid <= z.start) || (z.start <= y_mid && y_mid <= y_m_e);
            if (!hit1 && !hit2) continue;

            if (hit1) {
                double t1 = (std::abs(z.end - y_m_s) > 1e-9) ? ((y_mid - y_m_s) / (z.end - y_m_s)) : 0.5;
                rp.xb_t_list.push_back(t1);
                rp.x_dia = cfg.xbrace_dia;
                if (has_rear) {
                    Vec2 p_c1 = rear_attach_at(z.end);
                    auto [md_s, mdv_s] = get_main_spar_dia_at_y(cfg, y_m_s);
                    double dv_s = (mdv_s > 0.0) ? mdv_s : md_s;
                    Vec2 p_m1 = closest_on_ellipse(md_s * 0.5 + wr, dv_s * 0.5 + wr, p_c1.x, p_c1.y);
                    rp.xb_rel_pts.push_back(p_m1 * (1.0 - t1) + p_c1 * t1);
                }
            }
            if (hit2) {
                double t2 = (std::abs(z.start - y_m_e) > 1e-9) ? ((y_mid - y_m_e) / (z.start - y_m_e)) : 0.5;
                rp.xb_t_list.push_back(t2);
                rp.x_dia = cfg.xbrace_dia;
                if (has_rear) {
                    Vec2 p_c2 = rear_attach_at(z.start);
                    auto [md_e, mdv_e] = get_main_spar_dia_at_y(cfg, y_m_e);
                    double dv_e = (mdv_e > 0.0) ? mdv_e : md_e;
                    Vec2 p_m2 = closest_on_ellipse(md_e * 0.5 + wr, dv_e * 0.5 + wr, p_c2.x, p_c2.y);
                    rp.xb_rel_pts.push_back(p_m2 * (1.0 - t2) + p_c2 * t2);
                }
            }
        }
    }

    // Diagonal spar intersections across [ys, ye]
    for (const auto& d : get_effective_diag_spars(cfg)) {
        double lo_d = std::min(d.y_main, d.y_rear), hi_d = std::max(d.y_main, d.y_rear);
        if (lo_d <= ye && ys <= hi_d) {
            double Y1 = std::clamp(ys, lo_d, hi_d);
            double Y2 = std::clamp(ye, lo_d, hi_d);
            double t1 = (Y1 - d.y_main) / (d.y_rear - d.y_main);
            double t2 = (Y2 - d.y_main) / (d.y_rear - d.y_main);
            rp.diag_params.push_back({t1, t2, std::max(0.0, cfg.rear_spar_dia) * 0.5, thickness});
        }
    }

    RibResult res = generate_single_rib(rp);

    // Constrain end-rib carbon sheets (RootSide / TipSide) to share the exact same truss
    // cutout positions (relative to c_m) as the core styrofoam rib so laminated layers align cleanly.
    if (is_carbon && !fast_mode) {
        double core_thick = get_rib_thickness_at_index(cfg, rib_index);
        auto [c_ys, c_ye] = get_rib_extrude_range(y_local, rib_index, total_ribs, core_thick,
                                                  cfg.rib_extrude_align, cfg.wing_type);
        RibResult core_res = generate_rib_at_y_range(cfg, y_local, rib_index, c_ys, c_ye,
                                                     false, false, -1.0);
        sync_carbon_rib_trusses_from_core(res, core_res);
    }

    return res;
}

}  // namespace winggen
