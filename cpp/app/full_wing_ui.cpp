#include "full_wing_ui.h"
#include "file_dialog.h"
#include "ui_theme.h"

#include <imgui.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <filesystem>

namespace fs = std::filesystem;

namespace winggen {

namespace {

std::string get_section_summary(const std::string& path,
                                std::unordered_map<std::string, std::string>& cache) {
    if (path.empty()) return "未読込";
    auto it = cache.find(path);
    if (it != cache.end()) return it->second;
    std::string s = "読込エラー";
    if (fs::exists(path)) {
        try {
            ProjectConfig pc = load_project_json(path);
            char buf[160];
            std::snprintf(buf, sizeof(buf), "[%s] Span=%.0fmm, c=%.0f->%.0fmm, Ribs=%zu",
                          pc.wing_type.c_str(), pc.wing_span, pc.chord_root, pc.chord_tip,
                          pc.y_positions.size());
            s = buf;
        } catch (...) {
            s = "JSON 解析エラー";
        }
    } else {
        s = "ファイルなし";
    }
    cache[path] = s;
    return s;
}

bool is_layer_on(const std::unordered_map<std::string, bool>& vis, const std::string& layer) {
    auto it = vis.find(layer);
    return (it == vis.end()) ? true : it->second;
}

void draw_full_wing_2d_canvas(const FullWing2DViewPack& pack,
                              int idx,
                              const std::string& title,
                              const std::string& axis_hint,
                              FullWingUIState& st) {
    const auto& pal = ui_palette();
    ImVec2 p0 = ImGui::GetCursorScreenPos();
    ImVec2 sz = ImGui::GetContentRegionAvail();
    if (sz.x < 64.0f) sz.x = 64.0f;
    if (sz.y < 64.0f) sz.y = 64.0f;

    ImGui::InvisibleButton((idx == 0) ? "##FWFront2D" : "##FWTop2D", sz,
                           ImGuiButtonFlags_MouseButtonLeft |
                           ImGuiButtonFlags_MouseButtonMiddle |
                           ImGuiButtonFlags_MouseButtonRight);
    bool hovered = ImGui::IsItemHovered();
    ImGuiIO& io = ImGui::GetIO();

    // Compute bounds
    double umin = 1e18, umax = -1e18, vmin = 1e18, vmax = -1e18;
    auto expand = [&](double u, double v) {
        umin = std::min(umin, u); umax = std::max(umax, u);
        vmin = std::min(vmin, v); vmax = std::max(vmax, v);
    };
    for (const auto& p : pack.polys) {
        if (!is_layer_on(st.layer_vis, p.layer)) continue;
        for (const auto& q : p.pts) expand(q[0], q[1]);
    }
    for (const auto& l : pack.lines) {
        if (!is_layer_on(st.layer_vis, l.layer)) continue;
        for (const auto& q : l.pts) expand(q[0], q[1]);
    }
    if (umax <= umin) { umin = -2000.0; umax = 2000.0; vmin = -500.0; vmax = 500.0; }

    auto fit_cam = [&]() {
        double bw = std::max(umax - umin, 100.0);
        double bh = std::max(vmax - vmin, 100.0);
        st.cam_cx[idx] = 0.5 * (umin + umax);
        st.cam_cy[idx] = 0.5 * (vmin + vmax);
        double sx = (static_cast<double>(sz.x) * 0.88) / bw;
        double sy = (static_cast<double>(sz.y) * 0.80) / bh;
        st.cam_scale[idx] = std::clamp(std::min(sx, sy), 0.005, 10.0);
        st.need_fit[idx] = false;
    };
    if (st.need_fit[idx]) fit_cam();

    if (hovered) {
        if (ImGui::IsMouseDragging(ImGuiMouseButton_Left) ||
            ImGui::IsMouseDragging(ImGuiMouseButton_Middle) ||
            ImGui::IsMouseDragging(ImGuiMouseButton_Right)) {
            st.cam_cx[idx] -= static_cast<double>(io.MouseDelta.x) / st.cam_scale[idx];
            st.cam_cy[idx] += static_cast<double>(io.MouseDelta.y) / st.cam_scale[idx];
        }
        if (io.MouseWheel != 0.0f) {
            double mx = static_cast<double>(io.MousePos.x - p0.x);
            double my = static_cast<double>(io.MousePos.y - p0.y);
            double wu = st.cam_cx[idx] + (mx - 0.5 * sz.x) / st.cam_scale[idx];
            double wv = st.cam_cy[idx] - (my - 0.5 * sz.y) / st.cam_scale[idx];
            st.cam_scale[idx] = std::clamp(st.cam_scale[idx] * std::pow(1.15, static_cast<double>(io.MouseWheel)), 0.005, 20.0);
            st.cam_cx[idx] = wu - (mx - 0.5 * sz.x) / st.cam_scale[idx];
            st.cam_cy[idx] = wv + (my - 0.5 * sz.y) / st.cam_scale[idx];
        }
        if (ImGui::IsMouseDoubleClicked(ImGuiMouseButton_Left) ||
            (ImGui::IsKeyPressed(ImGuiKey_R) && !io.WantTextInput)) {
            fit_cam();
        }
    }

    auto to_pt = [&](double wu, double wv) -> ImVec2 {
        return ImVec2(
            p0.x + static_cast<float>(0.5 * sz.x + (wu - st.cam_cx[idx]) * st.cam_scale[idx]),
            p0.y + static_cast<float>(0.5 * sz.y - (wv - st.cam_cy[idx]) * st.cam_scale[idx]));
    };

    ImDrawList* dl = ImGui::GetWindowDrawList();
    dl->PushClipRect(p0, ImVec2(p0.x + sz.x, p0.y + sz.y), true);
    dl->AddRectFilled(p0, ImVec2(p0.x + sz.x, p0.y + sz.y), pal.canvas_bg);

    // Adaptive mm grid
    double step = 1000.0;
    if (st.cam_scale[idx] * 1000.0 > 180.0) step = 500.0;
    if (st.cam_scale[idx] * 500.0 > 180.0) step = 200.0;
    if (st.cam_scale[idx] * 200.0 > 180.0) step = 100.0;
    if (st.cam_scale[idx] * 1000.0 < 35.0) step = 2000.0;

    double gu0 = st.cam_cx[idx] - 0.5 * sz.x / st.cam_scale[idx];
    double gu1 = st.cam_cx[idx] + 0.5 * sz.x / st.cam_scale[idx];
    double gv0 = st.cam_cy[idx] - 0.5 * sz.y / st.cam_scale[idx];
    double gv1 = st.cam_cy[idx] + 0.5 * sz.y / st.cam_scale[idx];

    for (double gu = std::floor(gu0 / step) * step; gu <= gu1; gu += step) {
        float sx = to_pt(gu, 0.0).x;
        bool maj = std::abs(gu) < 1e-3;
        dl->AddLine(ImVec2(sx, p0.y), ImVec2(sx, p0.y + sz.y), maj ? pal.grid_major : pal.grid_minor, 1.0f);
        char lb[24];
        std::snprintf(lb, sizeof(lb), "%.0f", gu);
        dl->AddText(ImVec2(sx + 3.0f, p0.y + sz.y - 18.0f), IM_COL32(130, 145, 165, 190), lb);
    }
    for (double gv = std::floor(gv0 / step) * step; gv <= gv1; gv += step) {
        float sy = to_pt(0.0, gv).y;
        bool maj = std::abs(gv) < 1e-3;
        dl->AddLine(ImVec2(p0.x, sy), ImVec2(p0.x + sz.x, sy), maj ? pal.grid_major : pal.grid_minor, 1.0f);
        char lb[24];
        std::snprintf(lb, sizeof(lb), "%.0f", gv);
        dl->AddText(ImVec2(p0.x + 5.0f, sy - 14.0f), IM_COL32(130, 145, 165, 190), lb);
    }

    // Draw polygons
    for (const auto& p : pack.polys) {
        if (p.pts.size() < 3 || !is_layer_on(st.layer_vis, p.layer)) continue;
        std::vector<ImVec2> spts;
        spts.reserve(p.pts.size());
        for (const auto& q : p.pts) spts.push_back(to_pt(q[0], q[1]));
        if (p.fill[3] > 0) {
            dl->AddConcavePolyFilled(spts.data(), static_cast<int>(spts.size()),
                                     IM_COL32(p.fill[0], p.fill[1], p.fill[2], p.fill[3]));
        }
        dl->AddPolyline(spts.data(), static_cast<int>(spts.size()),
                        IM_COL32(p.border[0], p.border[1], p.border[2], p.border[3]),
                        ImDrawFlags_Closed, p.width);
    }

    // Draw polylines
    for (const auto& l : pack.lines) {
        if (l.pts.size() < 2 || !is_layer_on(st.layer_vis, l.layer)) continue;
        ImU32 col = IM_COL32(l.color[0], l.color[1], l.color[2], l.color[3]);
        if (!l.dashed) {
            std::vector<ImVec2> spts;
            spts.reserve(l.pts.size());
            for (const auto& q : l.pts) spts.push_back(to_pt(q[0], q[1]));
            dl->AddPolyline(spts.data(), static_cast<int>(spts.size()), col, 0, l.width);
        } else {
            for (size_t i = 0; i + 1 < l.pts.size(); ++i) {
                ImVec2 a = to_pt(l.pts[i][0], l.pts[i][1]);
                ImVec2 b = to_pt(l.pts[i + 1][0], l.pts[i + 1][1]);
                float dx = b.x - a.x, dy = b.y - a.y;
                float len = std::hypot(dx, dy);
                if (len < 1.0f) continue;
                for (float d = 0.0f; d < len; d += 11.0f) {
                    float d2 = std::min(d + 6.0f, len);
                    dl->AddLine(ImVec2(a.x + dx * (d / len), a.y + dy * (d / len)),
                                ImVec2(a.x + dx * (d2 / len), a.y + dy * (d2 / len)), col, l.width);
                }
            }
        }
    }

    // Draw markers
    if (is_layer_on(st.layer_vis, "接合部")) {
        for (const auto& mk : pack.markers) {
            ImVec2 mp = to_pt(mk.u, mk.v);
            ImU32 col = IM_COL32(mk.color[0], mk.color[1], mk.color[2], mk.color[3]);
            dl->AddCircleFilled(mp, 4.0f, col);
            dl->AddCircle(mp, 6.0f, col, 12, 1.2f);
            if (!mk.label.empty()) {
                dl->AddText(ImVec2(mp.x + 6.0f, mp.y - 14.0f), col, mk.label.c_str());
            }
        }
    }

    // HUD overlay
    double mx = static_cast<double>(io.MousePos.x - p0.x);
    double my = static_cast<double>(io.MousePos.y - p0.y);
    double wu = st.cam_cx[idx] + (mx - 0.5 * sz.x) / st.cam_scale[idx];
    double wv = st.cam_cy[idx] - (my - 0.5 * sz.y) / st.cam_scale[idx];
    char hud[240];
    std::snprintf(hud, sizeof(hud), "%s | %s | Cursor: (%.1f, %.1f) mm",
                  title.c_str(), axis_hint.c_str(), wu, wv);
    dl->AddRectFilled(ImVec2(p0.x + 10.0f, p0.y + 10.0f),
                      ImVec2(p0.x + sz.x - 10.0f, p0.y + 34.0f),
                      IM_COL32(15, 17, 22, 200), 4.0f);
    dl->AddText(ImVec2(p0.x + 18.0f, p0.y + 15.0f), IM_COL32(225, 235, 248, 245), hud);
    dl->PopClipRect();
}

}  // namespace

LauncherAction draw_full_wing_mode_v2(int win_w, int win_h, float menu_h,
                                      const std::string& exe_dir,
                                      const std::vector<std::string>& presets,
                                      FullWingUIState& st,
                                      GLViewport3D& vp3d) {
    LauncherAction act;
    const auto& pal = ui_palette();

    if (!st.initialized) {
        st.initialized = true;
        st.cfg.dihedral_mode = DihedralMode::Discontinuous;
        st.cfg.center = {true, "中央翼 (Center, 任意)", "", WingSideMode::Center, 0.0};
        // Default 5 outer wing slots matching Python PySideFullWingWindow
        st.cfg.wings.clear();
        for (int k = 1; k <= 5; ++k) {
            st.cfg.wings.push_back({false, "第" + std::to_string(k) + "翼", "", WingSideMode::Both, 0.0});
        }
        // Auto-populate preset 27_0..27_4 if present for immediate out-of-the-box preview
        if (fs::exists("preset/27_0.json")) {
            st.cfg.center.json_path = "preset/27_0.json";
            const char* auto_wings[4] = {"preset/27_1.json", "preset/27_2.json", "preset/27_3.json", "preset/27_4.json"};
            const double auto_dih[4] = {2.0, 4.0, 6.0, 8.0};
            for (int k = 0; k < 4; ++k) {
                if (fs::exists(auto_wings[k])) {
                    st.cfg.wings[static_cast<size_t>(k)].json_path = auto_wings[k];
                    st.cfg.wings[static_cast<size_t>(k)].dihedral_deg = auto_dih[k];
                }
            }
        } else if (!presets.empty()) {
            st.cfg.wings[0].json_path = presets.front();
        }
        st.dirty_2d = true;
        st.dirty_3d = true;
        st.dirty_weight = true;
    }

    auto rebuild_2d = [&]() {
        st.res_2d = assemble_full_wing_2d(st.cfg);
        st.dirty_2d = false;
        st.need_fit[0] = true;
        st.need_fit[1] = true;
    };

    auto rebuild_3d = [&]() {
        auto t0 = std::chrono::steady_clock::now();
        try {
            st.combined_3d = assemble_full_wing_3d(st.cfg, st.local_3d_cache);
            vp3d.upload_scene(st.combined_3d);
            vp3d.fit_camera();
            st.part_count = st.combined_3d.size();
            size_t tris = 0;
            for (const auto& pt : st.combined_3d) tris += pt.mesh.indices.size() / 3;
            st.tri_count = tris;
            st.built_3d = true;
            st.dirty_3d = false;
            auto t1 = std::chrono::steady_clock::now();
            st.last_3d_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
            st.status_msg = "全翼 3D 更新完了 (" + std::to_string(st.part_count) + " メッシュ / " +
                            std::to_string(st.tri_count) + " tris)";
        } catch (const std::exception& e) {
            st.status_msg = std::string("3D 生成エラー: ") + e.what();
        }
    };

    if (st.dirty_2d) rebuild_2d();

    float sidebar_w = std::clamp(st.sidebar_w, 380.0f, std::max(460.0f, static_cast<float>(win_w) * 0.48f));
    st.sidebar_w = sidebar_w;

    // ============================================================
    // Left Sidebar: Sections, Dihedral, Bolts, Joint Summary, Actions
    // ============================================================
    ImGui::SetNextWindowPos(ImVec2(0.0f, menu_h));
    ImGui::SetNextWindowSize(ImVec2(sidebar_w, static_cast<float>(win_h) - menu_h));
    ImGui::Begin("Full Wing Assembly Mode (全翼生成・上反角)", nullptr,
                 ImGuiWindowFlags_NoResize | ImGuiWindowFlags_NoMove | ImGuiWindowFlags_NoCollapse);

    // Top navigation + save/load assembly config
    if (ImGui::Button("<< ランチャー")) {
        act.switch_mode = true;
        act.next_mode = AppMode::Launcher;
    }
    ImGui::SameLine();
    if (ImGui::Button("全翼構成を読込...")) {
        if (auto p = open_file_dialog("全翼構成 JSON を読込", "JSON Files", "*.json")) {
            std::string err;
            if (load_full_wing_config_json(*p, st.cfg, &err)) {
                st.info_cache.clear();
                st.dirty_2d = st.dirty_3d = st.dirty_weight = true;
                st.status_msg = "全翼構成を読込: " + fs::path(*p).filename().string();
            } else {
                st.status_msg = "読込エラー: " + err;
            }
        }
    }
    ImGui::SameLine();
    if (ImGui::Button("全翼構成を保存...")) {
        if (auto p = save_file_dialog("全翼構成 JSON を保存", "full_wing_config.json", "JSON Files", "*.json")) {
            std::string err;
            if (save_full_wing_config_json(*p, st.cfg, &err)) {
                st.status_msg = "全翼構成を保存: " + fs::path(*p).filename().string();
            } else {
                st.status_msg = "保存エラー: " + err;
            }
        }
    }

    bool changed = false;

    // 1. Wing Sections & Dihedral / Bolt options
    if (UiCard _c("翼セクション連結（中央翼 → 外側・絶対上反角）", "##FWSecCard"); _c) {
        static const char* kDihModes[] = {
            "1. 無効 (0° フラット)",
            "2. 不連続 (折れ角)",
            "3. 連続 (滑らか曲線)"
        };
        int dm = static_cast<int>(st.cfg.dihedral_mode);
        ImGui::SetNextItemWidth(220.0f);
        if (ImGui::Combo("上反角モード", &dm, kDihModes, 3)) {
            st.cfg.dihedral_mode = static_cast<DihedralMode>(dm);
            changed = true;
        }

        // Bolt options row
        if (ImGui::Checkbox("接合ボルト", &st.cfg.bolts.show_joint_bolts)) changed = true;
        ImGui::SameLine();
        if (!st.cfg.bolts.show_joint_bolts) ImGui::BeginDisabled();
        static const char* kBoltTypes[] = {"六角ボルト", "六角穴付き"};
        ImGui::SetNextItemWidth(105.0f);
        if (ImGui::Combo("##BoltType", &st.cfg.bolts.head_type, kBoltTypes, 2)) changed = true;
        ImGui::SameLine();
        static const char* kBoltSides[] = {"翼根側 (R->T)", "翼端側 (T->R)"};
        ImGui::SetNextItemWidth(115.0f);
        if (ImGui::Combo("##BoltSide", &st.cfg.bolts.head_side, kBoltSides, 2)) changed = true;
        if (!st.cfg.bolts.show_joint_bolts) ImGui::EndDisabled();

        // Scrollable section list
        float list_h = std::max(145.0f, static_cast<float>(win_h) - menu_h - 560.0f);
        ImGui::BeginChild("##FWSectionScroll", ImVec2(0.0f, list_h), false);
        auto draw_section_row = [&](FullWingSectionSpec& sec, const char* id_str, const std::string& title) {
            ImGui::PushID(id_str);
            ImGui::PushStyleColor(ImGuiCol_ChildBg, pal.surface_alt);
            ImGui::PushStyleColor(ImGuiCol_Border, pal.border);
            ImGui::PushStyleVar(ImGuiStyleVar_ChildRounding, 5.0f);
            ImGui::BeginChild("##SecItem", ImVec2(0.0f, 82.0f), true, ImGuiWindowFlags_NoScrollbar);

            ImGui::TextColored(pal.text_strong, "%s", title.c_str());
            ImGui::SameLine();
            std::string info = get_section_summary(sec.json_path, st.info_cache);
            ImGui::TextDisabled("%s", info.c_str());

            // File path combo + browse + clear
            std::string fname = sec.json_path.empty() ? "(未選択)" : fs::path(sec.json_path).filename().string();
            ImGui::SetNextItemWidth(-96.0f);
            if (ImGui::BeginCombo("##json", fname.c_str())) {
                if (ImGui::Selectable("(未選択)", sec.json_path.empty())) {
                    sec.json_path.clear();
                    changed = true;
                }
                for (const auto& pr : presets) {
                    bool sel = (pr == sec.json_path);
                    if (ImGui::Selectable(pr.c_str(), sel)) {
                        sec.json_path = pr;
                        changed = true;
                    }
                }
                ImGui::EndCombo();
            }
            ImGui::SameLine();
            if (ImGui::SmallButton("参照")) {
                if (auto p = open_file_dialog("翼設定 JSON を選択", "JSON Files", "*.json")) {
                    sec.json_path = *p;
                    changed = true;
                }
            }
            ImGui::SameLine();
            if (ImGui::SmallButton("×")) {
                sec.json_path.clear();
                changed = true;
            }

            // Bottom row: placement mode + absolute dihedral
            if (sec.is_center) {
                ImGui::TextDisabled("種別: 中央翼 (Y=0 中心)");
            } else {
                static const char* kSideModes[] = {"左右対称 (R&L)", "右翼のみ (Right)", "左翼のみ (Left)"};
                int sm = (sec.side_mode == WingSideMode::Right) ? 1 : (sec.side_mode == WingSideMode::Left) ? 2 : 0;
                ImGui::SetNextItemWidth(145.0f);
                if (ImGui::Combo("##side", &sm, kSideModes, 3)) {
                    sec.side_mode = (sm == 1) ? WingSideMode::Right : (sm == 2) ? WingSideMode::Left : WingSideMode::Both;
                    changed = true;
                }
            }
            ImGui::SameLine();
            const char* dih_lbl = (st.cfg.dihedral_mode == DihedralMode::Disabled) ? "上反角(無効)"
                                : (st.cfg.dihedral_mode == DihedralMode::Continuous) ? "接線角(deg)"
                                                                                     : "上反角(deg)";
            if (st.cfg.dihedral_mode == DihedralMode::Disabled) ImGui::BeginDisabled();
            ImGui::SetNextItemWidth(82.0f);
            if (ImGui::InputDouble(dih_lbl, &sec.dihedral_deg, 0.0, 0.0, "%.2f")) {
                sec.dihedral_deg = std::clamp(sec.dihedral_deg, -45.0, 45.0);
                changed = true;
            }
            if (st.cfg.dihedral_mode == DihedralMode::Disabled) ImGui::EndDisabled();

            ImGui::EndChild();
            ImGui::PopStyleVar();
            ImGui::PopStyleColor(2);
            ImGui::PopID();
        };

        draw_section_row(st.cfg.center, "center", "中央翼 (Center, 任意)");
        for (size_t i = 0; i < st.cfg.wings.size(); ++i) {
            std::string t = "第" + std::to_string(i + 1) + "翼 (Wing " + std::to_string(i + 1) + ")";
            std::string id = "wing_" + std::to_string(i);
            draw_section_row(st.cfg.wings[i], id.c_str(), t);
        }
        ImGui::EndChild();

        if (ImGui::SmallButton("+ 外側翼を追加")) {
            size_t k = st.cfg.wings.size() + 1;
            st.cfg.wings.push_back({false, "第" + std::to_string(k) + "翼", "", WingSideMode::Both, 0.0});
            changed = true;
        }
        ImGui::SameLine();
        if (st.cfg.wings.size() <= 1) ImGui::BeginDisabled();
        if (ImGui::SmallButton("- 末尾を削除")) {
            st.cfg.wings.pop_back();
            changed = true;
        }
        if (st.cfg.wings.size() <= 1) ImGui::EndDisabled();
    }

    // 1.5 Wingtip Fin Import Card (KiCad 3D model style: Scale / Rotation / Offset + Wing-Tip Generator placeholder)
    if (UiCard _c("翼端フィン (Wingtip Fin)", "##FWWingtipFinCard"); _c) {
        auto& fin = st.cfg.wingtip_fin;
        static const char* kFinSrc[] = {
            "なし",
            "3Dモデルインポート (.step/.stl/.obj/.glb)",
            "Wing-Tip Generator からインポート (未実装)"
        };
        int src_i = static_cast<int>(fin.source);
        ImGui::SetNextItemWidth(-1.0f);
        if (ImGui::Combo("##FinSource", &src_i, kFinSrc, 3)) {
            fin.source = static_cast<WingtipFinSource>(src_i);
            changed = true;
        }

        if (fin.source == WingtipFinSource::WingtipGenerator) {
            ImGui::TextColored(pal.warning, "※ Wing-Tip Generator 連携は現在未実装です。\n   3Dモデルインポートをご利用ください。");
        } else if (fin.source == WingtipFinSource::Import3D) {
            std::string fdisp = fin.model_path.empty() ? "(3Dモデル未選択)" : fs::path(fin.model_path).filename().string();
            ImGui::TextDisabled("モデル:");
            ImGui::SameLine();
            ImGui::Text("%s", fdisp.c_str());
            ImGui::SameLine(ImGui::GetContentRegionAvail().x - 84.0f);
            if (ImGui::SmallButton("参照...##fin")) {
                if (auto p = open_file_dialog("翼端フィン 3D モデルを選択", "3D Models", "*.step *.stp *.stl *.obj *.glb *.gltf")) {
                    fin.model_path = *p;
                    changed = true;
                }
            }
            ImGui::SameLine();
            if (ImGui::SmallButton("×##fin")) {
                fin.model_path.clear();
                changed = true;
            }
            if (!st.res_2d.fin_status.empty()) {
                ImGui::TextDisabled("%s", st.res_2d.fin_status.c_str());
            }

            static const char* kFinSides[] = {"左右対称 (R&L)", "右翼のみ", "左翼のみ"};
            int fsm = (fin.side_mode == WingSideMode::Right) ? 1 : (fin.side_mode == WingSideMode::Left) ? 2 : 0;
            ImGui::SetNextItemWidth(135.0f);
            if (ImGui::Combo("##FinSide", &fsm, kFinSides, 3)) {
                fin.side_mode = (fsm == 1) ? WingSideMode::Right : (fsm == 2) ? WingSideMode::Left : WingSideMode::Both;
                changed = true;
            }
            ImGui::SameLine();
            if (ImGui::Checkbox("翼端接続", &fin.attach_to_wingtip)) changed = true;
            ImGui::SameLine();
            if (!fin.attach_to_wingtip) ImGui::BeginDisabled();
            if (ImGui::Checkbox("上反角追従", &fin.follow_dihedral)) changed = true;
            if (!fin.attach_to_wingtip) ImGui::EndDisabled();

            // KiCad-style 3-axis Scale / Rotation / Offset grid (direct numeric inputs)
            if (ImGui::BeginTable("##FinKiCadTbl", 4, ImGuiTableFlags_SizingStretchProp)) {
                ImGui::TableSetupColumn("項目", ImGuiTableColumnFlags_WidthFixed, 92.0f);
                ImGui::TableSetupColumn("X", ImGuiTableColumnFlags_WidthStretch);
                ImGui::TableSetupColumn("Y", ImGuiTableColumnFlags_WidthStretch);
                ImGui::TableSetupColumn("Z", ImGuiTableColumnFlags_WidthStretch);
                ImGui::TableHeadersRow();

                // Scale row
                ImGui::TableNextRow();
                ImGui::TableSetColumnIndex(0);
                if (ImGui::Checkbox("スケール", &fin.uniform_scale)) {
                    if (fin.uniform_scale) fin.scale[1] = fin.scale[2] = fin.scale[0];
                    changed = true;
                }
                for (int k = 0; k < 3; ++k) {
                    ImGui::TableSetColumnIndex(k + 1);
                    if (fin.uniform_scale && k > 0) ImGui::BeginDisabled();
                    ImGui::SetNextItemWidth(-1.0f);
                    char id[16]; std::snprintf(id, sizeof(id), "##fsc%d", k);
                    if (ImGui::InputDouble(id, &fin.scale[k], 0.0, 0.0, "%.3f")) {
                        fin.scale[k] = std::clamp(fin.scale[k], 0.001, 1000.0);
                        if (fin.uniform_scale && k == 0) fin.scale[1] = fin.scale[2] = fin.scale[0];
                        changed = true;
                    }
                    if (fin.uniform_scale && k > 0) ImGui::EndDisabled();
                }

                // Rotation (deg) row
                ImGui::TableNextRow();
                ImGui::TableSetColumnIndex(0);
                ImGui::Text("回転 (deg)");
                for (int k = 0; k < 3; ++k) {
                    ImGui::TableSetColumnIndex(k + 1);
                    ImGui::SetNextItemWidth(-1.0f);
                    char id[16]; std::snprintf(id, sizeof(id), "##frot%d", k);
                    if (ImGui::InputDouble(id, &fin.rot_deg[k], 0.0, 0.0, "%.1f")) {
                        fin.rot_deg[k] = std::clamp(fin.rot_deg[k], -360.0, 360.0);
                        changed = true;
                    }
                }

                // Offset (mm) row
                ImGui::TableNextRow();
                ImGui::TableSetColumnIndex(0);
                ImGui::Text("オフセット");
                for (int k = 0; k < 3; ++k) {
                    ImGui::TableSetColumnIndex(k + 1);
                    ImGui::SetNextItemWidth(-1.0f);
                    char id[16]; std::snprintf(id, sizeof(id), "##foff%d", k);
                    if (ImGui::InputDouble(id, &fin.offset_mm[k], 0.0, 0.0, "%.1f")) {
                        changed = true;
                    }
                }
                ImGui::EndTable();
            }
            if (ImGui::SmallButton("変換リセット##fin")) {
                fin.scale = {1.0, 1.0, 1.0};
                fin.rot_deg = {0.0, 0.0, 0.0};
                fin.offset_mm = {0.0, 0.0, 0.0};
                changed = true;
            }
        }
    }

    if (changed) {
        st.dirty_2d = true;
        st.dirty_3d = true;
        st.dirty_weight = true;
        rebuild_2d();
        if (st.view_mode == 2) rebuild_3d();
    }

    // 2. Joint & Tip Coordinates Summary Table + Bolt Warnings
    if (UiCard _c("接合部・翼端座標サマリー", "##FWJointSumCard"); _c) {
        if (ImGui::BeginTable("##FWJointTbl", 4,
                              ImGuiTableFlags_Borders | ImGuiTableFlags_RowBg |
                              ImGuiTableFlags_ScrollY | ImGuiTableFlags_SizingStretchProp,
                              ImVec2(0.0f, 96.0f))) {
            ImGui::TableSetupScrollFreeze(0, 1);
            ImGui::TableSetupColumn("セクション", ImGuiTableColumnFlags_WidthStretch, 1.5f);
            ImGui::TableSetupColumn("上反角", ImGuiTableColumnFlags_WidthStretch, 1.1f);
            ImGui::TableSetupColumn("根元(Y,Z)", ImGuiTableColumnFlags_WidthStretch, 1.3f);
            ImGui::TableSetupColumn("翼端(Y,Z)", ImGuiTableColumnFlags_WidthStretch, 1.3f);
            ImGui::TableHeadersRow();
            for (const auto& j : st.res_2d.joints) {
                ImGui::TableNextRow();
                ImGui::TableSetColumnIndex(0);
                ImGui::TextUnformatted(j.panel.c_str());
                ImGui::TableSetColumnIndex(1);
                if (st.cfg.dihedral_mode == DihedralMode::Disabled) {
                    ImGui::Text("0.00°");
                } else if (st.cfg.dihedral_mode == DihedralMode::Continuous) {
                    ImGui::Text("%.1f->%.1f°", j.dihedral_start_deg, j.dihedral_deg);
                } else {
                    ImGui::Text("%.2f°", j.dihedral_deg);
                }
                ImGui::TableSetColumnIndex(2);
                ImGui::Text("(%.0f, %.0f)", j.root_y, j.root_z);
                ImGui::TableSetColumnIndex(3);
                ImGui::Text("(%.0f, %.0f)", j.tip_y, j.tip_z);
            }
            ImGui::EndTable();
        }
        ImGui::Text("投影全幅: %.1f mm (%.2f m) | 最大翼端高 Z: %.1f mm",
                    st.res_2d.projected_span_mm, st.res_2d.projected_span_mm * 0.001,
                    st.res_2d.max_tip_z_mm);

        // Mixed Left/Right auto-fix info badge
        if (!st.res_2d.lr_auto_fixed_notes.empty()) {
            for (const auto& n : st.res_2d.lr_auto_fixed_notes) {
                ImGui::TextColored(pal.accent, "[自動補正] %s", n.c_str());
            }
        }

        // Bolt alignment badge
        if (!st.res_2d.bolt_analysis.warnings.empty()) {
            ImGui::TextColored(pal.danger, "[!] ボルト穴ずれ警告 (%zu 件):",
                               st.res_2d.bolt_analysis.warnings.size());
            for (size_t i = 0; i < std::min<size_t>(st.res_2d.bolt_analysis.warnings.size(), 2); ++i) {
                ImGui::TextColored(pal.danger, "・%s", st.res_2d.bolt_analysis.warnings[i].c_str());
            }
        } else if (!st.res_2d.bolt_analysis.bolts.empty()) {
            ImGui::TextColored(pal.success, "[OK] 接合ボルト穴 OK (%zu 本)",
                               st.res_2d.bolt_analysis.bolts.size());
        }
    }

    // 3. Action Buttons (Build 3D, Weight, Export Planform, Export 3D)
    float half_w = (ImGui::GetContentRegionAvail().x - 8.0f) * 0.5f;
    if (draw_accent_button("全翼を生成・3D更新", ImVec2(half_w * 1.25f, 32.0f))) {
        rebuild_2d();
        rebuild_3d();
    }
    ImGui::SameLine();
    if (ImGui::Button("重量計算", ImVec2(-1.0f, 32.0f))) {
        st.request_tab = 3;
        st.dirty_weight = true;
    }

    if (ImGui::Button("平面形書き出し (DXF)...", ImVec2(half_w, 28.0f))) {
        if (auto p = save_file_dialog("全翼平面形 DXF 保存", "full_wing_planform.dxf", "DXF Files", "*.dxf")) {
            bool ok = export_full_wing_planform_dxf(*p, st.res_2d.top);
            st.status_msg = ok ? ("平面形 DXF 保存: " + *p) : "平面形 DXF 出力失敗";
        }
    }
    ImGui::SameLine();
    if (ImGui::Button("平面形書き出し (SVG)...", ImVec2(-1.0f, 28.0f))) {
        if (auto p = save_file_dialog("全翼平面形 SVG 保存", "full_wing_planform.svg", "SVG Files", "*.svg")) {
            bool ok = export_full_wing_planform_svg(*p, st.res_2d.top);
            st.status_msg = ok ? ("平面形 SVG 保存: " + *p) : "平面形 SVG 出力失敗";
        }
    }

    if (ImGui::Button("3D書き出し (GLB)...", ImVec2(half_w, 28.0f))) {
        if (st.dirty_3d || !st.built_3d) rebuild_3d();
        if (auto p = save_file_dialog("全翼 3D GLB 保存", "full_wing.glb", "GLB Files", "*.glb")) {
            bool ok = export_scene_glb(*p, st.combined_3d);
            st.status_msg = ok ? ("GLB 保存完了: " + *p) : "GLB 出力失敗";
        }
    }
    ImGui::SameLine();
    if (ImGui::Button("GPU 3D 外部ビューア", ImVec2(-1.0f, 28.0f))) {
        if (st.dirty_3d || !st.built_3d) rebuild_3d();
        std::string tmp_glb = (fs::temp_directory_path() / "winggen_full_wing_preview.glb").string();
        if (export_scene_glb(tmp_glb, st.combined_3d) && launch_external_glb_viewer(exe_dir, tmp_glb)) {
            st.status_msg = "外部 OpenGL GPU 3D ビューアを起動しました";
        } else {
            st.status_msg = "外部 GPU ビューアの起動に失敗しました";
        }
    }

    if (!st.status_msg.empty()) {
        ImGui::TextDisabled("%s", st.status_msg.c_str());
    }
    ImGui::End();

    // Resizable splitter
    ImGui::SetNextWindowPos(ImVec2(sidebar_w, menu_h));
    ImGui::SetNextWindowSize(ImVec2(6.0f, static_cast<float>(win_h) - menu_h));
    ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(0, 0));
    ImGui::Begin("##FWSplitterWin", nullptr,
                 ImGuiWindowFlags_NoTitleBar | ImGuiWindowFlags_NoResize | ImGuiWindowFlags_NoMove |
                 ImGuiWindowFlags_NoScrollbar | ImGuiWindowFlags_NoSavedSettings | ImGuiWindowFlags_NoBackground);
    draw_vertical_splitter("##FWSplitter", st.sidebar_w, 380.0f,
                           std::max(460.0f, static_cast<float>(win_w) * 0.48f),
                           static_cast<float>(win_h) - menu_h);
    ImGui::End();
    ImGui::PopStyleVar();

    // ============================================================
    // Right Main Preview: Front 2D / Top 2D / 3D GPU / Weight
    // ============================================================
    ImGui::SetNextWindowPos(ImVec2(sidebar_w + 6.0f, menu_h));
    ImGui::SetNextWindowSize(ImVec2(static_cast<float>(win_w) - sidebar_w - 6.0f, static_cast<float>(win_h) - menu_h));
    ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(6, 6));
    ImGui::Begin("Full Wing Preview", nullptr,
                 ImGuiWindowFlags_NoTitleBar | ImGuiWindowFlags_NoResize | ImGuiWindowFlags_NoMove |
                 ImGuiWindowFlags_NoScrollbar | ImGuiWindowFlags_NoScrollWithMouse);
    ImGui::PopStyleVar();

    if (ImGui::BeginTabBar("##FWPreviewTabs")) {
        int req_tab = st.request_tab;
        st.request_tab = -1;
        auto tab_flag = [&](int idx) -> ImGuiTabItemFlags {
            return (req_tab == idx) ? ImGuiTabItemFlags_SetSelected : 0;
        };

        if (ImGui::BeginTabItem("  前からの図 (Front View)  ", nullptr, tab_flag(0))) {
            st.view_mode = 0;
            if (ImGui::SmallButton("Fit (R)##fw_f")) st.need_fit[0] = true;
            ImGui::SameLine();
            if (ImGui::SmallButton("レイヤ表示...##fw_lf")) ImGui::OpenPopup("##FWLayerPopup");
            if (ImGui::BeginPopup("##FWLayerPopup")) {
                static const char* kLayers[] = {"翼外形", "リブ", "主桁", "リアスパ", "コネクタ", "斜めコネクタ", "Xブレース", "翼端フィン", "接合部"};
                for (const char* ly : kLayers) {
                    bool v = is_layer_on(st.layer_vis, ly);
                    if (ImGui::Checkbox(ly, &v)) st.layer_vis[ly] = v;
                }
                ImGui::EndPopup();
            }
            const char* ml = (st.cfg.dihedral_mode == DihedralMode::Disabled) ? "無効(0°)"
                           : (st.cfg.dihedral_mode == DihedralMode::Continuous) ? "連続曲線" : "不連続";
            draw_full_wing_2d_canvas(st.res_2d.front, 0,
                                     std::string("Full Wing Front View (前からの図・上反角: ") + ml + ")",
                                     "Span Y (mm) / Height Z (mm)", st);
            ImGui::EndTabItem();
        }

        if (ImGui::BeginTabItem("  上からの図 (Top View)  ", nullptr, tab_flag(1))) {
            st.view_mode = 1;
            if (ImGui::SmallButton("Fit (R)##fw_t")) st.need_fit[1] = true;
            ImGui::SameLine();
            if (ImGui::SmallButton("レイヤ表示...##fw_lt")) ImGui::OpenPopup("##FWLayerPopupT");
            if (ImGui::BeginPopup("##FWLayerPopupT")) {
                static const char* kLayers[] = {"翼外形", "リブ", "主桁", "リアスパ", "コネクタ", "斜めコネクタ", "Xブレース", "翼端フィン", "接合部"};
                for (const char* ly : kLayers) {
                    bool v = is_layer_on(st.layer_vis, ly);
                    if (ImGui::Checkbox(ly, &v)) st.layer_vis[ly] = v;
                }
                ImGui::EndPopup();
            }
            ImGui::SameLine();
            if (ImGui::SmallButton("平面形 DXF 書き出し...")) {
                if (auto p = save_file_dialog("全翼平面形 DXF 保存", "full_wing_planform.dxf", "DXF Files", "*.dxf")) {
                    bool ok = export_full_wing_planform_dxf(*p, st.res_2d.top);
                    st.status_msg = ok ? ("平面形 DXF 保存: " + *p) : "平面形 DXF 出力失敗";
                }
            }
            const char* ml = (st.cfg.dihedral_mode == DihedralMode::Disabled) ? "無効(0°)"
                           : (st.cfg.dihedral_mode == DihedralMode::Continuous) ? "連続曲線" : "不連続";
            draw_full_wing_2d_canvas(st.res_2d.top, 1,
                                     std::string("Full Wing Top View (上からの図・上反角: ") + ml + ")",
                                     "Span Y (mm) / Chord -X (▲ LE / ▼ TE)", st);
            ImGui::EndTabItem();
        }

        if (ImGui::BeginTabItem("  3D (Full Wing 3D)  ", nullptr, tab_flag(2))) {
            st.view_mode = 2;
            if (st.dirty_3d || !st.built_3d) rebuild_3d();

            if (ImGui::SmallButton("再構築")) { st.local_3d_cache.clear(); rebuild_3d(); }
            ImGui::SameLine();
            if (ImGui::SmallButton("正面")) vp3d.set_view_preset(3);
            ImGui::SameLine();
            if (ImGui::SmallButton("上面")) vp3d.set_view_preset(2);
            ImGui::SameLine();
            if (ImGui::SmallButton("側面")) vp3d.set_view_preset(4);
            ImGui::SameLine();
            if (ImGui::SmallButton("斜め")) vp3d.set_view_preset(1);
            ImGui::SameLine();
            if (ImGui::SmallButton("Fit (R)")) vp3d.fit_camera();
            ImGui::SameLine();
            ImGui::Checkbox("Skins", &vp3d.show_skins);
            ImGui::SameLine();
            ImGui::Checkbox("Wire", &vp3d.wireframe);
            ImGui::SameLine();
            ImGui::TextDisabled("| %zu parts | %zu tris | %.0f ms",
                                st.part_count, st.tri_count, st.last_3d_ms);

            ImVec2 vp_sz = ImGui::GetContentRegionAvail();
            int rw = std::max(64, static_cast<int>(vp_sz.x));
            int rh = std::max(64, static_cast<int>(vp_sz.y));
            ImGuiIO& io_fb = ImGui::GetIO();
            int fbo_w = std::max(64, static_cast<int>(std::round(rw * io_fb.DisplayFramebufferScale.x)));
            int fbo_h = std::max(64, static_cast<int>(std::round(rh * io_fb.DisplayFramebufferScale.y)));
            vp3d.render(fbo_w, fbo_h);
            ImGui::Image(static_cast<ImTextureID>(static_cast<uintptr_t>(vp3d.color_texture_id())),
                         ImVec2(static_cast<float>(rw), static_cast<float>(rh)),
                         ImVec2(0, 1), ImVec2(1, 0));
            if (ImGui::IsItemHovered()) {
                ImGuiIO& io = ImGui::GetIO();
                if (ImGui::IsMouseDragging(ImGuiMouseButton_Left)) vp3d.orbit(io.MouseDelta.x, io.MouseDelta.y);
                if (ImGui::IsMouseDragging(ImGuiMouseButton_Middle) || ImGui::IsMouseDragging(ImGuiMouseButton_Right)) {
                    vp3d.pan(io.MouseDelta.x, io.MouseDelta.y);
                }
                if (std::abs(io.MouseWheel) > 1e-4f) vp3d.zoom(io.MouseWheel);
                if (ImGui::IsKeyPressed(ImGuiKey_R) && !io.WantTextInput) vp3d.fit_camera();
            }
            ImGui::EndTabItem();
        }

        if (ImGui::BeginTabItem("  重量計算 (Full Wing Weight)  ", nullptr, tab_flag(3))) {
            st.view_mode = 3;
            if (st.dirty_weight) {
                st.weight_res = calculate_full_wing_weights(st.cfg, st.weight_props);
                st.dirty_weight = false;
            }
            if (ImGui::SmallButton("再計算")) {
                st.weight_res = calculate_full_wing_weights(st.cfg, st.weight_props);
            }
            ImGui::SameLine();
            ImGui::TextDisabled("全翼合計・セクション別重量（左右対称は×2換算）");

            // KPI summary cards
            char v_tot[64], v_rib[64], v_sp[64], v_pl[64];
            std::snprintf(v_tot, sizeof(v_tot), "%.1f g", st.weight_res.total_g);
            std::snprintf(v_rib, sizeof(v_rib), "%.1f g", st.weight_res.total_ribs_g);
            std::snprintf(v_sp, sizeof(v_sp), "%.1f g", st.weight_res.total_spars_g);
            std::snprintf(v_pl, sizeof(v_pl), "%.1f g", st.weight_res.total_plank_te_g);
            char sub_kg[48];
            std::snprintf(sub_kg, sizeof(sub_kg), "%.3f kg", st.weight_res.total_g * 0.001);
            float kw = std::max(140.0f, (ImGui::GetContentRegionAvail().x - 24.0f) * 0.25f);
            draw_kpi_card("全翼合計重量", v_tot, sub_kg, pal.accent, kw);
            ImGui::SameLine();
            draw_kpi_card("リブ合計", v_rib, "スタイロ+カーボン", pal.success, kw);
            ImGui::SameLine();
            draw_kpi_card("リア桁・コネクタ", v_sp, "リアスパ/コネクタ/XB", pal.warning, kw);
            ImGui::SameLine();
            draw_kpi_card("プランク・後縁", v_pl, "フォーム+バルサ", ImVec4(0.68f, 0.55f, 0.96f, 1.0f), kw);

            ImGui::Spacing();
            if (ImGui::BeginTable("##FWWeightTbl", 7,
                                  ImGuiTableFlags_Borders | ImGuiTableFlags_RowBg |
                                  ImGuiTableFlags_ScrollY | ImGuiTableFlags_SizingStretchProp,
                                  ImVec2(0.0f, 0.0f))) {
                ImGui::TableSetupScrollFreeze(0, 1);
                ImGui::TableSetupColumn("セクション", ImGuiTableColumnFlags_WidthStretch, 1.6f);
                ImGui::TableSetupColumn("個数", ImGuiTableColumnFlags_WidthFixed, 48.0f);
                ImGui::TableSetupColumn("単体 (g)", ImGuiTableColumnFlags_WidthStretch, 1.0f);
                ImGui::TableSetupColumn("小計 (g)", ImGuiTableColumnFlags_WidthStretch, 1.0f);
                ImGui::TableSetupColumn("リブ (g)", ImGuiTableColumnFlags_WidthStretch, 0.9f);
                ImGui::TableSetupColumn("プランク/後縁 (g)", ImGuiTableColumnFlags_WidthStretch, 1.1f);
                ImGui::TableSetupColumn("フィルム他 (g)", ImGuiTableColumnFlags_WidthStretch, 1.0f);
                ImGui::TableHeadersRow();
                for (const auto& r : st.weight_res.panels) {
                    ImGui::TableNextRow();
                    ImGui::TableSetColumnIndex(0); ImGui::TextUnformatted(r.section_name.c_str());
                    ImGui::TableSetColumnIndex(1); ImGui::Text("x%d", r.count);
                    ImGui::TableSetColumnIndex(2); ImGui::Text("%.1f", r.single_g);
                    ImGui::TableSetColumnIndex(3); ImGui::TextColored(pal.accent, "%.1f", r.total_g);
                    ImGui::TableSetColumnIndex(4); ImGui::Text("%.1f", r.ribs_g);
                    ImGui::TableSetColumnIndex(5); ImGui::Text("%.1f", r.plank_te_g);
                    ImGui::TableSetColumnIndex(6); ImGui::Text("%.1f", r.spars_g + r.other_g);
                }
                ImGui::EndTable();
            }
            ImGui::EndTabItem();
        }
        ImGui::EndTabBar();
    }
    ImGui::End();

    return act;
}

}  // namespace winggen
