#pragma once

#include "winggen/geom2d.h"

#include <string>
#include <vector>

namespace winggen {

struct AeroSettings {
    double velocity_ms = 7.7;     // m/s
    double air_density = 1.225;   // kg/m^3
    double aoa_deg = 3.4;         // deg
    double load_factor_g = 1.5;   // G multiplier
    int n_panels = 100;           // total panels around airfoil
    bool use_xfoil = true;        // Use XFOIL viscous solver (auto-fallback to Panel)
    double viscosity = 1.5e-5;    // Kinematic viscosity (m^2/s) for Re = V*c/nu
    double ncrit = 9.0;           // XFOIL transition Ncrit
};

struct AeroCpResult {
    bool ok = false;
    std::string solver_name = "Panel (Hess-Smith)";
    double cl = 0.0;
    double cd = 0.0;
    double cdp = 0.0;
    double cm_qc = 0.0;
    double reynolds = 0.0;
    double xtr_top = -1.0;        // Upper laminar->turbulent transition x/c (-1 if N/A)
    double xtr_bot = -1.0;        // Lower laminar->turbulent transition x/c (-1 if N/A)
    double q_dyn_pa = 0.0;        // 0.5 * rho * V^2 * load_factor_g
    std::vector<double> xc_upper; // [0..1]
    std::vector<double> cp_upper;
    std::vector<double> p_upper_pa;
    std::vector<double> xc_lower; // [0..1]
    std::vector<double> cp_lower;
    std::vector<double> p_lower_pa;
    // Normalized unit-chord airfoil surface coordinates [0..1] for Transition plot
    std::vector<double> foil_xc_upper, foil_yc_upper;
    std::vector<double> foil_xc_lower, foil_yc_lower;
    // Boundary layer data from XFOIL (optional)
    std::vector<double> bl_xc_upper, bl_cf_upper, bl_h_upper, bl_dstar_upper, bl_theta_upper, bl_ue_upper;
    std::vector<double> bl_xc_lower, bl_cf_lower, bl_h_lower, bl_dstar_lower, bl_theta_lower, bl_ue_lower;
    std::string note;
};

// Solve 2D inviscid pressure coefficient Cp(x/c) via Hess-Smith source+vortex panel method.
AeroCpResult solve_airfoil_panel_cp(const Poly2D& airfoil_pts, const AeroSettings& cfg);

// Solve 2D viscous aerodynamics via external XFOIL binary (Cp, CL, CD, CM, transition Xtr, BL),
// automatically falling back to Hess-Smith panel method if XFOIL is unavailable or fails to converge.
AeroCpResult solve_airfoil_xfoil(const Poly2D& airfoil_pts, const AeroSettings& cfg);

// Unified entry point: uses XFOIL if cfg.use_xfoil is true, else Panel method.
AeroCpResult solve_airfoil_aero(const Poly2D& airfoil_pts, const AeroSettings& cfg);

// Interpolate physical pressure (Pa) at normalized chord x_c in [0, 1].
double interpolate_aero_pressure_pa(const AeroCpResult& res, double x_c, bool is_upper);

}  // namespace winggen
