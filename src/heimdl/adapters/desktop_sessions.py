"""读 Claude 桌面版的会话。只读，两处都没有公开约定：

- `~/.claude/sessions/<pid>.json`：跑着的进程登记。
- 桌面应用的会话清单 `claude-code-sessions/*/*/local_….json`：闲着的会话进程会被收掉、登记随之消失，靠它认。

会话按 local_… 认（重启不变，背后的 sessionId 会换）。

这个文件还有别的工具按路径单独加载（派活队列的桌面收件适配），所以只用标准库，不引用本项目别的模块，
不改 sys.path；改 app_dirs、registry、listed 的参数或返回值，要一起改那边。
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ID = re.compile(r"local_[0-9A-Za-z_-]+")      # 拿去拼文件名，通配符和路径分隔符不能混进来


def app_dirs() -> list[Path]:
    """桌面应用放数据的目录。"""
    if os.name == "nt":
        bases = [os.environ.get("APPDATA"), os.environ.get("LOCALAPPDATA")]
    elif sys.platform == "darwin":
        bases = [Path.home() / "Library" / "Application Support"]
    else:
        bases = [os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"]
    return [Path(base) / name for base in bases if base for name in ("Claude", "Claude-3p")]


def alive(pid: int, started=None) -> bool:
    """这个进程还在不在。Windows 上另核对创建时间（登记里的 procStart），挡住进程号被别人接着用。"""
    if not 0 < pid <= 0xFFFFFFFF:      # 更大的数传给系统调用会直接抛异常
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            pass
        return True
    import ctypes       # Windows 上 os.kill(pid, 0) 会发 Ctrl+C，不能用
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.c_void_p] * 4
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x1000, False, pid)        # 只查询
    if not handle:
        return ctypes.get_last_error() == 5             # 拒绝访问：进程在
    try:
        code, times = wintypes.DWORD(), (wintypes.FILETIME * 4)()
        if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 259:
            return False
        if not started or not kernel.GetProcessTimes(handle, *(ctypes.byref(x) for x in times)):
            return True
        return (times[0].dwHighDateTime << 32 | times[0].dwLowDateTime) == int(started)
    finally:
        kernel.CloseHandle(handle)


def is_side_chat(title) -> bool:
    """会话旁边开的小问答，不是一个主控会话。这是应用给它的默认标题，改过名的按普通会话算。"""
    return str(title or "").strip() == "Side chat"


def registry(home) -> tuple[dict, bool]:
    """(local_… → 跑着它的进程登记, 有没有读不出的)。命令行和子代理会话（entrypoint cli、sdk-cli）不在里面。"""
    live, broken = {}, False
    for path in (Path(home) / "sessions").glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not (str(data.get("entrypoint")).startswith("claude-desktop")
                    and alive(int(data["pid"]), data.get("procStart"))):
                continue
            ident = data.get("hostSessionId")
            if not (isinstance(ident, str) and ID.fullmatch(ident)):
                broken = True       # 在跑的桌面进程认不出是哪个会话：多半是格式变了，不能当别的都停着
                continue
            if ident not in live or (data.get("updatedAt") or 0) > (live[ident].get("updatedAt") or 0):
                live[ident] = data
        except FileNotFoundError:
            continue
        except Exception:       # 什么坏内容都只算读不出，不抛给加载它的一方
            # 文件名就是进程号：进程早没了的残留坏文件不算
            broken = broken or not path.stem.isdigit() or alive(int(path.stem))
    return live, broken


def traces(home) -> tuple[set, dict]:
    """(活着的进程在用的记录编号, local_… → 停在半路进程就没了的那份登记的时间)。

    前者不看 entrypoint 和 hostSessionId：格式变了、认不出是哪个会话时，靠记录编号仍知道它没停。
    """
    used, died = set(), {}
    for path in (Path(home) / "sessions").glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if alive(int(data["pid"]), data.get("procStart")):
                used.add(str(data.get("sessionId") or ""))
            elif data.get("status") in ("busy", "waiting") and isinstance(data.get("hostSessionId"), str):
                at = data.get("statusUpdatedAt") or data.get("updatedAt")
                at = at / 1000 if isinstance(at, (int, float)) else float("inf")      # 时间认不出：照样算
                died[data["hostSessionId"]] = max(died.get(data["hostSessionId"], 0), at)
        except Exception:
            continue
    return used - {""}, died


def listed(apps, ident: str | None = None, cache: dict | None = None) -> dict:
    """应用清单：local_… → {title, archived, sessions, cwd, at}。读不出的当没有。

    sessions 是它用过的记录编号，现在的排最后。给 ident 就只读那一个；
    整份要反复读时每次传同一个 cache，没改过的文件不重读。
    """
    if ident is not None and not ID.fullmatch(ident):
        return {}
    found: dict = {}
    for app in apps:
        for path in (Path(app) / "claude-code-sessions").glob(f"*/*/{ident or 'local_*'}.json"):
            try:
                stat = path.stat()
                stamp = (stat.st_mtime_ns, stat.st_size)
                old = None if cache is None else cache.get(path)
                if old and old[0] == stamp:
                    row = old[1]
                else:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    used = [*(data.get("priorCliSessionIds") or []), data.get("cliSessionId")]
                    row = {"title": data.get("title") or "", "archived": bool(data.get("isArchived")),
                           "sessions": [s for s in used if isinstance(s, str) and s], "cwd": data.get("cwd") or "",
                           "at": float(data.get("lastActivityAt") or 0) / 1000}
            except (OSError, ValueError, TypeError, AttributeError):
                continue
            if cache is not None:
                cache[path] = (stamp, row)
            if path.stem not in found or stamp[0] > found[path.stem][0]:       # 两个目录都有就用新写的
                found[path.stem] = (stamp[0], row)
    return {key: row for key, (_, row) in found.items()}


def transcript(home, session: str) -> Path | None:
    """这个 sessionId 的会话记录；换过工作目录的有几份，取最后写的那份。"""
    found = list((Path(home) / "projects").glob(f"*/{session}.jsonl")) if session else []
    return max(found, key=lambda p: p.stat().st_mtime) if found else None
