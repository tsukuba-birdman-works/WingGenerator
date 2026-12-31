#include "app_icon.h"
#include "batch_ui.h"
#include "file_dialog.h"
#include "full_wing_ui.h"
#include "gl_viewport3d.h"
#include "launcher_ui.h"
#include "nester_ui.h"
#include "ui_theme.h"
#include <implot.h>
#include "winggen/cam_engine.h"
#include "winggen/export_3d.h"
#include "winggen/export_dxf.h"
#include "winggen/foam_engine.h"
#include "winggen/geom2d.h"
#include "winggen/param_store.h"
#include "winggen/project.h"
#include "winggen/rib_engine.h"

#ifdef _WIN32
  #ifndef NOMINMAX
    #define NOMINMAX
  #endif
  #ifndef WIN32_LEAN_AND_MEAN
    #define WIN32_LEAN_AND_MEAN
  #endif
  #include <windows.h>
#elif defined(__APPLE__)
  #include <mach-o/dyld.h>
#endif

#include <GLFW/glfw3.h>
#include <imgui.h>
#include <imgui_impl_glfw.h>
#include <imgui_impl_opengl3.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <exception>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

namespace fs = std::filesystem;

namespace {

const char* g_last_stage = "startup";

#ifdef _WIN32
LONG WINAPI winggen_unhandled_exception(EXCEPTION_POINTERS* ep) {
    DWORD code = ep && ep->ExceptionRecord ? ep->ExceptionRecord->ExceptionCode : 0;
    char msg[512];
    std::snprintf(msg, sizeof(msg),
                  "WingGenerator 2.0 encountered a fatal error.\n"
                  "Stage: %s\nException Code: 0x%08lX",
                  g_last_stage, static_cast<unsigned long>(code));
    {
        std::ofstream ofs("winggen_crash.log", std::ios::app);
        if (ofs) ofs << msg << "\n";
    }
    MessageBoxA(nullptr, msg, "WingGenerator 2.0 Error", MB_OK | MB_ICONERROR);
    return EXCEPTION_EXECUTE_HANDLER;
}
#endif

fs::path resolve_executable_path(const char* argv0) {
    std::error_code ec;
#ifdef _WIN32
    wchar_t wbuf[MAX_PATH] = {};
    DWORD n = GetModuleFileNameW(nullptr, wbuf, MAX_PATH);
    if (n > 0 && n < MAX_PATH) return fs::path(wbuf);
#elif defined(__APPLE__)
    uint32_t sz = 0;
    _NSGetExecutablePath(nullptr, &sz);
    if (sz > 0) {
        std::string buf(sz, '\0');
        if (_NSGetExecutablePath(buf.data(), &sz) == 0) {
            fs::path p(buf.c_str());
            auto canon = fs::weakly_canonical(p, ec);
            return ec ? p : canon;
        }
    }
#endif
    if (argv0 && argv0[0]) {
        auto p = fs::weakly_canonical(fs::path(argv0), ec);
        return ec ? fs::path(argv0) : p;
    }
    return {};
}

void setup_working_directory(const fs::path& exe_path) {
    std::error_code ec;
    if (fs::exists("preset", ec) && fs::is_directory("preset", ec)) return;
    if (exe_path.empty()) return;
    fs::path exe_dir = exe_path.parent_path();
#ifdef __APPLE__
    // Inside WingGenerator.app/Contents/MacOS/winggen_app -> switch to Contents/Resources
    fs::path bundle_res = exe_dir.parent_path() / "Resources";
    if (fs::exists(bundle_res / "preset", ec)) {
        fs::current_path(bundle_res, ec);
        return;
    }
#endif
    if (fs::exists(exe_dir / "preset", ec)) {
        fs::current_path(exe_dir, ec);
    }
}

struct LayerVisibility {
    bool grid = true;
    bool orig_airfoil = true;
    bool rib_outline = true;
    bool plank = true;
    bool te_part = true;
    bool te_balsa = true;
    bool stringers = true;
    bool caps = true;
    bool truss = true;
    bool holes = true;
    bool xbrace = true;
    bool tabs = true;
    bool chord_line = true;
};

struct AppState {
    std::vector<std::string> presets;
    int selected_preset = -1;
    std::string current_json_path;
    std::string status_msg;

    winggen::ParamStore store;
    winggen::ProjectConfig cfg;
    winggen::RibEngine engine;
    winggen::RibResult rib;
    int rib_index = 1;
    double last_gen_ms = 0.0;
    bool has_rib = false;
    bool dirty = false;

    // 2D CAD camera (world mm -> screen px)
    double cam_cx = 500.0;
    double cam_cy = 50.0;
    double cam_scale = 1.0;  // px per mm
    bool need_fit = true;
    float sidebar_w = 430.0f;

    // 3D GPU viewport, Jigs, Weight & FEA
    winggen::GLViewport3D vp3d;
    int active_tab = 0;  // 0=2D Rib, 1=Planform, 2=Jig, 3=3D GPU, 4=Weight, 5=FEA
    bool dirty_3d = true;
    bool dirty_jigs = true;
    bool dirty_weight = true;
    double last_3d_build_ms = 0.0;
    std::vector<winggen::JigResult> jigs;
    int selected_jig_idx = 1;
    winggen::WeightMaterialProps weight_props;
    winggen::WeightSummary weight_summary;
    winggen::FeaSettings fea_cfg;
    winggen::FeaResult fea_res;
    float fea_disp_scale = 25.0f;
    bool fea_synced = false;
    winggen::PipeCutlineTabState pipe_cut;

    LayerVisibility layers;
    winggen::BatchExportSelectionState export_sel;

    void scan_presets() {
        presets.clear();
        if (fs::exists("preset") && fs::is_directory("preset")) {
            for (const auto& ent : fs::directory_iterator("preset")) {
                if (ent.is_regular_file() && ent.path().extension() == ".json") {
                    presets.push_back(ent.path().string());
                }
            }
            std::sort(presets.begin(), presets.end());
        }
    }

    bool load_project(const std::string& path) {
        try {
            std::string err;
            if (!store.load_json(path, &err)) {
                status_msg = "読込エラー: " + err;
                has_rib = false;
                return false;
            }
            cfg = winggen::load_project_json(path);
            current_json_path = path;
            for (size_t i = 0; i < presets.size(); ++i) {
                if (presets[i] == path) { selected_preset = static_cast<int>(i); break; }
            }
            int n = static_cast<int>(cfg.y_positions.size());
            if (n == 0) {
                status_msg = "リブが生成されませんでした。";
                has_rib = false;
                return false;
            }
            rib_index = std::clamp(rib_index, 0, n - 1);
            regenerate();
            need_fit = true;
            status_msg = "読込完了: " + path + " (" + std::to_string(store.key_count()) + " keys)";
            return true;
        } catch (const std::exception& e) {
            status_msg = std::string("読込エラー: ") + e.what();
            has_rib = false;
            return false;
        }
    }

    bool save_project(const std::string& path) {
        store.sync_from_project_config(cfg);
        std::string err;
        if (store.save_json(path, &err)) {
            current_json_path = path;
            status_msg = "保存完了: " + path + " (" + std::to_string(store.key_count()) + " keys)";
            return true;
        }
        status_msg = "保存エラー: " + err;
        return false;
    }

    void regenerate() {
        if (cfg.y_positions.empty()) return;
        rib_index = std::clamp(rib_index, 0, static_cast<int>(cfg.y_positions.size()) - 1);
        auto t0 = std::chrono::steady_clock::now();
        try {
            rib = engine.generate_rib_at_y(cfg, cfg.y_positions[static_cast<size_t>(rib_index)], rib_index);
            has_rib = true;
        } catch (const std::exception& e) {
            status_msg = std::string("Gen error: ") + e.what();
            has_rib = false;
        }
        auto t1 = std::chrono::steady_clock::now();
        last_gen_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
        dirty = false;
        dirty_3d = true;
        dirty_jigs = true;
        dirty_weight = true;
        pipe_cut.dirty = true;
    }

    void rebuild_pipe_cutlines() {
        pipe_cut.parts.clear();
        pipe_cut.results.clear();
        if (!cfg.y_positions.empty()) {
            std::vector<winggen::RibResult> all_ribs;
            all_ribs.reserve(cfg.y_positions.size());
            for (size_t i = 0; i < cfg.y_positions.size(); ++i) {
                all_ribs.push_back(engine.generate_rib_at_y(cfg, cfg.y_positions[i], static_cast<int>(i)));
            }
            pipe_cut.parts = winggen::extract_wing_pipe_parts(cfg, all_ribs);
            pipe_cut.results.reserve(pipe_cut.parts.size());
            for (const auto& sp : pipe_cut.parts) {
                pipe_cut.results.push_back(winggen::calculate_pipe_cutline(sp));
            }
        }
        if (pipe_cut.selected_idx >= static_cast<int>(pipe_cut.parts.size())) {
            pipe_cut.selected_idx = 0;
        }
        pipe_cut.dirty = false;
        pipe_cut.need_fit = true;
    }

    void rebuild_weight() {
        if (cfg.y_positions.empty()) return;
        std::vector<winggen::RibResult> all_ribs;
        all_ribs.reserve(cfg.y_positions.size());
        for (size_t i = 0; i < cfg.y_positions.size(); ++i) {
            all_ribs.push_back(engine.generate_rib_at_y(cfg, cfg.y_positions[i], static_cast<int>(i)));
        }
        weight_summary = winggen::estimate_wing_weight(cfg, store, all_ribs, weight_props);
        dirty_weight = false;
    }

    void sync_fea_defaults() {
        fea_cfg.rib_thick_mm = winggen::get_rib_thickness_at_index(cfg, rib_index);
        fea_cfg.rib_spacing_mm = cfg.rib_interval;
        fea_cfg.aero.velocity_ms = store.get_double("design_airspeed", 7.7);
        fea_cfg.aero.aoa_deg = cfg.base_aoa;
        fea_synced = true;
    }

    void rebuild_jigs() {
        auto js = winggen::load_jig_settings(store);
        jigs = winggen::generate_all_jigs(cfg, js, engine);
        if (jigs.size() > 1 && selected_jig_idx == 0) selected_jig_idx = 1;
        dirty_jigs = false;
    }

    void rebuild_3d() {
        if (cfg.y_positions.empty()) return;
        auto t0 = std::chrono::steady_clock::now();
        try {
            std::vector<winggen::RibResult> all_ribs;
            all_ribs.reserve(cfg.y_positions.size());
            for (size_t i = 0; i < cfg.y_positions.size(); ++i) {
                all_ribs.push_back(engine.generate_rib_at_y(cfg, cfg.y_positions[i], static_cast<int>(i)));
            }
            auto parts = winggen::build_wing_3d_scene(cfg, all_ribs);
            vp3d.upload_scene(parts);
            dirty_3d = false;
        } catch (const std::exception& e) {
            status_msg = std::string("3D build error: ") + e.what();
        }
        auto t1 = std::chrono::steady_clock::now();
        last_3d_build_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
    }

    void fit_view(float view_w, float view_h) {
        if (!has_rib || rib.final_rib_orig.empty() || view_w < 10.0f || view_h < 10.0f) return;
        double x0, y0, x1, y1;
        winggen::poly_bounds(rib.final_rib_orig, x0, y0, x1, y1);
        double w = std::max(x1 - x0, 1.0);
        double h = std::max(y1 - y0, 1.0);
        cam_cx = 0.5 * (x0 + x1);
        cam_cy = 0.5 * (y0 + y1);
        double sx = (static_cast<double>(view_w) * 0.88) / w;
        double sy = (static_cast<double>(view_h) * 0.80) / h;
        cam_scale = std::min(sx, sy);
        need_fit = false;
    }
};

void load_japanese_font(ImGuiIO& io) {
    const char* candidates[] = {
        "/usr/share/fonts/opentype/ipafont-gothic/ipag.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
        "C:/Windows/Fonts/meiryo.ttc",
        "C:/Windows/Fonts/YuGothM.ttc",
        "C:/Windows/Fonts/msgothic.ttc",
    };
    for (const char* path : candidates) {
        if (fs::exists(path)) {
            ImFontConfig fcfg;
            fcfg.OversampleH = 2;
            fcfg.OversampleV = 2;
            ImFont* f = io.Fonts->AddFontFromFileTTF(path, 16.0f, &fcfg, io.Fonts->GetGlyphRangesJapanese());
            if (f) {
                io.FontDefault = f;
                return;
            }
        }
    }
}

void apply_cad_dark_theme() {
    ImGui::StyleColorsDark();
    ImGuiStyle& st = ImGui::GetStyle();
    st.WindowRounding = 0.0f;
    st.FrameRounding = 4.0f;
    st.GrabRounding = 4.0f;
    st.ScrollbarRounding = 4.0f;
    st.FramePadding = ImVec2(6.0f, 4.0f);
    st.ItemSpacing = ImVec2(8.0f, 5.0f);

    ImVec4* c = st.Colors;
    c[ImGuiCol_WindowBg] = ImVec4(0.11f, 0.12f, 0.14f, 1.00f);
    c[ImGuiCol_ChildBg] = ImVec4(0.09f, 0.10f, 0.12f, 1.00f);
    c[ImGuiCol_Header] = ImVec4(0.20f, 0.25f, 0.32f, 1.00f);
    c[ImGuiCol_HeaderHovered] = ImVec4(0.25f, 0.34f, 0.45f, 1.00f);
    c[ImGuiCol_HeaderActive] = ImVec4(0.28f, 0.40f, 0.55f, 1.00f);
    c[ImGuiCol_Button] = ImVec4(0.20f, 0.28f, 0.38f, 1.00f);
    c[ImGuiCol_ButtonHovered] = ImVec4(0.26f, 0.38f, 0.52f, 1.00f);
    c[ImGuiCol_ButtonActive] = ImVec4(0.18f, 0.45f, 0.68f, 1.00f);
    c[ImGuiCol_FrameBg] = ImVec4(0.16f, 0.18f, 0.21f, 1.00f);
    c[ImGuiCol_FrameBgHovered] = ImVec4(0.22f, 0.25f, 0.30f, 1.00f);
    c[ImGuiCol_SliderGrab] = ImVec4(0.28f, 0.62f, 0.88f, 1.00f);
    c[ImGuiCol_CheckMark] = ImVec4(0.32f, 0.82f, 0.62f, 1.00f);
}

void draw_poly(ImDrawList* dl, const winggen::Poly2D& poly,
               const ImVec2& origin, float view_w, float view_h,
               double cx, double cy, double scale,
               ImU32 col, float thickness = 1.6f, bool closed = true) {
    if (poly.size() < 2) return;
    std::vector<ImVec2> pts;
    pts.reserve(poly.size());
    double half_w = 0.5 * static_cast<double>(view_w);
    double half_h = 0.5 * static_cast<double>(view_h);
    for (const auto& p : poly) {
        float sx = origin.x + static_cast<float>(half_w + (p.x - cx) * scale);
        float sy = origin.y + static_cast<float>(half_h - (p.y - cy) * scale);
        pts.emplace_back(sx, sy);
    }
    dl->AddPolyline(pts.data(), static_cast<int>(pts.size()), col,
                    closed ? ImDrawFlags_Closed : ImDrawFlags_None, thickness);
}

void draw_crosshair(ImDrawList* dl, const winggen::Vec2& pt,
                    const ImVec2& origin, float view_w, float view_h,
                    double cx, double cy, double scale,
                    ImU32 col, float sz = 5.0f) {
    float sx = origin.x + static_cast<float>(0.5 * view_w + (pt.x - cx) * scale);
    float sy = origin.y + static_cast<float>(0.5 * view_h - (pt.y - cy) * scale);
    dl->AddLine(ImVec2(sx - sz, sy - sz), ImVec2(sx + sz, sy + sz), col, 1.3f);
    dl->AddLine(ImVec2(sx - sz, sy + sz), ImVec2(sx + sz, sy - sz), col, 1.3f);
}

bool save_framebuffer_ppm(const std::string& path, int w, int h) {
    std::vector<unsigned char> pixels(static_cast<size_t>(w) * static_cast<size_t>(h) * 3);
    glPixelStorei(GL_PACK_ALIGNMENT, 1);
    glReadPixels(0, 0, w, h, GL_RGB, GL_UNSIGNED_BYTE, pixels.data());
    std::ofstream ofs(path, std::ios::binary);
    if (!ofs) return false;
    ofs << "P6\n" << w << " " << h << "\n255\n";
    for (int y = h - 1; y >= 0; --y) {
        ofs.write(reinterpret_cast<const char*>(pixels.data() + static_cast<size_t>(y) * static_cast<size_t>(w) * 3),
                  static_cast<std::streamsize>(w) * 3);
    }
    return true;
}

}  // namespace

int main(int argc, char** argv) {
    std::string init_json;
    std::string screenshot_path;
    std::string nester_dir;
    std::string foam_config_path;
    std::vector<std::string> nester_files;
    bool nester_start_sim = false;
    int init_tab = 0;
    winggen::AppMode mode = winggen::AppMode::Launcher;
    winggen::ThemeMode init_theme = winggen::ThemeMode::Dark;
    bool explicit_mode = false;
    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        if (arg == "--screenshot" && i + 1 < argc) {
            screenshot_path = argv[++i];
        } else if (arg == "--light") {
            init_theme = winggen::ThemeMode::Light;
        } else if (arg == "--dark") {
            init_theme = winggen::ThemeMode::Dark;
        } else if (arg == "--launcher") {
            mode = winggen::AppMode::Launcher;
            explicit_mode = true;
        } else if (arg == "--fullwing") {
            mode = winggen::AppMode::FullWing;
            explicit_mode = true;
        } else if (arg == "--foam") {
            mode = winggen::AppMode::FoamCam;
            explicit_mode = true;
        } else if (arg == "--foam-config" && i + 1 < argc) {
            foam_config_path = argv[++i];
            mode = winggen::AppMode::FoamCam;
            explicit_mode = true;
        } else if (arg == "--nester") {
            mode = winggen::AppMode::GCodeNester;
            explicit_mode = true;
        } else if (arg == "--nester-dir" && i + 1 < argc) {
            nester_dir = argv[++i];
            mode = winggen::AppMode::GCodeNester;
            explicit_mode = true;
        } else if (arg == "--nester-sim") {
            nester_start_sim = true;
            mode = winggen::AppMode::GCodeNester;
            explicit_mode = true;
        } else if (arg == "--batch") {
            mode = winggen::AppMode::Batch;
            explicit_mode = true;
        } else if (arg == "--tab" && i + 1 < argc) {
            std::string t = argv[++i];
            if (t == "pipe" || t == "cutline" || t == "PIPE") init_tab = 6;
            else if (t == "fea" || t == "FEA") init_tab = 5;
            else if (t == "weight" || t == "WEIGHT") init_tab = 4;
            else if (t == "3d" || t == "3D") init_tab = 3;
            else if (t == "jig" || t == "JIG") init_tab = 2;
            else if (t == "planform" || t == "2d_plan") init_tab = 1;
            if (!explicit_mode) mode = winggen::AppMode::Batch;
        } else if (arg[0] != '-') {
            if (mode == winggen::AppMode::GCodeNester) {
                nester_files.push_back(arg);
            } else {
                init_json = arg;
                if (!explicit_mode) mode = winggen::AppMode::Batch;
            }
        }
    }
    fs::path exe_path = resolve_executable_path(argv[0]);
    std::string exe_dir = exe_path.parent_path().string();
    setup_working_directory(exe_path);

#ifdef _WIN32
    SetUnhandledExceptionFilter(winggen_unhandled_exception);
#endif

    g_last_stage = "glfwInit";
    if (!glfwInit()) {
        std::cerr << "Failed to initialize GLFW\n";
        return 1;
    }
    glfwWindowHint(GLFW_CONTEXT_VERSION_MAJOR, 3);
    glfwWindowHint(GLFW_CONTEXT_VERSION_MINOR, 3);
    glfwWindowHint(GLFW_OPENGL_PROFILE, GLFW_OPENGL_CORE_PROFILE);
#ifdef __APPLE__
    glfwWindowHint(GLFW_OPENGL_FORWARD_COMPAT, GL_TRUE);
#endif
    glfwWindowHint(GLFW_SAMPLES, 4);

    g_last_stage = "load_solver_paths_json";
    winggen::load_solver_paths_json();

    // Fit initial window cleanly inside the primary monitor's usable workarea
    // (critical on macOS 13"/14" Retina displays and compact laptop screens).
    int init_w = 1440, init_h = 840;
    int work_x = 0, work_y = 0, work_w = 0, work_h = 0;
    bool has_workarea = false;
    if (GLFWmonitor* mon = glfwGetPrimaryMonitor()) {
        glfwGetMonitorWorkarea(mon, &work_x, &work_y, &work_w, &work_h);
        if (work_w >= 800 && work_h >= 600) {
            init_w = std::clamp(work_w - 40, 800, 1440);
            init_h = std::clamp(work_h - 60, 600, 860);
            has_workarea = true;
        }
    }

    g_last_stage = "glfwCreateWindow";
    GLFWwindow* window = glfwCreateWindow(init_w, init_h, "WingGenerator 2.0", nullptr, nullptr);
    if (!window) {
        // Fallback without 4x MSAA for older Windows/Intel GPU drivers
        glfwWindowHint(GLFW_SAMPLES, 0);
        window = glfwCreateWindow(init_w, init_h, "WingGenerator 2.0", nullptr, nullptr);
    }
    if (!window) {
        std::cerr << "Failed to create GLFW window\n";
        glfwTerminate();
        return 1;
    }
    if (has_workarea) {
        int px = work_x + std::max(0, (work_w - init_w) / 2);
        int py = work_y + std::max(0, (work_h - init_h) / 2);
        glfwSetWindowPos(window, px, py);
    }
#ifndef __APPLE__
    {
        GLFWimage icon_img;
        icon_img.width = winggen::kAppIconWidth;
        icon_img.height = winggen::kAppIconHeight;
        icon_img.pixels = const_cast<unsigned char*>(winggen::kAppIconRGBA);
        glfwSetWindowIcon(window, 1, &icon_img);
    }
#endif
    glfwMakeContextCurrent(window);
    glfwSwapInterval(1);

    g_last_stage = "imgui_init";
    IMGUI_CHECKVERSION();
    ImGui::CreateContext();
    ImPlot::CreateContext();
    ImGuiIO& io = ImGui::GetIO();
    io.ConfigFlags |= ImGuiConfigFlags_NavEnableKeyboard;
    float dpi_scale = 1.0f;
    {
        int ww = 1, wh = 1, fw = 1, fh = 1;
        glfwGetWindowSize(window, &ww, &wh);
        glfwGetFramebufferSize(window, &fw, &fh);
        if (ww > 0 && fw > ww) {
            dpi_scale = std::clamp(static_cast<float>(fw) / static_cast<float>(ww), 1.0f, 2.0f);
        }
    }
    g_last_stage = "load_modern_fonts";
    winggen::load_modern_fonts(io, dpi_scale);
    winggen::apply_ui_theme(init_theme);

    g_last_stage = "imgui_gl3_init";
    ImGui_ImplGlfw_InitForOpenGL(window, true);
    ImGui_ImplOpenGL3_Init("#version 330");

    AppState app;
    winggen::FullWingUIState full_wing_state;
    winggen::FoamCamState foam_cam_state;
    if (!foam_config_path.empty() && fs::exists(foam_config_path)) {
        winggen::load_foam_config_json(foam_cam_state, foam_config_path);
    }
    winggen::GCodeNesterState nester_state;
    if (!nester_dir.empty() && fs::exists(nester_dir)) {
        nester_state.add_gcode_directory(nester_dir);
    }
    if (!nester_files.empty()) {
        for (const auto& nf : nester_files) nester_state.add_gcode_file(nf);
        if (!nester_state.parts.empty()) {
            winggen::auto_nest_parts(nester_state.parts, nester_state.bed, &nester_state.collision_points);
            nester_state.need_fit = true;
        }
    }
    if (nester_start_sim) {
        nester_state.active_view_tab = 1;
        nester_state.sim_need_fit = true;
    }
    app.vp3d.init();
    app.active_tab = init_tab;
    if (fs::exists("preset/weight.json")) {
        winggen::load_weight_preset_json("preset/weight.json", app.weight_props);
        full_wing_state.weight_props = app.weight_props;
    }
    app.scan_presets();
    if (mode == winggen::AppMode::Batch) {
        if (!init_json.empty() && fs::exists(init_json)) {
            app.load_project(init_json);
        } else if (fs::exists("preset/27_1.json")) {
            app.load_project("preset/27_1.json");
        } else if (!app.presets.empty()) {
            app.load_project(app.presets.front());
        }
        if (app.active_tab == 2 && app.has_rib) app.rebuild_jigs();
        if (app.active_tab == 3 && app.has_rib) app.rebuild_3d();
        if (app.active_tab == 4 && app.has_rib) app.rebuild_weight();
        if (app.active_tab == 5 && app.has_rib) {
            app.sync_fea_defaults();
            app.fea_res = winggen::run_rib_fea_2d(app.rib, app.fea_cfg);
        }
    }

    g_last_stage = "main_loop";
    int frame_count = 0;
    while (!glfwWindowShouldClose(window)) {
        glfwPollEvents();
        if (app.dirty) app.regenerate();

        g_last_stage = "imgui_new_frame";
        ImGui_ImplOpenGL3_NewFrame();
        ImGui_ImplGlfw_NewFrame();
        ImGui::NewFrame();

        // Logical window size for ImGui layout (crucial for macOS Retina / HiDPI!)
        // and physical framebuffer size for glViewport / screenshot capture.
        int win_w = 1440, win_h = 840;
        glfwGetWindowSize(window, &win_w, &win_h);
        if (win_w < 1) win_w = 1;
        if (win_h < 1) win_h = 1;
        int fb_w = win_w, fb_h = win_h;
        glfwGetFramebufferSize(window, &fb_w, &fb_h);
        g_last_stage = "draw_ui";

        // ============================================================
        // Top Main Menu Bar (モード / ファイル / 出力 / 表示)
        // ============================================================
        float menu_h = 0.0f;
        if (ImGui::BeginMainMenuBar()) {
            menu_h = ImGui::GetWindowHeight();
            if (ImGui::BeginMenu("モード")) {
                if (ImGui::MenuItem("ランチャー (モード選択)", nullptr, mode == winggen::AppMode::Launcher)) {
                    mode = winggen::AppMode::Launcher;
                }
                ImGui::Separator();
                if (ImGui::MenuItem("Batch Wing Mode (リブ・ジグ・3D・CAM)", nullptr, mode == winggen::AppMode::Batch)) {
                    mode = winggen::AppMode::Batch;
                    if (!app.has_rib && !app.presets.empty()) app.load_project(app.presets.front());
                }
                if (ImGui::MenuItem("Full Wing Assembly (全翼 3D アセンブリ)", nullptr, mode == winggen::AppMode::FullWing)) {
                    mode = winggen::AppMode::FullWing;
                }
                if (ImGui::MenuItem("4-Axis Foam CAM (熱線フォームカッター)", nullptr, mode == winggen::AppMode::FoamCam)) {
                    mode = winggen::AppMode::FoamCam;
                }
                if (ImGui::MenuItem("G-code Nester (フライス配置)", nullptr, mode == winggen::AppMode::GCodeNester)) {
                    mode = winggen::AppMode::GCodeNester;
                }
                ImGui::Separator();
                if (ImGui::MenuItem("3D GLB / GLTF Viewer を起動...")) {
                    if (auto p = winggen::open_file_dialog("3D モデル (.glb / .gltf) を開く", "glTF 3D Models", "*.glb *.gltf")) {
                        bool ok = winggen::launch_external_glb_viewer(exe_dir, *p);
                        app.status_msg = ok ? ("GLB ビューア起動: " + *p) : "winggen_viewer が見つかりません";
                    }
                }
                ImGui::EndMenu();
            }
            if (mode == winggen::AppMode::Batch) {
            if (ImGui::BeginMenu("ファイル")) {
                if (ImGui::MenuItem("プロジェクトを開く (.json)...")) {
                    if (auto p = winggen::open_file_dialog("プロジェクト JSON を開く", "JSON Files", "*.json")) {
                        app.load_project(*p);
                    }
                }
                if (ImGui::MenuItem("上書き保存", "Ctrl+S", false, !app.current_json_path.empty())) {
                    app.save_project(app.current_json_path);
                }
                if (ImGui::MenuItem("名前を付けて保存 (.json)...")) {
                    std::string def_name = (app.cfg.wing_name.empty() ? "wing" : app.cfg.wing_name) + ".json";
                    if (auto p = winggen::save_file_dialog("プロジェクト JSON を保存", def_name, "JSON Files", "*.json")) {
                        app.save_project(*p);
                    }
                }
                ImGui::Separator();
                if (ImGui::MenuItem("再読込", nullptr, false, !app.current_json_path.empty())) {
                    app.load_project(app.current_json_path);
                }
                ImGui::EndMenu();
            }
            if (ImGui::BeginMenu("出力")) {
                if (ImGui::MenuItem("選択リブを DXF 出力...", nullptr, false, app.has_rib)) {
                    std::string def = (app.cfg.wing_name.empty() ? "wing" : app.cfg.wing_name) +
                                      "_rib_" + std::to_string(app.rib_index) + ".dxf";
                    if (auto p = winggen::save_file_dialog("DXF を保存", def, "DXF Files", "*.dxf")) {
                        app.status_msg = winggen::export_rib_dxf(*p, app.rib) ? ("DXF 保存: " + *p) : "DXF 出力失敗";
                    }
                }
                if (ImGui::MenuItem("全リブをフォルダへ一括 DXF 出力...", nullptr, false, app.has_rib)) {
                    if (auto d = winggen::select_folder_dialog("DXF 出力先フォルダを選択")) {
                        std::vector<winggen::RibResult> all_ribs;
                        for (size_t i = 0; i < app.cfg.y_positions.size(); ++i) {
                            all_ribs.push_back(app.engine.generate_rib_at_y(app.cfg, app.cfg.y_positions[i], static_cast<int>(i)));
                        }
                        int n = winggen::export_wing_dxf_dir(*d, app.cfg, all_ribs);
                        app.status_msg = "DXF 一括保存: " + std::to_string(n) + " ファイル -> " + *d;
                    }
                }
                if (ImGui::MenuItem("All-in-One DXF 出力 (全リブ+全ジグ)...", nullptr, false, app.has_rib)) {
                    std::string def = (app.cfg.wing_name.empty() ? "wing" : app.cfg.wing_name) + "_all_in_one.dxf";
                    if (auto p = winggen::save_file_dialog("All-in-One DXF を保存", def, "DXF Files", "*.dxf")) {
                        std::vector<winggen::RibResult> all_ribs;
                        for (size_t i = 0; i < app.cfg.y_positions.size(); ++i) {
                            all_ribs.push_back(app.engine.generate_rib_at_y(app.cfg, app.cfg.y_positions[i], static_cast<int>(i)));
                        }
                        if (app.dirty_jigs) app.rebuild_jigs();
                        bool ok = winggen::export_all_in_one_dxf(*p, app.cfg, all_ribs, app.jigs);
                        app.status_msg = ok ? ("All-in-One DXF 保存: " + *p) : "All-in-One DXF 出力失敗";
                    }
                }
                if (ImGui::MenuItem("パイプ展開図 全パーツ一括 DXF (All-in-One)...", nullptr, false, app.has_rib)) {
                    if (app.pipe_cut.dirty) app.rebuild_pipe_cutlines();
                    std::string def = (app.cfg.wing_name.empty() ? "wing" : app.cfg.wing_name) + "_pipe_cutlines.dxf";
                    if (auto p = winggen::save_file_dialog("パイプ展開図 All-in-One DXF を保存", def, "DXF Files", "*.dxf")) {
                        bool ok = winggen::export_all_pipe_cutlines_dxf(*p, app.pipe_cut.results);
                        app.status_msg = ok ? ("パイプ展開図 DXF 保存: " + *p) : "パイプ展開図 DXF 出力失敗 (パーツなし)";
                    }
                }
                ImGui::Separator();
                if (ImGui::MenuItem("選択リブ CNC G-code (.nc)...", nullptr, false, app.has_rib)) {
                    std::string def = (app.cfg.wing_name.empty() ? "wing" : app.cfg.wing_name) +
                                      "_rib_" + std::to_string(app.rib_index) + ".nc";
                    if (auto p = winggen::save_file_dialog("リブ CNC G-code を保存", def, "G-code", "*.nc *.gcode")) {
                        auto cs = winggen::load_cam_settings(app.store);
                        auto cr = winggen::generate_rib_gcode(app.rib, cs, def);
                        bool ok = winggen::write_gcode_file(*p, cr.gcode);
                        app.status_msg = ok ? ("CNC G-code 保存: " + *p + " (" + std::to_string(cr.line_count) + " lines)")
                                            : "CNC G-code 出力失敗";
                    }
                }
                if (ImGui::MenuItem("全リブ G-code を Nester へ送る (自動配置)", nullptr, false, app.has_rib)) {
                    auto cs = winggen::load_cam_settings(app.store);
                    nester_state.clear_all();
                    std::string prefix = app.cfg.wing_name.empty() ? "Rib" : app.cfg.wing_name;
                    for (size_t i = 0; i < app.cfg.y_positions.size(); ++i) {
                        auto r = app.engine.generate_rib_at_y(app.cfg, app.cfg.y_positions[i], static_cast<int>(i));
                        char nbuf[128];
                        std::snprintf(nbuf, sizeof(nbuf), "%s_Rib_%02zu.gcode", prefix.c_str(), i);
                        auto cr = winggen::generate_rib_gcode(r, cs, nbuf);
                        nester_state.add_gcode_text(cr.gcode, nbuf);
                    }
                    winggen::auto_nest_parts(nester_state.parts, nester_state.bed);
                    nester_state.need_fit = true;
                    mode = winggen::AppMode::GCodeNester;
                }
                if (ImGui::MenuItem("選択リブ G-code を Nester へ追加", nullptr, false, app.has_rib)) {
                    auto cs = winggen::load_cam_settings(app.store);
                    char nbuf[128];
                    std::snprintf(nbuf, sizeof(nbuf), "%s_Rib_%02d.gcode",
                                  app.cfg.wing_name.empty() ? "Rib" : app.cfg.wing_name.c_str(),
                                  app.rib_index);
                    auto cr = winggen::generate_rib_gcode(app.rib, cs, nbuf);
                    nester_state.add_gcode_text(cr.gcode, nbuf);
                    nester_state.need_fit = true;
                    mode = winggen::AppMode::GCodeNester;
                }
                if (ImGui::MenuItem("全ジグ G-code を Nester へ送る", nullptr, false, app.has_rib)) {
                    if (app.dirty_jigs) app.rebuild_jigs();
                    if (!app.jigs.empty()) {
                        auto cs = winggen::load_cam_settings(app.store);
                        nester_state.clear_all();
                        std::string prefix = app.cfg.wing_name.empty() ? "Jig" : app.cfg.wing_name;
                        for (const auto& j : app.jigs) {
                            char nbuf[128];
                            std::snprintf(nbuf, sizeof(nbuf), "%s_Jig_%02d.gcode", prefix.c_str(), j.jig_idx + 1);
                            auto cr = winggen::generate_jig_gcode(j, cs);
                            nester_state.add_gcode_text(cr.gcode, nbuf);
                        }
                        winggen::auto_nest_parts(nester_state.parts, nester_state.bed, &nester_state.collision_points);
                        nester_state.need_fit = true;
                        mode = winggen::AppMode::GCodeNester;
                    }
                }
                if (ImGui::MenuItem("全 後縁バルサ G-code を Nester へ送る (RootSide / TipSide)", nullptr, false, app.has_rib && app.cfg.te_balsa_act)) {
                    auto cs = winggen::load_cam_settings(app.store);
                    nester_state.clear_all();
                    std::string prefix = app.cfg.wing_name.empty() ? "Wing" : app.cfg.wing_name;
                    for (size_t i = 0; i < app.cfg.y_positions.size(); ++i) {
                        auto r = app.engine.generate_rib_at_y(app.cfg, app.cfg.y_positions[i], static_cast<int>(i));
                        if (r.te_balsa_rootside_pts.size() >= 3) {
                            winggen::RibResult r_rs = r;
                            r_rs.te_balsa_pts = r.te_balsa_rootside_pts;
                            char nbuf[128];
                            std::snprintf(nbuf, sizeof(nbuf), "%s_TE_Balsa_%02zu_RootSide.gcode", prefix.c_str(), i);
                            auto cr = winggen::generate_te_balsa_gcode(r_rs, cs, app.cfg.te_balsa_thick, nbuf);
                            if (!cr.gcode.empty()) nester_state.add_gcode_text(cr.gcode, nbuf);
                        }
                        if (r.te_balsa_tipside_pts.size() >= 3) {
                            winggen::RibResult r_ts = r;
                            r_ts.te_balsa_pts = r.te_balsa_tipside_pts;
                            char nbuf[128];
                            std::snprintf(nbuf, sizeof(nbuf), "%s_TE_Balsa_%02zu_TipSide.gcode", prefix.c_str(), i);
                            auto cr = winggen::generate_te_balsa_gcode(r_ts, cs, app.cfg.te_balsa_thick, nbuf);
                            if (!cr.gcode.empty()) nester_state.add_gcode_text(cr.gcode, nbuf);
                        }
                    }
                    winggen::auto_nest_parts(nester_state.parts, nester_state.bed, &nester_state.collision_points);
                    nester_state.need_fit = true;
                    mode = winggen::AppMode::GCodeNester;
                }
                if (ImGui::MenuItem("選択ジグ CNC G-code (.nc)...", nullptr, false, app.has_rib)) {
                    if (app.dirty_jigs) app.rebuild_jigs();
                    if (!app.jigs.empty()) {
                        const auto& j = app.jigs[static_cast<size_t>(std::clamp(app.selected_jig_idx, 0, static_cast<int>(app.jigs.size()) - 1))];
                        std::string def = (app.cfg.wing_name.empty() ? "wing" : app.cfg.wing_name) + "_jig_" + std::to_string(j.jig_idx) + ".nc";
                        if (auto p = winggen::save_file_dialog("ジグ CNC G-code を保存", def, "G-code", "*.nc *.gcode")) {
                            auto cs = winggen::load_cam_settings(app.store);
                            auto cr = winggen::generate_jig_gcode(j, cs);
                            bool ok = winggen::write_gcode_file(*p, cr.gcode);
                            app.status_msg = ok ? ("ジグ G-code 保存: " + *p + " (" + std::to_string(cr.line_count) + " lines)")
                                                : "ジグ G-code 出力失敗";
                        }
                    }
                }
                if (ImGui::MenuItem("フォームカッター 4軸 XYUV G-code (.nc)...", nullptr, false, app.has_rib && app.cfg.y_positions.size() >= 2)) {
                    std::string def = (app.cfg.wing_name.empty() ? "wing" : app.cfg.wing_name) + "_foam_xyuv.nc";
                    if (auto p = winggen::save_file_dialog("フォーム XYUV G-code を保存", def, "G-code", "*.nc *.gcode")) {
                        auto r0 = app.engine.generate_rib_at_y(app.cfg, app.cfg.y_positions.front(), 0);
                        int last = static_cast<int>(app.cfg.y_positions.size()) - 1;
                        auto r1 = app.engine.generate_rib_at_y(app.cfg, app.cfg.y_positions.back(), last);
                        auto fs = winggen::load_foam_settings(app.store);
                        auto fr = winggen::generate_foam_xyuv_gcode(r0, app.cfg.y_positions.front(),
                                                                    r1, app.cfg.y_positions.back(), fs);
                        bool ok = winggen::write_gcode_file(*p, fr.gcode);
                        app.status_msg = ok ? ("Foam XYUV 保存: " + *p + " (" + std::to_string(fr.point_count) + " pts)")
                                            : "Foam XYUV 出力失敗";
                    }
                }
                ImGui::Separator();
                if (ImGui::MenuItem("全翼 3D GLB を出力...", nullptr, false, app.has_rib)) {
                    std::string def = (app.cfg.wing_name.empty() ? "wing" : app.cfg.wing_name) + "_cpp.glb";
                    if (auto p = winggen::save_file_dialog("3D GLB を保存", def, "GLB Files", "*.glb")) {
                        std::vector<winggen::RibResult> all_ribs;
                        for (size_t i = 0; i < app.cfg.y_positions.size(); ++i) {
                            all_ribs.push_back(app.engine.generate_rib_at_y(app.cfg, app.cfg.y_positions[i], static_cast<int>(i)));
                        }
                        auto parts = winggen::build_wing_3d_scene(app.cfg, all_ribs);
                        app.status_msg = winggen::export_scene_glb(*p, parts) ? ("GLB 保存: " + *p) : "GLB 出力失敗";
                    }
                }
                ImGui::EndMenu();
            }
            if (ImGui::BeginMenu("表示")) {
                if (ImGui::MenuItem("全体フィット (R)")) {
                    app.need_fit = true;
                    app.vp3d.fit_camera();
                }
                ImGui::Separator();
                bool is_dark = (winggen::current_theme_mode() == winggen::ThemeMode::Dark);
                if (ImGui::MenuItem("ダークテーマ (Dark)", nullptr, is_dark)) {
                    winggen::apply_ui_theme(winggen::ThemeMode::Dark);
                }
                if (ImGui::MenuItem("ライトテーマ (Light)", nullptr, !is_dark)) {
                    winggen::apply_ui_theme(winggen::ThemeMode::Light);
                }
                ImGui::EndMenu();
            }
            }  // if (mode == Batch)
            float right_x = static_cast<float>(win_w) - 390.0f;
            if (right_x > ImGui::GetCursorPosX() + 20.0f) ImGui::SameLine(right_x);
            bool is_dark_now = (winggen::current_theme_mode() == winggen::ThemeMode::Dark);
            if (ImGui::SmallButton(is_dark_now ? "Light 切替" : "Dark 切替")) {
                winggen::apply_ui_theme(is_dark_now ? winggen::ThemeMode::Light : winggen::ThemeMode::Dark);
            }
            ImGui::SameLine();
            ImGui::TextDisabled("WingGenerator 2.0.0 | %zu keys", app.store.key_count());
            ImGui::EndMainMenuBar();
        }

        auto apply_launcher_action = [&](const winggen::LauncherAction& act) {
            if (!act.status_msg.empty()) app.status_msg = act.status_msg;
            if (!act.launch_glb_viewer_path.empty()) {
                bool ok = winggen::launch_external_glb_viewer(exe_dir, act.launch_glb_viewer_path);
                app.status_msg = ok ? ("GLB ビューア起動: " + act.launch_glb_viewer_path)
                                    : "winggen_viewer が見つかりません";
            }
            if (act.switch_mode) {
                mode = act.next_mode;
                if (mode == winggen::AppMode::Batch) {
                    if (!act.open_json_path.empty()) {
                        app.load_project(act.open_json_path);
                    } else if (!app.has_rib && !app.presets.empty()) {
                        app.load_project(app.presets.front());
                    }
                }
            }
        };

        if (mode == winggen::AppMode::Launcher) {
            auto act = winggen::draw_launcher_screen(win_w, win_h, menu_h, app.presets, app.status_msg);
            apply_launcher_action(act);
        } else if (mode == winggen::AppMode::FullWing) {
            auto act = winggen::draw_full_wing_mode_v2(win_w, win_h, menu_h, exe_dir, app.presets, full_wing_state, app.vp3d);
            apply_launcher_action(act);
        } else if (mode == winggen::AppMode::FoamCam) {
            auto act = winggen::draw_foam_cam_mode(win_w, win_h, menu_h, app.presets, foam_cam_state);
            if (!act.send_foam_gcode.empty()) {
                if (nester_state.parts.empty()) {
                    nester_state.bed.machine_mode = winggen::NesterMachineMode::FoamCutter;
                    nester_state.bed.foam_kerf_mm = act.send_foam_kerf;
                    if (act.send_foam_span > 10.0) nester_state.bed.foam_block_span_mm = act.send_foam_span;
                    if (act.send_foam_wire_dist > 10.0) nester_state.bed.foam_wire_dist_mm = act.send_foam_wire_dist;
                }
                nester_state.add_gcode_text(act.send_foam_gcode, act.send_foam_name);
                nester_state.need_fit = true;
                nester_state.sim_need_fit = true;
            }
            apply_launcher_action(act);
        } else if (mode == winggen::AppMode::GCodeNester) {
            auto act = winggen::draw_gcode_nester_mode(win_w, win_h, menu_h, nester_state);
            apply_launcher_action(act);
        } else {

        const float sidebar_w = std::clamp(app.sidebar_w, 340.0f, std::max(420.0f, static_cast<float>(win_w) * 0.48f));

        // ============================================================
        // Left Sidebar: Project, Full batch_mode Tabs & Rib List
        // ============================================================
        ImGui::SetNextWindowPos(ImVec2(0, menu_h));
        ImGui::SetNextWindowSize(ImVec2(sidebar_w, static_cast<float>(win_h) - menu_h));
        ImGui::Begin("パラメータ設定", nullptr,
                     ImGuiWindowFlags_NoResize | ImGuiWindowFlags_NoMove | ImGuiWindowFlags_NoCollapse);

        // Preset selector + Reload + Quick Exports
        if (!app.presets.empty()) {
            const char* cur_label = (app.selected_preset >= 0 &&
                                     static_cast<size_t>(app.selected_preset) < app.presets.size())
                                        ? app.presets[static_cast<size_t>(app.selected_preset)].c_str()
                                        : app.current_json_path.c_str();
            ImGui::SetNextItemWidth(-70.0f);
            if (ImGui::BeginCombo("##preset", cur_label)) {
                for (size_t i = 0; i < app.presets.size(); ++i) {
                    bool sel = (static_cast<int>(i) == app.selected_preset);
                    if (ImGui::Selectable(app.presets[i].c_str(), sel)) {
                        app.load_project(app.presets[i]);
                    }
                    if (sel) ImGui::SetItemDefaultFocus();
                }
                ImGui::EndCombo();
            }
            ImGui::SameLine();
            if (ImGui::Button("再読込")) {
                if (!app.current_json_path.empty()) app.load_project(app.current_json_path);
            }
        }

        if (!app.status_msg.empty()) {
            ImGui::TextDisabled("%s", app.status_msg.c_str());
        }
        ImGui::Separator();

        // Scrollable full batch_mode parameter tabs
        float avail_h = ImGui::GetContentRegionAvail().y;
        float params_h = std::max(220.0f, avail_h - 245.0f);
        ImGui::BeginChild("ParamTabsScroll", ImVec2(0, params_h), false);
        if (winggen::draw_batch_param_tabs(app.store, app.cfg, app.export_sel, app.status_msg)) {
            app.cfg = app.store.to_project_config();
            app.dirty = true;
        }
        if (app.export_sel.req_open_foam_cam) {
            app.export_sel.req_open_foam_cam = false;
            winggen::init_foam_cam_from_batch(foam_cam_state, app.cfg, app.store,
                                              app.export_sel.foam_start_idx, app.export_sel.foam_end_idx);
            mode = winggen::AppMode::FoamCam;
        }
        ImGui::EndChild();

        // Handle single-rib DXF / STL / full-wing GLB export requests triggered from Export3D tab
        if (app.export_sel.req_export_single_dxf && app.has_rib) {
            app.export_sel.req_export_single_dxf = false;
            std::string out = (app.cfg.wing_name.empty() ? "wing" : app.cfg.wing_name) +
                              "_rib_" + std::to_string(app.rib_index) + ".dxf";
            bool ok = winggen::export_rib_dxf(out, app.rib);
            app.status_msg = ok ? ("DXF 保存: " + out) : "DXF 出力失敗";
        }
        if (app.export_sel.req_export_stl && app.has_rib) {
            app.export_sel.req_export_stl = false;
            std::string out = (app.cfg.wing_name.empty() ? "wing" : app.cfg.wing_name) +
                              "_rib_" + std::to_string(app.rib_index) + ".stl";
            double thick = winggen::get_rib_thickness_at_index(app.cfg, app.rib_index);
            auto [ys, ye] = winggen::get_rib_extrude_range(
                app.cfg.y_positions[static_cast<size_t>(app.rib_index)],
                app.rib_index, static_cast<int>(app.cfg.y_positions.size()),
                thick, app.cfg.rib_extrude_align, app.cfg.wing_type);
            bool ok = winggen::export_mesh_stl(out, winggen::extrude_rib_3d(app.rib, ys, ye));
            app.status_msg = ok ? ("STL 保存: " + out) : "STL 出力失敗";
        }
        if (app.export_sel.req_export_glb && app.has_rib) {
            app.export_sel.req_export_glb = false;
            std::string out = (app.cfg.wing_name.empty() ? "wing" : app.cfg.wing_name) + "_cpp.glb";
            std::vector<winggen::RibResult> all_ribs;
            all_ribs.reserve(app.cfg.y_positions.size());
            for (size_t i = 0; i < app.cfg.y_positions.size(); ++i) {
                all_ribs.push_back(app.engine.generate_rib_at_y(
                    app.cfg, app.cfg.y_positions[i], static_cast<int>(i)));
            }
            bool ok = winggen::export_scene_glb(out, winggen::build_wing_3d_scene(app.cfg, all_ribs));
            app.status_msg = ok ? ("GLB 保存: " + out) : "GLB 出力失敗";
        }

        // Handle unified DXF / CNC G-code / Nester export requests triggered from DXF / CNC tabs
        if (app.export_sel.req_export_dxf && app.has_rib) {
            app.export_sel.req_export_dxf = false;
            bool all_in_one = app.store.get_bool("dxf_all_in_one", false);
            bool is_c = winggen::is_center_wing(app.cfg.wing_type);
            int total_r = static_cast<int>(app.cfg.y_positions.size());
            std::string pfx = app.cfg.wing_name.empty() ? "" : (app.cfg.wing_name + "_");
            winggen::DxfExportOptions dopt;
            dopt.layer_rib_outline = app.store.get_bool("dxf_layer_rib_outline", true);
            dopt.layer_holes       = app.store.get_bool("dxf_layer_holes", true);
            dopt.layer_truss       = app.store.get_bool("dxf_layer_truss", true);
            dopt.layer_plank       = app.store.get_bool("dxf_layer_plank", true);
            dopt.layer_te_part     = app.store.get_bool("dxf_layer_te_part", true);
            dopt.layer_te_balsa    = app.store.get_bool("dxf_layer_te_balsa", true);

            if (all_in_one) {
                std::string def = (app.cfg.wing_name.empty() ? "wing" : app.cfg.wing_name) + "_selected_all_in_one.dxf";
                if (auto p = winggen::save_file_dialog("All-in-One DXF を保存 (選択パーツ)", def, "DXF Files", "*.dxf")) {
                    std::vector<winggen::RibResult> sel_ribs;
                    for (size_t i = 0; i < app.cfg.y_positions.size(); ++i) {
                        if (app.export_sel.is_dxf_selected("rib___" + std::to_string(i), true)) {
                            sel_ribs.push_back(app.engine.generate_rib_at_y(app.cfg, app.cfg.y_positions[i], static_cast<int>(i)));
                        }
                    }
                    if (app.dirty_jigs) app.rebuild_jigs();
                    std::vector<winggen::JigResult> sel_jigs;
                    for (size_t j = 0; j < app.jigs.size(); ++j) {
                        if (app.export_sel.is_dxf_selected("jig_" + std::to_string(j), true)) {
                            sel_jigs.push_back(app.jigs[j]);
                        }
                    }
                    bool ok = winggen::export_all_in_one_dxf(*p, app.cfg, sel_ribs, sel_jigs, dopt);
                    app.status_msg = ok ? ("All-in-One DXF 保存: " + *p) : "All-in-One DXF 出力失敗";
                }
            } else if (auto dir = winggen::select_folder_dialog("選択パーツの DXF 出力先フォルダを選択")) {
                int cnt = 0;
                // 1. Selected Normal Ribs
                for (size_t i = 0; i < app.cfg.y_positions.size(); ++i) {
                    if (!app.export_sel.is_dxf_selected("rib___" + std::to_string(i), true)) continue;
                    auto r = app.engine.generate_rib_at_y(app.cfg, app.cfg.y_positions[i], static_cast<int>(i));
                    char fn[160];
                    std::snprintf(fn, sizeof(fn), "%s/%sRib_%02zu_Y%.1fmm.dxf", dir->c_str(), pfx.c_str(), i, app.cfg.y_positions[i]);
                    if (winggen::export_rib_dxf(fn, r, dopt)) ++cnt;
                }
                // 2. Selected Carbon Ribs (RootSide / TipSide)
                auto try_export_cr_dxf = [&](const std::string& key, const char* loc_tag, const char* side_tag,
                                             int idx, bool is_tipside, double te_cut_ov) {
                    if (idx < 0 || idx >= total_r || !app.export_sel.is_dxf_selected(key, true)) return;
                    double yl = app.cfg.y_positions[static_cast<size_t>(idx)];
                    double tr = winggen::get_rib_thickness_at_index(app.cfg, idx);
                    auto [cs, ce] = winggen::RibEngine::get_sandwich_extrude_range(
                        yl, idx, total_r, tr, app.cfg.cr_thick, app.cfg.rib_extrude_align, app.cfg.wing_type, is_tipside);
                    auto cr_res = app.engine.generate_rib_at_y_range(app.cfg, yl, idx, cs, ce, true, false, te_cut_ov);
                    char fn[180];
                    std::snprintf(fn, sizeof(fn), "%s/%sCarbonRib_%s_%s_Y%.1fmm.dxf", dir->c_str(), pfx.c_str(), loc_tag, side_tag, yl);
                    if (winggen::export_rib_dxf(fn, cr_res, dopt)) ++cnt;
                };
                if (total_r > 0 && app.cfg.cr_thick > 0.0) {
                    if (is_c) {
                        int c_idx = -1;
                        for (int i = 0; i < total_r; ++i) if (std::abs(app.cfg.y_positions[i]) < 1e-3) { c_idx = i; break; }
                        if (c_idx >= 0) {
                            if (app.cfg.cr_root_out_act) try_export_cr_dxf("carbon_root_rootside_" + std::to_string(c_idx), "Center", "RootSide", c_idx, false, app.cfg.cr_root_out_te ? app.cfg.te_cut : 0.0);
                            if (app.cfg.cr_root_in_act)  try_export_cr_dxf("carbon_root_tipside_"  + std::to_string(c_idx), "Center", "TipSide",  c_idx, true,  app.cfg.te_cut);
                        }
                        if (app.cfg.cr_tip_in_act) {
                            try_export_cr_dxf("carbon_tip_rootside_0", "LeftTip", "RootSide", 0, false, app.cfg.te_cut);
                            try_export_cr_dxf("carbon_tip_rootside_" + std::to_string(total_r - 1), "RightTip", "RootSide", total_r - 1, false, app.cfg.te_cut);
                        }
                        if (app.cfg.cr_tip_out_act) {
                            try_export_cr_dxf("carbon_tip_tipside_0", "LeftTip", "TipSide", 0, true, app.cfg.cr_tip_out_te ? app.cfg.te_cut : 0.0);
                            try_export_cr_dxf("carbon_tip_tipside_" + std::to_string(total_r - 1), "RightTip", "TipSide", total_r - 1, true, app.cfg.cr_tip_out_te ? app.cfg.te_cut : 0.0);
                        }
                    } else {
                        if (app.cfg.cr_root_out_act) try_export_cr_dxf("carbon_root_rootside_0", "Root", "RootSide", 0, false, app.cfg.cr_root_out_te ? app.cfg.te_cut : 0.0);
                        if (app.cfg.cr_root_in_act)  try_export_cr_dxf("carbon_root_tipside_0",  "Root", "TipSide",  0, true,  app.cfg.te_cut);
                        if (app.cfg.cr_tip_in_act)   try_export_cr_dxf("carbon_tip_rootside_" + std::to_string(total_r - 1), "Tip", "RootSide", total_r - 1, false, app.cfg.te_cut);
                        if (app.cfg.cr_tip_out_act)  try_export_cr_dxf("carbon_tip_tipside_"  + std::to_string(total_r - 1), "Tip", "TipSide",  total_r - 1, true,  app.cfg.cr_tip_out_te ? app.cfg.te_cut : 0.0);
                    }
                }
                // 3. Selected TE Balsa (RootSide / TipSide)
                if (app.cfg.te_balsa_act) {
                    winggen::DxfExportOptions tb_opt;
                    tb_opt.layer_rib_outline = tb_opt.layer_holes = tb_opt.layer_truss = tb_opt.layer_plank = tb_opt.layer_te_part = tb_opt.layer_xbrace = false;
                    tb_opt.layer_te_balsa = true;
                    for (size_t i = 0; i < app.cfg.y_positions.size(); ++i) {
                        bool sel_rs = app.export_sel.is_dxf_selected("te_balsa_" + std::to_string(i) + "_rootside", true);
                        bool sel_ts = app.export_sel.is_dxf_selected("te_balsa_" + std::to_string(i) + "_tipside", true);
                        if (!sel_rs && !sel_ts) continue;
                        auto r = app.engine.generate_rib_at_y(app.cfg, app.cfg.y_positions[i], static_cast<int>(i));
                        if (sel_rs && r.te_balsa_rootside_pts.size() >= 3) {
                            winggen::RibResult tr;
                            tr.te_balsa_pts = r.te_balsa_rootside_pts;
                            double ym = 0.5 * (r.te_balsa_rs_ys + r.te_balsa_rs_ye);
                            char fn[180];
                            std::snprintf(fn, sizeof(fn), "%s/%sTE_Balsa_No.%zu_RootSide_Y%.1fmm.dxf", dir->c_str(), pfx.c_str(), i, ym);
                            if (winggen::export_rib_dxf(fn, tr, tb_opt)) ++cnt;
                        }
                        if (sel_ts && r.te_balsa_tipside_pts.size() >= 3) {
                            winggen::RibResult tr;
                            tr.te_balsa_pts = r.te_balsa_tipside_pts;
                            double ym = 0.5 * (r.te_balsa_ts_ys + r.te_balsa_ts_ye);
                            char fn[180];
                            std::snprintf(fn, sizeof(fn), "%s/%sTE_Balsa_No.%zu_TipSide_Y%.1fmm.dxf", dir->c_str(), pfx.c_str(), i, ym);
                            if (winggen::export_rib_dxf(fn, tr, tb_opt)) ++cnt;
                        }
                    }
                }
                // 4. Selected Jigs
                if (app.dirty_jigs) app.rebuild_jigs();
                for (size_t j = 0; j < app.jigs.size(); ++j) {
                    if (!app.export_sel.is_dxf_selected("jig_" + std::to_string(j), true)) continue;
                    char fn[160];
                    std::snprintf(fn, sizeof(fn), "%s/%sJig_No.%zu_Y%.1fmm.dxf", dir->c_str(), pfx.c_str(), j + 1, app.jigs[j].y_pos);
                    if (winggen::export_jig_dxf(fn, app.jigs[j])) ++cnt;
                }
                app.status_msg = "選択 DXF 出力完了: " + std::to_string(cnt) + " ファイル -> " + *dir;
            }
        }

        if ((app.export_sel.req_export_gcode || app.export_sel.req_send_to_nester) && app.has_rib) {
            bool to_nester = app.export_sel.req_send_to_nester;
            app.export_sel.req_export_gcode = false;
            app.export_sel.req_send_to_nester = false;

            std::optional<std::string> out_dir;
            if (!to_nester) {
                out_dir = winggen::select_folder_dialog("選択パーツの CNC G-code 出力先フォルダを選択");
            }
            if (to_nester || out_dir.has_value()) {
                auto cs = winggen::load_cam_settings(app.store);
                bool is_c = winggen::is_center_wing(app.cfg.wing_type);
                int total_r = static_cast<int>(app.cfg.y_positions.size());
                std::string pfx = app.cfg.wing_name.empty() ? "Wing" : app.cfg.wing_name;
                if (to_nester) nester_state.clear_all();
                int cnt = 0;
                auto emit_gc = [&](const std::string& gcode, const std::string& fname) {
                    if (gcode.empty()) return;
                    if (to_nester) {
                        if (nester_state.add_gcode_text(gcode, fname)) ++cnt;
                    } else {
                        if (winggen::write_gcode_file(*out_dir + "/" + fname, gcode)) ++cnt;
                    }
                };

                // 1. Selected Normal Ribs
                for (size_t i = 0; i < app.cfg.y_positions.size(); ++i) {
                    if (!app.export_sel.is_cnc_selected("rib___" + std::to_string(i), true)) continue;
                    auto r = app.engine.generate_rib_at_y(app.cfg, app.cfg.y_positions[i], static_cast<int>(i));
                    char nbuf[128];
                    std::snprintf(nbuf, sizeof(nbuf), "%s_Rib_%02zu_Y%.1f.gcode", pfx.c_str(), i, app.cfg.y_positions[i]);
                    emit_gc(winggen::generate_rib_gcode(r, cs, nbuf).gcode, nbuf);
                }
                // 2. Selected Carbon Ribs (RootSide / TipSide)
                auto try_emit_cr = [&](const std::string& key, const char* loc_tag, const char* side_tag,
                                       int idx, bool is_tipside, double te_cut_ov) {
                    if (idx < 0 || idx >= total_r || !app.export_sel.is_cnc_selected(key, true)) return;
                    double yl = app.cfg.y_positions[static_cast<size_t>(idx)];
                    double tr = winggen::get_rib_thickness_at_index(app.cfg, idx);
                    auto [cs_y, ce_y] = winggen::RibEngine::get_sandwich_extrude_range(
                        yl, idx, total_r, tr, app.cfg.cr_thick, app.cfg.rib_extrude_align, app.cfg.wing_type, is_tipside);
                    auto cr_res = app.engine.generate_rib_at_y_range(app.cfg, yl, idx, cs_y, ce_y, true, false, te_cut_ov);
                    char nbuf[140];
                    std::snprintf(nbuf, sizeof(nbuf), "%s_CarbonRib_%s_%s_Y%.1f.gcode", pfx.c_str(), loc_tag, side_tag, yl);
                    emit_gc(winggen::generate_rib_gcode(cr_res, cs, nbuf).gcode, nbuf);
                };
                if (total_r > 0 && app.cfg.cr_thick > 0.0) {
                    if (is_c) {
                        int c_idx = -1;
                        for (int i = 0; i < total_r; ++i) if (std::abs(app.cfg.y_positions[i]) < 1e-3) { c_idx = i; break; }
                        if (c_idx >= 0) {
                            if (app.cfg.cr_root_out_act) try_emit_cr("carbon_root_rootside_" + std::to_string(c_idx), "Center", "RootSide", c_idx, false, app.cfg.cr_root_out_te ? app.cfg.te_cut : 0.0);
                            if (app.cfg.cr_root_in_act)  try_emit_cr("carbon_root_tipside_"  + std::to_string(c_idx), "Center", "TipSide",  c_idx, true,  app.cfg.te_cut);
                        }
                        if (app.cfg.cr_tip_in_act) {
                            try_emit_cr("carbon_tip_rootside_0", "LeftTip", "RootSide", 0, false, app.cfg.te_cut);
                            try_emit_cr("carbon_tip_rootside_" + std::to_string(total_r - 1), "RightTip", "RootSide", total_r - 1, false, app.cfg.te_cut);
                        }
                        if (app.cfg.cr_tip_out_act) {
                            try_emit_cr("carbon_tip_tipside_0", "LeftTip", "TipSide", 0, true, app.cfg.cr_tip_out_te ? app.cfg.te_cut : 0.0);
                            try_emit_cr("carbon_tip_tipside_" + std::to_string(total_r - 1), "RightTip", "TipSide", total_r - 1, true, app.cfg.cr_tip_out_te ? app.cfg.te_cut : 0.0);
                        }
                    } else {
                        if (app.cfg.cr_root_out_act) try_emit_cr("carbon_root_rootside_0", "Root", "RootSide", 0, false, app.cfg.cr_root_out_te ? app.cfg.te_cut : 0.0);
                        if (app.cfg.cr_root_in_act)  try_emit_cr("carbon_root_tipside_0",  "Root", "TipSide",  0, true,  app.cfg.te_cut);
                        if (app.cfg.cr_tip_in_act)   try_emit_cr("carbon_tip_rootside_" + std::to_string(total_r - 1), "Tip", "RootSide", total_r - 1, false, app.cfg.te_cut);
                        if (app.cfg.cr_tip_out_act)  try_emit_cr("carbon_tip_tipside_"  + std::to_string(total_r - 1), "Tip", "TipSide",  total_r - 1, true,  app.cfg.cr_tip_out_te ? app.cfg.te_cut : 0.0);
                    }
                }
                // 3. Selected TE Balsa (RootSide / TipSide)
                if (app.cfg.te_balsa_act) {
                    for (size_t i = 0; i < app.cfg.y_positions.size(); ++i) {
                        bool sel_rs = app.export_sel.is_cnc_selected("te_balsa_" + std::to_string(i) + "_rootside", true);
                        bool sel_ts = app.export_sel.is_cnc_selected("te_balsa_" + std::to_string(i) + "_tipside", true);
                        if (!sel_rs && !sel_ts) continue;
                        auto r = app.engine.generate_rib_at_y(app.cfg, app.cfg.y_positions[i], static_cast<int>(i));
                        if (sel_rs && r.te_balsa_rootside_pts.size() >= 3) {
                            winggen::RibResult r_rs = r;
                            r_rs.te_balsa_pts = r.te_balsa_rootside_pts;
                            double ym = 0.5 * (r.te_balsa_rs_ys + r.te_balsa_rs_ye);
                            char nbuf[140];
                            std::snprintf(nbuf, sizeof(nbuf), "%s_TE_Balsa_%02zu_RootSide_Y%.1f.gcode", pfx.c_str(), i, ym);
                            emit_gc(winggen::generate_te_balsa_gcode(r_rs, cs, app.cfg.te_balsa_thick, nbuf).gcode, nbuf);
                        }
                        if (sel_ts && r.te_balsa_tipside_pts.size() >= 3) {
                            winggen::RibResult r_ts = r;
                            r_ts.te_balsa_pts = r.te_balsa_tipside_pts;
                            double ym = 0.5 * (r.te_balsa_ts_ys + r.te_balsa_ts_ye);
                            char nbuf[140];
                            std::snprintf(nbuf, sizeof(nbuf), "%s_TE_Balsa_%02zu_TipSide_Y%.1f.gcode", pfx.c_str(), i, ym);
                            emit_gc(winggen::generate_te_balsa_gcode(r_ts, cs, app.cfg.te_balsa_thick, nbuf).gcode, nbuf);
                        }
                    }
                }
                // 4. Selected Jigs
                if (app.dirty_jigs) app.rebuild_jigs();
                for (size_t j = 0; j < app.jigs.size(); ++j) {
                    if (!app.export_sel.is_cnc_selected("jig_" + std::to_string(j) + "_all", true)) continue;
                    char nbuf[128];
                    std::snprintf(nbuf, sizeof(nbuf), "%s_Jig_%02zu.gcode", pfx.c_str(), j + 1);
                    emit_gc(winggen::generate_jig_gcode(app.jigs[j], cs).gcode, nbuf);
                }

                if (to_nester) {
                    winggen::auto_nest_parts(nester_state.parts, nester_state.bed, &nester_state.collision_points);
                    nester_state.need_fit = true;
                    nester_state.sim_need_fit = true;
                    mode = winggen::AppMode::GCodeNester;
                } else {
                    app.status_msg = "選択 G-code 出力完了: " + std::to_string(cnt) + " ファイル -> " + *out_dir;
                }
            }
        }

        ImGui::Separator();
        ImGui::Text("リブ一覧 (%zu 枚)", app.cfg.y_positions.size());
        if (winggen::draw_rib_list_table(app.cfg, app.rib_index)) {
            app.dirty = true;
        }

        if (app.has_rib) {
            double mod_a = winggen::poly_area(app.rib.final_rib_mod);
            double truss_a = 0.0;
            for (const auto& h : app.rib.final_truss_holes) truss_a += winggen::poly_area(h);
            double cut_pct = (mod_a > 1e-6) ? (truss_a / mod_a * 100.0) : 0.0;
            ImGui::Text("生成: %.1f ms | 面積: %.0f mm^2 | 肉抜: %.1f%% | %.0f FPS",
                        app.last_gen_ms, mod_a, cut_pct, io.Framerate);
        }
        ImGui::End();

        // Draggable vertical splitter between sidebar and viewport
        ImGui::SetNextWindowPos(ImVec2(sidebar_w, menu_h));
        ImGui::SetNextWindowSize(ImVec2(6.0f, static_cast<float>(win_h) - menu_h));
        ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(0, 0));
        ImGui::Begin("##MainSplitterWin", nullptr,
                     ImGuiWindowFlags_NoTitleBar | ImGuiWindowFlags_NoResize | ImGuiWindowFlags_NoMove |
                     ImGuiWindowFlags_NoScrollbar | ImGuiWindowFlags_NoSavedSettings | ImGuiWindowFlags_NoBackground);
        winggen::draw_vertical_splitter("##MainSplitter", app.sidebar_w, 340.0f,
                                        std::max(420.0f, static_cast<float>(win_w) * 0.48f),
                                        static_cast<float>(win_h) - menu_h);
        ImGui::End();
        ImGui::PopStyleVar();

        // ============================================================
        // Right Main Viewport: 2D Rib CAD / 3D Wing GPU Tabs
        // ============================================================
        ImGui::SetNextWindowPos(ImVec2(sidebar_w + 6.0f, menu_h));
        ImGui::SetNextWindowSize(ImVec2(static_cast<float>(win_w) - sidebar_w - 6.0f, static_cast<float>(win_h) - menu_h));
        ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(6, 6));
        ImGui::Begin("ViewportContainer", nullptr,
                     ImGuiWindowFlags_NoTitleBar | ImGuiWindowFlags_NoResize |
                     ImGuiWindowFlags_NoMove | ImGuiWindowFlags_NoScrollbar |
                     ImGuiWindowFlags_NoScrollWithMouse);
        ImGui::PopStyleVar();

        if (ImGui::BeginTabBar("MainViewTabs")) {
            ImGuiTabItemFlags f2d = (init_tab == 0 && frame_count == 0) ? ImGuiTabItemFlags_SetSelected : 0;
            ImGuiTabItemFlags fpl = (init_tab == 1 && frame_count == 0) ? ImGuiTabItemFlags_SetSelected : 0;
            ImGuiTabItemFlags fjg = (init_tab == 2 && frame_count == 0) ? ImGuiTabItemFlags_SetSelected : 0;
            ImGuiTabItemFlags f3d = (init_tab == 3 && frame_count == 0) ? ImGuiTabItemFlags_SetSelected : 0;
            ImGuiTabItemFlags fwt = (init_tab == 4 && frame_count == 0) ? ImGuiTabItemFlags_SetSelected : 0;
            ImGuiTabItemFlags ffea = (init_tab == 5 && frame_count == 0) ? ImGuiTabItemFlags_SetSelected : 0;
            ImGuiTabItemFlags fpipe = (init_tab == 6 && frame_count == 0) ? ImGuiTabItemFlags_SetSelected : 0;

            if (ImGui::BeginTabItem("  2D リブ CAD  ", nullptr, f2d)) {
                app.active_tab = 0;

                if (ImGui::Button("フィット (R)")) {
                    app.need_fit = true;
                }
                ImGui::SameLine();
                ImGui::TextDisabled("| ドラッグ: 移動 | ホイール: 拡大縮小 | ダブルクリック / R: フィット");

                ImVec2 canvas_p0 = ImGui::GetCursorScreenPos();
                ImVec2 canvas_sz = ImGui::GetContentRegionAvail();
                if (canvas_sz.x < 50.0f) canvas_sz.x = 50.0f;
                if (canvas_sz.y < 50.0f) canvas_sz.y = 50.0f;

                if (app.need_fit) app.fit_view(canvas_sz.x, canvas_sz.y);

                ImGui::InvisibleButton("canvas_hit", canvas_sz,
                                       ImGuiButtonFlags_MouseButtonLeft |
                                       ImGuiButtonFlags_MouseButtonRight |
                                       ImGuiButtonFlags_MouseButtonMiddle);
                bool hovered = ImGui::IsItemHovered();

                if (ImGui::IsKeyPressed(ImGuiKey_R) && !io.WantTextInput) {
                    app.fit_view(canvas_sz.x, canvas_sz.y);
                }

                if (hovered) {
                    if (ImGui::IsMouseDragging(ImGuiMouseButton_Middle) ||
                        ImGui::IsMouseDragging(ImGuiMouseButton_Right) ||
                        ImGui::IsMouseDragging(ImGuiMouseButton_Left)) {
                        ImVec2 d = io.MouseDelta;
                        app.cam_cx -= static_cast<double>(d.x) / app.cam_scale;
                        app.cam_cy += static_cast<double>(d.y) / app.cam_scale;
                    }
                    if (io.MouseWheel != 0.0f) {
                        double mx = static_cast<double>(io.MousePos.x - canvas_p0.x);
                        double my = static_cast<double>(io.MousePos.y - canvas_p0.y);
                        double wx_before = app.cam_cx + (mx - 0.5 * canvas_sz.x) / app.cam_scale;
                        double wy_before = app.cam_cy - (my - 0.5 * canvas_sz.y) / app.cam_scale;
                        double factor = std::pow(1.15, static_cast<double>(io.MouseWheel));
                        app.cam_scale = std::clamp(app.cam_scale * factor, 0.05, 50.0);
                        app.cam_cx = wx_before - (mx - 0.5 * canvas_sz.x) / app.cam_scale;
                        app.cam_cy = wy_before + (my - 0.5 * canvas_sz.y) / app.cam_scale;
                    }
                    if (ImGui::IsMouseDoubleClicked(ImGuiMouseButton_Left)) {
                        app.fit_view(canvas_sz.x, canvas_sz.y);
                    }
                }

                ImDrawList* dl = ImGui::GetWindowDrawList();
                dl->PushClipRect(canvas_p0, ImVec2(canvas_p0.x + canvas_sz.x, canvas_p0.y + canvas_sz.y), true);
                dl->AddRectFilled(canvas_p0, ImVec2(canvas_p0.x + canvas_sz.x, canvas_p0.y + canvas_sz.y),
                                  IM_COL32(22, 24, 29, 255));

                if (app.layers.grid) {
                    double step = 100.0;
                    if (app.cam_scale * 100.0 > 180.0) step = 50.0;
                    if (app.cam_scale * 50.0 > 180.0) step = 20.0;
                    if (app.cam_scale * 20.0 > 180.0) step = 10.0;
                    if (app.cam_scale * 100.0 < 40.0) step = 200.0;

                    double x_min = app.cam_cx - 0.5 * canvas_sz.x / app.cam_scale;
                    double x_max = app.cam_cx + 0.5 * canvas_sz.x / app.cam_scale;
                    double y_min = app.cam_cy - 0.5 * canvas_sz.y / app.cam_scale;
                    double y_max = app.cam_cy + 0.5 * canvas_sz.y / app.cam_scale;

                    for (double gx = std::floor(x_min / step) * step; gx <= x_max; gx += step) {
                        float sx = canvas_p0.x + static_cast<float>(0.5 * canvas_sz.x + (gx - app.cam_cx) * app.cam_scale);
                        bool major = std::abs(gx) < 1e-6;
                        dl->AddLine(ImVec2(sx, canvas_p0.y), ImVec2(sx, canvas_p0.y + canvas_sz.y),
                                    major ? IM_COL32(75, 85, 100, 160) : IM_COL32(42, 46, 56, 120), 1.0f);
                        char buf[32];
                        std::snprintf(buf, sizeof(buf), "%.0f", gx);
                        dl->AddText(ImVec2(sx + 3.0f, canvas_p0.y + canvas_sz.y - 18.0f),
                                    IM_COL32(120, 130, 145, 200), buf);
                    }
                    for (double gy = std::floor(y_min / step) * step; gy <= y_max; gy += step) {
                        float sy = canvas_p0.y + static_cast<float>(0.5 * canvas_sz.y - (gy - app.cam_cy) * app.cam_scale);
                        bool major = std::abs(gy) < 1e-6;
                        dl->AddLine(ImVec2(canvas_p0.x, sy), ImVec2(canvas_p0.x + canvas_sz.x, sy),
                                    major ? IM_COL32(75, 85, 100, 160) : IM_COL32(42, 46, 56, 120), 1.0f);
                        char buf[32];
                        std::snprintf(buf, sizeof(buf), "%.0f", gy);
                        dl->AddText(ImVec2(canvas_p0.x + 6.0f, sy - 14.0f),
                                    IM_COL32(120, 130, 145, 200), buf);
                    }
                }

                if (app.has_rib) {
                    const auto& r = app.rib;
                    if (app.layers.chord_line) {
                        winggen::Poly2D cl{r.chord_le, r.chord_te};
                        draw_poly(dl, cl, canvas_p0, canvas_sz.x, canvas_sz.y,
                                  app.cam_cx, app.cam_cy, app.cam_scale, IM_COL32(120, 130, 145, 120), 1.0f, false);
                    }
                    if (app.layers.orig_airfoil) {
                        draw_poly(dl, r.final_rib_orig, canvas_p0, canvas_sz.x, canvas_sz.y,
                                  app.cam_cx, app.cam_cy, app.cam_scale, IM_COL32(80, 190, 220, 130), 1.1f);
                    }
                    if (app.layers.plank && !r.plank_poly_rot.empty()) {
                        draw_poly(dl, r.plank_poly_rot, canvas_p0, canvas_sz.x, canvas_sz.y,
                                  app.cam_cx, app.cam_cy, app.cam_scale, IM_COL32(70, 155, 255, 230), 1.6f);
                    }
                    if (app.layers.te_balsa) {
                        if (!r.te_balsa_rootside_pts.empty() || !r.te_balsa_tipside_pts.empty()) {
                            if (!r.te_balsa_rootside_pts.empty()) {
                                draw_poly(dl, r.te_balsa_rootside_pts, canvas_p0, canvas_sz.x, canvas_sz.y,
                                          app.cam_cx, app.cam_cy, app.cam_scale, IM_COL32(220, 145, 50, 230), 1.7f);
                            }
                            if (!r.te_balsa_tipside_pts.empty()) {
                                draw_poly(dl, r.te_balsa_tipside_pts, canvas_p0, canvas_sz.x, canvas_sz.y,
                                          app.cam_cx, app.cam_cy, app.cam_scale, IM_COL32(60, 185, 240, 220), 1.4f);
                            }
                        } else if (!r.te_balsa_pts.empty()) {
                            draw_poly(dl, r.te_balsa_pts, canvas_p0, canvas_sz.x, canvas_sz.y,
                                      app.cam_cx, app.cam_cy, app.cam_scale, IM_COL32(210, 160, 95, 220), 1.5f);
                        }
                    }
                    if (app.layers.te_part && !r.te_part_coords.empty()) {
                        draw_poly(dl, r.te_part_coords, canvas_p0, canvas_sz.x, canvas_sz.y,
                                  app.cam_cx, app.cam_cy, app.cam_scale, IM_COL32(250, 205, 80, 230), 1.6f);
                    }
                    if (app.layers.rib_outline && !r.final_rib_mod.empty()) {
                        draw_poly(dl, r.final_rib_mod, canvas_p0, canvas_sz.x, canvas_sz.y,
                                  app.cam_cx, app.cam_cy, app.cam_scale, IM_COL32(55, 235, 165, 255), 2.0f);
                    }
                    if (app.layers.stringers) {
                        for (const auto& sp : r.stringer_polys) {
                            draw_poly(dl, sp, canvas_p0, canvas_sz.x, canvas_sz.y,
                                      app.cam_cx, app.cam_cy, app.cam_scale, IM_COL32(90, 145, 255, 240), 1.6f);
                        }
                        for (const auto& cp : r.stringer_cap_polys) {
                            draw_poly(dl, cp, canvas_p0, canvas_sz.x, canvas_sz.y,
                                      app.cam_cx, app.cam_cy, app.cam_scale, IM_COL32(240, 95, 210, 255), 1.8f);
                        }
                    }
                    if (app.layers.caps) {
                        for (const auto& cp : r.rc1_cap_polys) {
                            draw_poly(dl, cp, canvas_p0, canvas_sz.x, canvas_sz.y,
                                      app.cam_cx, app.cam_cy, app.cam_scale, IM_COL32(200, 210, 225, 200), 1.3f);
                        }
                        for (const auto& cp : r.rc2_cap_polys) {
                            draw_poly(dl, cp, canvas_p0, canvas_sz.x, canvas_sz.y,
                                      app.cam_cx, app.cam_cy, app.cam_scale, IM_COL32(200, 210, 225, 200), 1.3f);
                        }
                        for (const auto& cp : r.te_cap_polys) {
                            draw_poly(dl, cp, canvas_p0, canvas_sz.x, canvas_sz.y,
                                      app.cam_cx, app.cam_cy, app.cam_scale, IM_COL32(235, 115, 115, 220), 1.4f);
                        }
                    }
                    if (app.layers.truss) {
                        for (const auto& th : r.final_truss_holes) {
                            draw_poly(dl, th, canvas_p0, canvas_sz.x, canvas_sz.y,
                                      app.cam_cx, app.cam_cy, app.cam_scale, IM_COL32(255, 145, 45, 255), 1.9f);
                        }
                    }
                    if (app.layers.holes) {
                        auto draw_hole = [&](const winggen::Poly2D& h, const winggen::Vec2& ct, ImU32 col) {
                            if (h.empty()) return;
                            draw_poly(dl, h, canvas_p0, canvas_sz.x, canvas_sz.y,
                                      app.cam_cx, app.cam_cy, app.cam_scale, col, 1.8f);
                            draw_crosshair(dl, ct, canvas_p0, canvas_sz.x, canvas_sz.y,
                                           app.cam_cx, app.cam_cy, app.cam_scale, col, 5.0f);
                        };
                        draw_hole(r.hole_m,  r.c_m,  IM_COL32(255, 95, 110, 255));
                        draw_hole(r.hole_r,  r.c_r,  IM_COL32(255, 165, 50, 255));
                        draw_hole(r.hole_f,  r.c_f,  IM_COL32(180, 120, 255, 255));
                        draw_hole(r.hole_f2, r.c_f2, IM_COL32(180, 120, 255, 255));
                        draw_hole(r.hole_b1, r.c_b1, IM_COL32(95, 230, 255, 255));
                        draw_hole(r.hole_b2, r.c_b2, IM_COL32(95, 230, 255, 255));
                        for (const auto& dp : r.diag_poly_pts_list) {
                            draw_poly(dl, dp, canvas_p0, canvas_sz.x, canvas_sz.y,
                                      app.cam_cx, app.cam_cy, app.cam_scale, IM_COL32(255, 210, 80, 255), 1.6f);
                        }
                    }
                    if (app.layers.xbrace) {
                        for (size_t i = 0; i < r.xb_r_active.size(); ++i) {
                            draw_poly(dl, r.xb_r_active[i], canvas_p0, canvas_sz.x, canvas_sz.y,
                                      app.cam_cx, app.cam_cy, app.cam_scale, IM_COL32(255, 235, 70, 255), 1.8f);
                            if (i < r.active_xb_centers.size()) {
                                draw_crosshair(dl, r.active_xb_centers[i], canvas_p0, canvas_sz.x, canvas_sz.y,
                                               app.cam_cx, app.cam_cy, app.cam_scale, IM_COL32(255, 235, 70, 255), 4.0f);
                            }
                        }
                        for (const auto& sk : r.xb_r_skipped) {
                            draw_poly(dl, sk, canvas_p0, canvas_sz.x, canvas_sz.y,
                                      app.cam_cx, app.cam_cy, app.cam_scale, IM_COL32(150, 150, 165, 140), 1.2f);
                        }
                    }
                    if (app.layers.tabs) {
                        for (const auto& tb : r.tab_centers) {
                            float sx = canvas_p0.x + static_cast<float>(0.5 * canvas_sz.x + (tb.x - app.cam_cx) * app.cam_scale);
                            float sy = canvas_p0.y + static_cast<float>(0.5 * canvas_sz.y - (tb.y - app.cam_cy) * app.cam_scale);
                            dl->AddCircleFilled(ImVec2(sx, sy), 3.0f, IM_COL32(90, 240, 140, 200));
                        }
                    }
                }

                {
                    double mx = static_cast<double>(io.MousePos.x - canvas_p0.x);
                    double my = static_cast<double>(io.MousePos.y - canvas_p0.y);
                    double wx = app.cam_cx + (mx - 0.5 * canvas_sz.x) / app.cam_scale;
                    double wy = app.cam_cy - (my - 0.5 * canvas_sz.y) / app.cam_scale;
                    char hud[180];
                    std::snprintf(hud, sizeof(hud),
                                  "Project: %s | Rib %d (Y=%.1f mm) | Cursor: (%.1f, %.1f) mm | Zoom: %.2fx | Drag: Pan, Wheel: Zoom, R: Fit",
                                  app.cfg.wing_name.c_str(), app.rib_index,
                                  app.cfg.y_positions.empty() ? 0.0 : app.cfg.y_positions[static_cast<size_t>(app.rib_index)],
                                  wx, wy, app.cam_scale);
                    dl->AddRectFilled(ImVec2(canvas_p0.x + 10, canvas_p0.y + 10),
                                      ImVec2(canvas_p0.x + canvas_sz.x - 10, canvas_p0.y + 34),
                                      IM_COL32(15, 17, 22, 200), 4.0f);
                    dl->AddText(ImVec2(canvas_p0.x + 18, canvas_p0.y + 15), IM_COL32(220, 230, 245, 240), hud);
                }

                dl->PopClipRect();
                ImGui::EndTabItem();
            }

            if (ImGui::BeginTabItem("  2D 平面図 (Planform)  ", nullptr, fpl)) {
                app.active_tab = 1;
                winggen::draw_planform_viewport(app.cfg, app.store, app.rib_index);
                ImGui::EndTabItem();
            }

            if (ImGui::BeginTabItem("  2D ジグ (Jig)  ", nullptr, fjg)) {
                app.active_tab = 2;
                if (app.dirty_jigs && app.has_rib) app.rebuild_jigs();
                if (winggen::draw_jig_viewport(app.jigs, app.selected_jig_idx, app.store)) {
                    app.rebuild_jigs();
                }
                ImGui::EndTabItem();
            }

            if (ImGui::BeginTabItem("  3Dビュー  ", nullptr, f3d)) {
                app.active_tab = 3;
                if (app.dirty_3d && app.has_rib) {
                    app.rebuild_3d();
                }

                // 3D Toolbar
                static bool show_3d_parts_panel = true;
                if (ImGui::Button("Rebuild 3D")) app.rebuild_3d();
                ImGui::SameLine();
                if (ImGui::Button("Fit (R)")) app.vp3d.fit_camera();
                ImGui::SameLine();
                if (ImGui::Button("Iso")) app.vp3d.set_view_preset(1);
                ImGui::SameLine();
                if (ImGui::Button("Top")) app.vp3d.set_view_preset(2);
                ImGui::SameLine();
                if (ImGui::Button("Front")) app.vp3d.set_view_preset(3);
                ImGui::SameLine();
                if (ImGui::Button("Side")) app.vp3d.set_view_preset(4);
                ImGui::SameLine();
                ImGui::Checkbox("Wireframe", &app.vp3d.wireframe);
                ImGui::SameLine();
                ImGui::Checkbox("部品表示", &show_3d_parts_panel);
                ImGui::SameLine();
                ImGui::TextDisabled("| %zu parts | %zu tris | Build: %.0f ms | %.0f FPS",
                                    app.vp3d.part_count(), app.vp3d.triangle_count(),
                                    app.last_3d_build_ms, io.Framerate);

                ImVec2 avail_3d = ImGui::GetContentRegionAvail();
                float panel_w = (show_3d_parts_panel && avail_3d.x > 340.0f) ? 185.0f : 0.0f;
                int rw = std::max(64, static_cast<int>(avail_3d.x - (panel_w > 0.0f ? (panel_w + 6.0f) : 0.0f)));
                int rh = std::max(64, static_cast<int>(avail_3d.y));

                ImVec2 vp_pos = ImGui::GetCursorScreenPos();
                int fbo_w = std::max(64, static_cast<int>(std::round(rw * io.DisplayFramebufferScale.x)));
                int fbo_h = std::max(64, static_cast<int>(std::round(rh * io.DisplayFramebufferScale.y)));
                app.vp3d.render(fbo_w, fbo_h);
                ImGui::Image(static_cast<ImTextureID>(static_cast<uintptr_t>(app.vp3d.color_texture_id())),
                             ImVec2(static_cast<float>(rw), static_cast<float>(rh)),
                             ImVec2(0, 1), ImVec2(1, 0));

                if (ImGui::IsItemHovered()) {
                    if (ImGui::IsMouseDragging(ImGuiMouseButton_Left)) {
                        app.vp3d.orbit(io.MouseDelta.x, io.MouseDelta.y);
                    }
                    if (ImGui::IsMouseDragging(ImGuiMouseButton_Middle) ||
                        ImGui::IsMouseDragging(ImGuiMouseButton_Right)) {
                        app.vp3d.pan(io.MouseDelta.x, io.MouseDelta.y);
                    }
                    if (io.MouseWheel != 0.0f) {
                        app.vp3d.zoom(io.MouseWheel);
                    }
                }
                if (ImGui::IsKeyPressed(ImGuiKey_R) && !io.WantTextInput) {
                    app.vp3d.fit_camera();
                }

                // Overlay hint
                ImDrawList* dl3 = ImGui::GetWindowDrawList();
                dl3->AddRectFilled(ImVec2(vp_pos.x + 10, vp_pos.y + 10),
                                   ImVec2(vp_pos.x + 410, vp_pos.y + 34),
                                   IM_COL32(15, 17, 22, 190), 4.0f);
                dl3->AddText(ImVec2(vp_pos.x + 18, vp_pos.y + 15), IM_COL32(220, 230, 245, 240),
                             "L-Drag: Orbit | M/R-Drag: Pan | Wheel: Zoom | R: Fit");

                // Joint dihedral protrusion warning overlay
                {
                    auto jchk = winggen::check_joint_dihedral_protrusion(app.cfg);
                    if (jchk.has_protrusion) {
                        float wy = vp_pos.y + 42.0f;
                        float bh = 10.0f + static_cast<float>(jchk.warnings.size()) * 18.0f;
                        float bw = std::min(static_cast<float>(rw) - 20.0f, 620.0f);
                        dl3->AddRectFilled(ImVec2(vp_pos.x + 10.0f, wy),
                                           ImVec2(vp_pos.x + 10.0f + bw, wy + bh),
                                           IM_COL32(145, 22, 22, 230), 5.0f);
                        dl3->AddRect(ImVec2(vp_pos.x + 10.0f, wy),
                                     ImVec2(vp_pos.x + 10.0f + bw, wy + bh),
                                     IM_COL32(255, 90, 90, 255), 5.0f, 0, 1.5f);
                        for (size_t wi = 0; wi < jchk.warnings.size(); ++wi) {
                            dl3->AddText(ImVec2(vp_pos.x + 18.0f, wy + 5.0f + static_cast<float>(wi) * 18.0f),
                                         IM_COL32(255, 235, 235, 255),
                                         ("[!] " + jchk.warnings[wi]).c_str());
                        }
                    }
                }

                // Docked 3D Part Visibility Panel
                if (panel_w > 0.0f) {
                    ImGui::SameLine(0.0f, 6.0f);
                    if (ImGui::BeginChild("##PartsVis3D", ImVec2(panel_w, static_cast<float>(rh)), ImGuiChildFlags_Borders)) {
                        ImGui::TextUnformatted("部品表示 ON/OFF");
                        if (ImGui::SmallButton("全表示")) app.vp3d.set_all_visible(true);
                        ImGui::SameLine();
                        if (ImGui::SmallButton("全非表示")) app.vp3d.set_all_visible(false);
                        ImGui::Separator();
                        for (const auto& cat : app.vp3d.categories()) {
                            bool vis = app.vp3d.is_category_visible(cat.name);
                            ImVec4 sw(cat.rgba[0], cat.rgba[1], cat.rgba[2], 1.0f);
                            ImGui::ColorButton(("##sw_" + cat.name).c_str(), sw,
                                               ImGuiColorEditFlags_NoTooltip | ImGuiColorEditFlags_NoPicker,
                                               ImVec2(12.0f, 12.0f));
                            ImGui::SameLine(0.0f, 5.0f);
                            char clbl[96];
                            std::snprintf(clbl, sizeof(clbl), "%s (%d)##v3d_%s", cat.name.c_str(), cat.count, cat.name.c_str());
                            if (ImGui::Checkbox(clbl, &vis)) {
                                app.vp3d.set_category_visible(cat.name, vis);
                            }
                        }
                    }
                    ImGui::EndChild();
                }

                ImGui::EndTabItem();
            }

            if (ImGui::BeginTabItem("  重量・諸元 (Weight)  ", nullptr, fwt)) {
                app.active_tab = 4;
                if (app.dirty_weight && app.has_rib) app.rebuild_weight();
                if (winggen::draw_weight_viewport(app.weight_summary, app.cfg, app.weight_props, app.status_msg)) {
                    app.dirty_weight = true;
                }
                ImGui::EndTabItem();
            }

            if (ImGui::BeginTabItem("  FEA / 空力解析  ", nullptr, ffea)) {
                app.active_tab = 5;
                if (!app.fea_synced && app.has_rib) app.sync_fea_defaults();
                if (app.has_rib) {
                    winggen::draw_fea_viewport(app.rib, app.cfg, app.rib_index,
                                               app.fea_cfg, app.fea_res, app.fea_disp_scale,
                                               app.status_msg);
                }
                ImGui::EndTabItem();
            }

            if (ImGui::BeginTabItem("  パイプ展開図 (Cutline)  ", nullptr, fpipe)) {
                app.active_tab = 6;
                if (app.pipe_cut.dirty && app.has_rib) app.rebuild_pipe_cutlines();
                if (winggen::draw_pipe_cutline_viewport(app.cfg, app.pipe_cut, app.status_msg)) {
                    app.rebuild_pipe_cutlines();
                }
                ImGui::EndTabItem();
            }
            ImGui::EndTabBar();
        }
        ImGui::End();
        }  // else (Batch mode)

        g_last_stage = "imgui_render";
        ImGui::Render();
        const auto& pal = winggen::ui_palette();
        glViewport(0, 0, fb_w, fb_h);
        glClearColor(pal.bg.x, pal.bg.y, pal.bg.z, 1.0f);
        glClear(GL_COLOR_BUFFER_BIT);
        ImGui_ImplOpenGL3_RenderDrawData(ImGui::GetDrawData());
        glfwSwapBuffers(window);

        ++frame_count;
        if (!screenshot_path.empty() && frame_count >= 3) {
            if (save_framebuffer_ppm(screenshot_path, fb_w, fb_h)) {
                std::cout << "APP_SCREENSHOT_SAVED: " << screenshot_path
                          << " (" << fb_w << "x" << fb_h << ")\n";
            }
            break;
        }
    }

    app.vp3d.shutdown();
    ImGui_ImplOpenGL3_Shutdown();
    ImGui_ImplGlfw_Shutdown();
    ImPlot::DestroyContext();
    ImGui::DestroyContext();
    glfwDestroyWindow(window);
    glfwTerminate();
    return 0;
}
