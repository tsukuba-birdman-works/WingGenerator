#include "winggen/export_dxf.h"
#include "winggen/stroke_font.h"

#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <sstream>

namespace fs = std::filesystem;

namespace winggen {

namespace {

struct DxfLayerDef {
    const char* name;
    int aci_color;
};

constexpr DxfLayerDef kLayers[] = {
    {"RIB_OUTLINE", 3},   // Green
    {"HOLES",       1},   // Red
    {"TRUSS",       30},  // Orange
    {"PLANK",       5},   // Blue
    {"TE_PART",     2},   // Yellow
    {"TE_BALSA",    42},  // Tan/Brown
    {"STRINGERS",   4},   // Cyan
    {"CAPS",        6},   // Magenta
    {"XBRACE",      2},   // Yellow
    {"CHORD_LINE",  8},   // Gray
    {"JIG_OUTLINE", 6},   // Magenta
    {"ENGRAVING",   7},   // White
};

Poly2D translate_poly(const Poly2D& poly, double dx, double dy) {
    Poly2D out;
    out.reserve(poly.size());
    for (const auto& pt : poly) out.push_back({pt.x + dx, pt.y + dy});
    return out;
}

void write_lwpolyline(std::ostream& os, const Poly2D& poly, const char* layer, int& handle, bool closed = true) {
    if (poly.size() < 2) return;
    size_t n = poly.size();
    if (closed && n >= 3 && dist(poly.front(), poly.back()) < 1e-7) {
        --n;
    }
    if (n < 2) return;

    os << "0\nLWPOLYLINE\n"
       << "5\n" << std::hex << handle++ << std::dec << "\n"
       << "100\nAcDbEntity\n"
       << "8\n" << layer << "\n"
       << "100\nAcDbPolyline\n"
       << "90\n" << n << "\n"
       << "70\n" << (closed ? 1 : 0) << "\n";
    for (size_t i = 0; i < n; ++i) {
        os << "10\n" << poly[i].x << "\n"
           << "20\n" << poly[i].y << "\n";
    }
}

void write_line(std::ostream& os, const Vec2& a, const Vec2& b, const char* layer, int& handle) {
    os << "0\nLINE\n"
       << "5\n" << std::hex << handle++ << std::dec << "\n"
       << "100\nAcDbEntity\n"
       << "8\n" << layer << "\n"
       << "100\nAcDbLine\n"
       << "10\n" << a.x << "\n20\n" << a.y << "\n30\n0.0\n"
       << "11\n" << b.x << "\n21\n" << b.y << "\n31\n0.0\n";
}

}  // namespace

bool export_rib_dxf(const std::string& filepath,
                    const RibResult& rib,
                    const DxfExportOptions& opts) {
    std::ofstream ofs(filepath);
    if (!ofs) return false;
    ofs << std::fixed << std::setprecision(6);

    // Minimal valid AC1015 (AutoCAD R2000) DXF with HEADER + TABLES (LAYERS) + ENTITIES
    ofs << "0\nSECTION\n2\nHEADER\n"
        << "9\n$ACADVER\n1\nAC1015\n"
        << "9\n$INSUNITS\n70\n4\n"  // 4 = Millimeters
        << "0\nENDSEC\n";

    int handle = 0x100;
    ofs << "0\nSECTION\n2\nTABLES\n"
        << "0\nTABLE\n2\nLAYER\n70\n" << (sizeof(kLayers) / sizeof(kLayers[0])) << "\n";
    for (const auto& ly : kLayers) {
        ofs << "0\nLAYER\n"
            << "5\n" << std::hex << handle++ << std::dec << "\n"
            << "100\nAcDbSymbolTableRecord\n"
            << "100\nAcDbLayerTableRecord\n"
            << "2\n" << ly.name << "\n"
            << "70\n0\n"
            << "62\n" << ly.aci_color << "\n"
            << "6\nCONTINUOUS\n";
    }
    ofs << "0\nENDTAB\n0\nENDSEC\n";

    ofs << "0\nSECTION\n2\nENTITIES\n";

    // Align origin to main spar center c_m = (0, 0), matching Python core/engine.py export_dxf
    const double ox = -rib.c_m.x;
    const double oy = -rib.c_m.y;
    auto emit_poly = [&](const Poly2D& poly, const char* layer, bool closed = true) {
        if (!poly.empty()) write_lwpolyline(ofs, translate_poly(poly, ox, oy), layer, handle, closed);
    };

    if (opts.layer_rib_outline && !rib.final_rib_mod.empty()) {
        emit_poly(rib.final_rib_mod, "RIB_OUTLINE", true);
    }
    if (opts.layer_plank && !rib.plank_poly_rot.empty()) {
        emit_poly(rib.plank_poly_rot, "PLANK", true);
    }
    if (opts.layer_te_part && !rib.te_part_coords.empty()) {
        emit_poly(rib.te_part_coords, "TE_PART", true);
    }
    if (opts.layer_te_balsa) {
        if (!rib.te_balsa_rootside_pts.empty() || !rib.te_balsa_tipside_pts.empty()) {
            if (!rib.te_balsa_rootside_pts.empty())
                emit_poly(rib.te_balsa_rootside_pts, "TE_BALSA_ROOTSIDE", true);
            if (!rib.te_balsa_tipside_pts.empty())
                emit_poly(rib.te_balsa_tipside_pts, "TE_BALSA_TIPSIDE", true);
        } else if (!rib.te_balsa_pts.empty()) {
            emit_poly(rib.te_balsa_pts, "TE_BALSA", true);
        }
    }
    if (opts.layer_truss) {
        for (const auto& th : rib.final_truss_holes) {
            emit_poly(th, "TRUSS", true);
        }
    }
    if (opts.layer_holes) {
        if (!rib.hole_m.empty())  emit_poly(rib.hole_m,  "HOLES", true);
        if (!rib.hole_r.empty())  emit_poly(rib.hole_r,  "HOLES", true);
        if (!rib.hole_f.empty())  emit_poly(rib.hole_f,  "HOLES", true);
        if (!rib.hole_f2.empty()) emit_poly(rib.hole_f2, "HOLES", true);
        if (!rib.hole_b1.empty()) emit_poly(rib.hole_b1, "HOLES", true);
        if (!rib.hole_b2.empty()) emit_poly(rib.hole_b2, "HOLES", true);
        for (const auto& dp : rib.diag_poly_pts_list) {
            emit_poly(dp, "HOLES", true);
        }
    }
    if (opts.layer_xbrace) {
        for (const auto& xb : rib.xb_r_active) {
            emit_poly(xb, "XBRACE", true);
        }
    }
    if (opts.layer_stringers) {
        for (const auto& sp : rib.stringer_polys) {
            emit_poly(sp, "STRINGERS", true);
        }
        for (const auto& cp : rib.stringer_cap_polys) {
            emit_poly(cp, "CAPS", true);
        }
    }
    if (opts.layer_caps) {
        for (const auto& cp : rib.rc1_cap_polys) emit_poly(cp, "CAPS", true);
        for (const auto& cp : rib.rc2_cap_polys) emit_poly(cp, "CAPS", true);
        for (const auto& cp : rib.te_cap_polys)  emit_poly(cp, "CAPS", true);
    }
    if (opts.layer_chord_line) {
        write_line(ofs, {rib.chord_le.x + ox, rib.chord_le.y + oy},
                   {rib.chord_te.x + ox, rib.chord_te.y + oy}, "CHORD_LINE", handle);
    }

    ofs << "0\nENDSEC\n0\nEOF\n";
    return ofs.good();
}

int export_wing_dxf_dir(const std::string& out_dir,
                        const ProjectConfig& cfg,
                        const std::vector<RibResult>& ribs,
                        const DxfExportOptions& opts) {
    fs::create_directories(out_dir);
    int written = 0;
    for (size_t i = 0; i < ribs.size(); ++i) {
        std::ostringstream oss;
        oss << (cfg.wing_name.empty() ? "wing" : cfg.wing_name)
            << "_rib_" << std::setw(2) << std::setfill('0') << i << ".dxf";
        fs::path fp = fs::path(out_dir) / oss.str();
        if (export_rib_dxf(fp.string(), ribs[i], opts)) ++written;
    }
    return written;
}

bool export_jig_dxf(const std::string& filepath, const JigResult& jig) {
    std::ofstream ofs(filepath);
    if (!ofs) return false;
    ofs << std::fixed << std::setprecision(6);

    int handle = 0x100;
    ofs << "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1015\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n";
    ofs << "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n70\n" << (sizeof(kLayers) / sizeof(kLayers[0])) << "\n";
    for (const auto& ly : kLayers) {
        ofs << "0\nLAYER\n5\n" << std::hex << handle++ << std::dec
            << "\n100\nAcDbSymbolTableRecord\n100\nAcDbLayerTableRecord\n2\n"
            << ly.name << "\n70\n0\n62\n" << ly.aci_color << "\n6\nCONTINUOUS\n";
    }
    ofs << "0\nENDTAB\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n";

    if (!jig.outline.empty()) {
        write_lwpolyline(ofs, jig.outline, "JIG_OUTLINE", handle, true);
    }
    for (const auto& st : jig.engravings) {
        write_lwpolyline(ofs, st, "ENGRAVING", handle, false);
    }

    ofs << "0\nENDSEC\n0\nEOF\n";
    return ofs.good();
}

bool export_all_in_one_dxf(const std::string& filepath,
                           const ProjectConfig& cfg,
                           const std::vector<RibResult>& ribs,
                           const std::vector<JigResult>& jigs,
                           const DxfExportOptions& opts) {
    std::ofstream ofs(filepath);
    if (!ofs) return false;
    ofs << std::fixed << std::setprecision(6);

    int handle = 0x100;
    ofs << "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1015\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n";
    ofs << "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n70\n" << (sizeof(kLayers) / sizeof(kLayers[0])) << "\n";
    for (const auto& ly : kLayers) {
        ofs << "0\nLAYER\n5\n" << std::hex << handle++ << std::dec
            << "\n100\nAcDbSymbolTableRecord\n100\nAcDbLayerTableRecord\n2\n"
            << ly.name << "\n70\n0\n62\n" << ly.aci_color << "\n6\nCONTINUOUS\n";
    }
    ofs << "0\nENDTAB\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n";

    double cur_y = 0.0;
    constexpr double kGapY = 30.0;

    // Stack all ribs vertically with clean spacing + stroke label
    for (size_t i = 0; i < ribs.size(); ++i) {
        const auto& r = ribs[i];
        if (r.final_rib_mod.empty()) continue;
        double x0, y0, x1, y1;
        poly_bounds(r.final_rib_mod, x0, y0, x1, y1);
        double dx = -x0;
        double dy = cur_y - y0;

        auto emit = [&](const Poly2D& poly, const char* layer, bool closed = true) {
            if (!poly.empty()) write_lwpolyline(ofs, translate_poly(poly, dx, dy), layer, handle, closed);
        };

        if (opts.layer_rib_outline) emit(r.final_rib_mod, "RIB_OUTLINE");
        if (opts.layer_te_part)     emit(r.te_part_coords, "TE_PART");
        if (opts.layer_te_balsa) {
            if (!r.te_balsa_rootside_pts.empty() || !r.te_balsa_tipside_pts.empty()) {
                emit(r.te_balsa_rootside_pts, "TE_BALSA_ROOTSIDE");
                emit(r.te_balsa_tipside_pts, "TE_BALSA_TIPSIDE");
            } else {
                emit(r.te_balsa_pts, "TE_BALSA");
            }
        }
        if (opts.layer_truss) {
            for (const auto& th : r.final_truss_holes) emit(th, "TRUSS");
        }
        if (opts.layer_holes) {
            emit(r.hole_m, "HOLES"); emit(r.hole_r, "HOLES");
            emit(r.hole_f, "HOLES"); emit(r.hole_f2, "HOLES");
            emit(r.hole_b1, "HOLES"); emit(r.hole_b2, "HOLES");
            for (const auto& dp : r.diag_poly_pts_list) emit(dp, "HOLES");
        }
        if (opts.layer_xbrace) {
            for (const auto& xb : r.xb_r_active) emit(xb, "XBRACE");
        }
        // Rib label on ENGRAVING layer
        std::string lbl = (cfg.wing_name.empty() ? "R" : (cfg.wing_name + "_R")) + std::to_string(i);
        for (const auto& st : generate_stroke_text(lbl, 15.0, cur_y + (y1 - y0) * 0.45, 8.0)) {
            write_lwpolyline(ofs, st, "ENGRAVING", handle, false);
        }

        cur_y += (y1 - y0) + kGapY;
    }

    // Place all jigs in a second column to the right
    double jig_col_x = 1300.0;
    double jig_y = 0.0;
    for (const auto& j : jigs) {
        if (j.is_split) {
            // Base plate + 42 holes
            double bx0, by0, bx1, by1;
            poly_bounds(j.split.base_plate, bx0, by0, bx1, by1);
            double dx = jig_col_x - bx0, dy = jig_y - by0;
            write_lwpolyline(ofs, translate_poly(j.split.base_plate, dx, dy), "JIG_OUTLINE", handle, true);
            for (const auto& bh : j.split.base_holes) {
                write_lwpolyline(ofs, make_circle({bh.x + dx, bh.y + dy}, bh.r, 20), "HOLES", handle, true);
            }
            jig_y += (by1 - by0) + kGapY;

            // Individual supports laid out horizontally on the next row
            double sup_x = jig_col_x;
            double max_sh = 0.0;
            for (const auto& sup : j.split.supports) {
                if (sup.outline.empty()) continue;
                double sx0, sy0, sx1, sy1;
                poly_bounds(sup.outline, sx0, sy0, sx1, sy1);
                double sdx = sup_x - sx0, sdy = jig_y - sy0;
                write_lwpolyline(ofs, translate_poly(sup.outline, sdx, sdy), "JIG_OUTLINE", handle, true);
                for (const auto& bh : sup.bolt_holes) {
                    write_lwpolyline(ofs, make_circle({bh.x + sdx, bh.y + sdy}, bh.r, 20), "HOLES", handle, true);
                }
                for (const auto& st : sup.engravings) {
                    write_lwpolyline(ofs, translate_poly(st, sdx, sdy), "ENGRAVING", handle, false);
                }
                sup_x += (sx1 - sx0) + 20.0;
                max_sh = std::max(max_sh, sy1 - sy0);
            }
            // Add 2 jig feet next to the supports
            for (int f = 0; f < 2; ++f) {
                double fx0, fy0, fx1, fy1;
                poly_bounds(j.split.foot_unit, fx0, fy0, fx1, fy1);
                write_lwpolyline(ofs, translate_poly(j.split.foot_unit, sup_x - fx0, jig_y - fy0), "JIG_OUTLINE", handle, true);
                sup_x += (fx1 - fx0) + 15.0;
                max_sh = std::max(max_sh, fy1 - fy0);
            }
            jig_y += max_sh + kGapY;
        } else {
            if (j.outline.empty()) continue;
            double x0, y0, x1, y1;
            poly_bounds(j.outline, x0, y0, x1, y1);
            double dx = jig_col_x - x0;
            double dy = jig_y - y0;
            write_lwpolyline(ofs, translate_poly(j.outline, dx, dy), "JIG_OUTLINE", handle, true);
            for (const auto& st : j.engravings) {
                write_lwpolyline(ofs, translate_poly(st, dx, dy), "ENGRAVING", handle, false);
            }
            jig_y += (y1 - y0) + kGapY;
        }
    }

    ofs << "0\nENDSEC\n0\nEOF\n";
    return ofs.good();
}

}  // namespace winggen
