#pragma once

#include "winggen/geom2d.h"

#include <string>
#include <vector>

namespace winggen {

// Generates single-line CNC engraving polylines for ASCII text (A-Z, 0-9, -, ., _, =, /, space)
// anchored at bottom-left (x, y) with given character height (mm).
std::vector<Poly2D> generate_stroke_text(const std::string& text,
                                         double x, double y,
                                         double height = 10.0);

}  // namespace winggen
