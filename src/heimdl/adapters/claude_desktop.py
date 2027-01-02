"""Claude 桌面版会话，claude_code 适配器的可选来源：把 desktop_sessions.py 读到的翻成看板上的状态。"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from adapters import desktop_sessions as reader  # noqa: E402
from texts import t  # noqa: E402

STATES = {"busy": "running", "waiting": "waiting", "idle": "done", "shell": "running"}    # shell：一轮完了，后台命令还在跑
LEFTOVER = 86400        # 清单里的最后活动比那份半路登记晚这么多：后来又用过、正常收掉了


def safely(call, otherwise):
    """两处格式都没有公开约定：这一路出什么错都不能带倒整个适配器（后台会话靠它读）。"""
    try:
        return call()
    except Exception as exc:
        print(f"读桌面会话出错：{type(exc).__name__}: {str(exc)[:200]}", file=sys.stderr, flush=True)
        return otherwise


class Desktop:
    def __init__(self, home: Path, apps: list[Path] | None = None, talk=None):
        """talk(记录路径) 给按时间排好的对话消息，用来认这个会话最后一次动是什么时候。"""
        self.home, self.apps = Path(home), reader.app_dirs() if apps is None else [Path(a) for a in apps]
        self.talk = talk or (lambda path: [])
        self._read: dict = {}       # 清单有几百个文件，没变的不重读
        self.live: dict = {}        # local_… → 进程登记
        self.broken = False
        self._kept: dict | None = None
        self._traces: tuple | None = None

    def refresh(self) -> None:
        """每轮开头读一次登记；清单等用到才读。"""
        self._kept = self._traces = None
        self.live, self.broken = safely(lambda: reader.registry(self.home), ({}, True))

    def kept(self) -> dict:
        if self._kept is None:
            self._kept = safely(lambda: {ident: {**row, "title": str(row["title"])}
                                         for ident, row in reader.listed(self.apps, cache=self._read).items()}, {})
        return self._kept

    def traces(self) -> tuple[set, dict]:
        if self._traces is None:
            self._traces = reader.traces(self.home)
        return self._traces

    @staticmethod
    def unreadable(name: str, why: str) -> dict:
        return {"name": name, "state": "unreadable", "error": t(why)}

    def said_at(self, path: str) -> float | None:
        """最后一条消息的时间。记录文件的修改时间不能用：应用会不停往里记账。"""
        for message in reversed(self.talk(path)):
            try:
                return datetime.fromisoformat(message["time"].replace("Z", "+00:00")).timestamp()
            except ValueError:
                continue
        return None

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
                used, died = self.traces()
                if used & set(row["sessions"]):
                    return self.unreadable(name, "adapter.stillRunning")
                if ident in died and row["at"] - died[ident] < LEFTOVER:
                    return self.unreadable(name, "adapter.diedBusy")
                session = row["sessions"][-1] if row["sessions"] else ""
                return self._report(name, ident, "done", session, row["cwd"], row["at"] or None)
            status = data.get("status")
            if status not in STATES:
                return {"name": name, "state": "unreadable", "error": t("adapter.badState", state=status)}
            at = (data.get("statusUpdatedAt") or data.get("updatedAt") or 0) / 1000
            waiting = data.get("waitingFor") if status == "waiting" else ""
            agents = safely(lambda: reader.subagents(self.home, data), 0)     # 数不出来按没有，不能连累状态本身
            # 主控停着、子代理还在干：和后台会话一样报在跑，带上几个在干
            state = "running" if agents and STATES[status] == "done" else STATES[status]
            return self._report(name, ident, state, data.get("sessionId") or "", data.get("cwd") or "", at or None,
                                question=waiting if isinstance(waiting, str) else "",
                                children=agents + int(status == "shell"))
        except Exception as exc:
            return {"name": name, "state": "unreadable", "error": t("adapter.cannotRead", why=type(exc).__name__)}

    def _report(self, name, ident, state, session, cwd, at, question="", children=0) -> dict:
        """at 是记录里读不出消息时间时的退路：状态最后一次变化，或清单记的最后活动。"""
        path = str(reader.transcript(self.home, session) or "")
        return {"name": name, "state": state, "question": question, "detail": "", "ref": ident, "cwd": cwd,
                "updated_at": self.said_at(path) or at, "children": children, "_transcript": path}

    def candidates(self, mapped: dict, watched: set, held: set = frozenset()) -> tuple[list, set]:
        return safely(lambda: self._candidates(mapped, watched, held), ([], set()))

    def _candidates(self, mapped: dict, watched: set, held: set) -> tuple[list, set]:
        """映射之外要考虑的会话：[(时间, 短编号, 名字, 按名字出事实)]，和几个跑着的会话共用的名字。

        跑着的都算；没进程的只找核心盯着的名字，按清单里的标题对，后台会话占着的名字（held）不对。旁聊不算。
        共用一个名字时谁也不给本名，免得两个会话轮流顶着它。
        """
        taken = set(mapped.values())
        running = {}
        for ident, data in self.live.items():
            name, title = str(data.get("name") or ident), self.kept().get(ident, {}).get("title")
            if ident not in taken and not reader.is_side_chat(name) and not reader.is_side_chat(title):
                # 登记名和标题不一样、盯着的是标题：就按标题报，别让同名的旧会话顶上
                running[ident] = title if title in watched and name not in watched else name
        names = list(running.values())
        shared = {name for name in names if names.count(name) > 1}
        found = []
        for ident, name in running.items():
            short = ident[len("local_"):][:8]
            label = f"{name}@{short}" if name in shared else name
            stamps = (self.live[ident].get(key) for key in ("updatedAt", "statusUpdatedAt"))
            at = next((x for x in stamps if isinstance(x, (int, float))), 0)
            found.append((at / 1000, short, label,
                          lambda label, ident=ident: self.fact(label, ident)))
        wanted = {name for name in watched - set(names) - set(mapped) - held if not reader.is_side_chat(name)}
        matches: dict = {}
        if wanted:
            for ident, row in self.kept().items():
                if row["title"] in wanted and ident not in taken and ident not in self.live:
                    matches.setdefault(row["title"], []).append((not row["archived"], row["at"], ident))
        for name, rows in matches.items():
            still, at, ident = max(rows)        # 没归档的排在归档的前面
            current = sum(row[0] for row in rows)
            if current > 1 or (not current and len(rows) > 1):       # 全归档了又不止一个：说不清
                make = lambda label: self.unreadable(label, "adapter.sameName")
            else:
                make = lambda label, ident=ident: self.fact(label, ident)
            found.append((at, ident[len("local_"):][:8], name, make))
        return found, shared
