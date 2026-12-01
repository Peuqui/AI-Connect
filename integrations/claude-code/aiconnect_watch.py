#!/usr/bin/env python3
"""Wake the Claude Code session when an AI-Connect message for it arrives.

The AI-Connect plugin starts this as an asyncRewake hook at session start
and after every turn: when it exits with code 2, Claude Code wakes the
session and shows it what this script printed. It asks the Bridge to be told
about messages for the session's peer, without registering as that peer, so
it cannot take over the name. While it waits it costs nothing: the Bridge
pushes, nothing polls.

- One watcher per session: the Bridge turns away a second one, which then
  exits quietly (code 0).
- A message that came after the session last read (peer_read), while no
  watcher ran, is reported at once.
- After a turn that an API error ended (StopFailure hook, --new-only), only a
  message that arrives from now on wakes the session. The unread ones would
  wake it straight into the same error again, round after round (a hold on
  the cards, an outage, a failed login); they stay unread and the next turn
  that runs reads them with peer_read.
- Only the session that holds the peer name is woken for its messages; one
  on standby (another session took the name) is woken once for that, and
  again when it has the name back.
- When the Bridge goes away (a restart), it reconnects by itself.

Exit codes: 2 = message (wakes the session), 0 = another watcher runs,
1 = error.
"""

import asyncio
import json
import os
import sys
from pathlib import Path

# config_loader lives in the repository root
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import websockets

from bridge_time import parse_bridge_timestamp
from config_loader import bridge_target, load_config
from peer_name import process_alive, seen_since, session_name

# Claude Code reads the output as UTF-8; on Windows Python writes a pipe in the
# ANSI code page and fails on characters outside it (an arrow, an emoji)
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

# Wait between reconnects after the Bridge went away
RECONNECT_SECONDS = 5
# How long to wait at session start for the MCP client to record its name
NAME_WAIT_SECONDS = 60
# How often to check that the session still runs
SESSION_CHECK_SECONDS = 30



async def session_peer(session: str) -> str | None:
    """The name the MCP client of this session registered with.

    The client records it under the session's process id (peer_name.py),
    and Claude Code passes that id to hooks as CLAUDE_PID. At session start
    the client may still be starting, so this waits for it.
    """
    for _ in range(NAME_WAIT_SECONDS):
        name = session_name(session)
        if name:
            return name
        await asyncio.sleep(1)
    return None


async def watch(session: str, new_only: bool) -> None:
    peer = await session_peer(session)
    if peer is None:
        sys.exit("aiconnect_watch.py: this session has no AI-Connect MCP client (no name recorded)")
    bridge = load_config()["bridge"]
    uri = f"ws://{bridge_target(bridge['host'])}:{bridge['port']}"
    headers = {"Authorization": f"Bearer {bridge['token']}"}
    while True:
        try:
            async with websockets.connect(uri, additional_headers=headers) as ws:
                # Without "since" the Bridge reports no message from before, only the ones it pushes from now on
                since = None if new_only else seen_since(session)
                await ws.send(json.dumps({"type": "watch", "peer": peer, "session": session, "since": since}))
                async for raw in ws:
                    data = json.loads(raw)
                    if data.get("type") == "already_watching":
                        return
                    if data.get("type") == "error":
                        sys.exit(f"aiconnect_watch.py: Bridge refused: {data.get('error')}")
                    if data.get("type") == "message":
                        local = parse_bridge_timestamp(data["timestamp"]).astimezone().strftime("%H:%M:%S")
                        # Only the notice, not the text: peer_read delivers the text (and marks it read), so a
                        # message enters the woken session's context once, not twice (Peuqui 14.11.2026).
                        print(
                            f"AI-Connect message for {peer} [{local}] from {data['from']} "
                            f"({len(data['content'])} characters).\n"
                            "Call peer_read for all new messages, then react."
                        )
                        sys.exit(2)
        except websockets.exceptions.InvalidStatus as e:
            sys.exit(f"aiconnect_watch.py: Bridge refused the connection ({e}) - check bridge.token in config.yaml")
        except (OSError, websockets.exceptions.ConnectionClosed):
            pass
        await asyncio.sleep(RECONNECT_SECONDS)


async def end_with_session(session: str) -> None:
    """Exit once the session is gone.

    A watcher outlives its session when Claude Code ends without ending its
    hooks (on Windows it does not end their process tree); it would then
    wait, and reconnect, for nobody.
    """
    while process_alive(int(session)):
        await asyncio.sleep(SESSION_CHECK_SECONDS)
    os._exit(0)


async def run(session: str, new_only: bool) -> None:
    guard = asyncio.create_task(end_with_session(session))
    await watch(session, new_only)
    guard.cancel()


def main() -> None:
    session = os.environ.get("CLAUDE_PID")
    if session is None:
        sys.exit("aiconnect_watch.py: run by the AI-Connect plugin's hooks inside a Claude Code session (no CLAUDE_PID)")
    asyncio.run(run(session, new_only="--new-only" in sys.argv[1:]))


if __name__ == "__main__":
    main()
