<div align="center">

# 🎙 VoxVault

**Zero-Idle, 100% Local Real-Time AI Voice Transcription, Speaker Diarization & Adaptive Domain Glossary for Obsidian on Apple Silicon**

[![macOS Apple Silicon](https://img.shields.io/badge/macOS-Apple%20Silicon%2014.4%2B-000000?logo=apple)](https://github.com/CharlesFrantic/voxvault)
[![Obsidian Plugin](https://img.shields.io/badge/Obsidian-Native%20Bridge-7C3AED?logo=obsidian)](https://obsidian.md)
[![MLX Powered](https://img.shields.io/badge/Inference-Apple%20MLX%20100%25%20Local-D97757)](https://github.com/ml-explore/mlx)
[![License: MIT](https://img.shields.io/badge/License-MIT-2C6E52.svg)](LICENSE)

**English** | **[简体中文](README_zh-CN.md)** | **[Interactive Full Deployment Manual (ZH HTML)](docs/manual-zh.html)** | **[Architecture Deep-Dive](docs/architecture.md)**

</div>

---

## Why VoxVault?

If you take live notes in **Obsidian** during **university lectures, online courses, engineering reviews, user interviews, consulting calls, or confidential meetings**, traditional voice-typing tools fail in one of three ways:

1. **Input-method dictation steals focus** — switch windows to check slides, code, or chat, and transcription stops or types into the wrong app.
2. **Cloud transcription services cost ¥600–¥2,400+/year** — monthly minute caps, ongoing subscription fees, and every private conversation is uploaded to third-party servers.
3. **Traditional local Whisper apps** struggle with Chinese-English code-switching, hallucinate on silence, lack speaker separation, and require manual copy-paste into Obsidian.

**VoxVault solves all three natively on your Apple Silicon Mac:**

- **Zero Background Footprint (`0 MB` idle)** — No always-on background daemon. Press `⌘⌥⇧R` in Obsidian to wake the detached engine in ~1.5s; switch apps or even quit Obsidian without interrupting recording; automatically unloads and exits back to `0 MB` after 15 minutes idle.
- **100% On-Device & Offline Privacy** — Audio capture, VAD, speaker voiceprints, `Qwen3-ASR-1.7B-6bit` (MLX), and `Qwen3-8B-4bit No-Think` faithful smoothing all run locally on Apple Silicon. Works in Airplane Mode.
- **Faithful Smoothing Without Rewriting Meaning** — Removes filler words (*"um", "uh", stutters*) and fixes domain homophones while enforcing a **programmatic numeric conservation & length-ratio guardrail**—never summarizing away numbers, ranges, or speaker tone.
- **Real-Time Multi-Speaker Diarization** — Native macOS 14.4+ Core Audio Process Tap separates `[Me]` (microphone) from `[Remote-A/B/C]` (system audio) with **zero virtual drivers (no BlackHole)** and **no meeting bots**. In single-mic rooms, a 10-second personal voiceprint anchor + `3D-Speaker CAM++` (35 MB) tags speakers in real time and refines them with 2-second global spectral re-clustering on stop.
- **Adaptive Domain Glossary (Lexicon Forge)** — Scans your local course slides, PDFs, Markdown notes, or project docs in `<1s` to auto-extract terminology and homophone confusion pairs, dynamically injecting the best 120 hotwords per note topic.
- **Conflict-Free Obsidian Split-Pane UX** — Appends a single `![[transcript]]` embed to your note and opens the live transcript in a non-focus-stealing side split, so you can keep typing freely on the left while live text streams on the right.

---

## Comparison with Free & Paid Alternatives

| Capability / Cost | **VoxVault v3.1 (This Repo)** | OS Dictation / Voice IME | Cloud Meeting Notes (Feishu Minutes / Tingwu) | Paid Transcription Subscriptions (Otter / Plaud / iFlytek) | Local Whisper Apps (MacWhisper Pro) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Pricing & Limits** | **¥0 forever · Unlimited** | Free (no speaker tags / export) | Free cap (~300 min/mo); **Paid ~¥50–69/mo** (~¥600–800+/yr) | **Paid ~¥98–198/mo** (¥800–2,400+/yr, some require hardware) | Free tier limited; **Pro ~$30–60** one-time |
| **Switch Apps Without Interrupting** | **100% detached background** (survives Obsidian quit/crash) | Breaks or types into wrong window | Background recording | Background / hardware | Partial |
| **Privacy & Offline Use** | **100% local & offline** (Airplane Mode ready) | Cloud audio upload | Cloud audio & storage | Cloud audio & storage | Local offline |
| **Domain Terms & Faithful Smoothing** | **Very High** (`Qwen3-ASR` + Adaptive Glossary + `8B` Guardrail) | High (no custom doc glossary) | High (often over-summarizes) | Good (custom term caps) | Weak on CJK homophones, no contextual smoothing |
| **Multi-Speaker Separation** | **Dual-track + CAM++ voiceprint + post spectral re-cluster** | None | Cloud diarization | Cloud diarization | Slow or limited |
| **Obsidian & AI Agent Workflow** | **Native side split + bookmarks + direct Markdown** | Steals cursor | Manual export/paste | Manual export / webhook | Manual import |
| **Idle System Overhead** | **0 processes / 0 MB** (on-demand wake) | Always-on IME | Browser / app | Client / sync | Menu bar resident |

> **Annual Cost Check**: At ~10 hours/week of classes, meetings, or interviews (~500 hrs/year), paid cloud subscriptions cost **¥600–¥2,400/year** (¥1,800–¥7,200 over 3 years) while uploading private audio. VoxVault runs at **¥0 marginal cost forever** on hardware you already own.

---

## Real-World Use Cases

- **Students & Researchers**: Record university lectures, exam prep courses, or academic seminars; auto-separate `[Prof.]` vs `[Student Q&A]`; drop `⌘⌥⇧M` bookmarks at key exam points; feed finalized Markdown straight to any AI for study guides.
- **Software Engineering & Product Teams**: Capture architecture reviews, sprint retrospectives, and Zoom/Teams/Feishu calls without inviting awkward recording bots; accurately preserve terms like `Kubernetes`, `KV-Cache`, `RAG`, `FastAPI`, `P99 latency`, and `A/B test`.
- **User Interviews, Consulting & Journalism**: 2-hour interviews protected by double-press stop confirmation, 16 kHz FLAC + SQLite WAL crash recovery, and verbatim number/tone fidelity.
- **Confidential & Air-Gapped Environments**: Legal, medical, R&D, or in-flight work where audio must never touch external servers.

---

## Architecture Overview

```mermaid
flowchart TB
    subgraph L1["Layer 1 · Trigger & Control (Zero-Idle On-Demand Wake)"]
        OBS["Obsidian Bridge Plugin<br/>⌘⌥⇧R Wake+Rec · ⌘⌥⇧S×2 Stop · ⌘⌥⇧G Glossary"]
        CLI["CLI / Automation<br/>voxvault up / down / status"]
        MB["MenuBar Sentinel<br/>Lives & exits with daemon"]
    end

    subgraph L2["Layer 2 · Heterogeneous Apple Silicon Engine (100% Local)"]
        subgraph ECORE["E-Cores + ANE (<0.3W · Zero GPU Wake)"]
            CAP["Zero-Copy RingBuffer<br/>Mic [Me] + Native Swift Process Tap [Remote]"]
            VAD["Silero-VAD v5 (ONNX)<br/>Silence Gating"]
            DIAR["3D-Speaker CAM++ (35MB)<br/>10s Personal Anchor + Online Clustering"]
            CAP --> VAD --> DIAR
        end
        subgraph GPU["Metal GPU Single-Flight Queue (~6.3GB Peak)"]
            ASR["Qwen3-ASR-1.7B-6bit (MLX)<br/>~1.4GB · Dynamic 120 Hotwords"]
            FP["0.1ms Rule Fast Path<br/>Skips 8B on 50%+ clean utterances"]
            REF["Qwen3-8B-4bit No-Think (Diff-Only)<br/>~4.8GB · Numeric & Length Fidelity Guardrail"]
            WR["Coalesced Atomic Writer<br/>2.5s flush · OneDrive-safe lock"]
            ASR --> FP
            FP -- "Clean (50%+)" --> WR
            FP -- "Needs polish/fix" --> REF --> WR
        end
        DIAR --> ASR
    end

    subgraph L3["Layer 3 · Adaptive Domain Glossary (Lexicon Forge)"]
        LEX["Local Docs/Slides Scanner (<1s metadata fingerprint)<br/>local_8b / LAN Ollama / Cloud -> 120-word Session Router"]
    end

    subgraph L4["Layer 4 · Crash-Proof Storage & Obsidian Output"]
        WAL["~/.voxvault/ (Local Only)<br/>wal.sqlite + 16kHz FLAC + my_voiceprint.npy"]
        MD["Obsidian Vault<br/>Parent Note ◀── ![[transcripts/Speaker_Tagged.md]]"]
    end

    OBS -- "launchctl kickstart + 127.0.0.1:18765" --> L2
    CLI --> L2
    LEX -. "Hot-inject 120 terms + homophone map" .-> GPU
    WR --> WAL
    WR --> MD
```

---

## Requirements

- **Hardware**: Apple Silicon Mac (`M1` / `M2` / `M3` / `M4`) with **16 GB+ unified memory** (24 GB+ / 32 GB+ recommended for optimal multitasking headroom).
- **OS**: **macOS 14.4+** (required for native Core Audio Process Tap without virtual audio drivers).
- **Tools**: Python **3.11+** (3.12 recommended), Xcode Command Line Tools (`xcode-select --install`), Obsidian desktop app.
- **Disk Space**: ~7 GB for local cached models (`Qwen3-ASR-1.7B-6bit` + `Qwen3-8B-4bit` + `Silero-VAD` + `CAM++`).

---

## One-Click Installation & Deployment

### Option A: One-Line Remote Install (Recommended)

```bash
# Global network:
curl -fsSL https://raw.githubusercontent.com/CharlesFrantic/voxvault/main/scripts/install.sh | bash -s -- \
  --vault "$HOME/Documents/Obsidian Vault"

# China high-speed mirror (Tsinghua PyPI + hf-mirror.com):
curl -fsSL https://raw.githubusercontent.com/CharlesFrantic/voxvault/main/scripts/install.sh | bash -s -- \
  --mirror \
  --vault "$HOME/Documents/Obsidian Vault" \
  --corpus "$HOME/Documents/Notes"
```

### Option B: Clone & Install Locally

```bash
git clone https://github.com/CharlesFrantic/voxvault.git
cd voxvault

# Standard install (add --mirror if in mainland China)
./scripts/install.sh --vault "/path/to/Your Obsidian Vault" --corpus "/path/to/Your Docs"
```

What `install.sh` automates for you:
1. Creates an isolated Python venv at `~/.voxvault/venv` and links `~/.local/bin/voxvault`.
2. Compiles the native Swift Core Audio Process Tap helper (`~/.voxvault/bin/voxvault-audio-tap`) with embedded `Info.plist` for macOS TCC permissions.
3. Downloads `Silero-VAD v5` (2.1 MB), `3D-Speaker CAM++` (27 MB), and pre-caches `Qwen3-ASR-1.7B-6bit` + `Qwen3-8B-4bit` for 100% offline use.
4. Registers on-demand **zero-idle** `launchd` agents (`RunAtLoad=false`, `KeepAlive=false`) so your Mac boots with 0 background processes.
5. Installs the prebuilt **VoxVault Local ASR Bridge** plugin into your Obsidian vault(s) (no Node.js required!).

### Finish Setup (1 Minute)

1. Open **Obsidian → Settings → Community Plugins → Turn on `VoxVault Local ASR Bridge`**.
2. *(Optional, recommended for in-person meetings/classes)* Enroll your 10-second personal voiceprint so single-mic recording recognizes `[Me]` automatically:
   ```bash
   voxvault enroll-me --seconds 10
   ```
3. Open any note in Obsidian and press **`⌘⌥⇧R`**. Grant macOS **Microphone** and **System Audio Recording Only** permissions on first run—you're live!

---

## Hotkeys & Daily Controls

| Action | Shortcut / Trigger | Behavior |
| :--- | :--- | :--- |
| **Start Recording** | `⌘` `⌥` `⇧` `R` | Wakes engine in ~1.5s if dormant, embeds `![[transcript]]`, opens live side split without stealing cursor |
| **Stop & Finalize** | `⌘` `⌥` `⇧` `S` × 2 | **3-second double-press anti-misclick guard**; runs 2s global speaker re-clustering and frees 4.8 GB immediately |
| **Pause / Resume** | `⌘` `⌥` `⇧` `P` | Keeps current note bound across breaks |
| **Insert Bookmark** | `⌘` `⌥` `⇧` `M` | Drops `🔖 [HH:MM:SS] [重点标记]` timestamp marker |
| **Manage / Refresh Glossary** | `⌘` `⌥` `⇧` `G` | Opens glossary modal to preview matched terms and run incremental/full refresh |
| **Sleep Engine to 0 MB** | Obsidian status bar / `voxvault down` | Gracefully exits engine immediately (blocked while recording to prevent data loss) |

### CLI Reference

```bash
voxvault up                                     # Wake detached background daemon
voxvault status                                 # Inspect JSON health, memory, speaker count
voxvault down                                   # Exit engine to 0 MB (protected while recording)
voxvault enroll-me --seconds 10                 # Enroll personal voiceprint anchor
voxvault glossary dry-run                       # Verify local corpus firewall scan (<1s)
voxvault glossary refresh --scope incremental   # Refresh domain glossary (local_8b / lan_llm / cloud)
voxvault recover --latest                       # Rebuild Markdown from local SQLite WAL after power loss
```

---

## Real-World Benchmarks (Apple M4 Max 36 GB)

| Metric | Measured Result | Notes |
| :--- | :--- | :--- |
| **Idle Footprint** | **0 processes / 0 MB** | `RunAtLoad=false`, `KeepAlive=false`, 15 min idle auto-exit |
| **Offline Cold Start** | **ASR `1.47s` · Refiner `0.72s`** | Zero network calls (`HF_HUB_OFFLINE=1` enforced before import) |
| **Real-Time ASR Speed** | **~5× real-time** | 11.46s code-switched speech transcribed in 2.41s |
| **CAM++ Voiceprint** | **42.6 ms / utterance** | Runs on E-Cores/ANE with zero Metal GPU contention |
| **Adaptive Glossary Scan** | **0.625s for 3,635 docs** | Metadata `(size, mtime)` fingerprint; skips cloud-only OneDrive stubs |
| **Active Peak Memory** | **~6.3 GB** | Immediately drops to ~1.5 GB on stop, then 0 MB after idle timeout |

---

## Privacy & Security Design

- **Zero Telemetry, Zero Cloud Audio**: All real-time audio capture, VAD, voiceprint embeddings, ASR, and `Qwen3-8B` smoothing execute strictly on-device.
- **Local Loopback Only**: The FastAPI daemon binds strictly to `127.0.0.1:18765`, and the Obsidian plugin uses Node's native `http.request` to bypass system proxies cleanly.
- **No Raw Audio in Cloud Sync Folders**: High-I/O SQLite WAL journals, 16 kHz `.flac` backups, and `my_voiceprint.npy` live exclusively in `~/.voxvault/` (outside OneDrive/iCloud), while only throttled Markdown transcripts write to your Obsidian vault.

---

## Uninstall

```bash
./scripts/uninstall.sh          # Remove LaunchAgents, venv & binaries (keeps your configs & transcripts)
./scripts/uninstall.sh --purge  # Also remove ~/.voxvault completely
```

---

## Documentation

- 📘 **[简体中文完整说明 (README_zh-CN.md)](README_zh-CN.md)**
- 🌐 **[完整交互式架构与部署运维手册 (HTML · 含 5 张架构图与 10 大避坑实录)](docs/manual-zh.html)** — Download and open locally in any browser.
- 🏗 **[Technical Architecture & Pitfalls Reference (English)](docs/architecture.md)**

---

## License

Released under the [MIT License](LICENSE).
