"""Modern LM Studio / DeepSeek Harness edge-to-edge workspace shell."""

from __future__ import annotations

import threading
import time
from typing import Any

from llama_mcp_gui import __version__
from llama_mcp_gui.app import IdleLoopController, wake_ui
from llama_mcp_gui.bridge_client import (
    BridgeCommandRunner,
    BridgeHttpPoller,
    discover_bridge_url,
    resolve_bridge_binary,
    resolve_bridge_workspace,
    resolve_bridge_workspace_with_source,
)
from llama_mcp_gui.desktop_install import install_desktop_entry, uninstall_desktop_entry
from llama_mcp_gui.theme import (
    FONT_SIZE_PRESETS,
    LoadedFontSet,
    apply_modern_theme,
    discover_fonts,
    load_ui_preferences,
)
from llama_mcp_gui.views.chat_view import ChatViewState, render_chat_view
from llama_mcp_gui.views.config_view import ConfigViewState, is_config_dirty, render_config_view
from llama_mcp_gui.views.dashboard import DashboardState, render_dashboard
from llama_mcp_gui.views.enterprise_view import EnterpriseViewState, render_enterprise_view
from llama_mcp_gui.views.models_view import ModelsViewState, render_models_view
from llama_mcp_gui.views.settings_view import SettingsViewState, render_settings_view

NAV_VIEWS = ("Chat", "Models", "Config", "Dashboard", "Enterprise", "Settings")


def _load_single_font(font_atlas: Any, path: Any, px: float, cfg: Any = None) -> Any:
    if path is None:
        return None
    if hasattr(font_atlas, "add_font_from_memory_ttf"):
        if cfg is not None:
            return font_atlas.add_font_from_memory_ttf(path.read_bytes(), px, cfg)
        return font_atlas.add_font_from_memory_ttf(path.read_bytes(), px)
    if hasattr(font_atlas, "add_font_from_file_ttf"):
        return font_atlas.add_font_from_file_ttf(str(path), px)
    return None


def apply_fonts(
    imgui: Any,
    fonts: dict[str, Any],
    *,
    scale: float = 1.0,
    base_size: float = 17.0,
) -> LoadedFontSet:
    """Load UI sans (with merged Nerd/Mono glyphs) and JetBrains Mono fonts into ``io.fonts``."""
    io = imgui.get_io()
    font_atlas = getattr(io, "fonts", None)
    if font_atlas is None:
        return LoadedFontSet()
    px = float(round(base_size * max(1.0, scale)))
    ui_path = fonts.get("ui")
    mono_path = fonts.get("mono")
    nerd_path = fonts.get("nerd")
    sans_font = _load_single_font(font_atlas, ui_path, px)
    merge_path = nerd_path or mono_path
    if sans_font is not None and merge_path is not None and hasattr(imgui, "FontConfig"):
        cfg = imgui.FontConfig()
        cfg.merge_mode = True
        _load_single_font(font_atlas, merge_path, px, cfg)
    mono_font = _load_single_font(font_atlas, mono_path, px)
    default_font = sans_font or mono_font
    if default_font is not None and hasattr(io, "font_default"):
        io.font_default = default_font
    return LoadedFontSet(
        sans_font=sans_font,
        mono_font=mono_font,
        sans_path=ui_path,
        mono_path=mono_path,
    )


def _format_cli_log(runner: BridgeCommandRunner) -> str:
    entries = runner.history(limit=50)
    if not entries:
        return "No commands executed yet."
    lines: list[str] = []
    for entry in entries:
        cmd_str = " ".join(entry.command)
        lines.append(f"$ {cmd_str}  -> exit={entry.exit_code} ({entry.duration_ms:.1f}ms)")
        if entry.stderr.strip():
            lines.append(entry.stderr.strip())
        elif entry.stdout.strip():
            lines.append(entry.stdout.strip())
    return "\n".join(lines)


def _install_input_burst_callbacks(glfw: Any, window: Any, loop_ctrl: IdleLoopController) -> None:
    """Chain GLFW input/resize callbacks so user input wakes the idle loop immediately."""
    for setter_name in (
        "set_cursor_pos_callback",
        "set_mouse_button_callback",
        "set_key_callback",
        "set_char_callback",
        "set_scroll_callback",
        "set_window_size_callback",
        "set_framebuffer_size_callback",
    ):
        setter = getattr(glfw, setter_name, None)
        if not callable(setter):
            continue
        prev_holder: list[Any] = [None]

        def _wrapped(*args: Any, _prev: list[Any] = prev_holder) -> None:
            loop_ctrl.trigger_burst()
            if callable(_prev[0]):
                _prev[0](*args)

        prev_holder[0] = setter(window, _wrapped)


def _render_drawer_splitter(
    imgui: Any,
    io: Any,
    splitter_id: str,
    current_height: float,
    *,
    win_w: float,
    win_h: float,
) -> float:
    """Render a full-width 6px top drag handle that resizes a bottom drawer upward."""
    max_h = max(120.0, float(win_h) * 0.6)
    height = max(80.0, min(current_height, max_h))
    if hasattr(imgui, "invisible_button"):
        avail_w = (
            float(imgui.get_content_region_avail()[0])
            if hasattr(imgui, "get_content_region_avail")
            else float(win_w)
        )
        width = max(1.0, avail_w if avail_w > 0.0 else float(win_w))
        imgui.invisible_button(splitter_id, (width, 6.0))
        hovered = hasattr(imgui, "is_item_hovered") and bool(imgui.is_item_hovered())
        active = hasattr(imgui, "is_item_active") and bool(imgui.is_item_active())
        if (hovered or active) and hasattr(imgui, "set_mouse_cursor"):
            mc = getattr(imgui, "MouseCursor", None)
            if mc is not None and hasattr(mc, "RESIZE_NS"):
                imgui.set_mouse_cursor(mc.RESIZE_NS)
        if active:
            delta = getattr(io, "mouse_delta", (0.0, 0.0))
            height = max(80.0, min(height - float(delta[1]), max_h))
    return height


def _copy_to_clipboard(imgui: Any, text: str, *, glfw: Any = None, window: Any = None) -> None:
    """Copy text to both Dear ImGui's internal clipboard and the OS clipboard via GLFW."""
    if hasattr(imgui, "set_clipboard_text"):
        imgui.set_clipboard_text(text)
    if glfw is not None and window is not None and hasattr(glfw, "set_clipboard_string"):
        glfw.set_clipboard_string(window, text)


def _render_cli_drawer(
    imgui: Any,
    runner: BridgeCommandRunner,
    mono_font: Any = None,
    font_size: float = 0.0,
    cached_state: dict[str, Any] | None = None,
    height: float = 220.0,
    *,
    glfw: Any = None,
    window: Any = None,
) -> None:
    if imgui.begin_child("cli_terminal_drawer", size=(0.0, height), child_flags=imgui.ChildFlags.BORDERS):
        entries = runner.history(limit=50)
        count = len(entries)
        if cached_state is not None and cached_state.get("count") == count and "text" in cached_state:
            log_text = str(cached_state["text"])
        else:
            log_text = _format_cli_log(runner)
            if cached_state is not None:
                cached_state["count"] = count
                cached_state["text"] = log_text
        imgui.text("CLI Terminal Drawer (llama-mcp-* command log)")
        imgui.same_line()
        if imgui.button("Copy All##cli_copy"):
            _copy_to_clipboard(imgui, log_text, glfw=glfw, window=window)
        imgui.same_line()
        if imgui.button("Clear"):
            runner.clear_history()
            if cached_state is not None:
                cached_state["count"] = -1
        imgui.separator()

        if mono_font is not None and hasattr(imgui, "push_font"):
            imgui.push_font(mono_font, font_size)
        ro_flag = getattr(getattr(imgui, "InputTextFlags", None), "READ_ONLY", 0)
        imgui.input_text_multiline("##cli_terminal_output", log_text, size=(-1.0, -1.0), flags=ro_flag)
        if mono_font is not None and hasattr(imgui, "pop_font"):
            imgui.pop_font()
    imgui.end_child()


def run_gui_loop(
    *,
    bridge_url: str = "http://127.0.0.1:8080",
    workspace: str | None = None,
    poll_interval: float = 2.0,
    debug: bool = False,
    glfw_mod: Any | None = None,
    imgui_mod: Any | None = None,
    gl_mod: Any | None = None,
    renderer_cls: Any | None = None,
    max_frames: int | None = None,
) -> int:
    """Run the main GLFW + OpenGL + slimgui event loop."""
    if glfw_mod is None:  # pragma: no cover
        import glfw as _glfw

        glfw_mod = _glfw
    if imgui_mod is None:  # pragma: no cover
        import slimgui.imgui as _imgui

        imgui_mod = _imgui
    if gl_mod is None:  # pragma: no cover
        from OpenGL import GL as _gl

        gl_mod = _gl
    if renderer_cls is None:  # pragma: no cover
        from slimgui.integrations.glfw import GlfwRenderer as _renderer_cls

        renderer_cls = _renderer_cls

    glfw: Any = glfw_mod
    imgui: Any = imgui_mod
    gl: Any = gl_mod
    renderer_factory: Any = renderer_cls

    if not glfw.init():
        raise RuntimeError("Failed to initialize GLFW")

    glfw.window_hint(glfw.CONTEXT_VERSION_MAJOR, 3)
    glfw.window_hint(glfw.CONTEXT_VERSION_MINOR, 3)
    glfw.window_hint(glfw.OPENGL_PROFILE, glfw.OPENGL_CORE_PROFILE)
    glfw.window_hint(glfw.OPENGL_FORWARD_COMPAT, glfw.TRUE)

    title = "Llama MCP GUI" if not workspace else f"Llama MCP GUI — {workspace}"
    window = glfw.create_window(1280, 800, title, None, None)
    if not window:
        glfw.terminate()
        raise RuntimeError("Failed to create GLFW window")

    glfw.make_context_current(window)
    if hasattr(glfw, "swap_interval"):
        glfw.swap_interval(1)

    ctx = imgui.create_context()
    io = imgui.get_io()
    io.config_flags |= getattr(imgui.ConfigFlags, "NAV_ENABLE_KEYBOARD", 0)
    io.config_flags |= getattr(imgui.ConfigFlags, "DOCKING_ENABLE", 0)

    scale_x, _scale_y = glfw.get_window_content_scale(window)
    prefs = load_ui_preferences()
    loaded_ligatures = prefs.ligatures
    fonts = discover_fonts(ligatures=loaded_ligatures)
    loaded_font_size = prefs.font_size
    loaded_fonts = apply_fonts(imgui, fonts, scale=float(scale_x), base_size=loaded_font_size)
    apply_modern_theme(imgui, accent_rgb=prefs.accent_rgb, scale=float(scale_x))

    impl = renderer_factory(window)
    effective_url = (
        discover_bridge_url(resolve_bridge_workspace(workspace), fallback=bridge_url)
        if bridge_url == "http://127.0.0.1:8080"
        else bridge_url
    )
    poller = BridgeHttpPoller(effective_url)
    poller.poll_once()  # Immediate initial poll before frame 0
    runner = BridgeCommandRunner()
    dashboard_state = DashboardState()
    chat_state = ChatViewState()
    models_state = ModelsViewState()
    config_state = ConfigViewState()
    enterprise_state = EnterpriseViewState()
    settings_state = SettingsViewState(prefs=prefs, fonts=fonts)

    active_view = "Chat"
    poller_enabled = True
    cli_drawer_open = False
    cli_drawer_height = 220.0
    debug_drawer_open = False
    debug_drawer_height = 180.0
    cli_log_cache: dict[str, Any] = {"count": -1, "text": ""}
    stop_event = threading.Event()

    def _poll_worker() -> None:
        while not stop_event.is_set():
            stop_event.wait(max(0.2, poll_interval))
            if not stop_event.is_set() and poller_enabled:
                prev = poller.snapshot()
                curr = poller.poll_once()
                if (prev.live, prev.ready, prev.mode, prev.pid) != (
                    curr.live,
                    curr.ready,
                    curr.mode,
                    curr.pid,
                ):
                    wake_ui(glfw)

    poll_thread = threading.Thread(target=_poll_worker, name="bridge-http-poller", daemon=True)
    poll_thread.start()

    wf = getattr(imgui, "WindowFlags", None)
    host_flags = 0
    if wf is not None:
        for flag_name in (
            "NO_TITLE_BAR",
            "NO_RESIZE",
            "NO_MOVE",
            "NO_COLLAPSE",
            "NO_BRING_TO_FRONT_ON_FOCUS",
            "NO_SCROLLBAR",
            "NO_SCROLL_WITH_MOUSE",
        ):
            host_flags |= getattr(wf, flag_name, 0)

    frames = 0
    last_imgui_clip = ""
    loop_ctrl = IdleLoopController(
        idle_timeout_s=1.0 if max_frames is None else 0.001,
        active_min_interval_s=(1.0 / 60.0) if max_frames is None else 0.0,
    )
    _install_input_burst_callbacks(glfw, window, loop_ctrl)
    try:
        while not glfw.window_should_close(window):
            if max_frames is not None and frames >= max_frames:
                break
            if prefs.font_size != loaded_font_size or prefs.ligatures != loaded_ligatures:
                loaded_font_size = prefs.font_size
                loaded_ligatures = prefs.ligatures
                fonts = discover_fonts(ligatures=loaded_ligatures)
                settings_state.fonts = fonts
                loaded_fonts = apply_fonts(imgui, fonts, scale=float(scale_x), base_size=loaded_font_size)
                if hasattr(impl, "refresh_font_texture"):
                    impl.refresh_font_texture()
            runner_running = bool(getattr(runner, "is_running", lambda: False)())
            streaming = bool(getattr(chat_state, "is_streaming", False))
            file_dialog_open = bool(config_state.browse_thread is not None and config_state.browse_thread.is_alive())
            loop_ctrl.wait_or_poll(
                glfw,
                runner_running=runner_running,
                streaming=streaming,
                file_dialog_open=file_dialog_open,
            )
            impl.new_frame()
            imgui.new_frame()
            delta = getattr(io, "mouse_delta", (0.0, 0.0))
            if (
                (delta[0] != 0.0 or delta[1] != 0.0)
                or float(getattr(io, "mouse_wheel", 0.0)) != 0.0
                or any(getattr(io, "mouse_down", ()))
                or bool(getattr(io, "want_text_input", False))
            ):
                loop_ctrl.trigger_burst()

            win_w, win_h = glfw.get_window_size(window)
            if hasattr(imgui, "set_next_window_pos"):
                imgui.set_next_window_pos((0.0, 0.0))
            if hasattr(imgui, "set_next_window_size"):
                imgui.set_next_window_size((float(win_w), float(win_h)))

            snap = poller.snapshot()
            base_px = FONT_SIZE_PRESETS.get(prefs.font_size_preset, prefs.font_size)
            scaled_size = float(round(base_px * max(1.0, float(scale_x))))
            active_font = (
                loaded_fonts.mono_font
                if prefs.font_choice == "mono" and loaded_fonts.mono_font is not None
                else loaded_fonts.sans_font
            )
            pushed_font = active_font is not None and hasattr(imgui, "push_font")
            if pushed_font:
                imgui.push_font(active_font, scaled_size)

            if imgui.begin("##llama_mcp_host", flags=host_flags):
                max_drawer_h = max(120.0, float(win_h) * 0.6)
                cli_drawer_height = max(80.0, min(cli_drawer_height, max_drawer_h))
                debug_drawer_height = max(80.0, min(debug_drawer_height, max_drawer_h))
                footer_h = (
                    34.0
                    + ((cli_drawer_height + 10.0) if cli_drawer_open else 0.0)
                    + ((debug_drawer_height + 10.0) if (debug and debug_drawer_open) else 0.0)
                )
                # 1. Left Navigation Rail (220px fixed width)
                if imgui.begin_child("nav_rail", size=(220.0, -footer_h), child_flags=imgui.ChildFlags.BORDERS):
                    imgui.text(f"Llama MCP GUI v{__version__}")
                    dot_color = (
                        (0.16, 0.72, 0.45, 1.0)
                        if snap.live and snap.ready
                        else ((0.92, 0.72, 0.18, 1.0) if snap.live else (0.90, 0.28, 0.28, 1.0))
                    )
                    status_label = (
                        f"ONLINE (STDIO pid={snap.pid})"
                        if snap.mode == "stdio" and snap.pid is not None
                        else (
                            "ONLINE (SERVICE)"
                            if snap.mode == "service"
                            else (
                                "ONLINE (STANDBY)"
                                if snap.mode == "standby"
                                else ("ONLINE (HTTP)" if (snap.live and snap.ready) else "OFFLINE")
                            )
                        )
                    )
                    imgui.text_colored(dot_color, f"[{status_label}]")
                    imgui.separator()
                    for view_name in NAV_VIEWS:
                        pill_label = f"> {view_name}" if active_view == view_name else f"  {view_name}"
                        if imgui.button(pill_label):
                            if active_view == "Config" and view_name != "Config" and is_config_dirty(config_state):
                                config_state.pending_nav_view = view_name
                            else:
                                active_view = view_name
                    imgui.separator()
                    imgui.text(f"Preset: {chat_state.preset}")
                    if imgui.button("Install Desktop"):
                        install_desktop_entry()
                    if imgui.button("Uninstall Desktop"):
                        uninstall_desktop_entry()
                    if imgui.button("Quit"):
                        glfw.set_window_should_close(window, True)
                imgui.end_child()

                imgui.same_line()

                # 2. Main Content Canvas
                if imgui.begin_child("main_stage", size=(0.0, -footer_h), child_flags=imgui.ChildFlags.NONE):
                    if active_view == "Chat":
                        render_chat_view(imgui, chat_state)
                    elif active_view == "Dashboard":
                        render_dashboard(imgui, poller, runner, dashboard_state)
                    elif active_view == "Models":
                        render_models_view(imgui, runner, models_state, poller=poller)
                    elif active_view == "Config":
                        render_config_view(imgui, poller, runner, config_state)
                        if config_state.resolved_nav_view is not None:
                            active_view = config_state.resolved_nav_view
                            config_state.resolved_nav_view = None
                    elif active_view == "Enterprise":
                        render_enterprise_view(imgui, poller, runner, enterprise_state)
                    else:
                        render_settings_view(
                            imgui,
                            poller,
                            runner,
                            settings_state,
                            bridge_url=bridge_url,
                            workspace=workspace,
                            poll_interval=poll_interval,
                        )
                imgui.end_child()

                if cli_drawer_open:
                    cli_drawer_height = _render_drawer_splitter(
                        imgui,
                        io,
                        "##cli_splitter",
                        cli_drawer_height,
                        win_w=float(win_w),
                        win_h=float(win_h),
                    )
                    _render_cli_drawer(
                        imgui,
                        runner,
                        mono_font=loaded_fonts.mono_font,
                        font_size=scaled_size,
                        cached_state=cli_log_cache,
                        height=cli_drawer_height,
                        glfw=glfw,
                        window=window,
                    )

                if debug and debug_drawer_open:
                    debug_drawer_height = _render_drawer_splitter(
                        imgui,
                        io,
                        "##debug_splitter",
                        debug_drawer_height,
                        win_w=float(win_w),
                        win_h=float(win_h),
                    )
                    if imgui.begin_child(
                        "debug_drawer",
                        size=(0.0, debug_drawer_height),
                        child_flags=imgui.ChildFlags.BORDERS,
                    ):
                        ws_path, ws_src = resolve_bridge_workspace_with_source(workspace)
                        debug_lines = [
                            f"Loop: {loop_ctrl.status_label(runner_running=runner_running, streaming=streaming, file_dialog_open=file_dialog_open)}",
                            f"Workspace: {ws_path} ({ws_src})  [bridge.ini={(ws_path / 'bridge.ini').is_file()}, models.ini={(ws_path / 'models.ini').is_file()}]",
                            f"Bridge: {effective_url} ({snap.mode})  |  Reason: {snap.ready_reason}  |  PID: {snap.pid}",
                            f"Font: {prefs.font_choice} ({prefs.font_size_preset}, ligatures={prefs.ligatures}, scale={float(scale_x):.2f})",
                            f"UI Font: {fonts.get('ui') or 'ImGui Default'}",
                            f"Mono Font: {fonts.get('mono') or 'ImGui Default'}",
                            f"Nerd Font: {fonts.get('nerd') or 'None'}",
                        ]
                        for bname in (
                            "llama-mcp-bridge",
                            "llama-mcp-config",
                            "llama-mcp-models",
                            "llama-mcp-chat",
                            "llama-mcp-admin",
                            "llama-mcp-ps",
                            "llama-mcp-install",
                        ):
                            try:
                                bpath = str(resolve_bridge_binary(bname, validate_schema=False))
                            except FileNotFoundError:
                                bpath = "missing"
                            debug_lines.append(f"  {bname}: {bpath}")
                        debug_text = "\n".join(debug_lines)
                        imgui.text("Global Debug / Internals")
                        imgui.same_line()
                        if imgui.button("Copy All##debug_copy"):
                            _copy_to_clipboard(imgui, debug_text, glfw=glfw, window=window)
                        imgui.separator()
                        if loaded_fonts.mono_font is not None and hasattr(imgui, "push_font"):
                            imgui.push_font(loaded_fonts.mono_font, scaled_size)
                        ro_flag = getattr(getattr(imgui, "InputTextFlags", None), "READ_ONLY", 0)
                        imgui.input_text_multiline(
                            "##debug_drawer_output",
                            debug_text,
                            size=(-1.0, -1.0),
                            flags=ro_flag,
                        )
                        if loaded_fonts.mono_font is not None and hasattr(imgui, "pop_font"):
                            imgui.pop_font()
                    imgui.end_child()

                # 3. Slim Bottom Status Bar
                imgui.separator()
                cmd_count = len(runner.history())
                if imgui.button(f">_ Terminal ({cmd_count} commands) [Ctrl+`]"):
                    cli_drawer_open = not cli_drawer_open
                if debug:
                    imgui.same_line()
                    if imgui.button("Debug"):
                        debug_drawer_open = not debug_drawer_open
            imgui.end()

            if pushed_font and hasattr(imgui, "pop_font"):
                imgui.pop_font()

            if hasattr(imgui, "get_clipboard_text") and hasattr(glfw, "set_clipboard_string"):
                im_clip = str(imgui.get_clipboard_text() or "")
                if im_clip and im_clip != last_imgui_clip:
                    last_imgui_clip = im_clip
                    glfw.set_clipboard_string(window, im_clip)

            imgui.render()
            fb_w, fb_h = glfw.get_framebuffer_size(window)
            gl.glViewport(0, 0, fb_w, fb_h)
            gl.glClearColor(0.067, 0.075, 0.090, 1.0)
            gl.glClear(gl.GL_COLOR_BUFFER_BIT)
            impl.render(imgui.get_draw_data())
            glfw.swap_buffers(window)
            frames += 1
            if max_frames is not None:
                time.sleep(0.001)
    finally:
        stop_event.set()
        poll_thread.join(timeout=1.0)
        if chat_state.client is not None:
            chat_state.client.close()
        runner.close()
        impl.shutdown()
        imgui.destroy_context(ctx)
        glfw.terminate()

    return 0


def launch_gui(
    *,
    bridge_url: str = "http://127.0.0.1:8080",
    workspace: str | None = None,
    poll_interval: float = 2.0,
    debug: bool = False,
) -> int:
    """Launch the desktop GUI."""
    return run_gui_loop(
        bridge_url=bridge_url,
        workspace=workspace,
        poll_interval=poll_interval,
        debug=debug,
    )
