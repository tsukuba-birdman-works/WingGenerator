#include "winggen_core.h"

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <vector>

namespace {

struct SimpleMesh {
    std::vector<double> verts;
    std::vector<uint32_t> faces;
    WGMeshView view() const {
        return WGMeshView{
            verts.data(),
            static_cast<uint32_t>(verts.size() / 3),
            faces.data(),
            static_cast<uint32_t>(faces.size() / 3),
        };
    }
};

SimpleMesh make_box(double x0, double y0, double z0, double x1, double y1, double z1) {
    SimpleMesh m;
    m.verts = {
        x0, y0, z0,  x1, y0, z0,  x1, y1, z0,  x0, y1, z0,
        x0, y0, z1,  x1, y0, z1,  x1, y1, z1,  x0, y1, z1,
    };
    m.faces = {
        0, 2, 1,  0, 3, 2,  // bottom (-z)
        4, 5, 6,  4, 6, 7,  // top (+z)
        0, 1, 5,  0, 5, 4,  // front (-y)
        2, 3, 7,  2, 7, 6,  // back (+y)
        0, 4, 7,  0, 7, 3,  // left (-x)
        1, 2, 6,  1, 6, 5,  // right (+x)
    };
    return m;
}

double compute_volume(const WGMeshBuffer& buf) {
    double vol6 = 0.0;
    for (uint32_t i = 0; i < buf.num_faces; ++i) {
        const uint32_t a = buf.faces[i * 3 + 0];
        const uint32_t b = buf.faces[i * 3 + 1];
        const uint32_t c = buf.faces[i * 3 + 2];
        const double* pa = &buf.vertices[a * 3];
        const double* pb = &buf.vertices[b * 3];
        const double* pc = &buf.vertices[c * 3];
        vol6 += pa[0] * (pb[1] * pc[2] - pb[2] * pc[1])
              + pa[1] * (pb[2] * pc[0] - pb[0] * pc[2])
              + pa[2] * (pb[0] * pc[1] - pb[1] * pc[0]);
    }
    return vol6 / 6.0;
}

}  // namespace

int main() {
    std::printf("winggen_core version=%s, has_manifold=%d\n", wg_version(), wg_has_manifold());

    // Base box: 100 x 100 x 10 = 100,000 mm^3
    SimpleMesh base = make_box(0, 0, 0, 100, 100, 10);
    // Two cutout slots: each 100 x 10 x 20 (cuts 100 x 10 x 10 = 10,000 each)
    SimpleMesh sub1 = make_box(-5, 20, -5, 105, 30, 15);
    SimpleMesh sub2 = make_box(-5, 60, -5, 105, 70, 15);

    WGMeshView bv = base.view();
    WGMeshView subs[2] = {sub1.view(), sub2.view()};
    WGMeshBuffer out{};

    int32_t rc = wg_mesh_difference(&bv, subs, 2, &out);
    if (rc != 0) {
        std::fprintf(stderr, "wg_mesh_difference failed: rc=%d msg=%s\n", rc, out.error_msg);
        return 1;
    }

    double vol = compute_volume(out);
    std::printf("Result: verts=%u, faces=%u, vol=%.2f (expected 80000.00)\n",
                out.num_vertices, out.num_faces, vol);
    wg_mesh_free(&out);

    if (std::fabs(vol - 80000.0) > 1e-2) {
        std::fprintf(stderr, "Volume mismatch!\n");
        return 2;
    }
    std::printf("CPP_TEST_BOOLEAN_PASSED\n");
    return 0;
}
