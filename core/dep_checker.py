"""
Startup dependency and environment checker for WingGenerator.
Checks required Python libraries, optional feature libraries, and external solvers.
Displays clear, structured terminal diagnostic messages and installation guides.
"""

import sys
import os
import importlib
from typing import Dict, Any, Tuple, List

from core.solver_locator import find_ccx, find_xfoil, get_ccx_guide, get_xfoil_guide, ensure_tools_dir


# Definitions of required and optional packages
REQUIRED_PACKAGES = [
    {
        "name": "PySide6",
        "import_name": "PySide6",
        "desc": "GUI & 2D CAD ビューポート描画",
        "pip": "PySide6",
    },
    {
        "name": "numpy",
        "import_name": "numpy",
        "desc": "翼型幾何・ベクトル演算・CAM計算全般",
        "pip": "numpy",
    },
    {
        "name": "scipy",
        "import_name": "scipy",
        "desc": "スプライン補間・輪郭サンプリング・空力計算",
        "pip": "scipy",
    },
    {
        "name": "shapely",
        "import_name": "shapely",
        "desc": "2D ブーリアン幾何演算・リセス削り・ジグ結合",
        "pip": "shapely",
    },
    {
        "name": "ezdxf",
        "import_name": "ezdxf",
        "desc": "DXF CAD エクスポート & インポート",
        "pip": "ezdxf",
    },
]

OPTIONAL_PACKAGES = [
    {
        "name": "trimesh",
        "import_name": "trimesh",
        "desc": "3D モデル (GLB / STL) 生成 & エクスポート",
        "pip": "trimesh",
    },
    {
        "name": "gmsh",
        "import_name": "gmsh",
        "desc": "有限要素法 (FEA) 2D 構造メッシュ自動生成",
        "pip": "gmsh",
    },
    {
        "name": "matplotlib",
        "import_name": "matplotlib",
        "desc": "補助グラフプロット・検証表示",
        "pip": "matplotlib",
    },
]


def _check_python_package(import_name: str) -> Tuple[bool, str, str]:
    """
    Check if a Python package is importable.
    Returns (installed: bool, version_str: str, error_msg: str).
    Special handling for gmsh to look up site-packages fallbacks if needed.
    """
    try:
        mod = importlib.import_module(import_name)
        ver = getattr(mod, "__version__", "")
        if not ver:
            ver = "installed"
        return True, ver, ""
    except Exception as exc:
        # Special fallback check for gmsh
        if import_name == "gmsh":
            try:
                from core.fea_engine import gmsh as fea_gmsh
                if fea_gmsh is not None:
                    ver = getattr(fea_gmsh, "__version__", "")
                    if not ver:
                        ver = "installed"
                    return True, ver, ""
            except Exception:
                pass
        return False, "", str(exc)


def check_all_dependencies() -> Dict[str, Any]:
    """Run a full check of all required/optional Python packages and external solvers."""
    ensure_tools_dir()

    req_results = []
    missing_req = []
    for pkg in REQUIRED_PACKAGES:
        installed, ver, err = _check_python_package(pkg["import_name"])
        item = {**pkg, "installed": installed, "version": ver, "error": err}
        req_results.append(item)
        if not installed:
            missing_req.append(item)

    opt_results = []
    missing_opt = []
    for pkg in OPTIONAL_PACKAGES:
        installed, ver, err = _check_python_package(pkg["import_name"])
        item = {**pkg, "installed": installed, "version": ver, "error": err}
        opt_results.append(item)
        if not installed:
            missing_opt.append(item)

    ccx_path = find_ccx()
    xfoil_path = find_xfoil()

    solvers_results = [
        {
            "name": "CalculiX (ccx)",
            "key": "ccx",
            "desc": "FEA 静的構造応力・変位解析ソルバー",
            "installed": bool(ccx_path),
            "path": ccx_path or "未検出",
            "guide": get_ccx_guide(),
        },
        {
            "name": "XFOIL (xfoil)",
            "key": "xfoil",
            "desc": "空力 粘性境界層解析ソルバー (未検出時はパネル法へ自動フォールバック)",
            "installed": bool(xfoil_path),
            "path": xfoil_path or "未検出 (2D Hess-Smith パネル法を使用)",
            "guide": get_xfoil_guide(),
        },
    ]
    missing_solvers = [s for s in solvers_results if not s["installed"]]

    has_any_missing = bool(missing_req or missing_opt or missing_solvers)
    can_launch = (len(missing_req) == 0)

    return {
        "required": req_results,
        "optional": opt_results,
        "solvers": solvers_results,
        "missing_required": missing_req,
        "missing_optional": missing_opt,
        "missing_solvers": missing_solvers,
        "has_any_missing": has_any_missing,
        "can_launch": can_launch,
    }


def print_dependency_report(status: Dict[str, Any], force: bool = False) -> bool:
    """
    Print diagnostic report to the terminal.
    If nothing is missing and not force: prints a concise one-line OK message.
    If anything is missing or force=True: prints a detailed structured report.

    Returns:
        True if the application can safely proceed to launch.
        False if a mandatory requirement is missing and launch must abort.
    """
    if not status["has_any_missing"] and not force:
        # Everything is installed cleanly; compact notification
        print("[WingGenerator] すべての依存ライブラリおよび外部ソルバー (ccx, xfoil) の正常動作を確認しました。")
        return True

    bar = "=" * 78
    sep = "-" * 78

    print("\n" + bar)
    print("  WingGenerator - 動作環境・依存関係チェック (Environment & Dependency Check)")
    print(bar)

    # 1. 必須ライブラリ
    print("\n[必須 Python パッケージ (Required)]")
    for item in status["required"]:
        if item["installed"]:
            status_tag = f"✔ OK ({item['version']})"
            print(f"  {status_tag:<22} {item['name']:<12} : {item['desc']}")
        else:
            status_tag = "✖ MISSING (未導入)"
            print(f"  {status_tag:<22} {item['name']:<12} : {item['desc']}")

    # 2. 拡張機能ライブラリ
    print("\n[拡張機能 Python パッケージ (Optional)]")
    for item in status["optional"]:
        if item["installed"]:
            status_tag = f"✔ OK ({item['version']})"
            print(f"  {status_tag:<22} {item['name']:<12} : {item['desc']}")
        else:
            status_tag = "⚠️  OPTIONAL (未導入)"
            print(f"  {status_tag:<22} {item['name']:<12} : {item['desc']}")

    # 3. 外部ソルバー
    print("\n[外部ソルバー (External Solvers)]")
    for item in status["solvers"]:
        if item["installed"]:
            status_tag = "✔ OK"
            print(f"  {status_tag:<22} {item['name']:<16} : {item['path']}")
            print(f"    └ 機能: {item['desc']}")
        else:
            status_tag = "⚠️  未検出"
            print(f"  {status_tag:<22} {item['name']:<16} : {item['path']}")
            print(f"    └ 機能: {item['desc']}")

    print("\n" + sep)

    # 診断結果と導入ガイダンス
    if status["missing_required"]:
        print("❌ 【起動不可】必須パッケージが不足しています。起動を中断しました。")
        missing_pips = " ".join([p["pip"] for p in status["missing_required"]])
        print("   以下のコマンドを実行してインストールしてください:")
        print(f"     pip install {missing_pips}\n")
        print(bar + "\n")
        return False

    if status["missing_optional"] or status["missing_solvers"]:
        print("⚠️  【ご案内】一部の拡張機能パッケージまたは外部ソルバーが未検出です。")
        print("    基本機能（リブ設計・分割ジグ生成・板取り・CAM・DXF出力等）で起動を継続します。\n")

        if status["missing_optional"]:
            missing_opt_pips = " ".join([p["pip"] for p in status["missing_optional"]])
            print("  ■ 拡張機能ライブラリのインストール (推奨):")
            print(f"      pip install {missing_opt_pips}\n")

        if status["missing_solvers"]:
            print("  ■ 外部ソルバーの導入 (Windows / macOS / Linux 簡単セットアップ):")
            print("    プロジェクト直下の 'tools/' フォルダに実行ファイル (.exe やバイナリ) を")
            print("    置くだけで、PATH 設定不要で自動的に最優先認識されます。\n")
            for item in status["missing_solvers"]:
                print(f"  --- {item['name']} ---")
                for line in item["guide"].split("\n"):
                    print(f"    {line}")
                print()

    print(bar + "\n")
    return True
