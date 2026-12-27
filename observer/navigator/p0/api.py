"""Product-independent control surface for a single selected Codex conversation.

The client supplies an initialized read transport. No account discovery,
default chat directory, model enrollment or UI actions take place on import.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from ..agy import _structured, LIGHT, DEEP
from ..analysis import AnalysisError
from ..record import SelectedThread
from ..rpc import thread_id, HostError
from .contract import RESPONSE
from .engine import Engine
from .lens import CheckedProvider
from .models import Provider, RateLimited, Unavailable
from .service import Scheduler
from .store import Vault


class BoundTransport:
    """Defense in depth: no listing, resuming, steering or other-thread request."""

    def __init__(self, rpc, tid):
        self.client = rpc
        self.tid = thread_id(tid)

    def call(self, method, params):
        if (
            method not in ("thread/read", "thread/turns/list")
            or params.get("threadId") != self.tid
        ):
            raise HostError("只可读已选择的单段对话")
        return self.client.call(method, params)


@dataclass(frozen=True)
class Transfer:
    """A session-specific opt-in passed by a caller after displaying disclosure."""

    selected: str
    destination: str
    share_visible_text: bool = False


class _SelectedCli:
    """Not enabled by default. Development captures use the stricter SyntheticCLI."""

    def __init__(self, selected, permission, before):
        if (
            not isinstance(permission, Transfer)
            or permission.share_visible_text is not True
            or permission.selected != selected
            or permission.destination != "antigravity-cli"
        ):
            raise PermissionError("需要当前会话对所选服务的明确授权")
        self.before = before

    def __call__(self, request):
        return self.guarded(request, lambda: False)

    def guarded(self, request, cancelled):
        if cancelled():
            raise Unavailable("已停用")
        if self.before() is False:
            raise RateLimited("额度检查拒绝新增调用")
        if cancelled():
            raise Unavailable("已取消发送")
        output = _structured(
            request.text(), RESPONSE, request.level, cancelled=cancelled
        )
        if output["model"] != dict(light=LIGHT, deep=DEEP)[request.level]:
            raise AnalysisError("模型路径不符")
        return dict(output, inputKey=request.digest, replayed=False)


class Navigator:
    """Detached discussion service. Public methods never pass data to the primary model."""

    def __init__(
        self,
        rpc,
        selected,
        provider: Provider,
        *,
        sink=None,
        folder=None,
        parallel=True,
        independent_reader=None,
        layered=False,
        current_reader=None,
    ):
        # This explicit experimental hook grants no additional host access.
        # Its reader receives the selected, bounded visible prefix only.
        if current_reader is not None and (
            not callable(current_reader) or folder is not None
        ):
            raise ValueError("实验判断需要独立的读取函数，且只支持仅内存的选定会话")
        self.thread = thread_id(selected)
        self._transport = BoundTransport(rpc, self.thread)
        self._sink = sink
        self.folder = Path(folder) if folder is not None else None
        vault = Vault(self.folder) if self.folder else None
        try:
            self._engine = Engine(
                SelectedThread(self._transport, self.thread),
                vault=vault,
                layered=layered,
            )
            if not sink and self._engine.mode.value == "display":
                self._engine.set_mode("shadow")
            if independent_reader is not None:
                provider = CheckedProvider(provider, independent_reader)
            if current_reader is None:
                self._service = Scheduler(
                    self._engine, provider, sink=sink, parallel=parallel
                )
            else:
                from .current import Combined

                self._service = Combined(
                    self._engine, provider, current_reader, sink=sink, parallel=parallel
                )
        except Exception:
            if vault:
                vault.close()
            raise

    @classmethod
    def with_cli(
        cls,
        rpc,
        selected,
        *,
        permission: Transfer,
        check_budget: Callable[[], None],
        **options,
    ):
        """Construct after session selection. Does not auto-start, fetch text or store permission."""
        if not callable(check_budget):
            raise ValueError("需要可调用的额度检查")
        model = _SelectedCli(thread_id(selected), permission, check_budget)
        return cls(rpc, selected, model, **options)

    @staticmethod
    def disclosure(*, folder=None, online=False):
        return dict(
            source="仅选中会话的可用用户文字、助手可见文字与计划。未解析附件和历史缺口单列。",
            model=(
                "Antigravity CLI 可能将证据片段与必要的讨论摘要提交至云端。"
                if online
                else "依赖调用方指定的分析服务。离线回放不发送材料。"
            ),
            retention=(
                "仅内存"
                if folder is None
                else f"当前会话的本地记录目录 {folder}，文件为明文，请保管好设备账户。"
            ),
            removal="清除本地观察记录，不改变宿主原文，也无法撤回已发出的模型请求。",
            controls="默认静默。反馈、展示状态和提醒不传回主 AI。",
        )

    def start(self, interval=0.35):
        self._service.start(interval)

    def drain(self, timeout=180):
        return self._service.wait_while_busy(timeout)

    def view(self, *, through=None, topic=None, raw=False):
        return self._service.control("inspect", through=through, topic=topic, raw=raw)

    def sources(self, refs, through=None):
        return self._service.control("cite", refs, through=through)

    def reminder_detail(self, key, *, include_context=False):
        """Expand an individual reminder locally, with its original lines."""
        if type(include_context) is not bool:
            raise ValueError("需明确指定是否展开更多原话")
        return self._service.control(
            "reminder_detail", key, include_context=include_context
        )

    def explain(self, event, through=None):
        return self._service.control("explain", event, through=through)

    def notify(self, on):
        if type(on) is not bool:
            raise TypeError("需要明确选择是否启用提醒")
        if on and not self._sink:
            raise ValueError("没有独立的用户提醒接收端")
        self._service.control("set_mode", "display" if on else "shadow")

    def respond(self, key, action, value=True):
        return self._service.control("acknowledge", key, action, value=value)

    def stop(self):
        self._service.control("stop")

    def resume(self):
        self._service.control("resume", SelectedThread(self._transport, self.thread))

    def reconnect(self, rpc):
        replacement = BoundTransport(rpc, self.thread)
        ok = self._service.control(
            "replace_reader", SelectedThread(replacement, self.thread)
        )
        self._transport = replacement
        return ok

    def retry(self):
        return self._service.control("retry")

    def erase(self):
        self._service.control("erase")

    def close(self):
        self._service.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
