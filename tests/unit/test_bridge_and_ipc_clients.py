"""Unit tests for bridge_client.py and ipc_client.py."""

from __future__ import annotations

import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from llama_mcp_gui.bridge_client import (
    BridgeCommandRunner,
    BridgeHttpPoller,
    parse_prometheus_text,
    resolve_bridge_binary,
)
from llama_mcp_gui.ipc_client import ChatIpcClient


def test_resolve_bridge_binary_sibling_and_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_py = fake_bin / "python"
    fake_py.write_text("", encoding="utf-8")
    monkeypatch.setattr("llama_mcp_gui.bridge_client.sys.executable", str(fake_py))

    # Windows .exe sibling lookup
    win_exe = fake_bin / "llama-mcp-config.exe"
    win_exe.write_text("", encoding="utf-8")
    resolved_win = resolve_bridge_binary("llama-mcp-config", platform="win32")
    assert resolved_win == win_exe

    # POSIX PATH lookup
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/local/bin/llama-mcp-models" if name == "llama-mcp-models" else None)
    resolved_posix = resolve_bridge_binary("llama-mcp-models", platform="linux")
    assert resolved_posix == Path("/usr/local/bin/llama-mcp-models")

    # Unknown binary rejected by schema
    with pytest.raises(ValueError, match="Unknown bridge binary"):
        resolve_bridge_binary("not-a-bridge-binary")

    # Missing binary raises FileNotFoundError
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    with pytest.raises(FileNotFoundError, match="Bridge binary not found"):
        resolve_bridge_binary("llama-mcp-models", platform="linux")


def test_bridge_command_runner_success_malformed_nonzero_and_timeout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_py = fake_bin / "python"
    fake_py.write_text("", encoding="utf-8")
    monkeypatch.setattr("llama_mcp_gui.bridge_client.sys.executable", str(fake_py))

    # Create a dummy executable script
    script = fake_bin / "llama-mcp-config"
    script.write_text("", encoding="utf-8")

    with BridgeCommandRunner(max_workers=2, platform="linux") as runner:
        # Missing binary
        monkeypatch.setattr(shutil, "which", lambda _name: None)
        monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
        fut_missing = runner.run_async("llama-mcp-models", validate_schema=False)
        res_missing = fut_missing.result(timeout=5)
        assert not res_missing.ok
        assert res_missing.exit_code == -1

        # Valid JSON stdout
        monkeypatch.setattr(
            subprocess,
            "run",
            lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, stdout='{"ok": true}\n', stderr=""),
        )
        res_ok = runner.run_async("llama-mcp-config", ["--show"]).result(timeout=5)
        assert res_ok.ok
        assert res_ok.stdout_json == {"ok": True}

        # Malformed JSON + non-zero exit
        monkeypatch.setattr(
            subprocess,
            "run",
            lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 2, stdout="not-json", stderr="boom"),
        )
        res_bad = runner.run_async("llama-mcp-config").result(timeout=5)
        assert not res_bad.ok
        assert res_bad.exit_code == 2
        assert res_bad.stdout_json is None
        assert res_bad.stderr == "boom"

        # Timeout
        def _raise_timeout(*_a: object, **_kw: object) -> None:
            raise subprocess.TimeoutExpired(cmd="llama-mcp-config", timeout=0.1)

        monkeypatch.setattr(subprocess, "run", _raise_timeout)
        res_to = runner.run_async("llama-mcp-config", timeout=0.1).result(timeout=5)
        assert not res_to.ok
        assert "timed out" in res_to.stderr


def test_parse_prometheus_text_and_http_poller() -> None:
    sample_text = (
        "# HELP llama_mcp_chain_head_info Audit chain head\n"
        'llama_mcp_chain_head_info{head="abc123",seq="42"} 1\n'
        'llama_mcp_integrity_mode{mode="chained"} 1\n'
        'llama_mcp_tenant_active_requests{tenant="acme"} 3\n'
        "invalid_line_without_value\n"
        "bad_float_metric NaN"
    )
    parsed = parse_prometheus_text(sample_text)
    assert len(parsed) == 4
    assert parsed[0].labels == {"head": "abc123", "seq": "42"}

    state: dict[str, Any] = {"ready_code": 200, "ready_body": '{"status": "ready", "reason": "ok"}'}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/livez":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"status": "alive"}')
            elif self.path == "/readyz":
                self.send_response(state["ready_code"])
                self.end_headers()
                self.wfile.write(state["ready_body"].encode("utf-8"))
            elif self.path == "/metrics/prometheus":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(sample_text.encode("utf-8"))
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, *_args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        poller = BridgeHttpPoller(f"http://127.0.0.1:{server.server_port}", timeout=2.0)
        assert poller.snapshot().ready_reason == "not_polled"

        snap = poller.poll_once()
        assert snap.live is True
        assert snap.ready is True
        assert snap.ready_reason == "ok"
        assert snap.chain_head_info == {"head": "abc123", "seq": "42"}
        assert snap.integrity_mode == "chained"
        assert snap.tenant_metrics == {"llama_mcp_tenant_active_requests:acme": 3.0}

        # STANDBY / degraded readiness (HTTP 503)
        state["ready_code"] = 503
        state["ready_body"] = '{"status": "standby", "reason": "STANDBY"}'
        snap2 = poller.poll_once()
        assert snap2.live is True
        assert snap2.ready is False
        assert snap2.ready_reason == "STANDBY"
    finally:
        server.shutdown()
        server.server_close()

    # Connection error after server closed (with service/process fallbacks mocked off)
    poller._check_service_status = lambda: None  # type: ignore[method-assign]  # -- disable OS service fallback in unit test
    poller._find_bridge_process_pid = lambda: None  # type: ignore[method-assign]  # -- disable process scan fallback in unit test
    snap_err = poller.poll_once()
    assert snap_err.live is False
    assert snap_err.ready is False
    assert snap_err.ready_reason == "unreachable"
    assert snap_err.error is not None


def test_chat_ipc_client_roundtrip_and_eof(tmp_path: Path) -> None:
    worker = tmp_path / "ipc_echo.py"
    worker.write_text(
        "import json, sys\n"
        "print('not-json', flush=True)\n"
        "print('123', flush=True)\n"
        "for line in sys.stdin:\n"
        "    obj = json.loads(line)\n"
        "    print(json.dumps({'type': 'echo', 'payload': obj}), flush=True)\n",
        encoding="utf-8",
    )

    with ChatIpcClient(command=[sys.executable, str(worker)]) as client:
        client.send_prompt("hello", files=["a.py"])
        client.set_preset("coder")
        client.set_ctx(4096)

        deadline = time.monotonic() + 5.0
        collected: list[dict[str, Any]] = []
        while time.monotonic() < deadline and len(collected) < 5:
            collected.extend(client.poll_events())
            if len(collected) < 5:
                time.sleep(0.02)

    types = [ev.get("type") for ev in collected]
    assert "parse_error" in types
    echoes = [ev["payload"] for ev in collected if ev.get("type") == "echo"]
    assert echoes[0] == {"cmd": "prompt", "text": "@a.py hello"}
    assert echoes[1] == {"cmd": "preset", "preset": "coder"}
    assert echoes[2] == {"cmd": "ctx", "ctx_size": 4096}

    # Idempotent close & send after close raises
    client.close()
    with pytest.raises(RuntimeError, match="closed"):
        client.send_raw({"type": "ping"})

    # Test timeout + terminate path on close()
    sleeper = tmp_path / "ipc_sleep.py"
    sleeper.write_text("import time\ntime.sleep(10)\n", encoding="utf-8")
    slow_client = ChatIpcClient(command=[sys.executable, str(sleeper)])
    slow_client.close(timeout=0.05)


def test_resolve_bridge_workspace_and_discover_url(tmp_path: Path) -> None:
    from llama_mcp_gui.bridge_client import discover_bridge_url, resolve_bridge_workspace

    assert resolve_bridge_workspace("/custom/ws") == Path("/custom/ws")
    assert resolve_bridge_workspace(env={"LLAMA_MCP_HOME": "/env/ws"}) == Path("/env/ws")

    # Pointer file
    xdg = tmp_path / "xdg"
    ptr = xdg / "llama-mcp-bridge" / "home"
    ptr.parent.mkdir(parents=True)
    ptr.write_text(str(tmp_path / "pointed_ws") + "\n", encoding="utf-8")
    assert resolve_bridge_workspace(platform="linux", home=tmp_path, env={"XDG_CONFIG_HOME": str(xdg)}) == (
        tmp_path / "pointed_ws"
    )

    # Windows default
    win_ws = resolve_bridge_workspace(platform="win32", home=tmp_path, env={"APPDATA": str(tmp_path / "Roaming")})
    assert win_ws == tmp_path / "Roaming" / "llama-mcp-bridge"

    # discover_bridge_url
    ws = tmp_path / "ws"
    ws.mkdir()
    assert discover_bridge_url(ws) == "http://127.0.0.1:8080"
    (ws / "bridge.ini").write_text("[bridge]\nmetrics_port = 9191\n", encoding="utf-8")
    assert discover_bridge_url(ws) == "http://127.0.0.1:9191"


def test_http_poller_service_and_stdio_process_detection(monkeypatch: pytest.MonkeyPatch) -> None:
    poller = BridgeHttpPoller("http://127.0.0.1:1", timeout=0.2, fallback_ttl=0.0)
    monkeypatch.setattr("llama_mcp_gui.bridge_client.resolve_bridge_binary", lambda *_a, **_kw: "/bin/true")

    # STANDBY (AUTO-SPAWN)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_a, **_kw: subprocess.CompletedProcess([], 0, stdout="State: STANDBY\n", stderr=""),
    )
    snap_standby = poller.poll_once()
    assert snap_standby.mode == "standby"
    assert snap_standby.ready_reason == "STANDBY (AUTO-SPAWN)"

    # ONLINE (SERVICE)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_a, **_kw: subprocess.CompletedProcess([], 0, stdout="State: RUNNING\n", stderr=""),
    )
    snap_svc = poller.poll_once()
    assert snap_svc.mode == "service"

    # ONLINE (STDIO pid=...) - POSIX pgrep
    def _fake_run(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        if "pgrep" in cmd[0]:
            return subprocess.CompletedProcess(cmd, 0, stdout="999999\n", stderr="")
        if "tasklist" in cmd[0]:
            return subprocess.CompletedProcess(cmd, 0, stdout='"llama-mcp-bridge.exe","888888","Console","1","10,000 K"\n', stderr="")
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")

    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}" if name in {"pgrep", "tasklist"} else None)
    monkeypatch.setattr(subprocess, "run", _fake_run)
    assert poller._find_bridge_process_pid(platform="linux") == 999999
    assert poller._find_bridge_process_pid(platform="win32") == 888888


def test_discover_bridge_url_ignores_zero_and_poller_ps_json_ttl(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess

    from llama_mcp_gui.bridge_client import discover_bridge_url

    (tmp_path / "bridge.ini").write_text("[bridge]\nmetrics_port = 0\n", encoding="utf-8")
    assert discover_bridge_url(tmp_path, fallback="http://127.0.0.1:8080") == "http://127.0.0.1:8080"

    calls: list[list[str]] = []

    def _fake_run(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if "llama-mcp-ps" in cmd[0]:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout='{"processes": [{"pid": 424242, "status": "running"}]}',
                stderr="",
            )
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")

    monkeypatch.setattr(
        "llama_mcp_gui.bridge_client.resolve_bridge_binary",
        lambda name, **_kw: Path(f"/usr/bin/{name}"),
    )
    monkeypatch.setattr(subprocess, "run", _fake_run)

    poller = BridgeHttpPoller("http://127.0.0.1:1", timeout=0.2, fallback_ttl=5.0)
    snap1 = poller.poll_once()
    assert snap1.live is True
    assert snap1.ready is True
    assert snap1.mode == "stdio"
    assert snap1.pid == 424242
    count_after_first = len(calls)

    # Second poll within 5s TTL reuses cached fallback snapshot without spawning subprocesses
    snap2 = poller.poll_once()
    assert snap2 == snap1
    assert len(calls) == count_after_first


def test_http_404_falls_back_to_ps_json_and_standby(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess

    poller = BridgeHttpPoller("http://127.0.0.1:8080", timeout=0.2, fallback_ttl=0.0)
    monkeypatch.setattr(poller, "_get_text", lambda _path: (404, "Not Found"))
    monkeypatch.setattr(
        "llama_mcp_gui.bridge_client.resolve_bridge_binary",
        lambda name, **_kw: Path(f"/usr/bin/{name}"),
    )

    # Case 1: llama-mcp-ps --json reports healthy + sleeping presets -> standby
    def _fake_ps_sleeping(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        if "llama-mcp-ps" in cmd[0]:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout='{"healthy": true, "presets": {"digest": "sleeping", "coder": "unloaded"}}',
                stderr="",
            )
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", _fake_ps_sleeping)
    snap_sleep = poller.poll_once()
    assert snap_sleep.live is True
    assert snap_sleep.ready is False
    assert snap_sleep.mode == "standby"
    assert snap_sleep.presets == {"digest": "sleeping", "coder": "unloaded"}

    # Case 2: HTTP 404 with no CLI fallback still reports live standby (not offline)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr=""),
    )
    snap_404 = poller.poll_once()
    assert snap_404.live is True
    assert snap_404.ready is False
    assert snap_404.mode == "standby"
    assert snap_404.ready_reason == "http_404"

    # Case 3: URLError / connection refused + failing CLI fallbacks still strictly reports OFFLINE
    import urllib.error

    def _raise_urlerror(_path: str) -> tuple[int, str]:
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(poller, "_get_text", _raise_urlerror)
    monkeypatch.setattr(poller, "_find_bridge_process_pid", lambda: None)
    snap_offline = poller.poll_once()
    assert snap_offline.live is False
    assert snap_offline.ready is False
    assert snap_offline.mode == "offline"
