#include "nester_ui.h"
#include "file_dialog.h"
#include "ui_theme.h"

#include <imgui.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <sstream>

namespace fs = std::filesystem;

namespace winggen {

namespace {
constexpr double kPi = 3.14159265358979323846;

ImU32 part_color_u32(int idx, bool selected, bool oob, bool overlap, bool is_light) {
    if (oob) return IM_COL32(239, 68, 68, 255);
    if (overlap) return IM_COL32(245, 158, 11, 255);
    static const ImU32 kDarkColors[] = {
        IM_COL32(56, 189, 248, 255),   // sky
        IM_COL32(52, 211, 153, 255),   // emerald
        IM_COL32(192, 132, 252, 255),  // purple
        IM_COL32(251, 146, 60, 255),   // orange
        IM_COL32(244, 114, 182, 255),  // pink
        IM_COL32(163, 230, 53, 255),   // lime
        IM_COL32(96, 165, 250, 255),   // blue
        IM_COL32(45, 212, 191, 255),   // teal
    };
    static const ImU32 kLightColors[] = {
        IM_COL32(2, 132, 199, 255),
        IM_COL32(5, 150, 105, 255),
        IM_COL32(147, 51, 234, 255),
        IM_COL32(234, 88, 12, 255),
        IM_COL32(219, 39, 119, 255),
        IM_COL32(101, 163, 13, 255),
        IM_COL32(37, 99, 235, 255),
        IM_COL32(13, 148, 136, 255),
    };
    const ImU32* tbl = is_light ? kLightColors : kDarkColors;
    ImU32 base = tbl[std::abs(idx) % 8];
    if (selected) return base;
    return (base & 0x00FFFFFFu) | (0xD8u << 24);
}

std::string fmt_opt(const std::optional<double>& v, const char* unit, int prec = 1) {
    if (!v) return "-";
    std::ostringstream oss;
    oss << std::fixed << std::setprecision(prec) << *v << unit;
    return oss.str();
}

std::string fmt_time(double sec) {
    int s = std::max(0, static_cast<int>(std::llround(sec)));
    int m = s / 60;
    int r = s % 60;
    char buf[32];
    std::snprintf(buf, sizeof(buf), "%02d:%02d", m, r);
    return buf;
}

struct Vec3d {
    double x = 0.0, y = 0.0, z = 0.0;
};

struct ProjCam3D {
    Vec3d eye;
    Vec3d right, up, fwd;
    double fov_scale = 1.0;
    ImVec2 center;

    bool project(const Vec3d& p, ImVec2& out) const {
        double dx = p.x - eye.x;
        double dy = p.y - eye.y;
        double dz = p.z - eye.z;
        double cz = dx * fwd.x + dy * fwd.y + dz * fwd.z;
        if (cz < 1.0) return false;
        double cx = dx * right.x + dy * right.y + dz * right.z;
        double cy = dx * up.x + dy * up.y + dz * up.z;
        double inv = fov_scale / cz;
        out.x = center.x + static_cast<float>(cx * inv);
        out.y = center.y - static_cast<float>(cy * inv);
        return true;
    }
};

ProjCam3D make_orbit_cam(const GCodeNesterState& st, const ImVec2& c_pos, const ImVec2& c_sz) {
    double yaw = st.cam3_yaw_deg * kPi / 180.0;
    double pitch = std::clamp(st.cam3_pitch_deg, -89.0, 89.0) * kPi / 180.0;
    double cp = std::cos(pitch), sp = std::sin(pitch);
    double cy = std::cos(yaw), sy = std::sin(yaw);

    // Z-up world coordinates
    Vec3d offset{st.cam3_dist * cp * sy, -st.cam3_dist * cp * cy, st.cam3_dist * sp};
    ProjCam3D cam;
    cam.eye = {st.cam3_tx + offset.x, st.cam3_ty + offset.y, st.cam3_tz + offset.z};

    Vec3d f{st.cam3_tx - cam.eye.x, st.cam3_ty - cam.eye.y, st.cam3_tz - cam.eye.z};
    double fl = std::sqrt(f.x * f.x + f.y * f.y + f.z * f.z);
    if (fl < 1e-9) fl = 1.0;
    cam.fwd = {f.x / fl, f.y / fl, f.z / fl};

    // right = normalize(fwd x world_up(0,0,1))
    Vec3d r{cam.fwd.y, -cam.fwd.x, 0.0};
    double rl = std::hypot(r.x, r.y);
    if (rl < 1e-6) r = {1.0, 0.0, 0.0};
    else r = {r.x / rl, r.y / rl, 0.0};
    cam.right = r;

    // up = right x fwd
    cam.up = {
        r.y * cam.fwd.z - r.z * cam.fwd.y,
        r.z * cam.fwd.x - r.x * cam.fwd.z,
        r.x * cam.fwd.y - r.y * cam.fwd.x
    };
    cam.fov_scale = 0.92 * std::min(static_cast<double>(c_sz.x), static_cast<double>(c_sz.y));
    cam.center = ImVec2(c_pos.x + 0.5f * c_sz.x, c_pos.y + 0.5f * c_sz.y);
    return cam;
}

void draw_3d_line(ImDrawList* dl, const ProjCam3D& cam, const Vec3d& a, const Vec3d& b, ImU32 col, float th = 1.5f) {
    ImVec2 sa, sb;
    if (cam.project(a, sa) && cam.project(b, sb)) {
        dl->AddLine(sa, sb, col, th);
    }
}

void draw_3d_simulation_pane(GCodeNesterState& st, bool is_light) {
    if (st.sim_dirty) {
        st.sim_segs = build_merged_simulation_3d(st.parts, st.bed);
        st.sim_total_s = st.sim_segs.empty() ? 0.0 : st.sim_segs.back().cum_time_s;
        if (st.sim_time_s > st.sim_total_s) st.sim_time_s = st.sim_total_s;
        if (st.sim_time_s <= 0.0 && st.sim_total_s > 0.0) {
            st.sim_time_s = st.sim_total_s * 0.45;  // Start preview at 45% so toolhead & cut progress are visible
        }
        st.sim_dirty = false;
    }

    ImGuiIO& io = ImGui::GetIO();
    if (st.sim_playing && st.sim_total_s > 0.0) {
        st.sim_time_s += static_cast<double>(io.DeltaTime) * static_cast<double>(st.sim_speed);
        if (st.sim_time_s >= st.sim_total_s) {
            st.sim_time_s = st.sim_total_s;
            st.sim_playing = false;
        }
    }

    // Playback Controls Bar
    if (ImGui::Button(st.sim_playing ? "一時停止" : "再生 (Play)", ImVec2(90.0f, 0.0f))) {
        if (!st.sim_playing && st.sim_time_s >= st.sim_total_s - 1e-3) {
            st.sim_time_s = 0.0;
        }
        st.sim_playing = !st.sim_playing;
    }
    ImGui::SameLine();
    if (ImGui::SmallButton("最初")) { st.sim_time_s = 0.0; st.sim_playing = false; }
    ImGui::SameLine();
    if (ImGui::SmallButton("完了")) { st.sim_time_s = st.sim_total_s; st.sim_playing = false; }
    ImGui::SameLine();
    ImGui::Text("速度:");
    ImGui::SameLine();
    if (ImGui::SmallButton("1x")) st.sim_speed = 1.0f;
    ImGui::SameLine();
    if (ImGui::SmallButton("5x")) st.sim_speed = 5.0f;
    ImGui::SameLine();
    if (ImGui::SmallButton("20x")) st.sim_speed = 20.0f;
    ImGui::SameLine();
    if (ImGui::SmallButton("50x")) st.sim_speed = 50.0f;
    ImGui::SameLine();
    if (ImGui::SmallButton("100x")) st.sim_speed = 100.0f;
    ImGui::SameLine();
    ImGui::TextDisabled("(%.0fx)", st.sim_speed);

    ImGui::SameLine();
    ImGui::Text(" | 視点:");
    ImGui::SameLine();
    if (ImGui::SmallButton("アイソメ")) { st.cam3_yaw_deg = -38.0; st.cam3_pitch_deg = 32.0; st.sim_need_fit = true; }
    ImGui::SameLine();
    if (ImGui::SmallButton("上面")) { st.cam3_yaw_deg = 0.0; st.cam3_pitch_deg = 89.0; st.sim_need_fit = true; }
    ImGui::SameLine();
    if (ImGui::SmallButton("正面")) { st.cam3_yaw_deg = 0.0; st.cam3_pitch_deg = 12.0; st.sim_need_fit = true; }
    ImGui::SameLine();
    ImGui::Checkbox("G0##sim", &st.sim_show_rapids);
    ImGui::SameLine();
    ImGui::Checkbox("未加工##sim", &st.sim_show_remaining);

    // Timeline Scrubber
    float pct = (st.sim_total_s > 1e-6) ? static_cast<float>(st.sim_time_s / st.sim_total_s * 100.0) : 0.0f;
    ImGui::SetNextItemWidth(-210.0f);
    if (ImGui::SliderFloat("##SimScrub", &pct, 0.0f, 100.0f, "進捗 %.1f%%")) {
        st.sim_time_s = (static_cast<double>(pct) / 100.0) * st.sim_total_s;
        st.sim_playing = false;
    }
    ImGui::SameLine();
    ImGui::Text("%s / %s", fmt_time(st.sim_time_s).c_str(), fmt_time(st.sim_total_s).c_str());

    // 3D Viewport Canvas
    ImVec2 c_pos = ImGui::GetCursorScreenPos();
    ImVec2 c_sz = ImGui::GetContentRegionAvail();
    if (c_sz.x < 50.0f) c_sz.x = 50.0f;
    if (c_sz.y < 50.0f) c_sz.y = 50.0f;

    if (st.sim_need_fit) {
        double bx0 = 0.0, by0 = 0.0, bx1 = st.bed.width_mm, by1 = st.bed.height_mm;
        bed_bounds(st.bed, bx0, by0, bx1, by1);
        st.cam3_tx = 0.5 * (bx0 + bx1);
        st.cam3_ty = 0.5 * (by0 + by1);
        st.cam3_tz = 0.0;
        st.cam3_dist = std::max(bx1 - bx0, by1 - by0) * 1.15;
        st.sim_need_fit = false;
    }

    ImGui::InvisibleButton("##Sim3DCanvas", c_sz,
                           ImGuiButtonFlags_MouseButtonLeft |
                               ImGuiButtonFlags_MouseButtonRight |
                               ImGuiButtonFlags_MouseButtonMiddle);
    bool hovered = ImGui::IsItemHovered();

    if (hovered && std::abs(io.MouseWheel) > 0.0f) {
        double factor = (io.MouseWheel > 0.0f) ? 0.87 : 1.15;
        st.cam3_dist = std::clamp(st.cam3_dist * factor, 60.0, 12000.0);
    }
    if (hovered && ImGui::IsMouseDragging(ImGuiMouseButton_Left)) {
        st.cam3_yaw_deg -= io.MouseDelta.x * 0.45;
        st.cam3_pitch_deg = std::clamp(st.cam3_pitch_deg + io.MouseDelta.y * 0.45, -85.0, 89.0);
    }
    if (hovered && (ImGui::IsMouseDragging(ImGuiMouseButton_Right) || ImGui::IsMouseDragging(ImGuiMouseButton_Middle))) {
        ProjCam3D cam_tmp = make_orbit_cam(st, c_pos, c_sz);
        double pan_s = st.cam3_dist * 0.0014;
        st.cam3_tx -= (cam_tmp.right.x * io.MouseDelta.x - cam_tmp.up.x * io.MouseDelta.y) * pan_s;
        st.cam3_ty -= (cam_tmp.right.y * io.MouseDelta.x - cam_tmp.up.y * io.MouseDelta.y) * pan_s;
        st.cam3_tz -= (cam_tmp.right.z * io.MouseDelta.x - cam_tmp.up.z * io.MouseDelta.y) * pan_s;
    }

    ProjCam3D cam = make_orbit_cam(st, c_pos, c_sz);
    ImDrawList* dl = ImGui::GetWindowDrawList();
    ImVec2 c_max(c_pos.x + c_sz.x, c_pos.y + c_sz.y);
    dl->PushClipRect(c_pos, c_max, true);

    ImU32 bg_u32 = is_light ? IM_COL32(236, 242, 248, 255) : IM_COL32(9, 13, 22, 255);
    dl->AddRectFilled(c_pos, c_max, bg_u32);

    // 1. Draw 3D Material Stock (Rectangle or Arbitrary Polygon Prism)
    double bx0 = 0.0, by0 = 0.0, bx1 = st.bed.width_mm, by1 = st.bed.height_mm;
    bed_bounds(st.bed, bx0, by0, bx1, by1);
    double T = 10.0;
    double tool_d = 2.0;
    if (!st.parts.empty()) {
        if (st.parts[0].meta.mat_thick_mm) T = *st.parts[0].meta.mat_thick_mm;
        if (st.parts[0].meta.tool_dia_mm) tool_d = *st.parts[0].meta.tool_dia_mm;
    }

    Poly2D bed_poly = effective_bed_polygon(st.bed);
    std::vector<ImVec2> stop_pts;
    bool all_vis = (bed_poly.size() >= 3);
    for (const auto& vp : bed_poly) {
        ImVec2 sp;
        if (!cam.project({vp.x, vp.y, 0.0}, sp)) { all_vis = false; break; }
        stop_pts.push_back(sp);
    }
    if (all_vis && !st.bed.use_polygon && stop_pts.size() == 4) {
        ImU32 stock_fill = is_light ? IM_COL32(226, 236, 248, 175) : IM_COL32(24, 38, 62, 165);
        dl->AddConvexPolyFilled(stop_pts.data(), 4, stock_fill);
    }

    // Bed Grid on Z=0
    ImU32 grid_col = is_light ? IM_COL32(180, 196, 214, 150) : IM_COL32(45, 62, 88, 150);
    double gx_start = std::floor(bx0 / 100.0) * 100.0;
    double gy_start = std::floor(by0 / 100.0) * 100.0;
    for (double gx = gx_start; gx <= bx1 + 1e-3; gx += 100.0) {
        draw_3d_line(dl, cam, {gx, by0, 0}, {gx, by1, 0}, grid_col, 1.0f);
    }
    for (double gy = gy_start; gy <= by1 + 1e-3; gy += 100.0) {
        draw_3d_line(dl, cam, {bx0, gy, 0}, {bx1, gy, 0}, grid_col, 1.0f);
    }

    // Stock wireframe prism edges
    bool is_foam_3d = (st.bed.machine_mode == NesterMachineMode::FoamCutter);
    double z_top_box = is_foam_3d ? std::max(50.0, st.bed.foam_block_span_mm) : 0.0;
    double z_bot_box = is_foam_3d ? 0.0 : -T;
    ImU32 box_top = is_light ? IM_COL32(15, 118, 110, 240) : IM_COL32(45, 212, 191, 220);
    ImU32 box_bot = is_light ? IM_COL32(100, 116, 139, 170) : IM_COL32(71, 85, 105, 180);
    for (size_t k = 0; k < bed_poly.size(); ++k) {
        const Vec2& p0 = bed_poly[k];
        const Vec2& p1 = bed_poly[(k + 1) % bed_poly.size()];
        draw_3d_line(dl, cam, {p0.x, p0.y, z_top_box}, {p1.x, p1.y, z_top_box}, box_top, 1.8f);
        draw_3d_line(dl, cam, {p0.x, p0.y, z_bot_box}, {p1.x, p1.y, z_bot_box}, box_bot, 1.2f);
        draw_3d_line(dl, cam, {p0.x, p0.y, z_bot_box}, {p0.x, p0.y, z_top_box}, box_bot, 1.2f);
    }

    // Origin XYZ axes
    draw_3d_line(dl, cam, {0, 0, 0}, {80, 0, 0}, IM_COL32(239, 68, 68, 255), 2.4f);
    draw_3d_line(dl, cam, {0, 0, 0}, {0, 80, 0}, IM_COL32(34, 197, 94, 255), 2.4f);
    draw_3d_line(dl, cam, {0, 0, 0}, {0, 0, 60}, IM_COL32(59, 130, 246, 255), 2.4f);

    // 2. Draw 3D Toolpath Segments (Played vs Remaining) + Compute Active Toolhead / Hot-Wire Pos
    Vec3d tool_pos{0.0, 0.0, is_foam_3d ? 0.0 : st.bed.safe_z_mm};
    Vec3d tool_pos_r{0.0, 0.0, z_top_box};
    bool tool_cutting = false;
    bool found_tool = false;

    ImU32 rapid_done = is_light ? IM_COL32(217, 119, 6, 150) : IM_COL32(251, 191, 36, 130);
    ImU32 rapid_rem  = is_light ? IM_COL32(148, 163, 184, 70) : IM_COL32(100, 116, 139, 55);
    ImU32 cut_rem    = is_light ? IM_COL32(148, 163, 184, 120) : IM_COL32(100, 116, 139, 95);
    ImU32 trans_done = is_light ? IM_COL32(219, 39, 119, 210) : IM_COL32(244, 114, 182, 220);

    double prev_cum = 0.0;
    for (const auto& s : st.sim_segs) {
        Vec3d a{s.x0, s.y0, s.z0};
        Vec3d b{s.x1, s.y1, s.z1};
        Vec3d ar{s.rx0, s.ry0, z_top_box};
        Vec3d br{s.rx1, s.ry1, z_top_box};

        if (s.cum_time_s <= st.sim_time_s + 1e-9) {
            // Fully played segment
            if (s.is_foam) {
                ImU32 col = s.is_transition ? trans_done : part_color_u32(s.part_index, true, false, false, is_light);
                draw_3d_line(dl, cam, a, b, col, s.is_transition ? 1.5f : 2.0f);
                draw_3d_line(dl, cam, ar, br, col, s.is_transition ? 1.3f : 1.7f);
            } else if (!s.is_rapid) {
                ImU32 col = part_color_u32(s.part_index, true, false, false, is_light);
                draw_3d_line(dl, cam, a, b, col, 1.9f);
            } else if (st.sim_show_rapids) {
                draw_3d_line(dl, cam, a, b, rapid_done, 1.1f);
            }
            tool_pos = b;
            tool_pos_r = br;
            tool_cutting = !s.is_rapid;
        } else if (!found_tool && st.sim_time_s >= prev_cum) {
            // Active segment containing current toolhead / hot wire
            double frac = (s.duration_s > 1e-9)
                              ? std::clamp((st.sim_time_s - prev_cum) / s.duration_s, 0.0, 1.0)
                              : 1.0;
            Vec3d mid{
                a.x + (b.x - a.x) * frac,
                a.y + (b.y - a.y) * frac,
                a.z + (b.z - a.z) * frac
            };
            Vec3d mid_r{
                ar.x + (br.x - ar.x) * frac,
                ar.y + (br.y - ar.y) * frac,
                z_top_box
            };
            tool_pos = mid;
            tool_pos_r = mid_r;
            tool_cutting = !s.is_rapid;
            found_tool = true;

            if (s.is_foam) {
                ImU32 col = s.is_transition ? trans_done : part_color_u32(s.part_index, true, false, false, is_light);
                draw_3d_line(dl, cam, a, mid, col, 2.2f);
                draw_3d_line(dl, cam, ar, mid_r, col, 1.9f);
                if (st.sim_show_remaining) {
                    draw_3d_line(dl, cam, mid, b, cut_rem, 1.0f);
                    draw_3d_line(dl, cam, mid_r, br, cut_rem, 0.9f);
                }
            } else if (!s.is_rapid) {
                ImU32 col = part_color_u32(s.part_index, true, false, false, is_light);
                draw_3d_line(dl, cam, a, mid, col, 2.2f);
                if (st.sim_show_remaining) draw_3d_line(dl, cam, mid, b, cut_rem, 1.1f);
            } else if (st.sim_show_rapids) {
                draw_3d_line(dl, cam, a, mid, rapid_done, 1.2f);
                if (st.sim_show_remaining) draw_3d_line(dl, cam, mid, b, rapid_rem, 1.0f);
            }
        } else if (st.sim_show_remaining) {
            // Remaining unplayed segment
            if (s.is_foam) {
                ImU32 rc = s.is_transition ? rapid_rem : cut_rem;
                draw_3d_line(dl, cam, a, b, rc, 1.0f);
                draw_3d_line(dl, cam, ar, br, rc, 0.9f);
            } else if (!s.is_rapid) {
                draw_3d_line(dl, cam, a, b, cut_rem, 1.0f);
            } else if (st.sim_show_rapids) {
                draw_3d_line(dl, cam, a, b, rapid_rem, 0.9f);
            }
        }
        prev_cum = s.cum_time_s;
    }

    // 3. Draw Animated 3D Endmill Toolhead OR Glowing Hot Wire
    if (!st.sim_segs.empty() && is_foam_3d) {
        ImU32 wire_col = tool_cutting ? IM_COL32(255, 85, 34, 255) : IM_COL32(56, 189, 248, 255);
        ImU32 wire_glow = tool_cutting ? IM_COL32(255, 160, 40, 120) : IM_COL32(56, 189, 248, 90);
        draw_3d_line(dl, cam, tool_pos, tool_pos_r, wire_glow, 6.0f);
        draw_3d_line(dl, cam, tool_pos, tool_pos_r, wire_col, 2.5f);
        ImVec2 sl, sr;
        if (cam.project(tool_pos, sl)) dl->AddCircleFilled(sl, 5.0f, wire_col);
        if (cam.project(tool_pos_r, sr)) dl->AddCircleFilled(sr, 5.0f, wire_col);
    } else if (!st.sim_segs.empty()) {
        double r_flute = std::max(tool_d * 0.5, 2.0);
        double h_flute = std::max(T + 12.0, 22.0);
        double h_collet = h_flute + 24.0;
        ImU32 flute_col = tool_cutting ? IM_COL32(249, 115, 22, 255) : IM_COL32(56, 189, 248, 255);
        ImU32 collet_col = is_light ? IM_COL32(71, 85, 105, 255) : IM_COL32(203, 213, 225, 255);

        // Draw 12-segment cylinder rings for flute & collet
        constexpr int N = 12;
        for (int k = 0; k < N; ++k) {
            double a0 = 2.0 * kPi * k / N;
            double a1 = 2.0 * kPi * (k + 1) / N;
            Vec3d p0{tool_pos.x + r_flute * std::cos(a0), tool_pos.y + r_flute * std::sin(a0), tool_pos.z};
            Vec3d p1{tool_pos.x + r_flute * std::cos(a1), tool_pos.y + r_flute * std::sin(a1), tool_pos.z};
            Vec3d q0{p0.x, p0.y, tool_pos.z + h_flute};
            Vec3d q1{p1.x, p1.y, tool_pos.z + h_flute};
            draw_3d_line(dl, cam, p0, p1, flute_col, 2.0f);
            draw_3d_line(dl, cam, q0, q1, flute_col, 1.6f);
            if (k % 3 == 0) draw_3d_line(dl, cam, p0, q0, flute_col, 1.5f);

            double r_col = r_flute * 2.4;
            Vec3d c0{tool_pos.x + r_col * std::cos(a0), tool_pos.y + r_col * std::sin(a0), tool_pos.z + h_flute};
            Vec3d c1{tool_pos.x + r_col * std::cos(a1), tool_pos.y + r_col * std::sin(a1), tool_pos.z + h_flute};
            Vec3d d0{c0.x, c0.y, tool_pos.z + h_collet};
            Vec3d d1{c1.x, c1.y, tool_pos.z + h_collet};
            draw_3d_line(dl, cam, c0, c1, collet_col, 1.6f);
            draw_3d_line(dl, cam, d0, d1, collet_col, 1.6f);
            if (k % 3 == 0) draw_3d_line(dl, cam, c0, d0, collet_col, 1.4f);
        }
        ImVec2 tip_s;
        if (cam.project(tool_pos, tip_s)) {
            dl->AddCircleFilled(tip_s, 4.5f, flute_col);
        }
    }

    // HUD readout at bottom-left
    ImU32 hud_col = is_light ? IM_COL32(30, 41, 59, 255) : IM_COL32(226, 232, 240, 255);
    char hud[160];
    std::snprintf(hud, sizeof(hud),
                  "Tool: X=%.1f  Y=%.1f  Z=%.2f mm  [%s]  |  左ドラッグ: 3D回転 / 右ドラッグ: パン / ホイール: ズーム",
                  tool_pos.x, tool_pos.y, tool_pos.z,
                  tool_cutting ? "切削中 (CUT)" : "早送り (RAPID)");
    dl->AddText(ImVec2(c_pos.x + 10.0f, c_max.y - 22.0f), hud_col, hud);

    dl->PopClipRect();
}

}  // namespace

void GCodeNesterState::mark_layout_dirty() {
    update_nester_layout_status(parts, bed, &collision_points);
    size_t vis_cnt = 0;
    for (const auto& p : parts) if (p.visible) ++vis_cnt;
    ensure_nester_transitions(bed, vis_cnt);
    if (selected_trans_idx >= static_cast<int>(bed.transitions.size())) {
        selected_trans_idx = bed.transitions.empty() ? -1 : static_cast<int>(bed.transitions.size()) - 1;
    }
    if (bed.machine_mode == NesterMachineMode::FoamCutter) {
        trans_collisions = check_transition_collisions(parts, bed, &trans_collision_pts);
    } else {
        trans_collisions.clear();
        trans_collision_pts.clear();
    }
    sim_dirty = true;
}

bool GCodeNesterState::add_gcode_text(const std::string& gcode_text,
                                      const std::string& name,
                                      const std::string& source_path) {
    NestedGCodePart cand = parse_gcode_part(gcode_text, name, source_path);
    if (cand.segments.empty()) {
        error_msg = "エラー: " + name + " に有効な切削パスが見つかりません。";
        return false;
    }

    if (parts.empty()) {
        if (cand.meta.is_foam_gcode) {
            bed.machine_mode = NesterMachineMode::FoamCutter;
            if (cand.meta.feed_rate && *cand.meta.feed_rate > 10.0) {
                bed.foam_travel_feed = *cand.meta.feed_rate;
            }
        } else if (cand.meta.safe_z_mm > 0.0) {
            bed.safe_z_mm = cand.meta.safe_z_mm;
        }
    } else {
        auto val = check_metadata_compatible(parts[0].meta, cand.meta, name, bed.machine_mode);
        if (!val.ok) {
            error_msg = "メタデータ不一致のため読込拒否: " + val.error_msg;
            return false;
        }
    }

    cand.id = next_part_id++;
    cand.color_index = static_cast<int>(parts.size());

    double gap = std::max(0.0, bed.part_gap_mm);
    if (parts.empty()) {
        cand.tx = gap - cand.local_min.x;
        cand.ty = gap - cand.local_min.y;
    } else {
        double max_x = 0.0;
        for (const auto& p : parts) {
            if (p.visible) max_x = std::max(max_x, p.world_max.x);
        }
        double pw = cand.local_max.x - cand.local_min.x;
        if (max_x + gap + pw <= bed.width_mm) {
            cand.tx = (max_x + gap) - cand.local_min.x;
            cand.ty = gap - cand.local_min.y;
        } else {
            double max_y = 0.0;
            for (const auto& p : parts) {
                if (p.visible) max_y = std::max(max_y, p.world_max.y);
            }
            cand.tx = gap - cand.local_min.x;
            cand.ty = (max_y + gap) - cand.local_min.y;
        }
    }

    parts.push_back(std::move(cand));
    selected_idx = static_cast<int>(parts.size()) - 1;
    mark_layout_dirty();
    status_msg = "読込完了: " + name + " (計 " + std::to_string(parts.size()) + " パーツ)";
    return true;
}

bool GCodeNesterState::load_nester_bundle_file(const std::string& filepath, bool replace_existing) {
    std::ifstream ifs(filepath);
    if (!ifs.is_open()) {
        error_msg = "ファイルを開けません: " + filepath;
        return false;
    }
    std::ostringstream oss;
    oss << ifs.rdbuf();
    std::string content = oss.str();

    NesterBedConfig loaded_bed = bed;
    std::vector<NestedGCodePart> loaded_parts;
    std::string err;
    if (!load_nester_bundle_gcode(content, loaded_bed, loaded_parts, &err)) {
        error_msg = err;
        return false;
    }

    if (replace_existing || parts.empty()) {
        bed = loaded_bed;
        parts.clear();
        next_part_id = 1;
        for (size_t i = 0; i < loaded_parts.size(); ++i) {
            loaded_parts[i].id = next_part_id++;
            loaded_parts[i].color_index = static_cast<int>(i);
            loaded_parts[i].source_path = filepath;
            parts.push_back(std::move(loaded_parts[i]));
        }
    } else {
        // Append after checking metadata compatibility against existing parts[0]
        for (auto& lp : loaded_parts) {
            NesterValidation v = check_metadata_compatible(parts[0].meta, lp.meta, lp.name, bed.machine_mode);
            if (!v.ok) {
                error_msg = "メタデータ不一致により追加拒否:\n" + v.error_msg;
                return false;
            }
        }
        for (auto& lp : loaded_parts) {
            lp.id = next_part_id++;
            lp.color_index = static_cast<int>(parts.size());
            lp.source_path = filepath;
            parts.push_back(std::move(lp));
        }
    }

    selected_idx = parts.empty() ? -1 : 0;
    dragging_part = false;
    rotating_modal = false;
    rot_modal_num_buf.clear();
    error_msg.clear();
    mark_layout_dirty();
    need_fit = true;
    sim_need_fit = true;
    status_msg = "結合Gコードを再編集用に読込完了 (" + std::to_string(parts.size()) + " パーツ)";
    return true;
}

bool GCodeNesterState::add_gcode_file(const std::string& filepath) {
    // Auto-detect WingGenerator Nester bundle G-code so users can reopen exported files seamlessly
    {
        std::ifstream ifs(filepath);
        if (ifs.is_open()) {
            std::ostringstream oss;
            oss << ifs.rdbuf();
            std::string content = oss.str();
            if (is_nester_bundle_gcode(content)) {
                return load_nester_bundle_file(filepath, /*replace_existing=*/parts.empty());
            }
        }
    }
    std::string err;
    auto opt = load_gcode_part_file(filepath, &err);
    if (!opt) {
        error_msg = err;
        return false;
    }
    return add_gcode_text(opt->raw_gcode, opt->name, filepath);
}

int GCodeNesterState::add_gcode_directory(const std::string& dirpath) {
    std::vector<std::string> files;
    try {
        for (const auto& entry : fs::directory_iterator(dirpath)) {
            if (!entry.is_regular_file()) continue;
            std::string ext = entry.path().extension().string();
            std::transform(ext.begin(), ext.end(), ext.begin(), ::tolower);
            if (ext == ".gcode" || ext == ".nc" || ext == ".tap" || ext == ".ngc") {
                files.push_back(entry.path().string());
            }
        }
    } catch (...) {
        return 0;
    }
    std::sort(files.begin(), files.end());

    int loaded = 0;
    std::string rejected;
    for (const auto& f : files) {
        if (add_gcode_file(f)) {
            ++loaded;
        } else if (!error_msg.empty()) {
            if (!rejected.empty()) rejected += "\n";
            rejected += error_msg;
        }
    }
    if (loaded > 0) {
        auto_nest_parts(parts, bed, &collision_points);
        sim_dirty = true;
        need_fit = true;
        sim_need_fit = true;
    }
    if (!rejected.empty()) {
        error_msg = rejected;
    }
    return loaded;
}

NesterUndoSnapshot GCodeNesterState::capture_snapshot(const std::string& label) const {
    NesterUndoSnapshot s;
    s.bed = bed;
    s.parts = parts;
    s.selected_idx = selected_idx;
    s.next_part_id = next_part_id;
    s.label = label;
    return s;
}

void GCodeNesterState::push_undo_snapshot(NesterUndoSnapshot snap) {
    constexpr size_t kMaxUndo = 50;
    if (undo_stack.size() >= kMaxUndo) {
        undo_stack.erase(undo_stack.begin());
    }
    undo_stack.push_back(std::move(snap));
    redo_stack.clear();
}

void GCodeNesterState::push_undo(const std::string& label) {
    push_undo_snapshot(capture_snapshot(label));
}

bool GCodeNesterState::undo() {
    if (undo_stack.empty()) return false;
    NesterUndoSnapshot target = std::move(undo_stack.back());
    undo_stack.pop_back();

    NesterUndoSnapshot cur = capture_snapshot(target.label);
    redo_stack.push_back(std::move(cur));

    bed = target.bed;
    parts = std::move(target.parts);
    selected_idx = target.selected_idx;
    next_part_id = target.next_part_id;
    dragging_part = false;
    rotating_modal = false;
    rot_modal_num_buf.clear();
    pending_undo_snap.reset();
    mark_layout_dirty();
    status_msg = "元に戻す (Undo): " + (target.label.empty() ? "操作" : target.label);
    return true;
}

bool GCodeNesterState::redo() {
    if (redo_stack.empty()) return false;
    NesterUndoSnapshot target = std::move(redo_stack.back());
    redo_stack.pop_back();

    NesterUndoSnapshot cur = capture_snapshot(target.label);
    undo_stack.push_back(std::move(cur));

    bed = target.bed;
    parts = std::move(target.parts);
    selected_idx = target.selected_idx;
    next_part_id = target.next_part_id;
    dragging_part = false;
    rotating_modal = false;
    rot_modal_num_buf.clear();
    pending_undo_snap.reset();
    mark_layout_dirty();
    status_msg = "やり直し (Redo): " + (target.label.empty() ? "操作" : target.label);
    return true;
}

void GCodeNesterState::clear_all() {
    if (!parts.empty()) {
        push_undo("全クリア");
    }
    parts.clear();
    collision_points.clear();
    sim_segs.clear();
    sim_dirty = true;
    sim_playing = false;
    sim_time_s = 0.0;
    sim_total_s = 0.0;
    selected_idx = -1;
    dragging_part = false;
    rotating_modal = false;
    rot_modal_num_buf.clear();
    error_msg.clear();
    status_msg = "全パーツをクリアしました";
}

LauncherAction draw_gcode_nester_mode(int win_w, int win_h, float menu_h,
                                      GCodeNesterState& st) {
    LauncherAction act;
    const auto& pal = ui_palette();
    bool is_light = (current_theme_mode() == ThemeMode::Light);

    ImGui::SetNextWindowPos(ImVec2(0.0f, menu_h));
    ImGui::SetNextWindowSize(ImVec2(static_cast<float>(win_w), static_cast<float>(win_h) - menu_h));
    ImGui::PushStyleColor(ImGuiCol_WindowBg, pal.bg);
    ImGui::Begin("##GCodeNesterRoot", nullptr,
                 ImGuiWindowFlags_NoTitleBar | ImGuiWindowFlags_NoResize |
                     ImGuiWindowFlags_NoMove | ImGuiWindowFlags_NoCollapse);

    // Global keyboard shortcuts: Ctrl+Z (Undo), Ctrl+Y / Ctrl+Shift+Z (Redo), F (Fit)
    ImGuiIO& io = ImGui::GetIO();
    if (!io.WantTextInput && !st.rotating_modal) {
        if (io.KeyCtrl && ImGui::IsKeyPressed(ImGuiKey_Z)) {
            if (io.KeyShift) st.redo();
            else st.undo();
        } else if (io.KeyCtrl && ImGui::IsKeyPressed(ImGuiKey_Y)) {
            st.redo();
        } else if (st.active_view_tab == 0 && ImGui::IsKeyPressed(ImGuiKey_F)) {
            st.need_fit = true;
        }
    }

    float left_w = 376.0f;
    float right_w = std::max(300.0f, static_cast<float>(win_w) - left_w - 26.0f);
    float body_h = static_cast<float>(win_h) - menu_h - 18.0f;

    // ==================== Left Controls Panel ====================
    ImGui::BeginChild("##NesterLeft", ImVec2(left_w, body_h), true);

    if (ImGui::Button("← ランチャー")) {
        act.switch_mode = true;
        act.next_mode = AppMode::Launcher;
    }
    ImGui::SameLine();
    if (ImGui::Button("Batch")) {
        act.switch_mode = true;
        act.next_mode = AppMode::Batch;
    }
    ImGui::SameLine();
    if (ImGui::Button("Foam CAM")) {
        act.switch_mode = true;
        act.next_mode = AppMode::FoamCam;
    }
    ImGui::SameLine();
    ImGui::TextColored(pal.accent, "G-code Nester");

    // Undo / Redo toolbar buttons
    bool can_undo = !st.undo_stack.empty();
    bool can_redo = !st.redo_stack.empty();
    if (!can_undo) ImGui::BeginDisabled();
    if (ImGui::SmallButton("↩ 戻す (Ctrl+Z)")) st.undo();
    if (!can_undo) ImGui::EndDisabled();
    if (can_undo && ImGui::IsItemHovered()) {
        ImGui::SetTooltip("元に戻す: %s (%zu件)", st.undo_stack.back().label.c_str(), st.undo_stack.size());
    }
    ImGui::SameLine();
    if (!can_redo) ImGui::BeginDisabled();
    if (ImGui::SmallButton("↪ やり直し (Ctrl+Y)")) st.redo();
    if (!can_redo) ImGui::EndDisabled();
    if (can_redo && ImGui::IsItemHovered()) {
        ImGui::SetTooltip("やり直し: %s (%zu件)", st.redo_stack.back().label.c_str(), st.redo_stack.size());
    }

    // Machine Mode Switcher: Milling vs Foam Cutter
    int m_mode = (st.bed.machine_mode == NesterMachineMode::FoamCutter) ? 1 : 0;
    if (ImGui::RadioButton("フライス (3軸)", &m_mode, 0)) {
        if (st.bed.machine_mode != NesterMachineMode::Milling) {
            st.push_undo("フライスモードへ切替");
            st.bed.machine_mode = NesterMachineMode::Milling;
            st.selected_trans_idx = -1;
            st.dragging_trans_cp = -1;
            st.mark_layout_dirty();
        }
    }
    ImGui::SameLine();
    if (ImGui::RadioButton("フォームカッター (Foam)", &m_mode, 1)) {
        if (st.bed.machine_mode != NesterMachineMode::FoamCutter) {
            st.push_undo("フォームカッターモードへ切替");
            st.bed.machine_mode = NesterMachineMode::FoamCutter;
            st.mark_layout_dirty();
        }
    }
    const bool is_foam_mode = (st.bed.machine_mode == NesterMachineMode::FoamCutter);
    ImGui::Separator();

    // 1. Material Bed (加工範囲) & Collision Margin
    if (UiCard _c("1. 加工範囲 & 干渉マージン"); _c) {
        bool bed_changed = false;

        int shape_mode = st.bed.use_polygon ? 1 : 0;
        if (ImGui::RadioButton("長方形", &shape_mode, 0)) {
            st.push_undo("材料形状を長方形へ変更");
            st.bed.use_polygon = false;
            st.drawing_bed_poly = false;
            st.poly_coord_buf.clear();
            bed_changed = true;
            st.need_fit = true;
            st.sim_need_fit = true;
        }
        ImGui::SameLine();
        if (ImGui::RadioButton("任意多角形 (CAD入力)", &shape_mode, 1)) {
            st.push_undo("材料形状を任意多角形へ変更");
            st.bed.use_polygon = true;
            if (st.bed.polygon.size() < 3) {
                st.bed.polygon = {
                    {0.0, 0.0}, {st.bed.width_mm, 0.0},
                    {st.bed.width_mm, st.bed.height_mm}, {0.0, st.bed.height_mm}
                };
            }
            bed_changed = true;
            st.need_fit = true;
            st.sim_need_fit = true;
        }

        if (!st.bed.use_polygon) {
            // Clean, wide direct-input fields (no cramped +/- buttons)
            double bw = st.bed.width_mm;
            double bh = st.bed.height_mm;
            ImGui::SetNextItemWidth(135.0f);
            if (ImGui::InputDouble("幅 X (mm)", &bw, 0.0, 0.0, "%.1f")) {
                st.bed.width_mm = std::max(50.0, bw);
                bed_changed = true;
            }
            ImGui::SetNextItemWidth(135.0f);
            if (ImGui::InputDouble("高さ Y (mm)", &bh, 0.0, 0.0, "%.1f")) {
                st.bed.height_mm = std::max(50.0, bh);
                bed_changed = true;
            }

            if (ImGui::SmallButton("1800x900")) { st.push_undo("材料サイズ変更"); st.bed.width_mm = 1800; st.bed.height_mm = 900; bed_changed = true; st.need_fit = true; st.sim_need_fit = true; }
            ImGui::SameLine();
            if (ImGui::SmallButton("1200x600")) { st.push_undo("材料サイズ変更"); st.bed.width_mm = 1200; st.bed.height_mm = 600; bed_changed = true; st.need_fit = true; st.sim_need_fit = true; }
            ImGui::SameLine();
            if (ImGui::SmallButton("900x600")) { st.push_undo("材料サイズ変更"); st.bed.width_mm = 900; st.bed.height_mm = 600; bed_changed = true; st.need_fit = true; st.sim_need_fit = true; }
            ImGui::SameLine();
            if (ImGui::SmallButton("1000x500")) { st.push_undo("材料サイズ変更"); st.bed.width_mm = 1000; st.bed.height_mm = 500; bed_changed = true; st.need_fit = true; st.sim_need_fit = true; }
        } else {
            double p_area = (st.bed.polygon.size() >= 3) ? poly_area(st.bed.polygon) : 0.0;
            ImGui::Text("多角形頂点: %zu  |  面積: %.0f mm²", st.bed.polygon.size(), p_area);
            if (st.drawing_bed_poly) {
                ImGui::PushStyleColor(ImGuiCol_Button, ImVec4(0.82f, 0.30f, 0.12f, 1.0f));
                ImGui::PushStyleColor(ImGuiCol_ButtonHovered, ImVec4(0.92f, 0.38f, 0.18f, 1.0f));
                if (ImGui::Button("✓ 描画を確定 (右クリック/Enter)", ImVec2(-1.0f, 25.0f))) {
                    st.drawing_bed_poly = false;
                    st.poly_coord_buf.clear();
                    bed_changed = true;
                }
                ImGui::PopStyleColor(2);
            }
            ImGui::TextDisabled("2Dビュー上で右クリック: 頂点追加/削除・描画開始");
        }

        ImGui::Separator();
        double cmarg = st.bed.collision_margin_mm;
        double gap = st.bed.part_gap_mm;
        ImGui::SetNextItemWidth(135.0f);
        if (ImGui::InputDouble("干渉余白 (mm)", &cmarg, 0.0, 0.0, "%.1f")) {
            st.bed.collision_margin_mm = std::max(0.0, cmarg);
            bed_changed = true;
        }
        ImGui::SetNextItemWidth(135.0f);
        if (ImGui::InputDouble("配置間隔 (mm)", &gap, 0.0, 0.0, "%.1f")) {
            st.bed.part_gap_mm = std::max(0.0, gap);
        }
        if (is_foam_mode) {
            double fk = st.bed.foam_kerf_mm;
            double tf = st.bed.foam_travel_feed;
            double sp = st.bed.foam_block_span_mm;
            ImGui::SetNextItemWidth(135.0f);
            if (ImGui::InputDouble("カーフ幅 (mm)", &fk, 0.0, 0.0, "%.2f")) {
                st.bed.foam_kerf_mm = std::clamp(fk, 0.0, 10.0);
                bed_changed = true;
            }
            ImGui::SetNextItemWidth(135.0f);
            if (ImGui::InputDouble("パーツ間送り F (mm/min)", &tf, 0.0, 0.0, "%.0f")) {
                st.bed.foam_travel_feed = std::clamp(tf, 10.0, 5000.0);
                st.sim_dirty = true;
            }
            ImGui::SetNextItemWidth(135.0f);
            if (ImGui::InputDouble("ブロック幅 Z (mm)", &sp, 0.0, 0.0, "%.1f")) {
                st.bed.foam_block_span_mm = std::clamp(sp, 50.0, 5000.0);
                st.sim_dirty = true;
            }
            if (ImGui::Checkbox("常時通電 (パーツ間も熱線ON)", &st.bed.foam_wire_always_on)) st.sim_dirty = true;
            if (ImGui::Checkbox("終了後 原点(0,0)へ戻る", &st.bed.foam_return_home)) {
                bed_changed = true;
            }
            ImGui::Checkbox("4軸 右タワー軌跡を表示", &st.show_right_tower);
        } else {
            double sz = st.bed.safe_z_mm;
            ImGui::SetNextItemWidth(135.0f);
            if (ImGui::InputDouble("安全Z (mm)", &sz, 0.0, 0.0, "%.1f")) {
                st.bed.safe_z_mm = std::max(1.0, sz);
                st.sim_dirty = true;
            }
        }
        if (bed_changed) {
            st.mark_layout_dirty();
        }
    }

    // 2. Active Metadata Reference & Error Banner
    if (UiCard _c("2. 切削条件メタデータ (一致チェック)"); _c) {
        if (st.parts.empty()) {
            ImGui::TextDisabled("Gコード未読込 (最初のファイルが基準条件になります)");
        } else {
            const auto& m = st.parts[0].meta;
            if (is_foam_mode) {
                ImGui::Text("方式: %s (%c%c%s) | 熱線: %s S%s",
                            m.is_4axis_foam ? "4軸ホットワイヤ" : "2軸 (2-DOF)",
                            m.ax_lh, m.ax_lv,
                            m.is_4axis_foam ? (std::string(1, m.ax_rh) + std::string(1, m.ax_rv)).c_str() : "",
                            m.spindle_cmd.c_str(),
                            fmt_opt(m.spindle_rpm, "", 0).c_str());
                ImGui::TextDisabled("干渉判定距離: カーフ %.1f + 余白 %.1f = %.1f mm",
                                    st.bed.foam_kerf_mm, st.bed.collision_margin_mm,
                                    st.bed.foam_kerf_mm + st.bed.collision_margin_mm);
            } else {
                double td = m.tool_dia_mm.value_or(2.0);
                ImGui::Text("厚さ: %s  |  工具径: %s",
                            fmt_opt(m.mat_thick_mm, "mm", 2).c_str(),
                            fmt_opt(m.tool_dia_mm, "mm", 2).c_str());
                ImGui::Text("回転数: %s  |  送り速度: %s",
                            fmt_opt(m.spindle_rpm, " RPM", 0).c_str(),
                            fmt_opt(m.feed_rate, " mm/min", 1).c_str());
                ImGui::TextDisabled("干渉判定距離: 工具径 %.1f + 余白 %.1f = %.1f mm",
                                    td, st.bed.collision_margin_mm, td + st.bed.collision_margin_mm);
            }
        }
        if (!st.error_msg.empty()) {
            ImGui::PushStyleColor(ImGuiCol_ChildBg,
                                  is_light ? ImVec4(1.0f, 0.90f, 0.90f, 1.0f) : ImVec4(0.32f, 0.08f, 0.10f, 1.0f));
            ImGui::BeginChild("##NesterErr", ImVec2(-1.0f, 58.0f), true);
            ImGui::TextColored(ImVec4(1.0f, 0.42f, 0.42f, 1.0f), "エラー:");
            ImGui::TextWrapped("%s", st.error_msg.c_str());
            ImGui::EndChild();
            ImGui::PopStyleColor();
            if (ImGui::SmallButton("エラーを閉じる")) st.error_msg.clear();
        }
    }

    // 3. File & Nesting Actions
    ImGui::Spacing();
    if (ImGui::Button("+ Gコード追加 (複数選択)", ImVec2(-1.0f, 26.0f))) {
        auto files = open_files_dialog("Gコードファイルを追加 (複数選択可)",
                                       "G-code Files", "*.gcode *.nc *.tap *.ngc");
        if (!files.empty()) {
            auto pre_snap = st.capture_snapshot("Gコード追加");
            st.error_msg.clear();
            int ok_cnt = 0;
            std::string errs;
            for (const auto& f : files) {
                if (st.add_gcode_file(f)) ++ok_cnt;
                else if (!st.error_msg.empty()) {
                    if (!errs.empty()) errs += "\n";
                    errs += st.error_msg;
                }
            }
            if (!errs.empty()) st.error_msg = errs;
            if (ok_cnt > 0) {
                st.push_undo_snapshot(std::move(pre_snap));
                st.need_fit = true;
                st.sim_need_fit = true;
            }
        }
    }
    if (ImGui::Button("自動配置 (Auto-Nest)", ImVec2(174.0f, 25.0f))) {
        if (!st.parts.empty()) st.push_undo("自動配置");
        auto_nest_parts(st.parts, st.bed, &st.collision_points);
        st.sim_dirty = true;
        st.need_fit = true;
        st.status_msg = "自動配置を実行しました";
    }
    ImGui::SameLine();
    if (ImGui::Button("全クリア", ImVec2(-1.0f, 25.0f))) {
        st.clear_all();
    }

    bool can_opt_order = (st.parts.size() >= 2);
    if (!can_opt_order) ImGui::BeginDisabled();
    if (ImGui::Button("加工順最適化 (空中移動最小)", ImVec2(-1.0f, 25.0f))) {
        st.push_undo("加工順最適化");
        double before_d = 0.0, after_d = 0.0;
        int sel_id = (st.selected_idx >= 0 && st.selected_idx < static_cast<int>(st.parts.size()))
                         ? st.parts[static_cast<size_t>(st.selected_idx)].id
                         : -1;
        optimize_cutting_order(st.parts, &before_d, &after_d);
        if (sel_id >= 0) {
            for (int k = 0; k < static_cast<int>(st.parts.size()); ++k) {
                if (st.parts[static_cast<size_t>(k)].id == sel_id) {
                    st.selected_idx = k;
                    break;
                }
            }
        }
        st.sim_dirty = true;
        char mbuf[128];
        std::snprintf(mbuf, sizeof(mbuf), "加工順を最適化: 空中移動 %.1f → %.1f mm (%.1f mm 短縮)",
                      before_d, after_d, std::max(0.0, before_d - after_d));
        st.status_msg = mbuf;
    }
    if (!can_opt_order) ImGui::EndDisabled();

    ImGui::PushStyleColor(ImGuiCol_Button, ImVec4(0.08f, 0.48f, 0.28f, 1.0f));
    ImGui::PushStyleColor(ImGuiCol_ButtonHovered, ImVec4(0.11f, 0.60f, 0.36f, 1.0f));
    bool can_export = !st.parts.empty();
    if (!can_export) ImGui::BeginDisabled();
    if (ImGui::Button("結合 Gコード出力", ImVec2(174.0f, 28.0f))) {
        const char* def_fn = is_foam_mode ? "nested_foam.nc" : "nested_milling.gcode";
        if (auto path = save_file_dialog("結合 Gコードを保存", def_fn,
                                         "G-code Files", "*.gcode *.nc")) {
            std::string merged = export_merged_gcode(st.parts, st.bed);
            std::ofstream ofs(*path);
            if (ofs.is_open()) {
                ofs << merged;
                st.status_msg = "結合 Gコードを保存しました (再編集メタデータ埋込済): " + *path;
            } else {
                st.error_msg = "保存エラー: " + *path;
            }
        }
    }
    if (!can_export) ImGui::EndDisabled();
    ImGui::PopStyleColor(2);
    ImGui::SameLine();
    if (ImGui::Button("結合Gコード読込 (再編集)", ImVec2(-1.0f, 28.0f))) {
        auto files = open_files_dialog("結合 Gコードを開いて再編集",
                                       "G-code Files", "*.gcode *.nc *.tap *.ngc");
        if (!files.empty()) {
            auto pre_snap = st.capture_snapshot("結合Gコード読込");
            if (st.load_nester_bundle_file(files[0], /*replace_existing=*/true)) {
                st.push_undo_snapshot(std::move(pre_snap));
            }
        }
    }

    ImGui::Separator();

    // 4. Parts List (with cutting order #1, #2... + Up/Down + Drag-and-Drop reorder)
    double air_dist_mm = compute_inter_part_rapid_distance(st.parts);
    ImGui::Text("加工順・配置パーツ (%zu) | 空中移動 %.1f mm", st.parts.size(), air_dist_mm);
    ImGui::BeginChild("##PartsList", ImVec2(-1.0f, 155.0f), true);
    int delete_idx = -1;
    int dup_idx = -1;
    int move_from = -1;
    int move_to = -1;
    int vis_order_num = 0;
    for (int i = 0; i < static_cast<int>(st.parts.size()); ++i) {
        auto& p = st.parts[static_cast<size_t>(i)];
        ImGui::PushID(p.id);
        bool vis_tmp = p.visible;
        if (ImGui::Checkbox("##vis", &vis_tmp)) {
            st.push_undo("表示切替");
            p.visible = vis_tmp;
            st.mark_layout_dirty();
        }
        ImGui::SameLine();
        bool sel = (st.selected_idx == i);
        std::string badge;
        if (p.mirror_x || p.mirror_y) {
            badge += " [反転";
            if (p.mirror_x) badge += "X";
            if (p.mirror_y) badge += "Y";
            badge += "]";
        }
        if (p.out_of_bounds) badge += " [範囲外]";
        if (p.overlapping) badge += " [干渉]";
        std::string ord_pfx = p.visible ? ("#" + std::to_string(++vis_order_num) + " ") : "[-] ";
        std::string lbl = ord_pfx + p.name + badge;
        if (p.out_of_bounds) ImGui::PushStyleColor(ImGuiCol_Text, ImVec4(0.98f, 0.35f, 0.35f, 1.0f));
        else if (p.overlapping) ImGui::PushStyleColor(ImGuiCol_Text, ImVec4(0.98f, 0.72f, 0.20f, 1.0f));
        if (ImGui::Selectable(lbl.c_str(), sel, ImGuiSelectableFlags_None, ImVec2(175.0f, 0.0f))) {
            st.selected_idx = i;
        }
        if (p.out_of_bounds || p.overlapping) ImGui::PopStyleColor();

        // Drag-and-drop reorder support
        if (ImGui::BeginDragDropSource(ImGuiDragDropFlags_SourceAllowNullID)) {
            ImGui::SetDragDropPayload("NESTER_PART_IDX", &i, sizeof(int));
            ImGui::Text("移動: %s", lbl.c_str());
            ImGui::EndDragDropSource();
        }
        if (ImGui::BeginDragDropTarget()) {
            if (const ImGuiPayload* payload = ImGui::AcceptDragDropPayload("NESTER_PART_IDX")) {
                int src = *static_cast<const int*>(payload->Data);
                if (src >= 0 && src < static_cast<int>(st.parts.size()) && src != i) {
                    move_from = src;
                    move_to = i;
                }
            }
            ImGui::EndDragDropTarget();
        }

        ImGui::SameLine();
        if (i == 0) ImGui::BeginDisabled();
        if (ImGui::SmallButton("▲")) { move_from = i; move_to = i - 1; }
        if (i == 0) ImGui::EndDisabled();
        ImGui::SameLine();
        if (i + 1 >= static_cast<int>(st.parts.size())) ImGui::BeginDisabled();
        if (ImGui::SmallButton("▼")) { move_from = i; move_to = i + 1; }
        if (i + 1 >= static_cast<int>(st.parts.size())) ImGui::EndDisabled();
        ImGui::SameLine();
        if (ImGui::SmallButton("複")) dup_idx = i;
        ImGui::SameLine();
        if (ImGui::SmallButton("×")) delete_idx = i;
        ImGui::PopID();
    }
    ImGui::EndChild();

    if (move_from >= 0 && move_to >= 0 && move_from != move_to &&
        move_from < static_cast<int>(st.parts.size()) &&
        move_to < static_cast<int>(st.parts.size())) {
        st.push_undo("加工順変更");
        int sel_id = (st.selected_idx >= 0 && st.selected_idx < static_cast<int>(st.parts.size()))
                         ? st.parts[static_cast<size_t>(st.selected_idx)].id
                         : -1;
        NestedGCodePart moved_part = std::move(st.parts[static_cast<size_t>(move_from)]);
        st.parts.erase(st.parts.begin() + move_from);
        st.parts.insert(st.parts.begin() + move_to, std::move(moved_part));
        if (sel_id >= 0) {
            for (int k = 0; k < static_cast<int>(st.parts.size()); ++k) {
                if (st.parts[static_cast<size_t>(k)].id == sel_id) {
                    st.selected_idx = k;
                    break;
                }
            }
        }
        st.sim_dirty = true;
    }

    if (dup_idx >= 0 && dup_idx < static_cast<int>(st.parts.size())) {
        st.push_undo("パーツ複製");
        NestedGCodePart copy = st.parts[static_cast<size_t>(dup_idx)];
        copy.id = st.next_part_id++;
        copy.name += "_copy";
        copy.color_index = static_cast<int>(st.parts.size());
        copy.tx += 20.0;
        copy.ty += 20.0;
        st.parts.push_back(std::move(copy));
        st.selected_idx = static_cast<int>(st.parts.size()) - 1;
        st.mark_layout_dirty();
    }
    if (delete_idx >= 0 && delete_idx < static_cast<int>(st.parts.size())) {
        st.push_undo("パーツ削除");
        st.parts.erase(st.parts.begin() + delete_idx);
        if (st.selected_idx >= static_cast<int>(st.parts.size())) {
            st.selected_idx = static_cast<int>(st.parts.size()) - 1;
        }
        st.mark_layout_dirty();
    }

    // 4B. Compact CAD hint in Foam mode (transition path editing is done via 2D view right-click menu)
    if (is_foam_mode && !st.parts.empty()) {
        int hit_cnt = 0;
        for (bool h : st.trans_collisions) if (h) ++hit_cnt;
        if (hit_cnt > 0) {
            ImGui::TextColored(ImVec4(1.0f, 0.35f, 0.35f, 1.0f),
                               "移動パス干渉: %d 区間 (2D右クリック→自動迂回/制御点追加)", hit_cnt);
        } else {
            ImGui::TextDisabled("移動パス・加工範囲: 2Dビュー上で右クリック編集");
        }
    }

    // 5. Selected Part Transform & Flip Controls
    ImGui::Separator();
    ImGui::TextColored(pal.accent, "選択パーツの移動・回転・反転 (R: 自由回転/数値)");
    if (st.selected_idx >= 0 && st.selected_idx < static_cast<int>(st.parts.size())) {
        auto& p = st.parts[static_cast<size_t>(st.selected_idx)];
        ImGui::Text("対象: %s (%.1f x %.1f mm)",
                    p.name.c_str(),
                    p.world_max.x - p.world_min.x,
                    p.world_max.y - p.world_min.y);
        bool moved = false;
        float tx = static_cast<float>(p.tx);
        float ty = static_cast<float>(p.ty);
        float rot = static_cast<float>(p.rot_deg);

        if (ImGui::DragFloat("X 移動 (mm)", &tx, 1.0f, -5000.0f, 5000.0f, "%.2f")) {
            p.tx = tx; moved = true;
        }
        if (ImGui::IsItemActivated()) st.pending_undo_snap = st.capture_snapshot("X 移動");
        if (ImGui::IsItemDeactivatedAfterEdit() && st.pending_undo_snap) {
            st.push_undo_snapshot(std::move(*st.pending_undo_snap));
            st.pending_undo_snap.reset();
        }
        if (ImGui::DragFloat("Y 移動 (mm)", &ty, 1.0f, -5000.0f, 5000.0f, "%.2f")) {
            p.ty = ty; moved = true;
        }
        if (ImGui::IsItemActivated()) st.pending_undo_snap = st.capture_snapshot("Y 移動");
        if (ImGui::IsItemDeactivatedAfterEdit() && st.pending_undo_snap) {
            st.push_undo_snapshot(std::move(*st.pending_undo_snap));
            st.pending_undo_snap.reset();
        }
        if (ImGui::DragFloat("回転 (°)", &rot, 0.5f, -360.0f, 360.0f, "%.1f")) {
            p.rot_deg = rot; moved = true;
        }
        if (ImGui::IsItemActivated()) st.pending_undo_snap = st.capture_snapshot("回転");
        if (ImGui::IsItemDeactivatedAfterEdit() && st.pending_undo_snap) {
            st.push_undo_snapshot(std::move(*st.pending_undo_snap));
            st.pending_undo_snap.reset();
        }

        if (ImGui::SmallButton("-90°")) { st.push_undo("回転 -90°"); p.rot_deg = std::fmod(p.rot_deg - 90.0, 360.0); moved = true; }
        ImGui::SameLine();
        if (ImGui::SmallButton("-15°")) { st.push_undo("回転 -15°"); p.rot_deg = std::fmod(p.rot_deg - 15.0, 360.0); moved = true; }
        ImGui::SameLine();
        if (ImGui::SmallButton("+15°")) { st.push_undo("回転 +15°"); p.rot_deg = std::fmod(p.rot_deg + 15.0, 360.0); moved = true; }
        ImGui::SameLine();
        if (ImGui::SmallButton("+90°")) { st.push_undo("回転 +90°"); p.rot_deg = std::fmod(p.rot_deg + 90.0, 360.0); moved = true; }
        ImGui::SameLine();
        if (ImGui::SmallButton("180°")) { st.push_undo("回転 180°"); p.rot_deg = std::fmod(p.rot_deg + 180.0, 360.0); moved = true; }
        ImGui::SameLine();
        if (ImGui::SmallButton("0°")) { st.push_undo("回転リセット"); p.rot_deg = 0.0; moved = true; }

        // Mirror / Flip Controls
        bool mx_tmp = p.mirror_x;
        if (ImGui::Checkbox("左右反転 (Flip X)", &mx_tmp)) { st.push_undo("左右反転"); p.mirror_x = mx_tmp; moved = true; }
        ImGui::SameLine();
        bool my_tmp = p.mirror_y;
        if (ImGui::Checkbox("上下反転 (Flip Y)", &my_tmp)) { st.push_undo("上下反転"); p.mirror_y = my_tmp; moved = true; }

        if (ImGui::SmallButton("左下原点へ配置")) {
            st.push_undo("左下原点へ配置");
            p.tx += (st.bed.part_gap_mm - p.world_min.x);
            p.ty += (st.bed.part_gap_mm - p.world_min.y);
            moved = true;
        }
        ImGui::SameLine();
        if (ImGui::SmallButton("材料中央へ配置")) {
            st.push_undo("材料中央へ配置");
            double cx = 0.5 * (p.world_min.x + p.world_max.x);
            double cy = 0.5 * (p.world_min.y + p.world_max.y);
            p.tx += (0.5 * st.bed.width_mm - cx);
            p.ty += (0.5 * st.bed.height_mm - cy);
            moved = true;
        }

        if (moved) {
            st.mark_layout_dirty();
        }
    } else {
        ImGui::TextDisabled("パーツを選択すると移動・回転・反転できます。\n選択中に R キーで 90° 回転します。");
    }

    ImGui::Separator();
    ImGui::Checkbox("早送り(G0)", &st.show_rapids);
    ImGui::SameLine();
    ImGui::Checkbox("境界枠", &st.show_bboxes);
    ImGui::SameLine();
    ImGui::Checkbox("加工順ルート", &st.show_cut_order);

    if (!st.status_msg.empty()) {
        ImGui::Spacing();
        ImGui::TextWrapped("%s", st.status_msg.c_str());
    }
    ImGui::EndChild();

    // ==================== Right Tabbed Viewport (2D Layout / 3D Simulation) ====================
    ImGui::SameLine();
    ImGui::BeginChild("##NesterRightPane", ImVec2(right_w, body_h), true, ImGuiWindowFlags_NoScrollbar);

    if (ImGui::BeginTabBar("##NesterViewTabs")) {
        ImGuiTabItemFlags f2d = (st.active_view_tab == 0) ? ImGuiTabItemFlags_SetSelected : 0;
        ImGuiTabItemFlags f3d = (st.active_view_tab == 1) ? ImGuiTabItemFlags_SetSelected : 0;

        bool tab2d_open = ImGui::BeginTabItem("2D 配置 (レイアウト・実軌道干渉判定)", nullptr, f2d);
        if (ImGui::IsItemClicked()) st.active_view_tab = 0;
        if (tab2d_open) {
            int n_oob = 0, n_ov = 0;
            for (const auto& p : st.parts) {
                if (p.visible && p.out_of_bounds) ++n_oob;
                if (p.visible && p.overlapping) ++n_ov;
            }
            if (ImGui::SmallButton("全体表示 (F)")) st.need_fit = true;
            ImGui::SameLine();
            ImGui::Text("材料: %.0f x %.0f mm  |", st.bed.width_mm, st.bed.height_mm);
            ImGui::SameLine();
            if (st.parts.empty()) {
                ImGui::TextDisabled("待機中");
            } else if (n_oob > 0 || n_ov > 0) {
                ImGui::TextColored(ImVec4(0.98f, 0.40f, 0.35f, 1.0f),
                                   "警告: 範囲外=%d / 実軌道干渉=%d", n_oob, n_ov);
            } else {
                ImGui::TextColored(ImVec4(0.20f, 0.85f, 0.45f, 1.0f),
                                   "OK (全 %zu パーツが範囲内・実軌道干渉なし)", st.parts.size());
            }
            if (st.rotating_modal) {
                ImGui::SameLine();
                ImGui::TextColored(ImVec4(0.98f, 0.78f, 0.20f, 1.0f),
                                   " | [回転中] カーソル移動 or 数値入力 | 左クリック/Enter: 確定 | 右クリック/Esc: 取消");
            } else {
                ImGui::SameLine();
                ImGui::TextDisabled(" | 左ドラッグ: 移動 / R: 回転 / 右ドラッグ: パン / 右クリック: CADメニュー");
            }

            // CAD Snap Toolbar (Grid Snap + Angle Snap, always visible above 2D canvas)
            ImGui::Checkbox("グリッドスナップ", &st.snap_grid);
            ImGui::SameLine();
            ImGui::SetNextItemWidth(52.0f);
            if (ImGui::InputDouble("mm##gstep", &st.snap_step_mm, 0.0, 0.0, "%.1f")) {
                st.snap_step_mm = std::clamp(st.snap_step_mm, 0.1, 500.0);
            }
            ImGui::SameLine();
            if (ImGui::SmallButton("1##gs"))  { st.snap_step_mm = 1.0;  st.snap_grid = true; }
            ImGui::SameLine();
            if (ImGui::SmallButton("5##gs"))  { st.snap_step_mm = 5.0;  st.snap_grid = true; }
            ImGui::SameLine();
            if (ImGui::SmallButton("10##gs")) { st.snap_step_mm = 10.0; st.snap_grid = true; }
            ImGui::SameLine();
            ImGui::TextDisabled("|");
            ImGui::SameLine();
            ImGui::Checkbox("角度スナップ", &st.snap_angle);
            ImGui::SameLine();
            ImGui::SetNextItemWidth(52.0f);
            if (ImGui::InputDouble("°##astep", &st.snap_angle_deg, 0.0, 0.0, "%.1f")) {
                st.snap_angle_deg = std::clamp(st.snap_angle_deg, 0.5, 90.0);
            }
            ImGui::SameLine();
            if (ImGui::SmallButton("5°##as"))  { st.snap_angle_deg = 5.0;  st.snap_angle = true; }
            ImGui::SameLine();
            if (ImGui::SmallButton("15°##as")) { st.snap_angle_deg = 15.0; st.snap_angle = true; }
            ImGui::SameLine();
            if (ImGui::SmallButton("45°##as")) { st.snap_angle_deg = 45.0; st.snap_angle = true; }
            ImGui::SameLine();
            if (ImGui::SmallButton("90°##as")) { st.snap_angle_deg = 90.0; st.snap_angle = true; }

            ImVec2 c_pos = ImGui::GetCursorScreenPos();
            ImVec2 c_sz = ImGui::GetContentRegionAvail();
            if (c_sz.x < 50.0f) c_sz.x = 50.0f;
            if (c_sz.y < 50.0f) c_sz.y = 50.0f;

            if (st.need_fit) {
                double bx0 = 0.0, by0 = 0.0, bx1 = st.bed.width_mm, by1 = st.bed.height_mm;
                bed_bounds(st.bed, bx0, by0, bx1, by1);
                st.cam_cx = 0.5 * (bx0 + bx1);
                st.cam_cy = 0.5 * (by0 + by1);
                double sx = (c_sz.x - 80.0) / std::max(bx1 - bx0, 1.0);
                double sy = (c_sz.y - 80.0) / std::max(by1 - by0, 1.0);
                st.cam_scale = std::clamp(std::min(sx, sy), 0.05, 20.0);
                st.need_fit = false;
            }

            ImGui::InvisibleButton("##NesterCanvasBtn", c_sz,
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
            auto s2w = [&](const ImVec2& sp) -> Vec2 {
                return {
                    st.cam_cx + (sp.x - c_pos.x - 0.5 * c_sz.x) / st.cam_scale,
                    st.cam_cy - (sp.y - c_pos.y - 0.5 * c_sz.y) / st.cam_scale
                };
            };

            // CAD-style arbitrary polygon bed drawing mode (cursor click + keyboard numeric X,Y or @dX,dY)
            auto snap_world = [&](Vec2 p) -> Vec2 {
                if (st.snap_grid && st.snap_step_mm > 0.05) {
                    double step = st.snap_step_mm;
                    p.x = std::round(p.x / step) * step;
                    p.y = std::round(p.y / step) * step;
                }
                return p;
            };
            auto snap_from_anchor = [&](Vec2 anchor, Vec2 p) -> Vec2 {
                bool ang_on = (st.snap_angle != io.KeyCtrl);
                if (ang_on && st.snap_angle_deg > 0.1) {
                    double dx = p.x - anchor.x;
                    double dy = p.y - anchor.y;
                    double L = std::hypot(dx, dy);
                    if (L > 1e-4) {
                        double ang_deg = std::atan2(dy, dx) * 180.0 / kPi;
                        double s_deg = std::round(ang_deg / st.snap_angle_deg) * st.snap_angle_deg;
                        double s_rad = s_deg * kPi / 180.0;
                        if (st.snap_grid && st.snap_step_mm > 0.05) {
                            L = std::round(L / st.snap_step_mm) * st.snap_step_mm;
                        }
                        return {anchor.x + L * std::cos(s_rad), anchor.y + L * std::sin(s_rad)};
                    }
                }
                return snap_world(p);
            };
            if (st.drawing_bed_poly) {
                if (!io.WantTextInput) {
                    for (int n = 0; n < io.InputQueueCharacters.Size; ++n) {
                        unsigned int ch = io.InputQueueCharacters[n];
                        if ((ch >= '0' && ch <= '9') || ch == '.' || ch == '-' || ch == ',' || ch == '@' || ch == ' ') {
                            st.poly_coord_buf.push_back(static_cast<char>(ch));
                        }
                    }
                    if (ImGui::IsKeyPressed(ImGuiKey_Backspace)) {
                        if (!st.poly_coord_buf.empty()) {
                            st.poly_coord_buf.pop_back();
                        } else if (!st.bed.polygon.empty()) {
                            st.bed.polygon.pop_back();
                            st.mark_layout_dirty();
                        }
                    }
                    if (ImGui::IsKeyPressed(ImGuiKey_Enter) || ImGui::IsKeyPressed(ImGuiKey_KeypadEnter)) {
                        if (!st.poly_coord_buf.empty()) {
                            std::string s = st.poly_coord_buf;
                            bool rel = (!s.empty() && s[0] == '@');
                            if (rel) s.erase(s.begin());
                            size_t sep = s.find(',');
                            if (sep == std::string::npos) sep = s.find(' ');
                            if (sep != std::string::npos) {
                                try {
                                    double vx = std::stod(s.substr(0, sep));
                                    double vy = std::stod(s.substr(sep + 1));
                                    if (rel && !st.bed.polygon.empty()) {
                                        vx += st.bed.polygon.back().x;
                                        vy += st.bed.polygon.back().y;
                                    }
                                    st.bed.polygon.push_back({vx, vy});
                                    st.poly_coord_buf.clear();
                                    st.mark_layout_dirty();
                                } catch (...) {}
                            }
                        } else if (st.bed.polygon.size() >= 3) {
                            st.drawing_bed_poly = false;
                            st.poly_coord_buf.clear();
                            st.mark_layout_dirty();
                        }
                    }
                    if (ImGui::IsKeyPressed(ImGuiKey_Escape)) {
                        st.drawing_bed_poly = false;
                        st.poly_coord_buf.clear();
                        st.mark_layout_dirty();
                    }
                }
                if (hovered && ImGui::IsMouseClicked(ImGuiMouseButton_Left)) {
                    Vec2 mw = st.bed.polygon.empty()
                                  ? snap_world(s2w(io.MousePos))
                                  : snap_from_anchor(st.bed.polygon.back(), s2w(io.MousePos));
                    // Click near first vertex (>=3 pts) closes polygon
                    if (st.bed.polygon.size() >= 3) {
                        ImVec2 f_scr = w2s(st.bed.polygon.front().x, st.bed.polygon.front().y);
                        if (std::hypot(io.MousePos.x - f_scr.x, io.MousePos.y - f_scr.y) <= 12.0f) {
                            st.drawing_bed_poly = false;
                            st.poly_coord_buf.clear();
                            st.mark_layout_dirty();
                        } else {
                            st.bed.polygon.push_back(mw);
                            st.mark_layout_dirty();
                        }
                    } else {
                        st.bed.polygon.push_back(mw);
                        st.mark_layout_dirty();
                    }
                } else if (hovered && ImGui::IsMouseClicked(ImGuiMouseButton_Right)) {
                    st.drawing_bed_poly = false;
                    st.poly_coord_buf.clear();
                    st.mark_layout_dirty();
                }
            }

            // Enter Blender-style modal rotation on 'R' key when a part is selected
            if (!io.WantTextInput && !st.rotating_modal && !st.drawing_bed_poly && ImGui::IsKeyPressed(ImGuiKey_R) &&
                st.selected_idx >= 0 && st.selected_idx < static_cast<int>(st.parts.size())) {
                const auto& p = st.parts[static_cast<size_t>(st.selected_idx)];
                Vec2 pivot = transform_part_point(p, p.local_center);
                Vec2 mw = s2w(io.MousePos);
                st.pending_undo_snap = st.capture_snapshot("パーツ回転");
                st.rotating_modal = true;
                st.dragging_part = false;
                st.rot_modal_orig_deg = p.rot_deg;
                st.rot_modal_pivot_wx = pivot.x;
                st.rot_modal_pivot_wy = pivot.y;
                st.rot_modal_start_ang = std::atan2(mw.y - pivot.y, mw.x - pivot.x);
                st.rot_modal_num_buf.clear();
            }

            // Active Blender-style modal rotation handling
            if (st.rotating_modal) {
                if (st.selected_idx < 0 || st.selected_idx >= static_cast<int>(st.parts.size())) {
                    st.rotating_modal = false;
                } else {
                    auto& p = st.parts[static_cast<size_t>(st.selected_idx)];
                    // Capture numeric keyboard characters (0-9, '.', '-')
                    for (int n = 0; n < io.InputQueueCharacters.Size; ++n) {
                        unsigned int ch = io.InputQueueCharacters[n];
                        if (ch >= '0' && ch <= '9') {
                            st.rot_modal_num_buf.push_back(static_cast<char>(ch));
                        } else if (ch == '.' && st.rot_modal_num_buf.find('.') == std::string::npos) {
                            st.rot_modal_num_buf.push_back('.');
                        } else if (ch == '-') {
                            if (!st.rot_modal_num_buf.empty() && st.rot_modal_num_buf[0] == '-') {
                                st.rot_modal_num_buf.erase(st.rot_modal_num_buf.begin());
                            } else {
                                st.rot_modal_num_buf.insert(st.rot_modal_num_buf.begin(), '-');
                            }
                        }
                    }
                    if (ImGui::IsKeyPressed(ImGuiKey_Backspace) && !st.rot_modal_num_buf.empty()) {
                        st.rot_modal_num_buf.pop_back();
                    }

                    double new_rot = st.rot_modal_orig_deg;
                    if (!st.rot_modal_num_buf.empty()) {
                        try {
                            if (st.rot_modal_num_buf != "-" && st.rot_modal_num_buf != "." && st.rot_modal_num_buf != "-.") {
                                new_rot = st.rot_modal_orig_deg + std::stod(st.rot_modal_num_buf);
                            }
                        } catch (...) {}
                    } else {
                        Vec2 mw = s2w(io.MousePos);
                        double cur_ang = std::atan2(mw.y - st.rot_modal_pivot_wy, mw.x - st.rot_modal_pivot_wx);
                        double delta_deg = (cur_ang - st.rot_modal_start_ang) * 180.0 / kPi;
                        new_rot = st.rot_modal_orig_deg + delta_deg;
                        bool ang_snap_active = (st.snap_angle != io.KeyCtrl);
                        if (ang_snap_active && st.snap_angle_deg > 0.1) {
                            new_rot = std::round(new_rot / st.snap_angle_deg) * st.snap_angle_deg;
                        }
                    }

                    if (std::abs(new_rot - p.rot_deg) > 1e-6) {
                        p.rot_deg = new_rot;
                        st.mark_layout_dirty();
                    }

                    // Confirm on Left-Click or Enter
                    if (ImGui::IsMouseClicked(ImGuiMouseButton_Left) ||
                        ImGui::IsKeyPressed(ImGuiKey_Enter) ||
                        ImGui::IsKeyPressed(ImGuiKey_KeypadEnter)) {
                        if (st.pending_undo_snap && std::abs(p.rot_deg - st.rot_modal_orig_deg) > 1e-6) {
                            st.push_undo_snapshot(std::move(*st.pending_undo_snap));
                        }
                        st.pending_undo_snap.reset();
                        st.rotating_modal = false;
                        st.rot_modal_num_buf.clear();
                        st.mark_layout_dirty();
                    } else if (ImGui::IsMouseClicked(ImGuiMouseButton_Right) ||
                               ImGui::IsKeyPressed(ImGuiKey_Escape)) {
                        // Cancel and restore original angle
                        p.rot_deg = st.rot_modal_orig_deg;
                        st.pending_undo_snap.reset();
                        st.rotating_modal = false;
                        st.rot_modal_num_buf.clear();
                        st.mark_layout_dirty();
                    }
                }
            }

            if (!st.rotating_modal && hovered && std::abs(io.MouseWheel) > 0.0f) {
                Vec2 before = s2w(io.MousePos);
                double factor = (io.MouseWheel > 0.0f) ? 1.15 : (1.0 / 1.15);
                st.cam_scale = std::clamp(st.cam_scale * factor, 0.05, 40.0);
                Vec2 after = s2w(io.MousePos);
                st.cam_cx += (before.x - after.x);
                st.cam_cy += (before.y - after.y);
            }

            if (!st.rotating_modal && hovered && (ImGui::IsMouseDragging(ImGuiMouseButton_Right) || ImGui::IsMouseDragging(ImGuiMouseButton_Middle))) {
                st.cam_cx -= io.MouseDelta.x / st.cam_scale;
                st.cam_cy += io.MouseDelta.y / st.cam_scale;
            }

            if (!st.rotating_modal && !st.drawing_bed_poly && hovered && ImGui::IsMouseClicked(ImGuiMouseButton_Left)) {
                Vec2 mw = s2w(io.MousePos);
                // 0. In Foam mode: check transition control point handles (or Shift+click to append CP)
                int hit_cp = -1;
                if (is_foam_mode && st.selected_trans_idx >= 0 &&
                    st.selected_trans_idx < static_cast<int>(st.bed.transitions.size())) {
                    auto& tr = st.bed.transitions[static_cast<size_t>(st.selected_trans_idx)];
                    for (int ci = 0; ci < static_cast<int>(tr.control_points.size()); ++ci) {
                        ImVec2 cs = w2s(tr.control_points[static_cast<size_t>(ci)].x,
                                        tr.control_points[static_cast<size_t>(ci)].y);
                        if (std::hypot(io.MousePos.x - cs.x, io.MousePos.y - cs.y) <= 10.0f) {
                            hit_cp = ci;
                            break;
                        }
                    }
                    if (hit_cp < 0 && io.KeyShift) {
                        st.push_undo("制御点追加");
                        if (tr.type == TransitionCurveType::Straight) tr.type = TransitionCurveType::Polyline;
                        tr.control_points.push_back(snap_world(mw));
                        st.mark_layout_dirty();
                        hit_cp = -2;  // Consumed click
                    }
                }
                if (hit_cp >= 0) {
                    st.pending_undo_snap = st.capture_snapshot("制御点移動");
                    st.dragging_trans_cp = hit_cp;
                    st.drag_trans_cp_orig = st.bed.transitions[static_cast<size_t>(st.selected_trans_idx)]
                                                .control_points[static_cast<size_t>(hit_cp)];
                } else if (hit_cp == -2) {
                    // Already inserted control point via Shift+Click
                } else {
                // First check if user clicked a polygon bed vertex handle (in polygon mode)
                int hit_vtx = -1;
                if (st.bed.use_polygon && !st.bed.polygon.empty()) {
                    for (int vi = 0; vi < static_cast<int>(st.bed.polygon.size()); ++vi) {
                        ImVec2 vs = w2s(st.bed.polygon[static_cast<size_t>(vi)].x,
                                        st.bed.polygon[static_cast<size_t>(vi)].y);
                        if (std::hypot(io.MousePos.x - vs.x, io.MousePos.y - vs.y) <= 9.0f) {
                            hit_vtx = vi;
                            break;
                        }
                    }
                }
                if (hit_vtx >= 0) {
                    st.pending_undo_snap = st.capture_snapshot("多角形頂点移動");
                    st.dragging_bed_vtx = hit_vtx;
                    st.drag_bed_vtx_orig = st.bed.polygon[static_cast<size_t>(hit_vtx)];
                } else {
                    int hit = -1;
                    if (st.selected_idx >= 0 && st.selected_idx < static_cast<int>(st.parts.size())) {
                        const auto& p = st.parts[static_cast<size_t>(st.selected_idx)];
                        if (p.visible && mw.x >= p.world_min.x && mw.x <= p.world_max.x &&
                            mw.y >= p.world_min.y && mw.y <= p.world_max.y) {
                            hit = st.selected_idx;
                        }
                    }
                    if (hit < 0) {
                        for (int i = static_cast<int>(st.parts.size()) - 1; i >= 0; --i) {
                            const auto& p = st.parts[static_cast<size_t>(i)];
                            if (p.visible && mw.x >= p.world_min.x && mw.x <= p.world_max.x &&
                                mw.y >= p.world_min.y && mw.y <= p.world_max.y) {
                                hit = i;
                                break;
                            }
                        }
                    }
                    st.selected_idx = hit;
                    if (hit >= 0) {
                        st.pending_undo_snap = st.capture_snapshot("パーツ移動");
                        st.dragging_part = true;
                        st.drag_start_tx = st.parts[static_cast<size_t>(hit)].tx;
                        st.drag_start_ty = st.parts[static_cast<size_t>(hit)].ty;
                        st.drag_start_wx = mw.x;
                        st.drag_start_wy = mw.y;
                    } else if (is_foam_mode && !st.parts.empty()) {
                        // Click near an inter-part transition curve (#1->#2, #2->#3, ...) to select it
                        std::vector<int> vis_i;
                        for (int i = 0; i < static_cast<int>(st.parts.size()); ++i)
                            if (st.parts[static_cast<size_t>(i)].visible) vis_i.push_back(i);
                        int best_leg = -1;
                        float best_px = 12.0f;
                        for (size_t leg = 1; leg < vis_i.size(); ++leg) {
                            Vec2 ps = part_endpoints_world(st.parts[static_cast<size_t>(vis_i[leg - 1])]).l_exit;
                            Vec2 pe = part_endpoints_world(st.parts[static_cast<size_t>(vis_i[leg])]).l_entry;
                            NesterTransitionPath tr = (leg < st.bed.transitions.size()) ? st.bed.transitions[leg] : NesterTransitionPath{};
                            Poly2D pts = sample_transition_path(ps, pe, tr);
                            for (size_t k = 0; k + 1 < pts.size(); ++k) {
                                ImVec2 sa = w2s(pts[k].x, pts[k].y), sb = w2s(pts[k + 1].x, pts[k + 1].y);
                                float vx = sb.x - sa.x, vy = sb.y - sa.y;
                                float l2 = vx * vx + vy * vy;
                                float t = (l2 > 1e-4f) ? std::clamp(((io.MousePos.x - sa.x) * vx + (io.MousePos.y - sa.y) * vy) / l2, 0.0f, 1.0f) : 0.0f;
                                float dpx = std::hypot(io.MousePos.x - (sa.x + vx * t), io.MousePos.y - (sa.y + vy * t));
                                if (dpx < best_px) { best_px = dpx; best_leg = static_cast<int>(leg); }
                            }
                        }
                        if (best_leg >= 0) st.selected_trans_idx = best_leg;
                    }
                }
                }
            }

            // CAD-style Right-Click Context Menu trigger (distinguishes clean click from right-drag pan)
            if (!st.rotating_modal && !st.drawing_bed_poly) {
                if (hovered && ImGui::IsMouseClicked(ImGuiMouseButton_Right)) {
                    st.rclick_pressed = true;
                    st.rclick_press_x = io.MousePos.x;
                    st.rclick_press_y = io.MousePos.y;
                }
                if (st.rclick_pressed && ImGui::IsMouseReleased(ImGuiMouseButton_Right)) {
                    st.rclick_pressed = false;
                    double drag_px = std::hypot(io.MousePos.x - st.rclick_press_x, io.MousePos.y - st.rclick_press_y);
                    if (hovered && drag_px < 5.0) {
                        Vec2 mw = snap_world(s2w(io.MousePos));
                        st.ctx_world = mw;
                        st.ctx_hit_part = -1;
                        st.ctx_hit_bed_vtx = -1;
                        st.ctx_hit_bed_edge = -1;
                        st.ctx_hit_trans_leg = -1;
                        st.ctx_hit_trans_cp = -1;

                        // 1. Hit-test selected transition control point
                        if (is_foam_mode && st.selected_trans_idx >= 0 &&
                            st.selected_trans_idx < static_cast<int>(st.bed.transitions.size())) {
                            const auto& tr = st.bed.transitions[static_cast<size_t>(st.selected_trans_idx)];
                            for (int ci = 0; ci < static_cast<int>(tr.control_points.size()); ++ci) {
                                ImVec2 cs = w2s(tr.control_points[static_cast<size_t>(ci)].x,
                                                tr.control_points[static_cast<size_t>(ci)].y);
                                if (std::hypot(io.MousePos.x - cs.x, io.MousePos.y - cs.y) <= 11.0f) {
                                    st.ctx_hit_trans_cp = ci;
                                    st.ctx_hit_trans_leg = st.selected_trans_idx;
                                    break;
                                }
                            }
                        }

                        // 2. Hit-test bed polygon vertex & nearest edge
                        if (st.bed.use_polygon && !st.bed.polygon.empty()) {
                            for (int vi = 0; vi < static_cast<int>(st.bed.polygon.size()); ++vi) {
                                ImVec2 vs = w2s(st.bed.polygon[static_cast<size_t>(vi)].x,
                                                st.bed.polygon[static_cast<size_t>(vi)].y);
                                if (std::hypot(io.MousePos.x - vs.x, io.MousePos.y - vs.y) <= 10.0f) {
                                    st.ctx_hit_bed_vtx = vi;
                                    break;
                                }
                            }
                            if (st.ctx_hit_bed_vtx < 0 && st.bed.polygon.size() >= 2) {
                                float best_e = 14.0f;
                                size_t pn = st.bed.polygon.size();
                                for (size_t ei = 0; ei < pn; ++ei) {
                                    ImVec2 sa = w2s(st.bed.polygon[ei].x, st.bed.polygon[ei].y);
                                    ImVec2 sb = w2s(st.bed.polygon[(ei + 1) % pn].x, st.bed.polygon[(ei + 1) % pn].y);
                                    float vx = sb.x - sa.x, vy = sb.y - sa.y;
                                    float l2 = vx * vx + vy * vy;
                                    float t = (l2 > 1e-4f) ? std::clamp(((io.MousePos.x - sa.x) * vx + (io.MousePos.y - sa.y) * vy) / l2, 0.0f, 1.0f) : 0.0f;
                                    float dpx = std::hypot(io.MousePos.x - (sa.x + vx * t), io.MousePos.y - (sa.y + vy * t));
                                    if (dpx < best_e) { best_e = dpx; st.ctx_hit_bed_edge = static_cast<int>(ei); }
                                }
                            }
                        }

                        // 3. Hit-test inter-part transition curves (#1->#2, #2->#3, ...) in Foam mode
                        if (is_foam_mode && st.ctx_hit_trans_leg < 0 && !st.parts.empty()) {
                            std::vector<int> vis_i;
                            for (int i = 0; i < static_cast<int>(st.parts.size()); ++i)
                                if (st.parts[static_cast<size_t>(i)].visible) vis_i.push_back(i);
                            float best_px = 14.0f;
                            for (size_t leg = 1; leg < vis_i.size(); ++leg) {
                                Vec2 ps = part_endpoints_world(st.parts[static_cast<size_t>(vis_i[leg - 1])]).l_exit;
                                Vec2 pe = part_endpoints_world(st.parts[static_cast<size_t>(vis_i[leg])]).l_entry;
                                NesterTransitionPath tr = (leg < st.bed.transitions.size()) ? st.bed.transitions[leg] : NesterTransitionPath{};
                                Poly2D pts = sample_transition_path(ps, pe, tr);
                                for (size_t k = 0; k + 1 < pts.size(); ++k) {
                                    ImVec2 sa = w2s(pts[k].x, pts[k].y), sb = w2s(pts[k + 1].x, pts[k + 1].y);
                                    float vx = sb.x - sa.x, vy = sb.y - sa.y;
                                    float l2 = vx * vx + vy * vy;
                                    float t = (l2 > 1e-4f) ? std::clamp(((io.MousePos.x - sa.x) * vx + (io.MousePos.y - sa.y) * vy) / l2, 0.0f, 1.0f) : 0.0f;
                                    float dpx = std::hypot(io.MousePos.x - (sa.x + vx * t), io.MousePos.y - (sa.y + vy * t));
                                    if (dpx < best_px) { best_px = dpx; st.ctx_hit_trans_leg = static_cast<int>(leg); }
                                }
                            }
                            if (st.ctx_hit_trans_leg >= 0) st.selected_trans_idx = st.ctx_hit_trans_leg;
                        }

                        // 4. Hit-test parts
                        Vec2 mw_raw = s2w(io.MousePos);
                        for (int i = static_cast<int>(st.parts.size()) - 1; i >= 0; --i) {
                            const auto& p = st.parts[static_cast<size_t>(i)];
                            if (p.visible && mw_raw.x >= p.world_min.x && mw_raw.x <= p.world_max.x &&
                                mw_raw.y >= p.world_min.y && mw_raw.y <= p.world_max.y) {
                                st.ctx_hit_part = i;
                                break;
                            }
                        }

                        ImGui::OpenPopup("##NesterCanvasCtx");
                    }
                }
            }

            if (st.dragging_trans_cp >= 0) {
                if (ImGui::IsMouseDown(ImGuiMouseButton_Left) &&
                    st.selected_trans_idx >= 0 &&
                    st.selected_trans_idx < static_cast<int>(st.bed.transitions.size()) &&
                    st.dragging_trans_cp < static_cast<int>(st.bed.transitions[static_cast<size_t>(st.selected_trans_idx)].control_points.size())) {
                    Vec2 raw_mw = s2w(io.MousePos);
                    auto& tr = st.bed.transitions[static_cast<size_t>(st.selected_trans_idx)];
                    Vec2 mw = snap_world(raw_mw);
                    if (st.snap_angle && st.dragging_trans_cp > 0) {
                        mw = snap_from_anchor(tr.control_points[static_cast<size_t>(st.dragging_trans_cp - 1)], raw_mw);
                    }
                    Vec2& cp = tr.control_points[static_cast<size_t>(st.dragging_trans_cp)];
                    if (std::abs(mw.x - cp.x) > 1e-6 || std::abs(mw.y - cp.y) > 1e-6) {
                        cp = mw;
                        st.mark_layout_dirty();
                    }
                } else {
                    if (st.pending_undo_snap &&
                        st.selected_trans_idx >= 0 &&
                        st.selected_trans_idx < static_cast<int>(st.bed.transitions.size()) &&
                        st.dragging_trans_cp < static_cast<int>(st.bed.transitions[static_cast<size_t>(st.selected_trans_idx)].control_points.size())) {
                        const Vec2& cp = st.bed.transitions[static_cast<size_t>(st.selected_trans_idx)]
                                             .control_points[static_cast<size_t>(st.dragging_trans_cp)];
                        if (std::abs(cp.x - st.drag_trans_cp_orig.x) > 1e-6 ||
                            std::abs(cp.y - st.drag_trans_cp_orig.y) > 1e-6) {
                            st.push_undo_snapshot(std::move(*st.pending_undo_snap));
                        }
                    }
                    st.pending_undo_snap.reset();
                    st.dragging_trans_cp = -1;
                }
            }

            if (st.dragging_bed_vtx >= 0) {
                if (ImGui::IsMouseDown(ImGuiMouseButton_Left) &&
                    st.dragging_bed_vtx < static_cast<int>(st.bed.polygon.size())) {
                    Vec2 mw = snap_world(s2w(io.MousePos));
                    Vec2& vp = st.bed.polygon[static_cast<size_t>(st.dragging_bed_vtx)];
                    if (std::abs(mw.x - vp.x) > 1e-6 || std::abs(mw.y - vp.y) > 1e-6) {
                        vp = mw;
                        st.mark_layout_dirty();
                    }
                } else {
                    if (st.pending_undo_snap &&
                        st.dragging_bed_vtx < static_cast<int>(st.bed.polygon.size())) {
                        const Vec2& vp = st.bed.polygon[static_cast<size_t>(st.dragging_bed_vtx)];
                        if (std::abs(vp.x - st.drag_bed_vtx_orig.x) > 1e-6 ||
                            std::abs(vp.y - st.drag_bed_vtx_orig.y) > 1e-6) {
                            st.push_undo_snapshot(std::move(*st.pending_undo_snap));
                        }
                    }
                    st.pending_undo_snap.reset();
                    st.dragging_bed_vtx = -1;
                }
            }

            if (st.dragging_part) {
                if (ImGui::IsMouseDown(ImGuiMouseButton_Left) &&
                    st.selected_idx >= 0 && st.selected_idx < static_cast<int>(st.parts.size())) {
                    Vec2 mw = s2w(io.MousePos);
                    double ntx = st.drag_start_tx + (mw.x - st.drag_start_wx);
                    double nty = st.drag_start_ty + (mw.y - st.drag_start_wy);
                    if (st.snap_grid && st.snap_step_mm > 0.1f) {
                        double step = st.snap_step_mm;
                        ntx = std::round(ntx / step) * step;
                        nty = std::round(nty / step) * step;
                    }
                    auto& p = st.parts[static_cast<size_t>(st.selected_idx)];
                    if (std::abs(ntx - p.tx) > 1e-6 || std::abs(nty - p.ty) > 1e-6) {
                        p.tx = ntx;
                        p.ty = nty;
                        st.mark_layout_dirty();
                    }
                } else {
                    if (st.pending_undo_snap &&
                        st.selected_idx >= 0 && st.selected_idx < static_cast<int>(st.parts.size())) {
                        const auto& p = st.parts[static_cast<size_t>(st.selected_idx)];
                        if (std::abs(p.tx - st.drag_start_tx) > 1e-6 ||
                            std::abs(p.ty - st.drag_start_ty) > 1e-6) {
                            st.push_undo_snapshot(std::move(*st.pending_undo_snap));
                        }
                    }
                    st.pending_undo_snap.reset();
                    st.dragging_part = false;
                }
            }

            ImDrawList* dl = ImGui::GetWindowDrawList();
            ImVec2 c_max(c_pos.x + c_sz.x, c_pos.y + c_sz.y);
            dl->PushClipRect(c_pos, c_max, true);

            ImU32 bg_u32 = is_light ? IM_COL32(241, 245, 249, 255) : IM_COL32(11, 15, 25, 255);
            ImU32 bed_fill = is_light ? IM_COL32(255, 255, 255, 255) : IM_COL32(20, 28, 43, 255);
            ImU32 bed_border = is_light ? IM_COL32(15, 118, 110, 255) : IM_COL32(45, 212, 191, 255);
            ImU32 grid_minor = is_light ? IM_COL32(226, 232, 240, 255) : IM_COL32(30, 41, 59, 180);
            ImU32 grid_major = is_light ? IM_COL32(203, 213, 225, 255) : IM_COL32(51, 65, 85, 220);
            ImU32 label_col = is_light ? IM_COL32(71, 85, 105, 255) : IM_COL32(148, 163, 184, 255);

            dl->AddRectFilled(c_pos, c_max, bg_u32);

            double bx0 = 0.0, by0 = 0.0, bx1 = st.bed.width_mm, by1 = st.bed.height_mm;
            bed_bounds(st.bed, bx0, by0, bx1, by1);
            double minor_step = (st.cam_scale > 1.2) ? 10.0 : ((st.cam_scale > 0.4) ? 50.0 : 100.0);
            double major_step = minor_step * 2.0;

            if (!st.bed.use_polygon) {
                ImVec2 b_tl = w2s(0.0, st.bed.height_mm);
                ImVec2 b_br = w2s(st.bed.width_mm, 0.0);
                dl->AddRectFilled(b_tl, b_br, bed_fill);
            } else if (st.bed.polygon.size() >= 3) {
                // Ear-clipping fill so concave arbitrary polygons (L-shape, scraps) render accurately
                std::vector<Vec2> rem = st.bed.polygon;
                if (poly_signed_area(rem) < 0.0) std::reverse(rem.begin(), rem.end());
                auto tri_area2 = [](const Vec2& a, const Vec2& b, const Vec2& c) {
                    return (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
                };
                auto pt_in_tri = [&](const Vec2& p, const Vec2& a, const Vec2& b, const Vec2& c) {
                    double d1 = tri_area2(a, b, p), d2 = tri_area2(b, c, p), d3 = tri_area2(c, a, p);
                    return (d1 >= -1e-9 && d2 >= -1e-9 && d3 >= -1e-9);
                };
                int guard = 0;
                while (rem.size() >= 3 && guard < 2000) {
                    ++guard;
                    bool clipped = false;
                    size_t rn = rem.size();
                    for (size_t i = 0; i < rn; ++i) {
                        const Vec2& a = rem[(i + rn - 1) % rn];
                        const Vec2& b = rem[i];
                        const Vec2& c = rem[(i + 1) % rn];
                        if (tri_area2(a, b, c) <= 1e-9) continue;
                        bool any_in = false;
                        for (size_t j = 0; j < rn; ++j) {
                            if (j == i || j == (i + rn - 1) % rn || j == (i + 1) % rn) continue;
                            if (pt_in_tri(rem[j], a, b, c)) { any_in = true; break; }
                        }
                        if (!any_in) {
                            dl->AddTriangleFilled(w2s(a.x, a.y), w2s(b.x, b.y), w2s(c.x, c.y), bed_fill);
                            rem.erase(rem.begin() + static_cast<ptrdiff_t>(i));
                            clipped = true;
                            break;
                        }
                    }
                    if (!clipped) break;
                }
            }

            // Grid over visible bed/workspace area
            double g_x0 = st.bed.use_polygon ? std::floor((bx0 - 200.0) / minor_step) * minor_step : 0.0;
            double g_x1 = st.bed.use_polygon ? (bx1 + 200.0) : st.bed.width_mm;
            double g_y0 = st.bed.use_polygon ? std::floor((by0 - 200.0) / minor_step) * minor_step : 0.0;
            double g_y1 = st.bed.use_polygon ? (by1 + 200.0) : st.bed.height_mm;
            for (double gx = g_x0; gx <= g_x1 + 1e-3; gx += minor_step) {
                bool is_maj = (std::abs(std::fmod(std::abs(gx), major_step)) < 1e-3);
                ImVec2 p0 = w2s(gx, g_y0);
                ImVec2 p1 = w2s(gx, g_y1);
                dl->AddLine(p0, p1, is_maj ? grid_major : grid_minor, is_maj ? 1.2f : 1.0f);
                if (is_maj) {
                    char buf[32];
                    std::snprintf(buf, sizeof(buf), "%.0f", gx);
                    dl->AddText(ImVec2(p0.x + 2.0f, p0.y + 4.0f), label_col, buf);
                }
            }
            for (double gy = g_y0; gy <= g_y1 + 1e-3; gy += minor_step) {
                bool is_maj = (std::abs(std::fmod(std::abs(gy), major_step)) < 1e-3);
                ImVec2 p0 = w2s(g_x0, gy);
                ImVec2 p1 = w2s(g_x1, gy);
                dl->AddLine(p0, p1, is_maj ? grid_major : grid_minor, is_maj ? 1.2f : 1.0f);
                if (is_maj && std::abs(gy) > 1e-3) {
                    char buf[32];
                    std::snprintf(buf, sizeof(buf), "%.0f", gy);
                    dl->AddText(ImVec2(p0.x - 32.0f, p0.y - 7.0f), label_col, buf);
                }
            }

            if (!st.bed.use_polygon) {
                ImVec2 b_tl = w2s(0.0, st.bed.height_mm);
                ImVec2 b_br = w2s(st.bed.width_mm, 0.0);
                dl->AddRect(b_tl, b_br, bed_border, 0.0f, 0, 2.2f);
            } else {
                // Draw polygon outline, edge length labels, vertex handles, and live CAD preview
                size_t pn = st.bed.polygon.size();
                if (pn >= 2) {
                    size_t edge_cnt = st.drawing_bed_poly ? (pn - 1) : pn;
                    for (size_t i = 0; i < edge_cnt; ++i) {
                        const Vec2& a = st.bed.polygon[i];
                        const Vec2& b = st.bed.polygon[(i + 1) % pn];
                        ImVec2 sa = w2s(a.x, a.y), sb = w2s(b.x, b.y);
                        dl->AddLine(sa, sb, bed_border, 2.4f);
                        double elen = std::hypot(b.x - a.x, b.y - a.y);
                        if (elen * st.cam_scale > 35.0) {
                            char lbuf[32];
                            std::snprintf(lbuf, sizeof(lbuf), "%.0f", elen);
                            dl->AddText(ImVec2(0.5f * (sa.x + sb.x) + 3.0f, 0.5f * (sa.y + sb.y) - 14.0f),
                                        bed_border, lbuf);
                        }
                    }
                }
                for (size_t i = 0; i < pn; ++i) {
                    ImVec2 vs = w2s(st.bed.polygon[i].x, st.bed.polygon[i].y);
                    bool is_first = (i == 0 && st.drawing_bed_poly && pn >= 3);
                    dl->AddCircleFilled(vs, is_first ? 6.5f : 5.0f,
                                        is_first ? IM_COL32(250, 204, 21, 255) : bed_border);
                    dl->AddCircle(vs, is_first ? 6.5f : 5.0f, IM_COL32(15, 23, 42, 255), 12, 1.4f);
                    char vbuf[32];
                    std::snprintf(vbuf, sizeof(vbuf), "P%zu", i + 1);
                    dl->AddText(ImVec2(vs.x + 7.0f, vs.y - 14.0f), label_col, vbuf);
                }
                if (st.drawing_bed_poly && hovered) {
                    Vec2 mw = st.bed.polygon.empty()
                                  ? snap_world(s2w(io.MousePos))
                                  : snap_from_anchor(st.bed.polygon.back(), s2w(io.MousePos));
                    ImVec2 ms = w2s(mw.x, mw.y);
                    // Crosshair
                    dl->AddLine(ImVec2(c_pos.x, ms.y), ImVec2(c_max.x, ms.y), IM_COL32(250, 204, 21, 90), 1.0f);
                    dl->AddLine(ImVec2(ms.x, c_pos.y), ImVec2(ms.x, c_max.y), IM_COL32(250, 204, 21, 90), 1.0f);
                    if (pn >= 1) {
                        ImVec2 prev_s = w2s(st.bed.polygon.back().x, st.bed.polygon.back().y);
                        dl->AddLine(prev_s, ms, IM_COL32(250, 204, 21, 220), 1.8f);
                        if (pn >= 2) {
                            ImVec2 first_s = w2s(st.bed.polygon.front().x, st.bed.polygon.front().y);
                            dl->AddLine(ms, first_s, IM_COL32(250, 204, 21, 110), 1.2f);
                        }
                    }
                    char cbuf[160];
                    if (!st.poly_coord_buf.empty()) {
                        std::snprintf(cbuf, sizeof(cbuf), "数値入力: %s  (Enterで確定)", st.poly_coord_buf.c_str());
                    } else if (pn >= 1) {
                        double dx = mw.x - st.bed.polygon.back().x;
                        double dy = mw.y - st.bed.polygon.back().y;
                        double dlen = std::hypot(dx, dy);
                        double dang = std::atan2(dy, dx) * 180.0 / kPi;
                        std::snprintf(cbuf, sizeof(cbuf), "(%.1f, %.1f)  L=%.1f mm  %.1f°", mw.x, mw.y, dlen, dang);
                    } else {
                        std::snprintf(cbuf, sizeof(cbuf), "(%.1f, %.1f) mm", mw.x, mw.y);
                    }
                    ImVec2 tsz = ImGui::CalcTextSize(cbuf);
                    ImVec2 tp(ms.x + 12.0f, ms.y - 24.0f);
                    dl->AddRectFilled(ImVec2(tp.x - 4, tp.y - 2), ImVec2(tp.x + tsz.x + 4, tp.y + tsz.y + 2),
                                      IM_COL32(15, 23, 42, 225), 3.0f);
                    dl->AddText(tp, IM_COL32(250, 204, 21, 255), cbuf);
                }
            }
            ImVec2 orig_s = w2s(0.0, 0.0);
            dl->AddLine(orig_s, w2s(40.0, 0.0), IM_COL32(239, 68, 68, 255), 2.5f);
            dl->AddLine(orig_s, w2s(0.0, 40.0), IM_COL32(34, 197, 94, 255), 2.5f);
            dl->AddCircleFilled(orig_s, 4.0f, bed_border);

            double ref_tool_d = (!st.parts.empty() && st.parts[0].meta.tool_dia_mm) ? *st.parts[0].meta.tool_dia_mm : 2.0;

            for (int i = 0; i < static_cast<int>(st.parts.size()); ++i) {
                const auto& p = st.parts[static_cast<size_t>(i)];
                if (!p.visible) continue;
                bool sel = (st.selected_idx == i);
                ImU32 col = part_color_u32(p.color_index, sel, p.out_of_bounds, p.overlapping, is_light);
                ImU32 rapid_col = is_light ? IM_COL32(148, 163, 184, 110) : IM_COL32(100, 116, 139, 90);

                if (st.show_bboxes || sel) {
                    ImVec2 r0 = w2s(p.world_min.x, p.world_max.y);
                    ImVec2 r1 = w2s(p.world_max.x, p.world_min.y);
                    if (sel) {
                        ImU32 fill_sel = (col & 0x00FFFFFFu) | (0x1Cu << 24);
                        dl->AddRectFilled(r0, r1, fill_sel);
                    }
                    dl->AddRect(r0, r1, sel ? col : ((col & 0x00FFFFFFu) | (0x55u << 24)),
                                0.0f, 0, sel ? 1.8f : 1.0f);
                }

                for (const auto& seg : p.segments) {
                    if (seg.is_rapid && !st.show_rapids) continue;
                    if (std::hypot(seg.p1.x - seg.p0.x, seg.p1.y - seg.p0.y) < 1e-6) continue;
                    Vec2 a = transform_part_point(p, seg.p0);
                    Vec2 b = transform_part_point(p, seg.p1);
                    dl->AddLine(w2s(a.x, a.y), w2s(b.x, b.y),
                                seg.is_rapid ? rapid_col : col,
                                seg.is_rapid ? 1.0f : (sel ? 2.2f : 1.5f));
                }
                if (is_foam_mode && st.show_right_tower && p.meta.is_4axis_foam) {
                    ImU32 rcol = is_light ? IM_COL32(217, 119, 6, 170) : IM_COL32(245, 158, 11, 165);
                    for (const auto& seg : p.segments_r) {
                        if (seg.is_rapid) continue;
                        if (std::hypot(seg.p1.x - seg.p0.x, seg.p1.y - seg.p0.y) < 1e-6) continue;
                        Vec2 a = transform_part_point(p, seg.p0);
                        Vec2 b = transform_part_point(p, seg.p1);
                        dl->AddLine(w2s(a.x, a.y), w2s(b.x, b.y), rcol, sel ? 1.5f : 1.1f);
                    }
                }

                ImVec2 lbl_pos = w2s(p.world_min.x, p.world_max.y);
                dl->AddText(ImVec2(lbl_pos.x + 3.0f, lbl_pos.y + 2.0f), col, p.name.c_str());
            }

            // Draw cutting order route (and editable Polyline / Bezier transition curves in Foam mode)
            if (st.show_cut_order || is_foam_mode) {
                ImU32 route_col = is_light ? IM_COL32(219, 39, 119, 210) : IM_COL32(244, 114, 182, 220);
                ImU32 sel_route_col = is_light ? IM_COL32(2, 132, 199, 255) : IM_COL32(56, 189, 248, 255);
                ImU32 hit_route_col = IM_COL32(239, 68, 68, 255);
                ImU32 badge_bg  = is_light ? IM_COL32(15, 23, 42, 220) : IM_COL32(244, 114, 182, 235);
                ImU32 badge_txt = is_light ? IM_COL32(255, 255, 255, 255) : IM_COL32(15, 23, 42, 255);

                auto draw_route_leg = [&](size_t leg_idx, const Vec2& ps, const Vec2& pe) {
                    NesterTransitionPath tr = (is_foam_mode && leg_idx < st.bed.transitions.size())
                                                  ? st.bed.transitions[leg_idx]
                                                  : NesterTransitionPath{};
                    Poly2D pts = is_foam_mode ? sample_transition_path(ps, pe, tr) : Poly2D{ps, pe};
                    bool is_sel = (is_foam_mode && st.selected_trans_idx == static_cast<int>(leg_idx));
                    bool is_hit = (is_foam_mode && leg_idx < st.trans_collisions.size() && st.trans_collisions[leg_idx]);
                    ImU32 col = is_hit ? hit_route_col : (is_sel ? sel_route_col : route_col);
                    float th = is_sel ? 2.6f : (is_hit ? 2.2f : 1.6f);

                    for (size_t k = 0; k + 1 < pts.size(); ++k) {
                        ImVec2 sa = w2s(pts[k].x, pts[k].y);
                        ImVec2 sb = w2s(pts[k + 1].x, pts[k + 1].y);
                        if (is_foam_mode && !tr.use_g0_rapid) {
                            dl->AddLine(sa, sb, col, th);
                        } else {
                            float dx = sb.x - sa.x, dy = sb.y - sa.y;
                            float seg_len = std::hypot(dx, dy);
                            if (seg_len > 2.0f) {
                                float dash = 7.0f, gap = 5.0f;
                                float ux = dx / seg_len, uy = dy / seg_len;
                                for (float t = 0.0f; t < seg_len; t += (dash + gap)) {
                                    float t1 = std::min(t + dash, seg_len);
                                    dl->AddLine(ImVec2(sa.x + ux * t, sa.y + uy * t),
                                                ImVec2(sa.x + ux * t1, sa.y + uy * t1), col, th);
                                }
                            }
                        }
                    }
                    // Arrowhead at destination
                    if (pts.size() >= 2) {
                        ImVec2 sa = w2s(pts[pts.size() - 2].x, pts[pts.size() - 2].y);
                        ImVec2 sb = w2s(pts.back().x, pts.back().y);
                        float dx = sb.x - sa.x, dy = sb.y - sa.y;
                        float L = std::hypot(dx, dy);
                        if (L > 4.0f) {
                            float ux = dx / L, uy = dy / L, ah = 8.0f;
                            ImVec2 left_p(sb.x - ux * ah - uy * ah * 0.45f, sb.y - uy * ah + ux * ah * 0.45f);
                            ImVec2 right_p(sb.x - ux * ah + uy * ah * 0.45f, sb.y - uy * ah - ux * ah * 0.45f);
                            dl->AddTriangleFilled(sb, left_p, right_p, col);
                        }
                    }

                    // Control polygon & draggable handles for selected transition leg
                    if (is_sel && !tr.control_points.empty()) {
                        ImU32 hull_col = IM_COL32(250, 204, 21, 140);
                        std::vector<Vec2> ctrl;
                        ctrl.push_back(ps);
                        for (const auto& cp : tr.control_points) ctrl.push_back(cp);
                        ctrl.push_back(pe);
                        for (size_t k = 0; k + 1 < ctrl.size(); ++k) {
                            dl->AddLine(w2s(ctrl[k].x, ctrl[k].y), w2s(ctrl[k + 1].x, ctrl[k + 1].y), hull_col, 1.1f);
                        }
                        for (size_t ci = 0; ci < tr.control_points.size(); ++ci) {
                            ImVec2 cs = w2s(tr.control_points[ci].x, tr.control_points[ci].y);
                            bool drag = (st.dragging_trans_cp == static_cast<int>(ci));
                            dl->AddCircleFilled(cs, drag ? 7.5f : 6.0f, IM_COL32(250, 204, 21, 255));
                            dl->AddCircle(cs, drag ? 7.5f : 6.0f, IM_COL32(15, 23, 42, 255), 14, 1.6f);
                            char cbuf[32];
                            std::snprintf(cbuf, sizeof(cbuf), "C%zu", ci + 1);
                            dl->AddText(ImVec2(cs.x + 8.0f, cs.y - 14.0f), IM_COL32(250, 204, 21, 255), cbuf);
                        }
                    }
                };

                Vec2 prev_w{0.0, 0.0};
                size_t leg_i = 0;
                int ord_no = 0;
                for (const auto& p : st.parts) {
                    if (!p.visible) continue;
                    ++ord_no;
                    auto [en, ex] = part_entry_exit_world(p);
                    // Only draw inter-part transitions (#1->#2, #2->#3, ...); omit Origin->#1 and #N->Origin
                    if (ord_no >= 2) {
                        draw_route_leg(leg_i, prev_w, en);
                    }
                    ++leg_i;
                    ImVec2 sb = w2s(en.x, en.y);
                    // Numbered badge at part entry point
                    char nbuf[16];
                    std::snprintf(nbuf, sizeof(nbuf), "#%d", ord_no);
                    ImVec2 tsz = ImGui::CalcTextSize(nbuf);
                    ImVec2 b0(sb.x - tsz.x * 0.5f - 4.0f, sb.y - tsz.y * 0.5f - 2.0f);
                    ImVec2 b1(sb.x + tsz.x * 0.5f + 4.0f, sb.y + tsz.y * 0.5f + 2.0f);
                    dl->AddRectFilled(b0, b1, badge_bg, 4.0f);
                    dl->AddText(ImVec2(b0.x + 4.0f, b0.y + 2.0f), badge_txt, nbuf);
                    prev_w = ex;
                }
            }

            // Draw transition collision markers in Foam mode
            if (is_foam_mode && !st.trans_collision_pts.empty()) {
                for (const auto& cp : st.trans_collision_pts) {
                    ImVec2 sp = w2s(cp.x, cp.y);
                    dl->AddCircleFilled(sp, 9.0f, IM_COL32(239, 68, 68, 90), 20);
                    dl->AddCircle(sp, 9.0f, IM_COL32(239, 68, 68, 255), 20, 2.0f);
                }
            }

            // Draw exact red collision markers where trajectories violate (tool_dia + margin)
            if (!st.collision_points.empty()) {
                float rad_px = std::max(8.0f, static_cast<float>(0.5 * (ref_tool_d + st.bed.collision_margin_mm) * st.cam_scale));
                for (const auto& cp : st.collision_points) {
                    ImVec2 sp = w2s(cp.x, cp.y);
                    dl->AddCircleFilled(sp, rad_px, IM_COL32(239, 68, 68, 70), 24);
                    dl->AddCircle(sp, rad_px, IM_COL32(239, 68, 68, 255), 24, 2.2f);
                    dl->AddLine(ImVec2(sp.x - 6.0f, sp.y - 6.0f), ImVec2(sp.x + 6.0f, sp.y + 6.0f), IM_COL32(255, 255, 255, 255), 2.0f);
                    dl->AddLine(ImVec2(sp.x + 6.0f, sp.y - 6.0f), ImVec2(sp.x - 6.0f, sp.y + 6.0f), IM_COL32(255, 255, 255, 255), 2.0f);
                }
            }

            // Blender-style rotation guide line & angle HUD when modal rotation is active
            if (st.rotating_modal && st.selected_idx >= 0 && st.selected_idx < static_cast<int>(st.parts.size())) {
                const auto& p = st.parts[static_cast<size_t>(st.selected_idx)];
                ImVec2 piv_s = w2s(st.rot_modal_pivot_wx, st.rot_modal_pivot_wy);
                ImU32 guide_col = IM_COL32(250, 204, 21, 230);
                dl->AddLine(piv_s, io.MousePos, guide_col, 1.6f);
                dl->AddCircleFilled(piv_s, 5.0f, guide_col);
                dl->AddCircle(piv_s, 14.0f, guide_col, 24, 1.4f);

                double delta_deg = p.rot_deg - st.rot_modal_orig_deg;
                char rbuf[128];
                if (!st.rot_modal_num_buf.empty()) {
                    std::snprintf(rbuf, sizeof(rbuf), "Rot: %+.1f° (入力: %s°)", delta_deg, st.rot_modal_num_buf.c_str());
                } else {
                    bool ang_snap_active = (st.snap_angle != io.KeyCtrl);
                    if (ang_snap_active) {
                        std::snprintf(rbuf, sizeof(rbuf), "Rot: %+.1f° (合計 %.1f°) [%.1f° Snap]",
                                      delta_deg, p.rot_deg, st.snap_angle_deg);
                    } else {
                        std::snprintf(rbuf, sizeof(rbuf), "Rot: %+.1f° (合計 %.1f°)", delta_deg, p.rot_deg);
                    }
                }
                ImVec2 tsz = ImGui::CalcTextSize(rbuf);
                ImVec2 b0(piv_s.x + 12.0f, piv_s.y - tsz.y - 14.0f);
                ImVec2 b1(b0.x + tsz.x + 12.0f, b0.y + tsz.y + 8.0f);
                dl->AddRectFilled(b0, b1, IM_COL32(15, 23, 42, 230), 4.0f);
                dl->AddRect(b0, b1, guide_col, 4.0f, 0, 1.4f);
                dl->AddText(ImVec2(b0.x + 6.0f, b0.y + 4.0f), guide_col, rbuf);
            }

            if (hovered) {
                Vec2 mw = s2w(io.MousePos);
                char cbuf[128];
                std::snprintf(cbuf, sizeof(cbuf), "X=%.1f mm, Y=%.1f mm  |  右クリック: CADメニュー (頂点・移動パス・パーツ)", mw.x, mw.y);
                dl->AddText(ImVec2(c_pos.x + 10.0f, c_max.y - 22.0f), label_col, cbuf);
            }

            dl->PopClipRect();

            // ==================== CAD-Style Right-Click Context Menu ====================
            if (ImGui::BeginPopup("##NesterCanvasCtx")) {
                ImGui::TextDisabled("座標: (%.1f, %.1f) mm", st.ctx_world.x, st.ctx_world.y);
                ImGui::Separator();

                // A. Clicked Transition Control Point
                if (is_foam_mode && st.ctx_hit_trans_cp >= 0 &&
                    st.ctx_hit_trans_leg >= 0 &&
                    st.ctx_hit_trans_leg < static_cast<int>(st.bed.transitions.size())) {
                    auto& tr = st.bed.transitions[static_cast<size_t>(st.ctx_hit_trans_leg)];
                    if (st.ctx_hit_trans_cp < static_cast<int>(tr.control_points.size())) {
                        auto& cp = tr.control_points[static_cast<size_t>(st.ctx_hit_trans_cp)];
                        ImGui::TextColored(ImVec4(0.98f, 0.80f, 0.15f, 1.0f),
                                           "移動パス制御点 C%d (区間 %d)", st.ctx_hit_trans_cp + 1, st.ctx_hit_trans_leg);
                        ImGui::SetNextItemWidth(90.0f);
                        if (ImGui::InputDouble("X##ctx_cp", &cp.x, 0.0, 0.0, "%.1f")) st.mark_layout_dirty();
                        ImGui::SameLine();
                        ImGui::SetNextItemWidth(90.0f);
                        if (ImGui::InputDouble("Y##ctx_cp", &cp.y, 0.0, 0.0, "%.1f")) st.mark_layout_dirty();
                        if (ImGui::MenuItem("この制御点を削除")) {
                            st.push_undo("制御点削除");
                            tr.control_points.erase(tr.control_points.begin() + st.ctx_hit_trans_cp);
                            st.mark_layout_dirty();
                        }
                        ImGui::Separator();
                    }
                }

                // B. Clicked Bed Polygon Vertex
                if (st.bed.use_polygon && st.ctx_hit_bed_vtx >= 0 &&
                    st.ctx_hit_bed_vtx < static_cast<int>(st.bed.polygon.size())) {
                    auto& vp = st.bed.polygon[static_cast<size_t>(st.ctx_hit_bed_vtx)];
                    ImGui::TextColored(ImVec4(0.18f, 0.83f, 0.75f, 1.0f),
                                       "加工範囲 頂点 P%d", st.ctx_hit_bed_vtx + 1);
                    ImGui::SetNextItemWidth(90.0f);
                    if (ImGui::InputDouble("X##ctx_bv", &vp.x, 0.0, 0.0, "%.1f")) st.mark_layout_dirty();
                    ImGui::SameLine();
                    ImGui::SetNextItemWidth(90.0f);
                    if (ImGui::InputDouble("Y##ctx_bv", &vp.y, 0.0, 0.0, "%.1f")) st.mark_layout_dirty();
                    if (ImGui::MenuItem("Pの後ろに頂点を挿入")) {
                        st.push_undo("多角形頂点挿入");
                        size_t pn = st.bed.polygon.size();
                        size_t nxt = (static_cast<size_t>(st.ctx_hit_bed_vtx) + 1) % pn;
                        Vec2 mid = (vp + st.bed.polygon[nxt]) * 0.5;
                        st.bed.polygon.insert(st.bed.polygon.begin() + st.ctx_hit_bed_vtx + 1, mid);
                        st.mark_layout_dirty();
                    }
                    if (ImGui::MenuItem("この頂点を削除", nullptr, false, st.bed.polygon.size() > 3)) {
                        st.push_undo("多角形頂点削除");
                        st.bed.polygon.erase(st.bed.polygon.begin() + st.ctx_hit_bed_vtx);
                        st.mark_layout_dirty();
                    }
                    ImGui::Separator();
                }

                // C. Foam Mode: Inter-Part Transition Path CAD Menu (#1->#2, #2->#3, ...)
                if (is_foam_mode && st.parts.size() >= 2) {
                    std::vector<int> vis_ids;
                    for (int i = 0; i < static_cast<int>(st.parts.size()); ++i)
                        if (st.parts[static_cast<size_t>(i)].visible) vis_ids.push_back(i);
                    ensure_nester_transitions(st.bed, vis_ids.size());

                    auto leg_info = [&](size_t leg) -> std::tuple<Vec2, Vec2, int, int, std::string> {
                        if (leg < 1 || leg >= vis_ids.size()) return {{0, 0}, {0, 0}, -1, -1, ""};
                        const auto& pa = st.parts[static_cast<size_t>(vis_ids[leg - 1])];
                        const auto& pb = st.parts[static_cast<size_t>(vis_ids[leg])];
                        return {part_endpoints_world(pa).l_exit, part_endpoints_world(pb).l_entry,
                                vis_ids[leg - 1], vis_ids[leg],
                                "#" + std::to_string(leg) + " → #" + std::to_string(leg + 1)};
                    };

                    int tgt_leg = (st.ctx_hit_trans_leg >= 1 && st.ctx_hit_trans_leg < static_cast<int>(vis_ids.size()))
                                      ? st.ctx_hit_trans_leg
                                      : ((st.selected_trans_idx >= 1 && st.selected_trans_idx < static_cast<int>(vis_ids.size()))
                                             ? st.selected_trans_idx
                                             : 1);
                    if (vis_ids.size() >= 2 && tgt_leg >= 1 && tgt_leg < static_cast<int>(vis_ids.size())) {
                        size_t leg = static_cast<size_t>(tgt_leg);
                        auto [ps, pe, sa, sb, lbl] = leg_info(leg);
                        auto& tr = st.bed.transitions[leg];

                        std::string m_title = "遷移軌道 [" + lbl + "]";
                        if (ImGui::BeginMenu(m_title.c_str())) {
                            if (ImGui::MenuItem("ここに制御点を追加")) {
                                st.push_undo("制御点追加");
                                st.selected_trans_idx = tgt_leg;
                                if (tr.type == TransitionCurveType::Straight) tr.type = TransitionCurveType::Polyline;
                                tr.control_points.push_back(st.ctx_world);
                                st.mark_layout_dirty();
                            }
                            ImGui::Separator();
                            bool is_str = (tr.type == TransitionCurveType::Straight);
                            bool is_pol = (tr.type == TransitionCurveType::Polyline);
                            bool is_bez = (tr.type == TransitionCurveType::Bezier);
                            if (ImGui::MenuItem("直線 (Straight)", nullptr, is_str)) {
                                st.push_undo("遷移軌道を直線へ");
                                st.selected_trans_idx = tgt_leg;
                                tr.type = TransitionCurveType::Straight;
                                st.mark_layout_dirty();
                            }
                            if (ImGui::MenuItem("ポリライン (Polyline)", nullptr, is_pol)) {
                                st.push_undo("遷移軌道をポリラインへ");
                                st.selected_trans_idx = tgt_leg;
                                tr.type = TransitionCurveType::Polyline;
                                if (tr.control_points.empty()) tr.control_points.push_back(st.ctx_world);
                                st.mark_layout_dirty();
                            }
                            if (ImGui::MenuItem("ベジエ曲線 (Bezier)", nullptr, is_bez)) {
                                st.push_undo("遷移軌道をベジエ曲線へ");
                                st.selected_trans_idx = tgt_leg;
                                tr.type = TransitionCurveType::Bezier;
                                if (tr.control_points.empty()) {
                                    Vec2 d = pe - ps;
                                    double L = std::hypot(d.x, d.y);
                                    Vec2 n = (L > 1e-4) ? Vec2{-d.y / L, d.x / L} : Vec2{0.0, 1.0};
                                    double h = std::clamp(L * 0.12, 10.0, 30.0);
                                    tr.control_points = {
                                        {ps.x + d.x * 0.33 + n.x * h, ps.y + d.y * 0.33 + n.y * h},
                                        {ps.x + d.x * 0.67 + n.x * h, ps.y + d.y * 0.67 + n.y * h}
                                    };
                                }
                                st.mark_layout_dirty();
                            }
                            ImGui::Separator();
                            if (ImGui::MenuItem("この区間を自動迂回 (ベジエ)")) {
                                st.push_undo("遷移軌道自動迂回");
                                st.selected_trans_idx = tgt_leg;
                                tr = auto_route_transition_path(ps, pe, st.parts, sa, sb, st.bed, TransitionCurveType::Bezier);
                                st.mark_layout_dirty();
                            }
                            if (ImGui::MenuItem("全区間を自動迂回 (ベジエ)")) {
                                st.push_undo("全区間自動迂回");
                                for (size_t k = 1; k < vis_ids.size(); ++k) {
                                    auto [kps, kpe, ksa, ksb, klbl] = leg_info(k);
                                    st.bed.transitions[k] = auto_route_transition_path(
                                        kps, kpe, st.parts, ksa, ksb, st.bed, TransitionCurveType::Bezier);
                                }
                                st.mark_layout_dirty();
                            }
                            if (ImGui::MenuItem("この区間の制御点をクリア")) {
                                st.push_undo("制御点クリア");
                                tr.control_points.clear();
                                tr.type = TransitionCurveType::Straight;
                                st.mark_layout_dirty();
                            }
                            ImGui::Separator();
                            if (ImGui::Checkbox("G0 早送り##ctx_g0", &tr.use_g0_rapid)) st.mark_layout_dirty();
                            ImGui::SetNextItemWidth(90.0f);
                            if (ImGui::InputDouble("個別F (0=既定)##ctx_f", &tr.feed_mm_min, 0.0, 0.0, "%.0f")) {
                                tr.feed_mm_min = std::max(0.0, tr.feed_mm_min);
                                st.mark_layout_dirty();
                            }
                            if (tr.type == TransitionCurveType::Bezier) {
                                ImGui::SetNextItemWidth(90.0f);
                                if (ImGui::InputInt("分割数##ctx_s", &tr.bezier_samples, 0, 0)) {
                                    tr.bezier_samples = std::clamp(tr.bezier_samples, 8, 128);
                                    st.mark_layout_dirty();
                                }
                            }
                            if (ImGui::BeginMenu("対象区間を切替")) {
                                for (size_t k = 1; k < vis_ids.size(); ++k) {
                                    auto [kps, kpe, ksa, ksb, klbl] = leg_info(k);
                                    bool hit = (k < st.trans_collisions.size() && st.trans_collisions[k]);
                                    std::string kl = klbl + (hit ? " [干渉!]" : "");
                                    if (ImGui::MenuItem(kl.c_str(), nullptr, st.selected_trans_idx == static_cast<int>(k))) {
                                        st.selected_trans_idx = static_cast<int>(k);
                                    }
                                }
                                ImGui::EndMenu();
                            }
                            ImGui::EndMenu();
                        }
                    }
                }

                // D. Bed Polygon (加工範囲) CAD Menu
                if (ImGui::BeginMenu("加工範囲 (多角形 CAD)")) {
                    if (ImGui::MenuItem("ここに頂点を追加")) {
                        st.push_undo("加工範囲頂点追加");
                        if (!st.bed.use_polygon) {
                            st.bed.use_polygon = true;
                            if (st.bed.polygon.size() < 3) {
                                st.bed.polygon = {
                                    {0.0, 0.0}, {st.bed.width_mm, 0.0},
                                    {st.bed.width_mm, st.bed.height_mm}, {0.0, st.bed.height_mm}
                                };
                            }
                        }
                        if (st.ctx_hit_bed_edge >= 0 && st.ctx_hit_bed_edge < static_cast<int>(st.bed.polygon.size())) {
                            st.bed.polygon.insert(st.bed.polygon.begin() + st.ctx_hit_bed_edge + 1, st.ctx_world);
                        } else {
                            st.bed.polygon.push_back(st.ctx_world);
                        }
                        st.mark_layout_dirty();
                    }
                    if (ImGui::MenuItem("新規多角形を描画開始 (左クリック/数値入力)")) {
                        st.push_undo("新規多角形描画");
                        st.bed.use_polygon = true;
                        st.bed.polygon.clear();
                        st.drawing_bed_poly = true;
                        st.poly_coord_buf.clear();
                        st.status_msg = "左クリックまたは数値入力 (X,Y / @dX,dY + Enter) で頂点追加、右クリック/Enterで確定";
                    }
                    ImGui::Separator();
                    if (ImGui::MenuItem("長方形に戻す", nullptr, !st.bed.use_polygon)) {
                        st.push_undo("加工範囲を長方形へ");
                        st.bed.use_polygon = false;
                        st.drawing_bed_poly = false;
                        st.mark_layout_dirty();
                    }
                    if (ImGui::MenuItem("長方形から多角形化")) {
                        st.push_undo("長方形から多角形化");
                        st.bed.use_polygon = true;
                        st.bed.polygon = {
                            {0.0, 0.0}, {st.bed.width_mm, 0.0},
                            {st.bed.width_mm, st.bed.height_mm}, {0.0, st.bed.height_mm}
                        };
                        st.mark_layout_dirty();
                    }
                    if (ImGui::MenuItem("L字サンプル")) {
                        st.push_undo("L字多角形サンプル");
                        st.bed.use_polygon = true;
                        double W = st.bed.width_mm, H = st.bed.height_mm;
                        st.bed.polygon = {
                            {0.0, 0.0}, {W, 0.0}, {W, H * 0.5},
                            {W * 0.5, H * 0.5}, {W * 0.5, H}, {0.0, H}
                        };
                        st.mark_layout_dirty();
                    }
                    ImGui::EndMenu();
                }

                // E. Part quick actions (when right-clicked on a part)
                if (st.ctx_hit_part >= 0 && st.ctx_hit_part < static_cast<int>(st.parts.size())) {
                    ImGui::Separator();
                    auto& p = st.parts[static_cast<size_t>(st.ctx_hit_part)];
                    std::string p_title = "パーツ [" + p.name + "]";
                    if (ImGui::BeginMenu(p_title.c_str())) {
                        st.selected_idx = st.ctx_hit_part;
                        if (ImGui::MenuItem("90° 回転")) {
                            st.push_undo("90°回転");
                            p.rot_deg = std::fmod(p.rot_deg + 90.0, 360.0);
                            st.mark_layout_dirty();
                        }
                        if (ImGui::MenuItem("左右反転 (Flip X)", nullptr, p.mirror_x)) {
                            st.push_undo("左右反転");
                            p.mirror_x = !p.mirror_x;
                            st.mark_layout_dirty();
                        }
                        if (ImGui::MenuItem("上下反転 (Flip Y)", nullptr, p.mirror_y)) {
                            st.push_undo("上下反転");
                            p.mirror_y = !p.mirror_y;
                            st.mark_layout_dirty();
                        }
                        if (ImGui::MenuItem("複製")) {
                            st.push_undo("パーツ複製");
                            NestedGCodePart copy = p;
                            copy.id = st.next_part_id++;
                            copy.name += "_copy";
                            copy.color_index = static_cast<int>(st.parts.size());
                            copy.tx += 20.0;
                            copy.ty += 20.0;
                            st.parts.push_back(std::move(copy));
                            st.selected_idx = static_cast<int>(st.parts.size()) - 1;
                            st.mark_layout_dirty();
                        }
                        if (ImGui::MenuItem("削除")) {
                            st.push_undo("パーツ削除");
                            st.parts.erase(st.parts.begin() + st.ctx_hit_part);
                            if (st.selected_idx >= static_cast<int>(st.parts.size()))
                                st.selected_idx = static_cast<int>(st.parts.size()) - 1;
                            st.mark_layout_dirty();
                        }
                        ImGui::EndMenu();
                    }
                }

                ImGui::EndPopup();
            }

            ImGui::EndTabItem();
        }

        bool tab3d_open = ImGui::BeginTabItem("3D シミュレーション (工具軌跡・加工アニメ)", nullptr, f3d);
        if (ImGui::IsItemClicked()) st.active_view_tab = 1;
        if (tab3d_open) {
            draw_3d_simulation_pane(st, is_light);
            ImGui::EndTabItem();
        }

        ImGui::EndTabBar();
    }

    ImGui::EndChild();
    ImGui::End();
    ImGui::PopStyleColor();
    return act;
}

}  // namespace winggen
