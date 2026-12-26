import { App, PluginSettingTab, Setting } from "obsidian";
import type VoxVaultBridgePlugin from "./main";

export interface VoxVaultSettings {
  daemonBaseUrl: string;
  launchdLabel: string;
  defaultAudioMode: "dual_track" | "mic_only";
  transcriptSubfolder: string;
  defaultLexiconProvider: "local_8b" | "lan_llm" | "cloud";
  autoBootstrapOnHotkey: boolean;
  enableEditFeedbackPrompt: boolean;
}

export const DEFAULT_SETTINGS: VoxVaultSettings = {
  daemonBaseUrl: "http://127.0.0.1:18765",
  launchdLabel: "com.voxvault.daemon",
  defaultAudioMode: "dual_track",
  transcriptSubfolder: "transcripts",
  defaultLexiconProvider: "local_8b",
  autoBootstrapOnHotkey: true,
  enableEditFeedbackPrompt: true,
};

export class VoxVaultSettingTab extends PluginSettingTab {
  plugin: VoxVaultBridgePlugin;

  constructor(app: App, plugin: VoxVaultBridgePlugin) {
    super(app, plugin);
    this.plugin = plugin;
  }

  display(): void {
    const { containerEl } = this;
    containerEl.empty();
    containerEl.createEl("h2", { text: "VoxVault v3.1 本机实时转录设置" });

    new Setting(containerEl)
      .setName("本机引擎地址（回环直连）")
      .setDesc("默认 127.0.0.1:18765，仅本机访问，不走系统代理")
      .addText((text) =>
        text
          .setValue(this.plugin.settings.daemonBaseUrl)
          .onChange(async (v) => {
            this.plugin.settings.daemonBaseUrl = v.trim() || DEFAULT_SETTINGS.daemonBaseUrl;
            await this.plugin.saveSettings();
          })
      );

    new Setting(containerEl)
      .setName("默认收音模式")
      .setDesc("双轨模式可同时录麦克风[我方] + 线上会议系统声[对方]；线下圆桌选纯麦克风")
      .addDropdown((dd) =>
        dd
          .addOption("dual_track", "双轨（麦克风 + 系统音频）")
          .addOption("mic_only", "纯麦克风（线下圆桌 + 声纹分人）")
          .setValue(this.plugin.settings.defaultAudioMode)
          .onChange(async (v) => {
            this.plugin.settings.defaultAudioMode = v as "dual_track" | "mic_only";
            await this.plugin.saveSettings();
          })
      );

    new Setting(containerEl)
      .setName("伴生逐字稿子目录")
      .setDesc("自动在当前笔记所在目录下创建该子目录存放伴生逐字稿并嵌入主笔记")
      .addText((text) =>
        text
          .setValue(this.plugin.settings.transcriptSubfolder)
          .onChange(async (v) => {
            this.plugin.settings.transcriptSubfolder = v.trim() || "transcripts";
            await this.plugin.saveSettings();
          })
      );

    new Setting(containerEl)
      .setName("专业词库刷新默认引擎")
      .setDesc("离线词库提纯支持自由切换本机 Qwen3-8B / 局域网自建模型 (Ollama/vLLM) / 云端 API")
      .addDropdown((dd) =>
        dd
          .addOption("local_8b", "本机 Qwen3-8B（纯离线，零配置）")
          .addOption("lan_llm", "局域网自建大模型（Ollama / vLLM / LM Studio）")
          .addOption("cloud", "云端 API（DeepSeek / OpenAI 兼容）")
          .setValue(this.plugin.settings.defaultLexiconProvider)
          .onChange(async (v) => {
            this.plugin.settings.defaultLexiconProvider = v as "local_8b" | "lan_llm" | "cloud";
            await this.plugin.saveSettings();
          })
      );

    new Setting(containerEl)
      .setName("按快捷键时自动无感唤醒引擎（零常驻模式）")
      .setDesc("重启电脑后无需后台常驻，按 ⌘⌥⇧R 自动通过 launchctl kickstart 拉起引擎")
      .addToggle((tg) =>
        tg
          .setValue(this.plugin.settings.autoBootstrapOnHotkey)
          .onChange(async (v) => {
            this.plugin.settings.autoBootstrapOnHotkey = v;
            await this.plugin.saveSettings();
          })
      );

    new Setting(containerEl)
      .setName("人工改错词自动提示反哺词库")
      .setDesc("在伴生逐字稿中手动修正专有名词时，自动提示是否收录进永久护城河词库")
      .addToggle((tg) =>
        tg
          .setValue(this.plugin.settings.enableEditFeedbackPrompt)
          .onChange(async (v) => {
            this.plugin.settings.enableEditFeedbackPrompt = v;
            await this.plugin.saveSettings();
          })
      );
  }
}
