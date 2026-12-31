#include "winggen/project.h"
#include "winggen/rib_engine.h"

#include <chrono>
#include <iomanip>
#include <iostream>
#include <string>

int main(int argc, char** argv) {
    std::string json_path = (argc >= 2) ? argv[1] : "preset/27_1.json";
    try {
        auto t0 = std::chrono::steady_clock::now();
        winggen::ProjectConfig cfg = winggen::load_project_json(json_path);
        winggen::RibEngine engine;

        std::vector<winggen::RibResult> results;
        results.reserve(cfg.y_positions.size());
        for (size_t i = 0; i < cfg.y_positions.size(); ++i) {
            results.push_back(engine.generate_rib_at_y(cfg, cfg.y_positions[i], static_cast<int>(i)));
        }
        auto t1 = std::chrono::steady_clock::now();
        double ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

        std::cout << std::fixed << std::setprecision(4);
        std::cout << "PROJECT: " << cfg.wing_name
                  << " | RIBS: " << results.size()
                  << " | TIME_MS: " << ms << "\n";
        for (size_t i = 0; i < results.size(); ++i) {
            const auto& r = results[i];
            double truss_area = 0.0;
            for (const auto& th : r.final_truss_holes) truss_area += winggen::poly_area(th);
            std::cout << "RIB " << i
                      << " y=" << cfg.y_positions[i]
                      << " orig_area=" << winggen::poly_area(r.final_rib_orig)
                      << " mod_area=" << winggen::poly_area(r.final_rib_mod)
                      << " plank_area=" << winggen::poly_area(r.plank_poly_rot)
                      << " te_area=" << winggen::poly_area(r.te_part_coords)
                      << " te_balsa_area=" << winggen::poly_area(r.te_balsa_pts)
                      << " n_truss=" << r.final_truss_holes.size()
                      << " truss_area=" << truss_area
                      << " n_xb_act=" << r.xb_r_active.size()
                      << " n_xb_skip=" << r.xb_r_skipped.size()
                      << " n_tabs=" << r.tab_centers.size()
                      << "\n";
        }
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "ERROR: " << e.what() << "\n";
        return 1;
    }
}
