#include "launcher_ui.h"
#include "file_dialog.h"
#include "ui_theme.h"

#include "winggen/cam_engine.h"

#include <imgui.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <sstream>

namespace fs = std::filesystem;

namespace winggen {

namespace {

constexpr double kPi = 3.14159265358979323846;

struct Vec3f64 {
    double x = 0.0, y = 0.0, z = 0.0;
};

Vec3f64 cross3(const Vec3f64& a, const Vec3f64& b) {
    return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
double dot3(const Vec3f64& a, const Vec3f64& b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
Vec3f64 norm3(const Vec3f64& a) {
    double L = std::sqrt(dot3(a, a));
    return (L > 1e-12) ? Vec3f64{a.x / L, a.y / L, a.z / L} : Vec3f64{0.0, 0.0, 1.0};
}

// Split trajectory into cut segments vs travel/return segments (matches Python get_trajectory_segments)
void split_trajectory_segments(const Poly2D& pts,
                               std::vector<std::pair<size_t, size_t>>& cuts,
                               std::vector<std::pair<size_t, size_t>>& travels,
                               double jump_thresh = 25.0) {
    cuts.clear();
    travels.clear();
    if (pts.size() < 2) return;
    std::vector<size_t> jumps;
    for (size_t i = 0; i + 1 < pts.size(); ++i) {
        if (dist(pts[i], pts[i + 1]) > jump_thresh) jumps.push_back(i);
    }
    if (jumps.empty()) {
        cuts.push_back({0, pts.size()});
        return;
    }
    size_t curr_start = 0;
    for (size_t j : jumps) {
        cuts.push_back({curr_start, j + 1});
        if (j + 2 < pts.size() && dist(pts[j + 1], pts[0]) < 1.0) {
            travels.push_back({j, j + 3});
            curr_start = j + 2;
        } else {
            travels.push_back({j, j + 2});
            curr_start = j + 1;
        }
    }
    if (curr_start < pts.size()) cuts.push_back({curr_start, pts.size()});
}

void draw_dashed_line(ImDrawList* dl, ImVec2 a, ImVec2 b, ImU32 col, float thickness, float dash = 7.0f, float gap = 5.0f) {
    float dx = b.x - a.x, dy = b.y - a.y;
    float L = std::hypot(dx, dy);
    if (L < 1e-3f) return;
    float ux = dx / L, uy = dy / L;
    float t = 0.0f;
    while (t < L) {
        float t1 = std::min(L, t + dash);
        dl->AddLine(ImVec2(a.x + ux * t, a.y + uy * t),
                    ImVec2(a.x + ux * t1, a.y + uy * t1), col, thickness);
        t += dash + gap;
    }
}

void draw_direction_arrow(ImDrawList* dl, ImVec2 pos, double angle_rad, ImU32 col) {
    // Screen Y is downward, Cartesian Y is upward -> flip angle sign
    float ca = static_cast<float>(std::cos(-angle_rad));
    float sa = static_cast<float>(std::sin(-angle_rad));
    auto rot = [&](float lx, float ly) -> ImVec2 {
        return ImVec2(pos.x + lx * ca - ly * sa, pos.y + lx * sa + ly * ca);
    };
    ImVec2 p0 = rot(9.0f, 0.0f);
    ImVec2 p1 = rot(-6.0f, -5.0f);
    ImVec2 p2 = rot(-2.5f, 0.0f);
    ImVec2 p3 = rot(-6.0f, 5.0f);
    dl->AddTriangleFilled(p0, p1, p2, col);
    dl->AddTriangleFilled(p0, p2, p3, col);
}

void load_foam_project_json(FoamCamState& st, const std::string& path) {
    if (!fs::exists(path)) {
        st.status_msg = "ファイルが見つかりません: " + path;
        return;
    }
    try {
        st.store.load_json(path);
        st.cfg = load_project_json(path);
        st.json_path = path;
        st.fs = load_foam_settings(st.store);
        st.root_idx = 0;
        st.tip_idx = std::max(0, static_cast<int>(st.cfg.y_positions.size()) - 1);
        if (st.cfg.y_positions.size() >= 2) {
            st.root_rib = st.engine.generate_rib_at_y(st.cfg, st.cfg.y_positions[st.root_idx], st.root_idx);
            st.tip_rib = st.engine.generate_rib_at_y(st.cfg, st.cfg.y_positions[st.tip_idx], st.tip_idx);
            st.fs.block_width = std::abs(st.cfg.y_positions[st.tip_idx] - st.cfg.y_positions[st.root_idx]);
        }
        st.loaded = true;
        st.need_recompute = true;
        st.need_fit_2d = true;
        st.need_fit_3d = true;
        st.status_msg = "プロジェクト読込: " + path;
    } catch (const std::exception& e) {
        st.status_msg = std::string("読込エラー: ") + e.what();
    }
}

void recompute_foam_preview(FoamCamState& st) {
    Poly2D p_root, p_tip;
    if (st.source_mode == 0) {
        // DXF Profile mode (matches Python PySideFoamCutterWindow)
        if (st.root_profile.size() < 2 && !st.root_dxf_path.empty()) {
            std::string err;
            st.root_profile = parse_foam_dxf_profile(st.root_dxf_path, &err);
            if (!err.empty()) st.status_msg = err;
        }
        if (st.tip_profile.size() < 2 && !st.tip_dxf_path.empty()) {
            std::string err;
            st.tip_profile = parse_foam_dxf_profile(st.tip_dxf_path, &err);
            if (!err.empty()) st.status_msg = err;
        }
        p_root = st.root_profile;
        p_tip = st.tip_profile;
    } else if (st.loaded && !st.cfg.y_positions.empty()) {
        int n = static_cast<int>(st.cfg.y_positions.size());
        st.root_idx = std::clamp(st.root_idx, 0, n - 1);
        st.tip_idx = std::clamp(st.tip_idx, 0, n - 1);
        st.root_rib = st.engine.generate_rib_at_y(st.cfg, st.cfg.y_positions[st.root_idx], st.root_idx);
        st.tip_rib = st.engine.generate_rib_at_y(st.cfg, st.cfg.y_positions[st.tip_idx], st.tip_idx);
        auto pick = [&](const RibResult& r) -> const Poly2D& {
            if (st.target_idx == 0 && !r.plank_poly_rot.empty()) return r.plank_poly_rot;
            if (st.target_idx == 2 && !r.te_part_coords.empty()) return r.te_part_coords;
            return r.final_rib_orig;
        };
        p_root = pick(st.root_rib);
        p_tip = pick(st.tip_rib);
        // Shift to main spar origin (0,0), matching Python export_single_poly_dxf(..., c_m)
        for (auto& pt : p_root) { pt.x -= st.root_rib.c_m.x; pt.y -= st.root_rib.c_m.y; }
        for (auto& pt : p_tip)  { pt.x -= st.tip_rib.c_m.x;  pt.y -= st.tip_rib.c_m.y; }
        double sp = std::abs(st.cfg.y_positions[st.tip_idx] - st.cfg.y_positions[st.root_idx]);
        if (sp > 1.0) st.fs.block_width = sp;
    }

    if (p_root.size() < 2 || p_tip.size() < 2) {
        st.traj = FoamTrajectory{};
        st.has_result = false;
        return;
    }

    // Match Python pyside_foam_mode.py L1625-1627: Right -> Left=Tip, Right=Root; Left -> Left=Root, Right=Tip
    bool is_right = (st.fs.wing_type != "Left" && st.fs.wing_type != "left" && st.fs.wing_type != "左");
    const Poly2D& left_p = is_right ? p_tip : p_root;
    const Poly2D& right_p = st.fs.simplify_te_2dof ? left_p : (is_right ? p_root : p_tip);

    st.traj = compute_foam_trajectory(left_p, right_p, st.fs);
    if (st.traj.ok) {
        st.last_result.trajectory = st.traj;
        st.last_result.gcode = generate_foam_gcode_string(st.traj, st.fs);
        st.last_result.ok = !st.last_result.gcode.empty();
        st.last_result.block_span = st.traj.block_width;
        st.last_result.point_count = static_cast<int>(st.traj.traj_xy.size());
        double path_len = 0.0;
        for (size_t i = 1; i < st.traj.traj_xy.size(); ++i) {
            path_len += dist(st.traj.traj_xy[i - 1], st.traj.traj_xy[i]);
        }
        st.last_result.total_path_mm = path_len;
        st.has_result = true;
    } else {
        st.has_result = false;
        st.status_msg = st.traj.error_msg;
    }
    st.need_recompute = false;
}

void draw_foam_2d_cad(FoamCamState& st, bool is_light) {
    ImGuiIO& io = ImGui::GetIO();
    ImVec2 c_pos = ImGui::GetCursorScreenPos();
    ImVec2 c_sz = ImGui::GetContentRegionAvail();
    if (c_sz.x < 50.0f) c_sz.x = 50.0f;
    if (c_sz.y < 50.0f) c_sz.y = 50.0f;

    const Poly2D& traj = (st.view_axis == 0) ? st.traj.traj_xy : st.traj.traj_az;
    const Poly2D& foam = (st.view_axis == 0) ? st.traj.foam_xy : st.traj.foam_az;

    auto fit_2d = [&]() {
        double x0 = st.fs.entry_x, x1 = st.fs.entry_x;
        double y0 = st.fs.entry_y, y1 = st.fs.entry_y;
        auto exp = [&](const Poly2D& p) {
            for (const auto& pt : p) {
                x0 = std::min(x0, pt.x); x1 = std::max(x1, pt.x);
                y0 = std::min(y0, pt.y); y1 = std::max(y1, pt.y);
            }
        };
        exp(traj);
        exp(foam);
        double w = std::max(50.0, x1 - x0);
        double h = std::max(50.0, y1 - y0);
        st.cam_cx = 0.5 * (x0 + x1);
        st.cam_cy = 0.5 * (y0 + y1);
        double sx = (c_sz.x * 0.80) / w;
        double sy = (c_sz.y * 0.78) / h;
        st.cam_scale = std::clamp(std::min(sx, sy), 0.05, 50.0);
    };

    if (st.need_fit_2d && !traj.empty()) {
        fit_2d();
        st.need_fit_2d = false;
    }

    ImGui::InvisibleButton("##Foam2DCanvas", c_sz,
                           ImGuiButtonFlags_MouseButtonLeft |
                               ImGuiButtonFlags_MouseButtonRight |
                               ImGuiButtonFlags_MouseButtonMiddle);
    bool hovered = ImGui::IsItemHovered();

    auto w2s = [&](double wx, double wy) -> ImVec2 {
        return ImVec2(
            c_pos.x + static_cast<float>(0.5 * c_sz.x + (wx - st.cam_cx) * st.cam_scale),
            c_pos.y + static_cast<float>(0.5 * c_sz.y - (wy - st.cam_cy) * st.cam_scale)
        );
    };
    auto s2w = [&](ImVec2 sp) -> Vec2 {
        return {
            st.cam_cx + (sp.x - c_pos.x - 0.5 * c_sz.x) / st.cam_scale,
            st.cam_cy - (sp.y - c_pos.y - 0.5 * c_sz.y) / st.cam_scale
        };
    };

    // Mouse interaction: Wheel zoom, Right/Middle pan, Double-click fit, Left-drag Entry Handle
    if (hovered && std::abs(io.MouseWheel) > 0.0f) {
        Vec2 before = s2w(io.MousePos);
        double factor = (io.MouseWheel > 0.0f) ? 1.15 : (1.0 / 1.15);
        st.cam_scale = std::clamp(st.cam_scale * factor, 0.05, 80.0);
        Vec2 after = s2w(io.MousePos);
        st.cam_cx += (before.x - after.x);
        st.cam_cy += (before.y - after.y);
    }
    if (hovered && (ImGui::IsMouseDragging(ImGuiMouseButton_Right) || ImGui::IsMouseDragging(ImGuiMouseButton_Middle))) {
        st.cam_cx -= io.MouseDelta.x / st.cam_scale;
        st.cam_cy += io.MouseDelta.y / st.cam_scale;
    }
    if (hovered && ImGui::IsMouseDoubleClicked(ImGuiMouseButton_Left)) {
        fit_2d();
    }

    // Draggable Green X Entry Point Handle & Red Circle Cut Start Handle
    ImVec2 entry_s = w2s(st.fs.entry_x, st.fs.entry_y);
    bool has_traj = !traj.empty();
    ImVec2 start_s = has_traj ? w2s(traj.front().x, traj.front().y) : ImVec2(-1e5f, -1e5f);
    bool hover_entry = hovered && (std::hypot(io.MousePos.x - entry_s.x, io.MousePos.y - entry_s.y) <= 15.0f);
    bool hover_start = hovered && has_traj && !st.traj.custom_plank_applied && !st.traj.custom_te_applied &&
                       (std::hypot(io.MousePos.x - start_s.x, io.MousePos.y - start_s.y) <= 15.0f);

    if (hovered && ImGui::IsMouseClicked(ImGuiMouseButton_Left)) {
        if (hover_entry) {
            st.dragging_entry = true;
        } else if (hover_start) {
            st.dragging_start = true;
            st.drag_start_orig_shift = st.fs.shift_pct;
            st.drag_start_ref_traj = traj;
        }
    }
    if (st.dragging_entry) {
        if (ImGui::IsMouseDown(ImGuiMouseButton_Left)) {
            Vec2 mw = s2w(io.MousePos);
            st.fs.entry_x = std::round(mw.x * 10.0) / 10.0;
            st.fs.entry_y = std::round(mw.y * 10.0) / 10.0;
            if (st.traj.ok) {
                st.last_result.gcode = generate_foam_gcode_string(st.traj, st.fs);
            }
        } else {
            st.dragging_entry = false;
        }
    }
    if (st.dragging_start) {
        if (ImGui::IsMouseDown(ImGuiMouseButton_Left) && st.drag_start_ref_traj.size() >= 4) {
            Vec2 mw = s2w(io.MousePos);
            const auto& ref = st.drag_start_ref_traj;
            size_t ref_n = (dist(ref.front(), ref.back()) < 1e-2) ? (ref.size() - 1) : ref.size();
            size_t best_i = 0;
            double best_d2 = 1e30;
            for (size_t i = 0; i < ref_n; ++i) {
                double dx = ref[i].x - mw.x;
                double dy = ref[i].y - mw.y;
                double d2 = dx * dx + dy * dy;
                if (d2 < best_d2) { best_d2 = d2; best_i = i; }
            }
            double delta_pct = (ref_n > 0) ? (100.0 * static_cast<double>(best_i) / static_cast<double>(ref_n)) : 0.0;
            double new_shift = std::fmod(st.drag_start_orig_shift + delta_pct, 100.0);
            if (new_shift < 0.0) new_shift += 100.0;
            new_shift = std::round(new_shift * 10.0) / 10.0;
            if (std::abs(new_shift - st.fs.shift_pct) > 1e-4) {
                st.fs.shift_pct = new_shift;
                recompute_foam_preview(st);
            }
        } else {
            st.dragging_start = false;
            st.drag_start_ref_traj.clear();
        }
    }
    if (hover_entry || hover_start || st.dragging_entry || st.dragging_start) {
        ImGui::SetMouseCursor(ImGuiMouseCursor_Hand);
    }

    ImDrawList* dl = ImGui::GetWindowDrawList();
    ImVec2 c_max(c_pos.x + c_sz.x, c_pos.y + c_sz.y);
    dl->PushClipRect(c_pos, c_max, true);

    ImU32 bg_col = is_light ? IM_COL32(244, 247, 251, 255) : IM_COL32(15, 20, 28, 255);
    ImU32 grid_minor = is_light ? IM_COL32(226, 232, 240, 255) : IM_COL32(28, 36, 48, 220);
    ImU32 grid_major = is_light ? IM_COL32(203, 213, 225, 255) : IM_COL32(45, 58, 76, 235);
    ImU32 axis_col = is_light ? IM_COL32(100, 116, 139, 190) : IM_COL32(90, 110, 138, 200);
    ImU32 txt_muted = is_light ? IM_COL32(71, 85, 105, 255) : IM_COL32(148, 163, 184, 255);

    dl->AddRectFilled(c_pos, c_max, bg_col);

    // Dynamic CAD Grid (matches Python FoamCADGraphicsView)
    double px_target = 70.0;
    double raw_step = px_target / std::max(st.cam_scale, 1e-4);
    double mag = std::pow(10.0, std::floor(std::log10(std::max(raw_step, 1e-3))));
    double norm_s = raw_step / mag;
    double major_step = (norm_s < 1.5) ? mag : ((norm_s < 3.5) ? 2.0 * mag : ((norm_s < 7.5) ? 5.0 * mag : 10.0 * mag));
    double minor_step = major_step * 0.5;

    Vec2 w_tl = s2w(c_pos);
    Vec2 w_br = s2w(c_max);
    double gx0 = std::floor(w_tl.x / minor_step) * minor_step;
    double gy0 = std::floor(w_br.y / minor_step) * minor_step;

    for (double gx = gx0; gx <= w_br.x + minor_step; gx += minor_step) {
        bool is_maj = (std::abs(std::fmod(std::abs(gx), major_step)) < minor_step * 0.25);
        ImVec2 p0 = w2s(gx, w_br.y);
        ImVec2 p1 = w2s(gx, w_tl.y);
        dl->AddLine(p0, p1, is_maj ? grid_major : grid_minor, is_maj ? 1.1f : 0.8f);
        if (is_maj) {
            char b[32];
            std::snprintf(b, sizeof(b), "%.0f", gx);
            dl->AddText(ImVec2(p0.x + 3.0f, c_pos.y + 4.0f), txt_muted, b);
        }
    }
    for (double gy = gy0; gy <= w_tl.y + minor_step; gy += minor_step) {
        bool is_maj = (std::abs(std::fmod(std::abs(gy), major_step)) < minor_step * 0.25);
        ImVec2 p0 = w2s(w_tl.x, gy);
        ImVec2 p1 = w2s(w_br.x, gy);
        dl->AddLine(p0, p1, is_maj ? grid_major : grid_minor, is_maj ? 1.1f : 0.8f);
        if (is_maj) {
            char b[32];
            std::snprintf(b, sizeof(b), "%.0f", gy);
            dl->AddText(ImVec2(c_pos.x + 4.0f, p0.y - 14.0f), txt_muted, b);
        }
    }

    // Origin crosshair
    ImVec2 orig = w2s(0.0, 0.0);
    dl->AddLine(ImVec2(c_pos.x, orig.y), ImVec2(c_max.x, orig.y), axis_col, 1.3f);
    dl->AddLine(ImVec2(orig.x, c_pos.y), ImVec2(orig.x, c_max.y), axis_col, 1.3f);

    if (!traj.empty() && !foam.empty()) {
        ImU32 col_traj = (st.view_axis == 0) ? IM_COL32(34, 197, 94, 255) : IM_COL32(245, 158, 11, 255);
        ImU32 col_foam = (st.view_axis == 0) ? IM_COL32(56, 189, 248, 220) : IM_COL32(251, 146, 60, 220);
        ImU32 col_lead = IM_COL32(249, 115, 22, 230);

        std::vector<std::pair<size_t, size_t>> t_cuts, t_travels;
        split_trajectory_segments(traj, t_cuts, t_travels);
        std::vector<std::pair<size_t, size_t>> f_cuts, f_travels;
        split_trajectory_segments(foam, f_cuts, f_travels);

        // Foam cut profile (dashed cyan/orange)
        for (auto [s, e] : f_cuts) {
            for (size_t i = s; i + 1 < e; ++i) {
                draw_dashed_line(dl, w2s(foam[i].x, foam[i].y), w2s(foam[i + 1].x, foam[i + 1].y), col_foam, 1.6f, 6.0f, 4.0f);
            }
        }
        // Machine trajectory (solid green/amber) + travel (orange dashed)
        for (auto [s, e] : t_cuts) {
            std::vector<ImVec2> pts;
            pts.reserve(e - s);
            for (size_t i = s; i < e; ++i) pts.push_back(w2s(traj[i].x, traj[i].y));
            if (pts.size() >= 2) dl->AddPolyline(pts.data(), static_cast<int>(pts.size()), col_traj, ImDrawFlags_None, 2.2f);
        }
        for (auto [s, e] : t_travels) {
            for (size_t i = s; i + 1 < e; ++i) {
                draw_dashed_line(dl, w2s(traj[i].x, traj[i].y), w2s(traj[i + 1].x, traj[i + 1].y), col_lead, 1.8f, 6.0f, 4.0f);
            }
        }

        // Direction arrows along trajectory
        size_t arrow_step = std::max<size_t>(1, traj.size() / 12);
        for (size_t i = arrow_step / 2; i + 1 < traj.size(); i += arrow_step) {
            Vec2 d = traj[i + 1] - traj[i];
            if (norm(d) > 1e-4 && norm(d) < 25.0) {
                draw_direction_arrow(dl, w2s(traj[i].x, traj[i].y), std::atan2(d.y, d.x), col_traj);
            }
        }

        // Entry move line (0,0) -> (ex, ey)
        entry_s = w2s(st.fs.entry_x, st.fs.entry_y);
        if (std::abs(st.fs.entry_x) > 1e-3 || std::abs(st.fs.entry_y) > 1e-3) {
            bool is_g1 = (st.fs.start_move_cmd.rfind("G1", 0) == 0);
            ImU32 col_em = is_g1 ? IM_COL32(52, 211, 153, 220) : IM_COL32(56, 189, 248, 220);
            draw_dashed_line(dl, orig, entry_s, col_em, 1.6f, is_g1 ? 7.0f : 3.0f, 4.0f);
        }

        // Cut Start (red circle, draggable on closed loops) & Cut End (red square)
        ImVec2 start_pt_s = w2s(traj.front().x, traj.front().y);
        ImVec2 end_s = w2s(traj.back().x, traj.back().y);
        draw_dashed_line(dl, entry_s, start_pt_s, col_lead, 1.8f, 6.0f, 4.0f);
        if (!st.traj.custom_plank_applied) {
            draw_dashed_line(dl, end_s, entry_s, col_lead, 1.5f, 4.0f, 4.0f);
        }

        if (!st.traj.custom_plank_applied && !st.traj.custom_te_applied && (hover_start || st.dragging_start)) {
            dl->AddCircleFilled(start_pt_s, 11.5f, IM_COL32(239, 68, 68, 70));
            dl->AddCircle(start_pt_s, 11.5f, IM_COL32(239, 68, 68, 240), 20, 1.8f);
        }
        dl->AddCircleFilled(start_pt_s, 5.5f, IM_COL32(239, 68, 68, 255));
        dl->AddCircle(start_pt_s, 5.5f, IM_COL32(255, 255, 255, 255), 16, 1.8f);
        dl->AddRectFilled(ImVec2(end_s.x - 4.5f, end_s.y - 4.5f), ImVec2(end_s.x + 4.5f, end_s.y + 4.5f), IM_COL32(239, 68, 68, 255));
        dl->AddRect(ImVec2(end_s.x - 4.5f, end_s.y - 4.5f), ImVec2(end_s.x + 4.5f, end_s.y + 4.5f), IM_COL32(255, 255, 255, 255), 0.0f, 0, 1.8f);

        // Draggable Green X Entry Point Handle
        dl->AddCircleFilled(entry_s, 11.0f, IM_COL32(34, 197, 94, 65));
        dl->AddCircle(entry_s, 11.0f, IM_COL32(34, 197, 94, 235), 20, 2.0f);
        dl->AddLine(ImVec2(entry_s.x - 6.5f, entry_s.y - 6.5f), ImVec2(entry_s.x + 6.5f, entry_s.y + 6.5f), IM_COL32(255, 255, 255, 255), 2.2f);
        dl->AddLine(ImVec2(entry_s.x - 6.5f, entry_s.y + 6.5f), ImVec2(entry_s.x + 6.5f, entry_s.y - 6.5f), IM_COL32(255, 255, 255, 255), 2.2f);
    } else {
        const char* msg = "左パネルで Root / Tip の DXF (またはプロジェクトJSON) を選択してください";
        ImVec2 ts = ImGui::CalcTextSize(msg);
        dl->AddText(ImVec2(c_pos.x + 0.5f * (c_sz.x - ts.x), c_pos.y + 0.5f * (c_sz.y - ts.y)), txt_muted, msg);
    }

    // Floating Legend Card (top-right, matches Python FoamCADGraphicsView; vector swatches avoid missing-glyph '?')
    {
        float lw = 264.0f, lh = 152.0f;
        ImVec2 lp(c_max.x - lw - 12.0f, c_pos.y + 12.0f);
        dl->AddRectFilled(lp, ImVec2(lp.x + lw, lp.y + lh), IM_COL32(18, 22, 30, 225), 6.0f);
        dl->AddRect(lp, ImVec2(lp.x + lw, lp.y + lh), IM_COL32(51, 65, 85, 200), 6.0f, 0, 1.0f);

        const char* t_name = (st.view_axis == 0) ? "Left Tower" : "Right Tower";
        const std::string& ah = (st.view_axis == 0) ? st.fs.ax_lh : st.fs.ax_rh;
        const std::string& av = (st.view_axis == 0) ? st.fs.ax_lv : st.fs.ax_rv;
        const char* suf = st.traj.custom_plank_applied ? " [Custom Plank]"
                        : (st.traj.custom_te_applied ? (st.fs.simplify_te_2dof ? " [Custom TE / 2-DOF]" : " [Custom TE]")
                        : (st.fs.simplify_te_2dof ? " [2-DOF]" : ""));
        char title_b[96];
        std::snprintf(title_b, sizeof(title_b), "%s (%s%s)%s", t_name, ah.c_str(), av.c_str(), suf);

        ImU32 col_traj = (st.view_axis == 0) ? IM_COL32(34, 197, 94, 255) : IM_COL32(245, 158, 11, 255);
        ImU32 col_foam = (st.view_axis == 0) ? IM_COL32(56, 189, 248, 255) : IM_COL32(251, 146, 60, 255);
        ImU32 col_lead = IM_COL32(249, 115, 22, 255);
        ImU32 col_red  = IM_COL32(239, 68, 68, 255);
        ImU32 col_ent  = IM_COL32(74, 222, 128, 255);
        bool is_g1 = (st.fs.start_move_cmd.rfind("G1", 0) == 0);
        ImU32 col_move = is_g1 ? IM_COL32(52, 211, 153, 255) : IM_COL32(56, 189, 248, 255);

        float lx0 = lp.x + 10.0f;
        float lx1 = lx0 + 20.0f;
        float tx  = lx1 + 7.0f;
        float ly  = lp.y + 8.0f;
        dl->AddText(ImVec2(lx0, ly), col_foam, title_b); ly += 20.0f;

        // 1. Machine Trajectory (solid line)
        dl->AddLine(ImVec2(lx0, ly + 7.0f), ImVec2(lx1, ly + 7.0f), col_traj, 2.4f);
        dl->AddText(ImVec2(tx, ly), col_traj, "マシン軌道 (Machine Trajectory)"); ly += 18.0f;

        // 2. Foam Profile (dashed line)
        draw_dashed_line(dl, ImVec2(lx0, ly + 7.0f), ImVec2(lx1, ly + 7.0f), col_foam, 1.8f, 5.0f, 3.0f);
        dl->AddText(ImVec2(tx, ly), col_foam, "切り出し形状 (Foam Profile)"); ly += 18.0f;

        // 3. Lead / Travel (orange dashed line)
        draw_dashed_line(dl, ImVec2(lx0, ly + 7.0f), ImVec2(lx1, ly + 7.0f), col_lead, 1.8f, 5.0f, 3.0f);
        dl->AddText(ImVec2(tx, ly), col_lead, "アプローチ / 移動 (Lead / Travel)"); ly += 18.0f;

        // 4. Cut Start (red circle) & Cut End (red square)
        ImVec2 sc_c(lx0 + 10.0f, ly + 7.0f);
        dl->AddCircleFilled(sc_c, 4.2f, col_red);
        dl->AddCircle(sc_c, 4.2f, IM_COL32(255, 255, 255, 240), 12, 1.2f);
        dl->AddText(ImVec2(tx, ly), col_red, "切削開始点");
        float ex0 = tx + 78.0f;
        dl->AddRectFilled(ImVec2(ex0, ly + 3.0f), ImVec2(ex0 + 8.0f, ly + 11.0f), col_red);
        dl->AddRect(ImVec2(ex0, ly + 3.0f), ImVec2(ex0 + 8.0f, ly + 11.0f), IM_COL32(255, 255, 255, 240), 0.0f, 0, 1.2f);
        dl->AddText(ImVec2(ex0 + 13.0f, ly), col_red, "切削終了点"); ly += 18.0f;

        // 5. Entry Handle (green ring + white X)
        ImVec2 ec(lx0 + 10.0f, ly + 7.0f);
        dl->AddCircle(ec, 5.5f, col_ent, 14, 1.5f);
        dl->AddLine(ImVec2(ec.x - 3.5f, ec.y - 3.5f), ImVec2(ec.x + 3.5f, ec.y + 3.5f), IM_COL32(255, 255, 255, 255), 1.6f);
        dl->AddLine(ImVec2(ec.x - 3.5f, ec.y + 3.5f), ImVec2(ec.x + 3.5f, ec.y - 3.5f), IM_COL32(255, 255, 255, 255), 1.6f);
        dl->AddText(ImVec2(tx, ly), col_ent, "エントリー点 (ドラッグ移動可)"); ly += 18.0f;

        // 6. Start Move (G0 dotted / G1 dashed)
        draw_dashed_line(dl, ImVec2(lx0, ly + 7.0f), ImVec2(lx1, ly + 7.0f), col_move, 1.8f, is_g1 ? 6.0f : 2.5f, 3.0f);
        dl->AddText(ImVec2(tx, ly), col_move, is_g1 ? "開始移動 (G1 送り)" : "開始移動 (G0 早送り)");
    }

    // Bottom-left Coordinate & Zoom HUD
    {
        Vec2 mw = hovered ? s2w(io.MousePos) : Vec2{0.0, 0.0};
        char hud[128];
        std::snprintf(hud, sizeof(hud), "X: %+.1f mm | Y: %+.1f mm | Grid: %.0f mm | Zoom: %.0f%%",
                      mw.x, mw.y, major_step, st.cam_scale * 100.0);
        ImVec2 ts = ImGui::CalcTextSize(hud);
        ImVec2 hp(c_pos.x + 12.0f, c_max.y - ts.y - 16.0f);
        dl->AddRectFilled(ImVec2(hp.x - 6, hp.y - 4), ImVec2(hp.x + ts.x + 6, hp.y + ts.y + 4), IM_COL32(20, 24, 30, 225), 5.0f);
        dl->AddRect(ImVec2(hp.x - 6, hp.y - 4), ImVec2(hp.x + ts.x + 6, hp.y + ts.y + 4), IM_COL32(51, 65, 85, 200), 5.0f, 0, 1.0f);
        dl->AddText(hp, IM_COL32(148, 163, 184, 255), hud);
    }

    dl->PopClipRect();
}

void draw_foam_3d_ruled(FoamCamState& st) {
    // 3D Toolbar (matches Python FoamCAD3DWidget toolbar)
    if (ImGui::SmallButton("等角 (Iso)")) { st.cam3_azim = 38.0; st.cam3_elev = 26.0; st.cam3_pan_x = st.cam3_pan_y = 0.0; st.cam3_dist = st.cam3_target_dist; }
    ImGui::SameLine();
    if (ImGui::SmallButton("上面 (Top)")) { st.cam3_azim = 0.0; st.cam3_elev = 89.5; st.cam3_pan_x = st.cam3_pan_y = 0.0; st.cam3_dist = st.cam3_target_dist; }
    ImGui::SameLine();
    if (ImGui::SmallButton("正面 (Front)")) { st.cam3_azim = 0.0; st.cam3_elev = 0.0; st.cam3_pan_x = st.cam3_pan_y = 0.0; st.cam3_dist = st.cam3_target_dist; }
    ImGui::SameLine();
    if (ImGui::SmallButton("側面 (Side)")) { st.cam3_azim = 90.0; st.cam3_elev = 0.0; st.cam3_pan_x = st.cam3_pan_y = 0.0; st.cam3_dist = st.cam3_target_dist; }
    ImGui::SameLine();
    if (ImGui::SmallButton("全体フィット")) { st.cam3_pan_x = st.cam3_pan_y = 0.0; st.cam3_dist = st.cam3_target_dist; }
    ImGui::SameLine();
    ImGui::Checkbox("線織面 (Ruled)", &st.show_ruled_lines);
    ImGui::SameLine();
    ImGui::Checkbox("マシン軌道", &st.show_machine_path);
    ImGui::SameLine();
    ImGui::Checkbox("ブロック枠", &st.show_block_box);

    ImGuiIO& io = ImGui::GetIO();
    ImVec2 c_pos = ImGui::GetCursorScreenPos();
    ImVec2 c_sz = ImGui::GetContentRegionAvail();
    if (c_sz.x < 50.0f) c_sz.x = 50.0f;
    if (c_sz.y < 50.0f) c_sz.y = 50.0f;

    ImGui::InvisibleButton("##Foam3DCanvas", c_sz,
                           ImGuiButtonFlags_MouseButtonLeft |
                               ImGuiButtonFlags_MouseButtonRight |
                               ImGuiButtonFlags_MouseButtonMiddle);
    bool hovered = ImGui::IsItemHovered();

    if (hovered && std::abs(io.MouseWheel) > 0.0f) {
        double f = (io.MouseWheel > 0.0f) ? 0.88 : 1.14;
        st.cam3_dist = std::clamp(st.cam3_dist * f, 30.0, 30000.0);
    }
    if (hovered && ImGui::IsMouseDragging(ImGuiMouseButton_Left)) {
        st.cam3_azim = std::fmod(st.cam3_azim - io.MouseDelta.x * 0.45 + 360.0, 360.0);
        st.cam3_elev = std::clamp(st.cam3_elev + io.MouseDelta.y * 0.45, -89.5, 89.5);
    }
    if (hovered && (ImGui::IsMouseDragging(ImGuiMouseButton_Right) || ImGui::IsMouseDragging(ImGuiMouseButton_Middle))) {
        st.cam3_pan_x += io.MouseDelta.x;
        st.cam3_pan_y += io.MouseDelta.y;
    }
    if (hovered && ImGui::IsMouseDoubleClicked(ImGuiMouseButton_Left)) {
        st.cam3_pan_x = st.cam3_pan_y = 0.0;
        st.cam3_dist = st.cam3_target_dist;
    }

    ImDrawList* dl = ImGui::GetWindowDrawList();
    ImVec2 c_max(c_pos.x + c_sz.x, c_pos.y + c_sz.y);
    dl->PushClipRect(c_pos, c_max, true);
    dl->AddRectFilledMultiColor(c_pos, c_max,
                                IM_COL32(15, 23, 42, 255), IM_COL32(15, 23, 42, 255),
                                IM_COL32(3, 7, 18, 255), IM_COL32(3, 7, 18, 255));

    if (!st.traj.ok || st.traj.foam_xy.empty()) {
        const char* msg = "3Dデータがありません";
        ImVec2 ts = ImGui::CalcTextSize(msg);
        dl->AddText(ImVec2(c_pos.x + 0.5f * (c_sz.x - ts.x), c_pos.y + 0.5f * (c_sz.y - ts.y)),
                    IM_COL32(148, 163, 184, 255), msg);
        dl->PopClipRect();
        return;
    }

    double bw_half = st.traj.block_width * 0.5;
    double wd_half = st.traj.wire_dist * 0.5;
    size_t N = st.traj.foam_xy.size();

    double min_y = 1e18, max_y = -1e18, min_z = 1e18, max_z = -1e18;
    for (size_t i = 0; i < N; ++i) {
        min_y = std::min({min_y, st.traj.foam_xy[i].x, st.traj.foam_az[i].x});
        max_y = std::max({max_y, st.traj.foam_xy[i].x, st.traj.foam_az[i].x});
        min_z = std::min({min_z, st.traj.foam_xy[i].y, st.traj.foam_az[i].y});
        max_z = std::max({max_z, st.traj.foam_xy[i].y, st.traj.foam_az[i].y});
    }
    Vec3f64 ctr{0.0, 0.5 * (min_y + max_y), 0.5 * (min_z + max_z)};
    double diag = std::sqrt((2.0 * wd_half) * (2.0 * wd_half) + (max_y - min_y) * (max_y - min_y) + (max_z - min_z) * (max_z - min_z));
    st.cam3_target_dist = std::max(400.0, diag * 1.25);
    if (st.need_fit_3d) {
        st.cam3_dist = st.cam3_target_dist;
        st.cam3_pan_x = st.cam3_pan_y = 0.0;
        st.need_fit_3d = false;
    }

    double th = st.cam3_azim * kPi / 180.0;
    double ph = st.cam3_elev * kPi / 180.0;
    Vec3f64 cam_dir{std::cos(ph) * std::sin(th), -std::cos(ph) * std::cos(th), std::sin(ph)};
    Vec3f64 w_cam = norm3({-cam_dir.x, -cam_dir.y, -cam_dir.z});
    Vec3f64 up_w = (std::abs(dot3(w_cam, {0, 0, 1})) > 0.999) ? Vec3f64{0, 1, 0} : Vec3f64{0, 0, 1};
    Vec3f64 u_cam = norm3(cross3(w_cam, up_w));
    Vec3f64 v_cam = cross3(u_cam, w_cam);
    double flen = (c_sz.y * 0.5) / std::tan(22.5 * kPi / 180.0);

    auto proj = [&](const Vec3f64& p) -> ImVec2 {
        Vec3f64 d{p.x - ctr.x, p.y - ctr.y, p.z - ctr.z};
        double xc = dot3(d, u_cam);
        double yc = dot3(d, v_cam);
        double zc = std::max(1.0, st.cam3_dist + dot3(d, w_cam));
        return ImVec2(
            c_pos.x + static_cast<float>(c_sz.x * 0.5 + st.cam3_pan_x + (xc / zc) * flen),
            c_pos.y + static_cast<float>(c_sz.y * 0.5 + st.cam3_pan_y - (yc / zc) * flen)
        );
    };

    // Block wireframe box
    if (st.show_block_box) {
        double my = std::max(10.0, (max_y - min_y) * 0.05);
        double mz = std::max(5.0, (max_z - min_z) * 0.1);
        double by0 = min_y - my, by1 = max_y + my, bz0 = min_z - mz, bz1 = max_z + mz;
        Vec3f64 c8[8] = {
            {-bw_half, by0, bz0}, {bw_half, by0, bz0}, {bw_half, by1, bz0}, {-bw_half, by1, bz0},
            {-bw_half, by0, bz1}, {bw_half, by0, bz1}, {bw_half, by1, bz1}, {-bw_half, by1, bz1}
        };
        ImVec2 s8[8];
        for (int k = 0; k < 8; ++k) s8[k] = proj(c8[k]);
        ImU32 bcol = IM_COL32(100, 116, 139, 100);
        for (int k = 0; k < 4; ++k) {
            draw_dashed_line(dl, s8[k], s8[(k + 1) % 4], bcol, 1.0f, 5.0f, 4.0f);
            draw_dashed_line(dl, s8[k + 4], s8[((k + 1) % 4) + 4], bcol, 1.0f, 5.0f, 4.0f);
            draw_dashed_line(dl, s8[k], s8[k + 4], bcol, 1.0f, 5.0f, 4.0f);
        }
    }

    std::vector<ImVec2> s_fl(N), s_fr(N), s_ml(N), s_mr(N);
    for (size_t i = 0; i < N; ++i) {
        s_fl[i] = proj({-bw_half, st.traj.foam_xy[i].x, st.traj.foam_xy[i].y});
        s_fr[i] = proj({ bw_half, st.traj.foam_az[i].x, st.traj.foam_az[i].y});
        s_ml[i] = proj({-wd_half, st.traj.traj_xy[i].x, st.traj.traj_xy[i].y});
        s_mr[i] = proj({ wd_half, st.traj.traj_az[i].x, st.traj.traj_az[i].y});
    }

    std::vector<std::pair<size_t, size_t>> f_cuts, f_travels;
    split_trajectory_segments(st.traj.foam_xy, f_cuts, f_travels);

    // Ruled surface lines
    if (st.show_ruled_lines) {
        size_t step = std::max<size_t>(1, N / 90);
        for (size_t i = 0; i < N; i += step) {
            bool in_tr = false;
            for (auto [s, e] : f_travels) if (i >= s && i < e) { in_tr = true; break; }
            if (in_tr) continue;
            dl->AddLine(s_fl[i], s_fr[i], IM_COL32(56, 189, 248, 85), 1.0f);
        }
    }

    // Machine tower trajectories
    if (st.show_machine_path) {
        for (auto [s, e] : f_cuts) {
            for (size_t i = s; i + 1 < e; ++i) {
                dl->AddLine(s_ml[i], s_ml[i + 1], IM_COL32(56, 189, 248, 120), 1.2f);
                dl->AddLine(s_mr[i], s_mr[i + 1], IM_COL32(245, 158, 11, 120), 1.2f);
            }
        }
    }

    // Left / Right Foam Cut Profiles
    for (auto [s, e] : f_cuts) {
        if (e - s >= 2) {
            dl->AddPolyline(s_fl.data() + s, static_cast<int>(e - s), IM_COL32(56, 189, 248, 255), ImDrawFlags_None, 2.2f);
            dl->AddPolyline(s_fr.data() + s, static_cast<int>(e - s), IM_COL32(34, 197, 94, 255), ImDrawFlags_None, 2.2f);
        }
    }
    for (auto [s, e] : f_travels) {
        for (size_t i = s; i + 1 < e; ++i) {
            draw_dashed_line(dl, s_fl[i], s_fl[i + 1], IM_COL32(249, 115, 22, 220), 1.6f, 5.0f, 4.0f);
            draw_dashed_line(dl, s_fr[i], s_fr[i + 1], IM_COL32(249, 115, 22, 220), 1.6f, 5.0f, 4.0f);
        }
    }

    // Start & End markers
    dl->AddCircleFilled(s_fl.front(), 4.5f, IM_COL32(239, 68, 68, 255));
    dl->AddCircleFilled(s_fr.front(), 4.5f, IM_COL32(239, 68, 68, 255));

    // Top-left HUD Card (matches Python FoamCAD3DWidget)
    ImVec2 hp(c_pos.x + 12.0f, c_pos.y + 12.0f);
    dl->AddRectFilled(hp, ImVec2(hp.x + 255.0f, hp.y + 70.0f), IM_COL32(15, 23, 42, 215), 6.0f);
    dl->AddRect(hp, ImVec2(hp.x + 255.0f, hp.y + 70.0f), IM_COL32(51, 65, 85, 190), 6.0f, 0, 1.0f);
    dl->AddCircleFilled(ImVec2(hp.x + 14.0f, hp.y + 16.0f), 4.0f, IM_COL32(56, 189, 248, 255));
    dl->AddText(ImVec2(hp.x + 24.0f, hp.y + 9.0f), IM_COL32(226, 232, 240, 255), "Left Foam Cut");
    dl->AddCircleFilled(ImVec2(hp.x + 132.0f, hp.y + 16.0f), 4.0f, IM_COL32(34, 197, 94, 255));
    dl->AddText(ImVec2(hp.x + 142.0f, hp.y + 9.0f), IM_COL32(226, 232, 240, 255), "Right Foam Cut");
    char dimb[96];
    std::snprintf(dimb, sizeof(dimb), "Block Width: %.0f mm | Wire Dist: %.0f mm", st.traj.block_width, st.traj.wire_dist);
    dl->AddText(ImVec2(hp.x + 12.0f, hp.y + 30.0f), IM_COL32(148, 163, 184, 255), dimb);
    dl->AddText(ImVec2(hp.x + 12.0f, hp.y + 49.0f), IM_COL32(148, 163, 184, 255), "Hotwire Ruled Surface Preview");

    // Bottom-left XYZ Triad
    ImVec2 tc(c_pos.x + 56.0f, c_max.y - 56.0f);
    Vec3f64 axes[3] = {{1, 0, 0}, {0, 1, 0}, {0, 0, 1}};
    ImU32 acols[3] = {IM_COL32(239, 68, 68, 255), IM_COL32(34, 197, 94, 255), IM_COL32(56, 189, 248, 255)};
    const char* albls[3] = {"X(Wire)", "Y(Chord)", "Z(Up)"};
    for (int k = 0; k < 3; ++k) {
        ImVec2 ep(tc.x + static_cast<float>(36.0 * dot3(axes[k], u_cam)),
                  tc.y - static_cast<float>(36.0 * dot3(axes[k], v_cam)));
        dl->AddLine(tc, ep, acols[k], 2.0f);
        dl->AddText(ImVec2(ep.x + 3.0f, ep.y - 6.0f), acols[k], albls[k]);
    }

    dl->PopClipRect();
}

}  // namespace

bool load_foam_config_json(FoamCamState& st, const std::string& cfg_path) {
    ParamStore ps;
    std::string err;
    if (!ps.load_json(cfg_path, &err)) {
        st.status_msg = "foam_config.json 読込エラー: " + err;
        return false;
    }

    st.source_mode = 0;  // DXF profile mode
    st.launched_from_batch = false;
    st.root_dxf_path = ps.get_str("root_file", "");
    st.tip_dxf_path = ps.get_str("tip_file", "");
    st.center_dxf_path = ps.get_str("center_file", "");
    st.orig_root_dxf_path = ps.get_str("orig_root_file", st.root_dxf_path);
    st.orig_tip_dxf_path = ps.get_str("orig_tip_file", st.tip_dxf_path);
    st.target_thickness = ps.get_double("target_thickness", 0.0);
    st.wing_name_override = ps.get_str("wing_name", "");
    st.root_profile.clear();
    st.tip_profile.clear();

    st.fs.target = ps.get_str("target_type", "Plank");
    st.fs.wing_type = ps.get_str("wing_type", "Right");
    st.fs.block_width = ps.get_double("block_width", 910.0);
    st.fs.kerf = ps.get_double("cut_kerf", 1.5);
    st.fs.wire_dist = ps.get_double("wire_dist", 1000.0);
    st.fs.offset_x = ps.get_double("offset_x", 0.0);
    st.fs.offset_y = ps.get_double("offset_y", 0.0);
    st.fs.entry_x = ps.get_double("entry_x", 0.0);
    st.fs.entry_y = ps.get_double("entry_y", 0.0);
    st.fs.feedrate = ps.get_double("feedrate", 100.0);
    st.fs.start_move_cmd = ps.get_str("start_move_cmd", "G0");
    st.fs.start_feedrate = ps.get_double("start_feedrate", st.fs.feedrate);
    st.fs.s_val = ps.get_double("s_value", ps.get_double("s_val", 1000.0));
    bool is_te_target = (st.fs.target == "TE Part" || st.fs.target == "TE");
    st.fs.custom_plank_path = ps.get_bool("custom_plank_path", st.fs.target == "Plank");
    st.fs.custom_te_path = ps.get_bool("custom_te_path", is_te_target);
    st.fs.te_thin_mode = ps.get_int("te_thin_mode", 1);
    st.fs.te_min_thick_mm = ps.get_double("te_min_thick_mm", 2.0);
    st.fs.te_overshoot_mm = ps.get_double("te_overshoot_mm", 5.0);
    st.fs.simplify_te_2dof = ps.get_bool("simplify_te", false);

    if (!st.root_dxf_path.empty()) {
        std::string derr;
        st.root_profile = parse_foam_dxf_profile(st.root_dxf_path, &derr);
    }
    if (!st.tip_dxf_path.empty()) {
        std::string derr;
        st.tip_profile = parse_foam_dxf_profile(st.tip_dxf_path, &derr);
    }
    if (is_te_target && !st.root_profile.empty()) {
        st.fs.shift_pct = compute_te_front_shift_pct(st.root_profile);
    }

    st.need_recompute = true;
    st.need_fit_2d = true;
    st.need_fit_3d = true;
    recompute_foam_preview(st);
    char sbuf[160];
    if (ps.has_key("y_start") && ps.has_key("y_end")) {
        std::snprintf(sbuf, sizeof(sbuf), "Python Batch Mode から読込: Y=%.0f -> %.0f mm (幅 %.1f mm) [%s]",
                      ps.get_double("y_start", 0.0), ps.get_double("y_end", st.fs.block_width),
                      st.fs.block_width, st.fs.target.c_str());
    } else {
        std::snprintf(sbuf, sizeof(sbuf), "Batch Mode から読込完了 (幅 %.1f mm) [%s]",
                      st.fs.block_width, st.fs.target.c_str());
    }
    st.status_msg = sbuf;
    return st.traj.ok;
}

void init_foam_cam_from_batch(FoamCamState& st, const ProjectConfig& cfg,
                              const ParamStore& store, int start_idx, int end_idx) {
    int n = static_cast<int>(cfg.y_positions.size());
    if (n < 2) {
        st.status_msg = "リブ数が2未満のため Foam CAM を開けません";
        return;
    }
    start_idx = std::clamp(start_idx, 0, n - 1);
    end_idx = std::clamp(end_idx, 0, n - 1);
    if (start_idx == end_idx) {
        end_idx = (start_idx + 1 < n) ? (start_idx + 1) : (start_idx - 1);
    }

    double y_s = cfg.y_positions[static_cast<size_t>(start_idx)];
    double y_e = cfg.y_positions[static_cast<size_t>(end_idx)];
    bool center_w = is_center_wing(cfg.wing_type);
    bool no_center_rib = (cfg.center_rib_mode == "なし" || cfg.center_rib_mode == "None" || cfg.center_rib_mode == "none");
    bool has_center_rib = false;
    for (double yv : cfg.y_positions) if (std::abs(yv) < 1e-3) has_center_rib = true;
    bool is_center_rect_bay = (
        center_w && no_center_rib && !has_center_rib &&
        std::abs(start_idx - end_idx) == 1 &&
        ((y_s < -1e-4 && y_e > 1e-4) || (y_s > 1e-4 && y_e < -1e-4)) &&
        std::abs(y_s + y_e) < 1e-3
    );
    if (center_w && !is_center_rect_bay &&
        ((y_s < -1e-4 && y_e > 1e-4) || (y_s > 1e-4 && y_e < -1e-4))) {
        st.status_msg = "中央翼では Y=0 を跨ぐ切り出しは禁止されています（片側で選択してください）";
        return;
    }

    if (std::abs(y_s) > std::abs(y_e)) {
        std::swap(start_idx, end_idx);
        std::swap(y_s, y_e);
    }

    st.source_mode = 1;  // Project JSON / Rib stations mode
    st.launched_from_batch = true;
    st.cfg = cfg;
    st.store = store;
    st.loaded = true;
    st.root_idx = start_idx;
    st.tip_idx = end_idx;

    st.fs = load_foam_settings(store);
    bool is_te_t = (st.fs.target == "TE Part" || st.fs.target == "TE");
    st.fs.custom_plank_path = (st.fs.target == "Plank") ? store.get_bool("foam_custom_plank_path", true) : false;
    st.fs.custom_te_path = is_te_t ? store.get_bool("foam_custom_te_path", true) : false;
    st.fs.simplify_te_2dof = is_te_t ? store.get_bool("foam_simplify_te", true) : false;
    st.fs.block_width = std::max(1.0, std::abs(y_e - y_s));

    if (st.fs.target == "Airfoil") st.target_idx = 1;
    else if (is_te_t) st.target_idx = 2;
    else st.target_idx = 0;

    // For Simplify TE (2-DOF), evaluate center section and assign to both Root & Tip (matches Python L6578-6609)
    if (st.target_idx == 2 && st.fs.simplify_te_2dof) {
        double y_center = is_center_rect_bay ? std::abs(y_s) : (0.5 * (y_s + y_e));
        int closest_idx = start_idx;
        double best_d = 1e18;
        for (int i = 0; i < n; ++i) {
            double d = std::abs(cfg.y_positions[static_cast<size_t>(i)] - y_center);
            if (d < best_d) { best_d = d; closest_idx = i; }
        }
        st.root_idx = closest_idx;
        st.tip_idx = closest_idx;
    }

    if (center_w) {
        st.fs.wing_type = (y_s <= 1e-4 && y_e <= 1e-4) ? "Left" : "Right";
    } else {
        st.fs.wing_type = cfg.wing_type;
    }

    st.need_recompute = true;
    st.need_fit_2d = true;
    st.need_fit_3d = true;
    recompute_foam_preview(st);
    if (st.target_idx == 2 && !st.root_rib.te_part_coords.empty()) {
        st.fs.shift_pct = compute_te_front_shift_pct(st.root_rib.te_part_coords);
        if (!st.fs.custom_te_path) recompute_foam_preview(st);
    }
    char b[128];
    std::snprintf(b, sizeof(b), "Batch Mode から開きました: Rib %d (Y=%.0f) -> Rib %d (Y=%.0f) [%s]",
                  start_idx, y_s, end_idx, y_e, st.fs.target.c_str());
    st.status_msg = b;
}

LauncherAction draw_foam_cam_mode(int win_w, int win_h, float menu_h,
                                  const std::vector<std::string>& presets,
                                  FoamCamState& st) {
    LauncherAction act;
    const bool is_light = (current_theme_mode() == ThemeMode::Light);

    if (st.source_mode == 1 && !st.loaded && !presets.empty()) {
        load_foam_project_json(st, presets.front());
    }
    if (st.need_recompute) {
        recompute_foam_preview(st);
    }

    const float kSidebarW = 420.0f;
    ImGui::SetNextWindowPos(ImVec2(0.0f, menu_h));
    ImGui::SetNextWindowSize(ImVec2(kSidebarW, static_cast<float>(win_h) - menu_h));
    ImGui::Begin("Foam Cutter CAM (4-Axis / 2-DOF)", nullptr,
                 ImGuiWindowFlags_NoResize | ImGuiWindowFlags_NoMove | ImGuiWindowFlags_NoCollapse);

    if (st.launched_from_batch) {
        if (ImGui::Button("<< Batch Mode へ戻る")) {
            act.switch_mode = true;
            act.next_mode = AppMode::Batch;
        }
    } else {
        if (ImGui::Button("<< ランチャーへ戻る")) {
            act.switch_mode = true;
            act.next_mode = AppMode::Launcher;
        }
    }
    ImGui::SameLine();
    // Target banner badge
    ImVec4 badge_col = (st.fs.target == "Plank") ? ImVec4(0.10f, 0.36f, 0.62f, 1.0f) : ImVec4(0.68f, 0.42f, 0.08f, 1.0f);
    ImGui::PushStyleColor(ImGuiCol_Button, badge_col);
    std::string badge_txt = "対象: " + st.fs.target;
    if (st.target_thickness > 0.0) {
        char tb[32];
        std::snprintf(tb, sizeof(tb), " (%.1f mm)", st.target_thickness);
        badge_txt += tb;
    }
    ImGui::Button(badge_txt.c_str());
    ImGui::PopStyleColor();
    ImGui::Separator();

    bool changed = false;

    // Scrollable settings area (leaving room for bottom action buttons)
    float footer_h = 104.0f;
    ImGui::BeginChild("##FoamLeftScroll", ImVec2(0.0f, -footer_h), false);

    // Source Mode Toggle: DXF Profiles (Python identical) vs Project JSON Rib Stations
    if (ImGui::RadioButton("DXF プロファイル読込", &st.source_mode, 0)) { changed = true; }
    ImGui::SameLine();
    if (ImGui::RadioButton("プロジェクト JSON から", &st.source_mode, 1)) {
        if (!st.loaded && !presets.empty()) load_foam_project_json(st, presets.front());
        changed = true;
    }

    // 1. Cross-Section Profiles
    if (UiCard _c("断面プロファイル (DXF Profiles)"); _c) {
        if (st.source_mode == 0) {
            char rbuf[512]; std::snprintf(rbuf, sizeof(rbuf), "%s", st.root_dxf_path.c_str());
            ImGui::SetNextItemWidth(245.0f);
            if (ImGui::InputText("Root [.dxf]", rbuf, sizeof(rbuf))) {
                st.root_dxf_path = rbuf;
                st.root_profile.clear();
            }
            ImGui::SameLine();
            if (ImGui::Button("参照##root")) {
                if (auto p = open_file_dialog("Root DXFファイルを選択", "DXF Files", "*.dxf")) {
                    st.root_dxf_path = *p;
                    std::string err;
                    st.root_profile = parse_foam_dxf_profile(*p, &err);
                    if (p->find("TEPart") != std::string::npos) {
                        st.fs.target = "TE Part";
                        st.fs.custom_plank_path = false;
                        st.fs.custom_te_path = true;
                        st.fs.simplify_te_2dof = true;
                        if (!st.root_profile.empty()) {
                            st.fs.shift_pct = compute_te_front_shift_pct(st.root_profile);
                        }
                    } else if (p->find("Plank") != std::string::npos) {
                        st.fs.target = "Plank";
                        st.fs.simplify_te_2dof = false;
                        st.fs.custom_te_path = false;
                        st.fs.custom_plank_path = true;
                    }
                    st.need_fit_2d = true; st.need_fit_3d = true;
                    changed = true;
                }
            }

            char tbuf[512]; std::snprintf(tbuf, sizeof(tbuf), "%s", st.tip_dxf_path.c_str());
            ImGui::SetNextItemWidth(245.0f);
            if (ImGui::InputText("Tip [.dxf]", tbuf, sizeof(tbuf))) {
                st.tip_dxf_path = tbuf;
                st.tip_profile.clear();
            }
            ImGui::SameLine();
            if (ImGui::Button("参照##tip")) {
                if (auto p = open_file_dialog("Tip DXFファイルを選択", "DXF Files", "*.dxf")) {
                    st.tip_dxf_path = *p;
                    std::string err;
                    st.tip_profile = parse_foam_dxf_profile(*p, &err);
                    st.need_fit_2d = true; st.need_fit_3d = true;
                    changed = true;
                }
            }
        } else {
            std::string cur_lbl = st.json_path.empty() ? "(JSON を選択)" : st.json_path;
            ImGui::SetNextItemWidth(250.0f);
            if (ImGui::BeginCombo("##foam_preset", cur_lbl.c_str())) {
                for (const auto& pr : presets) {
                    if (ImGui::Selectable(pr.c_str(), pr == st.json_path)) {
                        load_foam_project_json(st, pr);
                    }
                }
                ImGui::EndCombo();
            }
            ImGui::SameLine();
            if (ImGui::Button("開く##json")) {
                if (auto p = open_file_dialog("プロジェクト JSON を開く", "JSON Files", "*.json")) {
                    load_foam_project_json(st, *p);
                }
            }
            if (st.loaded) {
                int n = static_cast<int>(st.cfg.y_positions.size());
                ImGui::SetNextItemWidth(95.0f);
                if (ImGui::InputInt("Root Rib", &st.root_idx, 0, 0)) {
                    st.root_idx = std::clamp(st.root_idx, 0, std::max(0, n - 1));
                    changed = true;
                }
                ImGui::SameLine();
                ImGui::SetNextItemWidth(95.0f);
                if (ImGui::InputInt("Tip Rib", &st.tip_idx, 0, 0)) {
                    st.tip_idx = std::clamp(st.tip_idx, 0, std::max(0, n - 1));
                    changed = true;
                }
                const char* targets[] = {"Plank", "Airfoil", "TE Part"};
                ImGui::SetNextItemWidth(160.0f);
                if (ImGui::Combo("カット対象", &st.target_idx, targets, 3)) {
                    st.fs.target = targets[st.target_idx];
                    if (st.target_idx == 0) {
                        st.fs.custom_plank_path = true; st.fs.custom_te_path = false; st.fs.simplify_te_2dof = false;
                    } else if (st.target_idx == 2) {
                        st.fs.custom_plank_path = false; st.fs.custom_te_path = true; st.fs.simplify_te_2dof = true;
                        if (!st.root_rib.te_part_coords.empty()) {
                            st.fs.shift_pct = compute_te_front_shift_pct(st.root_rib.te_part_coords);
                        }
                    } else {
                        st.fs.custom_plank_path = false; st.fs.custom_te_path = false; st.fs.simplify_te_2dof = false;
                    }
                    changed = true;
                }
            }
        }
    }

    auto input_d = [&](const char* lbl, double& v, double mn, double mx, const char* fmt, float w = 135.0f) {
        double val = v;
        ImGui::SetNextItemWidth(w);
        if (ImGui::InputDouble(lbl, &val, 0.0, 0.0, fmt)) {
            v = std::clamp(val, mn, mx);
            changed = true;
        }
    };

    // 2. Machine & Cut Settings (matches Python gb_mach)
    if (UiCard _c("マシン & 切削設定 (Machine & Cut Settings)"); _c) {
        input_d("Kerf / 溶け幅 (mm)", st.fs.kerf, -10.0, 10.0, "%.2f");
        input_d("電熱線タワー距離 (mm)", st.fs.wire_dist, 100.0, 5000.0, "%.1f");
        input_d("材料ブロック幅 (mm)", st.fs.block_width, 10.0, 5000.0, "%.1f");
        input_d("送り速度 F (mm/min)", st.fs.feedrate, 1.0, 5000.0, "%.0f");

        ImGui::Text("オフセット (X, Y):");
        ImGui::SameLine();
        input_d("X##off", st.fs.offset_x, -2000.0, 2000.0, "%.1f", 82.0f);
        ImGui::SameLine();
        input_d("Y##off", st.fs.offset_y, -2000.0, 2000.0, "%.1f", 82.0f);

        ImGui::Text("エントリー点 (X, Y):");
        ImGui::SameLine();
        double ex = st.fs.entry_x, ey = st.fs.entry_y;
        ImGui::SetNextItemWidth(82.0f);
        if (ImGui::InputDouble("X##ent", &ex, 0.0, 0.0, "%.1f")) {
            st.fs.entry_x = std::clamp(ex, -2000.0, 2000.0);
            if (st.traj.ok) st.last_result.gcode = generate_foam_gcode_string(st.traj, st.fs);
        }
        ImGui::SameLine();
        ImGui::SetNextItemWidth(82.0f);
        if (ImGui::InputDouble("Y##ent", &ey, 0.0, 0.0, "%.1f")) {
            st.fs.entry_y = std::clamp(ey, -2000.0, 2000.0);
            if (st.traj.ok) st.last_result.gcode = generate_foam_gcode_string(st.traj, st.fs);
        }

        input_d("切削開始位置 (%)", st.fs.shift_pct, 0.0, 100.0, "%.1f", 90.0f);
        ImGui::SameLine();
        if (ImGui::SmallButton("0%")) { st.fs.shift_pct = 0.0; changed = true; }
        ImGui::SameLine();
        if (ImGui::SmallButton("25%")) { st.fs.shift_pct = 25.0; changed = true; }
        ImGui::SameLine();
        if (ImGui::SmallButton("50%")) { st.fs.shift_pct = 50.0; changed = true; }
        ImGui::SameLine();
        if (ImGui::SmallButton("75%")) { st.fs.shift_pct = 75.0; changed = true; }

        if (ImGui::Checkbox("切削方向反転 (Reverse Direction)", &st.fs.reverse_path)) changed = true;

        input_d("回転角度 (deg)", st.fs.rotation_deg, -180.0, 180.0, "%.1f", 100.0f);
        ImGui::SameLine();
        if (ImGui::Button("自動最適化")) {
            Poly2D p1, p2;
            if (st.source_mode == 0) { p1 = st.root_profile; p2 = st.tip_profile; }
            else if (st.loaded) {
                p1 = (st.target_idx == 0 && !st.root_rib.plank_poly_rot.empty()) ? st.root_rib.plank_poly_rot : st.root_rib.final_rib_orig;
                p2 = (st.target_idx == 0 && !st.tip_rib.plank_poly_rot.empty()) ? st.tip_rib.plank_poly_rot : st.tip_rib.final_rib_orig;
            }
            if (!p1.empty() && !p2.empty()) {
                st.fs.rotation_deg = find_optimal_foam_rotation(p1, p2, st.fs.offset_x, st.fs.offset_y);
                changed = true;
                char b[64];
                std::snprintf(b, sizeof(b), "最適回転角: %.1f deg", st.fs.rotation_deg);
                st.status_msg = b;
            }
        }

        if (ImGui::Checkbox("カーブスムージング (Smooth Curves)", &st.fs.smooth_curves)) changed = true;
        if (ImGui::Checkbox("Custom Plank Path / プランク専用パス", &st.fs.custom_plank_path)) {
            if (st.fs.custom_plank_path) {
                st.fs.custom_te_path = false;
                st.fs.simplify_te_2dof = false;
            }
            changed = true;
        }
        if (ImGui::Checkbox("Custom TE Path / 後縁専用パス", &st.fs.custom_te_path)) {
            if (st.fs.custom_te_path) st.fs.custom_plank_path = false;
            changed = true;
        }
        if (st.fs.custom_te_path) {
            ImGui::Indent(18.0f);
            const char* te_modes[] = {
                "鋭角突き抜け (元形状)",
                "最小厚維持 (コード長維持)",
                "薄肉部切り落とし (指定厚でカット)"
            };
            ImGui::SetNextItemWidth(220.0f);
            if (ImGui::Combo("後縁端処理", &st.fs.te_thin_mode, te_modes, 3)) {
                changed = true;
            }
            if (st.fs.te_thin_mode == 0) {
                input_d("突き抜け量 (mm)", st.fs.te_overshoot_mm, 1.0, 30.0, "%.1f", 68.0f);
            } else {
                input_d("基準厚み (mm)", st.fs.te_min_thick_mm, 0.5, 15.0, "%.1f", 68.0f);
            }
            ImGui::Unindent(18.0f);
        }
        if (ImGui::Checkbox("Simplify TE (2-DOF) / 後縁材簡略化", &st.fs.simplify_te_2dof)) {
            if (st.fs.simplify_te_2dof) {
                st.fs.custom_plank_path = false;
                if (st.source_mode == 0 && !st.center_dxf_path.empty() && fs::exists(st.center_dxf_path)) {
                    st.root_dxf_path = st.center_dxf_path;
                    st.tip_dxf_path = st.center_dxf_path;
                    st.root_profile.clear();
                    st.tip_profile.clear();
                }
            } else if (st.source_mode == 0) {
                if (!st.orig_root_dxf_path.empty()) { st.root_dxf_path = st.orig_root_dxf_path; st.root_profile.clear(); }
                if (!st.orig_tip_dxf_path.empty())  { st.tip_dxf_path = st.orig_tip_dxf_path;   st.tip_profile.clear(); }
            }
            changed = true;
        }
    }

    // 3. G-Code Output Config (matches Python gb_gcode)
    if (UiCard _c("Gコード出力設定 (G-Code Output Config)"); _c) {
        auto axis_box = [&](const char* lbl, std::string& ax) {
            char b[8]; std::snprintf(b, sizeof(b), "%s", ax.c_str());
            ImGui::SetNextItemWidth(32.0f);
            if (ImGui::InputText(lbl, b, sizeof(b))) {
                ax = b;
                if (st.traj.ok) st.last_result.gcode = generate_foam_gcode_string(st.traj, st.fs);
            }
        };
        ImGui::Text("マシン軸名:");
        ImGui::SameLine(); axis_box("Lh", st.fs.ax_lh);
        ImGui::SameLine(); axis_box("Lv", st.fs.ax_lv);
        ImGui::SameLine(); axis_box("Rh", st.fs.ax_rh);
        ImGui::SameLine(); axis_box("Rv", st.fs.ax_rv);

        int sp_idx = (st.fs.spindle_mode.find("M4") != std::string::npos) ? 1 : 0;
        const char* sp_items[] = {"M3", "M4 (Dynamic/Laser)"};
        ImGui::SetNextItemWidth(145.0f);
        if (ImGui::Combo("##spindle", &sp_idx, sp_items, 2)) {
            st.fs.spindle_mode = sp_items[sp_idx];
            if (st.traj.ok) st.last_result.gcode = generate_foam_gcode_string(st.traj, st.fs);
        }
        ImGui::SameLine();
        input_d("S", st.fs.s_val, 0.0, 100000.0, "%.1f", 95.0f);

        int sm_idx = (st.fs.start_move_cmd.rfind("G1", 0) == 0) ? 1 : 0;
        if (ImGui::RadioButton("G0 (早送り)", &sm_idx, 0)) {
            st.fs.start_move_cmd = "G0";
            if (st.traj.ok) st.last_result.gcode = generate_foam_gcode_string(st.traj, st.fs);
        }
        ImGui::SameLine();
        if (ImGui::RadioButton("G1 (直線補間)", &sm_idx, 1)) {
            st.fs.start_move_cmd = "G1";
            if (st.traj.ok) st.last_result.gcode = generate_foam_gcode_string(st.traj, st.fs);
        }
        if (sm_idx == 1) {
            ImGui::SameLine();
            input_d("F##sf", st.fs.start_feedrate, 1.0, 5000.0, "%.0f", 72.0f);
        }

        int w_idx = (st.fs.wing_type == "Left" || st.fs.wing_type == "left") ? 1 : 0;
        if (ImGui::RadioButton("Right (右翼)", &w_idx, 0)) { st.fs.wing_type = "Right"; changed = true; }
        ImGui::SameLine();
        if (ImGui::RadioButton("Left (左翼)", &w_idx, 1)) { st.fs.wing_type = "Left"; changed = true; }
    }

    if (!st.status_msg.empty()) {
        ImGui::Separator();
        ImGui::TextWrapped("%s", st.status_msg.c_str());
    }
    ImGui::EndChild();

    // Bottom action buttons (matches Python btn_refresh + btn_gcode + Nester handoff)
    if (ImGui::Button("2D プレビュー更新", ImVec2(-1.0f, 28.0f))) {
        changed = true;
    }
    ImGui::PushStyleColor(ImGuiCol_Button, ImVec4(0.10f, 0.44f, 0.78f, 1.0f));
    ImGui::PushStyleColor(ImGuiCol_ButtonHovered, ImVec4(0.15f, 0.56f, 0.92f, 1.0f));
    if (ImGui::Button("Gコードを生成・保存 (Generate G-Code)", ImVec2(-1.0f, 32.0f))) {
        recompute_foam_preview(st);
        if (st.has_result && !st.last_result.gcode.empty()) {
            std::string wnm = !st.wing_name_override.empty() ? st.wing_name_override
                            : (!st.cfg.wing_name.empty() ? st.cfg.wing_name : "foam");
            std::string def = wnm + "_foam_cut.nc";
            if (auto p = save_file_dialog("フォームカット G-code を保存", def, "G-code", "*.nc *.gcode")) {
                bool ok = write_gcode_file(*p, st.last_result.gcode);
                st.status_msg = ok ? ("Gコード保存完了: " + *p) : "保存失敗";
            }
        } else {
            st.status_msg = "有効な軌道がありません。断面プロファイルを確認してください。";
        }
    }
    ImGui::PopStyleColor(2);
    ImGui::PushStyleColor(ImGuiCol_Button, ImVec4(0.08f, 0.48f, 0.28f, 1.0f));
    ImGui::PushStyleColor(ImGuiCol_ButtonHovered, ImVec4(0.11f, 0.60f, 0.36f, 1.0f));
    if (ImGui::Button("G-code Nester へ送る (Foam配置・連結)", ImVec2(-1.0f, 30.0f))) {
        recompute_foam_preview(st);
        if (st.has_result && !st.last_result.gcode.empty()) {
            std::string wnm = !st.wing_name_override.empty() ? st.wing_name_override
                            : (!st.cfg.wing_name.empty() ? st.cfg.wing_name : "foam");
            act.switch_mode = true;
            act.next_mode = AppMode::GCodeNester;
            act.send_foam_gcode = st.last_result.gcode;
            act.send_foam_name = wnm + "_" + st.fs.target;
            act.send_foam_kerf = st.fs.kerf;
            act.send_foam_span = st.traj.block_width;
            act.send_foam_wire_dist = st.traj.wire_dist;
        } else {
            st.status_msg = "有効な軌道がありません。断面プロファイルを確認してください。";
        }
    }
    ImGui::PopStyleColor(2);
    ImGui::End();

    if (changed) {
        recompute_foam_preview(st);
    }

    // =========================================================================
    // Right Panel: Top Toolbar + 2D CAD / 3D Ruled Surface / G-Code Tabs
    // =========================================================================
    ImGui::SetNextWindowPos(ImVec2(kSidebarW, menu_h));
    ImGui::SetNextWindowSize(ImVec2(static_cast<float>(win_w) - kSidebarW, static_cast<float>(win_h) - menu_h));
    ImGui::Begin("フォームカッター 2D/3D プレビュー", nullptr,
                 ImGuiWindowFlags_NoResize | ImGuiWindowFlags_NoMove | ImGuiWindowFlags_NoCollapse);

    // Top control bar (matches Python top_bar)
    ImGui::Text("表示タワー:");
    ImGui::SameLine();
    ImGui::RadioButton("左タワー (XY)", &st.view_axis, 0);
    ImGui::SameLine();
    ImGui::RadioButton("右タワー (AZ)", &st.view_axis, 1);
    ImGui::SameLine();
    ImGui::TextDisabled("| ズーム:");
    ImGui::SameLine();
    if (ImGui::SmallButton("＋")) st.cam_scale = std::clamp(st.cam_scale * 1.25, 0.05, 80.0);
    ImGui::SameLine();
    if (ImGui::SmallButton("－")) st.cam_scale = std::clamp(st.cam_scale / 1.25, 0.05, 80.0);
    ImGui::SameLine();
    if (ImGui::SmallButton("全体表示")) st.need_fit_2d = true;
    ImGui::SameLine();
    if (ImGui::SmallButton("リセット")) { st.cam_cx = 0.0; st.cam_cy = 0.0; st.cam_scale = 1.5; }
    ImGui::SameLine();
    ImGui::TextDisabled("ホイール:ズーム / 右・中ドラッグ:パン / 緑Xドラッグ:Entry移動 / 赤丸ドラッグ:開始位置移動");

    if (ImGui::BeginTabBar("##FoamViewTabs")) {
        if (ImGui::BeginTabItem("2D 軌道プレビュー (2D Trajectory CAD)")) {
            st.active_tab = 0;
            draw_foam_2d_cad(st, is_light);
            ImGui::EndTabItem();
        }
        if (ImGui::BeginTabItem("3D 線織面プレビュー (3D Ruled Surface)")) {
            st.active_tab = 1;
            draw_foam_3d_ruled(st);
            ImGui::EndTabItem();
        }
        if (ImGui::BeginTabItem("Gコード確認 (G-Code Preview)")) {
            st.active_tab = 2;
            if (st.has_result) {
                ImGui::Text("ブロック幅: %.1f mm | 点数: %d pts | 総移動距離: %.1f mm",
                            st.last_result.block_span, st.last_result.point_count, st.last_result.total_path_mm);
                ImGui::Separator();
                ImGui::BeginChild("##FoamGcodeTxt", ImVec2(0.0f, 0.0f), true);
                std::string prev = st.last_result.gcode.substr(0, 12000);
                if (st.last_result.gcode.size() > 12000) prev += "\n... (以下省略)";
                ImGui::TextUnformatted(prev.c_str());
                ImGui::EndChild();
            } else {
                ImGui::TextDisabled("Gコードはまだ生成されていません。");
            }
            ImGui::EndTabItem();
        }
        ImGui::EndTabBar();
    }

    ImGui::End();
    return act;
}

}  // namespace winggen
