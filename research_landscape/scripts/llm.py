#!/usr/bin/env python3
"""Shared helpers for invoking role-specific LLM agents."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from common import PROJECT_ROOT, load_yaml

SCRIPTS_DIR = Path(__file__).resolve().parent
INSTRUCTION_FILES = {
    "screen": SCRIPTS_DIR / "screen.md",
    "review": SCRIPTS_DIR / "review.md",
    "summarise": SCRIPTS_DIR / "summarise.md",
}


class AgentConfigError(RuntimeError):
    """Raised when an agent profile or credential is invalid."""


def load_instructions(role: str) -> str:
    path = INSTRUCTION_FILES.get(role)
    if path is None:
        raise RuntimeError(f"Unknown LLM role: {role}")
    if not path.exists():
        raise RuntimeError(f"Missing instructions for {role}: {path}")
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise RuntimeError(f"Empty instructions for {role}: {path}")
    return text


def load_profiles(path: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    data = load_yaml(path or PROJECT_ROOT / "config" / "agents.yaml", {}) or {}
    raw_profiles = data.get("profiles", {}) if isinstance(data, dict) else {}
    if not isinstance(raw_profiles, dict):
        raise AgentConfigError("config/agents.yaml must contain a 'profiles' mapping")
    profiles: Dict[str, Dict[str, Any]] = {}
    for name, value in raw_profiles.items():
        if not isinstance(value, dict):
            raise AgentConfigError(f"Agent profile '{name}' must be a mapping")
        profiles[str(name)] = dict(value)
    return profiles


def _env_names(value: Any) -> List[str]:
    if not value:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if str(item).strip()]
    raise AgentConfigError("api_key_env must be a string or a list of strings")


def resolve_profile(
    role_cfg: Optional[Dict[str, Any]],
    profiles: Optional[Dict[str, Dict[str, Any]]] = None,
    *,
    fallback: Optional[Dict[str, Any]] = None,
    role: str = "",
) -> Dict[str, Any]:
    role_cfg = role_cfg or {}
    profiles = load_profiles() if profiles is None else profiles
    profile_name = str(role_cfg.get("profile") or "").strip()
    if profile_name:
        if profile_name not in profiles:
            label = f" for {role}" if role else ""
            raise AgentConfigError(f"Unknown agent profile '{profile_name}'{label}")
        base = dict(profiles[profile_name])
        name = profile_name
    else:
        base = dict(fallback or {})
        name = str(base.get("name") or "")

    agent = str(role_cfg.get("agent") or base.get("agent") or "").strip()
    model = str(role_cfg.get("model") or base.get("model") or "").strip()
    api_key_env = _env_names(role_cfg.get("api_key_env") or base.get("api_key_env"))
    return {
        "name": name,
        "role": role,
        "agent": agent,
        "model": model,
        "api_key_env": api_key_env,
    }


def validate_profile(profile: Dict[str, Any]) -> Dict[str, str]:
    role = str(profile.get("role") or "")
    label = f" for {role}" if role else ""
    agent = str(profile.get("agent") or "").strip()
    if not agent:
        raise AgentConfigError(f"No agent configured{label}")
    env_names = [str(name) for name in profile.get("api_key_env", []) or []]
    missing = [name for name in env_names if not os.environ.get(name)]
    if env_names and len(missing) == len(env_names):
        names = ", ".join(env_names)
        raise AgentConfigError(
            f"Missing credentials{label}: set {names} in .env or the environment, "
            "or run 'opencode auth login' for a subscription account"
        )
    return {name: str(os.environ[name]) for name in env_names if os.environ.get(name)}


def run_opencode(
    agent: str,
    prompt: str,
    timeout: int = 600,
    files: Optional[List[Path]] = None,
    model: str = "",
    env: Optional[Dict[str, str]] = None,
) -> str:
    command = [
        "opencode",
        "run",
        "--agent",
        agent,
        "--format",
        "json",
        "--dir",
        str(PROJECT_ROOT),
    ]
    if model:
        command.extend(["--model", model])
    command.append(prompt)
    for path in files or []:
        command.extend(["-f", str(path)])
    process_env = os.environ.copy()
    if env:
        process_env.update(env)
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, env=process_env)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"opencode exited with {result.returncode}")
    texts: List[str] = []
    for line in result.stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "text":
            text = (event.get("part") or {}).get("text")
            if text:
                texts.append(str(text))
    if not texts:
        raise RuntimeError("opencode returned no text output")
    return "\n".join(texts)


def run_agent(
    role: str,
    agent: str,
    payload: Dict[str, Any],
    timeout: int = 600,
    model: str = "",
    profile: Optional[Dict[str, Any]] = None,
    guidance_text: str = "",
) -> str:
    env = None
    if profile:
        agent = str(profile.get("agent") or agent)
        model = str(profile.get("model") or model)
        env = validate_profile(profile)
    instructions = load_instructions(role)
    # Append topic-specific guidance to the instructions so every LLM prompt
    # includes the extra information (rather than encoding it as JSON data).
    if guidance_text:
        instructions = f"{instructions}\n\n---\n\n{guidance_text}"
    prompt = (
        f"{instructions}\n\n"
        "## JSON payload\n\n"
        f"{json.dumps(payload, ensure_ascii=False)}"
    )
    return run_opencode(agent, prompt, timeout=timeout, model=model, env=env)
