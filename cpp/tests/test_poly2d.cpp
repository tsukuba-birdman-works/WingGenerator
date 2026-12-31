#include "winggen_core.h"

#include <cmath>
#include <cstdio>
#include <vector>

namespace {

double ring_area(const WGPoly2DBuffer& buf, uint32_t r) {
    const uint32_t p0 = buf.ring_offsets[r];
    const uint32_t p1 = buf.ring_offsets[r + 1];
    double s = 0.0;
    for (uint32_t i = p0; i < p1; ++i) {
        const uint32_t j = (i + 1 < p1) ? (i + 1) : p0;
        const double x1 = buf.coords[i * 2 + 0], y1 = buf.coords[i * 2 + 1];
        const double x2 = buf.coords[j * 2 + 0], y2 = buf.coords[j * 2 + 1];
        s += (x1 * y2 - x2 * y1);
    }
    return 0.5 * std::fabs(s);
}

double total_net_area(const WGPoly2DBuffer& buf) {
    double total = 0.0;
    for (uint32_t r = 0; r < buf.num_rings; ++r) {
        const double a = ring_area(buf, r);
        total += (buf.is_hole[r] ? -a : a);
    }
    return total;
}

}  // namespace

int main() {
    std::printf("winggen_core version=%s, has_clipper2=%d\n", wg_version(), wg_has_clipper2());

    // 1. Difference: 100x50 rect minus 20x10 inner hole -> net area = 4800, 2 rings (1 ext + 1 hole)
    const double subj_pts[] = {0, 0,  100, 0,  100, 50,  0, 50};
    const uint32_t subj_off[] = {0, 4};
    WGPaths2DView subj{subj_pts, subj_off, 1};

    const double clip_pts[] = {40, 20,  60, 20,  60, 30,  40, 30};
    const uint32_t clip_off[] = {0, 4};
    WGPaths2DView clip{clip_pts, clip_off, 1};

    WGPoly2DBuffer out{};
    if (wg_poly2d_boolean(&subj, &clip, 1, &out) != 0) {
        std::fprintf(stderr, "boolean diff failed: %s\n", out.error_msg);
        return 1;
    }
    double a1 = total_net_area(out);
    std::printf("1. Difference: rings=%u, area=%.2f (expected 4800.00)\n", out.num_rings, a1);
    if (out.num_rings != 2 || std::fabs(a1 - 4800.0) > 1e-2) {
        wg_poly2d_free(&out);
        return 2;
    }
    wg_poly2d_free(&out);

    // 2. Offset (shrink by -5.0 mm with miter join): 100x50 -> 90x40 = 3600
    if (wg_poly2d_offset(&subj, -5.0, 1, 2.0, 0.02, &out) != 0) {
        std::fprintf(stderr, "offset failed: %s\n", out.error_msg);
        return 3;
    }
    double a2 = total_net_area(out);
    std::printf("2. Offset(-5): rings=%u, area=%.2f (expected 3600.00)\n", out.num_rings, a2);
    if (out.num_rings != 1 || std::fabs(a2 - 3600.0) > 1e-2) {
        wg_poly2d_free(&out);
        return 4;
    }
    wg_poly2d_free(&out);

    std::printf("CPP_TEST_POLY2D_PASSED\n");
    return 0;
}
