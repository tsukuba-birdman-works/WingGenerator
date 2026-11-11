#!/usr/bin/env python3

import logging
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
