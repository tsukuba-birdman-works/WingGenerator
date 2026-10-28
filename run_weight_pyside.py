#!/usr/bin/env python3
"""
PySide6版 重量計算ウィンドウの独立ランチャー
実行例:
  python3 run_weight_pyside.py
  python3 run_weight_pyside.py preset/27_tespi.json
"""
import sys
import os

def check_pyside6():
    try:
        import PySide6
        return True
    except ImportError:
        return False

def main():
    if not check_pyside6():
        print("=" * 60)
        print("【PySide6 未インストール】")
        print("PySide6 が環境に見つかりませんでした。")
        print("ターミナルで以下のコマンドを実行してインストールしてください:")
        print()
        print("  sudo apt update && sudo apt install -y python3-pyside6.qtwidgets")
        print("=" * 60)
        sys.exit(1)

    from ui.pyside_weight_window import main as run_pyside_app
    run_pyside_app()

if __name__ == "__main__":
    main()
