"""只启动这一个：按 JSON 配置拉起核心和适配器，挂了重启，改配置即生效，退出时子进程一起关。

属于适配层一侧（认得宿主）。核心仍可单独运行 server.py。
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import texts
from wording import link_scheme

ROOT = Path(__file__).resolve().parent


def load(config_path: Path) -> dict[str, list[str]]:
    """配置 → {子进程名: 命令行}。命令行变了就重启那一个，所以改配置不用重启本进程。"""
    config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    port = int(config.get("port", 4720))
    if not 0 < port < 65536:
        raise ValueError("port 要写 1-65535")
    core = [sys.executable, str(ROOT / "server.py"), "--port", str(port)]
    if config.get("db"):
        core += ["--db", str(config_path.resolve().parent / config["db"])]     # 相对路径按配置文件所在目录
    if config.get("allow_origin"):
        core += ["--allow-origin", config["allow_origin"]]
    if config.get("user"):
        core += ["--user", config["user"]]
    schemes = config.get("link_schemes") or []
    if not isinstance(schemes, list):
        raise ValueError("link_schemes 要写协议名的列表")
    for name in schemes:
        core += ["--link-scheme", link_scheme(name)]
    lang = config.get("lang")
    if lang:
        if lang not in texts.LANGS:
            raise ValueError(f"lang 只能是 {'、'.join(texts.LANGS)}")
        core += ["--lang", lang]
    commands = {"core": core}
    digest = config.get("digest") or {}
    for name, options in (config.get("adapters") or {}).items():
        argv = [sys.executable, str(ROOT / "adapters" / f"{name}.py"), "--url", f"http://127.0.0.1:{port}"]
        interval = float(options.get("interval", 300 if name == "github" else 30))
        if not interval > 0:
            raise ValueError(f"{name} 的 interval 要大于 0")
        argv += ["--watch", str(interval)]
        if lang:        # 适配器报上来的“读不到”这类话也会上页面
            argv += ["--lang", lang]
        if name == "claude_code":
            argv += ["--discover", str(float(options.get("discover", 24)))]
            for key in ("model", "endpoint"):       # 旁路摘要用哪个模型；开关和间隔在任务板里改
                if digest.get(key):
                    argv += [f"--digest-{key}", str(digest[key])]
            for session, job in sorted((options.get("sessions") or {}).items()):
                argv += ["--map", f"{session}={job}"]
            if options.get("jobs_dir"):
                argv += ["--jobs-dir", options["jobs_dir"]]
            if options.get("desktop"):
                argv.append("--desktop")
        elif name == "hermes":
            argv += ["--file", str(options["file"])]
            if options.get("chat"):
                argv += ["--chat", str(options["chat"])]
        elif name == "github":
            ignore = options.get("ignore_authors") or []
            if not isinstance(ignore, list) or any(not isinstance(x, str) for x in ignore):
                raise ValueError("ignore_authors 要写账号名的列表")
            for author in ignore:
                argv += ["--ignore-author", author]
        else:
            raise ValueError(f"不认识的适配器：{name}")
        commands[name] = argv
    scan = config.get("scan")
    if scan is not None and scan is not False:      # 写了只是起扫描器；调不调模型由人在设置面板里开，默认关
        if not isinstance(scan, dict):
            raise ValueError('scan 要写成对象，用默认模型写 "scan": {}')
        argv = [sys.executable, str(ROOT / "adapters" / "scan.py"), "--url", f"http://127.0.0.1:{port}", "--watch", "60"]
        for key in ("model", "endpoint"):
            if scan.get(key):
                argv += [f"--{key}", str(scan[key])]
        commands["scan"] = argv + (["--lang", lang] if lang else [])
    return commands


def bind_to_me():
    """Windows：本进程无论怎么结束（含被强杀），加进来的子进程都跟着结束。"""
    if os.name != "nt":
        return lambda process: None
    import ctypes
    from ctypes import wintypes

    class Limits(ctypes.Structure):     # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64), ("flags", wintypes.DWORD),
                    ("min_set", ctypes.c_size_t), ("max_set", ctypes.c_size_t), ("active", wintypes.DWORD),
                    ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD),
                    ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    limits = Limits(flags=0x2000)       # KILL_ON_JOB_CLOSE
    if not job or not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
        raise ctypes.WinError(ctypes.get_last_error())

    def add(process):
        if not kernel.AssignProcessToJobObject(job, int(process._handle)) and process.poll() is None:
            print(f"警告：pid={process.pid} 没能绑到本进程，强杀时可能残留", flush=True)

    return add


def stop(process) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(5)


class Children:
    def __init__(self):
        self.running: dict = {}     # 名字 → (命令行, 进程, 启动时间)
        self.retry: dict = {}       # 名字 → (连续早退次数, 最早重启时间)
        self.bind = bind_to_me()

    def apply(self, commands: dict) -> None:
        for name, (argv, process, _) in list(self.running.items()):
            if commands.get(name) != argv:
                stop(process)
                del self.running[name]
                self.retry.pop(name, None)
        now = time.time()
        for name, argv in commands.items():
            if name in self.running:
                _, process, started = self.running[name]
                if process.poll() is None:
                    continue
                fails = 0 if now - started > 60 else self.retry.get(name, (0, 0))[0]
                delay = min(30, 2 ** fails - 1)
                self.retry[name] = (fails + 1, now + delay)
                print(f"{name} 退出了（码 {process.returncode}），{delay} 秒后重启", flush=True)
                del self.running[name]
            if now < self.retry.get(name, (0, 0))[1]:
                continue
            process = subprocess.Popen(argv, stdin=subprocess.DEVNULL)
            self.bind(process)
            self.running[name] = (argv, process, now)
            print(f"启动 {name} pid={process.pid}", flush=True)

    def close(self) -> None:
        for _, process, _ in reversed(list(self.running.values())):
            stop(process)
        self.running.clear()


def port_of(core: list[str]) -> int:
    return int(core[core.index("--port") + 1])


def wait_core(children: Children, port: int) -> bool:
    deadline = time.time() + 20
    while time.time() < deadline and children.running["core"][1].poll() is None:
        try:
            socket.create_connection(("127.0.0.1", port), 1).close()
            return True
        except OSError:
            time.sleep(0.1)
    return False


def interrupt(*_):
    raise KeyboardInterrupt


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="按配置启动任务板（核心和适配器）")
    parser.add_argument("--config", type=Path, required=True, help="见 run.example.json")
    parser.add_argument("--poll", type=float, default=2, metavar="秒", help="多久查一次子进程和配置")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        commands = load(args.config)
        with socket.socket() as probe:      # 端口被占就直接说，别让适配器报给别人
            probe.bind(("127.0.0.1", port_of(commands["core"])))
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
        print(f"启动不了：{exc}", flush=True)
        return 2
    for name in ("SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), interrupt)
    children = Children()
    complaint = ""
    try:
        children.apply({"core": commands["core"]})
        if not wait_core(children, port_of(commands["core"])):
            print("核心没起来", flush=True)
            return 2
        while True:
            children.apply(commands)
            time.sleep(args.poll)
            try:
                commands, complaint = load(args.config), ""
            except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
                if str(exc) != complaint:       # 改到一半的配置：沿用上一份，只说一次
                    complaint = str(exc)
                    print(f"配置读不了，沿用上一份：{exc}", flush=True)
    except KeyboardInterrupt:
        return 0
    finally:
        children.close()


if __name__ == "__main__":
    sys.exit(main())
