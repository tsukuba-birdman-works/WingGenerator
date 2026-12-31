#include "ui_theme.h"

#include <implot.h>
#ifdef IMGUI_ENABLE_FREETYPE
#include <misc/freetype/imgui_freetype.h>
#endif

#include <algorithm>
#include <cmath>
#include <filesystem>

namespace fs = std::filesystem;

namespace winggen {

namespace {

ImVec4 hex(uint32_t rgb, float a = 1.0f) {
    return ImVec4(((rgb >> 16) & 0xFF) / 255.0f,
                  ((rgb >> 8) & 0xFF) / 255.0f,
                  (rgb & 0xFF) / 255.0f, a);
}

ImU32 hex_u32(uint32_t rgb, uint8_t a = 255) {
    return IM_COL32((rgb >> 16) & 0xFF, (rgb >> 8) & 0xFF, rgb & 0xFF, a);
}

UIFonts g_fonts;
ThemeMode g_mode = ThemeMode::Dark;
UIThemePalette g_pal;

UIThemePalette make_dark_palette() {
    UIThemePalette p;
    p.bg            = hex(0x0b0f19);
    p.surface       = hex(0x111827);
    p.surface_alt   = hex(0x0f172a);
    p.input_bg      = hex(0x1e293b);
    p.btn_bg        = hex(0x1e293b);
    p.btn_hover     = hex(0x334155);
    p.btn_active    = hex(0x0f172a);
    p.border        = hex(0x1f2937);
    p.border_strong = hex(0x334155);
    p.text          = hex(0xe2e8f0);
    p.text_strong   = hex(0xf8fafc);
    p.muted         = hex(0x94a3b8);
    p.accent        = hex(0x38bdf8);
    p.accent_fill   = hex(0x0284c7);
    p.accent_hover  = hex(0x0369a1);
    p.warning       = hex(0xfbbf24);
    p.success       = hex(0x22c55e);
    p.danger        = hex(0xef4444);
    p.canvas_bg     = hex_u32(0x0b1120);
    p.grid_minor    = hex_u32(0x1e293b, 140);
    p.grid_major    = hex_u32(0x334155, 200);
    return p;
}

UIThemePalette make_light_palette() {
    UIThemePalette p;
    p.bg            = hex(0xf1f5f9);
    p.surface       = hex(0xffffff);
    p.surface_alt   = hex(0xf8fafc);
    p.input_bg      = hex(0xffffff);
    p.btn_bg        = hex(0xffffff);
    p.btn_hover     = hex(0xe2e8f0);
    p.btn_active    = hex(0xcbd5e1);
    p.border        = hex(0xcbd5e1);
    p.border_strong = hex(0x94a3b8);
    p.text          = hex(0x0f172a);
    p.text_strong   = hex(0x020617);
    p.muted         = hex(0x475569);
    p.accent        = hex(0x0369a1);
    p.accent_fill   = hex(0x0284c7);
    p.accent_hover  = hex(0x0369a1);
    p.warning       = hex(0xb45309);
    p.success       = hex(0x16a34a);
    p.danger        = hex(0xdc2626);
    p.canvas_bg     = hex_u32(0xf8fafc);
    p.grid_minor    = hex_u32(0xe2e8f0, 220);
    p.grid_major    = hex_u32(0xcbd5e1, 255);
    return p;
}

std::string find_first_font(const std::initializer_list<const char*>& candidates) {
    for (const char* path : candidates) {
        try {
            std::error_code ec;
            if (fs::exists(path, ec) && !ec) return path;
        } catch (...) {
        }
    }
    return {};
}

}  // namespace

void load_modern_fonts(ImGuiIO& io, float dpi_scale) {
    dpi_scale = std::clamp(dpi_scale, 1.0f, 2.0f);
    io.FontGlobalScale = 1.0f / dpi_scale;

#ifdef _WIN32
    // Windows: use ASCII-only paths (avoid UTF-8 Japanese literals in MSVC fs::path)
    std::string reg_path = find_first_font({
        "C:/Windows/Fonts/YuGothM.ttc",
        "C:/Windows/Fonts/meiryo.ttc",
        "C:/Windows/Fonts/msgothic.ttc",
        "C:/Windows/Fonts/BIZ-UDGothicR.ttc",
    });
    std::string bold_path = find_first_font({
        "C:/Windows/Fonts/YuGothB.ttc",
        "C:/Windows/Fonts/meiryob.ttc",
        "C:/Windows/Fonts/BIZ-UDGothicB.ttc",
    });
#elif defined(__APPLE__)
    std::string reg_path = find_first_font({
        "/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/Library/Fonts/Arial Unicode.ttf",
    });
    std::string bold_path = find_first_font({
        "/System/Library/Fonts/ヒラギノ角ゴシック W6.ttc",
        "/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
    });
#else
    std::string reg_path = find_first_font({
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc",
        "/usr/share/fonts/opentype/ipafont-gothic/ipagp.ttf",
        "/usr/share/fonts/opentype/ipafont-gothic/ipag.ttf",
    });
    std::string bold_path = find_first_font({
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc",
        "/usr/share/fonts/opentype/ipafont-gothic/ipagp.ttf",
    });
#endif
    if (bold_path.empty()) bold_path = reg_path;

    static ImVector<ImWchar> glyph_ranges;
    if (glyph_ranges.empty()) {
        ImFontGlyphRangesBuilder builder;
        builder.AddRanges(io.Fonts->GetGlyphRangesJapanese());
        static const ImWchar extra_ranges[] = {
            0x00B0, 0x00B3,  // ° ± ² ³
            0x2010, 0x205E,  // dashes, bullets, punctuation
            0x2190, 0x2195,  // arrows ← ↑ → ↓
            0x25A0, 0x25FF,  // geometric shapes
            0
        };
        builder.AddRanges(extra_ranges);
        builder.BuildRanges(&glyph_ranges);
    }

    auto make_cfg = []() {
        ImFontConfig cfg;
#ifdef IMGUI_ENABLE_FREETYPE
        cfg.OversampleH = 2;
        cfg.OversampleV = 2;
        cfg.FontBuilderFlags = ImGuiFreeTypeBuilderFlags_LightHinting;
#else
        // Without FreeType (Windows/macOS stb_truetype), 1x1 oversampling keeps
        // CJK Japanese font atlases compact even at 2x Retina raster size.
        cfg.OversampleH = 1;
        cfg.OversampleV = 1;
#endif
        cfg.PixelSnapH = true;
        return cfg;
    };

    const float px_size = std::round(15.5f * dpi_scale);
    if (!reg_path.empty()) {
        ImFontConfig c1 = make_cfg();
        g_fonts.regular = io.Fonts->AddFontFromFileTTF(reg_path.c_str(), px_size, &c1, glyph_ranges.Data);
        if (g_fonts.regular) io.FontDefault = g_fonts.regular;
    }
    if (!bold_path.empty() && bold_path != reg_path) {
        ImFontConfig c2 = make_cfg();
        g_fonts.bold = io.Fonts->AddFontFromFileTTF(bold_path.c_str(), px_size, &c2, glyph_ranges.Data);
    }

    // Build atlas now and verify; fall back cleanly to default ASCII font if any system font fails.
    if (!io.Fonts->Build()) {
        io.Fonts->Clear();
        io.FontGlobalScale = 1.0f;
        g_fonts.regular = io.Fonts->AddFontDefault();
        g_fonts.bold = g_fonts.regular;
        io.FontDefault = g_fonts.regular;
        io.Fonts->Build();
    }

    if (!g_fonts.bold) g_fonts.bold = g_fonts.regular;
    g_fonts.title = g_fonts.bold;
}

const UIFonts& get_ui_fonts() {
    return g_fonts;
}

void apply_ui_theme(ThemeMode mode) {
    g_mode = mode;
    g_pal = (mode == ThemeMode::Light) ? make_light_palette() : make_dark_palette();

    if (mode == ThemeMode::Light) ImGui::StyleColorsLight();
    else ImGui::StyleColorsDark();

    ImGuiStyle& st = ImGui::GetStyle();
    st.WindowRounding = 0.0f;
    st.ChildRounding = 8.0f;
    st.FrameRounding = 6.0f;
    st.PopupRounding = 8.0f;
    st.ScrollbarRounding = 6.0f;
    st.GrabRounding = 5.0f;
    st.TabRounding = 6.0f;

    st.WindowBorderSize = 0.0f;
    st.ChildBorderSize = 1.0f;
    st.PopupBorderSize = 1.0f;
    st.FrameBorderSize = 1.0f;
    st.TabBarBorderSize = 1.0f;

    st.WindowPadding = ImVec2(10.0f, 10.0f);
    st.FramePadding = ImVec2(8.0f, 5.0f);
    st.ItemSpacing = ImVec2(8.0f, 6.0f);
    st.ItemInnerSpacing = ImVec2(6.0f, 4.0f);
    st.CellPadding = ImVec2(6.0f, 4.0f);
    st.ScrollbarSize = 12.0f;
    st.GrabMinSize = 10.0f;

    ImVec4* c = st.Colors;
    c[ImGuiCol_Text]                 = g_pal.text;
    c[ImGuiCol_TextDisabled]         = g_pal.muted;
    c[ImGuiCol_WindowBg]             = g_pal.bg;
    c[ImGuiCol_ChildBg]              = g_pal.surface;
    c[ImGuiCol_PopupBg]              = g_pal.surface;
    c[ImGuiCol_Border]               = g_pal.border_strong;
    c[ImGuiCol_BorderShadow]         = ImVec4(0, 0, 0, 0);
    c[ImGuiCol_FrameBg]              = g_pal.input_bg;
    c[ImGuiCol_FrameBgHovered]       = g_pal.btn_hover;
    c[ImGuiCol_FrameBgActive]        = g_pal.btn_active;
    c[ImGuiCol_TitleBg]              = g_pal.surface;
    c[ImGuiCol_TitleBgActive]        = g_pal.surface;
    c[ImGuiCol_TitleBgCollapsed]     = g_pal.surface;
    c[ImGuiCol_MenuBarBg]            = g_pal.surface;
    c[ImGuiCol_ScrollbarBg]          = g_pal.surface_alt;
    c[ImGuiCol_ScrollbarGrab]        = g_pal.border_strong;
    c[ImGuiCol_ScrollbarGrabHovered] = g_pal.muted;
    c[ImGuiCol_ScrollbarGrabActive]  = g_pal.accent;
    c[ImGuiCol_CheckMark]            = g_pal.accent;
    c[ImGuiCol_SliderGrab]           = g_pal.accent_fill;
    c[ImGuiCol_SliderGrabActive]     = g_pal.accent;
    c[ImGuiCol_Button]               = g_pal.btn_bg;
    c[ImGuiCol_ButtonHovered]        = g_pal.btn_hover;
    c[ImGuiCol_ButtonActive]         = g_pal.btn_active;
    c[ImGuiCol_Header]               = g_pal.input_bg;
    c[ImGuiCol_HeaderHovered]        = g_pal.btn_hover;
    c[ImGuiCol_HeaderActive]         = g_pal.accent_fill;
    c[ImGuiCol_Separator]            = g_pal.border_strong;
    c[ImGuiCol_SeparatorHovered]     = g_pal.accent;
    c[ImGuiCol_SeparatorActive]      = g_pal.accent;
    c[ImGuiCol_Tab]                  = g_pal.surface_alt;
    c[ImGuiCol_TabHovered]           = g_pal.btn_hover;
    c[ImGuiCol_TabSelected]          = g_pal.accent_fill;
    c[ImGuiCol_TabSelectedOverline]  = g_pal.accent;
    c[ImGuiCol_TableHeaderBg]        = g_pal.input_bg;
    c[ImGuiCol_TableBorderStrong]    = g_pal.border_strong;
    c[ImGuiCol_TableBorderLight]     = g_pal.border;
    c[ImGuiCol_TableRowBg]           = g_pal.surface;
    c[ImGuiCol_TableRowBgAlt]        = g_pal.surface_alt;

    // Sync ImPlot style
    if (ImPlot::GetCurrentContext() != nullptr) {
        if (mode == ThemeMode::Light) ImPlot::StyleColorsLight();
        else ImPlot::StyleColorsDark();
        ImPlotStyle& ps = ImPlot::GetStyle();
        ps.PlotPadding = ImVec2(10, 10);
        ps.LabelPadding = ImVec2(6, 6);
        ps.Colors[ImPlotCol_FrameBg]  = g_pal.surface;
        ps.Colors[ImPlotCol_PlotBg]   = g_pal.surface_alt;
        ps.Colors[ImPlotCol_PlotBorder] = g_pal.border_strong;
        ps.Colors[ImPlotCol_InlayText]  = g_pal.text;
        ps.Colors[ImPlotCol_AxisText]   = g_pal.muted;
        ps.Colors[ImPlotCol_AxisGrid]   = ImVec4(g_pal.border_strong.x, g_pal.border_strong.y, g_pal.border_strong.z, 0.45f);
    }
}

ThemeMode current_theme_mode() {
    return g_mode;
}

const UIThemePalette& ui_palette() {
    return g_pal;
}

bool draw_accent_button(const char* label, const ImVec2& size) {
    ImGui::PushStyleColor(ImGuiCol_Button, g_pal.accent_fill);
    ImGui::PushStyleColor(ImGuiCol_ButtonHovered, g_pal.accent_hover);
    ImGui::PushStyleColor(ImGuiCol_ButtonActive, g_pal.accent);
    ImGui::PushStyleColor(ImGuiCol_Text, ImVec4(1.0f, 1.0f, 1.0f, 1.0f));
    ImGui::PushStyleColor(ImGuiCol_Border, g_pal.accent);
    bool clicked = ImGui::Button(label, size);
    ImGui::PopStyleColor(5);
    return clicked;
}

void draw_kpi_card(const char* title, const char* value, const char* subtitle,
                   const ImVec4& accent_col, float width) {
    ImGui::PushID(title);
    ImVec2 pos = ImGui::GetCursorScreenPos();
    float h = 68.0f;
    ImGui::BeginChild("##kpi", ImVec2(width, h), true, ImGuiWindowFlags_NoScrollbar);
    ImDrawList* dl = ImGui::GetWindowDrawList();
    dl->AddRectFilled(ImVec2(pos.x + 1.0f, pos.y + 1.0f),
                      ImVec2(pos.x + width - 1.0f, pos.y + 4.0f),
                      ImGui::ColorConvertFloat4ToU32(accent_col), 8.0f, ImDrawFlags_RoundCornersTop);
    ImGui::TextColored(g_pal.muted, "%s", title);
    if (g_fonts.bold) ImGui::PushFont(g_fonts.bold);
    ImGui::TextColored(accent_col, "%s", value);
    if (g_fonts.bold) ImGui::PopFont();
    if (subtitle && subtitle[0]) {
        ImGui::TextDisabled("%s", subtitle);
    }
    ImGui::EndChild();
    ImGui::PopID();
}

bool draw_vertical_splitter(const char* id, float& left_width, float min_w, float max_w, float height) {
    ImGui::PushStyleColor(ImGuiCol_Button, ImVec4(0, 0, 0, 0));
    ImGui::PushStyleColor(ImGuiCol_ButtonHovered, ImVec4(g_pal.accent.x, g_pal.accent.y, g_pal.accent.z, 0.35f));
    ImGui::PushStyleColor(ImGuiCol_ButtonActive, ImVec4(g_pal.accent.x, g_pal.accent.y, g_pal.accent.z, 0.65f));
    ImGui::PushStyleColor(ImGuiCol_Border, ImVec4(0, 0, 0, 0));
    ImGui::Button(id, ImVec2(6.0f, height));
    ImGui::PopStyleColor(4);

    if (ImGui::IsItemHovered() || ImGui::IsItemActive()) {
        ImGui::SetMouseCursor(ImGuiMouseCursor_ResizeEW);
    }
    if (ImGui::IsItemActive()) {
        left_width = std::clamp(left_width + ImGui::GetIO().MouseDelta.x, min_w, max_w);
        return true;
    }
    return false;
}

UiCard::UiCard(const char* title, const char* id_override) {
    const auto& pal = ui_palette();
    bool is_light = (current_theme_mode() == ThemeMode::Light);
    ImVec4 card_bg = is_light ? ImVec4(1.0f, 1.0f, 1.0f, 1.0f) : ImVec4(0.115f, 0.148f, 0.215f, 1.0f);
    ImVec4 card_bd = is_light ? ImVec4(0.76f, 0.82f, 0.89f, 1.0f) : ImVec4(0.24f, 0.31f, 0.42f, 1.0f);

    std::string cid = "##card_";
    cid += (id_override && id_override[0]) ? id_override : (title ? title : "blk");

    ImGui::PushStyleColor(ImGuiCol_ChildBg, card_bg);
    ImGui::PushStyleColor(ImGuiCol_Border, card_bd);
    ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(10.0f, 8.0f));
    ImGui::PushStyleVar(ImGuiStyleVar_ChildBorderSize, 1.2f);
    open = ImGui::BeginChild(cid.c_str(), ImVec2(0.0f, 0.0f),
                             ImGuiChildFlags_Borders | ImGuiChildFlags_AutoResizeY,
                             ImGuiWindowFlags_NoScrollbar | ImGuiWindowFlags_NoScrollWithMouse);
    if (open && title && title[0]) {
        ImDrawList* dl = ImGui::GetWindowDrawList();
        ImVec2 p = ImGui::GetCursorScreenPos();
        // Left accent pill bar (PySide6 QGroupBox accent cue)
        ImU32 acc_u32 = ImGui::ColorConvertFloat4ToU32(pal.accent);
        dl->AddRectFilled(ImVec2(p.x, p.y + 2.0f), ImVec2(p.x + 3.5f, p.y + 17.0f), acc_u32, 2.0f);
        ImGui::SetCursorScreenPos(ImVec2(p.x + 9.0f, p.y));
        ImFont* bf = get_ui_fonts().bold;
        if (bf) ImGui::PushFont(bf);
        ImGui::TextColored(pal.text_strong, "%s", title);
        if (bf) ImGui::PopFont();
        // Crisp divider line below title
        ImVec2 sep_p = ImGui::GetCursorScreenPos();
        float avail_w = ImGui::GetContentRegionAvail().x;
        ImU32 div_u32 = ImGui::ColorConvertFloat4ToU32(
            is_light ? ImVec4(0.86f, 0.90f, 0.94f, 1.0f) : ImVec4(0.21f, 0.27f, 0.37f, 1.0f));
        dl->AddLine(ImVec2(sep_p.x, sep_p.y), ImVec2(sep_p.x + avail_w, sep_p.y), div_u32, 1.0f);
        ImGui::Dummy(ImVec2(0.0f, 3.0f));
    }
}

UiCard::~UiCard() {
    ImGui::EndChild();
    ImGui::PopStyleVar(2);
    ImGui::PopStyleColor(2);
    ImGui::Dummy(ImVec2(0.0f, 4.0f));
}

}  // namespace winggen
