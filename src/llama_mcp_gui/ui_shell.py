"""Cross-platform slimgui + GLFW + PyOpenGL docking window shell."""

from __future__ import annotations

import threading
import time
from typing import Any

from llama_mcp_gui.bridge_client import BridgeCommandRunner, BridgeHttpPoller
from llama_mcp_gui.desktop_install import install_desktop_entry, uninstall_desktop_entry
from llama_mcp_gui.views.chat_view import ChatViewState, render_chat_view
from llama_mcp_gui.views.config_view import ConfigViewState, render_config_view
from llama_mcp_gui.views.dashboard import DashboardState, render_dashboard
from llama_mcp_gui.views.enterprise_view import EnterpriseViewState, render_enterprise_view
from llama_mcp_gui.views.models_view import ModelsViewState, render_models_view

# Dark-green accent palette (#1E6B47 / #288A5B)
ACCENT_PRIMARY = (0.118, 0.420, 0.278, 1.0)  # #1E6B47
ACCENT_HOVER = (0.157, 0.541, 0.357, 1.0)    # #288A5B
ACCENT_ACTIVE = (0.196, 0.620, 0.420, 1.0)


def apply_dark_green_theme(imgui: Any, scale: float = 1.0) -> None:
    """Apply a clean dark theme with dark-green accent highlights and DPI scaling."""
    imgui.style_colors_dark()
    style = imgui.get_style()
    if scale > 0.0 and scale != 1.0:
        style.scale_all_sizes(scale)
    colors = style.colors
    col_enum = imgui.Col
    for attr, rgba in (
        ("HEADER", ACCENT_PRIMARY),
        ("HEADER_HOVERED", ACCENT_HOVER),
        ("HEADER_ACTIVE", ACCENT_ACTIVE),
        ("BUTTON", ACCENT_PRIMARY),
        ("BUTTON_HOVERED", ACCENT_HOVER),
        ("BUTTON_ACTIVE", ACCENT_ACTIVE),
        ("TAB", ACCENT_PRIMARY),
        ("TAB_HOVERED", ACCENT_HOVER),
        ("TAB_ACTIVE", ACCENT_ACTIVE),
        ("CHECK_MARK", ACCENT_HOVER),
        ("SLIDER_GRAB", ACCENT_PRIMARY),
        ("SLIDER_GRAB_ACTIVE", ACCENT_HOVER),
    ):
        if hasattr(col_enum, attr):
            colors[getattr(col_enum, attr)] = rgba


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

    imgui.create_context()
    io = imgui.get_io()
    io.config_flags |= getattr(imgui.ConfigFlags, "NAV_ENABLE_KEYBOARD", 0)
    io.config_flags |= getattr(imgui.ConfigFlags, "DOCKING_ENABLE", 0)

    scale_x, _scale_y = glfw.get_window_content_scale(window)
    apply_dark_green_theme(imgui, scale=float(scale_x))

    impl = renderer_factory(window)
    poller = BridgeHttpPoller(bridge_url)
    runner = BridgeCommandRunner()
    dashboard_state = DashboardState()
    chat_state = ChatViewState()
    models_state = ModelsViewState()
    config_state = ConfigViewState()
    enterprise_state = EnterpriseViewState()

    active_view = "Dashboard"
    poller_enabled = True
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
                    for view_name in ("Dashboard", "Chat", "Models", "Config", "Enterprise"):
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

            dock_fn = getattr(imgui_mod, "dock_space_over_viewport", None)
            if callable(dock_fn):
                dock_fn()

            if imgui.begin(active_view):
                if active_view == "Dashboard":
                    render_dashboard(imgui, poller, runner, dashboard_state)
                elif active_view == "Chat":
                    render_chat_view(imgui, chat_state)
                elif active_view == "Models":
                    render_models_view(imgui, runner, models_state)
                elif active_view == "Config":
                    render_config_view(imgui, poller, runner, config_state)
                else:
                    render_enterprise_view(imgui, poller, runner, enterprise_state)
            imgui.end()

            imgui.render()
            fb_w, fb_h = glfw.get_framebuffer_size(window)
            gl.glViewport(0, 0, fb_w, fb_h)
            gl.glClearColor(0.08, 0.09, 0.10, 1.0)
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
        imgui.destroy_context()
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
