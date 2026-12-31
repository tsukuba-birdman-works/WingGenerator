#include "launcher_ui.h"
#include "file_dialog.h"
#include "ui_theme.h"
#include "winggen/cam_engine.h"
#include "winggen/export_3d.h"
#include "winggen/geom2d.h"

#include <imgui.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <filesystem>

#ifndef _WIN32
#include <unistd.h>
#endif

namespace fs = std::filesystem;

namespace winggen {

namespace {

enum class LauncherIcon {
    BatchWing = 0,
    FullWing = 1,
    FoamCam = 2,
    GCodeNester = 3,
    Viewer3D = 4,
};

// Placeholder vector icons (44x44 rounded tile; easy to swap with PNG textures later)
void draw_placeholder_icon(ImDrawList* dl, ImVec2 p0, float sz, LauncherIcon kind, const ImVec4& accent) {
    ImVec2 p1(p0.x + sz, p0.y + sz);
    ImU32 bg = ImGui::ColorConvertFloat4ToU32(ImVec4(accent.x * 0.24f + 0.14f,
                                                     accent.y * 0.24f + 0.14f,
                                                     accent.z * 0.24f + 0.15f, 1.0f));
    ImU32 bd = ImGui::ColorConvertFloat4ToU32(ImVec4(accent.x, accent.y, accent.z, 0.72f));
    ImU32 fg = ImGui::ColorConvertFloat4ToU32(ImVec4(0.95f, 0.97f, 1.00f, 0.96f));
    ImU32 ac = ImGui::ColorConvertFloat4ToU32(accent);

    dl->AddRectFilled(p0, p1, bg, 8.0f);
    dl->AddRect(p0, p1, bd, 8.0f, 0, 1.4f);

    float cx = p0.x + sz * 0.5f;
    float cy = p0.y + sz * 0.5f;
    float u = sz / 44.0f;

    switch (kind) {
        case LauncherIcon::BatchWing: {
            // Airfoil rib silhouette + spar circle
            ImVec2 pts[6] = {
                {p0.x + 6 * u,  cy + 1 * u},
                {p0.x + 14 * u, cy - 8 * u},
                {p0.x + 28 * u, cy - 6 * u},
                {p0.x + 38 * u, cy + 2 * u},
                {p0.x + 22 * u, cy + 6 * u},
                {p0.x + 11 * u, cy + 5 * u},
            };
            dl->AddConvexPolyFilled(pts, 6, ImGui::ColorConvertFloat4ToU32(ImVec4(accent.x, accent.y, accent.z, 0.28f)));
            dl->AddPolyline(pts, 6, fg, ImDrawFlags_Closed, 1.8f);
            dl->AddCircleFilled(ImVec2(p0.x + 18 * u, cy - 0.5f * u), 3.6f * u, ac);
            break;
        }
        case LauncherIcon::FullWing: {
            // Multi-panel dihedral wing (front view)
            ImVec2 pts[5] = {
                {p0.x + 5 * u,  cy - 7 * u},
                {p0.x + 15 * u, cy + 2 * u},
                {cx,            cy + 4 * u},
                {p0.x + 29 * u, cy + 2 * u},
                {p0.x + 39 * u, cy - 7 * u},
            };
            dl->AddPolyline(pts, 5, fg, 0, 2.4f);
            dl->AddCircleFilled(pts[1], 2.5f * u, ac);
            dl->AddCircleFilled(pts[3], 2.5f * u, ac);
            dl->AddLine(ImVec2(cx, cy - 9 * u), ImVec2(cx, cy + 10 * u), ac, 1.4f);
            break;
        }
        case LauncherIcon::FoamCam: {
            // Hot-wire diagonal cut + glowing wire line
            dl->AddRect(ImVec2(p0.x + 8 * u, p0.y + 10 * u), ImVec2(p0.x + 36 * u, p0.y + 34 * u), fg, 3.0f, 0, 1.6f);
            dl->AddLine(ImVec2(p0.x + 6 * u, p0.y + 30 * u), ImVec2(p0.x + 38 * u, p0.y + 14 * u), ac, 2.4f);
            dl->AddCircleFilled(ImVec2(p0.x + 6 * u, p0.y + 30 * u), 2.8f * u, fg);
            dl->AddCircleFilled(ImVec2(p0.x + 38 * u, p0.y + 14 * u), 2.8f * u, fg);
            break;
        }
        case LauncherIcon::GCodeNester: {
            // Material sheet + nested blocks
            dl->AddRect(ImVec2(p0.x + 7 * u, p0.y + 8 * u), ImVec2(p0.x + 37 * u, p0.y + 36 * u), fg, 2.0f, 0, 1.4f);
            dl->AddRectFilled(ImVec2(p0.x + 10 * u, p0.y + 11 * u), ImVec2(p0.x + 24 * u, p0.y + 21 * u), ac, 2.0f);
            dl->AddRectFilled(ImVec2(p0.x + 26 * u, p0.y + 11 * u), ImVec2(p0.x + 34 * u, p0.y + 26 * u), fg, 2.0f);
            dl->AddRectFilled(ImVec2(p0.x + 10 * u, p0.y + 23 * u), ImVec2(p0.x + 24 * u, p0.y + 33 * u), fg, 2.0f);
            break;
        }
        case LauncherIcon::Viewer3D: {
            // Isometric 3D cube wireframe
            float r = 12.0f * u;
            ImVec2 t(cx, cy - r);
            ImVec2 tr(cx + r * 0.88f, cy - r * 0.45f);
            ImVec2 br(cx + r * 0.88f, cy + r * 0.48f);
            ImVec2 b(cx, cy + r);
            ImVec2 bl(cx - r * 0.88f, cy + r * 0.48f);
            ImVec2 tl(cx - r * 0.88f, cy - r * 0.45f);
            ImVec2 c(cx, cy + r * 0.05f);
            ImVec2 poly[6] = {t, tr, br, b, bl, tl};
            dl->AddPolyline(poly, 6, fg, ImDrawFlags_Closed, 1.8f);
            dl->AddLine(tl, c, ac, 1.6f);
            dl->AddLine(tr, c, ac, 1.6f);
            dl->AddLine(b,  c, ac, 1.6f);
            break;
        }
    }
}

bool draw_kicad_tool_row(const char* id, LauncherIcon icon, const char* title,
                         const char* desc, const ImVec4& accent, float row_w) {
    ImGui::PushID(id);
    constexpr float kRowH = 62.0f;
    constexpr float kIconSz = 44.0f;
    ImVec2 p0 = ImGui::GetCursorScreenPos();
    ImVec2 sz(std::max(260.0f, row_w), kRowH);

    bool clicked = ImGui::InvisibleButton("##tool_row", sz);
    bool hovered = ImGui::IsItemHovered();
    bool active  = ImGui::IsItemActive();

    ImDrawList* dl = ImGui::GetWindowDrawList();
    const auto& pal = ui_palette();
    const auto& fonts = get_ui_fonts();
    bool is_light = (current_theme_mode() == ThemeMode::Light);

    if (hovered || active) {
        ImU32 hl = active
            ? (is_light ? IM_COL32(20, 90, 180, 34) : IM_COL32(255, 255, 255, 24))
            : (is_light ? IM_COL32(20, 90, 180, 18) : IM_COL32(255, 255, 255, 13));
        dl->AddRectFilled(p0, ImVec2(p0.x + sz.x, p0.y + sz.y), hl, 6.0f);
    }

    ImVec2 icon_p0(p0.x + 10.0f, p0.y + (kRowH - kIconSz) * 0.5f);
    draw_placeholder_icon(dl, icon_p0, kIconSz, icon, accent);

    float tx = icon_p0.x + kIconSz + 16.0f;
    ImFont* f_bold = fonts.bold ? fonts.bold : ImGui::GetFont();
    ImU32 title_col = ImGui::ColorConvertFloat4ToU32(pal.text_strong);
    ImU32 desc_col  = ImGui::ColorConvertFloat4ToU32(is_light ? pal.muted : ImVec4(0.74f, 0.78f, 0.84f, 0.92f));
    dl->AddText(f_bold, ImGui::GetFontSize() * 1.12f, ImVec2(tx, p0.y + 11.0f), title_col, title);
    dl->AddText(ImGui::GetFont(), ImGui::GetFontSize() * 0.94f, ImVec2(tx, p0.y + 34.0f), desc_col, desc);

    ImGui::PopID();
    return clicked;
}

}  // namespace

LauncherAction draw_launcher_screen(int win_w, int win_h, float menu_h,
                                    const std::vector<std::string>& presets,
                                    const std::string& status_msg) {
    LauncherAction act;
    static int selected_preset_idx = 0;
    if (presets.empty()) {
        selected_preset_idx = -1;
    } else if (selected_preset_idx < 0 || selected_preset_idx >= static_cast<int>(presets.size())) {
        selected_preset_idx = 0;
    }

    const auto& pal = ui_palette();
    bool is_light = (current_theme_mode() == ThemeMode::Light);

    ImGui::SetNextWindowPos(ImVec2(0.0f, menu_h));
    ImGui::SetNextWindowSize(ImVec2(static_cast<float>(win_w), static_cast<float>(win_h) - menu_h));
    ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(0.0f, 0.0f));
    ImGui::PushStyleColor(ImGuiCol_WindowBg, pal.bg);
    ImGui::Begin("##LauncherRoot", nullptr,
                 ImGuiWindowFlags_NoTitleBar | ImGuiWindowFlags_NoResize |
                     ImGuiWindowFlags_NoMove | ImGuiWindowFlags_NoCollapse |
                     ImGuiWindowFlags_NoScrollbar | ImGuiWindowFlags_NoScrollWithMouse);

    constexpr float kStatusH = 24.0f;
    constexpr float kRailW   = 40.0f;
    float body_h = std::max(120.0f, static_cast<float>(win_h) - menu_h - kStatusH);
    float proj_w = std::clamp(static_cast<float>(win_w) * 0.23f, 220.0f, 300.0f);
    float tools_w = std::max(300.0f, static_cast<float>(win_w) - kRailW - proj_w);

    ImVec4 rail_bg = is_light ? ImVec4(0.92f, 0.93f, 0.95f, 1.0f) : ImVec4(0.14f, 0.15f, 0.17f, 1.0f);
    ImVec4 proj_bg = is_light ? ImVec4(0.96f, 0.97f, 0.98f, 1.0f) : ImVec4(0.11f, 0.12f, 0.14f, 1.0f);
    ImVec4 sep_col = is_light ? ImVec4(0.80f, 0.82f, 0.86f, 1.0f) : ImVec4(0.24f, 0.26f, 0.30f, 1.0f);

    // ------------------------------------------------------------
    // 1. Far-left vertical quick-action rail (KiCad-style)
    // ------------------------------------------------------------
    ImGui::PushStyleColor(ImGuiCol_ChildBg, rail_bg);
    ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(5.0f, 8.0f));
    ImGui::BeginChild("##LauncherRail", ImVec2(kRailW, body_h), false, ImGuiWindowFlags_NoScrollbar);
    {
        if (ImGui::Button("開", ImVec2(30.0f, 30.0f))) {
            if (auto p = open_file_dialog("プロジェクト JSON を開く", "JSON Files", "*.json")) {
                act.switch_mode = true;
                act.next_mode = AppMode::Batch;
                act.open_json_path = *p;
            }
        }
        if (ImGui::IsItemHovered()) ImGui::SetTooltip("ファイルからプロジェクト JSON を開く");

        ImGui::Spacing();
        if (ImGui::Button("3D", ImVec2(30.0f, 30.0f))) {
            if (auto p = open_file_dialog("3D モデル (.glb / .gltf) を開く", "glTF 3D Models", "*.glb *.gltf")) {
                act.launch_glb_viewer_path = *p;
            }
        }
        if (ImGui::IsItemHovered()) ImGui::SetTooltip("外部 3D モデル (.glb / .gltf) を開く");
    }
    ImGui::EndChild();
    ImGui::PopStyleVar();
    ImGui::PopStyleColor();

    // Vertical divider
    ImDrawList* rdl = ImGui::GetWindowDrawList();
    float div1_x = kRailW;
    rdl->AddLine(ImVec2(div1_x, menu_h), ImVec2(div1_x, menu_h + body_h),
                 ImGui::ColorConvertFloat4ToU32(sep_col), 1.0f);

    // ------------------------------------------------------------
    // 2. Left "プロジェクト ファイル" list panel
    // ------------------------------------------------------------
    ImGui::SameLine(0.0f, 0.0f);
    ImGui::PushStyleColor(ImGuiCol_ChildBg, proj_bg);
    ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(10.0f, 8.0f));
    ImGui::BeginChild("##ProjectFilesPane", ImVec2(proj_w, body_h), false);
    {
        ImGui::TextDisabled("プロジェクト ファイル");
        ImGui::Separator();
        if (presets.empty()) {
            ImGui::TextDisabled("preset/ に JSON がありません");
        } else {
            for (size_t i = 0; i < presets.size(); ++i) {
                std::string label = fs::path(presets[i]).filename().string();
                bool sel = (static_cast<int>(i) == selected_preset_idx);
                if (ImGui::Selectable(("  " + label + "##pr_" + std::to_string(i)).c_str(), sel,
                                      ImGuiSelectableFlags_AllowDoubleClick, ImVec2(0.0f, 24.0f))) {
                    selected_preset_idx = static_cast<int>(i);
                    if (ImGui::IsMouseDoubleClicked(ImGuiMouseButton_Left)) {
                        act.switch_mode = true;
                        act.next_mode = AppMode::Batch;
                        act.open_json_path = presets[i];
                    }
                }
            }
        }
    }
    ImGui::EndChild();
    ImGui::PopStyleVar();
    ImGui::PopStyleColor();

    float div2_x = kRailW + proj_w;
    rdl->AddLine(ImVec2(div2_x, menu_h), ImVec2(div2_x, menu_h + body_h),
                 ImGui::ColorConvertFloat4ToU32(sep_col), 1.0f);

    // ------------------------------------------------------------
    // 3. Right Main Tool List (KiCad-style clean vertical rows)
    // ------------------------------------------------------------
    ImGui::SameLine(0.0f, 0.0f);
    ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(24.0f, 16.0f));
    ImGui::BeginChild("##ToolsPane", ImVec2(tools_w, body_h), false);
    {
        float row_w = std::min(760.0f, std::max(280.0f, ImGui::GetContentRegionAvail().x - 12.0f));

        ImVec4 ac_blue   = is_light ? ImVec4(0.05f, 0.45f, 0.72f, 1.0f) : ImVec4(0.28f, 0.72f, 0.96f, 1.0f);
        ImVec4 ac_amber  = is_light ? ImVec4(0.78f, 0.45f, 0.05f, 1.0f) : ImVec4(0.95f, 0.66f, 0.16f, 1.0f);
        ImVec4 ac_green  = is_light ? ImVec4(0.10f, 0.54f, 0.28f, 1.0f) : ImVec4(0.22f, 0.78f, 0.46f, 1.0f);
        ImVec4 ac_rose   = is_light ? ImVec4(0.78f, 0.20f, 0.36f, 1.0f) : ImVec4(0.95f, 0.44f, 0.52f, 1.0f);
        ImVec4 ac_purple = is_light ? ImVec4(0.46f, 0.28f, 0.78f, 1.0f) : ImVec4(0.68f, 0.56f, 0.98f, 1.0f);

        if (draw_kicad_tool_row("batch", LauncherIcon::BatchWing,
                                "翼設計エディター (Batch Wing Mode)",
                                "プロジェクトのリブ・ジグ・3D・DXF・CNC Gコードを統合設計します",
                                ac_blue, row_w)) {
            act.switch_mode = true;
            act.next_mode = AppMode::Batch;
            if (selected_preset_idx >= 0 && selected_preset_idx < static_cast<int>(presets.size())) {
                act.open_json_path = presets[static_cast<size_t>(selected_preset_idx)];
            }
        }
        ImGui::Dummy(ImVec2(0.0f, 4.0f));

        if (draw_kicad_tool_row("fullwing", LauncherIcon::FullWing,
                                "全翼アセンブリ (Full Wing Assembly)",
                                "複数の翼パネルを結合し、上反角・接合ボルト・全翼3Dモデルを設計します",
                                ac_amber, row_w)) {
            act.switch_mode = true;
            act.next_mode = AppMode::FullWing;
        }
        ImGui::Dummy(ImVec2(0.0f, 4.0f));

        if (draw_kicad_tool_row("foam", LauncherIcon::FoamCam,
                                "4軸フォーム CAM (Foam Cutter CAM)",
                                "プランク・後縁材の4軸熱線フォームカッター用 Gコードを生成します",
                                ac_green, row_w)) {
            act.switch_mode = true;
            act.next_mode = AppMode::FoamCam;
        }
        ImGui::Dummy(ImVec2(0.0f, 4.0f));

        if (draw_kicad_tool_row("nester", LauncherIcon::GCodeNester,
                                "G-code Nester (フライス・フォーム配置)",
                                "複数のGコードを材料範囲内に配置・回転・干渉チェックして結合します",
                                ac_rose, row_w)) {
            act.switch_mode = true;
            act.next_mode = AppMode::GCodeNester;
        }
        ImGui::Dummy(ImVec2(0.0f, 4.0f));

        if (draw_kicad_tool_row("viewer", LauncherIcon::Viewer3D,
                                "3D モデルビューア (GLB / GLTF Viewer)",
                                "出力済みの .glb / .gltf 3Dモデルを OpenGL ビューアで確認します",
                                ac_purple, row_w)) {
            if (auto p = open_file_dialog("3D モデル (.glb / .gltf) を開く", "glTF 3D Models", "*.glb *.gltf")) {
                act.launch_glb_viewer_path = *p;
            }
        }

        // ------------------------------------------------------------
        // External Solvers Status & Manual Path Configuration (ccx / xfoil)
        // ------------------------------------------------------------
        ImGui::Dummy(ImVec2(0.0f, 14.0f));
        ImGui::Separator();
        ImGui::Dummy(ImVec2(0.0f, 6.0f));
        {
            static bool solver_cache_init = false;
            static std::string cached_ccx, cached_xfoil;
            static char ccx_buf[512] = {};
            static char xfoil_buf[512] = {};
            static bool show_manual_cfg = false;

            auto refresh_solvers = [&]() {
                cached_ccx = resolve_ccx_executable();
                cached_xfoil = resolve_xfoil_executable();
                std::snprintf(ccx_buf, sizeof(ccx_buf), "%s", global_solver_paths().ccx_path.c_str());
                std::snprintf(xfoil_buf, sizeof(xfoil_buf), "%s", global_solver_paths().xfoil_path.c_str());
            };
            if (!solver_cache_init) {
                refresh_solvers();
                show_manual_cfg = cached_ccx.empty() || cached_xfoil.empty();
                solver_cache_init = true;
            }

            ImVec4 col_ok   = is_light ? ImVec4(0.08f, 0.52f, 0.24f, 1.0f) : ImVec4(0.28f, 0.86f, 0.48f, 1.0f);
            ImVec4 col_miss = is_light ? ImVec4(0.80f, 0.36f, 0.04f, 1.0f) : ImVec4(0.98f, 0.68f, 0.22f, 1.0f);

            ImGui::AlignTextToFramePadding();
            ImGui::TextDisabled("外部ソルバー:");
            ImGui::SameLine();
            ImGui::TextColored(cached_ccx.empty() ? col_miss : col_ok,
                               "CalculiX (ccx): %s", cached_ccx.empty() ? "未検出" : "OK");
            ImGui::SameLine(0.0f, 14.0f);
            ImGui::TextColored(cached_xfoil.empty() ? col_miss : col_ok,
                               "XFOIL: %s", cached_xfoil.empty() ? "未検出" : "OK");
            ImGui::SameLine(0.0f, 16.0f);
            if (ImGui::SmallButton(show_manual_cfg ? "パス設定を隠す" : "パス手動設定")) {
                show_manual_cfg = !show_manual_cfg;
            }
            ImGui::SameLine();
            if (ImGui::SmallButton("再検出")) {
                refresh_solvers();
            }

            if (show_manual_cfg) {
                ImGui::Dummy(ImVec2(0.0f, 4.0f));
                float field_w = std::max(180.0f, std::min(460.0f, row_w - 230.0f));
                auto draw_solver_row = [&](const char* label, const char* id, char* buf, size_t bufsz,
                                           std::string& dst_path, const std::string& resolved) {
                    ImGui::PushID(id);
                    ImGui::AlignTextToFramePadding();
                    ImGui::Text("%-14s", label);
                    ImGui::SameLine(118.0f);
                    ImGui::SetNextItemWidth(field_w);
                    if (ImGui::InputTextWithHint("##path", "空欄 = 自動検出 (tools/・PATH)", buf, bufsz)) {
                        dst_path = buf;
                    }
                    ImGui::SameLine();
                    if (ImGui::Button("参照...")) {
                        if (auto p = open_file_dialog(std::string(label) + " 実行ファイルを選択", "Executable", "*")) {
                            dst_path = *p;
                            std::snprintf(buf, bufsz, "%s", dst_path.c_str());
                            save_solver_paths_json();
                            refresh_solvers();
                            act.status_msg = std::string(label) + " パスを保存しました: " + *p;
                        }
                    }
                    ImGui::SameLine();
                    if (ImGui::Button("保存")) {
                        dst_path = buf;
                        save_solver_paths_json();
                        refresh_solvers();
                        act.status_msg = std::string(label) + " パスを保存しました";
                    }
                    if (!resolved.empty()) {
                        ImGui::TextDisabled("  検出パス: %s", resolved.c_str());
                    }
                    ImGui::PopID();
                };

                draw_solver_row("CalculiX (ccx)", "ccx_row", ccx_buf, sizeof(ccx_buf),
                                global_solver_paths().ccx_path, cached_ccx);
                draw_solver_row("XFOIL", "xfoil_row", xfoil_buf, sizeof(xfoil_buf),
                                global_solver_paths().xfoil_path, cached_xfoil);
            }
        }
    }
    ImGui::EndChild();
    ImGui::PopStyleVar();

    // ------------------------------------------------------------
    // 4. Bottom Status Bar
    // ------------------------------------------------------------
    rdl->AddLine(ImVec2(0.0f, menu_h + body_h), ImVec2(static_cast<float>(win_w), menu_h + body_h),
                 ImGui::ColorConvertFloat4ToU32(sep_col), 1.0f);
    ImGui::PushStyleColor(ImGuiCol_ChildBg, rail_bg);
    ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(10.0f, 3.0f));
    ImGui::BeginChild("##LauncherStatus", ImVec2(static_cast<float>(win_w), kStatusH), false,
                      ImGuiWindowFlags_NoScrollbar);
    {
        if (!status_msg.empty()) {
            ImGui::TextColored(ImVec4(0.95f, 0.82f, 0.42f, 1.0f), "%s", status_msg.c_str());
        } else if (selected_preset_idx >= 0 && selected_preset_idx < static_cast<int>(presets.size())) {
            ImGui::TextDisabled("選択中: %s  (ダブルクリックで開く)",
                                presets[static_cast<size_t>(selected_preset_idx)].c_str());
        } else {
            ImGui::TextDisabled("WingGenerator C++20");
        }
        const char* ver = "WingGenerator 2.0.0";
        float vw = ImGui::CalcTextSize(ver).x;
        ImGui::SameLine(std::max(10.0f, static_cast<float>(win_w) - vw - 14.0f));
        ImGui::TextDisabled("%s", ver);
    }
    ImGui::EndChild();
    ImGui::PopStyleVar();
    ImGui::PopStyleColor();

    ImGui::End();
    ImGui::PopStyleColor();
    ImGui::PopStyleVar();
    return act;
}

LauncherAction draw_full_wing_mode(int win_w, int win_h, float menu_h,
                                   const std::vector<std::string>& presets,
                                   FullWingState& state,
                                   GLViewport3D& vp3d) {
    LauncherAction act;

    if (!state.initialized) {
        state.initialized = true;
        if (!presets.empty()) {
            state.panels.push_back(WingPanelSpec{presets.front(), 0.0});
        }
    }

    constexpr float kSidebarW = 420.0f;
    ImGui::SetNextWindowPos(ImVec2(0.0f, menu_h));
    ImGui::SetNextWindowSize(ImVec2(kSidebarW, static_cast<float>(win_h) - menu_h));
    ImGui::Begin("全翼 3D アセンブリ設定", nullptr,
                 ImGuiWindowFlags_NoResize | ImGuiWindowFlags_NoMove | ImGuiWindowFlags_NoCollapse);

    if (ImGui::Button("<< ランチャーへ戻る")) {
        act.switch_mode = true;
        act.next_mode = AppMode::Launcher;
    }
    ImGui::Separator();

    ImGui::TextColored(ImVec4(0.96f, 0.72f, 0.28f, 1.0f), "翼パネル構成 (翼根 -> 翼端)");
    ImGui::Checkbox("左右対称ミラーリング (Mirror Left)", &state.mirror_left);

    int remove_idx = -1;
    for (size_t i = 0; i < state.panels.size(); ++i) {
        ImGui::PushID(static_cast<int>(i));
        ImGui::BeginChild("##panel_card", ImVec2(0.0f, 102.0f), true);
        ImGui::Text("パネル %zu", i + 1);
        ImGui::SameLine(ImGui::GetContentRegionAvail().x - 42.0f);
        if (ImGui::SmallButton("削除")) {
            remove_idx = static_cast<int>(i);
        }

        // Preset combo + browse
        std::string fname = state.panels[i].json_path.empty()
                                ? "(未選択)"
                                : fs::path(state.panels[i].json_path).filename().string();
        ImGui::SetNextItemWidth(-64.0f);
        if (ImGui::BeginCombo("##pjson", fname.c_str())) {
            for (const auto& pr : presets) {
                bool sel = (pr == state.panels[i].json_path);
                if (ImGui::Selectable(pr.c_str(), sel)) {
                    state.panels[i].json_path = pr;
                }
            }
            ImGui::EndCombo();
        }
        ImGui::SameLine();
        if (ImGui::Button("参照")) {
            if (auto p = open_file_dialog("翼パネル JSON を選択", "JSON Files", "*.json")) {
                state.panels[i].json_path = *p;
            }
        }

        double dih = state.panels[i].dihedral_deg;
        ImGui::SetNextItemWidth(160.0f);
        if (ImGui::InputDouble("上反角 (deg)", &dih, 0.0, 0.0, "%.2f")) {
            state.panels[i].dihedral_deg = std::clamp(dih, -30.0, 30.0);
        }
        ImGui::EndChild();
        ImGui::PopID();
    }
    if (remove_idx >= 0) {
        state.panels.erase(state.panels.begin() + remove_idx);
    }

    if (ImGui::Button("+ パネルを追加", ImVec2(-1.0f, 0.0f))) {
        std::string def_p = presets.empty() ? "" : presets.front();
        double def_dih = state.panels.empty() ? 0.0 : 3.5;
        state.panels.push_back(WingPanelSpec{def_p, def_dih});
    }

    ImGui::Separator();
    ImGui::PushStyleColor(ImGuiCol_Button, ImVec4(0.75f, 0.45f, 0.08f, 1.0f));
    ImGui::PushStyleColor(ImGuiCol_ButtonHovered, ImVec4(0.88f, 0.55f, 0.12f, 1.0f));
    bool do_build = ImGui::Button("3D 全翼アセンブリ構築", ImVec2(-1.0f, 36.0f));
    ImGui::PopStyleColor(2);

    if (do_build && !state.panels.empty()) {
        auto t0 = std::chrono::steady_clock::now();
        try {
            state.last_parts = build_full_wing_3d(state.panels, state.mirror_left);
            vp3d.upload_scene(state.last_parts);
            vp3d.fit_camera();
            state.part_count = state.last_parts.size();
            size_t tris = 0;
            for (const auto& pt : state.last_parts) tris += pt.mesh.indices.size() / 3;
            state.tri_count = tris;
            state.built = true;
            auto t1 = std::chrono::steady_clock::now();
            state.last_build_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
            state.status_msg = "構築完了: " + std::to_string(state.part_count) + " parts / " +
                               std::to_string(state.tri_count) + " tris";
        } catch (const std::exception& e) {
            state.status_msg = std::string("構築エラー: ") + e.what();
        }
    }

    if (state.built) {
        if (ImGui::Button("全翼 3D GLB を出力...", ImVec2(-1.0f, 0.0f))) {
            if (auto p = save_file_dialog("全翼 3D GLB を保存", "full_wing_cpp.glb", "GLB Files", "*.glb")) {
                bool ok = export_scene_glb(*p, state.last_parts);
                state.status_msg = ok ? ("GLB 保存完了: " + *p) : "GLB 出力失敗";
            }
        }
        ImGui::Separator();
        ImGui::Text("パネル数: %zu (Mirror: %s)", state.panels.size(), state.mirror_left ? "ON" : "OFF");
        ImGui::Text("パーツ数: %zu", state.part_count);
        ImGui::Text("総三角形数: %zu", state.tri_count);
        ImGui::Text("構築時間: %.1f ms", state.last_build_ms);
    }

    if (!state.status_msg.empty()) {
        ImGui::Separator();
        ImGui::TextWrapped("%s", state.status_msg.c_str());
    }
    ImGui::End();

    // Right 3D GPU Viewport
    ImGui::SetNextWindowPos(ImVec2(kSidebarW, menu_h));
    ImGui::SetNextWindowSize(ImVec2(static_cast<float>(win_w) - kSidebarW, static_cast<float>(win_h) - menu_h));
    ImGui::Begin("全翼 3D ビューポート (OpenGL 3.3)", nullptr,
                 ImGuiWindowFlags_NoResize | ImGuiWindowFlags_NoMove | ImGuiWindowFlags_NoCollapse);

    if (ImGui::SmallButton("視点リセット")) vp3d.fit_camera();
    ImGui::SameLine();
    ImGui::TextDisabled("左ドラッグ: 回転 | 右/中ドラッグ: パン | ホイール: ズーム");

    ImVec2 avail = ImGui::GetContentRegionAvail();
    int vw = std::max(64, static_cast<int>(avail.x));
    int vh = std::max(64, static_cast<int>(avail.y));
    if (state.built) {
        ImGuiIO& io_fb = ImGui::GetIO();
        int fbo_w = std::max(64, static_cast<int>(std::round(vw * io_fb.DisplayFramebufferScale.x)));
        int fbo_h = std::max(64, static_cast<int>(std::round(vh * io_fb.DisplayFramebufferScale.y)));
        vp3d.render(fbo_w, fbo_h);
        ImGui::Image(static_cast<ImTextureID>(vp3d.color_texture_id()),
                     ImVec2(static_cast<float>(vw), static_cast<float>(vh)),
                     ImVec2(0, 1), ImVec2(1, 0));
        if (ImGui::IsItemHovered()) {
            ImGuiIO& io = ImGui::GetIO();
            if (ImGui::IsMouseDragging(ImGuiMouseButton_Left)) {
                vp3d.orbit(io.MouseDelta.x, io.MouseDelta.y);
            }
            if (ImGui::IsMouseDragging(ImGuiMouseButton_Right) ||
                ImGui::IsMouseDragging(ImGuiMouseButton_Middle)) {
                vp3d.pan(io.MouseDelta.x, io.MouseDelta.y);
            }
            if (std::abs(io.MouseWheel) > 1e-4f) {
                vp3d.zoom(io.MouseWheel);
            }
        }
    } else {
        ImGui::Dummy(ImVec2(0.0f, 80.0f));
        ImGui::TextDisabled("左のサイドバーでパネル JSON と上反角を設定し、「3D 全翼アセンブリ構築」を押してください。");
    }
    ImGui::End();

    return act;
}

bool launch_external_glb_viewer(const std::string& exe_dir, const std::string& glb_path) {
    fs::path viewer_bin = fs::path(exe_dir) / "winggen_viewer";
#ifdef _WIN32
    viewer_bin += ".exe";
    std::string cmd = "start \"\" \"" + viewer_bin.string() + "\" \"" + glb_path + "\"";
    return std::system(cmd.c_str()) == 0;
#else
    if (!fs::exists(viewer_bin)) {
        viewer_bin = fs::path("cpp/build/bin/winggen_viewer");
    }
    if (!fs::exists(viewer_bin)) return false;
    pid_t pid = fork();
    if (pid == 0) {
        execl(viewer_bin.c_str(), viewer_bin.c_str(), glb_path.c_str(), static_cast<char*>(nullptr));
        _exit(127);
    }
    return pid > 0;
#endif
}

}  // namespace winggen
