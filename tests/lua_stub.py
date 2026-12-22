"""Run generated game Lua under a plain Lua interpreter against a stub engine.

Tests build a stub prelude (fake Game, Players, Map, GameInfo, ...), append a
generated query, and read back the printed lines. Nothing touches a live game.
"""

import shutil
import subprocess

import pytest

LUA_BIN = shutil.which("lua") or shutil.which("luajit")

needs_lua = pytest.mark.skipif(LUA_BIN is None, reason="no Lua interpreter installed")


def run_lua(script: str) -> list[str]:
    """Execute a chunk and return its stdout lines; a Lua error fails the test."""
    assert LUA_BIN is not None
    proc = subprocess.run(
        [LUA_BIN, "-"],
        input=script,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.splitlines()


# Captures print() into OUT and writes OUT at the end of the chunk.
CAPTURE_PRINT = """
local OUT = {}
print = function(s) table.insert(OUT, tostring(s)) end
"""
FLUSH = """
for _, line in ipairs(OUT) do io.write(line, "\\n") end
"""


def run_generated(prelude: str, body: str) -> list[str]:
    """Run a generated query body inside a function so its bail-outs (``return``) end only it."""
    script = (
        prelude + "\nlocal function __main()\n" + body + "\nend\n__main()\n" + FLUSH
    )
    return run_lua(script)
