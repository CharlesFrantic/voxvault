# VoxVault v3.1 — Technical Architecture & Engineering Notes

This document summarizes the key architectural decisions, Apple Silicon efficiency optimizations, and real-world engineering fixes built into VoxVault v3.1. For the visual interactive manual (with 5 inline SVG diagrams and UI mockups), open [`docs/manual-zh.html`](manual-zh.html) locally in any browser.

---

## 1. Zero-Idle Detached Lifecycle

Desktop voice tools typically force a bad trade-off: either run an always-on background daemon consuming RAM/battery, or spawn a child process from the note-taking app that dies if the app crashes.

VoxVault resolves both requirements using macOS-native **on-demand LaunchAgents** (`RunAtLoad=false`, `KeepAlive=false`):

1. **Dormant state**: `0` processes, `0 MB` RAM at boot and between sessions.
2. **Instant wake**: Pressing `⌘⌥⇧R` in Obsidian triggers `launchctl kickstart gui/$(id -u)/com.voxvault.daemon` (with a detached `spawn().unref()` fallback). The daemon runs completely outside Obsidian's process tree with stable macOS TCC audio permissions.
3. **Protected recording state**: While `RECORDING` or `PAUSED`, shutdown calls return `409 Conflict`, and `caffeinate -di` prevents macOS idle sleep.
4. **Tiered teardown**: On double-press `⌘⌥⇧S` stop, `Qwen3-8B` (~4.8 GB) is unloaded immediately after finalization; after 15 minutes of inactivity (or explicit `voxvault down`), the daemon and MenuBar Sentinel exit cleanly back to `0 MB`.

---

## 2. Six Apple Silicon Efficiency Optimizations

1. **Heterogeneous Compute Split**: Audio capture, `Silero-VAD v5`, and `3D-Speaker CAM++` run via ONNX on E-Cores/ANE (`<0.3 W`), never waking Metal GPU during silence. Metal GPU runs a serialized single-flight queue (`threading.RLock()`).
2. **0.1 ms Rule Fast Path**: Utterances with high ASR confidence (`avg_logprob > -0.18`), no filler/stutter regex matches, no Aho-Corasick homophone hits, and complete punctuation bypass `Qwen3-8B` completely—cutting LLM calls by 50%+ with zero quality loss.
3. **Diff-Only Protocol**: Unchanged utterances in a batch return `{"id":"u1","keep":true}` (~5 tokens instead of re-emitting the full text), reducing output tokens by ~70%.
4. **6-bit ASR + Periodic Metal Cache Pruning**: `Qwen3-ASR-1.7B-6bit` (~1.4 GB) + `mx.clear_cache()` every 5 batches prevents memory drift across multi-hour sessions.
5. **Battery-Aware Scheduling (`pmset`)**: AC power flushes every 3 utterances / 15s; battery mode widens batches to 6 utterances / 30s; below 20% battery pauses real-time `8B` while keeping ASR + diarization + WAL active.
6. **Zero-Copy Ring Buffer**: 16 kHz float32 PCM flows directly from a pre-allocated NumPy ring buffer to ONNX/MLX without writing temporary `.wav` files.

---

## 3. Three-Layer Multi-Speaker Diarization

- **Layer 1 (Hardware Dual-Track)**: Native Swift Core Audio Process Tap captures system audio independently from the microphone—guaranteed physical separation between `[Me]` and remote speakers without BlackHole or meeting bots.
- **Layer 2 (Local Voiceprint + 10s Anchor)**: `3D-Speaker CAM++` (ONNX, 35 MB, ~42 ms/utterance) extracts 192-D embeddings. A 10-second personal enrollment (`~/.voxvault/my_voiceprint.npy`) identifies `[Me]` even in single-mic classrooms/rooms (`cosine > 0.72`).
- **Layer 3 (Post-Session Spectral Re-Clustering + YAML Batch Rename)**: On stop, full-session embeddings are re-clustered (~2s) to merge early split speaker IDs. Editing `speakers:` in Markdown Frontmatter automatically renames every tag across the transcript.

---

## 4. Programmatic Fidelity Guardrail

`local_refiner.py` runs `Qwen3-8B-4bit` with `enable_thinking=False` and `temperature=0.0`, paired with `fast_path_and_guard.py`:
- Parses both Arabic numerals and spoken Chinese numerals (ITN-aware, so `"一点六"` → `"1.6"` passes while `"35到45"` → `"40"` is rejected).
- Enforces length ratio bounds `[0.65, 1.18]` to block unauthorized summarization.
- Falls back safely to the raw ASR utterance whenever a guardrail triggers.

---

## 5. Ten Battle-Tested Pitfalls Already Fixed in This Codebase

1. **82s HuggingFace cold-start stall**: Fixed by setting `HF_HUB_OFFLINE=1` & `TRANSFORMERS_OFFLINE=1` at the top of `voxvault/__init__.py` and in `launchd` plists before importing `huggingface_hub`.
2. **GPU self-deadlock on lazy load**: Switched `gpu_lock` from `threading.Lock()` to re-entrant `threading.RLock()`.
3. **macOS `Option+Shift+R` (`‰`) & CJK IME swallowing hotkeys**: Plugin registers UPPERCASE keys (`R/S/P/M/G`) plus a capture-phase `window` `keydown` listener on physical `evt.code` with 250 ms deduplication.
4. **Source Mode hiding `![[embed]]`**: Auto-opens the companion transcript in a vertical split pane (`{ active: false }`) so live text is immediately visible without moving the user's cursor.
5. **`mlx-audio 0.6.x` hotwords parameter name**: Dynamically probes `hotwords -> context -> initial_prompt -> prompt` via `inspect.signature`.
6. **System SOCKS5/HTTP proxy breaking localhost (`503`)**: Plugin uses Node's native `http.request` directly to `127.0.0.1`; Python includes `httpx[socks]` + `socksio`.
7. **Cloud-sync folder scan triggering downloads**: `scanner.py` uses `(st_size, st_mtime)` metadata fingerprints and skips dehydrated cloud stubs (`st_blocks == 0`), cutting a 3,635-doc scan from 8 min to `0.625s`.
8. **Swift Core Audio TCC prompt missing**: Uses `mDataByteSize` and links `Info.plist` into `__TEXT.__info_plist`.
9. **Chinese numeral ITN false rejections**: Built-in Chinese numeral parser distinguishes valid spoken-to-digit ITN from numeric distortion.
10. **Electron `launchctl` edge timeouts**: `daemon_launcher.ts` falls back to detached `spawn().unref()` and logs diagnostics to `~/.voxvault/logs/plugin.log`.
