# Free-Board (Local Blackboard v3.4)

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](./LICENSE)
[![Python 3.10+ Stdlib Only](https://img.shields.io/badge/Python-3.10%2B%20Stdlib%20Only-38bdf8.svg)](https://www.python.org/)
[![Platform: Windows 10/11 First](https://img.shields.io/badge/Windows%2010%2F11-First-10b981.svg)](#快速上手30-秒)

**Zero-Dependency Floating Sidebar & Multi-Stage Local Executor for Web/Cloud LLMs**  
面向网页大模型与云端 AI 助手的**零依赖单栏悬浮本地执行台**——不碰反代、不爬网页、无需 API Key、100% 人工审批触发。专为**用 32K 等免费/短上下文网页大模型低成本驱动本地多阶段 Python 与 FFmpeg 流水线**而设计。

![Free-Board floating beside web AI chat](assets/hero_sidekick.jpg)

## 实录演示：两轮对话跑通 2D → 3D 流水线

![Free-Board demo: two loops from 2D to 3D Ulam spiral video](assets/demo.gif)

> 免费网页版 Gemini + Free-Board 全程实录（变速剪辑，约 42 秒）：
> 1. **第一轮**：描述需求 → 复制 AI 回复 → 「📥 解包」→「▶ 执行」（3.6 秒跑完环境检测 + 2D 乌拉姆螺旋图与 10 秒视频）→「📄 摘要」贴回聊天框 → 打开 `out/` 查看成品。
> 2. **第二轮**：一句话追加“做个 3D 的视频” → 同样三步（15 秒渲染 240 帧 3D 环绕视频）→ 摘要回传，2D 与 3D 成品齐全。
>
> 全程没有 API Key、没有反代，每一次执行都由人工点击触发。

## 界面一览

| 暗色图表实时预览 & 32K 计数 | 并行任务实时输出 & 一键中断 | FFmpeg 2×2 视频关键帧预览 |
| :---: | :---: | :---: |
| ![Preview Benchmark](assets/preview_benchmark.png) | ![Live Console](assets/live_console.png) | ![Video Contact Sheet](assets/video_contact_sheet.png) |

## 核心特性

- **零依赖原生应用体验（无黑框）**：100% Python 标准库（`tkinter`），无需 `pip install`、无需 Node/Electron 或 50MB 打包体积。通过 `pythonw.exe` + 专属图标（`blackboard.ico`）+ Windows `AppUserModelID` + `CREATE_NO_WINDOW` 实现全程无黑框运行、可固定到任务栏、关窗自动终止所有子进程树。
- **单栏置顶悬浮窗（v3.4）**：专为贴在浏览器侧边设计，支持一键置顶（`📌 置顶`）、一键半透（`💧 半透`）、Windows 11 原生暗色标题栏与系统级 HiDPI 清晰字体渲染，自定义 9px 深色窄滚动条。
- **双模式极简主循环**：
  - **网页端复制粘贴模式（32K 短上下文省流）**：一键复制开局 Prompt → 模型用单个四反引号（`` ````text ``）打包 `<<<BB_FILE>>>`、`<<<BB_PATCH>>>` 与 `<<<BB_INBOX>>>` → 点 **「① 📥 解包」→「② ▶ 执行」→「③ 📄 摘要」** 贴回网页聊天框。
  - **本地直连模式**：AI 直接写入脚本与 `_board/inbox.json`，跑完点 **「📋 短反馈」** 复制一句话通知 AI 读盘即可。
- **智能 Token 计量与去重**：顶栏实时显示 `~x.xk/32k` 主线上下文估算；内置 SHA-1 内容指纹去重，重复点击复制同一份摘要不会重复累加；点击「📁 初始化」自动清理临时摘要/队列/计数，且完整保留 `in/`、`work/`、`out/` 与历史日志。
- **支线排障闭环（Side-Branch Debug Mode）**：任务报错时点击 **「🩹 排障包」**，暂停主线 Token 计数并打包极简排障上下文（错误摘要 + 尾部日志 + 带 `>>>` 锚点的出错源码）扔给新窗口修 Bug；修通跑绿后回归主线自动附带折叠后的净改动 Diff（`Side-Branch Net Diff`），将中间试错彻底抹平。
- **多阶段串并行 + 多媒体预览**：支持阶段间串行、阶段内限流并行、`fail_fast` 断点续跑、超时强杀、零脚本只读探针（`list_tree` / `read_files` / `media_probe`）、图像尺寸识别、FFmpeg 2×2 视频联系表预览，以及一键 **「打开文件夹」** 直达 `out/` 查看视频等非预览产物。

## 快速上手（30 秒）

```bash
git clone https://github.com/mhu15314-del/Free-Board.git
cd Free-Board
```

### Windows 10 / 11（推荐，一等公民体验）
- **一键安装桌面 & 开始菜单快捷方式（无黑框 + 专属图标）**：  
  双击运行 `scripts/install_shortcut.bat`，然后从桌面启动 **Local Blackboard**，在任务栏图标上右键选择 **「固定到任务栏」** 即可像原生 exe 一样使用。
- **免安装直接启动**：双击根目录的 `board_gui.bat`（支持将任意项目文件夹拖拽到 `board_gui.bat` 上直接打开）。

### macOS / Linux（基础支持）
> 注：暗色标题栏、HiDPI 缩放钩子与快捷方式安装器为 Windows 专属特性；macOS / Linux 支持核心多阶段执行与基础 Tk 界面。

```bash
# 图形界面
python3 scripts/gui.py --root /path/to/your/project

# 纯终端 CLI 模式
python3 scripts/runner.py --root /path/to/your/project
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
Free-Board/
├── board_gui.bat              # Windows 无黑框一键启动器
├── LICENSE                    # MIT + NO CLAUDE License (MITNC-1.0)
├── PROMPT_FOR_AI.md           # 通用网页大模型开局协议
├── README.md                  # 项目文档
├── assets/                    # README 展示截图与演示 GIF
├── scripts/
│   ├── gui.py                 # 单栏悬浮控制台 v3.4（纯 stdlib tkinter）
│   ├── runner.py              # 多阶段执行引擎 v2.8 & 剪贴板解包器
│   ├── blackboard.ico         # Windows 多尺寸应用图标
│   ├── board_gui.bat          # 无黑框启动脚本
│   └── install_shortcut.bat   # 一键创建桌面/开始菜单快捷方式
├── tests/
│   └── test_runner.py         # 零依赖核心回归测试套件
└── examples/
    └── demo_pipeline/         # 零依赖 4 阶段演示流水线
```

## 许可证

本项目采用 **[MIT + NO CLAUDE License (MITNC-1.0)](./LICENSE)**（`SPDX-License-Identifier: LicenseRef-MITNC-1.0`）：除明确排除的 Anthropic, PBC 及其关联实体外，允许自由使用、修改与分发。
