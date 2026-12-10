"""Async subprocess JSON-RPC client for ``llama-mcp-chat --ipc``."""

from __future__ import annotations

import json
import queue
import subprocess
import threading
from collections.abc import Sequence
from typing import Any, Self

from llama_mcp_gui.bridge_client import resolve_bridge_binary


class ChatIpcClient:
    """Line-framed JSON-RPC client wrapping ``llama-mcp-chat --ipc``."""

    def __init__(
        self,
        *,
        command: Sequence[str] | None = None,
        platform: str | None = None,
    ) -> None:
        if command is not None:
            cmd = list(command)
        else:
            exe = resolve_bridge_binary("llama-mcp-chat", platform=platform)
            cmd = [str(exe), "--ipc"]

        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._events: queue.SimpleQueue[dict[str, Any]] = queue.SimpleQueue()
        self._closed = False
        self._reader = threading.Thread(
            target=self._read_loop,
            name="chat-ipc-reader",
            daemon=True,
        )
        self._reader.start()

    @property
    def events(self) -> queue.SimpleQueue[dict[str, Any]]:
        """Thread-safe queue of incoming JSON events from ``llama-mcp-chat --ipc``."""
        return self._events

    def _read_loop(self) -> None:
        stdout = self._proc.stdout
        if stdout is None:  # pragma: no cover
            self._events.put({"type": "eof"})
            return
        for raw_line in stdout:
            line = raw_line.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError as exc:
                self._events.put({"type": "parse_error", "raw": line, "error": str(exc)})
                continue
            if isinstance(parsed, dict):
                self._events.put(parsed)
            else:
                self._events.put({"type": "parse_error", "raw": line, "error": "expected JSON object"})
        self._events.put({"type": "eof"})

    def send_raw(self, payload: dict[str, Any]) -> None:
        """Send a JSON-serializable object as a single newline-delimited frame."""
        if self._closed or self._proc.stdin is None:
            raise RuntimeError("ChatIpcClient is closed")
        self._proc.stdin.write(json.dumps(payload) + "\n")
        self._proc.stdin.flush()

    def send_prompt(self, text: str, *, files: Sequence[str] | None = None) -> None:
        """Send a user prompt, optionally with ``@file`` slice references."""
        if files:
            prefix = " ".join(f"@{f}" for f in files)
            text = f"{prefix} {text}"
        self.send_raw({"type": "prompt", "text": text})

    def set_preset(self, preset: str) -> None:
        """Switch the active ``llama-mcp-chat`` preset."""
        self.send_raw({"cmd": "preset", "preset": preset})

    def set_ctx(self, ctx_size: int) -> None:
        """Update the context window budget via ``/ctx``."""
        self.send_raw({"cmd": "ctx", "ctx_size": ctx_size})

    def poll_events(self) -> list[dict[str, Any]]:
        """Drain all currently queued events without blocking."""
        drained: list[dict[str, Any]] = []
        while True:
            try:
                drained.append(self._events.get_nowait())
            except queue.Empty:
                break
        return drained

    def close(self, *, timeout: float = 2.0) -> None:
        """Gracefully terminate the IPC subprocess and join the reader thread."""
        if self._closed:
            return
        self._closed = True
        if self._proc.stdin is not None:
            try:
                self._proc.stdin.close()
            except OSError:  # pragma: no cover
                pass
        try:
            self._proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:  # pragma: no cover
                self._proc.kill()
                self._proc.wait(timeout=timeout)
        self._reader.join(timeout=timeout)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()
