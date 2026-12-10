# llama-mcp-gui

Cross-platform ImGui desktop companion for [`llama-mcp-bridge`](https://github.com/OakHell/llama-mcp-bridge).

## Stack

- **UI**: `slimgui` (Dear ImGui bindings)
- **Windowing / Input**: `glfw`
- **Rendering**: `PyOpenGL`
- **Target Platforms**: Linux, macOS, Windows, and FreeBSD

## Contract with `llama-mcp-bridge`

`llama-mcp-gui` consumes the machine-readable `gui-integration-schema.json` contract published by `llama-mcp-bridge` (vendored at `src/llama_mcp_gui/data/gui-integration-schema.json`). See [docs/gui-integration.md](docs/gui-integration.md) for details.

## Development

```bash
uv sync --dev
make lint
make typecheck
make test
```

Verify the vendored schema without opening a GUI window:

```bash
uv run llama-mcp-gui --version
uv run llama-mcp-gui --check-schema
```
