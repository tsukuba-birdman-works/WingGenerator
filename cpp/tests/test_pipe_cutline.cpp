#include "winggen/pipe_cutline.h"
#include "winggen/project.h"
#include "winggen/rib_engine.h"

#include <cassert>
#include <cmath>
#include <filesystem>
#include <iostream>

using namespace winggen;

static void test_single_end_parity_with_go() {
    // Exact check against pipe-cutline-generator-main/generator.go:
    // cutDiameter = 20.0 (b = 10.0), joinDiameter = 48.6 (a = 24.3), angleDeg = 45.0
    double cut_d = 20.0;
    double join_d = 48.6;
    double angle = 45.0;
    auto res = calculate_single_end_cutline(cut_d, join_d, angle, "20x48.6@45");
    assert(res.ok);
    assert(!res.double_ended);
    assert(!res.cut_lines_a.empty());
    assert(res.cut_lines_b.empty());

    double a = join_d * 0.5;
    double b = cut_d * 0.5;
    double theta = angle * M_PI / 180.0;
    double expected_width = 2.0 * M_PI * b;
    assert(std::abs(res.width - expected_width) < 1e-6);

    // At phi = 0 (t = 0 in generator.go): x = 0, y = sqrt(a^2 - b^2) / sin(theta)
    double expected_y_at_0 = std::sqrt(a * a - b * b) / std::sin(theta);
    // Find segment touching x == 0
    double best_dx = 1e9;
    double y_at_0 = 0.0;
    for (const auto& s : res.cut_lines_a) {
        if (std::abs(s.x1) < best_dx) { best_dx = std::abs(s.x1); y_at_0 = s.y1; }
        if (std::abs(s.x2) < best_dx) { best_dx = std::abs(s.x2); y_at_0 = s.y2; }
    }
    assert(best_dx < 0.2);
    assert(std::abs(y_at_0 - expected_y_at_0) < 0.05);

    // Max y at phi = +pi/2: y = (a + b * cos(theta)) / sin(theta)
    double expected_ymax = (a + b * std::cos(theta)) / std::sin(theta);
    // Frame height = yMax + 10.0
    assert(std::abs(res.y_max - (expected_ymax + 10.0)) < 0.1);

    std::cout << "[PASS] Single-end parity with generator.go: width=" << res.width
              << " y(0)=" << y_at_0 << " (exp " << expected_y_at_0 << ")"
              << " y_max=" << res.y_max << " (exp " << (expected_ymax + 10.0) << ")\n";
}

static void test_double_end_length_and_phase() {
    auto res = calculate_double_end_cutline(12.0, 30.0, 45.0, 20.0, 60.0, 150.0, 30.0, "DoubleEndTest");
    assert(res.ok);
    assert(res.double_ended);
    assert(!res.cut_lines_a.empty());
    assert(!res.cut_lines_b.empty());
    assert(res.min_wall_len_mm > 50.0 && res.max_wall_len_mm < 150.0);
    assert(res.height > 100.0 && res.height < 160.0);

    std::string dxf = generate_pipe_cutline_dxf_string(res);
    assert(dxf.find("CUTLINE") != std::string::npos);
    assert(dxf.find("FRAME") != std::string::npos);
    assert(dxf.find("AXIS") != std::string::npos);
    assert(dxf.find("EOF") != std::string::npos);

    std::cout << "[PASS] Double-end analytical: L=150mm, wall=[" << res.min_wall_len_mm
              << ", " << res.max_wall_len_mm << "] mm, height=" << res.height << " mm\n";

    // Scaling test (e.g. +2% circumference for paper thickness, 1.0x axial length)
    auto scaled = scale_pipe_cutline_result(res, 1.02, 1.00);
    assert(scaled.ok);
    assert(std::abs(scaled.width - res.width * 1.02) < 1e-6);
    assert(std::abs(scaled.height - res.height * 1.00) < 1e-6);
    std::cout << "[PASS] Output scaling: width " << res.width << " -> " << scaled.width
              << " (x1.02), height " << res.height << " -> " << scaled.height << " (x1.00)\n";
}

static void test_wing_extraction() {
    const char* presets[] = {
        "preset/27_1.json",
        "preset/27_0.json",
        "preset/27_3.json",
        "preset/27_4.json",
        "preset/test.json",
    };
    int tested = 0;
    for (const char* p : presets) {
        if (!std::filesystem::exists(p)) continue;
        auto cfg = load_project_json(p);
        RibEngine eng;
        std::vector<RibResult> ribs;
        ribs.reserve(cfg.y_positions.size());
        for (size_t i = 0; i < cfg.y_positions.size(); ++i) {
            ribs.push_back(eng.generate_rib_at_y(cfg, cfg.y_positions[i], static_cast<int>(i)));
        }
        auto parts = extract_wing_pipe_parts(cfg, ribs);
        std::cout << "[INFO] " << p << ": extracted " << parts.size() << " pipe parts\n";
        std::vector<PipeCutlineResult> results;
        for (const auto& sp : parts) {
            auto r = calculate_pipe_cutline(sp);
            std::cout << "  - " << sp.name << " [" << sp.category << "] "
                      << (sp.double_ended ? "DOUBLE" : "SINGLE")
                      << " OD=" << sp.cut_diameter << " L=" << sp.center_length_mm
                      << " ok=" << r.ok
                      << " wall=[" << r.min_wall_len_mm << ", " << r.max_wall_len_mm << "]"
                      << (r.ok ? "" : (" ERR=" + r.error_msg)) << "\n";
            assert(r.ok);
            results.push_back(r);
        }
        if (!results.empty()) {
            std::string out_dxf = "/tmp/test_pipe_all_" + std::to_string(tested) + ".dxf";
            assert(export_all_pipe_cutlines_dxf(out_dxf, results));
            assert(std::filesystem::exists(out_dxf));
            std::filesystem::remove(out_dxf);

            // Also verify 1:1 multi-page vector PDF export (A4 with 10mm margin & tiling)
            std::string out_pdf = "/tmp/test_pipe_all_" + std::to_string(tested) + ".pdf";
            PipePdfExportOptions popt;
            popt.paper_w_mm = 210.0;
            popt.paper_h_mm = 297.0;
            popt.margin_mm = 10.0;
            popt.allow_tiling = true;
            std::string perr;
            int np = export_pipe_cutlines_pdf(out_pdf, results, popt, &perr);
            assert(np > 0);
            assert(std::filesystem::exists(out_pdf));
            std::cout << "  -> PDF (A4, margin=10mm): " << np << " page(s)\n";
            std::filesystem::remove(out_pdf);
        }
        ++tested;
    }
    assert(tested > 0);
    std::cout << "[PASS] Wing pipe extraction & All-in-One DXF export (" << tested << " presets)\n";
}

int main() {
    test_single_end_parity_with_go();
    test_double_end_length_and_phase();
    test_wing_extraction();
    std::cout << "ALL PIPE CUTLINE TESTS PASSED.\n";
    return 0;
}
