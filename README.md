# WingGenerator (Ver.1.3.5)

TBW機・人力飛行機・UAV向けの **翼二次構造設計・全翼アセンブリ・加工データ生成・重量積算・強度解析** を統合した PySide6 CAD/CAM デスクトップアプリケーションです。

---

## 動作要件 (Requirements)

### Python パッケージ
- Python 3.10 以降推奨
- 必須ライブラリ: `PySide6`, `numpy`, `scipy`, `shapely`, `ezdxf`
- 拡張機能用: `trimesh` (3Dモデル出力), `gmsh` (FEAメッシュ生成), `matplotlib`
- CAD ソリッド出力用 (任意): `cadquery` または `OCP` (STEP / IGES / BREP 書き出しを使用する場合)

```bash
pip install PySide6 numpy scipy shapely ezdxf trimesh gmsh matplotlib
```

※ 起動時に依存環境チェックが自動実行されます。`python3 main.py --check-deps` で手動診断も可能です。

### 外部ツール（使用する機能に応じて導入）
プロジェクト直下の `tools/` フォルダに実行ファイル（バイナリ / `.exe`）を配置するだけで、PATH 設定不要で自動認識されます。
- **CalculiX (`ccx`)** — FEA 静的強度解析・線形座屈解析の実行に使用
  - Windows: `ccx.exe` (および付属 `.dll`) を `tools/` フォルダに配置
  - Ubuntu / Debian: `sudo apt install calculix-ccx`
  - macOS: `brew install ccx-calculix` または `tools/` にバイナリ配置
- **XFOIL (`xfoil`)** — *任意*: FEA 空力圧力分布自動生成で粘性境界層解析を優先使用する場合に使用（未検出時は純 NumPy 製 2D Hess-Smith パネル法へ自動フォールバック）
  - Windows: `xfoil.exe` を `tools/` フォルダに配置
  - Ubuntu / Debian: `sudo apt install xfoil`
  - macOS: `brew install xfoil` または `tools/` にバイナリ配置
- **Blender (`blender`)** — *任意*: 3D モデル生成時の一部パーツ（コネクタ／斜めコネクタ等）の精密ブーリアン差集合演算に使用

---

## 起動方法 (Launch)

```bash
# 統合ランチャー（ダーク／ライトテーマ切替・モード選択）
python3 main.py

# Batch Wing Mode を直接起動
python3 main.py --batch
# または
python3 run_batch_pyside.py
```

統合ランチャーおよび単体ランチャーから以下の各モードを起動できます：

| ツール | 起動方法 |
| :--- | :--- |
| Batch Wing Mode (翼全体一括設計) | ランチャー / `python3 run_batch_pyside.py` |
| 4-Axis Foam CAM (熱線フォーム加工) | ランチャー / `python3 run_foam_pyside.py [Root.dxf Tip.dxf \| config.json]` |
| Wingtip Fin Gen (翼端フィン設計) | ランチャー / `python3 run_fin_pyside.py` |
| Full Wing Assembly Mode (全翼統合・上反角) | ランチャー (`Full Wing Gen`) |
| Weight Calculator (単翼／全翼重量集計) | Export3D タブ / Full Wing Mode / `python3 run_weight_pyside.py [preset.json]` |

---

## 主なモード・機能

### 1. Batch Wing Mode（翼全体のリブ設計・CAD/CAM一括出力）
翼根・翼端の翼型（`.dat`）と翼幅方向レイアウトから全リブ・各種構造材をパラメトリック生成します。

- **左パネル（12タブ構成）**:
  - `翼全体`: 翼名、半スパン、接合部長、リブ区間長、右左翼（中央翼・センターリブ通常/なし対応）、桁座標基準切替（翼弦/機体グリッド）、取り付け迎角、機速、翼根/翼端翼型・弦長・主桁位置・ねじり下げ角、前縁補完、`Generate Positions`
  - `桁`: 主桁（翼根/翼端 テーパー外径 `dh`/`dv`・内径・**主桁重量 `main_spar_weight_g`**）、**位置合わせスパ 1・2**（`front_spar` / `front_spar2`）、リアスパ（途中打ち切り・主桁表面接続基準）、翼根/翼端ボルト穴＋スペーサー、**桁穴バルサ**（主桁・リアスパ）
  - `プランク・後縁`: コード方向段付きプランク設定（区間 A〜E、線形遷移・属性 `立体切り出し` / `シート`）、後縁カット・オーバーラップ・カーボンキャップ、後縁バルサ、ストリンガー（全スパン A〜E / 局所 L1〜L6、**ストリンガー上カーボンキャップ厚み `CapT`・独立中心合わせ幅 `CapW`・リブ面ツライチ段差彫り込み**、プランク一体化／DXF断面指定対応）
  - `リブ`: 肉抜きトラス数・梁厚み・各種マージン・フィレット・個別縮小率（カンマ区切り）、翼根/翼端カーボンリブ（Inner/Outer、範囲指定%・トラス穴包含対応）、リブキャップ（RC1/RC2、リセス削り込み対応）
  - `Xブレース・コネクタ`: Xブレース範囲 A/B/C（**コネクタ太さ・形状考慮の区間外側 `自動設定`**・コネクタ付け根巻き付け＋主桁上面〜コネクタ上面通し・中央翼ミラー統一）、接合部スリーブ（`Foam+Cap` / `Carbon Cylinder`）、斜めコネクタ（主桁外周表面基準接続）、V/Y形状コネクタ
  - `ジグ`: 分割ジグ配置 Y 位置、ベース高さ/厚み・箱厚み・ピラー角度、**桁別支持深さ (%)**（主桁/リアスパ/位置合わせスパ）、後縁ストッパー、スロット寸法、ベースプレート/ジグ足共通寸法の初期値保護ロック
  - `Tabs & Supports`: スピンドルCNC切削時の固定タブ（Inner/Outerタブ、角度 `Z Angle`、除外範囲）、`Main Spar E-Support`、`F/R Spar Tabs`（位置合わせスパ1/2対応）
  - `CNC`: 3軸スピンドル工具径・板厚・送り速度・回転数・切削方向、ジグ切削設定（Stepdown・マーキング彫刻）、対象選択チェックリスト、**`G2`/`G3` 円弧補間・同一直線統合・原点非経由対応 Gコード（`.gcode`）一括出力**
  - `Foam`: 開始/終了リブと対象（`Plank` / `TE Part`）・切り出し範囲・カーフ・ワイヤー長・開始位置移動（G0/G1）・熱線出力 S値等を指定して **4-Axis Foam CAM** を直接起動
  - `DXF`: 出力レイヤー選択・対象リブ/カーボンリブ/ジグ/バルサ選択チェック・`All in one DXF` オプションによる DXF 一括エクスポート
  - `Export3D`: 出力部品/PBR材質選択（シートプランク・桁穴バルサ・外部DXFパーツ含む）、3Dモデル（`.step`/`.stp`, `.3mf`, `.stl`, `.obj`, `.glb`, `.igs`）エクスポート、**Weight Calculator** 連携起動
  - `外部DXFパーツ`: マウント板などの外部 DXF 断面をリブと平行位置に配置して 2D/3D/重量計算へ統合
- **右パネル（PySide6 2D / 3D CAD ビューポート）**:
  - **Mode**: `2D Preview` / `2D Planform (平面形)`（`DXF/SVG/PNG`書き出し対応）/ `3D Single Model` / `3D Full Wing`
  - **Style**: `Auto (Tab)` / `Standard` / `Tabs & Supports` / `CNC Toolpath`（ジグ刻印テキストを実エンドミル径 `cam_tool_dia` 幅で表示）
  - **背景色 (`BG:` / キー `B`)**: `Dark` / `Gray (CAD)` / `Light (White)` / `Navy` / `Custom...`
  - **個別リブ調整・干渉警告**: リブごとの局所トラス角度上書き（`Angle` + `Set`）、外形干渉時の赤色警告表示
  - **FEA連携**: 選択中リブをそのまま解析へ渡す `Run FEA` ボタン

### 2. Full Wing Assembly Mode（全翼統合・上反角・全翼重量計算）
中央翼（任意）と第1〜N翼の設定 JSON を読み込み、左右対称の全翼形状および総重量を統合評価します（構成例: [preset/full_wing_config.json](preset/full_wing_config.json)）。

- **3種の上反角モード**: `無効 (0° フラット)` / `不連続 (折れ角)` / `連続 (滑らか曲線)`
- **接合ボルト自動締結 & 穴ずれ警告**: スペーサー内径に最も近い ISO メートル規格（M2〜M12）のボルトを自動選定し、`ボルト → ばね座金 → 平座金 → エンドリブ×2 → 平座金 → ロックナット` 構成を 3D 自動配置（頭部形状 `六角ボルト` / `六角穴付き (ISO 4762)`・向き `翼根側` / `翼端側` 切替対応、隣接エンドリブ間の穴位置ずれ・軸傾き・個数不一致を警告表示）
- **マルチビュー**: `前から (Front Y-Z)`、`上から (Top Y-X)`、`3D 全翼モデル`、および接合部・翼端座標サマリーテーブル
- **全翼重量計算 (`重量計算...`)**: Batch Mode と共通の物性値プリセット（`preset/weight.json`）および各翼の `main_spar_weight_g` を用いて、翼別・カテゴリ別・全パーツ詳細重量を算出・CSV 出力
- **エクスポート**: 全翼平面形（`DXF` / `PNG` / `SVG`）、全翼 3D モデル（`GLB` / `3MF` / `STL` / `OBJ`）

### 3. 4-Axis Foam CAM（熱線フォームカッターCAM）
Batch モードから `Plank` または `TE Part` 断面を引き継ぐか DXF ファイルを直接読み込み、4軸熱線カッター用 G コード（`.nc` / `.gcode`）を生成します。

- `Left Tower (XY)` / `Right Tower (AZ)` の 2D CAD ベクタービューと **3D ルールドサーフェス（線織面）プレビュー**
- マウスホイール拡大・ドラッグパン・ダブルクリック全体表示・緑 `✕` エントリー点の直接ドラッグ移動
- `Custom Plank Path`、`Simplify TE (2-DOF)`、回転角 `自動最適化`、`Reverse Direction`、`Smooth Curves`、開始位置移動（`G0` / `G1`）、スピンドル `M3` / `M4 (Dynamic/Laser)`・熱線出力 `S` 値（初期値1000）対応

### 4. Wingtip Fin Gen（翼端フィン／ウイングレット設計）
- **6種のフィン形状**: `Horner Upward`, `Horner Downward`, `Symmetrical`, `Flat / Standard`, `Round Dome`, `Winglet`
- 主翼リファレンス設定（C1連続接続・`Right` / `Left` 翼切替）とインタラクティブ 3D プレビュー（ポップアウト対応）
- **エクスポート**: `STL` / `OBJ` / `GLB` 3Dメッシュ出力、`flow5` 空力解析用ジオメトリテキスト（`.txt`）出力、JSON 設定保存/読込

### 5. Weight Calculator（主翼重量集計）
- 3D形状（リブ・プランク・シートプランク・後縁・コネクタ・斜めコネクタ・接合部スリーブ・後縁バルサ・桁穴バルサ・外部DXFパーツ）の体積／表面積と、3D空間対角線長に基づくストリンガー・Xブレース・両面テープ等の重量を一括計算
- `main_spar_mode`（`固定重量` / `計算` 線密度モード）および翼設定ファイルの `main_spar_weight_g` に対応（Full Wing Mode からも共通仕様で呼び出し可能）
- 物性プリセット JSON 保存/読込（旧プリセット互換）、部品別詳細・カテゴリ別集計・（全翼時）翼別サマリーテーブル、絞り込みフィルター、**CSV エクスポート**

### 6. FEA 強度解析 (`Run FEA` / CalculiX)
選択中のリブに対して `gmsh` による2次要素メッシュ生成（`CPS6` / `S6`）と CalculiX (`ccx`) 静的構造解析・線形座屈解析（`*BUCKLE`）を実行します。

- **荷重入力（2モード切替）**:
  1. `Lift Dist CSV`: 3列 CSV（`x_c, p_upper, p_lower`）を読み込み（サンプル: [lift_distribution_sample.csv](lift_distribution_sample.csv)）。
  2. `Experimental: Airfoil + Airspeed (Cp Auto-Gen)`: リブの混合翼型・迎角（AoA）・機速 $V$・空気密度 $\rho$・荷重倍数 $n_z$・リブ負担幅スケール・ねじり下げ差し引きから **XFOIL**（または **Hess-Smith パネル法**）で $C_p(x/c)$ を算出し、翼型外向き法線投影により FEA 荷重へ変換。
- **解析タイプ & 構造モデル化オプション**:
  - **静的解析 / 線形座屈解析**: 面内座屈および 3D シェル座屈モード（固有値・モード切替・2.5D 表示）に対応
  - **弾性スパー接着層 (`Spar Adhesive Layer`)**: 主桁・後桁周縁を `SPRING1` 弾性接着層で支持し、境界特異応力を回避してせん断応力を評価
  - **Stringers / Planking (D-Tube Skin) / Rib Caps (`T3D2` Strip Skin)** の剛性・応力寄与オン/オフ
- **可視化**: PySide6 高速 `QPainter` 結果ビューアで変形倍率、許容応力カラー固定、超過点マーカー、主桁／後桁接着面せん断応力・反力矢印、座屈モードを表示

---

## 詳細ドキュメント・関連スクリプト

- ユーザーマニュアル: [manual.tex](manual.tex) / [manual.pdf](manual.pdf)
- リリースノート: [RELEASE_NOTES.md](RELEASE_NOTES.md)
- 独立ユーティリティ: [foam_nester.py](foam_nester.py)（既存の4軸Gコードネスティングツール）
