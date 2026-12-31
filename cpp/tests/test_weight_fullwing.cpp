#include "winggen/full_wing_engine.h"
#include "winggen/param_store.h"
#include "winggen/project.h"
#include "winggen/rib_engine.h"
#include "winggen/weight_engine.h"

#include <chrono>
#include <iomanip>
#include <iostream>

int main(int argc, char** argv) {
    std::string json_path = (argc >= 2) ? argv[1] : "preset/27_1.json";

    winggen::ParamStore store;
    if (!store.load_json(json_path)) {
        std::cerr << "Failed to load JSON\n";
        return 1;
    }
    auto cfg = winggen::load_project_json(json_path);
    winggen::RibEngine eng;
    std::vector<winggen::RibResult> ribs;
    for (size_t i = 0; i < cfg.y_positions.size(); ++i) {
        ribs.push_back(eng.generate_rib_at_y(cfg, cfg.y_positions[i], static_cast<int>(i)));
    }

    winggen::WeightMaterialProps mprops;
    winggen::load_weight_preset_json("preset/weight.json", mprops);
    auto ws = winggen::estimate_wing_weight(cfg, store, ribs, mprops);
    std::cout << std::fixed << std::setprecision(1);
    std::cout << "WEIGHT_TOTAL : " << ws.total_weight_g << " g | CG=(" << ws.cg_x_mm
              << ", " << ws.cg_y_mm << ") mm | Area=" << std::setprecision(3) << ws.wing_area_m2
              << " m^2 | Stations=" << ws.stations.size() << "\n";
    for (const auto& it : ws.items) {
        std::cout << "  - " << it.name << ": " << std::setprecision(1) << it.weight_g << " g\n";
    }

    // Multi-panel symmetric full-wing assembly test (27_1 mirrored L/R with 3.5 deg dihedral)
    auto t0 = std::chrono::steady_clock::now();
    auto fw_parts = winggen::build_full_wing_3d({{json_path, 3.5}}, true);
    bool glb_ok = winggen::export_scene_glb("/tmp/winggen_full_wing_sym.glb", fw_parts);
    double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
    size_t tris = 0;
    for (const auto& p : fw_parts) tris += p.mesh.indices.size() / 3;
    std::cout << "FULL_WING_SYM: parts=" << fw_parts.size() << " tris=" << tris
              << " glb_ok=" << glb_ok << " in " << ms << " ms\n";

    return (ws.total_weight_g > 100.0 && ws.stations.size() == ribs.size() && glb_ok && fw_parts.size() >= 200) ? 0 : 1;
}
