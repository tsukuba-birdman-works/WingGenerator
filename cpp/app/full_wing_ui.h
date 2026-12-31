#pragma once

#include "launcher_ui.h"
#include "gl_viewport3d.h"
#include "winggen/full_wing_engine.h"
#include "winggen/weight_engine.h"

#include <string>
#include <unordered_map>
#include <vector>

namespace winggen {

struct FullWingUIState {
    bool initialized = false;
    float sidebar_w = 470.0f;

    FullWingAssemblyConfig cfg;
    int view_mode = 0;    // 0=Front 2D, 1=Top 2D, 2=3D GPU, 3=Weight
    int request_tab = -1; // One-shot programmatic tab switch (-1 = none)

    // Cached per-section quick summary strings (keyed by json_path)
    std::unordered_map<std::string, std::string> info_cache;

    // 2D assembly cache
    bool dirty_2d = true;
    FullWing2DAssemblyResult res_2d;
    std::unordered_map<std::string, bool> layer_vis;

    // 2D cameras (Front & Top independent)
    double cam_cx[2] = {0.0, 0.0};
    double cam_cy[2] = {0.0, 0.0};
    double cam_scale[2] = {0.08, 0.08};
    bool need_fit[2] = {true, true};

    // 3D assembly cache
    bool dirty_3d = true;
    bool built_3d = false;
    std::unordered_map<std::string, std::vector<ScenePart3D>> local_3d_cache;
    std::vector<ScenePart3D> combined_3d;
    size_t part_count = 0;
    size_t tri_count = 0;
    double last_3d_ms = 0.0;

    // Weight cache
    bool dirty_weight = true;
    WeightMaterialProps weight_props;
    FullWingWeightResult weight_res;

    std::string status_msg = "翼の設定 JSON を読み込んでください。";
};

// Render full Python-parity Full Wing Assembly Mode UI
LauncherAction draw_full_wing_mode_v2(int win_w, int win_h, float menu_h,
                                      const std::string& exe_dir,
                                      const std::vector<std::string>& presets,
                                      FullWingUIState& st,
                                      GLViewport3D& vp3d);

}  // namespace winggen
