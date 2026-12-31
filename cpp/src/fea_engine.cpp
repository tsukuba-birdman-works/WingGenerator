#include "winggen/fea_engine.h"
#include "winggen/project.h"

#include <clipper2/clipper.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <map>
#include <sstream>
#include <unordered_map>

namespace winggen {

namespace {

constexpr double kScale = 1e6;

Clipper2Lib::Path64 to_path64(const Poly2D& poly) {
    Clipper2Lib::Path64 p;
    p.reserve(poly.size());
    for (const auto& pt : poly) {
        p.emplace_back(static_cast<int64_t>(std::llround(pt.x * kScale)),
                       static_cast<int64_t>(std::llround(pt.y * kScale)));
    }
    return p;
}

bool point_in_path64(const Vec2& pt, const Clipper2Lib::Path64& path) {
    if (path.size() < 3) return false;
    Clipper2Lib::Point64 p64(static_cast<int64_t>(std::llround(pt.x * kScale)),
                             static_cast<int64_t>(std::llround(pt.y * kScale)));
    auto r = Clipper2Lib::PointInPolygon(p64, path);
    return r != Clipper2Lib::PointInPolygonResult::IsOutside;
}

double min_dist_to_poly(const Vec2& pt, const Poly2D& poly) {
    if (poly.size() < 2) return 1e18;
    double best = 1e18;
    size_t n = poly.size();
    for (size_t i = 0; i < n; ++i) {
        const Vec2& a = poly[i];
        const Vec2& b = poly[(i + 1) % n];
        double vx = b.x - a.x, vy = b.y - a.y;
        double l2 = vx * vx + vy * vy;
        double t = (l2 > 1e-12) ? std::clamp(((pt.x - a.x) * vx + (pt.y - a.y) * vy) / l2, 0.0, 1.0) : 0.0;
        double dx = pt.x - (a.x + t * vx);
        double dy = pt.y - (a.y + t * vy);
        best = std::min(best, std::hypot(dx, dy));
    }
    return best;
}

}  // namespace

FeaResult run_rib_fea_2d(const RibResult& rib, const FeaSettings& cfg) {
    auto t0 = std::chrono::steady_clock::now();
    FeaResult res;

    if (rib.final_rib_mod.size() < 3) {
        res.status = "リブ外形が不正です";
        return res;
    }

    // 1. Solve 2D Aerodynamic Cp distribution
    const Poly2D& aero_poly = !rib.final_rib_orig.empty() ? rib.final_rib_orig : rib.final_rib_mod;
    res.aero = solve_airfoil_aero(aero_poly, cfg.aero);
    if (!res.aero.ok) {
        res.status = "空力 Cp 計算失敗: " + res.aero.note;
        return res;
    }

    // 2. Prepare outer polygon & all holes for fast PointInPolygon
    Clipper2Lib::Path64 outer_p64 = to_path64(rib.final_rib_mod);
    std::vector<Clipper2Lib::Path64> hole_p64s;
    auto add_hole = [&](const Poly2D& h) {
        if (h.size() >= 3) hole_p64s.push_back(to_path64(h));
    };
    for (const auto& th : rib.final_truss_holes) add_hole(th);
    add_hole(rib.hole_m);
    add_hole(rib.hole_r);
    add_hole(rib.hole_f);
    add_hole(rib.hole_f2);
    add_hole(rib.hole_b1);
    add_hole(rib.hole_b2);
    for (const auto& xb : rib.xb_r_active) add_hole(xb);
    for (const auto& dp : rib.diag_poly_pts_list) add_hole(dp);

    auto inside_rib = [&](const Vec2& pt) -> bool {
        if (!point_in_path64(pt, outer_p64)) return false;
        for (const auto& hp : hole_p64s) {
            if (point_in_path64(pt, hp)) return false;
        }
        return true;
    };

    // 3. Build isotropic X-triangulated 2D grid clipped to the rib domain
    double x0, y0, x1, y1;
    poly_bounds(rib.final_rib_mod, x0, y0, x1, y1);
    double h = std::clamp(cfg.mesh_size_mm, 1.0, 40.0);
    int nx = std::max(4, static_cast<int>(std::ceil((x1 - x0) / h)));
    int ny = std::max(4, static_cast<int>(std::ceil((y1 - y0) / h)));
    // Safety cap to prevent OOM on extremely fine mesh settings
    while (nx * ny > 100000) {
        h *= 1.15;
        nx = std::max(4, static_cast<int>(std::ceil((x1 - x0) / h)));
        ny = std::max(4, static_cast<int>(std::ceil((y1 - y0) / h)));
    }

    // Grid corner nodes: [0 .. (nx+1)*(ny+1)-1], cell centers: offset + iy*nx + ix
    int n_corners = (nx + 1) * (ny + 1);
    std::vector<int> grid_to_node(static_cast<size_t>(n_corners + nx * ny), -1);

    auto get_or_add_node = [&](int gid, const Vec2& pt) -> int {
        int& id = grid_to_node[static_cast<size_t>(gid)];
        if (id < 0) {
            id = static_cast<int>(res.nodes.size());
            res.nodes.push_back(pt);
        }
        return id;
    };

    for (int iy = 0; iy < ny; ++iy) {
        for (int ix = 0; ix < nx; ++ix) {
            Vec2 p00{x0 + ix * h,       y0 + iy * h};
            Vec2 p10{x0 + (ix + 1) * h, y0 + iy * h};
            Vec2 p11{x0 + (ix + 1) * h, y0 + (iy + 1) * h};
            Vec2 p01{x0 + ix * h,       y0 + (iy + 1) * h};
            Vec2 pc {x0 + (ix + 0.5) * h, y0 + (iy + 0.5) * h};

            int g00 = iy * (nx + 1) + ix;
            int g10 = iy * (nx + 1) + (ix + 1);
            int g11 = (iy + 1) * (nx + 1) + (ix + 1);
            int g01 = (iy + 1) * (nx + 1) + ix;
            int gc  = n_corners + iy * nx + ix;

            Vec2 tri_pts[4][3] = {
                {p00, p10, pc},
                {p10, p11, pc},
                {p11, p01, pc},
                {p01, p00, pc}
            };
            int tri_gids[4][3] = {
                {g00, g10, gc},
                {g10, g11, gc},
                {g11, g01, gc},
                {g01, g00, gc}
            };

            for (int k = 0; k < 4; ++k) {
                Vec2 cent = (tri_pts[k][0] + tri_pts[k][1] + tri_pts[k][2]) * (1.0 / 3.0);
                if (inside_rib(cent)) {
                    int n0 = get_or_add_node(tri_gids[k][0], tri_pts[k][0]);
                    int n1 = get_or_add_node(tri_gids[k][1], tri_pts[k][1]);
                    int n2 = get_or_add_node(tri_gids[k][2], tri_pts[k][2]);
                    res.tris.push_back({n0, n1, n2});
                }
            }
        }
    }

    int Nn = static_cast<int>(res.nodes.size());
    int Ne = static_cast<int>(res.tris.size());
    if (Nn < 6 || Ne < 4) {
        res.status = "メッシュ生成に失敗しました（メッシュサイズを小さくしてください）";
        return res;
    }

    // 4. Boundary Conditions: fix nodes near main spar hole (and optionally rear spar hole)
    res.node_fixed.assign(static_cast<size_t>(Nn), false);
    int fixed_count = 0;
    double fix_tol = h * 1.15;
    for (int i = 0; i < Nn; ++i) {
        bool fx = false;
        if (cfg.fix_main_spar && !rib.hole_m.empty()) {
            if (min_dist_to_poly(res.nodes[i], rib.hole_m) <= fix_tol) fx = true;
        }
        if (!fx && cfg.fix_rear_spar && !rib.hole_r.empty()) {
            if (min_dist_to_poly(res.nodes[i], rib.hole_r) <= fix_tol) fx = true;
        }
        if (fx) {
            res.node_fixed[i] = true;
            ++fixed_count;
        }
    }
    if (fixed_count < 2) {
        // Fallback: fix 6 nodes closest to main spar center
        std::vector<std::pair<double, int>> d_idx;
        for (int i = 0; i < Nn; ++i) d_idx.push_back({dist(res.nodes[i], rib.c_m), i});
        std::sort(d_idx.begin(), d_idx.end());
        for (int k = 0; k < std::min(6, Nn); ++k) {
            res.node_fixed[d_idx[k].second] = true;
            ++fixed_count;
        }
    }

    // 4b. Keep only edge-connected triangle component(s) anchored to fixed nodes (no pin-hinged/floating triangles)
    {
        std::unordered_map<uint64_t, std::vector<int>> edge_tris;
        edge_tris.reserve(static_cast<size_t>(Ne) * 2);
        for (int e = 0; e < Ne; ++e) {
            const auto& t = res.tris[e];
            int es[3][2] = {{t[0], t[1]}, {t[1], t[2]}, {t[2], t[0]}};
            for (int k = 0; k < 3; ++k) {
                uint64_t key = (static_cast<uint64_t>(std::min(es[k][0], es[k][1])) << 32) |
                               static_cast<uint32_t>(std::max(es[k][0], es[k][1]));
                edge_tris[key].push_back(e);
            }
        }
        std::vector<bool> tri_vis(static_cast<size_t>(Ne), false);
        std::vector<int> tq;
        for (int e = 0; e < Ne; ++e) {
            const auto& t = res.tris[e];
            if (res.node_fixed[t[0]] || res.node_fixed[t[1]] || res.node_fixed[t[2]]) {
                tri_vis[e] = true;
                tq.push_back(e);
            }
        }
        for (size_t qi = 0; qi < tq.size(); ++qi) {
            const auto& t = res.tris[tq[qi]];
            int es[3][2] = {{t[0], t[1]}, {t[1], t[2]}, {t[2], t[0]}};
            for (int k = 0; k < 3; ++k) {
                uint64_t key = (static_cast<uint64_t>(std::min(es[k][0], es[k][1])) << 32) |
                               static_cast<uint32_t>(std::max(es[k][0], es[k][1]));
                for (int nb : edge_tris[key]) {
                    if (!tri_vis[nb]) { tri_vis[nb] = true; tq.push_back(nb); }
                }
            }
        }
        std::vector<int> remap(static_cast<size_t>(Nn), -1);
        std::vector<Vec2> new_nodes;
        std::vector<bool> new_fixed;
        std::vector<std::array<int, 3>> new_tris;
        for (int e = 0; e < Ne; ++e) {
            if (!tri_vis[e]) continue;
            std::array<int, 3> nt{};
            for (int k = 0; k < 3; ++k) {
                int old_i = res.tris[e][k];
                if (remap[old_i] < 0) {
                    remap[old_i] = static_cast<int>(new_nodes.size());
                    new_nodes.push_back(res.nodes[old_i]);
                    new_fixed.push_back(res.node_fixed[old_i]);
                }
                nt[k] = remap[old_i];
            }
            new_tris.push_back(nt);
        }
        res.nodes = std::move(new_nodes);
        res.node_fixed = std::move(new_fixed);
        res.tris = std::move(new_tris);
        Nn = static_cast<int>(res.nodes.size());
        Ne = static_cast<int>(res.tris.size());
    }

    // 5. Find boundary edges (directed edges appearing once) and apply aerodynamic pressure loads
    // Count edge occurrences: undirected key (min, max) -> {a, b, count}
    struct EdgeInfo { int a; int b; int count; };
    std::unordered_map<uint64_t, EdgeInfo> edge_map;
    edge_map.reserve(static_cast<size_t>(Ne) * 2);
    for (const auto& t : res.tris) {
        int e[3][2] = {{t[0], t[1]}, {t[1], t[2]}, {t[2], t[0]}};
        for (int k = 0; k < 3; ++k) {
            int a = e[k][0], b = e[k][1];
            uint64_t key = (static_cast<uint64_t>(std::min(a, b)) << 32) | static_cast<uint32_t>(std::max(a, b));
            auto it = edge_map.find(key);
            if (it == edge_map.end()) edge_map[key] = {a, b, 1};
            else it->second.count++;
        }
    }

    // Chord line for normalized x/c & upper/lower classification
    Vec2 le = rib.chord_le;
    Vec2 te = rib.chord_te;
    double chord = dist(le, te);
    if (chord < 1e-3) {
        le = {x0, 0.5 * (y0 + y1)};
        te = {x1, 0.5 * (y0 + y1)};
        chord = std::max(1.0, x1 - x0);
    }
    Vec2 ch_u = (te - le) * (1.0 / chord);
    Vec2 ch_n{-ch_u.y, ch_u.x};  // upward normal to chord line

    // Build exact camber-line y_camber(x/c) in chord-aligned frame so heavily cambered airfoils
    // (whose lower surface lies ABOVE the straight chord line) classify upper vs lower accurately!
    auto interp_curve = [](const std::vector<double>& xs, const std::vector<double>& ys, double x) -> double {
        if (xs.empty() || ys.empty()) return 0.0;
        x = std::clamp(x, xs.front(), xs.back());
        auto it = std::lower_bound(xs.begin(), xs.end(), x);
        if (it == xs.begin()) return ys.front();
        if (it == xs.end()) return ys.back();
        size_t i1 = static_cast<size_t>(it - xs.begin());
        size_t i0 = i1 - 1;
        double dx = xs[i1] - xs[i0];
        double t = (dx > 1e-12) ? (x - xs[i0]) / dx : 0.0;
        return ys[i0] * (1.0 - t) + ys[i1] * t;
    };
    bool has_camber = (!res.aero.foil_xc_upper.empty() && !res.aero.foil_xc_lower.empty());

    int Ndof = Nn * 2;
    std::vector<double> F(static_cast<size_t>(Ndof), 0.0);
    double total_fy = 0.0;
    double outer_tol = h * 1.15;

    for (const auto& kv : edge_map) {
        if (kv.second.count != 1) continue;
        int a = kv.second.a, b = kv.second.b;
        Vec2 pa = res.nodes[a], pb = res.nodes[b];
        Vec2 mid = (pa + pb) * 0.5;
        // Only load outer airfoil boundary edges (not internal truss/spar hole edges)
        if (min_dist_to_poly(mid, rib.final_rib_mod) > outer_tol) continue;

        double ex = pb.x - pa.x, ey = pb.y - pa.y;
        double elen = std::hypot(ex, ey);
        if (elen < 1e-6) continue;
        // For CCW triangle (a, b, c), outward normal is (ey, -ex) / elen
        double nx_out = ey / elen;
        double ny_out = -ex / elen;

        Vec2 rel = mid - le;
        double xc = std::clamp((rel.x * ch_u.x + rel.y * ch_u.y) / chord, 0.0, 1.0);
        double yc_norm = (rel.x * ch_n.x + rel.y * ch_n.y) / chord;

        // Classify upper vs lower using outward normal first, falling back to exact camber line
        double n_dot_up = nx_out * ch_n.x + ny_out * ch_n.y;
        bool is_upper = true;
        if (std::abs(n_dot_up) > 0.25) {
            is_upper = (n_dot_up > 0.0);
        } else if (has_camber) {
            double y_cam = 0.5 * (interp_curve(res.aero.foil_xc_upper, res.aero.foil_yc_upper, xc) +
                                  interp_curve(res.aero.foil_xc_lower, res.aero.foil_yc_lower, xc));
            is_upper = (yc_norm >= y_cam);
        } else {
            is_upper = (yc_norm >= 0.0);
        }

        // Pressure p in Pa = N/m^2 = 1e-6 N/mm^2; positive pressure pushes INWARD (-n_out)
        double p_pa = interpolate_aero_pressure_pa(res.aero, xc, is_upper);
        double p_mpa = p_pa * 1e-6;
        double f_mag = -p_mpa * elen * cfg.rib_spacing_mm;  // N on this edge
        double fx = f_mag * nx_out;
        double fy = f_mag * ny_out;

        F[a * 2 + 0] += 0.5 * fx;
        F[a * 2 + 1] += 0.5 * fy;
        F[b * 2 + 0] += 0.5 * fx;
        F[b * 2 + 1] += 0.5 * fy;
        total_fy += fy;
        if (std::hypot(fx, fy) > 1e-4) {
            res.aero_load_arrows.push_back({mid, {fx, fy}});
        }
    }
    res.total_lift_n = total_fy;
    res.nodal_loads_n.resize(static_cast<size_t>(Nn));
    for (int i = 0; i < Nn; ++i) {
        res.nodal_loads_n[static_cast<size_t>(i)] = {F[i * 2 + 0], F[i * 2 + 1]};
    }

    // Optional external CalculiX (ccx) solver path
    std::string ccx_exe = cfg.use_calculix ? resolve_ccx_executable() : std::string{};
    if (cfg.use_calculix && !ccx_exe.empty()) {
        namespace fs = std::filesystem;
        auto now_ns = std::chrono::steady_clock::now().time_since_epoch().count();
        fs::path tmp_dir = fs::temp_directory_path() / ("wg_ccx_" + std::to_string(now_ns));
        std::error_code ec;
        if (fs::create_directories(tmp_dir, ec) && !ec) {
            struct CleanupGuard {
                fs::path dir;
                ~CleanupGuard() { std::error_code e; fs::remove_all(dir, e); }
            } guard{tmp_dir};

            // Temporarily mark ok=true so export_fea_calculix_inp writes the full mesh + loads
            res.ok = true;
            fs::path inp_path = tmp_dir / "job.inp";
            if (export_fea_calculix_inp(inp_path.string(), res, cfg)) {
#ifdef _WIN32
                std::string cmd = "cd /d \"" + tmp_dir.string() + "\" && \"" + ccx_exe + "\" -i job > ccx.log 2>&1";
#elif defined(__APPLE__)
                std::string cmd = "cd \"" + tmp_dir.string() + "\" && \"" + ccx_exe + "\" -i job > ccx.log 2>&1";
#else
                std::string cmd = "cd \"" + tmp_dir.string() + "\" && timeout 30 \"" + ccx_exe + "\" -i job > ccx.log 2>&1";
#endif
                int rc = std::system(cmd.c_str());
                fs::path frd_path = tmp_dir / "job.frd";
                if (rc == 0 && fs::exists(frd_path)) {
                    // Parse CalculiX ASCII .frd for DISP and STRESS blocks
                    std::vector<Vec2> ccx_disp(static_cast<size_t>(Nn), {0.0, 0.0});
                    std::vector<double> ccx_vm(static_cast<size_t>(Nn), 0.0);
                    bool got_disp = false, got_stress = false;
                    enum class Block { None, Disp, Stress };
                    Block cur_blk = Block::None;

                    std::ifstream ffrd(frd_path);
                    std::string line;
                    auto parse_f12 = [](const std::string& ln, size_t pos) -> double {
                        if (pos >= ln.size()) return 0.0;
                        return std::strtod(ln.substr(pos, std::min<size_t>(12, ln.size() - pos)).c_str(), nullptr);
                    };
                    while (std::getline(ffrd, line)) {
                        if (line.rfind(" -4  DISP", 0) == 0) { cur_blk = Block::Disp; continue; }
                        if (line.rfind(" -4  STRESS", 0) == 0) { cur_blk = Block::Stress; continue; }
                        if (line.rfind(" -3", 0) == 0) { cur_blk = Block::None; continue; }
                        if (cur_blk != Block::None && line.rfind(" -1", 0) == 0 && line.size() >= 37) {
                            int nid = std::atoi(line.substr(3, 10).c_str()) - 1;
                            if (nid >= 0 && nid < Nn) {
                                if (cur_blk == Block::Disp) {
                                    double ux = parse_f12(line, 13);
                                    double uy = parse_f12(line, 25);
                                    ccx_disp[static_cast<size_t>(nid)] = {ux, uy};
                                    got_disp = true;
                                } else if (cur_blk == Block::Stress && line.size() >= 61) {
                                    double sxx = parse_f12(line, 13);
                                    double syy = parse_f12(line, 25);
                                    double szz = parse_f12(line, 37);
                                    double sxy = parse_f12(line, 49);
                                    double vm2 = 0.5 * ((sxx - syy) * (sxx - syy) +
                                                        (syy - szz) * (syy - szz) +
                                                        (szz - sxx) * (szz - sxx) +
                                                        6.0 * sxy * sxy);
                                    ccx_vm[static_cast<size_t>(nid)] = std::sqrt(std::max(0.0, vm2));
                                    got_stress = true;
                                }
                            }
                        }
                    }

                    if (got_disp && got_stress) {
                        res.disp_mm = std::move(ccx_disp);
                        res.node_vm_mpa = std::move(ccx_vm);
                        res.elem_vm_mpa.assign(static_cast<size_t>(Ne), 0.0);
                        res.max_disp_mm = 0.0;
                        res.max_vm_mpa = 0.0;
                        for (int i = 0; i < Nn; ++i) {
                            res.max_disp_mm = std::max(res.max_disp_mm, norm(res.disp_mm[static_cast<size_t>(i)]));
                            if (res.node_vm_mpa[static_cast<size_t>(i)] > res.max_vm_mpa) {
                                res.max_vm_mpa = res.node_vm_mpa[static_cast<size_t>(i)];
                                res.max_stress_pt = res.nodes[static_cast<size_t>(i)];
                            }
                        }
                        for (int e = 0; e < Ne; ++e) {
                            const auto& t = res.tris[static_cast<size_t>(e)];
                            res.elem_vm_mpa[static_cast<size_t>(e)] =
                                (res.node_vm_mpa[t[0]] + res.node_vm_mpa[t[1]] + res.node_vm_mpa[t[2]]) / 3.0;
                        }
                        res.min_safety_factor = (res.max_vm_mpa > 1e-9) ? (cfg.sigma_yield_mpa / res.max_vm_mpa) : 999.0;
                        auto t1 = std::chrono::steady_clock::now();
                        res.solve_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
                        res.solver_name = "CalculiX (ccx)";
                        res.ok = true;
                        res.status = "CalculiX (ccx) 解析完了 (" + std::to_string(Nn) + " nodes, " +
                                     std::to_string(Ne) + " tris)";
                        return res;
                    }
                }
            }
            res.ok = false;
        }
    }

    // 6. Assemble Sparse Global Stiffness Matrix K (2D Plane-Stress CST)
    double E = std::max(0.1, cfg.e_foam_mpa);
    double nu = std::clamp(cfg.nu_foam, 0.01, 0.48);
    double coef = E / (1.0 - nu * nu);
    double D[3][3] = {
        {coef,      coef * nu, 0.0},
        {coef * nu, coef,      0.0},
        {0.0,       0.0,       coef * 0.5 * (1.0 - nu)}
    };

    std::vector<std::map<int, double>> K_rows(static_cast<size_t>(Ndof));
    double thick = std::max(0.1, cfg.rib_thick_mm);

    for (const auto& t : res.tris) {
        const Vec2& p0 = res.nodes[t[0]];
        const Vec2& p1 = res.nodes[t[1]];
        const Vec2& p2 = res.nodes[t[2]];

        double twoA = (p1.x - p0.x) * (p2.y - p0.y) - (p2.x - p0.x) * (p1.y - p0.y);
        double area = 0.5 * std::abs(twoA);
        if (area < 1e-8) continue;

        double inv2A = 1.0 / twoA;
        double b0 = (p1.y - p2.y) * inv2A, c0 = (p2.x - p1.x) * inv2A;
        double b1 = (p2.y - p0.y) * inv2A, c1 = (p0.x - p2.x) * inv2A;
        double b2 = (p0.y - p1.y) * inv2A, c2 = (p1.x - p0.x) * inv2A;

        double B[3][6] = {
            {b0, 0.0, b1, 0.0, b2, 0.0},
            {0.0, c0, 0.0, c1, 0.0, c2},
            {c0, b0, c1, b1, c2, b2}
        };

        // DB = D * B (3x6)
        double DB[3][6] = {};
        for (int r = 0; r < 3; ++r) {
            for (int c = 0; c < 6; ++c) {
                DB[r][c] = D[r][0] * B[0][c] + D[r][1] * B[1][c] + D[r][2] * B[2][c];
            }
        }

        int dofs[6] = {t[0] * 2, t[0] * 2 + 1, t[1] * 2, t[1] * 2 + 1, t[2] * 2, t[2] * 2 + 1};
        double scale = thick * area;
        for (int i = 0; i < 6; ++i) {
            for (int j = 0; j < 6; ++j) {
                double ke = scale * (B[0][i] * DB[0][j] + B[1][i] * DB[1][j] + B[2][i] * DB[2][j]);
                K_rows[dofs[i]][dofs[j]] += ke;
            }
        }
    }

    // Apply Dirichlet boundary conditions (row/col zeroing + diag = 1)
    for (int i = 0; i < Nn; ++i) {
        if (!res.node_fixed[i]) continue;
        for (int d = 0; d < 2; ++d) {
            int dof = i * 2 + d;
            F[dof] = 0.0;
            for (const auto& kv : K_rows[dof]) {
                if (kv.first != dof) {
                    K_rows[kv.first].erase(dof);
                }
            }
            K_rows[dof].clear();
            K_rows[dof][dof] = 1.0;
        }
    }

    // Convert to CSR for ultra-fast PCG MatVec
    std::vector<int> row_ptr(static_cast<size_t>(Ndof) + 1, 0);
    std::vector<int> col_idx;
    std::vector<double> vals;
    std::vector<double> inv_diag(static_cast<size_t>(Ndof), 1.0);
    for (int r = 0; r < Ndof; ++r) {
        row_ptr[r] = static_cast<int>(vals.size());
        for (const auto& kv : K_rows[r]) {
            col_idx.push_back(kv.first);
            vals.push_back(kv.second);
            if (kv.first == r && std::abs(kv.second) > 1e-12) {
                inv_diag[r] = 1.0 / kv.second;
            }
        }
    }
    row_ptr[Ndof] = static_cast<int>(vals.size());

    // 7. Jacobi-Preconditioned Conjugate Gradient (PCG)
    std::vector<double> u(static_cast<size_t>(Ndof), 0.0);
    std::vector<double> r_vec = F;
    std::vector<double> z_vec(static_cast<size_t>(Ndof), 0.0);
    std::vector<double> p_vec(static_cast<size_t>(Ndof), 0.0);
    std::vector<double> Ap(static_cast<size_t>(Ndof), 0.0);

    double rz_old = 0.0, f_norm = 0.0;
    for (int i = 0; i < Ndof; ++i) {
        z_vec[i] = inv_diag[i] * r_vec[i];
        p_vec[i] = z_vec[i];
        rz_old += r_vec[i] * z_vec[i];
        f_norm += F[i] * F[i];
    }
    f_norm = std::sqrt(f_norm);

    int max_iter = std::min(6000, Ndof * 2 + 200);
    int iter = 0;
    if (f_norm > 1e-12) {
        for (; iter < max_iter; ++iter) {
            double pAp = 0.0;
            for (int r = 0; r < Ndof; ++r) {
                double sum = 0.0;
                for (int k = row_ptr[r]; k < row_ptr[r + 1]; ++k) {
                    sum += vals[k] * p_vec[col_idx[k]];
                }
                Ap[r] = sum;
                pAp += p_vec[r] * sum;
            }
            if (pAp <= 1e-20) break;
            double alpha = rz_old / pAp;
            double r_norm2 = 0.0, rz_new = 0.0;
            for (int i = 0; i < Ndof; ++i) {
                u[i] += alpha * p_vec[i];
                r_vec[i] -= alpha * Ap[i];
                r_norm2 += r_vec[i] * r_vec[i];
                z_vec[i] = inv_diag[i] * r_vec[i];
                rz_new += r_vec[i] * z_vec[i];
            }
            if (std::sqrt(r_norm2) <= 1e-7 * f_norm) { ++iter; break; }
            double beta = (std::abs(rz_old) > 1e-24) ? (rz_new / rz_old) : 0.0;
            for (int i = 0; i < Ndof; ++i) {
                p_vec[i] = z_vec[i] + beta * p_vec[i];
            }
            rz_old = rz_new;
        }
    }
    res.pcg_iters = iter;

    // 8. Post-process displacements & Von Mises stress
    res.disp_mm.resize(static_cast<size_t>(Nn));
    for (int i = 0; i < Nn; ++i) {
        res.disp_mm[i] = {u[i * 2], u[i * 2 + 1]};
        res.max_disp_mm = std::max(res.max_disp_mm, std::hypot(u[i * 2], u[i * 2 + 1]));
    }

    res.elem_vm_mpa.resize(static_cast<size_t>(Ne), 0.0);
    res.node_vm_mpa.assign(static_cast<size_t>(Nn), 0.0);
    std::vector<int> node_cnt(static_cast<size_t>(Nn), 0);

    for (int e = 0; e < Ne; ++e) {
        const auto& t = res.tris[e];
        const Vec2& p0 = res.nodes[t[0]];
        const Vec2& p1 = res.nodes[t[1]];
        const Vec2& p2 = res.nodes[t[2]];
        double twoA = (p1.x - p0.x) * (p2.y - p0.y) - (p2.x - p0.x) * (p1.y - p0.y);
        if (std::abs(twoA) < 1e-8) continue;
        double inv2A = 1.0 / twoA;
        double b0 = (p1.y - p2.y) * inv2A, c0 = (p2.x - p1.x) * inv2A;
        double b1 = (p2.y - p0.y) * inv2A, c1 = (p0.x - p2.x) * inv2A;
        double b2 = (p0.y - p1.y) * inv2A, c2 = (p1.x - p0.x) * inv2A;

        double ux0 = u[t[0] * 2], uy0 = u[t[0] * 2 + 1];
        double ux1 = u[t[1] * 2], uy1 = u[t[1] * 2 + 1];
        double ux2 = u[t[2] * 2], uy2 = u[t[2] * 2 + 1];

        double exx = b0 * ux0 + b1 * ux1 + b2 * ux2;
        double eyy = c0 * uy0 + c1 * uy1 + c2 * uy2;
        double gxy = c0 * ux0 + b0 * uy0 + c1 * ux1 + b1 * uy1 + c2 * ux2 + b2 * uy2;

        double sxx = D[0][0] * exx + D[0][1] * eyy;
        double syy = D[1][0] * exx + D[1][1] * eyy;
        double txy = D[2][2] * gxy;
        double vm = std::sqrt(std::max(0.0, sxx * sxx - sxx * syy + syy * syy + 3.0 * txy * txy));
        res.elem_vm_mpa[e] = vm;
        if (vm > res.max_vm_mpa) {
            res.max_vm_mpa = vm;
            res.max_stress_pt = (p0 + p1 + p2) * (1.0 / 3.0);
        }
        for (int k = 0; k < 3; ++k) {
            res.node_vm_mpa[t[k]] += vm;
            node_cnt[t[k]]++;
        }
    }
    for (int i = 0; i < Nn; ++i) {
        if (node_cnt[i] > 0) res.node_vm_mpa[i] /= static_cast<double>(node_cnt[i]);
    }
    res.min_safety_factor = (res.max_vm_mpa > 1e-9) ? (cfg.sigma_yield_mpa / res.max_vm_mpa) : 999.0;

    auto t1 = std::chrono::steady_clock::now();
    res.solve_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
    res.solver_name = "Built-in C++ FEM";
    res.ok = true;
    res.status = "内蔵FEM解析完了 (" + std::to_string(Nn) + " nodes, " + std::to_string(Ne) + " tris, " +
                 std::to_string(res.pcg_iters) + " PCG iters)";
    return res;
}

bool export_fea_calculix_inp(const std::string& filepath,
                             const FeaResult& res,
                             const FeaSettings& cfg) {
    if (!res.ok) return false;
    std::ofstream ofs(filepath);
    if (!ofs) return false;
    ofs << std::fixed << std::setprecision(4);
    ofs << "** WingGenerator C++20 CalculiX / Abaqus 2D Plane-Stress Rib FEA Input\n";
    ofs << "*NODE, NSET=NALL\n";
    for (size_t i = 0; i < res.nodes.size(); ++i) {
        ofs << (i + 1) << ", " << res.nodes[i].x << ", " << res.nodes[i].y << ", 0.0\n";
    }
    ofs << "*ELEMENT, TYPE=CPS3, ELSET=EALL\n";
    for (size_t e = 0; e < res.tris.size(); ++e) {
        ofs << (e + 1) << ", " << (res.tris[e][0] + 1) << ", "
            << (res.tris[e][1] + 1) << ", " << (res.tris[e][2] + 1) << "\n";
    }
    ofs << "*MATERIAL, NAME=FOAM\n*ELASTIC\n" << cfg.e_foam_mpa << ", " << cfg.nu_foam << "\n";
    ofs << "*SOLID SECTION, ELSET=EALL, MATERIAL=FOAM\n" << cfg.rib_thick_mm << "\n";
    ofs << "*NSET, NSET=NFIX\n";
    for (size_t i = 0; i < res.node_fixed.size(); ++i) {
        if (res.node_fixed[i]) ofs << (i + 1) << "\n";
    }
    ofs << "*BOUNDARY\nNFIX, 1, 2, 0.0\n";
    ofs << "*STEP\n*STATIC\n";
    if (res.nodal_loads_n.size() == res.nodes.size()) {
        ofs << "*CLOAD\n";
        ofs << std::setprecision(6);
        for (size_t i = 0; i < res.nodal_loads_n.size(); ++i) {
            if (i < res.node_fixed.size() && res.node_fixed[i]) continue;
            const auto& f = res.nodal_loads_n[i];
            if (std::abs(f.x) > 1e-8) ofs << (i + 1) << ", 1, " << f.x << "\n";
            if (std::abs(f.y) > 1e-8) ofs << (i + 1) << ", 2, " << f.y << "\n";
        }
    }
    ofs << "*NODE FILE\nU\n*EL FILE\nS\n*END STEP\n";
    return ofs.good();
}

}  // namespace winggen
