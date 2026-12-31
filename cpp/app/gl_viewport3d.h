#pragma once

#include "winggen/export_3d.h"

#include <array>
#include <cstdint>
#include <string>
#include <unordered_map>
#include <vector>

namespace winggen {

class GLViewport3D {
public:
    struct CategoryInfo {
        std::string name;
        std::array<float, 4> rgba = {0.7f, 0.7f, 0.7f, 1.0f};
        int count = 0;
    };

    GLViewport3D() = default;
    ~GLViewport3D();

    bool init();
    void shutdown();

    void upload_scene(const std::vector<ScenePart3D>& parts);
    void fit_camera();
    void set_view_preset(int preset);  // 1=Iso, 2=Top, 3=Front, 4=Side

    void orbit(float dx, float dy);
    void pan(float dx, float dy);
    void zoom(float wheel_delta);

    void render(int width, int height);

    uint32_t color_texture_id() const { return color_tex_; }
    size_t part_count() const { return gpu_parts_.size(); }
    size_t triangle_count() const { return total_tris_; }

    const std::vector<CategoryInfo>& categories() const { return categories_; }
    bool is_category_visible(const std::string& cat) const;
    void set_category_visible(const std::string& cat, bool visible);
    void set_all_visible(bool visible);

    bool show_skins = true;
    bool wireframe = false;

private:
    struct GpuPart {
        uint32_t vao = 0;
        uint32_t vbo = 0;
        uint32_t vertex_count = 0;
        float rgba[4] = {0.7f, 0.7f, 0.7f, 1.0f};
        bool is_skin = false;
        std::string name;
        std::string category;
    };

    void ensure_fbo(int w, int h);
    void clear_scene();

    bool initialized_ = false;
    uint32_t program_ = 0;
    uint32_t fbo_ = 0;
    uint32_t color_tex_ = 0;
    uint32_t depth_rbo_ = 0;
    int fbo_w_ = 0;
    int fbo_h_ = 0;

    std::vector<GpuPart> gpu_parts_;
    std::vector<CategoryInfo> categories_;
    std::unordered_map<std::string, bool> category_visible_;
    size_t total_tris_ = 0;

    // Bounding box
    float bb_min_[3] = {0, 0, 0};
    float bb_max_[3] = {1, 1, 1};

    // Orbit camera (degrees, world mm)
    float target_[3] = {0.0f, 1700.0f, 0.0f};
    float distance_ = 4500.0f;
    float yaw_deg_ = -38.0f;
    float pitch_deg_ = 24.0f;
};

}  // namespace winggen
