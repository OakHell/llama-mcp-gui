"""Non-blocking bridge CLI runner and HTTP health/metrics poller."""

from __future__ import annotations

import configparser
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from collections.abc import Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Self

from llama_mcp_gui.schema_loader import load_schema

_PROM_LINE_RE = re.compile(
    r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{([^}]*)\})?\s+([-+]?[0-9]*\.?[0-9]+(?:[eE][-+]?[0-9]+)?|NaN|[+-]?Inf)$"
)
_LABEL_RE = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:\\.|[^"\\])*)"')


@dataclass(frozen=True)
class CommandResult:
    """Result of an asynchronous ``llama-mcp-*`` CLI invocation."""

    ok: bool
    exit_code: int
    stdout_json: dict[str, Any] | list[Any] | None
    stderr: str
    duration_ms: float
    raw_stdout: str = ""


@dataclass(frozen=True)
class CommandLogEntry:
    """Recorded CLI command invocation and result for the bottom terminal drawer."""

    command: list[str]
    exit_code: int
    duration_ms: float
    stdout: str
    stderr: str
    timestamp: float


@dataclass(frozen=True)
class PrometheusSample:
    """Parsed Prometheus metric sample with optional labels."""

    name: str
    labels: dict[str, str]
    value: float


@dataclass(frozen=True)
class BridgeHealthSnapshot:
    """Thread-safe snapshot of ``/livez``, ``/readyz``, and ``/metrics/prometheus``."""

    live: bool
    ready: bool
    ready_reason: str
    mode: str = "offline"  # "http", "service", "stdio", "standby", "offline"
    pid: int | None = None
    chain_head_info: dict[str, str] = field(default_factory=dict)
    integrity_mode: str = ""
    tenant_metrics: dict[str, float] = field(default_factory=dict)
    presets: dict[str, str] = field(default_factory=dict)
    metrics: list[PrometheusSample] = field(default_factory=list)
    error: str | None = None
    updated_at: float = 0.0


def resolve_bridge_workspace_with_source(
    explicit_dir: str | Path | None = None,
    *,
    platform: str | None = None,
    home: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[Path, str]:
    """Resolve the active ``llama-mcp-bridge`` workspace directory and its source."""
    if explicit_dir:
        return Path(explicit_dir).expanduser(), "explicit"
    resolved_env = env if env is not None else os.environ
    if resolved_env.get("LLAMA_MCP_HOME"):
        return Path(resolved_env["LLAMA_MCP_HOME"]).expanduser(), "LLAMA_MCP_HOME"

    plat = (platform if platform is not None else sys.platform).lower()
    resolved_home = home if home is not None else Path.home()
    if plat.startswith("win"):
        app_data = Path(resolved_env.get("APPDATA") or (resolved_home / "AppData" / "Roaming"))
        pointer = app_data / "llama-mcp-bridge" / "home"
        default_ws = app_data / "llama-mcp-bridge"
    else:
        xdg = Path(resolved_env.get("XDG_CONFIG_HOME") or (resolved_home / ".config"))
        pointer = xdg / "llama-mcp-bridge" / "home"
        default_ws = resolved_home / ".llama-mcp-bridge"

    if pointer.is_file():
        text = pointer.read_text(encoding="utf-8").strip()
        if text:
            return Path(text).expanduser(), "global_pointer"
    return default_ws, "os_default"


def resolve_bridge_workspace(
    explicit_dir: str | Path | None = None,
    *,
    platform: str | None = None,
    home: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Resolve the active ``llama-mcp-bridge`` workspace directory."""
    ws, _source = resolve_bridge_workspace_with_source(
        explicit_dir,
        platform=platform,
        home=home,
        env=env,
    )
    return ws


def discover_bridge_url(workspace: Path, fallback: str = "http://127.0.0.1:8080") -> str:
    """Read ``metrics_port`` from ``bridge.ini`` if configured, else return ``fallback``."""
    ini_path = workspace / "bridge.ini"
    if not ini_path.is_file():
        return fallback
    parser = configparser.ConfigParser()
    try:
        parser.read(ini_path, encoding="utf-8")
    except (configparser.Error, OSError):
        return fallback
    port = parser.get("bridge", "metrics_port", fallback="").strip()
    if port.isdigit() and int(port) > 0:
        return f"http://127.0.0.1:{port}"
    return fallback


def resolve_bridge_binary(
    binary_name: str,
    *,
    platform: str | None = None,
    schema: dict[str, Any] | None = None,
    validate_schema: bool = True,
) -> Path:
    """Resolve a ``llama-mcp-*`` binary from sibling scripts or ``PATH``."""
    if validate_schema:
        loaded = schema if schema is not None else load_schema()
        binaries = loaded.get("binaries", {})
        if isinstance(binaries, dict) and binaries and binary_name not in binaries:
            raise ValueError(f"Unknown bridge binary {binary_name!r} (not in schema)")

    plat = (platform if platform is not None else sys.platform).lower()
    is_win = plat.startswith("win")
    candidates = [f"{binary_name}.exe", binary_name] if is_win and not binary_name.endswith(".exe") else [binary_name]

    exe_dir = Path(sys.executable).resolve().parent
    for cand in candidates:
        sibling = exe_dir / cand
        if sibling.is_file():
            return sibling

    for cand in candidates:
        found = shutil.which(cand)
        if found:
            return Path(found)

    if not is_win:
        for extra_dir in (Path.home() / ".local" / "bin", Path("/usr/local/bin")):
            for cand in candidates:
                candidate_path = extra_dir / cand
                if candidate_path.is_file():
                    return candidate_path

    raise FileNotFoundError(f"Bridge binary not found on PATH or next to Python: {binary_name}")


def parse_prometheus_text(text: str) -> list[PrometheusSample]:
    """Parse Prometheus text exposition format into ``PrometheusSample`` objects."""
    samples: list[PrometheusSample] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = _PROM_LINE_RE.match(line)
        if not match:
            continue
        name, raw_labels, raw_val = match.groups()
        labels: dict[str, str] = {}
        if raw_labels:
            for l_match in _LABEL_RE.finditer(raw_labels):
                labels[l_match.group(1)] = l_match.group(2).replace('\\"', '"')
        try:
            value = float(raw_val)
        except ValueError:
            continue
        samples.append(PrometheusSample(name=name, labels=labels, value=value))
    return samples


class BridgeCommandRunner:
    """Bounded thread-pool runner for non-blocking ``llama-mcp-* --json --no-prompt`` calls."""

    def __init__(self, *, max_workers: int = 2, platform: str | None = None, max_history: int = 100) -> None:
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="bridge-cli")
        self._platform = platform
        self._history_lock = threading.Lock()
        self._history: deque[CommandLogEntry] = deque(maxlen=max_history)

    def history(self, limit: int = 50) -> list[CommandLogEntry]:
        """Return the most recent CLI command log entries (newest last)."""
        with self._history_lock:
            if limit <= 0:
                return []
            return list(self._history)[-limit:]

    def clear_history(self) -> None:
        """Clear all recorded CLI command log entries."""
        with self._history_lock:
            self._history.clear()

    def _record_history(self, cmd: list[str], result: CommandResult) -> None:
        entry = CommandLogEntry(
            command=cmd,
            exit_code=result.exit_code,
            duration_ms=result.duration_ms,
            stdout=result.raw_stdout,
            stderr=result.stderr,
            timestamp=time.time(),
        )
        with self._history_lock:
            self._history.append(entry)

    def run_async(
        self,
        binary_name: str,
        args: list[str] | None = None,
        *,
        timeout: float = 15.0,
        validate_schema: bool = True,
    ) -> Future[CommandResult]:
        """Submit a CLI command to the thread pool and return a ``Future[CommandResult]``."""
        return self._executor.submit(
            self._run_sync,
            binary_name,
            list(args) if args is not None else [],
            timeout,
            validate_schema,
        )

    def _run_sync(
        self,
        binary_name: str,
        args: list[str],
        timeout: float,
        validate_schema: bool,
    ) -> CommandResult:
        start = time.monotonic()
        try:
            exe = resolve_bridge_binary(
                binary_name,
                platform=self._platform,
                validate_schema=validate_schema,
            )
        except (FileNotFoundError, ValueError) as exc:
            return CommandResult(
                ok=False,
                exit_code=-1,
                stdout_json=None,
                stderr=str(exc),
                duration_ms=(time.monotonic() - start) * 1000.0,
            )

        cmd = [str(exe), *args]

        child_env = dict(os.environ)
        child_env.setdefault("LLAMA_MCP_HOME", str(resolve_bridge_workspace(platform=self._platform)))
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=child_env,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return CommandResult(
                ok=False,
                exit_code=-1,
                stdout_json=None,
                stderr=f"Command timed out after {timeout}s",
                duration_ms=(time.monotonic() - start) * 1000.0,
            )

        duration_ms = (time.monotonic() - start) * 1000.0
        parsed: dict[str, Any] | list[Any] | None = None
        if proc.stdout.strip():
            try:
                loaded = json.loads(proc.stdout)
                if isinstance(loaded, (dict, list)):
                    parsed = loaded
            except json.JSONDecodeError:
                parsed = None

        result = CommandResult(
            ok=proc.returncode == 0,
            exit_code=proc.returncode,
            stdout_json=parsed,
            stderr=proc.stderr,
            duration_ms=duration_ms,
            raw_stdout=proc.stdout,
        )
        self._record_history(cmd, result)
        return result

    def close(self) -> None:
        """Shut down the worker pool."""
        self._executor.shutdown(wait=True)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()


class BridgeHttpPoller:
    """Polls ``/livez``, ``/readyz``, and ``/metrics/prometheus`` into a thread-safe snapshot."""

    def __init__(self, base_url: str, *, timeout: float = 2.0, fallback_ttl: float = 5.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._fallback_ttl = fallback_ttl
        self._last_fallback_ts = 0.0
        self._last_fallback_snap: BridgeHealthSnapshot | None = None
        self._lock = threading.Lock()
        self._snapshot = BridgeHealthSnapshot(live=False, ready=False, ready_reason="not_polled")

    def snapshot(self) -> BridgeHealthSnapshot:
        """Return the latest thread-safe health snapshot."""
        with self._lock:
            return self._snapshot

    def _get_text(self, path: str) -> tuple[int, str]:
        req = urllib.request.Request(f"{self._base_url}{path}", method="GET")
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                return int(resp.status), resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            return int(exc.code), body

    def poll_once(self) -> BridgeHealthSnapshot:
        """Poll ``/livez``, ``/readyz``, and ``/metrics/prometheus`` once and update snapshot."""
        now = time.time()
        try:
            live_status, _ = self._get_text("/livez")
            live = live_status == 200

            ready_status, ready_body = self._get_text("/readyz")
            ready = ready_status == 200
            ready_reason = "ok" if ready else f"http_{ready_status}"
            if ready_body.strip():
                try:
                    ready_json = json.loads(ready_body)
                    if isinstance(ready_json, dict) and "reason" in ready_json:
                        ready_reason = str(ready_json["reason"])
                except json.JSONDecodeError:
                    pass

            metrics_status, metrics_body = self._get_text("/metrics/prometheus")
            samples = parse_prometheus_text(metrics_body) if metrics_status == 200 else []
            chain_head_info: dict[str, str] = {}
            integrity_mode = ""
            tenant_metrics: dict[str, float] = {}

            for sample in samples:
                if sample.name == "llama_mcp_chain_head_info":
                    chain_head_info = dict(sample.labels)
                elif sample.name == "llama_mcp_integrity_mode":
                    integrity_mode = sample.labels.get("mode", str(int(sample.value)))
                elif sample.name.startswith("llama_mcp_tenant_"):
                    tenant = sample.labels.get("tenant", "default")
                    tenant_metrics[f"{sample.name}:{tenant}"] = sample.value

            if not live and (live_status == 404 or ready_status == 404):
                snap = self._poll_fallback(now, http_404=True)
            else:
                snap = BridgeHealthSnapshot(
                    live=live,
                    ready=ready,
                    ready_reason=ready_reason,
                    mode="http" if (live and ready) else ("standby" if live else "offline"),
                    chain_head_info=chain_head_info,
                    integrity_mode=integrity_mode,
                    tenant_metrics=tenant_metrics,
                    metrics=samples,
                    error=None,
                    updated_at=now,
                )
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            snap = self._poll_fallback(now, exc=exc)

        with self._lock:
            self._snapshot = snap
        return snap

    def _poll_fallback(
        self,
        now: float,
        *,
        exc: Exception | None = None,
        http_404: bool = False,
    ) -> BridgeHealthSnapshot:
        if (
            self._last_fallback_snap is not None
            and self._fallback_ttl > 0.0
            and (now - self._last_fallback_ts) < self._fallback_ttl
        ):
            return self._last_fallback_snap

        svc_state = self._check_service_status()
        if svc_state is not None:
            snap = BridgeHealthSnapshot(
                live=True,
                ready=True,
                ready_reason="STANDBY (AUTO-SPAWN)" if svc_state == "standby" else "service",
                mode=svc_state,
                error=None,
                updated_at=now,
            )
        else:
            ps_info = self._check_ps_json()
            if ps_info is not None:
                ps_mode, ps_pid, ps_presets = ps_info
                snap = BridgeHealthSnapshot(
                    live=True,
                    ready=ps_mode != "standby",
                    ready_reason=f"{ps_mode} (pid {ps_pid})" if ps_pid is not None else ps_mode,
                    mode=ps_mode,
                    pid=ps_pid,
                    presets=ps_presets,
                    error=None,
                    updated_at=now,
                )
            elif http_404:
                snap = BridgeHealthSnapshot(
                    live=True,
                    ready=False,
                    ready_reason="http_404",
                    mode="standby",
                    error=None,
                    updated_at=now,
                )
            else:
                pid = self._find_bridge_process_pid()
                snap = BridgeHealthSnapshot(
                    live=pid is not None,
                    ready=pid is not None,
                    ready_reason=f"stdio (pid {pid})" if pid is not None else "unreachable",
                    mode="stdio" if pid is not None else "offline",
                    pid=pid,
                    error=None if pid is not None else (str(exc) if exc is not None else None),
                    updated_at=now,
                )
        self._last_fallback_snap = snap
        self._last_fallback_ts = now
        return snap

    def _check_service_status(self) -> str | None:
        try:
            exe = resolve_bridge_binary("llama-mcp-bridge", validate_schema=False)
            child_env = dict(os.environ)
            child_env.setdefault("LLAMA_MCP_HOME", str(resolve_bridge_workspace()))
            proc = subprocess.run(
                [str(exe), "--status"],
                capture_output=True,
                text=True,
                timeout=1.5,
                env=child_env,
                check=False,
            )
            if proc.returncode != 0:
                return None
            out = proc.stdout.lower()
            if "standby" in out:
                return "standby"
            if "running" in out or "online" in out:
                return "service"
            return None
        except (FileNotFoundError, OSError, subprocess.SubprocessError):
            return None

    def _check_ps_json(self) -> tuple[str, int | None, dict[str, str]] | None:
        try:
            exe = resolve_bridge_binary("llama-mcp-ps", validate_schema=False)
            child_env = dict(os.environ)
            child_env.setdefault("LLAMA_MCP_HOME", str(resolve_bridge_workspace()))
            proc = subprocess.run(
                [str(exe), "--json"],
                capture_output=True,
                text=True,
                timeout=1.5,
                env=child_env,
                check=False,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                return None
            data = json.loads(proc.stdout)
        except (FileNotFoundError, OSError, subprocess.SubprocessError, json.JSONDecodeError):
            return None

        entries: list[dict[str, Any]] = []
        if isinstance(data, list):
            entries = [e for e in data if isinstance(e, dict)]
        elif isinstance(data, dict):
            if data.get("healthy") is True:
                digest = str(data.get("digest") or "").lower()
                raw_presets = data.get("presets")
                presets_map = (
                    {str(k): str(v) for k, v in raw_presets.items()}
                    if isinstance(raw_presets, dict)
                    else {}
                )
                presets_idle = bool(presets_map) and all(
                    v.lower() in {"sleeping", "unloaded", "standby", "idle"} for v in presets_map.values()
                )
                raw_pid = data.get("pid")
                pid = int(raw_pid) if isinstance(raw_pid, int) or (isinstance(raw_pid, str) and raw_pid.isdigit()) else None
                is_standby = presets_idle or digest in {"sleeping", "standby", "idle"}
                return ("standby" if is_standby else "service"), pid, presets_map
            if isinstance(data.get("processes"), list):
                entries = [e for e in data["processes"] if isinstance(e, dict)]
            elif data.get("running") or data.get("pid") is not None:
                entries = [data]

        my_pid = os.getpid()
        for entry in entries:
            raw_pid = entry.get("pid")
            pid = int(raw_pid) if isinstance(raw_pid, int) or (isinstance(raw_pid, str) and raw_pid.isdigit()) else None
            if pid is not None and pid == my_pid:
                continue
            status = str(entry.get("status") or entry.get("mode") or "").lower()
            if status in {"stopped", "offline", "dead"}:
                continue
            mode = "service" if status == "service" else ("standby" if status == "standby" else "stdio")
            if pid is not None or entry.get("running") or status in {"running", "online", "service", "standby"}:
                return mode, pid, {}
        return None

    def _find_bridge_process_pid(self, *, platform: str | None = None) -> int | None:
        plat = (platform if platform is not None else sys.platform).lower()
        my_pid = os.getpid()
        if plat.startswith("win"):
            tasklist = shutil.which("tasklist")
            if not tasklist:
                return None
            try:
                proc = subprocess.run(
                    [tasklist, "/FI", "IMAGENAME eq llama-mcp-bridge.exe", "/FO", "CSV", "/NH"],
                    capture_output=True,
                    text=True,
                    timeout=1.0,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                return None
            if proc.returncode != 0:
                return None
            for line in proc.stdout.splitlines():
                parts = [p.strip().strip('"') for p in line.split(",")]
                if len(parts) >= 2 and parts[1].isdigit():
                    pid = int(parts[1])
                    if pid != my_pid:
                        return pid
            return None

        pgrep = shutil.which("pgrep")
        if not pgrep:
            return None
        try:
            proc = subprocess.run(
                [pgrep, "-f", "llama-mcp-bridge"],
                capture_output=True,
                text=True,
                timeout=1.0,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if proc.returncode != 0:
            return None
        my_pid = os.getpid()
        for line in proc.stdout.splitlines():
            line = line.strip()
            if line.isdigit():
                pid = int(line)
                if pid != my_pid:
                    return pid
        return None
