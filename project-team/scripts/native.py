"""Codex 预检与一次性源码副本。"""
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import threading
import time

from host import digest, git, hook_state, plain, require, target

CONFIG = Path(".codex/hooks.json")
SCRIPT = Path(__file__).resolve().with_name("team.py")


def fingerprint():
    return digest(b"".join(SCRIPT.with_name(f).read_bytes()
                           for f in ("team.py", "host.py", "native.py")))


def command(action, attempt, nonce):
    path = SCRIPT.as_posix()
    require(not set('"$%!\x60\r\n').intersection(path), "脚本路径含特殊字符")
    return f'python -B "{path}" {action} {attempt} {nonce}'


def workflow(line, t):
    """专用会话仅开放本任务的领取、草稿与交卷。"""
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", t["id"]):
        return False
    if t["state"] == "offered":
        return line == command("claim", t["id"], t["attempt"])
    gate = t.get("gate")
    if gate and gate["phase"] != "written":
        return False
    prefix = command("submit64" if gate else "draft64", t["id"], t["attempt"])
    if not line.startswith(prefix + " "):
        return False
    tail = line[len(prefix)+1:]
    if not re.fullmatch(r"[0-9a-f]{48} [a-zA-Z0-9_-]{1,24000}={0,2}", tail):
        return False
    return secrets.compare_digest(digest(tail[:48].encode()), t["key"])


def valid(s):
    item = s.get("native")
    if not item or not CONFIG.is_file():
        return False
    plain(CONFIG.parent)
    plain(CONFIG)
    return (CONFIG.stat().st_nlink == 1 and digest(CONFIG.read_bytes()) == item["hash"]
            and item["code"] == fingerprint())


def trust_status():
    """读取当前项目的官方钩子清单。"""
    exe = os.environ.get("CODEX_APP_RUNTIME_CLI_PATH") or "codex"
    with subprocess.Popen([exe, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True, encoding="utf-8") as server:
        timer = threading.Timer(12, server.kill)
        timer.start()
        try:
            stdin, stdout = server.stdin, server.stdout
            if stdin is None or stdout is None:
                raise RuntimeError("宿主通信管道不可用")

            def request(index, method, params):
                msg = dict(id=index, method=method, params=params)
                stdin.write(json.dumps(msg) + "\n")
                stdin.flush()
                for line in stdout:
                    reply = json.loads(line)
                    if reply.get("id") == index:
                        require("result" in reply, "宿主未返回钩子清单")
                        return reply["result"]
                raise ValueError("宿主检查不可用")

            request(1, "initialize", dict(clientInfo=dict(name="team_check", version="1"),
                                          capabilities=dict(experimentalApi=True)))
            row, = request(2, "hooks/list", dict(cwds=[os.getcwd()]))["data"]
            require(Path(row["cwd"]) == Path.cwd() and not row.get("errors"), "项目钩子清单异常")
            entries = [h for h in row["hooks"] if Path(h["sourcePath"]) == CONFIG.absolute()
                       and h["eventName"] == "preToolUse" and h["enabled"]]
            if not entries:
                return "not-loaded"
            hook, = entries
            return hook["trustStatus"]
        finally:
            if server.stdin is not None:
                server.stdin.close()
            server.wait()
            timer.cancel()


def configure(s, install):
    item = s.get("native")
    if not install:
        if item and os.path.lexists(CONFIG):
            plain(CONFIG.parent)
            plain(CONFIG)
            require(digest(CONFIG.read_bytes()) == item["hash"], "钩子已改动，保留原文件")
            CONFIG.unlink()
        s.pop("native", None)
        return "removed"
    if item:
        require(valid(s), "钩子已改变，请先核对原文件")
        return "installed"
    require(not os.path.lexists(CONFIG), "保留已有 hooks.json，请改用专用克隆")
    require(not git("ls-files", "--", CONFIG.as_posix()), "不替换受版本控制的配置")
    CONFIG.parent.mkdir(exist_ok=True)
    plain(CONFIG.parent)
    serial = secrets.token_hex(12)
    cmd = command("native-event", serial, fingerprint())
    handler = dict(type="command", command=cmd, timeout=10)
    config = dict(hooks=dict(PreToolUse=[dict(matcher=".*", hooks=[handler])]))
    data = json.dumps(config, ensure_ascii=False, indent=2).encode() + b"\n"
    with CONFIG.open("xb") as out:
        out.write(data)
    s["native"] = dict(serial=serial, hash=digest(data), code=fingerprint())
    return "installed-unverified"


def ticket(s, t):
    require(valid(s) and hook_state() == "managed", "钩子不完整")
    gate = t.get("gate")
    require(gate and gate["serial"] == s["native"]["serial"]
            and gate["attempt"] == t["attempt"] and gate["worker"] == t["worker"]
            and gate["body"] == digest(t["draft"].encode()), "预检与交稿不匹配")
    require(0 <= time.monotonic()-gate["start"] < 600
            and 0 <= time.time()-gate["wall"] < 600, "预检超时")
    return gate


def probe(s, t):
    require(valid(s) and hook_state() == "managed", "钩子未安装或已变更")
    require(t.get("draft_attempt") == t["attempt"], "请先保存本轮草稿")
    require(not t.get("gate"), "已有预检，需暂停后重新领取")
    nonce = secrets.token_hex(16)
    t["gate"] = dict(serial=s["native"]["serial"], attempt=t["attempt"], worker=t["worker"],
                     body=digest(t["draft"].encode()), start=time.monotonic(), wall=time.time(),
                     nonce=nonce, phase="probe", calls=[])
    return {name: command(name, t["attempt"], nonce) for name in ("pt-positive", "pt-negative")}


def authorize(s, t, nonce):
    gate = ticket(s, t)
    require(gate["phase"] == "blocked" and gate["nonce"] == nonce, "未取得正反例回执")
    require(trust_status() == "trusted", "未核实宿主信任")
    ticket(s, t)
    require(time.time() < t["expires"], "授权已过期")
    gate.update(phase="authorized", nonce=secrets.token_hex(16))
    return command("pt-write", t["attempt"], gate["nonce"])


def event(s, a, data, check_session):
    require(valid(s) and a.serial == s["native"]["serial"] and a.code == fingerprint(),
            "配置或脚本已变化")
    require(data.get("hook_event_name") == "PreToolUse" and data.get("tool_name") == "Bash"
            and data.get("tool_use_id") and data.get("turn_id")
            and Path(data["cwd"]) == Path.cwd(), "只允许专用交接命令")
    line = data["tool_input"]["command"]
    for t in s["tasks"].values():
        gate = t.get("gate")
        if (not t["worker"] or t["worker"] != data.get("session_id")
                or t["state"] not in ("offered", "working") or time.time() >= t["expires"]):
            continue
        if workflow(line, t):
            a.id = t["id"]
            return False
        if not gate:
            continue
        for action, phase, after in (("pt-positive", "probe", "positive"),
                                     ("pt-negative", "passed", "blocked"),
                                     ("pt-write", "authorized", "armed")):
            if line != command(action, t["attempt"], gate["nonce"]):
                continue
            check_session(t, data["session_id"], "working", t["attempt"], time.time())
            ticket(s, t)
            require(gate["phase"] == phase and time.time() < t["expires"], "预检失效")
            require(data["tool_use_id"] not in gate["calls"], "调用已使用")
            gate["calls"].append(data["tool_use_id"])
            gate.update(phase=after, at=time.monotonic())
            a.id = t["id"]
            return action == "pt-negative"
    raise ValueError("专用交稿会话拒绝未授权工具调用")


def materialize(t):
    folder = Path(".git/project-team-work")
    folder.mkdir(exist_ok=True)
    plain(folder)
    root = folder / t["attempt"]
    root.mkdir()
    for name in t["reads"]:
        target(name)
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        for p in path.parents:
            if p == root.parent:
                break
            plain(p)
        data = (t["draft"].encode() if name == t["file"] else
                git("show", t["base"] + ":" + name, raw=True))
        with path.open("xb") as out:
            out.write(data)
    return root / t["file"]


def verify_copy(t):
    gate = t.get("gate")
    if not gate:
        return
    require(gate["phase"] == "written", "源码副本未写入")
    folder = Path(".git/project-team-work")
    plain(folder)
    root = folder / t["attempt"]
    plain(root)
    for name in t["reads"]:
        path = root
        for part in name.split("/"):
            path /= part
            plain(path)
        require(path.is_file() and path.stat().st_nlink == 1, "副本路径无效")
        expected = (t["draft"].encode() if name == t["file"] else
                    git("show", t["base"] + ":" + name, raw=True))
        require(path.read_bytes() == expected, "副本内容已改变，停止交卷")
    t["copy"] = dict(attempt=t["attempt"], sha256=gate["body"])


def execute(s, t, a):
    gate = ticket(s, t)
    require(gate["nonce"] == a.nonce, "凭证不符")
    if a.cmd == "pt-negative":
        gate.update(phase="failed")
        return "failed"
    expected = "positive" if a.cmd == "pt-positive" else "armed"
    require(gate["phase"] == expected and 0 <= time.monotonic() - gate["at"] <= 30,
            "缺少本次工具的预检回执")
    require(os.getenv("CODEX_TOOL_CALL_ID") == gate["calls"][-1], "调用身份不符")
    if a.cmd == "pt-positive":
        gate["phase"] = "passed"
        return "positive"
    require(time.time() < t["expires"], "授权已过期")
    path = materialize(t)
    gate.update(phase="written", path=str(path))
    return dict(path=str(path), sha256=gate["body"])
