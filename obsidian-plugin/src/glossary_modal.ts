import { App, Modal, Notice, Setting } from "obsidian";
import { ensureDaemonRunning, localHttpRequest } from "./daemon_launcher";
import type VoxVaultBridgePlugin from "./main";

export class GlossaryRefreshModal extends Modal {
  private plugin: VoxVaultBridgePlugin;
  private scope: "incremental" | "full" = "incremental";
  private provider: "local_8b" | "lan_llm" | "cloud";

  constructor(app: App, plugin: VoxVaultBridgePlugin) {
    super(app);
    this.plugin = plugin;
    this.provider = plugin.settings.defaultLexiconProvider;
  }

  async onOpen(): Promise<void> {
    const { contentEl } = this;
    contentEl.empty();
    contentEl.createEl("h3", { text: "📚 VoxVault 自适应专业词库管理" });

    const ready = await ensureDaemonRunning(
      this.plugin.settings.daemonBaseUrl,
      this.plugin.settings.launchdLabel
    );
    if (!ready) {
      contentEl.createEl("p", { text: "未能连接到本机 VoxVault 引擎，请先检查日志。" });
      return;
    }

    // Current status block
    const statusBox = contentEl.createDiv({ cls: "voxvault-modal-section" });
    try {
      const st = await localHttpRequest<any>(this.plugin.settings.daemonBaseUrl, "/v1/glossary/status");
      const d = st.data;
      statusBox.createEl("div", {
        text: `当前词库：共 ${d.total_terms ?? 0} 词（全局 ${d.global_count ?? 0} 词 · 同音映射 ${d.confusion_pairs_count ?? 0} 组）`,
      });
      statusBox.createEl("div", {
        text: `上次更新：${d.updated_at ?? "未刷新"} · 引擎：${d.provider_used ?? "-"}`,
      });
      if (d.sectors) {
        const chips = statusBox.createDiv({ cls: "voxvault-chip-list" });
        for (const [sec, cnt] of Object.entries(d.sectors)) {
          chips.createSpan({ cls: "voxvault-chip", text: `${sec} (${cnt})` });
        }
      }
    } catch {
      statusBox.setText("无法获取词库状态");
    }

    // Match preview for currently open note
    const activeFile = this.app.workspace.getActiveFile();
    if (activeFile) {
      const previewBox = contentEl.createDiv({ cls: "voxvault-modal-section" });
      try {
        const text = await this.app.vault.cachedRead(activeFile);
        const fm = this.app.metadataCache.getFileCache(activeFile)?.frontmatter ?? {};
        const noteHotwords = [
          ...(Array.isArray(fm.tags) ? fm.tags : []),
          ...(Array.isArray(fm.keywords) ? fm.keywords : []),
        ];
        const prev = await localHttpRequest<any>(
          this.plugin.settings.daemonBaseUrl,
          "/v1/glossary/match-preview",
          "POST",
          {
            note_title: activeFile.basename,
            note_excerpt: text.slice(0, 500),
            note_hotwords: noteHotwords,
          }
        );
        const p = prev.data;
        previewBox.createEl("div", {
          text: `🎯 当前笔记《${activeFile.basename}》命中主题：${
            (p.matched_sectors || []).join("、") || "通用基础词库"
          }（将注入 ${p.hotwords_count ?? 0} 个热词）`,
        });
        const chips = previewBox.createDiv({ cls: "voxvault-chip-list" });
        for (const w of (p.hotwords || []).slice(0, 24)) {
          chips.createSpan({ cls: "voxvault-chip", text: w });
        }
      } catch {}
    }

    new Setting(contentEl)
      .setName("扫描范围")
      .setDesc("增量刷新仅解析新增/修改的文档（数秒完成）；全量重建重新提纯全部资料")
      .addDropdown((dd) =>
        dd
          .addOption("incremental", "增量刷新（推荐，仅扫新文档）")
          .addOption("full", "全量重建（重新提纯全部资料目录）")
          .setValue(this.scope)
          .onChange((v) => {
            this.scope = v as "incremental" | "full";
          })
      );

    new Setting(contentEl)
      .setName("词库提纯模型")
      .setDesc("离线词库提纯可自由选择本机 Qwen3-8B / 局域网自建模型 / 云端 API")
      .addDropdown((dd) =>
        dd
          .addOption("local_8b", "💻 本机 Qwen3-8B（纯离线，零配置）")
          .addOption("lan_llm", "🏠 局域网自建大模型（Ollama / vLLM）")
          .addOption("cloud", "☁️ 云端 API（DeepSeek / OpenAI 兼容）")
          .setValue(this.provider)
          .onChange((v) => {
            this.provider = v as "local_8b" | "lan_llm" | "cloud";
          })
      );

    new Setting(contentEl)
      .addButton((btn) =>
        btn
          .setButtonText("🚀 立即刷新并热重载词库")
          .setCta()
          .onClick(async () => {
            btn.setDisabled(true);
            btn.setButtonText("⏳ 后台提纯中…");
            const n = new Notice("📚 正在扫描本地资料库并提纯专业词库…", 0);
            try {
              const r = await localHttpRequest<any>(
                this.plugin.settings.daemonBaseUrl,
                "/v1/glossary/refresh",
                "POST",
                { scope: this.scope, provider: this.provider },
                180000
              );
              n.hide();
              if (r.status === 200) {
                const d = r.data;
                if (d.updated) {
                  new Notice(
                    `✅ 词库刷新完成：+${d.added_terms_count} 术语 · +${d.added_pairs_count} 同音映射（总计 ${d.total_terms} 词，已热重载）`,
                    6000
                  );
                } else {
                  new Notice(`ℹ️ ${d.message ?? "未发现新文档"}（共 ${d.total_terms ?? 0} 词）`, 4500);
                }
                this.close();
              } else {
                new Notice(`❌ 刷新失败 (${r.status})`, 5000);
                btn.setDisabled(false);
                btn.setButtonText("🚀 立即刷新并热重载词库");
              }
            } catch (err) {
              n.hide();
              new Notice(`❌ 词库刷新异常: ${String(err)}`, 5000);
              btn.setDisabled(false);
              btn.setButtonText("🚀 立即刷新并热重载词库");
            }
          })
      );
  }

  onClose(): void {
    this.contentEl.empty();
  }
}

export class FeedbackConfirmModal extends Modal {
  private plugin: VoxVaultBridgePlugin;
  private pairs: Array<{ wrong: string; right: string }>;

  constructor(app: App, plugin: VoxVaultBridgePlugin, pairs: Array<{ wrong: string; right: string }>) {
    super(app);
    this.plugin = plugin;
    this.pairs = pairs;
  }

  onOpen(): void {
    const { contentEl } = this;
    contentEl.empty();
    contentEl.createEl("h3", { text: "♻ 检测到人工纠错，是否反哺专业词库？" });
    contentEl.createEl("p", {
      text: "收录后将写入永久护城河 glossary_pinned.yaml，未来自动刷新永不覆盖，下次语音转录一次纠对：",
    });

    for (const pair of this.pairs) {
      new Setting(contentEl)
        .setName(`「${pair.wrong}」 → 「${pair.right}」`)
        .addButton((btn) =>
          btn
            .setButtonText("一键收录")
            .setCta()
            .onClick(async () => {
              const r = await localHttpRequest(
                this.plugin.settings.daemonBaseUrl,
                "/v1/glossary/feedback",
                "POST",
                { wrong: pair.wrong, right: pair.right }
              );
              if (r.status === 200) {
                btn.setButtonText("✓ 已收录").setDisabled(true);
                new Notice(`✅ 已收录同音映射：${pair.wrong} → ${pair.right}`, 3500);
              }
            })
        );
    }
  }
}
