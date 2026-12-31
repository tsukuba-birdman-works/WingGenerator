#pragma once

#include "winggen/project.h"

#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

namespace winggen {

enum class ParamType {
    Double,
    Int,
    Bool,
    String,
    Choice,
    FilePath,
    DirPath
};

struct ParamFieldSpec {
    std::string key;
    std::string category;   // Top-level JSON category (e.g. "翼全体")
    std::string group;      // Sub-group (e.g. "レイアウト")
    std::string label;      // Display label (Japanese)
    ParamType type = ParamType::Double;
    std::string unit;       // e.g. "mm", "deg", "%"
    std::string default_val;
    double min_val = 0.0;
    double max_val = 0.0;
    std::vector<std::string> choices;
};

// Lossless parameter store preserving the exact nested JSON hierarchy of preset/*.json
class ParamStore {
public:
    ParamStore();
    ~ParamStore();
    ParamStore(const ParamStore& other);
    ParamStore& operator=(const ParamStore& other);
    ParamStore(ParamStore&& other) noexcept;
    ParamStore& operator=(ParamStore&& other) noexcept;

    bool load_json(const std::string& filepath, std::string* err_out = nullptr);
    bool save_json(const std::string& filepath, std::string* err_out = nullptr) const;

    bool has_key(const std::string& key) const;
    size_t key_count() const;

    std::string get_str(const std::string& key, const std::string& def = "") const;
    double get_double(const std::string& key, double def = 0.0) const;
    int get_int(const std::string& key, int def = 0) const;
    bool get_bool(const std::string& key, bool def = false) const;

    void set_str(const std::string& key, const std::string& val,
                 const std::string& fallback_cat = "Extras",
                 const std::string& fallback_grp = "Custom Features");
    void set_double(const std::string& key, double val,
                    const std::string& fallback_cat = "Extras",
                    const std::string& fallback_grp = "Custom Features");
    void set_int(const std::string& key, int val,
                 const std::string& fallback_cat = "Extras",
                 const std::string& fallback_grp = "Custom Features");
    void set_bool(const std::string& key, bool val,
                  const std::string& fallback_cat = "Extras",
                  const std::string& fallback_grp = "Custom Features");

    // Convert current store to a ProjectConfig for RibEngine / 3D / DXF
    ProjectConfig to_project_config() const;

    // Sync edited fields from a ProjectConfig back into the store
    void sync_from_project_config(const ProjectConfig& cfg);

private:
    struct Impl;
    Impl* impl_ = nullptr;
};

// Declarative schema of all batch_mode parameters (ordered by UI category & group)
const std::vector<ParamFieldSpec>& get_batch_param_schema();

}  // namespace winggen
