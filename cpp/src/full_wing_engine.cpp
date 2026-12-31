#include "winggen/full_wing_engine.h"
#include "winggen/param_store.h"

#define TINYGLTF_NO_STB_IMAGE
#define TINYGLTF_NO_STB_IMAGE_WRITE
#include <tiny_gltf.h>
#include <json.hpp>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <limits>
#include <regex>
#include <sstream>

namespace fs = std::filesystem;

namespace winggen {

namespace {

constexpr double kPi = 3.14159265358979323846;

bool is_left_wing_str(const std::string& wt) {
    std::string lo = wt;
    std::transform(lo.begin(), lo.end(), lo.begin(),
                   [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    return lo.find("left") != std::string::npos || wt.find("左") != std::string::npos;
}

// Analytical integration of linear-angle arc from th0_deg to th1_deg over arc length [0, L].
// Preserves exact spar arc length: dY/ds = cos(theta(s)), dZ/ds = sin(theta(s)).
void integrate_linear_angle_arc(double s, double length, double th0_deg, double th1_deg,
                                double& dy, double& dz, double& th_rad) {
    double th0 = th0_deg * (kPi / 180.0);
    double th1 = th1_deg * (kPi / 180.0);
    double L = std::max(length, 1e-9);

    if (std::abs(th1 - th0) < 1e-7 || s <= 0.0) {
        dy = s * std::cos(th0);
        dz = s * std::sin(th0);
        th_rad = th0;
        return;
    }

    double kappa = (th1 - th0) / L;
    double s_arc = std::min(s, L);
    double th_s = th0 + kappa * s_arc;
    dy = (std::sin(th_s) - std::sin(th0)) / kappa;
    dz = (std::cos(th0) - std::cos(th_s)) / kappa;
    if (s > L) {
        double extra = s - L;
        dy += extra * std::cos(th1);
        dz += extra * std::sin(th1);
        th_rad = th1;
    } else {
        th_rad = th_s;
    }
}

// Map a local 3D point (x, y, z) through [optional Y mirror] -> [continuous/discontinuous dihedral] -> [translation]
std::array<double, 3> transform_point_for_placement(const std::array<double, 3>& pt,
                                                    const FullWingPlacement& pl) {
    double x = pt[0];
    double y = pl.mirror_y ? -pt[1] : pt[1];
    double z = pt[2];

    double ax = pl.attach_xyz[0];
    double ay = pl.attach_xyz[1];
    double az = pl.attach_xyz[2];

    bool is_cont = (pl.dihedral_mode == DihedralMode::Continuous);
    if (!is_cont || (pl.side != 0 && std::abs(pl.dihedral_start_deg - pl.dihedral_deg) < 1e-7)) {
        double rot_deg = (pl.side == -1) ? -pl.dihedral_deg : pl.dihedral_deg;
        double rad = rot_deg * (kPi / 180.0);
        double c = std::cos(rad), s = std::sin(rad);
        return {x + ax, y * c - z * s + ay, y * s + z * c + az};
    }

    if (pl.side == 0) {
        // Center wing continuous symmetric curve
        double half = std::max(pl.span * 0.5, 1e-9);
        double s_abs = std::abs(y);
        double dy = 0.0, dz = 0.0, th = 0.0;
        integrate_linear_angle_arc(s_abs, half, 0.0, pl.dihedral_deg, dy, dz, th);
        double sgn = (y >= 0.0) ? 1.0 : -1.0;
        double yr = sgn * (dy - z * std::sin(th)) + ay;
        double zr = dz + z * std::cos(th) + az;
        return {x + ax, yr, zr};
    }

    // Outer wing continuous curve: s = +y for right (+1), -y for left (-1)
    double s_arc = (pl.side == 1) ? y : -y;
    double dy = 0.0, dz = 0.0, th = 0.0;
    integrate_linear_angle_arc(s_arc, std::max(pl.span, 1e-9),
                               pl.dihedral_start_deg, pl.dihedral_deg, dy, dz, th);
    if (pl.side == 1) {
        return {x + ax, dy - z * std::sin(th) + ay, dz + z * std::cos(th) + az};
    }
    return {x + ax, -(dy - z * std::sin(th)) + ay, dz + z * std::cos(th) + az};
}

// Subdivide long triangles along Y before continuous dihedral curve mapping so spars/skins bend smoothly
Mesh3D subdivide_mesh_y(const Mesh3D& src, double max_dy) {
    if (src.indices.empty() || max_dy <= 1.0) return src;
    Mesh3D cur = src;
    for (int pass = 0; pass < 4; ++pass) {
        bool any_split = false;
        Mesh3D next;
        next.positions = cur.positions;
        next.indices.reserve(cur.indices.size());
        std::unordered_map<uint64_t, uint32_t> edge_mid;
        auto get_mid = [&](uint32_t a, uint32_t b) -> uint32_t {
            uint32_t lo = std::min(a, b), hi = std::max(a, b);
            uint64_t key = (static_cast<uint64_t>(lo) << 32) | hi;
            auto it = edge_mid.find(key);
            if (it != edge_mid.end()) return it->second;
            uint32_t nid = static_cast<uint32_t>(next.positions.size() / 3);
            for (int k = 0; k < 3; ++k) {
                next.positions.push_back(0.5f * (cur.positions[a * 3 + k] + cur.positions[b * 3 + k]));
            }
            edge_mid[key] = nid;
            return nid;
        };
        for (size_t t = 0; t + 2 < cur.indices.size(); t += 3) {
            uint32_t i0 = cur.indices[t], i1 = cur.indices[t + 1], i2 = cur.indices[t + 2];
            double y0 = cur.positions[i0 * 3 + 1];
            double y1 = cur.positions[i1 * 3 + 1];
            double y2 = cur.positions[i2 * 3 + 1];
            double dy = std::max({y0, y1, y2}) - std::min({y0, y1, y2});
            if (dy > max_dy) {
                any_split = true;
                uint32_t m01 = get_mid(i0, i1);
                uint32_t m12 = get_mid(i1, i2);
                uint32_t m20 = get_mid(i2, i0);
                next.indices.insert(next.indices.end(), {i0, m01, m20, m01, i1, m12, m20, m12, i2, m01, m12, m20});
            } else {
                next.indices.insert(next.indices.end(), {i0, i1, i2});
            }
        }
        cur = std::move(next);
        if (!any_split) break;
    }
    return cur;
}

Mesh3D transform_mesh_for_placement(const Mesh3D& src, const FullWingPlacement& pl) {
    bool needs_subdiv = (pl.dihedral_mode == DihedralMode::Continuous) &&
                        ((pl.side == 0 && std::abs(pl.dihedral_deg) > 1e-4) ||
                         (pl.side != 0 && std::abs(pl.dihedral_deg - pl.dihedral_start_deg) > 1e-4));
    Mesh3D out = needs_subdiv ? subdivide_mesh_y(src, 220.0) : src;
    size_t n = out.positions.size() / 3;
    for (size_t i = 0; i < n; ++i) {
        std::array<double, 3> p = {
            static_cast<double>(out.positions[i * 3 + 0]),
            static_cast<double>(out.positions[i * 3 + 1]),
            static_cast<double>(out.positions[i * 3 + 2])
        };
        auto q = transform_point_for_placement(p, pl);
        out.positions[i * 3 + 0] = static_cast<float>(q[0]);
        out.positions[i * 3 + 1] = static_cast<float>(q[1]);
        out.positions[i * 3 + 2] = static_cast<float>(q[2]);
    }
    if (pl.mirror_y) {
        for (size_t t = 0; t + 2 < out.indices.size(); t += 3) {
            std::swap(out.indices[t + 1], out.indices[t + 2]);
        }
    }
    return out;
}

// Helper: build a simple cylinder mesh along axis u from p0 to p1 with radius r
Mesh3D build_cylinder_mesh(const std::array<double, 3>& p0,
                           const std::array<double, 3>& p1,
                           double radius, int segs) {
    Mesh3D m;
    double dx = p1[0] - p0[0], dy = p1[1] - p0[1], dz = p1[2] - p0[2];
    double L = std::sqrt(dx * dx + dy * dy + dz * dz);
    if (L < 1e-5 || radius <= 0.0) return m;
    std::array<double, 3> w = {dx / L, dy / L, dz / L};
    std::array<double, 3> ref = (std::abs(w[2]) < 0.9) ? std::array<double, 3>{0.0, 0.0, 1.0}
                                                       : std::array<double, 3>{1.0, 0.0, 0.0};
    auto cross = [](const std::array<double, 3>& a, const std::array<double, 3>& b) -> std::array<double, 3> {
        return {a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]};
    };
    auto unit = [](const std::array<double, 3>& a) -> std::array<double, 3> {
        double n = std::sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2]);
        return (n > 1e-12) ? std::array<double, 3>{a[0] / n, a[1] / n, a[2] / n} : std::array<double, 3>{1.0, 0.0, 0.0};
    };
    auto u = unit(cross(w, ref));
    auto v = unit(cross(w, u));

    auto push_v = [&](const std::array<double, 3>& p) -> uint32_t {
        uint32_t id = static_cast<uint32_t>(m.positions.size() / 3);
        m.positions.push_back(static_cast<float>(p[0]));
        m.positions.push_back(static_cast<float>(p[1]));
        m.positions.push_back(static_cast<float>(p[2]));
        return id;
    };

    uint32_t c0 = push_v(p0);
    uint32_t c1 = push_v(p1);
    std::vector<uint32_t> r0(static_cast<size_t>(segs)), r1(static_cast<size_t>(segs));
    for (int i = 0; i < segs; ++i) {
        double a = 2.0 * kPi * i / segs;
        double ca = std::cos(a) * radius, sa = std::sin(a) * radius;
        r0[static_cast<size_t>(i)] = push_v({p0[0] + u[0] * ca + v[0] * sa, p0[1] + u[1] * ca + v[1] * sa, p0[2] + u[2] * ca + v[2] * sa});
        r1[static_cast<size_t>(i)] = push_v({p1[0] + u[0] * ca + v[0] * sa, p1[1] + u[1] * ca + v[1] * sa, p1[2] + u[2] * ca + v[2] * sa});
    }
    for (int i = 0; i < segs; ++i) {
        int j = (i + 1) % segs;
        uint32_t a0 = r0[static_cast<size_t>(i)], b0 = r0[static_cast<size_t>(j)];
        uint32_t a1 = r1[static_cast<size_t>(i)], b1 = r1[static_cast<size_t>(j)];
        m.indices.insert(m.indices.end(), {a0, b0, b1, a0, b1, a1});
        m.indices.insert(m.indices.end(), {c0, b0, a0, c1, a1, b1});
    }
    return m;
}

struct IsoBoltSpec {
    const char* name;
    double d;
    double hex_s;
    double head_h;
    double washer_od;
    double washer_t;
    double nut_h;
};

IsoBoltSpec select_iso_bolt(double target_dia) {
    static const IsoBoltSpec kSpecs[] = {
        {"M3", 3.0, 5.5, 2.0, 7.0, 0.5, 4.0},
        {"M4", 4.0, 7.0, 2.8, 9.0, 0.8, 5.0},
        {"M5", 5.0, 8.0, 3.5, 10.0, 1.0, 5.0},
        {"M6", 6.0, 10.0, 4.0, 12.0, 1.6, 6.0},
        {"M8", 8.0, 13.0, 5.3, 16.0, 1.6, 8.0},
        {"M10", 10.0, 16.0, 6.4, 20.0, 2.0, 10.0},
    };
    const IsoBoltSpec* best = &kSpecs[1];  // M4 default
    double best_d = 1e9;
    for (const auto& sp : kSpecs) {
        double dd = std::abs(sp.d - target_dia);
        if (dd < best_d) { best_d = dd; best = &sp; }
    }
    return *best;
}

struct EndBoltHole {
    std::string slot;
    double dia = 0.0;
    double spacer_in = 0.0;
    std::array<double, 3> center_world{0.0, 0.0, 0.0};
    std::array<double, 3> inboard_face_world{0.0, 0.0, 0.0};
    std::array<double, 3> outboard_face_world{0.0, 0.0, 0.0};
    std::array<double, 3> axis_out{0.0, 1.0, 0.0};
};

// Extract bolt holes on the specified end of a placement ("root", "tip", "right_tip", "left_tip")
std::vector<EndBoltHole> extract_end_bolt_holes(const FullWingPlacement& pl, const std::string& end_kind) {
    std::vector<EndBoltHole> out;
    const auto& cfg = pl.cfg;
    if (cfg.y_positions.empty()) return out;

    bool use_root_bolts = (end_kind == "root");
    double y_end = 0.0;
    double thick = cfg.rib_thick;
    double dir_sign = 1.0;

    if (pl.side == 0) {
        // Center wing
        use_root_bolts = false;  // Both tips of center wing use tip_bolt1/2
        y_end = (end_kind == "right_tip") ? cfg.y_positions.back() : cfg.y_positions.front();
        thick = cfg.tip_rib_thick;
        dir_sign = (end_kind == "right_tip") ? 1.0 : -1.0;
    } else if (end_kind == "root") {
        y_end = cfg.y_positions.front();
        thick = cfg.root_rib_thick;
        dir_sign = (pl.side == 1) ? 1.0 : -1.0;
    } else {
        y_end = cfg.y_positions.back();
        thick = cfg.tip_rib_thick;
        dir_sign = (pl.side == 1) ? 1.0 : -1.0;
    }

    const BoltSpec* bspecs[2] = {
        use_root_bolts ? &cfg.root_bolt1 : &cfg.tip_bolt1,
        use_root_bolts ? &cfg.root_bolt2 : &cfg.tip_bolt2
    };
    const char* slot_names[2] = {"Bolt1", "Bolt2"};

    double rad = -cfg.base_aoa * (kPi / 180.0);
    double cs = std::cos(rad), sn = std::sin(rad);

    for (int k = 0; k < 2; ++k) {
        const auto& b = *bspecs[k];
        if (b.dia <= 0.0) continue;
        double bx = b.dx * cs - b.dy * sn;
        double bz = b.dx * sn + b.dy * cs;

        double y_in = y_end - 0.5 * thick;
        double y_out = y_end + 0.5 * thick;
        if (pl.side == 0 && end_kind == "left_tip") {
            y_in = y_end + 0.5 * thick;
            y_out = y_end - 0.5 * thick;
        }
        auto pw_c = transform_point_for_placement({bx, y_end, bz}, pl);
        auto pw_in = transform_point_for_placement({bx, y_in, bz}, pl);
        auto pw_out = transform_point_for_placement({bx, y_out, bz}, pl);
        auto pw_d = transform_point_for_placement({bx, y_end + (pl.mirror_y ? -dir_sign : dir_sign) * 10.0, bz}, pl);

        double ax = pw_d[0] - pw_c[0], ay = pw_d[1] - pw_c[1], az = pw_d[2] - pw_c[2];
        double an = std::sqrt(ax * ax + ay * ay + az * az);
        std::array<double, 3> axis = (an > 1e-9) ? std::array<double, 3>{ax / an, ay / an, az / an}
                                                 : std::array<double, 3>{0.0, dir_sign, 0.0};

        EndBoltHole h;
        h.slot = slot_names[k];
        h.dia = b.dia;
        h.spacer_in = 0.0;
        h.center_world = pw_c;
        h.inboard_face_world = pw_in;
        h.outboard_face_world = pw_out;
        h.axis_out = axis;
        out.push_back(h);
    }
    return out;
}

FullWingBoltAnalysis analyze_bolts_from_placements(const std::vector<FullWingPlacement>& placements,
                                                   double pos_tol_mm = 0.5,
                                                   double angle_tol_deg = 1.5) {
    FullWingBoltAnalysis res;
    struct PairRef {
        const FullWingPlacement* in_pl;
        std::string in_end;
        const FullWingPlacement* out_pl;
        std::string out_end;
    };
    std::vector<PairRef> pairs;
    const FullWingPlacement* prev_r = nullptr;
    std::string prev_r_end;
    const FullWingPlacement* prev_l = nullptr;
    std::string prev_l_end;

    for (const auto& pl : placements) {
        if (pl.side == 0) {
            prev_r = &pl; prev_r_end = "right_tip";
            prev_l = &pl; prev_l_end = "left_tip";
        } else if (pl.side == 1) {
            if (prev_r) pairs.push_back({prev_r, prev_r_end, &pl, "root"});
            prev_r = &pl; prev_r_end = "tip";
        } else {
            if (prev_l) pairs.push_back({prev_l, prev_l_end, &pl, "root"});
            prev_l = &pl; prev_l_end = "tip";
        }
    }

    for (const auto& pr : pairs) {
        auto in_h = extract_end_bolt_holes(*pr.in_pl, pr.in_end);
        auto out_h = extract_end_bolt_holes(*pr.out_pl, pr.out_end);
        if (in_h.empty() && out_h.empty()) continue;

        std::string j_label = pr.in_pl->label + " <-> " + pr.out_pl->label;
        std::string j_id = pr.in_pl->panel_id + "_" + pr.out_pl->panel_id;

        if (in_h.size() != out_h.size()) {
            res.warnings.push_back(j_label + ": ボルト穴数が不一致 (翼根側 " +
                                   std::to_string(in_h.size()) + "個 / 翼端側 " +
                                   std::to_string(out_h.size()) + "個)");
        }

        // Nearest-neighbor pairing
        struct Cand { double d; size_t ii; size_t oi; };
        std::vector<Cand> cands;
        for (size_t ii = 0; ii < in_h.size(); ++ii) {
            for (size_t oi = 0; oi < out_h.size(); ++oi) {
                double dx = out_h[oi].center_world[0] - in_h[ii].center_world[0];
                double dy = out_h[oi].center_world[1] - in_h[ii].center_world[1];
                double dz = out_h[oi].center_world[2] - in_h[ii].center_world[2];
                cands.push_back({std::sqrt(dx * dx + dy * dy + dz * dz), ii, oi});
            }
        }
        std::sort(cands.begin(), cands.end(), [](const Cand& a, const Cand& b) { return a.d < b.d; });
        std::vector<bool> used_i(in_h.size(), false), used_o(out_h.size(), false);
        for (const auto& c : cands) {
            if (used_i[c.ii] || used_o[c.oi]) continue;
            used_i[c.ii] = true;
            used_o[c.oi] = true;
            const auto& ih = in_h[c.ii];
            const auto& oh = out_h[c.oi];

            std::array<double, 3> ua = {
                ih.axis_out[0] + oh.axis_out[0],
                ih.axis_out[1] + oh.axis_out[1],
                ih.axis_out[2] + oh.axis_out[2]
            };
            double un = std::sqrt(ua[0] * ua[0] + ua[1] * ua[1] + ua[2] * ua[2]);
            std::array<double, 3> u = (un > 1e-9) ? std::array<double, 3>{ua[0] / un, ua[1] / un, ua[2] / un}
                                                  : ih.axis_out;

            std::array<double, 3> dv = {
                oh.center_world[0] - ih.center_world[0],
                oh.center_world[1] - ih.center_world[1],
                oh.center_world[2] - ih.center_world[2]
            };
            double ax_sep = dv[0] * u[0] + dv[1] * u[1] + dv[2] * u[2];
            double rx = dv[0] - ax_sep * u[0];
            double ry = dv[1] - ax_sep * u[1];
            double rz = dv[2] - ax_sep * u[2];
            double rad_err = std::sqrt(rx * rx + ry * ry + rz * rz);

            double cos_a = std::clamp(ih.axis_out[0] * oh.axis_out[0] +
                                      ih.axis_out[1] * oh.axis_out[1] +
                                      ih.axis_out[2] * oh.axis_out[2], -1.0, 1.0);
            double ang_err = std::acos(cos_a) * (180.0 / kPi);

            bool mis = false;
            if (rad_err > pos_tol_mm) {
                mis = true;
                char buf[160];
                std::snprintf(buf, sizeof(buf), "%s [%s]: ボルト穴ずれ %.2f mm (dX=%+.2f, dZ=%+.2f)",
                              j_label.c_str(), ih.slot.c_str(), rad_err, rx, rz);
                res.warnings.push_back(buf);
            }
            if (ang_err > angle_tol_deg) {
                mis = true;
                char buf[128];
                std::snprintf(buf, sizeof(buf), "%s [%s]: ボルト穴軸傾き %.1f deg",
                              j_label.c_str(), ih.slot.c_str(), ang_err);
                res.warnings.push_back(buf);
            }
            if (ih.spacer_in > 0.0 && oh.spacer_in > 0.0 && std::abs(ih.spacer_in - oh.spacer_in) > 0.25) {
                char buf[128];
                std::snprintf(buf, sizeof(buf), "%s [%s]: スペーサー内径不一致 (%.1f / %.1f mm)",
                              j_label.c_str(), ih.slot.c_str(), ih.spacer_in, oh.spacer_in);
                res.warnings.push_back(buf);
            }

            double target_d = (ih.spacer_in > 0.0 && oh.spacer_in > 0.0)
                                  ? std::min(ih.spacer_in, oh.spacer_in)
                                  : ((ih.spacer_in > 0.0) ? ih.spacer_in
                                  : ((oh.spacer_in > 0.0) ? oh.spacer_in : std::min(ih.dia, oh.dia)));
            auto sp = select_iso_bolt(target_d);

            std::array<double, 3> p_mid = {
                0.5 * (ih.center_world[0] + oh.center_world[0]),
                0.5 * (ih.center_world[1] + oh.center_world[1]),
                0.5 * (ih.center_world[2] + oh.center_world[2])
            };
            auto dot_rel = [&](const std::array<double, 3>& p) {
                return (p[0] - p_mid[0]) * u[0] + (p[1] - p_mid[1]) * u[1] + (p[2] - p_mid[2]) * u[2];
            };
            double s_root = std::min(dot_rel(ih.inboard_face_world), dot_rel(oh.inboard_face_world));
            double s_tip  = std::max(dot_rel(ih.outboard_face_world), dot_rel(oh.outboard_face_world));

            FullWingBoltMatch bm;
            bm.joint_id = j_id;
            bm.joint_label = j_label;
            bm.slot = ih.slot;
            bm.iso_name = sp.name;
            bm.nominal_dia = sp.d;
            bm.radial_err_mm = rad_err;
            bm.angle_err_deg = ang_err;
            bm.misaligned = mis;
            bm.p_root_face = {p_mid[0] + s_root * u[0], p_mid[1] + s_root * u[1], p_mid[2] + s_root * u[2]};
            bm.p_tip_face  = {p_mid[0] + s_tip  * u[0], p_mid[1] + s_tip  * u[1], p_mid[2] + s_tip  * u[2]};
            bm.axis_out = u;
            res.bolts.push_back(std::move(bm));
        }
    }
    return res;
}

// ============================================================
// Wingtip Fin 3D Model Loaders (.stl / .obj / .glb / .step)
// ============================================================
bool load_stl_mesh(const std::string& path, Mesh3D& out, std::string* err) {
    std::ifstream ifs(path, std::ios::binary);
    if (!ifs.is_open()) { if (err) *err = "STL ファイルを開けません"; return false; }
    ifs.seekg(0, std::ios::end);
    size_t fsize = static_cast<size_t>(ifs.tellg());
    ifs.seekg(0, std::ios::beg);

    bool is_binary = false;
    if (fsize >= 84) {
        char hdr[80];
        uint32_t ntri = 0;
        ifs.read(hdr, 80);
        ifs.read(reinterpret_cast<char*>(&ntri), 4);
        if (84 + static_cast<size_t>(ntri) * 50 == fsize) {
            is_binary = true;
            out.positions.reserve(static_cast<size_t>(ntri) * 9);
            out.indices.reserve(static_cast<size_t>(ntri) * 3);
            for (uint32_t i = 0; i < ntri; ++i) {
                float buf[12];
                uint16_t attr = 0;
                ifs.read(reinterpret_cast<char*>(buf), 48);
                ifs.read(reinterpret_cast<char*>(&attr), 2);
                uint32_t base = static_cast<uint32_t>(out.positions.size() / 3);
                for (int k = 3; k < 12; ++k) out.positions.push_back(buf[k]);
                out.indices.push_back(base);
                out.indices.push_back(base + 1);
                out.indices.push_back(base + 2);
            }
            return !out.indices.empty();
        }
    }
    if (!is_binary) {
        ifs.clear();
        ifs.seekg(0, std::ios::beg);
        std::string tok;
        std::vector<float> tri;
        while (ifs >> tok) {
            if (tok == "vertex") {
                float x, y, z;
                if (ifs >> x >> y >> z) {
                    tri.push_back(x); tri.push_back(y); tri.push_back(z);
                    if (tri.size() == 9) {
                        uint32_t base = static_cast<uint32_t>(out.positions.size() / 3);
                        out.positions.insert(out.positions.end(), tri.begin(), tri.end());
                        out.indices.insert(out.indices.end(), {base, base + 1, base + 2});
                        tri.clear();
                    }
                }
            }
        }
    }
    if (out.indices.empty() && err) *err = "STL メッシュが空です";
    return !out.indices.empty();
}

bool load_obj_mesh(const std::string& path, Mesh3D& out, std::string* err) {
    std::ifstream ifs(path);
    if (!ifs.is_open()) { if (err) *err = "OBJ ファイルを開けません"; return false; }
    std::string line;
    while (std::getline(ifs, line)) {
        std::istringstream iss(line);
        std::string cmd;
        iss >> cmd;
        if (cmd == "v") {
            float x, y, z;
            if (iss >> x >> y >> z) {
                out.positions.push_back(x); out.positions.push_back(y); out.positions.push_back(z);
            }
        } else if (cmd == "f") {
            std::vector<uint32_t> fidx;
            std::string tok;
            size_t nv = out.positions.size() / 3;
            while (iss >> tok) {
                int vi = std::atoi(tok.c_str());
                if (vi > 0 && static_cast<size_t>(vi) <= nv) fidx.push_back(static_cast<uint32_t>(vi - 1));
                else if (vi < 0 && static_cast<size_t>(-vi) <= nv) fidx.push_back(static_cast<uint32_t>(nv + vi));
            }
            for (size_t k = 1; k + 1 < fidx.size(); ++k) {
                out.indices.push_back(fidx[0]);
                out.indices.push_back(fidx[k]);
                out.indices.push_back(fidx[k + 1]);
            }
        }
    }
    if (out.indices.empty() && err) *err = "OBJ メッシュが空です";
    return !out.indices.empty();
}

bool load_glb_mesh(const std::string& path, Mesh3D& out, std::string* err) {
    tinygltf::Model model;
    tinygltf::TinyGLTF loader;
    std::string e, w;
    std::string ext = fs::path(path).extension().string();
    std::transform(ext.begin(), ext.end(), ext.begin(), [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    bool ok = (ext == ".gltf") ? loader.LoadASCIIFromFile(&model, &e, &w, path)
                               : loader.LoadBinaryFromFile(&model, &e, &w, path);
    if (!ok) { if (err) *err = "GLB 読込失敗: " + e; return false; }

    for (const auto& mesh : model.meshes) {
        for (const auto& prim : mesh.primitives) {
            auto it_pos = prim.attributes.find("POSITION");
            if (it_pos == prim.attributes.end()) continue;
            const auto& acc = model.accessors[static_cast<size_t>(it_pos->second)];
            const auto& bv = model.bufferViews[static_cast<size_t>(acc.bufferView)];
            const auto& buf = model.buffers[static_cast<size_t>(bv.buffer)];
            size_t stride = bv.byteStride ? bv.byteStride : 12;
            const uint8_t* ptr = buf.data.data() + bv.byteOffset + acc.byteOffset;

            uint32_t base = static_cast<uint32_t>(out.positions.size() / 3);
            for (size_t i = 0; i < acc.count; ++i) {
                const float* p = reinterpret_cast<const float*>(ptr + i * stride);
                out.positions.push_back(p[0]);
                out.positions.push_back(p[1]);
                out.positions.push_back(p[2]);
            }
            if (prim.indices >= 0) {
                const auto& iacc = model.accessors[static_cast<size_t>(prim.indices)];
                const auto& ibv = model.bufferViews[static_cast<size_t>(iacc.bufferView)];
                const auto& ibuf = model.buffers[static_cast<size_t>(ibv.buffer)];
                const uint8_t* iptr = ibuf.data.data() + ibv.byteOffset + iacc.byteOffset;
                for (size_t i = 0; i < iacc.count; ++i) {
                    uint32_t idx = 0;
                    if (iacc.componentType == TINYGLTF_COMPONENT_TYPE_UNSIGNED_SHORT) {
                        idx = reinterpret_cast<const uint16_t*>(iptr)[i];
                    } else if (iacc.componentType == TINYGLTF_COMPONENT_TYPE_UNSIGNED_INT) {
                        idx = reinterpret_cast<const uint32_t*>(iptr)[i];
                    } else if (iacc.componentType == TINYGLTF_COMPONENT_TYPE_UNSIGNED_BYTE) {
                        idx = iptr[i];
                    }
                    out.indices.push_back(base + idx);
                }
            } else {
                for (uint32_t i = 0; i + 2 < acc.count; i += 3) {
                    out.indices.insert(out.indices.end(), {base + i, base + i + 1, base + i + 2});
                }
            }
        }
    }
    if (out.indices.empty() && err) *err = "GLB メッシュが空です";
    return !out.indices.empty();
}

// Cox-de Boor B-Spline basis evaluation for native STEP NURBS surface tessellation
std::vector<double> bspline_basis_all(int n_ctrl, int deg, const std::vector<double>& knots, double t) {
    std::vector<double> N(static_cast<size_t>(n_ctrl), 0.0);
    if (n_ctrl <= 0 || knots.size() < static_cast<size_t>(n_ctrl + deg + 1)) return N;
    double t_lo = knots[static_cast<size_t>(deg)];
    double t_hi = knots[static_cast<size_t>(n_ctrl)];
    t = std::clamp(t, t_lo, t_hi);
    if (std::abs(t - t_hi) < 1e-12) {
        N[static_cast<size_t>(n_ctrl - 1)] = 1.0;
        return N;
    }
    for (int i = 0; i < n_ctrl; ++i) {
        if (t >= knots[static_cast<size_t>(i)] && t < knots[static_cast<size_t>(i + 1)]) {
            N[static_cast<size_t>(i)] = 1.0;
        }
    }
    for (int p = 1; p <= deg; ++p) {
        std::vector<double> next(static_cast<size_t>(n_ctrl), 0.0);
        for (int i = 0; i < n_ctrl; ++i) {
            double d1 = knots[static_cast<size_t>(i + p)] - knots[static_cast<size_t>(i)];
            double d2 = knots[static_cast<size_t>(i + p + 1)] - knots[static_cast<size_t>(i + 1)];
            double a = (d1 > 1e-14) ? ((t - knots[static_cast<size_t>(i)]) / d1 * N[static_cast<size_t>(i)]) : 0.0;
            double b = (d2 > 1e-14 && i + 1 < n_ctrl)
                           ? ((knots[static_cast<size_t>(i + p + 1)] - t) / d2 * N[static_cast<size_t>(i + 1)])
                           : 0.0;
            next[static_cast<size_t>(i)] = a + b;
        }
        N.swap(next);
    }
    return N;
}

bool load_step_bspline_mesh(const std::string& path, Mesh3D& out, std::string* err) {
    std::ifstream ifs(path);
    if (!ifs.is_open()) { if (err) *err = "STEP ファイルを開けません"; return false; }
    std::ostringstream ss;
    ss << ifs.rdbuf();
    std::string text = ss.str();

    // Parse all #ID = BODY; entities
    std::unordered_map<int, std::string> entities;
    std::unordered_map<int, std::array<double, 3>> points;
    size_t pos = 0;
    while (true) {
        size_t hp = text.find('#', pos);
        if (hp == std::string::npos) break;
        size_t eq = text.find('=', hp);
        size_t sc = text.find(';', hp);
        if (eq == std::string::npos || sc == std::string::npos) break;
        if (eq < sc) {
            int id = std::atoi(text.c_str() + hp + 1);
            std::string body = text.substr(eq + 1, sc - eq - 1);
            // Collapse newlines
            for (char& ch : body) if (ch == '\r' || ch == '\n') ch = ' ';
            if (body.find("CARTESIAN_POINT") != std::string::npos) {
                size_t lp = body.rfind('(');
                size_t rp = body.rfind(')');
                if (lp != std::string::npos && rp != std::string::npos && rp > lp) {
                    double x = 0, y = 0, z = 0;
                    if (std::sscanf(body.c_str() + lp + 1, "%lf , %lf , %lf", &x, &y, &z) == 3) {
                        points[id] = {x, y, z};
                    }
                }
            } else if (body.find("B_SPLINE_SURFACE") != std::string::npos) {
                entities[id] = std::move(body);
            }
        }
        pos = sc + 1;
    }

    auto parse_dbl_list = [](const std::string& s) -> std::vector<double> {
        std::vector<double> v;
        const char* p = s.c_str();
        while (*p) {
            while (*p && (*p == ' ' || *p == ',' || *p == '(' || *p == ')')) ++p;
            if (!*p) break;
            char* endp = nullptr;
            double val = std::strtod(p, &endp);
            if (endp == p) break;
            v.push_back(val);
            p = endp;
        }
        return v;
    };

    // Tessellate every B_SPLINE_SURFACE (both non-rational and rational NURBS)
    for (const auto& [sid, body] : entities) {
        (void)sid;
        int du = 3, dv = 1;
        size_t kw = body.find("B_SPLINE_SURFACE_WITH_KNOTS(");
        size_t bs = body.find("B_SPLINE_SURFACE(");
        bool is_complex = (bs != std::string::npos && (kw == std::string::npos || bs < kw));
        if (is_complex) {
            std::sscanf(body.c_str() + bs + 17, " %d , %d", &du, &dv);
        } else if (kw != std::string::npos) {
            size_t c1 = body.find(',', kw);
            if (c1 != std::string::npos) std::sscanf(body.c_str() + c1 + 1, " %d , %d", &du, &dv);
        } else {
            continue;
        }

        // Extract control point grid rows: (#p1,#p2,...)
        std::vector<std::vector<std::array<double, 3>>> grid;
        size_t p = 0;
        while ((p = body.find("(#", p)) != std::string::npos) {
            size_t q = body.find(')', p);
            if (q == std::string::npos) break;
            std::string sub = body.substr(p + 1, q - p - 1);
            std::vector<std::array<double, 3>> row;
            size_t k = 0;
            while ((k = sub.find('#', k)) != std::string::npos) {
                int pid = std::atoi(sub.c_str() + k + 1);
                auto it = points.find(pid);
                if (it != points.end()) row.push_back(it->second);
                ++k;
            }
            if (!row.empty()) grid.push_back(std::move(row));
            p = q + 1;
        }
        if (grid.size() < 2 || grid[0].size() < 2) continue;
        int nu = static_cast<int>(grid.size());
        int nv = static_cast<int>(grid[0].size());

        // Extract knot multiplicities & values
        std::vector<double> u_knots, v_knots;
        size_t kpos = body.find("B_SPLINE_SURFACE_WITH_KNOTS(");
        size_t search_from = 0;
        if (is_complex && kpos != std::string::npos) {
            search_from = kpos + 28;
        } else {
            size_t fff = body.find(".F.,.F.,.F.,");
            if (fff != std::string::npos) search_from = fff + 12;
        }
        if (search_from > 0) {
            std::vector<std::string> lists;
            size_t lp = search_from;
            for (int li = 0; li < 4; ++li) {
                lp = body.find('(', lp);
                if (lp == std::string::npos) break;
                size_t rp = body.find(')', lp);
                if (rp == std::string::npos) break;
                lists.push_back(body.substr(lp + 1, rp - lp - 1));
                lp = rp + 1;
            }
            if (lists.size() == 4) {
                auto um = parse_dbl_list(lists[0]);
                auto vm = parse_dbl_list(lists[1]);
                auto uv = parse_dbl_list(lists[2]);
                auto vv = parse_dbl_list(lists[3]);
                for (size_t i = 0; i < std::min(um.size(), uv.size()); ++i)
                    for (int m = 0; m < static_cast<int>(std::round(um[i])); ++m) u_knots.push_back(uv[i]);
                for (size_t i = 0; i < std::min(vm.size(), vv.size()); ++i)
                    for (int m = 0; m < static_cast<int>(std::round(vm[i])); ++m) v_knots.push_back(vv[i]);
            }
        }
        // Fallback uniform clamped knots
        auto make_clamped = [](int n, int d) {
            std::vector<double> k;
            int m = n + d + 1;
            k.reserve(static_cast<size_t>(m));
            for (int i = 0; i < m; ++i) {
                if (i <= d) k.push_back(0.0);
                else if (i >= n) k.push_back(1.0);
                else k.push_back(static_cast<double>(i - d) / (n - d));
            }
            return k;
        };
        if (u_knots.size() != static_cast<size_t>(nu + du + 1)) u_knots = make_clamped(nu, du);
        if (v_knots.size() != static_cast<size_t>(nv + dv + 1)) v_knots = make_clamped(nv, dv);

        // Optional rational weights
        std::vector<std::vector<double>> weights(static_cast<size_t>(nu), std::vector<double>(static_cast<size_t>(nv), 1.0));
        size_t rpos = body.find("RATIONAL_B_SPLINE_SURFACE(");
        if (rpos != std::string::npos) {
            size_t lp = body.find("((", rpos);
            if (lp != std::string::npos) {
                lp += 1;
                for (int i = 0; i < nu; ++i) {
                    lp = body.find('(', lp);
                    if (lp == std::string::npos) break;
                    size_t rp = body.find(')', lp);
                    if (rp == std::string::npos) break;
                    auto wrow = parse_dbl_list(body.substr(lp + 1, rp - lp - 1));
                    for (int j = 0; j < std::min(nv, static_cast<int>(wrow.size())); ++j) {
                        weights[static_cast<size_t>(i)][static_cast<size_t>(j)] = std::max(1e-6, wrow[static_cast<size_t>(j)]);
                    }
                    lp = rp + 1;
                }
            }
        }

        int su = std::clamp(nu, 16, 48);
        int sv = (dv <= 1) ? 4 : std::clamp(nv * 3, 10, 20);
        double u0 = u_knots[static_cast<size_t>(du)], u1 = u_knots[static_cast<size_t>(nu)];
        double v0 = v_knots[static_cast<size_t>(dv)], v1 = v_knots[static_cast<size_t>(nv)];

        uint32_t base = static_cast<uint32_t>(out.positions.size() / 3);
        for (int iu = 0; iu <= su; ++iu) {
            double u = u0 + (u1 - u0) * (static_cast<double>(iu) / su);
            auto Nu = bspline_basis_all(nu, du, u_knots, u);
            for (int iv = 0; iv <= sv; ++iv) {
                double v = v0 + (v1 - v0) * (static_cast<double>(iv) / sv);
                auto Nv = bspline_basis_all(nv, dv, v_knots, v);
                double px = 0.0, py = 0.0, pz = 0.0, pw = 0.0;
                for (int i = 0; i < nu; ++i) {
                    if (Nu[static_cast<size_t>(i)] < 1e-12) continue;
                    for (int j = 0; j < nv; ++j) {
                        double c = Nu[static_cast<size_t>(i)] * Nv[static_cast<size_t>(j)] * weights[static_cast<size_t>(i)][static_cast<size_t>(j)];
                        if (c < 1e-14) continue;
                        const auto& cp = grid[static_cast<size_t>(i)][static_cast<size_t>(j)];
                        px += c * cp[0]; py += c * cp[1]; pz += c * cp[2]; pw += c;
                    }
                }
                if (pw > 1e-12) { px /= pw; py /= pw; pz /= pw; }
                out.positions.push_back(static_cast<float>(px));
                out.positions.push_back(static_cast<float>(py));
                out.positions.push_back(static_cast<float>(pz));
            }
        }
        int stride = sv + 1;
        for (int iu = 0; iu < su; ++iu) {
            for (int iv = 0; iv < sv; ++iv) {
                uint32_t a = base + static_cast<uint32_t>(iu * stride + iv);
                uint32_t b = base + static_cast<uint32_t>((iu + 1) * stride + iv);
                uint32_t c = base + static_cast<uint32_t>((iu + 1) * stride + (iv + 1));
                uint32_t d = base + static_cast<uint32_t>(iu * stride + (iv + 1));
                out.indices.insert(out.indices.end(), {a, b, c, a, c, d});
            }
        }
    }
    if (out.indices.empty() && err) *err = "STEP 内にテッセレーション可能な B-Spline サーフェスが見つかりません";
    return !out.indices.empty();
}

// Transform wingtip fin mesh using KiCad-style Scale(X,Y,Z) -> Rotate(Rx,Ry,Rz) -> Offset(X,Y,Z)
// -> optional wingtip dihedral & attachment -> optional Y-mirroring for Left wing.
Mesh3D transform_wingtip_fin_mesh(const Mesh3D& src,
                                  const WingtipFinSpec& fin,
                                  const std::array<double, 3>& tip_xyz,
                                  double tip_dihedral_deg,
                                  bool mirror_left) {
    Mesh3D out = src;
    double sx = fin.scale[0];
    double sy = fin.uniform_scale ? fin.scale[0] : fin.scale[1];
    double sz = fin.uniform_scale ? fin.scale[0] : fin.scale[2];

    double rx = fin.rot_deg[0] * (kPi / 180.0);
    double ry = fin.rot_deg[1] * (kPi / 180.0);
    double rz = fin.rot_deg[2] * (kPi / 180.0);
    double cx = std::cos(rx), sxr = std::sin(rx);
    double cy = std::cos(ry), syr = std::sin(ry);
    double cz = std::cos(rz), szr = std::sin(rz);

    double dih = (fin.attach_to_wingtip && fin.follow_dihedral) ? (tip_dihedral_deg * (kPi / 180.0)) : 0.0;
    double cd = std::cos(dih), sd = std::sin(dih);

    double ax = fin.attach_to_wingtip ? tip_xyz[0] : 0.0;
    double ay = fin.attach_to_wingtip ? std::abs(tip_xyz[1]) : 0.0;
    double az = fin.attach_to_wingtip ? tip_xyz[2] : 0.0;

    size_t n = out.positions.size() / 3;
    for (size_t i = 0; i < n; ++i) {
        // 1. Scale
        double x = out.positions[i * 3 + 0] * sx;
        double y = out.positions[i * 3 + 1] * sy;
        double z = out.positions[i * 3 + 2] * sz;
        // 2. Euler XYZ rotation (KiCad style: Rx -> Ry -> Rz)
        double y1 = y * cx - z * sxr;
        double z1 = y * sxr + z * cx;
        double x2 = x * cy + z1 * syr;
        double z2 = -x * syr + z1 * cy;
        double x3 = x2 * cz - y1 * szr;
        double y3 = x2 * szr + y1 * cz;
        double z3 = z2;
        // 3. Local offset
        x3 += fin.offset_mm[0];
        y3 += fin.offset_mm[1];
        z3 += fin.offset_mm[2];
        // 4. Optional wingtip dihedral tilt & attachment
        double y4 = y3 * cd - z3 * sd + ay;
        double z4 = y3 * sd + z3 * cd + az;
        double x4 = x3 + ax;
        // 5. Mirror Y for Left wingtip
        if (mirror_left) y4 = -y4;
        out.positions[i * 3 + 0] = static_cast<float>(x4);
        out.positions[i * 3 + 1] = static_cast<float>(y4);
        out.positions[i * 3 + 2] = static_cast<float>(z4);
    }
    if (mirror_left) {
        for (size_t t = 0; t + 2 < out.indices.size(); t += 3) {
            std::swap(out.indices[t + 1], out.indices[t + 2]);
        }
    }
    return out;
}

// 2D Andrew's monotone chain convex hull for projecting 3D wingtip fin onto 2D Front/Top views
std::vector<std::array<double, 2>> convex_hull_2d(std::vector<std::array<double, 2>> pts) {
    if (pts.size() <= 3) return pts;
    std::sort(pts.begin(), pts.end(), [](const auto& a, const auto& b) {
        return (a[0] != b[0]) ? (a[0] < b[0]) : (a[1] < b[1]);
    });
    auto cross = [](const std::array<double, 2>& o, const std::array<double, 2>& a, const std::array<double, 2>& b) {
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
    };
    std::vector<std::array<double, 2>> h;
    for (const auto& p : pts) {
        while (h.size() >= 2 && cross(h[h.size() - 2], h.back(), p) <= 0.0) h.pop_back();
        h.push_back(p);
    }
    size_t t = h.size() + 1;
    for (int i = static_cast<int>(pts.size()) - 2; i >= 0; --i) {
        const auto& p = pts[static_cast<size_t>(i)];
        while (h.size() >= t && cross(h[h.size() - 2], h.back(), p) <= 0.0) h.pop_back();
        h.push_back(p);
    }
    if (!h.empty()) h.pop_back();
    return h;
}

// Compute outermost Right and Left wingtip anchor (tip_xyz, dihedral_deg, tip_le_x)
struct OutermostTipAnchor {
    bool valid = false;
    std::array<double, 3> tip_xyz{0.0, 0.0, 0.0};
    double dihedral_deg = 0.0;
};

void find_outermost_tips(const std::vector<FullWingPlacement>& placements,
                         OutermostTipAnchor& right_tip,
                         OutermostTipAnchor& left_tip) {
    for (const auto& pl : placements) {
        double le_x = -pl.cfg.chord_tip * (pl.cfg.spar_pos_tip / 100.0);
        if (pl.side == 0) {
            if (!right_tip.valid || pl.tip_xyz[1] >= right_tip.tip_xyz[1]) {
                right_tip = {true, {le_x, pl.tip_xyz[1], pl.tip_xyz[2]}, pl.dihedral_deg};
            }
            if (!left_tip.valid || pl.tip_left_xyz[1] <= left_tip.tip_xyz[1]) {
                left_tip = {true, {le_x, pl.tip_left_xyz[1], pl.tip_left_xyz[2]}, pl.dihedral_deg};
            }
        } else if (pl.side == 1) {
            if (!right_tip.valid || pl.tip_xyz[1] >= right_tip.tip_xyz[1]) {
                right_tip = {true, {le_x, pl.tip_xyz[1], pl.tip_xyz[2]}, pl.dihedral_deg};
            }
        } else if (pl.side == -1) {
            if (!left_tip.valid || pl.tip_xyz[1] <= left_tip.tip_xyz[1]) {
                left_tip = {true, {le_x, pl.tip_xyz[1], pl.tip_xyz[2]}, pl.dihedral_deg};
            }
        }
    }
}

}  // namespace

bool load_wingtip_3d_mesh(const std::string& filepath, Mesh3D& out_mesh, std::string* err_out) {
    out_mesh = Mesh3D{};
    if (filepath.empty() || !fs::exists(filepath)) {
        if (err_out) *err_out = "ファイルが存在しません: " + filepath;
        return false;
    }
    std::string ext = fs::path(filepath).extension().string();
    std::transform(ext.begin(), ext.end(), ext.begin(), [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    if (ext == ".stl") return load_stl_mesh(filepath, out_mesh, err_out);
    if (ext == ".obj") return load_obj_mesh(filepath, out_mesh, err_out);
    if (ext == ".glb" || ext == ".gltf") return load_glb_mesh(filepath, out_mesh, err_out);
    if (ext == ".step" || ext == ".stp") return load_step_bspline_mesh(filepath, out_mesh, err_out);
    if (err_out) *err_out = "未対応の3D形式です (対応: .step/.stp/.stl/.obj/.glb): " + ext;
    return false;
}

std::vector<FullWingPlacement> resolve_full_wing_placements(const FullWingAssemblyConfig& cfg) {
    std::vector<FullWingPlacement> out;
    std::array<double, 3> r_anchor = {0.0, 0.0, 0.0};
    std::array<double, 3> l_anchor = {0.0, 0.0, 0.0};
    double r_prev_deg = 0.0;
    double l_prev_deg = 0.0;

    std::vector<FullWingSectionSpec> all_secs;
    if (!cfg.center.json_path.empty() && fs::exists(cfg.center.json_path)) {
        auto c = cfg.center;
        c.is_center = true;
        if (c.name.empty()) c.name = "中央翼";
        all_secs.push_back(std::move(c));
    }
    for (size_t i = 0; i < cfg.wings.size(); ++i) {
        if (cfg.wings[i].json_path.empty() || !fs::exists(cfg.wings[i].json_path)) continue;
        auto w = cfg.wings[i];
        w.is_center = false;
        if (w.name.empty()) w.name = "第" + std::to_string(i + 1) + "翼";
        all_secs.push_back(std::move(w));
    }

    for (size_t idx = 0; idx < all_secs.size(); ++idx) {
        const auto& sec = all_secs[idx];
        ProjectConfig pc;
        try {
            pc = load_project_json(sec.json_path);
        } catch (...) {
            continue;
        }
        if (pc.wing_span <= 0.0) continue;

        double dih = (cfg.dihedral_mode == DihedralMode::Disabled) ? 0.0 : sec.dihedral_deg;
        bool src_ctr = is_center_wing(pc.wing_type);
        bool src_left = is_left_wing_str(pc.wing_type);

        if (sec.is_center || src_ctr) {
            double half = pc.wing_span * 0.5;
            double dy_h = 0.0, dz_h = 0.0, th_h = 0.0;
            double th0_c = dih;
            if (cfg.dihedral_mode == DihedralMode::Continuous) {
                integrate_linear_angle_arc(half, half, 0.0, dih, dy_h, dz_h, th_h);
                th0_c = 0.0;
            } else {
                double rad = dih * (kPi / 180.0);
                dy_h = half * std::cos(rad);
                dz_h = half * std::sin(rad);
            }
            double left_z = (cfg.dihedral_mode == DihedralMode::Continuous) ? dz_h : -dz_h;

            FullWingPlacement pl;
            pl.panel_id = "C" + std::to_string(idx);
            pl.label = sec.name;
            pl.section_idx = static_cast<int>(idx);
            pl.side = 0;
            pl.mirror_y = false;
            pl.dihedral_deg = dih;
            pl.dihedral_start_deg = th0_c;
            pl.dihedral_mode = cfg.dihedral_mode;
            pl.span = pc.wing_span;
            pl.attach_xyz = {0.0, 0.0, 0.0};
            pl.tip_xyz = {0.0, dy_h, dz_h};
            pl.tip_left_xyz = {0.0, -dy_h, left_z};
            pl.json_path = sec.json_path;
            pl.cfg = std::move(pc);
            out.push_back(std::move(pl));

            r_anchor = {0.0, dy_h, dz_h};
            l_anchor = {0.0, -dy_h, left_z};
            r_prev_deg = dih;
            l_prev_deg = (cfg.dihedral_mode == DihedralMode::Discontinuous) ? -dih : dih;
            continue;
        }

        std::vector<int> sides;
        if (sec.side_mode == WingSideMode::Right) sides = {1};
        else if (sec.side_mode == WingSideMode::Left) sides = {-1};
        else sides = {1, -1};

        for (int side : sides) {
            FullWingPlacement pl;
            pl.panel_id = std::string(side == 1 ? "R" : "L") + std::to_string(idx);
            pl.label = sec.name + (side == 1 ? " (R)" : " (L)");
            pl.section_idx = static_cast<int>(idx);
            pl.side = side;
            pl.dihedral_deg = dih;
            pl.dihedral_mode = cfg.dihedral_mode;
            pl.span = pc.wing_span;
            pl.json_path = sec.json_path;
            pl.cfg = pc;

            if (side == 1) {
                pl.attach_xyz = r_anchor;
                pl.dihedral_start_deg = (cfg.dihedral_mode == DihedralMode::Continuous) ? r_prev_deg : dih;
                double dy = 0.0, dz = 0.0, th = 0.0;
                integrate_linear_angle_arc(pc.wing_span, pc.wing_span, pl.dihedral_start_deg, dih, dy, dz, th);
                pl.tip_xyz = {r_anchor[0], r_anchor[1] + dy, r_anchor[2] + dz};
                // Determine mirror_y from actual local Y sign so Left/Right JSONs always extend outward (+Y)
                double y_mid = pc.y_positions.empty() ? (pc.wing_span * 0.5)
                                                      : 0.5 * (pc.y_positions.front() + pc.y_positions.back());
                pl.mirror_y = (y_mid < 0.0);
                if (sec.side_mode == WingSideMode::Both && src_left) {
                    pl.cfg.wing_type = "Right";
                }
                r_anchor = pl.tip_xyz;
                r_prev_deg = dih;
            } else {
                pl.attach_xyz = l_anchor;
                pl.dihedral_start_deg = (cfg.dihedral_mode == DihedralMode::Continuous) ? l_prev_deg : dih;
                double dy = 0.0, dz = 0.0, th = 0.0;
                integrate_linear_angle_arc(pc.wing_span, pc.wing_span, pl.dihedral_start_deg, dih, dy, dz, th);
                pl.tip_xyz = {l_anchor[0], l_anchor[1] - dy, l_anchor[2] + dz};
                // Always mirror positive-Y local panels to extend outward (-Y) on the Left side
                double y_mid = pc.y_positions.empty() ? (pc.wing_span * 0.5)
                                                      : 0.5 * (pc.y_positions.front() + pc.y_positions.back());
                pl.mirror_y = (y_mid >= 0.0);
                if (sec.side_mode == WingSideMode::Both && src_left) {
                    pl.cfg.wing_type = "Right";
                }
                l_anchor = pl.tip_xyz;
                l_prev_deg = dih;
            }
            out.push_back(std::move(pl));
        }
    }
    return out;
}

FullWing2DAssemblyResult assemble_full_wing_2d(const FullWingAssemblyConfig& cfg) {
    FullWing2DAssemblyResult res;
    res.placements = resolve_full_wing_placements(cfg);

    double min_y = 0.0, max_y = 0.0, max_z = 0.0;
    bool has_yz = false;
    auto track_yz = [&](double y, double z) {
        if (!has_yz) { min_y = max_y = y; max_z = z; has_yz = true; }
        else { min_y = std::min(min_y, y); max_y = std::max(max_y, y); max_z = std::max(max_z, z); }
    };

    for (const auto& pl : res.placements) {
        const auto& pc = pl.cfg;
        if (pc.y_positions.empty()) continue;

        // Joint summary rows
        if (pl.side == 0) {
            res.joints.push_back({pl.label + " (R側)", pl.dihedral_start_deg, pl.dihedral_deg,
                                  0.0, 0.0, pl.tip_xyz[1], pl.tip_xyz[2]});
            res.joints.push_back({pl.label + " (L側)", pl.dihedral_start_deg, pl.dihedral_deg,
                                  0.0, 0.0, pl.tip_left_xyz[1], pl.tip_left_xyz[2]});
            track_yz(0.0, 0.0);
            track_yz(pl.tip_xyz[1], pl.tip_xyz[2]);
            track_yz(pl.tip_left_xyz[1], pl.tip_left_xyz[2]);
        } else {
            res.joints.push_back({pl.label, pl.dihedral_start_deg, pl.dihedral_deg,
                                  pl.attach_xyz[1], pl.attach_xyz[2], pl.tip_xyz[1], pl.tip_xyz[2]});
            track_yz(pl.attach_xyz[1], pl.attach_xyz[2]);
            track_yz(pl.tip_xyz[1], pl.tip_xyz[2]);
        }

        bool ctr = is_center_wing(pc.wing_type);
        double half_span = std::max(ctr ? (pc.wing_span * 0.5) : pc.wing_span, 1.0);
        double y_lo = pc.y_positions.front();
        double y_hi = pc.y_positions.back();

        auto chord_le_te = [&](double y) -> std::pair<double, double> {
            double t = std::clamp(std::abs(y) / half_span, 0.0, 1.0);
            double ch = pc.chord_root * (1.0 - t) + pc.chord_tip * t;
            double sp = pc.spar_pos_root * (1.0 - t) + pc.spar_pos_tip * t;
            return {-ch * (sp / 100.0), ch * (1.0 - sp / 100.0)};
        };

        auto front_pt = [&](double x, double y, double z) -> std::array<double, 2> {
            auto q = transform_point_for_placement({x, y, z}, pl);
            return {q[1], q[2]};
        };
        auto top_pt = [&](double x, double y, double z) -> std::array<double, 2> {
            auto q = transform_point_for_placement({x, y, z}, pl);
            return {q[1], -q[0]};  // LE (+v up), TE (-v down)
        };

        // Sample spanwise stations for smooth curves in Continuous mode
        constexpr int kSamples = 18;
        std::vector<double> ys;
        ys.reserve(kSamples + 1);
        for (int k = 0; k <= kSamples; ++k) {
            ys.push_back(y_lo + (y_hi - y_lo) * (static_cast<double>(k) / kSamples));
        }

        // 1. Top View: Wing outline polygon (LE + TE)
        {
            FullWing2DPoly wp;
            wp.layer = "翼外形";
            wp.fill = {75, 220, 165, 36};
            wp.border = {75, 220, 165, 230};
            wp.width = 1.8f;
            for (double y : ys) {
                auto [le, te] = chord_le_te(y);
                wp.pts.push_back(top_pt(le, y, 0.0));
            }
            for (int k = kSamples; k >= 0; --k) {
                auto [le, te] = chord_le_te(ys[static_cast<size_t>(k)]);
                wp.pts.push_back(top_pt(te, ys[static_cast<size_t>(k)], 0.0));
            }
            res.top.polys.push_back(std::move(wp));
        }

        // 2. Front View: Wing airfoil thickness envelope (approx ±0.065*chord) & Main Spar tube
        {
            FullWing2DPoly fp;
            fp.layer = "翼外形";
            fp.fill = {75, 220, 165, 34};
            fp.border = {75, 220, 165, 220};
            fp.width = 1.6f;
            for (double y : ys) {
                auto [dh, dv] = get_main_spar_dia_at_y(pc, y);
                double rz = std::max((dv > 0.0 ? dv : dh) * 0.55, 18.0);
                fp.pts.push_back(front_pt(0.0, y, rz));
            }
            for (int k = kSamples; k >= 0; --k) {
                double y = ys[static_cast<size_t>(k)];
                auto [dh, dv] = get_main_spar_dia_at_y(pc, y);
                double rz = std::max((dv > 0.0 ? dv : dh) * 0.55, 18.0);
                fp.pts.push_back(front_pt(0.0, y, -rz));
            }
            res.front.polys.push_back(std::move(fp));
        }

        // 3. Main Spar (Front + Top)
        {
            FullWing2DPoly ms_top, ms_front;
            ms_top.layer = ms_front.layer = "主桁";
            ms_top.fill = ms_front.fill = {210, 70, 80, 130};
            ms_top.border = ms_front.border = {245, 95, 105, 235};
            ms_top.width = ms_front.width = 1.3f;
            FullWing2DLine ms_cl_top, ms_cl_front;
            ms_cl_top.layer = ms_cl_front.layer = "主桁";
            ms_cl_top.color = ms_cl_front.color = {255, 110, 120, 230};
            ms_cl_top.width = ms_cl_front.width = 1.2f;
            ms_cl_top.dashed = ms_cl_front.dashed = true;

            for (double y : ys) {
                auto [dh, dv] = get_main_spar_dia_at_y(pc, y);
                double rh = std::max(dh * 0.5, 1.0);
                double rv = std::max((dv > 0.0 ? dv : dh) * 0.5, 1.0);
                ms_top.pts.push_back(top_pt(-rh, y, 0.0));
                ms_front.pts.push_back(front_pt(0.0, y, rv));
                ms_cl_top.pts.push_back(top_pt(0.0, y, 0.0));
                ms_cl_front.pts.push_back(front_pt(0.0, y, 0.0));
            }
            for (int k = kSamples; k >= 0; --k) {
                double y = ys[static_cast<size_t>(k)];
                auto [dh, dv] = get_main_spar_dia_at_y(pc, y);
                double rh = std::max(dh * 0.5, 1.0);
                double rv = std::max((dv > 0.0 ? dv : dh) * 0.5, 1.0);
                ms_top.pts.push_back(top_pt(rh, y, 0.0));
                ms_front.pts.push_back(front_pt(0.0, y, -rv));
            }
            res.top.polys.push_back(std::move(ms_top));
            res.front.polys.push_back(std::move(ms_front));
            res.top.lines.push_back(std::move(ms_cl_top));
            res.front.lines.push_back(std::move(ms_cl_front));
        }

        // 4. Ribs
        for (double yr : pc.y_positions) {
            auto [le, te] = chord_le_te(yr);
            FullWing2DLine rl_top;
            rl_top.layer = "リブ";
            rl_top.color = {135, 155, 185, 130};
            rl_top.width = 1.0f;
            rl_top.pts = {top_pt(le, yr, 0.0), top_pt(te, yr, 0.0)};
            res.top.lines.push_back(std::move(rl_top));

            auto [dh, dv] = get_main_spar_dia_at_y(pc, yr);
            double rz = std::max((dv > 0.0 ? dv : dh) * 0.55, 18.0);
            FullWing2DLine rl_fr;
            rl_fr.layer = "リブ";
            rl_fr.color = {135, 155, 185, 130};
            rl_fr.width = 1.0f;
            rl_fr.pts = {front_pt(0.0, yr, -rz), front_pt(0.0, yr, rz)};
            res.front.lines.push_back(std::move(rl_fr));
        }

        // 5. Rear Spar (+ Cutoff), Connectors, Diagonal Spars, X-Brace
        double s_rad = -pc.base_aoa * (kPi / 180.0);
        double cs = std::cos(s_rad), sn = std::sin(s_rad);
        double rdx0 = pc.rear_spar_dx_root.value_or(0.0);
        double rdx1 = pc.rear_spar_dx_tip.value_or(rdx0);
        double rdy0 = pc.rear_spar_dy_root.value_or(0.0);
        double rdy1 = pc.rear_spar_dy_tip.value_or(rdy0);
        auto rear_xz_at = [&](double y) -> std::pair<double, double> {
            double t = std::clamp(std::abs(y) / half_span, 0.0, 1.0);
            double rdx = rdx0 * (1.0 - t) + rdx1 * t;
            double rdy = rdy0 * (1.0 - t) + rdy1 * t;
            return {rdx * cs - rdy * sn, rdx * sn + rdy * cs};
        };

        if (pc.rear_spar_dia > 0.0 && (std::abs(rdx0) > 1.0 || std::abs(rdx1) > 1.0)) {
            bool co = pc.rear_spar_cutoff_act && pc.rear_spar_main_conn > pc.rear_spar_cutoff_start + 1e-3;
            double ry_lo = co ? (ctr ? std::max(y_lo, -pc.rear_spar_cutoff_start) : y_lo) : y_lo;
            double ry_hi = co ? std::min(y_hi, pc.rear_spar_cutoff_start) : y_hi;
            if (ry_hi > ry_lo + 1e-3) {
                FullWing2DLine rs_top, rs_fr;
                rs_top.layer = rs_fr.layer = "リアスパ";
                rs_top.color = rs_fr.color = {255, 165, 55, 235};
                rs_top.width = rs_fr.width = 2.0f;
                for (int k = 0; k <= kSamples; ++k) {
                    double y = ry_lo + (ry_hi - ry_lo) * (static_cast<double>(k) / kSamples);
                    auto [rx, rz] = rear_xz_at(y);
                    rs_top.pts.push_back(top_pt(rx, y, rz));
                    rs_fr.pts.push_back(front_pt(rx, y, rz));
                }
                res.top.lines.push_back(std::move(rs_top));
                res.front.lines.push_back(std::move(rs_fr));
            }
            if (co) {
                std::vector<double> sides = ctr ? std::vector<double>{1.0, -1.0} : std::vector<double>{1.0};
                for (double sg : sides) {
                    double yc0 = sg * pc.rear_spar_cutoff_start;
                    double yc1 = sg * pc.rear_spar_main_conn;
                    auto [rx0, rz0] = rear_xz_at(yc0);
                    double rm = get_main_spar_dia_at_y(pc, yc1).first * 0.5;
                    double nxz = std::hypot(rx0, rz0);
                    double xc = (nxz > 1e-6) ? (rx0 / nxz * rm) : rm;
                    double zc = (nxz > 1e-6) ? (rz0 / nxz * rm) : 0.0;
                    FullWing2DLine cl_t, cl_f;
                    cl_t.layer = cl_f.layer = "リアスパ";
                    cl_t.color = cl_f.color = {249, 115, 22, 240};
                    cl_t.width = cl_f.width = 2.2f;
                    cl_t.pts = {top_pt(rx0, yc0, rz0), top_pt(xc, yc1, zc)};
                    cl_f.pts = {front_pt(rx0, yc0, rz0), front_pt(xc, yc1, zc)};
                    res.top.lines.push_back(std::move(cl_t));
                    res.front.lines.push_back(std::move(cl_f));
                }
            }

            // Connectors
            for (const auto& ec : get_effective_connectors(pc)) {
                auto [rx, rz] = rear_xz_at(ec.y);
                double rm = get_main_spar_dia_at_y(pc, ec.y).first * 0.5;
                double sgn_r = (rx < 0.0) ? -1.0 : 1.0;
                FullWing2DLine cn_t;
                cn_t.layer = "コネクタ";
                cn_t.color = {34, 211, 238, 235};
                cn_t.width = 2.0f;
                cn_t.pts = {top_pt(sgn_r * rm, ec.y, 0.0), top_pt(rx, ec.y, rz)};
                res.top.lines.push_back(std::move(cn_t));
            }

            // Diagonal Spars
            for (const auto& ds : get_effective_diag_spars(pc)) {
                auto [rx, rz] = rear_xz_at(ds.y_rear);
                double rm = get_main_spar_dia_at_y(pc, ds.y_main).first * 0.5;
                double sgn_r = (rx < 0.0) ? -1.0 : 1.0;
                FullWing2DLine dl_t;
                dl_t.layer = "斜めコネクタ";
                dl_t.color = {167, 139, 250, 240};
                dl_t.width = 2.0f;
                dl_t.pts = {top_pt(sgn_r * rm, ds.y_main, 0.0), top_pt(rx, ds.y_rear, rz)};
                res.top.lines.push_back(std::move(dl_t));
            }

            // X-Brace zones
            for (const auto& z : get_effective_xb_zones(pc)) {
                auto [rx1, rz1] = rear_xz_at(z.start);
                auto [rx2, rz2] = rear_xz_at(z.end);
                double rm1 = get_main_spar_dia_at_y(pc, z.start - z.offset).first * 0.5;
                double rm2 = get_main_spar_dia_at_y(pc, z.end + z.offset).first * 0.5;
                FullWing2DLine x1, x2;
                x1.layer = x2.layer = "Xブレース";
                x1.color = x2.color = {250, 204, 21, 185};
                x1.width = x2.width = 1.1f;
                x1.dashed = x2.dashed = true;
                x1.pts = {top_pt(rm1, z.start - z.offset, 0.0), top_pt(rx2, z.end, rz2)};
                x2.pts = {top_pt(rm2, z.end + z.offset, 0.0), top_pt(rx1, z.start, rz1)};
                res.top.lines.push_back(std::move(x1));
                res.top.lines.push_back(std::move(x2));
            }
        }

        // 6. Joint & Tip Markers
        if (pl.side == 0) {
            res.front.markers.push_back({pl.tip_xyz[1], pl.tip_xyz[2], {251, 191, 36, 255}, pl.label + " R端", "接合部"});
            res.front.markers.push_back({pl.tip_left_xyz[1], pl.tip_left_xyz[2], {251, 191, 36, 255}, pl.label + " L端", "接合部"});
            res.top.markers.push_back({pl.tip_xyz[1], 0.0, {251, 191, 36, 255}, pl.label + " R端", "接合部"});
            res.top.markers.push_back({pl.tip_left_xyz[1], 0.0, {251, 191, 36, 255}, pl.label + " L端", "接合部"});
        } else {
            res.front.markers.push_back({pl.tip_xyz[1], pl.tip_xyz[2], {251, 191, 36, 255}, pl.label, "接合部"});
            res.top.markers.push_back({pl.tip_xyz[1], 0.0, {251, 191, 36, 255}, pl.label, "接合部"});
        }
    }

    res.projected_span_mm = has_yz ? (max_y - min_y) : 0.0;
    res.max_tip_z_mm = has_yz ? max_z : 0.0;
    res.bolt_analysis = analyze_bolts_from_placements(res.placements);

    // Detect mixed Left/Right JSONs in symmetric sections and record auto-fix notes
    bool has_r_src = false, has_l_src = false;
    for (const auto& w : cfg.wings) {
        if (w.json_path.empty() || !fs::exists(w.json_path)) continue;
        try {
            ProjectConfig pc = load_project_json(w.json_path);
            if (is_center_wing(pc.wing_type)) continue;
            if (is_left_wing_str(pc.wing_type)) has_l_src = true;
            else has_r_src = true;
        } catch (...) {}
    }
    if (has_r_src && has_l_src) {
        for (size_t i = 0; i < cfg.wings.size(); ++i) {
            const auto& w = cfg.wings[i];
            if (w.side_mode != WingSideMode::Both || w.json_path.empty() || !fs::exists(w.json_path)) continue;
            try {
                ProjectConfig pc = load_project_json(w.json_path);
                if (is_left_wing_str(pc.wing_type)) {
                    std::string sname = w.name.empty() ? ("第" + std::to_string(i + 1) + "翼") : w.name;
                    res.lr_auto_fixed_notes.push_back(sname + " (" + fs::path(w.json_path).filename().string() +
                                                      ": Left -> 左右対称に自動補正)");
                }
            } catch (...) {}
        }
    }

    // Optional Wingtip Fin 2D projection (Front Y-Z & Top Y-X)
    if (cfg.wingtip_fin.source == WingtipFinSource::Import3D && !cfg.wingtip_fin.model_path.empty()) {
        static std::unordered_map<std::string, Mesh3D> s_fin_mesh_cache;
        auto it = s_fin_mesh_cache.find(cfg.wingtip_fin.model_path);
        std::string ferr;
        if (it == s_fin_mesh_cache.end()) {
            Mesh3D fm;
            if (load_wingtip_3d_mesh(cfg.wingtip_fin.model_path, fm, &ferr)) {
                it = s_fin_mesh_cache.emplace(cfg.wingtip_fin.model_path, std::move(fm)).first;
            } else {
                res.fin_status = "フィン読込エラー: " + ferr;
            }
        }
        if (it != s_fin_mesh_cache.end()) {
            OutermostTipAnchor rt, lt;
            find_outermost_tips(res.placements, rt, lt);
            auto add_fin_2d = [&](const OutermostTipAnchor& anch, bool mirror_l) {
                if (!anch.valid && cfg.wingtip_fin.attach_to_wingtip) return;
                Mesh3D tm = transform_wingtip_fin_mesh(it->second, cfg.wingtip_fin, anch.tip_xyz, anch.dihedral_deg, mirror_l);
                std::vector<std::array<double, 2>> fpts, tpts;
                size_t nv = tm.positions.size() / 3;
                fpts.reserve(nv); tpts.reserve(nv);
                for (size_t i = 0; i < nv; ++i) {
                    double x = tm.positions[i * 3 + 0];
                    double y = tm.positions[i * 3 + 1];
                    double z = tm.positions[i * 3 + 2];
                    fpts.push_back({y, z});
                    tpts.push_back({y, -x});
                    track_yz(y, z);
                }
                FullWing2DPoly fp, tp;
                fp.layer = tp.layer = "翼端フィン";
                fp.fill = tp.fill = {56, 189, 248, 70};
                fp.border = tp.border = {56, 189, 248, 240};
                fp.width = tp.width = 1.8f;
                fp.pts = convex_hull_2d(std::move(fpts));
                tp.pts = convex_hull_2d(std::move(tpts));
                if (fp.pts.size() >= 3) res.front.polys.push_back(std::move(fp));
                if (tp.pts.size() >= 3) res.top.polys.push_back(std::move(tp));
            };
            if (cfg.wingtip_fin.side_mode == WingSideMode::Both || cfg.wingtip_fin.side_mode == WingSideMode::Right) {
                add_fin_2d(rt, false);
            }
            if (cfg.wingtip_fin.side_mode == WingSideMode::Both || cfg.wingtip_fin.side_mode == WingSideMode::Left) {
                add_fin_2d(lt, true);
            }
            res.projected_span_mm = has_yz ? (max_y - min_y) : 0.0;
            res.max_tip_z_mm = has_yz ? max_z : 0.0;
            res.fin_status = "フィン読込済 (" + std::to_string(it->second.indices.size() / 3) + " tris)";
        }
    } else if (cfg.wingtip_fin.source == WingtipFinSource::WingtipGenerator) {
        res.fin_status = "Wing-Tip Generator 連携は未実装です";
    }
    return res;
}

std::vector<ScenePart3D> assemble_full_wing_3d(
    const FullWingAssemblyConfig& cfg,
    std::unordered_map<std::string, std::vector<ScenePart3D>>& local_3d_cache) {
    auto placements = resolve_full_wing_placements(cfg);
    std::vector<ScenePart3D> all_parts;
    RibEngine eng;

    for (const auto& pl : placements) {
        auto it = local_3d_cache.find(pl.json_path);
        if (it == local_3d_cache.end()) {
            std::vector<RibResult> ribs;
            ribs.reserve(pl.cfg.y_positions.size());
            for (size_t i = 0; i < pl.cfg.y_positions.size(); ++i) {
                ribs.push_back(eng.generate_rib_at_y(pl.cfg, pl.cfg.y_positions[i], static_cast<int>(i)));
            }
            it = local_3d_cache.emplace(pl.json_path, build_wing_3d_scene(pl.cfg, ribs)).first;
        }
        for (const auto& pt : it->second) {
            ScenePart3D gpt = pt;
            gpt.name = pl.panel_id + "_" + pt.name;
            gpt.mesh = transform_mesh_for_placement(pt.mesh, pl);
            all_parts.push_back(std::move(gpt));
        }
    }

    // Optional ISO Joint Bolts (bolt head + washer + shank + washer + locknut)
    if (cfg.bolts.show_joint_bolts) {
        auto ba = analyze_bolts_from_placements(placements);
        for (size_t bi = 0; bi < ba.bolts.size(); ++bi) {
            const auto& bm = ba.bolts[bi];
            auto sp = select_iso_bolt(bm.nominal_dia);
            bool head_at_tip = (cfg.bolts.head_side == 1);
            auto p_h = head_at_tip ? bm.p_tip_face : bm.p_root_face;
            auto p_n = head_at_tip ? bm.p_root_face : bm.p_tip_face;
            std::array<double, 3> u = {p_n[0] - p_h[0], p_n[1] - p_h[1], p_n[2] - p_h[2]};
            double ul = std::sqrt(u[0] * u[0] + u[1] * u[1] + u[2] * u[2]);
            if (ul < 1e-3) continue;
            u = {u[0] / ul, u[1] / ul, u[2] / ul};
            auto shift = [&](const std::array<double, 3>& base, double s) -> std::array<double, 3> {
                return {base[0] + u[0] * s, base[1] + u[1] * s, base[2] + u[2] * s};
            };

            auto push_bolt_part = [&](const std::string& suf, Mesh3D&& m, std::array<float, 4> col) {
                if (m.indices.empty()) return;
                ScenePart3D sp3;
                sp3.name = "JointBolt_" + std::to_string(bi) + "_" + suf;
                sp3.mesh = std::move(m);
                sp3.rgba = col;
                sp3.metallic = 0.85f;
                sp3.roughness = 0.25f;
                all_parts.push_back(std::move(sp3));
            };

            std::array<float, 4> bolt_col = bm.misaligned
                                                ? std::array<float, 4>{0.95f, 0.25f, 0.25f, 1.0f}
                                                : std::array<float, 4>{0.78f, 0.82f, 0.88f, 1.0f};
            int head_segs = (cfg.bolts.head_type == 0) ? 6 : 16;
            double head_r = (cfg.bolts.head_type == 0) ? (sp.hex_s / std::sqrt(3.0)) : (sp.hex_s * 0.52);

            // Shank through both end ribs + washers + nut
            push_bolt_part("Shank", build_cylinder_mesh(shift(p_h, -sp.washer_t), shift(p_n, sp.washer_t + sp.nut_h + 2.0), sp.d * 0.5, 12), bolt_col);
            // Head
            push_bolt_part("Head", build_cylinder_mesh(shift(p_h, -sp.washer_t - sp.head_h), shift(p_h, -sp.washer_t), head_r, head_segs), bolt_col);
            // Washers
            push_bolt_part("W1", build_cylinder_mesh(shift(p_h, -sp.washer_t), p_h, sp.washer_od * 0.5, 16), {0.65f, 0.70f, 0.76f, 1.0f});
            push_bolt_part("W2", build_cylinder_mesh(p_n, shift(p_n, sp.washer_t), sp.washer_od * 0.5, 16), {0.65f, 0.70f, 0.76f, 1.0f});
            // Locknut (hex)
            push_bolt_part("Nut", build_cylinder_mesh(shift(p_n, sp.washer_t), shift(p_n, sp.washer_t + sp.nut_h), sp.hex_s / std::sqrt(3.0), 6), {0.60f, 0.68f, 0.78f, 1.0f});
        }
    }

    // Optional Wingtip Fin 3D Model (Import3D)
    if (cfg.wingtip_fin.source == WingtipFinSource::Import3D && !cfg.wingtip_fin.model_path.empty()) {
        Mesh3D fin_raw;
        if (load_wingtip_3d_mesh(cfg.wingtip_fin.model_path, fin_raw, nullptr)) {
            OutermostTipAnchor rt, lt;
            find_outermost_tips(placements, rt, lt);
            auto push_fin_3d = [&](const std::string& name, const OutermostTipAnchor& anch, bool mirror_l) {
                if (!anch.valid && cfg.wingtip_fin.attach_to_wingtip) return;
                ScenePart3D sp3;
                sp3.name = name;
                sp3.mesh = transform_wingtip_fin_mesh(fin_raw, cfg.wingtip_fin, anch.tip_xyz, anch.dihedral_deg, mirror_l);
                sp3.rgba = {0.22f, 0.74f, 0.97f, 1.0f};
                sp3.metallic = 0.2f;
                sp3.roughness = 0.4f;
                all_parts.push_back(std::move(sp3));
            };
            if (cfg.wingtip_fin.side_mode == WingSideMode::Both || cfg.wingtip_fin.side_mode == WingSideMode::Right) {
                push_fin_3d("WingtipFin_R", rt, false);
            }
            if (cfg.wingtip_fin.side_mode == WingSideMode::Both || cfg.wingtip_fin.side_mode == WingSideMode::Left) {
                push_fin_3d("WingtipFin_L", lt, true);
            }
        }
    }

    return all_parts;
}

FullWingWeightResult calculate_full_wing_weights(const FullWingAssemblyConfig& cfg,
                                                 const WeightMaterialProps& mprops) {
    FullWingWeightResult res;
    RibEngine eng;

    auto eval_sec = [&](const FullWingSectionSpec& sec, const std::string& fallback_name, int count) {
        if (sec.json_path.empty() || !fs::exists(sec.json_path)) return;
        ParamStore st;
        if (!st.load_json(sec.json_path)) return;
        ProjectConfig pc;
        try { pc = load_project_json(sec.json_path); } catch (...) { return; }
        std::vector<RibResult> ribs;
        ribs.reserve(pc.y_positions.size());
        for (size_t i = 0; i < pc.y_positions.size(); ++i) {
            ribs.push_back(eng.generate_rib_at_y(pc, pc.y_positions[i], static_cast<int>(i)));
        }
        WeightSummary ws = estimate_wing_weight(pc, st, ribs, mprops);

        FullWingPanelWeightRow row;
        row.section_name = sec.name.empty() ? fallback_name : sec.name;
        row.count = count;
        row.single_g = ws.total_weight_g;
        row.total_g = ws.total_weight_g * count;
        row.area_m2 = ws.wing_area_m2 * count;
        for (const auto& it : ws.items) {
            double wg = it.weight_g * count;
            if (it.category.find("リブ") != std::string::npos || it.name.find("リブ") != std::string::npos) {
                row.ribs_g += wg;
            } else if (it.category.find("桁") != std::string::npos || it.category.find("スパ") != std::string::npos ||
                       it.name.find("桁") != std::string::npos || it.name.find("コネクタ") != std::string::npos ||
                       it.name.find("ブレース") != std::string::npos) {
                row.spars_g += wg;
            } else if (it.category.find("プランク") != std::string::npos || it.category.find("後縁") != std::string::npos ||
                       it.name.find("プランク") != std::string::npos || it.name.find("後縁") != std::string::npos) {
                row.plank_te_g += wg;
            } else {
                row.other_g += wg;
            }
        }
        row.detail = std::move(ws);
        res.total_g += row.total_g;
        res.total_area_m2 += row.area_m2;
        res.total_ribs_g += row.ribs_g;
        res.total_spars_g += row.spars_g;
        res.total_plank_te_g += row.plank_te_g;
        res.total_other_g += row.other_g;
        res.panels.push_back(std::move(row));
    };

    eval_sec(cfg.center, "中央翼", 1);
    for (size_t i = 0; i < cfg.wings.size(); ++i) {
        int mult = (cfg.wings[i].side_mode == WingSideMode::Both) ? 2 : 1;
        eval_sec(cfg.wings[i], "第" + std::to_string(i + 1) + "翼", mult);
    }
    return res;
}

bool save_full_wing_config_json(const std::string& filepath, const FullWingAssemblyConfig& cfg,
                                std::string* err_out) {
    try {
        nlohmann::json j;
        j["dihedral_mode"] = (cfg.dihedral_mode == DihedralMode::Disabled) ? "disabled"
                           : (cfg.dihedral_mode == DihedralMode::Continuous) ? "continuous"
                                                                             : "discontinuous";
        j["show_joint_bolts"] = cfg.bolts.show_joint_bolts;
        j["bolt_head_side"] = (cfg.bolts.head_side == 1) ? "tip" : "root";
        j["bolt_head_type"] = (cfg.bolts.head_type == 1) ? "socket" : "hex";
        j["center"] = {
            {"kind", "center"},
            {"name", cfg.center.name.empty() ? "中央翼 (Center, 任意)" : cfg.center.name},
            {"filepath", cfg.center.json_path},
            {"mode", "center"},
            {"dihedral_deg", cfg.center.dihedral_deg}
        };
        nlohmann::json w_arr = nlohmann::json::array();
        for (size_t i = 0; i < cfg.wings.size(); ++i) {
            const auto& w = cfg.wings[i];
            std::string m = (w.side_mode == WingSideMode::Right) ? "right"
                          : (w.side_mode == WingSideMode::Left)  ? "left"
                                                                 : "both";
            w_arr.push_back({
                {"kind", "wing"},
                {"name", w.name.empty() ? ("第" + std::to_string(i + 1) + "翼") : w.name},
                {"filepath", w.json_path},
                {"mode", m},
                {"dihedral_deg", w.dihedral_deg}
            });
        }
        j["wings"] = std::move(w_arr);
        j["wingtip_fin"] = {
            {"source", static_cast<int>(cfg.wingtip_fin.source)},
            {"model_path", cfg.wingtip_fin.model_path},
            {"side_mode", (cfg.wingtip_fin.side_mode == WingSideMode::Right) ? "right"
                        : (cfg.wingtip_fin.side_mode == WingSideMode::Left)  ? "left" : "both"},
            {"attach_to_wingtip", cfg.wingtip_fin.attach_to_wingtip},
            {"follow_dihedral", cfg.wingtip_fin.follow_dihedral},
            {"uniform_scale", cfg.wingtip_fin.uniform_scale},
            {"scale", {cfg.wingtip_fin.scale[0], cfg.wingtip_fin.scale[1], cfg.wingtip_fin.scale[2]}},
            {"rot_deg", {cfg.wingtip_fin.rot_deg[0], cfg.wingtip_fin.rot_deg[1], cfg.wingtip_fin.rot_deg[2]}},
            {"offset_mm", {cfg.wingtip_fin.offset_mm[0], cfg.wingtip_fin.offset_mm[1], cfg.wingtip_fin.offset_mm[2]}}
        };

        std::ofstream ofs(filepath);
        if (!ofs.is_open()) {
            if (err_out) *err_out = "ファイルを開けませんでした: " + filepath;
            return false;
        }
        ofs << j.dump(2) << "\n";
        return ofs.good();
    } catch (const std::exception& e) {
        if (err_out) *err_out = e.what();
        return false;
    }
}

bool load_full_wing_config_json(const std::string& filepath, FullWingAssemblyConfig& out_cfg,
                                std::string* err_out) {
    try {
        std::ifstream ifs(filepath);
        if (!ifs.is_open()) {
            if (err_out) *err_out = "ファイルを開けませんでした: " + filepath;
            return false;
        }
        nlohmann::json j;
        ifs >> j;

        fs::path base_dir = fs::absolute(fs::path(filepath)).parent_path();
        auto resolve_p = [&](const std::string& fp) -> std::string {
            if (fp.empty()) return "";
            if (fs::exists(fp)) return fp;
            fs::path cand = base_dir / fp;
            return fs::exists(cand) ? cand.string() : fp;
        };

        std::string dm = j.value("dihedral_mode", "discontinuous");
        if (dm == "disabled") out_cfg.dihedral_mode = DihedralMode::Disabled;
        else if (dm == "continuous") out_cfg.dihedral_mode = DihedralMode::Continuous;
        else out_cfg.dihedral_mode = DihedralMode::Discontinuous;

        out_cfg.bolts.show_joint_bolts = j.value("show_joint_bolts", true);
        out_cfg.bolts.head_side = (j.value("bolt_head_side", "root") == "tip") ? 1 : 0;
        out_cfg.bolts.head_type = (j.value("bolt_head_type", "hex") == "socket") ? 1 : 0;

        out_cfg.center = FullWingSectionSpec{true, "中央翼", "", WingSideMode::Center, 0.0};
        if (j.contains("center") && j["center"].is_object()) {
            const auto& c = j["center"];
            out_cfg.center.name = c.value("name", "中央翼");
            out_cfg.center.json_path = resolve_p(c.value("filepath", ""));
            out_cfg.center.dihedral_deg = c.value("dihedral_deg", 0.0);
        }

        out_cfg.wings.clear();
        if (j.contains("wings") && j["wings"].is_array()) {
            size_t idx = 1;
            for (const auto& w : j["wings"]) {
                FullWingSectionSpec sp;
                sp.is_center = false;
                sp.name = w.value("name", "第" + std::to_string(idx) + "翼");
                sp.json_path = resolve_p(w.value("filepath", ""));
                std::string m = w.value("mode", "both");
                sp.side_mode = (m == "right") ? WingSideMode::Right
                             : (m == "left")  ? WingSideMode::Left
                                              : WingSideMode::Both;
                sp.dihedral_deg = w.value("dihedral_deg", 0.0);
                out_cfg.wings.push_back(std::move(sp));
                ++idx;
            }
        }
        out_cfg.wingtip_fin = WingtipFinSpec{};
        if (j.contains("wingtip_fin") && j["wingtip_fin"].is_object()) {
            const auto& f = j["wingtip_fin"];
            out_cfg.wingtip_fin.source = static_cast<WingtipFinSource>(f.value("source", 0));
            out_cfg.wingtip_fin.model_path = resolve_p(f.value("model_path", ""));
            std::string fm = f.value("side_mode", "both");
            out_cfg.wingtip_fin.side_mode = (fm == "right") ? WingSideMode::Right
                                          : (fm == "left")  ? WingSideMode::Left : WingSideMode::Both;
            out_cfg.wingtip_fin.attach_to_wingtip = f.value("attach_to_wingtip", true);
            out_cfg.wingtip_fin.follow_dihedral = f.value("follow_dihedral", true);
            out_cfg.wingtip_fin.uniform_scale = f.value("uniform_scale", true);
            if (f.contains("scale") && f["scale"].is_array() && f["scale"].size() == 3) {
                for (int k = 0; k < 3; ++k) out_cfg.wingtip_fin.scale[k] = f["scale"][k].get<double>();
            }
            if (f.contains("rot_deg") && f["rot_deg"].is_array() && f["rot_deg"].size() == 3) {
                for (int k = 0; k < 3; ++k) out_cfg.wingtip_fin.rot_deg[k] = f["rot_deg"][k].get<double>();
            }
            if (f.contains("offset_mm") && f["offset_mm"].is_array() && f["offset_mm"].size() == 3) {
                for (int k = 0; k < 3; ++k) out_cfg.wingtip_fin.offset_mm[k] = f["offset_mm"][k].get<double>();
            }
        }
        return true;
    } catch (const std::exception& e) {
        if (err_out) *err_out = e.what();
        return false;
    }
}

bool export_full_wing_planform_dxf(const std::string& filepath, const FullWing2DViewPack& top) {
    std::ostringstream d;
    d << std::fixed << std::setprecision(4);
    d << "0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n"
      << "0\nSECTION\n2\nENTITIES\n";

    auto emit_line = [&](const std::string& layer, double x1, double y1, double x2, double y2) {
        std::string lname = "WING";
        if (layer == "主桁") lname = "MAIN_SPAR";
        else if (layer == "リアスパ") lname = "REAR_SPAR";
        else if (layer == "リブ") lname = "RIBS";
        else if (layer == "コネクタ") lname = "CONNECTORS";
        else if (layer == "斜めコネクタ") lname = "DIAG_SPARS";
        else if (layer == "Xブレース") lname = "XBRACE";
        d << "0\nLINE\n8\n" << lname << "\n"
          << "10\n" << x1 << "\n20\n" << y1 << "\n30\n0.0\n"
          << "11\n" << x2 << "\n21\n" << y2 << "\n31\n0.0\n";
    };

    for (const auto& p : top.polys) {
        for (size_t i = 0; i < p.pts.size(); ++i) {
            const auto& a = p.pts[i];
            const auto& b = p.pts[(i + 1) % p.pts.size()];
            emit_line(p.layer, a[0], a[1], b[0], b[1]);
        }
    }
    for (const auto& l : top.lines) {
        for (size_t i = 0; i + 1 < l.pts.size(); ++i) {
            emit_line(l.layer, l.pts[i][0], l.pts[i][1], l.pts[i + 1][0], l.pts[i + 1][1]);
        }
    }
    d << "0\nENDSEC\n0\nEOF\n";

    std::ofstream ofs(filepath);
    if (!ofs.is_open()) return false;
    ofs << d.str();
    return ofs.good();
}

bool export_full_wing_planform_svg(const std::string& filepath, const FullWing2DViewPack& top) {
    double xmin = 1e18, xmax = -1e18, ymin = 1e18, ymax = -1e18;
    auto expand = [&](double x, double y) {
        xmin = std::min(xmin, x); xmax = std::max(xmax, x);
        ymin = std::min(ymin, y); ymax = std::max(ymax, y);
    };
    for (const auto& p : top.polys) for (const auto& q : p.pts) expand(q[0], q[1]);
    for (const auto& l : top.lines) for (const auto& q : l.pts) expand(q[0], q[1]);
    if (xmax <= xmin || ymax <= ymin) return false;

    double pad = 80.0;
    double vw = (xmax - xmin) + 2.0 * pad;
    double vh = (ymax - ymin) + 2.0 * pad;

    std::ostringstream s;
    s << std::fixed << std::setprecision(2);
    s << "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"" << vw << "mm\" height=\"" << vh
      << "mm\" viewBox=\"" << (xmin - pad) << " " << (-ymax - pad) << " " << vw << " " << vh << "\">\n"
      << "<rect x=\"" << (xmin - pad) << "\" y=\"" << (-ymax - pad) << "\" width=\"" << vw
      << "\" height=\"" << vh << "\" fill=\"#0f141c\"/>\n";

    auto rgba_str = [](const std::array<uint8_t, 4>& c) {
        char buf[64];
        std::snprintf(buf, sizeof(buf), "rgba(%u,%u,%u,%.2f)", c[0], c[1], c[2], c[3] / 255.0);
        return std::string(buf);
    };
    for (const auto& p : top.polys) {
        if (p.pts.size() < 3) continue;
        s << "<polygon points=\"";
        for (const auto& q : p.pts) s << q[0] << "," << (-q[1]) << " ";
        s << "\" fill=\"" << rgba_str(p.fill) << "\" stroke=\"" << rgba_str(p.border)
          << "\" stroke-width=\"" << (p.width * 3.0f) << "\"/>\n";
    }
    for (const auto& l : top.lines) {
        if (l.pts.size() < 2) continue;
        s << "<polyline points=\"";
        for (const auto& q : l.pts) s << q[0] << "," << (-q[1]) << " ";
        s << "\" fill=\"none\" stroke=\"" << rgba_str(l.color) << "\" stroke-width=\""
          << (l.width * 3.0f) << "\"";
        if (l.dashed) s << " stroke-dasharray=\"20,12\"";
        s << "/>\n";
    }
    s << "</svg>\n";

    std::ofstream ofs(filepath);
    if (!ofs.is_open()) return false;
    ofs << s.str();
    return ofs.good();
}

std::vector<ScenePart3D> build_full_wing_3d(const std::vector<WingPanelSpec>& panels,
                                            bool mirror_left) {
    FullWingAssemblyConfig cfg;
    cfg.dihedral_mode = DihedralMode::Discontinuous;
    cfg.bolts.show_joint_bolts = false;
    for (size_t i = 0; i < panels.size(); ++i) {
        ProjectConfig pc = load_project_json(panels[i].json_path);
        if (is_center_wing(pc.wing_type)) {
            cfg.center = {true, "中央翼", panels[i].json_path, WingSideMode::Center, 0.0};
        } else {
            cfg.wings.push_back({false, "第" + std::to_string(i + 1) + "翼",
                                 panels[i].json_path,
                                 mirror_left ? WingSideMode::Both : WingSideMode::Right,
                                 panels[i].dihedral_deg});
        }
    }
    std::unordered_map<std::string, std::vector<ScenePart3D>> cache;
    return assemble_full_wing_3d(cfg, cache);
}

}  // namespace winggen
