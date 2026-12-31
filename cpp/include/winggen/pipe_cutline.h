#pragma once

#include "winggen/geom2d.h"
#include "winggen/project.h"
#include "winggen/rib_engine.h"

#include <array>
#include <string>
#include <vector>

namespace winggen {

struct PipeCutSegment2D {
    double x1 = 0.0, y1 = 0.0;
    double x2 = 0.0, y2 = 0.0;
};

struct PipeCutText {
    double x = 0.0;
    double y = 0.0;
    double height = 2.5;
    std::string content;
};

// Joining cylinder description in 3D wing coordinates (supports circular & elliptical spars)
struct PipeJoinEnd3D {
    bool enabled = false;
    std::string target_name;
    std::array<double, 3> origin{0.0, 0.0, 0.0};   // Point on joining pipe centerline
    std::array<double, 3> axis{0.0, 1.0, 0.0};     // Unit axis of joining pipe
    std::array<double, 3> e_h{1.0, 0.0, 0.0};      // Unit semi-axis H (perpendicular to axis)
    std::array<double, 3> e_v{0.0, 0.0, 1.0};      // Unit semi-axis V (perpendicular to axis & e_h)
    double dia_h = 20.0;                           // Joining pipe diameter along e_h (mm)
    double dia_v = 20.0;                           // Joining pipe diameter along e_v (mm)
    double angle_deg = 90.0;                       // Nominal intersection angle (0 < deg <= 90)
};

// Specification of a single wing pipe part (auto-extracted from ProjectConfig or manual)
struct PipeCutPartSpec {
    std::string name;
    std::string category;        // "Connector", "DiagSpar", "RearSpar", "Manual"
    double cut_diameter = 10.0;  // Outer diameter of pipe being cut (mm)
    bool double_ended = false;   // true: both End A and End B cut on one length-accurate wrap sheet
    bool use_3d_exact = false;   // true: compute exact 3D ray-cylinder intersection (handles offsets/ellipses/skew)

    // 3D pipe centerline (when use_3d_exact == true)
    std::array<double, 3> p_a{0.0, 0.0, 0.0};
    std::array<double, 3> p_b{0.0, 0.0, 100.0};
    PipeJoinEnd3D end_a;
    PipeJoinEnd3D end_b;

    // Analytical / manual parameters (also populated as summary for 3D parts)
    double join_dia_a = 20.0;
    double angle_a_deg = 90.0;
    double join_dia_b = 20.0;
    double angle_b_deg = 90.0;
    double center_length_mm = 100.0;  // Center-to-center length between joining axes (mm)
    double phase_deg = 0.0;           // Rotational phase between End A and End B (deg)
    double single_end_margin_mm = 10.0;  // Extra straight margin on single-end template (matches generator.go = 10mm)
};

// Computed 2D wrap template (ready for 2D preview and DXF export)
struct PipeCutlineResult {
    bool ok = false;
    std::string error_msg;
    std::string name;
    bool double_ended = false;

    double cut_diameter = 0.0;
    double join_dia_a = 0.0;
    double angle_a_deg = 90.0;
    double join_dia_b = 0.0;
    double angle_b_deg = 90.0;
    double center_length_mm = 0.0;
    double min_wall_len_mm = 0.0;
    double max_wall_len_mm = 0.0;

    std::vector<PipeCutSegment2D> cut_lines_a;   // Bottom / End A miter curve
    std::vector<PipeCutSegment2D> cut_lines_b;   // Top / End B miter curve (non-empty when double_ended)
    std::vector<PipeCutSegment2D> frame_lines;   // Outer wrap border + center vertical + 30mm horizontal reference
    std::vector<PipeCutSegment2D> axis_lines;    // ±90 deg axial alignment lines
    std::vector<PipeCutText> texts;

    double y_min = 0.0;
    double y_max = 0.0;
    double width = 0.0;   // Wrap circumference 2 * pi * r_cut
    double height = 0.0;  // Total template height (y_max - y_min)
};

// Calculate single-end pipe cutline (exact match to pipe-cutline-generator-main/generator.go)
PipeCutlineResult calculate_single_end_cutline(double cut_dia,
                                               double join_dia,
                                               double angle_deg,
                                               const std::string& label = "",
                                               double top_margin_mm = 10.0);

// Calculate double-end analytical pipe cutline with exact center-to-center length & relative phase
PipeCutlineResult calculate_double_end_cutline(double cut_dia,
                                               double join_dia_a, double angle_a_deg,
                                               double join_dia_b, double angle_b_deg,
                                               double center_length_mm,
                                               double phase_deg = 0.0,
                                               const std::string& label = "");

// Calculate cutline from a PipeCutPartSpec (uses exact 3D ray-cylinder intersection when spec.use_3d_exact)
PipeCutlineResult calculate_pipe_cutline(const PipeCutPartSpec& spec);

// Automatically extract all pipe parts (Connectors V/Y, Diagonal Spars, Rear Spar) from a wing project
std::vector<PipeCutPartSpec> extract_wing_pipe_parts(const ProjectConfig& cfg,
                                                     const std::vector<RibResult>& ribs);

// Return a scaled copy of a PipeCutlineResult (scale_x = circumference, scale_y = axial length).
// Used to compensate for paper thickness when wrapping around a pipe or printer scaling drift.
PipeCutlineResult scale_pipe_cutline_result(const PipeCutlineResult& src,
                                            double scale_x,
                                            double scale_y);

// Generate ASCII DXF content for a single cutline template
std::string generate_pipe_cutline_dxf_string(const PipeCutlineResult& res);

// Export a single pipe cutline template to DXF
bool export_pipe_cutline_dxf(const std::string& filepath, const PipeCutlineResult& res);

// Export multiple pipe cutline templates arranged neatly onto a single All-in-One DXF sheet
bool export_all_pipe_cutlines_dxf(const std::string& filepath,
                                  const std::vector<PipeCutlineResult>& results);

// Export each pipe cutline template as an individual DXF file into out_dir
int export_pipe_cutlines_dir(const std::string& out_dir,
                             const std::string& prefix,
                             const std::vector<PipeCutlineResult>& results);

// Paper layout options for 1:1 true-scale printable PDF export
struct PipePdfExportOptions {
    double paper_w_mm = 210.0;        // Paper width (portrait base, mm; e.g. A4=210, A3=297)
    double paper_h_mm = 297.0;        // Paper height (portrait base, mm; e.g. A4=297, A3=420)
    int orientation = 0;              // 0 = Auto (pick best fit), 1 = Portrait, 2 = Landscape
    double margin_mm = 10.0;          // Unprintable printer margin on all 4 sides (mm)
    double part_gap_mm = 8.0;         // Spacing between packed templates (mm)
    bool allow_tiling = true;         // Split oversized long pipes across multiple pages with match lines
    double tile_overlap_mm = 10.0;    // Overlap / glue tab margin on tiled pages (mm)
    bool draw_scale_bar = true;       // Draw 50mm 1:1 verification ruler & page footer
    double scale_x = 1.0;             // Output scale factor along circumference X (e.g. paper thickness compensation)
    double scale_y = 1.0;             // Output scale factor along axial length Y
    std::string paper_label = "A4";   // Paper name shown in footer
};

// Export one or more pipe cutline templates to a 1:1 true-scale multi-page vector PDF.
// Returns the number of pages written (0 on failure).
int export_pipe_cutlines_pdf(const std::string& filepath,
                             const std::vector<PipeCutlineResult>& results,
                             const PipePdfExportOptions& opt,
                             std::string* err_out = nullptr);

}  // namespace winggen
