"""Stage `check`: is this machine ready? (Python, packages, Ollama, models, settings, PDF)

Every check returns a Check with status OK / WARN / FAIL and, when it isn't OK,
the exact command or action that fixes it.
"""

import importlib
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import requests

from snowrag.config import Config

# Import names of the libraries Step 1 needs (pip names differ for some).
REQUIRED_PACKAGES = ["yaml", "pydantic", "requests", "protego", "bs4",
                     "markdownify", "pdfplumber", "tokenizers", "snowballstemmer"]


@dataclass
class Check:
    name: str
    status: str            # "OK", "WARN" or "FAIL"
    detail: str
    fix: str = ""


# ---------- pure helpers (unit-tested) ----------

def model_present(wanted: str, available: list[str]) -> bool:
    """Ollama lists 'nomic-embed-text:latest'; config may say 'nomic-embed-text'."""
    def canon(name: str) -> str:
        return name if ":" in name else f"{name}:latest"
    return canon(wanted) in {canon(a) for a in available}


def parse_server_config(log_text: str) -> dict[str, str] | None:
    """Settings from the LAST 'server config' line Ollama logs at startup.

    That line looks like: ... msg="server config" env="map[OLLAMA_NUM_PARALLEL:1 ...]"
    The last one wins because the log keeps every restart.
    """
    lines = [ln for ln in log_text.splitlines() if 'msg="server config"' in ln]
    if not lines:
        return None
    return dict(re.findall(r"(OLLAMA_[A-Z_]+):([^ \]]*)", lines[-1]))


def find_server_log(configured: Path | None) -> Path | None:
    """Use the configured path, else the usual per-OS location."""
    candidates = [configured] if configured else []
    if os.environ.get("LOCALAPPDATA"):
        candidates.append(Path(os.environ["LOCALAPPDATA"]) / "Ollama" / "server.log")
    candidates.append(Path.home() / ".ollama" / "logs" / "server.log")  # macOS
    return next((p for p in candidates if p and p.exists()), None)


# ---------- individual checks ----------

def check_python(minimum: tuple[int, int] = (3, 11)) -> Check:
    version = ".".join(map(str, sys.version_info[:3]))
    if sys.version_info[:2] >= minimum:
        return Check("Python", "OK", version)
    return Check("Python", "FAIL", version, f"use Python {minimum[0]}.{minimum[1]}+")


def check_packages() -> Check:
    missing = []
    for name in REQUIRED_PACKAGES:
        try:
            importlib.import_module(name)
        except ImportError:
            missing.append(name)
    if missing:
        return Check("Packages", "FAIL", f"missing: {', '.join(missing)}",
                     'pip install -e ".[dev]"')
    return Check("Packages", "OK", f"{len(REQUIRED_PACKAGES)} importable")


def check_ollama(host: str) -> tuple[Check, list[str]]:
    """Is the server up, and which models does it have? Returns (check, model names)."""
    try:
        version = requests.get(f"{host}/api/version", timeout=5).json()["version"]
        tags = requests.get(f"{host}/api/tags", timeout=5).json()["models"]
    except (requests.RequestException, KeyError, ValueError) as exc:
        return Check("Ollama server", "FAIL", f"not reachable at {host} ({exc})",
                     "start Ollama from the Start menu"), []
    return Check("Ollama server", "OK", f"version {version} at {host}"), [m["name"] for m in tags]


def check_models(cfg: Config, available: list[str]) -> list[Check]:
    checks = []
    for role in ("chat", "chat_fallback", "embed"):
        name = getattr(cfg.models, role)
        if model_present(name, available):
            checks.append(Check(f"Model ({role})", "OK", name))
        else:
            status = "WARN" if role == "chat_fallback" else "FAIL"
            checks.append(Check(f"Model ({role})", status, f"{name} not pulled",
                                f"ollama pull {name}"))
    return checks


def check_ollama_settings(cfg: Config) -> list[Check]:
    """Compare what the RUNNING server uses with what config.yaml expects.

    Checking the Windows environment variables isn't enough: Ollama only reads
    them at startup, so a server started before `setx` still runs the old values.
    """
    log_path = find_server_log(cfg.ollama.server_log)
    if log_path is None:
        return [Check("Ollama settings", "WARN", "server log not found; can't verify",
                      "set ollama.server_log in config.yaml")]
    settings = parse_server_config(log_path.read_text(encoding="utf-8", errors="replace"))
    if settings is None:
        return [Check("Ollama settings", "WARN", f"no 'server config' line in {log_path}")]
    expected = {"OLLAMA_MAX_LOADED_MODELS": cfg.ollama.expected_max_loaded_models,
                "OLLAMA_NUM_PARALLEL": cfg.ollama.expected_num_parallel}
    checks = []
    for key, want in expected.items():
        got = settings.get(key, "?")
        if got == str(want):
            checks.append(Check(key, "OK", got))
        else:
            checks.append(Check(key, "WARN", f"server runs with {got}, config expects {want}",
                                f"setx {key} {want}, then quit and restart Ollama"))
    return checks


def check_study_guide(pdf: Path) -> Check:
    if pdf.exists():
        return Check("Study guide PDF", "OK", f"{pdf.name} ({pdf.stat().st_size // 1024} KB)")
    return Check("Study guide PDF", "FAIL", f"not found: {pdf}",
                 "put the PDF there or fix paths.study_guide_pdf")


# ---------- stage entry point ----------

def run(cfg: Config, args) -> int:
    ollama_check, models = check_ollama(cfg.ollama.host)
    checks = [check_python(), check_packages(), ollama_check]
    if ollama_check.status == "OK":
        checks += check_models(cfg, models) + check_ollama_settings(cfg)
    checks.append(check_study_guide(cfg.paths.study_guide_pdf))

    width = max(len(c.name) for c in checks)
    for c in checks:
        print(f"[{c.status:<4}] {c.name:<{width}}  {c.detail}")
        if c.fix:
            print(f"{'':7}{'':<{width}}  fix: {c.fix}")
    failed = sum(c.status == "FAIL" for c in checks)
    print(f"\n{len(checks)} checks, {failed} failed, "
          f"{sum(c.status == 'WARN' for c in checks)} warnings")
    return 1 if failed else 0
