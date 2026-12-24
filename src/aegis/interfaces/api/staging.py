"""Single-host staging profile. No network or service changes during configuration."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import NoReturn
from urllib.parse import urlsplit

from aegis.bootstrap.container import build_video_intelligence
from aegis.bootstrap.history import Journal
from aegis.core.config import Settings
from aegis.interfaces.api.identity import Directory
from aegis.interfaces.api.qualify import provider_configured, validate

ORIGIN = "http://127.0.0.1:8000"
ROOT = "/srv/aegis/state"
STORE = {
    "AEGIS_ENV": "production",
    "AEGIS_DATABASE_BACKEND": "sqlite",
    "AEGIS_DATABASE_PATH": ROOT + "/evidence/mission.sqlite3",
    "AEGIS_HISTORY_MODE": "durable",
    "AEGIS_HISTORY_PERSISTENT_DIR": ROOT + "/journal",
    "AEGIS_HISTORY_PATH": ROOT + "/journal/history.sqlite3",
    "AEGIS_HISTORY_RETENTION_SECONDS": "86400",
}
MODEL = {
    "AEGIS_ANALYST_PROFILE", "AEGIS_LLM_PROVIDER", "AEGIS_LLM_FALLBACK",
    "AEGIS_OLLAMA_MODEL", "AEGIS_OLLAMA_BASE_URL",
    "AEGIS_OLLAMA_API_KEY", "GROQ_API_KEY", "GEMINI_API_KEY", "AEGIS_GROQ_MODEL", "AEGIS_GEMINI_MODEL",
}
SERVICE = {"AEGIS_API_KEY", "AEGIS_API_READ_KEY"}
WEB = {"AEGIS_API_BASE_URL", "AEGIS_API_OPERATOR_KEY", "AEGIS_API_READ_KEY", "AEGIS_IDENTITIES"}


def check(role: str, env: dict[str, str]) -> None:
    if not all(isinstance(v, str) and v and "\x00" not in v for v in env.values()):
        raise ValueError
    Directory(env["AEGIS_IDENTITIES"])
    if role == "web":
        if set(env) != WEB or env["AEGIS_API_BASE_URL"] != ORIGIN:
            raise ValueError
        Settings(api_key=env["AEGIS_API_OPERATOR_KEY"], api_read_key=env["AEGIS_API_READ_KEY"])
        return
    allowed = MODEL | STORE.keys() | {"AEGIS_IDENTITIES"}
    if role == "api":
        allowed |= SERVICE
    if (role not in ("api", "worker") or not env.keys() <= allowed
            or any(env.get(k) != v for k, v in STORE.items()) or not env.get("AEGIS_LLM_PROVIDER")):
        raise ValueError
    settings = Settings.from_env(env)
    if settings.analyst_profile == "compact-v1" and (
        settings.llm_provider != "groq" or settings.groq_model != "openai/gpt-oss-120b"
    ):
        raise ValueError
    endpoint = urlsplit(settings.ollama_base_url)
    if (settings.llm_provider == "ollama" and endpoint.scheme != "https"
            and endpoint.hostname not in {"localhost", "127.0.0.1", "::1"}):
        raise ValueError
    if not provider_configured(settings) or (role == "api" and not settings.api_read_key):
        raise ValueError


def profile(source: dict[str, str]) -> dict[str, dict[str, str]]:
    if not source.keys() <= MODEL | SERVICE | {"AEGIS_IDENTITIES"}:
        raise ValueError
    api = STORE | source
    worker = {k: v for k, v in api.items() if k not in SERVICE}
    web = dict(AEGIS_API_BASE_URL=ORIGIN, AEGIS_API_OPERATOR_KEY=api["AEGIS_API_KEY"],
               AEGIS_API_READ_KEY=api["AEGIS_API_READ_KEY"], AEGIS_IDENTITIES=api["AEGIS_IDENTITIES"])
    roles = {"api": api, "worker": worker, "web": web}
    for role, env in roles.items():
        check(role, env)
    if validate(api, web, ORIGIN, worker):
        raise ValueError
    return roles


def prepare(target: Path, source: dict[str, str]) -> None:
    roles = profile(source)
    target.mkdir(mode=0o700, exist_ok=False)
    for role, env in roles.items():
        with (target / f"{role}.json").open("x", encoding="utf8") as output:
            json.dump(env, output)


def launch(role: str) -> NoReturn:
    credential = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "config"
    env = json.loads(credential.read_text(encoding="utf8"))
    check(role, env)
    runtime = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", **env}
    if role == "web":
        os.chdir("web")
        if any(Path(p).exists() for p in (".env", ".env.local", ".env.production", ".env.production.local")):
            raise ValueError
        runtime.update(NODE_ENV="production", NEXT_TELEMETRY_DISABLED="1")
        command = ["/usr/bin/node", "node_modules/next/dist/bin/next", "start",
                   "--hostname", "127.0.0.1", "--port", "3100"]
    else:
        os.environ.clear()
        os.environ.update(runtime)
        settings = Settings.from_env(env)
        # Refuse a missing or old mission database before the normal API opener can initialize it.
        build_video_intelligence(settings, worker=True).close()
        if Journal.configured(settings).readiness() != "durable":
            raise ValueError
        command = [sys.executable, "-m", "aegis.interfaces.api.job_worker"]
        if role == "api":
            command = [sys.executable, "-m", "uvicorn", "aegis.interfaces.api.app:app",
                       "--host", "127.0.0.1", "--port", "8000", "--no-access-log", "--no-proxy-headers"]
    os.execve(command[0], command, runtime)


def main() -> None:
    try:
        os.umask(0o077)
        if len(sys.argv) == 3 and sys.argv[1] == "prepare":
            prepare(Path(sys.argv[2]), json.load(sys.stdin))
        elif len(sys.argv) == 2 and sys.argv[1] in ("api", "web", "worker"):
            launch(sys.argv[1])
        else:
            raise ValueError
    except Exception:
        raise SystemExit("Staging preflight failed. Check configuration, storage and permissions.") from None


if __name__ == "__main__":
    main()
