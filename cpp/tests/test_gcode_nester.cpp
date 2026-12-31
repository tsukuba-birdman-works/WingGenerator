#include "winggen/gcode_nester.h"

#include <cassert>
#include <cmath>
#include <iostream>
#include <string>
#include <vector>

using namespace winggen;

static std::string make_sample_gcode(double thick, double feed, double spindle, double w, double h) {
    return
        "; 3-Axis Spindle CNC Router G-Code Program\n"
        "; Tool: Endmill 2.0mm diameter\n"
        "; Material Thickness: " + std::to_string(thick) + "mm (Styrofoam)\n"
        "; Cut Feed: F" + std::to_string(feed) + ", Spindle Speed: S" + std::to_string(static_cast<int>(spindle)) + "\n"
        "G21\nG90\nG17\nG0 Z5.000\n"
        "M3 S" + std::to_string(static_cast<int>(spindle)) + "\n"
        "G0 X0.000 Y0.000\n"
        "G1 Z-10.500 F500.0\n"
        "G1 X" + std::to_string(w) + " Y0.000 F" + std::to_string(feed) + "\n"
        "G1 X" + std::to_string(w) + " Y" + std::to_string(h) + "\n"
        "G1 X0.000 Y" + std::to_string(h) + "\n"
        "G1 X0.000 Y0.000\n"
        "G0 Z5.000\n"
        "; Arc hole test\n"
        "G0 X20.000 Y10.000\n"
        "G1 Z-10.500 F500.0\n"
        "G2 X10.000 Y10.000 I-5.000 J0.000 F" + std::to_string(feed) + "\n"
        "G2 X20.000 Y10.000 I5.000 J0.000 F" + std::to_string(feed) + "\n"
        "G0 Z5.000\nM5\nM30\n";
}

// Right triangle (0,0)-(100,0)-(0,100) for testing AABB-overlap vs true trajectory clearance
static std::string make_triangle_gcode() {
    return
        "; Tool: Endmill 2.0mm diameter\n"
        "; Material Thickness: 10.0mm\n"
        "; Cut Feed: F1000.0, Spindle Speed: S5000\n"
        "G21\nG90\nG17\nG0 Z5.000\nM3 S5000\n"
        "G0 X0.000 Y0.000\nG1 Z-10.500 F500.0\n"
        "G1 X100.000 Y0.000 F1000.0\n"
        "G1 X0.000 Y100.000\n"
        "G1 X0.000 Y0.000\n"
        "G0 Z5.000\nM5\nM30\n";
}

int main() {
    auto p1 = parse_gcode_part(make_sample_gcode(10.0, 1000.0, 5000.0, 120.0, 60.0), "Rib_00.gcode");
    assert(p1.meta.mat_thick_mm && std::abs(*p1.meta.mat_thick_mm - 10.0) < 1e-3);
    assert(p1.meta.spindle_rpm && std::abs(*p1.meta.spindle_rpm - 5000.0) < 1e-3);
    assert(p1.meta.feed_rate && std::abs(*p1.meta.feed_rate - 1000.0) < 1e-3);
    assert(p1.meta.tool_dia_mm && std::abs(*p1.meta.tool_dia_mm - 2.0) < 1e-3);

    // 1. Metadata mismatch checks
    auto p_bad_thick = parse_gcode_part(make_sample_gcode(7.0, 1000.0, 5000.0, 100.0, 50.0), "BadThick.gcode");
    assert(!check_metadata_compatible(p1.meta, p_bad_thick.meta, p_bad_thick.name).ok);
    auto p_bad_rpm = parse_gcode_part(make_sample_gcode(10.0, 1000.0, 8000.0, 100.0, 50.0), "BadRPM.gcode");
    assert(!check_metadata_compatible(p1.meta, p_bad_rpm.meta, p_bad_rpm.name).ok);
    auto p_bad_feed = parse_gcode_part(make_sample_gcode(10.0, 1500.0, 5000.0, 100.0, 50.0), "BadFeed.gcode");
    assert(!check_metadata_compatible(p1.meta, p_bad_feed.meta, p_bad_feed.name).ok);

    // 2. True trajectory + tool_dia + margin collision vs AABB overlap
    {
        NesterBedConfig bed;
        bed.width_mm = 500.0;
        bed.height_mm = 500.0;
        bed.collision_margin_mm = 2.0;  // tool_dia(2.0) + margin(2.0) = 4.0mm required

        auto t1 = parse_gcode_part(make_triangle_gcode(), "TriA.gcode");
        auto t2 = parse_gcode_part(make_triangle_gcode(), "TriB.gcode");
        t1.tx = 20.0; t1.ty = 20.0;
        // Rotate t2 by 180 deg and nest diagonally across t1's hypotenuse:
        // AABBs strongly overlap, but hypotenuse-to-hypotenuse distance is ~14.1mm > 4.0mm!
        t2.rot_deg = 180.0;
        t2.tx = 40.0; t2.ty = 40.0;

        std::vector<NestedGCodePart> tris = {t1, t2};
        std::vector<Vec2> col_pts;
        update_nester_layout_status(tris, bed, &col_pts);
        // Verify AABBs actually overlap while true trajectory check reports NO collision!
        assert(tris[0].world_max.x > tris[1].world_min.x && tris[0].world_max.y > tris[1].world_min.y);
        assert(!tris[0].overlapping && !tris[1].overlapping && col_pts.empty());

        // Now push t2 closer so hypotenuse gap is ~2.8mm < 4.0mm -> MUST detect collision!
        tris[1].tx = 24.0; tris[1].ty = 24.0;
        update_nester_layout_status(tris, bed, &col_pts);
        assert(tris[0].overlapping && tris[1].overlapping && col_pts.size() == 1);
    }

    // 3. Mirroring (Flip X / Flip Y) + G2 <-> G3 arc handedness swap + 90deg I/J rotation
    {
        auto pm = p1;
        pm.mirror_x = true;
        pm.mirror_y = false;
        std::string g_mx = transform_part_gcode(pm, true, true);
        // Odd mirror: G2 -> G3, I=-5 -> I=5
        assert(g_mx.find("G3 ") != std::string::npos);
        assert(g_mx.find("I5.000 J0.000") != std::string::npos);

        // Even mirror (Flip X + Flip Y): G2 stays G2, I=-5 -> I=5
        pm.mirror_y = true;
        std::string g_mxy = transform_part_gcode(pm, true, true);
        assert(g_mxy.find("G2 ") != std::string::npos);
        assert(g_mxy.find("I5.000 J-0.000") != std::string::npos || g_mxy.find("I5.000 J0.000") != std::string::npos);

        // 90 deg rotation (no mirror): (I=-5, J=0) -> (I=0, J=-5)
        pm.mirror_x = false; pm.mirror_y = false; pm.rot_deg = 90.0;
        std::string g_r90 = transform_part_gcode(pm, true, true);
        assert(g_r90.find("I-0.000 J-5.000") != std::string::npos || g_r90.find("I0.000 J-5.000") != std::string::npos);
    }

    // 4. Auto-nest + Merged G-code + 3D Simulation Timeline
    NesterBedConfig bed;
    bed.width_mm = 1800.0;
    bed.height_mm = 900.0;
    bed.part_gap_mm = 10.0;
    bed.collision_margin_mm = 2.0;

    auto p2 = parse_gcode_part(make_sample_gcode(10.0, 1000.0, 5000.0, 150.0, 70.0), "Rib_01.gcode");
    std::vector<NestedGCodePart> parts = {p1, p2};
    std::vector<Vec2> col_pts;
    auto_nest_parts(parts, bed, &col_pts);
    assert(!parts[0].out_of_bounds && !parts[0].overlapping);
    assert(!parts[1].out_of_bounds && !parts[1].overlapping);
    assert(col_pts.empty());

    auto sim = build_merged_simulation_3d(parts, bed);
    assert(sim.size() > 20);
    bool has_plunge = false, has_retract = false;
    double prev_t = -1.0;
    for (const auto& s : sim) {
        assert(s.cum_time_s > prev_t);
        prev_t = s.cum_time_s;
        if (s.z1 < -5.0) has_plunge = true;
        if (s.z1 >= 4.9) has_retract = true;
    }
    assert(has_plunge && has_retract);

    std::string merged = export_merged_gcode(parts, bed);
    assert(merged.find("PART 1/2") != std::string::npos && merged.find("M30") != std::string::npos);

    // 5. Cutting Order Optimization (TSP: minimize inter-part rapid travel distance)
    {
        auto make_p = [&](const std::string& nm, double tx, double ty) {
            auto p = parse_gcode_part(make_sample_gcode(10.0, 1000.0, 5000.0, 40.0, 20.0), nm);
            p.tx = tx;
            p.ty = ty;
            return p;
        };
        std::vector<NestedGCodePart> tsp_parts = {
            make_p("Far", 700.0, 500.0),
            make_p("Near1", 20.0, 20.0),
            make_p("Mid2", 450.0, 300.0),
            make_p("Near2", 120.0, 60.0),
            make_p("Mid1", 280.0, 160.0),
        };
        double before_d = 0.0, after_d = 0.0;
        optimize_cutting_order(tsp_parts, &before_d, &after_d);
        assert(after_d < before_d * 0.6);
        assert(tsp_parts[0].name == "Near1");
        assert(tsp_parts[1].name == "Near2");
        assert(tsp_parts[2].name == "Mid1");
        assert(tsp_parts[3].name == "Mid2");
        assert(tsp_parts[4].name == "Far");
    }

    // 6. Merged G-code Bundle Save & Reload Round-Trip (rotation + flip + arcs + bed config)
    {
        NesterBedConfig bed_rt;
        bed_rt.width_mm = 1200.0;
        bed_rt.height_mm = 600.0;
        bed_rt.part_gap_mm = 8.0;
        bed_rt.collision_margin_mm = 3.5;
        bed_rt.safe_z_mm = 6.0;

        auto r1 = parse_gcode_part(make_sample_gcode(10.0, 1000.0, 5000.0, 120.0, 50.0), "Rib_A.gcode");
        r1.tx = 150.0; r1.ty = 80.0; r1.rot_deg = 37.5; r1.mirror_x = true; r1.mirror_y = false;

        auto r2 = parse_gcode_part(make_sample_gcode(10.0, 1000.0, 5000.0, 90.0, 40.0), "Rib_B.gcode");
        r2.tx = 500.0; r2.ty = 260.0; r2.rot_deg = -22.0; r2.mirror_x = false; r2.mirror_y = true;

        std::vector<NestedGCodePart> orig = {r1, r2};
        update_nester_layout_status(orig, bed_rt);

        std::string bundle = export_merged_gcode(orig, bed_rt);
        assert(is_nester_bundle_gcode(bundle));

        NesterBedConfig loaded_bed;
        std::vector<NestedGCodePart> reloaded;
        std::string err;
        bool ok = load_nester_bundle_gcode(bundle, loaded_bed, reloaded, &err);
        assert(ok && err.empty());
        assert(std::abs(loaded_bed.width_mm - 1200.0) < 1e-2);
        assert(std::abs(loaded_bed.height_mm - 600.0) < 1e-2);
        assert(std::abs(loaded_bed.collision_margin_mm - 3.5) < 1e-2);
        assert(reloaded.size() == 2);
        assert(reloaded[0].name == "Rib_A.gcode" && reloaded[1].name == "Rib_B.gcode");
        assert(std::abs(reloaded[0].rot_deg - 37.5) < 1e-3 && reloaded[0].mirror_x && !reloaded[0].mirror_y);
        assert(std::abs(reloaded[1].rot_deg - (-22.0)) < 1e-3 && !reloaded[1].mirror_x && reloaded[1].mirror_y);
        assert(reloaded[0].meta.mat_thick_mm && std::abs(*reloaded[0].meta.mat_thick_mm - 10.0) < 0.1);
        assert(reloaded[0].meta.spindle_rpm && std::abs(*reloaded[0].meta.spindle_rpm - 5000.0) < 1.0);
        assert(reloaded[0].meta.feed_rate && std::abs(*reloaded[0].meta.feed_rate - 1000.0) < 1.0);

        update_nester_layout_status(reloaded, loaded_bed);
        for (size_t k = 0; k < 2; ++k) {
            assert(std::abs(reloaded[k].world_min.x - orig[k].world_min.x) < 0.05);
            assert(std::abs(reloaded[k].world_min.y - orig[k].world_min.y) < 0.05);
            assert(std::abs(reloaded[k].world_max.x - orig[k].world_max.x) < 0.05);
            assert(std::abs(reloaded[k].world_max.y - orig[k].world_max.y) < 0.05);
        }
    }

    // 9. Arbitrary Polygon Bed (L-shape): OOB inside cutout, valid inside L-arm, auto-nest, and bundle round-trip
    {
        NesterBedConfig poly_bed;
        poly_bed.use_polygon = true;
        poly_bed.polygon = {{0, 0}, {600, 0}, {600, 300}, {300, 300}, {300, 600}, {0, 600}};
        poly_bed.part_gap_mm = 10.0;
        poly_bed.collision_margin_mm = 2.0;

        auto p_in = parse_gcode_part(make_sample_gcode(10.0, 1000.0, 5000.0, 100.0, 60.0), "In_Arm.gcode");
        p_in.tx = 50.0; p_in.ty = 50.0;
        auto p_cutout = parse_gcode_part(make_sample_gcode(10.0, 1000.0, 5000.0, 100.0, 60.0), "In_Cutout.gcode");
        p_cutout.tx = 400.0; p_cutout.ty = 400.0;  // Inside concave notch -> must be OOB

        std::vector<NestedGCodePart> pvec = {p_in, p_cutout};
        update_nester_layout_status(pvec, poly_bed);
        assert(!pvec[0].out_of_bounds);
        assert(pvec[1].out_of_bounds);

        auto_nest_parts(pvec, poly_bed);
        assert(!pvec[0].out_of_bounds && !pvec[1].out_of_bounds);
        assert(!pvec[0].overlapping && !pvec[1].overlapping);

        std::string pb = export_merged_gcode(pvec, poly_bed);
        NesterBedConfig loaded_pb;
        std::vector<NestedGCodePart> reloaded_p;
        std::string err;
        assert(load_nester_bundle_gcode(pb, loaded_pb, reloaded_p, &err));
        assert(loaded_pb.use_polygon && loaded_pb.polygon.size() == 6);
    }

    std::cout << "GCODE_NESTER_TEST: PASSED (meta + true path collision + flip G2/G3 + 90deg IJ + 3D sim + merge + TSP order + bundle reload + polygon bed)\n";
    return 0;
}
