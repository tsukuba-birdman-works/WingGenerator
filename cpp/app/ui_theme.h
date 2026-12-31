#pragma once

#include <imgui.h>
#include <string>

namespace winggen {

enum class ThemeMode {
    Dark = 0,
    Light = 1,
};

struct UIThemePalette {
    ImVec4 bg;
    ImVec4 surface;
    ImVec4 surface_alt;
    ImVec4 input_bg;
    ImVec4 btn_bg;
    ImVec4 btn_hover;
    ImVec4 btn_active;
    ImVec4 border;
    ImVec4 border_strong;
    ImVec4 text;
    ImVec4 text_strong;
    ImVec4 muted;
    ImVec4 accent;
    ImVec4 accent_fill;
    ImVec4 accent_hover;
    ImVec4 warning;
    ImVec4 success;
    ImVec4 danger;
    ImU32 canvas_bg;
    ImU32 grid_minor;
    ImU32 grid_major;
};

struct UIFonts {
    ImFont* regular = nullptr;
    ImFont* bold = nullptr;
    ImFont* title = nullptr;
};

// Load proportional Noto Sans CJK JP (Regular/Bold) with HiDPI scaling & arrows/symbols.
void load_modern_fonts(ImGuiIO& io, float dpi_scale = 1.0f);
const UIFonts& get_ui_fonts();

// Apply PySide6-matched Tailwind Slate Dark or Light theme to both ImGui & ImPlot.
void apply_ui_theme(ThemeMode mode);
ThemeMode current_theme_mode();
const UIThemePalette& ui_palette();

// Modern styled widgets matching PySide6 CAD UI.
bool draw_accent_button(const char* label, const ImVec2& size = ImVec2(0.0f, 0.0f));
void draw_kpi_card(const char* title, const char* value, const char* subtitle,
                   const ImVec4& accent_col, float width);
bool draw_vertical_splitter(const char* id, float& left_width, float min_w, float max_w, float height);

// PySide6 QGroupBox-style non-collapsing visual card block with rounded border & accent header.
// Usage: `if (UiCard _card("タイトル"); _card) { ... }` (EndChild is always invoked via RAII).
struct UiCard {
    bool open = false;
    explicit UiCard(const char* title, const char* id_override = nullptr);
    ~UiCard();
    UiCard(const UiCard&) = delete;
    UiCard& operator=(const UiCard&) = delete;
    explicit operator bool() const { return open; }
};

}  // namespace winggen
