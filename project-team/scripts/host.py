"""Git 工作区和本地钩子。"""
import hashlib
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys
import uuid
from typing import Literal, overload


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def identity():
    value = os.getenv("CODEX_THREAD_ID", "")
    require(value and str(uuid.UUID(value)) == value, "需要宿主线程 ID")
    return value


@overload
def git(*args: str, raw: Literal[False] = False) -> str: ...


@overload
def git(*args: str, raw: Literal[True]) -> bytes: ...


def git(*args: str, raw: bool = False) -> str | bytes:
    p = subprocess.run(["git", "--no-optional-locks", *args], capture_output=True)
    require(p.returncode == 0, p.stderr.decode(errors="replace").strip() or "Git 检查失败")
    return p.stdout if raw else p.stdout.decode().strip()


def plain(path):
    s = path.lstat()
    require(not stat.S_ISLNK(s.st_mode) and not getattr(s, "st_file_attributes", 0) & 1024,
            "拒绝链接或重解析点")


def workspace():
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY"):
        require(not os.getenv(key), "拒绝重定向的 Git 环境")
    root = Path.cwd()
    require(root == Path(git("rev-parse", "--show-toplevel")), "请指定仓库根目录")
    for p in [*root.parents, root, root / ".git"]:
        plain(p)
    require(Path(".git").is_dir(), "仅支持独立仓库，请使用独立克隆")
    return [str(root), root.stat().st_ino, Path(".git").stat().st_ino]


def target(name):
    require(re.fullmatch(r"[\w.-]+(?:/[\w.-]+)*", name), "路径格式无效")
    path = Path()
    for part in name.split("/"):
        require(not part.startswith(".") and not part.endswith(".")
                and not re.fullmatch(r"(?i)(con|aux|nul|prn|com\d|lpt\d)(\..*)?", part),
                "拒绝保留路径")
        path /= part
        plain(path)
    require(path.is_file() and path.stat().st_nlink == 1, "仅接受独立普通文件")
    require(git("ls-files", "-z", "--error-unmatch", "--", name, raw=True) == name.encode()+b"\0",
            "需要已跟踪文件的精确名称")
    require(git("ls-files", "-s", "--", name).startswith("100644 "), "仅支持普通文本文件")
    return path


def head():
    return git("rev-parse", "--verify", "HEAD")


managed_config = False


def clean():
    status = git("status", "--porcelain", "--untracked-files=all")
    require(not status or (managed_config and status == "?? .codex/hooks.json"), "工作树不干净")


def compatible(task, current):
    base = task["base"]
    try:
        git("merge-base", "--is-ancestor", base, current)
    except ValueError as exc:
        raise ValueError("当前提交不包含任务基线，请暂停并核验") from exc
    require(not git("diff", "--name-only", base, current, "--", *task["reads"]),
            "材料或目标有变化，需重新核验基线")


def changes(*args):
    return git("diff", "--no-renames", "--name-only", "-z", *args, raw=True).decode().split("\0")[:-1]


def verify_tree(task, rev):
    name = task["file"]
    prefix = rev + ":" if rev else ":"
    require(git("show", prefix + name, raw=True) == task["draft"].encode(), "交付内容不符")
    before = git("ls-tree", task["base"], "--", name).split()[0]
    after = (git("ls-tree", rev, "--", name) if rev else git("ls-files", "-s", "--", name))
    require(before == after.split()[0] == "100644", "文件模式变化")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def hooks():
    return Path(".git/hooks")


def hook_files():
    script = Path(__file__).with_name("team.py").resolve()
    cmd = shlex.join([Path(sys.executable).as_posix(), "-B", script.as_posix()])
    return {key: f"#!/bin/sh\n# project-team v1\nexec {cmd} {key}\n".encode()
            for key in ("pre-commit", "pre-push")}


def hook_state():
    custom = subprocess.run(["git", "config", "--get", "core.hooksPath"], capture_output=True)
    if custom.returncode != 1:
        return "external"
    if os.path.lexists(hooks()):
        plain(hooks())
    states = []
    for name, body in hook_files().items():
        p = hooks() / name
        if os.path.lexists(p):
            plain(p)
            states.append("managed" if p.read_bytes() == body and os.access(p, os.X_OK) else "foreign")
        else:
            states.append("missing")
    return states[0] if len(set(states)) == 1 else "partial"


def configure(install):
    require(hook_state() != "external", "保留自定义 hooksPath")
    hooks().mkdir(exist_ok=True)
    plain(hooks())
    for name, body in hook_files().items():
        p = hooks() / name
        if os.path.lexists(p):
            plain(p)
            require(p.read_bytes() == body, "保留现有钩子，停止操作")
    for name, body in hook_files().items():
        p = hooks() / name
        if install:
            if not p.exists():
                with p.open("xb") as f:
                    f.write(body)
            p.chmod(0o755)
        elif p.exists() and p.read_bytes() == body:
            p.unlink()
