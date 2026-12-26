<div align="center">

# 🎙 VoxVault

**专为 Apple Silicon Mac × Obsidian 打造的零常驻、100% 本机离线多说话人实时 AI 转录与自适应专业词库系统**

[![macOS Apple Silicon](https://img.shields.io/badge/macOS-Apple%20Silicon%2014.4%2B-000000?logo=apple)](https://github.com/CharlesFrantic/voxvault)
[![Obsidian Plugin](https://img.shields.io/badge/Obsidian-原生双栏插件-7C3AED?logo=obsidian)](https://obsidian.md)
[![MLX Powered](https://img.shields.io/badge/推理引擎-Apple%20MLX%20100%25%20本机-D97757)](https://github.com/ml-explore/mlx)
[![License: MIT](https://img.shields.io/badge/License-MIT-2C6E52.svg)](LICENSE)

**[English](README.md)** | **简体中文** | **[完整交互式架构与部署手册 (HTML)](docs/manual-zh.html)** | **[英文架构文档](docs/architecture.md)**

</div>

---

## 为什么做 VoxVault？

当你在 MacBook Pro 上用 **Obsidian** 记录**大学课堂、考研网课、技术架构评审、产品复盘、用户访谈、商业咨询或涉密会议**时，现有方案往往存在三大痛点：

1. **语音输入法强绑定光标焦点**：切去浏览器查资料、翻 PPT、改代码或回消息，录音立刻中断或把文字灌进错误的窗口。
2. **商业云端转写按月收费且数据上云**：主流会员或订阅制年费 **¥600 – ¥2,400+/年**，不仅有月度时长限制，所有私密对话和未公开资料也必须上传至第三方服务器。
3. **传统本地 Whisper 工具体验割裂**：中文同音错字多、静音易幻觉复读、缺少多说话人分离，且需要手动导出粘贴回 Obsidian。

**VoxVault 在 Apple Silicon Mac 上彻底解决以上全部痛点：**

- **零后台常驻（闲置 `0 进程 / 0 MB`）**：平时不占任何后台内存和电量；在 Obsidian 按下 `⌘⌥⇧R` 约 1.5 秒无感唤醒独立引擎；录音期间任意切屏甚至误关 Obsidian 均不断录；停录后立即释放 4.8 GB 显存，空闲 15 分钟自动退出归零。
- **100% 本机离线闭环（飞行模式可用）**：采音、VAD、声纹、实时转写（`Qwen3-ASR-1.7B-6bit`）与上下文顺滑（`Qwen3-8B-4bit No-Think`）全部在本机执行，**语音永不离开你的 Mac**。
- **忠实原意的「类端侧输入法」顺滑**：自动去除“呃、啊、那个”等口头禅与结巴卡壳、修正专业词同音错字，同时配备**代码级数字守恒与长度变化率护栏**——100% 保留原始数字、区间与发言人口语态度，绝不擅自概括失真。
- **多说话人实时分离与角色标注**：线上会议/网课通过 macOS 14.4+ 原生 Core Audio Process Tap 物理分离 `[我方]`（麦克风）与 `[对方-A/B]`（系统声），**免 BlackHole 虚拟驱动、不拉 AI 机器人入会**；线下课堂/圆桌结合 10 秒个人声纹锚点 + `3D-Speaker CAM++`（35 MB）实时分人，停录后 2 秒全局谱聚类二次校准，改一行 YAML 真名即可全文批量替换。
- **自适应专业词库（Lexicon Forge）**：不到 1 秒增量扫描你的本地课件、PDF、Markdown 或项目文档，自动屏蔽代码/缓存噪声并提纯专属行业/学科术语与同音错词表，开录瞬间按当前笔记主题动态装配 120 词热词注入模型，并支持“手动改错一次、终身自动记住”。
- **Obsidian 原生无冲突分屏**：启动后自动在右侧分屏实时滚字且不抢光标，左侧主笔记继续自由输入，完美避开 OneDrive/iCloud 同步冲突。

---

## 市面免费 / 收费方案横向对比

| 核心能力与成本维度 | **VoxVault v3.1（本方案）** | 豆包输入法 / 系统听写 | 飞书妙记 / 通义听悟（主流云端） | 讯飞听见 / Otter.ai / Plaud（付费订阅） | MacWhisper Pro 等本地工具 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **收费模式与时长限制** | **✓ 永久 ¥0 · 无限时长**（无月费、无硬件绑售） | ✓ 免费（无分人与会议导出） | ✗ 免费限额（约 300 分/月或日限）；**会员约 ¥50–69/月**（¥600–800+/年） | ✗ **订阅制 ¥98–198/月**（年费 ¥800–2,400+，部分另购 ¥1,000+ 硬件） | △ 基础版受限；**Pro 买断 ~$30–60**（¥220–450） |
| **切窗口 / 多任务不中断** | **✓ 100% 后台独立存活**（Obsidian 崩溃也不断） | ✗ 切窗即断或灌错字 | ✓ 支持后台录音 | ✓ 支持后台或硬件录音 | △ 部分支持，易丢焦点 |
| **隐私安全 & 纯离线** | **✓ 实时链路 100% 本机闭环**（飞行模式可用） | ✗ 语音上传云端 | ✗ 音频与纪要全在云端 | ✗ 音频与转写全在云端 | ✓ 本地离线 |
| **中文专业词 & 忠实顺滑** | **✓ 极高**（Qwen3-ASR + 自适应词库 + 8B 护栏） | ✓ 极高（不支持自定义资料词库） | ✓ 极高（易把口语过度改写） | ✓ 较好（热词量常受套餐限制） | ✗ 中文同音错字多、无上下文顺滑 |
| **多说话人区分** | **✓ 物理双轨 + CAM++ 声纹 + 全局校准** | ✗ 不支持 | ✓ 云端声纹分离 | ✓ 云端声纹分离 | △ 多数较慢或需另配 |
| **Obsidian 与 AI 闭环** | **✓ 原生伴生分屏 + 重点标记 + 0 冲突直出 MD** | △ 边写边录会抢光标 | ✗ 需手动导出粘贴 | ✗ 需手动导出 | △ 手动导入为主 |
| **平时系统资源占用** | **✓ 零后台常驻（闲置 0 进程 / 0 MB）** | 常驻输入法进程 | 浏览器 / 客户端常驻 | 客户端 / 硬件同步 | 常驻菜单栏占显存 |

> **长期成本速算**：按每周听课、开会或访谈 10 小时（约 500 小时/年）计，主流付费云端转写工具年支出约 **¥600 – ¥2,400/年**（三年累计 ¥1,800 – ¥7,200），且音频持续上传云端；VoxVault 依托你已有的 Apple Silicon Mac，**一次部署、永久 ¥0 成本、无限时长、100% 本地隐私可控**。

---

## 典型使用场景

- 🎓 **大学听课 / 考研网课 / 学术讲座**：自动区分 `[主讲·教授]` 与 `[提问同学]`，考点处盲按 `⌘⌥⇧M` 打重点锚点，课后直接把逐字稿交给 AI 生成复习提纲与知识卡片。
- 💻 **软件研发 / 技术架构评审 / 产品复盘**：原生双轨直采系统声，无需拉 AI 机器人进腾讯/飞书/Zoom 会议室，精准还原 `Kubernetes`、`KV-Cache`、`RAG`、`FastAPI`、`P99 延迟`、`A/B 测试` 等中英混杂术语。
- 🎙 **用户访谈 / 商业咨询 / 媒体采编**：10 秒个人声纹自动区分提问者与多位受访者，防误触双按停止 + 本地 WAL/FLAC 断电恢复，确保两小时深度访谈万无一失。
- 🔒 **涉密法务医疗会 / 高铁飞机无网办公**：全程离线不联网，断网 1.5 秒冷启动照常工作，杜绝商业与隐私泄露风险。

---

## 系统全景架构

```mermaid
flowchart TB
    subgraph L1["Layer 1 · 控制面（零常驻按需自举）"]
        OBS["Obsidian Bridge 插件<br/>⌘⌥⇧R 唤醒+开录 · ⌘⌥⇧S×2 防误触停 · ⌘⌥⇧G 刷词库"]
        CLI["终端 CLI / 自动化<br/>voxvault up / down / status"]
        MB["macOS 菜单栏哨兵<br/>随引擎同生共灭"]
    end

    subgraph L2["Layer 2 · Apple Silicon 异构纯本机引擎"]
        subgraph ECORE["E-Cores + ANE 低功耗域 (<0.3W · 零 GPU 唤醒)"]
            CAP["零拷贝环形缓冲<br/>麦克风[我方] + 原生 Swift Process Tap[对方]"]
            VAD["Silero-VAD v5 (ONNX)<br/>静音门控阻断"]
            DIAR["3D-Speaker CAM++ (35MB)<br/>10秒本人声纹锚点 + 在线聚类"]
            CAP --> VAD --> DIAR
        end
        subgraph GPU["Metal GPU 单队列脉冲推理域 (~6.3GB 峰值)"]
            ASR["Qwen3-ASR-1.7B-6bit (MLX)<br/>~1.4GB · 动态 120 词热词注入"]
            FP["0.1ms 前置规则快通道<br/>50%+ 干净句直接定稿省 GPU"]
            REF["Qwen3-8B-4bit No-Think (Diff-Only)<br/>~4.8GB · 数字守恒 & 长度熔断护栏"]
            WR["原子节流写入器<br/>2.5s 合并落盘 · 防云盘冲突"]
            ASR --> FP
            FP -- "高置信干净句 (50%+)" --> WR
            FP -- "需去赘词/纠偏" --> REF --> WR
        end
        DIAR --> ASR
    end

    subgraph L3["Layer 3 · 自适应专业词库引擎 (Lexicon Forge)"]
        LEX["本地课件/资料扫描 (<1s 元数据指纹)<br/>本机 8B / 局域网 Ollama / 云端 API -> 动态 120 词路由"]
    end

    subgraph L4["Layer 4 · 本地灾备与 Obsidian 输出"]
        WAL["~/.voxvault/ (绝不进云盘同步)<br/>wal.sqlite + 16kHz FLAC + my_voiceprint.npy"]
        MD["Obsidian 知识库<br/>主笔记 ◀── ![[transcripts/带说话人逐字稿.md]]"]
    end

    OBS -- "launchctl kickstart + 127.0.0.1:18765" --> L2
    CLI --> L2
    LEX -. "开录热注入 120 热词 + 同音映射表" .-> GPU
    WR --> WAL
    WR --> MD
```

---

## 环境要求

- **硬件**：Apple Silicon Mac（`M1` / `M2` / `M3` / `M4`），推荐 **16 GB 及以上统一内存**（24 GB / 32 GB+ 多任务体验最佳）。
- **系统**：**macOS 14.4+**（原生 Core Audio Process Tap 抓系统音频所需，免装任何虚拟声卡）。
- **基础软件**：Python **3.11+**（推荐 3.12）、Xcode Command Line Tools（`xcode-select --install`）、Obsidian 桌面端。
- **磁盘空间**：约 7 GB 用于本地离线缓存模型。

---

## 一键下载与部署

### 方式一：一行命令远程一键部署（推荐）

```bash
# 国内高速镜像一键安装（清华 PyPI + hf-mirror，推荐国内网络）：
curl -fsSL https://raw.githubusercontent.com/CharlesFrantic/voxvault/main/scripts/install.sh | bash -s -- \
  --mirror \
  --vault "$HOME/Documents/Obsidian Vault" \
  --corpus "$HOME/Documents/Notes"

# 海外 / 国际网络直接安装：
curl -fsSL https://raw.githubusercontent.com/CharlesFrantic/voxvault/main/scripts/install.sh | bash -s -- \
  --vault "$HOME/Documents/Obsidian Vault"
```

### 方式二：克隆仓库后本地一键部署

```bash
git clone https://github.com/CharlesFrantic/voxvault.git
cd voxvault

# 国内网络加 --mirror，海外网络可不加
./scripts/install.sh --mirror \
  --vault "/path/to/你的Obsidian仓库" \
  --corpus "/path/to/你的课件或资料目录"
```

`install.sh` 会自动完成全部 5 步部署：
1. 创建隔离 Python 虚拟环境 `~/.voxvault/venv` 并配置全局命令 `voxvault`。
2. 编译原生 arm64 Swift 系统音频捕获器 `~/.voxvault/bin/voxvault-audio-tap`（自动内嵌 TCC 权限 `Info.plist`）。
3. 下载轻量前端模型（`Silero-VAD v5` 2.1 MB + `CAM++` 27 MB）并预缓存 MLX 双模型（`Qwen3-ASR-1.7B-6bit` + `Qwen3-8B-4bit`）。
4. 自动渲染并注册**零常驻** macOS LaunchAgent（`RunAtLoad=false` / `KeepAlive=false`），开机 0 后台进程。
5. 将预编译好的 **VoxVault Local ASR Bridge** 插件安装到你的 Obsidian 笔记库（无需提前安装 Node.js）。

### 收尾激活（仅需 1 分钟）

1. 打开 **Obsidian → 设置 → 第三方插件 → 启用 `VoxVault Local ASR Bridge`**。
2. *（推荐，线下听课/圆桌场景）* 录制 10 秒个人声纹锚点，单麦也能自动识别 `[我方]`：
   ```bash
   voxvault enroll-me --seconds 10
   ```
3. 在 Obsidian 打开任意笔记，按 **`⌘⌥⇧R`** 即可无感唤醒并开录（首次使用请允许 macOS 弹出的**麦克风**与**仅系统音频**权限）。

---

## 快捷键与日常控制

| 操作 | 快捷键 / 入口 | 说明 |
| :--- | :--- | :--- |
| **一键启动转录** | `⌘` `⌥` `⇧` `R` | 休眠态 1.5s 无感自举唤醒，主笔记插入嵌入块并自动右侧分屏滚字（不抢光标） |
| **防误触停止封版** | `⌘` `⌥` `⇧` `S` × 2 | **3 秒双按确认门控**，杜绝误触中断；停录后 2 秒全局声纹校准并立即释放 4.8 GB 显存 |
| **暂停 / 恢复** | `⌘` `⌥` `⇧` `P` | 保持会话与绑定笔记不解绑 |
| **插入重点标记** | `⌘` `⌥` `⇧` `M` | 随时在当前时间戳插入 `🔖 [重点标记]`，支持全局盲标 |
| **词库管理与刷新** | `⌘` `⌥` `⇧` `G` | 预览当前笔记命中的热词，一键增量/全量刷新专业词库 |
| **立即休眠归零** | Obsidian 状态栏 / `voxvault down` | 非录制态一键彻底退出归零 `0 MB`（录制态锁定禁止误关） |

### 常用 CLI 命令

```bash
voxvault up                                     # 按需唤醒独立后台引擎
voxvault status                                 # 查看运行状态、已加载显存与快通道命中率
voxvault down                                   # 空闲态立即退出回归 0 MB
voxvault enroll-me --seconds 10                 # 录入 10 秒个人声纹锚点
voxvault glossary dry-run                       # 干跑词库防火墙扫描（<1s）
voxvault glossary refresh --scope incremental   # 增量刷新词库（支持 local_8b / lan_llm / cloud）
voxvault recover --latest                       # 意外断电后从本地 SQLite WAL 100% 重建逐字稿
```

---

## 真机实测基准（Apple M4 Max 36 GB）

| 实测项目 | 实测结果 | 说明 |
| :--- | :--- | :--- |
| **日常闲置占用** | **0 进程 / 0 MB** | `RunAtLoad=false`, `KeepAlive=false`，停录 15 分钟自动退场 |
| **纯离线冷启动** | **ASR `1.47s` · 8B `0.72s`** | 前置 `HF_HUB_OFFLINE=1`，消除 HuggingFace 联网等待 |
| **实时转写速度** | **约 5× 实时** | 11.46s 含口语赘词中英混杂语音仅需 2.41s |
| **CAM++ 声纹提取** | **42.6 ms / 句** | 运行于 E-Core/ANE，与 Metal GPU 零争抢 |
| **词库防火墙扫描** | **0.625s 扫 3,635 篇文档** | 元数据指纹扫描，自动跳过 OneDrive 云端占位符与代码文件 |
| **工作态稳态峰值** | **~6.3 GB** | 停录瞬间降至 ~1.5 GB，空闲 15 分钟自动归零 |

---

## 卸载方式

```bash
./scripts/uninstall.sh          # 卸载后台服务与虚拟环境（保留个人配置、词库与历史记录）
./scripts/uninstall.sh --purge  # 彻底清理 ~/.voxvault 全部数据与模型缓存
```

---

## 详细文档与架构手册

- 🌐 **[完整交互式架构部署与运维手册（Claude 浅色风单文件 HTML）](docs/manual-zh.html)**：包含 5 张架构 SVG 图、Obsidian 双栏与菜单栏界面示意图、12 项验收清单及 **10 大真机踩坑微调实录**（下载后本地双击浏览器打开体验最佳）。
- 📘 **[English Documentation (README.md)](README.md)** · **[Architecture Deep-Dive](docs/architecture.md)**

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源，欢迎 Star、Fork 与 PR！
