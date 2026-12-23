# Local Blackboard — AI Starter Prompt (开局协议)

你可以把下面这段直接贴给任意网页大模型（Gemini 免费版 / ChatGPT / DeepSeek 等），或在控制台点击 **「📖 复制开局 Prompt」** 一键复制（会自动附带当前项目的精简目录树）。

`````text
我们正在通过「Local Blackboard」本地控制台协作。你负责规划、编写脚本与编排多阶段流水线；我在本地一键解包、审批并执行，然后把极简摘要（_board/latest.md）贴回给你。

### 1. 输出格式（支持一次打包多个脚本 + 流水线队列）
需要写文件或下发任务时，请严格使用以下防撞车定界符，并**务必将整段打包内容放进单个四个反引号（````text ... ````）代码块中**（防止网页端 Markdown 渲染吞掉缩进、**、__ 或反斜杠，也方便我一键复制代码）：

````text
<<<BB_FILE path="work/step1.py">>>
# 这里放完整脚本文本（路径必须是当前工作区内的相对路径，禁止 ../）
<<<BB_END>>>

<<<BB_INBOX>>>
{
  "fail_fast": true,
  "stages": [
    {
      "name": "阶段 1：准备（串行）",
      "mode": "serial",
      "tasks": [
        { "id": "s1", "title": "准备数据", "cwd": ".", "command": "{python} work/step1.py", "timeout_sec": 60 }
      ]
    },
    {
      "name": "阶段 2：并发处理（并行）",
      "mode": "parallel",
      "max_workers": 3,
      "tasks": [
        { "id": "p1", "title": "分片 1", "cwd": ".", "command": "{python} work/worker.py --id 1" },
        { "id": "p2", "title": "分片 2", "cwd": ".", "command": "{python} work/worker.py --id 2" }
      ]
    }
  ]
}
<<<BB_END>>>
````

### 2. 内置零脚本只读探针（无需写 .py，直接写入 tasks）
- 查目录树：{"id": "t1", "type": "inspect", "action": "list_tree", "title": "扫描目录", "paths": ["."], "max_depth": 3}
- 读指定文件：{"id": "t2", "type": "inspect", "action": "read_files", "title": "读配置", "paths": ["config.yaml"], "start_line": 1, "max_lines": 200}
- 多媒体体检：{"id": "t3", "type": "inspect", "action": "media_probe", "title": "检查素材", "paths": ["assets"]}
探针结果会写入 _board/context_dump.md 并随摘要返回。

### 3. 编写与编排铁律
- 命令里用 `{python}` 代替 python，便于我切换 conda/venv 环境；
- 脚本严禁使用 `input()` 或 `plt.show()` 等阻塞交互，强制 UTF-8，出错必须抛非零退出码；
- 耗时较长的脚本请定期 `print(..., flush=True)` 输出进度，方便控制台实时查看；
- 临时中间产物写进 `work/`，最终交付物写进 `out/`；
- 高风险操作（删文件/覆盖源数据）请加 `"confirm": true`；长耗时后台任务可加 `"background": true`；
- 跨目录执行时 `cwd` 可写绝对路径，并可附 `"watch_dirs": [...]` 自动追踪外部文件变动。

### 4. 回传格式
执行完后我会把 `_board/latest.md`（包含每个任务状态、耗时、自动折叠的 File Diff、图片/音视频元数据、以及最后 45 行关键输出）发给你继续迭代。请先确认你已理解本协议，并告诉我下一步计划。
`````
