"""Unit tests for chat_view, models_view, config_view, and enterprise_view."""

from __future__ import annotations

import sys
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from llama_mcp_gui.bridge_client import BridgeHealthSnapshot, CommandResult
from llama_mcp_gui.views.chat_view import ChatViewState, render_chat_view
from llama_mcp_gui.views.config_view import ConfigViewState, render_config_view
from llama_mcp_gui.views.enterprise_view import EnterpriseViewState, render_enterprise_view
from llama_mcp_gui.views.models_view import ModelsViewState, render_models_view


class _StubImgui:
    class ChildFlags:
        NONE = 0
        BORDERS = 1

    def __init__(
        self,
        *,
        clicked_buttons: set[str] | None = None,
        text_overrides: dict[str, str] | None = None,
        int_overrides: dict[str, int] | None = None,
    ) -> None:
        self.texts: list[str] = []
        self.clicked_buttons = clicked_buttons or set()
        self.text_overrides = text_overrides or {}
        self.int_overrides = int_overrides or {}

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

    def input_text(self, label: str, value: str, flags: int = 0) -> tuple[bool, str]:
        assert flags == 0, f"Unexpected InputTextFlags {flags!r} for {label!r}"
        if label in self.text_overrides:
            return (True, self.text_overrides[label])
        return (False, value)

    def input_int(self, label: str, value: int) -> tuple[bool, int]:
        if label in self.int_overrides:
            return (True, self.int_overrides[label])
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

    def get_content_region_avail(self) -> tuple[float, float]:
        return (900.0, 600.0)

    def push_item_width(self, _w: float) -> None:
        return None

    def pop_item_width(self) -> None:
        return None

    def begin_combo(self, _label: str, _preview: str) -> bool:
        return True

    def end_combo(self) -> None:
        return None

    def selectable(self, label: str, selected: bool = False) -> tuple[bool, bool]:
        return (label == self.text_overrides.get("Preset"), selected)

    def set_scroll_here_y(self, _center_y_ratio: float = 0.5) -> None:
        return None

    def is_item_hovered(self) -> bool:
        return False


class _FakeIpcClient:
    def __init__(self, events: list[dict[str, Any]] | None = None) -> None:
        self.sent_prompts: list[tuple[str, list[str] | None]] = []
        self.presets: list[str] = []
        self.ctx_sizes: list[int] = []
        self.closed = False
        self._events = list(events or [])

    def poll_events(self) -> list[dict[str, Any]]:
        out = list(self._events)
        self._events.clear()
        return out

    def send_prompt(self, text: str, *, files: list[str] | None = None) -> None:
        self.sent_prompts.append((text, files))

    def set_preset(self, preset: str) -> None:
        self.presets.append(preset)

    def set_ctx(self, ctx_size: int) -> None:
        self.ctx_sizes.append(ctx_size)

    def close(self) -> None:
        self.closed = True


class _FakeRunner:
    def __init__(self, *, ok: bool = True, stderr: str = "") -> None:
        self.calls: list[tuple[str, list[str]]] = []
        self._ok = ok
        self._stderr = stderr

    def run_async(self, binary: str, args: list[str]) -> Future[CommandResult]:
        self.calls.append((binary, args))
        fut: Future[CommandResult] = Future()
        fut.set_result(
            CommandResult(
                ok=self._ok,
                exit_code=0 if self._ok else 1,
                stdout_json={"status": "ok"} if self._ok else None,
                stderr=self._stderr,
                duration_ms=2.0,
            )
        )
        return fut


class _FakePoller:
    def __init__(self, snap: BridgeHealthSnapshot) -> None:
        self._snap = snap

    def snapshot(self) -> BridgeHealthSnapshot:
        return self._snap


def test_chat_view_session_and_prompt_flow() -> None:
    state = ChatViewState()
    fake_client: Any = _FakeIpcClient(
        events=[
            {"type": "reply", "text": "hi there"},
            {"type": "parse_error", "error": "bad json"},
        ]
    )

    # Start session
    im_start = _StubImgui(clicked_buttons={"Start Session"})
    render_chat_view(im_start, state, client_factory=lambda: fake_client)
    assert state.client is fake_client

    # Send prompt + update preset/ctx/@file
    im_send = _StubImgui(
        clicked_buttons={"Send"},
        text_overrides={"Preset": "reasoner", "@file": "a.py", "##prompt_input": "explain"},
        int_overrides={"/ctx": 4096},
    )
    render_chat_view(im_send, state)
    assert fake_client.presets == ["reasoner"]
    assert fake_client.ctx_sizes == [4096]
    assert fake_client.sent_prompts == [("explain", ["a.py"])]
    assert any("bad json" in t for t in im_send.texts)

    # Stop session
    im_stop = _StubImgui(clicked_buttons={"Stop Session"})
    render_chat_view(im_stop, state)
    assert fake_client.closed is True
    assert state.client is None


def test_models_view_actions() -> None:
    runner: Any = _FakeRunner()
    state = ModelsViewState()

    im1 = _StubImgui(clicked_buttons={"Refresh Inventory"})
    render_models_view(im1, runner, state)
    assert runner.calls == [("llama-mcp-models", ["list", "--json", "--no-prompt"])]

    im2 = _StubImgui(clicked_buttons={"Run Hardware Profiler"})
    poller: Any = _FakePoller(
        BridgeHealthSnapshot(
            live=True,
            ready=False,
            ready_reason="standby",
            mode="standby",
            presets={"embed": "loaded", "coder": "sleeping"},
        )
    )
    render_models_view(im2, runner, state, poller=poller)
    assert runner.calls[-1] == ("llama-mcp-install", ["--profile", "--json", "--no-prompt"])
    assert any("[embed] embed: loaded" in t for t in im2.texts)
    assert any("coder: sleeping" in t for t in im2.texts)


def test_config_view_lock_and_actions() -> None:
    runner: Any = _FakeRunner()
    poller: Any = _FakePoller(BridgeHealthSnapshot(live=True, ready=True, ready_reason="ok", integrity_mode="chained"))
    state = ConfigViewState()

    im = _StubImgui(clicked_buttons={"Reload"})
    render_config_view(im, poller, runner, state)
    assert any("READ-ONLY LOCK" in t for t in im.texts)
    assert runner.calls[0][0] == "llama-mcp-config"
    assert runner.calls[0][1][:3] == ["--log-format", "json", "check"]
    assert runner.calls[0][1][3].endswith("bridge.ini")

    render_config_view(_StubImgui(), poller, runner, state)
    assert state.last_result is not None


def test_enterprise_view_standby_and_actions() -> None:
    runner: Any = _FakeRunner(ok=False, stderr="chain mismatch")
    poller: Any = _FakePoller(
        BridgeHealthSnapshot(
            live=True,
            ready=False,
            ready_reason="STANDBY",
            integrity_mode="chained",
            chain_head_info={"seq": "7"},
            tenant_metrics={"llama_mcp_tenant_active_requests:acme": 2.0},
        )
    )
    state = EnterpriseViewState()

    im = _StubImgui(clicked_buttons={"Verify Audit Chain"})
    render_enterprise_view(im, poller, runner, state)
    assert any("QUARANTINE / STANDBY" in t for t in im.texts)
    assert runner.calls == [("llama-mcp-admin", ["verify-chain"])]

    im2 = _StubImgui()
    render_enterprise_view(im2, poller, runner, state)
    assert any("chain mismatch" in t for t in im2.texts)


def test_views_additional_buttons_and_error_states() -> None:
    # chat_view: send without session + start failure + eof
    chat_state = ChatViewState(prompt_input="hi")
    im_no_sess = _StubImgui(clicked_buttons={"Send"})
    render_chat_view(im_no_sess, chat_state)
    assert chat_state.last_error == "Start a chat session first."

    def _fail_factory() -> Any:
        raise FileNotFoundError("no llama-mcp-chat")

    im_fail = _StubImgui(clicked_buttons={"Start Session"})
    render_chat_view(im_fail, chat_state, client_factory=_fail_factory)
    assert any("no llama-mcp-chat" in t for t in im_fail.texts)

    eof_client: Any = _FakeIpcClient(events=[{"type": "eof"}])
    chat_state.client = eof_client
    render_chat_view(_StubImgui(), chat_state)
    assert chat_state.client is None

    # models_view: empty state, Import Ollama, Import LM Studio, result rendering
    m_state = ModelsViewState()
    m_runner: Any = _FakeRunner()
    im_empty = _StubImgui()
    render_models_view(im_empty, m_runner, m_state)
    assert any("Refresh Inventory" in t for t in im_empty.texts)

    render_models_view(_StubImgui(clicked_buttons={"Import Ollama"}), m_runner, m_state)
    render_models_view(_StubImgui(clicked_buttons={"Import LM Studio"}), m_runner, m_state)
    im_res = _StubImgui()
    render_models_view(im_res, m_runner, m_state)
    assert any("status" in t for t in im_res.texts)

    # config_view: empty state + Validate Config + stderr
    c_state = ConfigViewState()
    c_runner: Any = _FakeRunner(ok=False, stderr="bad ini")
    c_poller: Any = _FakePoller(BridgeHealthSnapshot(live=True, ready=True, ready_reason="ok"))
    render_config_view(_StubImgui(), c_poller, c_runner, c_state)
    render_config_view(_StubImgui(clicked_buttons={"Reload"}), c_poller, c_runner, c_state)
    im_c_err = _StubImgui()
    render_config_view(im_c_err, c_poller, c_runner, c_state)
    assert any("bad ini" in t for t in im_c_err.texts)

    # enterprise_view: Audit Rewind + stdout_json
    e_state = EnterpriseViewState()
    e_runner: Any = _FakeRunner(ok=True)
    render_enterprise_view(_StubImgui(clicked_buttons={"Audit Rewind"}), c_poller, e_runner, e_state)
    im_e_ok = _StubImgui()
    render_enterprise_view(im_e_ok, c_poller, e_runner, e_state)
    assert any("status" in t for t in im_e_ok.texts)


def test_settings_view_accent_hex_and_desktop_buttons(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from pathlib import Path as _Path

    from llama_mcp_gui.theme import UiPreferences
    from llama_mcp_gui.views.settings_view import SettingsViewState, render_settings_view

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(_Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr("llama_mcp_gui.views.settings_view.install_desktop_entry", lambda: {"platform": "linux"})
    monkeypatch.setattr("llama_mcp_gui.views.settings_view.uninstall_desktop_entry", lambda: {"platform": "linux"})

    class _SettingsImgui(_StubImgui):
        class StyleVar:
            FRAME_BORDER_SIZE = "FRAME_BORDER_SIZE"

        class Col:
            WINDOW_BG = "WINDOW_BG"
            BUTTON = "BUTTON"
            TAB_ACTIVE = "TAB_ACTIVE"
            BORDER = "BORDER"

        def __init__(self, **kw: Any) -> None:
            super().__init__(**kw)
            self._style = type("S", (), {"colors": {}, "window_rounding": 0.0})()

        def push_style_var(self, _var: object, _val: float) -> None:
            return None

        def pop_style_var(self, _count: int = 1) -> None:
            return None

        def push_style_color(self, _col: object, _rgba: tuple[float, float, float, float]) -> None:
            return None

        def pop_style_color(self, _count: int = 1) -> None:
            return None

        def checkbox(self, _label: str, value: bool) -> tuple[bool, bool]:
            return (True, not value)

        def style_colors_dark(self) -> None:
            return None

        def get_style(self) -> Any:
            return self._style

    runner: Any = _FakeRunner()
    poller: Any = _FakePoller(BridgeHealthSnapshot(live=True, ready=True, ready_reason="ok"))
    state = SettingsViewState(prefs=UiPreferences(), fonts={"mono": None, "ui": None})

    # Click curated accent + Apply Hex (valid) + Install/Uninstall Desktop
    im1 = _SettingsImgui(
        clicked_buttons={"Mint", "Apply Hex", "Install OS Desktop Launcher", "Uninstall OS Desktop Launcher"},
        text_overrides={"Custom Hex (#RRGGBB)": "#288A5B"},
    )
    render_settings_view(im1, poller, runner, state)
    assert state.prefs.accent_name == "Custom"
    assert state.hex_error is None
    assert "Uninstalled for linux" in state.desktop_status

    # Invalid hex
    im2 = _SettingsImgui(
        clicked_buttons={"Apply Hex"},
        text_overrides={"Custom Hex (#RRGGBB)": "#BAD"},
    )
    render_settings_view(im2, poller, runner, state)
    assert state.hex_error is not None


def test_config_view_interactive_ini_editing_and_undo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bridge_ini = tmp_path / "bridge.ini"
    models_ini = tmp_path / "models.ini"
    bridge_ini.write_text(
        "[bridge]\nschema_version = 3\npdf_renderer = pdftoppm\nhost = 127.0.0.1\nport = 8080\nauto_spawn = true\nresidency = moderate\nembeddings_preset = embed\n",
        encoding="utf-8",
    )
    models_ini.write_text(
        "[*]\nctx_size = 8192\n\n[coder]\nmodel = /tmp/coder.gguf\nmodalities_in = text\nmodalities_out = text\nembeddings-preset = embed\nfallback-preset = embed\n\n[embed]\nmodel = /tmp/embed.gguf\nmodalities_out = embedding\n",
        encoding="utf-8",
    )

    monkeypatch.setattr("llama_mcp_gui.views.config_view.resolve_bridge_workspace", lambda: tmp_path)
    monkeypatch.setattr("llama_mcp_gui.views.config_view.pick_filesystem_path", lambda **_kw: "/tmp/picked.gguf")

    class _InteractiveImgui(_StubImgui):
        def begin_combo(self, _label: str, _preview: str) -> bool:
            return True

        def selectable(self, label: str, selected: bool = False) -> tuple[bool, bool]:
            clicked = label in {"stingy", "Custom key..."}
            return clicked, selected or clicked

        def end_combo(self) -> None:
            return None

        def checkbox(self, label: str, val: bool) -> tuple[bool, bool]:
            if label.startswith("auto_spawn"):
                return True, False
            if label.startswith("image##modalities_in"):
                return True, True
            return False, val

        def input_int(self, label: str, val: int) -> tuple[bool, int]:
            if label.startswith("port"):
                return True, 9090
            return False, val

        def input_text(self, label: str, val: str, flags: int = 0) -> tuple[bool, str]:
            assert flags == 0, f"Unexpected InputTextFlags {flags!r} for {label!r}"
            if label.startswith("host"):
                return True, "0.0.0.0"
            if label == "##new_preset_name":
                return True, "reasoner"
            if label == "##new_tools_section":
                return True, "grep"
            if label.startswith("##add_key_"):
                return True, "custom_flag"
            if label.startswith("##add_val_"):
                return True, "1"
            return False, val

    runner: Any = _FakeRunner()
    poller: Any = _FakePoller(BridgeHealthSnapshot(live=True, ready=True, ready_reason="ok", integrity_mode="none"))
    state = ConfigViewState()

    # 1. bridge.ini: system-derived keys are read-only; edits mark dirty; per-line undo reverts host
    im1 = _InteractiveImgui()
    render_config_view(im1, poller, runner, state)
    assert any("schema_version = 3 (system-derived)" in t for t in im1.texts)
    assert any("pdf_renderer = pdftoppm (system-derived)" in t for t in im1.texts)
    assert state.sections["bridge"]["host"] == "0.0.0.0"
    assert state.sections["bridge"]["port"] == "9090"
    assert state.sections["bridge"]["auto_spawn"] == "false"
    assert state.sections["bridge"]["residency"] == "stingy"

    # Unsaved-changes guard when clicking models.ini while dirty -> Cancel keeps bridge.ini
    render_config_view(_StubImgui(clicked_buttons={"models.ini"}), poller, runner, state)
    assert state.unsaved_modal_open is True
    render_config_view(_StubImgui(clicked_buttons={"Cancel##modal"}), poller, runner, state)
    assert state.unsaved_modal_open is False
    assert state.active_file == "bridge.ini"

    # Per-line undo on host
    render_config_view(_StubImgui(clicked_buttons={"\uf0e2##undo.bridge.host"}), poller, runner, state)
    assert state.sections["bridge"]["host"] == "127.0.0.1"

    # Per-file undo reverts port, auto_spawn, residency
    render_config_view(_StubImgui(clicked_buttons={"\uf0e2 Undo File"}), poller, runner, state)
    assert state.sections["bridge"]["port"] == "8080"

    # Edit again and Save via modal when switching to models.ini
    render_config_view(_InteractiveImgui(), poller, runner, state)
    render_config_view(_StubImgui(clicked_buttons={"models.ini"}), poller, runner, state)
    render_config_view(_StubImgui(clicked_buttons={"Save##modal"}), poller, runner, state)
    assert state.active_file == "models.ini"
    assert runner.calls[-1] == ("llama-mcp-config", ["--log-format", "json", "check", str(bridge_ini)])

    # 2. models.ini: Default [*] + preset pills + '+' new preset + Browse + modalities
    render_config_view(_StubImgui(clicked_buttons={"Default"}), poller, runner, state)
    assert state.selected_preset == "*"
    render_config_view(_StubImgui(clicked_buttons={"coder"}), poller, runner, state)
    assert state.selected_preset == "coder"
    render_config_view(_InteractiveImgui(clicked_buttons={"Browse##coder.model"}), poller, runner, state)
    if state.browse_thread is not None:
        state.browse_thread.join(timeout=2.0)
    render_config_view(_StubImgui(), poller, runner, state)
    assert state.sections["coder"]["model"] == "/tmp/picked.gguf"
    assert "image" in state.sections["coder"]["modalities_in"]
    render_config_view(_StubImgui(clicked_buttons={"+"}), poller, runner, state)
    render_config_view(_InteractiveImgui(clicked_buttons={"Create##create_preset"}), poller, runner, state)
    assert "reasoner" in state.sections
    assert state.selected_preset == "reasoner"
    render_config_view(_StubImgui(clicked_buttons={"Delete Preset"}), poller, runner, state)
    assert "reasoner" not in state.sections

    # Discard changes via modal when switching to tools.ini
    render_config_view(_StubImgui(clicked_buttons={"tools.ini"}), poller, runner, state)
    render_config_view(_StubImgui(clicked_buttons={"Discard##modal"}), poller, runner, state)
    assert state.active_file == "tools.ini"

    # 3. tools.ini: optional new file badge + Create Example tools.ini + Add Section + Add Setting + Delete
    im_tools = _InteractiveImgui(clicked_buttons={"Create Example tools.ini"})
    render_config_view(im_tools, poller, runner, state)
    assert any("tools.ini (new — optional)" in t for t in im_tools.texts)
    assert "tool:git_status" in state.sections
    render_config_view(_InteractiveImgui(clicked_buttons={"Add Section##add_tools_sec"}), poller, runner, state)
    assert "tool:grep" in state.sections
    render_config_view(_InteractiveImgui(clicked_buttons={"Add##add_btn_tools.ini::tool:grep"}), poller, runner, state)
    assert state.sections["tool:grep"]["custom_flag"] == "1"
    render_config_view(_StubImgui(clicked_buttons={"×##del_tools.ini::tool:grep_custom_flag"}), poller, runner, state)
    assert "custom_flag" not in state.sections["tool:grep"]
    render_config_view(_StubImgui(clicked_buttons={"Delete Section##del_sec_tool:grep"}), poller, runner, state)
    assert "tool:grep" not in state.sections


def test_pick_filesystem_path_fallbacks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins
    from types import SimpleNamespace

    from llama_mcp_gui.views.config_view import pick_filesystem_path

    real_import = builtins.__import__

    def _no_tk(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "tkinter" or name.startswith("tkinter."):
            raise ImportError("no tk")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _no_tk)

    # zenity fallback
    monkeypatch.setattr("llama_mcp_gui.views.config_view.shutil.which", lambda cmd: "/usr/bin/zenity" if cmd == "zenity" else None)
    monkeypatch.setattr("llama_mcp_gui.views.config_view.subprocess.run", lambda *_a, **_kw: SimpleNamespace(returncode=0, stdout="/tmp/z.gguf\n"))
    if sys.platform not in {"darwin", "win32"}:
        assert pick_filesystem_path(kind="dir", initial_dir=tmp_path) == "/tmp/z.gguf"

        # kdialog fallback
        monkeypatch.setattr("llama_mcp_gui.views.config_view.shutil.which", lambda cmd: "/usr/bin/kdialog" if cmd == "kdialog" else None)
        assert pick_filesystem_path(kind="file", initial_dir=tmp_path) == "/tmp/z.gguf"

    # no picker available
    monkeypatch.setattr("llama_mcp_gui.views.config_view.shutil.which", lambda _cmd: None)
    assert pick_filesystem_path() is None


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS osascript fallback test")
def test_pick_filesystem_path_macos_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    from llama_mcp_gui.views.config_view import pick_filesystem_path

    monkeypatch.setattr("llama_mcp_gui.views.config_view.shutil.which", lambda cmd: "/usr/bin/osascript" if cmd == "osascript" else None)
    monkeypatch.setattr("llama_mcp_gui.views.config_view.subprocess.run", lambda *_a, **_kw: SimpleNamespace(returncode=0, stdout="/tmp/z.gguf\n"))
    assert pick_filesystem_path(kind="file") == "/tmp/z.gguf"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell fallback test")
def test_pick_filesystem_path_windows_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    from llama_mcp_gui.views.config_view import pick_filesystem_path

    monkeypatch.setattr("llama_mcp_gui.views.config_view.shutil.which", lambda cmd: "powershell.exe" if cmd == "powershell" else None)
    monkeypatch.setattr("llama_mcp_gui.views.config_view.subprocess.run", lambda *_a, **_kw: SimpleNamespace(returncode=0, stdout="/tmp/z.gguf\n"))
    assert pick_filesystem_path(kind="dir") == "/tmp/z.gguf"


def test_config_view_os_independent_helpers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import types

    from llama_mcp_gui.views.config_view import (
        _apply_pending_switch,
        _render_combo,
        _render_models_preset_bar,
        _save_active_ini,
        pick_filesystem_path,
    )

    # tkinter fallback for both file and dir when no CLI picker exists
    monkeypatch.setattr("llama_mcp_gui.views.config_view.shutil.which", lambda _cmd: None)
    destroyed: list[bool] = []

    class _FakeTkRoot:
        def withdraw(self) -> None:
            pass

        def destroy(self) -> None:
            destroyed.append(True)

    fake_filedialog = types.ModuleType("tkinter.filedialog")
    fake_filedialog.askopenfilename = lambda **_kw: "/tmp/tk_file.gguf"  # type: ignore[attr-defined]  # -- synthetic stub module
    fake_filedialog.askdirectory = lambda **_kw: "/tmp/tk_dir"  # type: ignore[attr-defined]  # -- synthetic stub module
    fake_tk = types.ModuleType("tkinter")
    fake_tk.Tk = _FakeTkRoot  # type: ignore[attr-defined]  # -- synthetic stub module
    fake_tk.filedialog = fake_filedialog  # type: ignore[attr-defined]  # -- synthetic stub module
    monkeypatch.setitem(sys.modules, "tkinter", fake_tk)
    monkeypatch.setitem(sys.modules, "tkinter.filedialog", fake_filedialog)

    assert pick_filesystem_path(kind="file", initial_dir=tmp_path) == "/tmp/tk_file.gguf"
    assert pick_filesystem_path(kind="dir", initial_dir=tmp_path) == "/tmp/tk_dir"
    assert len(destroyed) == 2

    # _render_combo fallback to input_text when begin_combo is absent
    stub_no_combo = SimpleNamespace(input_text=lambda _lbl, _cur, flags=0: (True, "typed"))
    assert _render_combo(stub_no_combo, "Model", "old", ["old", "new"]) == (True, "typed")

    # _render_models_preset_bar without '*' section, cancel adding preset, and fallback selection
    clicked: set[str] = {"b", "Cancel##cancel_preset"}
    bar_imgui = SimpleNamespace(
        button=lambda lbl: lbl in clicked,
        same_line=lambda: None,
        input_text=lambda _lbl, val, flags=0: (False, val),
    )
    state = ConfigViewState(
        active_file="models.ini",
        sections={"a": {"model": "x"}, "b": {"model": "y"}},
        selected_preset="missing",
        adding_preset=True,
        new_preset_name="draft",
    )
    active = _render_models_preset_bar(bar_imgui, state, read_only=False)
    assert active == "b"
    assert state.adding_preset is False
    assert state.new_preset_name == ""

    state.selected_preset = "missing"
    clicked.clear()
    assert _render_models_preset_bar(bar_imgui, state, read_only=True) == "a"

    # _save_active_ini OSError handling
    def _raise_oserror(_path: Path, _sections: dict[str, dict[str, str]]) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("llama_mcp_gui.views.config_view._write_ini_sections", _raise_oserror)
    runner = _FakeRunner()
    assert _save_active_ini(state, runner, tmp_path / "models.ini") is False  # type: ignore[arg-type]  # -- test runner stub
    assert "disk full" in state.save_error

    # _apply_pending_switch with pending_nav_view
    state.pending_nav_view = "Dashboard"
    state.unsaved_modal_open = True
    _apply_pending_switch(state)
    assert state.resolved_nav_view == "Dashboard"
    assert state.pending_nav_view is None
    assert state.unsaved_modal_open is False


def test_config_view_strict_schema_presets_and_tools_policy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from llama_mcp_gui.views.config_view import (
        EXAMPLE_TOOLS_INI,
        PRESET_ACCESS_OPTIONS,
        _render_add_setting_bar,
        _render_ini_field,
        _render_models_preset_bar,
        _required_keys_for,
    )

    # gui-cfg-4: EXAMPLE_TOOLS_INI includes [policy] and preset_access renders as combo
    assert EXAMPLE_TOOLS_INI["policy"]["preset_access"] == "explicit_opt_in"
    assert _required_keys_for("tools.ini", "policy") == frozenset({"preset_access"})
    seen_combo_opts: list[str] = []

    class _ComboImgui:
        def __init__(self, click_btns: set[str], select_opt: str = "", typed_val: str = "") -> None:
            self.click_btns = click_btns
            self.select_opt = select_opt
            self.typed_val = typed_val
            self.buttons_rendered: list[str] = []

        def begin_combo(self, _lbl: str, _cur: str) -> bool:
            return True

        def selectable(self, opt: str, selected: bool = False) -> tuple[bool, bool]:
            seen_combo_opts.append(opt)
            clicked = opt == self.select_opt
            return clicked, selected or clicked

        def end_combo(self) -> None:
            pass

        def same_line(self) -> None:
            pass

        def text(self, _t: str) -> None:
            pass

        def text_colored(self, _c: object, _t: str) -> None:
            pass

        def separator(self) -> None:
            pass

        def input_text(self, lbl: str, val: str, flags: int = 0) -> tuple[bool, str]:
            assert flags == 0, f"Unexpected InputTextFlags {flags!r} for {lbl!r}"
            if self.typed_val and "add_val" in lbl and val != self.typed_val:
                return True, self.typed_val
            return False, val

        def button(self, lbl: str) -> bool:
            self.buttons_rendered.append(lbl)
            return lbl in self.click_btns

    changed, new_pa = _render_ini_field(
        _ComboImgui(set(), select_opt="safe_by_default"),
        "policy",
        "preset_access",
        "explicit_opt_in",
        read_only=False,
        active_file="tools.ini",
        all_presets=[],
        embed_presets=[],
    )
    assert changed is True
    assert new_pa == "safe_by_default"
    assert all(opt in seen_combo_opts for opt in PRESET_ACCESS_OPTIONS)

    # gui-cfg-1: strict bridge.ini [tools] schema dropdown adds custom_tools_enabled and stops when exhausted
    bridge_state = ConfigViewState(active_file="bridge.ini")
    tools_sec: dict[str, str] = {}
    _render_add_setting_bar(
        _ComboImgui({"Add##add_btn_bridge.ini::tools"}, select_opt="custom_tools_enabled", typed_val="true"),
        bridge_state,
        "tools",
        tools_sec,
    )
    assert tools_sec == {"custom_tools_enabled": "true"}
    # Exhausted strict section renders no Add button
    exhausted_imgui = _ComboImgui(set())
    _render_add_setting_bar(exhausted_imgui, bridge_state, "tools", tools_sec)
    assert exhausted_imgui.buttons_rendered == []

    # gui-cfg-3: suggestion button works without is_item_active(), then Add mutates items
    models_state = ConfigViewState(active_file="models.ini")
    preset_items: dict[str, str] = {"model": "a.gguf"}
    _render_add_setting_bar(
        _ComboImgui({"ctx_size##suggest_models.ini::coder_ctx_size"}),
        models_state,
        "coder",
        preset_items,
    )
    assert models_state.add_custom_key["models.ini::coder"] == "ctx_size"
    _render_add_setting_bar(
        _ComboImgui({"Add##add_btn_models.ini::coder"}, typed_val="8192"),
        models_state,
        "coder",
        preset_items,
    )
    assert preset_items["ctx_size"] == "8192"

    # gui-cfg-2: + New Preset empty & duplicate error messages
    preset_state = ConfigViewState(
        active_file="models.ini",
        sections={"*": {}, "coder": {"model": "a.gguf"}},
        adding_preset=True,
        new_preset_name="",
    )
    _render_models_preset_bar(_ComboImgui({"Create##create_preset"}), preset_state, read_only=False)
    assert "empty" in preset_state.save_error.lower()
    preset_state.new_preset_name = "coder"
    _render_models_preset_bar(_ComboImgui({"Create##create_preset"}), preset_state, read_only=False)
    assert "already exists" in preset_state.save_error.lower()

    # gui-cfg-2 & gui-cfg-3: tools.ini Add Section auto-seeds [policy], rejects empty/dup, and protects [policy] from Delete Section
    monkeypatch.setattr("llama_mcp_gui.views.config_view.resolve_bridge_workspace", lambda: tmp_path)
    poller = _FakePoller(BridgeHealthSnapshot(live=True, ready=True, ready_reason="OK"))
    runner = _FakeRunner()
    tools_state = ConfigViewState(active_file="tools.ini", loaded_path=tmp_path / "tools.ini")

    # Empty section name -> error
    render_config_view(_ComboImgui({"Add Section##add_tools_sec"}), poller, runner, tools_state)  # type: ignore[arg-type]  # -- test stubs
    assert "empty" in tools_state.save_error.lower()

    # Valid section name -> auto-seeds [policy] and adds [tool:lint]
    tools_state.new_section_name = "lint"
    imgui_add = _ComboImgui({"Add Section##add_tools_sec"})
    render_config_view(imgui_add, poller, runner, tools_state)  # type: ignore[arg-type]  # -- test stubs
    assert tools_state.sections["policy"] == {"preset_access": "explicit_opt_in"}
    assert "tool:lint" in tools_state.sections
    assert "Delete Section##del_sec_policy" not in imgui_add.buttons_rendered
    assert "Delete Section##del_sec_tool:lint" in imgui_add.buttons_rendered

    # Duplicate section name -> error
    tools_state.new_section_name = "lint"
    render_config_view(_ComboImgui({"Add Section##add_tools_sec"}), poller, runner, tools_state)  # type: ignore[arg-type]  # -- test stubs
    assert "already exists" in tools_state.save_error.lower()
