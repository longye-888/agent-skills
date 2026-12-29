"""独立 Codex 目录实测。不开模型回合，不写信任设置。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

CLI = Path(__file__).resolve().parents[1] / "scripts/team.py"


def thread(root, env, previous=None):
    exe = env.get("CODEX_APP_RUNTIME_CLI_PATH") or "codex"
    with subprocess.Popen([exe, "app-server"], cwd=root, env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True, encoding="utf8") as server:
        timer = threading.Timer(20, server.kill)
        timer.start()
        try:
            stdin, stdout = server.stdin, server.stdout
            if stdin is None or stdout is None:
                raise RuntimeError("宿主通信管道不可用")

            def rpc(index, method, **params):
                stdin.write(json.dumps(dict(id=index, method=method, params=params)) + "\n")
                stdin.flush()
                for line in stdout:
                    msg = json.loads(line)
                    if msg.get("id") == index:
                        if "error" in msg:
                            raise RuntimeError(msg["error"])
                        return msg["result"]
                raise RuntimeError("app-server 未响应")

            host = rpc(1, "initialize", clientInfo=dict(name="team_lab", version="1"))
            if Path(host["codexHome"]) != Path(env["CODEX_HOME"]):
                raise RuntimeError("未进入测试目录")
            if previous:
                return rpc(2, "thread/resume", threadId=previous)["thread"]["id"]
            tid = rpc(2, "thread/start", cwd=str(root), sandbox="workspace-write",
                      approvalPolicy="never")["thread"]["id"]
            rpc(3, "thread/name/set", threadId=tid, name="renamed fixture")
            row = rpc(4, "thread/read", threadId=tid)["thread"]
            if row["id"] != tid or row["name"] != "renamed fixture":
                raise RuntimeError("改名核验失败")
            return tid
        finally:
            if server.stdin is not None:
                server.stdin.close()
            server.wait()
            timer.cancel()


def check(root):
    home = root / "home"
    home.mkdir()
    work = root / "repo"
    work.mkdir()
    env = dict(os.environ, CODEX_HOME=str(home), PYTHONUTF8="1")

    def run(*args):
        return subprocess.check_output(args, cwd=work, env=env, text=True, encoding="utf8").strip()

    def team(cmd):
        return json.loads(run(sys.executable, "-B", CLI, cmd))

    run("git", "init", "-q")
    run("git", "-c", "user.name=Team", "-c", "user.email=team@example.invalid",
        "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-qm", "fixture")
    team("init")
    team("native-install")
    team("native-install")
    result = team("native-check")
    print(result)
    if not result["installed"] or result["trust"] not in ("not-loaded", "untrusted"):
        raise RuntimeError("意外的项目钩子状态")
    tid = thread(work, env)
    if thread(work, env, tid) != tid:
        raise RuntimeError("重开身份不同")
    team("native-uninstall")
    team("native-uninstall")
    if run("git", "status", "--porcelain"):
        raise RuntimeError("卸载后目录有变动")
    print("rename, resume, untrusted, uninstall OK")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="pt-host-") as tmp:
        check(Path(tmp))
