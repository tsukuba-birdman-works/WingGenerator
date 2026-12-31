#!/usr/bin/env bash
set -euo pipefail

VER="${1:-2.0.0}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PKG_NAME="WingGenerator-${VER}-linux-x64"
STAGE_DIR="${ROOT_DIR}/dist/${PKG_NAME}"
OUT_TAR="${ROOT_DIR}/dist/${PKG_NAME}.tar.gz"

if [[ ! -x "${ROOT_DIR}/cpp/build/bin/winggen_app" ]]; then
    echo "Error: ${ROOT_DIR}/cpp/build/bin/winggen_app not found. Build Release first." >&2
    exit 1
fi

rm -rf "${STAGE_DIR}"
mkdir -p "${STAGE_DIR}/lib"

cp "${ROOT_DIR}/cpp/build/bin/winggen_app" "${STAGE_DIR}/"
cp "${ROOT_DIR}/cpp/build/bin/winggen_viewer" "${STAGE_DIR}/"
cp "${ROOT_DIR}/cpp/build/lib/libwinggen_core.so" "${STAGE_DIR}/lib/"
strip --strip-unneeded "${STAGE_DIR}/winggen_app" "${STAGE_DIR}/winggen_viewer" "${STAGE_DIR}/lib/libwinggen_core.so" 2>/dev/null || true

[[ -d "${ROOT_DIR}/preset" ]] && cp -r "${ROOT_DIR}/preset" "${STAGE_DIR}/"
[[ -d "${ROOT_DIR}/airfoils" ]] && cp -r "${ROOT_DIR}/airfoils" "${STAGE_DIR}/"
[[ -f "${ROOT_DIR}/default_params.json" ]] && cp "${ROOT_DIR}/default_params.json" "${STAGE_DIR}/"
[[ -f "${ROOT_DIR}/default_fea_params.json" ]] && cp "${ROOT_DIR}/default_fea_params.json" "${STAGE_DIR}/"
[[ -f "${ROOT_DIR}/RELEASE_NOTES.md" ]] && cp "${ROOT_DIR}/RELEASE_NOTES.md" "${STAGE_DIR}/"
[[ -f "${ROOT_DIR}/cpp/app/resources/winggen_icon.png" ]] && cp "${ROOT_DIR}/cpp/app/resources/winggen_icon.png" "${STAGE_DIR}/"

cat << 'EOF' > "${STAGE_DIR}/WingGenerator.desktop"
[Desktop Entry]
Type=Application
Name=WingGenerator 2.0
Comment=Human Powered Aircraft Wing CAD/CAM Suite
Exec=./run.sh
Icon=winggen_icon.png
Terminal=false
Categories=Graphics;Engineering;
EOF

cat << 'EOF' > "${STAGE_DIR}/run.sh"
#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${DIR}"
export LD_LIBRARY_PATH="${DIR}/lib${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}"
exec "${DIR}/winggen_app" "$@"
EOF
chmod +x "${STAGE_DIR}/run.sh"

tar -czf "${OUT_TAR}" -C "${ROOT_DIR}/dist" "${PKG_NAME}"
echo "Packaged: ${OUT_TAR} ($(du -h "${OUT_TAR}" | cut -f1))"
