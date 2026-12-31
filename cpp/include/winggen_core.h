#ifndef WINGGEN_CORE_H
#define WINGGEN_CORE_H

#include <stdint.h>

#ifdef _WIN32
  #ifdef WG_BUILDING_DLL
    #define WG_API __declspec(dllexport)
  #else
    #define WG_API __declspec(dllimport)
  #endif
#else
  #define WG_API __attribute__((visibility("default")))
#endif

#ifdef __cplusplus
extern "C" {
#endif

typedef struct WGMeshView {
    const double* vertices;   /* flat [x0, y0, z0, ...], length = num_vertices * 3 */
    uint32_t num_vertices;
    const uint32_t* faces;    /* flat [i0, j0, k0, ...], length = num_faces * 3 */
    uint32_t num_faces;
} WGMeshView;

typedef struct WGMeshBuffer {
    double* vertices;         /* owned by libwinggen_core; release via wg_mesh_free() */
    uint32_t num_vertices;
    uint32_t* faces;          /* owned by libwinggen_core; release via wg_mesh_free() */
    uint32_t num_faces;
    int32_t status;           /* 0 = OK, non-zero = error */
    char error_msg[256];
} WGMeshBuffer;

/* Library version string (e.g., "0.1.0") */
WG_API const char* wg_version(void);

/* Returns 1 if Manifold 3D boolean backend is enabled, 0 otherwise */
WG_API int32_t wg_has_manifold(void);

/*
 * Computes 3D mesh difference: base_mesh - union(sub_meshes[0..num_subs-1]).
 * Returns 0 on success (out_mesh populated; caller must call wg_mesh_free(out_mesh)).
 * Returns non-zero error code on failure (details in out_mesh->error_msg).
 */
WG_API int32_t wg_mesh_difference(
    const WGMeshView* base_mesh,
    const WGMeshView* sub_meshes,
    uint32_t num_subs,
    WGMeshBuffer* out_mesh
);

/* Frees buffers allocated inside WGMeshBuffer */
WG_API void wg_mesh_free(WGMeshBuffer* mesh);

/* ================================================================
 * 2D Polygon Boolean & Offset API (Clipper2 integer-precision core)
 * ================================================================ */

typedef struct WGPaths2DView {
    const double* coords;          /* flat [x0, y0, x1, y1, ...], total points = ring_offsets[num_rings] */
    const uint32_t* ring_offsets;  /* length = num_rings + 1 */
    uint32_t num_rings;
} WGPaths2DView;

typedef struct WGPoly2DBuffer {
    double* coords;          /* flat [x0, y0, ...], length = num_points * 2 */
    uint32_t* ring_offsets;  /* length = num_rings + 1 */
    int8_t* is_hole;         /* length = num_rings (0 = exterior, 1 = hole) */
    int32_t* parent_ring;    /* length = num_rings (-1 for exterior, parent index for hole) */
    uint32_t num_rings;
    uint32_t num_points;
    int32_t status;          /* 0 = OK, non-zero = error */
    char error_msg[256];
} WGPoly2DBuffer;

/* Returns 1 if Clipper2 2D polygon backend is enabled, 0 otherwise */
WG_API int32_t wg_has_clipper2(void);

/*
 * 2D polygon boolean operation on closed rings.
 * op: 0 = Union, 1 = Difference (subj - clip), 2 = Intersection, 3 = Xor.
 * Returns 0 on success (caller must call wg_poly2d_free(out_poly)).
 */
WG_API int32_t wg_poly2d_boolean(
    const WGPaths2DView* subj,
    const WGPaths2DView* clip,
    int32_t op,
    WGPoly2DBuffer* out_poly
);

/*
 * 2D polygon offset (buffer) on closed rings.
 * delta: positive = expand, negative = shrink (mm).
 * join_type: 0 = Round, 1 = Miter, 2 = Square.
 * Returns 0 on success (caller must call wg_poly2d_free(out_poly)).
 */
WG_API int32_t wg_poly2d_offset(
    const WGPaths2DView* subj,
    double delta,
    int32_t join_type,
    double miter_limit,
    double arc_tolerance,
    WGPoly2DBuffer* out_poly
);

/* Frees buffers allocated inside WGPoly2DBuffer */
WG_API void wg_poly2d_free(WGPoly2DBuffer* poly);

/* ================================================================
 * 3D Software Z-Buffer Rasterizer API (Zero-dependency 60+ FPS CAD)
 * ================================================================ */

typedef struct WGRasterBatchView {
    const float* vertices;     /* (num_verts, 3) float32 */
    uint32_t num_verts;
    const int32_t* faces;      /* (num_faces, 3) int32 */
    const float* normals;      /* (num_faces, 3) float32 */
    const float* colors;       /* (num_faces, 3) float32 [0..255] */
    const uint8_t* alphas;     /* (num_faces,)   uint8   [0..255] */
    const float* bias;         /* (num_faces,)   float32 (1.0 + depth_bias * 1e-4) */
    uint32_t num_faces;
} WGRasterBatchView;

typedef struct WGRasterCamera {
    float center[3];
    float cam_u[3];
    float cam_v[3];
    float cam_w[3];
    float dist;
    float pan_x;
    float pan_y;
    float scale;
    float min_area;
    int32_t rw;
    int32_t rh;
} WGRasterCamera;

/* Returns 1 if C++ 3D rasterizer is enabled */
WG_API int32_t wg_has_rasterizer3d(void);

/*
 * Rasterizes opaque + transparent batches directly into caller-allocated
 * out_rgba buffer of size (cam->rw * cam->rh * 4) bytes (RGBA8888, zero-initialized).
 * Returns 0 on success.
 */
WG_API int32_t wg_rasterize_3d(
    const WGRasterBatchView* opaque_batch,
    const WGRasterBatchView* trans_batch,
    const WGRasterCamera* cam,
    uint8_t* out_rgba
);

#ifdef __cplusplus
}
#endif

#endif /* WINGGEN_CORE_H */
