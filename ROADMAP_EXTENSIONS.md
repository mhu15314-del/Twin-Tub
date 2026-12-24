# Twin-Tub 未来拓展方向设计文档

> **总原则（不可破坏的底线）**：Twin-Tub 主程序（`scripts/runner.py` + `scripts/gui.py`）始终保持 **100% Python 标准库、零第三方依赖、双击即跑、纯人工审批**。所有进阶能力均通过**可选薄外挂（Plugin / CLI 钩子 / MCP 适配层）**挂载，绝不反向污染核心体积与开箱体验。

---

## 方向一：向 Agent 插件化发展（重型批处理执行台 + 上下文减压阀）

### 1. 定位与错位竞争（不与通用 Shell MCP 撞车）
主流 Coding Agent（Claude Code、OpenCode、Codex、Cursor）已原生具备终端和文件工具，桌面端也有成熟的通用 Shell/Filesystem MCP。Twin-Tub **不做通用 `run_command` 替代品**，而是切入全自动 Agent 的三个高频痛点：

1. **长耗时/多媒体批处理的可视化人工闸门**：多阶段渲染（FFmpeg / PyCairo / 数据清洗 / 训练脚本）执行前可一眼核对全部命令，执行中实时看日志与 2×2 视频关键帧联系表，失控时一键强杀整棵子进程树。
2. **上下文与 Token 减压阀**：不把几千行终端进度条回灌给 Agent，只返回高度压缩的结构化摘要（状态、耗时、折叠 File Diff、图片尺寸、尾部日志与 3–5 行 `Error Digest`）。
3. **跨模型支线排障与净 Diff 抹平（Context Squash）**：把 `git checkout -b fix` → `squash merge` 搬到 Agent 上下文管理上——主线昂贵/短窗口模型遇错冻结，报错包可丢给外部免费/低价模型修，修绿后用 `difflib` 精确算出**净改动 Diff** 归还主线并衔接断点续跑。

### 2. 零侵入架构（薄 MCP Server / Agent Skill）
直接复用 `scripts/runner.py` 的 `WorkspaceContext` 隔离引擎，新增可选目录 `extensions/mcp_server/`，对外仅暴露 **5 个极简高内聚工具**（而非零散底层命令）：

| 工具名 | 作用 | 底层复用函数 |
| :--- | :--- | :--- |
| `enqueue_pipeline` | 校验并写入 `_board/inbox.json`（不自动执行，等待悬浮窗人工点击审批） | `runner.save_inbox_pipeline` |
| `get_latest_summary` | 读取压缩后的 `_board/latest.md`（可选附带 `context_dump.md`） | `runner.build_clipboard_summary` |
| `build_debug_pack` | 失败时生成极简支线排障包（Error Digest + 90 行尾日志 + 带 `>>>` 源码锚点） | `runner.build_debug_sidequest_pack` |
| `get_sidebranch_net_diff` | 支线跑绿后生成净改动 Diff，将中间试错彻底抹平 | `runner.build_sidebranch_net_diff` |
| `list_artifacts_summary` | 返回 `out/` 产物清单与多媒体元数据（分辨率、时长、帧率） | `runner.inspect_media_files` |

**协作模式**：
- **纯 Skill 模式（零额外进程）**：只需给 Claude Code / OpenCode / Gemini Agent 挂一份标准 `SKILL.md`，教它写脚本和 `_board/inbox.json`，人点悬浮窗执行并回传短反馈。
- **薄 MCP 模式（可选 `pip install mcp`）**：适合希望 Agent 主动拉取压缩摘要与净 Diff 的用户，但**执行触发权依然留在 Twin-Tub 桌面悬浮窗**。

---

## 方向二：面向免费网页用户的可选语音外挂（伪 Vibe Coding 副驾）

### 1. 核心产品洞察：不是“本地输入法”，而是“结果摘要 + 语音追问合体”
如果只是把语音识别做成打字替代品，会直接和 Windows `Win + H`、macOS 听写以及网页聊天框自带语音撞车，且本地小模型对中英混杂技术词识别不如云端。

Twin-Tub 语音拓展真正的爽点在于**把“回传本轮摘要”与“口述下一轮需求”合成一次 `Ctrl+V`**：

1. 用户在悬浮窗看完 `out/` 里的图表或 2×2 视频预览；
2. 按住悬浮窗快捷键/语音按钮口述一句需求（例如：“把背景调暗一点，帧率改 60，顺便把刚才那段慢的改成并行”）；
3. Twin-Tub 将语音转文字，**自动拼接在 `_board/latest.md` 摘要（或支线净 Diff）末尾**，连同防遗忘格式锚点整段写入剪贴板；
4. 用户切回免费网页 AI 聊天框，只需 **`Ctrl+V` + 回车** 即可开启下一轮，真正形成“动口不动手写 Prompt”的伪 Vibe Coding 闭环。

### 2. 两阶段零污染演进路线

#### Phase 1：零依赖极速验证（0 外部包，直接可用）
- 在 `gui.py` 顶部或操作栏增加一个可折叠的**单行“下一轮追问”输入框**（默认隐藏或极薄一行）。
- 用户点击输入框按系统自带语音听写（Windows `Win + H` / macOS 听写）口述追问，点击 **「③ 📄 摘要」** 时若输入框非空，自动在摘要末尾追加：
  ```markdown
  ### 下一轮指令
  <用户口述的追问内容>
  ```
- 零依赖、零模型下载，立刻验证“摘要 + 追问合体复制”的真实使用频率。

#### Phase 2：可选本地离线语音插件（独立子进程钩子）
- 主程序 `gui.py` 通过配置文件（`~/.local_blackboard.json` 中的 `voice_asr_cmd`）检测本机是否安装了外部离线 ASR 工具；**未安装时完全隐藏语音按钮，主程序零感知**。
- **推荐模型与运行时**：
  - 优先 **`sherpa-onnx` + `SenseVoice-Small (INT8)`**：纯 CPU 延迟几百毫秒、体积小，且对**中英混杂技术词**（如 `ffmpeg`、`timeout_sec`、`PyCairo`）的识别准确率明显优于同体积 Whisper Tiny。
  - 备选 **`whisper.cpp`** 单二进制 CLI（适合纯英文或已有模型文件的用户）。
- **解耦协议**：点击 `🎙️ 按住说话` → 调用外部轻量录音+转写脚本 → `stdout` 返回单行 UTF-8 文本 → 填入追问框并自动触发“摘要 + 追问合体复制”。
