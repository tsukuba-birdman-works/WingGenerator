# WingGenerator - 外部ソルバー配置フォルダ (External Solvers)

このフォルダ（`tools/`）は、Windows / macOS / Linux 環境において
PATH の設定なしに外部ソルバーを実行するための配置場所です。

## 配置可能なバイナリ:
1. **CalculiX (`ccx`)** [FEA 構造解析]:
   - Windows: `ccx.exe` (および必要な `.dll` ファイル)
   - macOS / Linux: `ccx` (実行権限 `chmod +x ccx` を付与)

2. **XFOIL (`xfoil`)** [空力 粘性境界層解析]:
   - Windows: `xfoil.exe`
   - macOS / Linux: `xfoil` (実行権限 `chmod +x xfoil` を付与)

※ このフォルダ内のバイナリは起動時および解析時に自動検出・最優先で利用されます。
