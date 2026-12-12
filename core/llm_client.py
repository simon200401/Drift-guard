"""Unified LLM client supporting both API keys (Gemini / OpenAI-compatible) and local CLIs (agy / codex / gemini)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)

AGY_MODEL = "gemini-4-hydrogen-medium"
ProviderType = Literal["agy_cli", "codex_cli", "gemini_cli", "gemini", "openai"]

# Approximate per-1M token USD pricing for standard API models (subscription CLIs cost $0 marginal)
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.5-flash-lite": (0.075, 0.30),
    "gemini-2.5-pro": (1.25, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1": (2.00, 8.00),
    "gpt-4o": (2.50, 10.00),
    "deepseek-chat": (0.27, 1.10),
}


@dataclass
class LLMConfig:
    provider: ProviderType = "agy_cli"
    model: str = ""
    reasoning_effort: str = "low"  # Used by codex_cli / reasoning models
    api_key: str | None = None
    base_url: str | None = None
    temperature: float = 0.2
    timeout: int = 120

    def __post_init__(self) -> None:
        if not self.model or self.model == "default":
            self.model = {"agy_cli": AGY_MODEL, "codex_cli": "gpt-6.2-sol"}.get(self.provider, "default")


@dataclass
class LLMCallResult:
    text: str
    parsed: Any = None
    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    model_used: str = ""
    duration_seconds: float | None = None


def _resolve_cli_binary(name: str) -> str:
    if name == "agy":
        local = Path.home() / ".local" / "bin" / "agy"
        if local.is_file() and os.access(local, os.X_OK):
            return str(local)
        found = shutil.which(name)
        if found:
            return str(Path(found).absolute())
        raise FileNotFoundError("Antigravity CLI not found at ~/.local/bin/agy or on PATH")
    found = shutil.which(name)
    if found:
        return found
    # Check common nvm / homebrew locations on macOS
    candidates = [
        Path.home() / ".nvm/versions/node",
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
    ]
    nvm_dir = candidates[0]
    if nvm_dir.exists():
        for ver in sorted(nvm_dir.iterdir(), reverse=True):
            p = ver / "bin" / name
            if p.exists():
                return str(p)
    for d in candidates[1:]:
        p = d / name
        if p.exists():
            return str(p)
    raise FileNotFoundError(f"CLI binary '{name}' not found in PATH or ~/.nvm")


def strictify_json_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Resolve $defs/$ref inline and enforce strict OpenAI/Codex JSON Schema rules."""
    defs = schema.get("$defs", {})

    def _transform(node: Any) -> Any:
        if isinstance(node, list):
            return [_transform(x) for x in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            ref_name = node["$ref"].split("/")[-1]
            return _transform(defs[ref_name])

        out: dict[str, Any] = {}
        for k, v in node.items():
            if k in {"$defs", "title", "default"}:
                continue
            out[k] = _transform(v)

        if out.get("type") == "object":
            props = out.get("properties", {})
            out["required"] = list(props.keys())
            out["additionalProperties"] = False
        return out

    return _transform(schema)


def _gemini_clean_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Strip additionalProperties for Gemini REST responseSchema compatibility."""
    if isinstance(schema, list):
        return [_gemini_clean_schema(x) for x in schema]
    if not isinstance(schema, dict):
        return schema
    return {k: _gemini_clean_schema(v) for k, v in schema.items() if k != "additionalProperties"}


NON_RETRYABLE_PATTERNS = (
    "usage limit",
    "rate_limit",
    "quota",
    "403 forbidden",
    "unable to load site",
    "api_key is required",
    "invalid_api_key",
    "no longer supported",
    "unauthorized",
)


def is_non_retryable_error(err_text: str) -> bool:
    low = (err_text or "").lower()
    return any(pat in low for pat in NON_RETRYABLE_PATTERNS)


def estimate_cost_usd(provider: str, model: str, input_tokens: int, output_tokens: int) -> float:
    if provider in {"agy_cli", "codex_cli", "gemini_cli"}:
        return 0.0
    for key, (in_rate, out_rate) in MODEL_PRICING_PER_1M.items():
        if key in model:
            return round((input_tokens * in_rate + output_tokens * out_rate) / 1_000_000, 6)
    return 0.0


class LLMClient:
    """Thin multi-provider client for both free-form chat and structured JSON judgment."""

    def __init__(self, config: LLMConfig) -> None:
        self.config = config

    def generate_text(
        self,
        messages: list[dict[str, str]],
        system_prompt: str = "",
    ) -> LLMCallResult:
        t0 = time.perf_counter()
        prov = self.config.provider
        if prov == "agy_cli":
            res = self._call_agy_cli(messages, system_prompt, None)
        elif prov == "codex_cli":
            res = self._call_codex_cli(messages, system_prompt, schema_cls=None)
        elif prov == "gemini_cli":
            res = self._call_gemini_cli(messages, system_prompt)
        elif prov == "gemini":
            res = self._call_gemini_api(messages, system_prompt, schema_cls=None)
        elif prov == "openai":
            res = self._call_openai_api(messages, system_prompt, schema_cls=None)
        else:
            raise ValueError(f"Unsupported provider: {prov}")
        res.latency_ms = int((time.perf_counter() - t0) * 1000)
        return res

    def generate_structured(
        self,
        messages: list[dict[str, str]],
        schema_cls: type[T],
        system_prompt: str = "",
    ) -> LLMCallResult:
        t0 = time.perf_counter()
        prov = self.config.provider
        if prov == "agy_cli":
            res = self._call_agy_cli(messages, system_prompt, schema_cls)
        elif prov == "codex_cli":
            res = self._call_codex_cli(messages, system_prompt, schema_cls=schema_cls)
        elif prov == "gemini_cli":
            res = self._call_gemini_cli(messages, system_prompt, schema_cls=schema_cls)
        elif prov == "gemini":
            res = self._call_gemini_api(messages, system_prompt, schema_cls=schema_cls)
        elif prov == "openai":
            res = self._call_openai_api(messages, system_prompt, schema_cls=schema_cls)
        else:
            raise ValueError(f"Unsupported provider: {prov}")
        res.latency_ms = int((time.perf_counter() - t0) * 1000)
        return res

    def _flatten_prompt(self, messages: list[dict[str, str]], system_prompt: str) -> str:
        parts = []
        if system_prompt:
            parts.append(f"[SYSTEM]\n{system_prompt}")
        for m in messages:
            role = m.get("role", "user").upper()
            parts.append(f"[{role}]\n{m['content']}")
        return "\n\n".join(parts)

    def _call_agy_cli(
        self, messages: list[dict[str, str]], system_prompt: str, schema_cls: type[BaseModel] | None
    ) -> LLMCallResult:
        """One isolated Antigravity request. Do not fall back to another model or provider."""
        model = self.config.model
        if not re.fullmatch(r"gemini-[a-zA-Z0-9._-]+", model):
            raise ValueError("Expected a Gemini model ID from agy models")
        cmd = [_resolve_cli_binary("agy"), "--model", model, "--disable-slash-commands",
               "--output-format", "json"]
        prompt = self._flatten_prompt(messages, system_prompt)
        with tempfile.TemporaryDirectory(prefix="dg-agy-") as tmp:
            if schema_cls is not None:
                path = Path(tmp) / "schema.json"
                schema = strictify_json_schema(schema_cls.model_json_schema())
                path.write_text(json.dumps(schema, ensure_ascii=False), encoding="utf-8")
                cmd.extend(["--json-schema", str(path)])
                prompt = "不要调用任何工具，严格按 Schema 输出 JSON。\n\n" + prompt
            else:
                prompt = "不要调用任何工具。\n\n" + prompt
            proc = subprocess.run(
                [*cmd, "-p", prompt], cwd=tmp, stdin=subprocess.DEVNULL, capture_output=True,
                text=True, timeout=self.config.timeout, env={**os.environ, "DRIFT_GUARD_IN_HOOK": "1"},
            )
        if proc.returncode:
            if "bind: operation not permitted" in proc.stderr:
                raise RuntimeError("Antigravity cannot bind a local port in this environment")
            raise RuntimeError(f"Antigravity exited {proc.returncode}. Check agy models and login")
        payload = json.loads(proc.stdout)
        if not isinstance(payload, dict):
            raise ValueError("Expected a JSON object from Antigravity")
        parsed = None
        if schema_cls is not None:
            raw = payload.get("structured_output")
            if raw is None:
                raise ValueError("Antigravity did not return structured_output")
            parsed = schema_cls.model_validate_json(raw) if isinstance(raw, str) else schema_cls.model_validate(raw)
            text = parsed.model_dump_json()
        else:
            text = payload.get("response")
            if not isinstance(text, str) or not text.strip():
                raise ValueError("Antigravity did not return a text response")
        usage = payload.get("usage") or {}
        return LLMCallResult(
            text=text, parsed=parsed, model_used=f"agy_cli:{model}",
            duration_seconds=payload.get("duration_seconds"),
            input_tokens=int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or usage.get("completion_tokens") or 0),
        )

    def _call_codex_cli(
        self,
        messages: list[dict[str, str]],
        system_prompt: str,
        schema_cls: type[BaseModel] | None,
    ) -> LLMCallResult:
        codex_bin = _resolve_cli_binary("codex")
        bin_dir = str(Path(codex_bin).parent)
        env = os.environ.copy()
        env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"

        prompt = self._flatten_prompt(messages, system_prompt)
        schema_path: Path | None = None
        with tempfile.NamedTemporaryFile(mode="w+", suffix=".txt", delete=False) as tmp_out:
            out_path = Path(tmp_out.name)
        try:
            cmd = [
                codex_bin,
                "exec",
                "--ephemeral",
                "--skip-git-repo-check",
                "-s",
                "read-only",
                "-c",
                f'model_reasoning_effort="{self.config.reasoning_effort}"',
                "-o",
                str(out_path),
            ]
            if self.config.model and self.config.model != "default":
                cmd.extend(["-m", self.config.model])
            if schema_cls is not None:
                strict_schema = strictify_json_schema(schema_cls.model_json_schema())
                with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as tmp_s:
                    json.dump(strict_schema, tmp_s, ensure_ascii=False, indent=2)
                    schema_path = Path(tmp_s.name)
                cmd.extend(["--output-schema", str(schema_path)])
            cmd.append("-")

            last_err = ""
            for attempt in range(3):
                proc = subprocess.run(
                    cmd,
                    input=prompt,
                    text=True,
                    capture_output=True,
                    env=env,
                    timeout=self.config.timeout,
                )
                if proc.returncode == 0 and out_path.exists():
                    raw_text = out_path.read_text(encoding="utf-8").strip()
                    if raw_text:
                        total_tokens = 0
                        m = re.search(r"tokens used\s*\n\s*([\d,]+)", proc.stdout + "\n" + proc.stderr)
                        if m:
                            total_tokens = int(m.group(1).replace(",", ""))
                        parsed = schema_cls.model_validate_json(raw_text) if schema_cls else None
                        return LLMCallResult(
                            text=raw_text,
                            parsed=parsed,
                            input_tokens=total_tokens,
                            output_tokens=0,
                            cost_usd=0.0,
                            model_used=f"codex:{self.config.model}({self.config.reasoning_effort})",
                        )
                last_err = (proc.stderr or proc.stdout)[-500:]
                if is_non_retryable_error(last_err):
                    raise RuntimeError(f"codex_cli non-retryable error: {last_err}")
                time.sleep(2 * (attempt + 1))
            raise RuntimeError(f"codex_cli failed: {last_err}")
        finally:
            out_path.unlink(missing_ok=True)
            if schema_path is not None:
                schema_path.unlink(missing_ok=True)

    def _call_gemini_cli(
        self,
        messages: list[dict[str, str]],
        system_prompt: str,
        schema_cls: type[BaseModel] | None = None,
    ) -> LLMCallResult:
        gemini_bin = _resolve_cli_binary("gemini")
        bin_dir = str(Path(gemini_bin).parent)
        env = os.environ.copy()
        env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"

        prompt = self._flatten_prompt(messages, system_prompt)
        if schema_cls is not None:
            schema_str = json.dumps(strictify_json_schema(schema_cls.model_json_schema()), ensure_ascii=False)
            prompt += f"\n\n请仅输出严格符合以下 JSON Schema 的纯 JSON（不要加 markdown 代码块）：\n{schema_str}"

        cmd = [gemini_bin, "-p", prompt]
        if self.config.model and self.config.model != "default":
            cmd.extend(["-m", self.config.model])
        proc = subprocess.run(cmd, text=True, capture_output=True, env=env, timeout=self.config.timeout)
        if proc.returncode != 0:
            raise RuntimeError(f"gemini_cli failed: {proc.stderr[-400:]}")
        text = proc.stdout.strip()
        parsed = None
        if schema_cls is not None:
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.DOTALL).strip()
            parsed = schema_cls.model_validate_json(cleaned)
            text = cleaned
        return LLMCallResult(
            text=text,
            parsed=parsed,
            cost_usd=0.0,
            model_used=f"gemini_cli:{self.config.model}",
        )

    def _call_gemini_api(
        self,
        messages: list[dict[str, str]],
        system_prompt: str,
        schema_cls: type[BaseModel] | None,
    ) -> LLMCallResult:
        import httpx

        api_key = self.config.api_key or os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise ValueError("GEMINI_API_KEY is required for provider='gemini'")

        contents = [
            {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
            for m in messages
        ]
        gen_cfg: dict[str, Any] = {"temperature": self.config.temperature}
        if schema_cls is not None:
            gen_cfg["responseMimeType"] = "application/json"
            gen_cfg["responseSchema"] = _gemini_clean_schema(strictify_json_schema(schema_cls.model_json_schema()))

        payload: dict[str, Any] = {"contents": contents, "generationConfig": gen_cfg}
        if system_prompt:
            payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}

        base = (self.config.base_url or os.getenv("GEMINI_BASE_URL") or "https://generativelanguage.googleapis.com").rstrip("/")
        url = f"{base}/v1beta/models/{self.config.model}:generateContent"
        resp = httpx.post(url, params={"key": api_key}, json=payload, timeout=self.config.timeout)
        resp.raise_for_status()
        data = resp.json()

        raw_text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
        usage = data.get("usageMetadata", {})
        in_tok = int(usage.get("promptTokenCount", 0) or 0)
        out_tok = int(usage.get("candidatesTokenCount", 0) or 0)
        parsed = schema_cls.model_validate_json(raw_text) if schema_cls else None
        return LLMCallResult(
            text=raw_text,
            parsed=parsed,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=estimate_cost_usd("gemini", self.config.model, in_tok, out_tok),
            model_used=f"gemini:{self.config.model}",
        )

    def _call_openai_api(
        self,
        messages: list[dict[str, str]],
        system_prompt: str,
        schema_cls: type[BaseModel] | None,
    ) -> LLMCallResult:
        import httpx

        api_key = self.config.api_key or os.getenv("OPENAI_API_KEY")
        base_url = (self.config.base_url or os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        if not api_key:
            raise ValueError("OPENAI_API_KEY is required for provider='openai'")

        req_msgs: list[dict[str, str]] = []
        if system_prompt:
            req_msgs.append({"role": "system", "content": system_prompt})
        req_msgs.extend(messages)

        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": req_msgs,
            "temperature": self.config.temperature,
        }
        if schema_cls is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": schema_cls.__name__,
                    "strict": True,
                    "schema": strictify_json_schema(schema_cls.model_json_schema()),
                },
            }

        resp = httpx.post(
            f"{base_url}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=payload,
            timeout=self.config.timeout,
        )
        resp.raise_for_status()
        data = resp.json()

        raw_text = (data["choices"][0]["message"]["content"] or "").strip()
        usage = data.get("usage", {})
        in_tok = int(usage.get("prompt_tokens", 0) or 0)
        out_tok = int(usage.get("completion_tokens", 0) or 0)
        parsed = schema_cls.model_validate_json(raw_text) if schema_cls else None
        return LLMCallResult(
            text=raw_text,
            parsed=parsed,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=estimate_cost_usd("openai", self.config.model, in_tok, out_tok),
            model_used=f"openai:{self.config.model}",
        )
