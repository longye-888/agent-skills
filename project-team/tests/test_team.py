"""临时 Git 仓库，线程身份仅在测试子进程中模拟。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from typing import Any

CLI = Path(__file__).resolve().parents[1] / "scripts/team.py"
LEAD, DEV, QA, CHILD = [str(uuid.uuid4()) for _ in range(4)]


class Team(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pt-test-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.git("init", "-q", "-b", "main")
        for key, value in (("user.name", "Team"), ("user.email", "test@example.invalid"),
                           ("core.autocrlf", "false"), ("commit.gpgsign", "false")):
            self.git("config", key, value)
        for name in ("page.md", "rules.md", "about.md"):
            (self.root / name).write_bytes(b"old\n")
        self.git("add", ".")
        self.git("commit", "-qm", "baseline")
        self.call("init")
        self.call("bind dev " + DEV + " edit")
        self.call("bind qa " + QA + " review")
        self.call("task A dev qa page.md title heading --read rules.md")

    def git(self, *args, fail=False):
        p = subprocess.run(["git", *args], cwd=self.root, capture_output=True,
                           env=dict(os.environ, CODEX_THREAD_ID=LEAD, PYTHONUTF8="1"))
        self.assertEqual(bool(p.returncode), fail, p.stderr)
        return p.stdout.decode().strip()

    def call(self, cmd, actor=LEAD, body="", fail=False, root=None) -> Any:
        p = subprocess.run([sys.executable, "-B", CLI, *cmd.split()], cwd=root or self.root,
                           env=dict(os.environ, CODEX_THREAD_ID=actor, PYTHONUTF8="1"),
                           input=body.encode(), capture_output=True)
        if fail:
            self.assertEqual(p.returncode, 2, p.stdout)
            return p.stderr.decode()
        self.assertEqual(p.returncode, 0, p.stderr.decode())
        return json.loads(p.stdout) if p.stdout else None

    def start(self):
        a = self.call("grant A")["attempt"]
        key = self.call("claim A " + a, DEV)["token"]
        return f"A {a} {key}"

    def test_directed_identity(self):
        first = self.call("invite dev replacement")["challenge"]
        self.call("grant A", fail=True)
        self.call("identify dev " + first, LEAD, fail=True)
        self.call("identify qa " + first, CHILD, fail=True)
        old = self.call("identify dev " + first, DEV)["proof"]
        self.call("identify dev " + first, CHILD, fail=True)
        second = self.call("invite dev replacement")["challenge"]
        self.call("confirm dev " + old, fail=True)
        reply = self.call("identify dev " + second, CHILD)
        confirm = "confirm dev " + reply["proof"]
        self.call(confirm, CHILD, fail=True)
        self.assertEqual(self.call(confirm)["thread"], CHILD)
        self.call(confirm, fail=True)
        attempt = self.call("grant A")["attempt"]
        self.call("invite dev changed", fail=True)
        self.call("claim A " + attempt, DEV, fail=True)
        self.call("claim A " + attempt, CHILD)
        with closing(sqlite3.connect(self.root / ".git/project-team.sqlite3")) as db:
            events = str(db.execute("SELECT detail FROM events").fetchall())
        for secret in (first, old, second, reply["proof"]):
            self.assertNotIn(secret, events)

    def test_concurrent_claim_and_conflict(self):
        self.call("task B dev qa rules.md new rule")
        a = self.call("grant A")["attempt"]
        self.assertIn("冲突", self.call("grant B", fail=True))
        self.call("claim A " + a, CHILD, fail=True)

        def claim(_):
            try:
                return self.call("claim A " + a, DEV)["state"]
            except AssertionError as e:
                if "状态或尝试" in str(e):
                    return "denied"
                raise

        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(claim, range(2)), ["denied", "working"])

    def test_dependency_and_review_freeze(self):
        self.call("task B dev qa about.md link page --depends A")
        self.assertIn("依赖", self.call("grant B", fail=True))
        self.assertIn("page.md", self.call("show B")["reads"])
        self.call("task A dev qa page.md replace rule", DEV, fail=True)
        self.assertEqual(self.call("show A")["criteria"], "heading")
        self.call("bind qa " + DEV + " reviewer")
        self.assertIn("审查", self.call("grant A", fail=True))

    def test_revoke_resume_and_actor_change(self):
        ticket = self.start()
        cmd = "draft " + ticket
        self.call(cmd, DEV, "saved")
        for actor in (QA, CHILD, LEAD, ""):
            self.call(cmd, actor, "bad", fail=True)
        self.call("revoke A stop")
        self.call(cmd, DEV, "bad", fail=True)
        self.call("grant A", fail=True)
        self.call("pause A skip", fail=True)
        self.call("restart A approved")
        self.call("bind dev " + CHILD + " replacement")
        a = self.call("grant A")["attempt"]
        self.call("claim A " + a, DEV, fail=True)
        key = self.call("claim A " + a, CHILD)["token"]
        self.call(cmd, DEV, "bad", fail=True)
        self.assertEqual(self.call("show A")["draft"], "saved")
        self.call(f"submit A {a} {key} stale", CHILD, fail=True)
        self.assertNotIn(key, str(self.call("show A")))

    def test_expiration_and_clock(self):
        a = self.call("grant A --seconds 1")["attempt"]
        time.sleep(1.05)
        self.assertIn("过期", self.call("claim A " + a, DEV, fail=True))
        self.assertEqual(self.call("show A")["state"], "offered")
        with closing(sqlite3.connect(self.root / ".git/project-team.sqlite3")) as db:
            db.execute("UPDATE state SET data=json_set(data,'$.clock',?)", (time.time()+600,))
            db.commit()
        self.assertIn("回拨", self.call("pause A test", fail=True))

    def test_base_workspace_and_path(self):
        ticket = self.start()
        self.call("task B dev qa ../page.md bad path", fail=True)
        self.call("task B dev qa C:page.md bad path", fail=True)
        tmp = tempfile.TemporaryDirectory(prefix="pt-copy-")
        self.addCleanup(tmp.cleanup)
        copy = Path(tmp.name)
        shutil.copytree(self.root, copy, dirs_exist_ok=True)
        self.assertIn("工作区", self.call("status", fail=True, root=copy))
        for file in ["about.md", "rules.md"]:
            (self.root / file).write_bytes(b"changed\n")
            self.git("commit", "-qam", file)
            self.call("draft " + ticket, DEV, "ok", fail=file == "rules.md")
        os.link(self.root / "about.md", self.root / "alias.md")
        self.call("task B dev qa about.md bad link", fail=True)

    def test_hook_preservation(self):
        hook = self.root / ".git/hooks/pre-push"
        hook.parent.mkdir(exist_ok=True)
        hook.write_bytes(b"existing")
        self.call("install", fail=True)
        self.assertFalse(hook.with_name("pre-commit").exists())
        self.assertEqual(hook.read_bytes(), b"existing")
        self.git("config", "core.hooksPath", "other")
        self.call("install", fail=True)
        self.assertEqual(self.git("config", "--get", "core.hooksPath"), "other")
        self.call("pre-tool", CHILD, '{"hook_event_name":"PreToolUse"}', fail=True)
        event = dict(hook_event_name="PreToolUse", session_id=LEAD,
                     cwd=str(self.root), tool_name="apply_patch")
        self.assertIn("禁止直接编辑", self.call("pre-tool", LEAD, json.dumps(event), fail=True))

    def test_content_delivery(self):
        self.call("install")
        self.call("install")
        self.git("hook", "run", "pre-push", fail=True)
        self.git("commit", "--allow-empty", "-m", "bad", fail=True)
        for title, verdict in [("Title", "fail"), ("# Title", "pass")]:
            ticket = self.start()
            a = ticket.split()[1]
            self.call("draft " + ticket, DEV, title + "\n")
            self.call("submit " + ticket + " preview", DEV)
            self.call("draft " + ticket, DEV, "bad", fail=True)
            self.call(f"review A {a} pass self", DEV, fail=True)
            draft = self.call("show A", QA)["draft"]
            self.assertEqual(draft.startswith("# "), verdict == "pass")
            self.call(f"review A {a} {verdict} heading", QA)
        self.call("integrate A", DEV, fail=True)
        self.call("integrate A")
        file = self.root / "page.md"
        file.write_bytes(b"wrong\n")
        self.git("add", "page.md")
        self.git("commit", "-m", "wrong", fail=True)
        file.write_bytes(b"# Title\n")
        self.git("add", "page.md")
        self.git("commit", "-m", "accepted")
        sha = self.git("rev-parse", "HEAD")
        self.call(f"accept A {sha} preview")
        self.assertEqual(self.call("show A")["state"], "done")
        file.write_bytes(b"user draft")
        self.call("uninstall")
        self.call("uninstall")
        self.assertEqual(file.read_bytes(), b"user draft")


if __name__ == "__main__":
    unittest.main(verbosity=2)
