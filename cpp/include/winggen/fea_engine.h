#pragma once

#include "winggen/aero_engine.h"
#include "winggen/rib_engine.h"

#include <array>
#include <string>
#include <vector>

namespace winggen {

struct FeaSettings {
    double mesh_size_mm = 2.0;        // 2D grid cell size (mm, matching Python default 2.0 mm)
    double rib_thick_mm = 7.0;        // thickness (mm)
    double rib_spacing_mm = 200.0;    // tributary span for aero load (mm)
    double e_foam_mpa = 15.0;         // Young's modulus (MPa = N/mm^2, matching Python default 15 MPa)
    double nu_foam = 0.10;            // Poisson's ratio (matching Python default 0.10)
    double sigma_yield_mpa = 0.15;    // Allowable / yield stress (MPa, matching Python default 0.15 MPa)
    bool fix_main_spar = true;
    bool fix_rear_spar = true;
    bool use_calculix = true;         // Use CalculiX (ccx) solver (auto-fallback to built-in FEM)
    AeroSettings aero;
};

struct FeaResult {
    bool ok = false;
    std::string solver_name = "Built-in C++ FEM";
    std::string status;
    double solve_ms = 0.0;

    // 2D Mesh (in rib local mm coordinates)
    std::vector<Vec2> nodes;
    std::vector<std::array<int, 3>> tris;
    std::vector<bool> node_fixed;
    std::vector<Vec2> nodal_loads_n;  // Consistent edge-integrated nodal loads (N)
    // Visual aero load arrows: {surface_pt_mm, force_vec_N}
    std::vector<std::pair<Vec2, Vec2>> aero_load_arrows;

    // Solution fields
    std::vector<Vec2> disp_mm;        // nodal displacement (ux, uy) in mm
    std::vector<double> elem_vm_mpa;  // per-triangle Von Mises stress (MPa)
    std::vector<double> node_vm_mpa;  // nodal-averaged Von Mises stress (MPa)

    // Summary metrics
    double max_disp_mm = 0.0;
    double max_vm_mpa = 0.0;
    double min_safety_factor = 0.0;
    double total_lift_n = 0.0;
    Vec2 max_stress_pt{};
    int pcg_iters = 0;

    AeroCpResult aero;
};

// Run 2D Plane-Stress Rib FEA with aerodynamic pressure distribution.
FeaResult run_rib_fea_2d(const RibResult& rib, const FeaSettings& cfg);

// Export the generated FEA mesh, boundary conditions, and aerodynamic loads to a CalculiX/Abaqus .inp file.
bool export_fea_calculix_inp(const std::string& filepath,
                             const FeaResult& res,
                             const FeaSettings& cfg);

}  // namespace winggen
