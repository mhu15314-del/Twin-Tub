"""
Regression test suite for Local Blackboard Runner v2.9 (zero external dependencies).
Run:
    python -m unittest discover -s tests -p "test_*.py" -v
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import runner  # noqa: E402


class TestLocalBlackboardRunner(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        runner.set_root_dir(self.root)
        self.ctx = runner.WorkspaceContext(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_01_unpack_security_and_file_write(self) -> None:
        bundle = (
            '<<<BB_FILE path="work/hello.py">>>\n'
            'print("ok", flush=True)\n'
            "<<<BB_END>>>\n\n"
            '<<<BB_FILE path="../escape.py">>>\n'
            "print('bad')\n"
            "<<<BB_END>>>\n\n"
            '<<<BB_FILE path="_board/evil.json">>>\n'
            "{}\n"
            "<<<BB_END>>>\n"
        )
        parsed = runner.parse_bundle_text(bundle, ctx=self.ctx)
        self.assertEqual(len(parsed["files"]), 1)
        self.assertEqual(parsed["files"][0][0], "work/hello.py")
        self.assertEqual(len(parsed["rejected_paths"]), 2)
        written, updated_inbox = runner.apply_parsed_bundle(parsed, ctx=self.ctx)
        self.assertEqual(written, ["work/hello.py"])
        self.assertFalse(updated_inbox)
        self.assertTrue((self.root / "work" / "hello.py").exists())

    def test_02_patch_no_trailing_blank_line_and_idempotency(self) -> None:
        target = self.root / "work" / "demo.py"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("a = 1\nb = 2\nc = 3\n", encoding="utf-8")

        patch = (
            '<<<BB_PATCH path="work/demo.py">>>\n'
            "<<<SEARCH>>>\n"
            "b = 2\n"
            "<<<REPLACE>>>\n"
            "b = 99\n"
            "<<<BB_END>>>\n"
        )
        p1 = runner.parse_bundle_text(patch, ctx=self.ctx)
        self.assertEqual(len(p1["patches"]), 1)
        self.assertEqual(p1["patch_errors"], [])
        self.assertEqual(p1["patches"][0]["content"], "a = 1\nb = 99\nc = 3\n")
        runner.apply_parsed_bundle(p1, ctx=self.ctx)
        self.assertEqual(target.read_text(encoding="utf-8"), "a = 1\nb = 99\nc = 3\n")

        # Re-applying identical patch should report already_applied_patches cleanly
        p2 = runner.parse_bundle_text(patch, ctx=self.ctx)
        self.assertEqual(p2["patches"], [])
        self.assertEqual(p2["patch_errors"], [])
        self.assertEqual(p2["already_applied_patches"], ["work/demo.py"])

    def test_03_pipeline_fail_fast_resume_and_clear_backup(self) -> None:
        work = self.root / "work"
        work.mkdir(parents=True, exist_ok=True)
        (work / "ok.py").write_text("print('ok')\n", encoding="utf-8")
        (work / "fail.py").write_text("raise KeyError('west')\n", encoding="utf-8")

        stages = [
            {
                "name": "Stage 1",
                "mode": "serial",
                "tasks": [
                    {"id": "t_ok", "title": "ok", "cwd": ".", "command": "{python} work/ok.py"},
                    {"id": "t_fail", "title": "fail", "cwd": ".", "command": "{python} work/fail.py"},
                ],
            },
            {
                "name": "Stage 2",
                "mode": "serial",
                "tasks": [
                    {"id": "t_after", "title": "after", "cwd": ".", "command": "{python} work/ok.py"},
                ],
            },
        ]
        res = runner.run_pipeline(stages, fail_fast=True, default_python=sys.executable)
        self.assertEqual(res["overall"], "FAILED")
        # Only failed task + remaining stage preserved
        self.assertEqual(len(res["remaining_stages"]), 2)
        self.assertEqual([t["id"] for t in res["remaining_stages"][0]["tasks"]], ["t_fail"])

        runner.save_last_failed_pipeline(res["remaining_stages"], fail_fast=True, status_note=res["status_note"])
        self.assertTrue(runner.has_last_failed_pipeline())

        # Fix script, restore backup, re-run to SUCCESS, then clear stale backup
        (work / "fail.py").write_text("print('fixed')\n", encoding="utf-8")
        restored = runner.restore_last_failed_pipeline()
        self.assertEqual(restored, 2)
        pipe = runner.load_inbox_pipeline()
        res2 = runner.run_pipeline(pipe["stages"], fail_fast=True, default_python=sys.executable)
        self.assertEqual(res2["overall"], "SUCCESS")
        self.assertEqual(res2["remaining_stages"], [])
        runner.clear_last_failed_pipeline()
        self.assertFalse(runner.has_last_failed_pipeline())

    def test_04_multi_inspect_accumulation_and_stale_cleanup(self) -> None:
        work = self.root / "work"
        work.mkdir(parents=True, exist_ok=True)
        (work / "cfg.json").write_text('{"k": 1}\n', encoding="utf-8")

        stages = [
            {
                "name": "Inspect Stage",
                "mode": "serial",
                "tasks": [
                    {"id": "p1", "type": "inspect", "action": "list_tree", "paths": ["work"], "max_depth": 2},
                    {"id": "p2", "type": "inspect", "action": "read_files", "paths": ["work/cfg.json"]},
                ],
            }
        ]
        res = runner.run_pipeline(stages, fail_fast=True, default_python=sys.executable)
        self.assertEqual(res["overall"], "SUCCESS")
        self.assertTrue(runner.CONTEXT_DUMP_PATH.exists())
        dump_txt = runner.CONTEXT_DUMP_PATH.read_text(encoding="utf-8")
        self.assertIn("Inspect Task: `p1`", dump_txt)
        self.assertIn("Inspect Task: `p2`", dump_txt)

        # Next run with no inspect tasks should remove stale context_dump.md
        (work / "noop.py").write_text("print('hi')\n", encoding="utf-8")
        res2 = runner.run_pipeline(
            [{"name": "Noop", "mode": "serial", "tasks": [{"id": "n1", "command": "{python} work/noop.py"}]}],
            fail_fast=True,
            default_python=sys.executable,
        )
        self.assertEqual(res2["overall"], "SUCCESS")
        self.assertFalse(runner.CONTEXT_DUMP_PATH.exists())

    def test_05_sidebranch_net_diff_collapses_intermediate_edits(self) -> None:
        target = self.root / "work" / "calc.py"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x = 1\ny = 2\n", encoding="utf-8")

        baselines: dict[str, str | None] = {}
        patch1 = (
            '<<<BB_PATCH path="work/calc.py">>>\n'
            "<<<SEARCH>>>\n"
            "x = 1\n"
            "<<<REPLACE>>>\n"
            "x = 999\n"
            "<<<BB_END>>>\n"
        )
        p1 = runner.parse_bundle_text(patch1, ctx=self.ctx)
        runner.capture_sidebranch_baselines(p1, baselines, ctx=self.ctx)
        runner.apply_parsed_bundle(p1, ctx=self.ctx)

        # Second edit replaces 999 -> 10; net diff should show 1 -> 10 (no 999 noise)
        patch2 = (
            '<<<BB_PATCH path="work/calc.py">>>\n'
            "<<<SEARCH>>>\n"
            "x = 999\n"
            "<<<REPLACE>>>\n"
            "x = 10\n"
            "<<<BB_END>>>\n"
        )
        p2 = runner.parse_bundle_text(patch2, ctx=self.ctx)
        runner.capture_sidebranch_baselines(p2, baselines, ctx=self.ctx)
        runner.apply_parsed_bundle(p2, ctx=self.ctx)

        diff_md, changed = runner.build_sidebranch_net_diff(baselines, ctx=self.ctx)
        self.assertEqual(changed, 1)
        self.assertIn("-x = 1", diff_md)
        self.assertIn("+x = 10", diff_md)
        self.assertNotIn("999", diff_md)



    def test_06_timeout_kills_process_tree(self) -> None:
        work = self.root / "work"
        work.mkdir(parents=True, exist_ok=True)
        (work / "slow.py").write_text(
            "import time\nprint('start', flush=True)\ntime.sleep(15)\n",
            encoding="utf-8",
        )
        stages = [
            {
                "name": "Timeout Stage",
                "mode": "serial",
                "tasks": [
                    {
                        "id": "t_slow",
                        "title": "slow",
                        "cwd": ".",
                        "command": "{python} work/slow.py",
                        "timeout_sec": 0.4,
                    }
                ],
            }
        ]
        res = runner.run_pipeline(stages, fail_fast=True, default_python=sys.executable)
        self.assertEqual(res["overall"], "FAILED")
        self.assertLess(res["elapsed_s"], 5.0)
        self.assertTrue(res["results"][0]["status"].startswith("TIMEOUT"))

    def test_07_parallel_stage_and_ctx_isolation(self) -> None:
        import threading

        # Parallel stage with continue_on_error on one failing task
        work = self.root / "work"
        work.mkdir(parents=True, exist_ok=True)
        (work / "ok.py").write_text("print('p_ok', flush=True)\n", encoding="utf-8")
        (work / "bad.py").write_text("import sys\nsys.exit(2)\n", encoding="utf-8")
        stages = [
            {
                "name": "Parallel Stage",
                "mode": "parallel",
                "max_workers": 2,
                "tasks": [
                    {"id": "p1", "title": "ok", "cwd": ".", "command": "{python} work/ok.py"},
                    {
                        "id": "p2",
                        "title": "bad",
                        "cwd": ".",
                        "command": "{python} work/bad.py",
                        "continue_on_error": True,
                    },
                ],
            }
        ]
        res = runner.run_pipeline(stages, fail_fast=True, default_python=sys.executable)
        statuses = {r["id"]: r["status"] for r in res["results"]}
        self.assertEqual(statuses["p1"], "OK")
        self.assertEqual(statuses["p2"], "ERR(2)")

        # Explicit ctx isolation: _exec_single_task must honor ctx instead of global ROOT_DIR
        with tempfile.TemporaryDirectory() as other_tmp:
            other_root = Path(other_tmp).resolve()
            other_ctx = runner.WorkspaceContext(other_root)
            other_ctx.ensure_board_dirs()
            (other_root / "marker.txt").write_text("isolated", encoding="utf-8")
            task_res = runner._exec_single_task(
                task={
                    "id": "iso",
                    "title": "iso",
                    "cwd": ".",
                    "command": "{python} -c \"import pathlib; print(pathlib.Path('marker.txt').read_text())\"",
                },
                stage_name="Isolation",
                default_python=sys.executable,
                prefix="",
                on_output=None,
                proc_holder=None,
                stop_event=None,
                confirm_cb=None,
                io_lock=threading.Lock(),
                ctx=other_ctx,
            )
            self.assertEqual(task_res["status"], "OK")
            self.assertIn("isolated", task_res["output"])

    def test_08_default_python_and_watch_dirs_ctx(self) -> None:
        py = runner.default_python_executable()
        self.assertIn(py, ("python", "python3"))
        with tempfile.TemporaryDirectory() as other_tmp:
            other_root = Path(other_tmp).resolve()
            other_ctx = runner.WorkspaceContext(other_root)
            stages = [
                {
                    "name": "Watch",
                    "mode": "serial",
                    "tasks": [
                        {"id": "w1", "cwd": ".", "watch_dirs": ["sub_out"], "command": "echo ok"}
                    ],
                }
            ]
            watched = runner.collect_extra_watch_dirs(stages, ctx=other_ctx)
            self.assertEqual(watched, [(other_root / "sub_out").resolve()])


if __name__ == "__main__":
    unittest.main()
