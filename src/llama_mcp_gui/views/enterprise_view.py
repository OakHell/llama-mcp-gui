"""Enterprise view displaying integrity mode, audit chain head, STANDBY alerts, and admin actions."""

from __future__ import annotations

from concurrent.futures import Future
from dataclasses import dataclass
from typing import Any

from llama_mcp_gui.bridge_client import BridgeCommandRunner, BridgeHttpPoller, CommandResult


@dataclass
class EnterpriseViewState:
    """Mutable UI state for the Enterprise view."""

    pending_future: Future[CommandResult] | None = None
    last_label: str = ""
    last_result: CommandResult | None = None


def _poll_enterprise_future(state: EnterpriseViewState) -> None:
    if state.pending_future is not None and state.pending_future.done():
        state.last_result = state.pending_future.result()
        state.pending_future = None


def _run_admin_cmd(
    state: EnterpriseViewState,
    runner: BridgeCommandRunner,
    label: str,
    args: list[str],
) -> None:
    if state.pending_future is not None and not state.pending_future.done():
        return
    state.last_label = label
    state.pending_future = runner.run_async("llama-mcp-admin", args)


def render_enterprise_view(
    imgui_mod: Any,
    poller: BridgeHttpPoller,
    runner: BridgeCommandRunner,
    state: EnterpriseViewState,
) -> None:
    """Render the Enterprise governance & audit chain view."""
    _poll_enterprise_future(state)
    snap = poller.snapshot()

    imgui_mod.text("Enterprise Governance & Audit")
    imgui_mod.separator()

    if snap.live and not snap.ready:
        imgui_mod.text_colored(
            (0.92, 0.72, 0.18, 1.0),
            f"QUARANTINE / STANDBY: {snap.ready_reason}",
        )

    imgui_mod.text(f"Integrity Mode: {snap.integrity_mode or 'none'}")
    if snap.chain_head_info:
        head_str = ", ".join(f"{k}={v}" for k, v in sorted(snap.chain_head_info.items()))
        imgui_mod.text(f"Audit Chain Head: {head_str}")

    if snap.tenant_metrics:
        imgui_mod.separator()
        imgui_mod.text("Tenant Quotas")
        for key, val in sorted(snap.tenant_metrics.items()):
            imgui_mod.text(f"  {key}: {val:g}")

    imgui_mod.separator()
    if imgui_mod.button("Verify Audit Chain"):
        _run_admin_cmd(state, runner, "Verify Audit Chain", ["--verify-chain"])

    imgui_mod.same_line()
    if imgui_mod.button("Tenant Report"):
        _run_admin_cmd(state, runner, "Tenant Report", ["--tenant-report"])

    imgui_mod.separator()
    if state.pending_future is not None:
        imgui_mod.text(f"Running: {state.last_label}...")
    elif state.last_result is not None:
        res = state.last_result
        imgui_mod.text(f"{state.last_label} (exit={res.exit_code}, {res.duration_ms:.1f}ms)")
        if res.stderr.strip():
            imgui_mod.text_colored((0.90, 0.35, 0.35, 1.0), res.stderr.strip())
        elif res.stdout_json is not None:
            imgui_mod.text(str(res.stdout_json))
