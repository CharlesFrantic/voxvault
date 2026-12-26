#!/usr/bin/env bash
# Cleanly uninstall VoxVault LaunchAgents and runtime binaries.
# Usage: ./scripts/uninstall.sh [--purge]

set -euo pipefail

PURGE=0
if [[ "${1:-}" == "--purge" ]]; then
  PURGE=1
fi

echo "[VoxVault] Stopping daemon if idle..."
"$HOME/.local/bin/voxvault" down 2>/dev/null || true

for name in com.voxvault.daemon com.voxvault.lexicon; do
  launchctl bootout "gui/$(id -u)/$name" 2>/dev/null || true
  rm -f "$HOME/Library/LaunchAgents/${name}.plist"
done

rm -f "$HOME/.local/bin/voxvault"

if [[ "$PURGE" -eq 1 ]]; then
  echo "[VoxVault] Purging $HOME/.voxvault (including venv, models, logs, sessions, glossaries)..."
  rm -rf "$HOME/.voxvault"
else
  echo "[VoxVault] Removing venv and binaries (keeping ~/.voxvault configs, glossaries & sessions)..."
  rm -rf "$HOME/.voxvault/venv" "$HOME/.voxvault/bin"
  echo "Tip: Pass --purge to also remove ~/.voxvault configs, models, and session archives."
fi

echo "✅ VoxVault uninstalled cleanly."
