"""真实文件与 Git，模拟 Codex 事件、信任清单及执行身份。"""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
import uuid
from typing import Any

import test_team as base


class Native(unittest.TestCase):
    root: Path
    setUp = base.Team.setUp
    call = base.Team.call
    git = base.Team.git
    start = base.Team.start

    def prepare(self):
        self.call("install")
        ticket = self.start()
        self.call("draft " + ticket, base.DEV, "# 正文\n")
        self.call("native-install")
        self.call("native-install")
        self.config = self.root / ".codex/hooks.json"
        handler = json.loads(self.config.read_text(encoding="utf8"))["hooks"]["PreToolUse"][0]
        self.hook = "native-event " + handler["hooks"][0]["command"].split("native-event ")[1]
        self.probes = self.call("probe A")
        self.nonce = self.probes["pt-positive"].split()[-1]
        self.ticket = ticket

    def event(self, line, fail=False, **kwargs):
        self.use = uuid.uuid4().hex
        obj = dict(hook_event_name="PreToolUse", session_id=base.DEV, cwd=str(self.root),
                   tool_name="Bash", tool_use_id=self.use, turn_id="turn",
                   tool_input={"command": line})
        obj.update(kwargs)
        return self.call(self.hook, body=json.dumps(obj), fail=fail)

    def run_tool(self, line, actor=base.DEV, fail=False, call_id=None) -> Any:
        args = line.rsplit(" ", 3)[1:]
        p = subprocess.run([sys.executable, "-B", base.CLI, *args], cwd=self.root,
                           capture_output=True, env=dict(os.environ, PYTHONUTF8="1",
                           CODEX_THREAD_ID=actor, CODEX_TOOL_CALL_ID=call_id or self.use))
        self.assertEqual(p.returncode, 2 if fail else 0, p.stderr.decode())
        return p.stderr.decode() if fail else json.loads(p.stdout)

    def approval(self, status="trusted", fail=False):
        code = ("import sys;sys.path.insert(0,sys.argv.pop(1));import team,native;"
                "value=sys.argv.pop(1);native.trust_status=lambda:value;import json;"
                "print(json.dumps(team.main()))")
        p = subprocess.run([sys.executable, "-B", "-c", code, base.CLI.parent, status,
                            "authorize", "A", self.nonce], cwd=self.root, capture_output=True,
                           env=dict(os.environ, CODEX_THREAD_ID=base.LEAD, PYTHONUTF8="1"))
        self.assertEqual(bool(p.returncode), fail, p.stderr.decode())
        return p.stderr.decode() if fail else json.loads(p.stdout)

    def verified(self):
        self.prepare()
        pos = self.probes["pt-positive"]
        neg = self.probes["pt-negative"]
        self.event(pos)
        self.assertEqual(self.run_tool(pos), "positive")
        self.assertIn("反例已拒绝", self.event(neg, fail=True))
        self.assertIn("信任", self.approval("untrusted", True))
        return self.approval()

    def test_copy_once(self):
        line = self.verified()
        self.run_tool(line, fail=True)
        self.event(line)
        self.run_tool(line, base.CHILD, fail=True)
        self.run_tool(line, base.QA, fail=True)
        self.run_tool(line, call_id="old", fail=True)
        path = self.root / self.run_tool(line)["path"]
        self.assertEqual(path.read_bytes(), "# 正文\n".encode())
        self.assertEqual((path.parent / "rules.md").read_bytes(), b"old\n")
        self.assertFalse((path.parent / "about.md").exists())
        self.assertEqual((self.root / "page.md").read_bytes(), b"old\n")
        self.run_tool(line, fail=True)
        self.event(line, fail=True)
        self.call("submit " + self.ticket + " tested", base.DEV)
        self.run_tool(line, fail=True)

    def test_worker_commands(self):
        self.call("install")
        self.call("native-install")
        handler = json.loads((self.root / ".codex/hooks.json").read_text(encoding="utf8"))
        invocation = handler["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        prefix, suffix = invocation.split("native-event ")
        self.hook = "native-event " + suffix
        attempt = self.call("grant A")["attempt"]

        def worker(args):
            self.event(prefix + args)
            return self.call(args, base.DEV)

        claim = "claim A " + attempt
        self.event(prefix + claim, session_id=base.CHILD, fail=True)
        token = worker(claim)["token"]
        body = base64.urlsafe_b64encode("# 标题\n".encode()).decode()
        draft = f"draft64 A {attempt} {token} {body}"
        self.event(prefix + draft + "; echo x", fail=True)
        worker(draft)
        self.assertEqual(self.call("show A")["draft"], "# 标题\n")
        submit = f"submit64 A {attempt} {token} cGFzcw=="
        self.event(prefix + submit, fail=True)
        probes = self.call("probe A")
        self.nonce = probes["pt-positive"].split()[-1]
        self.event(prefix + draft, fail=True)
        self.event(probes["pt-positive"])
        self.run_tool(probes["pt-positive"])
        self.event(probes["pt-negative"], fail=True)
        write = self.approval()
        self.event(write)
        self.run_tool(write)
        self.assertEqual(worker(submit)["state"], "review")
        self.event(prefix + submit, fail=True)
        self.assertNotIn(token, str(self.call("show A")))

    def test_revoke_after_precheck(self):
        line = self.verified()
        self.event(line)
        self.call("revoke A stop")
        self.run_tool(line, fail=True)
        self.event(line, fail=True)
        self.assertFalse((self.root / ".git/project-team-work").exists())
        self.call("native-uninstall")
        self.call("native-uninstall")
        self.assertFalse(self.config.exists())

    def test_missing_or_invalid_trigger(self):
        self.prepare()
        pos = self.probes["pt-positive"]
        self.assertIn("正反例", self.approval(fail=True))
        self.event(pos, fail=True, cwd=str(self.root.parent))
        self.event(pos, fail=True, session_id=base.CHILD)
        self.event(pos, fail=True, tool_name="apply_patch")
        self.event(pos + " && echo unexpected", fail=True)
        self.event(pos)
        self.run_tool(pos)
        self.event(self.probes["pt-negative"], fail=True)
        self.run_tool(self.probes["pt-negative"], fail=True)
        self.assertIn("正反例", self.approval(fail=True))

    def test_changed_config(self):
        line = self.verified()
        self.event(line)
        self.config.write_bytes(b"{}")
        self.run_tool(line, fail=True)
        self.call("pause A changed")
        self.call("native-uninstall", fail=True)
        self.assertEqual(self.config.read_bytes(), b"{}")

    def test_tampered_copy(self):
        line = self.verified()
        self.event(line)
        path = self.root / self.run_tool(line)["path"]
        self.call("native-uninstall")
        path.write_bytes(b"other")
        self.assertIn("副本内容", self.call("submit " + self.ticket + " ok", base.DEV, fail=True))
        self.assertEqual(self.call("show A")["state"], "working")

    def test_dirty_after_precheck(self):
        line = self.verified()
        self.event(line)
        (self.root / "page.md").write_bytes(b"user\n")
        self.assertIn("工作树", self.run_tool(line, fail=True))
        self.assertFalse((self.root / ".git/project-team-work").exists())

    def test_existing_config(self):
        config = self.root / ".codex/hooks.json"
        config.parent.mkdir()
        config.write_bytes(b'{"hooks":{}}')
        self.call("native-install", fail=True)
        self.call("native-uninstall")
        self.assertEqual(config.read_bytes(), b'{"hooks":{}}')


if __name__ == "__main__":
    unittest.main(verbosity=2)
