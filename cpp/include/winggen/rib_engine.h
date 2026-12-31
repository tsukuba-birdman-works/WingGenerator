#pragma once

#include "winggen/geom2d.h"
#include "winggen/project.h"

#include <string>
#include <unordered_map>
#include <vector>

namespace winggen {

struct DiagHoleParam {
    double t1 = 0.0;
    double t2 = 0.0;
    double R = 0.0;
    double t = 0.0;
};

struct RibParams {
    std::string file1;
    std::string file2;
    double blend_ratio = 0.0;
    double chord = 1000.0;
    double spar_pct = 30.0;
    double washout_deg = 0.0;  // local_aoa = base_aoa - local_washout
    double spar_rot_deg = 0.0; // base_aoa

    double spar_hole_dia = 0.0;
    double spar_hole_dv = 0.0;
    double rear_dx = 0.0, rear_dy = 0.0, rear_dia = -1.0;
    bool has_rear_slot = false;
    Vec2 rear_rel_C1{};
    Vec2 rear_rel_C2{};
    double rear_slot_thick = 0.0;
    double front_dx = 0.0, front_dy = 0.0, front_dia = -1.0;
    double front2_dx = 0.0, front2_dy = 0.0, front2_dia = -1.0;
    double bolt1_dx = 0.0, bolt1_dy = 0.0, bolt1_dia = -1.0;
    double bolt2_dx = 0.0, bolt2_dy = 0.0, bolt2_dia = -1.0;

    // Truss & Margins
    double truss_angle = 60.0;
    int truss_front_n = 3;
    int truss_rear_n = 3;
    std::vector<double> truss_scale_front;
    std::vector<double> truss_scale_rear;
    double beam_width = 15.0;
    double margin_spar = 15.0;
    double margin_bolt = 20.0;
    double margin_outer = 15.0;
    double truss_fillet = 5.0;
    double min_hole_dia = 3.0;
    bool fast_mode = false;
    bool tabs_active = true;
    double truss_tab_width = 4.0;

    // X-brace & Diagonal spar
    std::vector<double> xb_t_list;
    std::vector<Vec2> xb_rel_pts;  // Exact 3D wire intersections (dx, dz) relative to c_m
    double x_dia = 0.0;
    std::vector<DiagHoleParam> diag_params;

    bool le_interp_active = false;
    double le_interp_range = 10.0;
    int le_interp_divisions = 50;

    double plank_start = 0.0;
    double plank_end = 0.0;
    double plank_part_start = 0.0;
    double plank_part_end = 0.0;
    double plank_thick = 0.0;
    bool plank_stepped_act = false;
    std::vector<PlankZoneSpec> plank_zones;

    std::vector<StringerSpec> stringers;

    double te_cut = 0.0;
    double te_overlap = 10.0;
    double te_cap_thick = 0.0;
    bool te_cap_uf_act = false; double te_cap_uf_w = 0.0;
    bool te_cap_ur_act = false; double te_cap_ur_w = 0.0;
    bool te_cap_lf_act = false; double te_cap_lf_w = 0.0;
    bool te_cap_lr_act = false; double te_cap_lr_w = 0.0;

    bool rc1_act = false; bool rc1_recess = true;
    double rc1_start = 0.0; double rc1_end = 0.0; double rc1_thick = 0.0;
    bool rc2_act = false; bool rc2_recess = true;
    double rc2_start = 0.0; double rc2_end = 0.0; double rc2_thick = 0.0;

    bool te_balsa_act = false;
    double te_balsa_start = -90.0;
    double te_balsa_end = 90.0;
    double te_balsa_thick = 1.0;

    bool is_carbon = false;
};

struct RibResult {
    Poly2D final_rib_orig;
    Poly2D final_rib_mod;
    Poly2D plank_poly_rot;
    std::vector<Poly2D> sheet_polys_rot;
    Poly2D te_part_coords;
    Poly2D te_balsa_pts;
    Poly2D te_balsa_rootside_pts;
    Poly2D te_balsa_tipside_pts;
    double te_balsa_rs_ys = 0.0, te_balsa_rs_ye = 0.0;
    double te_balsa_ts_ys = 0.0, te_balsa_ts_ye = 0.0;

    std::vector<Poly2D> stringer_polys;
    std::vector<Poly2D> stringer_cap_polys;
    std::vector<Poly2D> rc1_cap_polys;
    std::vector<Poly2D> rc2_cap_polys;
    std::vector<Poly2D> te_cap_polys;

    Vec2 c_m{}, c_r{}, c_f{}, c_f2{}, c_b1{}, c_b2{};
    Poly2D hole_m, hole_r, hole_f, hole_f2, hole_b1, hole_b2;

    std::vector<Poly2D> final_truss_holes;
    std::vector<Poly2D> xb_r_active;
    std::vector<Vec2> active_xb_centers;
    std::vector<Poly2D> xb_r_skipped;
    std::vector<Vec2> skipped_xb_centers;
    std::vector<Poly2D> diag_poly_pts_list;
    std::vector<Vec2> tab_centers;

    Vec2 chord_le{}, chord_te{};
    double spar_hole_dia = 0.0;
    double spar_hole_dv = 0.0;
    double plank_thick = 0.0;
    std::vector<std::string> warnings;
};

class RibEngine {
public:
    RibResult generate_single_rib(const RibParams& p);
    RibResult generate_rib_at_y(const ProjectConfig& cfg, double y_local, int rib_index);
    RibResult generate_rib_at_y_range(const ProjectConfig& cfg, double y_local, int rib_index,
                                      double ys, double ye, bool is_carbon = false,
                                      bool fast_mode = false, double te_cut_override = -1.0);

    static std::pair<double, double> get_sandwich_extrude_range(
        double y_local, int rib_index, int total_ribs, double t_rib, double sheet_thick,
        const std::string& align_mode, const std::string& wing_type, bool is_tipside);

    // Lock carbon rib truss cutouts & tab centers to the core styrofoam rib (relative to c_m)
    static void sync_carbon_rib_trusses_from_core(RibResult& cr_res, const RibResult& core_res);

    const Poly2D& get_airfoil_cached(const std::string& filepath);

private:
    std::unordered_map<std::string, Poly2D> airfoil_cache_;
};

}  // namespace winggen
