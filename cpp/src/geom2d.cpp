#include "winggen/geom2d.h"

#include <clipper2/clipper.h>

#include <algorithm>
#include <cmath>
#include <limits>

namespace winggen {

namespace {
constexpr double kScale = 1e6;
constexpr double kInvScale = 1e-6;
constexpr double kPi = 3.14159265358979323846;

Clipper2Lib::Path64 to_path64(const Poly2D& poly) {
    Clipper2Lib::Path64 path;
    path.reserve(poly.size());
    for (const auto& pt : poly) {
        if (std::isfinite(pt.x) && std::isfinite(pt.y)) {
            path.emplace_back(static_cast<int64_t>(std::llround(pt.x * kScale)),
                              static_cast<int64_t>(std::llround(pt.y * kScale)));
        }
    }
    if (path.size() >= 3 && !Clipper2Lib::IsPositive(path)) {
        std::reverse(path.begin(), path.end());
    }
    return path;
}

Poly2D from_path64(const Clipper2Lib::Path64& path) {
    Poly2D out;
    out.reserve(path.size() + 1);
    for (const auto& pt : path) {
        out.push_back({static_cast<double>(pt.x) * kInvScale,
                       static_cast<double>(pt.y) * kInvScale});
    }
    if (out.size() >= 3) {
        if (dist(out.front(), out.back()) > 1e-9) {
            out.push_back(out.front());
        }
    }
    return out;
}

Poly2D extract_largest(const Clipper2Lib::Paths64& paths) {
    double best_area = 0.0;
    const Clipper2Lib::Path64* best = nullptr;
    for (const auto& p : paths) {
        if (p.size() < 3) continue;
        double a = std::abs(Clipper2Lib::Area(p));
        if (a > best_area) {
            best_area = a;
            best = &p;
        }
    }
    return best ? from_path64(*best) : Poly2D{};
}
}  // namespace

double interp1d(double x, const std::vector<double>& xs, const std::vector<double>& ys) {
    if (xs.empty() || ys.empty()) return 0.0;
    size_t n = std::min(xs.size(), ys.size());
    if (n == 1) return ys[0];
    if (x <= xs.front()) return ys.front();
    if (x >= xs[n - 1]) return ys[n - 1];

    auto it = std::upper_bound(xs.begin(), xs.begin() + static_cast<std::ptrdiff_t>(n), x);
    size_t idx = static_cast<size_t>(std::distance(xs.begin(), it));
    if (idx == 0) return ys[0];
    if (idx >= n) return ys[n - 1];
    double x0 = xs[idx - 1], x1 = xs[idx];
    double y0 = ys[idx - 1], y1 = ys[idx];
    double dx = x1 - x0;
    if (std::abs(dx) < 1e-15) return y0;
    return y0 + (y1 - y0) * ((x - x0) / dx);
}

std::vector<double> gradient1d(const std::vector<double>& ys) {
    size_t n = ys.size();
    std::vector<double> g(n, 0.0);
    if (n < 2) return g;
    g[0] = ys[1] - ys[0];
    g[n - 1] = ys[n - 1] - ys[n - 2];
    for (size_t i = 1; i + 1 < n; ++i) {
        g[i] = 0.5 * (ys[i + 1] - ys[i - 1]);
    }
    return g;
}

// Exact not-a-knot cubic spline matching scipy.interpolate.CubicSpline(t, y)
std::vector<double> cubic_spline_eval(const std::vector<double>& ts,
                                      const std::vector<double>& ys,
                                      const std::vector<double>& t_eval) {
    size_t n = std::min(ts.size(), ys.size());
    std::vector<double> out(t_eval.size(), 0.0);
    if (n == 0) return out;
    if (n == 1) {
        std::fill(out.begin(), out.end(), ys[0]);
        return out;
    }
    if (n < 4) {
        for (size_t i = 0; i < t_eval.size(); ++i) out[i] = interp1d(t_eval[i], ts, ys);
        return out;
    }

    // Build tridiagonal system for slopes s_i = y'(t_i) (exact SciPy not-a-knot formulation)
    std::vector<double> h(n - 1), dx_slope(n - 1);
    for (size_t i = 0; i + 1 < n; ++i) {
        h[i] = ts[i + 1] - ts[i];
        if (std::abs(h[i]) < 1e-15) h[i] = 1e-15;
        dx_slope[i] = (ys[i + 1] - ys[i]) / h[i];
    }

    // Tridiagonal matrix: sub (a), diag (b), sup (c), rhs (d)
    // Plus not-a-knot has one extra entry at row 0 (col 2) and row n-1 (col n-3),
    // which we eliminate cleanly via Gaussian elimination on rows 0 and n-1.
    std::vector<double> a(n, 0.0), b(n, 0.0), c(n, 0.0), d(n, 0.0);

    // Interior equations: i = 1 .. n-2
    for (size_t i = 1; i + 1 < n; ++i) {
        a[i] = h[i];
        b[i] = 2.0 * (h[i - 1] + h[i]);
        c[i] = h[i - 1];
        d[i] = 3.0 * (h[i] * dx_slope[i - 1] + h[i - 1] * dx_slope[i]);
    }

    // Row 0 (not-a-knot at t_1):
    // h[1]*s[0] + (h[0]+h[1])*s[1] - ... wait: standard Hermite third-derivative continuity at t_1:
    // h[1]^2 * s[0] + (h[0]+h[1])*(h[1]-h[0])... let's use exact SciPy formula:
    // A00 = h[1], A01 = h[0] + h[1], A02 = 0? No!
    // Exact third derivative continuity at t_1:
    // (s[0] + s[1] - 2*dx_slope[0]) / h[0]^2 = (s[1] + s[2] - 2*dx_slope[1]) / h[1]^2
    // Wait: f'''(t1-) = 6*(s[0] + s[1] - 2*dx0)/h0^2, f'''(t1+) = 6*(s[1] + s[2] - 2*dx1)/h1^2
    // Multiply by h0^2 * h1^2:
    // h1^2 * s[0] + (h1^2 - h0^2) * s[1] - h0^2 * s[2] = 2*h1^2*dx0 - 2*h0^2*dx1
    // Eliminate s[2] using row 1 (a[1]*s[0] + b[1]*s[1] + c[1]*s[2] = d[1]):
    {
        double e0 = h[1] * h[1];
        double e1 = h[1] * h[1] - h[0] * h[0];
        double e2 = -h[0] * h[0];
        double rhs0 = 2.0 * h[1] * h[1] * dx_slope[0] - 2.0 * h[0] * h[0] * dx_slope[1];
        double f = e2 / c[1];
        b[0] = e0 - f * a[1];
        c[0] = e1 - f * b[1];
        d[0] = rhs0 - f * d[1];
    }

    // Row n-1 (not-a-knot at t_{n-2}):
    // h_{n-2}^2 * s[n-3] + (h_{n-2}^2 - h_{n-3}^2) * s[n-2] - h_{n-3}^2 * s[n-1]
    //   = 2*h_{n-2}^2 * dx_{n-3} - 2*h_{n-3}^2 * dx_{n-2}
    // Eliminate s[n-3] using row n-2 (a[n-2]*s[n-3] + b[n-2]*s[n-2] + c[n-2]*s[n-1] = d[n-2]):
    {
        size_t m = n - 2;
        double e0 = h[m] * h[m];
        double e1 = h[m] * h[m] - h[m - 1] * h[m - 1];
        double e2 = -h[m - 1] * h[m - 1];
        double rhsN = 2.0 * h[m] * h[m] * dx_slope[m - 1] - 2.0 * h[m - 1] * h[m - 1] * dx_slope[m];
        double f = e0 / a[m];
        a[n - 1] = e1 - f * b[m];
        b[n - 1] = e2 - f * c[m];
        d[n - 1] = rhsN - f * d[m];
    }

    // Thomas algorithm
    for (size_t i = 1; i < n; ++i) {
        double w = a[i] / b[i - 1];
        b[i] -= w * c[i - 1];
        d[i] -= w * d[i - 1];
    }
    std::vector<double> s(n, 0.0);
    s[n - 1] = d[n - 1] / b[n - 1];
    for (size_t i = n - 1; i-- > 0;) {
        s[i] = (d[i] - c[i] * s[i + 1]) / b[i];
    }

    // Evaluate piecewise Hermite cubic polynomials
    for (size_t k = 0; k < t_eval.size(); ++k) {
        double x = t_eval[k];
        size_t idx = 0;
        if (x <= ts.front()) {
            idx = 0;
        } else if (x >= ts[n - 1]) {
            idx = n - 2;
        } else {
            auto it = std::upper_bound(ts.begin(), ts.begin() + static_cast<std::ptrdiff_t>(n), x);
            idx = static_cast<size_t>(std::distance(ts.begin(), it)) - 1;
            if (idx >= n - 1) idx = n - 2;
        }
        double dx = x - ts[idx];
        double hi = h[idx];
        double c0 = ys[idx];
        double c1 = s[idx];
        double c2 = (3.0 * dx_slope[idx] - 2.0 * s[idx] - s[idx + 1]) / hi;
        double c3 = (s[idx] + s[idx + 1] - 2.0 * dx_slope[idx]) / (hi * hi);
        out[k] = ((c3 * dx + c2) * dx + c1) * dx + c0;
    }
    return out;
}

Poly2D resample_curve(const Poly2D& pts, int target_count) {
    if (pts.empty() || target_count <= 0) return {};
    if (pts.size() == 1) return Poly2D(static_cast<size_t>(target_count), pts[0]);

    std::vector<double> dists(pts.size(), 0.0);
    std::vector<double> xs(pts.size()), ys(pts.size());
    xs[0] = pts[0].x;
    ys[0] = pts[0].y;
    for (size_t i = 1; i < pts.size(); ++i) {
        dists[i] = dists[i - 1] + dist(pts[i], pts[i - 1]);
        xs[i] = pts[i].x;
        ys[i] = pts[i].y;
    }
    double total = dists.back();
    if (total <= 1e-15) {
        return Poly2D(static_cast<size_t>(target_count), pts[0]);
    }
    Poly2D out;
    out.reserve(static_cast<size_t>(target_count));
    for (int i = 0; i < target_count; ++i) {
        double d = (target_count > 1) ? (total * static_cast<double>(i) / static_cast<double>(target_count - 1)) : 0.0;
        out.push_back({interp1d(d, dists, xs), interp1d(d, dists, ys)});
    }
    return out;
}

double poly_signed_area(const Poly2D& poly) {
    if (poly.size() < 3) return 0.0;
    double a = 0.0;
    size_t n = poly.size();
    for (size_t i = 0; i < n; ++i) {
        const auto& p0 = poly[i];
        const auto& p1 = poly[(i + 1) % n];
        a += p0.x * p1.y - p1.x * p0.y;
    }
    return 0.5 * a;
}

double poly_area(const Poly2D& poly) {
    return std::abs(poly_signed_area(poly));
}

Vec2 poly_centroid(const Poly2D& poly) {
    if (poly.empty()) return {0.0, 0.0};
    double a2 = 0.0, cx = 0.0, cy = 0.0;
    size_t n = poly.size();
    for (size_t i = 0; i < n; ++i) {
        const auto& p0 = poly[i];
        const auto& p1 = poly[(i + 1) % n];
        double cross = p0.x * p1.y - p1.x * p0.y;
        a2 += cross;
        cx += (p0.x + p1.x) * cross;
        cy += (p0.y + p1.y) * cross;
    }
    if (std::abs(a2) < 1e-12) {
        double sx = 0.0, sy = 0.0;
        for (const auto& p : poly) { sx += p.x; sy += p.y; }
        return {sx / static_cast<double>(n), sy / static_cast<double>(n)};
    }
    return {cx / (3.0 * a2), cy / (3.0 * a2)};
}

void poly_bounds(const Poly2D& poly, double& min_x, double& min_y, double& max_x, double& max_y) {
    min_x = min_y = std::numeric_limits<double>::infinity();
    max_x = max_y = -std::numeric_limits<double>::infinity();
    for (const auto& p : poly) {
        min_x = std::min(min_x, p.x);
        min_y = std::min(min_y, p.y);
        max_x = std::max(max_x, p.x);
        max_y = std::max(max_y, p.y);
    }
}

Poly2D make_circle(const Vec2& center, double radius, int segments) {
    return make_ellipse(center, radius, radius, 0.0, segments);
}

Poly2D make_ellipse(const Vec2& center, double rx, double ry, double rot_deg, int segments) {
    if (rx <= 0.0 || ry <= 0.0 || segments < 3) return {};
    Mat2 R = Mat2::rotation_deg(rot_deg);
    Poly2D out;
    out.reserve(static_cast<size_t>(segments) + 1);
    for (int i = 0; i <= segments; ++i) {
        double th = (2.0 * kPi * static_cast<double>(i)) / static_cast<double>(segments);
        Vec2 local{rx * std::cos(th), ry * std::sin(th)};
        Vec2 rot = R.apply_vec(local);
        out.push_back({center.x + rot.x, center.y + rot.y});
    }
    return out;
}

Poly2D make_capsule(const Vec2& p1, const Vec2& p2, double radius, int arc_steps) {
    if (radius <= 0.0) return {};
    Vec2 v = p2 - p1;
    double len = norm(v);
    if (len < 1e-9) return make_circle(p1, radius, std::max(16, arc_steps * 2));
    double ang = std::atan2(v.y, v.x);
    Poly2D out;
    out.reserve(static_cast<size_t>(arc_steps) * 2 + 3);
    // Semicircle around p2 from ang - pi/2 to ang + pi/2
    for (int i = 0; i <= arc_steps; ++i) {
        double a = (ang - 0.5 * kPi) + kPi * (static_cast<double>(i) / static_cast<double>(arc_steps));
        out.push_back({p2.x + radius * std::cos(a), p2.y + radius * std::sin(a)});
    }
    // Semicircle around p1 from ang + pi/2 to ang + 3*pi/2
    for (int i = 0; i <= arc_steps; ++i) {
        double a = (ang + 0.5 * kPi) + kPi * (static_cast<double>(i) / static_cast<double>(arc_steps));
        out.push_back({p1.x + radius * std::cos(a), p1.y + radius * std::sin(a)});
    }
    out.push_back(out.front());
    return out;
}

Poly2D poly_scale(const Poly2D& poly, double k, const Vec2& anchor) {
    Poly2D out;
    out.reserve(poly.size());
    for (const auto& pt : poly) {
        out.push_back({anchor.x + (pt.x - anchor.x) * k,
                       anchor.y + (pt.y - anchor.y) * k});
    }
    return out;
}

Poly2D poly_clean(const Poly2D& poly) {
    if (poly.size() < 3) return {};
    Clipper2Lib::Paths64 subj{to_path64(poly)};
    Clipper2Lib::Paths64 sol = Clipper2Lib::Union(subj, Clipper2Lib::FillRule::NonZero);
    return extract_largest(sol);
}

std::vector<Poly2D> poly_union(const std::vector<Poly2D>& polys) {
    Clipper2Lib::Paths64 subj;
    subj.reserve(polys.size());
    for (const auto& p : polys) {
        if (p.size() >= 3) subj.push_back(to_path64(p));
    }
    if (subj.empty()) return {};
    Clipper2Lib::Paths64 sol = Clipper2Lib::Union(subj, Clipper2Lib::FillRule::NonZero);
    std::vector<Poly2D> out;
    out.reserve(sol.size());
    for (const auto& p : sol) {
        if (p.size() >= 3 && Clipper2Lib::Area(p) > 0.0) {
            out.push_back(from_path64(p));
        }
    }
    return out;
}

Poly2D poly_difference_largest(const Poly2D& subject, const std::vector<Poly2D>& clips) {
    if (subject.size() < 3) return {};
    Clipper2Lib::Paths64 subj{to_path64(subject)};
    Clipper2Lib::Paths64 clp;
    clp.reserve(clips.size());
    for (const auto& c : clips) {
        if (c.size() >= 3) clp.push_back(to_path64(c));
    }
    if (clp.empty()) return poly_clean(subject);
    Clipper2Lib::Paths64 sol = Clipper2Lib::Difference(subj, clp, Clipper2Lib::FillRule::NonZero);
    return extract_largest(sol);
}

std::vector<Poly2D> poly_difference_all(const Poly2D& subject, const std::vector<Poly2D>& clips) {
    std::vector<Poly2D> out;
    if (subject.size() < 3) return out;
    Clipper2Lib::Paths64 subj{to_path64(subject)};
    Clipper2Lib::Paths64 clp;
    clp.reserve(clips.size());
    for (const auto& c : clips) {
        if (c.size() >= 3) clp.push_back(to_path64(c));
    }
    Clipper2Lib::Paths64 sol = clp.empty()
        ? Clipper2Lib::Union(subj, Clipper2Lib::FillRule::NonZero)
        : Clipper2Lib::Difference(subj, clp, Clipper2Lib::FillRule::NonZero);
    for (const auto& p : sol) {
        if (p.size() >= 3 && Clipper2Lib::Area(p) > 0.0) {
            out.push_back(from_path64(p));
        }
    }
    return out;
}

Poly2D poly_intersection_largest(const Poly2D& a, const Poly2D& b) {
    if (a.size() < 3 || b.size() < 3) return {};
    Clipper2Lib::Paths64 subj{to_path64(a)};
    Clipper2Lib::Paths64 clp{to_path64(b)};
    Clipper2Lib::Paths64 sol = Clipper2Lib::Intersect(subj, clp, Clipper2Lib::FillRule::NonZero);
    return extract_largest(sol);
}

double poly_intersection_area(const Poly2D& a, const Poly2D& b) {
    if (a.size() < 3 || b.size() < 3) return 0.0;
    double ax0, ay0, ax1, ay1, bx0, by0, bx1, by1;
    poly_bounds(a, ax0, ay0, ax1, ay1);
    poly_bounds(b, bx0, by0, bx1, by1);
    if (ax1 < bx0 || bx1 < ax0 || ay1 < by0 || by1 < ay0) return 0.0;

    Clipper2Lib::Paths64 subj{to_path64(a)};
    Clipper2Lib::Paths64 clp{to_path64(b)};
    Clipper2Lib::Paths64 sol = Clipper2Lib::Intersect(subj, clp, Clipper2Lib::FillRule::NonZero);
    double total = 0.0;
    for (const auto& p : sol) {
        total += Clipper2Lib::Area(p) * (kInvScale * kInvScale);
    }
    return std::max(0.0, total);
}

bool poly_contains(const Poly2D& outer, const Poly2D& inner) {
    if (outer.size() < 3 || inner.size() < 3) return false;
    double ox0, oy0, ox1, oy1, ix0, iy0, ix1, iy1;
    poly_bounds(outer, ox0, oy0, ox1, oy1);
    poly_bounds(inner, ix0, iy0, ix1, iy1);
    if (ix0 < ox0 - 1e-4 || ix1 > ox1 + 1e-4 || iy0 < oy0 - 1e-4 || iy1 > oy1 + 1e-4) return false;

    Clipper2Lib::Paths64 subj{to_path64(inner)};
    Clipper2Lib::Paths64 clp{to_path64(outer)};
    Clipper2Lib::Paths64 sol = Clipper2Lib::Difference(subj, clp, Clipper2Lib::FillRule::NonZero);
    double rem = 0.0;
    for (const auto& p : sol) {
        rem += std::abs(Clipper2Lib::Area(p)) * (kInvScale * kInvScale);
    }
    return rem < 1e-3;
}

Poly2D poly_offset_largest(const Poly2D& poly, double delta, JoinStyle join) {
    if (poly.size() < 3) return {};
    Clipper2Lib::Paths64 subj{to_path64(poly)};
    Clipper2Lib::JoinType jt = Clipper2Lib::JoinType::Round;
    if (join == JoinStyle::Miter) jt = Clipper2Lib::JoinType::Miter;
    else if (join == JoinStyle::Square) jt = Clipper2Lib::JoinType::Square;

    // Match Shapely buffer(quad_segs=16) arc discretization tolerance
    double arc_tol = std::max(0.001, std::abs(delta) * (1.0 - std::cos(3.14159265358979323846 / 32.0))) * kScale;
    Clipper2Lib::Paths64 sol = Clipper2Lib::InflatePaths(
        subj, delta * kScale, jt, Clipper2Lib::EndType::Polygon, 5.0, arc_tol);
    return extract_largest(sol);
}

std::vector<Poly2D> poly_offset_all(const Poly2D& poly, double delta, JoinStyle join) {
    std::vector<Poly2D> out;
    if (poly.size() < 3) return out;
    Clipper2Lib::Paths64 subj{to_path64(poly)};
    Clipper2Lib::JoinType jt = Clipper2Lib::JoinType::Round;
    if (join == JoinStyle::Miter) jt = Clipper2Lib::JoinType::Miter;
    else if (join == JoinStyle::Square) jt = Clipper2Lib::JoinType::Square;

    double arc_tol = std::max(0.001, std::abs(delta) * (1.0 - std::cos(3.14159265358979323846 / 32.0))) * kScale;
    Clipper2Lib::Paths64 sol = Clipper2Lib::InflatePaths(
        subj, delta * kScale, jt, Clipper2Lib::EndType::Polygon, 5.0, arc_tol);
    for (const auto& p : sol) {
        if (p.size() >= 3 && Clipper2Lib::Area(p) > 0.0) {
            out.push_back(from_path64(p));
        }
    }
    return out;
}

Poly2D poly_offset_open_side(const Poly2D& poly, double signed_offset, double miter_limit) {
    if (poly.size() < 2 || std::abs(signed_offset) < 1e-6) return poly;

    // Deduplicate consecutive near-identical vertices so Butt end-caps are well-defined
    Poly2D clean;
    clean.reserve(poly.size());
    clean.push_back(poly.front());
    for (size_t i = 1; i < poly.size(); ++i) {
        if (dist(poly[i], clean.back()) > 1e-5) clean.push_back(poly[i]);
    }
    if (clean.size() < 2) return poly;

    double r = std::abs(signed_offset);
    Clipper2Lib::Paths64 subj{to_path64(clean)};
    Clipper2Lib::Paths64 sol = Clipper2Lib::InflatePaths(
        subj, r * kScale, Clipper2Lib::JoinType::Miter, Clipper2Lib::EndType::Butt, miter_limit);
    Poly2D rib = extract_largest(sol);
    if (rib.size() < 4) return {};

    // Ensure CCW winding: walking backward (CW) goes along +left side, walking forward (CCW) goes along -right side
    if (poly_signed_area(rib) < 0.0) {
        std::reverse(rib.begin(), rib.end());
    }

    auto left_normal = [](const Vec2& a, const Vec2& b) -> Vec2 {
        Vec2 d = b - a;
        double L = norm(d);
        return (L > 1e-9) ? Vec2{-d.y / L, d.x / L} : Vec2{0.0, 1.0};
    };
    Vec2 ns = left_normal(clean[0], clean[1]);
    Vec2 ne = left_normal(clean[clean.size() - 2], clean.back());
    Vec2 ps = clean.front() + ns * signed_offset;
    Vec2 pe = clean.back() + ne * signed_offset;

    size_t N = rib.size();
    size_t is = 0, ie = 0;
    double ds_best = 1e30, de_best = 1e30;
    for (size_t i = 0; i < N; ++i) {
        double ds = dist(rib[i], ps);
        double de = dist(rib[i], pe);
        if (ds < ds_best) { ds_best = ds; is = i; }
        if (de < de_best) { de_best = de; ie = i; }
    }
    if (is == ie || ds_best > r * 1.5 + 1.0 || de_best > r * 1.5 + 1.0) return {};

    Poly2D out;
    out.reserve(N);
    size_t cur = is;
    bool walk_cw = (signed_offset > 0.0);
    for (size_t guard = 0; guard <= N; ++guard) {
        if (out.empty() || dist(rib[cur], out.back()) > 1e-4) {
            out.push_back(rib[cur]);
        }
        if (cur == ie) break;
        cur = walk_cw ? ((cur + N - 1) % N) : ((cur + 1) % N);
    }
    if (out.size() < 2) return {};
    return out;
}

Poly2D cut_polygon_by_line(const Poly2D& poly, const Vec2& p1, const Vec2& p2, bool keep_right) {
    if (poly.size() < 3) return {};
    Vec2 v = p2 - p1;
    double len = norm(v);
    if (len < 1e-12) return poly;
    v = v / len;
    // Normal pointing toward +X (right side)
    Vec2 n{v.y, -v.x};
    if (n.x < 0.0 || (std::abs(n.x) < 1e-9 && n.y < 0.0)) n = -n;
    Vec2 side_n = keep_right ? n : -n;

    constexpr double L = 1e5;
    Vec2 a = p1 - v * L;
    Vec2 b = p2 + v * L;
    Poly2D halfplane{a, b, b + side_n * L, a + side_n * L};
    return poly_intersection_largest(poly, halfplane);
}

}  // namespace winggen
