# WingGenerator C++ Core (`winggen_core`)

現行 Python 版の主開発環境を維持しながら段階的に C++20 へ移行するためのネイティブコアライブラリです。
共有ライブラリ（`libwinggen_core.so` / `winggen_core.dll`）がビルドされていれば Python 側（`core/cpp_bridge.py`）が自動的に高速 C++ バックエンドを使用し、未ビルド環境では従来の Python / Blender 実装へ透過的にフォールバックします。

## 現在の実装モジュール
- **Phase 1**: `Manifold` (v3.5.5) による多様体保証・超高速 3D メッシュ差集合（`wg_mesh_difference`）— Blender 外部プロセス不要化
- **Phase 2**: `Clipper2` (v1.5.4) による整数演算ベース・OS 非依存 2D ポリゴン演算＆オフセット（`wg_poly2d_boolean`, `wg_poly2d_offset`）— Windows/Ubuntu 間の GEOS 差異を解消
- **Phase 3A**: C++20 3D Zバッファラスタライザ（`wg_rasterize_3d`）— 外部 OpenGL 依存なしで埋込 3D プレビューを大幅高速化＆Blinn-Phong スペキュラ強化
- **Phase 3B**: ネイティブ C++20 OpenGL 3.3 GPU ビューア（`winggen_viewer` — GLFW 3.4 + tinygltf + 4× MSAA + GPU VBO/VAO）。CLI から `.glb` / `.wgscene` を直接開くか、Full Wing Mode の **GPU 3D** ボタンから 1 クリック起動可能（`-DWINGGEN_BUILD_VIEWER=OFF` で無効化可）
- **Phase 4a/4b**: プロジェクト JSON ローダ（`nlohmann/json`）＋翼型 `.dat`・前縁 3 次スプライン補間・プランク・ストリンガ溝（キャップ幅対応）・リブキャップ・後縁キャップ・後縁バルサ・後縁カット・桁/ボルト穴・トラス肉抜き（相似縮小・フィレット・タブ）・Xブレース／斜め桁穴の C++20 完全 2D リブ幾何コア（`geom2d`, `project`, `rib_engine`）
- **Phase 4c**: Python 依存ゼロのスタンドアロン C++20 GUI アプリ試作版（`winggen_app` — Dear ImGui v1.91.8 + GLFW 3.4 + OpenGL 3.3、1.2 MB バイナリ）。`preset/*.json` の読込・2D リブ CAD ビュー・リアルタイムパラメータ編集・DXF/STL/3D GLB 出力に対応
- **Phase 5a**: ネイティブ C++20 DXF 出力（AutoCAD R2000 `LWPOLYLINE`・レイヤー別出力、`export_dxf`）＋ `Manifold::Extrude` による多様体保証 3D リブ／翼アセンブリ構築・バイナリ STL / glTF 2.0 `.glb` 出力（`export_3d`）
- **Phase 5b**: `winggen_app` 内に OpenGL 3.3 FBO 3D GPU ビューポートを統合（`2D Rib CAD` / `3D Wing GPU` タブ切替、1.2 MB 単一実行ファイルで 2D リアルタイム編集→即座に 3D GPU 確認・DXF/STL/GLB 出力まで完結）
- **Phase 6A**: 全 405 キーのロスレス JSON 読込/保存 (`ParamStore` / `ParamSchema`)・日本語フォント自動読込・ネイティブ OS ファイルダイアログ (`file_dialog`)・トップメニューバー (`ファイル / 出力 / 表示`) を `winggen_app` へ統合
- **Phase 6B**: `batch_mode` の全カテゴリタブ UI（`翼全体 / 桁 / プランク / ストリンガ / リブ / Xブレース / ジグ・出力`、段付きプランク＆ストリンガ A–E / L1–L6 テーブル）、クリック切替リブ一覧パネル、および **2D 平面図ビュー (Planform)** を統合（1.4 MB 単一ネイティブ実行ファイル）
- **Phase 6C**: 共通材質 PBR/密度テーブル (`materials`)、カーボンリブ・桁穴バルサ・コネクタ (Y/V)・接合スリーブ・Xブレースワイヤー・斜め桁・リブ/後縁/ストリンガキャップ・Export3D 19部品 ON/OFF トグルを C++20 3D ビルダーへ完全実装（`preset/27_1.json` 151 パーツを 184 ms で構築・GLB 出力）
- **Phase 6D**: CNC 刻印用ストロークフォント (`stroke_font`)、ジグ生成エンジン (`jig_engine` — 分割ジグ＋一体ジグ両対応・ベースプレート 42 穴・ジグ足 2 枚・F/M/R/TE 支持部・刻印)、All-in-One シート配置 DXF 出力、`winggen_app` 内の **2D ジグ (Jig) プレビュータブ** を実装
- **Phase 6E**: 3 軸 CNC CAM G-code 生成 (`cam_engine` — ツール径補正・トラスタブ・ステップダウン・ジグ刻印＆ボルト穴加工) および 4 軸熱線フォームカッター XYUV G-code 生成 (`foam_engine` — カーフ補正・ワイヤータワー線形投影) を実装し、`winggen_app` の `出力` メニューへ統合
- **Phase 6F (v1.0.0)**: 重量・重心推定 (`weight_engine`)、多段対称全翼 3D アセンブリ (`full_wing_engine` — 上反角・左右ミラー)、`winggen_app` の **重量・諸元タブ**、および Linux/Windows 自動ビルド CI (`.github/workflows/build_cpp.yml`) を完備

## ビルド手順

### Linux (Ubuntu)
```bash
cmake -S cpp -B cpp/build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build cpp/build
./cpp/build/bin/test_boolean
./cpp/build/bin/test_poly2d
```

### Windows (Visual Studio / MSVC)
```powershell
cmake -S cpp -B cpp/build -DCMAKE_BUILD_TYPE=Release
cmake --build cpp/build --config Release
.\cpp\build\bin\Release\test_boolean.exe
```

ビルドされた共有ライブラリは `cpp/build/lib/` に出力され、Python アプリ起動時に自動検出されます。
