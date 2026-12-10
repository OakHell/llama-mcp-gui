"""Modern LM Studio / DeepSeek Harness docking workspace shell."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from llama_mcp_gui.bridge_client import BridgeCommandRunner, BridgeHttpPoller
from llama_mcp_gui.desktop_install import install_desktop_entry, uninstall_desktop_entry
from llama_mcp_gui.theme import (
    apply_modern_theme,
    discover_fonts,
    load_ui_preferences,
)
from llama_mcp_gui.views.chat_view import ChatViewState, render_chat_view
from llama_mcp_gui.views.dashboard import DashboardState, render_dashboard
from llama_mcp_gui.views.enterprise_view import EnterpriseViewState, render_enterprise_view
from llama_mcp_gui.views.models_view import ModelsViewState, render_models_view
from llama_mcp_gui.views.settings_view import SettingsViewState, render_settings_view

NAV_VIEWS = ("Chat", "Dashboard", "Models", "Enterprise", "Settings")


def _load_fonts_into_io(io: Any, fonts: dict[str, Any], scale: float) -> None:
    font_atlas = getattr(io, "fonts", None)
    if font_atlas is None or not hasattr(font_atlas, "add_font_from_file_ttf"):
        return
    ui_font = fonts.get("ui")
    if ui_font is not None:
        font_atlas.add_font_from_file_ttf(str(ui_font), 15.0 * max(1.0, scale))


def _render_cli_drawer(imgui: Any, runner: BridgeCommandRunner) -> None:
    if imgui.begin_child("cli_terminal_drawer", size=(0.0, 160.0), child_flags=imgui.ChildFlags.BORDERS):
        imgui.text("CLI Terminal Drawer (llama-mcp-* command log)")
        imgui.separator()
        entries = runner.history(limit=25)
        if not entries:
            imgui.text("No commands executed yet.")
        else:
            for entry in entries:
                cmd_str = " ".join(entry.command)
                imgui.text(f"$ {cmd_str}  -> exit={entry.exit_code} ({entry.duration_ms:.1f}ms)")
                if entry.stderr.strip():
                    imgui.text_colored((0.90, 0.35, 0.35, 1.0), entry.stderr.strip())
                elif entry.stdout.strip():
                    imgui.text(entry.stdout.strip()[:240])
    imgui.end_child()


def run_gui_loop(
    *,
    bridge_url: str = "http://127.0.0.1:8080",
    workspace: str | None = None,
    poll_interval: float = 2.0,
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
        logging.getLogger("OpenGL.arrays.numpymodule").setLevel(logging.CRITICAL)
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
    glfw.swap_interval(1)

    ctx = imgui.create_context()
    io = imgui.get_io()
    io.config_flags |= getattr(imgui.ConfigFlags, "NAV_ENABLE_KEYBOARD", 0)
    io.config_flags |= getattr(imgui.ConfigFlags, "DOCKING_ENABLE", 0)

    scale_x, _scale_y = glfw.get_window_content_scale(window)
    prefs = load_ui_preferences()
    fonts = discover_fonts()
    _load_fonts_into_io(io, fonts, float(scale_x))
    apply_modern_theme(imgui, accent_rgb=prefs.accent_rgb, scale=float(scale_x))

    impl = renderer_factory(window)
    poller = BridgeHttpPoller(bridge_url)
    runner = BridgeCommandRunner()
    dashboard_state = DashboardState()
    chat_state = ChatViewState()
    models_state = ModelsViewState()
    enterprise_state = EnterpriseViewState()
    settings_state = SettingsViewState(prefs=prefs, fonts=fonts)

    active_view = "Chat"
    poller_enabled = True
    cli_drawer_open = False
    stop_event = threading.Event()

    def _poll_worker() -> None:
        while not stop_event.is_set():
            if poller_enabled:
                poller.poll_once()
            stop_event.wait(max(0.2, poll_interval))

    poll_thread = threading.Thread(target=_poll_worker, name="bridge-http-poller", daemon=True)
    poll_thread.start()

    frames = 0
    try:
        while not glfw.window_should_close(window):
            if max_frames is not None and frames >= max_frames:
                break
            glfw.poll_events()
            impl.new_frame()
            imgui.new_frame()

            if imgui.begin_main_menu_bar():
                if imgui.begin_menu("File"):
                    if imgui.menu_item("Install Desktop Launcher")[0]:
                        install_desktop_entry()
                    if imgui.menu_item("Uninstall Desktop Launcher")[0]:
                        uninstall_desktop_entry()
                    imgui.separator()
                    if imgui.menu_item("Quit")[0]:
                        glfw.set_window_should_close(window, True)
                    imgui.end_menu()

                if imgui.begin_menu("View"):
                    for view_name in NAV_VIEWS:
                        if imgui.menu_item(view_name, selected=(active_view == view_name))[0]:
                            active_view = view_name
                    imgui.end_menu()

                if imgui.begin_menu("Bridge"):
                    if imgui.menu_item("Refresh Now")[0]:
                        poller.poll_once()
                    label = "Stop Poller" if poller_enabled else "Start Poller"
                    if imgui.menu_item(label)[0]:
                        poller_enabled = not poller_enabled
                    imgui.end_menu()

                imgui.end_main_menu_bar()

            dock_fn = getattr(imgui, "dock_space_over_viewport", None)
            if callable(dock_fn):
                dock_fn()

            snap = poller.snapshot()

            if imgui.begin("Llama MCP Workspace"):
                # Left navigation rail
                if imgui.begin_child(
                    "nav_rail",
                    size=(200.0, -32.0 if not cli_drawer_open else -200.0),
                    child_flags=imgui.ChildFlags.BORDERS,
                ):
                    dot_color = (
                        (0.16, 0.72, 0.45, 1.0)
                        if snap.live and snap.ready
                        else ((0.92, 0.72, 0.18, 1.0) if snap.live else (0.90, 0.28, 0.28, 1.0))
                    )
                    status_label = "READY" if (snap.live and snap.ready) else ("STANDBY" if snap.live else "OFFLINE")
                    imgui.text_colored(dot_color, f"● Bridge: {status_label}")
                    imgui.text(f"Preset: {chat_state.preset}")
                    imgui.separator()
                    for view_name in NAV_VIEWS:
                        pill_label = f"> {view_name}" if active_view == view_name else f"  {view_name}"
                        if imgui.button(pill_label):
                            active_view = view_name
                imgui.end_child()

                imgui.same_line()

                # Main stage
                if imgui.begin_child(
                    "main_stage",
                    size=(0.0, -32.0 if not cli_drawer_open else -200.0),
                    child_flags=imgui.ChildFlags.NONE,
                ):
                    if active_view == "Chat":
                        render_chat_view(imgui, chat_state)
                    elif active_view == "Dashboard":
                        render_dashboard(imgui, poller, runner, dashboard_state)
                    elif active_view == "Models":
                        render_models_view(imgui, runner, models_state)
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
                    _render_cli_drawer(imgui, runner)

                # Slim bottom status bar
                imgui.separator()
                imgui.text(f"Bridge: {bridge_url} ({snap.ready_reason})")
                imgui.same_line()
                cmd_count = len(runner.history())
                if imgui.button(f">_ Terminal ({cmd_count} commands) [Ctrl+`]"):
                    cli_drawer_open = not cli_drawer_open
            imgui.end()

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
) -> int:
    """Launch the desktop GUI."""
    return run_gui_loop(
        bridge_url=bridge_url,
        workspace=workspace,
        poll_interval=poll_interval,
    )
