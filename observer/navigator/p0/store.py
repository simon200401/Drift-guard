"""One local observation per chosen directory. Never search a host profile."""

from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path

from ..record import fingerprint


class StoreError(Exception):
    pass


class Vault:
    """Atomic, mode-0600 checkpoints. A blank lock is the only shared file.

    A live object holds an exclusive lease so a second process cannot resurrect
    erased data. Readers must ask the owner for an explicit snapshot.
    """

    def __init__(self, path):
        self.path = Path(path)
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.path.is_symlink() or self.path.stat().st_mode & 0o077:
            raise StoreError("观察目录必须是仅本账户可读的独立目录")
        self.file = self.path / "observation.json"
        self.part = self.path / "observation.next"
        self.fd = os.open(
            self.path / ".owner", os.O_NOFOLLOW | os.O_RDWR | os.O_CREAT, 0o600
        )
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            os.close(self.fd)
            self.fd = None
            raise StoreError("此观察目录已有运行实例") from exc
        self.part.unlink(missing_ok=True)

    def check(self):
        if self.fd is None:
            raise StoreError("存储已关闭")

    def load(self):
        self.check()
        if not self.file.exists():
            return None
        if self.file.is_symlink() or self.file.stat().st_mode & 0o077:
            raise StoreError("观察存档路径或权限异常")
        try:
            row = json.loads(self.file.read_text())
            if row["format"] != 1 or row["fingerprint"] != fingerprint(row["data"]):
                raise ValueError()
            return row["data"]
        except (ValueError, KeyError, TypeError, OSError) as exc:
            raise StoreError("存档不完整，未覆盖旧记录") from exc

    def save(self, data):
        self.check()
        blob = dict(format=1, fingerprint=fingerprint(data), data=data)
        try:
            with os.fdopen(
                os.open(
                    self.part,
                    os.O_WRONLY | os.O_NOFOLLOW | os.O_EXCL | os.O_CREAT,
                    0o600,
                ),
                "w",
            ) as f:
                json.dump(
                    blob, f, ensure_ascii=False, separators=(",", ":"), allow_nan=False
                )
                f.flush()
                os.fsync(f.fileno())
            os.replace(self.part, self.file)
        except (OSError, TypeError, ValueError) as exc:
            self.part.unlink(missing_ok=True)
            raise StoreError("无法写入观察记录，已暂停送达") from exc

    def erase(self):
        self.check()
        self.part.unlink(missing_ok=True)
        self.file.unlink(missing_ok=True)

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
