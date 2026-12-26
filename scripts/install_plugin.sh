#!/usr/bin/env bash
# Install VoxVault Obsidian Bridge plugin into one or more Obsidian Vaults.
# Usage: ./scripts/install_plugin.sh [--rebuild] "/path/to/Vault1" ["/path/to/Vault2" ...]

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
PLUGIN_SRC="$REPO_DIR/obsidian-plugin"

REBUILD=0
VAULTS=()

while [[ $# -gt 0 ]]; do
  case "$1" in
    --rebuild) REBUILD=1; shift ;;
    -h|--help)
      echo "Usage: $0 [--rebuild] \"/path/to/Obsidian Vault\" [\"/path/to/Vault2\" ...]"
      exit 0 ;;
    *) VAULTS+=("$1"); shift ;;
  esac
done

if [[ ${#VAULTS[@]} -eq 0 ]]; then
  echo "Error: Please pass at least one Obsidian Vault path." >&2
  echo "Example: $0 \"\$HOME/Documents/Obsidian Vault\"" >&2
  exit 1
fi

if [[ "$REBUILD" -eq 1 || ! -f "$PLUGIN_SRC/main.js" ]]; then
  command -v npm >/dev/null 2>&1 || { echo "Error: npm is required to build obsidian-plugin/main.js" >&2; exit 1; }
  echo "[VoxVault] Building Obsidian plugin..."
  (cd "$PLUGIN_SRC" && npm install && npm run build)
fi

for vault in "${VAULTS[@]}"; do
  if [[ ! -d "$vault" ]]; then
    echo "[WARN] Vault directory not found, skipping: $vault"
    continue
  fi
  dest="$vault/.obsidian/plugins/voxvault-bridge"
  mkdir -p "$dest"
  cp "$PLUGIN_SRC/main.js" "$PLUGIN_SRC/manifest.json" "$PLUGIN_SRC/styles.css" "$dest/"
  echo "[ OK ] Installed VoxVault plugin -> $dest"
done

echo ""
echo "Done! In Obsidian, open Settings -> Community Plugins -> enable 'VoxVault Local ASR Bridge'."
echo "(If updating an existing installation, run Cmd+P -> 'Reload app without saving'.)"
