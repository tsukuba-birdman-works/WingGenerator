#include "winggen/foam_engine.h"

#include <algorithm>
#include <cmath>
#include <fstream>
#include <iomanip>
#include <limits>
#include <sstream>

namespace winggen {

namespace {

constexpr double kPi = 3.14159265358979323846;

double path_length(const Poly2D& pts) {
    if (pts.size() < 2) return 0.0;
    double sum = 0.0;
    for (size_t i = 1; i < pts.size(); ++i) sum += dist(pts[i - 1], pts[i]);
    return sum;
}

Poly2D chain_paths(std::vector<Poly2D> paths) {
    paths.erase(std::remove_if(paths.begin(), paths.end(),
                               [](const Poly2D& p) { return p.empty(); }),
                paths.end());
    if (paths.empty()) return {};

    Poly2D chained = std::move(paths.front());
    paths.erase(paths.begin());

    while (!paths.empty()) {
        Vec2 end_pt = chained.back();
        size_t best_i = 0;
        bool best_rev = false;
        double best_d = std::numeric_limits<double>::infinity();
        for (size_t i = 0; i < paths.size(); ++i) {
            double ds = dist(paths[i].front(), end_pt);
            double de = dist(paths[i].back(), end_pt);
            if (ds < best_d) { best_d = ds; best_i = i; best_rev = false; }
            if (de < best_d) { best_d = de; best_i = i; best_rev = true; }
        }
        Poly2D bp = std::move(paths[best_i]);
        paths.erase(paths.begin() + static_cast<ptrdiff_t>(best_i));
        if (best_rev) std::reverse(bp.begin(), bp.end());
        chained.insert(chained.end(), bp.begin(), bp.end());
    }

    Poly2D cleaned;
    cleaned.reserve(chained.size());
    cleaned.push_back(chained.front());
    for (size_t i = 1; i < chained.size(); ++i) {
        if (dist(chained[i], cleaned.back()) > 1e-4) cleaned.push_back(chained[i]);
    }
    return cleaned;
}

Poly2D smooth_polyline(const Poly2D& pts, bool is_closed) {
    if (pts.size() < 5) return pts;
    Poly2D out = pts;
    size_t n = pts.size();
    for (int iter = 0; iter < 2; ++iter) {
        Poly2D tmp = out;
        for (size_t i = 1; i + 1 < n; ++i) {
            tmp[i] = out[i - 1] * 0.25 + out[i] * 0.5 + out[i + 1] * 0.25;
        }
        if (is_closed && n >= 4) {
            Vec2 end_avg = out[n - 2] * 0.25 + out[0] * 0.5 + out[1] * 0.25;
            tmp[0] = end_avg;
            tmp[n - 1] = end_avg;
        }
        out = std::move(tmp);
    }
    return out;
}

Poly2D shift_closed_path(const Poly2D& pts, double shift_pct) {
    if (pts.size() < 4 || std::abs(shift_pct) < 1e-6) return pts;
    bool closed = (dist(pts.front(), pts.back()) < 1e-2);
    Poly2D core = closed ? Poly2D(pts.begin(), pts.end() - 1) : pts;
    if (core.size() < 3) return pts;
    int n = static_cast<int>(core.size());
    int shift = static_cast<int>(std::llround((shift_pct / 100.0) * n)) % n;
    if (shift < 0) shift += n;
    Poly2D out;
    out.reserve(core.size() + 1);
    for (int i = 0; i < n; ++i) {
        out.push_back(core[static_cast<size_t>((i + shift) % n)]);
    }
    if (closed) out.push_back(out.front());
    return out;
}

// Feature-synchronized resampling matching Python core/foam_engine.py:_resample_pair_synchronized
std::pair<Poly2D, Poly2D> resample_pair_synchronized(const Poly2D& pts1, const Poly2D& pts2,
                                                     double target_pitch = 0.5, bool smooth = false) {
    if (pts1.size() < 2 || pts2.size() < 2) return {pts1, pts2};

    bool is_closed_1 = (dist(pts1.front(), pts1.back()) < 1e-3);
    bool is_closed_2 = (dist(pts2.front(), pts2.back()) < 1e-3);
    bool is_closed = is_closed_1 && is_closed_2;

    auto extract_features = [&](const Poly2D& pts) -> std::vector<size_t> {
        std::vector<size_t> feats = {0};
        for (size_t i = 1; i + 1 < pts.size(); ++i) {
            // Walk past any near-duplicate vertices so zero-length segments never hide sharp corners
            size_t ip = i - 1;
            while (ip > 0 && dist(pts[i], pts[ip]) <= 1e-5) --ip;
            size_t in = i + 1;
            while (in + 1 < pts.size() && dist(pts[in], pts[i]) <= 1e-5) ++in;
            Vec2 v1 = pts[i] - pts[ip];
            Vec2 v2 = pts[in] - pts[i];
            double n1 = norm(v1), n2 = norm(v2);
            if (n1 > 1e-5 && n2 > 1e-5) {
                double cos_th = std::clamp(dot(v1, v2) / (n1 * n2), -1.0, 1.0);
                if (std::acos(cos_th) >= 0.7) feats.push_back(i);
            }
        }
        if (!is_closed && pts.size() > 6) {
            size_t min_x_i = 0;
            for (size_t i = 1; i < pts.size(); ++i) {
                if (pts[i].x < pts[min_x_i].x) min_x_i = i;
            }
            if (min_x_i > 2 && min_x_i + 3 < pts.size()) {
                bool near_f = false;
                for (size_t f : feats) {
                    if (std::abs(static_cast<long long>(min_x_i) - static_cast<long long>(f)) <= 2) {
                        near_f = true; break;
                    }
                }
                if (!near_f) feats.push_back(min_x_i);
            }
        }
        feats.push_back(pts.size() - 1);
        std::sort(feats.begin(), feats.end());
        feats.erase(std::unique(feats.begin(), feats.end()), feats.end());
        return feats;
    };

    auto cum_norm = [](const Poly2D& pts) {
        std::vector<double> d(pts.size(), 0.0);
        for (size_t i = 1; i < pts.size(); ++i) d[i] = d[i - 1] + dist(pts[i - 1], pts[i]);
        double tot = (d.back() > 1e-6) ? d.back() : 1.0;
        for (double& v : d) v /= tot;
        return d;
    };

    auto f1 = extract_features(pts1);
    auto f2 = extract_features(pts2);
    auto s1 = cum_norm(pts1);
    auto s2 = cum_norm(pts2);

    std::vector<std::pair<size_t, size_t>> matched = {{0, 0}, {pts1.size() - 1, pts2.size() - 1}};
    bool exact_match = (f1.size() == f2.size());
    if (exact_match) {
        for (size_t k = 0; k < f1.size(); ++k) {
            if (std::abs(s1[f1[k]] - s2[f2[k]]) >= 0.20) { exact_match = false; break; }
        }
    }
    if (exact_match) {
        for (size_t k = 0; k < f1.size(); ++k) matched.emplace_back(f1[k], f2[k]);
    } else {
        std::vector<bool> used2(pts2.size(), false);
        for (size_t idx1 : f1) {
            if (idx1 == 0 || idx1 == pts1.size() - 1) continue;
            double pos1 = s1[idx1];
            size_t best2 = 0;
            double best_diff = 1e18;
            bool found = false;
            for (size_t idx2 : f2) {
                if (idx2 == 0 || idx2 == pts2.size() - 1 || used2[idx2]) continue;
                double df = std::abs(s2[idx2] - pos1);
                if (df < best_diff) { best_diff = df; best2 = idx2; found = true; }
            }
            if (found && best_diff < 0.08) {
                matched.emplace_back(idx1, best2);
                used2[best2] = true;
            } else {
                size_t best_i2 = 0;
                double bd = 1e18;
                for (size_t j = 0; j < s2.size(); ++j) {
                    double df = std::abs(s2[j] - pos1);
                    if (df < bd) { bd = df; best_i2 = j; }
                }
                matched.emplace_back(idx1, best_i2);
            }
        }
        for (size_t idx2 : f2) {
            if (idx2 == 0 || idx2 == pts2.size() - 1 || used2[idx2]) continue;
            double pos2 = s2[idx2];
            size_t best_i1 = 0;
            double bd = 1e18;
            for (size_t j = 0; j < s1.size(); ++j) {
                double df = std::abs(s1[j] - pos2);
                if (df < bd) { bd = df; best_i1 = j; }
            }
            matched.emplace_back(best_i1, idx2);
        }
    }

    std::sort(matched.begin(), matched.end());
    matched.erase(std::unique(matched.begin(), matched.end()), matched.end());
    std::vector<std::pair<size_t, size_t>> clean = {matched.front()};
    for (size_t i = 1; i < matched.size(); ++i) {
        if (matched[i].first > clean.back().first && matched[i].second > clean.back().second) {
            clean.push_back(matched[i]);
        }
    }
    if (clean.back() != std::make_pair(pts1.size() - 1, pts2.size() - 1)) {
        clean.emplace_back(pts1.size() - 1, pts2.size() - 1);
    }

    auto interp_seg = [&](const Poly2D& seg, int n_pts) -> Poly2D {
        if (seg.size() < 2) return Poly2D(static_cast<size_t>(n_pts), seg.front());
        std::vector<double> ds(seg.size(), 0.0), xs(seg.size()), ys(seg.size());
        xs[0] = seg[0].x; ys[0] = seg[0].y;
        for (size_t i = 1; i < seg.size(); ++i) {
            ds[i] = ds[i - 1] + dist(seg[i - 1], seg[i]);
            xs[i] = seg[i].x; ys[i] = seg[i].y;
        }
        Poly2D out;
        out.reserve(static_cast<size_t>(n_pts));
        for (int k = 0; k < n_pts; ++k) {
            double t = (n_pts > 1) ? (ds.back() * static_cast<double>(k) / (n_pts - 1)) : 0.0;
            out.push_back({interp1d(t, ds, xs), interp1d(t, ds, ys)});
        }
        if (smooth && seg.size() >= 4) out = smooth_polyline(out, false);
        return out;
    };

    Poly2D new_p1, new_p2;
    for (size_t k = 0; k + 1 < clean.size(); ++k) {
        Poly2D seg1(pts1.begin() + static_cast<ptrdiff_t>(clean[k].first),
                    pts1.begin() + static_cast<ptrdiff_t>(clean[k + 1].first) + 1);
        Poly2D seg2(pts2.begin() + static_cast<ptrdiff_t>(clean[k].second),
                    pts2.begin() + static_cast<ptrdiff_t>(clean[k + 1].second) + 1);
        double len_seg = std::max(path_length(seg1), path_length(seg2));
        int n_pts = std::max(2, static_cast<int>(std::llround(len_seg / target_pitch)) + 1);
        Poly2D r1 = interp_seg(seg1, n_pts);
        Poly2D r2 = interp_seg(seg2, n_pts);
        size_t start_j = (k == 0) ? 0 : 1;
        new_p1.insert(new_p1.end(), r1.begin() + static_cast<ptrdiff_t>(start_j), r1.end());
        new_p2.insert(new_p2.end(), r2.begin() + static_cast<ptrdiff_t>(start_j), r2.end());
    }
    return {std::move(new_p1), std::move(new_p2)};
}

// Offset either closed polygon (Clipper2 Miter matching Shapely) or open polyline (mitered left-hand normal)
Poly2D apply_kerf_offset(const Poly2D& pts, double kerf) {
    if (pts.size() < 2 || std::abs(kerf) < 1e-5) return pts;
    bool is_closed = (pts.size() >= 4 && dist(pts.front(), pts.back()) < 1e-2);
    double r = kerf * 0.5;

    if (is_closed) {
        Poly2D work(pts.begin(), pts.end() - 1);
        bool orig_ccw = (poly_signed_area(work) > 0.0);
        double orig_area = poly_area(work);
        if (!orig_ccw) std::reverse(work.begin(), work.end());
        Poly2D off = poly_offset_largest(work, std::abs(r), JoinStyle::Miter);
        if (off.size() < 3 || poly_area(off) < orig_area) {
            // Ensure outward expansion regardless of Clipper2 winding convention
            Poly2D rev_w = work;
            std::reverse(rev_w.begin(), rev_w.end());
            Poly2D off2 = poly_offset_largest(rev_w, std::abs(r), JoinStyle::Miter);
            if (off2.size() >= 3 && poly_area(off2) > poly_area(off)) off = std::move(off2);
        }
        if (off.size() < 3) off = poly_offset_largest(work, std::abs(r), JoinStyle::Round);
        if (off.size() < 3) return pts;
        if ((poly_signed_area(off) > 0.0) != orig_ccw) {
            std::reverse(off.begin(), off.end());
        }
        size_t best_i = 0;
        double best_d = std::numeric_limits<double>::infinity();
        for (size_t i = 0; i < off.size(); ++i) {
            double d = dist(off[i], pts.front());
            if (d < best_d) { best_d = d; best_i = i; }
        }
        Poly2D rot;
        rot.reserve(off.size() + 1);
        for (size_t i = 0; i < off.size(); ++i) rot.push_back(off[(best_i + i) % off.size()]);
        rot.push_back(rot.front());
        return rot;
    }

    // Open polyline offset along left-hand normal (+r shifts left of travel direction).
    // Prefer Clipper2 exact EndType::Butt ribbon extraction to eliminate self-intersections / spikes
    // at small steps (e.g. 0.2mm carbon cap grooves where step < kerf/2).
    {
        Poly2D exact_off = poly_offset_open_side(pts, r, 3.0);
        if (exact_off.size() >= 2) return exact_off;
    }

    // Fallback: mitered left-hand normal offset
    size_t n = pts.size();
    Poly2D out;
    out.reserve(n);
    for (size_t i = 0; i < n; ++i) {
        Vec2 n1{0.0, 0.0}, n2{0.0, 0.0};
        bool h1 = false, h2 = false;
        if (i > 0) {
            Vec2 d = pts[i] - pts[i - 1];
            double L = norm(d);
            if (L > 1e-9) { n1 = {-d.y / L, d.x / L}; h1 = true; }
        }
        if (i + 1 < n) {
            Vec2 d = pts[i + 1] - pts[i];
            double L = norm(d);
            if (L > 1e-9) { n2 = {-d.y / L, d.x / L}; h2 = true; }
        }
        if (h1 && h2) {
            Vec2 bis = n1 + n2;
            double bL = norm(bis);
            if (bL > 1e-9) {
                bis = bis / bL;
                double denom = std::max(dot(bis, n1), 1.0 / 3.0);  // mitre_limit = 3.0
                out.push_back(pts[i] + bis * (r / denom));
            } else {
                out.push_back(pts[i] + n1 * r);
            }
        } else if (h1) {
            out.push_back(pts[i] + n1 * r);
        } else if (h2) {
            out.push_back(pts[i] + n2 * r);
        } else {
            out.push_back(pts[i]);
        }
    }
    return out;
}

// Split hollow plank closed polygon into (outer_path, inner_path), both ordered upper-back -> LE -> lower-back.
// Uses rotation-invariant 180-degree end-cap detection so AoA/twist/camber/stringer steps never misplace endpoints.
bool split_plank_surfaces(const Poly2D& pts, Poly2D& outer_out, Poly2D& inner_out) {
    if (pts.size() < 10) return false;
    Poly2D clean = pts;
    if (dist(clean.front(), clean.back()) < 1e-4) clean.pop_back();
    size_t N = clean.size();
    if (N < 10) return false;

    auto walk_dir = [&](size_t start_idx, int step_dir, double target_len) -> Vec2 {
        size_t cur = start_idx;
        double acc = 0.0;
        for (size_t k = 0; k < N / 3; ++k) {
            size_t nxt = (step_dir > 0) ? ((cur + 1) % N) : ((cur + N - 1) % N);
            acc += dist(clean[cur], clean[nxt]);
            cur = nxt;
            if (acc >= target_len) break;
        }
        Vec2 d = (step_dir > 0) ? (clean[cur] - clean[start_idx]) : (clean[start_idx] - clean[cur]);
        double L = norm(d);
        return (L > 1e-6) ? (d / L) : Vec2{0.0, 0.0};
    };

    // Detect the two short end-cap edges where outer surface reverses ~180 deg into inner surface
    struct CapCand {
        size_t idx;
        double score;
    };
    std::vector<CapCand> cands;
    cands.reserve(N);
    for (size_t i = 0; i < N; ++i) {
        size_t j = (i + 1) % N;
        double L = dist(clean[i], clean[j]);
        if (L < 0.25 || L > 20.0) continue;
        Vec2 u_prev2 = walk_dir(i, -1, 2.0);
        Vec2 u_next2 = walk_dir(j, +1, 2.0);
        Vec2 u_prev7 = walk_dir(i, -1, 7.0);
        Vec2 u_next7 = walk_dir(j, +1, 7.0);
        double d2 = (norm(u_prev2) > 0.5 && norm(u_next2) > 0.5) ? dot(u_prev2, u_next2) : 1.0;
        double d7 = (norm(u_prev7) > 0.5 && norm(u_next7) > 0.5) ? dot(u_prev7, u_next7) : 1.0;
        double rev_dot = std::min(d2, d7);
        if (rev_dot < -0.5) {
            // Prefer true end-caps (smaller length & stronger 180-deg reversal)
            cands.push_back({i, -rev_dot - 0.002 * L});
        }
    }

    int idx_u = -1, idx_l = -1;
    if (cands.size() >= 2) {
        std::sort(cands.begin(), cands.end(), [](const CapCand& a, const CapCand& b) {
            return a.score > b.score;
        });
        size_t min_sep = std::max<size_t>(4, N / 10);
        idx_u = static_cast<int>(cands[0].idx);
        for (size_t k = 1; k < cands.size(); ++k) {
            size_t d_fwd = (cands[k].idx + N - cands[0].idx) % N;
            size_t d_cyc = std::min(d_fwd, N - d_fwd);
            if (d_cyc >= min_sep) {
                idx_l = static_cast<int>(cands[k].idx);
                break;
            }
        }
    }

    // Fallback to LE-relative max-X split if end-cap detection didn't find 2 distinct caps
    if (idx_u < 0 || idx_l < 0 || idx_u == idx_l) {
        size_t le_idx = 0;
        for (size_t i = 1; i < N; ++i) {
            if (clean[i].x < clean[le_idx].x) le_idx = i;
        }
        Vec2 le_pt = clean[le_idx];
        idx_u = -1; idx_l = -1;
        double max_xu = -1e18, max_xl = -1e18;
        for (size_t i = 0; i < N; ++i) {
            Vec2 mid = (clean[i] + clean[(i + 1) % N]) * 0.5;
            if (mid.y >= le_pt.y) {
                if (mid.x > max_xu) { max_xu = mid.x; idx_u = static_cast<int>(i); }
            } else {
                if (mid.x > max_xl) { max_xl = mid.x; idx_l = static_cast<int>(i); }
            }
        }
        if (idx_u < 0 || idx_l < 0 || idx_u == idx_l) return false;
    }

    size_t i1 = static_cast<size_t>(std::min(idx_u, idx_l));
    size_t i2 = static_cast<size_t>(std::max(idx_u, idx_l));

    Poly2D path1, path2;
    for (size_t i = i1 + 1; i <= i2; ++i) path1.push_back(clean[i]);
    for (size_t i = i2 + 1; i < N; ++i) path2.push_back(clean[i]);
    for (size_t i = 0; i <= i1; ++i) path2.push_back(clean[i]);
    if (path1.size() < 2 || path2.size() < 2) return false;

    // Outer surface of a hollow C-shaped plank is always longer than the inner surface
    double len1 = path_length(path1);
    double len2 = path_length(path2);
    Poly2D outer_p = (len1 >= len2) ? path1 : path2;
    Poly2D inner_p = (len1 >= len2) ? path2 : path1;

    // Orient outer_p consistently CCW (Upper-Back -> LE -> Lower-Back) so kerf normal signs are
    // 100% invariant to rotation / AoA / washout (signed area of C-arc closed by chord is > 0 when CCW).
    if (poly_signed_area(outer_p) < 0.0) std::reverse(outer_p.begin(), outer_p.end());
    // Align inner_p to match outer_p's start/end pairing
    if (dist(inner_p.front(), outer_p.front()) > dist(inner_p.back(), outer_p.front())) {
        std::reverse(inner_p.begin(), inner_p.end());
    }

    // Validate plank geometry (rotation-invariant)
    double lo = path_length(outer_p);
    double li = path_length(inner_p);
    if (lo < 20.0 || li < 20.0) return false;
    if (std::min(lo, li) / std::max(lo, li) < 0.7) return false;
    if (dist(outer_p.front(), inner_p.front()) > 20.0 || dist(outer_p.back(), inner_p.back()) > 20.0) return false;

    outer_out = std::move(outer_p);
    inner_out = std::move(inner_p);
    return true;
}

Poly2D extend_open_path(const Poly2D& path, double ext_dist,
                        const Poly2D* ref_ext = nullptr) {
    if (path.size() < 2) return path;
    Vec2 vs = path[0] - path[1];
    double ns = norm(vs);
    Vec2 us = (ns > 1e-6) ? (vs / ns) : Vec2{1.0, 0.0};
    double ds = ext_dist;

    Vec2 ve = path.back() - path[path.size() - 2];
    double ne = norm(ve);
    Vec2 ue = (ne > 1e-6) ? (ve / ne) : Vec2{1.0, 0.0};
    double de = ext_dist;

    // When the inner plank surface ends/starts with a steep step (e.g. integrated stringer wall),
    // extending along its local vertical tangent plunges into the plank and skews the final overshoot.
    // Fall back to the outer airfoil surface tangent and align with the outer extension endpoint.
    if (ref_ext && ref_ext->size() >= 2) {
        Vec2 rvs = (*ref_ext)[0] - (*ref_ext)[1];
        double rns = norm(rvs);
        if (rns > 1e-6) {
            Vec2 rus = rvs / rns;
            if (ns <= 1e-6 || dot(us, rus) < 0.5) {
                us = rus;
                ds = std::max(0.5, dot(ref_ext->front() - path.front(), rus));
            }
        }
        Vec2 rve = ref_ext->back() - (*ref_ext)[ref_ext->size() - 2];
        double rne = norm(rve);
        if (rne > 1e-6) {
            Vec2 rue = rve / rne;
            if (ne <= 1e-6 || dot(ue, rue) < 0.5) {
                ue = rue;
                de = std::max(0.5, dot(ref_ext->back() - path.back(), rue));
            }
        }
    }

    Vec2 ps = path[0] + us * ds;
    Vec2 pe = path.back() + ue * de;

    Poly2D out;
    out.reserve(path.size() + 2);
    out.push_back(ps);
    out.insert(out.end(), path.begin(), path.end());
    out.push_back(pe);
    return out;
}

bool intersect_lines_2d(const Vec2& p1, const Vec2& d1,
                        const Vec2& p2, const Vec2& d2,
                        double& t1_out, double& t2_out, Vec2& hit_out) {
    double det = d1.x * d2.y - d1.y * d2.x;
    if (std::abs(det) < 1e-8) return false;
    Vec2 rhs = p2 - p1;
    t1_out = (rhs.x * d2.y - rhs.y * d2.x) / det;
    t2_out = (rhs.x * d1.y - rhs.y * d1.x) / det;
    hit_out = p1 + d1 * t1_out;
    return true;
}

// Split a closed TE Part wedge polygon into CW-oriented open surfaces (left-hand normal = outward):
//   front_out : Front-Bottom -> Front-Top (thick cut face)
//   upper_out : Front-Top    -> TE apex   (upper airfoil surface)
//   lower_out : TE apex      -> Front-Bottom (lower airfoil surface)
bool split_te_surfaces(const Poly2D& pts,
                       Poly2D& front_out,
                       Poly2D& upper_out,
                       Poly2D& lower_out) {
    if (pts.size() < 6) return false;
    Poly2D clean = pts;
    if (dist(clean.front(), clean.back()) < 1e-4) clean.pop_back();
    size_t N = clean.size();
    if (N < 6) return false;

    // Normalize to CCW so the front cut face (near x_min) runs downward (dy < 0)
    if (poly_signed_area(clean) < 0.0) {
        std::reverse(clean.begin(), clean.end());
    }

    double x0, y0, x1, y1;
    poly_bounds(clean, x0, y0, x1, y1);
    double chord = x1 - x0;
    if (chord < 5.0 || (y1 - y0) < 2.0) return false;

    // Trailing edge apex: vertex with largest X
    size_t te_idx = 0;
    for (size_t i = 1; i < N; ++i) {
        if (clean[i].x > clean[te_idx].x) te_idx = i;
    }

    // Front cut edge: steepest downward-going edge (dy < 0 in CCW) near x_min
    int front_e = -1;
    double best_score = -1e18;
    double x_lim = x0 + std::max(5.0, chord * 0.20);
    for (size_t i = 0; i < N; ++i) {
        Vec2 a = clean[i];
        Vec2 b = clean[(i + 1) % N];
        Vec2 mid = (a + b) * 0.5;
        if (mid.x <= x_lim && (b.y - a.y) < -0.5) {
            double score = (a.y - b.y) - 0.5 * (mid.x - x0);
            if (score > best_score) {
                best_score = score;
                front_e = static_cast<int>(i);
            }
        }
    }
    if (front_e < 0) return false;

    // Expand across any collinear segments on the front cut face
    size_t ft_idx = static_cast<size_t>(front_e);
    size_t fb_idx = (ft_idx + 1) % N;
    Vec2 fd = clean[fb_idx] - clean[ft_idx];
    double fL = norm(fd);
    if (fL < 1e-6) return false;
    Vec2 fu = fd / fL;
    for (size_t step = 0; step < N / 4; ++step) {
        size_t prev = (ft_idx + N - 1) % N;
        Vec2 d = clean[ft_idx] - clean[prev];
        double L = norm(d);
        if (L > 1e-6 && dot(d / L, fu) > 0.96) ft_idx = prev;
        else break;
    }
    for (size_t step = 0; step < N / 4; ++step) {
        size_t next = (fb_idx + 1) % N;
        Vec2 d = clean[next] - clean[fb_idx];
        double L = norm(d);
        if (L > 1e-6 && dot(d / L, fu) > 0.96) fb_idx = next;
        else break;
    }

    if (ft_idx == te_idx || fb_idx == te_idx || ft_idx == fb_idx) return false;
    if (dist(clean[ft_idx], clean[fb_idx]) < 2.0) return false;

    // Helper to extract CCW chain from a to b inclusive
    auto extract_ccw = [&](size_t a, size_t b) {
        Poly2D out;
        size_t cur = a;
        for (size_t guard = 0; guard <= N; ++guard) {
            out.push_back(clean[cur]);
            if (cur == b) break;
            cur = (cur + 1) % N;
        }
        return out;
    };

    // In CCW order:
    //   te_idx -> ft_idx : upper surface (TE -> Front-Top)
    //   ft_idx -> fb_idx : front face    (Front-Top -> Front-Bottom)
    //   fb_idx -> te_idx : lower surface (Front-Bottom -> TE)
    Poly2D upper_ccw = extract_ccw(te_idx, ft_idx);
    Poly2D front_ccw = extract_ccw(ft_idx, fb_idx);
    Poly2D lower_ccw = extract_ccw(fb_idx, te_idx);

    if (upper_ccw.size() < 3 || lower_ccw.size() < 3 || front_ccw.size() < 2) return false;

    // Reverse each to CW order so left-hand normal (-dy, +dx) points strictly OUTWARD:
    //   front_out : Front-Bottom -> Front-Top
    //   upper_out : Front-Top    -> TE apex
    //   lower_out : TE apex      -> Front-Bottom
    std::reverse(front_ccw.begin(), front_ccw.end());
    std::reverse(upper_ccw.begin(), upper_ccw.end());
    std::reverse(lower_ccw.begin(), lower_ccw.end());

    front_out = std::move(front_ccw);
    upper_out = std::move(upper_ccw);
    lower_out = std::move(lower_ccw);
    return true;
}

const Poly2D& select_target_poly(const RibResult& r, const std::string& target) {
    if (target == "Plank" && !r.plank_poly_rot.empty()) return r.plank_poly_rot;
    if ((target == "TE" || target == "TE Part" || target == "TE_Part") && !r.te_part_coords.empty()) {
        return r.te_part_coords;
    }
    return r.final_rib_orig;
}

}  // namespace

FoamSettings load_foam_settings(const ParamStore& store) {
    FoamSettings fs;
    fs.kerf = store.get_double("foam_cut_kerf", 1.5);
    fs.wire_dist = store.get_double("foam_wire_dist", 1000.0);
    fs.block_width = store.get_double("foam_block_width", 910.0);
    fs.offset_x = store.get_double("foam_offset_x", 0.0);
    fs.offset_y = store.get_double("foam_offset_y", 0.0);
    fs.entry_x = store.get_double("foam_entry_x", 0.0);
    fs.entry_y = store.get_double("foam_entry_y", 0.0);
    fs.feedrate = store.get_double("foam_feedrate", 100.0);
    fs.start_move_cmd = store.get_str("foam_start_move_cmd", "G0");
    fs.start_feedrate = store.get_double("foam_start_feedrate", fs.feedrate);
    fs.s_val = store.get_double("foam_s_val", 1000.0);
    fs.target = store.get_str("foam_target", "Plank");
    fs.custom_te_path = store.get_bool("foam_custom_te_path", fs.target == "TE Part" || fs.target == "TE");
    fs.te_thin_mode = store.get_int("foam_te_thin_mode", 1);
    fs.te_min_thick_mm = store.get_double("foam_te_min_thick_mm", 2.0);
    fs.te_overshoot_mm = store.get_double("foam_te_overshoot_mm", 5.0);
    return fs;
}

double compute_te_front_shift_pct(const Poly2D& poly) {
    if (poly.size() < 6) return 50.0;
    Poly2D clean = poly;
    if (dist(clean.front(), clean.back()) < 1e-4) clean.pop_back();
    size_t N = clean.size();
    if (N < 6) return 50.0;

    double x0, y0, x1, y1;
    poly_bounds(clean, x0, y0, x1, y1);
    double chord = x1 - x0;
    if (chord < 5.0) return 50.0;

    // Find front cut edge (largest vertical span near x_min)
    double x_lim = x0 + std::max(5.0, chord * 0.20);
    int best_e = -1;
    double best_score = -1e18;
    for (size_t i = 0; i < N; ++i) {
        Vec2 a = clean[i];
        Vec2 b = clean[(i + 1) % N];
        Vec2 mid = (a + b) * 0.5;
        if (mid.x <= x_lim && std::abs(b.y - a.y) > 0.5) {
            double score = std::abs(b.y - a.y) - 0.5 * (mid.x - x0);
            if (score > best_score) {
                best_score = score;
                best_e = static_cast<int>(i);
            }
        }
    }
    if (best_e < 0) return 50.0;

    // Arc-length fraction to midpoint of best_e
    double total_len = 0.0;
    double target_len = 0.0;
    for (size_t i = 0; i < N; ++i) {
        double seg = dist(clean[i], clean[(i + 1) % N]);
        if (static_cast<int>(i) == best_e) target_len = total_len + 0.5 * seg;
        total_len += seg;
    }
    if (total_len < 1e-6) return 50.0;
    double pct = 100.0 * (target_len / total_len);
    return std::round(std::clamp(pct, 0.0, 99.9) * 10.0) / 10.0;
}

Poly2D parse_foam_dxf_profile(const std::string& filepath, std::string* err_out) {
    std::ifstream ifs(filepath);
    if (!ifs.is_open()) {
        if (err_out) *err_out = "DXFファイルを開けません: " + filepath;
        return {};
    }

    auto trim = [](std::string s) {
        while (!s.empty() && (s.back() == '\r' || s.back() == '\n' || s.back() == ' ' || s.back() == '\t')) s.pop_back();
        size_t i = 0;
        while (i < s.size() && (s[i] == ' ' || s[i] == '\t')) ++i;
        return s.substr(i);
    };

    std::vector<std::pair<int, std::string>> pairs;
    std::string l_code, l_val;
    while (std::getline(ifs, l_code) && std::getline(ifs, l_val)) {
        try {
            int code = std::stoi(trim(l_code));
            pairs.emplace_back(code, trim(l_val));
        } catch (...) {}
    }

    std::vector<Poly2D> paths;
    bool in_entities = false;
    size_t idx = 0;
    while (idx < pairs.size()) {
        int code = pairs[idx].first;
        const std::string& val = pairs[idx].second;
        if (code == 2 && val == "ENTITIES") { in_entities = true; ++idx; continue; }
        if (code == 0 && val == "ENDSEC") { in_entities = false; ++idx; continue; }
        if (!in_entities) { ++idx; continue; }

        if (code == 0 && val == "LWPOLYLINE") {
            ++idx;
            Poly2D poly;
            bool closed = false;
            bool has_x = false;
            double cx = 0.0;
            while (idx < pairs.size() && pairs[idx].first != 0) {
                int c = pairs[idx].first;
                const std::string& v = pairs[idx].second;
                if (c == 70) {
                    try { closed = (std::stoi(v) & 1) != 0; } catch (...) {}
                } else if (c == 10) {
                    try { cx = std::stod(v); has_x = true; } catch (...) {}
                } else if (c == 20 && has_x) {
                    try { poly.push_back({cx, std::stod(v)}); has_x = false; } catch (...) {}
                }
                ++idx;
            }
            if (closed && poly.size() >= 2 && dist(poly.front(), poly.back()) > 1e-4) {
                poly.push_back(poly.front());
            }
            if (!poly.empty()) paths.push_back(std::move(poly));
            continue;
        }

        if (code == 0 && val == "LINE") {
            ++idx;
            double x0 = 0, y0 = 0, x1 = 0, y1 = 0;
            while (idx < pairs.size() && pairs[idx].first != 0) {
                int c = pairs[idx].first;
                try {
                    if (c == 10) x0 = std::stod(pairs[idx].second);
                    else if (c == 20) y0 = std::stod(pairs[idx].second);
                    else if (c == 11) x1 = std::stod(pairs[idx].second);
                    else if (c == 21) y1 = std::stod(pairs[idx].second);
                } catch (...) {}
                ++idx;
            }
            paths.push_back({{x0, y0}, {x1, y1}});
            continue;
        }

        if (code == 0 && val == "ARC") {
            ++idx;
            double cx = 0, cy = 0, r = 0, a0 = 0, a1 = 360;
            while (idx < pairs.size() && pairs[idx].first != 0) {
                int c = pairs[idx].first;
                try {
                    if (c == 10) cx = std::stod(pairs[idx].second);
                    else if (c == 20) cy = std::stod(pairs[idx].second);
                    else if (c == 40) r  = std::stod(pairs[idx].second);
                    else if (c == 50) a0 = std::stod(pairs[idx].second);
                    else if (c == 51) a1 = std::stod(pairs[idx].second);
                } catch (...) {}
                ++idx;
            }
            if (r > 1e-6) {
                double sweep = a1 - a0;
                if (sweep <= 0.0) sweep += 360.0;
                int steps = std::max(8, static_cast<int>(std::ceil(sweep / 5.0)));
                Poly2D arc;
                for (int k = 0; k <= steps; ++k) {
                    double deg = a0 + sweep * (static_cast<double>(k) / steps);
                    double rad = deg * kPi / 180.0;
                    arc.push_back({cx + r * std::cos(rad), cy + r * std::sin(rad)});
                }
                paths.push_back(std::move(arc));
            }
            continue;
        }

        if (code == 0 && val == "POLYLINE") {
            ++idx;
            Poly2D poly;
            bool closed = false;
            while (idx < pairs.size()) {
                if (pairs[idx].first == 0 && pairs[idx].second == "SEQEND") { ++idx; break; }
                if (pairs[idx].first == 70) {
                    try { closed = (std::stoi(pairs[idx].second) & 1) != 0; } catch (...) {}
                } else if (pairs[idx].first == 0 && pairs[idx].second == "VERTEX") {
                    ++idx;
                    double vx = 0, vy = 0;
                    bool got_x = false, got_y = false;
                    while (idx < pairs.size() && pairs[idx].first != 0) {
                        try {
                            if (pairs[idx].first == 10) { vx = std::stod(pairs[idx].second); got_x = true; }
                            else if (pairs[idx].first == 20) { vy = std::stod(pairs[idx].second); got_y = true; }
                        } catch (...) {}
                        ++idx;
                    }
                    if (got_x && got_y) poly.push_back({vx, vy});
                    continue;
                }
                ++idx;
            }
            if (closed && poly.size() >= 2 && dist(poly.front(), poly.back()) > 1e-4) {
                poly.push_back(poly.front());
            }
            if (!poly.empty()) paths.push_back(std::move(poly));
            continue;
        }

        ++idx;
    }

    Poly2D res = chain_paths(std::move(paths));
    if (res.size() < 2 && err_out) {
        *err_out = "DXFから有効な輪郭を抽出できませんでした: " + filepath;
    }
    return res;
}

double find_optimal_foam_rotation(const Poly2D& pts1, const Poly2D& pts2, double ox, double oy) {
    if (pts1.empty() || pts2.empty()) return 0.0;
    Poly2D all = pts1;
    for (const auto& p : pts2) all.push_back({p.x + ox, p.y + oy});
    double x0, y0, x1, y1;
    poly_bounds(all, x0, y0, x1, y1);
    Vec2 ctr{0.5 * (x0 + x1), 0.5 * (y0 + y1)};
    for (auto& p : all) p = p - ctr;

    double best_h = std::numeric_limits<double>::infinity();
    double best_deg = 0.0;
    for (double deg = -90.0; deg < 90.0; deg += 0.5) {
        double rad = deg * kPi / 180.0;
        double c = std::cos(rad), s = std::sin(rad);
        double min_y = 1e18, max_y = -1e18;
        for (const auto& p : all) {
            double ry = p.x * s + p.y * c;
            min_y = std::min(min_y, ry);
            max_y = std::max(max_y, ry);
        }
        if (max_y - min_y < best_h) {
            best_h = max_y - min_y;
            best_deg = deg;
        }
    }
    return best_deg;
}

FoamTrajectory compute_foam_trajectory(const Poly2D& left_raw,
                                       const Poly2D& right_raw,
                                       const FoamSettings& fs) {
    FoamTrajectory tr;
    if (left_raw.size() < 2 || right_raw.size() < 2) {
        tr.error_msg = "断面プロファイルが不足しています (Root/Tip 両方が必要です)";
        return tr;
    }

    Poly2D pts1 = left_raw;
    Poly2D pts2 = right_raw;

    bool is_custom_applied = false;
    bool is_custom_te_applied = false;
    if (fs.custom_plank_path) {
        Poly2D out1, in1, out2, in2;
        if (split_plank_surfaces(pts1, out1, in1) && split_plank_surfaces(pts2, out2, in2)) {
            Poly2D in1_k = apply_kerf_offset(in1, fs.kerf);
            Poly2D in2_k = apply_kerf_offset(in2, fs.kerf);
            Poly2D out1_k = apply_kerf_offset(out1, -fs.kerf);
            Poly2D out2_k = apply_kerf_offset(out2, -fs.kerf);

            auto [in1_sync, in2_sync] = resample_pair_synchronized(in1_k, in2_k, 0.5, fs.smooth_curves);
            auto [out1_sync, out2_sync] = resample_pair_synchronized(out1_k, out2_k, 0.5, fs.smooth_curves);
            in1_k = std::move(in1_sync);
            in2_k = std::move(in2_sync);
            out1_k = std::move(out1_sync);
            out2_k = std::move(out2_sync);

            double ext_d = std::max(fs.kerf, 2.0);
            Poly2D out1_ext = extend_open_path(out1_k, ext_d);
            Poly2D out2_ext = extend_open_path(out2_k, ext_d);
            Poly2D in1_ext = extend_open_path(in1_k, ext_d, &out1_ext);
            Poly2D in2_ext = extend_open_path(in2_k, ext_d, &out2_ext);

            auto make_overshoot = [](const Vec2& in_end, const Vec2& out_end) {
                Vec2 d = in_end - out_end;
                double L = norm(d);
                Vec2 u = (L > 1e-6) ? (d / L) : Vec2{0.0, 1.0};
                return in_end + u * 5.0;
            };
            Vec2 ov1 = make_overshoot(in1_ext.back(), out1_ext.back());
            Vec2 ov2 = make_overshoot(in2_ext.back(), out2_ext.back());

            pts1.clear();
            pts1.insert(pts1.end(), in1_ext.begin(), in1_ext.end());
            pts1.push_back(in1_ext.front());
            pts1.insert(pts1.end(), out1_ext.begin(), out1_ext.end());
            pts1.push_back(in1_ext.back());
            pts1.push_back(ov1);

            pts2.clear();
            pts2.insert(pts2.end(), in2_ext.begin(), in2_ext.end());
            pts2.push_back(in2_ext.front());
            pts2.insert(pts2.end(), out2_ext.begin(), out2_ext.end());
            pts2.push_back(in2_ext.back());
            pts2.push_back(ov2);
            is_custom_applied = true;
        }
    }

    if (!is_custom_applied && fs.custom_te_path) {
        Poly2D f1, u1, l1, f2, u2, l2;
        if (split_te_surfaces(pts1, f1, u1, l1) && split_te_surfaces(pts2, f2, u2, l2)) {
            auto build_te_side = [&](const Poly2D& f_raw, const Poly2D& u_raw_in, const Poly2D& l_raw_in,
                                     Poly2D& fu_half, Poly2D& u_ext, Poly2D& l_ext, Poly2D& fl_half) {
                Poly2D u_raw = u_raw_in;
                Poly2D l_raw = l_raw_in;

                // Trailing-edge thin-tip handling:
                //   mode 0: Sharp TE overshoot (original airfoil geometry)
                //   mode 1: Clamp thin tip to >= te_min_thick_mm around camber line (preserve chord length)
                //   mode 2: Trim / cut off TE portion where thickness < te_min_thick_mm
                int eff_mode = (fs.te_min_thick_mm > 1e-3 && u_raw.size() >= 3 && l_raw.size() >= 3)
                                   ? std::clamp(fs.te_thin_mode, 0, 2)
                                   : 0;
                bool use_blunt_end = (eff_mode == 1 || eff_mode == 2);
                Vec2 f_mid_raw = (f_raw.front() + f_raw.back()) * 0.5;
                Vec2 te_pt_raw = (u_raw.back() + l_raw.front()) * 0.5;
                Vec2 c_vec = te_pt_raw - f_mid_raw;
                double c_len = norm(c_vec);
                Vec2 u_c = (c_len > 1e-6) ? (c_vec / c_len) : Vec2{1.0, 0.0};
                Vec2 n_c{-u_c.y, u_c.x};
                if (dot(u_raw.front() - f_mid_raw, n_c) < 0.0) n_c = {-n_c.x, -n_c.y};

                if (use_blunt_end) {
                    auto build_sh = [&](const Poly2D& p, bool rev,
                                        std::vector<double>& s_out, std::vector<double>& h_out) {
                        s_out.clear(); h_out.clear();
                        s_out.reserve(p.size()); h_out.reserve(p.size());
                        for (size_t k = 0; k < p.size(); ++k) {
                            const Vec2& pt = rev ? p[p.size() - 1 - k] : p[k];
                            double sv = dot(pt - f_mid_raw, u_c);
                            double hv = dot(pt - f_mid_raw, n_c);
                            if (s_out.empty() || sv > s_out.back() + 1e-6) {
                                s_out.push_back(sv);
                                h_out.push_back(hv);
                            } else if (!s_out.empty()) {
                                h_out.back() = hv;
                            }
                        }
                    };
                    std::vector<double> su, hu, sl, hl;
                    build_sh(u_raw, false, su, hu);
                    build_sh(l_raw, true, sl, hl);
                    if (su.size() >= 2 && sl.size() >= 2) {
                        if (eff_mode == 1) {
                            // Mode 1: Minimum TE thickness clamp (preserve chord length)
                            double half_t = 0.5 * fs.te_min_thick_mm;
                            for (auto& pt : u_raw) {
                                double sv = dot(pt - f_mid_raw, u_c);
                                double hv = dot(pt - f_mid_raw, n_c);
                                double h_opp = interp1d(sv, sl, hl);
                                if (hv - h_opp < fs.te_min_thick_mm) {
                                    double h_mid = 0.5 * (hv + h_opp);
                                    pt = f_mid_raw + u_c * sv + n_c * (h_mid + half_t);
                                }
                            }
                            for (auto& pt : l_raw) {
                                double sv = dot(pt - f_mid_raw, u_c);
                                double hv = dot(pt - f_mid_raw, n_c);
                                double h_opp = interp1d(sv, su, hu);
                                if (h_opp - hv < fs.te_min_thick_mm) {
                                    double h_mid = 0.5 * (h_opp + hv);
                                    pt = f_mid_raw + u_c * sv + n_c * (h_mid - half_t);
                                }
                            }
                        } else if (eff_mode == 2) {
                            // Mode 2: Trim off TE portion thinner than te_min_thick_mm
                            double s_min = std::max(su.front(), sl.front());
                            double s_max = std::min(su.back(), sl.back());
                            double s_cut = s_max;
                            // Sample thickness along su stations to find exact crossing where t(s) drops below te_min_thick_mm
                            double prev_s = s_min;
                            double prev_t = interp1d(s_min, su, hu) - interp1d(s_min, sl, hl);
                            bool found_cut = false;
                            for (size_t k = 0; k < su.size(); ++k) {
                                double sv = su[k];
                                if (sv <= s_min + 1e-6) continue;
                                double tv = hu[k] - interp1d(sv, sl, hl);
                                if (tv < fs.te_min_thick_mm) {
                                    if (prev_t > tv + 1e-9 && prev_t >= fs.te_min_thick_mm) {
                                        double alpha = (prev_t - fs.te_min_thick_mm) / (prev_t - tv);
                                        s_cut = prev_s + std::clamp(alpha, 0.0, 1.0) * (sv - prev_s);
                                    } else {
                                        s_cut = prev_s;
                                    }
                                    found_cut = true;
                                    break;
                                }
                                prev_s = sv;
                                prev_t = tv;
                            }
                            if (found_cut) {
                                s_cut = std::clamp(s_cut, s_min + 2.0, s_max);
                                Vec2 u_cut_pt = f_mid_raw + u_c * s_cut + n_c * interp1d(s_cut, su, hu);
                                Vec2 l_cut_pt = f_mid_raw + u_c * s_cut + n_c * interp1d(s_cut, sl, hl);

                                Poly2D u_trim;
                                u_trim.reserve(u_raw.size());
                                for (const auto& pt : u_raw) {
                                    if (dot(pt - f_mid_raw, u_c) < s_cut - 1e-4) u_trim.push_back(pt);
                                }
                                if (u_trim.empty()) u_trim.push_back(u_raw.front());
                                u_trim.push_back(u_cut_pt);

                                Poly2D l_trim;
                                l_trim.reserve(l_raw.size());
                                l_trim.push_back(l_cut_pt);
                                for (const auto& pt : l_raw) {
                                    if (dot(pt - f_mid_raw, u_c) < s_cut - 1e-4) l_trim.push_back(pt);
                                }
                                if (l_trim.size() < 2) l_trim.push_back(l_raw.back());

                                u_raw = std::move(u_trim);
                                l_raw = std::move(l_trim);
                            }
                        }
                    }
                }

                // CW-oriented open surfaces: +kerf shifts strictly OUTWARD on all 3 faces
                Poly2D fk = apply_kerf_offset(f_raw, fs.kerf);
                Poly2D uk = apply_kerf_offset(u_raw, fs.kerf);
                Poly2D lk = apply_kerf_offset(l_raw, fs.kerf);

                // Crisp Front-Top and Front-Bottom corner intersections
                double corner_lim = std::max(3.0, std::abs(fs.kerf) * 4.0);
                if (fk.size() >= 2 && uk.size() >= 2) {
                    double t1 = 0.0, t2 = 0.0;
                    Vec2 hit{};
                    if (intersect_lines_2d(fk.back(), fk.back() - fk[fk.size() - 2],
                                           uk.front(), uk[1] - uk.front(), t1, t2, hit) &&
                        dist(hit, fk.back()) < corner_lim && dist(hit, uk.front()) < corner_lim) {
                        fk.back() = hit;
                        uk.front() = hit;
                    }
                }
                if (lk.size() >= 2 && fk.size() >= 2) {
                    double t1 = 0.0, t2 = 0.0;
                    Vec2 hit{};
                    if (intersect_lines_2d(lk.back(), lk.back() - lk[lk.size() - 2],
                                           fk.front(), fk[1] - fk.front(), t1, t2, hit) &&
                        dist(hit, lk.back()) < corner_lim && dist(hit, fk.front()) < corner_lim) {
                        lk.back() = hit;
                        fk.front() = hit;
                    }
                }

                Vec2 pt_u_ov{}, pt_l_ov{};
                if (use_blunt_end) {
                    // Blunt TE of thickness te_min_thick_mm (clamped or trimmed): extend by +kerf/2 along chord
                    // so vertical TE end face compensates kerf melt, then cut cleanly across the TE end face.
                    double end_kerf = std::abs(fs.kerf) * 0.5;
                    double s_end = std::max(dot(uk.back() - f_mid_raw, u_c), dot(lk.front() - f_mid_raw, u_c)) + end_kerf;
                    double hu_end = dot(uk.back() - f_mid_raw, n_c);
                    double hl_end = dot(lk.front() - f_mid_raw, n_c);
                    pt_u_ov = f_mid_raw + u_c * s_end + n_c * hu_end;
                    pt_l_ov = f_mid_raw + u_c * s_end + n_c * hl_end;
                } else {
                    // Sharp TE overshoot: go past the true sharp-TE kerf ray intersection into waste foam.
                    // Estimate TE tangents over a ~3 mm window to avoid micro-segment noise in airfoil .dat tips.
                    double extra_ov = std::clamp(fs.te_overshoot_mm, 1.0, 30.0);
                    auto te_tangent_back = [](const Poly2D& p) -> Vec2 {
                        size_t k = p.size() - 2;
                        while (k > 0 && dist(p.back(), p[k]) < 3.0) --k;
                        Vec2 d = p.back() - p[k];
                        double L = norm(d);
                        return (L > 1e-6) ? (d / L) : Vec2{1.0, 0.0};
                    };
                    auto te_tangent_front = [](const Poly2D& p) -> Vec2 {
                        size_t k = 1;
                        while (k + 1 < p.size() && dist(p.front(), p[k]) < 3.0) ++k;
                        Vec2 d = p.front() - p[k];
                        double L = norm(d);
                        return (L > 1e-6) ? (d / L) : Vec2{1.0, 0.0};
                    };
                    Vec2 uu = te_tangent_back(uk);
                    Vec2 ul = te_tangent_front(lk);

                    double ov_u = extra_ov;
                    double ov_l = extra_ov;
                    double tu = 0.0, tl = 0.0;
                    Vec2 te_hit{};
                    if (intersect_lines_2d(uk.back(), uu, lk.front(), ul, tu, tl, te_hit) &&
                        tu > 0.0 && tl > 0.0 && tu < 25.0 && tl < 25.0) {
                        ov_u = std::min(30.0, tu + extra_ov);
                        ov_l = std::min(30.0, tl + extra_ov);
                    }
                    pt_u_ov = uk.back() + uu * ov_u;
                    pt_l_ov = lk.front() + ul * ov_l;
                }

                u_ext = uk;
                u_ext.push_back(pt_u_ov);

                l_ext.clear();
                l_ext.reserve(lk.size() + 1);
                l_ext.push_back(pt_l_ov);
                l_ext.insert(l_ext.end(), lk.begin(), lk.end());

                // Start & end at midpoint of thick front cut face
                Vec2 f_mid = (fk.front() + fk.back()) * 0.5;
                fu_half = {f_mid, fk.back()};
                fl_half = {fk.front(), f_mid};
            };

            Poly2D fu1, ue1, le1, fl1;
            Poly2D fu2, ue2, le2, fl2;
            build_te_side(f1, u1, l1, fu1, ue1, le1, fl1);
            build_te_side(f2, u2, l2, fu2, ue2, le2, fl2);

            auto [fu1_s, fu2_s] = resample_pair_synchronized(fu1, fu2, 0.5, false);
            auto [ue1_s, ue2_s] = resample_pair_synchronized(ue1, ue2, 0.5, fs.smooth_curves);
            auto [le1_s, le2_s] = resample_pair_synchronized(le1, le2, 0.5, fs.smooth_curves);
            auto [fl1_s, fl2_s] = resample_pair_synchronized(fl1, fl2, 0.5, false);

            // Turnaround step in waste foam behind TE (pt_u_ov -> pt_l_ov)
            Poly2D turn1 = {ue1_s.back(), le1_s.front()};
            Poly2D turn2 = {ue2_s.back(), le2_s.front()};
            auto [t1_s, t2_s] = resample_pair_synchronized(turn1, turn2, 0.5, false);

            auto concat_clean = [](const std::vector<const Poly2D*>& parts) {
                Poly2D out;
                for (const Poly2D* p : parts) {
                    if (!p || p->empty()) continue;
                    size_t st = (!out.empty() && dist(out.back(), p->front()) < 1e-4) ? 1 : 0;
                    out.insert(out.end(), p->begin() + static_cast<ptrdiff_t>(st), p->end());
                }
                return out;
            };

            pts1 = concat_clean({&fu1_s, &ue1_s, &t1_s, &le1_s, &fl1_s});
            pts2 = concat_clean({&fu2_s, &ue2_s, &t2_s, &le2_s, &fl2_s});
            is_custom_te_applied = true;
        }
    }

    if (fs.reverse_path) {
        std::reverse(pts1.begin(), pts1.end());
        std::reverse(pts2.begin(), pts2.end());
    }

    if (fs.auto_center) {
        double x0 = 1e18, y0 = 1e18, x1 = -1e18, y1 = -1e18;
        for (const auto& p : pts1) { x0 = std::min(x0, p.x); y0 = std::min(y0, p.y); x1 = std::max(x1, p.x); y1 = std::max(y1, p.y); }
        for (const auto& p : pts2) { x0 = std::min(x0, p.x); y0 = std::min(y0, p.y); x1 = std::max(x1, p.x); y1 = std::max(y1, p.y); }
        Vec2 ctr{0.5 * (x0 + x1), 0.5 * (y0 + y1)};
        for (auto& p : pts1) p = p - ctr;
        for (auto& p : pts2) p = p - ctr;
    }

    if (std::abs(fs.rotation_deg) > 1e-6) {
        double rad = fs.rotation_deg * kPi / 180.0;
        double c = std::cos(rad), s = std::sin(rad);
        for (auto& p : pts1) p = {p.x * c - p.y * s, p.x * s + p.y * c};
        for (auto& p : pts2) p = {p.x * c - p.y * s, p.x * s + p.y * c};
    }

    for (auto& p : pts1) { p.x += fs.offset_x; p.y += fs.offset_y; }
    for (auto& p : pts2) { p.x += fs.offset_x; p.y += fs.offset_y; }

    if (!is_custom_applied && !is_custom_te_applied) {
        pts1 = apply_kerf_offset(pts1, fs.kerf);
        pts2 = apply_kerf_offset(pts2, fs.kerf);
        auto [p1_sync, p2_sync] = resample_pair_synchronized(pts1, pts2, 0.5, fs.smooth_curves);
        pts1 = std::move(p1_sync);
        pts2 = std::move(p2_sync);
        if (std::abs(fs.shift_pct) > 1e-6) {
            pts1 = shift_closed_path(pts1, fs.shift_pct);
            pts2 = shift_closed_path(pts2, fs.shift_pct);
        }
    }

    size_t N = std::min(pts1.size(), pts2.size());
    pts1.resize(N);
    pts2.resize(N);

    double bw = std::max(fs.block_width, 1.0);
    double wl = std::max(fs.wire_dist, bw);
    double margin = (wl - bw) * 0.5;
    double ratio = margin / bw;

    tr.foam_xy = pts1;
    tr.foam_az = pts2;
    tr.traj_xy.resize(N);
    tr.traj_az.resize(N);
    for (size_t i = 0; i < N; ++i) {
        Vec2 diff = (pts2[i] - pts1[i]) * ratio;
        tr.traj_xy[i] = pts1[i] - diff;
        tr.traj_az[i] = pts2[i] + diff;
    }

    tr.ok = true;
    tr.custom_plank_applied = is_custom_applied;
    tr.custom_te_applied = is_custom_te_applied;
    tr.block_width = bw;
    tr.wire_dist = wl;
    return tr;
}

std::string generate_foam_gcode_string(const FoamTrajectory& tr, const FoamSettings& fs) {
    if (!tr.ok || tr.traj_xy.empty()) return "";

    const std::string ax_lh = fs.ax_lh.empty() ? "X" : fs.ax_lh;
    const std::string ax_lv = fs.ax_lv.empty() ? "Y" : fs.ax_lv;
    const std::string ax_rh = fs.ax_rh.empty() ? "A" : fs.ax_rh;
    const std::string ax_rv = fs.ax_rv.empty() ? "Z" : fs.ax_rv;
    const std::string cmd_m = (fs.spindle_mode.find("M4") != std::string::npos) ? "M4" : "M3";
    const bool start_g1 = (!fs.start_move_cmd.empty() &&
                           (fs.start_move_cmd.rfind("G1", 0) == 0 || fs.start_move_cmd.rfind("g1", 0) == 0));
    const double target_f = std::max(1.0, fs.feedrate);
    const double f_start = (fs.start_feedrate > 0.0) ? fs.start_feedrate : target_f;
    const double ex = fs.entry_x;
    const double ey = fs.entry_y;
    const size_t N = tr.traj_xy.size();

    std::ostringstream g;
    g << std::fixed;

    if (fs.simplify_te_2dof) {
        g << "; 2-Axis (2-DOF) Hot Wire Foam Cutter G-Code\n";
        g << "G21 ; Set units to millimeters\n";
        g << "G90 ; Absolute positioning\n";
        if (start_g1) {
            g << "G1 " << ax_lh << std::setprecision(3) << ex << " " << ax_lv << ey
              << " F" << std::setprecision(1) << f_start << " ; Move to Entry Point\n";
        } else {
            g << "G0 " << ax_lh << std::setprecision(3) << ex << " " << ax_lv << ey
              << " ; Move to Entry Point\n";
        }
        g << cmd_m << " S" << std::setprecision(1) << fs.s_val
          << " ; Wire heat ON (" << fs.spindle_mode << ")\n";

        double d_ctrl = std::hypot(tr.traj_xy[0].x - ex, tr.traj_xy[0].y - ey);
        double d_foam = std::hypot(tr.foam_xy[0].x - ex, tr.foam_xy[0].y - ey);
        double f_cmd = (d_foam > 1e-5) ? std::min(target_f * (d_ctrl / d_foam), target_f * 5.0) : target_f;
        g << "G1 " << ax_lh << std::setprecision(3) << tr.traj_xy[0].x
          << " " << ax_lv << tr.traj_xy[0].y
          << " F" << std::setprecision(1) << f_cmd << " ; Lead-in\n";

        for (size_t i = 1; i < N; ++i) {
            std::string comment;
            if (tr.custom_plank_applied) {
                double d_step = dist(tr.traj_xy[i], tr.traj_xy[i - 1]);
                if (d_step > 25.0) comment = " ; Return to Upper Inner Start (G1)";
                else if (i == N - 2) comment = " ; Close lower edge (G1)";
                else if (i == N - 1) comment = " ; 5mm overshoot (G1, prevent melting)";
            }
            g << "G1 " << ax_lh << std::setprecision(3) << tr.traj_xy[i].x
              << " " << ax_lv << tr.traj_xy[i].y
              << " F" << std::setprecision(1) << target_f << comment << "\n";
        }

        if (!tr.custom_plank_applied) {
            double d_ctrl_out = std::hypot(ex - tr.traj_xy.back().x, ey - tr.traj_xy.back().y);
            double d_foam_out = std::hypot(ex - tr.foam_xy.back().x, ey - tr.foam_xy.back().y);
            double f_out = (d_foam_out > 1e-5) ? std::min(target_f * (d_ctrl_out / d_foam_out), target_f * 5.0) : target_f;
            g << "G1 " << ax_lh << std::setprecision(3) << ex << " " << ax_lv << ey
              << " F" << std::setprecision(1) << f_out << " ; Lead-out\n";
        }
        g << "M5 ; Wire heat OFF\n";
        g << "M30 ; End of program\n";
        return g.str();
    }

    // 4-Axis Hot Wire G-Code (exact match to core/foam_engine.py L719-787)
    g << "G21 ; Set units to millimeters\n";
    g << "G90 ; Absolute positioning\n";
    if (start_g1) {
        g << "G1 " << ax_lh << std::setprecision(3) << ex << " " << ax_lv << ey
          << " " << ax_rh << ex << " " << ax_rv << ey
          << " F" << std::setprecision(1) << f_start << " ; Move to Entry Point\n";
    } else {
        g << "G0 " << ax_lh << std::setprecision(3) << ex << " " << ax_lv << ey
          << " " << ax_rh << ex << " " << ax_rv << ey
          << " ; Move to Entry Point\n";
    }
    g << cmd_m << " S" << std::setprecision(1) << fs.s_val
      << " ; Wire heat ON (" << fs.spindle_mode << ")\n";

    {
        double dlh = tr.traj_xy[0].x - ex, dlv = tr.traj_xy[0].y - ey;
        double drh = tr.traj_az[0].x - ex, drv = tr.traj_az[0].y - ey;
        double d_ctrl = std::sqrt(dlh * dlh + dlv * dlv + drh * drh + drv * drv);
        double d_foam = std::hypot(tr.foam_xy[0].x - ex, tr.foam_xy[0].y - ey);
        double f_cmd = (d_foam > 1e-5) ? std::min(target_f * (d_ctrl / d_foam), target_f * 5.0) : target_f;
        g << "G1 " << ax_lh << std::setprecision(3) << tr.traj_xy[0].x
          << " " << ax_lv << tr.traj_xy[0].y
          << " " << ax_rh << tr.traj_az[0].x
          << " " << ax_rv << tr.traj_az[0].y
          << " F" << std::setprecision(1) << f_cmd << " ; Lead-in\n";
    }

    for (size_t i = 1; i < N; ++i) {
        double dlh = tr.traj_xy[i].x - tr.traj_xy[i - 1].x;
        double dlv = tr.traj_xy[i].y - tr.traj_xy[i - 1].y;
        double drh = tr.traj_az[i].x - tr.traj_az[i - 1].x;
        double drv = tr.traj_az[i].y - tr.traj_az[i - 1].y;
        double d_ctrl = std::sqrt(dlh * dlh + dlv * dlv + drh * drh + drv * drv);
        double d_foam_l = dist(tr.foam_xy[i], tr.foam_xy[i - 1]);
        double d_foam_r = dist(tr.foam_az[i], tr.foam_az[i - 1]);
        double d_foam_max = std::max(d_foam_l, d_foam_r);
        double f_cmd = (d_foam_max > 1e-5) ? std::min(target_f * (d_ctrl / d_foam_max), target_f * 5.0) : target_f;

        std::string comment;
        if (tr.custom_plank_applied) {
            if (d_foam_max > 25.0) comment = " ; Return to Upper Inner Start (G1)";
            else if (i == N - 2) comment = " ; Close lower edge (G1)";
            else if (i == N - 1) comment = " ; 5mm overshoot (G1, prevent melting)";
        }
        g << "G1 " << ax_lh << std::setprecision(3) << tr.traj_xy[i].x
          << " " << ax_lv << tr.traj_xy[i].y
          << " " << ax_rh << tr.traj_az[i].x
          << " " << ax_rv << tr.traj_az[i].y
          << " F" << std::setprecision(1) << f_cmd << comment << "\n";
    }

    if (!tr.custom_plank_applied) {
        double dlh = ex - tr.traj_xy.back().x, dlv = ey - tr.traj_xy.back().y;
        double drh = ex - tr.traj_az.back().x, drv = ey - tr.traj_az.back().y;
        double d_ctrl = std::sqrt(dlh * dlh + dlv * dlv + drh * drh + drv * drv);
        double d_foam = std::hypot(ex - tr.foam_xy.back().x, ey - tr.foam_xy.back().y);
        double f_cmd = (d_foam > 1e-5) ? std::min(target_f * (d_ctrl / d_foam), target_f * 5.0) : target_f;
        g << "G1 " << ax_lh << std::setprecision(3) << ex << " " << ax_lv << ey
          << " " << ax_rh << ex << " " << ax_rv << ey
          << " F" << std::setprecision(1) << f_cmd << " ; Lead-out\n";
    }

    g << "M5 ; Wire heat OFF\n";
    g << "M30 ; End of program\n";
    return g.str();
}

FoamResult generate_foam_xyuv_gcode(const RibResult& root_rib, double y0,
                                    const RibResult& tip_rib, double y1,
                                    const FoamSettings& fs_in) {
    FoamResult res;
    double span = std::abs(y1 - y0);
    if (span < 1e-3) {
        res.error_msg = "スパン幅が0です (Root と Tip のリブを変えてください)";
        return res;
    }

    FoamSettings fs = fs_in;
    fs.block_width = span;

    Poly2D p_root = select_target_poly(root_rib, fs.target);
    Poly2D p_tip = select_target_poly(tip_rib, fs.target);
    for (auto& pt : p_root) { pt.x -= root_rib.c_m.x; pt.y -= root_rib.c_m.y; }
    for (auto& pt : p_tip)  { pt.x -= tip_rib.c_m.x;  pt.y -= tip_rib.c_m.y; }

    // Match Python pyside_foam_mode.py L1625: Right -> Left=Tip, Right=Root; Left -> Left=Root, Right=Tip
    bool is_right = (fs.wing_type != "Left" && fs.wing_type != "left" && fs.wing_type != "左");
    const Poly2D& left_p = is_right ? p_tip : p_root;
    const Poly2D& right_p = fs.simplify_te_2dof ? left_p : (is_right ? p_root : p_tip);

    res.trajectory = compute_foam_trajectory(left_p, right_p, fs);
    if (!res.trajectory.ok) {
        res.error_msg = res.trajectory.error_msg;
        return res;
    }

    res.gcode = generate_foam_gcode_string(res.trajectory, fs);
    res.ok = !res.gcode.empty();
    res.block_span = span;
    res.point_count = static_cast<int>(res.trajectory.traj_xy.size());
    res.total_path_mm = path_length(res.trajectory.traj_xy);
    return res;
}

}  // namespace winggen
