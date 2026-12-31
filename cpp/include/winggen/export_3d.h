#pragma once

#include "winggen/project.h"
#include "winggen/rib_engine.h"

#include <array>
#include <cstdint>
#include <string>
#include <vector>

namespace winggen {

struct Mesh3D {
    std::vector<float> positions;   // xyz * N
    std::vector<uint32_t> indices;  // i0, i1, i2 * M
};

struct ScenePart3D {
    std::string name;
    Mesh3D mesh;
    std::array<float, 4> rgba = {0.7f, 0.7f, 0.7f, 1.0f};
    float metallic = 0.05f;
    float roughness = 0.65f;
};

// Extrude a single rib (with all truss/spar/bolt/xbrace holes) into a watertight 3D mesh
Mesh3D extrude_rib_3d(const RibResult& rib, double y_start, double y_end);

// Build a complete 3D wing assembly (ribs, main/rear spars, plank, TE, TE balsa, stringers, film)
std::vector<ScenePart3D> build_wing_3d_scene(const ProjectConfig& cfg,
                                             const std::vector<RibResult>& ribs);

// Export a single Mesh3D to binary STL
bool export_mesh_stl(const std::string& filepath, const Mesh3D& mesh);

// Export a list of ScenePart3D to binary glTF 2.0 (.glb) with PBR materials
bool export_scene_glb(const std::string& filepath, const std::vector<ScenePart3D>& parts);

}  // namespace winggen
