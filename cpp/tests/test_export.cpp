#include "winggen/export_3d.h"
#include "winggen/export_dxf.h"
#include "winggen/jig_engine.h"
#include "winggen/param_store.h"
#include "winggen/project.h"
#include "winggen/rib_engine.h"

#include <chrono>
#include <filesystem>
#include <iomanip>
#include <iostream>
#include <string>

namespace fs = std::filesystem;

int main(int argc, char** argv) {
    std::string json_path = (argc >= 2) ? argv[1] : "preset/27_1.json";
    std::string out_dir = (argc >= 3) ? argv[2] : "/tmp/winggen_cpp_export_test";
    fs::create_directories(out_dir);

    auto t0 = std::chrono::steady_clock::now();
    winggen::ProjectConfig cfg = winggen::load_project_json(json_path);
    winggen::RibEngine eng;

    std::vector<winggen::RibResult> ribs;
    ribs.reserve(cfg.y_positions.size());
    for (size_t i = 0; i < cfg.y_positions.size(); ++i) {
        ribs.push_back(eng.generate_rib_at_y(cfg, cfg.y_positions[i], static_cast<int>(i)));
    }
    auto t1 = std::chrono::steady_clock::now();

    // 1. Export all ribs to DXF + Generate all jigs + All-in-One DXF
    int n_dxf = winggen::export_wing_dxf_dir(out_dir + "/dxf", cfg, ribs);
    winggen::ParamStore pstore;
    pstore.load_json(json_path);
    auto jset = winggen::load_jig_settings(pstore);
    auto jigs = winggen::generate_all_jigs(cfg, jset, eng);
    std::string aio_path = out_dir + "/all_in_one.dxf";
    bool aio_ok = winggen::export_all_in_one_dxf(aio_path, cfg, ribs, jigs);
    auto t2 = std::chrono::steady_clock::now();

    // 2. Export Rib 1 to Binary STL
    double thick1 = winggen::get_rib_thickness_at_index(cfg, 1);
    auto [ys1, ye1] = winggen::get_rib_extrude_range(
        cfg.y_positions[1], 1, static_cast<int>(cfg.y_positions.size()),
        thick1, cfg.rib_extrude_align, cfg.wing_type);
    winggen::Mesh3D rib1_mesh = winggen::extrude_rib_3d(ribs[1], ys1, ye1);
    std::string stl_path = out_dir + "/rib_01.stl";
    bool stl_ok = winggen::export_mesh_stl(stl_path, rib1_mesh);
    auto t3 = std::chrono::steady_clock::now();

    // 3. Build full 3D wing assembly & export GLB
    auto parts = winggen::build_wing_3d_scene(cfg, ribs);
    std::string glb_path = out_dir + "/wing_27_1_cpp.glb";
    bool glb_ok = winggen::export_scene_glb(glb_path, parts);
    auto t4 = std::chrono::steady_clock::now();

    size_t total_tris = 0;
    for (const auto& p : parts) total_tris += p.mesh.indices.size() / 3;

    auto ms = [](auto a, auto b) {
        return std::chrono::duration<double, std::milli>(b - a).count();
    };

    std::cout << std::fixed << std::setprecision(2);
    std::cout << "RIBS_2D_GEN  : " << ribs.size() << " ribs in " << ms(t0, t1) << " ms\n";
    std::cout << "DXF_EXPORT   : " << n_dxf << " files + " << jigs.size()
              << " jigs + All-in-One(ok=" << aio_ok << ") in " << ms(t1, t2) << " ms\n";
    std::cout << "STL_RIB1     : ok=" << stl_ok << " tris=" << (rib1_mesh.indices.size() / 3)
              << " size=" << (stl_ok ? fs::file_size(stl_path) : 0) << " B in " << ms(t2, t3) << " ms\n";
    std::cout << "GLB_3D_WING  : ok=" << glb_ok << " parts=" << parts.size()
              << " tris=" << total_tris
              << " size=" << (glb_ok ? fs::file_size(glb_path) : 0) << " B in " << ms(t3, t4) << " ms\n";
    std::cout << "TOTAL_END2END: " << ms(t0, t4) << " ms\n";

    return (n_dxf == static_cast<int>(ribs.size()) && stl_ok && glb_ok) ? 0 : 1;
}
