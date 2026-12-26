#!/usr/bin/env bash
# ==============================================================================
# VoxVault v3.1 — One-Click macOS (Apple Silicon) Installer
#
# Supports both remote curl-pipe install and local cloned repo install:
#   curl -fsSL https://raw.githubusercontent.com/CharlesFrantic/voxvault/main/scripts/install.sh | bash
#   ./scripts/install.sh [--mirror] [--vault "/path/to/Vault"] [--corpus "/path/to/Docs"]
# ==============================================================================

set -euo pipefail

VOXVAULT_REPO_URL="${VOXVAULT_REPO_URL:-https://github.com/CharlesFrantic/voxvault.git}"
VOXVAULT_HOME="$HOME/.voxvault"
LOCAL_BIN="$HOME/.local/bin"

USE_MIRROR=0
SKIP_MODELS=0
VAULT_PATHS=()
CORPUS_PATH=""
REPO_DIR=""

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
BOLD='\033[1m'
NC='\033[0m'

info()  { echo -e "${BLUE}[VoxVault]${NC} $*"; }
ok()    { echo -e "${GREEN}[  OK  ]${NC} $*"; }
warn()  { echo -e "${YELLOW}[ WARN ]${NC} $*"; }
fail()  { echo -e "${RED}[ FAIL ]${NC} $*" >&2; exit 1; }

usage() {
  cat <<'EOF'
VoxVault v3.1 — One-Click Installer for Apple Silicon macOS

Usage:
  ./scripts/install.sh [OPTIONS]

Options:
  --mirror                  Use China mirrors (Tsinghua PyPI + hf-mirror.com)
  --vault <PATH>            Install Obsidian plugin into this Vault (repeatable)
  --corpus <PATH>           Set default local folder for adaptive glossary scanning
  --skip-models             Skip downloading MLX/ONNX models (download later on first run)
  -h, --help                Show this help message

Examples:
  ./scripts/install.sh --vault "$HOME/Documents/Obsidian Vault"
  ./scripts/install.sh --mirror --vault "$HOME/Notes" --corpus "$HOME/CourseNotes"
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --mirror) USE_MIRROR=1; shift ;;
    --skip-models) SKIP_MODELS=1; shift ;;
    --vault)
      [[ $# -ge 2 ]] || fail "--vault requires a path argument"
      VAULT_PATHS+=("$2"); shift 2 ;;
    --corpus)
      [[ $# -ge 2 ]] || fail "--corpus requires a path argument"
      CORPUS_PATH="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) fail "Unknown option: $1 (use --help for usage)" ;;
  esac
done

echo -e "${BOLD}==============================================================${NC}"
echo -e "${BOLD}  VoxVault v3.1 — Zero-Idle Local AI Transcription for Obsidian${NC}"
echo -e "${BOLD}==============================================================${NC}"

# 1. Platform & architecture checks
[[ "$(uname -s)" == "Darwin" ]] || fail "VoxVault requires macOS (Apple Silicon)."
[[ "$(uname -m)" == "arm64" ]] || fail "VoxVault MLX models require Apple Silicon (M1/M2/M3/M4 arm64)."

MACOS_VER="$(sw_vers -productVersion)"
info "Detected macOS ${MACOS_VER} ($(uname -m))"

# 2. Locate or clone repository
SCRIPT_DIR=""
if [[ -n "${BASH_SOURCE[0]:-}" && -f "${BASH_SOURCE[0]}" ]]; then
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi

if [[ -n "$SCRIPT_DIR" && -f "$SCRIPT_DIR/../daemon/pyproject.toml" ]]; then
  REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
  ok "Using local repository: $REPO_DIR"
else
  command -v git >/dev/null 2>&1 || fail "git is required. Install Xcode CLT via: xcode-select --install"
  REPO_DIR="$VOXVAULT_HOME/src"
  mkdir -p "$VOXVAULT_HOME"
  if [[ -d "$REPO_DIR/.git" ]]; then
    info "Updating existing repository at $REPO_DIR..."
    git -C "$REPO_DIR" pull --ff-only || warn "git pull skipped; continuing with existing checkout"
  else
    info "Cloning VoxVault into $REPO_DIR..."
    git clone --depth 1 "$VOXVAULT_REPO_URL" "$REPO_DIR"
  fi
  ok "Repository ready at $REPO_DIR"
fi

# 3. Discover Python 3.11+ (prefers 3.12)
find_python() {
  local candidates=(
    "python3.12"
    "/opt/homebrew/bin/python3.12"
    "/usr/local/bin/python3.12"
    "/opt/anaconda3/bin/python3.12"
    "$HOME/.pyenv/shims/python3.12"
    "python3.11"
    "/opt/homebrew/bin/python3.11"
    "python3.13"
    "/opt/homebrew/bin/python3.13"
    "python3"
  )
  for py in "${candidates[@]}"; do
    if command -v "$py" >/dev/null 2>&1; then
      local ver
      ver="$("$py" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")' 2>/dev/null || echo "0.0")"
      local major="${ver%%.*}"
      local minor="${ver##*.}"
      if [[ "$major" -eq 3 && "$minor" -ge 11 ]]; then
        command -v "$py"
        return 0
      fi
    fi
  done
  return 1
}

PYTHON_BIN="$(find_python || true)"
[[ -n "$PYTHON_BIN" ]] || fail "Python 3.11+ (recommended 3.12) not found. Install via: brew install python@3.12"
ok "Using Python: $PYTHON_BIN ($("$PYTHON_BIN" --version))"

command -v swiftc >/dev/null 2>&1 || fail "swiftc not found. Run: xcode-select --install"

# 4. Prepare ~/.voxvault runtime directories
mkdir -p "$VOXVAULT_HOME"/{bin,logs,sessions,models,reports} "$LOCAL_BIN"

# 5. Create isolated Python venv & install daemon
info "Creating isolated Python venv at $VOXVAULT_HOME/venv..."
if [[ ! -x "$VOXVAULT_HOME/venv/bin/python" ]]; then
  "$PYTHON_BIN" -m venv "$VOXVAULT_HOME/venv"
fi

PIP_ARGS=()
if [[ "$USE_MIRROR" -eq 1 ]]; then
  PIP_ARGS=(-i https://pypi.tuna.tsinghua.edu.cn/simple)
  info "Mirror mode enabled: Tsinghua PyPI + hf-mirror.com"
fi

"$VOXVAULT_HOME/venv/bin/pip" install --upgrade pip "${PIP_ARGS[@]}" >/dev/null
info "Installing VoxVault Python dependencies (MLX, FastAPI, ONNX, etc.)..."
"$VOXVAULT_HOME/venv/bin/pip" install "${PIP_ARGS[@]}" -e "$REPO_DIR/daemon"
ln -sf "$VOXVAULT_HOME/venv/bin/voxvault" "$LOCAL_BIN/voxvault"
cp "$REPO_DIR/menubar-sentinel/sentinel.py" "$VOXVAULT_HOME/bin/sentinel.py"
chmod +x "$VOXVAULT_HOME/bin/sentinel.py"
ok "Daemon & CLI installed (~/.local/bin/voxvault)"

# 6. Compile native Swift Core Audio Process Tap binary
info "Compiling native macOS Core Audio system-audio tap helper..."
SWIFTC_CACHE="$(mktemp -d)"
trap 'rm -rf "$SWIFTC_CACHE"' EXIT
swiftc -O -module-cache-path "$SWIFTC_CACHE" \
  "$REPO_DIR/audio-tap-helper/main.swift" \
  -framework CoreAudio -framework Foundation \
  -Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker "$REPO_DIR/audio-tap-helper/Info.plist" \
  -o "$VOXVAULT_HOME/bin/voxvault-audio-tap"
chmod +x "$VOXVAULT_HOME/bin/voxvault-audio-tap"
ok "Compiled native audio tap: $VOXVAULT_HOME/bin/voxvault-audio-tap"

# 7. Seed user configs (never overwrite existing customized configs)
if [[ ! -f "$VOXVAULT_HOME/config.yaml" ]]; then
  cp "$REPO_DIR/configs/config.yaml.template" "$VOXVAULT_HOME/config.yaml"
  if [[ -n "$CORPUS_PATH" ]]; then
    "$VOXVAULT_HOME/venv/bin/python" - "$VOXVAULT_HOME/config.yaml" "$CORPUS_PATH" <<'PY'
import sys, yaml
cfg_path, corpus = sys.argv[1], sys.argv[2]
with open(cfg_path, "r", encoding="utf-8") as f:
    data = yaml.safe_load(f)
data.setdefault("lexicon_forge", {})["corpus_roots"] = [corpus]
with open(cfg_path, "w", encoding="utf-8") as f:
    yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)
PY
  fi
  ok "Created default config: $VOXVAULT_HOME/config.yaml"
else
  warn "Keeping existing $VOXVAULT_HOME/config.yaml"
fi

if [[ ! -f "$VOXVAULT_HOME/glossary_pinned.yaml" ]]; then
  cp "$REPO_DIR/configs/glossary_pinned.yaml.template" "$VOXVAULT_HOME/glossary_pinned.yaml"
  ok "Created pinned glossary seed: $VOXVAULT_HOME/glossary_pinned.yaml"
else
  warn "Keeping existing $VOXVAULT_HOME/glossary_pinned.yaml"
fi

# 8. Download ONNX + MLX local models
if [[ "$SKIP_MODELS" -eq 0 ]]; then
  info "Downloading lightweight ONNX models (Silero-VAD 2.1MB + CAM++ 27MB)..."
  if [[ ! -f "$VOXVAULT_HOME/models/silero_vad.onnx" ]]; then
    curl -fL --retry 3 \
      "https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/silero_vad.onnx" \
      -o "$VOXVAULT_HOME/models/silero_vad.onnx"
  fi
  if [[ ! -f "$VOXVAULT_HOME/models/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx" ]]; then
    curl -fL --retry 3 \
      "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx" \
      -o "$VOXVAULT_HOME/models/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx"
  fi
  ok "ONNX models ready"

  info "Downloading local MLX models (~6.6 GB total: Qwen3-ASR-1.7B-6bit + Qwen3-8B-4bit)..."
  HF_ENV=(HF_HUB_OFFLINE=0 TRANSFORMERS_OFFLINE=0)
  if [[ "$USE_MIRROR" -eq 1 ]]; then
    HF_ENV+=(HF_ENDPOINT=https://hf-mirror.com)
  fi
  env "${HF_ENV[@]}" "$VOXVAULT_HOME/venv/bin/python" -c '
from mlx_audio.stt import load as stt_load
from mlx_lm import load as lm_load
print(" -> Caching mlx-community/Qwen3-ASR-1.7B-6bit ...")
stt_load("mlx-community/Qwen3-ASR-1.7B-6bit")
print(" -> Caching mlx-community/Qwen3-8B-4bit ...")
lm_load("mlx-community/Qwen3-8B-4bit")
print(" -> All local MLX models cached!")
'
  ok "Local MLX models cached for 100% offline execution"
else
  warn "Skipped model downloads (--skip-models). Run installer again without --skip-models before offline use."
fi

# 9. Render & bootstrap on-demand zero-idle LaunchAgents
info "Registering zero-idle macOS LaunchAgents (RunAtLoad=false, KeepAlive=false)..."
mkdir -p "$HOME/Library/LaunchAgents"
for name in com.voxvault.daemon com.voxvault.lexicon; do
  DST_PLIST="$HOME/Library/LaunchAgents/${name}.plist"
  sed "s|__HOME__|$HOME|g" "$REPO_DIR/configs/${name}.plist.template" > "$DST_PLIST"
  if [[ "$USE_MIRROR" -eq 1 ]]; then
    /usr/libexec/PlistBuddy -c "Add :EnvironmentVariables:HF_ENDPOINT string https://hf-mirror.com" "$DST_PLIST" 2>/dev/null || true
  fi
  launchctl bootout "gui/$(id -u)/$name" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$DST_PLIST"
done
ok "Registered zero-idle LaunchAgents (0 background processes running now)"

# 10. Install Obsidian plugin to requested vault(s)
if [[ ${#VAULT_PATHS[@]} -gt 0 ]]; then
  bash "$REPO_DIR/scripts/install_plugin.sh" "${VAULT_PATHS[@]}"
fi

echo ""
echo -e "${GREEN}${BOLD}✅ VoxVault v3.1 installation complete!${NC}"
echo ""
echo "Next steps:"
if [[ ":$PATH:" != *":$LOCAL_BIN:"* ]]; then
  echo "  0. Add ~/.local/bin to your shell PATH:"
  echo "       echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> ~/.zshrc && source ~/.zshrc"
fi
if [[ ${#VAULT_PATHS[@]} -eq 0 ]]; then
  echo "  1. Install the Obsidian plugin into your Vault:"
  echo "       bash \"$REPO_DIR/scripts/install_plugin.sh\" \"/path/to/Your Obsidian Vault\""
fi
echo "  2. In Obsidian: Settings -> Community Plugins -> Enable 'VoxVault Local ASR Bridge'."
echo "  3. (Optional, recommended) Enroll your 10-second personal voiceprint for single-mic speaker tagging:"
echo "       voxvault enroll-me --seconds 10"
echo "  4. Open any note in Obsidian and press Cmd+Opt+Shift+R to wake the engine and start recording!"
echo "     (Press Cmd+Opt+Shift+S twice within 3s to stop; Cmd+Opt+Shift+G to refresh your glossary.)"
echo ""
