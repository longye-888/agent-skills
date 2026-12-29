"""Project Team 本地交接入口。"""
import argparse
import base64
import json
import os
from pathlib import Path
import secrets
import sqlite3
import sys
import time
import uuid
from typing import Any
import host
import native

from host import (changes, clean, compatible, configure, digest, git, head, hook_state,
                  identity, plain, require, target, verify_tree, workspace)

DB = Path(".git/project-team.sqlite3")
NEXT = {"ready": "负责人批准交稿", "offered": "执行者领取", "working": "自测并交稿",
        "paused": "核验草稿后重新授权", "revoked": "负责人明确重启或取消",
        "review": "独立复核", "rework": "根据问题重新授权", "passed": "负责人集成",
        "integrating": "核验提交和集成测试", "done": "已验收", "cancelled": "已取消"}
CLOSED = {"done", "cancelled"}


def parse():
    p = argparse.ArgumentParser()
    p.add_argument("-C", default=".")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, fields in {
        "preview": "", "init": "", "install": "", "uninstall": "", "doctor": "",
        "status": "", "pre-commit": "", "pre-push": "", "pre-tool": "",
        "native-install": "", "native-uninstall": "", "native-event": "serial code", "native-check": "",
        "probe": "id", "authorize": "id nonce", "pt-positive": "attempt nonce",
        "pt-negative": "attempt nonce", "pt-write": "attempt nonce",
        "bind": "role thread duty", "show": "id", "grant": "id", "claim": "id attempt",
        "invite": "role duty", "identify": "role challenge", "confirm": "role proof",
        "draft": "id attempt token", "submit": "id attempt token tests",
        "draft64": "id attempt token payload", "submit64": "id attempt token payload",
        "pause": "id reason", "revoke": "id reason", "cancel": "id reason",
        "restart": "id reason", "review": "id attempt verdict evidence",
        "integrate": "id", "accept": "id commit tests", "retry": "id reason",
        "task": "id role reviewer file goal criteria",
    }.items():
        a = sub.add_parser(name)
        for f in fields.split():
            a.add_argument(f)
        if name == "task":
            a.add_argument("--read", action="append", default=[])
            a.add_argument("--depends", action="append", default=[])
        if name == "grant":
            a.add_argument("--seconds", type=int, default=1800)
    return p.parse_args()


def transition(t, state, reason=""):
    t.pop("gate", None)
    t.update(state=state, reason=reason, expires=0, key=None)


def summary(t, now):
    active = t["expires"] > now
    return {**{k: t[k] for k in ("id", "role", "worker", "file", "state", "attempt", "reason")},
            "next": "已过期，暂停后核验" if t["expires"] and not active else NEXT[t["state"]],
            "proposal_until": t["expires"] if active else None,
            "native_phase": t.get("gate", {}).get("phase"), "source_grant": False,
            "copy_permit": active and t.get("gate", {}).get("phase") in ("authorized", "armed")}


def check_session(t, actor, state, attempt, now):
    require(t["worker"] == actor, "执行者不符")
    require(t["state"] == state and t["attempt"] == attempt, "状态或尝试已失效")
    require(now < t["expires"], "交稿权限已过期")
    compatible(t, head())
    for name in t["reads"]:
        target(name)
    clean()


def apply_draft(t):
    clean()
    compatible(t, head())
    for name in t["reads"]:
        target(name)
    path = target(t["file"])
    require(not any(Path(".git", flag).exists() for flag in
                    ("MERGE_HEAD", "CHERRY_PICK_HEAD", "rebase-apply", "rebase-merge")),
            "Git 操作尚未结束")
    base = git("show", "HEAD:" + t["file"], raw=True)
    require(path.read_bytes().replace(b"\r\n", b"\n") == base.replace(b"\r\n", b"\n"),
            "工作文件和基线不符")
    require(t["draft"].encode() != base.replace(b"\r\n", b"\n"), "没有实际变化")
    require(digest(t["draft"].encode()) == t["sha256"], "交稿摘要不符")
    tmp = path.with_name(".pt-" + secrets.token_hex(12))
    with tmp.open("xb") as out:
        out.write(t["draft"].encode())
    try:
        target(t["file"])
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def dispatch(a, s, actor, now, db):
    cmd = a.cmd
    roles, tasks = s["roles"], s["tasks"]
    lead = actor == s["lead"]
    if cmd == "native-check":
        return dict(installed=native.valid(s), trust=native.trust_status())
    if cmd == "native-event":
        return native.event(s, a, json.load(sys.stdin), check_session)
    if cmd.startswith("pt-"):
        t = next((v for v in tasks.values() if v["attempt"] == a.attempt), None)
        if t is None:
            raise ValueError("未知尝试")
        a.id = t["id"]
        check_session(t, actor, "working", a.attempt, now)
        return native.execute(s, t, a)
    if cmd in ("native-install", "native-uninstall"):
        require(lead and not any(t.get("gate") and t["gate"]["phase"] != "written"
                                 and t["expires"] > now for t in tasks.values()),
                "仅负责人可在没有待执行预检时配置")
        return native.configure(s, cmd == "native-install")
    if cmd == "status":
        return dict(project=s["project"], lead=s["lead"], roles=roles,
                    tasks=[summary(t, now) for t in tasks.values()])
    if cmd == "doctor":
        return dict(git=hook_state(), source_grant=False, codex_trust="unverified",
                    native_installed=native.valid(s),
                    last_commit_check=s.get("checked"), thread=actor)
    if cmd == "pre-push":
        raise ValueError("交接期间禁止推送")
    if cmd in ("init", "install", "uninstall", "bind", "invite", "confirm", "task", "grant", "revoke", "restart",
               "cancel", "retry", "integrate", "accept", "pre-commit"):
        require(lead, "仅限负责人")
    if cmd == "init":
        return s["project"]
    if cmd in ("install", "uninstall"):
        require(not any(t["expires"] > now or t["state"] == "integrating"
                        for t in tasks.values()), "先关闭交稿和集成")
        configure(cmd == "install")
        return hook_state()
    if cmd in ("invite", "identify", "confirm", "bind"):
        pending = s.setdefault("invitations", {})
        require(not any(a.role in (t["role"], t["reviewer"]) and t["state"] not in
                        CLOSED | {"paused", "revoked", "rework", "ready"} for t in tasks.values()),
                "先暂停相关任务")
        if cmd == "invite":
            challenge = secrets.token_hex(16)
            pending[a.role] = dict(duty=a.duty, challenge=digest(challenge.encode()), until=now+600)
            return dict(role=a.role, challenge=challenge)
        if cmd != "bind":
            item = pending.get(a.role)
            require(item and now < item["until"], "邀请不存在或已过期")
            if cmd == "identify":
                require(not lead and secrets.compare_digest(
                    item.get("challenge", ""), digest(a.challenge.encode())), "邀请无效或已使用")
                proof = secrets.token_hex(16)
                item.pop("challenge")
                item.update(thread=actor, proof=digest(proof.encode()))
                return dict(role=a.role, proof=proof, thread=actor)
            require(secrets.compare_digest(item.get("proof", ""), digest(a.proof.encode())),
                    "回执与登记不符")
            a.thread, a.duty = item["thread"], item["duty"]
        require(str(uuid.UUID(a.thread)) == a.thread and a.thread != s["lead"], "角色身份无效")
        pending.pop(a.role, None)
        roles[a.role] = dict(thread=a.thread, duty=a.duty)
        return roles[a.role]
    if cmd == "task":
        require(a.id not in tasks, "任务已存在")
        require(roles[a.role]["thread"] != roles[a.reviewer]["thread"], "审查不能由作者承担")
        require(all(dep in tasks for dep in a.depends), "依赖不存在")
        reads = sorted({a.file, *a.read, *(tasks[d]["file"] for d in a.depends)})
        for name in reads:
            target(name)
        clean()
        t = tasks[a.id] = dict(id=a.id, role=a.role, reviewer=a.reviewer, file=a.file,
                               goal=a.goal, criteria=a.criteria, depends=a.depends, reads=reads,
                               base=head(), worker=None, attempt=None, draft=None, authors=[])
        transition(t, "ready")
        return summary(t, now)
    if cmd == "pre-commit":
        pending = [t for t in tasks.values() if t["state"] == "integrating"]
        require(len(pending) == 1, "没有唯一待集成任务")
        t = pending[0]
        require(head() == t["parent"] and changes("--cached") == [t["file"]], "提交范围或基线不符")
        verify_tree(t, "")
        require(not changes(), "工作树有未暂存变动")
        s["checked"] = dict(id=t["id"], tree=git("write-tree"), at=now)
        return
    t = tasks[a.id]
    state = t["state"]
    if cmd == "show":
        require(lead or actor in [roles[r]["thread"] for r in (t["role"], t["reviewer"])],
                "无任务角色")
        log = db.execute("SELECT time,actor,op,attempt,detail FROM events WHERE task=? ORDER BY rowid",
                         (a.id,)).fetchall()
        history = [dict(time=at, actor=who, op=op, attempt=attempt, detail=json.loads(detail))
                   for at, who, op, attempt, detail in log]
        return {**t, **summary(t, now), "key": None, "gate": None, "history": history}
    require(state not in CLOSED, "任务已关闭")
    if cmd in ("probe", "authorize"):
        require(lead, "仅限负责人")
        check_session(t, t["worker"], "working", t["attempt"], now)
        if cmd == "probe":
            return native.probe(s, t)
        return native.authorize(s, t, a.nonce)
    if cmd == "grant":
        require(not {t["role"], t["reviewer"]}.intersection(s.get("invitations", {})),
                "等待角色核验，重新邀请或绑定后再签发")
        require(state in ("ready", "paused", "rework"), "不可重复签发")
        require(1 <= a.seconds <= 86400, "期限为 1 到 86400 秒")
        require(all(tasks[d]["state"] == "done" for d in t["depends"]), "等待依赖验收")
        for other in tasks.values():
            if other is t or other["state"] in CLOSED | {"ready"}:
                continue
            require(t["file"] not in other["reads"] and other["file"] not in t["reads"],
                    "读写冲突 " + other["id"])
        clean()
        compatible(t, head())
        worker = roles[t["role"]]["thread"]
        require(roles[t["reviewer"]]["thread"] not in t["authors"] + [worker], "审查身份冲突")
        t.update(worker=worker, attempt=uuid.uuid4().hex, state="offered", expires=now+a.seconds,
                 reason="", key=None, tests=None, sha256=None)
    elif cmd == "claim":
        check_session(t, actor, "offered", a.attempt, now)
        token = secrets.token_hex(24)
        t.update(state="working", key=digest(token.encode()))
        if actor not in t["authors"]:
            t["authors"].append(actor)
        return dict(token=token, **summary(t, now))
    elif cmd in ("draft", "submit"):
        check_session(t, actor, "working", a.attempt, now)
        require(secrets.compare_digest(digest(a.token.encode()), t["key"]), "凭证无效")
        if cmd == "draft":
            require(not t.get("gate"), "预检后草稿冻结，修改请暂停重发")
            require(a.body and "\0" not in a.body and len(a.body) <= 500000, "仅限小型文本")
            t.update(draft=a.body, draft_attempt=t["attempt"])
        else:
            native.verify_copy(t)
            require(t.get("draft_attempt") == t["attempt"], "本次尝试尚未交稿")
            t.update(tests=a.tests, sha256=digest(t["draft"].encode()))
            transition(t, "review")
    elif cmd in ("pause", "revoke", "cancel"):
        require(lead or (cmd == "pause" and actor == t["worker"] and state == "working"),
                "无操作权限")
        require(state != "revoked" or cmd == "cancel", "已撤销，需明确重启")
        transition(t, {"pause": "paused", "revoke": "revoked", "cancel": "cancelled"}[cmd], a.reason)
    elif cmd in ("restart", "retry"):
        require(state == ("revoked" if cmd == "restart" else "paused"), "先撤销或暂停")
        clean()
        t.update(base=head())
        transition(t, "ready", a.reason)
    elif cmd == "review":
        require(state == "review" and a.attempt == t["attempt"], "交卷状态不符")
        require(actor == roles[t["reviewer"]]["thread"] and actor not in t["authors"], "非独立审查")
        require(a.verdict in ("pass", "fail"), "需 pass 或 fail")
        clean()
        compatible(t, head())
        transition(t, "passed" if a.verdict == "pass" else "rework", a.evidence)
    elif cmd == "integrate":
        require(state == "passed" and hook_state() == "managed", "需要独立通过和本地 Git 钩子")
        require(not any(x["state"] == "integrating" for x in tasks.values()), "已有集成")
        t["parent"] = head()
        apply_draft(t)
        s["checked"] = None
        transition(t, "integrating")
    elif cmd == "accept":
        require(state == "integrating" and head() == a.commit, "不是待验收提交")
        require(git("rev-list", "--parents", "-1", "HEAD").split() == [a.commit, t["parent"]],
                "提交来源不符")
        require(changes(t["parent"], "HEAD") == [t["file"]], "提交范围不符")
        verify_tree(t, "HEAD")
        clean()
        require((s.get("checked") or {}).get("tree") == git("rev-parse", "HEAD^{tree}"),
                "没有匹配的提交检查")
        t.update(commit=a.commit, integration=a.tests)
        transition(t, "done")
    else:
        raise ValueError("未知操作")
    return summary(t, now)


def main():
    a = parse()
    if a.cmd == "pre-tool":
        event = json.load(sys.stdin)
        require(event.get("hook_event_name") == "PreToolUse" and event.get("session_id")
                and event.get("tool_name") and event.get("cwd"), "钩子事件不完整")
        raise ValueError("交稿模式禁止直接编辑，请通过 draft 提交文本")
    root = Path(a.C).absolute()
    for path in [*root.parents, root]:
        plain(path)
    os.chdir(a.C)
    location = workspace()
    if a.cmd == "preview":
        return dict(git=git("--version"), head=head(), workspace=location[0], hooks=hook_state(),
                    status=git("status", "--short"), initialized=DB.exists(),
                    rules=[f for f in ("AGENTS.md", "PROJECT_MEMORY.md", ".codex/hooks.json",
                                       ".codex/config.toml") if Path(f).exists()])
    actor = "hook" if a.cmd == "native-event" else identity()
    for value in vars(a).values():
        if isinstance(value, str):
            require(value.strip(), "参数不可为空")
    if a.cmd == "draft":
        a.body = sys.stdin.buffer.read(2000001).decode("utf-8-sig").replace("\r\n", "\n")
    if a.cmd in ("draft64", "submit64"):
        value = base64.b64decode(a.payload, altchars=b"-_", validate=True).decode("utf-8")
        require(value.strip() and "\0" not in value, "正文或测试记录为空")
        vars(a).pop("payload")
        a.cmd = a.cmd[:-2]
        if a.cmd == "draft":
            a.body = value.replace("\r\n", "\n")
        else:
            a.tests = value
    if os.path.lexists(DB):
        plain(DB)
        require(DB.stat().st_nlink == 1, "状态库链接异常")
    else:
        require(a.cmd == "init", "尚未初始化")
    with sqlite3.connect(DB, timeout=10, isolation_level=None) as db:
        db.execute("BEGIN IMMEDIATE")
        if a.cmd == "init":
            db.execute("CREATE TABLE IF NOT EXISTS state(data TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS events(time REAL,actor,op,task,attempt,detail)")
        row = db.execute("SELECT data FROM state").fetchone()
        s: dict[str, Any] = json.loads(row[0]) if row else dict(
            project=uuid.uuid4().hex, location=location, lead=actor, roles={}, tasks={}, clock=0)
        require(s["location"] == location, "工作区身份变化")
        host.managed_config = native.valid(s)
        now = time.time()
        if a.cmd not in ("status", "show", "doctor", "native-check"):
            require(now >= s["clock"], "时钟回拨，停止写入")
        result = dispatch(a, s, actor, now, db)
        if a.cmd not in ("status", "show", "doctor", "native-check"):
            s["clock"] = now
            db.execute("DELETE FROM state")
            db.execute("INSERT INTO state VALUES (?)", (json.dumps(s),))
            tid = getattr(a, "id", None)
            t = s["tasks"].get(tid, {})
            detail = {k: v for k, v in vars(a).items()
                      if k not in ("token", "nonce", "challenge", "proof", "C", "cmd")}
            db.execute("INSERT INTO events VALUES (?,?,?,?,?,?)",
                       (now, actor, a.cmd, tid, t.get("attempt"), json.dumps(detail, ensure_ascii=False)))
    if a.cmd == "native-event":
        require(not result, "project-team 反例已拒绝")
        return
    require(result != "failed", "拒绝样本被执行，停止授权")
    return result


if __name__ == "__main__":
    try:
        data = main()
        if data is not None:
            print(json.dumps(data, ensure_ascii=True))
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(2)
