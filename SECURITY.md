# Security Policy

## Supported Versions

| Version | Supported |
| --- | --- |
| `0.1.x` | Yes |

## Security & IPC Boundaries

- `llama-mcp-gui` communicates with `llama-mcp-bridge` over local IPC/HTTP endpoints and never embeds or transmits API keys or credentials to external services.
- Configuration and schema files are validated locally before use.

## Reporting a Vulnerability

Please report security vulnerabilities via [GitHub Security Advisories](https://github.com/OakHell/llama-mcp-gui/security/advisories/new) rather than opening a public issue.
