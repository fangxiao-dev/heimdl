"""Claude 桌面版会话，claude_code 适配器的可选来源。只读，两处都没有公开约定：

- `~/.claude/sessions/<pid>.json`：跑着的进程登记，说现在忙还是闲。
- 桌面应用的会话清单 `claude-code-sessions/*/*/local_….json`：闲着的会话进程会被收掉、登记随之消失，靠它认。

会话按 local_… 认（重启不变，背后的 sessionId 会变）；命令行和子代理会话（entrypoint cli、sdk-cli）不认。
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from texts import t  # noqa: E402

ID = re.compile(r"local_[0-9A-Za-z_-]+")      # 拿去拼文件名，通配符和路径分隔符不能混进来
STATES = {"busy": "running", "waiting": "waiting", "idle": "done", "shell": "done"}    # shell：一轮完了，后台命令还在跑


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
    if pid <= 0:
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


class Desktop:
    def __init__(self, home: Path, apps: list[Path] | None = None):
        self.home, self.apps = Path(home), app_dirs() if apps is None else [Path(a) for a in apps]
        self._read: dict = {}       # 清单文件 → (修改时间和大小, 内容)：几百个文件，没变的不重读
        self.live: dict = {}        # local_… → 进程登记
        self.broken = False
        self._kept: dict | None = None

    def refresh(self) -> None:
        """每轮开头读一次登记；清单等用到才读。"""
        self.live, self.broken, self._kept = {}, False, None
        for path in (self.home / "sessions").glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                ident = data.get("hostSessionId")
                if not (str(data.get("entrypoint")).startswith("claude-desktop") and ident and ID.fullmatch(ident)
                        and alive(int(data["pid"]), data.get("procStart"))):
                    continue
                if ident not in self.live or (data.get("updatedAt") or 0) > (self.live[ident].get("updatedAt") or 0):
                    self.live[ident] = data
            except FileNotFoundError:
                continue
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                # 文件名就是进程号：进程早没了的残留坏文件不算
                self.broken = self.broken or not path.stem.isdigit() or alive(int(path.stem))

    def kept(self) -> dict:
        """local_… → 清单里的 {title, archived, session, cwd, at}。读不出的当没有。"""
        if self._kept is None:
            found, read = {}, {}
            for app in self.apps:
                for path in (app / "claude-code-sessions").glob("*/*/local_*.json"):
                    try:
                        stat = path.stat()
                        stamp = (stat.st_mtime_ns, stat.st_size)
                        old = self._read.get(path)
                        if old and old[0] == stamp:
                            row = old[1]
                        else:
                            data = json.loads(path.read_text(encoding="utf-8"))
                            row = {"title": data.get("title") or "", "archived": bool(data.get("isArchived")),
                                   "session": data.get("cliSessionId") or "", "cwd": data.get("cwd") or "",
                                   "at": float(data.get("lastActivityAt") or 0) / 1000}
                    except (OSError, ValueError, TypeError, AttributeError):
                        continue
                    read[path] = (stamp, row)
                    if path.stem not in found or stamp[0] > found[path.stem][0]:
                        found[path.stem] = (stamp[0], row)
            self._read, self._kept = read, {ident: row for ident, (_, row) in found.items()}
        return self._kept

    def transcript(self, session: str) -> Path | None:
        found = list((self.home / "projects").glob(f"*/{session}.jsonl")) if session else []
        return max(found, key=lambda p: p.stat().st_mtime) if found else None

    @staticmethod
    def unreadable(name: str, why: str) -> dict:
        return {"name": name, "state": "unreadable", "error": t(why)}

    def fact(self, name: str, ident: str) -> dict:
        """按编号报一个会话。没有进程的算停了，但要清单里认得它、且登记都读得出。"""
        data = self.live.get(ident)
        try:
            if data is None:
                if self.broken:
                    return self.unreadable(name, "adapter.registryBroken")
                row = self.kept().get(ident)
                if row is None:
                    return self.unreadable(name, "adapter.noDesktop")
                return self._report(name, ident, "done", row["session"], row["cwd"], row["at"] or None)
            status = data.get("status")
            if status not in STATES:
                return {"name": name, "state": "unreadable", "error": t("adapter.badState", state=status)}
            session = data.get("sessionId") or ""
            at = (data.get("statusUpdatedAt") or data.get("updatedAt") or 0) / 1000
            path = self.transcript(session)
            if status == "busy" and path:      # 登记只在忙闲切换时改写，忙的时候进展看记录
                at = max(at, path.stat().st_mtime)
            waiting = data.get("waitingFor") if status == "waiting" else ""
            return self._report(name, ident, STATES[status], session, data.get("cwd") or "", at or None,
                                question=waiting if isinstance(waiting, str) else "", children=int(status == "shell"))
        except (OSError, ValueError, TypeError) as exc:
            return {"name": name, "state": "unreadable", "error": t("adapter.cannotRead", why=type(exc).__name__)}

    def _report(self, name, ident, state, session, cwd, at, question="", children=0) -> dict:
        path = self.transcript(session)
        return {"name": name, "state": state, "question": question, "detail": "", "ref": ident, "cwd": cwd,
                "updated_at": at, "children": children, "_transcript": str(path or "")}

    def candidates(self, mapped: dict, watched: set) -> tuple[list, set]:
        """映射之外要考虑的会话：[(时间, 短编号, 名字, 按名字出事实)]，和几个跑着的会话共用的名字。

        跑着的都算；没进程的只找核心盯着的名字，按清单里的标题对。
        共用一个名字时谁也不给本名，免得两个会话轮流顶着它。
        """
        taken = set(mapped.values())
        running = {ident: str(data.get("name") or ident) for ident, data in self.live.items() if ident not in taken}
        names = list(running.values())
        shared = {name for name in names if names.count(name) > 1}
        found = []
        for ident, name in running.items():
            short = ident[len("local_"):][:8]
            label = f"{name}@{short}" if name in shared else name
            found.append(((self.live[ident].get("updatedAt") or 0) / 1000, short, label,
                          lambda label, ident=ident: self.fact(label, ident)))
        wanted = watched - set(names) - set(mapped)
        matches: dict = {}
        if wanted:
            for ident, row in self.kept().items():
                if row["title"] in wanted and ident not in taken and ident not in self.live:
                    matches.setdefault(row["title"], []).append((not row["archived"], row["at"], ident))
        for name, rows in matches.items():
            still, at, ident = max(rows)        # 没归档的排在归档的前面
            if sum(row[0] for row in rows) > 1:
                make = lambda label: self.unreadable(label, "adapter.sameName")
            else:
                make = lambda label, ident=ident: self.fact(label, ident)
            found.append((at, ident[len("local_"):][:8], name, make))
        return found, shared
