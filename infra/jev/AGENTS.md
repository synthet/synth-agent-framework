# Jev engineering

This checkout is the shared decision layer. It holds the permission gate and the hooks. Its MCP server is no longer registered in any client. Do not treat Jev as the coding model. Do not send secrets. A failed Jev call does not permit an action.

Tests: `uv sync --extra dev` then `.venv\Scripts\python.exe -m pytest`.
