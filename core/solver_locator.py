"""
Cross-platform solver locator for CalculiX (ccx) and XFOIL.
Supports Windows, macOS, and Linux with multi-path discovery,
project-local `tools/` and `bin/` fallback, and installation guides.
"""

import os
import sys
import shutil
import json
from typing import Optional, Dict, Any, List

# Repository root directory
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
TOOLS_DIR = os.path.join(REPO_ROOT, "tools")
BIN_DIR = os.path.join(REPO_ROOT, "bin")

# Candidate binary names across platforms
CCX_CANDIDATE_NAMES = [
    # Standard names
    "ccx",
    "ccx.exe",
    # Windows bConverged / dynamic / static builds
    "ccx_dynamic.exe",
    "ccx_static.exe",
    "ccx_STATIC.exe",
    "ccx_DYNAMIC.exe",
    # Numbered version builds (newest first)
    "ccx222.exe", "ccx221.exe", "ccx220.exe", "ccx219.exe", "ccx218.exe", "ccx217.exe", "ccx216.exe",
    "ccx_2.22", "ccx_2.21", "ccx_2.20", "ccx_2.19", "ccx_2.18", "ccx_2.17", "ccx_2.16",
    "ccx-calculix",
    "calculix.exe",
    "calculix",
]

XFOIL_CANDIDATE_NAMES = [
    "xfoil",
    "xfoil.exe",
    "xfoil699.exe",
    "xfoil_6.99.exe",
    "xfoil-6.99",
    "xfoil699",
    "xfoil_6.99",
]


def _read_config_path(key: str) -> Optional[str]:
    """Read a custom solver path from default_params.json if present."""
    cfg_file = os.path.join(REPO_ROOT, "default_params.json")
    if os.path.exists(cfg_file):
        try:
            with open(cfg_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                val = data.get(key)
                if val and isinstance(val, str) and val.strip():
                    p = os.path.expanduser(os.path.expandvars(val.strip()))
                    if os.path.isfile(p):
                        return os.path.abspath(p)
        except Exception:
            pass
    return None


def _get_platform_ccx_dirs() -> List[str]:
    """Get standard platform-specific directories where CalculiX is commonly installed."""
    dirs = []
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "")
        prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        prog_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        user_prof = os.environ.get("USERPROFILE", "")
        conda_pfx = os.environ.get("CONDA_PREFIX", "")

        candidates = [
            r"C:\CalculiX\bin",
            r"C:\CalculiX",
            r"C:\bConverged\CalculiX",
            r"C:\bConverged\CalculiX\bin",
            os.path.join(prog_files, "CalculiX", "bin"),
            os.path.join(prog_files, "CalculiX"),
            os.path.join(prog_files_x86, "CalculiX", "bin"),
            os.path.join(local_app, "Programs", "CalculiX", "bin"),
            os.path.join(local_app, "Programs", "CalculiX"),
            os.path.join(user_prof, "scoop", "shims"),
            os.path.join(user_prof, "scoop", "apps", "calculix", "current"),
            os.path.join(conda_pfx, "Library", "bin") if conda_pfx else "",
            os.path.join(conda_pfx, "Scripts") if conda_pfx else "",
            r"C:\msys64\mingw64\bin",
            r"C:\msys64\usr\bin",
        ]
        dirs.extend([d for d in candidates if d and os.path.isdir(d)])
    elif sys.platform == "darwin":  # macOS
        conda_pfx = os.environ.get("CONDA_PREFIX", "")
        candidates = [
            "/opt/homebrew/bin",
            "/usr/local/bin",
            "/opt/local/bin",
            os.path.join(conda_pfx, "bin") if conda_pfx else "",
            os.path.expanduser("~/homebrew/bin"),
        ]
        dirs.extend([d for d in candidates if d and os.path.isdir(d)])
    else:  # Linux / Unix
        conda_pfx = os.environ.get("CONDA_PREFIX", "")
        candidates = [
            "/usr/bin",
            "/usr/local/bin",
            "/usr/lib/calculix",
            "/opt/calculix/bin",
            os.path.expanduser("~/.local/bin"),
            os.path.join(conda_pfx, "bin") if conda_pfx else "",
        ]
        dirs.extend([d for d in candidates if d and os.path.isdir(d)])
    return dirs


def _get_platform_xfoil_dirs() -> List[str]:
    """Get standard platform-specific directories where XFOIL is commonly installed."""
    dirs = []
    if sys.platform == "win32":
        prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        prog_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        user_prof = os.environ.get("USERPROFILE", "")
        candidates = [
            r"C:\XFOIL",
            r"C:\XFOIL\bin",
            os.path.join(prog_files, "XFOIL"),
            os.path.join(prog_files_x86, "XFOIL"),
            os.path.join(user_prof, "scoop", "shims"),
            os.path.join(user_prof, "scoop", "apps", "xfoil", "current"),
        ]
        dirs.extend([d for d in candidates if d and os.path.isdir(d)])
    elif sys.platform == "darwin":  # macOS
        candidates = [
            "/opt/homebrew/bin",
            "/usr/local/bin",
            "/opt/local/bin",
            os.path.expanduser("~/homebrew/bin"),
        ]
        dirs.extend([d for d in candidates if d and os.path.isdir(d)])
    else:  # Linux
        candidates = [
            "/usr/bin",
            "/usr/local/bin",
            os.path.expanduser("~/.local/bin"),
        ]
        dirs.extend([d for d in candidates if d and os.path.isdir(d)])
    return dirs


def find_ccx(custom_path: Optional[str] = None) -> Optional[str]:
    """
    Search for CalculiX (ccx) binary with comprehensive multi-path discovery:
    1. Explicit custom_path argument
    2. Config file default_params.json ("ccx_path")
    3. Environment variables (CCX_BINARY, CCX_PATH, CALCULIX_PATH)
    4. Project-local directories: <repo>/tools/, <repo>/bin/, <repo>/
    5. System PATH (via shutil.which across all candidate names)
    6. Platform-specific common installation paths (Windows / macOS / Linux)

    Returns the absolute executable path if found, or None.
    """
    # 1. Explicit parameter
    if custom_path:
        p = os.path.expanduser(os.path.expandvars(custom_path.strip()))
        if os.path.isfile(p):
            return os.path.abspath(p)

    # 2. Config file
    cfg_p = _read_config_path("ccx_path")
    if cfg_p and os.path.isfile(cfg_p):
        return cfg_p

    # 3. Environment variables
    for env_var in ("CCX_BINARY", "CCX_PATH", "CALCULIX_PATH"):
        val = os.environ.get(env_var, "").strip()
        if val:
            p = os.path.expanduser(os.path.expandvars(val))
            if os.path.isfile(p):
                return os.path.abspath(p)
            if os.path.isdir(p):
                for name in CCX_CANDIDATE_NAMES:
                    candidate = os.path.join(p, name)
                    if os.path.isfile(candidate):
                        return os.path.abspath(candidate)

    # 4. Project-local directories (tools/, bin/, repo root)
    local_search_dirs = [TOOLS_DIR, BIN_DIR, REPO_ROOT]
    for l_dir in local_search_dirs:
        if os.path.isdir(l_dir):
            for name in CCX_CANDIDATE_NAMES:
                candidate = os.path.join(l_dir, name)
                if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                    return os.path.abspath(candidate)
                elif sys.platform == "win32" and os.path.isfile(candidate):
                    return os.path.abspath(candidate)

    # 5. System PATH via shutil.which
    for name in CCX_CANDIDATE_NAMES:
        w = shutil.which(name)
        if w and os.path.isfile(w):
            return os.path.abspath(w)

    # 6. Platform-specific search directories
    for p_dir in _get_platform_ccx_dirs():
        for name in CCX_CANDIDATE_NAMES:
            candidate = os.path.join(p_dir, name)
            if os.path.isfile(candidate) and (sys.platform == "win32" or os.access(candidate, os.X_OK)):
                return os.path.abspath(candidate)

    return None


def find_xfoil(custom_path: Optional[str] = None) -> Optional[str]:
    """
    Search for XFOIL binary with comprehensive multi-path discovery:
    1. Explicit custom_path argument
    2. Config file default_params.json ("xfoil_path")
    3. Environment variables (XFOIL_BINARY, XFOIL_PATH)
    4. Project-local directories: <repo>/tools/, <repo>/bin/, <repo>/
    5. System PATH (via shutil.which across all candidate names)
    6. Platform-specific common installation paths (Windows / macOS / Linux)

    Returns the absolute executable path if found, or None.
    """
    # 1. Explicit parameter
    if custom_path:
        p = os.path.expanduser(os.path.expandvars(custom_path.strip()))
        if os.path.isfile(p):
            return os.path.abspath(p)

    # 2. Config file
    cfg_p = _read_config_path("xfoil_path")
    if cfg_p and os.path.isfile(cfg_p):
        return cfg_p

    # 3. Environment variables
    for env_var in ("XFOIL_BINARY", "XFOIL_PATH"):
        val = os.environ.get(env_var, "").strip()
        if val:
            p = os.path.expanduser(os.path.expandvars(val))
            if os.path.isfile(p):
                return os.path.abspath(p)
            if os.path.isdir(p):
                for name in XFOIL_CANDIDATE_NAMES:
                    candidate = os.path.join(p, name)
                    if os.path.isfile(candidate):
                        return os.path.abspath(candidate)

    # 4. Project-local directories (tools/, bin/, repo root)
    local_search_dirs = [TOOLS_DIR, BIN_DIR, REPO_ROOT]
    for l_dir in local_search_dirs:
        if os.path.isdir(l_dir):
            for name in XFOIL_CANDIDATE_NAMES:
                candidate = os.path.join(l_dir, name)
                if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                    return os.path.abspath(candidate)
                elif sys.platform == "win32" and os.path.isfile(candidate):
                    return os.path.abspath(candidate)

    # 5. System PATH via shutil.which
    for name in XFOIL_CANDIDATE_NAMES:
        w = shutil.which(name)
        if w and os.path.isfile(w):
            return os.path.abspath(w)

    # 6. Platform-specific search directories
    for p_dir in _get_platform_xfoil_dirs():
        for name in XFOIL_CANDIDATE_NAMES:
            candidate = os.path.join(p_dir, name)
            if os.path.isfile(candidate) and (sys.platform == "win32" or os.access(candidate, os.X_OK)):
                return os.path.abspath(candidate)

    return None


def get_ccx_guide() -> str:
    """Return platform-specific CalculiX (ccx) installation and setup instructions."""
    if sys.platform == "win32":
        return (
            "【Windows での CalculiX (ccx) セットアップ手順】\n"
            "  方法1 (最も手軽): 実行ファイルをプロジェクトの tools フォルダに配置\n"
            "    1. CalculiX 公式または配布サイト (http://www.bconverged.com/calculix/ 等) から\n"
            "       Windows 向けバイナリ (ccx.exe) をダウンロードします。\n"
            "    2. このリポジトリ直下の 'tools/' フォルダ (なければ自動作成されます) に\n"
            "       'ccx.exe' (および付属の .dll ファイル) を置くだけで自動認識されます。\n"
            "  方法2 (Scoop ユーザー):\n"
            "    scoop install calculix\n"
            "  方法3 (環境変数):\n"
            "    システム環境変数 CCX_PATH に ccx.exe のフルパスを設定してください。"
        )
    elif sys.platform == "darwin":
        return (
            "【macOS での CalculiX (ccx) セットアップ手順】\n"
            "  方法1 (Homebrew):\n"
            "    brew install ccx-calculix\n"
            "  方法2 (ローカル配置):\n"
            "    コンパイル済み ccx バイナリをリポジトリ直下の 'tools/' フォルダに配置し、\n"
            "    chmod +x tools/ccx で実行権限を付与してください。"
        )
    else:
        return (
            "【Linux (Ubuntu/Debian) での CalculiX (ccx) セットアップ手順】\n"
            "  sudo apt update && sudo apt install calculix-ccx\n"
            "  (またはリポジトリ直下の tools/ フォルダに ccx 実行ファイルを配置)"
        )


def get_xfoil_guide() -> str:
    """Return platform-specific XFOIL installation and setup instructions."""
    if sys.platform == "win32":
        return (
            "【Windows での XFOIL セットアップ手順】\n"
            "  方法1 (最も手軽): 実行ファイルをプロジェクトの tools フォルダに配置\n"
            "    1. MIT 公式サイト (https://web.mit.edu/drela/Public/web/xfoil/)\n"
            "       から 'xfoil.exe' (Windows 向け実行ファイル) をダウンロードします。\n"
            "    2. このリポジトリ直下の 'tools/' フォルダに 'xfoil.exe' を置くだけで自動認識されます。\n"
            "  方法2 (環境変数):\n"
            "    システム環境変数 XFOIL_PATH に xfoil.exe のフルパスを設定してください。\n"
            "  ※ 未検出時は自動的に高精度な 2D Hess-Smith パネル法へフォールバックします。"
        )
    elif sys.platform == "darwin":
        return (
            "【macOS での XFOIL セットアップ手順】\n"
            "  方法1 (Homebrew):\n"
            "    brew install xfoil\n"
            "    ※ XFOIL のグラフィックス表示には XQuartz (brew install --cask xquartz) が必要です。\n"
            "  方法2 (ローカル配置):\n"
            "    xfoil バイナリをリポジトリ直下の 'tools/' フォルダに配置し、\n"
            "    chmod +x tools/xfoil で実行権限を付与してください。\n"
            "  ※ 未検出時は自動的に 2D Hess-Smith パネル法へフォールバックします。"
        )
    else:
        return (
            "【Linux (Ubuntu/Debian) での XFOIL セットアップ手順】\n"
            "  sudo apt update && sudo apt install xfoil\n"
            "  ※ 未検出時や X11 DISPLAY 未設定時は自動的に 2D Hess-Smith パネル法へフォールバックします。"
        )


def ensure_tools_dir():
    """Ensure tools/ directory exists with an informative README."""
    if not os.path.exists(TOOLS_DIR):
        try:
            os.makedirs(TOOLS_DIR, exist_ok=True)
            readme_path = os.path.join(TOOLS_DIR, "README.md")
            if not os.path.exists(readme_path):
                content = (
                    "# WingGenerator - 外部ソルバー配置フォルダ (External Solvers)\n\n"
                    "このフォルダ（`tools/`）は、Windows / macOS / Linux 環境において\n"
                    "PATH の設定なしに外部ソルバーを実行するための配置場所です。\n\n"
                    "## 配置可能なバイナリ:\n"
                    "1. **CalculiX (`ccx`)** [FEA 構造解析]:\n"
                    "   - Windows: `ccx.exe` (および必要な `.dll` ファイル)\n"
                    "   - macOS / Linux: `ccx` (実行権限 `chmod +x ccx` を付与)\n\n"
                    "2. **XFOIL (`xfoil`)** [空力 粘性境界層解析]:\n"
                    "   - Windows: `xfoil.exe`\n"
                    "   - macOS / Linux: `xfoil` (実行権限 `chmod +x xfoil` を付与)\n\n"
                    "※ このフォルダ内のバイナリは起動時および解析時に自動検出・最優先で利用されます。\n"
                )
                with open(readme_path, "w", encoding="utf-8") as f:
                    f.write(content)
        except Exception:
            pass
