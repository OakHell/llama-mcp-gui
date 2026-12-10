# Roadmap

### `v0.1.0` — Phase 1: Repository Scaffolding & Schema Core
- Complete `.github/` workflows (Linux, macOS, Windows, FreeBSD), governance docs, and `tests/meta/` parity suites.
- Vendored `gui-integration-schema.json`, `schema_loader.py`, and headless-safe `app.py` CLI.

### Phase 2 — Bridge IPC & Process Client
- `ipc_client.py` and `bridge_client.py` for local `llama-mcp-bridge` discovery, health checks, and preset/model control.

### Phase 3 — ImGui Desktop Shell & Views
- `slimgui` + `glfw` + `PyOpenGL` main loop and interactive views (`views/*.py`).

### Phase 4 — Desktop Integration & Packaging
- `desktop_install.py` and native desktop entrypoints.
