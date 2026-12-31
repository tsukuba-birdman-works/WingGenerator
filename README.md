# WingGenerator 2.0 (Ver.2.0.0)

TBW機・人力飛行機・UAV向けの **翼二次構造設計・全翼アセンブリ・パイプ展開図・加工データ生成（DXF / 3軸CNC / 4軸フォーム / ネスティング）・重量積算・強度解析** を統合したデスクトップ CAD/CAM アプリケーションです。

Ver.2.0 より、Python 環境の導入不要で高速動作する **ネイティブ C++20 バイナリ版（Linux / Windows / macOS）** を標準エディションとしています（従来の Python / PySide6 版も引き続き利用可能）。

---

## インストール・起動方法 (Quick Start)

### A. バイナリ版（推奨：Python 不要）
GitHub Releases からお使いの OS 向けアーカイブをダウンロードして展開します：
- **Linux**: `WingGenerator-2.0.0-linux-x64.tar.gz` → `./run.sh` または `./winggen_app`
- **Windows**: `WingGenerator-2.0.0-win64.zip` → `winggen_app.exe`
- **macOS**: `WingGenerator-2.0.0-macos-arm64.tar.gz` → `./winggen_app`

### B. ソースから C++20 版をビルド
```bash
# Ubuntu / Debian の必要パッケージ例
sudo apt install cmake ninja-build g++ libgl-dev libfreetype-dev libx11-dev libxrandr-dev libxinerama-dev libxcursor-dev libxi-dev

# Configure & Build (Release)
cmake -S cpp -B cpp/build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build cpp/build -j$(nproc)

# 起動
./winggen
```

### C. Python (PySide6) 版
```bash
pip install PySide6 numpy scipy shapely ezdxf trimesh gmsh matplotlib
python3 main.py            # 統合ランチャー
python3 main.py --batch    # Batch Wing Mode を直接起動
```

### 外部ソルバー（任意：FEA / 空力解析で使用）
以下の実行ファイルは `tools/` フォルダまたはシステム `PATH` から自動検出されます。未検出の場合は **起動画面下部の「外部ソルバー: パス手動設定」** から実行ファイルを指定して `solver_paths.json` へ保存できます。
- **CalculiX (`ccx`)** — 2D/3D FEA 構造強度解析・座屈解析
  - Ubuntu / Debian: `sudo apt install calculix-ccx` / macOS: `brew install ccx-calculix` / Windows: `ccx.exe` を配置または手動指定
- **XFOIL (`xfoil`)** — FEA 空力圧力分布・層流遷移・境界層解析（未検出時は内蔵 2D Hess-Smith パネル法へ自動フォールバック）
  - Ubuntu / Debian: `sudo apt install xfoil` / macOS: `brew install xfoil` / Windows: `xfoil.exe` を配置または手動指定

---

## 起動画面（KiCad 風 統合ランチャー）

左ペインに `preset/` 内のプロジェクト JSON 一覧（ダブルクリックで即起動）、右ペインに各ツール一覧と外部ソルバー状態・パス設定を配置しています。

| ツール | 概要 |
| :--- | :--- |
| **翼設計エディター (Batch Wing Mode)** | リブ・桁・プランク・ジグ・パイプ展開図・3D・DXF・CNC Gコード・重量・FEA を一括設計 |
| **全翼アセンブリ (Full Wing Assembly)** | 複数翼パネルの上反角連結、ISO 接合ボルト検査、翼端フィン 3D インポート、全翼 2D/3D/重量 |
| **4軸フォーム CAM (Foam Cutter CAM)** | プランク・後縁材の 4軸熱線フォームカッター用 XYUV Gコード生成 |
| **G-code Nester (フライス・フォーム配置)** | 複数 Gコードの材料範囲内配置・回転・干渉判定・最短移動順最適化・結合・3Dシミュレーション |
| **3D モデルビューア (GLB / GLTF Viewer)** | 出力済み `.glb` / `.gltf` 3Dモデルのスタンドアロン OpenGL 3.3 高速表示 |

---

## 主な機能

### 1. Batch Wing Mode（翼全体一括設計・CAD/CAM）
- **左パネル（日本語化済み 11タブ構成）**:
  - `翼全体`: 翼名、半スパン、接合部長、**途中上反角（根元 `joint_dihedral_deg`：主桁は直線維持・ジョイントスリーブのみ根側桁軸へ傾斜、はみ出し警告付き）**、リブ区間長、右左翼（中央翼・センターリブ通常/なし）、迎角、機速、翼根/翼端翼型・弦長・主桁位置・ねじり下げ、前縁補完
  - `桁`: 主桁テーパー外径（`dh`/`dv`）・内径・主桁重量、位置合わせスパ 1・2、リアスパ（傾斜長穴・途中打ち切り・主桁接続）、翼根/翼端ボルト穴＋スペーサー、桁穴バルサ
  - `プランク・後縁`: 段付きプランク（区間 A〜E・線形遷移・立体/シート）、ストリンガー（全スパン A〜E / 局所 L1〜L6、カーボンキャップ `CapT`/`CapW`、**プランク一体 `plank_int`**）、後縁カット・バルサ（RootSide/TipSide 別形状）・後縁キャップ
  - `リブ`: トラス数・梁厚み・マージン・フィレット・個別縮小率、エンドリブカーボンリブ（RootSide/TipSide、**コア材とトラス位置完全一致拘束**）、リブキャップ 1・2
  - `Xブレース・コネクタ`: Xブレース範囲 A/B/C（コネクタ付け根巻き付け・主桁上面通し）、**接合部スリーブ 1・2（外皮クロス `t2`・クロス厚削り両端プレート `t1`・黄色ウレタンフォーム充填）**、斜めコネクタ 1・2、V/Y コネクタ 1〜4
  - `Foam` / `Export3D`（GLB・STL・単体DXF出力、部品/材質選択）/ `ジグ`（一体・分割ジグ）/ `DXF` / `タブ・サポート` / `CNC`（`G2`/`G3` 円弧補間・G-code Nester 直接転送）
- **右パネル（7ビューポートタブ）**:
  - **2D リブ CAD**: グリッド、全構造レイヤー、フィットボタン、マウスホイールズーム・ドラッグパン
  - **2D 平面図 (Planform)**: 自動スケールグリッド・目盛り、**実厚み表示リブ**、主桁・リアスパ・位置合わせスパ・コネクタ・斜めコネクタ・Xブレース・**ジョイントスリーブ**（はみ出し赤枠警告）
  - **2D ジグ (Jig)**: 一体／分割ジグ切替・刻印プレビュー
  - **3Dビュー**: OpenGL 3.3 スタジオ照明、**部品カテゴリ別 ON/OFF パネル**、凹端面三角分割による精密プランク・全構造パーツ表示
  - **重量・重心**: 材料密度編集、ジョイントスリーブ含む全パーツ重量・CG・翼面荷重・CSV出力
  - **2D FEA / 空力**: CalculiX (`ccx`) / 内蔵 FEM 解析、ホバー応力表示、XFOIL 空力 $C_p$・層流遷移点・境界層タブ
  - **パイプ展開図 (Pipe Cutline)**: コネクタ・斜めコネクタ・リアスパの片端/両端切削展開図、平面図/断面図ロケーター、スケーリング倍率＆用紙余白対応 **1:1 マルチページ PDF / DXF 出力**

### 2. Full Wing Assembly Mode（全翼統合・上反角・翼端フィン）
- 3種の上反角モード（`無効` / `不連続` / `連続`）、左右翼混在 JSON の対称自動補正
- ISO 接合ボルト自動締結・穴ずれ警告（3D＋2D正面図・平面図）
- **翼端フィン 3D インポート**: `.step`/`.stp`（NURBS直接テッセレーション）、`.stl`、`.obj`、`.glb` を KiCad 風のスケール・回転・オフセット指定で翼端へ配置
- 前から (Y-Z) / 上から (Y-X) / 3D 全翼 / 全翼重量集計タブ、DXF/SVG/GLB 出力

### 3. 4-Axis Foam CAM（熱線フォームカッター）
- Batch Mode からの区間・パラメータ自動引き継ぎ、または DXF 直接読込
- プランク専用パス、後縁専用パス（薄肉部厚み維持／切り落とし・カーボンキャップ段差対応）、2D/3D 線織面プレビュー、エントリー点・切削開始位置ドラッグ、4軸 XYUV Gコード出力、G-code Nester 直接転送

### 4. G-code Nester（フライス／フォームカッター対応）
- 長方形および CAD 風頂点追加による **任意多角形材料範囲**
- バウンディングボックスではなく **実軌道＋エンドミル径＋マージン** による精密干渉判定
- Blender 風 `R` キー任意角回転（マウス追従／数値入力）、反転、角度/グリッドスナップ、`Ctrl+Z`、最短空中移動順自動並べ替え、フォーム遷移軌道（ポリライン/ベジエ）、3D シミュレーション、出力 Gコードの再読込編集

---

## 詳細ドキュメント

- ユーザーマニュアル: [manual.tex](manual.tex) / [manual.pdf](manual.pdf)
- リリースノート: [RELEASE_NOTES.md](RELEASE_NOTES.md)
- C++ ビルド詳細: [cpp/README.md](cpp/README.md)
