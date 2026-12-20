"""Persistent external session store for Drift-Guard MCP server and CLI hooks."""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Optional

from dotenv import load_dotenv

from .engine import DriftGuardEngine
from .llm_client import LLMClient, LLMConfig

REPO_ROOT = Path(__file__).resolve().parent.parent
# Load user-level ~/.drift-guard/.env first (takes precedence over repo .env without overriding shell env)
load_dotenv(Path(os.getenv("DRIFT_GUARD_HOME", str(Path.home() / ".drift-guard"))) / ".env")
load_dotenv(REPO_ROOT / ".env")


def _atomic_write_json(target: Path, data: Any) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, target)
    except Exception:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def detect_judge_mode() -> dict[str, Any]:
    """Inspect configured judge channel without making any network call."""
    explicit_provider = os.getenv("DRIFT_GUARD_JUDGE_PROVIDER") or os.getenv("DEFAULT_JUDGE_PROVIDER")
    has_gemini_key = bool(os.getenv("GEMINI_API_KEY"))
    has_openai_key = bool(os.getenv("OPENAI_API_KEY"))
    has_api = has_gemini_key or has_openai_key
    if explicit_provider == "agy_cli":
        return {"recommended_judge_mode": "external_cli", "has_http_api_key": has_api}
    if explicit_provider in {"gemini", "openai"} or has_api:
        return {"recommended_judge_mode": "external_api", "has_http_api_key": has_api}
    return {"recommended_judge_mode": "subagent_recommended", "has_http_api_key": False}


def get_store_dir() -> Path:
    base = Path(os.getenv("DRIFT_GUARD_HOME", str(Path.home() / ".drift-guard")))
    sessions_dir = base / "sessions"
    sessions_dir.mkdir(parents=True, exist_ok=True)
    return sessions_dir


def sanitize_session_id(session_id: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "_", session_id.strip())
    return cleaned[:80] or "default"


def make_default_judge_client(*, agy_default: Optional[str] = None) -> LLMClient:
    """Resolve independent judge model config from env or local CLI availability."""
    provider = os.getenv("DRIFT_GUARD_JUDGE_PROVIDER") or os.getenv("DEFAULT_JUDGE_PROVIDER")
    model = os.getenv("DRIFT_GUARD_JUDGE_MODEL") or os.getenv("DEFAULT_JUDGE_MODEL")
    effort = os.getenv("DRIFT_GUARD_JUDGE_EFFORT", "low")

    if provider == "agy_cli" and model in (None, "", "default"):
        model = agy_default

    if not provider:
        if os.getenv("GEMINI_API_KEY"):
            provider, model = "gemini", model or "gemini-2.5-flash"
        elif os.getenv("OPENAI_API_KEY"):
            provider, model = "openai", model or "gpt-4.1-mini"
        elif shutil.which("codex") or (Path.home() / ".nvm/versions/node").exists():
            provider, model = "codex_cli", model or "gpt-6.2-sol"
        else:
            provider, model = "gemini_cli", model or "default"

    return LLMClient(
        LLMConfig(
            provider=provider,  # type: ignore[arg-type]
            model=model or "default",
            reasoning_effort=effort,
        )
    )


class SessionStore:
    def __init__(self, sessions_dir: Optional[Path] = None) -> None:
        self.sessions_dir = sessions_dir or get_store_dir()
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        self.active_map_path = self.sessions_dir.parent / "active_sessions.json"
        self.hook_state_dir = self.sessions_dir.parent / "hook_state"
        self.hook_state_dir.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def lock(self, sid: str, *, worker: bool = False, maintenance: bool = False, blocking: bool = True):
        """Only the background worker holds a lock during inference."""
        root = self.sessions_dir.parent / "locks"
        root.mkdir(parents=True, exist_ok=True)
        prefix = "maintenance" if maintenance else ("worker" if worker else "state")
        nonblocking = worker or maintenance or not blocking
        with (root / f"{prefix}-{sanitize_session_id(sid)}.lock").open("a+b") as handle:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK if nonblocking else msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
            yield handle  # POSIX workers can inherit this held lock across exec.

    def path_for(self, session_id: str) -> Path:
        return self.sessions_dir / f"{sanitize_session_id(session_id)}.json"

    def hook_state_path(self, session_id: str) -> Path:
        return self.hook_state_dir / f"{sanitize_session_id(session_id)}.json"

    def read_hook_state(self, session_id: str) -> dict[str, Any]:
        p = self.hook_state_path(session_id)
        if not p.exists():
            return {}
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Invalid hook state")
        return data

    def write_hook_state(self, session_id: str, state: dict[str, Any]) -> None:
        _atomic_write_json(self.hook_state_path(session_id), state)

    def bind_active(self, session_id: str, key: str = "global") -> None:
        """Map a workspace key to an active session_id for CLI hooks that lack a conversation UUID."""
        sid = sanitize_session_id(session_id)
        data: dict[str, str] = {}
        if self.active_map_path.exists():
            try:
                data = json.loads(self.active_map_path.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        if key:
            data[key] = sid
        _atomic_write_json(self.active_map_path, data)

    def resolve_active(self, candidates: list[str], allow_map_fallback: bool = True) -> Optional[str]:
        for c in candidates:
            if not c:
                continue
            sid = sanitize_session_id(c)
            if self.exists(sid):
                return sid
        if allow_map_fallback and self.active_map_path.exists():
            try:
                data = json.loads(self.active_map_path.read_text(encoding="utf-8"))
            except Exception:
                data = {}
            for c in candidates:
                mapped = data.get(c)
                if mapped and self.exists(mapped):
                    return mapped
        return None

    def exists(self, session_id: str) -> bool:
        return self.path_for(session_id).exists()

    def load(self, session_id: str, judge_client: Optional[LLMClient] = None, *, strict: bool = False) -> DriftGuardEngine:
        client = judge_client or make_default_judge_client()
        p = self.path_for(session_id)
        if not p.exists() and not strict:
            return DriftGuardEngine(judge_client=client)
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return DriftGuardEngine.from_state_dict(data, judge_client=client)
        except Exception:
            if strict:
                raise
            return DriftGuardEngine(judge_client=client)

    def save(self, session_id: str, engine: DriftGuardEngine, bind_key: Optional[str] = None) -> Path:
        p = self.path_for(session_id)
        _atomic_write_json(p, engine.to_state_dict())
        self.bind_active(session_id, bind_key or os.getcwd())
        return p

    def list_sessions(self) -> list[dict[str, Any]]:
        items = []
        for p in sorted(self.sessions_dir.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                g = data.get("ledger", {}).get("goal", {})
                prog = data.get("ledger", {}).get("progress", {})
                items.append(
                    {
                        "session_id": p.stem,
                        "goal_status": g.get("status", "draft"),
                        "core_purpose": g.get("core_purpose", ""),
                        "turns": len(data.get("history", [])),
                        "status_light": prog.get("status_light", "green"),
                        "core_stalled_turns": prog.get("core_stalled_turns", 0),
                    }
                )
            except Exception:
                continue
        return items
