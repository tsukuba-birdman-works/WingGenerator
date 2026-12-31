#pragma once

#include <array>
#include <string>
#include <vector>

namespace winggen {

struct MaterialSpec {
    std::string name;
    std::array<float, 4> rgba = {0.7f, 0.7f, 0.7f, 1.0f};
    float metallic = 0.05f;
    float roughness = 0.65f;
    double density_g_cm3 = 0.03;
};

const MaterialSpec& get_material_spec(const std::string& name);
const std::vector<std::string>& get_material_names();

}  // namespace winggen
