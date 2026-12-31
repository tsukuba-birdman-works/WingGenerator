#pragma once

#include "winggen/geom2d.h"

#include <optional>
#include <string>
#include <vector>

namespace winggen {

enum class NesterMachineMode {
    Milling = 0,     // 3-Axis CNC Milling (X/Y/Z)
    FoamCutter = 1,  // 2-DOF (X/Y) or 4-Axis (X/Y/A/Z or X/Y/U/V) Hot-Wire Foam Cutter
};

enum class TransitionCurveType {
    Straight = 0,    // Direct straight line
    Polyline = 1,    // Multi-waypoint polyline
    Bezier = 2,      // Smooth Bezier curve guided by control points
};

// Editable inter-part travel path (especially critical for hot-wire foam cutting)
struct NesterTransitionPath {
    TransitionCurveType type = TransitionCurveType::Straight;
    std::vector<Vec2> control_points;  // Intermediate waypoints (Polyline) or Bezier control points (world mm)
    double feed_mm_min = 0.0;          // 0 = use bed.foam_travel_feed
    bool use_g0_rapid = false;         // false = G1 (hot wire ON through foam), true = G0
    int bezier_samples = 24;
};

// Parsed machining metadata from G-code header comments / modal commands
struct GCodeMetadata {
    std::optional<double> mat_thick_mm;
    std::optional<double> spindle_rpm;
    std::optional<double> feed_rate;
    std::optional<double> tool_dia_mm;
    double safe_z_mm = 5.0;

    // Foam Cutter specific metadata
    bool is_foam_gcode = false;
    bool is_4axis_foam = false;
    char ax_lh = 'X';
    char ax_lv = 'Y';
    char ax_rh = 'A';
    char ax_rv = 'Z';
    std::string spindle_cmd = "M3";
};

struct GCodeWord {
    char letter = 0;
    double value = 0.0;
    std::string raw;
};

struct GCodeParsedLine {
    std::vector<GCodeWord> words;
    std::string comment;
    std::string raw;
};

struct GCodeSegment2D {
    Vec2 p0;
    Vec2 p1;
    double z0 = 0.0;
    double z1 = 0.0;
    double feed = 1000.0;
    bool is_rapid = false;
};

// A single 3D step in the merged simulation timeline
struct SimSegment3D {
    double x0 = 0.0, y0 = 0.0, z0 = 0.0;
    double x1 = 0.0, y1 = 0.0, z1 = 0.0;
    // Right tower coords for 4-axis/2-DOF Foam simulation (drawn at span Z = foam_block_span_mm)
    double rx0 = 0.0, ry0 = 0.0;
    double rx1 = 0.0, ry1 = 0.0;
    double length_mm = 0.0;
    double duration_s = 0.0;
    double cum_time_s = 0.0;
    int part_index = 0;
    bool is_rapid = false;
    bool is_foam = false;
    bool is_transition = false;
};

// A single loaded G-code part placed on the rectangular material bed
struct NestedGCodePart {
    int id = 0;
    std::string name;
    std::string source_path;
    std::string raw_gcode;
    std::vector<GCodeParsedLine> parsed_lines;
    GCodeMetadata meta;

    // Local 3D preview segments (arcs already tessellated); Left tower (Lh, Lv) in Foam mode
    std::vector<GCodeSegment2D> segments;
    // Right tower (Rh, Rv) segments when meta.is_4axis_foam == true
    std::vector<GCodeSegment2D> segments_r;
    Vec2 local_min{0.0, 0.0};
    Vec2 local_max{0.0, 0.0};
    Vec2 local_center{0.0, 0.0};

    // Transform on material bed: mirror around local_center -> rotate by rot_deg -> translate (tx, ty)
    double tx = 0.0;
    double ty = 0.0;
    double rot_deg = 0.0;
    bool mirror_x = false;
    bool mirror_y = false;

    bool visible = true;
    int color_index = 0;

    // Runtime validation flags
    bool out_of_bounds = false;
    bool overlapping = false;
    Vec2 world_min{0.0, 0.0};
    Vec2 world_max{0.0, 0.0};
};

struct NesterBedConfig {
    NesterMachineMode machine_mode = NesterMachineMode::Milling;
    double width_mm = 1800.0;
    double height_mm = 900.0;
    bool use_polygon = false;          // false: rectangle [0,W]x[0,H], true: arbitrary polygon
    Poly2D polygon;                    // Arbitrary bed outline vertices (mm, >=3 pts when use_polygon)
    double part_gap_mm = 10.0;
    double collision_margin_mm = 2.0;  // Extra safety clearance beyond tool diameter / kerf
    double safe_z_mm = 5.0;
    bool allow_90deg_auto = true;

    // Foam Cutter mode settings
    double foam_kerf_mm = 1.5;         // Used for clearance check in Foam mode
    double foam_travel_feed = 150.0;   // Default G1 inter-part travel feedrate (mm/min)
    double foam_block_span_mm = 800.0; // Foam block span for 3D ruled-surface simulation
    double foam_wire_dist_mm = 1000.0; // Wire tower distance
    bool foam_wire_always_on = true;   // Keep hot wire ON across inter-part transitions
    bool foam_return_home = false;     // Optional return to (0,0) after last part (off by default)

    // Editable inter-part transition paths:
    //   [0]: Origin (0,0) -> Part 0 entry
    //   [k]: Part (k-1) exit -> Part k entry  (1 <= k < N)
    //   [N]: Part (N-1) exit -> Origin (0,0)  (when foam_return_home)
    std::vector<NesterTransitionPath> transitions;
};

// Return effective bed outline polygon (rectangle or custom polygon) and its bounding box
Poly2D effective_bed_polygon(const NesterBedConfig& bed);
void bed_bounds(const NesterBedConfig& bed, double& x0, double& y0, double& x1, double& y1);

struct NesterValidation {
    bool ok = true;
    std::string error_msg;
};

// Parse G-code text into a NestedGCodePart (extracts metadata, 3D segments, and local bounds)
NestedGCodePart parse_gcode_part(const std::string& gcode_text,
                                 const std::string& name,
                                 const std::string& source_path = "");

// Load a G-code file from disk and parse it
std::optional<NestedGCodePart> load_gcode_part_file(const std::string& filepath,
                                                    std::string* err_out = nullptr);

// Validate metadata compatibility (thickness, spindle speed, cut feed rate, tool dia; or Foam 2D/4-axis & wire S)
NesterValidation check_metadata_compatible(const GCodeMetadata& ref,
                                           const GCodeMetadata& cand,
                                           const std::string& cand_name,
                                           NesterMachineMode mode = NesterMachineMode::Milling);

// Ensure bed.transitions has size (visible_parts + 1)
void ensure_nester_transitions(NesterBedConfig& bed, size_t visible_part_count);

// Sample a transition path (Straight / Polyline / Bezier) from p_start to p_end
Poly2D sample_transition_path(const Vec2& p_start, const Vec2& p_end, const NesterTransitionPath& tr);

// Auto-generate a 2-waypoint detour avoiding intervening parts between p_start and p_end
NesterTransitionPath auto_route_transition_path(const Vec2& p_start,
                                                const Vec2& p_end,
                                                const std::vector<NestedGCodePart>& parts,
                                                int ignore_part_a,
                                                int ignore_part_b,
                                                const NesterBedConfig& bed,
                                                TransitionCurveType desired_type = TransitionCurveType::Bezier);

// Check which transition legs intersect other placed parts (returns bool per leg + optional hit markers)
std::vector<bool> check_transition_collisions(const std::vector<NestedGCodePart>& parts,
                                              const NesterBedConfig& bed,
                                              std::vector<Vec2>* hit_pts_out = nullptr);

// World-space entry/exit points for both Left and Right towers (in 2-DOF/Milling, Right == Left)
struct PartEndpointsWorld {
    Vec2 l_entry{0.0, 0.0};
    Vec2 l_exit{0.0, 0.0};
    Vec2 r_entry{0.0, 0.0};
    Vec2 r_exit{0.0, 0.0};
};
PartEndpointsWorld part_endpoints_world(const NestedGCodePart& part);

// Transform a 2D point from part-local coords to world bed coords (mirror -> rotate -> translate)
Vec2 transform_part_point(const NestedGCodePart& part, const Vec2& pt);

// Recompute world bounds, out-of-bounds (including tool radius), and TRUE trajectory-to-trajectory
// collision (actual cutting path + tool_dia + bed.collision_margin_mm).
// Optionally outputs collision midpoint markers in `collision_pts_out`.
void update_nester_layout_status(std::vector<NestedGCodePart>& parts,
                                 const NesterBedConfig& bed,
                                 std::vector<Vec2>* collision_pts_out = nullptr);

// Shelf-pack all visible parts inside [0, bed.width_mm] x [0, bed.height_mm]
void auto_nest_parts(std::vector<NestedGCodePart>& parts,
                     const NesterBedConfig& bed,
                     std::vector<Vec2>* collision_pts_out = nullptr);

// Transform a single part's G-code lines according to its (mirror_x, mirror_y, rot_deg, tx, ty).
// Preserves modal X/Y tracking, swaps G2<->G3 on odd mirror, and transforms arc (I, J) vectors.
std::string transform_part_gcode(const NestedGCodePart& part,
                                 bool strip_header = false,
                                 bool strip_footer = false);

// Export all visible parts into a single merged G-code program (with embedded Nester bundle metadata)
std::string export_merged_gcode(const std::vector<NestedGCodePart>& parts,
                                const NesterBedConfig& bed);

// Check whether a G-code text contains embedded WingGenerator Nester bundle metadata
bool is_nester_bundle_gcode(const std::string& gcode_text);

// Reload a previously exported Nester merged G-code back into bed config + editable parts
bool load_nester_bundle_gcode(const std::string& gcode_text,
                              NesterBedConfig& bed_out,
                              std::vector<NestedGCodePart>& parts_out,
                              std::string* err_out = nullptr);

// World-space entry (first XY) and exit (last XY) points of a placed part
std::pair<Vec2, Vec2> part_entry_exit_world(const NestedGCodePart& part);

// Total inter-part XY rapid (air) travel distance from (0,0) through all visible parts in order
double compute_inter_part_rapid_distance(const std::vector<NestedGCodePart>& parts);

// Reorder visible parts in-place to minimize total inter-part rapid (air) travel distance
// Uses exact Held-Karp DP for N <= 14 and multi-start Nearest-Neighbor + Or-opt local search for N > 14
void optimize_cutting_order(std::vector<NestedGCodePart>& parts,
                            double* before_dist_out = nullptr,
                            double* after_dist_out = nullptr);

// Build unified 3D simulation timeline across all visible parts (including safe-Z retracts between parts)
std::vector<SimSegment3D> build_merged_simulation_3d(const std::vector<NestedGCodePart>& parts,
                                                     const NesterBedConfig& bed,
                                                     double rapid_feed_mm_min = 3000.0);

}  // namespace winggen
