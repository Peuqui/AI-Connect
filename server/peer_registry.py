"""Registry of the peers connected to the Bridge."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

PeerCallback = Callable[["Peer"], Awaitable[None]]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Peer:
    """A connected peer."""
    name: str
    ip: str
    connected_at: str
    websocket: Any = None
    # The Claude Code session the peer's client runs in (its process id), if it
    # named one: the session whose watcher is woken for the peer's messages
    session: str | None = None
    last_ping: datetime = field(default_factory=utc_now)
    # Reported by the peer itself: state ("busy", "idle", "waiting") with
    # an optional detail (e.g. what it waits for), and a free status line
    state: str = ""
    state_detail: str = ""
    state_since: str = ""
    status: str = ""


class PeerRegistry:
    """Keeps track of all connected peers."""

    def __init__(self, timeout_seconds: int = 300):
        self._peers: dict[str, Peer] = {}
        self._timeout = timeout_seconds
        self._on_leave: PeerCallback | None = None

    def on_leave(self, callback: PeerCallback) -> None:
        self._on_leave = callback

    def register(self, name: str, ip: str, websocket: Any, session: str | None) -> tuple[Peer, Peer | None]:
        """Enter a peer under the name it sent ("Host:Project"); returns it and the peer it replaced.

        If the name is already online, the new connection takes over; the
        caller tells the replaced one. Nothing is awaited between reading and
        writing the entry: an await in between let a second registration for
        the name run meanwhile, and the later one to write overwrote the other
        without telling it, which then took itself for registered (2026-12-01).
        """
        replaced = self._peers.get(name)
        peer = Peer(
            name=name,
            ip=ip,
            connected_at=utc_now().isoformat(),
            websocket=websocket,
            session=session,
        )
        self._peers[name] = peer
        return peer, replaced

    async def unregister(self, name: str) -> None:
        peer = self._peers.pop(name, None)
        if peer and self._on_leave:
            await self._on_leave(peer)

    def get(self, name: str) -> Peer | None:
        """Peer by its full name ("Host:Project")."""
        return self._peers.get(name)

    def all(self) -> list[Peer]:
        return list(self._peers.values())

    def update_ping(self, name: str) -> None:
        """Record that the peer itself sent a ping."""
        if name in self._peers:
            self._peers[name].last_ping = utc_now()

    async def cleanup_stale(self) -> list[str]:
        """Remove peers that have not pinged for longer than the timeout."""
        now = utc_now()
        stale = [
            name for name, peer in self._peers.items()
            if (now - peer.last_ping).total_seconds() > self._timeout
        ]
        for name in stale:
            await self.unregister(name)
        return stale
