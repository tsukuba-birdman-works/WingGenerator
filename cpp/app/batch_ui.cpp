#include "batch_ui.h"
#include "file_dialog.h"
#include "ui_theme.h"
#include <implot.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <string>
#include <vector>

namespace winggen {

namespace {

bool edit_store_double(ParamStore& store, const char* label, const char* key,
                       const char* cat, const char* grp, const char* unit = "",
                       double step = 0.0, const char* fmt = "%.2f") {
    double v = store.get_double(key, 0.0);
    std::string id = std::string("##") + key;
    ImGui::AlignTextToFramePadding();
    ImGui::TextUnformatted(label);
    ImGui::SameLine(155.0f);
    ImGui::SetNextItemWidth(unit && unit[0] ? -42.0f : -6.0f);
    bool changed = ImGui::InputDouble(id.c_str(), &v, step, step * 5.0, fmt);
    if (unit && unit[0]) {
        ImGui::SameLine();
        ImGui::TextDisabled("%s", unit);
    }
    if (changed) {
        store.set_double(key, v, cat, grp);
    }
    return changed;
}

bool edit_store_int(ParamStore& store, const char* label, const char* key,
                    const char* cat, const char* grp, int vmin = 0, int vmax = 200) {
    int v = store.get_int(key, 0);
    std::string id = std::string("##") + key;
    ImGui::AlignTextToFramePadding();
    ImGui::TextUnformatted(label);
    ImGui::SameLine(155.0f);
    ImGui::SetNextItemWidth(-6.0f);
    bool changed = ImGui::InputInt(id.c_str(), &v);
    if (changed) {
        v = std::clamp(v, vmin, vmax);
        store.set_int(key, v, cat, grp);
    }
    return changed;
}

bool edit_store_bool(ParamStore& store, const char* label, const char* key,
                     const char* cat, const char* grp) {
    bool v = store.get_bool(key, false);
    std::string lbl = std::string(label) + "##" + key;
    if (ImGui::Checkbox(lbl.c_str(), &v)) {
        store.set_bool(key, v, cat, grp);
        return true;
    }
    return false;
}

bool edit_store_str(ParamStore& store, const char* label, const char* key,
                    const char* cat, const char* grp) {
    std::string s = store.get_str(key, "");
    char buf[256] = {};
    std::snprintf(buf, sizeof(buf), "%s", s.c_str());
    std::string id = std::string("##") + key;
    ImGui::AlignTextToFramePadding();
    ImGui::TextUnformatted(label);
    ImGui::SameLine(155.0f);
    ImGui::SetNextItemWidth(-6.0f);
    if (ImGui::InputText(id.c_str(), buf, sizeof(buf))) {
        store.set_str(key, buf, cat, grp);
        return true;
    }
    return false;
}

bool edit_store_filepath(ParamStore& store, const char* label, const char* key,
                         const char* cat, const char* grp,
                         const char* dlg_title, const char* flt_name, const char* flt_pat) {
    std::string s = store.get_str(key, "");
    char buf[512] = {};
    std::snprintf(buf, sizeof(buf), "%s", s.c_str());
    std::string id = std::string("##") + key;
    ImGui::TextUnformatted(label);
    ImGui::SetNextItemWidth(-56.0f);
    bool changed = ImGui::InputText(id.c_str(), buf, sizeof(buf));
    if (changed) store.set_str(key, buf, cat, grp);
    ImGui::SameLine();
    std::string b_lbl = std::string("参照##b_") + key;
    if (ImGui::Button(b_lbl.c_str(), ImVec2(48.0f, 0.0f))) {
        if (auto p = open_file_dialog(dlg_title, flt_name, flt_pat)) {
            store.set_str(key, *p, cat, grp);
            return true;
        }
    }
    return changed;
}

bool edit_store_combo(ParamStore& store, const char* label, const char* key,
                      const char* cat, const char* grp,
                      const std::vector<const char*>& items) {
    std::string cur = store.get_str(key, items.empty() ? "" : items[0]);
    std::string id = std::string("##") + key;
    ImGui::AlignTextToFramePadding();
    ImGui::TextUnformatted(label);
    ImGui::SameLine(155.0f);
    ImGui::SetNextItemWidth(-6.0f);
    bool changed = false;
    if (ImGui::BeginCombo(id.c_str(), cur.c_str())) {
        for (const char* it : items) {
            bool sel = (cur == it);
            if (ImGui::Selectable(it, sel)) {
                store.set_str(key, it, cat, grp);
                changed = true;
            }
            if (sel) ImGui::SetItemDefaultFocus();
        }
        ImGui::EndCombo();
    }
    return changed;
}

bool edit_cell_str(ParamStore& store, const std::string& key, const char* cat, const char* grp, float w = -1.0f) {
    std::string s = store.get_str(key, "");
    char buf[64] = {};
    std::snprintf(buf, sizeof(buf), "%s", s.c_str());
    std::string id = "##" + key;
    ImGui::SetNextItemWidth(w);
    if (ImGui::InputText(id.c_str(), buf, sizeof(buf))) {
        store.set_str(key, buf, cat, grp);
        return true;
    }
    return false;
}

std::vector<double> parse_csv_y(const std::string& s) {
    std::vector<double> out;
    std::stringstream ss(s);
    std::string tok;
    while (std::getline(ss, tok, ',')) {
        try { out.push_back(std::stod(tok)); } catch (...) {}
    }
    return out;
}

bool edit_store_range_pair(ParamStore& store, const char* label,
                           const char* key_start, const char* key_end,
                           const char* cat, const char* grp, const char* unit = "") {
    std::string s1 = store.get_str(key_start, "");
    std::string s2 = store.get_str(key_end, "");
    char b1[64] = {}, b2[64] = {};
    std::snprintf(b1, sizeof(b1), "%s", s1.c_str());
    std::snprintf(b2, sizeof(b2), "%s", s2.c_str());
    ImGui::AlignTextToFramePadding();
    ImGui::TextUnformatted(label);
    ImGui::SameLine(155.0f);
    float avail = ImGui::GetContentRegionAvail().x;
    float unit_w = (unit && unit[0]) ? 34.0f : 4.0f;
    float box_w = std::max(44.0f, (avail - unit_w - 22.0f) * 0.5f);
    bool changed = false;
    ImGui::SetNextItemWidth(box_w);
    if (ImGui::InputText((std::string("##") + key_start).c_str(), b1, sizeof(b1))) {
        store.set_str(key_start, b1, cat, grp);
        changed = true;
    }
    ImGui::SameLine();
    ImGui::TextUnformatted("~");
    ImGui::SameLine();
    ImGui::SetNextItemWidth(box_w);
    if (ImGui::InputText((std::string("##") + key_end).c_str(), b2, sizeof(b2))) {
        store.set_str(key_end, b2, cat, grp);
        changed = true;
    }
    if (unit && unit[0]) {
        ImGui::SameLine();
        ImGui::TextDisabled("%s", unit);
    }
    return changed;
}

bool edit_store_bolt_triple(ParamStore& store, const char* label, const char* prefix,
                            const char* cat, const char* grp) {
    std::string k_dia = std::string(prefix) + "_dia";
    std::string k_dx  = std::string(prefix) + "_dx";
    std::string k_dy  = std::string(prefix) + "_dy";
    std::string s_dia = store.get_str(k_dia, "");
    std::string s_dx  = store.get_str(k_dx, "");
    std::string s_dy  = store.get_str(k_dy, "");
    char bd[32] = {}, bx[32] = {}, by[32] = {};
    std::snprintf(bd, sizeof(bd), "%s", s_dia.c_str());
    std::snprintf(bx, sizeof(bx), "%s", s_dx.c_str());
    std::snprintf(by, sizeof(by), "%s", s_dy.c_str());

    ImGui::AlignTextToFramePadding();
    ImGui::TextUnformatted(label);
    ImGui::SameLine(115.0f);
    float avail = ImGui::GetContentRegionAvail().x;
    float bw = std::max(38.0f, (avail - 44.0f) / 3.0f);
    bool changed = false;
    ImGui::TextDisabled("φ"); ImGui::SameLine(0, 2);
    ImGui::SetNextItemWidth(bw);
    if (ImGui::InputText(("##" + k_dia).c_str(), bd, sizeof(bd))) { store.set_str(k_dia, bd, cat, grp); changed = true; }
    ImGui::SameLine(0, 4);
    ImGui::TextDisabled("X"); ImGui::SameLine(0, 2);
    ImGui::SetNextItemWidth(bw);
    if (ImGui::InputText(("##" + k_dx).c_str(), bx, sizeof(bx))) { store.set_str(k_dx, bx, cat, grp); changed = true; }
    ImGui::SameLine(0, 4);
    ImGui::TextDisabled("Y"); ImGui::SameLine(0, 2);
    ImGui::SetNextItemWidth(bw);
    if (ImGui::InputText(("##" + k_dy).c_str(), by, sizeof(by))) { store.set_str(k_dy, by, cat, grp); changed = true; }
    return changed;
}

void draw_part_selection_widget(const ProjectConfig& cfg,
                                const ParamStore& store,
                                std::unordered_map<std::string, bool>& sel_map,
                                const char* id_prefix,
                                bool is_cnc) {
    bool is_center = is_center_wing(cfg.wing_type);
    const size_t n_ribs = cfg.y_positions.size();
    bool root_cr = cfg.cr_root_out_act || cfg.cr_root_in_act;
    bool tip_cr  = cfg.cr_tip_in_act || cfg.cr_tip_out_act;

    // Build item keys for each category (matching Python's exact key naming)
    std::vector<std::pair<std::string, std::string>> rib_keys;
    for (size_t i = 0; i < n_ribs; ++i) {
        double y = cfg.y_positions[i];
        char lbuf[96];
        if (is_center) {
            if (y < -1e-3) std::snprintf(lbuf, sizeof(lbuf), "Rib %zu (Left, Y=%.1fmm)", i, y);
            else if (y > 1e-3) std::snprintf(lbuf, sizeof(lbuf), "Rib %zu (Right, Y=+%.1fmm)", i, y);
            else std::snprintf(lbuf, sizeof(lbuf), "Rib %zu (Center, Y=0.0mm)", i);
        } else {
            std::snprintf(lbuf, sizeof(lbuf), "Rib %zu (Y=%.1fmm)", i, y);
        }
        rib_keys.push_back({"rib___" + std::to_string(i), lbuf});
    }

    std::vector<std::pair<std::string, std::string>> carbon_keys;
    if (n_ribs > 0) {
        char lbuf[112];
        if (is_center) {
            int c_idx = -1;
            for (size_t i = 0; i < n_ribs; ++i) {
                if (std::abs(cfg.y_positions[i]) < 1e-3) { c_idx = static_cast<int>(i); break; }
            }
            if (c_idx >= 0) {
                double yc = cfg.y_positions[static_cast<size_t>(c_idx)];
                if (cfg.cr_root_out_act) {
                    std::snprintf(lbuf, sizeof(lbuf), "C-Rib Center RootSide (Y=%.1fmm)", yc);
                    carbon_keys.push_back({"carbon_root_rootside_" + std::to_string(c_idx), lbuf});
                }
                if (cfg.cr_root_in_act) {
                    std::snprintf(lbuf, sizeof(lbuf), "C-Rib Center TipSide (Y=%.1fmm)", yc);
                    carbon_keys.push_back({"carbon_root_tipside_" + std::to_string(c_idx), lbuf});
                }
            }
            if (cfg.cr_tip_in_act) {
                std::snprintf(lbuf, sizeof(lbuf), "C-Rib Left Tip RootSide (Y=%.1fmm)", cfg.y_positions.front());
                carbon_keys.push_back({"carbon_tip_rootside_0", lbuf});
                std::snprintf(lbuf, sizeof(lbuf), "C-Rib Right Tip RootSide (Y=%.1fmm)", cfg.y_positions.back());
                carbon_keys.push_back({"carbon_tip_rootside_" + std::to_string(n_ribs - 1), lbuf});
            }
            if (cfg.cr_tip_out_act) {
                std::snprintf(lbuf, sizeof(lbuf), "C-Rib Left Tip TipSide (Y=%.1fmm)", cfg.y_positions.front());
                carbon_keys.push_back({"carbon_tip_tipside_0", lbuf});
                std::snprintf(lbuf, sizeof(lbuf), "C-Rib Right Tip TipSide (Y=%.1fmm)", cfg.y_positions.back());
                carbon_keys.push_back({"carbon_tip_tipside_" + std::to_string(n_ribs - 1), lbuf});
            }
        } else {
            if (cfg.cr_root_out_act) {
                std::snprintf(lbuf, sizeof(lbuf), "C-Rib Root RootSide (Y=%.1fmm)", cfg.y_positions.front());
                carbon_keys.push_back({"carbon_root_rootside_0", lbuf});
            }
            if (cfg.cr_root_in_act) {
                std::snprintf(lbuf, sizeof(lbuf), "C-Rib Root TipSide (Y=%.1fmm)", cfg.y_positions.front());
                carbon_keys.push_back({"carbon_root_tipside_0", lbuf});
            }
            if (cfg.cr_tip_in_act) {
                std::snprintf(lbuf, sizeof(lbuf), "C-Rib Tip RootSide (Y=%.1fmm)", cfg.y_positions.back());
                carbon_keys.push_back({"carbon_tip_rootside_" + std::to_string(n_ribs - 1), lbuf});
            }
            if (cfg.cr_tip_out_act) {
                std::snprintf(lbuf, sizeof(lbuf), "C-Rib Tip TipSide (Y=%.1fmm)", cfg.y_positions.back());
                carbon_keys.push_back({"carbon_tip_tipside_" + std::to_string(n_ribs - 1), lbuf});
            }
        }
    }

    struct TeBalsaRow {
        size_t idx;
        std::string label;
        std::string key_rs;
        std::string key_ts;
    };
    std::vector<TeBalsaRow> te_balsa_rows;
    if (cfg.te_balsa_act && n_ribs > 0) {
        for (size_t i = 0; i < n_ribs; ++i) {
            double y = cfg.y_positions[i];
            bool is_root = is_center ? (std::abs(y) < 1e-3) : (i == 0);
            bool is_tip  = is_center ? (i == 0 || i + 1 == n_ribs) : (i + 1 == n_ribs);
            if ((is_root && root_cr) || (is_tip && tip_cr) || is_root || is_tip) continue;
            char lbuf[96];
            std::snprintf(lbuf, sizeof(lbuf), "TE Balsa %zu (Y=%.1f)", i, y);
            te_balsa_rows.push_back({
                i, lbuf,
                "te_balsa_" + std::to_string(i) + "_rootside",
                "te_balsa_" + std::to_string(i) + "_tipside"
            });
        }
    }

    std::vector<std::pair<std::string, std::string>> spar_balsa_keys;
    if ((cfg.main_spar_balsa_act || cfg.rear_spar_balsa_act) && n_ribs > 0) {
        for (size_t i = 0; i < n_ribs; ++i) {
            double y = cfg.y_positions[i];
            bool is_root = is_center ? (std::abs(y) < 1e-3) : (i == 0);
            bool is_tip  = is_center ? (i == 0 || i + 1 == n_ribs) : (i + 1 == n_ribs);
            if ((is_root && root_cr) || (is_tip && tip_cr) || is_root || is_tip) continue;
            char lbuf[96];
            std::snprintf(lbuf, sizeof(lbuf), "Spar Balsa %zu (Y=%.1fmm)", i, y);
            spar_balsa_keys.push_back({"spar_balsa_" + std::to_string(i), lbuf});
        }
    }

    std::vector<double> jig_ys = parse_csv_y(store.get_str("jig_y_positions", ""));
    std::vector<std::pair<std::string, std::string>> jig_keys;
    for (size_t j = 0; j < jig_ys.size(); ++j) {
        char lbuf[96];
        std::snprintf(lbuf, sizeof(lbuf), "Jig No.%zu (Y=%.1fmm)", j + 1, jig_ys[j]);
        std::string key = is_cnc ? ("jig_" + std::to_string(j) + "_all") : ("jig_" + std::to_string(j));
        jig_keys.push_back({key, lbuf});
    }

    // Ensure all keys exist in sel_map (default true)
    auto ensure_key = [&](const std::string& k) -> bool& {
        auto it = sel_map.find(k);
        if (it == sel_map.end()) it = sel_map.emplace(k, true).first;
        return it->second;
    };
    for (const auto& kv : rib_keys) ensure_key(kv.first);
    for (const auto& kv : carbon_keys) ensure_key(kv.first);
    for (const auto& r : te_balsa_rows) { ensure_key(r.key_rs); ensure_key(r.key_ts); }
    for (const auto& kv : spar_balsa_keys) ensure_key(kv.first);
    for (const auto& kv : jig_keys) ensure_key(kv.first);

    auto apply_filter = [&](const char* f) {
        for (auto& [k, v] : sel_map) {
            if (std::string(f) == "all") v = true;
            else if (std::string(f) == "none") v = false;
            else if (std::string(f) == "ribs_all") v = (k.rfind("rib___", 0) == 0 || k.rfind("carbon_", 0) == 0);
            else if (std::string(f) == "rib") v = (k.rfind("rib___", 0) == 0);
            else if (std::string(f) == "carbon") v = (k.rfind("carbon_", 0) == 0);
            else if (std::string(f) == "jig") v = (k.rfind("jig_", 0) == 0);
            else if (std::string(f) == "te_balsa") v = (k.rfind("te_balsa_", 0) == 0);
            else if (std::string(f) == "spar_balsa") v = (k.rfind("spar_balsa_", 0) == 0);
            else if (std::string(f) == "balsa_all") v = (k.rfind("te_balsa_", 0) == 0 || k.rfind("spar_balsa_", 0) == 0);
        }
    };

    ImGui::PushID(id_prefix);

    // 3x3 Quick Filter Buttons (exact match with Python)
    float bw = std::max(64.0f, (ImGui::GetContentRegionAvail().x - 8.0f) / 3.0f);
    if (ImGui::Button("全選択", ImVec2(bw, 0))) apply_filter("all");
    ImGui::SameLine(0, 4);
    if (ImGui::Button("全解除", ImVec2(bw, 0))) apply_filter("none");
    ImGui::SameLine(0, 4);
    if (ImGui::Button("リブ全種", ImVec2(bw, 0))) apply_filter("ribs_all");

    if (ImGui::Button("通常リブのみ", ImVec2(bw, 0))) apply_filter("rib");
    ImGui::SameLine(0, 4);
    if (ImGui::Button("ジグのみ", ImVec2(bw, 0))) apply_filter("jig");
    ImGui::SameLine(0, 4);
    if (ImGui::Button("CFRPのみ", ImVec2(bw, 0))) apply_filter("carbon");

    if (ImGui::Button("後縁バルサ", ImVec2(bw, 0))) apply_filter("te_balsa");
    ImGui::SameLine(0, 4);
    if (ImGui::Button("桁穴バルサ", ImVec2(bw, 0))) apply_filter("spar_balsa");
    ImGui::SameLine(0, 4);
    if (ImGui::Button("バルサ全種", ImVec2(bw, 0))) apply_filter("balsa_all");

    // Scrollable Collapsible Category List (Plan A: 1-row RootSide/TipSide for TE Balsa)
    ImGui::BeginChild("##SelScroll", ImVec2(-1.0f, 195.0f), true);

    auto draw_cat_buttons = [&](const char* cid, const std::vector<std::string>& keys) {
        ImGui::SameLine(std::max(140.0f, ImGui::GetContentRegionAvail().x - 58.0f));
        ImGui::PushID(cid);
        if (ImGui::SmallButton("全")) { for (const auto& k : keys) sel_map[k] = true; }
        ImGui::SameLine(0, 3);
        if (ImGui::SmallButton("解")) { for (const auto& k : keys) sel_map[k] = false; }
        ImGui::PopID();
    };

    if (!rib_keys.empty()) {
        std::vector<std::string> ks;
        for (const auto& kv : rib_keys) ks.push_back(kv.first);
        char hdr[64];
        std::snprintf(hdr, sizeof(hdr), "通常リブ (%zu枚)###cat_rib", rib_keys.size());
        bool open = ImGui::TreeNodeEx(hdr, ImGuiTreeNodeFlags_DefaultOpen);
        draw_cat_buttons("btn_rib", ks);
        if (open) {
            for (const auto& kv : rib_keys) {
                ImGui::Checkbox((kv.second + "##" + kv.first).c_str(), &ensure_key(kv.first));
            }
            ImGui::TreePop();
        }
    }

    if (!carbon_keys.empty()) {
        std::vector<std::string> ks;
        for (const auto& kv : carbon_keys) ks.push_back(kv.first);
        char hdr[64];
        std::snprintf(hdr, sizeof(hdr), "カーボンリブ (%zu枚)###cat_cr", carbon_keys.size());
        bool open = ImGui::TreeNodeEx(hdr, 0);
        draw_cat_buttons("btn_cr", ks);
        if (open) {
            for (const auto& kv : carbon_keys) {
                ImGui::Checkbox((kv.second + "##" + kv.first).c_str(), &ensure_key(kv.first));
            }
            ImGui::TreePop();
        }
    }

    if (!te_balsa_rows.empty()) {
        std::vector<std::string> ks;
        for (const auto& r : te_balsa_rows) { ks.push_back(r.key_rs); ks.push_back(r.key_ts); }
        char hdr[80];
        std::snprintf(hdr, sizeof(hdr), "後縁バルサ (%zuリブ×2枚)###cat_teb", te_balsa_rows.size());
        bool open = ImGui::TreeNodeEx(hdr, 0);
        draw_cat_buttons("btn_teb", ks);
        if (open) {
            for (const auto& r : te_balsa_rows) {
                ImGui::AlignTextToFramePadding();
                ImGui::TextUnformatted(r.label.c_str());
                ImGui::SameLine(145.0f);
                ImGui::Checkbox(("Root##" + r.key_rs).c_str(), &ensure_key(r.key_rs));
                ImGui::SameLine(0, 6);
                ImGui::Checkbox(("Tip##" + r.key_ts).c_str(), &ensure_key(r.key_ts));
            }
            ImGui::TreePop();
        }
    }

    if (!spar_balsa_keys.empty()) {
        std::vector<std::string> ks;
        for (const auto& kv : spar_balsa_keys) ks.push_back(kv.first);
        char hdr[64];
        std::snprintf(hdr, sizeof(hdr), "桁穴バルサ (%zuリブ)###cat_spb", spar_balsa_keys.size());
        bool open = ImGui::TreeNodeEx(hdr, 0);
        draw_cat_buttons("btn_spb", ks);
        if (open) {
            for (const auto& kv : spar_balsa_keys) {
                ImGui::Checkbox((kv.second + "##" + kv.first).c_str(), &ensure_key(kv.first));
            }
            ImGui::TreePop();
        }
    }

    if (!jig_keys.empty()) {
        std::vector<std::string> ks;
        for (const auto& kv : jig_keys) ks.push_back(kv.first);
        char hdr[64];
        std::snprintf(hdr, sizeof(hdr), "ジグ (%zu個)###cat_jig", jig_keys.size());
        bool open = ImGui::TreeNodeEx(hdr, 0);
        draw_cat_buttons("btn_jig", ks);
        if (open) {
            for (const auto& kv : jig_keys) {
                ImGui::Checkbox((kv.second + "##" + kv.first).c_str(), &ensure_key(kv.first));
            }
            ImGui::TreePop();
        }
    }

    ImGui::EndChild();
    ImGui::PopID();
}

}  // namespace

bool draw_batch_param_tabs(ParamStore& store, const ProjectConfig& cfg,
                           BatchExportSelectionState& export_sel, std::string&) {
    bool dirty = false;

    static const std::vector<const char*> kMaterials = {
        "Styrofoam (Blue)", "Urethane Foam (Yellow)", "Carbon (Gloss)", "Carbon (Matte)",
        "Wood (Brown)", "Balsa (Light)", "Ethylene Sheet (White)", "Kevlar (Yellow)",
        "OPP Film (Clear)", "Aluminum", "Stainless Steel", "Red (Accent)"
    };
    static const std::vector<const char*> kAlignModes = {"中心に合わせる", "根に合わせる", "端に合わせる"};
    static const std::vector<const char*> kConnTypes  = {"Y", "V(root-up)", "V(root-down)"};
    static const std::vector<const char*> kJsTypes    = {"Foam+Cap", "Carbon Cylinder"};

    if (ImGui::BeginTabBar("BatchParamTabs", ImGuiTabBarFlags_FittingPolicyScroll)) {
        // ============================================================
        // 1. 翼全体 (matches Python param_spec.py)
        // ============================================================
        if (ImGui::BeginTabItem("翼全体")) {
            if (UiCard _c("レイアウト"); _c) {
                dirty |= edit_store_str(store, "翼名", "wing_name", "翼全体", "レイアウト");
                dirty |= edit_store_double(store, "翼長 (Span)", "wing_span", "翼全体", "レイアウト", "mm");
                dirty |= edit_store_double(store, "接合部長", "joint_length", "翼全体", "レイアウト", "mm");
                dirty |= edit_store_double(store, "途中上反角 (根元)", "joint_dihedral_deg", "翼全体", "レイアウト", "deg");
                {
                    auto jchk = check_joint_dihedral_protrusion(cfg);
                    if (jchk.has_protrusion) {
                        ImGui::PushStyleColor(ImGuiCol_Text, ImVec4(1.0f, 0.35f, 0.35f, 1.0f));
                        for (const auto& w : jchk.warnings) {
                            ImGui::TextWrapped("[!] %s", w.c_str());
                        }
                        ImGui::PopStyleColor();
                    }
                }
                dirty |= edit_store_double(store, "リブ区間長", "rib_interval", "翼全体", "レイアウト", "mm");
                dirty |= edit_store_combo(store, "右左翼", "wing_type", "翼全体", "レイアウト", {"Right", "Left", "Center"});
                dirty |= edit_store_combo(store, "センターリブ (中央翼)", "center_rib_mode", "翼全体", "レイアウト", {"通常", "なし"});
                dirty |= edit_store_double(store, "取り付け迎角 (AoA)", "base_aoa", "翼全体", "レイアウト", "deg");
                dirty |= edit_store_double(store, "機速 (Airspeed)", "airspeed", "翼全体", "レイアウト", "m/s");
            }
            if (UiCard _c("翼根"); _c) {
                dirty |= edit_store_filepath(store, "翼型 (Airfoil)", "file1_path", "翼全体", "翼根",
                                             "翼根翼型 (.dat) を選択", "Airfoil DAT", "*.dat");
                dirty |= edit_store_double(store, "翼弦長 (Chord)", "chord_root", "翼全体", "翼根", "mm");
                dirty |= edit_store_double(store, "主桁位置", "spar_pos_root", "翼全体", "翼根", "%");
                dirty |= edit_store_double(store, "ねじり下げ角度", "washout_root", "翼全体", "翼根", "deg");
            }
            if (UiCard _c("翼端"); _c) {
                dirty |= edit_store_filepath(store, "翼型 (Airfoil)", "file2_path", "翼全体", "翼端",
                                             "翼端翼型 (.dat) を選択", "Airfoil DAT", "*.dat");
                dirty |= edit_store_double(store, "翼弦長 (Chord)", "chord_tip", "翼全体", "翼端", "mm");
                dirty |= edit_store_double(store, "主桁位置", "spar_pos_tip", "翼全体", "翼端", "%");
                dirty |= edit_store_double(store, "ねじり下げ角度", "washout_tip", "翼全体", "翼端", "deg");
            }
            if (UiCard _c("前縁補完"); _c) {
                dirty |= edit_store_bool(store, "Active", "le_interp_active", "翼全体", "前縁補完");
                dirty |= edit_store_double(store, "範囲 ±", "le_interp_range", "翼全体", "前縁補完", "%");
                dirty |= edit_store_int(store, "分割数", "le_interp_divisions", "翼全体", "前縁補完", 10, 200);
            }
            ImGui::EndTabItem();
        }

        // ============================================================
        // 2. 桁 (matches Python param_spec.py)
        // ============================================================
        if (ImGui::BeginTabItem("桁")) {
            if (UiCard _c("主桁"); _c) {
                dirty |= edit_store_double(store, "翼根水平外径 dh", "spar_hole_dia_root", "桁", "主桁", "mm");
                dirty |= edit_store_double(store, "翼端水平外径 dh", "spar_hole_dia_tip", "桁", "主桁", "mm");
                dirty |= edit_store_double(store, "翼根垂直外径 dv", "spar_hole_dv_root", "桁", "主桁", "mm");
                dirty |= edit_store_double(store, "翼端垂直外径 dv", "spar_hole_dv_tip", "桁", "主桁", "mm");
                dirty |= edit_store_double(store, "内径", "main_spar_inner_dia", "桁", "主桁", "mm");
                dirty |= edit_store_double(store, "主桁重量", "main_spar_weight_g", "桁", "主桁", "g");
            }
            if (UiCard _c("位置合わせスパ 1"); _c) {
                dirty |= edit_store_str(store, "外径 (mm)", "front_spar_dia", "桁", "位置合わせスパ 1");
                dirty |= edit_store_double(store, "内径", "front_spar_inner_dia", "桁", "位置合わせスパ 1", "mm");
                dirty |= edit_store_double(store, "位置 dX", "front_spar_dx", "桁", "位置合わせスパ 1", "mm");
                dirty |= edit_store_double(store, "位置 dY", "front_spar_dy", "桁", "位置合わせスパ 1", "mm");
            }
            if (UiCard _c("位置合わせスパ 2"); _c) {
                dirty |= edit_store_str(store, "外径 (mm)", "front_spar2_dia", "桁", "位置合わせスパ 2");
                dirty |= edit_store_double(store, "内径", "front_spar2_inner_dia", "桁", "位置合わせスパ 2", "mm");
                dirty |= edit_store_double(store, "位置 dX", "front_spar2_dx", "桁", "位置合わせスパ 2", "mm");
                dirty |= edit_store_double(store, "位置 dY", "front_spar2_dy", "桁", "位置合わせスパ 2", "mm");
            }
            if (UiCard _c("リアスパ"); _c) {
                dirty |= edit_store_double(store, "外径", "rear_spar_dia", "桁", "リアスパ", "mm");
                dirty |= edit_store_double(store, "内径", "rear_spar_inner_dia", "桁", "リアスパ", "mm");
                dirty |= edit_store_double(store, "翼根側位置 dX", "rear_spar_dx_root", "桁", "リアスパ", "mm");
                dirty |= edit_store_double(store, "翼根側位置 dY", "rear_spar_dy_root", "桁", "リアスパ", "mm");
                dirty |= edit_store_double(store, "翼端側位置 dX", "rear_spar_dx_tip", "桁", "リアスパ", "mm");
                dirty |= edit_store_double(store, "翼端側位置 dY", "rear_spar_dy_tip", "桁", "リアスパ", "mm");
                dirty |= edit_store_bool(store, "途中で打ち切る", "rear_spar_cutoff_act", "桁", "リアスパ");
                dirty |= edit_store_double(store, "打ち切り開始位置 Y", "rear_spar_cutoff_start", "桁", "リアスパ", "mm");
                dirty |= edit_store_double(store, "主桁接続位置 Y", "rear_spar_main_conn", "桁", "リアスパ", "mm");
            }
            if (UiCard _c("ボルト穴"); _c) {
                dirty |= edit_store_bolt_triple(store, "翼根1 (mm)", "root_bolt1", "桁", "ボルト穴");
                dirty |= edit_store_bolt_triple(store, "翼根2 (mm)", "root_bolt2", "桁", "ボルト穴");
                dirty |= edit_store_bolt_triple(store, "翼端1 (mm)", "tip_bolt1", "桁", "ボルト穴");
                dirty |= edit_store_bolt_triple(store, "翼端2 (mm)", "tip_bolt2", "桁", "ボルト穴");
                dirty |= edit_store_double(store, "スペーサー内径", "bolt_spacer_inner_dia", "桁", "ボルト穴", "mm");
                dirty |= edit_store_double(store, "スペーサー長", "bolt_spacer_length", "桁", "ボルト穴", "mm");
            }
            if (UiCard _c("桁穴バルサ"); _c) {
                dirty |= edit_store_bool(store, "主桁 有効", "main_spar_balsa_act", "桁", "桁穴バルサ");
                dirty |= edit_store_double(store, "主桁 外径 φ", "main_spar_balsa_od", "桁", "桁穴バルサ", "mm");
                dirty |= edit_store_bool(store, "リアスパ 有効", "rear_spar_balsa_act", "桁", "桁穴バルサ");
                dirty |= edit_store_double(store, "リアスパ 外径 φ", "rear_spar_balsa_od", "桁", "桁穴バルサ", "mm");
                dirty |= edit_store_double(store, "厚さ", "spar_balsa_thick", "桁", "桁穴バルサ", "mm");
            }
            ImGui::EndTabItem();
        }

        // ============================================================
        // 3. プランク・後縁 (Plank + Stringers + Local Stringers + TE + TE Balsa + TE Caps)
        // ============================================================
        if (ImGui::BeginTabItem("プランク・後縁")) {
            if (UiCard _c("プランク段付き設定"); _c) {
                dirty |= edit_store_bool(store, "段付きプランク有効", "plank_stepped_act", "Extras", "Custom Features");
                dirty |= edit_store_double(store, "基本プランク厚", "plank_thick", "Unknown", "Unknown", "mm");
                if (ImGui::BeginTable("PlankZonesTbl", 6, ImGuiTableFlags_Borders | ImGuiTableFlags_RowBg | ImGuiTableFlags_SizingStretchSame)) {
                    ImGui::TableSetupColumn("ID", ImGuiTableColumnFlags_WidthFixed, 22.0f);
                    ImGui::TableSetupColumn("有効", ImGuiTableColumnFlags_WidthFixed, 30.0f);
                    ImGui::TableSetupColumn("開始%", ImGuiTableColumnFlags_WidthStretch);
                    ImGui::TableSetupColumn("終了%", ImGuiTableColumnFlags_WidthStretch);
                    ImGui::TableSetupColumn("厚mm", ImGuiTableColumnFlags_WidthStretch);
                    ImGui::TableSetupColumn("線形", ImGuiTableColumnFlags_WidthFixed, 30.0f);
                    ImGui::TableHeadersRow();
                    for (char zc : std::string("ABCDE")) {
                        std::string zp = std::string("plank_zone_") + zc;
                        ImGui::TableNextRow();
                        ImGui::TableSetColumnIndex(0); ImGui::Text("%c", zc);
                        ImGui::TableSetColumnIndex(1); dirty |= edit_store_bool(store, "", (zp + "_act").c_str(), "Extras", "Custom Features");
                        ImGui::TableSetColumnIndex(2); dirty |= edit_cell_str(store, zp + "_start", "Extras", "Custom Features");
                        ImGui::TableSetColumnIndex(3); dirty |= edit_cell_str(store, zp + "_end", "Extras", "Custom Features");
                        ImGui::TableSetColumnIndex(4); dirty |= edit_cell_str(store, zp + "_thick", "Extras", "Custom Features");
                        ImGui::TableSetColumnIndex(5); dirty |= edit_store_bool(store, "", (zp + "_linear").c_str(), "Extras", "Custom Features");
                    }
                    ImGui::EndTable();
                }
            }
            if (UiCard _c("ストリンガー"); _c) {
                ImGui::PushStyleVar(ImGuiStyleVar_FramePadding, ImVec2(4.0f, 3.0f));
                for (char sc : std::string("ABCDE")) {
                    std::string pfx = std::string("str_") + sc;
                    ImGui::PushID(pfx.c_str());
                    std::string lbl_on = std::string("ストリンガー ") + sc;
                    dirty |= edit_store_bool(store, lbl_on.c_str(), (pfx + "_active").c_str(), "Extras", "Custom Features");
                    if (store.get_bool(pfx + "_active", false)) {
                        ImGui::SameLine();
                        dirty |= edit_store_bool(store, "プランク一体", (pfx + "_plank_int").c_str(), "Extras", "Custom Features");
                        if (ImGui::BeginTable("StrRow", 5, ImGuiTableFlags_SizingStretchSame | ImGuiTableFlags_BordersInnerV)) {
                            ImGui::TableSetupColumn("Pos%");
                            ImGui::TableSetupColumn("W (mm)");
                            ImGui::TableSetupColumn("D (mm)");
                            ImGui::TableSetupColumn("CapT");
                            ImGui::TableSetupColumn("CapW");
                            ImGui::TableHeadersRow();
                            ImGui::TableNextRow();
                            ImGui::TableSetColumnIndex(0); dirty |= edit_cell_str(store, pfx + "_pos", "Extras", "Custom Features");
                            ImGui::TableSetColumnIndex(1); dirty |= edit_cell_str(store, pfx + "_w", "Extras", "Custom Features");
                            ImGui::TableSetColumnIndex(2); dirty |= edit_cell_str(store, pfx + "_d", "Extras", "Custom Features");
                            ImGui::TableSetColumnIndex(3); dirty |= edit_cell_str(store, pfx + "_cap_t", "Extras", "Custom Features");
                            ImGui::TableSetColumnIndex(4); dirty |= edit_cell_str(store, pfx + "_cap_w", "Extras", "Custom Features");
                            ImGui::EndTable();
                        }
                        ImGui::Spacing();
                    }
                    ImGui::PopID();
                }
                ImGui::PopStyleVar();
            }
            if (UiCard _c("局所ストリンガー (スパン範囲指定)"); _c) {
                ImGui::PushStyleVar(ImGuiStyleVar_FramePadding, ImVec2(4.0f, 3.0f));
                for (int i = 1; i <= 6; ++i) {
                    std::string pfx = "lstr_" + std::to_string(i);
                    ImGui::PushID(pfx.c_str());
                    std::string lbl_on = "局所 L" + std::to_string(i);
                    dirty |= edit_store_bool(store, lbl_on.c_str(), (pfx + "_active").c_str(), "Extras", "Custom Features");
                    if (store.get_bool(pfx + "_active", false)) {
                        ImGui::SameLine();
                        dirty |= edit_store_bool(store, "プランク一体", (pfx + "_plank_int").c_str(), "Extras", "Custom Features");
                        if (ImGui::BeginTable("LStrRow1", 5, ImGuiTableFlags_SizingStretchSame | ImGuiTableFlags_BordersInnerV)) {
                            ImGui::TableSetupColumn("Pos%");
                            ImGui::TableSetupColumn("W");
                            ImGui::TableSetupColumn("D");
                            ImGui::TableSetupColumn("Ys");
                            ImGui::TableSetupColumn("Ye");
                            ImGui::TableHeadersRow();
                            ImGui::TableNextRow();
                            ImGui::TableSetColumnIndex(0); dirty |= edit_cell_str(store, pfx + "_pos", "Extras", "Custom Features");
                            ImGui::TableSetColumnIndex(1); dirty |= edit_cell_str(store, pfx + "_w", "Extras", "Custom Features");
                            ImGui::TableSetColumnIndex(2); dirty |= edit_cell_str(store, pfx + "_d", "Extras", "Custom Features");
                            ImGui::TableSetColumnIndex(3); dirty |= edit_cell_str(store, pfx + "_y_start", "Extras", "Custom Features");
                            ImGui::TableSetColumnIndex(4); dirty |= edit_cell_str(store, pfx + "_y_end", "Extras", "Custom Features");
                            ImGui::EndTable();
                        }
                        if (ImGui::BeginTable("LStrRow2", 2, ImGuiTableFlags_SizingStretchSame | ImGuiTableFlags_BordersInnerV)) {
                            ImGui::TableSetupColumn("CapT (mm)");
                            ImGui::TableSetupColumn("CapW (mm)");
                            ImGui::TableHeadersRow();
                            ImGui::TableNextRow();
                            ImGui::TableSetColumnIndex(0); dirty |= edit_cell_str(store, pfx + "_cap_t", "Extras", "Custom Features");
                            ImGui::TableSetColumnIndex(1); dirty |= edit_cell_str(store, pfx + "_cap_w", "Extras", "Custom Features");
                            ImGui::EndTable();
                        }
                        ImGui::Spacing();
                    }
                    ImGui::PopID();
                }
                ImGui::PopStyleVar();
            }
            if (UiCard _c("後縁"); _c) {
                dirty |= edit_store_double(store, "カーボンキャップ厚み", "te_cap_thick", "プランク・後縁", "後縁", "mm");
                dirty |= edit_store_str(store, "後縁カット長 (mm)", "te_cut", "プランク・後縁", "後縁");
                dirty |= edit_store_str(store, "オーバーラップ長 (mm)", "te_overlap", "プランク・後縁", "後縁");
            }
            if (UiCard _c("後縁バルサ"); _c) {
                dirty |= edit_store_bool(store, "Active", "te_balsa_act", "プランク・後縁", "後縁バルサ");
                dirty |= edit_store_range_pair(store, "範囲", "te_balsa_start", "te_balsa_end", "プランク・後縁", "後縁バルサ", "%");
                dirty |= edit_store_double(store, "厚さ", "te_balsa_thick", "プランク・後縁", "後縁バルサ", "mm");
            }
            if (UiCard _c("後縁キャップ"); _c) {
                dirty |= edit_store_bool(store, "上前キャップ", "te_cap_uf_act", "プランク・後縁", "後縁キャップ");
                dirty |= edit_store_double(store, "上前 幅", "te_cap_uf_w", "プランク・後縁", "後縁キャップ", "mm");
                dirty |= edit_store_bool(store, "下前キャップ", "te_cap_lf_act", "プランク・後縁", "後縁キャップ");
                dirty |= edit_store_double(store, "下前 幅", "te_cap_lf_w", "プランク・後縁", "後縁キャップ", "mm");
                dirty |= edit_store_bool(store, "上後キャップ", "te_cap_ur_act", "プランク・後縁", "後縁キャップ");
                dirty |= edit_store_double(store, "上後 幅", "te_cap_ur_w", "プランク・後縁", "後縁キャップ", "mm");
                dirty |= edit_store_bool(store, "下後ろキャップ", "te_cap_lr_act", "プランク・後縁", "後縁キャップ");
                dirty |= edit_store_double(store, "下後ろ 幅", "te_cap_lr_w", "プランク・後縁", "後縁キャップ", "mm");
            }
            ImGui::EndTabItem();
        }

        // ============================================================
        // 4. リブ (matches Python param_spec.py)
        // ============================================================
        if (ImGui::BeginTabItem("リブ")) {
            if (UiCard _c("Truss & Margins"); _c) {
                dirty |= edit_store_double(store, "トラス角度", "base_truss_angle", "リブ", "Truss & Margins", "deg");
                dirty |= edit_store_double(store, "トラス梁厚み", "beam_width", "リブ", "Truss & Margins", "mm");
                dirty |= edit_store_double(store, "端リブトラス梁厚み", "edge_beam_width", "リブ", "Truss & Margins", "mm");
                dirty |= edit_store_double(store, "外形マージン", "margin_outer", "リブ", "Truss & Margins", "mm");
                dirty |= edit_store_double(store, "端リブ外形マージン", "margin_outer_edge", "リブ", "Truss & Margins", "mm");
                dirty |= edit_store_double(store, "桁穴マージン", "margin_spar", "リブ", "Truss & Margins", "mm");
                dirty |= edit_store_double(store, "ボルト穴マージン", "margin_bolt", "リブ", "Truss & Margins", "mm");
                dirty |= edit_store_double(store, "最小穴径", "min_hole_dia", "リブ", "Truss & Margins", "mm");
                dirty |= edit_store_int(store, "前縁トラス数", "truss_front_n", "リブ", "Truss & Margins", 0, 10);
                dirty |= edit_store_int(store, "後縁トラス数", "truss_rear_n", "リブ", "Truss & Margins", 0, 10);
                dirty |= edit_store_str(store, "前縁トラス個別縮小", "truss_scale_front", "リブ", "Truss & Margins");
                dirty |= edit_store_str(store, "後縁トラス個別縮小", "truss_scale_rear", "リブ", "Truss & Margins");
                dirty |= edit_store_double(store, "フィレット半径", "truss_fillet", "リブ", "Truss & Margins", "mm");
                dirty |= edit_store_bool(store, "Safe Margin", "safe_margin_var", "リブ", "Truss & Margins");
            }
            if (UiCard _c("翼根カーボンリブ"); _c) {
                dirty |= edit_store_bool(store, "RootSide Active", "cr_root_out_act", "リブ", "翼根カーボンリブ");
                dirty |= edit_store_bool(store, "TipSide Active", "cr_root_in_act", "リブ", "翼根カーボンリブ");
                dirty |= edit_store_bool(store, "RootSide 後縁カット", "cr_root_out_te", "リブ", "翼根カーボンリブ");
            }
            if (UiCard _c("翼端カーボンリブ"); _c) {
                dirty |= edit_store_bool(store, "RootSide Active", "cr_tip_in_act", "リブ", "翼端カーボンリブ");
                dirty |= edit_store_bool(store, "TipSide Active", "cr_tip_out_act", "リブ", "翼端カーボンリブ");
                dirty |= edit_store_bool(store, "TipSide 後縁カット", "cr_tip_out_te", "リブ", "翼端カーボンリブ");
            }
            if (UiCard _c("カーボンリブ"); _c) {
                dirty |= edit_store_double(store, "厚み", "cr_thick", "リブ", "カーボンリブ", "mm");
                dirty |= edit_store_range_pair(store, "範囲", "cr_start", "cr_end", "リブ", "カーボンリブ", "%");
            }
            if (UiCard _c("リブキャップ1"); _c) {
                dirty |= edit_store_bool(store, "Active", "rc1_act", "リブ", "リブキャップ1");
                dirty |= edit_store_bool(store, "リブを削る", "rc1_recess", "リブ", "リブキャップ1");
                dirty |= edit_store_range_pair(store, "範囲", "rc1_start", "rc1_end", "リブ", "リブキャップ1", "%");
                dirty |= edit_store_double(store, "厚み", "rc1_thick", "リブ", "リブキャップ1", "mm");
                dirty |= edit_store_double(store, "幅", "rc1_width", "リブ", "リブキャップ1", "mm");
            }
            if (UiCard _c("リブキャップ2"); _c) {
                dirty |= edit_store_bool(store, "Active", "rc2_act", "リブ", "リブキャップ2");
                dirty |= edit_store_bool(store, "リブを削る", "rc2_recess", "リブ", "リブキャップ2");
                dirty |= edit_store_range_pair(store, "範囲", "rc2_start", "rc2_end", "リブ", "リブキャップ2", "%");
                dirty |= edit_store_double(store, "厚み", "rc2_thick", "リブ", "リブキャップ2", "mm");
                dirty |= edit_store_double(store, "幅", "rc2_width", "リブ", "リブキャップ2", "mm");
            }
            if (UiCard _c("リブ"); _c) {
                dirty |= edit_store_double(store, "リブ厚", "rib_thick", "リブ", "リブ", "mm");
                dirty |= edit_store_double(store, "翼根エンドリブ厚", "root_rib_thick", "リブ", "リブ", "mm");
                dirty |= edit_store_double(store, "翼端エンドリブ厚", "tip_rib_thick", "リブ", "リブ", "mm");
                dirty |= edit_store_combo(store, "押し出し基準", "rib_extrude_align", "リブ", "リブ", kAlignModes);
            }
            ImGui::EndTabItem();
        }

        // ============================================================
        // 5. Xブレース・コネクタ (matches Python param_spec.py)
        // ============================================================
        if (ImGui::BeginTabItem("Xブレース・コネクタ")) {
            if (UiCard _c("Xブレース"); _c) {
                dirty |= edit_store_double(store, "穴径", "xbrace_dia", "Xブレース・コネクタ", "Xブレース", "mm");
                dirty |= edit_store_double(store, "Xブレース径", "xbrace_wire_dia", "Xブレース・コネクタ", "Xブレース", "mm");
                dirty |= edit_store_double(store, "主桁側オフセット", "xbrace_offset", "Xブレース・コネクタ", "Xブレース", "mm");
                dirty |= edit_store_range_pair(store, "A 範囲", "xb_start_a", "xb_end_a", "Xブレース・コネクタ", "Xブレース", "mm");
                dirty |= edit_store_range_pair(store, "B 範囲", "xb_start_b", "xb_end_b", "Xブレース・コネクタ", "Xブレース", "mm");
                dirty |= edit_store_range_pair(store, "C 範囲", "xb_start_c", "xb_end_c", "Xブレース・コネクタ", "Xブレース", "mm");
            }
            auto jchk_js = check_joint_dihedral_protrusion(cfg);
            if (UiCard _c("接合部1"); _c) {
                dirty |= edit_store_bool(store, "Active", "js1_act", "Xブレース・コネクタ", "接合部1");
                dirty |= edit_store_combo(store, "形状", "js1_type", "Xブレース・コネクタ", "接合部1", kJsTypes);
                dirty |= edit_store_double(store, "開始位置 Y", "js1_start", "Xブレース・コネクタ", "接合部1", "mm");
                dirty |= edit_store_double(store, "終了位置 Y", "js1_end", "Xブレース・コネクタ", "接合部1", "mm");
                dirty |= edit_store_double(store, "外径", "js1_out_dia", "Xブレース・コネクタ", "接合部1", "mm");
                dirty |= edit_store_double(store, "プレート厚 t1", "js1_t1", "Xブレース・コネクタ", "接合部1", "mm");
                dirty |= edit_store_double(store, "クロス厚 t2", "js1_t2", "Xブレース・コネクタ", "接合部1", "mm");
                if (jchk_js.sleeve_protrudes[0]) {
                    ImGui::TextColored(ImVec4(1.0f, 0.35f, 0.35f, 1.0f),
                                       "[!] 主桁が %.2fmm はみ出し (必要外径 >= %.1fmm)",
                                       jchk_js.sleeve_excess_mm[0], jchk_js.sleeve_req_od_mm[0]);
                }
            }
            if (UiCard _c("接合部2"); _c) {
                dirty |= edit_store_bool(store, "Active", "js2_act", "Xブレース・コネクタ", "接合部2");
                dirty |= edit_store_combo(store, "形状", "js2_type", "Xブレース・コネクタ", "接合部2", kJsTypes);
                dirty |= edit_store_double(store, "開始位置 Y", "js2_start", "Xブレース・コネクタ", "接合部2", "mm");
                dirty |= edit_store_double(store, "終了位置 Y", "js2_end", "Xブレース・コネクタ", "接合部2", "mm");
                dirty |= edit_store_double(store, "外径", "js2_out_dia", "Xブレース・コネクタ", "接合部2", "mm");
                dirty |= edit_store_double(store, "プレート厚 t1", "js2_t1", "Xブレース・コネクタ", "接合部2", "mm");
                dirty |= edit_store_double(store, "クロス厚 t2", "js2_t2", "Xブレース・コネクタ", "接合部2", "mm");
                if (jchk_js.sleeve_protrudes[1]) {
                    ImGui::TextColored(ImVec4(1.0f, 0.35f, 0.35f, 1.0f),
                                       "[!] 主桁が %.2fmm はみ出し (必要外径 >= %.1fmm)",
                                       jchk_js.sleeve_excess_mm[1], jchk_js.sleeve_req_od_mm[1]);
                }
            }
            if (UiCard _c("斜めコネクタ1"); _c) {
                dirty |= edit_store_bool(store, "Active", "diag1_active", "Xブレース・コネクタ", "斜めコネクタ1");
                dirty |= edit_store_range_pair(store, "位置 (主桁~リア)", "diag1_y_main", "diag1_y_rear", "Xブレース・コネクタ", "斜めコネクタ1", "mm");
            }
            if (UiCard _c("斜めコネクタ2"); _c) {
                dirty |= edit_store_bool(store, "Active", "diag2_active", "Xブレース・コネクタ", "斜めコネクタ2");
                dirty |= edit_store_range_pair(store, "位置 (主桁~リア)", "diag2_y_main", "diag2_y_rear", "Xブレース・コネクタ", "斜めコネクタ2", "mm");
            }
            if (UiCard _c("コネクタ"); _c) {
                for (int i = 1; i <= 4; ++i) {
                    std::string kt = "conn" + std::to_string(i) + "_type";
                    std::string ky = "conn" + std::to_string(i) + "_y";
                    std::string lt = "コネクタ" + std::to_string(i) + " 形状";
                    std::string ly = "コネクタ" + std::to_string(i) + " 位置";
                    dirty |= edit_store_combo(store, lt.c_str(), kt.c_str(), "Xブレース・コネクタ", "コネクタ", kConnTypes);
                    dirty |= edit_store_str(store, ly.c_str(), ky.c_str(), "Xブレース・コネクタ", "コネクタ");
                }
            }
            ImGui::EndTabItem();
        }

        // ============================================================
        // 6. Foam (matches Python param_spec.py + _build_foam_tab_custom)
        // ============================================================
        if (ImGui::BeginTabItem("Foam")) {
            int n_ribs = static_cast<int>(cfg.y_positions.size());
            if (n_ribs >= 2) {
                export_sel.foam_start_idx = std::clamp(export_sel.foam_start_idx, 0, n_ribs - 1);
                export_sel.foam_end_idx = std::clamp(export_sel.foam_end_idx, 0, n_ribs - 1);
                if (export_sel.foam_start_idx == export_sel.foam_end_idx) {
                    export_sel.foam_end_idx = std::min(n_ribs - 1, export_sel.foam_start_idx + 1);
                }
            }
            if (UiCard _c("切り出し範囲"); _c) {
                auto rib_label = [&](int idx) -> std::string {
                    if (idx < 0 || idx >= n_ribs) return "(なし)";
                    char b[64];
                    std::snprintf(b, sizeof(b), "Rib %d (Y=%.1f mm)", idx, cfg.y_positions[static_cast<size_t>(idx)]);
                    return b;
                };
                ImGui::SetNextItemWidth(210.0f);
                if (ImGui::BeginCombo("開始リブ", rib_label(export_sel.foam_start_idx).c_str())) {
                    for (int i = 0; i < n_ribs; ++i) {
                        if (ImGui::Selectable(rib_label(i).c_str(), i == export_sel.foam_start_idx)) {
                            export_sel.foam_start_idx = i;
                        }
                    }
                    ImGui::EndCombo();
                }
                ImGui::SetNextItemWidth(210.0f);
                if (ImGui::BeginCombo("終了リブ", rib_label(export_sel.foam_end_idx).c_str())) {
                    for (int i = 0; i < n_ribs; ++i) {
                        if (ImGui::Selectable(rib_label(i).c_str(), i == export_sel.foam_end_idx)) {
                            export_sel.foam_end_idx = i;
                        }
                    }
                    ImGui::EndCombo();
                }
            }
            ImGui::PushStyleColor(ImGuiCol_Button, ImVec4(0.10f, 0.52f, 0.28f, 1.0f));
            ImGui::PushStyleColor(ImGuiCol_ButtonHovered, ImVec4(0.14f, 0.66f, 0.36f, 1.0f));
            if (ImGui::Button("Foam CAMを開く", ImVec2(-1.0f, 32.0f))) {
                export_sel.req_open_foam_cam = true;
            }
            ImGui::PopStyleColor(2);
            ImGui::Separator();

            if (UiCard _c("フォームカッター"); _c) {
                dirty |= edit_store_double(store, "融け幅 (Kerf)", "foam_cut_kerf", "Foam", "フォームカッター", "mm");
                dirty |= edit_store_double(store, "ワイヤー長", "foam_wire_dist", "Foam", "フォームカッター", "mm");
                dirty |= edit_store_double(store, "Offset X", "foam_offset_x", "Foam", "フォームカッター", "mm");
                dirty |= edit_store_double(store, "Offset Y", "foam_offset_y", "Foam", "フォームカッター", "mm");
                dirty |= edit_store_double(store, "Entry X", "foam_entry_x", "Foam", "フォームカッター", "mm");
                dirty |= edit_store_double(store, "Entry Y", "foam_entry_y", "Foam", "フォームカッター", "mm");
                dirty |= edit_store_double(store, "送り速度 (Feed)", "foam_feedrate", "Foam", "フォームカッター", "mm/m");
                dirty |= edit_store_combo(store, "開始位置移動", "foam_start_move_cmd", "Foam", "フォームカッター", {"G0", "G1"});
                dirty |= edit_store_double(store, "開始移動速度 (G1)", "foam_start_feedrate", "Foam", "フォームカッター", "mm/m");
                dirty |= edit_store_double(store, "熱線出力 S値", "foam_s_val", "Foam", "フォームカッター", "");
                dirty |= edit_store_combo(store, "切り出し対象", "foam_target", "Foam", "フォームカッター", {"Plank", "TE Part"});
                dirty |= edit_store_bool(store, "カスタムプランクパス", "foam_custom_plank_path", "Foam", "フォームカッター");
                dirty |= edit_store_range_pair(store, "プランク切出範囲", "plank_part_start", "plank_part_end", "Foam", "フォームカッター", "%");
                dirty |= edit_store_bool(store, "後縁材を簡略化 (2自由度)", "foam_simplify_te", "Foam", "フォームカッター");
            }
            ImGui::EndTabItem();
        }

        // ============================================================
        // 7. Export3D (matches Python param_spec.py)
        // ============================================================
        if (ImGui::BeginTabItem("Export3D")) {
            if (UiCard _c("3D・単体ファイル出力"); _c) {
                ImGui::PushStyleColor(ImGuiCol_Button, ImVec4(0.14f, 0.44f, 0.78f, 1.0f));
                ImGui::PushStyleColor(ImGuiCol_ButtonHovered, ImVec4(0.20f, 0.54f, 0.90f, 1.0f));
                if (ImGui::Button("3D GLB 出力 (全翼)", ImVec2(-1.0f, 28.0f))) {
                    export_sel.req_export_glb = true;
                }
                ImGui::PopStyleColor(2);
                if (ImGui::Button("STL 出力 (選択リブ)", ImVec2(-1.0f, 26.0f))) {
                    export_sel.req_export_stl = true;
                }
                if (ImGui::Button("DXF 出力 (選択リブ)", ImVec2(-1.0f, 26.0f))) {
                    export_sel.req_export_single_dxf = true;
                }
            }
            if (UiCard _c("出力部品"); _c) {
                dirty |= edit_store_bool(store, "カーボンリブ", "export_carbon_ribs", "Export3D", "出力部品"); ImGui::SameLine(170);
                dirty |= edit_store_bool(store, "コネクタ", "export_connectors", "Export3D", "出力部品");
                dirty |= edit_store_bool(store, "斜めコネクタ", "export_diag_spars", "Export3D", "出力部品"); ImGui::SameLine(170);
                dirty |= edit_store_bool(store, "フィルム", "export_film", "Export3D", "出力部品");
                dirty |= edit_store_bool(store, "位置合わせスパ", "export_front_spar", "Export3D", "出力部品"); ImGui::SameLine(170);
                dirty |= edit_store_bool(store, "主桁", "export_main_spar", "Export3D", "出力部品");
                dirty |= edit_store_bool(store, "プランク", "export_plank", "Export3D", "出力部品"); ImGui::SameLine(170);
                dirty |= edit_store_bool(store, "シートプランク", "export_plank_sheet", "Export3D", "出力部品");
                dirty |= edit_store_bool(store, "リアスパ", "export_rear_spar", "Export3D", "出力部品"); ImGui::SameLine(170);
                dirty |= edit_store_bool(store, "リブキャップ", "export_rib_caps", "Export3D", "出力部品");
                dirty |= edit_store_bool(store, "リブ", "export_ribs", "Export3D", "出力部品"); ImGui::SameLine(170);
                dirty |= edit_store_bool(store, "ストリンガー", "export_stringers", "Export3D", "出力部品");
                dirty |= edit_store_bool(store, "後縁材", "export_te", "Export3D", "出力部品"); ImGui::SameLine(170);
                dirty |= edit_store_bool(store, "後縁バルサ", "export_te_balsa", "Export3D", "出力部品");
                dirty |= edit_store_bool(store, "桁穴バルサ", "export_spar_balsa", "Export3D", "出力部品"); ImGui::SameLine(170);
                dirty |= edit_store_bool(store, "後縁キャップ", "export_te_caps", "Export3D", "出力部品");
                dirty |= edit_store_bool(store, "Xブレース", "export_xbrace_wires", "Export3D", "出力部品"); ImGui::SameLine(170);
                dirty |= edit_store_bool(store, "接合部", "export_joint_sleeves", "Export3D", "出力部品");
                dirty |= edit_store_bool(store, "外部DXFパーツ", "export_custom_parts", "Export3D", "出力部品");
            }
            if (UiCard _c("材質"); _c) {
                dirty |= edit_store_combo(store, "カーボンリブ", "mat_carbon_ribs", "Export3D", "材質", kMaterials);
                dirty |= edit_store_combo(store, "コネクタ", "mat_connectors", "Export3D", "材質", kMaterials);
                dirty |= edit_store_combo(store, "斜めコネクタ", "mat_diag_spars", "Export3D", "材質", kMaterials);
                dirty |= edit_store_combo(store, "フィルム", "mat_film", "Export3D", "材質", kMaterials);
                dirty |= edit_store_combo(store, "位置合わせスパ", "mat_front_spar", "Export3D", "材質", kMaterials);
                dirty |= edit_store_combo(store, "かんざしプレート", "mat_js_cap", "Export3D", "材質", kMaterials);
                dirty |= edit_store_combo(store, "かんざし充填材", "mat_js_foam", "Export3D", "材質", kMaterials);
                dirty |= edit_store_combo(store, "かんざし外皮", "mat_js_skin", "Export3D", "材質", kMaterials);
                dirty |= edit_store_combo(store, "主桁", "mat_main_spar", "Export3D", "材質", kMaterials);
                dirty |= edit_store_combo(store, "プランク", "mat_plank", "Export3D", "材質", kMaterials);
                dirty |= edit_store_combo(store, "シートプランク", "mat_plank_sheet", "Export3D", "材質", kMaterials);
                dirty |= edit_store_combo(store, "リアスパ", "mat_rear_spar", "Export3D", "材質", kMaterials);
                dirty |= edit_store_combo(store, "リブキャップ", "mat_rib_caps", "Export3D", "材質", kMaterials);
                dirty |= edit_store_combo(store, "リブ", "mat_ribs", "Export3D", "材質", kMaterials);
                dirty |= edit_store_combo(store, "ストリンガー", "mat_stringers", "Export3D", "材質", kMaterials);
                dirty |= edit_store_combo(store, "後縁材", "mat_te", "Export3D", "材質", kMaterials);
                dirty |= edit_store_combo(store, "後縁バルサ", "mat_te_balsa", "Export3D", "材質", kMaterials);
                dirty |= edit_store_combo(store, "桁穴バルサ", "mat_spar_balsa", "Export3D", "材質", kMaterials);
                dirty |= edit_store_combo(store, "後縁キャップ", "mat_te_caps", "Export3D", "材質", kMaterials);
                dirty |= edit_store_combo(store, "Xブレース", "mat_xbrace_wires", "Export3D", "材質", kMaterials);
            }
            ImGui::EndTabItem();
        }

        // ============================================================
        // 8. ジグ (matches Python param_spec.py)
        // ============================================================
        if (ImGui::BeginTabItem("ジグ")) {
            if (UiCard _c("ジグ設定"); _c) {
                dirty |= edit_store_str(store, "ジグ位置 (カンマ区切り)", "jig_y_positions", "ジグ", "ジグ設定");
                dirty |= edit_store_double(store, "ジグ厚み", "jig_thickness", "ジグ", "ジグ設定", "mm");
                dirty |= edit_store_combo(store, "押し出し基準", "jig_extrude_align", "ジグ", "ジグ設定", kAlignModes);
                dirty |= edit_store_double(store, "ベース高さ", "jig_base_height", "ジグ", "ジグ設定", "mm");
                dirty |= edit_store_double(store, "ベース厚み", "jig_base_thickness", "ジグ", "ジグ設定", "mm");
                dirty |= edit_store_double(store, "コードオフセット", "jig_base_chord_offset", "ジグ", "ジグ設定", "mm");
                dirty |= edit_store_double(store, "箱厚み", "jig_wall_thickness", "ジグ", "ジグ設定", "mm");
                dirty |= edit_store_double(store, "ピラー角度", "jig_pillar_angle", "ジグ", "ジグ設定", "deg");
                dirty |= edit_store_double(store, "主桁支持深さ", "jig_main_spar_depth_pct", "ジグ", "ジグ設定", "%");
                dirty |= edit_store_double(store, "リアスパ支持深さ", "jig_rear_spar_depth_pct", "ジグ", "ジグ設定", "%");
                dirty |= edit_store_double(store, "位置合わせスパ深さ", "jig_align_spar_depth_pct", "ジグ", "ジグ設定", "%");
                dirty |= edit_store_double(store, "後縁ストッパー高さ", "jig_te_stopper_height", "ジグ", "ジグ設定", "mm");
                dirty |= edit_store_double(store, "スロット間隔", "jig_slot_interval", "ジグ", "ジグ設定", "mm");
                dirty |= edit_store_double(store, "スロット幅", "jig_slot_width", "ジグ", "ジグ設定", "mm");
                dirty |= edit_store_double(store, "スロット深さ", "jig_slot_depth", "ジグ", "ジグ設定", "mm");
            }
            if (UiCard _c("ジグベース諸元（初期値ファイル）"); _c) {
                dirty |= edit_store_double(store, "プレート長さ L", "jig_base_plate_length", "ジグ", "ジグベース諸元（初期値ファイル）", "mm");
                dirty |= edit_store_double(store, "プレート高さ H", "jig_base_plate_height", "ジグ", "ジグベース諸元（初期値ファイル）", "mm");
                dirty |= edit_store_double(store, "固定穴径 φ", "jig_base_hole_dia", "ジグ", "ジグベース諸元（初期値ファイル）", "mm");
                dirty |= edit_store_double(store, "穴開始 X", "jig_base_hole_start_x", "ジグ", "ジグベース諸元（初期値ファイル）", "mm");
                dirty |= edit_store_double(store, "穴ピッチ X", "jig_base_hole_pitch_x", "ジグ", "ジグベース諸元（初期値ファイル）", "mm");
                dirty |= edit_store_double(store, "穴高さ Y1", "jig_base_hole_y1", "ジグ", "ジグベース諸元（初期値ファイル）", "mm");
                dirty |= edit_store_double(store, "穴高さ Y2", "jig_base_hole_y2", "ジグ", "ジグベース諸元（初期値ファイル）", "mm");
                dirty |= edit_store_double(store, "スロット1中心 X", "jig_base_slot1_x", "ジグ", "ジグベース諸元（初期値ファイル）", "mm");
                dirty |= edit_store_double(store, "スロット2中心 X", "jig_base_slot2_x", "ジグ", "ジグベース諸元（初期値ファイル）", "mm");
                dirty |= edit_store_double(store, "ベーススロット幅", "jig_base_slot_width", "ジグ", "ジグベース諸元（初期値ファイル）", "mm");
                dirty |= edit_store_double(store, "ベーススロット深さ", "jig_base_slot_depth", "ジグ", "ジグベース諸元（初期値ファイル）", "mm");
                dirty |= edit_store_double(store, "前桁基準オフセット", "jig_base_cf_offset", "ジグ", "ジグベース諸元（初期値ファイル）", "mm");
                dirty |= edit_store_double(store, "主桁基準オフセット", "jig_base_cm_offset", "ジグ", "ジグベース諸元（初期値ファイル）", "mm");
                dirty |= edit_store_double(store, "刻印文字高さ", "jig_text_height", "ジグ", "ジグベース諸元（初期値ファイル）", "mm");
            }
            if (UiCard _c("ジグ足諸元（初期値ファイル）"); _c) {
                dirty |= edit_store_double(store, "ジグ足幅 W", "jig_foot_width", "ジグ", "ジグ足諸元（初期値ファイル）", "mm");
                dirty |= edit_store_double(store, "ジグ足高さ H", "jig_foot_height", "ジグ", "ジグ足諸元（初期値ファイル）", "mm");
                dirty |= edit_store_double(store, "足スロット幅", "jig_foot_slot_width", "ジグ", "ジグ足諸元（初期値ファイル）", "mm");
                dirty |= edit_store_double(store, "足スロット深さ", "jig_foot_slot_depth", "ジグ", "ジグ足諸元（初期値ファイル）", "mm");
            }
            ImGui::EndTabItem();
        }

        // ============================================================
        // 9. DXF (matches Python param_spec.py)
        // ============================================================
        if (ImGui::BeginTabItem("DXF")) {
            if (UiCard _c("レイヤー"); _c) {
                dirty |= edit_store_bool(store, "リブ外形", "dxf_layer_rib_outline", "DXF", "レイヤー");
                dirty |= edit_store_bool(store, "丸穴", "dxf_layer_holes", "DXF", "レイヤー");
                dirty |= edit_store_bool(store, "トラス&Xブレース", "dxf_layer_truss", "DXF", "レイヤー");
                dirty |= edit_store_bool(store, "プランク", "dxf_layer_plank", "DXF", "レイヤー");
                dirty |= edit_store_bool(store, "後縁材", "dxf_layer_te_part", "DXF", "レイヤー");
                dirty |= edit_store_bool(store, "後縁バルサ", "dxf_layer_te_balsa", "DXF", "レイヤー");
                dirty |= edit_store_bool(store, "桁穴バルサ", "dxf_layer_spar_balsa", "DXF", "レイヤー");
                dirty |= edit_store_bool(store, "ジグ (on Rib)", "dxf_layer_jig_outline", "DXF", "レイヤー");
                dirty |= edit_store_bool(store, "コード線", "dxf_layer_chord_line", "DXF", "レイヤー");
            }
            if (UiCard _c("Options"); _c) {
                dirty |= edit_store_bool(store, "All in one DXF", "dxf_all_in_one", "DXF", "Options");
                dirty |= edit_store_combo(store, "出力対象", "dxf_output_target", "DXF", "Options",
                                          {"すべて", "リブのみ", "リブ全種", "カーボンのみ", "ジグのみ", "後縁バルサのみ", "桁穴バルサのみ", "バルサのみ"});
            }
            if (UiCard _c("Rib/Jig Export Selection"); _c) {
                draw_part_selection_widget(cfg, store, export_sel.dxf_sel, "DXFSel", /*is_cnc=*/false);
            }
            ImGui::Spacing();
            ImGui::PushStyleColor(ImGuiCol_Button, ImVec4(0.10f, 0.50f, 0.30f, 1.0f));
            ImGui::PushStyleColor(ImGuiCol_ButtonHovered, ImVec4(0.14f, 0.62f, 0.38f, 1.0f));
            if (ImGui::Button("Export DXF (選択パーツ出力)", ImVec2(-1.0f, 28.0f))) {
                export_sel.req_export_dxf = true;
            }
            ImGui::PopStyleColor(2);
            ImGui::EndTabItem();
        }

        // ============================================================
        // 10. タブ・サポート (matches Python pyside_batch_mode.py)
        // ============================================================
        if (ImGui::BeginTabItem("タブ・サポート")) {
            dirty |= edit_store_bool(store, "全タブを有効化", "tabs_active", "Extras", "Custom Features");
            if (UiCard _c("保持タブ (Holding Tabs)"); _c) {
                dirty |= edit_store_double(store, "内側タブ底辺幅", "truss_tab_width", "Extras", "Custom Features", "mm");
                dirty |= edit_store_double(store, "外周タブ底辺幅", "outer_tab_width", "Extras", "Custom Features", "mm");
                dirty |= edit_store_double(store, "外周タブ間隔", "outer_tab_interval", "Extras", "Custom Features", "mm");
                dirty |= edit_store_double(store, "タブ厚み Z", "tab_thickness", "Extras", "Custom Features", "mm");
                dirty |= edit_store_double(store, "タブ傾斜角 Z", "tab_angle_deg", "Extras", "Custom Features", "deg");
                dirty |= edit_store_double(store, "除外範囲 (ストリンガー)", "tab_exclusion_stringer", "Extras", "Custom Features", "mm");
                dirty |= edit_store_double(store, "除外範囲 (前縁・後縁)", "tab_exclusion_le_te", "Extras", "Custom Features", "mm");
            }
            if (UiCard _c("主桁 E字サポート"); _c) {
                dirty |= edit_store_double(store, "脚幅", "main_spar_support_w", "Extras", "Custom Features", "mm");
                dirty |= edit_store_double(store, "持ち上げ高さ", "main_spar_support_h", "Extras", "Custom Features", "mm");
                dirty |= edit_store_double(store, "折り取り厚み Z", "main_spar_support_thick", "Extras", "Custom Features", "mm");
            }
            if (UiCard _c("前/リアスパ タブ"); _c) {
                dirty |= edit_store_double(store, "ブリッジ余白", "spar_bridge_padding", "Extras", "Custom Features", "mm");
                dirty |= edit_store_double(store, "折り取り厚み Z", "spar_bridge_thickness", "Extras", "Custom Features", "mm");
            }
            ImGui::EndTabItem();
        }

        // ============================================================
        // 11. CNC (matches Python pyside_batch_mode.py)
        // ============================================================
        if (ImGui::BeginTabItem("CNC")) {
            if (UiCard _c("3軸 CNC CAM 設定"); _c) {
                dirty |= edit_store_double(store, "エンドミル径", "cam_tool_dia", "Extras", "Custom Features", "mm");
                dirty |= edit_store_double(store, "材料厚み", "cam_mat_thick", "Extras", "Custom Features", "mm");
                dirty |= edit_store_double(store, "退避高さ (Safe Z)", "cam_safe_z", "Extras", "Custom Features", "mm");
                dirty |= edit_store_double(store, "切削送り速度", "cam_feed_rate", "Extras", "Custom Features", "mm/m");
                dirty |= edit_store_double(store, "主軸回転数", "cam_spindle_speed", "Extras", "Custom Features", "RPM");
                dirty |= edit_store_double(store, "貫通余裕深さ", "cam_extra_depth", "Extras", "Custom Features", "mm");
                dirty |= edit_store_combo(store, "切削方向", "cam_milling_dir", "Extras", "Custom Features",
                                          {"Conventional (外周CW)", "Climb (外周CCW)"});
            }
            if (UiCard _c("ジグ CNC 切削設定"); _c) {
                dirty |= edit_store_double(store, "切込み深さ Stepdown", "jig_cam_stepdown", "Extras", "Custom Features", "mm");
                dirty |= edit_store_bool(store, "印字（マーキング彫刻）を行う", "jig_cam_marking_act", "Extras", "Custom Features");
                dirty |= edit_store_double(store, "マーキング彫刻深さ", "jig_cam_marking_depth", "Extras", "Custom Features", "mm");
                dirty |= edit_store_double(store, "マーキング送り速度", "jig_cam_marking_feed", "Extras", "Custom Features", "mm/m");
            }
            if (UiCard _c("出力パーツ選択 (リブ・ジグ)"); _c) {
                draw_part_selection_widget(cfg, store, export_sel.cnc_sel, "CNCSel", /*is_cnc=*/true);
            }
            ImGui::Spacing();
            ImGui::PushStyleColor(ImGuiCol_Button, ImVec4(0.80f, 0.42f, 0.08f, 1.0f));
            ImGui::PushStyleColor(ImGuiCol_ButtonHovered, ImVec4(0.92f, 0.52f, 0.14f, 1.0f));
            if (ImGui::Button("Gコード出力 (選択パーツ)", ImVec2(-1.0f, 28.0f))) {
                export_sel.req_export_gcode = true;
            }
            ImGui::PopStyleColor(2);
            ImGui::PushStyleColor(ImGuiCol_Button, ImVec4(0.14f, 0.42f, 0.78f, 1.0f));
            ImGui::PushStyleColor(ImGuiCol_ButtonHovered, ImVec4(0.20f, 0.52f, 0.90f, 1.0f));
            if (ImGui::Button("G-code Nester で並べる (選択パーツ)", ImVec2(-1.0f, 28.0f))) {
                export_sel.req_send_to_nester = true;
            }
            ImGui::PopStyleColor(2);
            ImGui::EndTabItem();
        }

        ImGui::EndTabBar();
    }
    return dirty;
}

bool draw_rib_list_table(const ProjectConfig& cfg, int& rib_index) {
    bool changed = false;
    int n = static_cast<int>(cfg.y_positions.size());
    if (n <= 0) return false;

    if (ImGui::BeginTable("RibListTbl", 4,
                          ImGuiTableFlags_Borders | ImGuiTableFlags_RowBg |
                          ImGuiTableFlags_ScrollY | ImGuiTableFlags_SizingStretchProp,
                          ImVec2(0.0f, 150.0f))) {
        ImGui::TableSetupScrollFreeze(0, 1);
        ImGui::TableSetupColumn("#", ImGuiTableColumnFlags_WidthFixed, 28.0f);
        ImGui::TableSetupColumn("Y (mm)", ImGuiTableColumnFlags_WidthStretch);
        ImGui::TableSetupColumn("Chord", ImGuiTableColumnFlags_WidthStretch);
        ImGui::TableSetupColumn("厚", ImGuiTableColumnFlags_WidthFixed, 38.0f);
        ImGui::TableHeadersRow();

        bool center = is_center_wing(cfg.wing_type);
        for (int i = 0; i < n; ++i) {
            double y = cfg.y_positions[static_cast<size_t>(i)];
            double t = center ? std::clamp(std::abs(y) / std::max(cfg.wing_span * 0.5, 1.0), 0.0, 1.0)
                              : std::clamp(y / std::max(cfg.wing_span, 1.0), 0.0, 1.0);
            double ch = cfg.chord_root * (1.0 - t) + cfg.chord_tip * t;
            double th = get_rib_thickness_at_index(cfg, i);

            ImGui::TableNextRow();
            ImGui::TableSetColumnIndex(0);
            char lbl[16];
            std::snprintf(lbl, sizeof(lbl), "%d", i);
            bool sel = (i == rib_index);
            if (ImGui::Selectable(lbl, sel, ImGuiSelectableFlags_SpanAllColumns)) {
                rib_index = i;
                changed = true;
            }
            ImGui::TableSetColumnIndex(1); ImGui::Text("%.1f", y);
            ImGui::TableSetColumnIndex(2); ImGui::Text("%.1f", ch);
            ImGui::TableSetColumnIndex(3); ImGui::Text("%.1f", th);
        }
        ImGui::EndTable();
    }
    return changed;
}

struct Viewport2DCam {
    double cx = 0.0;
    double cy = 0.0;
    double scale = 1.0;
    bool initialized = false;
    bool invert_y = true;  // true: world +Y is screen UP; false: world +Y is screen DOWN

    void fit(double bx0, double by0, double bx1, double by1, const ImVec2& sz, double pad_x = 0.86, double pad_y = 0.78) {
        cx = 0.5 * (bx0 + bx1);
        cy = 0.5 * (by0 + by1);
        scale = std::min((static_cast<double>(sz.x) * pad_x) / std::max(bx1 - bx0, 10.0),
                         (static_cast<double>(sz.y) * pad_y) / std::max(by1 - by0, 10.0));
        scale = std::clamp(scale, 0.02, 50.0);
        initialized = true;
    }

    ImVec2 to_scr(double wx, double wy, const ImVec2& p0, const ImVec2& sz) const {
        float sx = p0.x + static_cast<float>(0.5 * sz.x + (wx - cx) * scale);
        float sy = p0.y + static_cast<float>(0.5 * sz.y + (invert_y ? -(wy - cy) : (wy - cy)) * scale);
        return ImVec2(sx, sy);
    }

    Vec2 to_world(const ImVec2& sp, const ImVec2& p0, const ImVec2& sz) const {
        double wx = cx + (sp.x - p0.x - 0.5 * sz.x) / scale;
        double wy = cy + (invert_y ? -(sp.y - p0.y - 0.5 * sz.y) : (sp.y - p0.y - 0.5 * sz.y)) / scale;
        return {wx, wy};
    }

    bool handle_input(bool hovered, const ImVec2& p0, const ImVec2& sz) {
        if (!hovered) return false;
        ImGuiIO& io = ImGui::GetIO();
        if (std::abs(io.MouseWheel) > 0.0f) {
            Vec2 before = to_world(io.MousePos, p0, sz);
            double factor = (io.MouseWheel > 0.0f) ? 1.15 : (1.0 / 1.15);
            scale = std::clamp(scale * factor, 0.02, 50.0);
            Vec2 after = to_world(io.MousePos, p0, sz);
            cx += (before.x - after.x);
            cy += (before.y - after.y);
        }
        if (ImGui::IsMouseDragging(ImGuiMouseButton_Left) ||
            ImGui::IsMouseDragging(ImGuiMouseButton_Right) ||
            ImGui::IsMouseDragging(ImGuiMouseButton_Middle)) {
            cx -= io.MouseDelta.x / scale;
            cy += (invert_y ? 1.0 : -1.0) * (io.MouseDelta.y / scale);
        }
        if (ImGui::IsMouseDoubleClicked(ImGuiMouseButton_Left) ||
            (!io.WantTextInput && ImGui::IsKeyPressed(ImGuiKey_R))) {
            return true;  // request fit
        }
        return false;
    }
};

void draw_planform_viewport(const ProjectConfig& cfg, const ParamStore& store, int selected_rib_idx) {
    static Viewport2DCam cam{0.0, 0.0, 1.0, false, /*invert_y=*/false};
    static double last_span = -1.0;

    if (ImGui::SmallButton("フィット (R)##pf_fit")) cam.initialized = false;
    ImGui::SameLine();
    ImGui::TextDisabled("ドラッグ: 移動 | ホイール: 拡大・縮小 | ダブルクリック/R: フィット");

    ImVec2 p0 = ImGui::GetCursorScreenPos();
    ImVec2 sz = ImGui::GetContentRegionAvail();
    if (sz.x < 50.0f) sz.x = 50.0f;
    if (sz.y < 50.0f) sz.y = 50.0f;

    ImGui::InvisibleButton("planform_hit", sz,
                           ImGuiButtonFlags_MouseButtonLeft | ImGuiButtonFlags_MouseButtonRight | ImGuiButtonFlags_MouseButtonMiddle);
    bool hovered = ImGui::IsItemHovered();
    ImDrawList* dl = ImGui::GetWindowDrawList();
    dl->PushClipRect(p0, ImVec2(p0.x + sz.x, p0.y + sz.y), true);
    dl->AddRectFilled(p0, ImVec2(p0.x + sz.x, p0.y + sz.y), IM_COL32(20, 23, 28, 255));

    if (cfg.y_positions.empty()) {
        dl->PopClipRect();
        return;
    }

    // Planform coordinates: U = spanwise Y (horizontal), V = chordwise X relative to main spar (vertical, LE up)
    double y_min = cfg.y_positions.front();
    double y_max = cfg.y_positions.back();
    if (!is_center_wing(cfg.wing_type)) y_min = std::min(y_min, -cfg.joint_length);
    for (int j = 0; j < 2; ++j) {
        const auto& js = cfg.joint_sleeves[j];
        if (js.active && js.out_dia > 0.0 && std::abs(js.end - js.start) > 1e-3) {
            y_min = std::min(y_min, std::min(js.start, js.end));
            y_max = std::max(y_max, std::max(js.start, js.end));
        }
    }
    double max_ch = std::max(cfg.chord_root, cfg.chord_tip);

    if (!cam.initialized || std::abs(cfg.wing_span - last_span) > 1.0) {
        cam.fit(y_min, -max_ch * 0.4, y_max, max_ch * 0.8, sz, 0.88, 0.78);
        last_span = cfg.wing_span;
    }
    if (cam.handle_input(hovered, p0, sz)) {
        cam.fit(y_min, -max_ch * 0.4, y_max, max_ch * 0.8, sz, 0.88, 0.78);
    }

    auto to_scr = [&](double y_span, double x_rel_spar) -> ImVec2 {
        return cam.to_scr(y_span, x_rel_spar, p0, sz);
    };

    // Metric CAD Grid (auto-scaled major/minor lines + axis tick labels in mm)
    {
        double sc = std::max(cam.scale, 1e-6);
        double vis_u0 = cam.cx - (0.5 * sz.x) / sc;
        double vis_u1 = cam.cx + (0.5 * sz.x) / sc;
        double vis_v0 = cam.cy - (0.5 * sz.y) / sc;
        double vis_v1 = cam.cy + (0.5 * sz.y) / sc;

        static const double kSteps[] = {1.0, 2.0, 5.0, 10.0, 20.0, 50.0, 100.0, 200.0, 500.0, 1000.0, 2000.0};
        double major = 100.0;
        for (double st : kSteps) {
            if (st * sc >= 65.0) { major = st; break; }
            major = st;
        }
        double minor = major * 0.2;
        ImU32 col_minor = IM_COL32(255, 255, 255, 14);
        ImU32 col_major = IM_COL32(255, 255, 255, 34);
        ImU32 col_axis  = IM_COL32(140, 190, 255, 75);
        ImU32 col_lbl   = IM_COL32(175, 190, 210, 175);

        if (minor * sc >= 14.0) {
            for (double u = std::floor(vis_u0 / minor) * minor; u <= vis_u1; u += minor) {
                ImVec2 a = to_scr(u, vis_v0);
                dl->AddLine(ImVec2(a.x, p0.y), ImVec2(a.x, p0.y + sz.y), col_minor, 1.0f);
            }
            for (double v = std::floor(vis_v0 / minor) * minor; v <= vis_v1; v += minor) {
                ImVec2 a = to_scr(vis_u0, v);
                dl->AddLine(ImVec2(p0.x, a.y), ImVec2(p0.x + sz.x, a.y), col_minor, 1.0f);
            }
        }
        for (double u = std::floor(vis_u0 / major) * major; u <= vis_u1; u += major) {
            ImVec2 a = to_scr(u, vis_v0);
            bool is_zero = std::abs(u) < 1e-4;
            dl->AddLine(ImVec2(a.x, p0.y), ImVec2(a.x, p0.y + sz.y), is_zero ? col_axis : col_major, is_zero ? 1.4f : 1.0f);
            char tb[32];
            std::snprintf(tb, sizeof(tb), "Y%.0f", u);
            dl->AddText(ImVec2(a.x + 3.0f, p0.y + sz.y - 18.0f), col_lbl, tb);
        }
        for (double v = std::floor(vis_v0 / major) * major; v <= vis_v1; v += major) {
            ImVec2 a = to_scr(vis_u0, v);
            bool is_zero = std::abs(v) < 1e-4;
            dl->AddLine(ImVec2(p0.x, a.y), ImVec2(p0.x + sz.x, a.y), is_zero ? col_axis : col_major, is_zero ? 1.4f : 1.0f);
            char tb[32];
            std::snprintf(tb, sizeof(tb), "X%.0f", v);
            dl->AddText(ImVec2(p0.x + 6.0f, a.y + 2.0f), col_lbl, tb);
        }
    }

    bool center = is_center_wing(cfg.wing_type);
    auto chord_at = [&](double y) -> std::pair<double, double> {
        double t = center ? std::clamp(std::abs(y) / std::max(cfg.wing_span * 0.5, 1.0), 0.0, 1.0)
                          : std::clamp(y / std::max(cfg.wing_span, 1.0), 0.0, 1.0);
        double ch = cfg.chord_root * (1.0 - t) + cfg.chord_tip * t;
        double sp = cfg.spar_pos_root * (1.0 - t) + cfg.spar_pos_tip * t;
        double le = -ch * (sp / 100.0);
        double te = ch * (1.0 - sp / 100.0);
        return {le, te};
    };

    double y_wing_lo = cfg.y_positions.front();
    double y_wing_hi = cfg.y_positions.back();
    auto [le0, te0] = chord_at(y_wing_lo);
    auto [le1, te1] = chord_at(y_wing_hi);

    // Wing outline (LE / TE / Root / Tip)
    dl->AddLine(to_scr(y_wing_lo, le0), to_scr(y_wing_hi, le1), IM_COL32(75, 220, 165, 255), 2.2f);
    dl->AddLine(to_scr(y_wing_lo, te0), to_scr(y_wing_hi, te1), IM_COL32(75, 220, 165, 255), 2.2f);
    dl->AddLine(to_scr(y_wing_lo, le0), to_scr(y_wing_lo, te0), IM_COL32(75, 220, 165, 200), 1.6f);
    dl->AddLine(to_scr(y_wing_hi, le1), to_scr(y_wing_hi, te1), IM_COL32(75, 220, 165, 200), 1.6f);

    // Main Spar (X=0, including joint_length)
    auto [d0, _dv0] = get_main_spar_dia_at_y(cfg, y_wing_lo);
    auto [d1, _dv1] = get_main_spar_dia_at_y(cfg, y_wing_hi);
    double y_spar_lo = center ? y_wing_lo : std::min(y_wing_lo, -cfg.joint_length);
    dl->AddQuadFilled(to_scr(y_spar_lo, -d0 * 0.5), to_scr(y_wing_hi, -d1 * 0.5),
                      to_scr(y_wing_hi, d1 * 0.5), to_scr(y_spar_lo, d0 * 0.5),
                      IM_COL32(190, 65, 75, 160));
    dl->AddLine(to_scr(y_spar_lo, 0.0), to_scr(y_wing_hi, 0.0), IM_COL32(255, 100, 110, 240), 1.5f);

    // Joint Sleeves (js1, js2): outer cloth (t2) + trimmed end plates (t1) + yellow urethane foam core
    {
        auto jchk_pf = check_joint_dihedral_protrusion(cfg);
        auto draw_js_2d = [&](int j, double ys, double ye, const JointSleeveSpec& js, bool warn_red) {
            double L = ye - ys;
            if (L < 1e-3 || js.out_dia <= 0.0) return;
            double r_out = js.out_dia * 0.5;
            double t2 = std::clamp(js.t2, 0.0, r_out * 0.5);
            double r_mid = std::max(1.0, r_out - t2);
            double t1 = std::clamp(js.t1, 0.0, L * 0.5);

            // Outer cloth envelope
            ImVec2 o0 = to_scr(ys, -r_out), o1 = to_scr(ye, -r_out), o2 = to_scr(ye, r_out), o3 = to_scr(ys, r_out);
            if (js.type == "Carbon Cylinder") {
                dl->AddQuadFilled(o0, o1, o2, o3, IM_COL32(75, 85, 105, 155));
            } else {
                // Outer cloth fill (dark gray)
                dl->AddQuadFilled(o0, o1, o2, o3, IM_COL32(65, 72, 86, 175));
                // Urethane foam core (yellow) between end plates [ys+t1 .. ye-t1] inside r_mid
                if (ye - ys > 2.0 * t1 + 0.05) {
                    dl->AddQuadFilled(to_scr(ys + t1, -r_mid), to_scr(ye - t1, -r_mid),
                                      to_scr(ye - t1,  r_mid), to_scr(ys + t1,  r_mid),
                                      IM_COL32(245, 210, 55, 170));
                }
                // End plates (thickness t1, trimmed by cloth thickness t2 to r_mid)
                if (t1 > 0.01) {
                    ImU32 plate_col = IM_COL32(150, 165, 185, 220);
                    dl->AddQuadFilled(to_scr(ys, -r_mid), to_scr(ys + t1, -r_mid),
                                      to_scr(ys + t1, r_mid), to_scr(ys, r_mid), plate_col);
                    dl->AddQuadFilled(to_scr(ye - t1, -r_mid), to_scr(ye, -r_mid),
                                      to_scr(ye, r_mid), to_scr(ye - t1, r_mid), plate_col);
                }
            }
            ImU32 border = warn_red ? IM_COL32(255, 65, 65, 255) : IM_COL32(235, 200, 55, 235);
            dl->AddQuad(o0, o1, o2, o3, border, warn_red ? 2.4f : 1.6f);
            ImVec2 lbl_pos = to_scr(0.5 * (ys + ye), -r_out);
            char lbl[32];
            std::snprintf(lbl, sizeof(lbl), "JS%d (D%.0f)", j + 1, js.out_dia);
            dl->AddText(ImVec2(lbl_pos.x - 26.0f, lbl_pos.y - 16.0f), border, lbl);
        };
        for (int j = 0; j < 2; ++j) {
            const auto& js = cfg.joint_sleeves[j];
            if (!js.active || js.out_dia <= 0.0 || std::abs(js.end - js.start) < 1e-3) continue;
            double ys = std::min(js.start, js.end);
            double ye = std::max(js.start, js.end);
            draw_js_2d(j, ys, ye, js, jchk_pf.sleeve_protrudes[j]);
            if (center && ys >= 0.0 && ye > 0.0) {
                draw_js_2d(j, -ye, -ys, js, false);
            }
        }
    }
    if (!center && cfg.joint_length > 1e-3 && std::abs(cfg.joint_dihedral_deg) > 1e-3) {
        ImVec2 j0 = to_scr(0.0, -d0 * 0.65);
        ImVec2 j1 = to_scr(0.0,  d0 * 0.65);
        dl->AddLine(j0, j1, IM_COL32(250, 204, 21, 240), 2.0f);
        char jb[64];
        std::snprintf(jb, sizeof(jb), "途中上反角 %.2f° (スリーブ)", cfg.joint_dihedral_deg);
        dl->AddText(ImVec2(j0.x - 140.0f, j0.y - 18.0f), IM_COL32(250, 204, 21, 240), jb);
    }
    {
        auto jchk = check_joint_dihedral_protrusion(cfg);
        if (jchk.has_protrusion) {
            float wy = p0.y + 10.0f;
            float bh = 10.0f + static_cast<float>(jchk.warnings.size()) * 18.0f;
            dl->AddRectFilled(ImVec2(p0.x + 10.0f, wy),
                              ImVec2(std::min(p0.x + sz.x - 10.0f, p0.x + 620.0f), wy + bh),
                              IM_COL32(140, 24, 24, 225), 5.0f);
            dl->AddRect(ImVec2(p0.x + 10.0f, wy),
                        ImVec2(std::min(p0.x + sz.x - 10.0f, p0.x + 620.0f), wy + bh),
                        IM_COL32(255, 90, 90, 255), 5.0f, 0, 1.5f);
            for (size_t wi = 0; wi < jchk.warnings.size(); ++wi) {
                dl->AddText(ImVec2(p0.x + 18.0f, wy + 5.0f + static_cast<float>(wi) * 18.0f),
                            IM_COL32(255, 235, 235, 255),
                            ("[!] " + jchk.warnings[wi]).c_str());
            }
        }
    }

    // Helper: interpolated rear spar chordwise X (relative to main spar, rotated by -base_aoa)
    double s_rad = -cfg.base_aoa * 3.14159265358979323846 / 180.0;
    double cos_s = std::cos(s_rad), sin_s = std::sin(s_rad);
    double rear_dx0 = cfg.rear_spar_dx_root.value_or(0.0);
    double rear_dx1 = cfg.rear_spar_dx_tip.value_or(rear_dx0);
    double rear_dy0 = cfg.rear_spar_dy_root.value_or(0.0);
    double rear_dy1 = cfg.rear_spar_dy_tip.value_or(rear_dy0);
    double half_span = std::max(center ? (cfg.wing_span * 0.5) : cfg.wing_span, 1.0);
    bool cutoff_act = cfg.rear_spar_cutoff_act && (cfg.rear_spar_cutoff_start < cfg.rear_spar_main_conn);
    double y_cut_start = cfg.rear_spar_cutoff_start;
    double y_cut_conn = cfg.rear_spar_main_conn;

    auto rear_x_raw_at_y = [&](double y) -> double {
        double t = std::clamp(std::abs(y) / half_span, 0.0, 1.0);
        double rdx = rear_dx0 * (1.0 - t) + rear_dx1 * t;
        double rdy = rear_dy0 * (1.0 - t) + rear_dy1 * t;
        return rdx * cos_s - rdy * sin_s;
    };
    auto rear_x_at_y = [&](double y) -> double {
        if (cutoff_act && std::abs(y) > y_cut_start) {
            double x_co = rear_x_raw_at_y(y_cut_start);
            double sgn = (x_co < 0.0) ? -1.0 : 1.0;
            double r_cn = get_main_spar_dia_at_y(cfg, y_cut_conn).first * 0.5;
            double tc = std::clamp((std::abs(y) - y_cut_start) / std::max(y_cut_conn - y_cut_start, 1e-6), 0.0, 1.0);
            return x_co * (1.0 - tc) + (sgn * r_cn) * tc;
        }
        return rear_x_raw_at_y(y);
    };

    auto draw_pipe_2d = [&](double y0_p, double x0_p, double y1_p, double x1_p, double half_w,
                            ImU32 fill_col, ImU32 border_col, ImU32 line_col) {
        double dy = y1_p - y0_p;
        double dx = x1_p - x0_p;
        double L = std::hypot(dy, dx);
        if (L < 1e-3) return;
        double ny = -dx / L * half_w;
        double nx =  dy / L * half_w;
        ImVec2 q0 = to_scr(y0_p - ny, x0_p - nx);
        ImVec2 q1 = to_scr(y1_p - ny, x1_p - nx);
        ImVec2 q2 = to_scr(y1_p + ny, x1_p + nx);
        ImVec2 q3 = to_scr(y0_p + ny, x0_p + nx);
        dl->AddQuadFilled(q0, q1, q2, q3, fill_col);
        dl->AddQuad(q0, q1, q2, q3, border_col, 1.3f);
        dl->AddLine(to_scr(y0_p, x0_p), to_scr(y1_p, x1_p), line_col, 1.1f);
    };

    // Rear Spar (+ Cutoff Diagonal Rear Spar Connector)
    double r_rear = (cfg.rear_spar_dia > 0.0) ? (cfg.rear_spar_dia * 0.5) : 0.0;
    if (cfg.rear_spar_dia > 0.0 && (std::abs(rear_dx0) > 1.0 || std::abs(rear_dx1) > 1.0)) {
        if (cutoff_act) {
            if (center) {
                double y_rs_lo = std::max(y_wing_lo, -y_cut_start);
                double y_rs_hi = std::min(y_wing_hi,  y_cut_start);
                if (y_rs_hi > y_rs_lo + 1e-3) {
                    draw_pipe_2d(y_rs_lo, rear_x_raw_at_y(y_rs_lo), y_rs_hi, rear_x_raw_at_y(y_rs_hi),
                                 r_rear, IM_COL32(239, 68, 68, 70), IM_COL32(255, 165, 55, 240), IM_COL32(255, 165, 55, 220));
                }
                double x_co = rear_x_raw_at_y(y_cut_start);
                double sgn = (x_co < 0.0) ? -1.0 : 1.0;
                double r_cn = get_main_spar_dia_at_y(cfg, y_cut_conn).first * 0.5;
                for (double side : {1.0, -1.0}) {
                    draw_pipe_2d(side * y_cut_start, x_co, side * y_cut_conn, sgn * r_cn,
                                 r_rear, IM_COL32(249, 115, 22, 95), IM_COL32(234, 88, 12, 240), IM_COL32(249, 115, 22, 220));
                }
            } else {
                double y_rs_hi = std::min(y_wing_hi, y_cut_start);
                if (y_rs_hi > y_wing_lo + 1e-3) {
                    draw_pipe_2d(y_wing_lo, rear_x_raw_at_y(y_wing_lo), y_rs_hi, rear_x_raw_at_y(y_rs_hi),
                                 r_rear, IM_COL32(239, 68, 68, 70), IM_COL32(255, 165, 55, 240), IM_COL32(255, 165, 55, 220));
                }
                double x_co = rear_x_raw_at_y(y_cut_start);
                double sgn = (x_co < 0.0) ? -1.0 : 1.0;
                double r_cn = get_main_spar_dia_at_y(cfg, y_cut_conn).first * 0.5;
                draw_pipe_2d(y_cut_start, x_co, y_cut_conn, sgn * r_cn,
                             r_rear, IM_COL32(249, 115, 22, 95), IM_COL32(234, 88, 12, 240), IM_COL32(249, 115, 22, 220));
            }
        } else {
            draw_pipe_2d(y_wing_lo, rear_x_raw_at_y(y_wing_lo), y_wing_hi, rear_x_raw_at_y(y_wing_hi),
                         r_rear, IM_COL32(239, 68, 68, 70), IM_COL32(255, 165, 55, 240), IM_COL32(255, 165, 55, 220));
        }
    }

    // Front alignment spars (1 & 2)
    double f_dx0 = cfg.front_spar_dx_root.value_or(0.0);
    double f_dx1 = cfg.front_spar_dx_tip.value_or(f_dx0);
    double f_dy0 = cfg.front_spar_dy_root.value_or(0.0);
    double f_dy1 = cfg.front_spar_dy_tip.value_or(f_dy0);
    if (cfg.front_spar_dia > 0.0 && (std::abs(f_dx0) > 1.0 || std::abs(f_dx1) > 1.0)) {
        double fx0 = f_dx0 * cos_s - f_dy0 * sin_s;
        double fx1 = f_dx1 * cos_s - f_dy1 * sin_s;
        dl->AddLine(to_scr(y_wing_lo, fx0), to_scr(y_wing_hi, fx1), IM_COL32(16, 185, 129, 230), 2.0f);
    }
    double f2_dx0 = cfg.front_spar2_dx_root.value_or(0.0);
    double f2_dx1 = cfg.front_spar2_dx_tip.value_or(f2_dx0);
    double f2_dy0 = cfg.front_spar2_dy_root.value_or(0.0);
    double f2_dy1 = cfg.front_spar2_dy_tip.value_or(f2_dy0);
    if (cfg.front_spar2_dia > 0.0 && (std::abs(f2_dx0) > 1.0 || std::abs(f2_dx1) > 1.0)) {
        double f2x0 = f2_dx0 * cos_s - f2_dy0 * sin_s;
        double f2x1 = f2_dx1 * cos_s - f2_dy1 * sin_s;
        dl->AddLine(to_scr(y_wing_lo, f2x0), to_scr(y_wing_hi, f2x1), IM_COL32(34, 211, 238, 220), 2.0f);
    }

    // Diagonal Spars (斜めコネクタ: matches Python ui/pyside_batch_mode.py L5685-5706)
    double r_diag = (cfg.rear_spar_dia > 0.0 ? cfg.rear_spar_dia : 13.4) * 0.5;
    for (const auto& ds : get_effective_diag_spars(cfg)) {
        double x_r_pos = rear_x_at_y(ds.y_rear);
        double sgn_r = (x_r_pos < 0.0) ? -1.0 : 1.0;
        double r_main_d = get_main_spar_dia_at_y(cfg, ds.y_main).first * 0.5;
        double x_start = sgn_r * r_main_d;
        double x_end = x_r_pos - sgn_r * (r_rear - r_diag);
        draw_pipe_2d(ds.y_main, x_start, ds.y_rear, x_end, r_diag,
                     IM_COL32(139, 92, 246, 110), IM_COL32(124, 58, 237, 245), IM_COL32(167, 139, 250, 230));
    }

    // Connectors (コネクタ 1~4: matches Python ui/pyside_batch_mode.py L5708-5731)
    double r_conn = (cfg.rear_spar_dia > 0.0 ? cfg.rear_spar_dia : 13.4) * 0.5;
    for (const auto& ec : get_effective_connectors(cfg)) {
        std::vector<double> sub_ys;
        if (!ec.type.empty() && (ec.type[0] == 'V' || ec.type[0] == 'v')) {
            if (ec.is_neg_side) sub_ys = {ec.y + r_conn, ec.y - r_conn};
            else                sub_ys = {ec.y - r_conn, ec.y + r_conn};
        } else {
            sub_ys = {ec.y};
        }
        for (double sy : sub_ys) {
            double x_rear_c = rear_x_at_y(sy);
            double sgn_c = (x_rear_c < 0.0) ? -1.0 : 1.0;
            double r_main_c = get_main_spar_dia_at_y(cfg, sy).first * 0.5;
            double x_ms_surf = sgn_c * r_main_c;
            double x_rs_surf = x_rear_c - sgn_c * r_rear;
            ImVec2 q0 = to_scr(sy - r_conn, x_ms_surf);
            ImVec2 q1 = to_scr(sy + r_conn, x_ms_surf);
            ImVec2 q2 = to_scr(sy + r_conn, x_rs_surf);
            ImVec2 q3 = to_scr(sy - r_conn, x_rs_surf);
            dl->AddQuadFilled(q0, q1, q2, q3, IM_COL32(6, 182, 212, 115));
            dl->AddQuad(q0, q1, q2, q3, IM_COL32(8, 145, 178, 245), 1.4f);
            dl->AddLine(to_scr(sy, x_ms_surf), to_scr(sy, x_rs_surf), IM_COL32(34, 211, 238, 230), 1.2f);
        }
    }

    // X-Brace diagonal wires
    for (const auto& z : get_effective_xb_zones(cfg)) {
        double r_x_s = rear_x_at_y(z.start);
        double r_x_e = rear_x_at_y(z.end);
        dl->AddLine(to_scr(z.start - z.offset, 0.0), to_scr(z.end, r_x_e), IM_COL32(255, 235, 70, 210), 1.6f);
        dl->AddLine(to_scr(z.end + z.offset, 0.0), to_scr(z.start, r_x_s), IM_COL32(255, 235, 70, 210), 1.6f);
    }

    // Ribs (rendered with actual extrude thickness [ys, ye])
    int total_ribs_pf = static_cast<int>(cfg.y_positions.size());
    for (size_t i = 0; i < cfg.y_positions.size(); ++i) {
        double y = cfg.y_positions[i];
        double thick = get_rib_thickness_at_index(cfg, static_cast<int>(i));
        auto [ys, ye] = get_rib_extrude_range(y, static_cast<int>(i), total_ribs_pf, thick,
                                              cfg.rib_extrude_align, cfg.wing_type);
        auto [le_s, te_s] = chord_at(ys);
        auto [le_e, te_e] = chord_at(ye);
        bool sel = (static_cast<int>(i) == selected_rib_idx);
        ImU32 fill_col = sel ? IM_COL32(255, 225, 70, 175) : IM_COL32(100, 175, 245, 115);
        ImU32 edge_col = sel ? IM_COL32(255, 235, 90, 255) : IM_COL32(120, 185, 245, 220);

        ImVec2 q0 = to_scr(ys, le_s);
        ImVec2 q1 = to_scr(ye, le_e);
        ImVec2 q2 = to_scr(ye, te_e);
        ImVec2 q3 = to_scr(ys, te_s);
        if (std::abs(q1.x - q0.x) >= 1.2f) {
            dl->AddQuadFilled(q0, q1, q2, q3, fill_col);
            dl->AddQuad(q0, q1, q2, q3, edge_col, sel ? 1.8f : 1.0f);
        } else {
            auto [le, te] = chord_at(y);
            dl->AddLine(to_scr(y, le), to_scr(y, te), edge_col, sel ? 3.0f : 1.4f);
        }

        char buf[32];
        std::snprintf(buf, sizeof(buf), "R%zu", i);
        ImVec2 tp = to_scr(0.5 * (ys + ye), std::min(le_s, le_e));
        dl->AddText(ImVec2(tp.x - 8.0f, tp.y - 18.0f), edge_col, buf);
    }

    // Jig stations
    for (double jy : parse_csv_y(store.get_str("jig_y_positions", ""))) {
        auto [le, te] = chord_at(jy);
        dl->AddLine(to_scr(jy, le - 40.0), to_scr(jy, te + 40.0), IM_COL32(240, 110, 195, 200), 1.8f);
        ImVec2 bp = to_scr(jy, te + 45.0);
        char buf[32];
        std::snprintf(buf, sizeof(buf), "J%.0f", jy);
        dl->AddText(ImVec2(bp.x - 14.0f, bp.y), IM_COL32(240, 110, 195, 230), buf);
    }

    // HUD
    dl->AddRectFilled(ImVec2(p0.x + 10, p0.y + 10), ImVec2(p0.x + 710, p0.y + 34), IM_COL32(15, 17, 22, 200), 4.0f);
    dl->AddText(ImVec2(p0.x + 18, p0.y + 15), IM_COL32(220, 230, 245, 240),
                "2D 平面図 | 緑:翼外形  赤:主桁  橙:リアスパ  水:コネクタ  紫:斜めコネクタ  黄:Xブレース  桃:ジグ");

    dl->PopClipRect();
}

bool draw_jig_viewport(const std::vector<JigResult>& jigs, int& selected_jig_idx, ParamStore& store) {
    bool split_mode = store.get_bool("jig_split_mode", true);
    bool toggled = false;
    if (ImGui::Checkbox("分割ジグモード (ベース+足+支持部)", &split_mode)) {
        store.set_bool("jig_split_mode", split_mode, "ジグ", "ジグ設定");
        toggled = true;
    }
    if (jigs.empty()) {
        ImGui::TextDisabled("ジグ Y 位置 (jig_y_positions) が設定されていません。");
        return toggled;
    }
    selected_jig_idx = std::clamp(selected_jig_idx, 0, static_cast<int>(jigs.size()) - 1);

    static Viewport2DCam jig_cam{0.0, 0.0, 1.0, false, /*invert_y=*/true};
    static int last_jig_idx = -1;
    static bool last_split_mode = true;

    if (toggled || last_split_mode != split_mode) {
        jig_cam.initialized = false;
        last_split_mode = split_mode;
    }
    ImGui::SameLine();
    if (ImGui::SmallButton("フィット (R)##jig_fit")) jig_cam.initialized = false;

    for (size_t i = 0; i < jigs.size(); ++i) {
        ImGui::SameLine();
        char b[64];
        std::snprintf(b, sizeof(b), "Jig %zu (Y=%.0f)##jbtn%zu", i, jigs[i].y_pos, i);
        bool sel = (static_cast<int>(i) == selected_jig_idx);
        if (sel) ImGui::PushStyleColor(ImGuiCol_Button, ImVec4(0.28f, 0.56f, 0.84f, 1.0f));
        if (ImGui::Button(b)) {
            if (selected_jig_idx != static_cast<int>(i)) jig_cam.initialized = false;
            selected_jig_idx = static_cast<int>(i);
        }
        if (sel) ImGui::PopStyleColor();
    }

    const auto& j = jigs[static_cast<size_t>(selected_jig_idx)];
    ImVec2 p0 = ImGui::GetCursorScreenPos();
    ImVec2 sz = ImGui::GetContentRegionAvail();
    if (sz.x < 50.0f) sz.x = 50.0f;
    if (sz.y < 50.0f) sz.y = 50.0f;

    ImGui::InvisibleButton("jig_hit", sz,
                           ImGuiButtonFlags_MouseButtonLeft | ImGuiButtonFlags_MouseButtonRight | ImGuiButtonFlags_MouseButtonMiddle);
    bool hovered = ImGui::IsItemHovered();
    ImDrawList* dl = ImGui::GetWindowDrawList();
    dl->PushClipRect(p0, ImVec2(p0.x + sz.x, p0.y + sz.y), true);
    dl->AddRectFilled(p0, ImVec2(p0.x + sz.x, p0.y + sz.y), IM_COL32(20, 23, 28, 255));

    if (!j.outline.empty()) {
        double x0, y0, x1, y1;
        poly_bounds(j.outline, x0, y0, x1, y1);
        auto expand_b = [&](const Poly2D& poly) {
            if (poly.empty()) return;
            double ax0, ay0, ax1, ay1;
            poly_bounds(poly, ax0, ay0, ax1, ay1);
            x0 = std::min(x0, ax0); y0 = std::min(y0, ay0);
            x1 = std::max(x1, ax1); y1 = std::max(y1, ay1);
        };
        expand_b(j.ref_airfoil);
        if (j.is_split) {
            expand_b(j.split.foot1_assembled);
            expand_b(j.split.foot2_assembled);
            for (const auto& s : j.split.supports) expand_b(s.outline);
        }

        if (!jig_cam.initialized || last_jig_idx != selected_jig_idx) {
            jig_cam.fit(x0, y0, x1, y1, sz, 0.88, 0.78);
            last_jig_idx = selected_jig_idx;
        }
        if (jig_cam.handle_input(hovered, p0, sz)) {
            jig_cam.fit(x0, y0, x1, y1, sz, 0.88, 0.78);
        }
        double scale = jig_cam.scale;

        auto to_pt = [&](double wx, double wy) -> ImVec2 {
            return jig_cam.to_scr(wx, wy, p0, sz);
        };
        auto draw_p = [&](const Poly2D& poly, ImU32 col, float th, bool closed) {
            if (poly.size() < 2) return;
            std::vector<ImVec2> pts;
            pts.reserve(poly.size());
            for (const auto& pt : poly) pts.push_back(to_pt(pt.x, pt.y));
            dl->AddPolyline(pts.data(), static_cast<int>(pts.size()), col,
                            closed ? ImDrawFlags_Closed : ImDrawFlags_None, th);
        };

        // Reference airfoil & spars
        if (!j.ref_airfoil.empty()) draw_p(j.ref_airfoil, IM_COL32(80, 200, 230, 140), 1.2f, true);
        for (const auto& rh : j.ref_holes) draw_p(rh, IM_COL32(255, 110, 110, 190), 1.4f, true);

        if (j.is_split) {
            // Base plate + 42 bolt holes
            draw_p(j.split.base_plate, IM_COL32(75, 220, 165, 240), 2.0f, true);
            for (const auto& h : j.split.base_holes) {
                dl->AddCircle(to_pt(h.x, h.y), std::max(1.8f, static_cast<float>(h.r * scale)),
                              IM_COL32(140, 180, 200, 180), 12, 1.1f);
            }
            // Assembled jig feet cross-sections
            draw_p(j.split.foot1_assembled, IM_COL32(90, 155, 255, 230), 2.0f, true);
            draw_p(j.split.foot2_assembled, IM_COL32(90, 155, 255, 230), 2.0f, true);

            // Individual supports (F, M, R, TE) + matched 4 bolt holes + stroke engravings
            const ImU32 sup_cols[] = {
                IM_COL32(245, 115, 205, 255),
                IM_COL32(255, 165, 60, 255),
                IM_COL32(255, 225, 80, 255),
                IM_COL32(180, 130, 255, 255),
            };
            for (size_t k = 0; k < j.split.supports.size(); ++k) {
                const auto& sup = j.split.supports[k];
                ImU32 sc = sup_cols[k % 4];
                draw_p(sup.outline, sc, 2.2f, true);
                for (const auto& bh : sup.bolt_holes) {
                    dl->AddCircleFilled(to_pt(bh.x, bh.y), std::max(2.2f, static_cast<float>(bh.r * scale)),
                                        IM_COL32(255, 235, 95, 230), 12);
                }
                for (const auto& st : sup.engravings) draw_p(st, IM_COL32(245, 248, 255, 240), 1.3f, false);
            }

            char hud[192];
            std::snprintf(hud, sizeof(hud), "分割ジグ: %s | ベース穴: %zu個 | 支持部: %zu個 (F/M/R/TE) | 足2枚",
                          j.label.c_str(), j.split.base_holes.size(), j.split.supports.size());
            dl->AddRectFilled(ImVec2(p0.x + 10, p0.y + 10), ImVec2(p0.x + 620, p0.y + 34), IM_COL32(15, 17, 22, 200), 4.0f);
            dl->AddText(ImVec2(p0.x + 18, p0.y + 15), IM_COL32(220, 230, 245, 240), hud);
        } else {
            draw_p(j.outline, IM_COL32(245, 115, 205, 255), 2.2f, true);
            for (const auto& st : j.engravings) draw_p(st, IM_COL32(245, 248, 255, 240), 1.5f, false);
            char hud[160];
            std::snprintf(hud, sizeof(hud), "一体ジグ: %s | 面積: %.0f mm^2", j.label.c_str(), poly_area(j.outline));
            dl->AddRectFilled(ImVec2(p0.x + 10, p0.y + 10), ImVec2(p0.x + 420, p0.y + 34), IM_COL32(15, 17, 22, 200), 4.0f);
            dl->AddText(ImVec2(p0.x + 18, p0.y + 15), IM_COL32(220, 230, 245, 240), hud);
        }
    }

    dl->PopClipRect();
    return toggled;
}

bool draw_weight_viewport(const WeightSummary& ws, const ProjectConfig& cfg,
                          WeightMaterialProps& mprops, std::string& status_msg) {
    bool changed = false;
    ImVec2 avail = ImGui::GetContentRegionAvail();
    float left_w = std::min(370.0f, avail.x * 0.36f);

    // Left: All 16 editable material density / weight parameters + preset load/save + CSV export
    ImGui::BeginChild("##WeightMatLeft", ImVec2(left_w, avail.y), true);
    ImGui::TextColored(ImVec4(0.35f, 0.85f, 0.70f, 1.0f), "材料密度・重量パラメータ設定");
    if (ImGui::SmallButton("weight.json 読込...")) {
        if (auto p = open_file_dialog("重量プリセット JSON を開く", "JSON Files", "*.json")) {
            if (load_weight_preset_json(*p, mprops)) {
                status_msg = "重量プリセット読込: " + *p;
                changed = true;
            }
        }
    }
    ImGui::SameLine();
    if (ImGui::SmallButton("保存...")) {
        if (auto p = save_file_dialog("重量プリセット JSON を保存", "weight_preset.json", "JSON Files", "*.json")) {
            status_msg = save_weight_preset_json(*p, mprops) ? ("重量プリセット保存: " + *p) : "保存失敗";
        }
    }
    ImGui::Separator();

    auto spin_d = [&](const char* lbl, double& v, float /*step*/, double mn, double mx, const char* fmt) {
        double val = v;
        ImGui::SetNextItemWidth(110.0f);
        if (ImGui::InputDouble(lbl, &val, 0.0, 0.0, fmt)) {
            v = std::clamp(val, mn, mx);
            changed = true;
        }
    };

    if (UiCard _c("フォーム・プランク材"); _c) {
        spin_d("フォーム密度 (g/cm3)", mprops.foam_volume_density, 0.001f, 0.005, 0.5, "%.3f");
        spin_d("溶融スキン (g/m2)", mprops.foam_skin_area_density, 1.0f, 0.0, 500.0, "%.1f");
        spin_d("シートプランク (g/cm3)", mprops.sheet_plank_volume_density, 0.002f, 0.005, 1.0, "%.3f");
    }
    if (UiCard _c("主桁・カーボンパイプ"); _c) {
        int mode_i = mprops.main_spar_use_linear ? 1 : 0;
        const char* modes[] = {"固定重量 (g)", "線密度計算 (g/m)"};
        ImGui::SetNextItemWidth(150.0f);
        if (ImGui::Combo("主桁モード", &mode_i, modes, 2)) {
            mprops.main_spar_use_linear = (mode_i == 1);
            changed = true;
        }
        if (!mprops.main_spar_use_linear) {
            spin_d("主桁固定重量 (g)", mprops.main_spar_weight_g, 5.0f, 0.0, 15000.0, "%.1f");
        } else {
            spin_d("主桁線密度 (g/m)", mprops.main_spar_linear_density, 2.0f, 0.0, 1500.0, "%.1f");
        }
        spin_d("C-パイプ密度 (g/cm3)", mprops.carbon_tube_volume_density, 0.05f, 0.1, 5.0, "%.2f");
        spin_d("ストリンガー (g/cm3)", mprops.stringer_volume_density, 0.02f, 0.05, 3.0, "%.2f");
        spin_d("Xブレース (g/m)", mprops.xbrace_linear_density, 0.1f, 0.0, 50.0, "%.2f");
    }
    if (UiCard _c("カーボンリブ・キャップ"); _c) {
        spin_d("C-リブ面密度 (g/m2)", mprops.carbon_rib_area_density, 5.0f, 0.0, 2000.0, "%.1f");
        spin_d("C-リブ接着剤 (g/m2)", mprops.carbon_rib_adhesive_density, 2.0f, 0.0, 500.0, "%.1f");
        spin_d("C-キャップ面密度", mprops.carbon_cap_area_density, 5.0f, 0.0, 2000.0, "%.1f");
        spin_d("C-キャップ接着剤", mprops.carbon_cap_adhesive_density, 2.0f, 0.0, 500.0, "%.1f");
    }
    if (UiCard _c("フィルム・バルサ・テープ"); _c) {
        spin_d("フィルム (g/m2)", mprops.film_area_density, 1.0f, 0.0, 200.0, "%.1f");
        spin_d("後縁バルサ (g/cm3)", mprops.te_balsa_volume_density, 0.01f, 0.01, 2.0, "%.2f");
        spin_d("両面テープ (g/m)", mprops.tape_linear_density, 0.2f, 0.0, 50.0, "%.1f");
    }

    ImGui::Separator();
    if (ImGui::Button("重量内訳 CSV を出力...", ImVec2(-1.0f, 0.0f))) {
        std::string def = (cfg.wing_name.empty() ? "wing" : cfg.wing_name) + "_weight.csv";
        if (auto p = save_file_dialog("重量レポート CSV を保存", def, "CSV Files", "*.csv")) {
            status_msg = export_weight_csv(*p, ws) ? ("重量 CSV 保存: " + *p) : "CSV 出力失敗";
        }
    }
    if (ImGui::Button("ステーション諸元 CSV を出力...", ImVec2(-1.0f, 0.0f))) {
        std::string def = (cfg.wing_name.empty() ? "wing" : cfg.wing_name) + "_station_specs.csv";
        if (auto p = save_file_dialog("ステーション諸元 CSV を保存", def, "CSV Files", "*.csv")) {
            status_msg = export_station_specs_csv(*p, ws.stations) ? ("諸元 CSV 保存: " + *p) : "CSV 出力失敗";
        }
    }
    ImGui::EndChild();

    ImGui::SameLine();

    // Right: KPI Summary + Weight Breakdown + Station Specs Table
    ImGui::BeginChild("##WeightRight", ImVec2(0.0f, avail.y), true);
    const auto& pal = ui_palette();
    ImGui::TextColored(pal.accent,
                       "翼重量・重心・ステーション諸元サマリー (%s)", cfg.wing_name.c_str());
    ImGui::Separator();

    float kpi_avail = ImGui::GetContentRegionAvail().x;
    float kpi_w = std::max(120.0f, (kpi_avail - 24.0f) * 0.25f);
    char v1[64], s1[64], v2[64], s2[64], v3[64], s3[64], v4[64], s4[64];
    std::snprintf(v1, sizeof(v1), "%.1f g", ws.total_weight_g);
    std::snprintf(s1, sizeof(s1), "%.3f kg", ws.total_weight_g * 0.001);
    std::snprintf(v2, sizeof(v2), "X=%.1f mm", ws.cg_x_mm);
    std::snprintf(s2, sizeof(s2), "Y=%.1f mm", ws.cg_y_mm);
    std::snprintf(v3, sizeof(v3), "%.3f m²", ws.wing_area_m2);
    std::snprintf(s3, sizeof(s3), "%.0f g/m²", ws.wing_loading_g_m2);
    std::snprintf(v4, sizeof(v4), "AR %.2f", ws.aspect_ratio);
    std::snprintf(s4, sizeof(s4), "平均弦 %.0f mm", ws.mean_chord_mm);

    draw_kpi_card("総重量 (推定)", v1, s1, pal.warning, kpi_w); ImGui::SameLine();
    draw_kpi_card("重心位置 (主桁基準)", v2, s2, pal.accent, kpi_w); ImGui::SameLine();
    draw_kpi_card("翼面積 / 翼面荷重", v3, s3, pal.success, kpi_w); ImGui::SameLine();
    draw_kpi_card("アスペクト比", v4, s4, ImVec4(0.66f, 0.55f, 0.98f, 1.0f), kpi_w);
    ImGui::Spacing();

    float top_h = std::max(180.0f, (avail.y - 110.0f) * 0.48f);
    if (ImGui::BeginTable("WeightTbl", 5,
                          ImGuiTableFlags_Borders | ImGuiTableFlags_RowBg |
                          ImGuiTableFlags_ScrollY | ImGuiTableFlags_SizingStretchProp,
                          ImVec2(0.0f, top_h))) {
        ImGui::TableSetupScrollFreeze(0, 1);
        ImGui::TableSetupColumn("部品カテゴリ", ImGuiTableColumnFlags_WidthStretch, 1.7f);
        ImGui::TableSetupColumn("詳細", ImGuiTableColumnFlags_WidthStretch, 1.2f);
        ImGui::TableSetupColumn("重量 (g)", ImGuiTableColumnFlags_WidthFixed, 80.0f);
        ImGui::TableSetupColumn("構成比", ImGuiTableColumnFlags_WidthFixed, 72.0f);
        ImGui::TableSetupColumn("重心 X / Y (mm)", ImGuiTableColumnFlags_WidthFixed, 130.0f);
        ImGui::TableHeadersRow();
        for (const auto& it : ws.items) {
            double pct = (ws.total_weight_g > 1e-6) ? (it.weight_g / ws.total_weight_g * 100.0) : 0.0;
            ImGui::TableNextRow();
            ImGui::TableSetColumnIndex(0); ImGui::TextUnformatted(it.name.c_str());
            ImGui::TableSetColumnIndex(1); ImGui::TextUnformatted(it.detail.c_str());
            ImGui::TableSetColumnIndex(2); ImGui::Text("%.1f", it.weight_g);
            ImGui::TableSetColumnIndex(3); ImGui::Text("%.1f%%", pct);
            ImGui::TableSetColumnIndex(4); ImGui::Text("%.1f / %.1f", it.cg_x_mm, it.cg_y_mm);
        }
        ImGui::EndTable();
    }

    ImGui::Spacing();
    ImGui::TextColored(ImVec4(0.56f, 0.78f, 0.98f, 1.0f),
                       "ステーション別諸元一覧表 (全 %zu リブ)", ws.stations.size());
    if (ImGui::BeginTable("StationSpecsTbl", 10,
                          ImGuiTableFlags_Borders | ImGuiTableFlags_RowBg |
                          ImGuiTableFlags_ScrollY | ImGuiTableFlags_ScrollX |
                          ImGuiTableFlags_SizingFixedFit,
                          ImVec2(0.0f, 0.0f))) {
        ImGui::TableSetupScrollFreeze(1, 1);
        ImGui::TableSetupColumn("#");
        ImGui::TableSetupColumn("Y (mm)");
        ImGui::TableSetupColumn("Chord");
        ImGui::TableSetupColumn("桁%");
        ImGui::TableSetupColumn("AoA");
        ImGui::TableSetupColumn("主桁径");
        ImGui::TableSetupColumn("厚");
        ImGui::TableSetupColumn("正味面積");
        ImGui::TableSetupColumn("肉抜%");
        ImGui::TableSetupColumn("重量(g)");
        ImGui::TableHeadersRow();
        for (const auto& s : ws.stations) {
            ImGui::TableNextRow();
            ImGui::TableSetColumnIndex(0); ImGui::Text("R%d", s.index);
            ImGui::TableSetColumnIndex(1); ImGui::Text("%.1f", s.y_mm);
            ImGui::TableSetColumnIndex(2); ImGui::Text("%.1f", s.chord_mm);
            ImGui::TableSetColumnIndex(3); ImGui::Text("%.1f%%", s.spar_pct);
            ImGui::TableSetColumnIndex(4); ImGui::Text("%.2f", s.aoa_deg);
            ImGui::TableSetColumnIndex(5); ImGui::Text("%.1f", s.main_spar_dh);
            ImGui::TableSetColumnIndex(6); ImGui::Text("%.1f", s.rib_thick_mm);
            ImGui::TableSetColumnIndex(7); ImGui::Text("%.0f", s.net_area_mm2);
            ImGui::TableSetColumnIndex(8); ImGui::Text("%.1f%%", s.cutout_pct);
            ImGui::TableSetColumnIndex(9); ImGui::Text("%.2f", s.est_rib_weight_g);
        }
        ImGui::EndTable();
    }
    ImGui::EndChild();
    return changed;
}

namespace {

ImU32 jet_colormap(double t) {
    t = std::clamp(t, 0.0, 1.0);
    double r = std::clamp(1.5 - std::abs(4.0 * t - 3.0), 0.0, 1.0);
    double g = std::clamp(1.5 - std::abs(4.0 * t - 2.0), 0.0, 1.0);
    double b = std::clamp(1.5 - std::abs(4.0 * t - 1.0), 0.0, 1.0);
    return IM_COL32(static_cast<int>(r * 255), static_cast<int>(g * 255), static_cast<int>(b * 255), 235);
}

}  // namespace

void draw_fea_viewport(const RibResult& rib, const ProjectConfig& cfg, int rib_index,
                       FeaSettings& fcfg, FeaResult& fres, float& disp_scale,
                       std::string& status_msg) {
    ImVec2 avail = ImGui::GetContentRegionAvail();
    float left_w = std::min(340.0f, avail.x * 0.34f);

    // Left panel: Aero & FEA parameters + Run button + Results
    ImGui::BeginChild("##FeaLeft", ImVec2(left_w, avail.y), true);
    ImGui::TextColored(ImVec4(0.98f, 0.68f, 0.25f, 1.0f), "2D リブ FEA & 空力 Cp 解析 (Rib %d)", rib_index);
    ImGui::Separator();

    auto input_d = [](const char* lbl, double& v, double mn, double mx, const char* fmt) {
        double val = v;
        ImGui::SetNextItemWidth(115.0f);
        if (ImGui::InputDouble(lbl, &val, 0.0, 0.0, fmt)) {
            v = std::clamp(val, mn, mx);
        }
    };

    if (UiCard _c("空力荷重条件 (XFOIL / Panel)"); _c) {
        ImGui::Checkbox("XFOIL 粘性解析 (層流遷移・BL)", &fcfg.aero.use_xfoil);
        input_d("対気速度 (m/s)", fcfg.aero.velocity_ms, 1.0, 40.0, "%.2f");
        input_d("空気密度 (kg/m3)", fcfg.aero.air_density, 0.5, 2.0, "%.3f");
        input_d("迎角 AoA (deg)", fcfg.aero.aoa_deg, -10.0, 20.0, "%.2f");
        input_d("荷重倍数 (G)", fcfg.aero.load_factor_g, 0.1, 6.0, "%.2f");
        if (fcfg.aero.use_xfoil) {
            input_d("遷移指数 Ncrit", fcfg.aero.ncrit, 1.0, 14.0, "%.1f");
        } else {
            ImGui::SetNextItemWidth(115.0f);
            if (ImGui::InputInt("パネル数", &fcfg.aero.n_panels, 0, 0)) {
                fcfg.aero.n_panels = std::clamp(fcfg.aero.n_panels, 40, 300);
            }
        }
    }
    if (UiCard _c("材料物性・メッシュ・ソルバ"); _c) {
        ImGui::Checkbox("CalculiX (ccx) で解析", &fcfg.use_calculix);
        input_d("ヤング率 E (MPa)", fcfg.e_foam_mpa, 1.0, 5000.0, "%.1f");
        input_d("ポアソン比 nu", fcfg.nu_foam, 0.05, 0.45, "%.2f");
        input_d("許容応力 (MPa)", fcfg.sigma_yield_mpa, 0.05, 50.0, "%.3f");
        input_d("メッシュ幅 (mm)", fcfg.mesh_size_mm, 1.0, 40.0, "%.1f");
        input_d("リブ厚 (mm)", fcfg.rib_thick_mm, 1.0, 50.0, "%.1f");
        input_d("リブ間隔 (mm)", fcfg.rib_spacing_mm, 20.0, 1000.0, "%.1f");
        ImGui::Checkbox("主桁穴を固定", &fcfg.fix_main_spar);
        ImGui::SameLine();
        ImGui::Checkbox("リアスパ固定", &fcfg.fix_rear_spar);
        ImGui::SetNextItemWidth(115.0f);
        if (ImGui::InputFloat("変位拡大倍率", &disp_scale, 0.0f, 0.0f, "%.1f")) {
            disp_scale = std::clamp(disp_scale, 0.0f, 1000.0f);
        }
    }

    static Viewport2DCam fea_cam{0.0, 0.0, 1.0, false, /*invert_y=*/true};
    ImGui::Separator();
    ImGui::PushStyleColor(ImGuiCol_Button, ImVec4(0.75f, 0.42f, 0.08f, 1.0f));
    ImGui::PushStyleColor(ImGuiCol_ButtonHovered, ImVec4(0.88f, 0.52f, 0.12f, 1.0f));
    if (ImGui::Button("FEA + 空力解析を実行", ImVec2(-1.0f, 34.0f))) {
        fres = run_rib_fea_2d(rib, fcfg);
        fea_cam.initialized = false;
        status_msg = fres.status;
    }
    ImGui::PopStyleColor(2);

    if (fres.ok) {
        if (ImGui::Button("CalculiX 入力 (.inp) を出力...", ImVec2(-1.0f, 0.0f))) {
            std::string def = (cfg.wing_name.empty() ? "wing" : cfg.wing_name) +
                              "_rib_" + std::to_string(rib_index) + "_fea.inp";
            if (auto p = save_file_dialog("CalculiX .inp を保存", def, "CalculiX Input", "*.inp")) {
                status_msg = export_fea_calculix_inp(*p, fres, fcfg) ? ("INP 保存: " + *p) : "INP 出力失敗";
            }
        }
        ImGui::Separator();
        ImGui::TextColored(ImVec4(0.56f, 0.84f, 0.98f, 1.0f), "FEA: %s", fres.solver_name.c_str());
        ImGui::TextColored(ImVec4(0.56f, 0.84f, 0.98f, 1.0f), "空力: %s", fres.aero.solver_name.c_str());
        ImGui::Text("CL = %.3f | CD = %.4f | CM = %.3f", fres.aero.cl, fres.aero.cd, fres.aero.cm_qc);
        if (fres.aero.xtr_top >= 0.0 || fres.aero.xtr_bot >= 0.0) {
            ImGui::Text("層流遷移 Xtr: 上=%.1f%% / 下=%.1f%%",
                        fres.aero.xtr_top * 100.0, fres.aero.xtr_bot * 100.0);
        }
        ImGui::Text("動圧 q*G = %.1f Pa | 揚力 = %.2f N", fres.aero.q_dyn_pa, fres.total_lift_n);
        ImGui::Text("最大変位: %.4f mm", fres.max_disp_mm);
        ImGui::Text("最大ミーゼス応力: %.4f MPa", fres.max_vm_mpa);
        ImVec4 sf_col = (fres.min_safety_factor >= 2.0) ? ImVec4(0.25f, 0.90f, 0.50f, 1.0f)
                      : (fres.min_safety_factor >= 1.2) ? ImVec4(0.98f, 0.78f, 0.25f, 1.0f)
                                                        : ImVec4(0.98f, 0.30f, 0.30f, 1.0f);
        ImGui::TextColored(sf_col, "最小安全率 SF = %.2f", fres.min_safety_factor);
        ImGui::TextDisabled("%zu nodes / %zu tris | %.1f ms",
                            fres.nodes.size(), fres.tris.size(), fres.solve_ms);
    } else if (!fres.status.empty()) {
        ImGui::TextWrapped("%s", fres.status.c_str());
    }
    ImGui::EndChild();

    ImGui::SameLine();

    // Right panel: Sub-tabs matching Python (構造解析 FEA / 空力・XFOIL データ 2x2)
    static bool fix_color_allowable = true;
    static bool show_aero_arrows = true;
    static int bl_plot_mode = 0;

    ImGui::BeginChild("##FeaRight", ImVec2(0.0f, avail.y), false);
    if (ImGui::BeginTabBar("##FeaSubTabs")) {
        if (ImGui::BeginTabItem("構造解析 (FEA)")) {
            if (ImGui::SmallButton("フィット (R)##fea_fit")) fea_cam.initialized = false;
            ImGui::SameLine();
            ImGui::TextDisabled("倍率:");
            ImGui::SameLine();
            if (ImGui::SmallButton("1x")) disp_scale = 1.0f;
            ImGui::SameLine();
            if (ImGui::SmallButton("10x")) disp_scale = 10.0f;
            ImGui::SameLine();
            if (ImGui::SmallButton("50x")) disp_scale = 50.0f;
            ImGui::SameLine();
            if (ImGui::SmallButton("100x")) disp_scale = 100.0f;
            ImGui::SameLine();
            ImGui::Checkbox("許容応力で色固定", &fix_color_allowable);
            ImGui::SameLine();
            ImGui::Checkbox("空力荷重矢印", &show_aero_arrows);

            ImGui::BeginChild("##FeaStressCanvas", ImVec2(0.0f, 0.0f), true);
            ImVec2 p0 = ImGui::GetCursorScreenPos();
            ImVec2 sz = ImGui::GetContentRegionAvail();
            if (sz.x < 50.0f) sz.x = 50.0f;
            if (sz.y < 50.0f) sz.y = 50.0f;
            ImGui::InvisibleButton("fea_hit", sz,
                                   ImGuiButtonFlags_MouseButtonLeft | ImGuiButtonFlags_MouseButtonRight | ImGuiButtonFlags_MouseButtonMiddle);
            bool hovered = ImGui::IsItemHovered();
            ImDrawList* dl = ImGui::GetWindowDrawList();
            dl->AddRectFilled(p0, ImVec2(p0.x + sz.x, p0.y + sz.y), IM_COL32(13, 17, 26, 255));
            dl->PushClipRect(p0, ImVec2(p0.x + sz.x, p0.y + sz.y), true);

            if (fres.ok && !fres.tris.empty()) {
                double x0, y0, x1, y1;
                poly_bounds(rib.final_rib_mod, x0, y0, x1, y1);
                if (!fea_cam.initialized) fea_cam.fit(x0, y0, x1, y1, sz, 0.82, 0.68);
                if (fea_cam.handle_input(hovered, p0, sz)) fea_cam.fit(x0, y0, x1, y1, sz, 0.82, 0.68);

                auto to_pt = [&](double wx, double wy) { return fea_cam.to_scr(wx, wy, p0, sz); };

                // 1. Undeformed Original Mesh outline (gray reference, matching Python)
                if (rib.final_rib_mod.size() >= 3) {
                    std::vector<ImVec2> pts;
                    pts.reserve(rib.final_rib_mod.size());
                    for (const auto& pt : rib.final_rib_mod) pts.push_back(to_pt(pt.x, pt.y));
                    dl->AddPolyline(pts.data(), static_cast<int>(pts.size()), IM_COL32(148, 163, 184, 130), ImDrawFlags_Closed, 1.3f);
                }

                // 2. Deformed Von Mises Stress Heatmap (clamped to Allowable if fix_color_allowable)
                double vm_scale_max = fix_color_allowable
                                          ? std::max(fcfg.sigma_yield_mpa, 1e-6)
                                          : std::max(fres.max_vm_mpa, 1e-6);
                for (size_t e = 0; e < fres.tris.size(); ++e) {
                    const auto& t = fres.tris[e];
                    ImVec2 q[3];
                    for (int k = 0; k < 3; ++k) {
                        int ni = t[k];
                        double wx = fres.nodes[ni].x + fres.disp_mm[ni].x * static_cast<double>(disp_scale);
                        double wy = fres.nodes[ni].y + fres.disp_mm[ni].y * static_cast<double>(disp_scale);
                        q[k] = to_pt(wx, wy);
                    }
                    ImU32 col = jet_colormap(fres.elem_vm_mpa[e] / vm_scale_max);
                    dl->AddTriangleFilled(q[0], q[1], q[2], col);
                }

                // 3. Magenta Aerodynamic Load Arrows along outer airfoil surface (matching Python)
                if (show_aero_arrows && !fres.aero_load_arrows.empty()) {
                    double max_f = 1e-6;
                    for (const auto& ar : fres.aero_load_arrows) max_f = std::max(max_f, norm(ar.second));
                    size_t stride = std::max<size_t>(1, fres.aero_load_arrows.size() / 48);
                    double arrow_max_mm = std::max(30.0, (x1 - x0) * 0.11);
                    ImU32 acol = IM_COL32(232, 121, 249, 220);
                    for (size_t k = 0; k < fres.aero_load_arrows.size(); k += stride) {
                        const Vec2& base = fres.aero_load_arrows[k].first;
                        const Vec2& fvec = fres.aero_load_arrows[k].second;
                        double fm = norm(fvec);
                        if (fm < max_f * 0.04) continue;
                        double len_mm = (fm / max_f) * arrow_max_mm;
                        Vec2 tip = base + fvec * (len_mm / fm);
                        ImVec2 sb = to_pt(base.x, base.y);
                        ImVec2 st = to_pt(tip.x, tip.y);
                        dl->AddLine(sb, st, acol, 1.5f);
                        float dx = st.x - sb.x, dy = st.y - sb.y;
                        float sl = std::hypot(dx, dy);
                        if (sl > 5.0f) {
                            float ux = dx / sl, uy = dy / sl, ah = 6.0f;
                            dl->AddTriangleFilled(
                                st,
                                ImVec2(st.x - ux * ah - uy * ah * 0.45f, st.y - uy * ah + ux * ah * 0.45f),
                                ImVec2(st.x - ux * ah + uy * ah * 0.45f, st.y - uy * ah - ux * ah * 0.45f),
                                acol);
                        }
                    }
                }

                // 4. MAX Stress Red Crosshair + Boxed Callout (matching Python)
                ImVec2 ms = to_pt(fres.max_stress_pt.x, fres.max_stress_pt.y);
                dl->AddCircle(ms, 7.0f, IM_COL32(239, 68, 68, 255), 16, 2.2f);
                dl->AddLine(ImVec2(ms.x - 10, ms.y), ImVec2(ms.x + 10, ms.y), IM_COL32(239, 68, 68, 255), 1.6f);
                dl->AddLine(ImVec2(ms.x, ms.y - 10), ImVec2(ms.x, ms.y + 10), IM_COL32(239, 68, 68, 255), 1.6f);
                char mtxt[48];
                std::snprintf(mtxt, sizeof(mtxt), "MAX %.3f MPa", fres.max_vm_mpa);
                ImVec2 msz = ImGui::CalcTextSize(mtxt);
                ImVec2 mb0(ms.x + 10.0f, ms.y - msz.y * 0.5f - 4.0f);
                ImVec2 mb1(mb0.x + msz.x + 10.0f, mb0.y + msz.y + 6.0f);
                dl->AddRectFilled(mb0, mb1, IM_COL32(30, 14, 22, 230), 4.0f);
                dl->AddRect(mb0, mb1, IM_COL32(239, 68, 68, 255), 4.0f, 0, 1.4f);
                dl->AddText(ImVec2(mb0.x + 5.0f, mb0.y + 3.0f), IM_COL32(255, 220, 220, 255), mtxt);

                // 5. Right-side Colorbar (matching Python)
                float bar_x = p0.x + sz.x - 52.0f;
                float bar_y0 = p0.y + 52.0f;
                float bar_h = std::max(100.0f, sz.y - 100.0f);
                int steps = 32;
                for (int s = 0; s < steps; ++s) {
                    double t0 = 1.0 - static_cast<double>(s) / steps;
                    double t1 = 1.0 - static_cast<double>(s + 1) / steps;
                    float yy0 = bar_y0 + bar_h * static_cast<float>(s) / steps;
                    float yy1 = bar_y0 + bar_h * static_cast<float>(s + 1) / steps;
                    dl->AddRectFilled(ImVec2(bar_x, yy0), ImVec2(bar_x + 14.0f, yy1), jet_colormap(0.5 * (t0 + t1)));
                }
                dl->AddRect(ImVec2(bar_x, bar_y0), ImVec2(bar_x + 14.0f, bar_y0 + bar_h), IM_COL32(148, 163, 184, 180));
                for (int tk = 0; tk <= 5; ++tk) {
                    float yy = bar_y0 + bar_h * static_cast<float>(tk) / 5.0f;
                    double val = vm_scale_max * (1.0 - static_cast<double>(tk) / 5.0);
                    char tbuf[24];
                    std::snprintf(tbuf, sizeof(tbuf), "%.3f", val);
                    dl->AddText(ImVec2(bar_x + 18.0f, yy - 7.0f), IM_COL32(210, 220, 235, 230), tbuf);
                }
                dl->AddText(ImVec2(bar_x - 30.0f, bar_y0 - 20.0f), IM_COL32(235, 240, 250, 240), "Von Mises (MPa)");

                // 6. Top-left KPI Header (matching Python)
                char hdr1[192], hdr2[256];
                std::snprintf(hdr1, sizeof(hdr1), "Max Disp: %.3f mm (Scale: %.1fx) | Max Stress: %.3f MPa [%s]",
                              fres.max_disp_mm, disp_scale, fres.max_vm_mpa, fres.solver_name.c_str());
                std::snprintf(hdr2, sizeof(hdr2), "Allowable: %.2f MPa (Min SF: %.2f) | E=%.1f MPa, nu=%.2f, Aero(%s): V=%.1fm/s, AoA=%.2fdeg, CL=%.2f, %.1fG, Lift=%.2fN",
                              fcfg.sigma_yield_mpa, fres.min_safety_factor, fcfg.e_foam_mpa, fcfg.nu_foam,
                              fres.aero.solver_name.c_str(), fcfg.aero.velocity_ms, fcfg.aero.aoa_deg,
                              fres.aero.cl, fcfg.aero.load_factor_g, fres.total_lift_n);
                dl->AddText(ImVec2(p0.x + 12.0f, p0.y + 8.0f), IM_COL32(245, 248, 255, 255), hdr1);
                dl->AddText(ImVec2(p0.x + 12.0f, p0.y + 26.0f), IM_COL32(165, 180, 200, 230), hdr2);

                // Bottom-left Legend
                float ly = p0.y + sz.y - 22.0f;
                dl->AddRectFilled(ImVec2(p0.x + 12, ly + 2), ImVec2(p0.x + 22, ly + 12), IM_COL32(148, 163, 184, 180));
                dl->AddText(ImVec2(p0.x + 26, ly), IM_COL32(200, 210, 225, 220), "Original Mesh");
                dl->AddRectFilled(ImVec2(p0.x + 130, ly + 2), ImVec2(p0.x + 140, ly + 12), IM_COL32(232, 121, 249, 230));
                dl->AddText(ImVec2(p0.x + 144, ly), IM_COL32(200, 210, 225, 220), "Aero Load");

                // 7. Mouse-hover stress probe on deformed nodes
                ImVec2 mpos = ImGui::GetMousePos();
                if (hovered && !fres.nodes.empty()) {
                    int best_ni = -1;
                    float best_d2 = 18.0f * 18.0f;
                    ImVec2 best_pt{};
                    for (size_t ni = 0; ni < fres.nodes.size(); ++ni) {
                        double wx = fres.nodes[ni].x + fres.disp_mm[ni].x * static_cast<double>(disp_scale);
                        double wy = fres.nodes[ni].y + fres.disp_mm[ni].y * static_cast<double>(disp_scale);
                        ImVec2 sp = to_pt(wx, wy);
                        float dx = sp.x - mpos.x, dy = sp.y - mpos.y;
                        float d2 = dx * dx + dy * dy;
                        if (d2 < best_d2) {
                            best_d2 = d2;
                            best_ni = static_cast<int>(ni);
                            best_pt = sp;
                        }
                    }
                    if (best_ni >= 0) {
                        double sig = fres.node_vm_mpa[static_cast<size_t>(best_ni)];
                        double ratio = (fcfg.sigma_yield_mpa > 1e-9) ? (sig / fcfg.sigma_yield_mpa * 100.0) : 0.0;
                        double ux = fres.disp_mm[static_cast<size_t>(best_ni)].x;
                        double uy = fres.disp_mm[static_cast<size_t>(best_ni)].y;
                        double umag = std::hypot(ux, uy);
                        ImU32 ring_col = (ratio >= 100.0) ? IM_COL32(239, 68, 68, 255)
                                       : (ratio >= 75.0)  ? IM_COL32(251, 191, 36, 255)
                                                          : IM_COL32(56, 189, 248, 255);
                        dl->AddCircle(best_pt, 6.0f, ring_col, 16, 2.2f);
                        ImGui::BeginTooltip();
                        ImGui::Text("Von Mises : %.4f MPa (%.1f%%)", sig, ratio);
                        if (sig > 1e-9) ImGui::Text("安全率 SF : %.2f (許容 %.3f MPa)", fcfg.sigma_yield_mpa / sig, fcfg.sigma_yield_mpa);
                        ImGui::Text("変位 |u|  : %.3f mm (%.2f, %.2f)", umag, ux, uy);
                        ImGui::EndTooltip();
                    }
                }
            } else {
                dl->AddText(ImVec2(p0.x + 20.0f, p0.y + 20.0f), IM_COL32(180, 195, 215, 220),
                            "左の「FEA + 空力解析を実行」ボタンを押してください。");
            }
            dl->PopClipRect();
            ImGui::EndChild();
            ImGui::EndTabItem();
        }

        if (ImGui::BeginTabItem("空力・XFOIL データ (Cp / 層流遷移 / 境界層)")) {
            // Top control bar matching Python AeroXfoilTabWidget
            ImGui::PushStyleColor(ImGuiCol_Button, ImVec4(0.14f, 0.42f, 0.78f, 1.0f));
            ImGui::PushStyleColor(ImGuiCol_ButtonHovered, ImVec4(0.20f, 0.52f, 0.90f, 1.0f));
            if (ImGui::Button("XFOIL / 空力データ計算")) {
                const Poly2D& aero_poly = !rib.final_rib_orig.empty() ? rib.final_rib_orig : rib.final_rib_mod;
                fres.aero = solve_airfoil_aero(aero_poly, fcfg.aero);
                status_msg = fres.aero.note;
            }
            ImGui::PopStyleColor(2);
            ImGui::SameLine();
            ImGui::Text("右下グラフ:");
            ImGui::SameLine();
            ImGui::SetNextItemWidth(195.0f);
            static const char* kBlModes[] = {
                "形状係数 H & 排除厚 δ*",
                "物理圧力 p(x/c) [Pa]",
                "運動量厚 θ(x/c)",
                "外縁速度 Ue/Vinf"
            };
            ImGui::Combo("##BlPlotMode", &bl_plot_mode, kBlModes, 4);
            ImGui::SameLine();
            if (!fres.aero.ok) ImGui::BeginDisabled();
            if (ImGui::Button("XFOIL データ CSV 保存...")) {
                if (auto path = save_file_dialog("XFOIL 空力・境界層データ CSV 保存", "xfoil_aero_data.csv", "CSV Files", "*.csv")) {
                    std::ofstream ofs(*path);
                    if (ofs) {
                        ofs << std::fixed << std::setprecision(6);
                        if (!fres.aero.bl_xc_upper.empty()) {
                            ofs << "Surface,x_c,Ue_Vinf,Dstar_c,Theta_c,Cf,H\n";
                            for (size_t i = 0; i < fres.aero.bl_xc_upper.size(); ++i) {
                                ofs << "Upper," << fres.aero.bl_xc_upper[i] << "," << fres.aero.bl_ue_upper[i] << ","
                                    << fres.aero.bl_dstar_upper[i] << "," << fres.aero.bl_theta_upper[i] << ","
                                    << fres.aero.bl_cf_upper[i] << "," << fres.aero.bl_h_upper[i] << "\n";
                            }
                            for (size_t i = 0; i < fres.aero.bl_xc_lower.size(); ++i) {
                                ofs << "Lower," << fres.aero.bl_xc_lower[i] << "," << fres.aero.bl_ue_lower[i] << ","
                                    << fres.aero.bl_dstar_lower[i] << "," << fres.aero.bl_theta_lower[i] << ","
                                    << fres.aero.bl_cf_lower[i] << "," << fres.aero.bl_h_lower[i] << "\n";
                            }
                        } else {
                            ofs << "Surface,x_c,Cp,p_Pa\n";
                            for (size_t i = 0; i < fres.aero.xc_upper.size(); ++i)
                                ofs << "Upper," << fres.aero.xc_upper[i] << "," << fres.aero.cp_upper[i] << "," << fres.aero.p_upper_pa[i] << "\n";
                            for (size_t i = 0; i < fres.aero.xc_lower.size(); ++i)
                                ofs << "Lower," << fres.aero.xc_lower[i] << "," << fres.aero.cp_lower[i] << "," << fres.aero.p_lower_pa[i] << "\n";
                        }
                        status_msg = "XFOIL CSV 保存: " + *path;
                    }
                }
            }
            if (!fres.aero.ok) ImGui::EndDisabled();

            if (fres.aero.ok) {
                double ld = (fres.aero.cd > 1e-6) ? (fres.aero.cl / fres.aero.cd) : 0.0;
                double lift_1g = (fcfg.aero.load_factor_g > 1e-6) ? (fres.total_lift_n / fcfg.aero.load_factor_g) : fres.total_lift_n;
                ImGui::TextColored(ImVec4(0.35f, 0.85f, 0.98f, 1.0f),
                                   "[%s] AoA=%.2f° | Re=%.0f | CL=%.3f, CD=%.5f (CDp=%.5f), CM=%.4f, L/D=%.1f",
                                   fres.aero.solver_name.c_str(), fcfg.aero.aoa_deg, fres.aero.reynolds,
                                   fres.aero.cl, fres.aero.cd, fres.aero.cdp, fres.aero.cm_qc, ld);
                ImGui::TextColored(ImVec4(0.30f, 0.90f, 0.62f, 1.0f),
                                   "層流遷移点 (Transition): 上面 Xtr_top = %.1f%% c  |  下面 Xtr_bot = %.1f%% c  |  揚力: 1G=%.2f N, %.1fG=%.2f N",
                                   fres.aero.xtr_top >= 0.0 ? fres.aero.xtr_top * 100.0 : 0.0,
                                   fres.aero.xtr_bot >= 0.0 ? fres.aero.xtr_bot * 100.0 : 0.0,
                                   lift_1g, fcfg.aero.load_factor_g, fres.total_lift_n);

                // 2x2 Subplot Grid matching Python ui/aero_xfoil_tab.py
                ImVec2 grid_avail = ImGui::GetContentRegionAvail();
                float cell_w = std::max(180.0f, (grid_avail.x - 8.0f) * 0.5f);
                float cell_h = std::max(160.0f, (grid_avail.y - 8.0f) * 0.5f);
                const ImVec4 col_u(0.22f, 0.74f, 0.97f, 1.0f);
                const ImVec4 col_l(0.98f, 0.57f, 0.24f, 1.0f);
                const ImVec4 col_lam(0.13f, 0.77f, 0.37f, 1.0f);

                // Row 0: Top-Left = Cp(x/c) + Transition, Top-Right = Airfoil Surface + Transition
                if (ImPlot::BeginPlot("Pressure Coefficient Cp(x/c) & Transition", ImVec2(cell_w, cell_h))) {
                    ImPlot::SetupAxes("x / c", "Cp (up = suction)", ImPlotAxisFlags_None, ImPlotAxisFlags_Invert);
                    ImPlot::SetupAxisLimits(ImAxis_X1, 0.0, 1.0, ImGuiCond_Once);
                    ImPlot::SetNextLineStyle(col_u, 2.2f);
                    ImPlot::PlotLine("Upper Cp", fres.aero.xc_upper.data(), fres.aero.cp_upper.data(),
                                     static_cast<int>(fres.aero.xc_upper.size()));
                    ImPlot::SetNextLineStyle(col_l, 2.2f);
                    ImPlot::PlotLine("Lower Cp", fres.aero.xc_lower.data(), fres.aero.cp_lower.data(),
                                     static_cast<int>(fres.aero.xc_lower.size()));
                    double zx[2] = {0.0, 1.0}, zy[2] = {0.0, 0.0};
                    ImPlot::SetNextLineStyle(ImVec4(0.58f, 0.64f, 0.72f, 0.6f), 1.0f);
                    ImPlot::PlotLine("Cp=0", zx, zy, 2);
                    if (fres.aero.xtr_top >= 0.0 && fres.aero.xtr_top <= 1.0) {
                        double xt[2] = {fres.aero.xtr_top, fres.aero.xtr_top}, yt[2] = {-3.0, 1.5};
                        char lb[32]; std::snprintf(lb, sizeof(lb), "Xtr_top=%.3f", fres.aero.xtr_top);
                        ImPlot::SetNextLineStyle(col_u, 1.6f);
                        ImPlot::PlotLine(lb, xt, yt, 2);
                    }
                    if (fres.aero.xtr_bot >= 0.0 && fres.aero.xtr_bot <= 1.0) {
                        double xb[2] = {fres.aero.xtr_bot, fres.aero.xtr_bot}, yb[2] = {-3.0, 1.5};
                        char lb[32]; std::snprintf(lb, sizeof(lb), "Xtr_bot=%.3f", fres.aero.xtr_bot);
                        ImPlot::SetNextLineStyle(col_l, 1.6f);
                        ImPlot::PlotLine(lb, xb, yb, 2);
                    }
                    ImPlot::EndPlot();
                }

                ImGui::SameLine();

                if (ImPlot::BeginPlot("Airfoil Surface & Laminar-Turbulent Transition", ImVec2(cell_w, cell_h))) {
                    ImPlot::SetupAxes("x / c", "y / c");
                    ImPlot::SetupAxisLimits(ImAxis_X1, -0.04, 1.04, ImGuiCond_Once);
                    ImPlot::SetupAxisLimits(ImAxis_Y1, -0.14, 0.20, ImGuiCond_Once);
                    if (!fres.aero.foil_xc_upper.empty()) {
                        ImPlot::SetNextLineStyle(col_u, 1.8f);
                        ImPlot::PlotLine("Upper", fres.aero.foil_xc_upper.data(), fres.aero.foil_yc_upper.data(),
                                         static_cast<int>(fres.aero.foil_xc_upper.size()));
                        if (fres.aero.xtr_top >= 0.0 && fres.aero.xtr_top <= 1.0) {
                            std::vector<double> lx, ly;
                            double y_tr = 0.0;
                            for (size_t i = 0; i < fres.aero.foil_xc_upper.size(); ++i) {
                                if (fres.aero.foil_xc_upper[i] <= fres.aero.xtr_top) {
                                    lx.push_back(fres.aero.foil_xc_upper[i]);
                                    ly.push_back(fres.aero.foil_yc_upper[i]);
                                    y_tr = fres.aero.foil_yc_upper[i];
                                }
                            }
                            if (lx.size() >= 2) {
                                ImPlot::SetNextLineStyle(col_lam, 3.2f);
                                ImPlot::PlotLine("Laminar (層流)", lx.data(), ly.data(), static_cast<int>(lx.size()));
                            }
                            ImPlot::SetNextMarkerStyle(ImPlotMarker_Circle, 6.0f, col_u, 1.5f, ImVec4(1, 1, 1, 1));
                            ImPlot::PlotScatter("Xtr_top", &fres.aero.xtr_top, &y_tr, 1);
                        }
                    }
                    if (!fres.aero.foil_xc_lower.empty()) {
                        ImPlot::SetNextLineStyle(col_l, 1.8f);
                        ImPlot::PlotLine("Lower", fres.aero.foil_xc_lower.data(), fres.aero.foil_yc_lower.data(),
                                         static_cast<int>(fres.aero.foil_xc_lower.size()));
                        if (fres.aero.xtr_bot >= 0.0 && fres.aero.xtr_bot <= 1.0) {
                            std::vector<double> lx, ly;
                            double y_tr = 0.0;
                            for (size_t i = 0; i < fres.aero.foil_xc_lower.size(); ++i) {
                                if (fres.aero.foil_xc_lower[i] <= fres.aero.xtr_bot) {
                                    lx.push_back(fres.aero.foil_xc_lower[i]);
                                    ly.push_back(fres.aero.foil_yc_lower[i]);
                                    y_tr = fres.aero.foil_yc_lower[i];
                                }
                            }
                            if (lx.size() >= 2) {
                                ImPlot::SetNextLineStyle(col_lam, 3.2f);
                                ImPlot::PlotLine("##LamLo", lx.data(), ly.data(), static_cast<int>(lx.size()));
                            }
                            ImPlot::SetNextMarkerStyle(ImPlotMarker_Circle, 6.0f, col_l, 1.5f, ImVec4(1, 1, 1, 1));
                            ImPlot::PlotScatter("Xtr_bot", &fres.aero.xtr_bot, &y_tr, 1);
                        }
                    }
                    ImPlot::EndPlot();
                }

                // Row 1: Bottom-Left = Skin Friction Cf(x/c), Bottom-Right = Switchable BL / Pressure
                bool has_bl = (!fres.aero.bl_xc_upper.empty() && !fres.aero.bl_cf_upper.empty());
                if (ImPlot::BeginPlot("Boundary-Layer Skin Friction Cf(x/c)", ImVec2(cell_w, cell_h))) {
                    ImPlot::SetupAxes("x / c", "Skin Friction Cf");
                    ImPlot::SetupAxisLimits(ImAxis_X1, 0.0, 1.0, ImGuiCond_Once);
                    if (has_bl) {
                        ImPlot::SetNextLineStyle(col_u, 2.0f);
                        ImPlot::PlotLine("Upper Cf", fres.aero.bl_xc_upper.data(), fres.aero.bl_cf_upper.data(),
                                         static_cast<int>(fres.aero.bl_xc_upper.size()));
                        if (!fres.aero.bl_xc_lower.empty()) {
                            ImPlot::SetNextLineStyle(col_l, 2.0f);
                            ImPlot::PlotLine("Lower Cf", fres.aero.bl_xc_lower.data(), fres.aero.bl_cf_lower.data(),
                                             static_cast<int>(fres.aero.bl_xc_lower.size()));
                        }
                        double zx[2] = {0.0, 1.0}, zy[2] = {0.0, 0.0};
                        ImPlot::SetNextLineStyle(ImVec4(0.94f, 0.27f, 0.27f, 0.9f), 1.4f);
                        ImPlot::PlotLine("Separation (Cf=0)", zx, zy, 2);
                    }
                    ImPlot::EndPlot();
                }

                ImGui::SameLine();

                const char* br_title = (bl_plot_mode == 1 || !has_bl) ? "Surface Pressure p(x/c) [Pa]"
                                     : (bl_plot_mode == 0)            ? "Shape Factor H & Displacement Thickness δ*"
                                     : (bl_plot_mode == 2)            ? "Momentum Thickness θ(x/c) [x1e-3]"
                                                                      : "Edge Velocity Ue / Vinf";
                if (ImPlot::BeginPlot(br_title, ImVec2(cell_w, cell_h))) {
                    if (bl_plot_mode == 1 || !has_bl) {
                        ImPlot::SetupAxes("x / c", "Pressure (Pa)");
                        ImPlot::SetupAxisLimits(ImAxis_X1, 0.0, 1.0, ImGuiCond_Once);
                        ImPlot::SetNextLineStyle(col_u, 2.0f);
                        ImPlot::PlotLine("Upper p (Pa)", fres.aero.xc_upper.data(), fres.aero.p_upper_pa.data(),
                                         static_cast<int>(fres.aero.xc_upper.size()));
                        ImPlot::SetNextLineStyle(col_l, 2.0f);
                        ImPlot::PlotLine("Lower p (Pa)", fres.aero.xc_lower.data(), fres.aero.p_lower_pa.data(),
                                         static_cast<int>(fres.aero.xc_lower.size()));
                        double zx[2] = {0.0, 1.0}, zy[2] = {0.0, 0.0};
                        ImPlot::SetNextLineStyle(ImVec4(0.58f, 0.64f, 0.72f, 0.6f), 1.0f);
                        ImPlot::PlotLine("p=0", zx, zy, 2);
                    } else if (bl_plot_mode == 0) {
                        ImPlot::SetupAxes("x / c", "Shape Factor H");
                        ImPlot::SetupAxisLimits(ImAxis_X1, 0.0, 1.0, ImGuiCond_Once);
                        ImPlot::SetupAxisLimits(ImAxis_Y1, 0.0, 6.0, ImGuiCond_Once);
                        ImPlot::SetNextLineStyle(col_u, 2.0f);
                        ImPlot::PlotLine("Upper H", fres.aero.bl_xc_upper.data(), fres.aero.bl_h_upper.data(),
                                         static_cast<int>(fres.aero.bl_xc_upper.size()));
                        if (!fres.aero.bl_xc_lower.empty()) {
                            ImPlot::SetNextLineStyle(col_l, 2.0f);
                            ImPlot::PlotLine("Lower H", fres.aero.bl_xc_lower.data(), fres.aero.bl_h_lower.data(),
                                             static_cast<int>(fres.aero.bl_xc_lower.size()));
                        }
                        std::vector<double> dsu(fres.aero.bl_dstar_upper.size()), dsl(fres.aero.bl_dstar_lower.size());
                        for (size_t i = 0; i < dsu.size(); ++i) dsu[i] = fres.aero.bl_dstar_upper[i] * 100.0;
                        for (size_t i = 0; i < dsl.size(); ++i) dsl[i] = fres.aero.bl_dstar_lower[i] * 100.0;
                        ImPlot::SetNextLineStyle(ImVec4(0.22f, 0.74f, 0.97f, 0.6f), 1.3f);
                        ImPlot::PlotLine("Upper δ* (x100)", fres.aero.bl_xc_upper.data(), dsu.data(), static_cast<int>(dsu.size()));
                        if (!dsl.empty()) {
                            ImPlot::SetNextLineStyle(ImVec4(0.98f, 0.57f, 0.24f, 0.6f), 1.3f);
                            ImPlot::PlotLine("Lower δ* (x100)", fres.aero.bl_xc_lower.data(), dsl.data(), static_cast<int>(dsl.size()));
                        }
                    } else if (bl_plot_mode == 2) {
                        ImPlot::SetupAxes("x / c", "θ/c (x1e-3)");
                        ImPlot::SetupAxisLimits(ImAxis_X1, 0.0, 1.0, ImGuiCond_Once);
                        std::vector<double> tu(fres.aero.bl_theta_upper.size()), tl(fres.aero.bl_theta_lower.size());
                        for (size_t i = 0; i < tu.size(); ++i) tu[i] = fres.aero.bl_theta_upper[i] * 1e3;
                        for (size_t i = 0; i < tl.size(); ++i) tl[i] = fres.aero.bl_theta_lower[i] * 1e3;
                        ImPlot::SetNextLineStyle(col_u, 2.0f);
                        ImPlot::PlotLine("Upper θ/c", fres.aero.bl_xc_upper.data(), tu.data(), static_cast<int>(tu.size()));
                        if (!tl.empty()) {
                            ImPlot::SetNextLineStyle(col_l, 2.0f);
                            ImPlot::PlotLine("Lower θ/c", fres.aero.bl_xc_lower.data(), tl.data(), static_cast<int>(tl.size()));
                        }
                    } else {
                        ImPlot::SetupAxes("x / c", "Ue / Vinf");
                        ImPlot::SetupAxisLimits(ImAxis_X1, 0.0, 1.0, ImGuiCond_Once);
                        ImPlot::SetNextLineStyle(col_u, 2.0f);
                        ImPlot::PlotLine("Upper Ue/Vinf", fres.aero.bl_xc_upper.data(), fres.aero.bl_ue_upper.data(),
                                         static_cast<int>(fres.aero.bl_xc_upper.size()));
                        if (!fres.aero.bl_xc_lower.empty()) {
                            ImPlot::SetNextLineStyle(col_l, 2.0f);
                            ImPlot::PlotLine("Lower Ue/Vinf", fres.aero.bl_xc_lower.data(), fres.aero.bl_ue_lower.data(),
                                             static_cast<int>(fres.aero.bl_xc_lower.size()));
                        }
                        double zx[2] = {0.0, 1.0}, zy[2] = {1.0, 1.0};
                        ImPlot::SetNextLineStyle(ImVec4(0.58f, 0.64f, 0.72f, 0.6f), 1.0f);
                        ImPlot::PlotLine("Ue/Vinf=1", zx, zy, 2);
                    }
                    ImPlot::EndPlot();
                }
            } else {
                ImGui::TextDisabled("「XFOIL / 空力データ計算」または左の「FEA + 空力解析を実行」を押すと 2x2 グラフが表示されます。");
            }
            ImGui::EndTabItem();
        }
        ImGui::EndTabBar();
    }
    ImGui::EndChild();
}

// ============================================================
// Pipe Cutline (相貫線展開図) Tab Viewport
// ============================================================
bool draw_pipe_cutline_viewport(const ProjectConfig& cfg, PipeCutlineTabState& st, std::string& status_msg) {
    bool req_rebuild = false;
    const auto& pal = ui_palette();

    // Ensure manual result is up to date when in manual mode
    if (st.mode == 1 && st.manual_dirty) {
        if (st.manual_double_ended) {
            st.manual_result = calculate_double_end_cutline(
                st.manual_cut_dia,
                st.manual_join_dia_a, st.manual_angle_a,
                st.manual_join_dia_b, st.manual_angle_b,
                st.manual_center_length, st.manual_phase_deg,
                st.manual_name);
        } else {
            st.manual_result = calculate_single_end_cutline(
                st.manual_cut_dia,
                st.manual_join_dia_a, st.manual_angle_a,
                st.manual_name, st.manual_margin_mm);
        }
        st.manual_dirty = false;
    }

    // Left panel: controls, part list, details & DXF export
    ImGui::BeginChild("PipeCutLeftPanel", ImVec2(325.0f, 0.0f), false);
    {
        if (UiCard _c("生成モード", "##PipeModeCard"); _c) {
            if (ImGui::RadioButton("翼パーツ自動抽出", st.mode == 0)) {
                st.mode = 0;
                st.need_fit = true;
            }
            ImGui::SameLine();
            if (ImGui::RadioButton("手動入力", st.mode == 1)) {
                st.mode = 1;
                st.manual_dirty = true;
                st.need_fit = true;
            }
        }

        if (st.mode == 0) {
            if (UiCard _c("抽出パイプパーツ一覧", "##PipeListCard"); _c) {
                ImGui::TextDisabled("コネクタ・斜めスパ・リアスパ (%zu 件)", st.parts.size());
                ImGui::SameLine();
                if (ImGui::SmallButton("再抽出")) {
                    req_rebuild = true;
                }
                if (st.parts.empty()) {
                    ImGui::TextColored(pal.warning, "対象パイプが見つかりません。\nコネクタやリアスパを有効にしてください。");
                } else {
                    float tbl_h = std::min(220.0f, std::max(90.0f, static_cast<float>(st.parts.size()) * 25.0f + 28.0f));
                    if (ImGui::BeginTable("##PipePartsTbl", 3,
                                          ImGuiTableFlags_Borders | ImGuiTableFlags_RowBg |
                                          ImGuiTableFlags_ScrollY | ImGuiTableFlags_SizingStretchProp,
                                          ImVec2(0.0f, tbl_h))) {
                        ImGui::TableSetupScrollFreeze(0, 1);
                        ImGui::TableSetupColumn("パーツ名", ImGuiTableColumnFlags_WidthStretch, 2.2f);
                        ImGui::TableSetupColumn("径 / 長", ImGuiTableColumnFlags_WidthStretch, 1.3f);
                        ImGui::TableSetupColumn("種別", ImGuiTableColumnFlags_WidthFixed, 44.0f);
                        ImGui::TableHeadersRow();
                        for (int i = 0; i < static_cast<int>(st.parts.size()); ++i) {
                            const auto& sp = st.parts[static_cast<size_t>(i)];
                            ImGui::TableNextRow();
                            ImGui::TableSetColumnIndex(0);
                            bool sel = (i == st.selected_idx);
                            if (ImGui::Selectable(sp.name.c_str(), sel, ImGuiSelectableFlags_SpanAllColumns)) {
                                st.selected_idx = i;
                                st.need_fit = true;
                            }
                            ImGui::TableSetColumnIndex(1);
                            ImGui::Text("D%.1f / %.0f", sp.cut_diameter, sp.center_length_mm);
                            ImGui::TableSetColumnIndex(2);
                            if (sp.double_ended) {
                                ImGui::TextColored(ImVec4(0.20f, 0.85f, 0.55f, 1.0f), "両端");
                            } else {
                                ImGui::TextColored(ImVec4(0.35f, 0.78f, 0.98f, 1.0f), "片端");
                            }
                        }
                        ImGui::EndTable();
                    }
                }
            }

            if (!st.parts.empty() && st.selected_idx >= 0 &&
                st.selected_idx < static_cast<int>(st.parts.size()) &&
                st.selected_idx < static_cast<int>(st.results.size())) {
                const auto& sp = st.parts[static_cast<size_t>(st.selected_idx)];
                const auto& res = st.results[static_cast<size_t>(st.selected_idx)];
                if (UiCard _c("選択パーツ諸元", "##PipeDetailCard"); _c) {
                    ImGui::Text("名称: %s (%s)", sp.name.c_str(), sp.category.c_str());
                    ImGui::Text("切削パイプ外径: %.2f mm (周長 %.2f mm)", sp.cut_diameter, res.width);
                    ImGui::Text("End A: %s (D%.1f, %.1f°)",
                                sp.end_a.target_name.empty() ? "-" : sp.end_a.target_name.c_str(),
                                sp.join_dia_a, sp.angle_a_deg);
                    if (sp.double_ended) {
                        ImGui::Text("End B: %s (D%.1f, %.1f°)",
                                    sp.end_b.target_name.empty() ? "-" : sp.end_b.target_name.c_str(),
                                    sp.join_dia_b, sp.angle_b_deg);
                        ImGui::Text("芯間長 L: %.2f mm", sp.center_length_mm);
                        ImGui::Text("実長 (最短〜最長): %.2f 〜 %.2f mm", res.min_wall_len_mm, res.max_wall_len_mm);
                    } else {
                        ImGui::Text("展開図全高: %.2f mm (基準余白含む)", res.height);
                    }
                    if (!res.ok) {
                        ImGui::TextColored(pal.danger, "エラー: %s", res.error_msg.c_str());
                    }
                }
            }

            auto get_scaled_all = [&]() {
                double sx = std::clamp(st.export_scale_x, 0.1, 10.0);
                double sy = st.export_scale_uniform ? sx : std::clamp(st.export_scale_y, 0.1, 10.0);
                std::vector<PipeCutlineResult> out;
                out.reserve(st.results.size());
                for (const auto& r : st.results) out.push_back(scale_pipe_cutline_result(r, sx, sy));
                return out;
            };

            if (UiCard _c("DXF 出力", "##PipeExportCard"); _c) {
                bool has_sel = !st.results.empty() && st.selected_idx >= 0 &&
                               st.selected_idx < static_cast<int>(st.results.size()) &&
                               st.results[static_cast<size_t>(st.selected_idx)].ok;
                if (!has_sel) ImGui::BeginDisabled();
                if (ImGui::Button("選択パーツ DXF 保存...", ImVec2(-1.0f, 0.0f))) {
                    double sx = std::clamp(st.export_scale_x, 0.1, 10.0);
                    double sy = st.export_scale_uniform ? sx : std::clamp(st.export_scale_y, 0.1, 10.0);
                    auto res = scale_pipe_cutline_result(st.results[static_cast<size_t>(st.selected_idx)], sx, sy);
                    std::string prefix = cfg.wing_name.empty() ? "wing" : cfg.wing_name;
                    std::string def = prefix + "_" + res.name + "_cutline.dxf";
                    if (auto p = save_file_dialog("パイプ展開図 DXF 保存", def, "DXF Files", "*.dxf")) {
                        bool ok = export_pipe_cutline_dxf(*p, res);
                        status_msg = ok ? ("パイプ展開図 DXF 保存: " + *p) : "パイプ展開図 DXF 保存失敗";
                    }
                }
                if (!has_sel) ImGui::EndDisabled();

                if (st.results.empty()) ImGui::BeginDisabled();
                if (ImGui::Button("全パーツ一括シート DXF (All-in-One)...", ImVec2(-1.0f, 0.0f))) {
                    std::string prefix = cfg.wing_name.empty() ? "wing" : cfg.wing_name;
                    std::string def = prefix + "_all_pipe_cutlines.dxf";
                    if (auto p = save_file_dialog("全パイプ展開図 All-in-One DXF 保存", def, "DXF Files", "*.dxf")) {
                        bool ok = export_all_pipe_cutlines_dxf(*p, get_scaled_all());
                        status_msg = ok ? ("全パイプ展開図 DXF 保存: " + *p) : "全パイプ展開図 DXF 保存失敗";
                    }
                }
                if (ImGui::Button("全パーツ個別フォルダ出力 (DXF)...", ImVec2(-1.0f, 0.0f))) {
                    if (auto d = select_folder_dialog("パイプ展開図 DXF 出力フォルダ選択")) {
                        std::string prefix = cfg.wing_name.empty() ? "wing" : cfg.wing_name;
                        int n = export_pipe_cutlines_dir(*d, prefix, get_scaled_all());
                        status_msg = "パイプ展開図 個別出力: " + std::to_string(n) + " ファイル -> " + *d;
                    }
                }
                if (st.results.empty()) ImGui::EndDisabled();
            }
        } else {
            // Manual single/double-end input mode
            bool changed = false;
            if (UiCard _c("手動パイプ設定 (mm / deg)", "##PipeManualCard"); _c) {
                ImGui::SetNextItemWidth(160.0f);
                if (ImGui::InputText("パーツ名", st.manual_name, sizeof(st.manual_name))) changed = true;
                ImGui::SetNextItemWidth(120.0f);
                if (ImGui::InputDouble("削るパイプ径 (mm)", &st.manual_cut_dia, 0.0, 0.0, "%.2f")) changed = true;
                if (ImGui::Checkbox("両端切削 (長さ・位相差考慮)", &st.manual_double_ended)) {
                    changed = true;
                    st.need_fit = true;
                }
                ImGui::Separator();
                ImGui::TextDisabled("End A (下端)");
                ImGui::SetNextItemWidth(120.0f);
                if (ImGui::InputDouble("相手パイプ径 A (mm)", &st.manual_join_dia_a, 0.0, 0.0, "%.2f")) changed = true;
                ImGui::SetNextItemWidth(120.0f);
                if (ImGui::InputDouble("接合角度 A (deg)", &st.manual_angle_a, 0.0, 0.0, "%.2f")) changed = true;

                if (st.manual_double_ended) {
                    ImGui::Separator();
                    ImGui::TextDisabled("End B (上端)");
                    ImGui::SetNextItemWidth(120.0f);
                    if (ImGui::InputDouble("相手パイプ径 B (mm)", &st.manual_join_dia_b, 0.0, 0.0, "%.2f")) changed = true;
                    ImGui::SetNextItemWidth(120.0f);
                    if (ImGui::InputDouble("接合角度 B (deg)", &st.manual_angle_b, 0.0, 0.0, "%.2f")) changed = true;
                    ImGui::Separator();
                    ImGui::SetNextItemWidth(120.0f);
                    if (ImGui::InputDouble("芯間長さ L (mm)", &st.manual_center_length, 0.0, 0.0, "%.2f")) changed = true;
                    ImGui::SetNextItemWidth(120.0f);
                    if (ImGui::InputDouble("位相差 (deg)", &st.manual_phase_deg, 0.0, 0.0, "%.1f")) changed = true;
                } else {
                    ImGui::SetNextItemWidth(120.0f);
                    if (ImGui::InputDouble("基準余白 (mm)", &st.manual_margin_mm, 0.0, 0.0, "%.1f")) changed = true;
                }

                if (changed) {
                    st.manual_dirty = true;
                }
                if (st.manual_result.ok) {
                    ImGui::Separator();
                    ImGui::Text("展開幅 (2πr): %.2f mm", st.manual_result.width);
                    ImGui::Text("全高: %.2f mm", st.manual_result.height);
                    if (st.manual_double_ended) {
                        ImGui::Text("実長: %.2f 〜 %.2f mm",
                                    st.manual_result.min_wall_len_mm, st.manual_result.max_wall_len_mm);
                    }
                } else if (!st.manual_result.error_msg.empty()) {
                    ImGui::TextColored(pal.danger, "%s", st.manual_result.error_msg.c_str());
                }
            }
            if (UiCard _c("DXF 出力", "##PipeManualExportCard"); _c) {
                if (!st.manual_result.ok) ImGui::BeginDisabled();
                if (ImGui::Button("手動展開図 DXF 保存...", ImVec2(-1.0f, 0.0f))) {
                    double sx = std::clamp(st.export_scale_x, 0.1, 10.0);
                    double sy = st.export_scale_uniform ? sx : std::clamp(st.export_scale_y, 0.1, 10.0);
                    auto res = scale_pipe_cutline_result(st.manual_result, sx, sy);
                    std::string def = std::string(st.manual_name) + "_cutline.dxf";
                    if (auto p = save_file_dialog("パイプ展開図 DXF 保存", def, "DXF Files", "*.dxf")) {
                        bool ok = export_pipe_cutline_dxf(*p, res);
                        status_msg = ok ? ("パイプ展開図 DXF 保存: " + *p) : "パイプ展開図 DXF 保存失敗";
                    }
                }
                if (!st.manual_result.ok) ImGui::EndDisabled();
            }
        }

        // Shared Output Scaling Card (applies to both DXF & PDF; compensates paper thickness / printer drift)
        if (UiCard _c("出力倍率 (紙厚・伸縮補正)", "##PipeScaleCard"); _c) {
            ImGui::Checkbox("XY 連動 (一様倍率)", &st.export_scale_uniform);
            ImGui::SameLine();
            if (ImGui::SmallButton("1.0に戻す")) {
                st.export_scale_x = 1.0;
                st.export_scale_y = 1.0;
            }
            if (st.export_scale_uniform) {
                ImGui::SetNextItemWidth(105.0f);
                ImGui::InputDouble("出力倍率", &st.export_scale_x, 0.0, 0.0, "%.4f");
                st.export_scale_x = std::clamp(st.export_scale_x, 0.1, 10.0);
                st.export_scale_y = st.export_scale_x;
            } else {
                ImGui::SetNextItemWidth(105.0f);
                ImGui::InputDouble("周方向 X 倍率", &st.export_scale_x, 0.0, 0.0, "%.4f");
                ImGui::SetNextItemWidth(105.0f);
                ImGui::InputDouble("長手方向 Y 倍率", &st.export_scale_y, 0.0, 0.0, "%.4f");
                st.export_scale_x = std::clamp(st.export_scale_x, 0.1, 10.0);
                st.export_scale_y = std::clamp(st.export_scale_y, 0.1, 10.0);
            }
            st.pdf_opt.scale_x = st.export_scale_x;
            st.pdf_opt.scale_y = st.export_scale_uniform ? st.export_scale_x : st.export_scale_y;
            ImGui::TextDisabled("DXF・PDF 両方に適用 (X:%.2f%% / Y:%.2f%%)",
                                st.pdf_opt.scale_x * 100.0, st.pdf_opt.scale_y * 100.0);
        }

        // Shared 1:1 Printable PDF Export Card (Paper Size + Printer Margin + Tiling)
        if (UiCard _c("PDF 実寸出力 (1:1 印刷用)", "##PipePdfExportCard"); _c) {
            static const char* kPaperNames[] = {
                "A4 (210 x 297 mm)",
                "A3 (297 x 420 mm)",
                "B4 (257 x 364 mm)",
                "B5 (182 x 257 mm)",
                "Letter (216 x 279 mm)",
                "カスタム"
            };
            static const double kPaperW[] = {210.0, 297.0, 257.0, 182.0, 215.9};
            static const double kPaperH[] = {297.0, 420.0, 364.0, 257.0, 279.4};
            static const char* kPaperLbl[] = {"A4", "A3", "B4", "B5", "Letter", "Custom"};

            ImGui::SetNextItemWidth(165.0f);
            if (ImGui::Combo("用紙サイズ", &st.pdf_paper_preset, kPaperNames, 6)) {
                if (st.pdf_paper_preset < 5) {
                    st.pdf_opt.paper_w_mm = kPaperW[st.pdf_paper_preset];
                    st.pdf_opt.paper_h_mm = kPaperH[st.pdf_paper_preset];
                }
                st.pdf_opt.paper_label = kPaperLbl[st.pdf_paper_preset];
            }
            if (st.pdf_paper_preset == 5) {
                ImGui::SetNextItemWidth(95.0f);
                ImGui::InputDouble("用紙幅 (mm)", &st.pdf_opt.paper_w_mm, 0.0, 0.0, "%.1f");
                ImGui::SetNextItemWidth(95.0f);
                ImGui::InputDouble("用紙高 (mm)", &st.pdf_opt.paper_h_mm, 0.0, 0.0, "%.1f");
                st.pdf_opt.paper_label = "Custom";
            }
            static const char* kOrientNames[] = {"自動 (縦優先)", "縦 (Portrait)", "横 (Landscape)"};
            ImGui::SetNextItemWidth(165.0f);
            ImGui::Combo("向き", &st.pdf_opt.orientation, kOrientNames, 3);

            ImGui::SetNextItemWidth(95.0f);
            ImGui::InputDouble("印刷余白 (mm)", &st.pdf_opt.margin_mm, 0.0, 0.0, "%.1f");
            st.pdf_opt.margin_mm = std::clamp(st.pdf_opt.margin_mm, 0.0, 80.0);

            ImGui::SetNextItemWidth(95.0f);
            ImGui::InputDouble("パーツ間隔 (mm)", &st.pdf_opt.part_gap_mm, 0.0, 0.0, "%.1f");
            st.pdf_opt.part_gap_mm = std::clamp(st.pdf_opt.part_gap_mm, 0.0, 50.0);

            ImGui::Checkbox("長尺パーツを自動分割 (タイリング)", &st.pdf_opt.allow_tiling);
            if (st.pdf_opt.allow_tiling) {
                ImGui::SetNextItemWidth(95.0f);
                ImGui::InputDouble("継ぎ目重複 (mm)", &st.pdf_opt.tile_overlap_mm, 0.0, 0.0, "%.1f");
                st.pdf_opt.tile_overlap_mm = std::clamp(st.pdf_opt.tile_overlap_mm, 0.0, 40.0);
            }
            ImGui::Checkbox("50mm 実寸確認スケール印字", &st.pdf_opt.draw_scale_bar);

            double pw = (st.pdf_opt.orientation == 2) ? std::max(st.pdf_opt.paper_w_mm, st.pdf_opt.paper_h_mm)
                                                      : std::min(st.pdf_opt.paper_w_mm, st.pdf_opt.paper_h_mm);
            double ph = (st.pdf_opt.orientation == 2) ? std::min(st.pdf_opt.paper_w_mm, st.pdf_opt.paper_h_mm)
                                                      : std::max(st.pdf_opt.paper_w_mm, st.pdf_opt.paper_h_mm);
            double fh = st.pdf_opt.draw_scale_bar ? 11.0 : 0.0;
            ImGui::TextDisabled("印字可能: %.0f x %.0f mm (余白 %.1f mm)",
                                std::max(0.0, pw - 2.0 * st.pdf_opt.margin_mm),
                                std::max(0.0, ph - 2.0 * st.pdf_opt.margin_mm - fh),
                                st.pdf_opt.margin_mm);

            if (st.mode == 0) {
                bool has_sel = !st.results.empty() && st.selected_idx >= 0 &&
                               st.selected_idx < static_cast<int>(st.results.size()) &&
                               st.results[static_cast<size_t>(st.selected_idx)].ok;
                if (!has_sel) ImGui::BeginDisabled();
                if (draw_accent_button("選択パーツ PDF 保存 (1:1)...", ImVec2(-1.0f, 28.0f))) {
                    const auto& res = st.results[static_cast<size_t>(st.selected_idx)];
                    std::string prefix = cfg.wing_name.empty() ? "wing" : cfg.wing_name;
                    std::string def = prefix + "_" + res.name + "_cutline.pdf";
                    if (auto p = save_file_dialog("パイプ展開図 PDF 保存 (実寸 1:1)", def, "PDF Files", "*.pdf")) {
                        std::string err;
                        int np = export_pipe_cutlines_pdf(*p, {res}, st.pdf_opt, &err);
                        status_msg = (np > 0) ? ("PDF 保存完了 (" + std::to_string(np) + " ページ): " + *p)
                                              : ("PDF 出力失敗: " + err);
                    }
                }
                if (!has_sel) ImGui::EndDisabled();

                if (st.results.empty()) ImGui::BeginDisabled();
                if (ImGui::Button("全パーツ一括 PDF 保存 (1:1)...", ImVec2(-1.0f, 0.0f))) {
                    std::string prefix = cfg.wing_name.empty() ? "wing" : cfg.wing_name;
                    std::string def = prefix + "_all_pipe_cutlines.pdf";
                    if (auto p = save_file_dialog("全パイプ展開図 PDF 保存 (実寸 1:1)", def, "PDF Files", "*.pdf")) {
                        std::string err;
                        int np = export_pipe_cutlines_pdf(*p, st.results, st.pdf_opt, &err);
                        status_msg = (np > 0) ? ("全パーツ PDF 保存完了 (" + std::to_string(np) + " ページ): " + *p)
                                              : ("PDF 出力失敗: " + err);
                    }
                }
                if (st.results.empty()) ImGui::EndDisabled();
            } else {
                if (!st.manual_result.ok) ImGui::BeginDisabled();
                if (draw_accent_button("手動展開図 PDF 保存 (1:1)...", ImVec2(-1.0f, 28.0f))) {
                    std::string def = std::string(st.manual_name) + "_cutline.pdf";
                    if (auto p = save_file_dialog("パイプ展開図 PDF 保存 (実寸 1:1)", def, "PDF Files", "*.pdf")) {
                        std::string err;
                        int np = export_pipe_cutlines_pdf(*p, {st.manual_result}, st.pdf_opt, &err);
                        status_msg = (np > 0) ? ("PDF 保存完了 (" + std::to_string(np) + " ページ): " + *p)
                                              : ("PDF 出力失敗: " + err);
                    }
                }
                if (!st.manual_result.ok) ImGui::EndDisabled();
            }
        }
    }
    ImGui::EndChild();

    ImGui::SameLine();

    // Right panel: interactive 2D CAD preview of the selected wrap template
    const PipeCutlineResult* active_res = nullptr;
    if (st.mode == 0) {
        if (st.selected_idx >= 0 && st.selected_idx < static_cast<int>(st.results.size())) {
            active_res = &st.results[static_cast<size_t>(st.selected_idx)];
        }
    } else {
        active_res = &st.manual_result;
    }

    ImGui::BeginChild("PipeCutRightCanvas", ImVec2(0.0f, 0.0f), false,
                      ImGuiWindowFlags_NoScrollbar | ImGuiWindowFlags_NoScrollWithMouse);
    {
        if (ImGui::Button("全体表示 (Fit)")) st.need_fit = true;
        ImGui::SameLine();
        if (st.mode == 0) {
            ImGui::Checkbox("平面形ビュー", &st.show_planform);
            ImGui::SameLine();
        }
        ImGui::TextColored(ImVec4(0.22f, 0.85f, 0.98f, 1.0f), "■ End A 切削線");
        ImGui::SameLine();
        ImGui::TextColored(ImVec4(0.20f, 0.88f, 0.55f, 1.0f), "■ End B 切削線");
        ImGui::SameLine();
        ImGui::TextColored(ImVec4(0.86f, 0.90f, 0.96f, 1.0f), "■ 外枠/30mm基準線");
        ImGui::SameLine();
        ImGui::TextColored(ImVec4(0.98f, 0.75f, 0.25f, 1.0f), "■ 軸線 (±90°)");

        ImVec2 avail_all = ImGui::GetContentRegionAvail();
        bool draw_pf = (st.mode == 0 && st.show_planform && !cfg.y_positions.empty());
        float pf_h = draw_pf ? std::clamp(avail_all.y * 0.30f, 180.0f, 235.0f) : 0.0f;
        float pf_gap = draw_pf ? 6.0f : 0.0f;

        ImVec2 p0 = ImGui::GetCursorScreenPos();
        ImVec2 sz(std::max(64.0f, avail_all.x), std::max(64.0f, avail_all.y - pf_h - pf_gap));

        ImGui::InvisibleButton("##PipeCutCanvasBtn", sz,
                               ImGuiButtonFlags_MouseButtonLeft |
                               ImGuiButtonFlags_MouseButtonMiddle |
                               ImGuiButtonFlags_MouseButtonRight);
        bool hovered = ImGui::IsItemHovered();
        ImGuiIO& io = ImGui::GetIO();

        // Compute bounding box including the 30mm left reference protrusion
        double bx0 = -40.0, bx1 = 40.0, by0 = 0.0, by1 = 100.0;
        if (active_res && active_res->ok) {
            bx0 = -active_res->width * 0.5 - 32.0;
            bx1 = active_res->width * 0.5 + 8.0;
            by0 = active_res->y_min - 8.0;
            by1 = active_res->y_max + 8.0;
        }
        auto fit_cam = [&]() {
            double bw = std::max(bx1 - bx0, 10.0);
            double bh = std::max(by1 - by0, 10.0);
            st.cam_cx = 0.5 * (bx0 + bx1);
            st.cam_cy = 0.5 * (by0 + by1);
            double sx = (static_cast<double>(sz.x) * 0.86) / bw;
            double sy = (static_cast<double>(sz.y) * 0.84) / bh;
            st.cam_scale = std::clamp(std::min(sx, sy), 0.1, 40.0);
            st.need_fit = false;
        };
        if (st.need_fit) fit_cam();

        if (hovered) {
            if (ImGui::IsMouseDragging(ImGuiMouseButton_Left) ||
                ImGui::IsMouseDragging(ImGuiMouseButton_Middle) ||
                ImGui::IsMouseDragging(ImGuiMouseButton_Right)) {
                st.cam_cx -= static_cast<double>(io.MouseDelta.x) / st.cam_scale;
                st.cam_cy += static_cast<double>(io.MouseDelta.y) / st.cam_scale;
            }
            if (io.MouseWheel != 0.0f) {
                double mx = static_cast<double>(io.MousePos.x - p0.x);
                double my = static_cast<double>(io.MousePos.y - p0.y);
                double wx_b = st.cam_cx + (mx - 0.5 * sz.x) / st.cam_scale;
                double wy_b = st.cam_cy - (my - 0.5 * sz.y) / st.cam_scale;
                st.cam_scale = std::clamp(st.cam_scale * std::pow(1.15, static_cast<double>(io.MouseWheel)), 0.1, 60.0);
                st.cam_cx = wx_b - (mx - 0.5 * sz.x) / st.cam_scale;
                st.cam_cy = wy_b + (my - 0.5 * sz.y) / st.cam_scale;
            }
            if (ImGui::IsMouseDoubleClicked(ImGuiMouseButton_Left) ||
                (ImGui::IsKeyPressed(ImGuiKey_R) && !io.WantTextInput)) {
                fit_cam();
            }
        }

        auto to_pt = [&](double wx, double wy) -> ImVec2 {
            return ImVec2(
                p0.x + static_cast<float>(0.5 * sz.x + (wx - st.cam_cx) * st.cam_scale),
                p0.y + static_cast<float>(0.5 * sz.y - (wy - st.cam_cy) * st.cam_scale));
        };

        ImDrawList* dl = ImGui::GetWindowDrawList();
        dl->PushClipRect(p0, ImVec2(p0.x + sz.x, p0.y + sz.y), true);
        dl->AddRectFilled(p0, ImVec2(p0.x + sz.x, p0.y + sz.y), pal.canvas_bg);

        // Adaptive mm grid
        double step = 50.0;
        if (st.cam_scale * 50.0 > 180.0) step = 20.0;
        if (st.cam_scale * 20.0 > 160.0) step = 10.0;
        if (st.cam_scale * 10.0 > 180.0) step = 5.0;
        if (st.cam_scale * 50.0 < 40.0) step = 100.0;

        double gx0 = st.cam_cx - 0.5 * sz.x / st.cam_scale;
        double gx1 = st.cam_cx + 0.5 * sz.x / st.cam_scale;
        double gy0 = st.cam_cy - 0.5 * sz.y / st.cam_scale;
        double gy1 = st.cam_cy + 0.5 * sz.y / st.cam_scale;
        for (double gx = std::floor(gx0 / step) * step; gx <= gx1; gx += step) {
            float sx = to_pt(gx, 0.0).x;
            bool major = std::abs(gx) < 1e-6;
            dl->AddLine(ImVec2(sx, p0.y), ImVec2(sx, p0.y + sz.y), major ? pal.grid_major : pal.grid_minor, 1.0f);
            char lb[24];
            std::snprintf(lb, sizeof(lb), "%.0f", gx);
            dl->AddText(ImVec2(sx + 3.0f, p0.y + sz.y - 18.0f), IM_COL32(130, 145, 165, 190), lb);
        }
        for (double gy = std::floor(gy0 / step) * step; gy <= gy1; gy += step) {
            float sy = to_pt(0.0, gy).y;
            bool major = std::abs(gy) < 1e-6;
            dl->AddLine(ImVec2(p0.x, sy), ImVec2(p0.x + sz.x, sy), major ? pal.grid_major : pal.grid_minor, 1.0f);
            char lb[24];
            std::snprintf(lb, sizeof(lb), "%.0f", gy);
            dl->AddText(ImVec2(p0.x + 5.0f, sy - 14.0f), IM_COL32(130, 145, 165, 190), lb);
        }

        if (active_res && active_res->ok) {
            // Frame & reference lines (including 30mm left horizontal protrusion)
            ImU32 frame_col = (current_theme_mode() == ThemeMode::Dark)
                                  ? IM_COL32(215, 225, 240, 220)
                                  : IM_COL32(45, 55, 72, 220);
            for (const auto& s : active_res->frame_lines) {
                dl->AddLine(to_pt(s.x1, s.y1), to_pt(s.x2, s.y2), frame_col, 1.4f);
            }
            // Axis lines (dashed amber)
            ImU32 axis_col = IM_COL32(245, 185, 55, 220);
            for (const auto& s : active_res->axis_lines) {
                ImVec2 a = to_pt(s.x1, s.y1);
                ImVec2 b = to_pt(s.x2, s.y2);
                float dx = b.x - a.x, dy = b.y - a.y;
                float len = std::hypot(dx, dy);
                if (len > 1.0f) {
                    const float dash = 7.0f, gap = 5.0f;
                    for (float d = 0.0f; d < len; d += dash + gap) {
                        float d2 = std::min(d + dash, len);
                        ImVec2 q1(a.x + dx * (d / len), a.y + dy * (d / len));
                        ImVec2 q2(a.x + dx * (d2 / len), a.y + dy * (d2 / len));
                        dl->AddLine(q1, q2, axis_col, 1.4f);
                    }
                }
            }
            // Cutline A (cyan)
            for (const auto& s : active_res->cut_lines_a) {
                dl->AddLine(to_pt(s.x1, s.y1), to_pt(s.x2, s.y2), IM_COL32(56, 215, 250, 255), 2.3f);
            }
            // Cutline B (emerald, for double-ended parts)
            for (const auto& s : active_res->cut_lines_b) {
                dl->AddLine(to_pt(s.x1, s.y1), to_pt(s.x2, s.y2), IM_COL32(52, 225, 140, 255), 2.3f);
            }
            // Label texts (avoid vertical overlap at low zoom)
            float prev_ty = -1e9f;
            for (const auto& t : active_res->texts) {
                ImVec2 tp = to_pt(t.x, t.y);
                ImVec2 tsz = ImGui::CalcTextSize(t.content.c_str());
                float ty = tp.y - tsz.y * 0.5f;
                if (std::abs(ty - prev_ty) < tsz.y + 2.0f) {
                    ty = prev_ty + tsz.y + 2.0f;
                }
                dl->AddText(ImVec2(tp.x - tsz.x * 0.5f, ty), frame_col, t.content.c_str());
                prev_ty = ty;
            }

            // Top HUD bar
            double mx = static_cast<double>(io.MousePos.x - p0.x);
            double my = static_cast<double>(io.MousePos.y - p0.y);
            double wx = st.cam_cx + (mx - 0.5 * sz.x) / st.cam_scale;
            double wy = st.cam_cy - (my - 0.5 * sz.y) / st.cam_scale;
            char hud[240];
            if (active_res->double_ended) {
                std::snprintf(hud, sizeof(hud),
                              "%s [両端] | D%.1f mm (周長 %.2f mm) | 芯間L=%.1f mm | 実長 %.1f〜%.1f mm | Cursor: (%.1f, %.1f) mm",
                              active_res->name.c_str(), active_res->cut_diameter, active_res->width,
                              active_res->center_length_mm, active_res->min_wall_len_mm, active_res->max_wall_len_mm,
                              wx, wy);
            } else {
                std::snprintf(hud, sizeof(hud),
                              "%s [片端] | D%.1f mm -> D%.1f mm @ %.1f° | 周長 %.2f mm | 全高 %.1f mm | Cursor: (%.1f, %.1f) mm",
                              active_res->name.c_str(), active_res->cut_diameter, active_res->join_dia_a,
                              active_res->angle_a_deg, active_res->width, active_res->height, wx, wy);
            }
            dl->AddRectFilled(ImVec2(p0.x + 10.0f, p0.y + 10.0f),
                              ImVec2(p0.x + sz.x - 10.0f, p0.y + 34.0f),
                              IM_COL32(15, 17, 22, 200), 4.0f);
            dl->AddText(ImVec2(p0.x + 18.0f, p0.y + 15.0f), IM_COL32(225, 235, 248, 245), hud);
        } else {
            const char* msg = (active_res && !active_res->error_msg.empty())
                                  ? active_res->error_msg.c_str()
                                  : "表示するパイプパーツがありません。左パネルでパーツを選択するか手動入力モードを使用してください。";
            dl->AddText(ImVec2(p0.x + 20.0f, p0.y + 24.0f), IM_COL32(210, 170, 120, 230), msg);
        }
        dl->PopClipRect();

        // ============================================================
        // Bottom Locator Panel: Wing Planform (Y-X) + Cross-Section (X-Z)
        // ============================================================
        if (draw_pf) {
            ImGui::Dummy(ImVec2(0.0f, pf_gap));
            ImVec2 loc_p0 = ImGui::GetCursorScreenPos();
            float total_w = std::max(120.0f, avail_all.x);
            float xsec_w = std::clamp(total_w * 0.28f, 180.0f, 290.0f);
            float pf_w = std::max(120.0f, total_w - xsec_w - 6.0f);

            // --- 1. Planform Locator (left) ---
            ImVec2 pf_p0 = loc_p0;
            ImVec2 pf_sz(pf_w, pf_h);
            ImGui::InvisibleButton("##PipePlanformBtn", pf_sz, ImGuiButtonFlags_MouseButtonLeft);
            bool pf_clicked = ImGui::IsItemClicked(ImGuiMouseButton_Left);
            ImVec2 pf_mpos = ImGui::GetMousePos();

            dl->PushClipRect(pf_p0, ImVec2(pf_p0.x + pf_sz.x, pf_p0.y + pf_sz.y), true);
            dl->AddRectFilled(pf_p0, ImVec2(pf_p0.x + pf_sz.x, pf_p0.y + pf_sz.y), pal.canvas_bg, 4.0f);
            dl->AddRect(pf_p0, ImVec2(pf_p0.x + pf_sz.x, pf_p0.y + pf_sz.y),
                        ImGui::ColorConvertFloat4ToU32(pal.border_strong), 4.0f, 0, 1.0f);

            bool center = is_center_wing(cfg.wing_type);
            double y_lo = cfg.y_positions.front();
            double y_hi = cfg.y_positions.back();
            double y_min = center ? y_lo : std::min(y_lo, -cfg.joint_length);
            double y_max = y_hi;
            double half_span = std::max(center ? (cfg.wing_span * 0.5) : cfg.wing_span, 1.0);

            auto chord_le_te = [&](double y) -> std::pair<double, double> {
                double t = center ? std::clamp(std::abs(y) / half_span, 0.0, 1.0)
                                  : std::clamp(y / std::max(cfg.wing_span, 1.0), 0.0, 1.0);
                double ch = cfg.chord_root * (1.0 - t) + cfg.chord_tip * t;
                double sp = cfg.spar_pos_root * (1.0 - t) + cfg.spar_pos_tip * t;
                return {-ch * (sp / 100.0), ch * (1.0 - sp / 100.0)};
            };
            auto [le0, te0] = chord_le_te(y_lo);
            auto [le1, te1] = chord_le_te(y_hi);
            double x_min = std::min(le0, le1);
            double x_max = std::max(te0, te1);

            double bw = std::max(y_max - y_min, 10.0);
            double bh = std::max(x_max - x_min, 10.0);
            double sc = std::min((pf_sz.x - 28.0) / bw, (pf_sz.y - 36.0) / bh);
            double cx_w = 0.5 * (y_min + y_max);
            double cy_w = 0.5 * (x_min + x_max);
            auto pf_pt = [&](double y_s, double x_c) -> ImVec2 {
                // U = span Y (left->right), V = chord X (LE up, TE down — matches draw_planform_viewport)
                return ImVec2(
                    pf_p0.x + static_cast<float>(0.5 * pf_sz.x + (y_s - cx_w) * sc),
                    pf_p0.y + static_cast<float>(0.54 * pf_sz.y + (x_c - cy_w) * sc));
            };

            // Wing outline & ribs
            ImU32 rib_col = IM_COL32(85, 105, 130, 110);
            for (double yr : cfg.y_positions) {
                auto [ler, ter] = chord_le_te(yr);
                dl->AddLine(pf_pt(yr, ler), pf_pt(yr, ter), rib_col, 1.0f);
            }
            ImU32 wing_col = IM_COL32(75, 200, 155, 200);
            dl->AddLine(pf_pt(y_lo, le0), pf_pt(y_hi, le1), wing_col, 1.8f);
            dl->AddLine(pf_pt(y_lo, te0), pf_pt(y_hi, te1), wing_col, 1.8f);
            dl->AddLine(pf_pt(y_lo, le0), pf_pt(y_lo, te0), wing_col, 1.4f);
            dl->AddLine(pf_pt(y_hi, le1), pf_pt(y_hi, te1), wing_col, 1.4f);

            // Main Spar
            auto [d0, _dv0] = get_main_spar_dia_at_y(cfg, y_lo);
            auto [d1, _dv1] = get_main_spar_dia_at_y(cfg, y_hi);
            dl->AddQuadFilled(pf_pt(y_min, -d0 * 0.5), pf_pt(y_hi, -d1 * 0.5),
                              pf_pt(y_hi, d1 * 0.5), pf_pt(y_min, d0 * 0.5),
                              IM_COL32(190, 65, 75, 130));
            dl->AddLine(pf_pt(y_min, 0.0), pf_pt(y_hi, 0.0), IM_COL32(235, 95, 105, 180), 1.2f);

            // Straight Rear Spar reference line (always visible for context)
            if (cfg.rear_spar_dia > 0.0 && cfg.rear_spar_dx_root) {
                double s_rad = -cfg.base_aoa * 3.14159265358979323846 / 180.0;
                double cs = std::cos(s_rad), sn = std::sin(s_rad);
                double rdx0 = *cfg.rear_spar_dx_root;
                double rdx1 = cfg.rear_spar_dx_tip.value_or(rdx0);
                double rdy0 = cfg.rear_spar_dy_root.value_or(0.0);
                double rdy1 = cfg.rear_spar_dy_tip.value_or(rdy0);
                auto rx_at = [&](double y) -> double {
                    double t = std::clamp(std::abs(y) / half_span, 0.0, 1.0);
                    double dx = rdx0 * (1.0 - t) + rdx1 * t;
                    double dy = rdy0 * (1.0 - t) + rdy1 * t;
                    return dx * cs - dy * sn;
                };
                bool co = cfg.rear_spar_cutoff_act && cfg.rear_spar_main_conn > cfg.rear_spar_cutoff_start + 1e-3;
                double ry0 = co ? (center ? std::max(y_lo, -cfg.rear_spar_cutoff_start) : y_lo) : y_lo;
                double ry1 = co ? std::min(y_hi, cfg.rear_spar_cutoff_start) : y_hi;
                if (ry1 > ry0 + 1e-3) {
                    dl->AddLine(pf_pt(ry0, rx_at(ry0)), pf_pt(ry1, rx_at(ry1)), IM_COL32(245, 165, 60, 175), 2.0f);
                }
            }

            // Draw all extracted pipe parts (dimmed) + hit-test for click-to-select
            std::vector<int> hit_candidates;
            for (int i = 0; i < static_cast<int>(st.parts.size()); ++i) {
                const auto& sp = st.parts[static_cast<size_t>(i)];
                ImVec2 qa = pf_pt(sp.p_a[1], sp.p_a[0]);
                ImVec2 qb = pf_pt(sp.p_b[1], sp.p_b[0]);
                bool is_sel = (i == st.selected_idx);
                if (!is_sel) {
                    ImU32 c = (sp.category == "DiagSpar") ? IM_COL32(180, 145, 255, 165)
                            : (sp.category == "RearSpar") ? IM_COL32(245, 165, 60, 155)
                                                          : IM_COL32(130, 180, 220, 155);
                    dl->AddLine(qa, qb, c, 2.2f);
                }
                if (pf_clicked) {
                    // Distance from mouse to segment qa-qb
                    float vx = qb.x - qa.x, vy = qb.y - qa.y;
                    float l2 = vx * vx + vy * vy;
                    float t = (l2 > 1e-3f) ? std::clamp(((pf_mpos.x - qa.x) * vx + (pf_mpos.y - qa.y) * vy) / l2, 0.0f, 1.0f) : 0.0f;
                    float px = qa.x + t * vx, py = qa.y + t * vy;
                    float dist = std::hypot(pf_mpos.x - px, pf_mpos.y - py);
                    if (dist <= 11.0f) hit_candidates.push_back(i);
                }
            }
            if (pf_clicked && !hit_candidates.empty()) {
                // Cycle through overlapping parts (e.g. V/Y upper & lower connectors at same Y)
                int next_sel = hit_candidates.front();
                for (size_t k = 0; k < hit_candidates.size(); ++k) {
                    if (hit_candidates[k] == st.selected_idx) {
                        next_sel = hit_candidates[(k + 1) % hit_candidates.size()];
                        break;
                    }
                }
                st.selected_idx = next_sel;
                st.need_fit = true;
            }

            // Highlight selected part on Planform
            if (st.selected_idx >= 0 && st.selected_idx < static_cast<int>(st.parts.size())) {
                const auto& sp = st.parts[static_cast<size_t>(st.selected_idx)];
                ImVec2 qa = pf_pt(sp.p_a[1], sp.p_a[0]);
                ImVec2 qb = pf_pt(sp.p_b[1], sp.p_b[0]);
                dl->AddLine(qa, qb, IM_COL32(255, 235, 70, 110), 8.5f);
                dl->AddLine(qa, qb, IM_COL32(255, 240, 85, 255), 3.2f);
                // End A (cyan) & End B (emerald)
                dl->AddCircleFilled(qa, 4.5f, IM_COL32(56, 215, 250, 255));
                dl->AddText(ImVec2(qa.x + 5.0f, qa.y - 12.0f), IM_COL32(56, 215, 250, 255), "A");
                if (sp.double_ended) {
                    dl->AddCircleFilled(qb, 4.5f, IM_COL32(52, 225, 140, 255));
                    dl->AddText(ImVec2(qb.x + 5.0f, qb.y - 12.0f), IM_COL32(52, 225, 140, 255), "B");
                }
            }

            dl->AddRectFilled(ImVec2(pf_p0.x + 6.0f, pf_p0.y + 4.0f),
                              ImVec2(pf_p0.x + 255.0f, pf_p0.y + 23.0f),
                              IM_COL32(15, 17, 22, 195), 3.0f);
            dl->AddText(ImVec2(pf_p0.x + 11.0f, pf_p0.y + 6.0f), IM_COL32(220, 232, 248, 240),
                        "平面形ロケータ (クリックでパーツ選択)");
            dl->PopClipRect();

            // --- 2. Cross-Section Locator (right: X-Z at selected part's Y) ---
            ImVec2 xs_p0(pf_p0.x + pf_w + 6.0f, loc_p0.y);
            ImVec2 xs_sz(xsec_w, pf_h);
            dl->PushClipRect(xs_p0, ImVec2(xs_p0.x + xs_sz.x, xs_p0.y + xs_sz.y), true);
            dl->AddRectFilled(xs_p0, ImVec2(xs_p0.x + xs_sz.x, xs_p0.y + xs_sz.y), pal.canvas_bg, 4.0f);
            dl->AddRect(xs_p0, ImVec2(xs_p0.x + xs_sz.x, xs_p0.y + xs_sz.y),
                        ImGui::ColorConvertFloat4ToU32(pal.border_strong), 4.0f, 0, 1.0f);

            if (st.selected_idx >= 0 && st.selected_idx < static_cast<int>(st.parts.size())) {
                const auto& sel_sp = st.parts[static_cast<size_t>(st.selected_idx)];
                double y_ref = 0.5 * (sel_sp.p_a[1] + sel_sp.p_b[1]);
                auto [mdh, mdv] = get_main_spar_dia_at_y(cfg, y_ref);
                double mr_h = std::max(mdh * 0.5, 5.0);
                double mr_v = std::max(mdv * 0.5, 5.0);

                // Collect bounding box in X-Z for main spar + sibling parts near y_ref
                double xmin_s = -mr_h - 15.0, xmax_s = mr_h + 15.0;
                double zmin_s = -mr_v - 15.0, zmax_s = mr_v + 15.0;
                std::vector<int> near_parts;
                for (int i = 0; i < static_cast<int>(st.parts.size()); ++i) {
                    const auto& p = st.parts[static_cast<size_t>(i)];
                    bool same_y = (std::abs(p.p_a[1] - sel_sp.p_a[1]) < 2.0 && std::abs(p.p_b[1] - sel_sp.p_b[1]) < 2.0);
                    if (i == st.selected_idx || same_y) {
                        near_parts.push_back(i);
                        xmin_s = std::min({xmin_s, p.p_a[0] - 15.0, p.p_b[0] - 15.0});
                        xmax_s = std::max({xmax_s, p.p_a[0] + 15.0, p.p_b[0] + 15.0});
                        zmin_s = std::min({zmin_s, p.p_a[2] - 15.0, p.p_b[2] - 15.0});
                        zmax_s = std::max({zmax_s, p.p_a[2] + 15.0, p.p_b[2] + 15.0});
                    }
                }
                double xsc = std::min((xs_sz.x - 24.0) / std::max(xmax_s - xmin_s, 10.0),
                                      (xs_sz.y - 38.0) / std::max(zmax_s - zmin_s, 10.0));
                double xcx = 0.5 * (xmin_s + xmax_s);
                double xcz = 0.5 * (zmin_s + zmax_s);
                auto xs_pt = [&](double x_c, double z_c) -> ImVec2 {
                    return ImVec2(
                        xs_p0.x + static_cast<float>(0.5 * xs_sz.x + (x_c - xcx) * xsc),
                        xs_p0.y + static_cast<float>(0.56 * xs_sz.y - (z_c - xcz) * xsc));
                };

                // Main spar ellipse in X-Z
                std::vector<ImVec2> ms_pts;
                ms_pts.reserve(32);
                for (int k = 0; k < 32; ++k) {
                    double a = 2.0 * 3.14159265358979323846 * k / 32.0;
                    ms_pts.push_back(xs_pt(mr_h * std::cos(a), mr_v * std::sin(a)));
                }
                dl->AddConvexPolyFilled(ms_pts.data(), static_cast<int>(ms_pts.size()), IM_COL32(190, 65, 75, 110));
                dl->AddPolyline(ms_pts.data(), static_cast<int>(ms_pts.size()), IM_COL32(235, 95, 105, 220), ImDrawFlags_Closed, 1.5f);

                // Rear spar circle if present
                if (cfg.rear_spar_dia > 0.0 && sel_sp.end_a.target_name == "RearSpar") {
                    ImVec2 rc = xs_pt(sel_sp.end_a.origin[0], sel_sp.end_a.origin[2]);
                    float rr = std::max(3.0f, static_cast<float>(cfg.rear_spar_dia * 0.5 * xsc));
                    dl->AddCircleFilled(rc, rr, IM_COL32(245, 165, 60, 120), 20);
                    dl->AddCircle(rc, rr, IM_COL32(245, 175, 70, 230), 20, 1.4f);
                }

                // Draw sibling pipes at same Y (dimmed), then selected pipe (highlighted)
                for (int idx : near_parts) {
                    if (idx == st.selected_idx) continue;
                    const auto& p = st.parts[static_cast<size_t>(idx)];
                    dl->AddLine(xs_pt(p.p_a[0], p.p_a[2]), xs_pt(p.p_b[0], p.p_b[2]), IM_COL32(130, 175, 215, 150), 2.5f);
                }
                ImVec2 sa = xs_pt(sel_sp.p_a[0], sel_sp.p_a[2]);
                ImVec2 sb = xs_pt(sel_sp.p_b[0], sel_sp.p_b[2]);
                dl->AddLine(sa, sb, IM_COL32(255, 235, 70, 110), 8.0f);
                dl->AddLine(sa, sb, IM_COL32(255, 240, 85, 255), 3.0f);
                dl->AddCircleFilled(sa, 4.5f, IM_COL32(56, 215, 250, 255));
                dl->AddText(ImVec2(sa.x + 5.0f, sa.y - 12.0f), IM_COL32(56, 215, 250, 255), "A");
                if (sel_sp.double_ended) {
                    dl->AddCircleFilled(sb, 4.5f, IM_COL32(52, 225, 140, 255));
                    dl->AddText(ImVec2(sb.x + 5.0f, sb.y - 12.0f), IM_COL32(52, 225, 140, 255), "B");
                }
            }

            dl->AddRectFilled(ImVec2(xs_p0.x + 6.0f, xs_p0.y + 4.0f),
                              ImVec2(xs_p0.x + xs_sz.x - 6.0f, xs_p0.y + 23.0f),
                              IM_COL32(15, 17, 22, 195), 3.0f);
            dl->AddText(ImVec2(xs_p0.x + 11.0f, xs_p0.y + 6.0f), IM_COL32(220, 232, 248, 240),
                        "断面ビュー (X-Z / 上下判別)");
            dl->PopClipRect();
        }
    }
    ImGui::EndChild();
    return req_rebuild;
}

}  // namespace winggen
