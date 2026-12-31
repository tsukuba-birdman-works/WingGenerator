#include "winggen/aero_engine.h"
#include "winggen/project.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <numeric>
#include <sstream>

namespace winggen {

namespace {

constexpr double kPi = 3.14159265358979323846;

// Solve A * x = b using Gaussian elimination with partial pivoting.
bool solve_dense_linear(std::vector<double>& A, std::vector<double>& b, int n, std::vector<double>& x) {
    x.assign(static_cast<size_t>(n), 0.0);
    for (int col = 0; col < n; ++col) {
        int piv = col;
        double max_val = std::abs(A[static_cast<size_t>(col) * n + col]);
        for (int r = col + 1; r < n; ++r) {
            double v = std::abs(A[static_cast<size_t>(r) * n + col]);
            if (v > max_val) { max_val = v; piv = r; }
        }
        if (max_val < 1e-13) return false;
        if (piv != col) {
            for (int c = col; c < n; ++c) {
                std::swap(A[static_cast<size_t>(col) * n + c], A[static_cast<size_t>(piv) * n + c]);
            }
            std::swap(b[static_cast<size_t>(col)], b[static_cast<size_t>(piv)]);
        }
        double diag = A[static_cast<size_t>(col) * n + col];
        for (int r = col + 1; r < n; ++r) {
            double factor = A[static_cast<size_t>(r) * n + col] / diag;
            if (std::abs(factor) < 1e-15) continue;
            for (int c = col + 1; c < n; ++c) {
                A[static_cast<size_t>(r) * n + c] -= factor * A[static_cast<size_t>(col) * n + c];
            }
            b[static_cast<size_t>(r)] -= factor * b[static_cast<size_t>(col)];
        }
    }
    for (int r = n - 1; r >= 0; --r) {
        double sum = b[static_cast<size_t>(r)];
        for (int c = r + 1; c < n; ++c) {
            sum -= A[static_cast<size_t>(r) * n + c] * x[static_cast<size_t>(c)];
        }
        x[static_cast<size_t>(r)] = sum / A[static_cast<size_t>(r) * n + r];
    }
    return true;
}

}  // namespace

AeroCpResult solve_airfoil_panel_cp(const Poly2D& airfoil_pts, const AeroSettings& cfg) {
    AeroCpResult res;
    if (airfoil_pts.size() < 10) {
        res.note = "翼型点数が不足しています";
        return res;
    }

    // 1. Normalize airfoil to unit chord [0, 1] with LE at (0, 0) and TE at (1, 0)
    size_t i_le = 0, i_te = 0;
    for (size_t i = 1; i < airfoil_pts.size(); ++i) {
        if (airfoil_pts[i].x < airfoil_pts[i_le].x) i_le = i;
        if (airfoil_pts[i].x > airfoil_pts[i_te].x) i_te = i;
    }
    Vec2 le = airfoil_pts[i_le];
    Vec2 te = airfoil_pts[i_te];
    double chord = dist(le, te);
    if (chord < 1e-3) {
        res.note = "コード長が不正です";
        return res;
    }
    double ang = std::atan2(te.y - le.y, te.x - le.x);
    double ca = std::cos(-ang), sa = std::sin(-ang);

    Poly2D norm;
    norm.reserve(airfoil_pts.size());
    for (const auto& p : airfoil_pts) {
        double dx = (p.x - le.x) / chord;
        double dy = (p.y - le.y) / chord;
        norm.push_back({dx * ca - dy * sa, dx * sa + dy * ca});
    }

    // Ensure clockwise ordering starting from TE -> lower -> LE -> upper -> TE (standard Hess-Smith CCW/CW)
    // First remove duplicate closing point if present
    if (norm.size() > 3 && dist(norm.front(), norm.back()) < 1e-6) {
        norm.pop_back();
    }
    // Rotate so index 0 is TE (max x)
    size_t te_idx = 0;
    for (size_t i = 1; i < norm.size(); ++i) {
        if (norm[i].x > norm[te_idx].x) te_idx = i;
    }
    std::rotate(norm.begin(), norm.begin() + static_cast<ptrdiff_t>(te_idx), norm.end());
    // Ensure CCW (TE -> upper -> LE -> lower -> TE has signed area > 0)
    if (poly_signed_area(norm) < 0.0) {
        std::reverse(norm.begin() + 1, norm.end());
    }
    // Close loop and resample to n_panels + 1 points
    norm.push_back(norm.front());
    int N = std::clamp(cfg.n_panels, 40, 200);
    Poly2D pts = resample_curve(norm, N + 1);
    if (static_cast<int>(pts.size()) < N + 1) {
        res.note = "リサンプリング失敗";
        return res;
    }
    // Hess-Smith expects panels ordered CW (TE -> lower -> LE -> upper -> TE) so outward normal is (-sin, cos)
    std::reverse(pts.begin(), pts.end());

    // 2. Panel geometry
    std::vector<double> xm(N), ym(N), ds(N), st(N), ct(N), theta(N);
    for (int i = 0; i < N; ++i) {
        double dx = pts[i + 1].x - pts[i].x;
        double dy = pts[i + 1].y - pts[i].y;
        ds[i] = std::max(1e-9, std::hypot(dx, dy));
        xm[i] = 0.5 * (pts[i].x + pts[i + 1].x);
        ym[i] = 0.5 * (pts[i].y + pts[i + 1].y);
        theta[i] = std::atan2(dy, dx);
        st[i] = dy / ds[i];
        ct[i] = dx / ds[i];
    }

    // 3. Assemble (N+1) x (N+1) Hess-Smith system (q_0..q_{N-1}, gamma)
    int M = N + 1;
    std::vector<double> A(static_cast<size_t>(M) * M, 0.0);
    std::vector<double> b(static_cast<size_t>(M), 0.0);
    std::vector<double> Bt(static_cast<size_t>(N) * N, 0.0);  // tangential source influence
    std::vector<double> At_g(static_cast<size_t>(N), 0.0);    // tangential vortex influence

    double alpha = cfg.aoa_deg * kPi / 180.0;
    double ca_f = std::cos(alpha), sa_f = std::sin(alpha);

    for (int i = 0; i < N; ++i) {
        double sum_vn_g = 0.0;
        double sum_vt_g = 0.0;
        for (int j = 0; j < N; ++j) {
            double r_log = 0.0;
            double beta = kPi;
            if (i != j) {
                double dx1 = xm[i] - pts[j].x;
                double dy1 = ym[i] - pts[j].y;
                double dx2 = xm[i] - pts[j + 1].x;
                double dy2 = ym[i] - pts[j + 1].y;
                double r1 = std::max(1e-12, std::hypot(dx1, dy1));
                double r2 = std::max(1e-12, std::hypot(dx2, dy2));
                r_log = std::log(r2 / r1);
                // Local coordinates of (xm[i], ym[i]) in panel j frame
                double xl1 =  dx1 * ct[j] + dy1 * st[j];
                double yl1 = -dx1 * st[j] + dy1 * ct[j];
                double xl2 =  dx2 * ct[j] + dy2 * st[j];
                double yl2 = -dx2 * st[j] + dy2 * ct[j];
                // Angle subtended by panel j at control point i (positive in upper half-plane, pi on self)
                beta = std::atan2(yl2 * xl1 - xl2 * yl1, xl1 * xl2 + yl1 * yl2);
            }
            double s_ij = std::sin(theta[i] - theta[j]);
            double c_ij = std::cos(theta[i] - theta[j]);
            // Normal velocity from unit source j & unit vortex j
            double vn_q = (s_ij * r_log + c_ij * beta) / (2.0 * kPi);
            double vn_g = (c_ij * r_log - s_ij * beta) / (2.0 * kPi);
            // Tangential velocity from unit source j & unit vortex j
            double vt_q = (s_ij * beta - c_ij * r_log) / (2.0 * kPi);
            double vt_g = (s_ij * r_log + c_ij * beta) / (2.0 * kPi);

            A[static_cast<size_t>(i) * M + j] = vn_q;
            sum_vn_g += vn_g;
            Bt[static_cast<size_t>(i) * N + j] = vt_q;
            sum_vt_g += vt_g;
        }
        A[static_cast<size_t>(i) * M + N] = sum_vn_g;
        At_g[i] = sum_vt_g;
        // Normal tangency RHS: -(V_inf . n_i) = sin(theta_i - alpha)
        b[i] = std::sin(theta[i] - alpha);
    }

    // Kutta condition: V_t(0) + V_t(N-1) = 0
    for (int j = 0; j < N; ++j) {
        A[static_cast<size_t>(N) * M + j] = Bt[0 * N + j] + Bt[static_cast<size_t>(N - 1) * N + j];
    }
    A[static_cast<size_t>(N) * M + N] = At_g[0] + At_g[N - 1];
    b[N] = -(std::cos(theta[0] - alpha) + std::cos(theta[N - 1] - alpha));

    std::vector<double> sol;
    if (!solve_dense_linear(A, b, M, sol)) {
        res.note = "パネル法連立方程式の求解に失敗";
        return res;
    }

    double gamma = sol[N];
    double q_dyn = 0.5 * cfg.air_density * cfg.velocity_ms * cfg.velocity_ms * cfg.load_factor_g;
    res.q_dyn_pa = q_dyn;

    // 4. Compute Cp, Cl, Cm
    double cx_f = 0.0, cz_f = 0.0, cm_qc = 0.0;
    std::vector<std::pair<double, double>> upper_raw, lower_raw;
    for (int i = 0; i < N; ++i) {
        double vt = std::cos(theta[i] - alpha) + At_g[i] * gamma;
        for (int j = 0; j < N; ++j) {
            vt += Bt[static_cast<size_t>(i) * N + j] * sol[j];
        }
        double cp = std::clamp(1.0 - vt * vt, -8.0, 1.05);
        // Outward normal for CW panels: nx = -sin(theta), ny = cos(theta)
        double nx = -st[i], ny = ct[i];
        double dfx = -cp * ds[i] * nx;
        double dfz = -cp * ds[i] * ny;
        cx_f += dfx;
        cz_f += dfz;
        cm_qc += (xm[i] - 0.25) * (-dfz) + ym[i] * dfx;

        // First half (i < N/2) is lower surface (TE->LE), second half (i >= N/2) is upper surface (LE->TE)
        if (ny >= 0.0) {
            upper_raw.push_back({std::clamp(xm[i], 0.0, 1.0), cp});
        } else {
            lower_raw.push_back({std::clamp(xm[i], 0.0, 1.0), cp});
        }
    }

    res.cl = cz_f * ca_f - cx_f * sa_f;
    res.cm_qc = cm_qc;

    auto sort_fill = [&](std::vector<std::pair<double, double>>& raw,
                         std::vector<double>& x_out, std::vector<double>& cp_out, std::vector<double>& p_out) {
        std::sort(raw.begin(), raw.end(), [](const auto& a, const auto& b) { return a.first < b.first; });
        x_out.reserve(raw.size());
        cp_out.reserve(raw.size());
        p_out.reserve(raw.size());
        for (const auto& kv : raw) {
            x_out.push_back(kv.first);
            cp_out.push_back(kv.second);
            p_out.push_back(kv.second * q_dyn);
        }
    };
    sort_fill(upper_raw, res.xc_upper, res.cp_upper, res.p_upper_pa);
    sort_fill(lower_raw, res.xc_lower, res.cp_lower, res.p_lower_pa);

    res.ok = (!res.xc_upper.empty() && !res.xc_lower.empty());
    res.solver_name = "Panel (Hess-Smith)";
    res.note = "C++20 Hess-Smith 2D Vortex Panel Solver (" + std::to_string(N) + " panels)";
    // Populate unit-chord airfoil surface coordinates for Transition / Surface plot
    std::vector<std::pair<double, double>> fu, fl;
    for (int i = 0; i < N; ++i) {
        if (ct[i] >= 0.0) {
            fu.push_back({std::clamp(xm[i], 0.0, 1.0), ym[i]});
        } else {
            fl.push_back({std::clamp(xm[i], 0.0, 1.0), ym[i]});
        }
    }
    auto by_x_p = [](const auto& a, const auto& b) { return a.first < b.first; };
    std::sort(fu.begin(), fu.end(), by_x_p);
    std::sort(fl.begin(), fl.end(), by_x_p);
    for (const auto& kv : fu) { res.foil_xc_upper.push_back(kv.first); res.foil_yc_upper.push_back(kv.second); }
    for (const auto& kv : fl) { res.foil_xc_lower.push_back(kv.first); res.foil_yc_lower.push_back(kv.second); }
    return res;
}

AeroCpResult solve_airfoil_xfoil(const Poly2D& airfoil_pts, const AeroSettings& cfg) {
    AeroCpResult res;
    if (airfoil_pts.size() < 10) return solve_airfoil_panel_cp(airfoil_pts, cfg);

    // 1. Normalize airfoil to unit chord [0, 1] in Selig order (TE -> Upper -> LE -> Lower -> TE)
    size_t i_le = 0, i_te = 0;
    for (size_t i = 1; i < airfoil_pts.size(); ++i) {
        if (airfoil_pts[i].x < airfoil_pts[i_le].x) i_le = i;
        if (airfoil_pts[i].x > airfoil_pts[i_te].x) i_te = i;
    }
    Vec2 le = airfoil_pts[i_le];
    Vec2 te = airfoil_pts[i_te];
    double chord_mm = dist(le, te);
    if (chord_mm < 1e-3) return solve_airfoil_panel_cp(airfoil_pts, cfg);

    Vec2 u = (te - le) * (1.0 / chord_mm);
    Vec2 n{-u.y, u.x};

    // Walk the actual closed airfoil contour between TE and LE so cambered airfoils
    // (whose lower surface has yc > 0) never mix upper & lower points!
    std::vector<Vec2> norm_pts;
    norm_pts.reserve(airfoil_pts.size());
    for (const auto& pt : airfoil_pts) {
        Vec2 d = pt - le;
        double xc = (d.x * u.x + d.y * u.y) / chord_mm;
        double yc = (d.x * n.x + d.y * n.y) / chord_mm;
        norm_pts.push_back({xc, yc});
    }
    // Remove closing duplicate if last == first
    if (norm_pts.size() > 2 && std::hypot(norm_pts.front().x - norm_pts.back().x,
                                          norm_pts.front().y - norm_pts.back().y) < 1e-4) {
        norm_pts.pop_back();
    }
    const size_t M = norm_pts.size();
    i_le = 0; i_te = 0;
    for (size_t i = 1; i < M; ++i) {
        if (norm_pts[i].x < norm_pts[i_le].x) i_le = i;
        if (norm_pts[i].x > norm_pts[i_te].x) i_te = i;
    }

    // Two arcs from i_te -> i_le (forward wrap and backward wrap)
    std::vector<Vec2> arc_a, arc_b;
    for (size_t k = i_te;; k = (k + 1) % M) {
        arc_a.push_back(norm_pts[k]);
        if (k == i_le) break;
    }
    for (size_t k = i_te;; k = (k + M - 1) % M) {
        arc_b.push_back(norm_pts[k]);
        if (k == i_le) break;
    }
    auto mean_y = [](const std::vector<Vec2>& v) {
        double s = 0.0;
        for (const auto& p : v) s += p.y;
        return v.empty() ? 0.0 : s / static_cast<double>(v.size());
    };
    const auto& upper_arc = (mean_y(arc_a) >= mean_y(arc_b)) ? arc_a : arc_b; // TE -> LE
    const auto& lower_arc_rev = (mean_y(arc_a) >= mean_y(arc_b)) ? arc_b : arc_a; // TE -> LE

    // Build Selig order (TE -> Upper -> LE -> Lower -> TE), deduplicated & <= 200 pts
    std::vector<Vec2> selig;
    auto append_sub = [&](const std::vector<Vec2>& src, bool reverse_order, size_t max_n) {
        size_t sn = src.size();
        size_t stride = std::max<size_t>(1, sn / max_n);
        for (size_t idx = 0; idx < sn; ++idx) {
            if (idx != 0 && idx + 1 != sn && (idx % stride) != 0) continue;
            const Vec2& p = reverse_order ? src[sn - 1 - idx] : src[idx];
            if (selig.empty() || std::hypot(p.x - selig.back().x, p.y - selig.back().y) > 2e-4) {
                selig.push_back(p);
            }
        }
    };
    append_sub(upper_arc, false, 95);
    append_sub(lower_arc_rev, true, 95);
    if (selig.size() < 20) return solve_airfoil_panel_cp(airfoil_pts, cfg);

    // Store normalized unit-chord upper/lower airfoil curves (x ascending 0 -> 1)
    for (auto it = upper_arc.rbegin(); it != upper_arc.rend(); ++it) {
        res.foil_xc_upper.push_back(std::clamp(it->x, 0.0, 1.0));
        res.foil_yc_upper.push_back(it->y);
    }
    for (auto it = lower_arc_rev.rbegin(); it != lower_arc_rev.rend(); ++it) {
        res.foil_xc_lower.push_back(std::clamp(it->x, 0.0, 1.0));
        res.foil_yc_lower.push_back(it->y);
    }

    // 2. Prepare temp working directory
    namespace fs = std::filesystem;
    auto now_ns = std::chrono::steady_clock::now().time_since_epoch().count();
    fs::path tmp_dir = fs::temp_directory_path() / ("wg_xfoil_" + std::to_string(now_ns));
    std::error_code ec;
    fs::create_directories(tmp_dir, ec);
    if (ec) return solve_airfoil_panel_cp(airfoil_pts, cfg);

    struct CleanupGuard {
        fs::path dir;
        ~CleanupGuard() {
            std::error_code e;
            fs::remove_all(dir, e);
        }
    } guard{tmp_dir};

    double chord_m = chord_mm * 1e-3;
    double nu = std::max(cfg.viscosity, 1e-7);
    double re = std::max(1e4, cfg.velocity_ms * chord_m / nu);
    double q_dyn = 0.5 * cfg.air_density * cfg.velocity_ms * cfg.velocity_ms * cfg.load_factor_g;

    {
        std::ofstream fdat(tmp_dir / "foil.dat");
        fdat << "WingGenAirfoil\n" << std::fixed << std::setprecision(6);
        for (const auto& p : selig) {
            fdat << "  " << p.x << "  " << p.y << "\n";
        }
    }
    {
        std::ofstream fcmd(tmp_dir / "cmd.in");
        fcmd << "LOAD foil.dat\n"
             << "PANE\n"
             << "OPER\n"
             << "VISC " << std::fixed << std::setprecision(1) << re << "\n"
             << "VPAR\nN " << std::setprecision(2) << cfg.ncrit << "\n\n"
             << "ITER 150\n"
             << "PACC\npolar.dat\n\n";
        if (std::abs(cfg.aoa_deg) > 6.0) {
            fcmd << "ALFA " << std::setprecision(3) << (0.5 * cfg.aoa_deg) << "\n";
        }
        fcmd << "ALFA " << std::setprecision(3) << cfg.aoa_deg << "\n"
             << "CPWR cp.dat\n"
             << "DUMP bl.dat\n"
             << "PACC\n\n"
             << "QUIT\n";
    }

    std::string xfoil_exe = resolve_xfoil_executable();
    if (xfoil_exe.empty()) {
        auto fb = solve_airfoil_panel_cp(airfoil_pts, cfg);
        fb.note = "XFOIL 未検出 → Panel法へフォールバック (起動画面でパス手動設定可)";
        return fb;
    }

#ifdef _WIN32
    std::string cmd = "cd /d \"" + tmp_dir.string() + "\" && \"" + xfoil_exe + "\" < cmd.in > out.txt 2>&1";
#elif defined(__APPLE__)
    std::string cmd = "cd \"" + tmp_dir.string() + "\" && \"" + xfoil_exe + "\" < cmd.in > out.txt 2>&1";
#else
    std::string cmd = "cd \"" + tmp_dir.string() + "\" && timeout 8 \"" + xfoil_exe + "\" < cmd.in > out.txt 2>&1";
#endif
    int rc = std::system(cmd.c_str());
    (void)rc;

    // 3. Parse cp.dat
    fs::path cp_path = tmp_dir / "cp.dat";
    if (!fs::exists(cp_path) || fs::file_size(cp_path, ec) < 50) {
        auto fb = solve_airfoil_panel_cp(airfoil_pts, cfg);
        fb.note = "XFOIL 未収束/未検出 → Panel法へフォールバック";
        return fb;
    }

    std::vector<std::array<double, 2>> cp_rows; // {x, cp}
    {
        std::ifstream fcp(cp_path);
        std::string line;
        while (std::getline(fcp, line)) {
            if (line.empty()) continue;
            size_t first_ns = line.find_first_not_of(" \t");
            if (first_ns == std::string::npos || line[first_ns] == '#') continue;
            std::istringstream iss(line);
            double a = 0.0, b = 0.0, c = 0.0;
            if (iss >> a >> b) {
                if (iss >> c) cp_rows.push_back({a, c});      // 3-col: x y cp
                else cp_rows.push_back({a, b});               // 2-col: x cp (standard XFOIL 6.99)
            }
        }
    }
    if (cp_rows.size() < 16) {
        auto fb = solve_airfoil_panel_cp(airfoil_pts, cfg);
        fb.note = "XFOIL Cp データ不足 → Panel法へフォールバック";
        return fb;
    }

    // Split cp_rows at minimum x (LE): [0..le_idx] is upper (TE->LE), [le_idx..end] is lower (LE->TE)
    size_t le_idx = 0;
    for (size_t i = 1; i < cp_rows.size(); ++i) {
        if (cp_rows[i][0] < cp_rows[le_idx][0]) le_idx = i;
    }
    std::vector<std::pair<double, double>> up_raw, lo_raw;
    for (size_t i = 0; i <= le_idx; ++i) up_raw.push_back({std::clamp(cp_rows[i][0], 0.0, 1.0), cp_rows[i][1]});
    for (size_t i = le_idx; i < cp_rows.size(); ++i) lo_raw.push_back({std::clamp(cp_rows[i][0], 0.0, 1.0), cp_rows[i][1]});

    auto sort_fill = [&](std::vector<std::pair<double, double>>& raw,
                         std::vector<double>& x_out, std::vector<double>& cp_out, std::vector<double>& p_out) {
        std::sort(raw.begin(), raw.end(), [](const auto& a, const auto& b) { return a.first < b.first; });
        x_out.reserve(raw.size()); cp_out.reserve(raw.size()); p_out.reserve(raw.size());
        for (const auto& kv : raw) {
            x_out.push_back(kv.first);
            cp_out.push_back(kv.second);
            p_out.push_back(kv.second * q_dyn);
        }
    };
    sort_fill(up_raw, res.xc_upper, res.cp_upper, res.p_upper_pa);
    sort_fill(lo_raw, res.xc_lower, res.cp_lower, res.p_lower_pa);

    // 4. Parse polar.dat (alpha  CL  CD  CDp  CM  Top_Xtr  Bot_Xtr) with fallback to out.txt
    bool parsed_polar = false;
    fs::path polar_path = tmp_dir / "polar.dat";
    if (fs::exists(polar_path)) {
        std::ifstream fpol(polar_path);
        std::string line;
        while (std::getline(fpol, line)) {
            std::istringstream iss(line);
            double al = 0, cl = 0, cd = 0, cdp = 0, cm = 0, xtr_t = -1, xtr_b = -1;
            if (iss >> al >> cl >> cd >> cdp >> cm >> xtr_t >> xtr_b) {
                res.cl = cl;
                res.cd = cd;
                res.cdp = cdp;
                res.cm_qc = cm;
                res.xtr_top = xtr_t;
                res.xtr_bot = xtr_b;
                parsed_polar = true;
            }
        }
    }
    if (!parsed_polar) {
        std::ifstream fout(tmp_dir / "out.txt");
        std::string line;
        auto extract_after = [](const std::string& s, const std::string& key, double& val) {
            size_t p = s.find(key);
            if (p == std::string::npos) return false;
            p += key.size();
            char* ep = nullptr;
            double v = std::strtod(s.c_str() + p, &ep);
            if (ep == s.c_str() + p) return false;
            val = v;
            return true;
        };
        while (std::getline(fout, line)) {
            extract_after(line, "CL =", res.cl);
            extract_after(line, "CD =", res.cd);
            if (!extract_after(line, "Cm =", res.cm_qc)) extract_after(line, "CM =", res.cm_qc);
            if (line.find("Side 1") != std::string::npos) extract_after(line, "x/c =", res.xtr_top);
            if (line.find("Side 2") != std::string::npos) extract_after(line, "x/c =", res.xtr_bot);
        }
    }

    // 5. Parse bl.dat (s  x  y  Ue/Vinf  Dstar  Theta  Cf  H ...)
    fs::path bl_path = tmp_dir / "bl.dat";
    if (fs::exists(bl_path)) {
        std::ifstream fbl(bl_path);
        std::string line;
        std::vector<std::array<double, 7>> bl_rows; // x, y, ue, dstar, theta, cf, H
        while (std::getline(fbl, line)) {
            if (line.empty()) continue;
            size_t fns = line.find_first_not_of(" \t");
            if (fns == std::string::npos || line[fns] == '#') continue;
            std::istringstream iss(line);
            double s = 0, x = 0, y = 0, ue = 0, dstar = 0, theta = 0, cf = 0, h = 0;
            if (iss >> s >> x >> y >> ue >> dstar >> theta >> cf >> h) {
                if (x >= -0.01 && x <= 1.005) {
                    bl_rows.push_back({std::clamp(x, 0.0, 1.0), y, ue, dstar, theta, cf, h});
                }
            }
        }
        if (bl_rows.size() > 10) {
            size_t bl_le = 0;
            for (size_t i = 1; i < bl_rows.size(); ++i) {
                if (bl_rows[i][0] < bl_rows[bl_le][0]) bl_le = i;
            }
            std::vector<std::array<double, 7>> bl_up(bl_rows.begin(), bl_rows.begin() + static_cast<ptrdiff_t>(bl_le + 1));
            std::vector<std::array<double, 7>> bl_lo(bl_rows.begin() + static_cast<ptrdiff_t>(bl_le), bl_rows.end());
            auto by_x = [](const auto& a, const auto& b) { return a[0] < b[0]; };
            std::sort(bl_up.begin(), bl_up.end(), by_x);
            std::sort(bl_lo.begin(), bl_lo.end(), by_x);
            for (const auto& r : bl_up) {
                res.bl_xc_upper.push_back(r[0]); res.bl_ue_upper.push_back(r[2]);
                res.bl_dstar_upper.push_back(r[3]); res.bl_theta_upper.push_back(r[4]);
                res.bl_cf_upper.push_back(r[5]); res.bl_h_upper.push_back(r[6]);
            }
            for (const auto& r : bl_lo) {
                res.bl_xc_lower.push_back(r[0]); res.bl_ue_lower.push_back(r[2]);
                res.bl_dstar_lower.push_back(r[3]); res.bl_theta_lower.push_back(r[4]);
                res.bl_cf_lower.push_back(r[5]); res.bl_h_lower.push_back(r[6]);
            }
        }
    }

    res.reynolds = re;
    res.q_dyn_pa = q_dyn;
    res.solver_name = "XFOIL (Viscous)";
    res.ok = (!res.xc_upper.empty() && !res.xc_lower.empty());
    res.note = "XFOIL 粘性解析 (Re=" + std::to_string(static_cast<int>(std::llround(re))) + ")";
    return res;
}

AeroCpResult solve_airfoil_aero(const Poly2D& airfoil_pts, const AeroSettings& cfg) {
    if (cfg.use_xfoil) {
        return solve_airfoil_xfoil(airfoil_pts, cfg);
    }
    return solve_airfoil_panel_cp(airfoil_pts, cfg);
}

double interpolate_aero_pressure_pa(const AeroCpResult& res, double x_c, bool is_upper) {
    const auto& xs = is_upper ? res.xc_upper : res.xc_lower;
    const auto& ps = is_upper ? res.p_upper_pa : res.p_lower_pa;
    if (xs.empty()) return 0.0;
    x_c = std::clamp(x_c, xs.front(), xs.back());
    auto it = std::lower_bound(xs.begin(), xs.end(), x_c);
    if (it == xs.begin()) return ps.front();
    if (it == xs.end()) return ps.back();
    size_t i1 = static_cast<size_t>(it - xs.begin());
    size_t i0 = i1 - 1;
    double dx = xs[i1] - xs[i0];
    double t = (dx > 1e-12) ? (x_c - xs[i0]) / dx : 0.0;
    return ps[i0] * (1.0 - t) + ps[i1] * t;
}

}  // namespace winggen
