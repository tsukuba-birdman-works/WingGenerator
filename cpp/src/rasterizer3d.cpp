#include "winggen_core.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <vector>

namespace {

constexpr float kPi = 3.14159265358979323846f;

struct Vec3f {
    float x, y, z;
};

inline Vec3f normalize3(Vec3f v) {
    float n = std::sqrt(v.x * v.x + v.y * v.y + v.z * v.z);
    if (n > 1e-12f) {
        float inv = 1.0f / n;
        return {v.x * inv, v.y * inv, v.z * inv};
    }
    return {0.0f, 0.0f, 1.0f};
}

inline float dot3(Vec3f a, Vec3f b) {
    return a.x * b.x + a.y * b.y + a.z * b.z;
}

inline uint8_t clamp_u8(float v) {
    if (v <= 0.0f) return 0;
    if (v >= 255.0f) return 255;
    return static_cast<uint8_t>(v + 0.5f);
}

void rasterize_pass(
    const WGRasterBatchView& batch,
    const WGRasterCamera& cam,
    bool double_sided,
    std::vector<float>& zbuf,
    std::vector<uint8_t>& pass_rgb,
    std::vector<uint8_t>& pass_alpha,
    const std::vector<float>* opaque_zbuf
) {
    const int rw = cam.rw;
    const int rh = cam.rh;
    if (rw <= 0 || rh <= 0 || batch.num_verts == 0 || batch.num_faces == 0) return;

    const float cx = cam.center[0], cy = cam.center[1], cz = cam.center[2];
    const float ux = cam.cam_u[0], uy = cam.cam_u[1], uz = cam.cam_u[2];
    const float vx = cam.cam_v[0], vy = cam.cam_v[1], vz = cam.cam_v[2];
    const float wx = cam.cam_w[0], wy = cam.cam_w[1], wz = cam.cam_w[2];

    const float f_len = (rh * 0.5f) / std::tan(22.5f * kPi / 180.0f);
    const float half_w = rw * 0.5f + cam.pan_x * cam.scale;
    const float half_h = rh * 0.5f + cam.pan_y * cam.scale;

    // 1. Project all vertices once
    const uint32_t nv = batch.num_verts;
    std::vector<float> v_xs(nv);
    std::vector<float> v_ys(nv);
    std::vector<float> v_iz(nv);
    std::vector<float> v_zc(nv);

    const float* V = batch.vertices;
    for (uint32_t i = 0; i < nv; ++i) {
        const float dx = V[i * 3 + 0] - cx;
        const float dy = V[i * 3 + 1] - cy;
        const float dz = V[i * 3 + 2] - cz;
        const float xc = dx * ux + dy * uy + dz * uz;
        const float yc = dx * vx + dy * vy + dz * vz;
        const float zc = cam.dist + (dx * wx + dy * wy + dz * wz);
        v_zc[i] = zc;
        const float iz = 1.0f / (zc > 2.0f ? zc : 2.0f);
        v_iz[i] = iz;
        v_xs[i] = half_w + xc * (f_len * iz);
        v_ys[i] = half_h - yc * (f_len * iz);
    }

    // 2. Camera-space 2-light CAD shading + subtle Blinn-Phong specular
    const Vec3f l_key = normalize3({
        0.45f * ux + 0.55f * vx - 0.70f * wx,
        0.45f * uy + 0.55f * vy - 0.70f * wy,
        0.45f * uz + 0.55f * vz - 0.70f * wz,
    });
    const Vec3f l_fill = normalize3({
        -0.50f * ux - 0.25f * vx - 0.83f * wx,
        -0.50f * uy - 0.25f * vy - 0.83f * wy,
        -0.50f * uz - 0.25f * vz - 0.83f * wz,
    });
    const Vec3f view_dir = normalize3({-wx, -wy, -wz});
    const Vec3f half_vec = normalize3({
        l_key.x + view_dir.x,
        l_key.y + view_dir.y,
        l_key.z + view_dir.z,
    });

    const float min_a2 = 2.0f * cam.min_area;
    const int32_t* F = batch.faces;
    const float* N = batch.normals;
    const float* C = batch.colors;
    const uint8_t* A = batch.alphas;
    const float* B = batch.bias;

    // 3. Triangle loop with tight edge-function scanline stepping
    for (uint32_t t = 0; t < batch.num_faces; ++t) {
        const int32_t i0 = F[t * 3 + 0];
        const int32_t i1 = F[t * 3 + 1];
        const int32_t i2 = F[t * 3 + 2];

        if (v_zc[i0] <= 2.0f || v_zc[i1] <= 2.0f || v_zc[i2] <= 2.0f) continue;

        const float x0 = v_xs[i0], y0 = v_ys[i0];
        const float x1 = v_xs[i1], y1 = v_ys[i1];
        const float x2 = v_xs[i2], y2 = v_ys[i2];

        const float area2 = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0);
        if (double_sided) {
            if (std::fabs(area2) <= min_a2) continue;
        } else {
            if (area2 >= -min_a2) continue;
        }

        const float min_xf = std::min(std::min(x0, x1), x2);
        const float max_xf = std::max(std::max(x0, x1), x2);
        const float min_yf = std::min(std::min(y0, y1), y2);
        const float max_yf = std::max(std::max(y0, y1), y2);
        if (max_xf < 0.0f || min_xf >= static_cast<float>(rw) ||
            max_yf < 0.0f || min_yf >= static_cast<float>(rh)) {
            continue;
        }

        const int ix0 = std::max(0, static_cast<int>(std::floor(min_xf)));
        const int ix1 = std::min(rw - 1, static_cast<int>(std::ceil(max_xf)));
        const int iy0 = std::max(0, static_cast<int>(std::floor(min_yf)));
        const int iy1 = std::min(rh - 1, static_cast<int>(std::ceil(max_yf)));

        // Lighting for this face
        const Vec3f fn{N[t * 3 + 0], N[t * 3 + 1], N[t * 3 + 2]};
        const float nd_key = std::fabs(dot3(fn, l_key));
        const float nd_fill = std::fabs(dot3(fn, l_fill));
        const float nd_h = std::fabs(dot3(fn, half_vec));
        const float spec = 16.0f * (nd_h * nd_h * nd_h * nd_h * nd_h * nd_h * nd_h * nd_h);  // nd_h^8
        const float shade = std::clamp(0.24f + 0.64f * nd_key + 0.18f * nd_fill, 0.22f, 1.05f);

        const uint8_t cr = clamp_u8(C[t * 3 + 0] * shade + spec);
        const uint8_t cg = clamp_u8(C[t * 3 + 1] * shade + spec);
        const uint8_t cb = clamp_u8(C[t * 3 + 2] * shade + spec);
        const uint8_t ca = A[t];

        const float b_mult = B[t];
        const float iz0 = v_iz[i0] * b_mult;
        const float iz1 = v_iz[i1] * b_mult;
        const float iz2 = v_iz[i2] * b_mult;
        const float inv_area = 1.0f / area2;

        // Edge function increments:
        // w0(px, py) = ((x1 - px)*(y2 - py) - (y1 - py)*(x2 - px)) * inv_area
        //            = ((y1 - y2)*px + (x2 - x1)*py + (x1*y2 - y1*x2)) * inv_area
        const float dw0_dx = (y1 - y2) * inv_area;
        const float dw0_dy = (x2 - x1) * inv_area;
        const float dw1_dx = (y2 - y0) * inv_area;
        const float dw1_dy = (x0 - x2) * inv_area;

        const float px_start = static_cast<float>(ix0) + 0.5f;
        const float py_start = static_cast<float>(iy0) + 0.5f;

        float w0_row = ((x1 - px_start) * (y2 - py_start) - (y1 - py_start) * (x2 - px_start)) * inv_area;
        float w1_row = ((x2 - px_start) * (y0 - py_start) - (y2 - py_start) * (x0 - px_start)) * inv_area;

        const float diz_dw0 = iz0 - iz2;
        const float diz_dw1 = iz1 - iz2;

        for (int py = iy0; py <= iy1; ++py) {
            float w0 = w0_row;
            float w1 = w1_row;
            const size_t row_off = static_cast<size_t>(py) * static_cast<size_t>(rw);

            for (int px = ix0; px <= ix1; ++px) {
                if (w0 >= -1e-4f && w1 >= -1e-4f && (w0 + w1) <= 1.0001f) {
                    const float iz = iz2 + w0 * diz_dw0 + w1 * diz_dw1;
                    const size_t pix = row_off + static_cast<size_t>(px);
                    if (iz > zbuf[pix]) {
                        if (!opaque_zbuf || iz > (*opaque_zbuf)[pix]) {
                            zbuf[pix] = iz;
                            pass_rgb[pix * 3 + 0] = cr;
                            pass_rgb[pix * 3 + 1] = cg;
                            pass_rgb[pix * 3 + 2] = cb;
                            pass_alpha[pix] = ca;
                        }
                    }
                }
                w0 += dw0_dx;
                w1 += dw1_dx;
            }
            w0_row += dw0_dy;
            w1_row += dw1_dy;
        }
    }
}

}  // namespace

extern "C" {

WG_API int32_t wg_has_rasterizer3d(void) {
    return 1;
}

WG_API int32_t wg_rasterize_3d(
    const WGRasterBatchView* opaque_batch,
    const WGRasterBatchView* trans_batch,
    const WGRasterCamera* cam,
    uint8_t* out_rgba
) {
    if (!cam || !out_rgba || cam->rw <= 0 || cam->rh <= 0) return 1;

    const size_t n_pix = static_cast<size_t>(cam->rw) * static_cast<size_t>(cam->rh);
    std::memset(out_rgba, 0, n_pix * 4);

    std::vector<float> op_zbuf(n_pix, 0.0f);
    std::vector<uint8_t> op_rgb(n_pix * 3, 0);
    std::vector<uint8_t> op_alp(n_pix, 0);

    // Pass 1: Opaque meshes
    if (opaque_batch && opaque_batch->num_faces > 0 && opaque_batch->num_verts > 0) {
        rasterize_pass(*opaque_batch, *cam, false, op_zbuf, op_rgb, op_alp, nullptr);
        for (size_t i = 0; i < n_pix; ++i) {
            if (op_zbuf[i] > 0.0f) {
                out_rgba[i * 4 + 0] = op_rgb[i * 3 + 0];
                out_rgba[i * 4 + 1] = op_rgb[i * 3 + 1];
                out_rgba[i * 4 + 2] = op_rgb[i * 3 + 2];
                out_rgba[i * 4 + 3] = 255;
            }
        }
    }

    // Pass 2: Transparent meshes (alpha-blended over opaque when closer)
    if (trans_batch && trans_batch->num_faces > 0 && trans_batch->num_verts > 0) {
        std::vector<float> tr_zbuf(n_pix, 0.0f);
        std::vector<uint8_t> tr_rgb(n_pix * 3, 0);
        std::vector<uint8_t> tr_alp(n_pix, 0);
        rasterize_pass(*trans_batch, *cam, true, tr_zbuf, tr_rgb, tr_alp, &op_zbuf);

        for (size_t i = 0; i < n_pix; ++i) {
            if (tr_zbuf[i] > 0.0f) {
                const float sa = static_cast<float>(tr_alp[i]) * (1.0f / 255.0f);
                const float da = static_cast<float>(out_rgba[i * 4 + 3]) * (1.0f / 255.0f);
                const float out_a = sa + da * (1.0f - sa);
                const float inv_a = (out_a > 1e-6f) ? (1.0f / out_a) : 0.0f;
                const float w_dst = da * (1.0f - sa);

                const float r = (static_cast<float>(tr_rgb[i * 3 + 0]) * sa + static_cast<float>(out_rgba[i * 4 + 0]) * w_dst) * inv_a;
                const float g = (static_cast<float>(tr_rgb[i * 3 + 1]) * sa + static_cast<float>(out_rgba[i * 4 + 1]) * w_dst) * inv_a;
                const float b = (static_cast<float>(tr_rgb[i * 3 + 2]) * sa + static_cast<float>(out_rgba[i * 4 + 2]) * w_dst) * inv_a;

                out_rgba[i * 4 + 0] = clamp_u8(r);
                out_rgba[i * 4 + 1] = clamp_u8(g);
                out_rgba[i * 4 + 2] = clamp_u8(b);
                out_rgba[i * 4 + 3] = clamp_u8(out_a * 255.0f);
            }
        }
    }

    return 0;
}

}  // extern "C"
