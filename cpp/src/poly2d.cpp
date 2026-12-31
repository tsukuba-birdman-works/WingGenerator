#include "winggen_core.h"

#include <clipper2/clipper.h>

#include <cmath>
#include <cstdio>
#include <cstring>
#include <vector>

namespace {

constexpr double kScale = 100000.0;  // 0.00001 mm (10 nm) integer precision
constexpr double kInvScale = 1.0 / kScale;

void set_poly_error(WGPoly2DBuffer* out, int32_t code, const char* msg) {
    if (!out) return;
    out->status = code;
    std::snprintf(out->error_msg, sizeof(out->error_msg), "%s", msg ? msg : "unknown error");
}

Clipper2Lib::Paths64 view_to_paths64(const WGPaths2DView* view) {
    Clipper2Lib::Paths64 paths;
    if (!view || !view->coords || !view->ring_offsets || view->num_rings == 0) {
        return paths;
    }
    paths.reserve(view->num_rings);
    for (uint32_t r = 0; r < view->num_rings; ++r) {
        const uint32_t p0 = view->ring_offsets[r];
        const uint32_t p1 = view->ring_offsets[r + 1];
        if (p1 <= p0 || (p1 - p0) < 3) continue;
        Clipper2Lib::Path64 path;
        path.reserve(p1 - p0);
        for (uint32_t i = p0; i < p1; ++i) {
            const double x = view->coords[static_cast<size_t>(i) * 2 + 0];
            const double y = view->coords[static_cast<size_t>(i) * 2 + 1];
            path.emplace_back(
                static_cast<int64_t>(std::llround(x * kScale)),
                static_cast<int64_t>(std::llround(y * kScale))
            );
        }
        if (path.size() >= 3) {
            paths.push_back(std::move(path));
        }
    }
    return paths;
}

struct FlatRing {
    const Clipper2Lib::Path64* path;
    int8_t is_hole;
    int32_t parent_idx;
};

void collect_polytree_rings(
    const Clipper2Lib::PolyPath64& node,
    int32_t parent_ring_idx,
    std::vector<FlatRing>& out_rings
) {
    for (const auto& child : node) {
        const auto& poly = child->Polygon();
        int32_t my_idx = parent_ring_idx;
        if (poly.size() >= 3) {
            my_idx = static_cast<int32_t>(out_rings.size());
            const bool hole = child->IsHole();
            out_rings.push_back(FlatRing{
                &poly,
                static_cast<int8_t>(hole ? 1 : 0),
                hole ? parent_ring_idx : -1,
            });
        }
        collect_polytree_rings(*child, my_idx, out_rings);
    }
}

int32_t pack_polytree_to_buffer(const Clipper2Lib::PolyTree64& tree, WGPoly2DBuffer* out) {
    std::vector<FlatRing> rings;
    collect_polytree_rings(tree, -1, rings);

    const uint32_t n_rings = static_cast<uint32_t>(rings.size());
    if (n_rings == 0) {
        out->num_rings = 0;
        out->num_points = 0;
        out->status = 0;
        return 0;
    }

    uint32_t total_pts = 0;
    for (const auto& r : rings) {
        total_pts += static_cast<uint32_t>(r.path->size());
    }

    out->coords = new double[static_cast<size_t>(total_pts) * 2];
    out->ring_offsets = new uint32_t[static_cast<size_t>(n_rings) + 1];
    out->is_hole = new int8_t[n_rings];
    out->parent_ring = new int32_t[n_rings];
    out->num_rings = n_rings;
    out->num_points = total_pts;

    uint32_t cursor = 0;
    for (uint32_t r = 0; r < n_rings; ++r) {
        out->ring_offsets[r] = cursor;
        out->is_hole[r] = rings[r].is_hole;
        out->parent_ring[r] = rings[r].parent_idx;
        for (const auto& pt : *rings[r].path) {
            out->coords[static_cast<size_t>(cursor) * 2 + 0] = static_cast<double>(pt.x) * kInvScale;
            out->coords[static_cast<size_t>(cursor) * 2 + 1] = static_cast<double>(pt.y) * kInvScale;
            ++cursor;
        }
    }
    out->ring_offsets[n_rings] = cursor;
    out->status = 0;
    return 0;
}

}  // namespace

extern "C" {

WG_API int32_t wg_has_clipper2(void) {
    return 1;
}

WG_API int32_t wg_poly2d_boolean(
    const WGPaths2DView* subj,
    const WGPaths2DView* clip,
    int32_t op,
    WGPoly2DBuffer* out_poly
) {
    if (!out_poly) return 1;
    std::memset(out_poly, 0, sizeof(WGPoly2DBuffer));

    try {
        Clipper2Lib::ClipType ctype = Clipper2Lib::ClipType::Union;
        switch (op) {
            case 0: ctype = Clipper2Lib::ClipType::Union; break;
            case 1: ctype = Clipper2Lib::ClipType::Difference; break;
            case 2: ctype = Clipper2Lib::ClipType::Intersection; break;
            case 3: ctype = Clipper2Lib::ClipType::Xor; break;
            default:
                set_poly_error(out_poly, 2, "invalid boolean op");
                return 2;
        }

        Clipper2Lib::Paths64 s_paths = view_to_paths64(subj);
        Clipper2Lib::Paths64 c_paths = view_to_paths64(clip);

        Clipper2Lib::Clipper64 clipper;
        if (!s_paths.empty()) clipper.AddSubject(s_paths);
        if (!c_paths.empty()) clipper.AddClip(c_paths);

        Clipper2Lib::PolyTree64 tree;
        if (!clipper.Execute(ctype, Clipper2Lib::FillRule::NonZero, tree)) {
            set_poly_error(out_poly, 3, "Clipper2 boolean execute failed");
            return 3;
        }
        return pack_polytree_to_buffer(tree, out_poly);
    } catch (const std::exception& ex) {
        set_poly_error(out_poly, 99, ex.what());
        return 99;
    } catch (...) {
        set_poly_error(out_poly, 100, "unknown C++ exception in poly2d_boolean");
        return 100;
    }
}

WG_API int32_t wg_poly2d_offset(
    const WGPaths2DView* subj,
    double delta,
    int32_t join_type,
    double miter_limit,
    double arc_tolerance,
    WGPoly2DBuffer* out_poly
) {
    if (!out_poly) return 1;
    std::memset(out_poly, 0, sizeof(WGPoly2DBuffer));

    try {
        Clipper2Lib::Paths64 s_paths = view_to_paths64(subj);
        if (s_paths.empty()) {
            out_poly->status = 0;
            return 0;
        }

        // First normalize orientation & clean self-intersections via Union
        Clipper2Lib::Paths64 clean = Clipper2Lib::Union(s_paths, Clipper2Lib::FillRule::NonZero);
        if (clean.empty()) {
            out_poly->status = 0;
            return 0;
        }

        Clipper2Lib::JoinType jt = Clipper2Lib::JoinType::Round;
        if (join_type == 1) jt = Clipper2Lib::JoinType::Miter;
        else if (join_type == 2) jt = Clipper2Lib::JoinType::Square;

        Clipper2Lib::ClipperOffset co(
            miter_limit > 0.0 ? miter_limit : 2.0,
            arc_tolerance > 0.0 ? (arc_tolerance * kScale) : (0.02 * kScale)
        );
        co.AddPaths(clean, jt, Clipper2Lib::EndType::Polygon);

        Clipper2Lib::PolyTree64 tree;
        co.Execute(delta * kScale, tree);
        return pack_polytree_to_buffer(tree, out_poly);
    } catch (const std::exception& ex) {
        set_poly_error(out_poly, 99, ex.what());
        return 99;
    } catch (...) {
        set_poly_error(out_poly, 100, "unknown C++ exception in poly2d_offset");
        return 100;
    }
}

WG_API void wg_poly2d_free(WGPoly2DBuffer* poly) {
    if (!poly) return;
    delete[] poly->coords;
    delete[] poly->ring_offsets;
    delete[] poly->is_hole;
    delete[] poly->parent_ring;
    poly->coords = nullptr;
    poly->ring_offsets = nullptr;
    poly->is_hole = nullptr;
    poly->parent_ring = nullptr;
    poly->num_rings = 0;
    poly->num_points = 0;
}

}  // extern "C"
