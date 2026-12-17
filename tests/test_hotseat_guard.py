"""A hotseat session (tuner only on 4319) must fail fast and never send LSQ."""

import asyncio

import pytest

from civ_mcp import connection, game_launcher as gl, tuner_client


class _Writer:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True

    def is_closing(self) -> bool:
        return self.closed

    async def wait_closed(self) -> None:
        return None


def _patch_ports(monkeypatch, open_ports: set[int], transient: int = 0):
    """Only ports in open_ports accept a connection; the first ``transient``
    attempts are refused anyway. Records each attempt."""
    attempts: list[int] = []
    transient_left = [transient]

    async def fake_connect(host, port=tuner_client.DEFAULT_PORT, timeout=5.0):
        attempts.append(port)
        if transient_left[0] > 0:
            transient_left[0] -= 1
            raise ConnectionRefusedError(port)
        if port not in open_ports:
            raise ConnectionRefusedError(port)
        return object(), _Writer()

    handshakes: list[str] = []

    async def fake_handshake(reader, writer):
        handshakes.append("handshake")
        return "APP", []

    async def no_sleep(_s):
        return None

    monkeypatch.setattr(tuner_client, "connect", fake_connect)
    monkeypatch.setattr(tuner_client, "handshake", fake_handshake)
    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    return attempts, handshakes


def test_hotseat_port_only_is_reported_and_never_handshaken(monkeypatch) -> None:
    attempts, handshakes = _patch_ports(monkeypatch, {4319})
    with pytest.raises(ConnectionError) as info:
        asyncio.run(connection.GameConnection().connect())
    assert str(info.value) == connection.HOTSEAT_MESSAGE
    assert attempts == [4318] * 4 + [4319]
    assert handshakes == []


def test_closed_on_both_ports_keeps_the_normal_message(monkeypatch) -> None:
    attempts, handshakes = _patch_ports(monkeypatch, set())
    with pytest.raises(ConnectionError) as info:
        asyncio.run(connection.GameConnection().connect())
    assert "Cannot connect to Civ 6" in str(info.value)
    assert attempts == [4318] * 4 + [4319]
    assert handshakes == []


def test_nondefault_port_does_not_probe_hotseat(monkeypatch) -> None:
    attempts, _ = _patch_ports(monkeypatch, set())
    with pytest.raises(ConnectionError) as info:
        asyncio.run(connection.GameConnection(port=5000).connect())
    assert "Cannot connect to Civ 6" in str(info.value)
    assert attempts == [5000] * 4


def test_transient_refusal_then_success_connects_without_hotseat(monkeypatch) -> None:
    attempts, handshakes = _patch_ports(monkeypatch, {4318}, transient=1)
    conn = connection.GameConnection()
    asyncio.run(conn.connect())
    assert attempts == [4318, 4318]
    assert handshakes == ["handshake"]
    assert conn.app_identity == "APP"


def test_hotseat_probe_runs_only_after_every_retry(monkeypatch) -> None:
    events: list[str] = []

    async def fake_connect(host, port=tuner_client.DEFAULT_PORT, timeout=5.0):
        events.append(f"connect:{port}")
        if port != connection.HOTSEAT_TUNER_PORT:
            raise ConnectionRefusedError(port)
        return object(), _Writer()

    async def fake_sleep(delay, *_a, **_k):
        events.append(f"sleep:{delay}")

    monkeypatch.setattr(tuner_client, "connect", fake_connect)
    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    with pytest.raises(ConnectionError) as info:
        asyncio.run(connection.GameConnection().connect())
    assert str(info.value) == connection.HOTSEAT_MESSAGE
    delay = connection.CONNECT_RETRY_DELAY
    assert events == [
        "connect:4318",
        f"sleep:{delay}",
        "connect:4318",
        f"sleep:{delay}",
        "connect:4318",
        f"sleep:{delay}",
        "connect:4318",
        "connect:4319",
    ]


def test_refusal_after_a_good_handshake_is_not_called_hotseat(monkeypatch) -> None:
    open_ports = {4318}
    attempts, handshakes = _patch_ports(monkeypatch, open_ports)
    conn = connection.GameConnection()
    asyncio.run(conn.connect())
    assert handshakes == ["handshake"]

    open_ports.clear()
    open_ports.add(connection.HOTSEAT_TUNER_PORT)
    attempts.clear()
    with pytest.raises(ConnectionError) as info:
        asyncio.run(conn.reconnect())
    assert "Cannot connect to Civ 6" in str(info.value)
    assert attempts == [4318] * 4
    assert handshakes == ["handshake"]


def test_reconnect_pauses_between_dropping_and_reopening(monkeypatch) -> None:
    events: list[str] = []

    class _TrackedWriter(_Writer):
        def close(self) -> None:
            events.append("close")
            super().close()

    async def fake_connect(host, port=tuner_client.DEFAULT_PORT, timeout=5.0):
        events.append("connect")
        return object(), _Writer()

    async def fake_sleep(delay, *_a, **_k):
        events.append(f"sleep:{delay}")

    async def fake_handshake(reader, writer):
        return "APP", []

    monkeypatch.setattr(tuner_client, "connect", fake_connect)
    monkeypatch.setattr(tuner_client, "handshake", fake_handshake)
    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    conn = connection.GameConnection()
    conn._writer = _TrackedWriter()
    asyncio.run(conn.reconnect())
    assert events == ["close", f"sleep:{connection.RECONNECT_DELAY}", "connect"]


def test_launch_reports_hotseat_when_4318_never_opens(monkeypatch) -> None:
    monkeypatch.setattr(gl.sys, "platform", "linux")
    monkeypatch.setattr(gl.time, "sleep", lambda _s: None)
    monkeypatch.setattr(gl, "_dismiss_crash_dialogs_sync", lambda: None)
    monkeypatch.setattr(gl, "is_game_running", lambda: False)
    monkeypatch.setattr(gl, "_click_aspyr_launcher_sync", lambda: None)
    monkeypatch.setattr(gl, "_wait_for_game_process", lambda timeout=60: 3)
    monkeypatch.setattr(gl, "_wait_for_tuner_port", lambda: False)
    monkeypatch.setattr(gl, "_is_tuner_port_open", lambda: False)
    monkeypatch.setattr(gl, "_is_hotseat_port_open", lambda: True)
    monkeypatch.setattr(gl.subprocess, "Popen", lambda *a, **k: None)
    out = gl._launch_game_sync()
    assert out.startswith("WARNING: " + connection.HOTSEAT_MESSAGE)


def test_launch_keeps_generic_warning_without_hotseat_port(monkeypatch) -> None:
    monkeypatch.setattr(gl.sys, "platform", "linux")
    monkeypatch.setattr(gl.time, "sleep", lambda _s: None)
    monkeypatch.setattr(gl, "_dismiss_crash_dialogs_sync", lambda: None)
    monkeypatch.setattr(gl, "is_game_running", lambda: False)
    monkeypatch.setattr(gl, "_click_aspyr_launcher_sync", lambda: None)
    monkeypatch.setattr(gl, "_wait_for_game_process", lambda timeout=60: 3)
    monkeypatch.setattr(gl, "_wait_for_tuner_port", lambda: False)
    monkeypatch.setattr(gl, "_is_hotseat_port_open", lambda: False)
    monkeypatch.setattr(gl.subprocess, "Popen", lambda *a, **k: None)
    out = gl._launch_game_sync()
    assert "FireTuner port did not open" in out
    assert "hotseat" not in out
