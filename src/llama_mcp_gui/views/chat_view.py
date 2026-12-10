"""Interactive Chat view backed by ``ChatIpcClient`` (``llama-mcp-chat --ipc``)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from llama_mcp_gui.ipc_client import ChatIpcClient


@dataclass
class ChatViewState:
    """Mutable UI state for the Chat view."""

    preset: str = "coder"
    ctx_size: int = 8192
    attachment_path: str = ""
    prompt_input: str = ""
    transcript: list[tuple[str, str]] = field(default_factory=list)
    client: ChatIpcClient | None = None
    last_error: str | None = None


def _drain_ipc_events(state: ChatViewState) -> None:
    if state.client is None:
        return
    for ev in state.client.poll_events():
        ev_type = str(ev.get("type", ""))
        if ev_type == "eof":
            state.transcript.append(("system", "Chat IPC session ended."))
            state.client.close()
            state.client = None
            break
        if ev_type == "parse_error":
            state.last_error = str(ev.get("error", "IPC parse error"))
        else:
            content = str(ev.get("text") or ev.get("content") or ev.get("payload") or ev)
            state.transcript.append(("assistant", content))


def render_chat_view(
    imgui_mod: Any,
    state: ChatViewState,
    *,
    client_factory: Callable[[], ChatIpcClient] = ChatIpcClient,
) -> None:
    """Render the interactive Chat view."""
    _drain_ipc_events(state)

    imgui_mod.text("Interactive Chat (llama-mcp-chat --ipc)")
    imgui_mod.separator()

    if state.client is None:
        if imgui_mod.button("Start Session"):
            try:
                state.client = client_factory()
                state.last_error = None
            except (FileNotFoundError, OSError, RuntimeError) as exc:
                state.last_error = str(exc)
    else:
        if imgui_mod.button("Stop Session"):
            state.client.close()
            state.client = None

    imgui_mod.same_line()
    changed_preset, new_preset = imgui_mod.input_text("Preset", state.preset, 64)
    if changed_preset:
        state.preset = new_preset
        if state.client is not None:
            state.client.set_preset(new_preset)

    imgui_mod.same_line()
    changed_ctx, new_ctx = imgui_mod.input_int("Context (/ctx)", state.ctx_size)
    if changed_ctx and new_ctx > 0:
        state.ctx_size = new_ctx
        if state.client is not None:
            state.client.set_ctx(new_ctx)

    changed_att, new_att = imgui_mod.input_text("@file", state.attachment_path, 256)
    if changed_att:
        state.attachment_path = new_att

    if state.last_error:
        imgui_mod.text_colored((0.90, 0.35, 0.35, 1.0), f"Error: {state.last_error}")

    imgui_mod.separator()
    if imgui_mod.begin_child("chat_transcript", size=(0.0, 240.0), child_flags=imgui_mod.ChildFlags.BORDERS):
        if not state.transcript:
            imgui_mod.text("Ask concisely or run @file /ctx...")
        else:
            for role, msg in state.transcript:
                if role == "user":
                    imgui_mod.text_colored((0.784, 0.816, 0.863, 1.0), f"You: {msg}")
                elif role == "system":
                    imgui_mod.text_colored((0.92, 0.72, 0.18, 1.0), f"System: {msg}")
                else:
                    imgui_mod.text(f"Assistant: {msg}")
    imgui_mod.end_child()

    changed_prompt, new_prompt = imgui_mod.input_text("Prompt", state.prompt_input, 1024)
    if changed_prompt:
        state.prompt_input = new_prompt

    imgui_mod.same_line()
    if imgui_mod.button("Send") and state.prompt_input.strip():
        if state.client is None:
            state.last_error = "Start a chat session first."
        else:
            files = [state.attachment_path.strip()] if state.attachment_path.strip() else None
            state.client.send_prompt(state.prompt_input.strip(), files=files)
            state.transcript.append(("user", state.prompt_input.strip()))
            state.prompt_input = ""
