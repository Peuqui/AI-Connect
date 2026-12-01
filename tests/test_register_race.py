"""Two sessions that join under one name at once: one holds it, the other is told.

2026-12-01: Claude Code started two sessions in one project directory at once. While the Bridge
waited for the previous holder's connection to close, it entered the second session; the first
then overwrote it without telling it. The second took itself for registered, got no messages, and
its watcher woke it for every message to the name.

Runs the Bridge in this process on a free port, against a throw-away HOME:

    venv/bin/python -m unittest discover -s tests
"""

import asyncio
import json
import socket
import sys
import unittest
from pathlib import Path

# Before the project modules are imported: they fix their paths under the home directory at import
import throwaway_home  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import websockets
from websockets.asyncio.client import ClientConnection

from server.roles import Roles
from server.websocket_server import BridgeServer

TOKEN = "test-token"
NAME = "Test:Project"
# What the Bridge sends takes milliseconds; this is generous
QUIET_SECONDS = 1.0


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class RegisterRaceTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        port = free_port()
        self.bridge = BridgeServer("127.0.0.1", port, history_days=1, roles=Roles(TOKEN, "", ""))
        await self.bridge.start()
        self.uri = f"ws://127.0.0.1:{port}"

    async def asyncTearDown(self) -> None:
        await self.bridge.stop()

    async def join(self, session: str) -> ClientConnection:
        """A client that registers under NAME, as BridgeClient does."""
        connection = await websockets.connect(self.uri, additional_headers={"Authorization": f"Bearer {TOKEN}"})
        self.addAsyncCleanup(connection.close)
        await connection.send(json.dumps({"type": "register", "name": NAME, "standby": False, "session": session}))
        return connection

    @staticmethod
    async def received(connection: ClientConnection) -> list[str]:
        """The types of what the Bridge sent, until it is quiet or closes the connection."""
        types = []
        try:
            while True:
                types.append(json.loads(await asyncio.wait_for(connection.recv(), QUIET_SECONDS))["type"])
        except (TimeoutError, websockets.exceptions.ConnectionClosed):
            return types

    async def test_two_registrations_at_once_leave_one_holder_and_tell_the_other(self) -> None:
        previous = await self.join("previous")
        self.assertEqual(await self.received(previous), ["registered"])

        # The previous holder is slow to answer the close, so the Bridge waits for it while the
        # first and then the second session join
        assert previous.transport is not None
        previous.transport.pause_reading()
        first = await self.join("first")
        await asyncio.sleep(0.2)
        second = await self.join("second")
        await asyncio.sleep(0.2)
        previous.transport.resume_reading()
        told_first, told_second = await asyncio.gather(self.received(first), self.received(second))

        holder = self.bridge.registry.get(NAME)
        assert holder is not None and second.local_address is not None
        self.assertEqual(holder.websocket.remote_address[1], second.local_address[1], "the later one holds the name")
        self.assertEqual(told_first[:2], ["registered", "replaced"], "the first was not told, or in the wrong order")
        self.assertEqual(told_second[0], "registered")
        self.assertNotIn("replaced", told_second)


if __name__ == "__main__":
    unittest.main()
