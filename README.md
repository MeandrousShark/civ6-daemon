# civ6-daemon

Lets an AI agent play full games of Civilization VI, on your computer, in your real game.

Built on [civ6-mcp](https://github.com/lmwilki/civ6-mcp) by Liam Wilkinson, which provides the
connection to the game and most of the original tools. This project adds:

- **A daemon and the `civ` command**, so an agent can script a whole turn instead of making one call at a time
- **Turn reports with warnings** for threats, idle units, empty slots and better policy cards
- **Strategic reviews** covering policies, governments, amenities, tourism and rivals
- **A playbook** of rules and lessons learned from winning on Deity

## You need

- Civilization VI on Steam with the Gathering Storm expansion
- [uv](https://docs.astral.sh/uv/getting-started/installation/) (it installs Python for you)
- An AI agent that can run shell commands, such as Claude Code or Codex
- Linux or macOS. On Windows, only the [MCP server](#using-the-mcp-server-instead) works.

## Setup

**1. Turn on the game's tuner.** This disables achievements.

In Civ 6, open Options and enable **Tuner**, and turn off **Auto End Turn**. If you don't see
the Tuner option, close the game and set `EnableTuner 1` in `AppOptions.txt`:

| System | Folder |
|---|---|
| Linux (Proton) | `~/.local/share/Steam/steamapps/compatdata/289070/pfx/drive_c/users/steamuser/AppData/Local/Firaxis Games/Sid Meier's Civilization VI/` |
| Linux (native) | `~/.local/share/aspyr-media/Sid Meier's Civilization VI/` |
| macOS | `~/Library/Application Support/Sid Meier's Civilization VI/Firaxis Games/Sid Meier's Civilization VI/` |

Restart the game.

**2. Install.**

```bash
git clone https://github.com/MeandrousShark/civ6-daemon.git
cd civ6-daemon
uv sync
```

**3. Start the daemon.** Load a game in Civ 6 first, then:

```bash
uv run civ daemon start
uv run civ snapshot
```

You should see a report of your current turn.

**4. Play.** Open your agent in the `civ6-daemon` folder. If it offers to enable the `civ6` MCP
server, say no: the game accepts only one connection. Then ask:

> Play my Civ 6 game with the civ daemon. Read AGENTS.md and the rules folder first.

When you're done, run `uv run civ daemon stop`.

**Optional:** with the [Better Report Screen](https://steamcommunity.com/sharedfiles/filedetails/?id=1312585482)
mod, reviews can put a value on many more policy cards and governments.

## Using the MCP server instead

Any MCP client can use the tools without the daemon. Claude Code picks up the included
`.mcp.json`. For other clients, add this server:

```json
{
  "mcpServers": {
    "civ6": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/civ6-daemon", "civ-mcp"]
    }
  }
}
```

Don't run it at the same time as the daemon.

## If it won't connect

- Make sure a game is loaded, not just the main menu.
- Close anything else using the tuner: FireTuner, or an agent with the MCP server enabled.
- Restart the game. The tuner can hang after a failed connection.
- Run `uv run python scripts/test_connection.py` with the daemon stopped to see what's failing.

## More

- [Daemon commands and scripting](docs/scripted-play.md)
- [Settings](docs/configuration.md)
- [Agent guide](AGENTS.md) and [playbook](rules/)
- Tests: `uv run pytest` (no game needed)

## License

MIT. Original work copyright Liam Wilkinson; see [LICENSE](LICENSE).
