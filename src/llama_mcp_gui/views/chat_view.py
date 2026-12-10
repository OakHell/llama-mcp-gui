"""Interactive Chat view backed by ``ChatIpcClient`` (``llama-mcp-chat --ipc``)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from llama_mcp_gui.ipc_client import ChatIpcClient

DEFAULT_PRESETS: tuple[str, ...] = (
    "coder",
    "coder-fast",
    "coder-long",
    "digest",
    "reasoner",
    "analyst",
    "generalist",
)


@dataclass
class ChatViewState:
    """Mutable UI state for the Chat view."""

    preset: str = "coder"
    available_presets: tuple[str, ...] = DEFAULT_PRESETS
    ctx_size: int = 8192
    attachment_path: str = ""
    prompt_input: str = ""
    transcript: list[tuple[str, str]] = field(default_factory=list)
    client: ChatIpcClient | None = None
    last_error: str | None = None
    scroll_to_bottom: bool = False


def _drain_ipc_events(state: ChatViewState) -> None:
    if state.client is None:
        return
    for ev in state.client.poll_events():
        ev_type = str(ev.get("type", ""))
        if ev_type == "eof":
            state.transcript.append(("system", "Chat IPC session ended."))
            state.client.close()
            state.client = None
            state.scroll_to_bottom = True
            break
        if ev_type == "parse_error":
            state.last_error = str(ev.get("error", "IPC parse error"))
        else:
            content = str(ev.get("text") or ev.get("content") or ev.get("payload") or ev)
            state.transcript.append(("assistant", content))
            state.scroll_to_bottom = True


def render_chat_view(
    imgui_mod: Any,
    state: ChatViewState,
    *,
    client_factory: Callable[[], ChatIpcClient] = ChatIpcClient,
) -> None:
    """Render the responsive interactive Chat view."""
    _drain_ipc_events(state)

    avail_w, avail_h = (
        imgui_mod.get_content_region_avail()
        if hasattr(imgui_mod, "get_content_region_avail")
        else (800.0, 500.0)
    )

    imgui_mod.text("Interactive Chat (llama-mcp-chat --ipc)")
    imgui_mod.separator()

    # Compact top control bar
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
    has_item_width = hasattr(imgui_mod, "push_item_width") and hasattr(imgui_mod, "pop_item_width")
    if has_item_width:
        imgui_mod.push_item_width(max(120.0, avail_w * 0.22))
    if hasattr(imgui_mod, "begin_combo") and imgui_mod.begin_combo("##preset_combo", state.preset):
        for preset_name in state.available_presets:
            if imgui_mod.selectable(preset_name, selected=(state.preset == preset_name))[0]:
                state.preset = preset_name
                if state.client is not None:
                    state.client.set_preset(preset_name)
        imgui_mod.end_combo()
    if has_item_width:
        imgui_mod.pop_item_width()

    imgui_mod.same_line()
    if has_item_width:
        imgui_mod.push_item_width(max(90.0, avail_w * 0.14))
    changed_ctx, new_ctx = imgui_mod.input_int("/ctx", state.ctx_size)
    if has_item_width:
        imgui_mod.pop_item_width()
    if changed_ctx and new_ctx > 0:
        state.ctx_size = new_ctx
        if state.client is not None:
            state.client.set_ctx(new_ctx)

    if has_item_width:
        imgui_mod.push_item_width(max(160.0, avail_w * 0.55))
    changed_att, new_att = imgui_mod.input_text("@file", state.attachment_path, 256)
    if has_item_width:
        imgui_mod.pop_item_width()
    if changed_att:
        state.attachment_path = new_att

    if state.last_error:
        imgui_mod.text_colored((0.90, 0.35, 0.35, 1.0), f"Error: {state.last_error}")

    imgui_mod.separator()
    transcript_h = max(140.0, avail_h - 140.0)
    if imgui_mod.begin_child("chat_transcript", size=(0.0, transcript_h), child_flags=imgui_mod.ChildFlags.BORDERS):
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
        if state.scroll_to_bottom and hasattr(imgui_mod, "set_scroll_here_y"):
            imgui_mod.set_scroll_here_y(1.0)
            state.scroll_to_bottom = False
    imgui_mod.end_child()

    # Responsive bottom composer bar
    if has_item_width:
        imgui_mod.push_item_width(max(180.0, avail_w - 90.0))
    changed_prompt, new_prompt = imgui_mod.input_text("##prompt_input", state.prompt_input, 1024)
    if has_item_width:
        imgui_mod.pop_item_width()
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
            state.scroll_to_bottom = True
