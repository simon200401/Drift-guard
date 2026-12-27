"""Read-side Codex app-server transport. No active thread attachment."""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from queue import Empty, Queue
import shutil
import subprocess
import threading
import uuid


class HostError(Exception):
    pass


APP_BINARY = Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex")


def find_codex():
    if APP_BINARY.is_file():
        return str(APP_BINARY)
    if shutil.which("codex"):
        return shutil.which("codex")
    raise HostError("未找到 Codex 可执行文件。")


def thread_id(value):
    try:
        result = str(uuid.UUID(value))
        if result != value.lower():
            raise ValueError()
        return result
    except (TypeError, ValueError, AttributeError):
        raise HostError("会话标识不正确。") from None


def isolated_env(directory: Path):
    """Use a throwaway home. Never inherit a provider key or project settings."""
    home = directory / "system"
    temp = directory / "tmp"
    for path in [home, temp, directory / "codex", directory / "workspace"]:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return dict(
        HOME=str(home),
        CODEX_HOME=str(directory / "codex"),
        TMPDIR=str(temp),
        PATH="/usr/bin:/bin:/usr/sbin:/sbin",
        NO_PROXY="localhost,127.0.0.1",
        LANG="en_US.UTF-8",
        TERM="dumb",
    )


class CodexRPC:
    """Only initialization and two read operations are allowed by the observer."""

    allowed = frozenset(("initialize", "thread/read", "thread/turns/list"))

    def __init__(self, directory, *, binary=None, timeout=25.0):
        self.root = Path(directory).resolve()
        self.timeout = timeout
        if not (self.root / ".dg-synthetic").is_file():
            raise HostError("本版本只读取专用合成会话。")
        self.history = []
        self.serial = 0
        self.responses = Queue()
        self.notes = Queue()
        self.proc = subprocess.Popen(
            [binary or find_codex(), "app-server", "--stdio"],
            cwd=str(self.root / "workspace"),
            env=isolated_env(self.root),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        try:
            self.call(
                "initialize",
                dict(
                    clientInfo=dict(
                        name="dg-test" if type(self) is not CodexRPC else "dg-observer",
                        title="Drift-Guard",
                        version="0.1.0",
                    ),
                    capabilities=dict(experimentalApi=True),
                ),
            )
            self._write(dict(method="initialized"))
        except Exception:
            self.close()
            raise

    def _read(self):
        try:
            for line in self.proc.stdout:
                try:
                    row = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if "id" in row:
                    self.responses.put(row)
                elif type(self) is not CodexRPC:
                    self.notes.put(row)
        finally:
            self.responses.put(None)
            self.notes.put(None)

    def _write(self, obj):
        if self.proc.poll() is not None:
            raise HostError("Codex 接入进程已停止。")
        self.proc.stdin.write(json.dumps(obj, ensure_ascii=False).encode() + b"\n")
        self.proc.stdin.flush()

    def call(self, method, params):
        if method not in self.allowed:
            raise HostError("只读观察端拒绝该操作。")
        self.serial += 1
        self.history.append((method, params.get("threadId")))
        self._write(dict(method=method, id=self.serial, params=params))
        try:
            result = self.responses.get(timeout=self.timeout)
        except Empty:
            raise HostError("等待 Codex 超时。") from None
        if result is None:
            raise HostError("Codex 连接中断。")
        if "method" in result or result.get("id") != self.serial:
            raise HostError("宿主返回未预期的请求或乱序结果。")
        if "error" in result:
            raise HostError(
                method
                + " "
                + str(result["error"].get("code"))
                + " "
                + result["error"].get("message", "")[:220]
            )
        return result["result"]

    def close(self):
        if self.proc.poll() is None:
            with contextlib.suppress(OSError):
                self.proc.stdin.close()
            try:
                self.proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=2)
        self.reader.join(timeout=1)
        for f in [self.proc.stdin, self.proc.stdout]:
            with contextlib.suppress(OSError):
                f.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
