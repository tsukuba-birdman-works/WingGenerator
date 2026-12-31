#include "winggen/aero_engine.h"
#include "winggen/fea_engine.h"
#include "winggen/project.h"
#include "winggen/rib_engine.h"

#include <iomanip>
#include <iostream>

int main(int argc, char** argv) {
    std::string json_path = (argc >= 2) ? argv[1] : "preset/27_1.json";
    auto cfg = winggen::load_project_json(json_path);
    winggen::RibEngine eng;
    auto rib = eng.generate_rib_at_y(cfg, cfg.y_positions[1], 1);

    winggen::FeaSettings fcfg;
    fcfg.rib_thick_mm = cfg.rib_thick;
    fcfg.rib_spacing_mm = cfg.rib_interval;
    fcfg.aero.velocity_ms = 7.7;
    fcfg.aero.aoa_deg = cfg.base_aoa;
    fcfg.aero.load_factor_g = 1.5;

    auto res = winggen::run_rib_fea_2d(rib, fcfg);
    bool inp_ok = winggen::export_fea_calculix_inp("/tmp/winggen_rib1_fea.inp", res, fcfg);

    std::cout << std::fixed << std::setprecision(4);
    std::cout << "AERO_CP  : ok=" << res.aero.ok << " solver=" << res.aero.solver_name
              << " Cl=" << res.aero.cl << " Cd=" << res.aero.cd
              << " Cm=" << res.aero.cm_qc << " Xtr=(" << res.aero.xtr_top << "," << res.aero.xtr_bot << ")"
              << " BL=" << res.aero.bl_cf_upper.size() << " q=" << res.aero.q_dyn_pa << " Pa\n";
    std::cout << "RIB_FEA  : ok=" << res.ok << " solver=" << res.solver_name
              << " nodes=" << res.nodes.size()
              << " tris=" << res.tris.size() << " iters=" << res.pcg_iters
              << " time=" << std::setprecision(1) << res.solve_ms << " ms\n";
    std::cout << "RESULTS  : Lift=" << std::setprecision(2) << res.total_lift_n << " N"
              << " | MaxDisp=" << std::setprecision(4) << res.max_disp_mm << " mm"
              << " | MaxVM=" << res.max_vm_mpa << " MPa"
              << " | SF=" << std::setprecision(2) << res.min_safety_factor
              << " | INP=" << inp_ok << "\n";

    return (res.ok && res.aero.ok && res.aero.cl > 0.1 && res.max_vm_mpa > 0.0 && inp_ok) ? 0 : 1;
}
