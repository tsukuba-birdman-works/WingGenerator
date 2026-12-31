#include "winggen/cam_engine.h"
#include "winggen/foam_engine.h"
#include "winggen/jig_engine.h"
#include "winggen/param_store.h"
#include "winggen/project.h"
#include "winggen/rib_engine.h"

#include <chrono>
#include <iomanip>
#include <iostream>
#include <string>

int main(int argc, char** argv) {
    std::string json_path = (argc >= 2) ? argv[1] : "preset/27_1.json";

    winggen::ParamStore store;
    if (!store.load_json(json_path)) {
        std::cerr << "Failed to load JSON: " << json_path << "\n";
        return 1;
    }
    auto cfg = winggen::load_project_json(json_path);
    winggen::RibEngine eng;
    auto cs = winggen::load_cam_settings(store);
    auto fs = winggen::load_foam_settings(store);
    auto js = winggen::load_jig_settings(store);

    auto t0 = std::chrono::steady_clock::now();
    auto rib1 = eng.generate_rib_at_y(cfg, cfg.y_positions[1], 1);
    auto rib_cam = winggen::generate_rib_gcode(rib1, cs, "27_1_Rib1");
    auto t1 = std::chrono::steady_clock::now();

    auto jig1 = winggen::generate_jig_at_y(cfg, js, eng, 300.0, 1);
    auto jig_cam = winggen::generate_jig_gcode(jig1, cs);
    auto t2 = std::chrono::steady_clock::now();

    auto rib0 = eng.generate_rib_at_y(cfg, cfg.y_positions.front(), 0);
    auto rib_mid = eng.generate_rib_at_y(cfg, cfg.y_positions[4], 4);
    auto foam = winggen::generate_foam_xyuv_gcode(rib0, cfg.y_positions.front(),
                                                  rib_mid, cfg.y_positions[4], fs);
    auto t3 = std::chrono::steady_clock::now();

    bool ok1 = winggen::write_gcode_file("/tmp/winggen_rib1.nc", rib_cam.gcode);
    bool ok2 = winggen::write_gcode_file("/tmp/winggen_jig1.nc", jig_cam.gcode);
    bool ok3 = winggen::write_gcode_file("/tmp/winggen_foam_xyuv.nc", foam.gcode);

    auto ms = [](auto a, auto b) { return std::chrono::duration<double, std::milli>(b - a).count(); };
    std::cout << std::fixed << std::setprecision(2);
    std::cout << "RIB_CNC_GCODE : lines=" << rib_cam.line_count
              << " path=" << rib_cam.total_cut_mm << "mm est=" << rib_cam.est_time_min
              << "min (" << ms(t0, t1) << " ms)\n";
    std::cout << "JIG_CNC_GCODE : lines=" << jig_cam.line_count
              << " path=" << jig_cam.total_cut_mm << "mm est=" << jig_cam.est_time_min
              << "min (" << ms(t1, t2) << " ms)\n";
    std::cout << "FOAM_XYUV_CODE: pts=" << foam.point_count
              << " span=" << foam.block_span << "mm path=" << foam.total_path_mm
              << "mm (" << ms(t2, t3) << " ms)\n";

    auto fs2 = fs;
    fs2.custom_plank_path = false;
    fs2.simplify_te_2dof = true;
    auto foam_2dof = winggen::generate_foam_xyuv_gcode(rib0, cfg.y_positions.front(),
                                                       rib_mid, cfg.y_positions[4], fs2);
    double opt_rot = winggen::find_optimal_foam_rotation(rib0.plank_poly_rot, rib_mid.plank_poly_rot);
    std::cout << "FOAM_2DOF_CODE: pts=" << foam_2dof.point_count
              << " custom_plank=" << foam.trajectory.custom_plank_applied
              << " opt_rot=" << opt_rot << "deg\n";

    return (ok1 && ok2 && ok3 && rib_cam.line_count > 100 && jig_cam.line_count > 100 &&
            foam.ok && foam.point_count >= 100 && foam.trajectory.custom_plank_applied &&
            foam_2dof.ok && foam_2dof.gcode.find("2-DOF") != std::string::npos) ? 0 : 1;
}
