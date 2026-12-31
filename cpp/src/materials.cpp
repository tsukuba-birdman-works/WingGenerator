#include "winggen/materials.h"

#include <unordered_map>

namespace winggen {

namespace {
const std::vector<MaterialSpec>& all_materials() {
    static const std::vector<MaterialSpec> kMats = {
        {"Carbon (Gloss)",         {0.13f, 0.14f, 0.16f, 1.00f}, 0.35f, 0.25f, 1.55},
        {"Carbon (Matte)",         {0.16f, 0.17f, 0.19f, 1.00f}, 0.15f, 0.60f, 1.55},
        {"Styrofoam (Blue)",       {0.25f, 0.58f, 0.90f, 1.00f}, 0.04f, 0.75f, 0.030},
        {"Styrofoam (White)",      {0.92f, 0.93f, 0.95f, 1.00f}, 0.02f, 0.80f, 0.025},
        {"Styrofoam (Pink)",       {0.92f, 0.58f, 0.68f, 1.00f}, 0.04f, 0.75f, 0.030},
        {"Urethane Foam (Yellow)", {0.96f, 0.84f, 0.28f, 1.00f}, 0.02f, 0.85f, 0.045},
        {"Ethylene Sheet (White)", {0.95f, 0.96f, 0.98f, 0.92f}, 0.02f, 0.65f, 0.035},
        {"Wood (Brown)",           {0.76f, 0.54f, 0.32f, 1.00f}, 0.02f, 0.80f, 0.14},
        {"Balsa (Light)",          {0.86f, 0.72f, 0.52f, 1.00f}, 0.02f, 0.82f, 0.12},
        {"OPP Film (Clear)",       {0.82f, 0.92f, 1.00f, 0.22f}, 0.05f, 0.15f, 0.90},
        {"Kevlar (Yellow)",        {0.95f, 0.82f, 0.18f, 1.00f}, 0.10f, 0.45f, 1.44},
        {"Aluminum",               {0.78f, 0.80f, 0.84f, 1.00f}, 0.85f, 0.28f, 2.70},
        {"Stainless Steel",        {0.72f, 0.74f, 0.78f, 1.00f}, 0.90f, 0.25f, 7.90},
        {"Red (Accent)",           {0.85f, 0.22f, 0.22f, 1.00f}, 0.10f, 0.45f, 1.20},
    };
    return kMats;
}
}  // namespace

const MaterialSpec& get_material_spec(const std::string& name) {
    static const std::unordered_map<std::string, size_t> kMap = []() {
        std::unordered_map<std::string, size_t> m;
        const auto& v = all_materials();
        for (size_t i = 0; i < v.size(); ++i) m[v[i].name] = i;
        return m;
    }();
    auto it = kMap.find(name);
    if (it != kMap.end()) return all_materials()[it->second];
    return all_materials()[0];
}

const std::vector<std::string>& get_material_names() {
    static const std::vector<std::string> kNames = []() {
        std::vector<std::string> out;
        for (const auto& m : all_materials()) out.push_back(m.name);
        return out;
    }();
    return kNames;
}

}  // namespace winggen
