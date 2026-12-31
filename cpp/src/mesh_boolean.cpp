#include "winggen_core.h"

#include <manifold/manifold.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <vector>

namespace {

void set_error(WGMeshBuffer* out, int32_t code, const char* msg) {
    if (!out) return;
    out->status = code;
    std::snprintf(out->error_msg, sizeof(out->error_msg), "%s", msg ? msg : "unknown error");
}

manifold::MeshGL64 view_to_meshgl(const WGMeshView& view) {
    manifold::MeshGL64 m;
    m.numProp = 3;
    if (!view.vertices || !view.faces || view.num_vertices < 3 || view.num_faces < 1) {
        return m;
    }
    m.vertProperties.assign(view.vertices, view.vertices + static_cast<size_t>(view.num_vertices) * 3);
    m.triVerts.resize(static_cast<size_t>(view.num_faces) * 3);
    for (size_t i = 0; i < static_cast<size_t>(view.num_faces) * 3; ++i) {
        m.triVerts[i] = static_cast<uint64_t>(view.faces[i]);
    }
    m.Merge();
    return m;
}

manifold::Manifold build_manifold(const WGMeshView& view) {
    manifold::MeshGL64 mgl = view_to_meshgl(view);
    if (mgl.triVerts.empty()) {
        return manifold::Manifold();
    }
    manifold::Manifold solid(mgl);
    if (solid.Status() != manifold::Manifold::Error::NoError) {
        return solid;
    }
    // Ensure positive outward orientation (volume > 0)
    if (solid.Volume() < 0.0) {
        for (size_t i = 0; i + 2 < mgl.triVerts.size(); i += 3) {
            std::swap(mgl.triVerts[i + 1], mgl.triVerts[i + 2]);
        }
        solid = manifold::Manifold(mgl);
    }
    return solid;
}

}  // namespace

extern "C" {

WG_API const char* wg_version(void) {
    return "2.0.0";
}

WG_API int32_t wg_has_manifold(void) {
    return 1;
}

WG_API int32_t wg_mesh_difference(
    const WGMeshView* base_mesh,
    const WGMeshView* sub_meshes,
    uint32_t num_subs,
    WGMeshBuffer* out_mesh
) {
    if (!out_mesh) return 1;
    std::memset(out_mesh, 0, sizeof(WGMeshBuffer));

    if (!base_mesh || !base_mesh->vertices || !base_mesh->faces ||
        base_mesh->num_vertices < 4 || base_mesh->num_faces < 4) {
        set_error(out_mesh, 2, "invalid or empty base_mesh");
        return 2;
    }

    try {
        manifold::Manifold base_solid = build_manifold(*base_mesh);
        if (base_solid.Status() != manifold::Manifold::Error::NoError) {
            set_error(out_mesh, 3, "base_mesh is not a valid manifold");
            return 3;
        }
        const double base_vol = base_solid.Volume();
        if (base_solid.IsEmpty() || base_vol <= 1e-6) {
            set_error(out_mesh, 4, "base_mesh has zero volume");
            return 4;
        }

        std::vector<manifold::Manifold> valid_subs;
        valid_subs.reserve(num_subs);
        if (sub_meshes && num_subs > 0) {
            for (uint32_t i = 0; i < num_subs; ++i) {
                manifold::Manifold sub_s = build_manifold(sub_meshes[i]);
                if (sub_s.Status() == manifold::Manifold::Error::NoError &&
                    !sub_s.IsEmpty() && sub_s.Volume() > 1e-6) {
                    valid_subs.push_back(std::move(sub_s));
                }
            }
        }

        manifold::Manifold result = base_solid;
        if (!valid_subs.empty()) {
            manifold::Manifold sub_union =
                (valid_subs.size() == 1)
                    ? valid_subs[0]
                    : manifold::Manifold::BatchBoolean(valid_subs, manifold::OpType::Add);
            result = base_solid - sub_union;
        }

        if (result.Status() != manifold::Manifold::Error::NoError) {
            set_error(out_mesh, 5, "boolean difference failed");
            return 5;
        }

        manifold::MeshGL64 res_gl = result.GetMeshGL64();
        const uint32_t n_verts = static_cast<uint32_t>(res_gl.NumVert());
        const uint32_t n_tris = static_cast<uint32_t>(res_gl.NumTri());
        if (n_verts < 4 || n_tris < 4) {
            set_error(out_mesh, 6, "boolean result is empty");
            return 6;
        }

        out_mesh->vertices = new double[static_cast<size_t>(n_verts) * 3];
        out_mesh->faces = new uint32_t[static_cast<size_t>(n_tris) * 3];
        out_mesh->num_vertices = n_verts;
        out_mesh->num_faces = n_tris;

        const uint32_t stride = res_gl.numProp;
        for (uint32_t v = 0; v < n_verts; ++v) {
            out_mesh->vertices[static_cast<size_t>(v) * 3 + 0] = res_gl.vertProperties[static_cast<size_t>(v) * stride + 0];
            out_mesh->vertices[static_cast<size_t>(v) * 3 + 1] = res_gl.vertProperties[static_cast<size_t>(v) * stride + 1];
            out_mesh->vertices[static_cast<size_t>(v) * 3 + 2] = res_gl.vertProperties[static_cast<size_t>(v) * stride + 2];
        }
        for (size_t i = 0; i < static_cast<size_t>(n_tris) * 3; ++i) {
            out_mesh->faces[i] = static_cast<uint32_t>(res_gl.triVerts[i]);
        }

        out_mesh->status = 0;
        return 0;
    } catch (const std::exception& ex) {
        set_error(out_mesh, 99, ex.what());
        return 99;
    } catch (...) {
        set_error(out_mesh, 100, "unknown C++ exception");
        return 100;
    }
}

WG_API void wg_mesh_free(WGMeshBuffer* mesh) {
    if (!mesh) return;
    delete[] mesh->vertices;
    delete[] mesh->faces;
    mesh->vertices = nullptr;
    mesh->faces = nullptr;
    mesh->num_vertices = 0;
    mesh->num_faces = 0;
}

}  // extern "C"
