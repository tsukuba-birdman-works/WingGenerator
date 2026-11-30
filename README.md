# WingGenerator (Ver.1.2.3)

TBW機・人力飛行機・UAV向けの **翼二次構造設計・加工データ生成・重量積算・強度解析** を統合した PySide6 CAD/CAM デスクトップアプリケーションです。

---

## 動作要件 (Requirements)

### Python パッケージ
- Python 3.10 以降推奨
- 必須ライブラリ: `PySide6`, `numpy`, `scipy`, `shapely`, `ezdxf`
- 拡張機能用: `trimesh` (3Dモデル出力), `gmsh` (FEAメッシュ生成), `matplotlib`

```bash
pip install PySide6 numpy scipy shapely ezdxf trimesh gmsh matplotlib
```

※ 起動時に依存環境チェックが自動実行されます。`python3 main.py --check-deps` で手動診断も可能です。

### 外部ツール（使用する機能に応じて導入）
プロジェクト直下の `tools/` フォルダに実行ファイル（バイナリ / `.exe`）を配置するだけで、PATH 設定不要で自動認識されます。
- **CalculiX (`ccx`)** — FEA 強度解析の実行に使用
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

各サブツールの単体ランチャーも用意されています：

| ツール | 起動コマンド |
| :--- | :--- |
| Batch Wing Mode (翼全体一括設計) | `python3 run_batch_pyside.py` |
| 4-Axis Foam CAM (熱線フォーム加工) | `python3 run_foam_pyside.py [Root.dxf Tip.dxf \| config.json]` |
| Wingtip Fin Gen (翼端フィン設計) | `python3 run_fin_pyside.py` |
| Weight Calculator (重量集計) | `python3 run_weight_pyside.py [preset.json]` |

---

## 主なモード・機能

### 1. Batch Wing Mode（翼全体のリブ設計・CAD/CAM一括出力）
翼根・翼端の翼型（`.dat`）と翼幅方向レイアウトから全リブ・各種構造材をパラメトリック生成します。

- **左パネル（11タブ構成）**:
  - `翼全体`: 翼名、半スパン、接合部長、リブ区間長、右左翼、取り付け迎角、翼根/翼端翼型・弦長・主桁位置・ねじり下げ角、前縁補完、`Generate Positions`
  - `桁`: 主桁（翼根/翼端 テーパー外径対応: 水平外径 `dh_root`/`tip`、垂直外径 `dv_root`/`tip`、接合部線形補外、内径）、フロントスパ、リアスパ（途中打ち切り・主桁接続位置指定対応）、翼根/翼端ボルト穴＋スペーサー
  - `プランク・後縁`: プランク範囲/切り出し範囲/厚み、後縁カット・オーバーラップ・カーボンキャップ、後縁バルサ、ストリンガー（A〜E、プランク一体化／DXF断面指定対応）
  - `リブ`: 肉抜きトラス数・梁厚み・各種マージン・フィレット・個別縮小率（カンマ区切り）、翼根/翼端カーボンリブ（Inner/Outer、範囲指定%・トラス穴包含対応）、リブキャップ（RC1/RC2）
  - `Xブレース・コネクタ`: Xブレース範囲 A/B/C（`自動設定`対応）・主桁オフセット、接合部スリーブ（`Foam+Cap` / `Carbon Cylinder`）、斜めコネクタ、V/Y形状コネクタ
  - `ジグ`: 組み立て治具の配置 Y 位置・ベース高さ/厚み・壁厚・ピラー角・スロット寸法
  - `Tabs & Supports`: スピンドルCNC切削時の固定タブ（Inner/Outerタブ、角度 `Z Angle`、除外範囲）、`Main Spar E-Support`、`F/R Spar Tabs`
  - `CNC`: 3軸スピンドル工具径・板厚・送り速度・回転数・切削方向（`Conventional` / `Climb`）、ツール設定 JSON の読込/保存、対象選択チェックリスト、Gコード（`.gcode`）一括出力
  - `Foam`: 開始/終了リブと対象（`Plank` / `TE Part`）・カーフ・ワイヤー長・開始位置移動（G0/G1）・熱線出力 S値（初期値1000）等を指定して **4-Axis Foam CAM** を直接起動
  - `DXF`: 出力レイヤー選択・対象リブ/治具チェックリスト・`All in one DXF` オプションによる DXF 一括エクスポート
  - `Export3D`: 出力部品/PBR材質選択、3Dモデル（`.glb` / `.obj`）エクスポート、および **Weight Calculator** 連携起動
- **右パネル（PySide6 2D / 3D CAD ビューポート）**:
  - **Mode**: `2D Preview` / `2D Planform (平面形)` / `3D Single Model` / `3D Full Wing`（パーツ表示 `Ribs` / `Spars` / `Skins` 切替）
  - **Style**: `Auto (Tab)` / `Standard` / `Tabs & Supports` / `CNC Toolpath`（3D時は色分け・実機マテリアル・グレー・ワイヤーフレームの4種）
  - **背景色 (`BG:` / キー `B`)**: `Dark` / `Gray (CAD)` / `Light (White)` / `Navy` / `Custom...`（黒いカーボン材を見やすく確認可能）
  - **個別リブ調整・干渉警告**: リブごとの局所トラス角度上書き（`Angle` + `Set`）、外形干渉時の赤色警告表示
  - **FEA連携**: 選択中リブをそのまま解析へ渡す `Run FEA` ボタン

### 2. 4-Axis Foam CAM（熱線フォームカッターCAM）
Batch モードから `Plank` または `TE Part` 断面を引き継ぐか DXF ファイルを直接読み込み、4軸熱線カッター用 G コード（`.nc` / `.gcode`）を生成します。

- `Left Tower (XY)` / `Right Tower (AZ)` の 2D CAD ベクタービューと **3D ルールドサーフェス（線織面）プレビュー**
- マウスホイール拡大・右/中ドラッグパン・ダブルクリック全体表示・緑 `✕` エントリー点の直接ドラッグ移動
- `Custom Plank Path`（プランク専用パス）、`Simplify TE (2-DOF)`（後縁材中心断面 2軸簡略化 ON/OFF → OFF で 4-DOF テーパーカット）、回転角 `自動最適化`、`Reverse Direction`、`Smooth Curves`、開始位置移動（`G0 早送り` / `G1 直線移動`＋送り速度）、スピンドル `M3` / `M4 (Dynamic/Laser)`・熱線出力 `S` 値（初期値1000）対応

### 3. Wingtip Fin Gen（翼端フィン／ウイングレット設計）
- **6種のフィン形状**: `Horner Upward`, `Horner Downward`, `Symmetrical`, `Flat / Standard`, `Round Dome`, `Winglet`
- 主翼リファレンス設定（C1連続接続・`Right` / `Left` 翼切替）とインタラクティブ 3D プレビュー（ポップアウト対応）
- **エクスポート**: `STL` / `OBJ` / `GLB` 3Dメッシュ出力、`flow5` 空力解析用ジオメトリテキスト（`.txt`）出力、JSON 設定保存/読込

### 4. Weight Calculator（主翼重量集計）
- 3D形状（リブ・プランク・後縁・コネクタ・斜めコネクタ・接合部スリーブ・後縁バルサ）の体積／表面積と、3D空間対角線長に基づくストリンガー・Xブレース・両面テープ等の重量を一括計算
- `main_spar_mode`（`固定重量` / `計算` 線密度モード）対応
- 物性プリセット JSON 保存/読込（旧プリセット互換）、部品別詳細・カテゴリ別集計テーブル、絞り込みフィルター、**CSV エクスポート**

### 5. FEA 強度解析 (`Run FEA` / CalculiX)
選択中のリブに対して `gmsh` による 2D メッシュ生成と CalculiX (`ccx`) 静的構造解析を実行します。

- **荷重入力（2モード切替）**:
  1. `Lift Dist CSV`: 3列 CSV（`x_c, p_upper, p_lower`: 無次元翼弦位置 `0.0〜1.0` と上下面の分布圧力 [MPa相当]）を読み込み。サンプルは [lift_distribution_sample.csv](lift_distribution_sample.csv) を参照。
  2. `Experimental: Airfoil + Airspeed (Cp Auto-Gen)`: リブの混合翼型・迎角（AoA）・機速 $V$・空気密度 $\rho$・荷重倍数 $n_z$・リブ負担幅スケール（`Rib Spacing / Rib Thickness`）・ねじり下げ差し引きから **XFOIL**（または **Hess-Smith パネル法**）で $C_p(x/c)$ を算出し FEA 荷重へ変換。`Preview Cp` ダイアログでの $C_p$ グラフ/翼型確認や CSV 保存が可能。
- **構造モデル化オプション**:
  - **Stringers**: 梁モデルに基づく弾性ばね支持（`Span L`, `Pos a`, `Stringer E`）
  - **Planking (D-Tube Skin)**: プランク領域の 2D 平面応力要素（`Plank E`, `Rib Spacing`）
  - **Rib Caps (Strip Skin)**: リブキャップ外周沿いの `T3D2` 軸力要素寄与（`Cap E`, `Thick`, `Width`）および最大軸応力表示
- **可視化**: PySide6 高速 `QPainter` 結果ビューアで変形倍率（`Auto (15%)`, `1x (True)`〜`50x`）、許容応力カラー固定、超過点マーカー、主桁／後桁接着面せん断応力・反力矢印を表示

---

## 詳細ドキュメント・関連スクリプト

- ユーザーマニュアル: [manual.tex](manual.tex) / [manual.pdf](manual.pdf)
- 独立ユーティリティ: [foam_nester.py](foam_nester.py)（既存の4軸Gコードネスティングツール）
