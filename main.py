#!/usr/bin/env python3

import logging
import os
import sys


class _AspectWarningFilter(logging.Filter):
    def filter(self, record):
        return "fixed data aspect with adjustable data limits" not in record.getMessage()


_aspect_filter = _AspectWarningFilter()
logging.getLogger('matplotlib.axes._base').addFilter(_aspect_filter)
logging.getLogger('matplotlib').addFilter(_aspect_filter)


def _import_error_exit(err: ImportError):
    print("PySide6 が利用できないため起動できません。")
    print(f"詳細: {err}")
    print("以下のコマンド等で PySide6 をインストールしてください:")
    print("  pip install PySide6")
    sys.exit(1)


def main():
    # 起動時の動作環境 & 依存関係チェック（必須・拡張ライブラリ・外部ソルバー）
    try:
        from core.dep_checker import check_all_dependencies, print_dependency_report
        is_check_only = any(arg in sys.argv for arg in ("--check", "--check-deps", "--deps"))
        dep_status = check_all_dependencies()
        can_proceed = print_dependency_report(dep_status, force=is_check_only)
        if not can_proceed:
            sys.exit(1)
        if is_check_only and not any(arg in sys.argv for arg in ("--batch", "--single", "--foam", "--fin", "--fea", "--weight")):
            sys.exit(0)
    except Exception as exc:
        print(f"[Warning] 依存関係チェック中に例外が発生しました: {exc}")

    # Linux Wayland (Qt6) の IME フォーカス切替時に出る無害な内部警告を抑制
    if sys.platform.startswith("linux"):
        prev_rules = os.environ.get("QT_LOGGING_RULES", "").strip()
        rule = "qt.qpa.wayland.textinput.warning=false"
        if rule not in prev_rules:
            os.environ["QT_LOGGING_RULES"] = f"{prev_rules};{rule}" if prev_rules else rule

    try:
        from PySide6.QtCore import QLoggingCategory
        if sys.platform.startswith("linux"):
            QLoggingCategory.setFilterRules("qt.qpa.wayland.textinput.warning=false")
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.setDesktopFileName("winggenerator")
    except Exception:
        pass

    if "--batch" in sys.argv:
        try:
            from ui.pyside_batch_mode import main as run_pyside_batch
        except ImportError as exc:
            _import_error_exit(exc)
        run_pyside_batch()
        return

    try:
        from ui.pyside_launcher import main as run_pyside_launcher
    except ImportError as exc:
        _import_error_exit(exc)
    run_pyside_launcher()


if __name__ == "__main__":
    main()
