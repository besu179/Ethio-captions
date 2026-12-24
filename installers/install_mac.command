#!/bin/bash
set -euo pipefail

echo "=== EthioCaptions Installer (macOS) ==="
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
EXT_DEST="$HOME/Library/Application Support/Adobe/CEP/extensions/EthioCaptions"
FONTS_DEST="$HOME/Library/Fonts"
STYLES_DEST="$HOME/Documents/Adobe/Common/Assets/Text Styles"

# 1. Enable unsigned CEP panels for Premiere Pro 2022-2026+
echo "[1/4] Enabling Adobe CEP PlayerDebugMode (CSXS 11, 12, 13)..."
defaults write com.adobe.CSXS.11 PlayerDebugMode 1
defaults write com.adobe.CSXS.12 PlayerDebugMode 1
defaults write com.adobe.CSXS.13 PlayerDebugMode 1
killall cfprefsd 2>/dev/null || true

# 2. Install bundled fonts
echo "[2/4] Installing bundled Ethiopic/Qubee fonts (if present)..."
FONTS_SRC="$SCRIPT_DIR/assets/fonts"
[ -d "$FONTS_SRC" ] || FONTS_SRC="$SCRIPT_DIR/../assets/fonts"
if [ -d "$FONTS_SRC" ]; then
  mkdir -p "$FONTS_DEST"
  for f in "$FONTS_SRC"/*.ttf "$FONTS_SRC"/*.otf; do
    [ -e "$f" ] || continue
    cp -f "$f" "$FONTS_DEST/"
    echo "  Installed font: $(basename "$f")"
  done
fi

# 3. Install Premiere Pro Text Style (.prtextstyle) preset if present
echo "[3/4] Installing Premiere Pro caption text style (if present)..."
STYLES_SRC="$SCRIPT_DIR/assets/styles"
[ -d "$STYLES_SRC" ] || STYLES_SRC="$SCRIPT_DIR/../assets/styles"
if [ -d "$STYLES_SRC" ]; then
  mkdir -p "$STYLES_DEST"
  for s in "$STYLES_SRC"/*.prtextstyle; do
    [ -e "$s" ] || continue
    cp -f "$s" "$STYLES_DEST/"
    echo "  Installed text style: $(basename "$s")"
  done
fi

# 4. Install CEP extension
echo "[4/4] Installing Premiere Pro CEP extension..."
EXT_SRC="$SCRIPT_DIR/premiere-cep"
[ -d "$EXT_SRC" ] || EXT_SRC="$SCRIPT_DIR/../plugins/premiere-cep"
mkdir -p "$(dirname "$EXT_DEST")"
rm -rf "$EXT_DEST"

if [ "${1:-}" = "--dev" ]; then
  ln -s "$EXT_SRC" "$EXT_DEST"
  echo "  Linked dev extension -> $EXT_SRC"
else
  cp -R "$EXT_SRC" "$EXT_DEST"
  xattr -dr com.apple.quarantine "$EXT_DEST" 2>/dev/null || true
  if [ -f "$EXT_DEST/backend/ethiocaptions-backend" ]; then
    chmod +x "$EXT_DEST/backend/ethiocaptions-backend"
  fi
  if [ -f "$EXT_DEST/backend/bin/ffmpeg" ]; then
    chmod +x "$EXT_DEST/backend/bin/ffmpeg" "$EXT_DEST/backend/bin/ffprobe"
  fi
  echo "  Copied extension -> $EXT_DEST"
fi

echo ""
echo "Done! Restart Adobe Premiere Pro and open: Window > Extensions > EthioCaptions"
