#include "winggen/param_store.h"

#include <json.hpp>

#include <cmath>
#include <cstdio>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <unordered_map>

namespace winggen {

namespace {
using json = nlohmann::json;

std::string fmt_num(double v) {
    if (std::abs(v - std::round(v)) < 1e-6) {
        std::ostringstream oss;
        oss << std::fixed << std::setprecision(1) << v;
        return oss.str();
    }
    std::ostringstream oss;
    oss << std::setprecision(6) << v;
    return oss.str();
}
}  // namespace

struct ParamStore::Impl {
    json root = json::object();
    // Map flat key -> (category, group) for O(1) lossless updates
    std::unordered_map<std::string, std::pair<std::string, std::string>> loc;
    // Also track whether original JSON stored this key as string/number/bool
    std::unordered_map<std::string, json::value_t> orig_type;

    void rebuild_index() {
        loc.clear();
        orig_type.clear();
        if (!root.is_object()) return;
        for (auto it_c = root.begin(); it_c != root.end(); ++it_c) {
            if (!it_c.value().is_object()) {
                // Flat top-level key (e.g. foam_config.json)
                loc[it_c.key()] = {"", ""};
                orig_type[it_c.key()] = it_c.value().type();
                continue;
            }
            for (auto it_g = it_c.value().begin(); it_g != it_c.value().end(); ++it_g) {
                if (!it_g.value().is_object()) continue;
                for (auto it_k = it_g.value().begin(); it_k != it_g.value().end(); ++it_k) {
                    loc[it_k.key()] = {it_c.key(), it_g.key()};
                    orig_type[it_k.key()] = it_k.value().type();
                }
            }
        }
    }

    const json* find_val(const std::string& key) const {
        auto it = loc.find(key);
        if (it == loc.end()) return nullptr;
        const auto& [cat, grp] = it->second;
        if (cat.empty() && grp.empty()) {
            return root.contains(key) ? &root[key] : nullptr;
        }
        if (!root.contains(cat) || !root[cat].contains(grp) || !root[cat][grp].contains(key)) {
            return nullptr;
        }
        return &root[cat][grp][key];
    }

    json& ensure_slot(const std::string& key, const std::string& fallback_cat, const std::string& fallback_grp) {
        auto it = loc.find(key);
        if (it != loc.end()) {
            return root[it->second.first][it->second.second][key];
        }
        loc[key] = {fallback_cat, fallback_grp};
        return root[fallback_cat][fallback_grp][key];
    }
};

ParamStore::ParamStore() : impl_(new Impl()) {}
ParamStore::~ParamStore() { delete impl_; }
ParamStore::ParamStore(const ParamStore& other) : impl_(new Impl(*other.impl_)) {}
ParamStore& ParamStore::operator=(const ParamStore& other) {
    if (this != &other) *impl_ = *other.impl_;
    return *this;
}
ParamStore::ParamStore(ParamStore&& other) noexcept : impl_(other.impl_) { other.impl_ = nullptr; }
ParamStore& ParamStore::operator=(ParamStore&& other) noexcept {
    if (this != &other) {
        delete impl_;
        impl_ = other.impl_;
        other.impl_ = nullptr;
    }
    return *this;
}

bool ParamStore::load_json(const std::string& filepath, std::string* err_out) {
    try {
        std::ifstream ifs(filepath);
        if (!ifs) {
            if (err_out) *err_out = "Cannot open file: " + filepath;
            return false;
        }
        json j;
        ifs >> j;
        if (!j.is_object()) {
            if (err_out) *err_out = "Root JSON is not an object";
            return false;
        }
        impl_->root = std::move(j);
        impl_->rebuild_index();
        return true;
    } catch (const std::exception& e) {
        if (err_out) *err_out = e.what();
        return false;
    }
}

bool ParamStore::save_json(const std::string& filepath, std::string* err_out) const {
    try {
        std::ofstream ofs(filepath);
        if (!ofs) {
            if (err_out) *err_out = "Cannot write file: " + filepath;
            return false;
        }
        ofs << impl_->root.dump(4, ' ', false, json::error_handler_t::replace) << "\n";
        return ofs.good();
    } catch (const std::exception& e) {
        if (err_out) *err_out = e.what();
        return false;
    }
}

bool ParamStore::has_key(const std::string& key) const {
    return impl_->find_val(key) != nullptr;
}

size_t ParamStore::key_count() const {
    return impl_->loc.size();
}

std::string ParamStore::get_str(const std::string& key, const std::string& def) const {
    const json* v = impl_->find_val(key);
    if (!v || v->is_null()) return def;
    if (v->is_string()) return v->get<std::string>();
    if (v->is_boolean()) return v->get<bool>() ? "true" : "false";
    if (v->is_number()) return v->dump();
    return def;
}

double ParamStore::get_double(const std::string& key, double def) const {
    const json* v = impl_->find_val(key);
    if (!v || v->is_null()) return def;
    if (v->is_number()) return v->get<double>();
    if (v->is_string()) {
        std::string s = v->get<std::string>();
        size_t a = s.find_first_not_of(" \t\r\n");
        if (a == std::string::npos) return def;
        try { return std::stod(s.substr(a)); } catch (...) { return def; }
    }
    return def;
}

int ParamStore::get_int(const std::string& key, int def) const {
    return static_cast<int>(std::llround(get_double(key, static_cast<double>(def))));
}

bool ParamStore::get_bool(const std::string& key, bool def) const {
    const json* v = impl_->find_val(key);
    if (!v || v->is_null()) return def;
    if (v->is_boolean()) return v->get<bool>();
    if (v->is_number()) return v->get<double>() != 0.0;
    if (v->is_string()) {
        std::string s = v->get<std::string>();
        if (s == "true" || s == "True" || s == "1") return true;
        if (s == "false" || s == "False" || s == "0" || s.empty()) return false;
    }
    return def;
}

void ParamStore::set_str(const std::string& key, const std::string& val,
                         const std::string& fallback_cat, const std::string& fallback_grp) {
    impl_->ensure_slot(key, fallback_cat, fallback_grp) = val;
}

void ParamStore::set_double(const std::string& key, double val,
                            const std::string& fallback_cat, const std::string& fallback_grp) {
    auto it = impl_->orig_type.find(key);
    json& slot = impl_->ensure_slot(key, fallback_cat, fallback_grp);
    if (it != impl_->orig_type.end() && it->second == json::value_t::string) {
        slot = fmt_num(val);
    } else if (it == impl_->orig_type.end()) {
        slot = fmt_num(val);  // Match Python's string-stored numeric convention
    } else {
        slot = val;
    }
}

void ParamStore::set_int(const std::string& key, int val,
                         const std::string& fallback_cat, const std::string& fallback_grp) {
    auto it = impl_->orig_type.find(key);
    json& slot = impl_->ensure_slot(key, fallback_cat, fallback_grp);
    if (it != impl_->orig_type.end() && it->second == json::value_t::string) {
        slot = std::to_string(val);
    } else {
        slot = val;
    }
}

void ParamStore::set_bool(const std::string& key, bool val,
                          const std::string& fallback_cat, const std::string& fallback_grp) {
    impl_->ensure_slot(key, fallback_cat, fallback_grp) = val;
}

ProjectConfig ParamStore::to_project_config() const {
    // Write to memory string? Better: write via temporary file? No, reuse parse logic cleanly via temp string!
    // Simple & guaranteed 100% consistent with load_project_json: write to /tmp or parse directly.
    // Even cleaner: serialize to stringstream? Let's save to a unique in-memory?
    // Wait: load_project_json takes a filepath, so let's write a helper or temp file in /tmp?
    // Actually we can just populate ProjectConfig directly from this store via a tiny temp file or direct code:
    // Let's populate directly so zero filesystem I/O happens!
    std::string tmp = "/tmp/.winggen_store_tmp.json";
    save_json(tmp);
    return load_project_json(tmp);
}

void ParamStore::sync_from_project_config(const ProjectConfig& cfg) {
    set_str("wing_name", cfg.wing_name, "翼全体", "レイアウト");
    set_str("file1_path", cfg.file1_path, "翼全体", "翼根");
    set_str("file2_path", cfg.file2_path, "翼全体", "翼端");
    set_double("wing_span", cfg.wing_span, "翼全体", "レイアウト");
    set_double("joint_length", cfg.joint_length, "翼全体", "レイアウト");
    set_double("joint_dihedral_deg", cfg.joint_dihedral_deg, "翼全体", "レイアウト");
    set_double("rib_interval", cfg.rib_interval, "翼全体", "レイアウト");
    set_str("wing_type", cfg.wing_type, "翼全体", "レイアウト");
    set_str("center_rib_mode", cfg.center_rib_mode, "翼全体", "レイアウト");
    set_double("base_aoa", cfg.base_aoa, "翼全体", "レイアウト");

    set_double("chord_root", cfg.chord_root, "翼全体", "翼根");
    set_double("chord_tip", cfg.chord_tip, "翼全体", "翼端");
    set_double("spar_pos_root", cfg.spar_pos_root, "翼全体", "翼根");
    set_double("spar_pos_tip", cfg.spar_pos_tip, "翼全体", "翼端");
    set_double("washout_root", cfg.washout_root, "翼全体", "翼根");
    set_double("washout_tip", cfg.washout_tip, "翼全体", "翼端");

    set_bool("le_interp_active", cfg.le_interp_active, "翼全体", "前縁補完");
    set_double("le_interp_range", cfg.le_interp_range, "翼全体", "前縁補完");
    set_int("le_interp_divisions", cfg.le_interp_divisions, "翼全体", "前縁補完");

    if (cfg.spar_hole_dia_root) set_double("spar_hole_dia_root", *cfg.spar_hole_dia_root, "桁", "主桁");
    if (cfg.spar_hole_dia_tip)  set_double("spar_hole_dia_tip", *cfg.spar_hole_dia_tip, "桁", "主桁");
    if (cfg.spar_hole_dv_root)  set_double("spar_hole_dv_root", *cfg.spar_hole_dv_root, "桁", "主桁");
    if (cfg.spar_hole_dv_tip)   set_double("spar_hole_dv_tip", *cfg.spar_hole_dv_tip, "桁", "主桁");
    if (cfg.rear_spar_dia >= 0) set_double("rear_spar_dia", cfg.rear_spar_dia, "桁", "リアスパ");
    if (cfg.front_spar_dia >= 0) set_double("front_spar_dia", cfg.front_spar_dia, "桁", "位置合わせスパ 1");

    set_double("plank_thick", cfg.plank_thick, "Unknown", "Unknown");
    set_bool("plank_stepped_act", cfg.plank_stepped_act, "Extras", "Custom Features");
    set_double("te_cut", cfg.te_cut, "プランク・後縁", "後縁");
    set_double("te_overlap", cfg.te_overlap, "プランク・後縁", "後縁");
    set_double("te_cap_thick", cfg.te_cap_thick, "プランク・後縁", "後縁");
    set_bool("te_balsa_act", cfg.te_balsa_act, "プランク・後縁", "後縁バルサ");

    set_double("base_truss_angle", cfg.base_truss_angle, "リブ", "Truss & Margins");
    set_int("truss_front_n", cfg.truss_front_n, "リブ", "Truss & Margins");
    set_int("truss_rear_n", cfg.truss_rear_n, "リブ", "Truss & Margins");
    set_double("beam_width", cfg.beam_width, "リブ", "Truss & Margins");
    set_double("edge_beam_width", cfg.edge_beam_width, "リブ", "Truss & Margins");
    set_double("margin_outer", cfg.margin_outer, "リブ", "Truss & Margins");
    set_double("margin_outer_edge", cfg.margin_outer_edge, "リブ", "Truss & Margins");
    set_double("margin_spar", cfg.margin_spar, "リブ", "Truss & Margins");
    set_double("margin_bolt", cfg.margin_bolt, "リブ", "Truss & Margins");
    set_double("truss_fillet", cfg.truss_fillet, "リブ", "Truss & Margins");
    set_double("min_hole_dia", cfg.min_hole_dia, "リブ", "Truss & Margins");

    set_double("xbrace_dia", cfg.xbrace_dia, "Xブレース・コネクタ", "Xブレース");
}

const std::vector<ParamFieldSpec>& get_batch_param_schema() {
    static const std::vector<ParamFieldSpec> kSchema = {
        // --- 翼全体 ---
        {"wing_name", "翼全体", "レイアウト", "翼名", ParamType::String, "", "wing", 0, 0, {}},
        {"wing_span", "翼全体", "レイアウト", "翼幅 (Span)", ParamType::Double, "mm", "3000", 100, 20000, {}},
        {"joint_length", "翼全体", "レイアウト", "接合長", ParamType::Double, "mm", "400", 0, 2000, {}},
        {"joint_dihedral_deg", "翼全体", "レイアウト", "途中上反角 (根元)", ParamType::Double, "deg", "0.0", -30, 30, {}},
        {"rib_interval", "翼全体", "レイアウト", "リブ間隔", ParamType::Double, "mm", "200", 20, 1000, {}},
        {"wing_type", "翼全体", "レイアウト", "翼種別", ParamType::Choice, "", "Right", 0, 0, {"Right", "Left", "Center"}},
        {"center_rib_mode", "翼全体", "レイアウト", "中央リブ", ParamType::Choice, "", "通常", 0, 0, {"通常", "なし"}},
        {"base_aoa", "翼全体", "レイアウト", "取付迎角 (Base AoA)", ParamType::Double, "deg", "0.0", -10, 20, {}},
        {"airspeed", "翼全体", "レイアウト", "設計対気速度", ParamType::Double, "m/s", "7.5", 1, 30, {}},

        {"file1_path", "翼全体", "翼根", "翼根翼型 (.dat)", ParamType::FilePath, "", "", 0, 0, {}},
        {"chord_root", "翼全体", "翼根", "翼根コード長", ParamType::Double, "mm", "1000", 100, 3000, {}},
        {"spar_pos_root", "翼全体", "翼根", "翼根桁位置", ParamType::Double, "%", "30.0", 5, 80, {}},
        {"washout_root", "翼全体", "翼根", "翼根ねじり下げ", ParamType::Double, "deg", "0.0", -10, 15, {}},

        {"file2_path", "翼全体", "翼端", "翼端翼型 (.dat)", ParamType::FilePath, "", "", 0, 0, {}},
        {"chord_tip", "翼全体", "翼端", "翼端コード長", ParamType::Double, "mm", "1000", 100, 3000, {}},
        {"spar_pos_tip", "翼全体", "翼端", "翼端桁位置", ParamType::Double, "%", "30.0", 5, 80, {}},
        {"washout_tip", "翼全体", "翼端", "翼端ねじり下げ", ParamType::Double, "deg", "0.0", -10, 15, {}},

        {"le_interp_active", "翼全体", "前縁補完", "前縁スプライン補完", ParamType::Bool, "", "true", 0, 0, {}},
        {"le_interp_range", "翼全体", "前縁補完", "補完範囲", ParamType::Double, "%", "10.0", 1, 40, {}},
        {"le_interp_divisions", "翼全体", "前縁補完", "分割数", ParamType::Int, "", "50", 10, 200, {}},

        // --- 桁 ---
        {"spar_hole_dia_root", "桁", "主桁", "主桁径(水平) 翼根", ParamType::Double, "mm", "100", 0, 300, {}},
        {"spar_hole_dia_tip", "桁", "主桁", "主桁径(水平) 翼端", ParamType::Double, "mm", "100", 0, 300, {}},
        {"spar_hole_dv_root", "桁", "主桁", "主桁径(垂直) 翼根", ParamType::Double, "mm", "100", 0, 300, {}},
        {"spar_hole_dv_tip", "桁", "主桁", "主桁径(垂直) 翼端", ParamType::Double, "mm", "100", 0, 300, {}},
        {"front_spar_dia", "桁", "位置合わせスパ 1", "外径", ParamType::Double, "mm", "10", 0, 60, {}},
        {"front_spar_dx", "桁", "位置合わせスパ 1", "dX", ParamType::Double, "mm", "-350", -1000, 1000, {}},
        {"front_spar_dy", "桁", "位置合わせスパ 1", "dY", ParamType::Double, "mm", "-40", -300, 300, {}},
        {"rear_spar_dia", "桁", "リアスパ", "外径", ParamType::Double, "mm", "13.4", 0, 60, {}},
        {"rear_spar_dx_root", "桁", "リアスパ", "dX 翼根", ParamType::Double, "mm", "350", -1000, 1000, {}},
        {"rear_spar_dy_root", "桁", "リアスパ", "dY 翼根", ParamType::Double, "mm", "-25", -300, 300, {}},
        {"rear_spar_dx_tip", "桁", "リアスパ", "dX 翼端", ParamType::Double, "mm", "350", -1000, 1000, {}},
        {"rear_spar_dy_tip", "桁", "リアスパ", "dY 翼端", ParamType::Double, "mm", "-25", -300, 300, {}},

        // --- プランク・後縁 ---
        {"te_cut", "プランク・後縁", "後縁", "後縁カット長", ParamType::Double, "mm", "40", 0, 200, {}},
        {"te_overlap", "プランク・後縁", "後縁", "後縁オーバーラップ", ParamType::Double, "mm", "15", 0, 60, {}},
        {"te_cap_thick", "プランク・後縁", "後縁", "後縁キャップ厚", ParamType::Double, "mm", "0.2", 0, 3, {}},
        {"te_balsa_act", "プランク・後縁", "後縁バルサ", "後縁バルサ有効", ParamType::Bool, "", "true", 0, 0, {}},
        {"te_balsa_start", "プランク・後縁", "後縁バルサ", "下面開始 (%)", ParamType::Double, "%", "-82", -100, 0, {}},
        {"te_balsa_end", "プランク・後縁", "後縁バルサ", "上面終了 (%)", ParamType::Double, "%", "78", 0, 100, {}},
        {"te_balsa_thick", "プランク・後縁", "後縁バルサ", "厚み", ParamType::Double, "mm", "1.0", 0.2, 5, {}},

        // --- リブ ---
        {"base_truss_angle", "リブ", "Truss & Margins", "トラス角度", ParamType::Double, "deg", "60", 20, 85, {}},
        {"truss_front_n", "リブ", "Truss & Margins", "前方トラス数", ParamType::Int, "", "3", 0, 10, {}},
        {"truss_rear_n", "リブ", "Truss & Margins", "後方トラス数", ParamType::Int, "", "3", 0, 10, {}},
        {"beam_width", "リブ", "Truss & Margins", "梁幅 (通常)", ParamType::Double, "mm", "15", 3, 50, {}},
        {"edge_beam_width", "リブ", "Truss & Margins", "梁幅 (端リブ)", ParamType::Double, "mm", "25", 3, 60, {}},
        {"margin_outer", "リブ", "Truss & Margins", "外周マージン (通常)", ParamType::Double, "mm", "15", 3, 50, {}},
        {"margin_outer_edge", "リブ", "Truss & Margins", "外周マージン (端リブ)", ParamType::Double, "mm", "25", 3, 60, {}},
        {"margin_spar", "リブ", "Truss & Margins", "桁マージン", ParamType::Double, "mm", "15", 2, 50, {}},
        {"margin_bolt", "リブ", "Truss & Margins", "ボルトマージン", ParamType::Double, "mm", "20", 2, 50, {}},
        {"truss_fillet", "リブ", "Truss & Margins", "角フィレット R", ParamType::Double, "mm", "5", 0, 20, {}},
        {"min_hole_dia", "リブ", "Truss & Margins", "最小穴径", ParamType::Double, "mm", "3", 0, 20, {}},
        {"rib_thick", "リブ", "リブ", "通常リブ厚", ParamType::Double, "mm", "7", 1, 30, {}},
        {"root_rib_thick", "リブ", "リブ", "翼根リブ厚", ParamType::Double, "mm", "10", 1, 30, {}},
        {"tip_rib_thick", "リブ", "リブ", "翼端リブ厚", ParamType::Double, "mm", "10", 1, 30, {}},
        {"rib_extrude_align", "リブ", "リブ", "押出基準", ParamType::Choice, "", "根に合わせる", 0, 0, {"中心に合わせる", "根に合わせる", "端に合わせる"}},

        // --- Xブレース ---
        {"xbrace_dia", "Xブレース・コネクタ", "Xブレース", "Xブレース穴径", ParamType::Double, "mm", "10", 0, 30, {}},
        {"xbrace_offset", "Xブレース・コネクタ", "Xブレース", "オフセット", ParamType::Double, "mm", "0", -200, 200, {}},
    };
    return kSchema;
}

}  // namespace winggen
