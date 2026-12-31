#pragma once

#include <cmath>
#include <string>
#include <utility>
#include <vector>

namespace winggen {

struct Vec2 {
    double x = 0.0;
    double y = 0.0;

    Vec2 operator+(const Vec2& o) const { return {x + o.x, y + o.y}; }
    Vec2 operator-(const Vec2& o) const { return {x - o.x, y - o.y}; }
    Vec2 operator*(double s) const { return {x * s, y * s}; }
    Vec2 operator/(double s) const { return {x / s, y / s}; }
    Vec2 operator-() const { return {-x, -y}; }
};

inline double dot(const Vec2& a, const Vec2& b) { return a.x * b.x + a.y * b.y; }
inline double norm(const Vec2& a) { return std::hypot(a.x, a.y); }
inline double dist(const Vec2& a, const Vec2& b) { return std::hypot(a.x - b.x, a.y - b.y); }

using Poly2D = std::vector<Vec2>;

struct Mat2 {
    double a00 = 1.0, a01 = 0.0;
    double a10 = 0.0, a11 = 1.0;

    static Mat2 rotation_deg(double deg) {
        constexpr double PI = 3.14159265358979323846;
        double rad = deg * (PI / 180.0);
        double c = std::cos(rad), s = std::sin(rad);
        return {c, -s, s, c};
    }

    // Matches Python: (pt - pivot).dot(R_mat.T) + pivot
    Vec2 apply_around(const Vec2& pt, const Vec2& pivot) const {
        double dx = pt.x - pivot.x;
        double dy = pt.y - pivot.y;
        return {
            a00 * dx + a01 * dy + pivot.x,
            a10 * dx + a11 * dy + pivot.y
        };
    }

    Vec2 apply_vec(const Vec2& v) const {
        return {a00 * v.x + a01 * v.y, a10 * v.x + a11 * v.y};
    }
};

// 1D math helpers matching NumPy / SciPy
double interp1d(double x, const std::vector<double>& xs, const std::vector<double>& ys);
std::vector<double> gradient1d(const std::vector<double>& ys);
std::vector<double> cubic_spline_eval(const std::vector<double>& ts,
                                      const std::vector<double>& ys,
                                      const std::vector<double>& t_eval);
Poly2D resample_curve(const Poly2D& pts, int target_count);

// Polygon metrics
double poly_signed_area(const Poly2D& poly);
double poly_area(const Poly2D& poly);
Vec2 poly_centroid(const Poly2D& poly);
void poly_bounds(const Poly2D& poly, double& min_x, double& min_y, double& max_x, double& max_y);

// Primitive builders
Poly2D make_circle(const Vec2& center, double radius, int segments = 64);
Poly2D make_ellipse(const Vec2& center, double rx, double ry, double rot_deg = 0.0, int segments = 64);
Poly2D make_capsule(const Vec2& p1, const Vec2& p2, double radius, int arc_steps = 16);
Poly2D poly_scale(const Poly2D& poly, double k, const Vec2& anchor);

// Clipper2-backed 2D polygon booleans & offsets (OS-independent integer precision)
enum class JoinStyle { Round = 0, Miter = 1, Square = 2 };

Poly2D poly_clean(const Poly2D& poly);
std::vector<Poly2D> poly_union(const std::vector<Poly2D>& polys);
Poly2D poly_difference_largest(const Poly2D& subject, const std::vector<Poly2D>& clips);
std::vector<Poly2D> poly_difference_all(const Poly2D& subject, const std::vector<Poly2D>& clips);
Poly2D poly_intersection_largest(const Poly2D& a, const Poly2D& b);
double poly_intersection_area(const Poly2D& a, const Poly2D& b);
bool poly_contains(const Poly2D& outer, const Poly2D& inner);
Poly2D poly_offset_largest(const Poly2D& poly, double delta, JoinStyle join = JoinStyle::Round);
std::vector<Poly2D> poly_offset_all(const Poly2D& poly, double delta, JoinStyle join = JoinStyle::Round);
// Exact self-intersection-free one-sided offset of an open polyline via Clipper2 EndType::Butt
// (+signed_offset shifts to the left of travel direction, -signed_offset to the right)
Poly2D poly_offset_open_side(const Poly2D& poly, double signed_offset, double miter_limit = 3.0);
Poly2D cut_polygon_by_line(const Poly2D& poly, const Vec2& p1, const Vec2& p2, bool keep_right);

}  // namespace winggen
