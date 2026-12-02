import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Protocol
import httpx
import keyring
from google import genai
from google.genai import types
from db import ROOT, get_setting, set_setting, execute, rows

AI_VAULT = "Local YouTube Growth Desk/ai/" + str(ROOT)
GEMINI_KEY_ENTRY = "gemini_api_key"
OPENAI_KEY_ENTRY = "openai_api_key"
SUPPORTED_PROVIDERS = ("antigravity", "gemini", "openai_compatible", "ollama")


class TextProvider(Protocol):
    def generate(
        self,
        instruction: str,
        *,
        structured: bool = False,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
    ) -> tuple[str, dict]: ...


def find_antigravity_cli() -> str | None:
    candidates = [
        os.getenv("ANTIGRAVITY_CLI", ""),
        str(Path.home() / ".gemini" / "bin" / "agy.exe"),
        shutil.which("agy") or "",
        shutil.which("antigravity") or "",
    ]
    for c in candidates:
        if c and Path(c).is_file():
            return str(Path(c).resolve())
    return None


def _get_keyring_secret(entry: str, env_var: str = "") -> str:
    try:
        stored = keyring.get_password(AI_VAULT, entry)
        if stored:
            return stored.strip()
    except Exception:
        pass
    return (os.getenv(env_var) or "").strip() if env_var else ""


def _save_keyring_secret(entry: str, val: str) -> None:
    clean = val.strip()
    if not clean:
        try:
            if keyring.get_password(AI_VAULT, entry):
                keyring.delete_password(AI_VAULT, entry)
        except Exception:
            pass
        return
    keyring.set_password(AI_VAULT, entry, clean)


def get_gemini_key() -> str:
    return _get_keyring_secret(GEMINI_KEY_ENTRY, "GEMINI_API_KEY")


def save_gemini_key(api_key: str) -> None:
    _save_keyring_secret(GEMINI_KEY_ENTRY, api_key)


def get_openai_key() -> str:
    return _get_keyring_secret(OPENAI_KEY_ENTRY, "OPENAI_API_KEY")


def save_openai_key(api_key: str) -> None:
    _save_keyring_secret(OPENAI_KEY_ENTRY, api_key)


def _strip_json_fences(raw: str) -> str:
    txt = raw.strip()
    m = re.match(r"^```(?:json)?\s*([\s\S]*?)\s*```$", txt, re.IGNORECASE)
    return m.group(1).strip() if m else txt


def _log_ai_error(msg: str) -> None:
    try:
        execute(
            "INSERT INTO activity(channel,message) VALUES (NULL,:m)",
            m="AI error: " + msg[:220],
        )
    except Exception:
        pass


def get_ai_config() -> dict:
    gemini_key = get_gemini_key()
    openai_key = get_openai_key()
    agy_path = find_antigravity_cli()
    provider = (get_setting("ai_provider", "") or ("antigravity" if agy_path else "gemini")).strip()
    if provider not in SUPPORTED_PROVIDERS:
        provider = "gemini"
    fallback = (get_setting("ai_fallback_provider", "gemini") or "none").strip()
    gemini_model = (get_setting("ai_model", "") or os.getenv("GEMINI_MODEL") or "").strip()
    agy_model = (get_setting("antigravity_model", "") or "").strip()
    agy_effort = (get_setting("antigravity_effort", "medium") or "medium").strip()
    openai_base = (get_setting("openai_base_url", "https://api.openai.com/v1") or "https://api.openai.com/v1").strip()
    openai_model = (get_setting("openai_model", "") or "").strip()
    ollama_base = (get_setting("ollama_base_url", "http://127.0.0.1:11434") or "http://127.0.0.1:11434").strip()
    ollama_model = (get_setting("ollama_model", "") or "").strip()

    try:
        temp = float(get_setting("ai_temperature", "0.7") or 0.7)
    except ValueError:
        temp = 0.7
    try:
        max_tokens = int(get_setting("ai_max_tokens", "4096") or 4096)
    except ValueError:
        max_tokens = 4096
    try:
        global_budget = int(get_setting("ai_daily_budget", "50") or 50)
    except ValueError:
        global_budget = 50

    used_today = rows(
        "SELECT COUNT(*) AS n FROM usage WHERE method IN ('gemini.request','ai.request') AND date(created,'+330 minutes')=date('now','+330 minutes')"
    )[0]["n"]
    recent_errors = rows(
        "SELECT message,created FROM activity WHERE message LIKE 'AI error:%' ORDER BY id DESC LIMIT 10"
    )

    active_configured = (
        (provider == "antigravity" and bool(agy_path))
        or (provider == "gemini" and bool(gemini_key and gemini_model))
        or (provider == "openai_compatible" and bool(openai_base and openai_model))
        or (provider == "ollama" and bool(ollama_base and ollama_model))
    )

    active_model = {
        "antigravity": agy_model or "default (agy)",
        "gemini": gemini_model,
        "openai_compatible": openai_model,
        "ollama": ollama_model,
    }.get(provider, "")

    return {
        "provider": provider,
        "fallback_provider": fallback,
        "configured": active_configured,
        "active_model": active_model,
        "antigravity_cli": agy_path or "",
        "antigravity_available": bool(agy_path),
        "antigravity_model": agy_model,
        "antigravity_effort": agy_effort,
        "gemini_configured": bool(gemini_key),
        "key_hint": ("••••" + gemini_key[-4:]) if len(gemini_key) >= 4 else ("••••" if gemini_key else ""),
        "model": gemini_model,
        "openai_base_url": openai_base,
        "openai_model": openai_model,
        "openai_configured": bool(openai_key),
        "ollama_base_url": ollama_base,
        "ollama_model": ollama_model,
        "temperature": max(0.0, min(2.0, temp)),
        "max_output_tokens": max(512, min(65536, max_tokens)),
        "daily_budget": max(0, global_budget),
        "used_today": int(used_today),
        "recent_errors": recent_errors,
    }


def list_antigravity_models() -> list[dict]:
    cli = find_antigravity_cli()
    if not cli:
        raise ValueError("Official Antigravity CLI (agy.exe) was not found.")
    r = subprocess.run([cli, "models"], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "agy models failed")[:220])
    out = []
    for line in (r.stdout or "").splitlines():
        line = line.strip()
        if not line or line.lower().startswith("fetching"):
            continue
        parts = line.split("\t", 1)
        mid = parts[0].strip()
        disp = parts[1].strip() if len(parts) > 1 else mid
        if mid:
            out.append({"id": mid, "display_name": disp})
    return out


def list_gemini_models(api_key: str | None = None) -> list[dict]:
    key = (api_key or "").strip() or get_gemini_key()
    if not key:
        raise ValueError("Enter and save a Gemini API key first.")
    client = genai.Client(api_key=key)
    models = []
    for m in client.models.list():
        actions = getattr(m, "supported_actions", None) or []
        name = getattr(m, "name", "") or ""
        short = name.removeprefix("models/")
        if not short:
            continue
        if actions and "generateContent" not in actions:
            continue
        low = short.lower()
        if any(skip in low for skip in ("embedding", "aqa", "imagen", "veo", "lyria", "-image", "nano-banana")):
            continue
        models.append(
            {
                "id": short,
                "display_name": getattr(m, "display_name", short) or short,
                "input_token_limit": getattr(m, "input_token_limit", None),
                "output_token_limit": getattr(m, "output_token_limit", None),
                "description": (getattr(m, "description", "") or "")[:160],
            }
        )
    return models


def list_openai_models(base_url: str | None = None, api_key: str | None = None) -> list[dict]:
    base = (base_url or get_ai_config()["openai_base_url"]).rstrip("/")
    key = (api_key or "").strip() or get_openai_key()
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    r = httpx.get(f"{base}/models", headers=headers, timeout=15)
    r.raise_for_status()
    data = r.json().get("data", [])
    return [{"id": m["id"], "display_name": m["id"]} for m in data if m.get("id")]


def list_ollama_models(base_url: str | None = None) -> list[dict]:
    base = (base_url or get_ai_config()["ollama_base_url"]).rstrip("/")
    r = httpx.get(f"{base}/api/tags", timeout=10)
    r.raise_for_status()
    return [
        {"id": m["name"], "display_name": m["name"]}
        for m in r.json().get("models", [])
        if m.get("name")
    ]


def list_provider_models(provider: str, **kwargs) -> list[dict]:
    if provider == "antigravity":
        return list_antigravity_models()
    if provider == "gemini":
        return list_gemini_models(api_key=kwargs.get("api_key"))
    if provider == "openai_compatible":
        return list_openai_models(base_url=kwargs.get("base_url"), api_key=kwargs.get("api_key"))
    if provider == "ollama":
        return list_ollama_models(base_url=kwargs.get("base_url"))
    raise ValueError(f"Unsupported provider: {provider}")


class AntigravityProvider:
    def __init__(self, model: str = "", effort: str = "medium", reserve_request=None, timeout_sec: int = 120):
        self.cli = find_antigravity_cli()
        if not self.cli:
            raise ValueError("Official Antigravity CLI (agy.exe) not found.")
        self.model = model.strip()
        self.effort = effort.strip() or "medium"
        self.reserve_request = reserve_request
        self.timeout_sec = max(30, min(600, timeout_sec))

    def generate(
        self,
        instruction: str,
        *,
        structured: bool = False,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
    ) -> tuple[str, dict]:
        if self.reserve_request:
            self.reserve_request()
        prompt_text = instruction
        if structured:
            prompt_text = (
                "Return ONLY valid JSON with no surrounding markdown commentary.\n\n"
                + instruction
            )
        cmd = [
            self.cli,
            "--output-format",
            "json",
            "--disable-slash-commands",
            "--sandbox",
            "--print-timeout",
            f"{self.timeout_sec}s",
        ]
        if self.model:
            cmd.extend(["--model", self.model])
        if self.effort in ("low", "medium", "high", "xhigh", "max"):
            cmd.extend(["--effort", self.effort])

        proc = subprocess.run(
            cmd,
            input=prompt_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=self.timeout_sec + 15,
        )
        raw_out = (proc.stdout or "").strip()
        if proc.returncode != 0 and not raw_out:
            err = (proc.stderr or "Antigravity CLI failed").strip()
            _log_ai_error(f"Antigravity: {err}")
            raise RuntimeError(f"Antigravity CLI failed: {err[:200]}")

        try:
            envelope = json.loads(raw_out)
        except json.JSONDecodeError as exc:
            err = (proc.stderr or raw_out or str(exc)).strip()
            _log_ai_error(f"Antigravity invalid JSON envelope: {err}")
            raise RuntimeError(f"Antigravity returned invalid JSON envelope: {err[:180]}")

        if envelope.get("status") != "SUCCESS":
            msg = envelope.get("error") or envelope.get("status") or "Unknown failure"
            _log_ai_error(f"Antigravity status={envelope.get('status')}: {msg}")
            raise RuntimeError(f"Antigravity status {envelope.get('status')}: {msg}")

        text = (envelope.get("response") or "").strip()
        if not text:
            _log_ai_error("Antigravity returned empty response text")
            raise RuntimeError("Antigravity returned an empty response.")

        if structured:
            cleaned = _strip_json_fences(text)
            json.loads(cleaned)
            text = cleaned

        usage = {
            "provider": "antigravity",
            "model": self.model or "default",
            "duration_seconds": envelope.get("duration_seconds"),
            **(envelope.get("usage") or {}),
        }
        return text, usage

    def run_skill_workspace(self, prompt: str, work_dir: Path, add_dirs: list[Path] | None = None, timeout_sec: int = 300) -> dict:
        """Execute an agentic skill task scoped strictly to an isolated Channel Desk directory."""
        if self.reserve_request:
            self.reserve_request()
        cmd = [
            self.cli,
            "--output-format",
            "json",
            "--mode",
            "accept-edits",
            "--dangerously-skip-permissions",
            "--print-timeout",
            f"{timeout_sec}s",
            "--add-dir",
            str(work_dir),
        ]
        for d in add_dirs or []:
            cmd.extend(["--add-dir", str(d)])
        if self.model:
            cmd.extend(["--model", self.model])
        proc = subprocess.run(
            cmd,
            cwd=str(work_dir),
            input=prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout_sec + 20,
        )
        raw_out = (proc.stdout or "").strip()
        envelope = json.loads(raw_out) if raw_out.startswith("{") else {"status": "ERROR", "error": proc.stderr or raw_out}
        if envelope.get("status") != "SUCCESS":
            raise RuntimeError(f"Antigravity skill execution failed: {envelope.get('error') or envelope.get('status')}")
        return envelope


class Gemini:
    def __init__(self, model: str, key: str, reserve_request, temperature=0.7, max_output_tokens=4096):
        self.model = model
        self.key = key
        self.reserve_request = reserve_request
        self.temperature = temperature
        self.max_output_tokens = max(512, int(max_output_tokens))
        self.client = genai.Client(api_key=key)

    def generate(
        self,
        instruction: str,
        *,
        structured: bool = False,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
    ) -> tuple[str, dict]:
        # Enforce sufficient output tokens & bounded thinking budget so thinking never starves output text
        base_max = self.max_output_tokens if max_output_tokens is None else int(max_output_tokens)
        effective_max = max(8192 if (structured and max_output_tokens is None) else 512, base_max)
        thinking_cap = min(2048, effective_max // 2)
        cfg = types.GenerateContentConfig(
            temperature=self.temperature if temperature is None else temperature,
            max_output_tokens=effective_max,
            response_mime_type="application/json" if structured else "text/plain",
            thinking_config=types.ThinkingConfig(thinking_budget=thinking_cap),
        )
        last_exc = None
        for attempt in range(3):
            if self.reserve_request:
                self.reserve_request()
            try:
                try:
                    response = self.client.models.generate_content(
                        model=self.model,
                        contents=instruction,
                        config=cfg,
                    )
                except Exception as tc_exc:
                    if "thinking" in str(tc_exc).lower():
                        cfg_no_think = types.GenerateContentConfig(
                            temperature=cfg.temperature,
                            max_output_tokens=effective_max,
                            response_mime_type=cfg.response_mime_type,
                        )
                        response = self.client.models.generate_content(
                            model=self.model,
                            contents=instruction,
                            config=cfg_no_think,
                        )
                    else:
                        raise
                candidates = getattr(response, "candidates", None) or []
                pf = getattr(response, "prompt_feedback", None)
                block_reason = getattr(pf, "block_reason", None) if pf else None
                if block_reason:
                    raise RuntimeError(f"Prompt blocked by safety filter ({block_reason}).")
                if not candidates:
                    raise RuntimeError("Gemini returned no candidates.")
                cand = candidates[0]
                finish_reason = str(getattr(cand, "finish_reason", "") or "")
                um = getattr(response, "usage_metadata", None)
                usage = {
                    "provider": "gemini",
                    "model": self.model,
                    "finishReason": finish_reason,
                    "promptTokenCount": getattr(um, "prompt_token_count", None) if um else None,
                    "candidatesTokenCount": getattr(um, "candidates_token_count", None) if um else None,
                    "thoughtsTokenCount": getattr(um, "thoughts_token_count", None) if um else None,
                    "totalTokenCount": getattr(um, "total_token_count", None) if um else None,
                }
                text = (response.text or "").strip()
                if not text:
                    raise RuntimeError(
                        f"Gemini returned empty text (finish_reason={finish_reason}, "
                        f"thoughts_tokens={usage['thoughtsTokenCount']}, max_output_tokens={effective_max})."
                    )
                if structured:
                    cleaned = _strip_json_fences(text)
                    json.loads(cleaned)
                    text = cleaned
                return text, usage
            except Exception as exc:
                last_exc = exc
                msg = str(exc)
                if attempt < 2 and ("429" in msg or "503" in msg or "UNAVAILABLE" in msg or "RESOURCE_EXHAUSTED" in msg):
                    time.sleep(2**attempt)
                    continue
                _log_ai_error(msg)
                raise
        raise last_exc


class OpenAICompatibleProvider:
    def __init__(self, base_url: str, model: str, api_key: str = "", reserve_request=None, temperature=0.7, max_output_tokens=4096):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.reserve_request = reserve_request
        self.temperature = temperature
        self.max_output_tokens = max_output_tokens

    def generate(
        self,
        instruction: str,
        *,
        structured: bool = False,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
    ) -> tuple[str, dict]:
        if self.reserve_request:
            self.reserve_request()
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": instruction}],
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": self.max_output_tokens if max_output_tokens is None else max_output_tokens,
        }
        if structured:
            payload["response_format"] = {"type": "json_object"}
        r = httpx.post(f"{self.base_url}/chat/completions", headers=headers, json=payload, timeout=90)
        r.raise_for_status()
        data = r.json()
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("OpenAI-compatible provider returned no choices.")
        text = ((choices[0].get("message") or {}).get("content") or "").strip()
        if not text:
            raise RuntimeError(f"Empty response (finish_reason={choices[0].get('finish_reason')}).")
        if structured:
            cleaned = _strip_json_fences(text)
            json.loads(cleaned)
            text = cleaned
        return text, {"provider": "openai_compatible", "model": self.model, **(data.get("usage") or {})}


class OllamaProvider:
    def __init__(self, base_url: str, model: str, reserve_request=None, temperature=0.7):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.reserve_request = reserve_request
        self.temperature = temperature

    def generate(
        self,
        instruction: str,
        *,
        structured: bool = False,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
    ) -> tuple[str, dict]:
        if self.reserve_request:
            self.reserve_request()
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": instruction}],
            "stream": False,
            "options": {"temperature": self.temperature if temperature is None else temperature},
        }
        if structured:
            payload["format"] = "json"
        r = httpx.post(f"{self.base_url}/api/chat", json=payload, timeout=120)
        r.raise_for_status()
        data = r.json()
        text = ((data.get("message") or {}).get("content") or "").strip()
        if not text:
            raise RuntimeError("Ollama returned an empty response.")
        if structured:
            cleaned = _strip_json_fences(text)
            json.loads(cleaned)
            text = cleaned
        return text, {"provider": "ollama", "model": self.model}


def build_provider(provider_name: str, cfg: dict, reserve_request=None, **overrides) -> TextProvider:
    if provider_name == "antigravity":
        return AntigravityProvider(
            model=overrides.get("model") or cfg["antigravity_model"],
            effort=overrides.get("effort") or cfg["antigravity_effort"],
            reserve_request=reserve_request,
        )
    if provider_name == "gemini":
        key = overrides.get("api_key") or get_gemini_key()
        model = (overrides.get("model") or cfg["model"]).strip()
        if not key or not model:
            raise ValueError("Configure Gemini API key and select a supported model first.")
        return Gemini(
            model=model,
            key=key,
            reserve_request=reserve_request,
            temperature=cfg["temperature"],
            max_output_tokens=cfg["max_output_tokens"],
        )
    if provider_name == "openai_compatible":
        base = overrides.get("base_url") or cfg["openai_base_url"]
        model = overrides.get("model") or cfg["openai_model"]
        key = overrides.get("api_key") or get_openai_key()
        if not base or not model:
            raise ValueError("Configure OpenAI-compatible base URL and model first.")
        return OpenAICompatibleProvider(
            base_url=base,
            model=model,
            api_key=key,
            reserve_request=reserve_request,
            temperature=cfg["temperature"],
            max_output_tokens=cfg["max_output_tokens"],
        )
    if provider_name == "ollama":
        base = overrides.get("base_url") or cfg["ollama_base_url"]
        model = overrides.get("model") or cfg["ollama_model"]
        if not base or not model:
            raise ValueError("Configure Ollama base URL and model first.")
        return OllamaProvider(
            base_url=base,
            model=model,
            reserve_request=reserve_request,
            temperature=cfg["temperature"],
        )
    raise ValueError(f"Unknown AI provider: {provider_name}")


def test_provider_connection(provider_name: str | None = None, **overrides) -> dict:
    cfg = get_ai_config()
    pname = provider_name or cfg["provider"]
    prov = build_provider(pname, cfg, reserve_request=None, **overrides)

    t0 = time.monotonic()
    plain_text, plain_usage = prov.generate(
        "Reply with exactly the word OK and nothing else.",
        structured=False,
        temperature=0.0,
        max_output_tokens=512,
    )
    if not plain_text.strip():
        raise RuntimeError("Empty plain-text response.")

    struct_text, struct_usage = prov.generate(
        'Return strictly valid JSON: {"status":"ok","check":true}',
        structured=True,
        temperature=0.0,
        max_output_tokens=512,
    )
    parsed = json.loads(struct_text)
    if not isinstance(parsed, dict) or not parsed.get("status"):
        raise RuntimeError("Structured JSON check failed schema validation.")

    latency_ms = round((time.monotonic() - t0) * 1000)
    return {
        "ok": True,
        "provider": pname,
        "model": plain_usage.get("model") or overrides.get("model") or cfg["active_model"],
        "latency_ms": latency_ms,
        "reply": plain_text.strip()[:80],
        "structured_ok": True,
        "structured_sample": parsed,
        "finish_reason": plain_usage.get("finishReason", "SUCCESS"),
        "thoughts_tokens": plain_usage.get("thoughtsTokenCount") or plain_usage.get("thinking_tokens"),
        "output_tokens": plain_usage.get("candidatesTokenCount") or plain_usage.get("output_tokens"),
    }


def test_gemini_connection(model: str | None = None, api_key: str | None = None) -> dict:
    return test_provider_connection("gemini", model=model, api_key=api_key)
