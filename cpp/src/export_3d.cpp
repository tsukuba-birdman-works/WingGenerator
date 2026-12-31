#include "winggen/export_3d.h"
#include "winggen/materials.h"

#include <clipper2/clipper.h>
#include <manifold/manifold.h>
#include <manifold/polygon.h>

#define TINYGLTF_IMPLEMENTATION
#define TINYGLTF_NO_STB_IMAGE
#define TINYGLTF_NO_STB_IMAGE_WRITE
#include <tiny_gltf.h>

#include <algorithm>
#include <cmath>
#include <cstring>
#include <fstream>
#include <limits>

namespace winggen {

namespace {

constexpr double kScale = 1e6;
constexpr double kInvScale = 1e-6;
constexpr double kPi = 3.14159265358979323846;

Clipper2Lib::Path64 to_pos_path64(const Poly2D& poly) {
    Clipper2Lib::Path64 p;
    p.reserve(poly.size());
    for (const auto& pt : poly) {
        if (std::isfinite(pt.x) && std::isfinite(pt.y)) {
            p.emplace_back(static_cast<int64_t>(std::llround(pt.x * kScale)),
                           static_cast<int64_t>(std::llround(pt.y * kScale)));
        }
    }
    if (p.size() >= 3 && !Clipper2Lib::IsPositive(p)) {
        std::reverse(p.begin(), p.end());
    }
    return p;
}

// Extrude a 2D polygon with optional holes into WingGenerator 3D coords:
// 3D X = rib_x - pivot.x, 3D Y = [y_start, y_end], 3D Z = rib_y - pivot.y
// Uses det=+1 mapping: (lx, ly, lz in [0, h]) -> (lx - px, y_end - lz, ly - py)
Mesh3D extrude_poly_with_holes(const Poly2D& outer,
                               const std::vector<Poly2D>& holes,
                               const Vec2& pivot,
                               double y_start,
                               double y_end) {
    Mesh3D out;
    if (outer.size() < 3) return out;
    double h = std::abs(y_end - y_start);
    if (h < 1e-5) return out;
    double y_hi = std::max(y_start, y_end);

    Clipper2Lib::Paths64 subj{to_pos_path64(outer)};
    Clipper2Lib::Paths64 clp;
    for (const auto& hl : holes) {
        if (hl.size() >= 3) clp.push_back(to_pos_path64(hl));
    }

    Clipper2Lib::Paths64 sol = clp.empty()
        ? Clipper2Lib::Union(subj, Clipper2Lib::FillRule::NonZero)
        : Clipper2Lib::Difference(subj, clp, Clipper2Lib::FillRule::NonZero);

    if (sol.empty()) return out;

    // Convert Clipper2 Paths64 to manifold::Polygons (CCW = outer, CW = hole)
    // Note: In Y-up math coords, Clipper2 IsPositive(p) == true is CCW!
    // Wait: let's check shoelace signed area explicitly so outer is ALWAYS CCW and holes ALWAYS CW.
    manifold::Polygons mpolys;
    mpolys.reserve(sol.size());
    for (const auto& p : sol) {
        if (p.size() < 3) continue;
        bool is_outer = Clipper2Lib::IsPositive(p);
        manifold::SimplePolygon sp;
        sp.reserve(p.size());
        for (const auto& pt : p) {
            sp.push_back({static_cast<double>(pt.x) * kInvScale,
                          static_cast<double>(pt.y) * kInvScale});
        }
        // Compute shoelace signed area in math Y-up
        double sa = 0.0;
        for (size_t i = 0; i < sp.size(); ++i) {
            const auto& a = sp[i];
            const auto& b = sp[(i + 1) % sp.size()];
            sa += a.x * b.y - b.x * a.y;
        }
        bool is_ccw = (sa > 0.0);
        if ((is_outer && !is_ccw) || (!is_outer && is_ccw)) {
            std::reverse(sp.begin(), sp.end());
        }
        mpolys.push_back(std::move(sp));
    }

    manifold::Manifold solid = manifold::Manifold::Extrude(mpolys, h);
    if (solid.IsEmpty()) return out;

    manifold::MeshGL mgl = solid.GetMeshGL();
    uint32_t n_verts = mgl.NumVert();
    uint32_t stride = mgl.numProp;
    out.positions.resize(static_cast<size_t>(n_verts) * 3);
    for (uint32_t i = 0; i < n_verts; ++i) {
        double lx = mgl.vertProperties[static_cast<size_t>(i) * stride + 0];
        double ly = mgl.vertProperties[static_cast<size_t>(i) * stride + 1];
        double lz = mgl.vertProperties[static_cast<size_t>(i) * stride + 2];
        out.positions[static_cast<size_t>(i) * 3 + 0] = static_cast<float>(lx - pivot.x);
        out.positions[static_cast<size_t>(i) * 3 + 1] = static_cast<float>(y_hi - lz);
        out.positions[static_cast<size_t>(i) * 3 + 2] = static_cast<float>(ly - pivot.y);
    }
    out.indices = std::move(mgl.triVerts);
    return out;
}

// Loft between two resampled closed 2D polygons along Y with cyclic phase alignment
// and exact concave end-cap triangulation (manifold::Triangulate — safe for C-shaped planks).
Mesh3D loft_closed_polys(const Poly2D& p0_raw, const Vec2& piv0, double y0,
                         const Poly2D& p1_raw, const Vec2& piv1, double y1,
                         int n_samples = 120, bool cap_start = true, bool cap_end = true) {
    Mesh3D out;
    if (p0_raw.size() < 3 || p1_raw.size() < 3 || std::abs(y1 - y0) < 1e-5) return out;

    auto ensure_ccw = [](Poly2D p) {
        if (p.size() >= 3 && dist(p.front(), p.back()) > 1e-6) p.push_back(p.front());
        if (poly_signed_area(p) < 0.0) std::reverse(p.begin(), p.end());
        return p;
    };
    Poly2D r0 = resample_curve(ensure_ccw(p0_raw), n_samples + 1);
    Poly2D r1 = resample_curve(ensure_ccw(p1_raw), n_samples + 1);
    if (static_cast<int>(r0.size()) < n_samples + 1 || static_cast<int>(r1.size()) < n_samples + 1) return out;

    Vec2 pv0 = piv0, pv1 = piv1;
    if (y0 > y1) {
        std::swap(r0, r1);
        std::swap(pv0, pv1);
        std::swap(y0, y1);
        std::swap(cap_start, cap_end);
    }

    int n = n_samples;
    // Align cyclic phase of r1 to r0 to prevent twist between cross-sections
    int best_shift = 0;
    double best_cost = std::numeric_limits<double>::infinity();
    int stride_chk = std::max(1, n / 32);
    for (int s = 0; s < n; ++s) {
        double cost = 0.0;
        for (int i = 0; i < n; i += stride_chk) {
            const Vec2& a = r0[static_cast<size_t>(i)];
            const Vec2& b = r1[static_cast<size_t>((i + s) % n)];
            double dx = (a.x - pv0.x) - (b.x - pv1.x);
            double dy = (a.y - pv0.y) - (b.y - pv1.y);
            cost += dx * dx + dy * dy;
            if (cost >= best_cost) break;
        }
        if (cost < best_cost) {
            best_cost = cost;
            best_shift = s;
        }
    }
    if (best_shift != 0) {
        Poly2D r1_rot(static_cast<size_t>(n));
        for (int i = 0; i < n; ++i) r1_rot[static_cast<size_t>(i)] = r1[static_cast<size_t>((i + best_shift) % n)];
        r1 = std::move(r1_rot);
    }

    // Ring 0 at y0 (indices 0..n-1), Ring 1 at y1 (indices n..2n-1)
    out.positions.reserve(static_cast<size_t>(n) * 2 * 3);
    for (int i = 0; i < n; ++i) {
        out.positions.push_back(static_cast<float>(r0[static_cast<size_t>(i)].x - pv0.x));
        out.positions.push_back(static_cast<float>(y0));
        out.positions.push_back(static_cast<float>(r0[static_cast<size_t>(i)].y - pv0.y));
    }
    for (int i = 0; i < n; ++i) {
        out.positions.push_back(static_cast<float>(r1[static_cast<size_t>(i)].x - pv1.x));
        out.positions.push_back(static_cast<float>(y1));
        out.positions.push_back(static_cast<float>(r1[static_cast<size_t>(i)].y - pv1.y));
    }

    for (int i = 0; i < n; ++i) {
        uint32_t a0 = static_cast<uint32_t>(i);
        uint32_t b0 = static_cast<uint32_t>((i + 1) % n);
        uint32_t a1 = static_cast<uint32_t>(n + i);
        uint32_t b1 = static_cast<uint32_t>(n + (i + 1) % n);
        out.indices.push_back(a0); out.indices.push_back(a1); out.indices.push_back(b1);
        out.indices.push_back(a0); out.indices.push_back(b1); out.indices.push_back(b0);
    }

    auto add_concave_cap = [&](const Poly2D& ring, const Vec2& pv, uint32_t base_idx, bool flip_winding) {
        manifold::SimplePolygon sp;
        sp.reserve(static_cast<size_t>(n));
        for (int i = 0; i < n; ++i) {
            sp.push_back({ring[static_cast<size_t>(i)].x - pv.x,
                          ring[static_cast<size_t>(i)].y - pv.y});
        }
        auto tris = manifold::Triangulate({sp});
        for (const auto& t : tris) {
            uint32_t i0 = base_idx + static_cast<uint32_t>(t[0]);
            uint32_t i1 = base_idx + static_cast<uint32_t>(t[1]);
            uint32_t i2 = base_idx + static_cast<uint32_t>(t[2]);
            if (flip_winding) {
                out.indices.push_back(i0); out.indices.push_back(i2); out.indices.push_back(i1);
            } else {
                out.indices.push_back(i0); out.indices.push_back(i1); out.indices.push_back(i2);
            }
        }
    };

    if (cap_start) add_concave_cap(r0, pv0, 0u, false);
    if (cap_end)   add_concave_cap(r1, pv1, static_cast<uint32_t>(n), true);
    return out;
}

void append_mesh3d(Mesh3D& dst, const Mesh3D& src) {
    if (src.positions.empty() || src.indices.empty()) return;
    uint32_t base = static_cast<uint32_t>(dst.positions.size() / 3);
    dst.positions.insert(dst.positions.end(), src.positions.begin(), src.positions.end());
    dst.indices.reserve(dst.indices.size() + src.indices.size());
    for (uint32_t idx : src.indices) dst.indices.push_back(base + idx);
}

// Build a straight circular/elliptical cylinder along Y
Mesh3D build_spar_cylinder(double cx0, double cz0, double rx0, double rz0, double y0,
                           double cx1, double cz1, double rx1, double rz1, double y1,
                           int segs = 48) {
    Mesh3D out;
    if (rx0 <= 0.0 || rx1 <= 0.0 || std::abs(y1 - y0) < 1e-5) return out;
    Poly2D p0 = make_ellipse({cx0, cz0}, rx0, (rz0 > 0.0 ? rz0 : rx0), 0.0, segs);
    Poly2D p1 = make_ellipse({cx1, cz1}, rx1, (rz1 > 0.0 ? rz1 : rx1), 0.0, segs);
    return loft_closed_polys(p0, {0.0, 0.0}, y0, p1, {0.0, 0.0}, y1, segs, true, true);
}

// Build a straight 3D tube between arbitrary 3D points p0 -> p1 with given radius
Mesh3D build_tube_3d(const std::array<double, 3>& p0, const std::array<double, 3>& p1,
                     double radius, int segs = 16) {
    Mesh3D out;
    if (radius <= 0.0 || segs < 3) return out;
    double dx = p1[0] - p0[0], dy = p1[1] - p0[1], dz = p1[2] - p0[2];
    double len = std::sqrt(dx * dx + dy * dy + dz * dz);
    if (len < 1e-6) return out;
    double ax = dx / len, ay = dy / len, az = dz / len;

    // Pick arbitrary orthogonal basis (u, v) perpendicular to axis a
    double upx = (std::abs(az) < 0.9) ? 0.0 : 1.0;
    double upy = 0.0;
    double upz = (std::abs(az) < 0.9) ? 1.0 : 0.0;
    double ux = ay * upz - az * upy;
    double uy = az * upx - ax * upz;
    double uz = ax * upy - ay * upx;
    double ul = std::sqrt(ux * ux + uy * uy + uz * uz);
    ux /= ul; uy /= ul; uz /= ul;
    double vx = ay * uz - az * uy;
    double vy = az * ux - ax * uz;
    double vz = ax * uy - ay * ux;

    out.positions.reserve(static_cast<size_t>(segs) * 2 * 3);
    for (int ring = 0; ring < 2; ++ring) {
        const auto& c = (ring == 0) ? p0 : p1;
        for (int i = 0; i < segs; ++i) {
            double th = (2.0 * kPi * static_cast<double>(i)) / static_cast<double>(segs);
            double ct = std::cos(th) * radius, st = std::sin(th) * radius;
            out.positions.push_back(static_cast<float>(c[0] + ux * ct + vx * st));
            out.positions.push_back(static_cast<float>(c[1] + uy * ct + vy * st));
            out.positions.push_back(static_cast<float>(c[2] + uz * ct + vz * st));
        }
    }
    for (int i = 0; i < segs; ++i) {
        uint32_t a0 = static_cast<uint32_t>(i);
        uint32_t b0 = static_cast<uint32_t>((i + 1) % segs);
        uint32_t a1 = static_cast<uint32_t>(segs + i);
        uint32_t b1 = static_cast<uint32_t>(segs + (i + 1) % segs);
        out.indices.push_back(a0); out.indices.push_back(b0); out.indices.push_back(b1);
        out.indices.push_back(a0); out.indices.push_back(b1); out.indices.push_back(a1);
    }
    return out;
}

ScenePart3D make_part(const std::string& name, Mesh3D&& mesh, const std::string& mat_name) {
    const auto& ms = get_material_spec(mat_name);
    return {name, std::move(mesh), ms.rgba, ms.metallic, ms.roughness};
}

Mesh3D manifold_to_mesh3d(const manifold::Manifold& solid) {
    Mesh3D out;
    if (solid.IsEmpty()) return out;
    manifold::MeshGL mgl = solid.GetMeshGL();
    uint32_t nv = mgl.NumVert();
    uint32_t stride = mgl.numProp;
    out.positions.resize(static_cast<size_t>(nv) * 3);
    for (uint32_t i = 0; i < nv; ++i) {
        out.positions[static_cast<size_t>(i) * 3 + 0] = mgl.vertProperties[static_cast<size_t>(i) * stride + 0];
        out.positions[static_cast<size_t>(i) * 3 + 1] = mgl.vertProperties[static_cast<size_t>(i) * stride + 1];
        out.positions[static_cast<size_t>(i) * 3 + 2] = mgl.vertProperties[static_cast<size_t>(i) * stride + 2];
    }
    out.indices = std::move(mgl.triVerts);
    return out;
}

// Build a watertight Manifold pipe (solid if r_in <= 0, hollow if 0 < r_in < r_out) from p0 to p1
manifold::Manifold build_manifold_pipe(const std::array<double, 3>& p0,
                                       const std::array<double, 3>& p1,
                                       double r_out, double r_in = 0.0, int segs = 28) {
    double dx = p1[0] - p0[0], dy = p1[1] - p0[1], dz = p1[2] - p0[2];
    double len = std::sqrt(dx * dx + dy * dy + dz * dz);
    if (len < 1e-4 || r_out <= 1e-4) return manifold::Manifold();

    double ax = dx / len, ay = dy / len, az = dz / len;
    double rx = (std::abs(ay) < 0.9) ? 0.0 : 1.0;
    double ry = (std::abs(ay) < 0.9) ? 1.0 : 0.0;
    double rz = 0.0;
    double ux = ay * rz - az * ry;
    double uy = az * rx - ax * rz;
    double uz = ax * ry - ay * rx;
    double ul = std::sqrt(ux * ux + uy * uy + uz * uz);
    ux /= ul; uy /= ul; uz /= ul;
    double vx = ay * uz - az * uy;
    double vy = az * ux - ax * uz;
    double vz = ax * uy - ay * ux;

    manifold::Manifold cyl = manifold::Manifold::Cylinder(len, r_out, r_out, segs, false);
    if (r_in > 0.05 && r_in < r_out - 0.05) {
        manifold::Manifold hole = manifold::Manifold::Cylinder(len + 2.0, r_in, r_in, segs, false)
                                      .Translate({0.0, 0.0, -1.0});
        cyl = cyl - hole;
    }

    // Orthonormal basis [u, v, a] with det = +1, translating origin to p0
    manifold::mat3x4 xform{
        {ux, uy, uz},
        {vx, vy, vz},
        {ax, ay, az},
        {p0[0], p0[1], p0[2]}
    };
    return cyl.Transform(xform);
}

// Build a watertight solid tapered elliptical spar along Y (for boolean subtraction / wrap rings)
manifold::Manifold build_manifold_spar(double x0, double z0, double rx0, double rz0, double y0,
                                       double x1, double z1, double rx1, double rz1, double y1,
                                       int segs = 36) {
    if (y0 > y1) {
        std::swap(x0, x1); std::swap(z0, z1);
        std::swap(rx0, rx1); std::swap(rz0, rz1);
        std::swap(y0, y1);
    }
    double len = y1 - y0;
    if (len < 1e-4) return manifold::Manifold();
    // Det=+1 mapping: (lx, ly, lz in [0, len]) -> (cx + rx*lx, y1 - lz, cz + rz*ly)
    manifold::Manifold cyl = manifold::Manifold::Cylinder(len, 1.0, 1.0, segs, false);
    return cyl.Warp([=](manifold::vec3& v) {
        double t = std::clamp(1.0 - v.z / len, 0.0, 1.0);
        double cx = x0 * (1.0 - t) + x1 * t;
        double cz = z0 * (1.0 - t) + z1 * t;
        double rx = rx0 * (1.0 - t) + rx1 * t;
        double rz = rz0 * (1.0 - t) + rz1 * t;
        double wx = cx + rx * v.x;
        double wy = y1 - v.z;
        double wz = cz + rz * v.y;
        v.x = wx; v.y = wy; v.z = wz;
    });
}

Mesh3D build_closed_torus_3d(const std::vector<std::array<double, 3>>& loop_pts,
                             double wire_radius, int sections = 12) {
    Mesh3D m;
    size_t n = loop_pts.size();
    if (n < 3 || wire_radius <= 1e-6) return m;

    double nx = 0.0, ny = 0.0, nz = 0.0;
    for (size_t i = 0; i < n; ++i) {
        const auto& p0 = loop_pts[i];
        const auto& p1 = loop_pts[(i + 1) % n];
        nx += (p0[1] - p1[1]) * (p0[2] + p1[2]);
        ny += (p0[2] - p1[2]) * (p0[0] + p1[0]);
        nz += (p0[0] - p1[0]) * (p0[1] + p1[1]);
    }
    double nl = std::sqrt(nx * nx + ny * ny + nz * nz);
    if (nl < 1e-9) { nx = 1.0; ny = 0.0; nz = 0.0; }
    else { nx /= nl; ny /= nl; nz /= nl; }

    m.positions.reserve(n * static_cast<size_t>(sections) * 3);
    for (size_t i = 0; i < n; ++i) {
        const auto& pp = loop_pts[(i + n - 1) % n];
        const auto& pc = loop_pts[i];
        const auto& pn = loop_pts[(i + 1) % n];
        double t1x = pc[0] - pp[0], t1y = pc[1] - pp[1], t1z = pc[2] - pp[2];
        double t2x = pn[0] - pc[0], t2y = pn[1] - pc[1], t2z = pn[2] - pc[2];
        double l1 = std::sqrt(t1x * t1x + t1y * t1y + t1z * t1z);
        double l2 = std::sqrt(t2x * t2x + t2y * t2y + t2z * t2z);
        double tx = (l1 > 1e-9 ? t1x / l1 : 0.0) + (l2 > 1e-9 ? t2x / l2 : 0.0);
        double ty = (l1 > 1e-9 ? t1y / l1 : 0.0) + (l2 > 1e-9 ? t2y / l2 : 0.0);
        double tz = (l1 > 1e-9 ? t1z / l1 : 0.0) + (l2 > 1e-9 ? t2z / l2 : 0.0);
        double tl = std::sqrt(tx * tx + ty * ty + tz * tz);
        if (tl < 1e-9) { tx = 0.0; ty = 1.0; tz = 0.0; }
        else { tx /= tl; ty /= tl; tz /= tl; }

        double rx = ty * nz - tz * ny;
        double ry = tz * nx - tx * nz;
        double rz = tx * ny - ty * nx;
        double rl = std::sqrt(rx * rx + ry * ry + rz * rz);
        if (rl < 1e-9) { rx = 0.0; ry = 0.0; rz = 1.0; }
        else { rx /= rl; ry /= rl; rz /= rl; }

        double bx = ry * tz - rz * ty;
        double by = rz * tx - rx * tz;
        double bz = rx * ty - ry * tx;
        double bl = std::sqrt(bx * bx + by * by + bz * bz);
        if (bl > 1e-9) { bx /= bl; by /= bl; bz /= bl; }

        for (int j = 0; j < sections; ++j) {
            double ang = 2.0 * kPi * j / sections;
            double ca = std::cos(ang), sa = std::sin(ang);
            m.positions.push_back(static_cast<float>(pc[0] + wire_radius * (ca * rx + sa * bx)));
            m.positions.push_back(static_cast<float>(pc[1] + wire_radius * (ca * ry + sa * by)));
            m.positions.push_back(static_cast<float>(pc[2] + wire_radius * (ca * rz + sa * bz)));
        }
    }

    m.indices.reserve(n * static_cast<size_t>(sections) * 6);
    for (size_t i = 0; i < n; ++i) {
        size_t ni = (i + 1) % n;
        uint32_t r0 = static_cast<uint32_t>(i * static_cast<size_t>(sections));
        uint32_t r1 = static_cast<uint32_t>(ni * static_cast<size_t>(sections));
        for (int j = 0; j < sections; ++j) {
            uint32_t nj = static_cast<uint32_t>((j + 1) % sections);
            m.indices.push_back(r0 + static_cast<uint32_t>(j));
            m.indices.push_back(r1 + static_cast<uint32_t>(j));
            m.indices.push_back(r1 + nj);
            m.indices.push_back(r0 + static_cast<uint32_t>(j));
            m.indices.push_back(r1 + nj);
            m.indices.push_back(r0 + nj);
        }
    }
    return m;
}

Mesh3D build_circle_torus_3d(const std::array<double, 3>& center,
                             const std::array<double, 3>& normal_vec,
                             double r_major, double wire_radius, int n_loop = 32) {
    double nx = normal_vec[0], ny = normal_vec[1], nz = normal_vec[2];
    double nl = std::sqrt(nx * nx + ny * ny + nz * nz);
    if (nl < 1e-9) { nx = 1.0; ny = 0.0; nz = 0.0; }
    else { nx /= nl; ny /= nl; nz /= nl; }
    double rfx = 0.0, rfy = (std::abs(nz) < 0.9) ? 0.0 : 1.0, rfz = (std::abs(nz) < 0.9) ? 1.0 : 0.0;
    double ux = ny * rfz - nz * rfy, uy = nz * rfx - nx * rfz, uz = nx * rfy - ny * rfx;
    double ul = std::sqrt(ux * ux + uy * uy + uz * uz);
    ux /= ul; uy /= ul; uz /= ul;
    double vx = ny * uz - nz * uy, vy = nz * ux - nx * uz, vz = nx * uy - ny * ux;

    std::vector<std::array<double, 3>> loop;
    loop.reserve(static_cast<size_t>(n_loop));
    for (int i = 0; i < n_loop; ++i) {
        double a = 2.0 * kPi * i / n_loop;
        double ca = std::cos(a), sa = std::sin(a);
        loop.push_back({
            center[0] + r_major * (ca * ux + sa * vx),
            center[1] + r_major * (ca * uy + sa * vy),
            center[2] + r_major * (ca * uz + sa * vz)
        });
    }
    return build_closed_torus_3d(loop, wire_radius, 12);
}

Mesh3D build_two_circle_wrap_torus_3d(double x_const,
                                      double y1, double z1,
                                      double y2, double z2,
                                      double r_path, double wire_radius, int arc_pts = 16) {
    double dy = y2 - y1, dz = z2 - z1;
    if (std::hypot(dy, dz) < 1e-6) {
        return build_circle_torus_3d({x_const, y1, z1}, {1.0, 0.0, 0.0}, r_path, wire_radius);
    }
    double base_ang = std::atan2(dz, dy);
    std::vector<std::array<double, 3>> loop;
    loop.reserve(static_cast<size_t>(2 * (arc_pts + 1)));
    for (int i = 0; i <= arc_pts; ++i) {
        double a = base_ang - 0.5 * kPi + kPi * i / arc_pts;
        loop.push_back({x_const, y2 + r_path * std::cos(a), z2 + r_path * std::sin(a)});
    }
    for (int i = 0; i <= arc_pts; ++i) {
        double a = base_ang + 0.5 * kPi + kPi * i / arc_pts;
        loop.push_back({x_const, y1 + r_path * std::cos(a), z1 + r_path * std::sin(a)});
    }
    return build_closed_torus_3d(loop, wire_radius, 12);
}

std::pair<double, double> closest_point_on_ellipse(double cx, double cz, double a, double b,
                                                   double px, double pz) {
    a = std::max(a, 1e-6);
    b = std::max(b, 1e-6);
    double dx = px - cx;
    double dz = pz - cz;
    if (std::abs(a - b) < 1e-9) {
        double d = std::hypot(dx, dz);
        if (d > 1e-9) return {cx + a * dx / d, cz + a * dz / d};
        return {cx + a, cz};
    }
    double th = std::atan2(dz / b, dx / a);
    for (int it = 0; it < 16; ++it) {
        double st = std::sin(th), ct = std::cos(th);
        double g = (b * b - a * a) * st * ct + a * dx * st - b * dz * ct;
        double gp = (b * b - a * a) * (ct * ct - st * st) + a * dx * ct + b * dz * st;
        if (std::abs(gp) < 1e-12) break;
        double step = std::clamp(g / gp, -0.5, 0.5);
        th -= step;
        if (std::abs(step) < 1e-12) break;
    }
    return {cx + a * std::cos(th), cz + b * std::sin(th)};
}

}  // namespace

Mesh3D extrude_rib_3d(const RibResult& rib, double y_start, double y_end) {
    std::vector<Poly2D> holes;
    for (const auto& th : rib.final_truss_holes) holes.push_back(th);
    if (!rib.hole_m.empty())  holes.push_back(rib.hole_m);
    if (!rib.hole_r.empty())  holes.push_back(rib.hole_r);
    if (!rib.hole_f.empty())  holes.push_back(rib.hole_f);
    if (!rib.hole_f2.empty()) holes.push_back(rib.hole_f2);
    if (!rib.hole_b1.empty()) holes.push_back(rib.hole_b1);
    if (!rib.hole_b2.empty()) holes.push_back(rib.hole_b2);
    for (const auto& xb : rib.xb_r_active) holes.push_back(xb);
    for (const auto& dp : rib.diag_poly_pts_list) holes.push_back(dp);

    return extrude_poly_with_holes(rib.final_rib_mod, holes, rib.c_m, y_start, y_end);
}

std::vector<ScenePart3D> build_wing_3d_scene(const ProjectConfig& cfg,
                                             const std::vector<RibResult>& ribs) {
    std::vector<ScenePart3D> parts;
    if (ribs.empty() || ribs.size() != cfg.y_positions.size()) return parts;
    int total = static_cast<int>(ribs.size());
    const auto& e3 = cfg.export3d;
    bool center = is_center_wing(cfg.wing_type);

    // 1. Ribs, Carbon Ribs, TE Balsa, Spar Balsa, Rib Caps
    for (int i = 0; i < total; ++i) {
        double y_loc = cfg.y_positions[static_cast<size_t>(i)];
        double thick = get_rib_thickness_at_index(cfg, i);
        auto [ys, ye] = get_rib_extrude_range(y_loc, i, total, thick,
                                              cfg.rib_extrude_align, cfg.wing_type);
        const auto& rib = ribs[static_cast<size_t>(i)];
        bool is_root = center ? (std::abs(y_loc) < 1e-3) : (i == 0);
        bool is_tip = center ? (i == 0 || i == total - 1) : (i == total - 1);

        if (e3.ribs) {
            Mesh3D rm = extrude_rib_3d(rib, ys, ye);
            if (!rm.indices.empty()) parts.push_back(make_part("Rib_" + std::to_string(i), std::move(rm), e3.mat_ribs));
        }

        // Carbon ribs (RootSide / TipSide at actual sandwich mid-planes)
        if (e3.carbon_ribs && cfg.cr_thick > 0.0 && (is_root || is_tip)) {
            double ct = cfg.cr_thick;
            int total_ribs_n = static_cast<int>(cfg.y_positions.size());
            RibEngine cr_engine;
            if (is_root) {
                if (cfg.cr_root_out_act) {
                    auto [cs, ce] = RibEngine::get_sandwich_extrude_range(
                        y_loc, static_cast<int>(i), total_ribs_n, thick, ct,
                        cfg.rib_extrude_align, cfg.wing_type, false);
                    RibResult cr_res = cr_engine.generate_rib_at_y_range(
                        cfg, y_loc, static_cast<int>(i), cs, ce, true, false,
                        cfg.cr_root_out_te ? cfg.te_cut : 0.0);
                    Mesh3D cm = extrude_rib_3d(cr_res, cs, ce);
                    if (!cm.indices.empty()) parts.push_back(make_part("CarbonRib_Root_RootSide", std::move(cm), e3.mat_carbon_ribs));
                }
                if (cfg.cr_root_in_act) {
                    auto [cs, ce] = RibEngine::get_sandwich_extrude_range(
                        y_loc, static_cast<int>(i), total_ribs_n, thick, ct,
                        cfg.rib_extrude_align, cfg.wing_type, true);
                    RibResult cr_res = cr_engine.generate_rib_at_y_range(
                        cfg, y_loc, static_cast<int>(i), cs, ce, true, false, cfg.te_cut);
                    Mesh3D cm = extrude_rib_3d(cr_res, cs, ce);
                    if (!cm.indices.empty()) parts.push_back(make_part("CarbonRib_Root_TipSide", std::move(cm), e3.mat_carbon_ribs));
                }
            }
            if (is_tip) {
                if (cfg.cr_tip_in_act) {
                    auto [cs, ce] = RibEngine::get_sandwich_extrude_range(
                        y_loc, static_cast<int>(i), total_ribs_n, thick, ct,
                        cfg.rib_extrude_align, cfg.wing_type, false);
                    RibResult cr_res = cr_engine.generate_rib_at_y_range(
                        cfg, y_loc, static_cast<int>(i), cs, ce, true, false, cfg.te_cut);
                    Mesh3D cm = extrude_rib_3d(cr_res, cs, ce);
                    if (!cm.indices.empty()) parts.push_back(make_part("CarbonRib_Tip_RootSide_" + std::to_string(i), std::move(cm), e3.mat_carbon_ribs));
                }
                if (cfg.cr_tip_out_act) {
                    auto [cs, ce] = RibEngine::get_sandwich_extrude_range(
                        y_loc, static_cast<int>(i), total_ribs_n, thick, ct,
                        cfg.rib_extrude_align, cfg.wing_type, true);
                    RibResult cr_res = cr_engine.generate_rib_at_y_range(
                        cfg, y_loc, static_cast<int>(i), cs, ce, true, false,
                        cfg.cr_tip_out_te ? cfg.te_cut : 0.0);
                    Mesh3D cm = extrude_rib_3d(cr_res, cs, ce);
                    if (!cm.indices.empty()) parts.push_back(make_part("CarbonRib_Tip_TipSide_" + std::to_string(i), std::move(cm), e3.mat_carbon_ribs));
                }
            }
        }

        // TE Balsa (RootSide / TipSide separate sandwich shapes)
        if (e3.te_balsa && cfg.te_balsa_thick > 0.0) {
            if (rib.te_balsa_rootside_pts.size() >= 3) {
                Mesh3D bm_rs = extrude_poly_with_holes(rib.te_balsa_rootside_pts, {}, rib.c_m, rib.te_balsa_rs_ys, rib.te_balsa_rs_ye);
                if (!bm_rs.indices.empty()) parts.push_back(make_part("TE_Balsa_" + std::to_string(i) + "_RootSide", std::move(bm_rs), e3.mat_te_balsa));
            }
            if (rib.te_balsa_tipside_pts.size() >= 3) {
                Mesh3D bm_ts = extrude_poly_with_holes(rib.te_balsa_tipside_pts, {}, rib.c_m, rib.te_balsa_ts_ys, rib.te_balsa_ts_ye);
                if (!bm_ts.indices.empty()) parts.push_back(make_part("TE_Balsa_" + std::to_string(i) + "_TipSide", std::move(bm_ts), e3.mat_te_balsa));
            }
        }

        // Spar Balsa rings (non-end ribs)
        if (e3.spar_balsa && !is_root && !is_tip && cfg.spar_balsa_thick > 0.0) {
            double sbt = cfg.spar_balsa_thick;
            if (cfg.main_spar_balsa_act && cfg.main_spar_balsa_od > rib.spar_hole_dia && !rib.hole_m.empty()) {
                Poly2D ring = make_circle(rib.c_m, cfg.main_spar_balsa_od * 0.5, 48);
                Mesh3D sb1 = extrude_poly_with_holes(ring, {rib.hole_m}, rib.c_m, ys - sbt, ys);
                Mesh3D sb2 = extrude_poly_with_holes(ring, {rib.hole_m}, rib.c_m, ye, ye + sbt);
                if (!sb1.indices.empty()) parts.push_back(make_part("MainSparBalsa_" + std::to_string(i) + "_L", std::move(sb1), e3.mat_spar_balsa));
                if (!sb2.indices.empty()) parts.push_back(make_part("MainSparBalsa_" + std::to_string(i) + "_R", std::move(sb2), e3.mat_spar_balsa));
            }
            if (cfg.rear_spar_balsa_act && cfg.rear_spar_balsa_od > cfg.rear_spar_dia && !rib.hole_r.empty()) {
                Poly2D ring = make_circle(rib.c_r, cfg.rear_spar_balsa_od * 0.5, 36);
                Mesh3D sb1 = extrude_poly_with_holes(ring, {rib.hole_r}, rib.c_m, ys - sbt, ys);
                Mesh3D sb2 = extrude_poly_with_holes(ring, {rib.hole_r}, rib.c_m, ye, ye + sbt);
                if (!sb1.indices.empty()) parts.push_back(make_part("RearSparBalsa_" + std::to_string(i) + "_L", std::move(sb1), e3.mat_spar_balsa));
                if (!sb2.indices.empty()) parts.push_back(make_part("RearSparBalsa_" + std::to_string(i) + "_R", std::move(sb2), e3.mat_spar_balsa));
            }
        }

        // Rib Caps (rc1 / rc2)
        if (e3.rib_caps) {
            double ym = 0.5 * (ys + ye);
            for (size_t k = 0; k < rib.rc1_cap_polys.size(); ++k) {
                double w = std::max(cfg.rc1_width, 1.0);
                Mesh3D cm = extrude_poly_with_holes(rib.rc1_cap_polys[k], {}, rib.c_m, ym - w * 0.5, ym + w * 0.5);
                if (!cm.indices.empty()) parts.push_back(make_part("RibCap1_" + std::to_string(i) + "_" + std::to_string(k), std::move(cm), e3.mat_rib_caps));
            }
            for (size_t k = 0; k < rib.rc2_cap_polys.size(); ++k) {
                double w = std::max(cfg.rc2_width, 1.0);
                Mesh3D cm = extrude_poly_with_holes(rib.rc2_cap_polys[k], {}, rib.c_m, ym - w * 0.5, ym + w * 0.5);
                if (!cm.indices.empty()) parts.push_back(make_part("RibCap2_" + std::to_string(i) + "_" + std::to_string(k), std::move(cm), e3.mat_rib_caps));
            }
        }
    }

    double y_min = cfg.y_positions.front();
    double y_max = cfg.y_positions.back();
    const RibResult& r0 = ribs.front();
    const RibResult& r1 = ribs.back();

    // 2. Main Spar (always straight along wing axis; joint_dihedral_deg tilts JointSleeves only)
    auto [d0, dv0] = get_main_spar_dia_at_y(cfg, y_min);
    auto [d1, dv1] = get_main_spar_dia_at_y(cfg, y_max);
    if (e3.main_spar && d0 > 0.0 && d1 > 0.0) {
        double rh0 = d0 * 0.5, rv0 = (dv0 > 0 ? dv0 * 0.5 : rh0);
        double rh1 = d1 * 0.5, rv1 = (dv1 > 0 ? dv1 * 0.5 : rh1);
        double y_spar_start = center ? y_min : (y_min - cfg.joint_length);
        Mesh3D ms = build_spar_cylinder(0.0, 0.0, rh0, rv0, y_spar_start,
                                        0.0, 0.0, rh1, rv1, y_max, 48);
        if (!ms.indices.empty()) parts.push_back(make_part("MainSpar", std::move(ms), e3.mat_main_spar));
    }

    // 3. Rear Spar & Front Alignment Spar
    if (e3.rear_spar && cfg.rear_spar_dia > 0.0 && !r0.hole_r.empty() && !r1.hole_r.empty()) {
        double rr = cfg.rear_spar_dia * 0.5;
        Mesh3D rs = build_spar_cylinder(r0.c_r.x - r0.c_m.x, r0.c_r.y - r0.c_m.y, rr, rr, y_min,
                                        r1.c_r.x - r1.c_m.x, r1.c_r.y - r1.c_m.y, rr, rr, y_max, 36);
        if (!rs.indices.empty()) parts.push_back(make_part("RearSpar", std::move(rs), e3.mat_rear_spar));
    }
    if (e3.front_spar && cfg.front_spar_dia > 0.0 && !r0.hole_f.empty() && !r1.hole_f.empty()) {
        double fr = cfg.front_spar_dia * 0.5;
        Mesh3D fs = build_spar_cylinder(r0.c_f.x - r0.c_m.x, r0.c_f.y - r0.c_m.y, fr, fr, y_min,
                                        r1.c_f.x - r1.c_m.x, r1.c_f.y - r1.c_m.y, fr, fr, y_max, 32);
        if (!fs.indices.empty()) parts.push_back(make_part("FrontSpar", std::move(fs), e3.mat_front_spar));
    }

    // 4. Joint Sleeves (js1, js2)
    //    - Foam+Cap: Outer cloth (thickness t2, radius r_out..r_mid), End plates (thickness t1 at both ends,
    //      trimmed by cloth thickness t2 to outer radius r_mid = r_out - t2), Yellow urethane foam core
    //      filling the space between end plates and between spar & outer cloth (r_mid).
    //    - Carbon Cylinder: Single hollow carbon tube (r_out..spar).
    //    - Aligned to root-side spar axis by -joint_dihedral_deg around X when in Y < 0.
    if (e3.joint_sleeves) {
        auto build_annular_pipe = [&](double r_in_x0, double r_in_z0, double z_in_off0, double r_out0, double y0,
                                      double r_in_x1, double r_in_z1, double z_in_off1, double r_out1, double y1,
                                      bool tilt_root, int segs) -> Mesh3D {
            Mesh3D m;
            if (std::abs(y1 - y0) < 1e-4 || r_out0 <= 1e-3 || r_out1 <= 1e-3) return m;
            if (y0 > y1) {
                std::swap(y0, y1);
                std::swap(r_in_x0, r_in_x1);
                std::swap(r_in_z0, r_in_z1);
                std::swap(z_in_off0, z_in_off1);
                std::swap(r_out0, r_out1);
            }
            // Clamp inner hole safely inside outer circle to keep mesh non-self-intersecting
            auto clamp_inner = [](double& rx, double& rz, double& zoff, double rout) {
                double max_r = std::max(0.2, rout - 0.15);
                rx = std::clamp(rx, 0.1, max_r);
                rz = std::clamp(rz, 0.1, max_r);
                double max_off = std::max(0.0, max_r - rz);
                zoff = std::clamp(zoff, -max_off, max_off);
            };
            clamp_inner(r_in_x0, r_in_z0, z_in_off0, r_out0);
            clamp_inner(r_in_x1, r_in_z1, z_in_off1, r_out1);

            double th = (tilt_root && std::abs(cfg.joint_dihedral_deg) > 1e-4)
                            ? (-cfg.joint_dihedral_deg * (kPi / 180.0))
                            : 0.0;
            double ct = std::cos(th), st = std::sin(th);

            auto push_v = [&](double x, double y, double z) -> uint32_t {
                if (th != 0.0) {
                    double yr = y * ct - z * st;
                    double zr = y * st + z * ct;
                    y = yr; z = zr;
                }
                uint32_t id = static_cast<uint32_t>(m.positions.size() / 3);
                m.positions.push_back(static_cast<float>(x));
                m.positions.push_back(static_cast<float>(y));
                m.positions.push_back(static_cast<float>(z));
                return id;
            };

            // 4 rings: outer0 (0..s-1), outer1 (s..2s-1), inner0 (2s..3s-1), inner1 (3s..4s-1)
            m.positions.reserve(static_cast<size_t>(segs) * 4 * 3);
            for (int i = 0; i < segs; ++i) {
                double a = 2.0 * kPi * i / segs;
                push_v(r_out0 * std::cos(a), y0, r_out0 * std::sin(a));
            }
            for (int i = 0; i < segs; ++i) {
                double a = 2.0 * kPi * i / segs;
                push_v(r_out1 * std::cos(a), y1, r_out1 * std::sin(a));
            }
            for (int i = 0; i < segs; ++i) {
                double a = 2.0 * kPi * i / segs;
                push_v(r_in_x0 * std::cos(a), y0, z_in_off0 + r_in_z0 * std::sin(a));
            }
            for (int i = 0; i < segs; ++i) {
                double a = 2.0 * kPi * i / segs;
                push_v(r_in_x1 * std::cos(a), y1, z_in_off1 + r_in_z1 * std::sin(a));
            }

            uint32_t S = static_cast<uint32_t>(segs);
            for (int i = 0; i < segs; ++i) {
                uint32_t a = static_cast<uint32_t>(i);
                uint32_t b = static_cast<uint32_t>((i + 1) % segs);
                uint32_t o0a = a,         o0b = b;
                uint32_t o1a = S + a,     o1b = S + b;
                uint32_t i0a = 2 * S + a, i0b = 2 * S + b;
                uint32_t i1a = 3 * S + a, i1b = 3 * S + b;
                // Outer wall
                m.indices.insert(m.indices.end(), {o0a, o0b, o1b, o0a, o1b, o1a});
                // Inner wall (inward normal)
                m.indices.insert(m.indices.end(), {i0a, i1b, i0b, i0a, i1a, i1b});
                // End cap y0 (annulus)
                m.indices.insert(m.indices.end(), {o0a, i0b, o0b, o0a, i0a, i0b});
                // End cap y1 (annulus)
                m.indices.insert(m.indices.end(), {o1a, o1b, i1b, o1a, i1b, i1a});
            }
            return m;
        };

        auto emit_joint_sleeve = [&](int j, const JointSleeveSpec& js, double ys, double ye,
                                     bool tilt_root, const std::string& sfx) {
            double L = ye - ys;
            if (L < 1e-3 || js.out_dia <= 0.0) return;
            double r_out = js.out_dia * 0.5;
            double tan_th = (tilt_root && std::abs(cfg.joint_dihedral_deg) > 1e-4)
                                ? std::tan(cfg.joint_dihedral_deg * (kPi / 180.0))
                                : 0.0;
            auto spar_r_at = [&](double yv) -> std::pair<double, double> {
                auto [dh, dv] = get_main_spar_dia_at_y(cfg, yv);
                double rh = std::max(0.5, dh * 0.5);
                double rv = (dv > 0.0) ? std::max(0.5, dv * 0.5) : rh;
                return {rh, rv};
            };
            std::string base = "JointSleeve_" + std::to_string(j + 1);
            if (js.type == "Carbon Cylinder") {
                auto [rh0, rv0] = spar_r_at(ys);
                auto [rh1, rv1] = spar_r_at(ye);
                Mesh3D sk = build_annular_pipe(rh0, rv0, ys * tan_th, r_out, ys,
                                               rh1, rv1, ye * tan_th, r_out, ye, tilt_root, 40);
                if (!sk.indices.empty()) parts.push_back(make_part(base + "_Skin" + sfx, std::move(sk), e3.mat_js_skin));
                return;
            }

            // Foam+Cap:
            // 1) Outer cloth (thickness t2): r_mid .. r_out along full length [ys, ye]
            double t2 = std::clamp(js.t2, 0.0, r_out * 0.5);
            double r_mid = std::max(1.0, r_out - t2);
            if (t2 > 0.01) {
                Mesh3D sk = build_annular_pipe(r_mid, r_mid, 0.0, r_out, ys,
                                               r_mid, r_mid, 0.0, r_out, ye, tilt_root, 40);
                if (!sk.indices.empty()) parts.push_back(make_part(base + "_Skin" + sfx, std::move(sk), e3.mat_js_skin));
            }
            // 2) End plates (thickness t1 at both ends, outer radius trimmed by cloth thickness t2 to r_mid)
            double t1 = std::clamp(js.t1, 0.0, L * 0.5);
            if (t1 > 0.01) {
                auto [rh_s0, rv_s0] = spar_r_at(ys);
                auto [rh_s1, rv_s1] = spar_r_at(ys + t1);
                Mesh3D cap_s = build_annular_pipe(rh_s0, rv_s0, ys * tan_th, r_mid, ys,
                                                  rh_s1, rv_s1, (ys + t1) * tan_th, r_mid, ys + t1, tilt_root, 40);
                if (!cap_s.indices.empty()) parts.push_back(make_part(base + "_CapS" + sfx, std::move(cap_s), e3.mat_js_cap));

                auto [rh_e0, rv_e0] = spar_r_at(ye - t1);
                auto [rh_e1, rv_e1] = spar_r_at(ye);
                Mesh3D cap_e = build_annular_pipe(rh_e0, rv_e0, (ye - t1) * tan_th, r_mid, ye - t1,
                                                  rh_e1, rv_e1, ye * tan_th, r_mid, ye, tilt_root, 40);
                if (!cap_e.indices.empty()) parts.push_back(make_part(base + "_CapE" + sfx, std::move(cap_e), e3.mat_js_cap));
            }
            // 3) Urethane foam core (yellow) filling the space between end plates and between spar & outer cloth
            double fy0 = ys + t1;
            double fy1 = ye - t1;
            if (fy1 - fy0 > 0.05) {
                auto [rh_f0, rv_f0] = spar_r_at(fy0);
                auto [rh_f1, rv_f1] = spar_r_at(fy1);
                Mesh3D fm = build_annular_pipe(rh_f0, rv_f0, fy0 * tan_th, r_mid, fy0,
                                               rh_f1, rv_f1, fy1 * tan_th, r_mid, fy1, tilt_root, 40);
                if (!fm.indices.empty()) parts.push_back(make_part(base + "_Foam" + sfx, std::move(fm), e3.mat_js_foam));
            }
        };

        for (int j = 0; j < 2; ++j) {
            const auto& js = cfg.joint_sleeves[j];
            if (!js.active || std::abs(js.end - js.start) < 1e-3 || js.out_dia <= 0.0) continue;
            double ys = std::min(js.start, js.end);
            double ye = std::max(js.start, js.end);
            bool tilt_root = (!center && ys < -1e-3);
            emit_joint_sleeve(j, js, ys, ye, tilt_root, "");
            if (center && ys >= 0.0 && ye > 0.0) {
                emit_joint_sleeve(j, js, -ye, -ys, false, "_L");
            }
        }
    }

    // Helper: rear spar center (X, Z) relative to main spar at span position y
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
        double t = (std::abs(y_max - y_min) > 1e-6) ? std::clamp((y - y_min) / (y_max - y_min), 0.0, 1.0) : 0.0;
        double x0 = r0.c_r.x - r0.c_m.x, z0 = r0.c_r.y - r0.c_m.y;
        double x1 = r1.c_r.x - r1.c_m.x, z1 = r1.c_r.y - r1.c_m.y;
        return {x0 * (1.0 - t) + x1 * t, z0 * (1.0 - t) + z1 * t};
    };

    // 5. Connectors (exact Python spec: V(root-up/root-down) & Y-Shape, hollow pipe + Manifold boolean diff)
    auto eff_conns = get_effective_connectors(cfg);
    if (e3.connectors && cfg.rear_spar_dia > 0.0 && !eff_conns.empty()) {
        double r_conn = cfg.rear_spar_dia * 0.5;
        double r_in = (cfg.rear_spar_inner_dia >= 0.0)
                          ? (cfg.rear_spar_inner_dia * 0.5)
                          : std::max(0.0, r_conn - 1.0);

        // Solid main & rear spars for boolean difference
        double y_spar_start = center ? y_min : (y_min - cfg.joint_length);
        manifold::Manifold solid_sub;
        if (d0 > 0.0 && d1 > 0.0) {
            solid_sub = build_manifold_spar(0.0, 0.0, d0 * 0.5, (dv0 > 0 ? dv0 * 0.5 : d0 * 0.5), y_spar_start,
                                            0.0, 0.0, d1 * 0.5, (dv1 > 0 ? dv1 * 0.5 : d1 * 0.5), y_max, 40);
        }
        if (!r0.hole_r.empty() && !r1.hole_r.empty()) {
            auto solid_rear = build_manifold_spar(r0.c_r.x - r0.c_m.x, r0.c_r.y - r0.c_m.y, r_conn, r_conn, y_min,
                                                  r1.c_r.x - r1.c_m.x, r1.c_r.y - r1.c_m.y, r_conn, r_conn, y_max, 32);
            solid_sub = solid_sub.IsEmpty() ? solid_rear : (solid_sub + solid_rear);
        }

        for (size_t ci = 0; ci < eff_conns.size(); ++ci) {
            const auto& cn = eff_conns[ci];
            std::string ct_low = cn.type;
            std::transform(ct_low.begin(), ct_low.end(), ct_low.begin(),
                           [](unsigned char ch) { return static_cast<char>(std::tolower(ch)); });
            bool is_v = (!ct_low.empty() && ct_low[0] == 'v');

            manifold::Manifold m_lower, m_upper;
            if (is_v) {
                bool inner_goes_up = !(ct_low.find("root-down") != std::string::npos ||
                                       ct_low.find("in-down") != std::string::npos ||
                                       ct_low.find("out-up") != std::string::npos);
                double y_inner = cn.is_neg_side ? (cn.y + r_conn) : (cn.y - r_conn);
                double y_outer = cn.is_neg_side ? (cn.y - r_conn) : (cn.y + r_conn);
                double y_up = inner_goes_up ? y_inner : y_outer;
                double y_down = inner_goes_up ? y_outer : y_inner;

                auto [dh_u, dv_u] = get_main_spar_dia_at_y(cfg, y_up);
                double h_u = (dv_u > 0.0) ? dv_u : dh_u;
                auto [rx_u, rz_u] = rear_xz_at(y_up);
                std::array<double, 3> p_r_up = {rx_u, y_up, rz_u};
                std::array<double, 3> p_e_up = {0.0, y_up, h_u * 0.5 - r_conn};

                auto [dh_d, dv_d] = get_main_spar_dia_at_y(cfg, y_down);
                double h_d = (dv_d > 0.0) ? dv_d : dh_d;
                auto [rx_d, rz_d] = rear_xz_at(y_down);
                std::array<double, 3> p_r_dn = {rx_d, y_down, rz_d};
                std::array<double, 3> p_e_dn = {0.0, y_down, -h_d * 0.5 + r_conn};

                m_lower = build_manifold_pipe(p_r_dn, p_e_dn, r_conn, r_in, 24);
                m_upper = build_manifold_pipe(p_r_up, p_e_up, r_conn, r_in, 24);
            } else {
                // Y-Shape
                auto [dh_c, dv_c] = get_main_spar_dia_at_y(cfg, cn.y);
                double h_c = (dv_c > 0.0) ? dv_c : dh_c;
                auto [rx_c, rz_c] = rear_xz_at(cn.y);
                std::array<double, 3> p_r = {rx_c, cn.y, rz_c};
                std::array<double, 3> p_e_dn = {0.0, cn.y, -h_c * 0.5 + r_conn};
                std::array<double, 3> p_e_up = {0.0, cn.y, h_c * 0.5 - r_conn};
                std::array<double, 3> p_mid = {0.5 * (p_r[0] + p_e_dn[0]), cn.y, 0.5 * (p_r[2] + p_e_dn[2])};

                m_lower = build_manifold_pipe(p_r, p_e_dn, r_conn, r_in, 24);
                m_upper = build_manifold_pipe(p_mid, p_e_up, r_conn, r_in, 24);
            }

            if (!solid_sub.IsEmpty()) {
                if (!m_lower.IsEmpty()) m_lower = m_lower - solid_sub;
                if (!m_upper.IsEmpty()) m_upper = m_upper - solid_sub;
            }
            Mesh3D ml = manifold_to_mesh3d(m_lower);
            Mesh3D mu = manifold_to_mesh3d(m_upper);
            if (!ml.indices.empty()) parts.push_back(make_part("Connector_" + std::to_string(ci) + "_lower", std::move(ml), e3.mat_connectors));
            if (!mu.indices.empty()) parts.push_back(make_part("Connector_" + std::to_string(ci) + "_upper", std::move(mu), e3.mat_connectors));
        }
    }

    // 6. X-Brace Diagonal Wires & Wrap Rings
    // Cross-section rule: rear spar side = rear spar top surface; main spar side = closest point on main spar outer surface
    if (e3.xbrace_wires && cfg.xbrace_wire_dia > 0.0) {
        double r_conn = std::max(cfg.rear_spar_dia * 0.5, 0.0);
        double wr = std::max(cfg.xbrace_wire_dia * 0.5, 0.25);
        int wi = 0;

        auto find_nearest_conn = [&](double y_target) -> const EffectiveConnector* {
            const EffectiveConnector* best = nullptr;
            double best_d = 3.0 * r_conn + wr + 5.0;
            for (const auto& cn : eff_conns) {
                double d = std::abs(cn.y - y_target);
                if (d <= best_d) { best_d = d; best = &cn; }
            }
            return best;
        };

        for (const auto& z : get_effective_xb_zones(cfg)) {
            double y_m_s = z.start - z.offset;
            double y_m_e = z.end + z.offset;
            auto [md_s, mdv_s] = get_main_spar_dia_at_y(cfg, y_m_s);
            auto [md_e, mdv_e] = get_main_spar_dia_at_y(cfg, y_m_e);
            double dv_s = (mdv_s > 0.0) ? mdv_s : md_s;
            double dv_e = (mdv_e > 0.0) ? mdv_e : md_e;

            // Main spar wrap rings (elliptical torus tightly wrapping local main spar)
            for (auto [yv, dhw, dvw] : std::array<std::tuple<double, double, double>, 2>{
                     {{y_m_s, md_s, dv_s}, {y_m_e, md_e, dv_e}}}) {
                if (dhw > 0.0 && dvw > 0.0) {
                    std::vector<std::array<double, 3>> loop_m;
                    constexpr int kN = 48;
                    loop_m.reserve(kN);
                    double aw = dhw * 0.5 + wr;
                    double bw = dvw * 0.5 + wr;
                    for (int ii = 0; ii < kN; ++ii) {
                        double a = 2.0 * kPi * ii / kN;
                        loop_m.push_back({aw * std::cos(a), yv, bw * std::sin(a)});
                    }
                    Mesh3D wm = build_closed_torus_3d(loop_m, wr, 12);
                    if (!wm.indices.empty()) parts.push_back(make_part("XBraceWire_WrapM_" + std::to_string(wi++), std::move(wm), e3.mat_xbrace_wires));
                }
            }

            // Rear/connector wrap rings & attach points (exact V-connector two-pipe wrap or Y-connector pipe wrap)
            std::array<std::array<double, 3>, 2> rear_attach;
            double y_ends[2] = {z.start, z.end};
            for (int k = 0; k < 2; ++k) {
                double y_end = y_ends[k];
                const EffectiveConnector* nearest = find_nearest_conn(y_end);
                if (nearest) {
                    double cy = nearest->y;
                    auto [rcx, rcz] = rear_xz_at(cy);
                    double x_wrap = rcx - r_conn - wr * 2.5;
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
                        auto [rx_u, rz_u] = rear_xz_at(y_up);
                        auto [rx_d, rz_d] = rear_xz_at(y_dn);
                        double t_u = (std::abs(rx_u) > 1e-6) ? ((x_wrap - rx_u) / (-rx_u)) : 0.0;
                        double t_d = (std::abs(rx_d) > 1e-6) ? ((x_wrap - rx_d) / (-rx_d)) : 0.0;
                        double z_u = rz_u + t_u * ((dv_u * 0.5 - r_conn) - rz_u);
                        double z_d = rz_d + t_d * ((-dv_d * 0.5 + r_conn) - rz_d);

                        Mesh3D wc = build_two_circle_wrap_torus_3d(x_wrap, y_up, z_u, y_dn, z_d, r_conn + wr, wr);
                        if (!wc.indices.empty()) parts.push_back(make_part("XBraceWire_WrapC_" + std::to_string(wi++), std::move(wc), e3.mat_xbrace_wires));
                        rear_attach[k] = {x_wrap, y_end, std::max(z_u, z_d) + r_conn + wr};
                    } else {
                        auto [dh_c, dv_c_raw] = get_main_spar_dia_at_y(cfg, cy);
                        double dv_c = (dv_c_raw > 0.0) ? dv_c_raw : dh_c;
                        double px = rcx, pz = rcz - (-dv_c * 0.5 + r_conn);
                        double pl = std::hypot(px, pz);
                        double ux = (pl > 1e-6) ? (px / pl) : 1.0;
                        double uz = (pl > 1e-6) ? (pz / pl) : 0.0;
                        double cw_x = rcx - ux * (r_conn + wr * 2.5);
                        double cw_z = rcz - uz * (r_conn + wr * 2.5);
                        Mesh3D wc = build_circle_torus_3d({cw_x, cy, cw_z}, {ux, 0.0, uz}, r_conn + wr, wr);
                        if (!wc.indices.empty()) parts.push_back(make_part("XBraceWire_WrapC_" + std::to_string(wi++), std::move(wc), e3.mat_xbrace_wires));
                        rear_attach[k] = {cw_x, y_end, cw_z + r_conn + wr};
                    }
                } else {
                    auto [rx, rz] = rear_xz_at(y_end);
                    double norm_v = std::hypot(rx, rz);
                    double ux = (norm_v > 1e-6) ? (rx / norm_v) : 1.0;
                    double uz = (norm_v > 1e-6) ? (rz / norm_v) : 0.0;
                    double cw_x = rx - ux * (r_conn + wr * 2.5);
                    double cw_z = rz - uz * (r_conn + wr * 2.5);
                    Mesh3D wc = build_circle_torus_3d({cw_x, y_end, cw_z}, {ux, 0.0, uz}, r_conn + wr, wr);
                    if (!wc.indices.empty()) parts.push_back(make_part("XBraceWire_WrapC_" + std::to_string(wi++), std::move(wc), e3.mat_xbrace_wires));
                    rear_attach[k] = {cw_x, y_end, cw_z + r_conn + wr};
                }
            }

            const auto& p_c1 = rear_attach[1];
            const auto& p_c2 = rear_attach[0];
            auto [mx1, mz1] = closest_point_on_ellipse(0.0, 0.0, md_s * 0.5 + wr, dv_s * 0.5 + wr, p_c1[0], p_c1[2]);
            auto [mx2, mz2] = closest_point_on_ellipse(0.0, 0.0, md_e * 0.5 + wr, dv_e * 0.5 + wr, p_c2[0], p_c2[2]);

            Mesh3D w1 = build_tube_3d({mx1, y_m_s, mz1}, p_c1, wr, 12);
            Mesh3D w2 = build_tube_3d(p_c2, {mx2, y_m_e, mz2}, wr, 12);
            if (!w1.indices.empty()) parts.push_back(make_part("XBraceWire_" + std::to_string(wi++), std::move(w1), e3.mat_xbrace_wires));
            if (!w2.indices.empty()) parts.push_back(make_part("XBraceWire_" + std::to_string(wi++), std::move(w2), e3.mat_xbrace_wires));
        }
    }

    // 7. Diagonal Spars
    if (e3.diag_spars && cfg.rear_spar_dia > 0.0) {
        int di = 0;
        for (const auto& d : get_effective_diag_spars(cfg)) {
            auto [rx, rz] = rear_xz_at(d.y_rear);
            Mesh3D dm = build_tube_3d({0.0, d.y_main, 0.0}, {rx, d.y_rear, rz}, cfg.rear_spar_dia * 0.5, 20);
            if (!dm.indices.empty()) parts.push_back(make_part("DiagSpar_" + std::to_string(di++), std::move(dm), e3.mat_diag_spars));
        }
    }

    // 8. Plank (multi-station loft across all ribs with exact concave end caps)
    if (e3.plank && ribs.size() >= 2) {
        Mesh3D pm;
        for (size_t i = 0; i + 1 < ribs.size(); ++i) {
            if (ribs[i].plank_poly_rot.size() < 3 || ribs[i + 1].plank_poly_rot.size() < 3) continue;
            bool cap_s = (i == 0);
            bool cap_e = (i + 2 == ribs.size());
            Mesh3D seg = loft_closed_polys(ribs[i].plank_poly_rot, ribs[i].c_m, cfg.y_positions[i],
                                           ribs[i + 1].plank_poly_rot, ribs[i + 1].c_m, cfg.y_positions[i + 1],
                                           180, cap_s, cap_e);
            append_mesh3d(pm, seg);
        }
        if (!pm.indices.empty()) parts.push_back(make_part("Plank", std::move(pm), e3.mat_plank));
    }

    // 9. Trailing Edge Part & TE Caps
    if (e3.te && ribs.size() >= 2) {
        Mesh3D tm;
        for (size_t i = 0; i + 1 < ribs.size(); ++i) {
            if (ribs[i].te_part_coords.size() < 3 || ribs[i + 1].te_part_coords.size() < 3) continue;
            Mesh3D seg = loft_closed_polys(ribs[i].te_part_coords, ribs[i].c_m, cfg.y_positions[i],
                                           ribs[i + 1].te_part_coords, ribs[i + 1].c_m, cfg.y_positions[i + 1],
                                           80, i == 0, i + 2 == ribs.size());
            append_mesh3d(tm, seg);
        }
        if (!tm.indices.empty()) parts.push_back(make_part("TE_Part", std::move(tm), e3.mat_te));
    }
    if (e3.te_caps) {
        size_t n_tc = std::min(r0.te_cap_polys.size(), r1.te_cap_polys.size());
        for (size_t k = 0; k < n_tc; ++k) {
            Mesh3D tcm = loft_closed_polys(r0.te_cap_polys[k], r0.c_m, y_min,
                                           r1.te_cap_polys[k], r1.c_m, y_max, 24, true, true);
            if (!tcm.indices.empty()) parts.push_back(make_part("TE_Cap_" + std::to_string(k), std::move(tcm), e3.mat_te_caps));
        }
    }

    // 10. Full-span Stringers & Stringer Caps
    if (e3.stringers) {
        size_t n_str = std::min(r0.stringer_polys.size(), r1.stringer_polys.size());
        for (size_t s = 0; s < n_str; ++s) {
            Mesh3D sm = loft_closed_polys(r0.stringer_polys[s], r0.c_m, y_min,
                                          r1.stringer_polys[s], r1.c_m, y_max, 16, true, true);
            if (!sm.indices.empty()) parts.push_back(make_part("Stringer_" + std::to_string(s), std::move(sm), e3.mat_stringers));
        }
        size_t n_sc = std::min(r0.stringer_cap_polys.size(), r1.stringer_cap_polys.size());
        for (size_t s = 0; s < n_sc; ++s) {
            Mesh3D scm = loft_closed_polys(r0.stringer_cap_polys[s], r0.c_m, y_min,
                                           r1.stringer_cap_polys[s], r1.c_m, y_max, 16, true, true);
            if (!scm.indices.empty()) parts.push_back(make_part("StringerCap_" + std::to_string(s), std::move(scm), e3.mat_rib_caps));
        }
    }

    // 11. Outer Film / Skin (multi-station loft across all ribs)
    if (e3.film && ribs.size() >= 2) {
        Mesh3D fm;
        for (size_t i = 0; i + 1 < ribs.size(); ++i) {
            if (ribs[i].final_rib_orig.size() < 3 || ribs[i + 1].final_rib_orig.size() < 3) continue;
            Mesh3D seg = loft_closed_polys(ribs[i].final_rib_orig, ribs[i].c_m, cfg.y_positions[i],
                                           ribs[i + 1].final_rib_orig, ribs[i + 1].c_m, cfg.y_positions[i + 1],
                                           160, false, false);
            append_mesh3d(fm, seg);
        }
        if (!fm.indices.empty()) parts.push_back(make_part("Skin_Film", std::move(fm), e3.mat_film));
    }

    return parts;
}

bool export_mesh_stl(const std::string& filepath, const Mesh3D& mesh) {
    std::ofstream ofs(filepath, std::ios::binary);
    if (!ofs) return false;

    char header[80] = {};
    std::snprintf(header, sizeof(header), "WingGenerator C++20 Binary STL");
    ofs.write(header, 80);

    uint32_t n_tris = static_cast<uint32_t>(mesh.indices.size() / 3);
    ofs.write(reinterpret_cast<const char*>(&n_tris), 4);

    for (uint32_t t = 0; t < n_tris; ++t) {
        uint32_t i0 = mesh.indices[t * 3 + 0];
        uint32_t i1 = mesh.indices[t * 3 + 1];
        uint32_t i2 = mesh.indices[t * 3 + 2];
        const float* p0 = &mesh.positions[i0 * 3];
        const float* p1 = &mesh.positions[i1 * 3];
        const float* p2 = &mesh.positions[i2 * 3];

        float ux = p1[0] - p0[0], uy = p1[1] - p0[1], uz = p1[2] - p0[2];
        float vx = p2[0] - p0[0], vy = p2[1] - p0[1], vz = p2[2] - p0[2];
        float nx = uy * vz - uz * vy;
        float ny = uz * vx - ux * vz;
        float nz = ux * vy - uy * vx;
        float nl = std::sqrt(nx * nx + ny * ny + nz * nz);
        if (nl > 1e-12f) { nx /= nl; ny /= nl; nz /= nl; }
        float n[3] = {nx, ny, nz};
        uint16_t attr = 0;
        ofs.write(reinterpret_cast<const char*>(n), 12);
        ofs.write(reinterpret_cast<const char*>(p0), 12);
        ofs.write(reinterpret_cast<const char*>(p1), 12);
        ofs.write(reinterpret_cast<const char*>(p2), 12);
        ofs.write(reinterpret_cast<const char*>(&attr), 2);
    }
    return ofs.good();
}

bool export_scene_glb(const std::string& filepath, const std::vector<ScenePart3D>& parts) {
    tinygltf::Model model;
    model.asset.version = "2.0";
    model.asset.generator = "WingGenerator C++20";

    tinygltf::Buffer buf;
    tinygltf::Scene scene;
    scene.name = "WingScene";

    auto append_bytes = [&](const void* src, size_t nbytes) -> size_t {
        while (buf.data.size() % 4 != 0) buf.data.push_back(0);
        size_t offset = buf.data.size();
        buf.data.resize(offset + nbytes);
        std::memcpy(buf.data.data() + offset, src, nbytes);
        return offset;
    };

    for (const auto& part : parts) {
        if (part.mesh.positions.empty() || part.mesh.indices.empty()) continue;

        // Position buffer view + accessor
        size_t pos_bytes = part.mesh.positions.size() * sizeof(float);
        size_t pos_off = append_bytes(part.mesh.positions.data(), pos_bytes);
        int pos_bv_idx = static_cast<int>(model.bufferViews.size());
        {
            tinygltf::BufferView bv;
            bv.buffer = 0;
            bv.byteOffset = pos_off;
            bv.byteLength = pos_bytes;
            bv.target = TINYGLTF_TARGET_ARRAY_BUFFER;
            model.bufferViews.push_back(bv);
        }

        double min_v[3] = {1e30, 1e30, 1e30};
        double max_v[3] = {-1e30, -1e30, -1e30};
        size_t n_verts = part.mesh.positions.size() / 3;
        for (size_t i = 0; i < n_verts; ++i) {
            for (int k = 0; k < 3; ++k) {
                double v = part.mesh.positions[i * 3 + static_cast<size_t>(k)];
                min_v[k] = std::min(min_v[k], v);
                max_v[k] = std::max(max_v[k], v);
            }
        }
        int pos_acc_idx = static_cast<int>(model.accessors.size());
        {
            tinygltf::Accessor acc;
            acc.bufferView = pos_bv_idx;
            acc.byteOffset = 0;
            acc.componentType = TINYGLTF_COMPONENT_TYPE_FLOAT;
            acc.count = n_verts;
            acc.type = TINYGLTF_TYPE_VEC3;
            acc.minValues = {min_v[0], min_v[1], min_v[2]};
            acc.maxValues = {max_v[0], max_v[1], max_v[2]};
            model.accessors.push_back(acc);
        }

        // Index buffer view + accessor
        size_t idx_bytes = part.mesh.indices.size() * sizeof(uint32_t);
        size_t idx_off = append_bytes(part.mesh.indices.data(), idx_bytes);
        int idx_bv_idx = static_cast<int>(model.bufferViews.size());
        {
            tinygltf::BufferView bv;
            bv.buffer = 0;
            bv.byteOffset = idx_off;
            bv.byteLength = idx_bytes;
            bv.target = TINYGLTF_TARGET_ELEMENT_ARRAY_BUFFER;
            model.bufferViews.push_back(bv);
        }
        int idx_acc_idx = static_cast<int>(model.accessors.size());
        {
            tinygltf::Accessor acc;
            acc.bufferView = idx_bv_idx;
            acc.byteOffset = 0;
            acc.componentType = TINYGLTF_COMPONENT_TYPE_UNSIGNED_INT;
            acc.count = part.mesh.indices.size();
            acc.type = TINYGLTF_TYPE_SCALAR;
            model.accessors.push_back(acc);
        }

        // PBR Material
        int mat_idx = static_cast<int>(model.materials.size());
        {
            tinygltf::Material mat;
            mat.name = part.name + "_mat";
            mat.pbrMetallicRoughness.baseColorFactor = {
                part.rgba[0], part.rgba[1], part.rgba[2], part.rgba[3]
            };
            mat.pbrMetallicRoughness.metallicFactor = part.metallic;
            mat.pbrMetallicRoughness.roughnessFactor = part.roughness;
            if (part.rgba[3] < 0.99f) {
                mat.alphaMode = "BLEND";
                mat.doubleSided = true;
            }
            model.materials.push_back(mat);
        }

        // Mesh & Node
        int mesh_idx = static_cast<int>(model.meshes.size());
        {
            tinygltf::Mesh gm;
            gm.name = part.name;
            tinygltf::Primitive prim;
            prim.attributes["POSITION"] = pos_acc_idx;
            prim.indices = idx_acc_idx;
            prim.mode = TINYGLTF_MODE_TRIANGLES;
            prim.material = mat_idx;
            gm.primitives.push_back(prim);
            model.meshes.push_back(gm);
        }
        int node_idx = static_cast<int>(model.nodes.size());
        {
            tinygltf::Node nd;
            nd.name = part.name;
            nd.mesh = mesh_idx;
            model.nodes.push_back(nd);
        }
        scene.nodes.push_back(node_idx);
    }

    model.buffers.push_back(std::move(buf));
    model.scenes.push_back(std::move(scene));
    model.defaultScene = 0;

    tinygltf::TinyGLTF writer;
    return writer.WriteGltfSceneToFile(&model, filepath, true, true, true, true);
}

// Build a straight 3D tube between arbitrary 3D points p0 -> p1 with given radius
Mesh3D build_tube_3d(const std::array<double, 3>& p0, const std::array<double, 3>& p1,
                     double radius, int segs = 16) {
    Mesh3D out;
    if (radius <= 0.0 || segs < 3) return out;
    double dx = p1[0] - p0[0], dy = p1[1] - p0[1], dz = p1[2] - p0[2];
    double len = std::sqrt(dx * dx + dy * dy + dz * dz);
    if (len < 1e-6) return out;
    double ax = dx / len, ay = dy / len, az = dz / len;

    // Pick arbitrary orthogonal basis (u, v) perpendicular to axis a
    double upx = (std::abs(az) < 0.9) ? 0.0 : 1.0;
    double upy = 0.0;
    double upz = (std::abs(az) < 0.9) ? 1.0 : 0.0;
    double ux = ay * upz - az * upy;
    double uy = az * upx - ax * upz;
    double uz = ax * upy - ay * upx;
    double ul = std::sqrt(ux * ux + uy * uy + uz * uz);
    ux /= ul; uy /= ul; uz /= ul;
    double vx = ay * uz - az * uy;
    double vy = az * ux - ax * uz;
    double vz = ax * uy - ay * ux;

    out.positions.reserve(static_cast<size_t>(segs) * 2 * 3);
    for (int ring = 0; ring < 2; ++ring) {
        const auto& c = (ring == 0) ? p0 : p1;
        for (int i = 0; i < segs; ++i) {
            double th = (2.0 * kPi * static_cast<double>(i)) / static_cast<double>(segs);
            double ct = std::cos(th) * radius, st = std::sin(th) * radius;
            out.positions.push_back(static_cast<float>(c[0] + ux * ct + vx * st));
            out.positions.push_back(static_cast<float>(c[1] + uy * ct + vy * st));
            out.positions.push_back(static_cast<float>(c[2] + uz * ct + vz * st));
        }
    }
    for (int i = 0; i < segs; ++i) {
        uint32_t a0 = static_cast<uint32_t>(i);
        uint32_t b0 = static_cast<uint32_t>((i + 1) % segs);
        uint32_t a1 = static_cast<uint32_t>(segs + i);
        uint32_t b1 = static_cast<uint32_t>(segs + (i + 1) % segs);
        out.indices.push_back(a0); out.indices.push_back(b0); out.indices.push_back(b1);
        out.indices.push_back(a0); out.indices.push_back(b1); out.indices.push_back(a1);
    }
    return out;
}

ScenePart3D make_part(const std::string& name, Mesh3D&& mesh, const std::string& mat_name) {
    const auto& ms = get_material_spec(mat_name);
    return {name, std::move(mesh), ms.rgba, ms.metallic, ms.roughness};
}

Mesh3D manifold_to_mesh3d(const manifold::Manifold& solid) {
    Mesh3D out;
    if (solid.IsEmpty()) return out;
    manifold::MeshGL mgl = solid.GetMeshGL();
    uint32_t nv = mgl.NumVert();
    uint32_t stride = mgl.numProp;
    out.positions.resize(static_cast<size_t>(nv) * 3);
    for (uint32_t i = 0; i < nv; ++i) {
        out.positions[static_cast<size_t>(i) * 3 + 0] = mgl.vertProperties[static_cast<size_t>(i) * stride + 0];
        out.positions[static_cast<size_t>(i) * 3 + 1] = mgl.vertProperties[static_cast<size_t>(i) * stride + 1];
        out.positions[static_cast<size_t>(i) * 3 + 2] = mgl.vertProperties[static_cast<size_t>(i) * stride + 2];
    }
    out.indices = std::move(mgl.triVerts);
    return out;
}

// Build a watertight Manifold pipe (solid if r_in <= 0, hollow if 0 < r_in < r_out) from p0 to p1
manifold::Manifold build_manifold_pipe(const std::array<double, 3>& p0,
                                       const std::array<double, 3>& p1,
                                       double r_out, double r_in = 0.0, int segs = 28) {
    double dx = p1[0] - p0[0], dy = p1[1] - p0[1], dz = p1[2] - p0[2];
    double len = std::sqrt(dx * dx + dy * dy + dz * dz);
    if (len < 1e-4 || r_out <= 1e-4) return manifold::Manifold();

    double ax = dx / len, ay = dy / len, az = dz / len;
    double rx = (std::abs(ay) < 0.9) ? 0.0 : 1.0;
    double ry = (std::abs(ay) < 0.9) ? 1.0 : 0.0;
    double rz = 0.0;
    double ux = ay * rz - az * ry;
    double uy = az * rx - ax * rz;
    double uz = ax * ry - ay * rx;
    double ul = std::sqrt(ux * ux + uy * uy + uz * uz);
    ux /= ul; uy /= ul; uz /= ul;
    double vx = ay * uz - az * uy;
    double vy = az * ux - ax * uz;
    double vz = ax * uy - ay * ux;

    manifold::Manifold cyl = manifold::Manifold::Cylinder(len, r_out, r_out, segs, false);
    if (r_in > 0.05 && r_in < r_out - 0.05) {
        manifold::Manifold hole = manifold::Manifold::Cylinder(len + 2.0, r_in, r_in, segs, false)
                                      .Translate({0.0, 0.0, -1.0});
        cyl = cyl - hole;
    }

    // Orthonormal basis [u, v, a] with det = +1, translating origin to p0
    manifold::mat3x4 xform{
        {ux, uy, uz},
        {vx, vy, vz},
        {ax, ay, az},
        {p0[0], p0[1], p0[2]}
    };
    return cyl.Transform(xform);
}

// Build a watertight solid tapered elliptical spar along Y (for boolean subtraction / wrap rings)
manifold::Manifold build_manifold_spar(double x0, double z0, double rx0, double rz0, double y0,
                                       double x1, double z1, double rx1, double rz1, double y1,
                                       int segs = 36) {
    if (y0 > y1) {
        std::swap(x0, x1); std::swap(z0, z1);
        std::swap(rx0, rx1); std::swap(rz0, rz1);
        std::swap(y0, y1);
    }
    double len = y1 - y0;
    if (len < 1e-4) return manifold::Manifold();
    // Det=+1 mapping: (lx, ly, lz in [0, len]) -> (cx + rx*lx, y1 - lz, cz + rz*ly)
    manifold::Manifold cyl = manifold::Manifold::Cylinder(len, 1.0, 1.0, segs, false);
    return cyl.Warp([=](manifold::vec3& v) {
        double t = std::clamp(1.0 - v.z / len, 0.0, 1.0);
        double cx = x0 * (1.0 - t) + x1 * t;
        double cz = z0 * (1.0 - t) + z1 * t;
        double rx = rx0 * (1.0 - t) + rx1 * t;
        double rz = rz0 * (1.0 - t) + rz1 * t;
        double wx = cx + rx * v.x;
        double wy = y1 - v.z;
        double wz = cz + rz * v.y;
        v.x = wx; v.y = wy; v.z = wz;
    });
}

std::pair<double, double> closest_point_on_ellipse(double cx, double cz, double a, double b,
                                                   double px, double pz) {
    a = std::max(a, 1e-6);
    b = std::max(b, 1e-6);
    double dx = px - cx;
    double dz = pz - cz;
    if (std::abs(a - b) < 1e-9) {
        double d = std::hypot(dx, dz);
        if (d > 1e-9) return {cx + a * dx / d, cz + a * dz / d};
        return {cx + a, cz};
    }
    double th = std::atan2(dz / b, dx / a);
    for (int it = 0; it < 16; ++it) {
        double st = std::sin(th), ct = std::cos(th);
        double g = (b * b - a * a) * st * ct + a * dx * st - b * dz * ct;
        double gp = (b * b - a * a) * (ct * ct - st * st) + a * dx * ct + b * dz * st;
        if (std::abs(gp) < 1e-12) break;
        double step = std::clamp(g / gp, -0.5, 0.5);
        th -= step;
        if (std::abs(step) < 1e-12) break;
    }
    return {cx + a * std::cos(th), cz + b * std::sin(th)};
}

}  // namespace winggen
