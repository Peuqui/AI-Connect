"""A message that came during a turn wakes the session when the turn ends; a read one does not.
After a turn an API error ended, only a new message wakes it (no round after round into the same error).
A session another one put on standby is woken once for that and for getting its name back, never
for the messages of the session that holds the name.

Runs a real Bridge on a free port, the real watcher and the real peer_read
against a throw-away HOME, so nothing touches the running Bridge:

    venv/bin/python -m unittest discover -s tests
"""

import asyncio
import os
import shutil
import socket
import subprocess
import sys
import unittest
from collections.abc import Callable
from pathlib import Path

# Before the project modules are imported: they fix their paths under the home directory at import
from throwaway_home import HOME

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO), str(REPO / "client")]

from bridge_client import BridgeClient, init_client  # noqa: E402
from peer_name import record_seen, record_session_name  # noqa: E402
from tools import peer_read  # noqa: E402

TOKEN = "test-token"
RECEIVER = "TestA:Project"
SENDER = "TestB:Project"
# The session whose watcher it is: peer_read records under session_pid(), our parent, and the
# watcher finds the state by CLAUDE_PID
SESSION = os.getppid()
# Wake-up and the Bridge's answer take milliseconds; this is generous
WAKE_SECONDS = 10
QUIET_SECONDS = 2


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class WatchWakeTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        port = free_port()
        config = Path(HOME, ".config", "ai-connect", "config.yaml")
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(
            f"bridge:\n  host: 127.0.0.1\n  port: {port}\n  history_days: 1\n  token: {TOKEN}\n"
            '  observer_token_sha256: ""\n  user_token_sha256: ""\n'
            "peer:\n  name: test\nmcp:\n  host: 127.0.0.1\n  port: 1\n"
            "logging:\n  max_megabytes: 1\n  backup_count: 1\n",
            encoding="utf-8",
        )
        self.watchers: list[subprocess.Popen] = []
        self.bridge = self.start_bridge()
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                await asyncio.sleep(0.1)
        record_session_name(SESSION, RECEIVER)
        # What the client does at start (client/server.py)
        record_seen(SESSION, "2000-01-01T00:00:00.000Z")
        self.port = port
        self.receiver = await init_client("127.0.0.1", port, RECEIVER, TOKEN, str(SESSION))
        self.sender = BridgeClient("127.0.0.1", port, SENDER, TOKEN, None)
        await self.sender.connect()

    async def asyncTearDown(self) -> None:
        await self.receiver.disconnect()
        await self.sender.disconnect()
        for process in (self.bridge, *self.watchers):
            process.terminate()
            process.wait()
        shutil.rmtree(HOME, ignore_errors=True)

    @staticmethod
    def start_bridge() -> subprocess.Popen:
        return subprocess.Popen([sys.executable, "-m", "server.main"], cwd=REPO, stdout=subprocess.DEVNULL)

    def start_watcher(self, *arguments: str) -> subprocess.Popen:
        """What the session-start and Stop hooks do (the StopFailure hook passes --new-only)."""
        process = subprocess.Popen(
            [sys.executable, str(REPO / "integrations/claude-code/aiconnect_watch.py"), *arguments],
            env={**os.environ, "CLAUDE_PID": str(SESSION)},
            stdout=subprocess.PIPE,
            text=True,
        )
        self.watchers.append(process)
        return process

    @staticmethod
    async def wait_for_exit(process: subprocess.Popen, seconds: float) -> int | None:
        """The exit code, or None if it still runs after seconds."""
        for _ in range(int(seconds / 0.1)):
            if process.poll() is not None:
                return process.returncode
            await asyncio.sleep(0.1)
        return None

    async def test_unread_message_wakes_after_the_turn_and_read_one_does_not(self) -> None:
        # The turn runs: the watcher of the previous turn end reports the message, the wake-up is lost
        # (nobody calls peer_read)
        during_turn = self.start_watcher()
        await asyncio.sleep(1)
        await self.sender.send_message(RECEIVER, "arrived while busy", None)
        self.assertEqual(await self.wait_for_exit(during_turn, WAKE_SECONDS), 2)

        # The turn ends: the Stop hook starts a new watcher, which must wake the session again
        after_turn = self.start_watcher()
        self.assertEqual(await self.wait_for_exit(after_turn, WAKE_SECONDS), 2, "unread message did not wake")

        # The session reads it: the next watcher stays quiet
        self.assertIn("arrived while busy", await peer_read())
        after_read = self.start_watcher()
        self.assertIsNone(await self.wait_for_exit(after_read, QUIET_SECONDS), "read message woke again")

    async def test_after_an_api_error_only_a_new_message_wakes(self) -> None:
        # The message wakes the session, but its turn ends with an API error before peer_read
        before = self.start_watcher()
        await asyncio.sleep(1)
        await self.sender.send_message(RECEIVER, "woke into an API error", None)
        self.assertEqual(await self.wait_for_exit(before, WAKE_SECONDS), 2)

        # The StopFailure hook: the unread message must not wake the session into the same error again
        after_error = self.start_watcher("--new-only")
        self.assertIsNone(await self.wait_for_exit(after_error, QUIET_SECONDS), "unread message woke into the error again")

        # A new message wakes it; its turn reads both
        await self.sender.send_message(RECEIVER, "new after the error", None)
        self.assertEqual(await self.wait_for_exit(after_error, WAKE_SECONDS), 2, "new message did not wake")
        read = await peer_read()
        self.assertIn("woke into an API error", read)
        self.assertIn("new after the error", read)

    async def wait_until(self, condition: Callable[[], bool], what: str) -> None:
        for _ in range(int(WAKE_SECONDS / 0.1)):
            if condition():
                return
            await asyncio.sleep(0.1)
        self.fail(f"{what} did not happen within {WAKE_SECONDS} s")

    async def take_over(self) -> BridgeClient:
        """Another session joins under the receiver's name (a second Claude Code session in its
        project directory) and puts it on standby."""
        other = BridgeClient("127.0.0.1", self.port, RECEIVER, TOKEN, "the-other-session")
        self.addAsyncCleanup(other.disconnect)
        await other.connect()
        await self.wait_until(lambda: self.receiver.standby, "standby of the replaced session")
        return other

    async def test_a_replaced_session_is_woken_once_and_reads_why(self) -> None:
        at_takeover = self.start_watcher()
        await asyncio.sleep(1)
        await self.take_over()
        self.assertEqual(await self.wait_for_exit(at_takeover, WAKE_SECONDS), 2, "the takeover did not wake")
        read = await peer_read()

        # Its turn ends: the takeover must not wake it again (2026-12-01: after every turn, every 6 s)
        after_turn = self.start_watcher()
        self.assertIsNone(await self.wait_for_exit(after_turn, QUIET_SECONDS), "the takeover woke again")
        self.assertIn("Another session took over", read)
        self.assertIn("No new messages", await peer_read())

    async def test_the_holders_messages_do_not_wake_the_session_on_standby(self) -> None:
        await self.take_over()
        # Only pushed messages count here (no "since"), not the takeover before
        on_standby = self.start_watcher("--new-only")
        await asyncio.sleep(1)
        await self.sender.send_message(RECEIVER, "for the holder", None)
        self.assertIsNone(await self.wait_for_exit(on_standby, QUIET_SECONDS), "the holder's message woke the standby")

    async def test_back_from_standby_what_went_to_the_other_session_does_not_wake(self) -> None:
        other = await self.take_over()
        await self.sender.send_message(RECEIVER, "for the holder", None)
        await other.disconnect()
        await self.wait_until(lambda: self.receiver.connected, "taking the name back")
        await asyncio.sleep(1)
        read = await peer_read()

        # Its turn ends: what went to the other session meanwhile is not its to read (2026-12-01:
        # it woke the session after every turn, which found only notices without an id to read)
        after_turn = self.start_watcher()
        self.assertIsNone(await self.wait_for_exit(after_turn, QUIET_SECONDS), "the holder's message woke after the return")
        self.assertIn("online again", read)
        self.assertNotIn("for the holder", read)

        # A new message wakes it
        await self.sender.send_message(RECEIVER, "for the returned session", None)
        self.assertEqual(await self.wait_for_exit(after_turn, WAKE_SECONDS), 2, "new message did not wake")
        self.assertIn("for the returned session", await peer_read())

    async def test_getting_the_name_back_wakes_the_session(self) -> None:
        other = await self.take_over()
        on_standby = self.start_watcher("--new-only")
        await asyncio.sleep(1)
        await other.disconnect()
        self.assertEqual(await self.wait_for_exit(on_standby, WAKE_SECONDS), 2, "getting the name back did not wake")
        await self.wait_until(lambda: self.receiver.connected, "taking the name back")
        self.assertIn("online again", await peer_read())

if __name__ == "__main__":
    unittest.main()
