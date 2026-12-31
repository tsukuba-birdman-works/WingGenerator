#pragma once

#include "winggen/param_store.h"
#include "winggen/project.h"
#include "winggen/rib_engine.h"

#include <string>
#include <vector>

namespace winggen {

struct WeightMaterialProps {
    // フォーム材
    double foam_volume_density = 0.030;         // g/cm^3 (スタイロフォーム)
    double foam_skin_area_density = 50.0;       // g/m^2  (溶融スキン)
    double sheet_plank_volume_density = 0.050;  // g/cm^3 (シートプランク)

    // 主桁
    bool main_spar_use_linear = false;          // false = 固定重量, true = 線密度計算
    double main_spar_weight_g = 0.0;            // g (0 の場合はプロジェクト設定の main_spar_weight_g を使用)
    double main_spar_linear_density = 100.0;    // g/m

    // カーボンパイプ系 (後桁・コネクタ・斜めスパー)
    double carbon_tube_volume_density = 1.60;   // g/cm^3

    // ストリンガー
    double stringer_volume_density = 0.50;      // g/cm^3

    // Xブレースワイヤー
    double xbrace_linear_density = 1.5;         // g/m

    // カーボンリブ & キャップ
    double carbon_rib_area_density = 200.0;     // g/m^2
    double carbon_rib_adhesive_density = 20.0;  // g/m^2
    double carbon_cap_area_density = 200.0;     // g/m^2
    double carbon_cap_adhesive_density = 20.0;  // g/m^2

    // フィルム・後縁バルサ・両面テープ
    double film_area_density = 20.0;            // g/m^2
    double te_balsa_volume_density = 0.15;      // g/cm^3
    double tape_linear_density = 5.0;           // g/m
};

struct WeightItem {
    std::string name;
    std::string category;
    std::string detail;
    double weight_g = 0.0;
    double cg_x_mm = 0.0;   // relative to main spar center (positive aft)
    double cg_y_mm = 0.0;   // spanwise Y
};

struct StationSpecRow {
    int index = 0;
    double y_mm = 0.0;
    double chord_mm = 0.0;
    double spar_pct = 0.0;
    double aoa_deg = 0.0;
    double washout_deg = 0.0;
    double main_spar_dh = 0.0;
    double main_spar_dv = 0.0;
    double rib_thick_mm = 0.0;
    double orig_area_mm2 = 0.0;
    double net_area_mm2 = 0.0;
    double cutout_pct = 0.0;
    double est_rib_weight_g = 0.0;
};

struct WeightSummary {
    std::vector<WeightItem> items;
    std::vector<StationSpecRow> stations;
    double total_weight_g = 0.0;
    double cg_x_mm = 0.0;
    double cg_y_mm = 0.0;
    double wing_area_m2 = 0.0;
    double wing_loading_g_m2 = 0.0;
    double mean_chord_mm = 0.0;
    double aspect_ratio = 0.0;
};

bool load_weight_preset_json(const std::string& filepath, WeightMaterialProps& props);
bool save_weight_preset_json(const std::string& filepath, const WeightMaterialProps& props);

WeightSummary estimate_wing_weight(const ProjectConfig& cfg,
                                   const ParamStore& store,
                                   const std::vector<RibResult>& ribs,
                                   const WeightMaterialProps& props = WeightMaterialProps{});

bool export_weight_csv(const std::string& filepath, const WeightSummary& ws);
bool export_station_specs_csv(const std::string& filepath, const std::vector<StationSpecRow>& stations);

}  // namespace winggen
