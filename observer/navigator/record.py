"""A view of the selected conversation. Only user-visible text enters this layer."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from typing import Optional, Tuple

from .rpc import HostError, thread_id


def fingerprint(value):
    return sha256(
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


@dataclass(frozen=True)
class Message:
    key: str
    role: str
    text: str
    phase: str


@dataclass(frozen=True)
class Turn:
    key: str
    status: str
    messages: Tuple[Message, ...]
    start: Optional[int] = None
    end: Optional[int] = None
    gaps: Tuple[str, ...] = ()

    @property
    def eligible(self):
        return self.status == "completed" and not self.gaps

    @property
    def pending(self):
        return self.status == "pending"


@dataclass(frozen=True)
class History:
    thread: str
    parent: Optional[str]
    turns: Tuple[Turn, ...]
    gaps: Tuple[str, ...] = ()

    @property
    def version(self):
        return fingerprint(asdict(self))

    @property
    def partial(self):
        return bool(self.gaps or any(t.gaps for t in self.turns))

    def prefix(self, length):
        return History(self.thread, self.parent, self.turns[:length], self.gaps)

    def trusted_for(self, turn):
        return not self.gaps and not turn.gaps and turn in self.turns

    def change_from(self, old):
        if old is None:
            return ("initial", 0)
        if (old.thread, old.parent) != (self.thread, self.parent):
            return ("switch", 0)
        for i, (before, after) in enumerate(zip(old.turns, self.turns)):
            if before != after:
                if before.key == after.key and before.status == "pending":
                    return ("completion", i)
                return ("revision", i)
        if len(self.turns) < len(old.turns):
            return ("revert", len(self.turns))
        if self.gaps != old.gaps:
            return ("coverage", 0)
        return (
            "append" if len(self.turns) > len(old.turns) else "unchanged",
            len(old.turns),
        )

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, h):
        return cls(
            thread_id(h["thread"]),
            h["parent"],
            tuple(
                Turn(
                    t["key"],
                    t["status"],
                    tuple(Message(**m) for m in t["messages"]),
                    t.get("start"),
                    t.get("end"),
                    tuple(t.get("gaps", [])),
                )
                for t in h["turns"]
            ),
            tuple(h["gaps"]),
        )

    def sources(self):
        return {m.key: m for t in self.turns for m in t.messages}


def _turn(row):
    if (
        not isinstance(row, dict)
        or not row.get("id")
        or row.get("itemsView", "full") != "full"
    ):
        raise HostError("取得的轮次只有摘要或缺少标识。")
    if not isinstance(row.get("items"), list):
        raise HostError("宿主未提供消息列表。")
    state = row.get("status")
    if state not in ("completed", "failed", "interrupted", "inProgress"):
        raise HostError("无法判断本轮的完成状态。")
    # The passive reader of an active paginated thread can see 'interrupted'
    # before the producing app-server has persisted the end of the turn.
    if state == "inProgress" or (
        state == "interrupted" and row.get("completedAt") is None
    ):
        state = "pending"
    seen = {}
    messages = []
    gaps = []
    for item in row["items"]:
        kind = item.get("type")
        if kind not in ("userMessage", "agentMessage", "plan"):
            if kind == "contextCompaction":
                gaps.append("宿主已压缩上下文，早期覆盖需核对")
            continue
        key = item.get("id")
        if not key:
            gaps.append("消息标识缺失")
            continue
        if kind == "userMessage":
            content = item.get("content", [])
            text = "".join(
                part.get("text", "") for part in content if part.get("type") == "text"
            )
            if any(x.get("type") != "text" for x in content):
                gaps.append("包含未解析的非文本内容")
            role, phase = "user", "input"
        else:
            text = item.get("text", "")
            role = "assistant"
            phase = "plan" if kind == "plan" else item.get("phase") or "unknown"
        if not isinstance(text, str):
            raise HostError("消息不是文本。")
        if text.strip():
            m = Message(key, role, text, phase)
            if key in seen:
                if m != seen[key]:
                    raise HostError("同一标识对应不同消息，暂缓使用。")
                continue
            seen[key] = m
            messages.append(m)
    if not any(m.role == "user" for m in messages):
        gaps.append("本轮缺少用户正文")
    if state == "completed" and not any(
        m.role == "assistant" and m.phase != "commentary" for m in messages
    ):
        gaps.append("本轮缺少完整回答")
    return Turn(
        row["id"],
        state,
        tuple(messages),
        row.get("startedAt"),
        row.get("completedAt"),
        tuple(dict.fromkeys(gaps)),
    )


class SelectedThread:
    """Never enumerate threads. Bind once and use a revision barrier around pagination."""

    def __init__(self, rpc, selected, page_size=50):
        self.rpc = rpc
        self.selected = thread_id(selected)
        self.page_size = page_size
        self.head = None
        self.current = None
        self.paused = False

    def _stamp(self):
        data = self.rpc.call(
            "thread/turns/list",
            dict(
                threadId=self.selected,
                itemsView="notLoaded",
                sortDirection="desc",
                limit=1,
            ),
        )
        return (data.get("itemsRevision"), fingerprint(data.get("data", [])))

    def _collect(self):
        rows = []
        cursors = set()
        cursor = None
        ids = set()
        keys = set()
        while True:
            req = dict(
                threadId=self.selected,
                itemsView="full",
                sortDirection="asc",
                limit=self.page_size,
            )
            if cursor is not None:
                req["cursor"] = cursor
            page = self.rpc.call("thread/turns/list", req)
            if not isinstance(page.get("data"), list):
                raise HostError("缺少完整的对话页。")
            for row in page["data"]:
                t = _turn(row)
                if t.key in ids or any(m.key in keys for m in t.messages):
                    raise HostError("分页期间消息重复或会话发生变化，需重新读取。")
                ids.add(t.key)
                keys.update(m.key for m in t.messages)
                rows.append(t)
            cursor = page.get("nextCursor")
            if cursor is None:
                break
            if not cursor or cursor in cursors or not page["data"]:
                raise HostError("无法继续核实较早的对话。")
            cursors.add(cursor)
        return tuple(rows)

    def poll(self):
        if self.paused:
            raise HostError("观察已停止。")
        if self.current is None:
            meta = self.rpc.call("thread/read", {"threadId": self.selected})["thread"]
            if meta.get("id") != self.selected or meta.get("ephemeral"):
                raise HostError("未找到所选的持久化会话。")
            self.parent = meta.get("forkedFromId")
        for _ in range(3):
            stamp = self._stamp()
            if stamp[0] and self.current is not None and self.head == stamp:
                return self.current
            rows = self._collect()
            if not stamp[0] and self._collect() != rows:
                continue
            if stamp != self._stamp():
                continue
            gaps = () if rows else ("尚无可核对的内容",)
            self.current = History(self.selected, self.parent, rows, gaps)
            self.head = stamp
            return self.current
        raise HostError("历史正在变化，尚未取得一致的记录。")

    def stop(self):
        self.paused = True
        self.current = None
        self.head = None
