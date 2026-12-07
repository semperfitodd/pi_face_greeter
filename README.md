# Pi Face Greeter

A Raspberry Pi 5 robot face for the office: it recognizes people as they walk in, greets them by name, and holds a short conversation.

> **v2 rebuild in progress** on the `v2` branch. The step-by-step plan is in [PLAN.md](PLAN.md). The previous version is tagged `v1-final`.

## Develop on Mac

```bash
brew install uv
uv sync
uv run pytest
uv run ruff check
uv run pgf --version
```
