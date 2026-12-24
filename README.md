# Twin-Tub 双缸半自动洗衣机 (v3.7)

> 给网页 AI 用的半自动洗衣机。原名 Free-Board / Local Blackboard，程序内部（窗口标题、快捷方式、`_board/` 目录、`BB_*` 协议标记）沿用旧名，不影响使用。

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](./LICENSE)
[![Python 3.10+ Stdlib Only](https://img.shields.io/badge/Python-3.10%2B%20Stdlib%20Only-38bdf8.svg)](https://www.python.org/)
[![Platform: Windows & Linux](https://img.shields.io/badge/Platform-Windows%20%26%20Linux-10b981.svg)](#快速上手30-秒)

**The "Twin-Tub" Local Agent for Web LLMs — Zero-Dependency Floating Sidebar & Multi-Stage Local Executor**  
还在冒险用反代，结果跑两步就**爆上下文**吗？面向网页大模型与云端 AI 助手的**零依赖单栏悬浮本地执行台**——让免费 AI 人人可得，不碰反代、不爬网页、无需 API Key、100% 人工审批触发。专为**用 32K 等免费/短上下文网页大模型低成本驱动本地多阶段 Python 流水线**而设计。

![Twin-Tub floating beside web AI chat](assets/hero_sidekick.jpg)

## 实录演示：两轮对话跑通 2D → 3D 流水线

![Twin-Tub demo: two loops from 2D to 3D Ulam spiral video](assets/demo.gif)

> 免费网页版 **Gemini Helium** + Twin-Tub 全程实录（变速剪辑，约 42 秒）：
> 1. **第一轮**：描述需求 → 复制 AI 回复 → 「📥 解包」→「▶ 执行」（3.6 秒跑完环境检测 + 2D 乌拉姆螺旋图与 10 秒视频）→「📄 摘要」贴回聊天框 → 打开 `out/` 查看成品。
> 2. **第二轮**：一句话追加“做个 3D 的视频” → 同样三步（15 秒渲染 240 帧 3D 环绕视频）→ 摘要回传，2D 与 3D 成品齐全。
>
> 全程没有 API Key、没有反代，每一次执行都由人工点击触发。

## 它是什么：一台“半自动洗衣机”（Twin-Tub）

全自动 Agent（Claude Code、Cline、Aider 直连模式）像滚筒洗衣机：放进去就不用管，但要插“API 电源”——按 Token 计费，额度用完就停。

Twin-Tub（双缸）就是一台老式**双缸半自动洗衣机（twin-tub washer）**：

- **洗衣缸 = 网页 AI**：思考、写代码、规划流水线，用你已有的免费网页额度。
- **甩干缸 = 本地 Twin-Tub**：解包、执行、计时、出摘要，用你自己的电脑算力。
- **中间那一下“把衣服挪过去”= 你的点击**：复制 → 解包 → 执行 → 贴回摘要，每一轮都由你亲手确认。
- **支线排障模式**：报错后把极简排障包复制给其他网页 AI 窗口解决，修通后自动附带完整净改动 Diff 回主线，避免主线卡住空烧 Token 和上下文。

这多出来的一下点击不是缺陷，而是刻意设计：它让一个**只有网页聊天框的模型**，安全、合规地变成能驱动本地多阶段任务的半自动 Agent。

### 推荐搭配：强力的免费网页模型

解包协议要求模型严格遵守输出格式，并且一次写出能跑的多阶段脚本，因此**模型越聪明，循环越顺**。推荐搭配 **Gemini Helium** 等新一代免费网页模型：上方演示用的就是网页版 Gemini Helium，2D 和 3D 两轮都是**一次解包、一次执行就跑通**，没有进入排障环节。

较弱的模型也能用，但更容易出现漏标记、JSON 写错等问题。好在解包器会在写入前拦下这些错误，不会把坏文件落盘。

### 解决的两个核心问题

1. **试错执行把上下文挤爆**：免费网页套餐（如 Gemini 免费版）的上下文窗口通常只有 **32K**。哪怕用反代接进 Agent 框架，光系统提示词、工具定义和历史记录就能先占掉大半个窗口；再经过几轮“报错 → 贴日志 → 改 → 再报错”，模型就开始遗忘前面的改动。Twin-Tub 用三招把上下文压到极致：
   - **结构化摘要**：只回传状态、耗时、产物和尾部日志，不贴整段输出；内容指纹去重，重复复制不重复计数。
   - **支线排障**：报错时把最小排障包丢到新对话里修，修好后只把**净改动 Diff** 带回主线，中间试错不占主线上下文。
   - **实时计量**：顶栏 `~x.xk/32k` 随时提醒还剩多少空间。
2. **反代违反用户协议**：把网页版 AI 逆向成 API（各类 chat2api / 网页反代项目）通常违反服务条款，有封号风险，接口也随网页改版频繁失效。Twin-Tub **不登录、不抓包、不模拟请求**，你和 AI 之间只隔着一个系统剪贴板，和你手动复制粘贴完全一样。

### 额外用法：配合 Gemini Agent 当本地执行器

像 **Gemini Agent** 这类工具已经能直接读写本地文件，但还**不能直接跑代码**。切换到**本地直连模式**后，Twin-Tub 刚好补上最后一块拼图：

1. 让 AI 直接把脚本和 `_board/inbox.json` 写进工作区；
2. 你在 Twin-Tub 里点 **「▶ 执行」** 跑完流水线；
3. 点 **「📋 短反馈」** 复制一句话通知 AI 读 `_board/latest.md` 接着干。

不用解包、不用粘贴代码，既省事又保留人工点击审批的安全边界。

### 与同类方案对比

| | **Twin-Tub** | 网页反代 / chat2api 类 | MCP SuperAssistant 类浏览器扩展 | Aider 复制粘贴模式 | 全自动 Agent（Claude Code / Cline 等） |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 使用的模型 | 任意网页 AI | 特定网站 | 适配过的网站 | 任意网页 AI | API 模型 |
| 需要 API Key / 付费 | ❌ | ❌ | ❌ | ❌ | ✅ |
| 服务条款风险 | 无（纯剪贴板） | **高** | 低（扩展注入网页） | 无 | 无 |
| 安装依赖 | Python 标准库 | 视项目而定 | 浏览器扩展 + Node 代理 + MCP 服务 | `pip install aider-chat` | Node / IDE 插件 |
| 网页改版是否会失效 | 不会 | 经常 | 可能（依赖页面结构） | 不会 | 不涉及 |
| 擅长的事 | **多阶段脚本 / 媒体流水线执行** | 把网页 AI 当 API 用 | 让网页 AI 调用 MCP 工具 | **改代码 + Git 提交** | 端到端自主开发 |
| 执行与回传 | 串并行阶段、超时强杀、摘要回传 | — | 工具调用结果自动回填 | 主要是改文件，执行需另行操作 | 全自动 |
| 上下文节省设计 | 摘要去重 + 支线排障 + 计量 | — | 无专门设计 | Repo map | 自动压缩 |
| 人工确认 | 每轮都要（刻意设计） | — | 可选自动执行 | 每轮都要 | 可选 |

**一句话总结**：想让网页 AI 帮你**改代码**，选 Aider 复制粘贴模式；想让网页 AI **调用现成工具**，选 MCP SuperAssistant；想让网页 AI **写一条本地流水线并反复跑通、出成品**（数据处理、批量图片、FFmpeg 视频），又不想装任何东西、不想碰 API 和反代，就用 Twin-Tub。

## 界面一览

| 暗色图表实时预览 & 32K 计数 | 并行任务实时输出 & 一键中断 | FFmpeg 2×2 视频关键帧预览 |
| :---: | :---: | :---: |
| ![Preview Benchmark](assets/preview_benchmark.png) | ![Live Console](assets/live_console.png) | ![Video Contact Sheet](assets/video_contact_sheet.png) |

## 核心特性

- **零依赖原生应用体验**：100% Python 标准库（`tkinter`），无需 `pip install`、无需 Node/Electron 或 50MB 打包体积。
  - **Windows**：`pythonw.exe` + 专属图标（`blackboard.ico`）+ `AppUserModelID` + `CREATE_NO_WINDOW` 全程无黑框、可固定到任务栏、关窗自动终止所有子进程树。
  - **Linux**：自动匹配已安装的中文字体与等宽字体（`Noto Sans CJK SC` / `JetBrains Mono` 等）、自动读取 `Xft.dpi` / `GDK_SCALE` 适配 HiDPI、支持 `wl-copy`/`wl-paste` 与 `xclip`/`xsel` 剪贴板防丢、内置 `blackboard.png` 与 `StartupWMClass=TwinTub` Dock 图标聚合，以及一键 `.desktop` 安装器。
- **单栏置顶悬浮窗（v3.7）**：专为贴在浏览器侧边设计，支持一键置顶（`📌 置顶`）、一键半透（`💧 半透`）、Windows 11 原生暗色标题栏与自定义 9px 深色窄滚动条。
- **双模式极简主循环**：
  - **网页端复制粘贴模式（32K 短上下文省流）**：一键复制开局 Prompt → 模型用单个四反引号（`` ````text ``）打包 `<<<BB_FILE>>>`、`<<<BB_PATCH>>>` 与 `<<<BB_INBOX>>>` → 点 **「① 📥 解包」→「② ▶ 执行」→「③ 📄 摘要」** 贴回网页聊天框。
  - **本地直连模式**：AI 直接写入脚本与 `_board/inbox.json`，跑完点 **「📋 短反馈」** 复制一句话通知 AI 读盘即可。
- **智能 Token 计量与去重**：顶栏实时显示 `~x.xk/32k` 主线上下文估算；内置 SHA-1 内容指纹去重，重复点击复制同一份摘要不会重复累加；点击「📁 初始化」自动清理临时摘要/队列/计数，且完整保留 `in/`、`work/`、`out/` 与历史日志。
- **支线排障闭环（Side-Branch Debug Mode）**：任务报错时点击 **「🩹 排障包」**，暂停主线 Token 计数并打包极简排障上下文（错误摘要 + 尾部日志 + 带 `>>>` 锚点的出错源码）扔给新窗口修 Bug；修通跑绿后回归主线自动附带折叠后的净改动 Diff（`Side-Branch Net Diff`），将中间试错彻底抹平。
- **多阶段串并行 + 多媒体预览**：支持阶段间串行、阶段内限流并行、`fail_fast` 断点续跑、超时强杀进程树、零脚本只读探针（`list_tree` / `read_files` / `media_probe`）、图像尺寸识别、FFmpeg 2×2 视频联系表预览，以及一键 **「打开文件夹」** 直达 `out/` 查看视频等非预览产物。

## 快速上手（30 秒）

```bash
git clone https://github.com/mhu15314-del/Twin-Tub.git
cd Twin-Tub
```

### Windows 10 / 11
- **一键安装桌面 & 开始菜单快捷方式（无黑框 + 专属图标）**：  
  双击运行 `scripts/install_shortcut.bat`，然后从桌面启动 **Local Blackboard**（快捷方式沿用旧名），在任务栏图标上右键选择 **「固定到任务栏」** 即可像原生 exe 一样使用。
- **免安装直接启动**：双击根目录的 `board_gui.bat`（支持将任意项目文件夹拖拽到 `board_gui.bat` 上直接打开）。

### Linux（原生桌面支持）
- **前置检查**：大多数发行版自带 Python 3，如未安装 Tk 图形库，先执行对应命令：
  ```bash
  # Ubuntu / Debian（可选安装 wl-clipboard 或 xclip 增强 Wayland/X11 剪贴板持久性）
  sudo apt install python3-tk
  # Fedora / RHEL
  sudo dnf install python3-tkinter
  # Arch / Manjaro
  sudo pacman -S tk
  ```
- **一键安装应用菜单 & 桌面快捷方式（含专属图标与 Dock 聚合）**：
  ```bash
  bash scripts/install_linux_desktop.sh
  ```
- **直接启动（后台脱离终端，支持传参打开指定项目）**：
  ```bash
  ./board_gui.sh /path/to/your/project

  # 纯终端 CLI 模式
  python3 scripts/runner.py --root /path/to/your/project
  ```

### macOS
```bash
# 图形界面（或 ./board_gui.sh /path/to/your/project）
python3 scripts/gui.py --root /path/to/your/project
```

### 运行回归测试
```bash
python -m unittest discover -s tests -p "test_*.py" -v
```

## 安全边界说明

- **解包防误操作**：硬拦截 `../`、绝对路径与 `_board/` 内部目录写入；对 `.py` / `.json` 做语法预检；覆写非 `work/` 已有文件或跨工作区 `cwd` 时弹出人工审批；重复粘贴已应用补丁自动幂等跳过。
- **执行信任边界**：本工具是“人工审批防误操作”控制台而非 OS 级沙箱——点击执行后，脚本将以当前用户权限运行，请务必在执行前核对队列详情中的命令与路径。

## 目录结构

```text
Twin-Tub/
├── .github/
│   └── workflows/
│       └── ci.yml                 # Ubuntu & Windows 自动回归测试 CI
├── board_gui.bat                  # Windows 无黑框一键启动器
├── board_gui.sh                   # Linux / macOS 后台无终端启动器
├── LICENSE                        # MIT + NO CLAUDE License (MITNC-1.0)
├── PROMPT_FOR_AI.md               # 通用网页大模型开局协议
├── README.md                      # 项目文档
├── ROADMAP_EXTENSIONS.md          # 未来拓展设计（Agent 插件化 & 语音副驾）
├── assets/                        # README 展示截图与演示 GIF
├── scripts/
│   ├── gui.py                     # 单栏悬浮控制台 v3.7（纯 stdlib tkinter，含三步支线排障亮灯引导）
│   ├── runner.py                  # 多阶段执行引擎 v2.9 & 剪贴板解包器
│   ├── blackboard.ico             # Windows 多尺寸应用图标
│   ├── blackboard.png             # Linux / macOS 窗口与 Dock 图标
│   ├── board_gui.bat              # Windows 无黑框启动脚本
│   ├── install_shortcut.bat       # Windows 桌面/开始菜单快捷方式安装器
│   └── install_linux_desktop.sh   # Linux XDG 应用菜单/桌面快捷方式安装器
├── tests/
│   └── test_runner.py             # 零依赖核心回归测试套件（8 项）
└── examples/
    └── demo_pipeline/             # 零依赖 4 阶段演示流水线
```

## 许可证

本项目采用 **[MIT + NO CLAUDE License (MITNC-1.0)](./LICENSE)**（`SPDX-License-Identifier: LicenseRef-MITNC-1.0`）：除明确排除的 Anthropic, PBC 及其关联实体外，允许自由使用、修改与分发。
