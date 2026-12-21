"""Unit tests for ui_shell.py and views/dashboard.py using headless stubs."""

from __future__ import annotations

from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from llama_mcp_gui import app
from llama_mcp_gui.bridge_client import BridgeHealthSnapshot, CommandResult
from llama_mcp_gui.theme import apply_modern_theme
from llama_mcp_gui.ui_shell import run_gui_loop
from llama_mcp_gui.views.dashboard import DashboardState, render_dashboard


class _FakeStyle:
    def __init__(self) -> None:
        self.colors: dict[Any, tuple[float, float, float, float]] = {}
        self.scaled: list[float] = []

    def scale_all_sizes(self, scale: float) -> None:
        self.scaled.append(scale)


class _FakeImgui:
    class ConfigFlags:
        NAV_ENABLE_KEYBOARD = 1
        DOCKING_ENABLE = 2

    class ChildFlags:
        NONE = 0
        BORDERS = 1

    class WindowFlags:
        NO_TITLE_BAR = 1
        NO_RESIZE = 2
        NO_MOVE = 4
        NO_COLLAPSE = 8
        NO_BRING_TO_FRONT_ON_FOCUS = 16
        NO_SCROLLBAR = 32
        NO_SCROLL_WITH_MOUSE = 64

    class InputTextFlags:
        READ_ONLY = 1

    class Col:
        HEADER = "HEADER"
        HEADER_HOVERED = "HEADER_HOVERED"
        HEADER_ACTIVE = "HEADER_ACTIVE"
        BUTTON = "BUTTON"
        BUTTON_HOVERED = "BUTTON_HOVERED"
        BUTTON_ACTIVE = "BUTTON_ACTIVE"
        TAB = "TAB"
        TAB_HOVERED = "TAB_HOVERED"
        TAB_ACTIVE = "TAB_ACTIVE"
        CHECK_MARK = "CHECK_MARK"
        SLIDER_GRAB = "SLIDER_GRAB"
        SLIDER_GRAB_ACTIVE = "SLIDER_GRAB_ACTIVE"

    def __init__(self, *, clicked_buttons: set[str] | None = None, clicked_menus: set[str] | None = None) -> None:
        self.style = _FakeStyle()
        self.io = SimpleNamespace(config_flags=0)
        self.texts: list[str] = []
        self.clicked_buttons = clicked_buttons or set()
        self.clicked_menus = clicked_menus or set()

    def style_colors_dark(self) -> None:
        return None

    def get_style(self) -> _FakeStyle:
        return self.style

    def create_context(self) -> object:
        return object()

    def destroy_context(self, _ctx: object) -> None:
        return None

    def get_io(self) -> SimpleNamespace:
        return self.io

    def new_frame(self) -> None:
        return None

    def render(self) -> None:
        return None

    def get_draw_data(self) -> object:
        return object()

    def begin_main_menu_bar(self) -> bool:
        return True

    def end_main_menu_bar(self) -> None:
        return None

    def begin_menu(self, _label: str) -> bool:
        return True

    def end_menu(self) -> None:
        return None

    def menu_item(self, label: str, selected: bool = False) -> tuple[bool, bool]:
        return (label in self.clicked_menus, selected)

    def dock_space_over_viewport(self) -> None:
        return None

    def begin(self, _title: str, flags: int = 0) -> bool:
        self.last_host_flags = flags
        return True

    def set_next_window_pos(self, _pos: tuple[float, float]) -> None:
        return None

    def set_next_window_size(self, _size: tuple[float, float]) -> None:
        return None

    def input_text_multiline(
        self,
        label: str,
        value: str,
        size: tuple[float, float] = (-1.0, -1.0),
        flags: int = 0,
    ) -> tuple[bool, str]:
        assert isinstance(size, tuple) and len(size) == 2
        assert flags == self.InputTextFlags.READ_ONLY
        if not hasattr(self, "multiline_labels"):
            self.multiline_labels: list[str] = []
        self.multiline_labels.append(label)
        self.texts.append(value)
        return (False, value)

    def set_clipboard_text(self, text: str) -> None:
        if not hasattr(self, "clipboard_texts"):
            self.clipboard_texts: list[str] = []
        self.clipboard_texts.append(text)

    def push_font(self, _font: object, _size: float = 0.0) -> None:
        return None

    def pop_font(self) -> None:
        return None

    def checkbox(self, _label: str, value: bool) -> tuple[bool, bool]:
        return (True, not value)

    def end(self) -> None:
        return None

    def text(self, msg: str) -> None:
        self.texts.append(msg)

    def text_colored(self, _rgba: tuple[float, float, float, float], msg: str) -> None:
        self.texts.append(msg)

    def separator(self) -> None:
        return None

    def same_line(self) -> None:
        return None

    def button(self, label: str) -> bool:
        return label in self.clicked_buttons

    def input_text(self, _label: str, value: str, _buf_size: int = 256) -> tuple[bool, str]:
        return (False, value)

    def input_int(self, _label: str, value: int) -> tuple[bool, int]:
        return (False, value)

    def begin_child(
        self,
        _str_id: str,
        size: tuple[float, float] = (0.0, 0.0),
        child_flags: int = 0,
    ) -> bool:
        assert isinstance(size, tuple) and len(size) == 2
        assert isinstance(child_flags, int)
        return True

    def end_child(self) -> None:
        return None


class _FakeGlfw:
    CONTEXT_VERSION_MAJOR = 1
    CONTEXT_VERSION_MINOR = 2
    OPENGL_PROFILE = 3
    OPENGL_CORE_PROFILE = 4
    OPENGL_FORWARD_COMPAT = 5
    TRUE = 1

    def __init__(self, *, init_ok: bool = True, window_ok: bool = True) -> None:
        self.init_ok = init_ok
        self.window_ok = window_ok
        self.terminated = False

    def init(self) -> bool:
        return self.init_ok

    def window_hint(self, _k: int, _v: int) -> None:
        return None

    def create_window(self, _w: int, _h: int, _title: str, _m: Any, _s: Any) -> object | None:
        return object() if self.window_ok else None

    def make_context_current(self, _w: object) -> None:
        return None

    def swap_interval(self, _i: int) -> None:
        return None

    def get_window_content_scale(self, _w: object) -> tuple[float, float]:
        return (1.5, 1.5)

    def window_should_close(self, _w: object) -> bool:
        return False

    def set_window_should_close(self, _w: object, _val: bool) -> None:
        return None

    def poll_events(self) -> None:
        return None

    def get_framebuffer_size(self, _w: object) -> tuple[int, int]:
        return (1280, 800)

    def get_window_size(self, _w: object) -> tuple[int, int]:
        return (1280, 800)

    def swap_buffers(self, _w: object) -> None:
        return None

    def terminate(self) -> None:
        self.terminated = True


class _FakeGl:
    GL_COLOR_BUFFER_BIT = 16384

    def glViewport(self, _x: int, _y: int, _w: int, _h: int) -> None:
        return None

    def glClearColor(self, _r: float, _g: float, _b: float, _a: float) -> None:
        return None

    def glClear(self, _mask: int) -> None:
        return None


class _FakeRenderer:
    def __init__(self, _window: object) -> None:
        self.shutdown_called = False

    def new_frame(self) -> None:
        return None

    def render(self, _draw_data: object) -> None:
        return None

    def shutdown(self) -> None:
        self.shutdown_called = True


def test_apply_dark_green_theme_and_gui_loop_headless() -> None:
    fake_imgui = _FakeImgui()
    apply_modern_theme(fake_imgui, scale=1.5)
    assert fake_imgui.style.scaled == [1.5]
    assert "BUTTON" in fake_imgui.style.colors

    fake_glfw = _FakeGlfw()
    rc = run_gui_loop(
        workspace="/tmp/ws",
        poll_interval=0.1,
        glfw_mod=fake_glfw,
        imgui_mod=fake_imgui,
        gl_mod=_FakeGl(),
        renderer_cls=_FakeRenderer,
        max_frames=2,
    )
    assert rc == 0
    assert fake_glfw.terminated is True


def test_gui_loop_init_and_window_failures() -> None:
    with pytest.raises(RuntimeError, match="Failed to initialize GLFW"):
        run_gui_loop(glfw_mod=_FakeGlfw(init_ok=False), imgui_mod=_FakeImgui(), gl_mod=_FakeGl(), renderer_cls=_FakeRenderer)

    bad_win_glfw = _FakeGlfw(window_ok=False)
    with pytest.raises(RuntimeError, match="Failed to create GLFW window"):
        run_gui_loop(glfw_mod=bad_win_glfw, imgui_mod=_FakeImgui(), gl_mod=_FakeGl(), renderer_cls=_FakeRenderer)
    assert bad_win_glfw.terminated is True


def test_dashboard_renders_ready_standby_offline_and_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakePoller:
        def __init__(self, snap: BridgeHealthSnapshot) -> None:
            self._snap = snap
            self.polled = 0

        def snapshot(self) -> BridgeHealthSnapshot:
            return self._snap

        def poll_once(self) -> BridgeHealthSnapshot:
            self.polled += 1
            return self._snap

    class _FakeRunner:
        def __init__(self) -> None:
            self.calls: list[tuple[str, list[str]]] = []

        def run_async(self, binary: str, args: list[str]) -> Future[CommandResult]:
            self.calls.append((binary, args))
            fut: Future[CommandResult] = Future()
            fut.set_result(CommandResult(ok=True, exit_code=0, stdout_json={"ok": True}, stderr="", duration_ms=1.0))
            return fut

    runner: Any = _FakeRunner()
    state = DashboardState()

    # READY
    desktop_installed: list[bool] = []
    monkeypatch.setattr(
        "llama_mcp_gui.views.dashboard.install_desktop_entry",
        lambda: desktop_installed.append(True) or {"platform": "linux"},
    )
    im_ready = _FakeImgui(clicked_buttons={"Refresh Health", "Warmup Model", "Install Desktop Entry"})
    poller_ready: Any = _FakePoller(
        BridgeHealthSnapshot(
            live=True,
            ready=True,
            ready_reason="ok",
            chain_head_info={"seq": "1"},
            integrity_mode="chained",
            tenant_metrics={"llama_mcp_tenant_active_requests:default": 1.0},
            presets={"embed": "loaded", "coder": "sleeping"},
        )
    )
    render_dashboard(im_ready, poller_ready, runner, state)
    assert any("STATUS: READY" in t for t in im_ready.texts)
    assert any("[embed] embed: loaded" in t for t in im_ready.texts)
    assert desktop_installed == [True]
    assert poller_ready.polled == 1
    assert runner.calls[0][0] == "llama-mcp-bridge"

    # Second render picks up completed future
    render_dashboard(im_ready, poller_ready, runner, state)
    assert state.last_result is not None and state.last_result.ok

    # STANDBY
    im_standby = _FakeImgui()
    poller_standby: Any = _FakePoller(BridgeHealthSnapshot(live=True, ready=False, ready_reason="STANDBY"))
    render_dashboard(im_standby, poller_standby, runner, state)
    assert any("STATUS: STANDBY" in t for t in im_standby.texts)

    # OFFLINE
    im_offline = _FakeImgui()
    poller_offline: Any = _FakePoller(BridgeHealthSnapshot(live=False, ready=False, ready_reason="unreachable", error="conn refused"))
    render_dashboard(im_offline, poller_offline, runner, state)
    assert any("STATUS: OFFLINE" in t for t in im_offline.texts)


def test_app_main_passes_gui_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[dict[str, object]] = []
    monkeypatch.setattr("llama_mcp_gui.ui_shell.launch_gui", lambda **kw: captured.append(kw) or 0)
    rc = app.main(["--no-register-desktop", "--bridge-url", "http://127.0.0.1:9999", "--workspace", "/tmp/w", "--poll-interval", "5.0"])
    assert rc == 0
    assert captured == [{"bridge_url": "http://127.0.0.1:9999", "workspace": "/tmp/w", "poll_interval": 5.0, "debug": False}]


def test_gui_loop_menu_actions_and_placeholder_view(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("llama_mcp_gui.ui_shell.install_desktop_entry", lambda: {"action": "install"})
    monkeypatch.setattr("llama_mcp_gui.ui_shell.uninstall_desktop_entry", lambda: {"action": "uninstall"})

    fake_imgui = _FakeImgui(clicked_buttons={"  Chat", "Install Desktop", "Uninstall Desktop", "Quit"})
    fake_glfw = _FakeGlfw()
    rc = run_gui_loop(
        poll_interval=0.05,
        glfw_mod=fake_glfw,
        imgui_mod=fake_imgui,
        gl_mod=_FakeGl(),
        renderer_cls=_FakeRenderer,
        max_frames=2,
    )
    assert rc == 0
    assert any("Interactive Chat" in t for t in fake_imgui.texts)


def test_gui_loop_cli_drawer_toggle_and_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    fake_imgui = _FakeImgui(
        clicked_buttons={">_ Terminal (0 commands) [Ctrl+`]", "Debug", "  Settings"},
    )
    fake_glfw = _FakeGlfw()
    rc = run_gui_loop(
        poll_interval=0.05,
        debug=True,
        glfw_mod=fake_glfw,
        imgui_mod=fake_imgui,
        gl_mod=_FakeGl(),
        renderer_cls=_FakeRenderer,
        max_frames=2,
    )
    assert rc == 0
    assert any("Appearance & Colour Theme" in t for t in fake_imgui.texts)


def test_cli_drawer_and_font_loading(tmp_path: Path) -> None:
    from llama_mcp_gui.bridge_client import BridgeCommandRunner, CommandLogEntry
    from llama_mcp_gui.ui_shell import _render_cli_drawer, apply_fonts

    font_file = tmp_path / "Inter-Regular.ttf"
    font_file.write_text("", encoding="utf-8")
    added: list[tuple[str, float]] = []
    io = SimpleNamespace(fonts=SimpleNamespace(add_font_from_file_ttf=lambda p, s: added.append((p, s))))
    im_fonts = SimpleNamespace(get_io=lambda: io)
    apply_fonts(im_fonts, {"ui": font_file, "mono": None}, scale=1.5, base_size=18.0)
    assert added == [(str(font_file), 27.0)]

    runner = BridgeCommandRunner()
    runner._history.append(
        CommandLogEntry(
            command=["llama-mcp-models", "list"],
            exit_code=0,
            duration_ms=12.3,
            stdout='{"models": []}',
            stderr="",
            timestamp=1.0,
        )
    )
    runner._history.append(
        CommandLogEntry(
            command=["llama-mcp-config", "validate"],
            exit_code=1,
            duration_ms=4.5,
            stdout="",
            stderr="invalid ini",
            timestamp=2.0,
        )
    )
    im = _FakeImgui(clicked_buttons={"Copy All##cli_copy", "Clear"})
    _render_cli_drawer(im, runner, mono_font=object())
    runner.close()
    assert any("llama-mcp-models list" in t for t in im.texts)
    assert any("invalid ini" in t for t in im.texts)
    assert any("llama-mcp-models list" in t for t in im.clipboard_texts)


def test_apply_fonts_memory_ttf_and_merge_mode(tmp_path: Path) -> None:
    from llama_mcp_gui.ui_shell import apply_fonts

    ui_ttf = tmp_path / "ui.ttf"
    mono_ttf = tmp_path / "mono.ttf"
    ui_ttf.write_bytes(b"ui-font")
    mono_ttf.write_bytes(b"mono-font")

    calls: list[tuple[bytes, float, object | None]] = []

    class _FontCfg:
        merge_mode = False

    class _Atlas:
        def add_font_from_memory_ttf(self, data: bytes, px: float, cfg: object | None = None) -> object:
            calls.append((data, px, cfg))
            return object()

    io = SimpleNamespace(fonts=_Atlas(), font_default=None)
    im = SimpleNamespace(get_io=lambda: io, FontConfig=_FontCfg)
    loaded = apply_fonts(im, {"ui": ui_ttf, "mono": mono_ttf, "nerd": mono_ttf}, scale=1.0)
    assert loaded.sans_font is not None
    assert loaded.mono_font is not None
    assert io.font_default is loaded.sans_font
    assert len(calls) == 3
    assert getattr(calls[1][2], "merge_mode", False) is True


def test_idle_loop_controller_and_wake_ui() -> None:
    from llama_mcp_gui.app import IdleLoopController, wake_ui

    calls: list[str] = []

    class _GlfwStub:
        def poll_events(self) -> None:
            calls.append("poll")

        def wait_events_timeout(self, timeout: float) -> None:
            calls.append(f"wait:{timeout}")

        def post_empty_event(self) -> None:
            calls.append("wake")

    ctrl = IdleLoopController(idle_timeout_s=1.0, burst_frames=4)
    glfw_stub = _GlfwStub()

    # 4 burst frames use poll_events()
    for _ in range(4):
        assert ctrl.wait_or_poll(glfw_stub) is True
    assert calls == ["poll", "poll", "poll", "poll"]
    assert ctrl.burst_frames_remaining == 0

    # Repeated 0.000s early returns from wait_events_timeout() with no input do NOT reset burst
    fake_now = [100.0]
    slept: list[float] = []

    def _advancing_monotonic() -> float:
        return fake_now[0]

    def _fake_sleep(secs: float) -> None:
        slept.append(secs)
        fake_now[0] += secs

    import llama_mcp_gui.app as app_mod

    orig_monotonic = app_mod.time.monotonic
    orig_sleep = app_mod.time.sleep
    try:
        app_mod.time.monotonic = _advancing_monotonic  # type: ignore[assignment]  # -- deterministic clock in unit test
        app_mod.time.sleep = _fake_sleep  # type: ignore[assignment]  # -- deterministic sleep in unit test
        ctrl.last_frame_ts = fake_now[0]
        ctrl.burst_frames_remaining = 0

        # Idle with no input sleeps in short 0.016s slices up to 1.0s, burst stays 0, rate stays ~1 Hz
        assert ctrl.wait_or_poll(glfw_stub) is False
        assert ctrl.burst_frames_remaining == 0
        assert len(slept) > 1
        assert sum(slept) == pytest.approx(1.0)
        assert max(slept) <= ctrl.idle_slice_s + 1e-9
        label_1 = ctrl.status_label()
        assert "IDLE (<=1 Hz)" in label_1
        assert ctrl.displayed_fps == pytest.approx(1.0)
        assert ctrl.displayed_interval_ms == pytest.approx(1000.0)

        # Calling trigger_burst() mid-idle breaks out on the next short slice instead of stalling 1.0s
        slept.clear()
        poll_count = [0]

        class _InputWakeGlfw:
            def poll_events(self) -> None:
                poll_count[0] += 1
                if poll_count[0] == 2:
                    ctrl.trigger_burst()

        assert ctrl.wait_or_poll(_InputWakeGlfw()) is True
        assert ctrl.burst_frames_remaining == 4
        assert sum(slept) == pytest.approx(ctrl.idle_slice_s)

        # Active burst frame faster than 60 Hz sleeps the remainder of active_min_interval_s
        slept.clear()
        fake_now[0] += 0.002
        assert ctrl.wait_or_poll(glfw_stub) is True
        assert slept == [pytest.approx(ctrl.active_min_interval_s - 0.002)]
        assert ctrl.last_interval_s == pytest.approx(ctrl.active_min_interval_s)

        # Throttled refresh <= 30 FPS: within 2.5s keeps previous displayed_fps and displayed_interval_ms
        ctrl.last_interval_s = 0.5  # 2.0 Hz (500ms)
        fake_now[0] += 1.0
        prev_fps = ctrl.displayed_fps
        prev_ms = ctrl.displayed_interval_ms
        ctrl.status_label()
        assert ctrl.displayed_fps == prev_fps
        assert ctrl.displayed_interval_ms == prev_ms

        # After >= 2.5s, displayed_fps and displayed_interval_ms refresh to 2.0 Hz / 500.0ms
        fake_now[0] += 2.0
        ctrl.status_label()
        assert ctrl.displayed_fps == 2.0
        assert ctrl.displayed_interval_ms == 500.0

        # Instant update when raw FPS > 30.0
        ctrl.last_interval_s = 1.0 / 60.0
        fake_now[0] += 0.1
        ctrl.status_label()
        assert ctrl.displayed_fps == pytest.approx(60.0)
        assert ctrl.displayed_interval_ms == pytest.approx(1000.0 / 60.0)
    finally:
        app_mod.time.monotonic = orig_monotonic
        app_mod.time.sleep = orig_sleep

    # Stays active while runner_running or streaming
    ctrl.burst_frames_remaining = 0
    ctrl.last_was_active = False
    assert ctrl.is_active(runner_running=True) is True
    assert ctrl.is_active(streaming=True) is True
    assert "IDLE (<=1 Hz)" in ctrl.status_label()

    # wake_ui posts empty event and handles RuntimeError safely
    wake_ui(glfw_stub)
    assert calls[-1] == "wake"

    class _BrokenGlfw:
        def post_empty_event(self) -> None:
            raise RuntimeError("not initialized")

    wake_ui(_BrokenGlfw())


def test_debug_drawer_splitter_clamps_height() -> None:
    child_sizes: list[tuple[str, tuple[float, float]]] = []

    class _SplitterImgui(_FakeImgui):
        def __init__(self, delta_y: float) -> None:
            super().__init__(clicked_buttons={"Debug", "Copy All##debug_copy"})
            self.io.mouse_delta = (0.0, delta_y)
            self._last_invisible = False

        def invisible_button(self, label: str, size: tuple[float, float]) -> bool:
            assert size[0] > 0.0 and size[1] > 0.0
            self._last_invisible = label == "##debug_splitter"
            return False

        def is_item_active(self) -> bool:
            return self._last_invisible

        def begin_child(self, name: str, size: tuple[float, float] = (0.0, 0.0), **_kw: Any) -> bool:
            child_sizes.append((name, size))
            return super().begin_child(name, size=size, **_kw)

    # Dragging way up clamps at 60% of window height (800 * 0.6 = 480.0)
    run_gui_loop(
        debug=True,
        poll_interval=10.0,
        glfw_mod=_FakeGlfw(),
        imgui_mod=_SplitterImgui(delta_y=-9999.0),
        gl_mod=_FakeGl(),
        renderer_cls=_FakeRenderer,
        max_frames=2,
    )
    debug_heights = [sz[1] for name, sz in child_sizes if name == "debug_drawer"]
    assert debug_heights
    assert debug_heights[-1] == 480.0

    # Dragging way down clamps at minimum 80.0
    child_sizes.clear()
    im_down = _SplitterImgui(delta_y=9999.0)
    os_clipboard: list[str] = []

    class _ClipboardGlfw(_FakeGlfw):
        def set_clipboard_string(self, _win: object, text: str) -> None:
            os_clipboard.append(text)

    run_gui_loop(
        debug=True,
        poll_interval=10.0,
        glfw_mod=_ClipboardGlfw(),
        imgui_mod=im_down,
        gl_mod=_FakeGl(),
        renderer_cls=_FakeRenderer,
        max_frames=2,
    )
    debug_heights = [sz[1] for name, sz in child_sizes if name == "debug_drawer"]
    assert debug_heights
    assert debug_heights[-1] == 80.0
    assert "##debug_drawer_output" in im_down.multiline_labels
    assert any("Bridge: " in t for t in im_down.texts)
    assert any("Bridge: " in t for t in im_down.clipboard_texts)
    assert any("Bridge: " in t for t in os_clipboard)

    # Without debug drawer open, Bridge: status line is not rendered in the bottom-left bar
    im_no_debug = _FakeImgui()
    run_gui_loop(
        debug=False,
        poll_interval=10.0,
        glfw_mod=_FakeGlfw(),
        imgui_mod=im_no_debug,
        gl_mod=_FakeGl(),
        renderer_cls=_FakeRenderer,
        max_frames=1,
    )
    assert not any(t.startswith("Bridge: ") for t in im_no_debug.texts)

    # _install_input_burst_callbacks chains previous GLFW callbacks and triggers burst
    from llama_mcp_gui.app import IdleLoopController
    from llama_mcp_gui.ui_shell import _install_input_burst_callbacks

    prev_called: list[tuple[object, ...]] = []
    installed: dict[str, Any] = {}

    class _CallbackGlfw:
        def set_key_callback(self, _win: object, cb: Any) -> Any:
            installed["key"] = cb
            return lambda *a: prev_called.append(a)

    ctrl = IdleLoopController(burst_frames=4, burst_frames_remaining=0)
    _install_input_burst_callbacks(_CallbackGlfw(), object(), ctrl)
    installed["key"]("w", 65, 0, 1, 0)
    assert ctrl.burst_frames_remaining == 4
    assert prev_called == [("w", 65, 0, 1, 0)]
