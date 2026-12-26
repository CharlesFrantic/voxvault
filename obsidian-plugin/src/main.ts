import { FileSystemAdapter, Menu, Notice, Plugin, TFile } from "obsidian";
import {
  ensureDaemonRunning,
  isDaemonAlive,
  localHttpRequest,
  logPlugin,
  shutdownDaemonIfIdle,
} from "./daemon_launcher";
import { FeedbackConfirmModal, GlossaryRefreshModal } from "./glossary_modal";
import { DEFAULT_SETTINGS, VoxVaultSettings, VoxVaultSettingTab } from "./settings";

export default class VoxVaultBridgePlugin extends Plugin {
  settings: VoxVaultSettings = { ...DEFAULT_SETTINGS };
  private statusBarEl!: HTMLElement;
  private pollTimer: number | null = null;
  private stopArmUntil = 0;
  private lastKnownState = "DORMANT";
  private lastTranscriptSnapshot: Map<string, string> = new Map();
  private lastSpeakerYamlMap: Map<string, string> = new Map();
  private lastActionTriggerTs: Map<string, number> = new Map();

  private runDebounced(actionId: string, fn: () => void): void {
    const now = Date.now();
    const prev = this.lastActionTriggerTs.get(actionId) ?? 0;
    if (now - prev < 250) return;
    this.lastActionTriggerTs.set(actionId, now);
    logPlugin(`hotkey/command triggered: ${actionId}`);
    fn();
  }

  async onload(): Promise<void> {
    logPlugin("VoxVaultBridgePlugin onload()");
    await this.loadSettings();
    this.addSettingTab(new VoxVaultSettingTab(this.app, this));

    // Status bar pill with click menu (wake / shutdown / refresh glossary / mode switch)
    this.statusBarEl = this.addStatusBarItem();
    this.statusBarEl.addClass("voxvault-status", "is-dormant");
    this.statusBarEl.setText("⚪ VoxVault 休眠(0MB)");
    this.registerDomEvent(this.statusBarEl, "click", (evt: MouseEvent) => this.openStatusMenu(evt));

    // Left ribbon icons
    this.addRibbonIcon("mic", "VoxVault 后台实时转录（启动/控制）", (evt) => this.openStatusMenu(evt));
    this.addRibbonIcon("book-open", "刷新 VoxVault 专业词库 (⌘⌥⇧G)", () => {
      new GlossaryRefreshModal(this.app, this).open();
    });

    // 1. ⌘⌥⇧R — Start background real-time recording (UPPERCASE key required by Obsidian Keymap on macOS!)
    this.addCommand({
      id: "voxvault-start",
      name: "启动后台实时语音转录（绑定当前笔记，无感唤醒引擎）",
      hotkeys: [{ modifiers: ["Mod", "Alt", "Shift"], key: "R" }],
      callback: () => this.runDebounced("start", () => void this.startRecording()),
    });

    // 2. ⌘⌥⇧S — Anti-misclick stop (double press within 3 seconds)
    this.addCommand({
      id: "voxvault-stop",
      name: "停止后台语音转录（3秒内双按确认防误触）",
      hotkeys: [{ modifiers: ["Mod", "Alt", "Shift"], key: "S" }],
      callback: () => this.runDebounced("stop", () => void this.stopRecordingGuarded()),
    });

    // 3. ⌘⌥⇧P — Pause / Resume
    this.addCommand({
      id: "voxvault-pause",
      name: "暂停 / 恢复后台语音转录",
      hotkeys: [{ modifiers: ["Mod", "Alt", "Shift"], key: "P" }],
      callback: () => this.runDebounced("pause", () => void this.togglePause()),
    });

    // 4. ⌘⌥⇧M — Insert bookmark anchor
    this.addCommand({
      id: "voxvault-mark",
      name: "在实时逐字稿中插入重点标记 🔖",
      hotkeys: [{ modifiers: ["Mod", "Alt", "Shift"], key: "M" }],
      callback: () => this.runDebounced("mark", () => void this.insertBookmark()),
    });

    // 5. ⌘⌥⇧G — Open adaptive research lexicon refresh modal
    this.addCommand({
      id: "voxvault-glossary",
      name: "刷新 / 维护专业语音词库（Lexicon Forge）",
      hotkeys: [{ modifiers: ["Mod", "Alt", "Shift"], key: "G" }],
      callback: () => this.runDebounced("glossary", () => new GlossaryRefreshModal(this.app, this).open()),
    });

    // Physical key.code fallback listener: ensures ⌘⌥⇧R/S/P/M/G works even under Chinese IME (macOS Option+Shift produces '‰')
    this.registerDomEvent(
      window,
      "keydown",
      (evt: KeyboardEvent) => {
        if (!(evt.metaKey && evt.altKey && evt.shiftKey && !evt.ctrlKey)) return;
        if (evt.code === "KeyR") {
          evt.preventDefault();
          evt.stopPropagation();
          this.runDebounced("start", () => void this.startRecording());
        } else if (evt.code === "KeyS") {
          evt.preventDefault();
          evt.stopPropagation();
          this.runDebounced("stop", () => void this.stopRecordingGuarded());
        } else if (evt.code === "KeyP") {
          evt.preventDefault();
          evt.stopPropagation();
          this.runDebounced("pause", () => void this.togglePause());
        } else if (evt.code === "KeyM") {
          evt.preventDefault();
          evt.stopPropagation();
          this.runDebounced("mark", () => void this.insertBookmark());
        } else if (evt.code === "KeyG") {
          evt.preventDefault();
          evt.stopPropagation();
          this.runDebounced("glossary", () => new GlossaryRefreshModal(this.app, this).open());
        }
      },
      true
    );

    // 6. Explicit engine wake / shutdown commands
    this.addCommand({
      id: "voxvault-engine-wake",
      name: "唤醒本机 VoxVault 语音引擎",
      callback: async () => {
        const ok = await ensureDaemonRunning(this.settings.daemonBaseUrl, this.settings.launchdLabel);
        if (ok) new Notice("✅ VoxVault 引擎已唤醒就绪", 2500);
        await this.refreshStatus();
      },
    });

    this.addCommand({
      id: "voxvault-engine-sleep",
      name: "彻底休眠 VoxVault 引擎（归零 0 MB）",
      callback: async () => {
        await shutdownDaemonIfIdle(this.settings.daemonBaseUrl);
        await this.refreshStatus();
      },
    });

    // Watch manual edits on finalized transcript files for (a) YAML speaker rename & (b) feedback lexicon loop
    this.registerEvent(
      this.app.vault.on("modify", async (file) => {
        if (file instanceof TFile && file.extension === "md") {
          await this.handleTranscriptModify(file);
        }
      })
    );

    // Lightweight 2s status polling (no heavy persistent sockets when daemon is dormant)
    this.pollTimer = window.setInterval(() => this.refreshStatus(), 2000);
    this.refreshStatus();
  }

  onunload(): void {
    if (this.pollTimer !== null) window.clearInterval(this.pollTimer);
  }

  async loadSettings(): Promise<void> {
    this.settings = Object.assign({}, DEFAULT_SETTINGS, await this.loadData());
  }

  async saveSettings(): Promise<void> {
    await this.saveData(this.settings);
  }

  private openStatusMenu(evt: MouseEvent): void {
    const menu = new Menu();
    if (this.lastKnownState === "DORMANT") {
      menu.addItem((item) =>
        item.setTitle("⚡ 唤醒本机语音引擎").onClick(async () => {
          const ok = await ensureDaemonRunning(this.settings.daemonBaseUrl, this.settings.launchdLabel);
          if (ok) new Notice("✅ VoxVault 引擎已唤醒", 2500);
          await this.refreshStatus();
        })
      );
      menu.addItem((item) =>
        item.setTitle("🔴 一键唤醒并开始录制当前笔记 (⌘⌥⇧R)").onClick(() => this.startRecording())
      );
    } else if (this.lastKnownState === "IDLE") {
      menu.addItem((item) =>
        item.setTitle("🔴 开始录制当前笔记 (⌘⌥⇧R)").onClick(() => this.startRecording())
      );
      menu.addItem((item) =>
        item.setTitle("📚 刷新专业词库 (⌘⌥⇧G)").onClick(() => new GlossaryRefreshModal(this.app, this).open())
      );
      menu.addSeparator();
      menu.addItem((item) =>
        item.setTitle("⚪ 彻底关闭引擎（回归 0 MB）").onClick(async () => {
          await shutdownDaemonIfIdle(this.settings.daemonBaseUrl);
          await this.refreshStatus();
        })
      );
    } else {
      menu.addItem((item) =>
        item.setTitle("⏸ 暂停 / 恢复录制 (⌘⌥⇧P)").onClick(() => this.togglePause())
      );
      menu.addItem((item) =>
        item.setTitle("🔖 插入重点标记 (⌘⌥⇧M)").onClick(() => this.insertBookmark())
      );
      menu.addItem((item) =>
        item.setTitle("⏹ 停止并封版（3秒双按确认）").onClick(() => this.stopRecordingGuarded())
      );
      menu.addSeparator();
      menu.addItem((item) =>
        item.setTitle("📚 刷新专业词库 (⌘⌥⇧G)").onClick(() => new GlossaryRefreshModal(this.app, this).open())
      );
    }
    menu.showAtMouseEvent(evt);
  }

  private async refreshStatus(): Promise<void> {
    try {
      const r = await localHttpRequest<any>(this.settings.daemonBaseUrl, "/v1/health", "GET", undefined, 450);
      if (r.status !== 200) throw new Error("not_200");
      const d = r.data;
      const st = d.state ?? "IDLE";
      this.lastKnownState = st;
      this.statusBarEl.removeClass("is-recording", "is-paused", "is-dormant");

      if ((st === "RECORDING" || st === "STOP_ARMED") && d.session) {
        const el = Number(d.session.elapsed_sec ?? 0);
        const mm = String(Math.floor(el / 60)).padStart(2, "0");
        const ss = String(el % 60).padStart(2, "0");
        const spks = d.session.speakers_count ?? 1;
        const chars = d.session.total_chars ?? 0;
        const prefix = st === "STOP_ARMED" ? "⏳ 再按确认停" : "🔴 REC";
        this.statusBarEl.addClass("is-recording");
        this.statusBarEl.setText(`${prefix} ${mm}:${ss} · ${spks}人 · ${chars}字`);
      } else if (st === "PAUSED") {
        this.statusBarEl.addClass("is-paused");
        this.statusBarEl.setText("⏸ VoxVault 已暂停");
      } else if (st === "FINALIZING") {
        this.statusBarEl.addClass("is-paused");
        this.statusBarEl.setText("🔄 校准封版中…");
      } else {
        const remMin = Math.max(
          0,
          Math.round(((d.idle_auto_shutdown_sec ?? 900) - (d.idle_seconds ?? 0)) / 60)
        );
        this.statusBarEl.setText(`🎙 VoxVault 待命 (${remMin}m后归零)`);
      }
    } catch {
      this.lastKnownState = "DORMANT";
      this.statusBarEl.removeClass("is-recording", "is-paused");
      this.statusBarEl.addClass("is-dormant");
      this.statusBarEl.setText("⚪ VoxVault 休眠(0MB)");
    }
  }

  private async startRecording(): Promise<void> {
    const activeFile = this.app.workspace.getActiveFile();
    if (!activeFile) {
      new Notice("请先打开或新建一篇笔记，再按 ⌘⌥⇧R 启动录制", 3500);
      return;
    }

    if (this.settings.autoBootstrapOnHotkey) {
      const ok = await ensureDaemonRunning(this.settings.daemonBaseUrl, this.settings.launchdLabel);
      if (!ok) return;
    } else if (!(await isDaemonAlive(this.settings.daemonBaseUrl))) {
      new Notice("⚪ VoxVault 引擎未启动，请先点击状态栏唤醒引擎", 4000);
      return;
    }

    // Check if already recording BEFORE creating a companion file
    const health = await localHttpRequest<any>(this.settings.daemonBaseUrl, "/v1/health");
    if (health.data?.state && health.data.state !== "IDLE") {
      new Notice(
        `⚠ 已有笔记《${health.data.session?.note_title ?? ""}》正在后台录制中，未重复启动（如需结束请双按 ⌘⌥⇧S）`,
        5000
      );
      return;
    }

    // Create isolated companion transcript & append one-time ![[embed]] into parent note
    const now = new Date();
    const pad = (n: number) => String(n).padStart(2, "0");
    const stamp = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}_${pad(now.getHours())}${pad(now.getMinutes())}`;
    const parentDir = activeFile.parent?.path && activeFile.parent.path !== "/" ? activeFile.parent.path : "";
    const subFolder = parentDir
      ? `${parentDir}/${this.settings.transcriptSubfolder}`
      : this.settings.transcriptSubfolder;

    if (!this.app.vault.getAbstractFileByPath(subFolder)) {
      await this.app.vault.createFolder(subFolder);
    }
    const relPath = `${subFolder}/${stamp}_${activeFile.basename}_逐字稿.md`;
    const companionFile = await this.app.vault.create(relPath, "");
    await this.app.vault.append(activeFile, `\n\n## 实时语音逐字稿\n![[${relPath}]]\n`);
    // Open companion transcript in a side split (without stealing focus) so live text is immediately visible even in Source Mode
    try {
      const sideLeaf = this.app.workspace.getLeaf("split", "vertical");
      await sideLeaf.openFile(companionFile, { active: false });
    } catch {}

    const noteContent = await this.app.vault.cachedRead(activeFile);
    const fm = this.app.metadataCache.getFileCache(activeFile)?.frontmatter ?? {};
    const noteHotwords: string[] = [
      activeFile.basename,
      ...(Array.isArray(fm.tags) ? fm.tags : []),
      ...(Array.isArray(fm.keywords) ? fm.keywords : []),
      ...(fm.company ? [String(fm.company)] : []),
    ];

    const adapter = this.app.vault.adapter as FileSystemAdapter;
    const absPath = adapter.getFullPath(relPath);

    const res = await localHttpRequest<any>(
      this.settings.daemonBaseUrl,
      "/v1/session/start",
      "POST",
      {
        target_md_path: absPath,
        parent_note: `[[${activeFile.basename}]]`,
        note_title: activeFile.basename,
        note_excerpt: noteContent.slice(0, 500),
        note_hotwords: noteHotwords,
        audio_mode: this.settings.defaultAudioMode,
      },
      10000
    );

    if (res.status === 409) {
      new Notice("⚠ 后台已有录制进行中，未重复启动", 4500);
    } else if (res.status === 200) {
      const sectors = (res.data?.matched_sectors || []).join("、") || "通用基础词库";
      new Notice(
        `🔴 本机实时转录已启动（命中主题：${sectors} · ${res.data?.hotwords_count ?? 0} 词）\n现在可自由切任何窗口，绝不中断！`,
        4500
      );
    } else {
      new Notice(`❌ 启动失败 (${res.status})`, 5000);
    }
    await this.refreshStatus();
  }

  private async stopRecordingGuarded(): Promise<void> {
    if (!(await isDaemonAlive(this.settings.daemonBaseUrl))) {
      new Notice("当前没有正在进行的录音", 2500);
      return;
    }
    const now = Date.now();
    if (now > this.stopArmUntil) {
      this.stopArmUntil = now + 3000;
      const r = await localHttpRequest<any>(this.settings.daemonBaseUrl, "/v1/session/stop", "POST", {
        confirm: false,
      });
      if (r.data?.action === "not_recording") {
        this.stopArmUntil = 0;
        new Notice("当前没有正在进行的录音", 2500);
        return;
      }
      new Notice("⏳ 防误触确认：请在 3 秒内再按一次 ⌘⌥⇧S 确认结束录音（当前仍在继续录入）", 3000);
      await this.refreshStatus();
      return;
    }
    this.stopArmUntil = 0;
    await localHttpRequest(this.settings.daemonBaseUrl, "/v1/session/stop", "POST", { confirm: true });
    new Notice("✅ 已确认停止：正在完成尾句顺滑、2秒全局声纹校准并释放 4.8GB 显存…", 4500);
    await this.refreshStatus();
  }

  private async togglePause(): Promise<void> {
    if (!(await isDaemonAlive(this.settings.daemonBaseUrl))) return;
    const r = await localHttpRequest<any>(this.settings.daemonBaseUrl, "/v1/session/pause", "POST", {});
    if (r.status === 200) {
      new Notice(r.data?.state === "PAUSED" ? "⏸ 录音已暂停（同一笔记锁定中）" : "🔴 录音已恢复续写", 2500);
      await this.refreshStatus();
    }
  }

  private async insertBookmark(): Promise<void> {
    if (!(await isDaemonAlive(this.settings.daemonBaseUrl))) return;
    const r = await localHttpRequest<any>(this.settings.daemonBaseUrl, "/v1/session/mark", "POST", {
      label: "重点标记",
    });
    if (r.status === 200) {
      new Notice(`🔖 已在 [${r.data?.ts}] 插入重点标记`, 2000);
    }
  }

  private async handleTranscriptModify(file: TFile): Promise<void> {
    const cache = this.app.metadataCache.getFileCache(file);
    const fm = cache?.frontmatter;
    if (!fm || fm.type !== "voxvault-transcript" || fm.status !== "finalized") return;
    if (!(await isDaemonAlive(this.settings.daemonBaseUrl))) return;

    // 1. Detect YAML speaker map edits -> batch rename tags across file
    if (fm.speakers && typeof fm.speakers === "object") {
      const serialized = JSON.stringify(fm.speakers);
      const prevSer = this.lastSpeakerYamlMap.get(file.path);
      this.lastSpeakerYamlMap.set(file.path, serialized);
      if (prevSer && prevSer !== serialized) {
        const absPath = (this.app.vault.adapter as FileSystemAdapter).getFullPath(file.path);
        const r = await localHttpRequest<any>(this.settings.daemonBaseUrl, "/v1/speakers/rename", "POST", {
          target_md_path: absPath,
          speakers: fm.speakers,
        });
        if (r.status === 200 && (r.data?.replaced_count ?? 0) > 0) {
          new Notice(`✅ 已批量更新 ${r.data.replaced_count} 处发言人名称`, 3000);
        }
      }
    }

    // 2. Detect manual word corrections -> propose feeding back into glossary_pinned.yaml
    if (!this.settings.enableEditFeedbackPrompt) return;
    const current = await this.app.vault.cachedRead(file);
    const prev = this.lastTranscriptSnapshot.get(file.path);
    this.lastTranscriptSnapshot.set(file.path, current);
    if (!prev || prev === current) return;

    const diffRes = await localHttpRequest<any>(
      this.settings.daemonBaseUrl,
      "/v1/glossary/diff-suggest",
      "POST",
      { before_text: prev, after_text: current }
    );
    const pairs = diffRes.data?.pairs ?? [];
    if (pairs.length > 0) {
      new FeedbackConfirmModal(this.app, this, pairs).open();
    }
  }
}
