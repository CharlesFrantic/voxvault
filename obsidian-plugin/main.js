var __create = Object.create;
var __defProp = Object.defineProperty;
var __getOwnPropDesc = Object.getOwnPropertyDescriptor;
var __getOwnPropNames = Object.getOwnPropertyNames;
var __getProtoOf = Object.getPrototypeOf;
var __hasOwnProp = Object.prototype.hasOwnProperty;
var __export = (target, all) => {
  for (var name in all)
    __defProp(target, name, { get: all[name], enumerable: true });
};
var __copyProps = (to, from, except, desc) => {
  if (from && typeof from === "object" || typeof from === "function") {
    for (let key of __getOwnPropNames(from))
      if (!__hasOwnProp.call(to, key) && key !== except)
        __defProp(to, key, { get: () => from[key], enumerable: !(desc = __getOwnPropDesc(from, key)) || desc.enumerable });
  }
  return to;
};
var __toESM = (mod, isNodeMode, target) => (target = mod != null ? __create(__getProtoOf(mod)) : {}, __copyProps(
  // If the importer is in node compatibility mode or this is not an ESM
  // file that has been converted to a CommonJS file using a Babel-
  // compatible transform (i.e. "__esModule" has not been set), then set
  // "default" to the CommonJS "module.exports" for node compatibility.
  isNodeMode || !mod || !mod.__esModule ? __defProp(target, "default", { value: mod, enumerable: true }) : target,
  mod
));
var __toCommonJS = (mod) => __copyProps(__defProp({}, "__esModule", { value: true }), mod);

// src/main.ts
var main_exports = {};
__export(main_exports, {
  default: () => VoxVaultBridgePlugin
});
module.exports = __toCommonJS(main_exports);
var import_obsidian4 = require("obsidian");

// src/daemon_launcher.ts
var import_child_process = require("child_process");
var fs = __toESM(require("fs"));
var os = __toESM(require("os"));
var path = __toESM(require("path"));
var http = __toESM(require("http"));
var import_obsidian = require("obsidian");
function logPlugin(msg) {
  try {
    const logDir = path.join(os.homedir(), ".voxvault", "logs");
    fs.mkdirSync(logDir, { recursive: true });
    fs.appendFileSync(path.join(logDir, "plugin.log"), `${(/* @__PURE__ */ new Date()).toISOString()} ${msg}
`);
  } catch {
  }
}
function localHttpRequest(baseUrl, endpoint, method = "GET", body, timeoutMs = 5e3) {
  return new Promise((resolve, reject) => {
    const u = new URL(endpoint, baseUrl);
    const payload = body !== void 0 ? JSON.stringify(body) : void 0;
    const req = http.request(
      {
        hostname: u.hostname,
        port: Number(u.port) || 18765,
        path: u.pathname + u.search,
        method,
        timeout: timeoutMs,
        headers: payload ? {
          "Content-Type": "application/json",
          "Content-Length": Buffer.byteLength(payload)
        } : {}
      },
      (res) => {
        const chunks = [];
        res.on("data", (c) => chunks.push(c));
        res.on("end", () => {
          const raw = Buffer.concat(chunks).toString("utf-8");
          let parsed = raw;
          try {
            parsed = raw ? JSON.parse(raw) : {};
          } catch {
          }
          resolve({ status: res.statusCode ?? 0, data: parsed });
        });
      }
    );
    req.on("timeout", () => {
      req.destroy(new Error("local_http_timeout"));
    });
    req.on("error", reject);
    if (payload) req.write(payload);
    req.end();
  });
}
async function isDaemonAlive(baseUrl) {
  try {
    const r = await localHttpRequest(baseUrl, "/v1/health", "GET", void 0, 400);
    return r.status === 200;
  } catch {
    return false;
  }
}
function runCmd(bin, args) {
  return new Promise((resolve) => {
    (0, import_child_process.execFile)(bin, args, (err) => resolve(err ? 1 : 0));
  });
}
async function ensureDaemonRunning(baseUrl, label, silent = false) {
  if (await isDaemonAlive(baseUrl)) return true;
  const uid = process.getuid ? process.getuid() : 501;
  const notice = silent ? null : new import_obsidian.Notice("\u23F3 \u6B63\u5728\u6309\u9700\u5524\u9192\u672C\u673A VoxVault \u8BED\u97F3\u5F15\u64CE\u2026", 0);
  logPlugin(`ensureDaemonRunning: waking via launchctl kickstart gui/${uid}/${label}`);
  const rc = await runCmd("/bin/launchctl", ["kickstart", `gui/${uid}/${label}`]);
  if (rc !== 0) {
    const plist = path.join(os.homedir(), "Library", "LaunchAgents", `${label}.plist`);
    logPlugin(`kickstart rc=${rc}, bootstrapping ${plist}`);
    await runCmd("/bin/launchctl", ["bootstrap", `gui/${uid}`, plist]);
    await runCmd("/bin/launchctl", ["kickstart", `gui/${uid}/${label}`]);
  }
  for (let i = 0; i < 20; i++) {
    if (await isDaemonAlive(baseUrl)) {
      logPlugin("Daemon awake via launchctl");
      notice?.hide();
      return true;
    }
    await new Promise((r) => setTimeout(r, 150));
  }
  try {
    const py = path.join(os.homedir(), ".voxvault", "venv", "bin", "python");
    logPlugin(`launchctl wait timeout; trying detached spawn: ${py} -m voxvault.main`);
    const child = (0, import_child_process.spawn)(py, ["-m", "voxvault.main"], {
      detached: true,
      stdio: "ignore",
      env: {
        ...process.env,
        VOXVAULT_CONFIG: path.join(os.homedir(), ".voxvault", "config.yaml"),
        NO_PROXY: "127.0.0.1,localhost",
        HF_ENDPOINT: "https://hf-mirror.com",
        HF_HUB_OFFLINE: "1",
        TRANSFORMERS_OFFLINE: "1"
      }
    });
    child.unref();
    for (let i = 0; i < 25; i++) {
      if (await isDaemonAlive(baseUrl)) {
        logPlugin("Daemon awake via detached spawn");
        notice?.hide();
        return true;
      }
      await new Promise((r) => setTimeout(r, 150));
    }
  } catch (err) {
    logPlugin(`detached spawn failed: ${String(err)}`);
  }
  notice?.hide();
  if (!silent) {
    new import_obsidian.Notice("\u274C \u5F15\u64CE\u5524\u9192\u8D85\u65F6\uFF0C\u8BF7\u68C0\u67E5 ~/.voxvault/logs/daemon.stderr.log", 6e3);
  }
  return false;
}
async function shutdownDaemonIfIdle(baseUrl) {
  try {
    const r = await localHttpRequest(baseUrl, "/v1/system/shutdown", "POST", {}, 2500);
    if (r.status === 409) {
      new import_obsidian.Notice("\u{1F534} \u6B63\u5728\u5F55\u97F3\u4E2D\uFF0C\u7981\u6B62\u5173\u95ED\u5F15\u64CE\uFF08\u8BF7\u5148\u53CC\u6309 \u2318\u2325\u21E7S \u505C\u6B62\u5F55\u5236\uFF09", 4500);
      return false;
    }
    if (r.status === 200) {
      new import_obsidian.Notice("\u26AA VoxVault \u5F15\u64CE\u5DF2\u5F7B\u5E95\u9000\u573A\uFF08\u672C\u673A\u5185\u5B58\u5F52\u96F6 0 MB\uFF09", 3500);
      return true;
    }
  } catch {
    new import_obsidian.Notice("\u26AA VoxVault \u5F53\u524D\u5DF2\u5904\u4E8E\u4F11\u7720\u6001\uFF080 MB\uFF09", 2500);
    return true;
  }
  return false;
}

// src/glossary_modal.ts
var import_obsidian2 = require("obsidian");
var GlossaryRefreshModal = class extends import_obsidian2.Modal {
  constructor(app, plugin) {
    super(app);
    this.scope = "incremental";
    this.plugin = plugin;
    this.provider = plugin.settings.defaultLexiconProvider;
  }
  async onOpen() {
    const { contentEl } = this;
    contentEl.empty();
    contentEl.createEl("h3", { text: "\u{1F4DA} VoxVault \u81EA\u9002\u5E94\u4E13\u4E1A\u8BCD\u5E93\u7BA1\u7406" });
    const ready = await ensureDaemonRunning(
      this.plugin.settings.daemonBaseUrl,
      this.plugin.settings.launchdLabel
    );
    if (!ready) {
      contentEl.createEl("p", { text: "\u672A\u80FD\u8FDE\u63A5\u5230\u672C\u673A VoxVault \u5F15\u64CE\uFF0C\u8BF7\u5148\u68C0\u67E5\u65E5\u5FD7\u3002" });
      return;
    }
    const statusBox = contentEl.createDiv({ cls: "voxvault-modal-section" });
    try {
      const st = await localHttpRequest(this.plugin.settings.daemonBaseUrl, "/v1/glossary/status");
      const d = st.data;
      statusBox.createEl("div", {
        text: `\u5F53\u524D\u8BCD\u5E93\uFF1A\u5171 ${d.total_terms ?? 0} \u8BCD\uFF08\u5168\u5C40 ${d.global_count ?? 0} \u8BCD \xB7 \u540C\u97F3\u6620\u5C04 ${d.confusion_pairs_count ?? 0} \u7EC4\uFF09`
      });
      statusBox.createEl("div", {
        text: `\u4E0A\u6B21\u66F4\u65B0\uFF1A${d.updated_at ?? "\u672A\u5237\u65B0"} \xB7 \u5F15\u64CE\uFF1A${d.provider_used ?? "-"}`
      });
      if (d.sectors) {
        const chips = statusBox.createDiv({ cls: "voxvault-chip-list" });
        for (const [sec, cnt] of Object.entries(d.sectors)) {
          chips.createSpan({ cls: "voxvault-chip", text: `${sec} (${cnt})` });
        }
      }
    } catch {
      statusBox.setText("\u65E0\u6CD5\u83B7\u53D6\u8BCD\u5E93\u72B6\u6001");
    }
    const activeFile = this.app.workspace.getActiveFile();
    if (activeFile) {
      const previewBox = contentEl.createDiv({ cls: "voxvault-modal-section" });
      try {
        const text = await this.app.vault.cachedRead(activeFile);
        const fm = this.app.metadataCache.getFileCache(activeFile)?.frontmatter ?? {};
        const noteHotwords = [
          ...Array.isArray(fm.tags) ? fm.tags : [],
          ...Array.isArray(fm.keywords) ? fm.keywords : []
        ];
        const prev = await localHttpRequest(
          this.plugin.settings.daemonBaseUrl,
          "/v1/glossary/match-preview",
          "POST",
          {
            note_title: activeFile.basename,
            note_excerpt: text.slice(0, 500),
            note_hotwords: noteHotwords
          }
        );
        const p = prev.data;
        previewBox.createEl("div", {
          text: `\u{1F3AF} \u5F53\u524D\u7B14\u8BB0\u300A${activeFile.basename}\u300B\u547D\u4E2D\u4E3B\u9898\uFF1A${(p.matched_sectors || []).join("\u3001") || "\u901A\u7528\u57FA\u7840\u8BCD\u5E93"}\uFF08\u5C06\u6CE8\u5165 ${p.hotwords_count ?? 0} \u4E2A\u70ED\u8BCD\uFF09`
        });
        const chips = previewBox.createDiv({ cls: "voxvault-chip-list" });
        for (const w of (p.hotwords || []).slice(0, 24)) {
          chips.createSpan({ cls: "voxvault-chip", text: w });
        }
      } catch {
      }
    }
    new import_obsidian2.Setting(contentEl).setName("\u626B\u63CF\u8303\u56F4").setDesc("\u589E\u91CF\u5237\u65B0\u4EC5\u89E3\u6790\u65B0\u589E/\u4FEE\u6539\u7684\u6587\u6863\uFF08\u6570\u79D2\u5B8C\u6210\uFF09\uFF1B\u5168\u91CF\u91CD\u5EFA\u91CD\u65B0\u63D0\u7EAF\u5168\u90E8\u8D44\u6599").addDropdown(
      (dd) => dd.addOption("incremental", "\u589E\u91CF\u5237\u65B0\uFF08\u63A8\u8350\uFF0C\u4EC5\u626B\u65B0\u6587\u6863\uFF09").addOption("full", "\u5168\u91CF\u91CD\u5EFA\uFF08\u91CD\u65B0\u63D0\u7EAF\u5168\u90E8\u8D44\u6599\u76EE\u5F55\uFF09").setValue(this.scope).onChange((v) => {
        this.scope = v;
      })
    );
    new import_obsidian2.Setting(contentEl).setName("\u8BCD\u5E93\u63D0\u7EAF\u6A21\u578B").setDesc("\u79BB\u7EBF\u8BCD\u5E93\u63D0\u7EAF\u53EF\u81EA\u7531\u9009\u62E9\u672C\u673A Qwen3-8B / \u5C40\u57DF\u7F51\u81EA\u5EFA\u6A21\u578B / \u4E91\u7AEF API").addDropdown(
      (dd) => dd.addOption("local_8b", "\u{1F4BB} \u672C\u673A Qwen3-8B\uFF08\u7EAF\u79BB\u7EBF\uFF0C\u96F6\u914D\u7F6E\uFF09").addOption("lan_llm", "\u{1F3E0} \u5C40\u57DF\u7F51\u81EA\u5EFA\u5927\u6A21\u578B\uFF08Ollama / vLLM\uFF09").addOption("cloud", "\u2601\uFE0F \u4E91\u7AEF API\uFF08DeepSeek / OpenAI \u517C\u5BB9\uFF09").setValue(this.provider).onChange((v) => {
        this.provider = v;
      })
    );
    new import_obsidian2.Setting(contentEl).addButton(
      (btn) => btn.setButtonText("\u{1F680} \u7ACB\u5373\u5237\u65B0\u5E76\u70ED\u91CD\u8F7D\u8BCD\u5E93").setCta().onClick(async () => {
        btn.setDisabled(true);
        btn.setButtonText("\u23F3 \u540E\u53F0\u63D0\u7EAF\u4E2D\u2026");
        const n = new import_obsidian2.Notice("\u{1F4DA} \u6B63\u5728\u626B\u63CF\u672C\u5730\u8D44\u6599\u5E93\u5E76\u63D0\u7EAF\u4E13\u4E1A\u8BCD\u5E93\u2026", 0);
        try {
          const r = await localHttpRequest(
            this.plugin.settings.daemonBaseUrl,
            "/v1/glossary/refresh",
            "POST",
            { scope: this.scope, provider: this.provider },
            18e4
          );
          n.hide();
          if (r.status === 200) {
            const d = r.data;
            if (d.updated) {
              new import_obsidian2.Notice(
                `\u2705 \u8BCD\u5E93\u5237\u65B0\u5B8C\u6210\uFF1A+${d.added_terms_count} \u672F\u8BED \xB7 +${d.added_pairs_count} \u540C\u97F3\u6620\u5C04\uFF08\u603B\u8BA1 ${d.total_terms} \u8BCD\uFF0C\u5DF2\u70ED\u91CD\u8F7D\uFF09`,
                6e3
              );
            } else {
              new import_obsidian2.Notice(`\u2139\uFE0F ${d.message ?? "\u672A\u53D1\u73B0\u65B0\u6587\u6863"}\uFF08\u5171 ${d.total_terms ?? 0} \u8BCD\uFF09`, 4500);
            }
            this.close();
          } else {
            new import_obsidian2.Notice(`\u274C \u5237\u65B0\u5931\u8D25 (${r.status})`, 5e3);
            btn.setDisabled(false);
            btn.setButtonText("\u{1F680} \u7ACB\u5373\u5237\u65B0\u5E76\u70ED\u91CD\u8F7D\u8BCD\u5E93");
          }
        } catch (err) {
          n.hide();
          new import_obsidian2.Notice(`\u274C \u8BCD\u5E93\u5237\u65B0\u5F02\u5E38: ${String(err)}`, 5e3);
          btn.setDisabled(false);
          btn.setButtonText("\u{1F680} \u7ACB\u5373\u5237\u65B0\u5E76\u70ED\u91CD\u8F7D\u8BCD\u5E93");
        }
      })
    );
  }
  onClose() {
    this.contentEl.empty();
  }
};
var FeedbackConfirmModal = class extends import_obsidian2.Modal {
  constructor(app, plugin, pairs) {
    super(app);
    this.plugin = plugin;
    this.pairs = pairs;
  }
  onOpen() {
    const { contentEl } = this;
    contentEl.empty();
    contentEl.createEl("h3", { text: "\u267B \u68C0\u6D4B\u5230\u4EBA\u5DE5\u7EA0\u9519\uFF0C\u662F\u5426\u53CD\u54FA\u4E13\u4E1A\u8BCD\u5E93\uFF1F" });
    contentEl.createEl("p", {
      text: "\u6536\u5F55\u540E\u5C06\u5199\u5165\u6C38\u4E45\u62A4\u57CE\u6CB3 glossary_pinned.yaml\uFF0C\u672A\u6765\u81EA\u52A8\u5237\u65B0\u6C38\u4E0D\u8986\u76D6\uFF0C\u4E0B\u6B21\u8BED\u97F3\u8F6C\u5F55\u4E00\u6B21\u7EA0\u5BF9\uFF1A"
    });
    for (const pair of this.pairs) {
      new import_obsidian2.Setting(contentEl).setName(`\u300C${pair.wrong}\u300D \u2192 \u300C${pair.right}\u300D`).addButton(
        (btn) => btn.setButtonText("\u4E00\u952E\u6536\u5F55").setCta().onClick(async () => {
          const r = await localHttpRequest(
            this.plugin.settings.daemonBaseUrl,
            "/v1/glossary/feedback",
            "POST",
            { wrong: pair.wrong, right: pair.right }
          );
          if (r.status === 200) {
            btn.setButtonText("\u2713 \u5DF2\u6536\u5F55").setDisabled(true);
            new import_obsidian2.Notice(`\u2705 \u5DF2\u6536\u5F55\u540C\u97F3\u6620\u5C04\uFF1A${pair.wrong} \u2192 ${pair.right}`, 3500);
          }
        })
      );
    }
  }
};

// src/settings.ts
var import_obsidian3 = require("obsidian");
var DEFAULT_SETTINGS = {
  daemonBaseUrl: "http://127.0.0.1:18765",
  launchdLabel: "com.voxvault.daemon",
  defaultAudioMode: "dual_track",
  transcriptSubfolder: "transcripts",
  defaultLexiconProvider: "local_8b",
  autoBootstrapOnHotkey: true,
  enableEditFeedbackPrompt: true
};
var VoxVaultSettingTab = class extends import_obsidian3.PluginSettingTab {
  constructor(app, plugin) {
    super(app, plugin);
    this.plugin = plugin;
  }
  display() {
    const { containerEl } = this;
    containerEl.empty();
    containerEl.createEl("h2", { text: "VoxVault v3.1 \u672C\u673A\u5B9E\u65F6\u8F6C\u5F55\u8BBE\u7F6E" });
    new import_obsidian3.Setting(containerEl).setName("\u672C\u673A\u5F15\u64CE\u5730\u5740\uFF08\u56DE\u73AF\u76F4\u8FDE\uFF09").setDesc("\u9ED8\u8BA4 127.0.0.1:18765\uFF0C\u4EC5\u672C\u673A\u8BBF\u95EE\uFF0C\u4E0D\u8D70\u7CFB\u7EDF\u4EE3\u7406").addText(
      (text) => text.setValue(this.plugin.settings.daemonBaseUrl).onChange(async (v) => {
        this.plugin.settings.daemonBaseUrl = v.trim() || DEFAULT_SETTINGS.daemonBaseUrl;
        await this.plugin.saveSettings();
      })
    );
    new import_obsidian3.Setting(containerEl).setName("\u9ED8\u8BA4\u6536\u97F3\u6A21\u5F0F").setDesc("\u53CC\u8F68\u6A21\u5F0F\u53EF\u540C\u65F6\u5F55\u9EA6\u514B\u98CE[\u6211\u65B9] + \u7EBF\u4E0A\u4F1A\u8BAE\u7CFB\u7EDF\u58F0[\u5BF9\u65B9]\uFF1B\u7EBF\u4E0B\u5706\u684C\u9009\u7EAF\u9EA6\u514B\u98CE").addDropdown(
      (dd) => dd.addOption("dual_track", "\u53CC\u8F68\uFF08\u9EA6\u514B\u98CE + \u7CFB\u7EDF\u97F3\u9891\uFF09").addOption("mic_only", "\u7EAF\u9EA6\u514B\u98CE\uFF08\u7EBF\u4E0B\u5706\u684C + \u58F0\u7EB9\u5206\u4EBA\uFF09").setValue(this.plugin.settings.defaultAudioMode).onChange(async (v) => {
        this.plugin.settings.defaultAudioMode = v;
        await this.plugin.saveSettings();
      })
    );
    new import_obsidian3.Setting(containerEl).setName("\u4F34\u751F\u9010\u5B57\u7A3F\u5B50\u76EE\u5F55").setDesc("\u81EA\u52A8\u5728\u5F53\u524D\u7B14\u8BB0\u6240\u5728\u76EE\u5F55\u4E0B\u521B\u5EFA\u8BE5\u5B50\u76EE\u5F55\u5B58\u653E\u4F34\u751F\u9010\u5B57\u7A3F\u5E76\u5D4C\u5165\u4E3B\u7B14\u8BB0").addText(
      (text) => text.setValue(this.plugin.settings.transcriptSubfolder).onChange(async (v) => {
        this.plugin.settings.transcriptSubfolder = v.trim() || "transcripts";
        await this.plugin.saveSettings();
      })
    );
    new import_obsidian3.Setting(containerEl).setName("\u4E13\u4E1A\u8BCD\u5E93\u5237\u65B0\u9ED8\u8BA4\u5F15\u64CE").setDesc("\u79BB\u7EBF\u8BCD\u5E93\u63D0\u7EAF\u652F\u6301\u81EA\u7531\u5207\u6362\u672C\u673A Qwen3-8B / \u5C40\u57DF\u7F51\u81EA\u5EFA\u6A21\u578B (Ollama/vLLM) / \u4E91\u7AEF API").addDropdown(
      (dd) => dd.addOption("local_8b", "\u672C\u673A Qwen3-8B\uFF08\u7EAF\u79BB\u7EBF\uFF0C\u96F6\u914D\u7F6E\uFF09").addOption("lan_llm", "\u5C40\u57DF\u7F51\u81EA\u5EFA\u5927\u6A21\u578B\uFF08Ollama / vLLM / LM Studio\uFF09").addOption("cloud", "\u4E91\u7AEF API\uFF08DeepSeek / OpenAI \u517C\u5BB9\uFF09").setValue(this.plugin.settings.defaultLexiconProvider).onChange(async (v) => {
        this.plugin.settings.defaultLexiconProvider = v;
        await this.plugin.saveSettings();
      })
    );
    new import_obsidian3.Setting(containerEl).setName("\u6309\u5FEB\u6377\u952E\u65F6\u81EA\u52A8\u65E0\u611F\u5524\u9192\u5F15\u64CE\uFF08\u96F6\u5E38\u9A7B\u6A21\u5F0F\uFF09").setDesc("\u91CD\u542F\u7535\u8111\u540E\u65E0\u9700\u540E\u53F0\u5E38\u9A7B\uFF0C\u6309 \u2318\u2325\u21E7R \u81EA\u52A8\u901A\u8FC7 launchctl kickstart \u62C9\u8D77\u5F15\u64CE").addToggle(
      (tg) => tg.setValue(this.plugin.settings.autoBootstrapOnHotkey).onChange(async (v) => {
        this.plugin.settings.autoBootstrapOnHotkey = v;
        await this.plugin.saveSettings();
      })
    );
    new import_obsidian3.Setting(containerEl).setName("\u4EBA\u5DE5\u6539\u9519\u8BCD\u81EA\u52A8\u63D0\u793A\u53CD\u54FA\u8BCD\u5E93").setDesc("\u5728\u4F34\u751F\u9010\u5B57\u7A3F\u4E2D\u624B\u52A8\u4FEE\u6B63\u4E13\u6709\u540D\u8BCD\u65F6\uFF0C\u81EA\u52A8\u63D0\u793A\u662F\u5426\u6536\u5F55\u8FDB\u6C38\u4E45\u62A4\u57CE\u6CB3\u8BCD\u5E93").addToggle(
      (tg) => tg.setValue(this.plugin.settings.enableEditFeedbackPrompt).onChange(async (v) => {
        this.plugin.settings.enableEditFeedbackPrompt = v;
        await this.plugin.saveSettings();
      })
    );
  }
};

// src/main.ts
var VoxVaultBridgePlugin = class extends import_obsidian4.Plugin {
  constructor() {
    super(...arguments);
    this.settings = { ...DEFAULT_SETTINGS };
    this.pollTimer = null;
    this.stopArmUntil = 0;
    this.lastKnownState = "DORMANT";
    this.lastTranscriptSnapshot = /* @__PURE__ */ new Map();
    this.lastSpeakerYamlMap = /* @__PURE__ */ new Map();
    this.lastActionTriggerTs = /* @__PURE__ */ new Map();
  }
  runDebounced(actionId, fn) {
    const now = Date.now();
    const prev = this.lastActionTriggerTs.get(actionId) ?? 0;
    if (now - prev < 250) return;
    this.lastActionTriggerTs.set(actionId, now);
    logPlugin(`hotkey/command triggered: ${actionId}`);
    fn();
  }
  async onload() {
    logPlugin("VoxVaultBridgePlugin onload()");
    await this.loadSettings();
    this.addSettingTab(new VoxVaultSettingTab(this.app, this));
    this.statusBarEl = this.addStatusBarItem();
    this.statusBarEl.addClass("voxvault-status", "is-dormant");
    this.statusBarEl.setText("\u26AA VoxVault \u4F11\u7720(0MB)");
    this.registerDomEvent(this.statusBarEl, "click", (evt) => this.openStatusMenu(evt));
    this.addRibbonIcon("mic", "VoxVault \u540E\u53F0\u5B9E\u65F6\u8F6C\u5F55\uFF08\u542F\u52A8/\u63A7\u5236\uFF09", (evt) => this.openStatusMenu(evt));
    this.addRibbonIcon("book-open", "\u5237\u65B0 VoxVault \u4E13\u4E1A\u8BCD\u5E93 (\u2318\u2325\u21E7G)", () => {
      new GlossaryRefreshModal(this.app, this).open();
    });
    this.addCommand({
      id: "voxvault-start",
      name: "\u542F\u52A8\u540E\u53F0\u5B9E\u65F6\u8BED\u97F3\u8F6C\u5F55\uFF08\u7ED1\u5B9A\u5F53\u524D\u7B14\u8BB0\uFF0C\u65E0\u611F\u5524\u9192\u5F15\u64CE\uFF09",
      hotkeys: [{ modifiers: ["Mod", "Alt", "Shift"], key: "R" }],
      callback: () => this.runDebounced("start", () => void this.startRecording())
    });
    this.addCommand({
      id: "voxvault-stop",
      name: "\u505C\u6B62\u540E\u53F0\u8BED\u97F3\u8F6C\u5F55\uFF083\u79D2\u5185\u53CC\u6309\u786E\u8BA4\u9632\u8BEF\u89E6\uFF09",
      hotkeys: [{ modifiers: ["Mod", "Alt", "Shift"], key: "S" }],
      callback: () => this.runDebounced("stop", () => void this.stopRecordingGuarded())
    });
    this.addCommand({
      id: "voxvault-pause",
      name: "\u6682\u505C / \u6062\u590D\u540E\u53F0\u8BED\u97F3\u8F6C\u5F55",
      hotkeys: [{ modifiers: ["Mod", "Alt", "Shift"], key: "P" }],
      callback: () => this.runDebounced("pause", () => void this.togglePause())
    });
    this.addCommand({
      id: "voxvault-mark",
      name: "\u5728\u5B9E\u65F6\u9010\u5B57\u7A3F\u4E2D\u63D2\u5165\u91CD\u70B9\u6807\u8BB0 \u{1F516}",
      hotkeys: [{ modifiers: ["Mod", "Alt", "Shift"], key: "M" }],
      callback: () => this.runDebounced("mark", () => void this.insertBookmark())
    });
    this.addCommand({
      id: "voxvault-glossary",
      name: "\u5237\u65B0 / \u7EF4\u62A4\u4E13\u4E1A\u8BED\u97F3\u8BCD\u5E93\uFF08Lexicon Forge\uFF09",
      hotkeys: [{ modifiers: ["Mod", "Alt", "Shift"], key: "G" }],
      callback: () => this.runDebounced("glossary", () => new GlossaryRefreshModal(this.app, this).open())
    });
    this.registerDomEvent(
      window,
      "keydown",
      (evt) => {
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
    this.addCommand({
      id: "voxvault-engine-wake",
      name: "\u5524\u9192\u672C\u673A VoxVault \u8BED\u97F3\u5F15\u64CE",
      callback: async () => {
        const ok = await ensureDaemonRunning(this.settings.daemonBaseUrl, this.settings.launchdLabel);
        if (ok) new import_obsidian4.Notice("\u2705 VoxVault \u5F15\u64CE\u5DF2\u5524\u9192\u5C31\u7EEA", 2500);
        await this.refreshStatus();
      }
    });
    this.addCommand({
      id: "voxvault-engine-sleep",
      name: "\u5F7B\u5E95\u4F11\u7720 VoxVault \u5F15\u64CE\uFF08\u5F52\u96F6 0 MB\uFF09",
      callback: async () => {
        await shutdownDaemonIfIdle(this.settings.daemonBaseUrl);
        await this.refreshStatus();
      }
    });
    this.registerEvent(
      this.app.vault.on("modify", async (file) => {
        if (file instanceof import_obsidian4.TFile && file.extension === "md") {
          await this.handleTranscriptModify(file);
        }
      })
    );
    this.pollTimer = window.setInterval(() => this.refreshStatus(), 2e3);
    this.refreshStatus();
  }
  onunload() {
    if (this.pollTimer !== null) window.clearInterval(this.pollTimer);
  }
  async loadSettings() {
    this.settings = Object.assign({}, DEFAULT_SETTINGS, await this.loadData());
  }
  async saveSettings() {
    await this.saveData(this.settings);
  }
  openStatusMenu(evt) {
    const menu = new import_obsidian4.Menu();
    if (this.lastKnownState === "DORMANT") {
      menu.addItem(
        (item) => item.setTitle("\u26A1 \u5524\u9192\u672C\u673A\u8BED\u97F3\u5F15\u64CE").onClick(async () => {
          const ok = await ensureDaemonRunning(this.settings.daemonBaseUrl, this.settings.launchdLabel);
          if (ok) new import_obsidian4.Notice("\u2705 VoxVault \u5F15\u64CE\u5DF2\u5524\u9192", 2500);
          await this.refreshStatus();
        })
      );
      menu.addItem(
        (item) => item.setTitle("\u{1F534} \u4E00\u952E\u5524\u9192\u5E76\u5F00\u59CB\u5F55\u5236\u5F53\u524D\u7B14\u8BB0 (\u2318\u2325\u21E7R)").onClick(() => this.startRecording())
      );
    } else if (this.lastKnownState === "IDLE") {
      menu.addItem(
        (item) => item.setTitle("\u{1F534} \u5F00\u59CB\u5F55\u5236\u5F53\u524D\u7B14\u8BB0 (\u2318\u2325\u21E7R)").onClick(() => this.startRecording())
      );
      menu.addItem(
        (item) => item.setTitle("\u{1F4DA} \u5237\u65B0\u4E13\u4E1A\u8BCD\u5E93 (\u2318\u2325\u21E7G)").onClick(() => new GlossaryRefreshModal(this.app, this).open())
      );
      menu.addSeparator();
      menu.addItem(
        (item) => item.setTitle("\u26AA \u5F7B\u5E95\u5173\u95ED\u5F15\u64CE\uFF08\u56DE\u5F52 0 MB\uFF09").onClick(async () => {
          await shutdownDaemonIfIdle(this.settings.daemonBaseUrl);
          await this.refreshStatus();
        })
      );
    } else {
      menu.addItem(
        (item) => item.setTitle("\u23F8 \u6682\u505C / \u6062\u590D\u5F55\u5236 (\u2318\u2325\u21E7P)").onClick(() => this.togglePause())
      );
      menu.addItem(
        (item) => item.setTitle("\u{1F516} \u63D2\u5165\u91CD\u70B9\u6807\u8BB0 (\u2318\u2325\u21E7M)").onClick(() => this.insertBookmark())
      );
      menu.addItem(
        (item) => item.setTitle("\u23F9 \u505C\u6B62\u5E76\u5C01\u7248\uFF083\u79D2\u53CC\u6309\u786E\u8BA4\uFF09").onClick(() => this.stopRecordingGuarded())
      );
      menu.addSeparator();
      menu.addItem(
        (item) => item.setTitle("\u{1F4DA} \u5237\u65B0\u4E13\u4E1A\u8BCD\u5E93 (\u2318\u2325\u21E7G)").onClick(() => new GlossaryRefreshModal(this.app, this).open())
      );
    }
    menu.showAtMouseEvent(evt);
  }
  async refreshStatus() {
    try {
      const r = await localHttpRequest(this.settings.daemonBaseUrl, "/v1/health", "GET", void 0, 450);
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
        const prefix = st === "STOP_ARMED" ? "\u23F3 \u518D\u6309\u786E\u8BA4\u505C" : "\u{1F534} REC";
        this.statusBarEl.addClass("is-recording");
        this.statusBarEl.setText(`${prefix} ${mm}:${ss} \xB7 ${spks}\u4EBA \xB7 ${chars}\u5B57`);
      } else if (st === "PAUSED") {
        this.statusBarEl.addClass("is-paused");
        this.statusBarEl.setText("\u23F8 VoxVault \u5DF2\u6682\u505C");
      } else if (st === "FINALIZING") {
        this.statusBarEl.addClass("is-paused");
        this.statusBarEl.setText("\u{1F504} \u6821\u51C6\u5C01\u7248\u4E2D\u2026");
      } else {
        const remMin = Math.max(
          0,
          Math.round(((d.idle_auto_shutdown_sec ?? 900) - (d.idle_seconds ?? 0)) / 60)
        );
        this.statusBarEl.setText(`\u{1F399} VoxVault \u5F85\u547D (${remMin}m\u540E\u5F52\u96F6)`);
      }
    } catch {
      this.lastKnownState = "DORMANT";
      this.statusBarEl.removeClass("is-recording", "is-paused");
      this.statusBarEl.addClass("is-dormant");
      this.statusBarEl.setText("\u26AA VoxVault \u4F11\u7720(0MB)");
    }
  }
  async startRecording() {
    const activeFile = this.app.workspace.getActiveFile();
    if (!activeFile) {
      new import_obsidian4.Notice("\u8BF7\u5148\u6253\u5F00\u6216\u65B0\u5EFA\u4E00\u7BC7\u7B14\u8BB0\uFF0C\u518D\u6309 \u2318\u2325\u21E7R \u542F\u52A8\u5F55\u5236", 3500);
      return;
    }
    if (this.settings.autoBootstrapOnHotkey) {
      const ok = await ensureDaemonRunning(this.settings.daemonBaseUrl, this.settings.launchdLabel);
      if (!ok) return;
    } else if (!await isDaemonAlive(this.settings.daemonBaseUrl)) {
      new import_obsidian4.Notice("\u26AA VoxVault \u5F15\u64CE\u672A\u542F\u52A8\uFF0C\u8BF7\u5148\u70B9\u51FB\u72B6\u6001\u680F\u5524\u9192\u5F15\u64CE", 4e3);
      return;
    }
    const health = await localHttpRequest(this.settings.daemonBaseUrl, "/v1/health");
    if (health.data?.state && health.data.state !== "IDLE") {
      new import_obsidian4.Notice(
        `\u26A0 \u5DF2\u6709\u7B14\u8BB0\u300A${health.data.session?.note_title ?? ""}\u300B\u6B63\u5728\u540E\u53F0\u5F55\u5236\u4E2D\uFF0C\u672A\u91CD\u590D\u542F\u52A8\uFF08\u5982\u9700\u7ED3\u675F\u8BF7\u53CC\u6309 \u2318\u2325\u21E7S\uFF09`,
        5e3
      );
      return;
    }
    const now = /* @__PURE__ */ new Date();
    const pad = (n) => String(n).padStart(2, "0");
    const stamp = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}_${pad(now.getHours())}${pad(now.getMinutes())}`;
    const parentDir = activeFile.parent?.path && activeFile.parent.path !== "/" ? activeFile.parent.path : "";
    const subFolder = parentDir ? `${parentDir}/${this.settings.transcriptSubfolder}` : this.settings.transcriptSubfolder;
    if (!this.app.vault.getAbstractFileByPath(subFolder)) {
      await this.app.vault.createFolder(subFolder);
    }
    const relPath = `${subFolder}/${stamp}_${activeFile.basename}_\u9010\u5B57\u7A3F.md`;
    const companionFile = await this.app.vault.create(relPath, "");
    await this.app.vault.append(activeFile, `

## \u5B9E\u65F6\u8BED\u97F3\u9010\u5B57\u7A3F
![[${relPath}]]
`);
    try {
      const sideLeaf = this.app.workspace.getLeaf("split", "vertical");
      await sideLeaf.openFile(companionFile, { active: false });
    } catch {
    }
    const noteContent = await this.app.vault.cachedRead(activeFile);
    const fm = this.app.metadataCache.getFileCache(activeFile)?.frontmatter ?? {};
    const noteHotwords = [
      activeFile.basename,
      ...Array.isArray(fm.tags) ? fm.tags : [],
      ...Array.isArray(fm.keywords) ? fm.keywords : [],
      ...fm.company ? [String(fm.company)] : []
    ];
    const adapter = this.app.vault.adapter;
    const absPath = adapter.getFullPath(relPath);
    const res = await localHttpRequest(
      this.settings.daemonBaseUrl,
      "/v1/session/start",
      "POST",
      {
        target_md_path: absPath,
        parent_note: `[[${activeFile.basename}]]`,
        note_title: activeFile.basename,
        note_excerpt: noteContent.slice(0, 500),
        note_hotwords: noteHotwords,
        audio_mode: this.settings.defaultAudioMode
      },
      1e4
    );
    if (res.status === 409) {
      new import_obsidian4.Notice("\u26A0 \u540E\u53F0\u5DF2\u6709\u5F55\u5236\u8FDB\u884C\u4E2D\uFF0C\u672A\u91CD\u590D\u542F\u52A8", 4500);
    } else if (res.status === 200) {
      const sectors = (res.data?.matched_sectors || []).join("\u3001") || "\u901A\u7528\u57FA\u7840\u8BCD\u5E93";
      new import_obsidian4.Notice(
        `\u{1F534} \u672C\u673A\u5B9E\u65F6\u8F6C\u5F55\u5DF2\u542F\u52A8\uFF08\u547D\u4E2D\u4E3B\u9898\uFF1A${sectors} \xB7 ${res.data?.hotwords_count ?? 0} \u8BCD\uFF09
\u73B0\u5728\u53EF\u81EA\u7531\u5207\u4EFB\u4F55\u7A97\u53E3\uFF0C\u7EDD\u4E0D\u4E2D\u65AD\uFF01`,
        4500
      );
    } else {
      new import_obsidian4.Notice(`\u274C \u542F\u52A8\u5931\u8D25 (${res.status})`, 5e3);
    }
    await this.refreshStatus();
  }
  async stopRecordingGuarded() {
    if (!await isDaemonAlive(this.settings.daemonBaseUrl)) {
      new import_obsidian4.Notice("\u5F53\u524D\u6CA1\u6709\u6B63\u5728\u8FDB\u884C\u7684\u5F55\u97F3", 2500);
      return;
    }
    const now = Date.now();
    if (now > this.stopArmUntil) {
      this.stopArmUntil = now + 3e3;
      const r = await localHttpRequest(this.settings.daemonBaseUrl, "/v1/session/stop", "POST", {
        confirm: false
      });
      if (r.data?.action === "not_recording") {
        this.stopArmUntil = 0;
        new import_obsidian4.Notice("\u5F53\u524D\u6CA1\u6709\u6B63\u5728\u8FDB\u884C\u7684\u5F55\u97F3", 2500);
        return;
      }
      new import_obsidian4.Notice("\u23F3 \u9632\u8BEF\u89E6\u786E\u8BA4\uFF1A\u8BF7\u5728 3 \u79D2\u5185\u518D\u6309\u4E00\u6B21 \u2318\u2325\u21E7S \u786E\u8BA4\u7ED3\u675F\u5F55\u97F3\uFF08\u5F53\u524D\u4ECD\u5728\u7EE7\u7EED\u5F55\u5165\uFF09", 3e3);
      await this.refreshStatus();
      return;
    }
    this.stopArmUntil = 0;
    await localHttpRequest(this.settings.daemonBaseUrl, "/v1/session/stop", "POST", { confirm: true });
    new import_obsidian4.Notice("\u2705 \u5DF2\u786E\u8BA4\u505C\u6B62\uFF1A\u6B63\u5728\u5B8C\u6210\u5C3E\u53E5\u987A\u6ED1\u30012\u79D2\u5168\u5C40\u58F0\u7EB9\u6821\u51C6\u5E76\u91CA\u653E 4.8GB \u663E\u5B58\u2026", 4500);
    await this.refreshStatus();
  }
  async togglePause() {
    if (!await isDaemonAlive(this.settings.daemonBaseUrl)) return;
    const r = await localHttpRequest(this.settings.daemonBaseUrl, "/v1/session/pause", "POST", {});
    if (r.status === 200) {
      new import_obsidian4.Notice(r.data?.state === "PAUSED" ? "\u23F8 \u5F55\u97F3\u5DF2\u6682\u505C\uFF08\u540C\u4E00\u7B14\u8BB0\u9501\u5B9A\u4E2D\uFF09" : "\u{1F534} \u5F55\u97F3\u5DF2\u6062\u590D\u7EED\u5199", 2500);
      await this.refreshStatus();
    }
  }
  async insertBookmark() {
    if (!await isDaemonAlive(this.settings.daemonBaseUrl)) return;
    const r = await localHttpRequest(this.settings.daemonBaseUrl, "/v1/session/mark", "POST", {
      label: "\u91CD\u70B9\u6807\u8BB0"
    });
    if (r.status === 200) {
      new import_obsidian4.Notice(`\u{1F516} \u5DF2\u5728 [${r.data?.ts}] \u63D2\u5165\u91CD\u70B9\u6807\u8BB0`, 2e3);
    }
  }
  async handleTranscriptModify(file) {
    const cache = this.app.metadataCache.getFileCache(file);
    const fm = cache?.frontmatter;
    if (!fm || fm.type !== "voxvault-transcript" || fm.status !== "finalized") return;
    if (!await isDaemonAlive(this.settings.daemonBaseUrl)) return;
    if (fm.speakers && typeof fm.speakers === "object") {
      const serialized = JSON.stringify(fm.speakers);
      const prevSer = this.lastSpeakerYamlMap.get(file.path);
      this.lastSpeakerYamlMap.set(file.path, serialized);
      if (prevSer && prevSer !== serialized) {
        const absPath = this.app.vault.adapter.getFullPath(file.path);
        const r = await localHttpRequest(this.settings.daemonBaseUrl, "/v1/speakers/rename", "POST", {
          target_md_path: absPath,
          speakers: fm.speakers
        });
        if (r.status === 200 && (r.data?.replaced_count ?? 0) > 0) {
          new import_obsidian4.Notice(`\u2705 \u5DF2\u6279\u91CF\u66F4\u65B0 ${r.data.replaced_count} \u5904\u53D1\u8A00\u4EBA\u540D\u79F0`, 3e3);
        }
      }
    }
    if (!this.settings.enableEditFeedbackPrompt) return;
    const current = await this.app.vault.cachedRead(file);
    const prev = this.lastTranscriptSnapshot.get(file.path);
    this.lastTranscriptSnapshot.set(file.path, current);
    if (!prev || prev === current) return;
    const diffRes = await localHttpRequest(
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
};
