# Configuration

These apply to both the MCP server and the daemon. The server is configured through environment variables set in your MCP client's server entry. Anything that opens a network listener, kills the game process, or deletes files is off unless you ask for it.

| Variable | Default | Effect |
|----------|---------|--------|
| `CIV_MCP_ENABLE_WEB` | unset | Set to `1` to start the embedded read-only dashboard API (HTTP, `127.0.0.1:8000`). Unset, the server opens no listener. Nothing in this repository needs it. |
| `CIV_MCP_WEB_HOST` | `127.0.0.1` | Bind address for the dashboard API when it is enabled. The routes are unauthenticated; only set `0.0.0.0` on a network you trust. |
| `CIV_MCP_WEB_PORT` | `8000` | Port for the dashboard API when it is enabled. |
| `CIV_MCP_DISABLE_WEB` | unset | Set to `1` to keep the dashboard API off even when `CIV_MCP_ENABLE_WEB` is set. |
| `CIV_MCP_DISABLE_LUA` | unset | Set to remove the `run_lua` tool. |
| `CIV_MCP_AUTO_RECOVER` | unset | Set to `1` to let the server force-kill, relaunch and reload the game by itself: after 5 consecutive tool calls that cannot reach the game, and when `end_turn` detects a stuck AI turn. Unset, those cases return an explanation and leave the game alone; `restart_and_load` remains available as an explicit tool. The benchmark harness sets it. |
| `CIV_MCP_PRUNE_OLD_SAVES` | unset | `end_turn` writes a `0_MCP_NNNN` save each turn and keeps the newest eight. Unset, only saves written by the running server process are rotated; `0_MCP_*` saves from earlier sessions are left alone (delete them yourself when you no longer want them). Set to `1` to rotate across every `0_MCP_*` save in the save folder, and to delete them all when the server auto-boots a scenario (`CIV_MCP_SAVE_FILE`). The benchmark harness sets it. |
| `CIV_MCP_LINUX_SKIP_LUA_LOAD` | unset | Linux only. Set to `1` to make `load_game_save` skip the in-game Lua load and always use OCR menu navigation, as it did before. The benchmark harness sets it. |

Boolean switches treat `0`, `false`, `no`, `off` and empty as unset (except `CIV_MCP_DISABLE_LUA`, where any non-empty value counts).

The benchmark harness (`evals/civbench.py`) sets the opt-ins that unattended runs rely on. If you run unattended games through your own MCP client config instead, set `CIV_MCP_AUTO_RECOVER=1` and `CIV_MCP_PRUNE_OLD_SAVES=1` there.

## Menu automation

Screenshots and loading saves through the menus need extra packages:

```bash
uv sync --extra launcher-linux     # also needs xdotool and tesseract, and an X11 or XWayland session
uv sync --extra launcher-macos
uv sync --extra launcher-windows
```
