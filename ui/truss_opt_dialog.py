"""
PySide6 Dialog for ML (Constrained GP-BO) Rib Truss Optimization,
launched directly from PySideFEAWindow using its current FEA/Aero parameters
and exporting the optimized project JSON file.
"""

from __future__ import annotations

import os
import threading
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from core.truss_ml_optimizer import (
    CalculixRibFEAEvaluator,
    ConstrainedBayesianTrussOptimizer,
    FastRibFEAEvaluator,
    RibEvalResult,
    TrussOptConfig,
    save_optimized_project_json,
)
from ui.theme import set_button_cta, set_widget_role


class _TrussOptWorker(QObject):
    log_msg = Signal(str)
    progress = Signal(int, int)
    finished = Signal(object, object, list, str, str)
    error = Signal(str)

    def __init__(
        self,
        src_json: str,
        dst_json: str,
        plot_png: str,
        stations: List[int],
        cfg: TrussOptConfig,
    ):
        super().__init__()
        self.src_json = src_json
        self.dst_json = dst_json
        self.plot_png = plot_png
        self.stations = stations
        self.cfg = cfg

    def run(self):
        try:
            self.log_msg.emit(
                f"=== ML トラス最適化開始 (Solver={self.cfg.solver}, Load={self.cfg.load_factor_g:g}G, "
                f"限界応力={self.cfg.allow_stress_mpa:.3f} MPa, Stations={self.stations}) ==="
            )
            if self.cfg.solver == "ccx":
                evaluator = CalculixRibFEAEvaluator(self.src_json, self.cfg, station_indices=self.stations)
            else:
                evaluator = FastRibFEAEvaluator(self.src_json, self.cfg, station_indices=self.stations)

            opt = ConstrainedBayesianTrussOptimizer(evaluator, self.cfg)
            total_steps = self.cfg.n_trials + (self.cfg.verify_top_k + 1 if self.cfg.solver == "hybrid" else 0)

            def _cb(idx: int, total: int, r: RibEvalResult, best: Optional[RibEvalResult]):
                phase = "BASE" if idx == 0 else ("LHS " if idx <= self.cfg.n_init else "GPBO")
                tag = "OK" if r.feasible else "NG"
                ratio = (r.max_vm_mpa / self.cfg.allow_stress_mpa * 100.0) if self.cfg.allow_stress_mpa > 1e-9 else 0.0
                best_s = f"{best.weight_g:.2f}g" if best is not None else "---"
                p = r.params
                self.log_msg.emit(
                    f"[{idx:02d}/{total-1:02d} {phase}] {tag:2s} | "
                    f"W={r.weight_g:6.2f}g (Cut={r.cutout_pct:4.1f}%) | "
                    f"VM={r.max_vm_mpa:.4f}MPa ({ratio:5.1f}%) | "
                    f"ang={p['base_truss_angle']:.1f} bw={p['beam_width']:.1f} "
                    f"mo={p['margin_outer']:.1f} ms={p['margin_spar']:.1f} "
                    f"n=({p['truss_front_n']},{p['truss_rear_n']}) | Best={best_s} ({r.eval_ms:.0f}ms)"
                )
                self.progress.emit(idx + 1, total_steps)

            base, best, history = opt.run(callback=_cb)

            if self.cfg.solver == "hybrid":
                self.log_msg.emit(
                    f"\n--- CalculiX ({self.cfg.ccx_mesh_size_mm:g}mm) で Baseline + 上位 {self.cfg.verify_top_k} 案を精密検証 ---"
                )
                ccx_eval = CalculixRibFEAEvaluator(self.src_json, self.cfg, station_indices=self.stations)
                base_ccx = ccx_eval.evaluate(base.params, keep_mesh=True)
                self.log_msg.emit(
                    f"[CCX BASE] {'OK' if base_ccx.feasible else 'NG'} | "
                    f"W={base_ccx.weight_g:.2f}g | VM={base_ccx.max_vm_mpa:.4f}MPa "
                    f"({base_ccx.max_vm_mpa/self.cfg.allow_stress_mpa*100:.1f}%) Disp={base_ccx.max_disp_mm:.2f}mm ({base_ccx.eval_ms:.0f}ms)"
                )
                self.progress.emit(self.cfg.n_trials + 1, total_steps)

                feas_cands = sorted([r for r in history if r.feasible], key=lambda r: r.weight_g)
                other_cands = sorted([r for r in history if r.ok and not r.feasible], key=lambda r: r.weight_g)
                ranked_cands = feas_cands + other_cands

                verified_best: Optional[RibEvalResult] = base_ccx if base_ccx.feasible else None
                found_improved_ok = False
                seen = {tuple(sorted(base.params.items()))}
                k_done = 0
                max_ccx_checks = max(self.cfg.verify_top_k, 20)
                for cand in ranked_cands:
                    if base_ccx.feasible and cand.weight_g >= base_ccx.weight_g - 1e-4:
                        continue
                    key = tuple(sorted(cand.params.items()))
                    if key in seen:
                        continue
                    seen.add(key)
                    k_done += 1
                    ccx_r = ccx_eval.evaluate(cand.params, keep_mesh=True)
                    self.log_msg.emit(
                        f"[CCX #{k_done:02d}] {'OK' if ccx_r.feasible else 'NG'} | "
                        f"W={ccx_r.weight_g:.2f}g | VM={ccx_r.max_vm_mpa:.4f}MPa "
                        f"({ccx_r.max_vm_mpa/self.cfg.allow_stress_mpa*100:.1f}%) Disp={ccx_r.max_disp_mm:.2f}mm ({ccx_r.eval_ms:.0f}ms)"
                    )
                    self.progress.emit(min(self.cfg.n_trials + 1 + k_done, total_steps), total_steps)
                    if ccx_r.feasible:
                        if verified_best is None or ccx_r.weight_g < verified_best.weight_g:
                            verified_best = ccx_r
                        if (not base_ccx.feasible) or (ccx_r.weight_g < base_ccx.weight_g - 1e-4):
                            found_improved_ok = True
                    # 最低 verify_top_k 件は検証し、NG続きなら軽量上位順に OK が出るまで継続する
                    if found_improved_ok and k_done >= max(1, self.cfg.verify_top_k):
                        break
                    if k_done >= max_ccx_checks:
                        self.log_msg.emit(f"  ※ 上限 {max_ccx_checks} 件まで CCX 検証を実行しました。")
                        break
                base = base_ccx
                if verified_best is not None:
                    best = verified_best

            # Export optimized project JSON
            save_optimized_project_json(self.src_json, self.dst_json, best.params)
            self.log_msg.emit(f"\n✓ 最適化済み設定ファイルを保存しました: {self.dst_json}")

            saved_plot = ""
            if self.plot_png:
                try:
                    from tools.optimize_truss_ml import save_report_plot
                    save_report_plot(self.plot_png, base, best, history, self.cfg)
                    saved_plot = self.plot_png
                    self.log_msg.emit(f"✓ 4面比較レポート画像を保存しました: {self.plot_png}")
                except Exception as pe:
                    self.log_msg.emit(f"⚠ レポート画像保存スキップ: {pe}")

            self.progress.emit(total_steps, total_steps)
            self.finished.emit(base, best, history, self.dst_json, saved_plot)
        except Exception as exc:
            self.error.emit(str(exc))


class TrussOptimizeDialog(QDialog):
    """GUI dialog launched from PySideFEAWindow to optimize rib truss & export JSON."""

    def __init__(self, fea_window, parent=None):
        super().__init__(parent or fea_window)
        self.fea_win = fea_window
        self.setWindowTitle("ML トラス開け最適化 (GP-BO + FEA)")
        self.resize(760, 620)
        self._worker: Optional[_TrussOptWorker] = None
        self._thread: Optional[threading.Thread] = None

        self._build_ui()

    def _get_fea_snapshot(self) -> Dict[str, Any]:
        w = self.fea_win
        ctx = getattr(w, "rib_context", {}) or {}
        return {
            "config_path": str(ctx.get("config_path") or ""),
            "rib_idx": int(ctx.get("idx", 1)),
            "E": w._safe_float(w.txt_e, 15.0),
            "nu": w._safe_float(w.txt_nu, 0.30),
            "allow_stress": w._safe_float(w.txt_allow_stress, 0.30),
            "velocity": w._safe_float(w.txt_aero_v, 7.7),
            "aoa": w._safe_float(w.txt_aero_aoa, 3.4),
            "load_g": w._safe_float(w.txt_aero_nz, 2.0),
            "rho": w._safe_float(w.txt_aero_rho, 1.225),
            "plank_enabled": w.chk_plank.isChecked(),
            "plank_E": w._safe_float(w.txt_plank_E, 15.0),
            "str_enabled": w.chk_str.isChecked(),
            "str_E": w._safe_float(w.txt_str_E, 10000.0),
            "rc_enabled": w.chk_rc.isChecked(),
            "rc_E": w._safe_float(w.txt_rc_E, 100000.0),
            "adh_enabled": w.chk_adh.isChecked(),
            "adh_E": w._safe_float(w.txt_adh_E, 5.0),
            "adh_thick": w._safe_float(w.txt_adh_thick, 1.0),
        }

    def _build_ui(self):
        snap = self._get_fea_snapshot()
        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        # 1. Inherited FEA Conditions Banner
        grp_fea = QGroupBox("FEA ウインドウから引き継ぐ解析条件（変更は FEA ウインドウ側で行ってください）")
        lay_fea = QVBoxLayout(grp_fea)
        lbl_cond = QLabel(
            f"Load Factor = {snap['load_g']:g} G  |  限界応力 = {snap['allow_stress']:.3f} MPa  |  "
            f"V = {snap['velocity']:g} m/s, AoA = {snap['aoa']:g} deg  |  E = {snap['E']:g} MPa, nu = {snap['nu']:g}\n"
            f"CalculiX 構成要素: Plank={'ON' if snap['plank_enabled'] else 'OFF'}, "
            f"Stringer={'ON' if snap['str_enabled'] else 'OFF'}, "
            f"RibCap={'ON' if snap['rc_enabled'] else 'OFF'}, "
            f"Adhesive={'ON' if snap['adh_enabled'] else 'OFF'}"
        )
        set_widget_role(lbl_cond, "accent")
        lay_fea.addWidget(lbl_cond)
        lay.addWidget(grp_fea)

        # 2. Optimization Settings
        grp_opt = QGroupBox("最適化設定 & 入出力ファイル")
        form = QFormLayout(grp_opt)
        form.setSpacing(8)

        # Source & Destination JSON
        src_path = snap["config_path"]
        if src_path and os.path.exists(src_path):
            root_no_ext, _ = os.path.splitext(src_path)
            default_dst = f"{root_no_ext}_truss_opt.json"
        else:
            default_dst = os.path.abspath("truss_optimized.json")

        h_src = QHBoxLayout()
        self.txt_src = QLineEdit(src_path)
        self.txt_src.setPlaceholderText("元となる翼プロジェクト設定ファイル (.json) を選択")
        btn_src = QPushButton("参照...")
        btn_src.clicked.connect(self._browse_src)
        h_src.addWidget(self.txt_src, 1)
        h_src.addWidget(btn_src)
        form.addRow("元設定 JSON:", h_src)

        h_dst = QHBoxLayout()
        self.txt_dst = QLineEdit(default_dst)
        btn_dst = QPushButton("保存先...")
        btn_dst.clicked.connect(self._browse_dst)
        h_dst.addWidget(self.txt_dst, 1)
        h_dst.addWidget(btn_dst)
        form.addRow("書き出し先 JSON:", h_dst)

        self.combo_solver = QComboBox()
        self.combo_solver.addItem("Hybrid (高速 GP-BO → CalculiX 精密検証・推奨)", "hybrid")
        self.combo_solver.addItem("CalculiX (全試行 ccx + Gmsh 高精度)", "ccx")
        self.combo_solver.addItem("Fast (高速 SciPy 2D CST のみ)", "fast")
        form.addRow("解析ソルバー:", self.combo_solver)

        h_trials = QHBoxLayout()
        self.spin_trials = QSpinBox()
        self.spin_trials.setRange(6, 200)
        self.spin_trials.setValue(25)
        self.spin_init = QSpinBox()
        self.spin_init.setRange(3, 50)
        self.spin_init.setValue(8)
        self.spin_ccx_mesh = QDoubleSpinBox()
        self.spin_ccx_mesh.setRange(2.0, 15.0)
        self.spin_ccx_mesh.setSingleStep(0.5)
        self.spin_ccx_mesh.setValue(6.0)
        self.spin_ccx_mesh.setSuffix(" mm")
        self.spin_verify = QSpinBox()
        self.spin_verify.setRange(1, 10)
        self.spin_verify.setValue(3)
        h_trials.addWidget(QLabel("総試行数:"))
        h_trials.addWidget(self.spin_trials)
        h_trials.addWidget(QLabel("初期探索:"))
        h_trials.addWidget(self.spin_init)
        h_trials.addWidget(QLabel("CCXメッシュ:"))
        h_trials.addWidget(self.spin_ccx_mesh)
        h_trials.addWidget(QLabel("CCX検証数:"))
        h_trials.addWidget(self.spin_verify)
        form.addRow("探索・精度:", h_trials)

        h_geom = QHBoxLayout()
        self.txt_stations = QLineEdit(str(max(1, snap["rib_idx"])))
        self.txt_stations.setFixedWidth(90)
        self.txt_stations.setToolTip("評価するリブ番号 (カンマ区切りで複数指定可 例: 1,8,15)")
        self.spin_min_beam = QDoubleSpinBox()
        self.spin_min_beam.setRange(4.0, 20.0)
        self.spin_min_beam.setValue(9.0)
        self.spin_min_beam.setSuffix(" mm")
        self.spin_min_margin = QDoubleSpinBox()
        self.spin_min_margin.setRange(4.0, 20.0)
        self.spin_min_margin.setValue(9.0)
        self.spin_min_margin.setSuffix(" mm")
        h_geom.addWidget(QLabel("対象リブ#:"))
        h_geom.addWidget(self.txt_stations)
        h_geom.addWidget(QLabel("最小柱幅:"))
        h_geom.addWidget(self.spin_min_beam)
        h_geom.addWidget(QLabel("最小マージン:"))
        h_geom.addWidget(self.spin_min_margin)
        form.addRow("対象・製造制約:", h_geom)

        h_chk = QHBoxLayout()
        self.chk_opt_n = QCheckBox("トラス数 (Front/Rear N) も最適化")
        self.chk_opt_n.setChecked(True)
        self.chk_opt_scale = QCheckBox("トラススケールも最適化")
        self.chk_opt_scale.setChecked(True)
        self.chk_save_plot = QCheckBox("4面レポート画像 (.png) も同時保存")
        self.chk_save_plot.setChecked(True)
        h_chk.addWidget(self.chk_opt_n)
        h_chk.addWidget(self.chk_opt_scale)
        h_chk.addWidget(self.chk_save_plot)
        form.addRow("オプション:", h_chk)

        lay.addWidget(grp_opt)

        # 3. Run button + Progress + Log
        h_btn = QHBoxLayout()
        self.btn_start = QPushButton("最適化を実行して JSON を書き出す")
        set_button_cta(self.btn_start, "blue")
        self.btn_start.setMinimumHeight(32)
        self.btn_start.clicked.connect(self._start_opt)
        self.btn_close = QPushButton("閉じる")
        self.btn_close.clicked.connect(self.close)
        h_btn.addWidget(self.btn_start, 1)
        h_btn.addWidget(self.btn_close)
        lay.addLayout(h_btn)

        self.pbar = QProgressBar()
        self.pbar.setValue(0)
        lay.addWidget(self.pbar)

        self.txt_log = QPlainTextEdit()
        self.txt_log.setReadOnly(True)
        self.txt_log.setPlaceholderText("ここに最適化の進捗ログと結果サマリーが表示されます。")
        lay.addWidget(self.txt_log, 1)

    def _browse_src(self):
        p, _ = QFileDialog.getOpenFileName(self, "元プロジェクト JSON を選択", self.txt_src.text(), "JSON Files (*.json)")
        if p:
            self.txt_src.setText(p)
            root_no_ext, _ = os.path.splitext(p)
            self.txt_dst.setText(f"{root_no_ext}_truss_opt.json")

    def _browse_dst(self):
        p, _ = QFileDialog.getSaveFileName(self, "最適化済み JSON の保存先", self.txt_dst.text(), "JSON Files (*.json)")
        if p:
            self.txt_dst.setText(p)

    def _start_opt(self):
        src_json = self.txt_src.text().strip()
        dst_json = self.txt_dst.text().strip()
        if not src_json or not os.path.exists(src_json):
            QMessageBox.warning(self, "入力エラー", "元となるプロジェクト JSON ファイルが存在しません。参照ボタンから選択してください。")
            return
        if not dst_json:
            QMessageBox.warning(self, "出力エラー", "書き出し先 JSON パスを指定してください。")
            return

        try:
            stations = [int(s.strip()) for s in self.txt_stations.text().split(",") if s.strip()]
            if not stations:
                stations = [1]
        except ValueError:
            QMessageBox.warning(self, "入力エラー", "対象リブ番号は整数（カンマ区切り）で入力してください。")
            return

        snap = self._get_fea_snapshot()
        solver = str(self.combo_solver.currentData() or "hybrid")
        cfg = TrussOptConfig(
            velocity_ms=snap["velocity"],
            air_density=snap["rho"],
            aoa_deg=snap["aoa"],
            load_factor_g=snap["load_g"],
            e_foam_mpa=snap["E"],
            nu_foam=snap["nu"],
            allow_stress_mpa=snap["allow_stress"],
            solver=solver,
            ccx_mesh_size_mm=float(self.spin_ccx_mesh.value()),
            ccx_plank=snap["plank_enabled"],
            ccx_plank_e_mpa=snap["plank_E"],
            ccx_stringer=snap["str_enabled"],
            ccx_stringer_e_mpa=snap["str_E"],
            ccx_ribcap=snap["rc_enabled"],
            ccx_ribcap_e_mpa=snap["rc_E"],
            ccx_adhesive=snap["adh_enabled"],
            ccx_adhesive_e_mpa=snap["adh_E"],
            ccx_adhesive_thick_mm=snap["adh_thick"],
            verify_top_k=int(self.spin_verify.value()),
            beam_bounds=(float(self.spin_min_beam.value()), 24.0),
            margin_outer_bounds=(float(self.spin_min_margin.value()), 22.0),
            margin_spar_bounds=(float(self.spin_min_margin.value()), 22.0),
            optimize_n=self.chk_opt_n.isChecked(),
            optimize_scales=self.chk_opt_scale.isChecked(),
            n_trials=int(self.spin_trials.value()),
            n_init=int(self.spin_init.value()),
        )

        plot_png = ""
        if self.chk_save_plot.isChecked():
            plot_png = os.path.splitext(dst_json)[0] + "_report.png"

        self.txt_log.clear()
        self.pbar.setValue(0)
        self.btn_start.setEnabled(False)

        self._worker = _TrussOptWorker(src_json, dst_json, plot_png, stations, cfg)
        self._worker.log_msg.connect(self.txt_log.appendPlainText)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished.connect(self._on_finished)
        self._worker.error.connect(self._on_error)

        self._thread = threading.Thread(target=self._worker.run, daemon=True)
        self._thread.start()

    def _on_progress(self, val: int, maximum: int):
        self.pbar.setMaximum(max(1, maximum))
        self.pbar.setValue(min(val, maximum))

    def _on_error(self, msg: str):
        self.btn_start.setEnabled(True)
        self.txt_log.appendPlainText(f"\n[ERROR] {msg}")
        QMessageBox.critical(self, "最適化エラー", msg)

    def _on_finished(self, base: RibEvalResult, best: RibEvalResult, history: list, dst_json: str, saved_plot: str):
        self.btn_start.setEnabled(True)
        dw = best.weight_g - base.weight_g
        dw_pct = (dw / base.weight_g * 100.0) if base.weight_g > 1e-6 else 0.0
        summary = (
            f"\n==================== 最適化完了 ====================\n"
            f"リブ重量 : {base.weight_g:.2f} g -> {best.weight_g:.2f} g ({dw:+.2f} g / {dw_pct:+.1f}%)\n"
            f"肉抜率   : {base.cutout_pct:.1f}% -> {best.cutout_pct:.1f}%\n"
            f"最大応力 : {base.max_vm_mpa:.4f} MPa -> {best.max_vm_mpa:.4f} MPa\n"
            f"最大変位 : {base.max_disp_mm:.3f} mm -> {best.max_disp_mm:.3f} mm\n"
            f"保存 JSON: {dst_json}"
        )
        if saved_plot:
            summary += f"\nレポート : {saved_plot}"
        self.txt_log.appendPlainText(summary)
        QMessageBox.information(self, "ML トラス最適化完了", summary.strip())
