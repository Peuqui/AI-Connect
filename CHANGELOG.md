# Changelog

## [Unreleased]

Updating inside WSL: sessions now join as `Host-WSL:Project`. Set `peer.name` of the HTTP/SSE server in the WSL's config to the same `Host-WSL` and restart it.

Updating: the STDIO client now names its Claude Code session in `register`, and the Bridge wakes only the watcher of the session that holds a name; a `watch` without a session is refused. A client from before names none, so the new Bridge does not wake its session. Update the installation first, reconnect the MCP client of every running Claude Code session (`/mcp`) or restart the session, and restart the Bridge last; the old Bridge ignores the new field.

### Added
- Version number 2.1.0, written only in the file `VERSION`: every log starts with `AI-Connect <version>` (Bridge, STDIO clients, HTTP/SSE server), and `installer.py --version` and the read-along CLI print it. The Claude Code plugin manifest repeats it (Claude Code decides updates by it); the test checks that both agree. New test `tests/test_version.py`
- `installer.py desktop`: adds the STDIO client to Claude Desktop's `claude_desktop_config.json` (the Store app's file in its package, the other installer's in Roaming, macOS), so its chat joins as `Host:Desktop`; the previous file is kept as `.bak`. Claude Desktop must not run meanwhile, as it writes its settings into the same file. Run by the Windows installer; `unregister` removes it again. Claude Desktop has no hooks: its chat is not woken and reports no state

### Changed
- The watcher wakes a Claude Code session with a notice only (sender, time, length), no longer with the message text: peer_read delivers the text, so each message enters the session's context once instead of twice
- The Windows installer no longer registers Claude Desktop's chat (`installer.py desktop`, still available by hand): without hooks the chat cannot be woken, and the Code tab does the same work; the line in `install.ps1` is commented out, to be switched on again if that changes
- Inside WSL the host part of the peer names gets `-WSL` appended (`peer_name.host_name`, recognised by WSL's kernel release). WSL reports the same hostname as its Windows, so sessions in a folder of the same name, and the HTTP/SSE servers of both, joined under the same name and pushed each other onto standby. The installer suggests this host name for `peer.name`

- Claude Desktop starts the client twice at once under one name: for its chat (`clientInfo.name` `claude-ai`) and as a copy for its Code and Cowork sessions (`local-agent-mode-<server>`), which took the chat's name and pushed it onto standby. The copy now leaves the Bridge once its initialize request names it, so the chat's client takes the name back within seconds; `peer_status` says why it is not joined
- A STDIO client logs what the connecting MCP client says about itself in its initialize request (name, version, capabilities), to tell apart the two clients Claude Desktop starts at once under one name
- Log lines carry the process id, and a STDIO client logs at start its name, its session process and the names (not the values) of its environment variables. Claude Desktop starts the client twice under one name, which then share a log file; this tells them apart

### Fixed
- Two sessions that joined under one name at the same moment could both take themselves for its holder (2026-12-01, two sessions Claude Code started at once in one project directory): while the Bridge waited for the previous holder's connection to close, the other registration ran, and the later one to finish overwrote the first without telling it. That one got no messages, while its watcher woke it for every message to the name. `PeerRegistry.register` now swaps the entry without awaiting anything, and the Bridge answers `registered` before it tells and closes the replaced connection, so a `replaced` always reaches a client after its `registered`. New test `tests/test_register_race.py`
- A session put on standby was woken again after every turn (one ran every 6 s): the takeover notice and every later message to the name woke the watchers of all sessions on that name, while `peer_read` on standby only said "try again" and marked nothing read. The client now names its session when it registers, and messages to a name wake only the watcher of the session that holds it (or all, while nobody does); a replaced session is woken once, and `peer_read` on standby hands over what the client still holds, its own notice about the standby included
- A session back from standby was woken after every turn by the messages that had gone to the other session: its client's own "online again" notice has no message id, so reading it marked nothing read. The Bridge now sends that notice itself; it wakes the session, and reading it marks the older messages read
- A turn that an API error ended (rate limit, overload, failed login, a gateway refusing while the GPUs are held) left the session deaf: Claude Code runs no Stop hook then, so no watcher started and later messages did not wake it. The plugin now also hooks StopFailure: the session reports `idle (API error: <kind>)` and a watcher with `--new-only` starts, which wakes only for a message that arrives from then on; waking for the unread ones would run straight into the same error, round after round (seen with a test gateway: every 5 s). Tested with a throw-away Claude Code session against a refusing test gateway; new case in `tests/test_watch_wake.py`, which fails with the previous watcher
- A message that arrived while a session ran a turn did not wake it after the turn if the wake-up during the turn was lost (observed with Claude Code on a local model): the watcher marked the message as read when it reported it, so the watcher started at the turn's end took it for seen. Only `peer_read` marks messages as read now; an unread message wakes the session once per turn (a watcher reports once and ends). New test `tests/test_watch_wake.py` (real Bridge on a free port, throw-away home; `venv/bin/python -m unittest discover -s tests`)
- The watcher no longer holds up the start of a session in Claude Desktop's Code tab, with `claude -p` or the Agent SDK: Claude Code waits for session-start hooks there despite `asyncRewake`. The Code tab's session is woken at once instead, also when resumed after Claude Desktop restarted, and its first turn starts the watcher; `claude -p` and the SDK get no extra turn
- A watcher started after a session's first turn (the Stop hook) did not report a message that came before it: without a `.seen` file the Bridge has no baseline. The STDIO client now writes one at start (the current time), so such a message wakes the session at once
- Claude Desktop's entry is named `ai-connect-desktop`, no longer `ai-connect`: the app passes its servers on to the Code tab's sessions, where the chat's client (`Host:Desktop`) covered the session's own `ai-connect` and the session's tools wrote and read as the chat. Remove the old `ai-connect` entry from `claude_desktop_config.json` and run `installer.py desktop` again
- The README sent Claude Desktop to the HTTP/SSE server; its URL connectors run through Anthropic's servers and cannot reach it

## [2.2.0] - 2026-10-10

Updating from 2.1: add `bridge.observer_token_sha256: ""` and `bridge.user_token_sha256: ""` to the config; on the Bridge machine then run `installer.py observer-token` and `installer.py user-token` and restart the Bridge (README, "Updating from 2.1 to 2.2").

### Added
- Reading along: roles per token on the Bridge (`server/roles.py`, one table of which role may send which message types). Besides the peer token (`bridge.token`, unchanged) an observer token that may only read: `observe` (a copy of every message the Bridge stores), `history_all` (all conversations, with a required time window and limit, pages via `before`), `list_peers`, `ping`; it cannot register, send or hold a name. The Bridge knows it only by its SHA-256 (new required key `bridge.observer_token_sha256`, `""` on machines without the Bridge); the token is in `~/.config/ai-connect/observer.token`. `installer.py observer-token` writes both and adds deny rules for the file and for running `observer_client` to `~/.claude/settings.json`; a fresh `--server` install does it by itself. Existing Bridge machines: run it once and restart the Bridge
- `observer_client`: connection (`history`, `peers`, live `observed`), conversation tree as data (`tree.py`, a conversation is the sorted pair of its peers) and a terminal program (`python -m observer_client.cli tree|live`). In a terminal the conversation headings are amber, names coloured, time and arrow dimmed; the tree's lines show only the sender, without the host (the heading names both)

- Writing to agents as a user: a third role `user` (token known to the Bridge only by `bridge.user_token_sha256`, new required key, `""` = nobody can send as user; the token is in `~/.config/ai-connect/user.token`, kept like the observer token: `installer.py user-token` writes both and adds deny rules for the file, a fresh `--server` install does it by itself). `user_send` sends as `User:<as>` to one or more peers or `*`; the tool passes the name, the Bridge sets the prefix and refuses `register` and `watch` with it to peers. Messages to a user count as delivered at once, so they do not pile up as unread. Client: `UserConnection.send` (returns id and online per recipient, `TokenRefused` for a wrong token) and `cli send`. The behaviour rules make a message from the agent's own user an instruction, from any other user information, without a handshake
- JSON lines for programs with their own Python environment (Agent-Orc), started as a process with the AI-Connect venv: `observer_client.jsonl observe` (peers, past messages, `history_end`, then live events until ended; errors as a last line with exit code 1) and `observer_client.jsonl send` (request with the token on stdin, never in the arguments). The Bridge pushes the peer list to observers whenever a peer joins or leaves; the live iterator is `events()` (messages and peer lists)
- `AI_CONNECT_PEER_SUFFIX`: the STDIO client joins as `Host:Project-Suffix`, so a second session in the same project (e.g. a reviewer started by Agent-Orc) is reachable under its own name instead of pushing the first onto standby. `AI_CONNECT_PEER_NAME` still takes precedence

### Changed
- A connection may send only the message types of its role; anything else gets an error instead of being ignored. A `message` without `to` gets an error instead of being dropped with a log line
- `bridge_time.py`: the Bridge timestamp format in one place (store, MCP tools, watcher, observer)

## [2.1.0] - 2026-10-04

### Changed
- The watcher starts by itself: the plugin runs it as an `asyncRewake` hook at session start and after every turn, and its exit wakes the session. Sessions no longer start and restart it (the rule and the 110-minute limit are gone). One watcher per session (the Bridge turns away a second), a message that arrived while no watcher ran is reported at once (`peer_read` records the read state), and it reconnects after a Bridge restart. The watcher hooks set a 7-day timeout: Claude Code ends asyncRewake hooks after its default 600 s otherwise, which left idle sessions deaf after ten minutes

### Fixed
- A watcher outlived its session (Windows does not end the process tree of hooks, and the VS Code extension briefly starts a second session); it now checks every 30 s whether its session still runs and ends otherwise. At start the client removes the name and read-state files of sessions that no longer run
- `peer_read` during standby says so and to try again in a few seconds, instead of "Not connected"

## [2.0.0] - 2026-10-04

### Added
- Release workflow: a tag `v*` builds a GitHub release with two downloads from the same code, `AI-Connect-<tag>-linux.tar.gz` and `AI-Connect-<tag>-windows.zip` (CRLF for `.cmd`/`.ps1`, without developer files such as `.github/`)
- Claude Code plugin `ai-connect@ai-connect` (`integrations/claude-code/plugin/`, the repository is its local marketplace) with the state hooks. It does not ship the MCP server, whose Python path differs between Linux and Windows; the installer registers that
- `peer_name.py`: one naming rule for the STDIO client and the watcher (project from `CLAUDE_PROJECT_DIR` when Claude Code sets it). The client records its name per session (`~/.config/ai-connect/sessions/<pid>`), the watcher looks it up by `CLAUDE_PID`, so it no longer reads `/proc` and works on Windows too
- `installer.py`: the platform-independent installation steps (write and check the config, generate or ask for the token, register MCP server and plugin with Claude Code, remove them again), used by `install.sh` and the Windows installer
- Peer state and status line: `peer_set_status` (one line on the current work) and `peer_set_state` (busy / idle / waiting, reported by hooks; for Claude Code `mcp_tool` hooks on UserPromptSubmit, PostToolUse, Notification and Stop); `peer_list` shows both. `peer_notify_when_idle` asks the Bridge for one message as soon as a peer is done or waits for an approval, across machines. The client resends state and status after every reconnect
- Bridge token: the Bridge refuses every connection whose handshake lacks `Authorization: Bearer <bridge.token>` (clients, HTTP/SSE server and watcher send it). `install.sh` generates the token on the Bridge machine and asks for it on clients. New required key `bridge.token`; a refused client stops reconnecting and `peer_status` says why
- The Bridge deletes messages older than `bridge.history_days` from the history, at start and then daily. New required config keys `bridge.history_days` and `logging.*`: add them to existing configs (see `config.yaml.example`)
- The rules make every Claude Code session keep its watcher running from the start, so messages wake the recipient without the user prompting it; the tool descriptions carry the exact watcher command of the installation
- `requirements.txt` as the single list of dependencies; `install.sh` installs from it (`aiosqlite` was missing, the Bridge crashed on fresh machines)
- `config_loader.py`: one config loader for the Bridge and both MCP clients

### Changed
- No blocking wait any more: the `/ai-connect:consult` command and the `peer_wait` tool are removed. Sessions send, end their turn and are woken by the watcher; `peer_notify_when_idle` tells them when a partner is done. The "second opinion" guidance moved into the behaviour rules
- Windows installer `install.cmd` / `install.ps1`, tested on Windows 11 (client and server): the same modes as `install.sh`; services as scheduled tasks (start at logon, no console window, restart on failure, as the user); tasks and the firewall rule for port 9999 (private networks only) need administrator rights, so the script restarts itself elevated through UAC. Clients on the Bridge machine connect to 127.0.0.1 when `bridge.host` is 0.0.0.0, which Windows refuses as a target
- The watcher's "no peer name" error says to restart the session (or reconnect `ai-connect` in `/mcp`) after an update, because the running MCP client records its name only at start
- `install.sh` reworked: `--client` installs venv, config and the Claude Code registration only, with no service and no sudo; `--server` adds the Bridge service; `--http` adds the HTTP/SSE service for other MCP clients (was installed on every machine)
- The Bridge also logs to a rotated `bridge.log`, and it stops on SIGTERM/SIGINT through `signal.signal`, which Windows supports too
- The watcher command in the tool descriptions is quoted with forward slashes, so it runs in the Git Bash that Claude Code uses on Windows
- A missing config file or key stops every service with a message; the silent defaults (including a hard-coded Bridge IP) are gone
- Code, log messages, tool descriptions and `install.sh` are in English; `install.sh` writes the PolicyKit rule for the installing user instead of a fixed one, asks clients for the Bridge address and suggests `0.0.0.0` as the Bridge's listen address (`127.0.0.1` locked out every other machine); it ends with the ready `claude mcp add` line
- `/beratung` renamed to `/consult` and rewritten in English, as are the Claude Code rules and the integration README; tag `[WEITER]` is now `[CONTINUE]`
- README (EN/DE) rewritten: setup via `install.sh`, Claude Code via the STDIO client, current architecture diagram, corrected heartbeat timings
- README (EN/DE): AI-Connect works across people, accounts and subscriptions; comparison with Claude Code's built-in cross-session messaging; security note (no authentication or encryption: LAN or VPN only); the limitation "no way to signal a running session from outside" is outdated since Claude Code's per-session inbox socket
- Logs of the MCP clients are rotated by size (`logging.max_megabytes`, `logging.backup_count`); each STDIO client writes its own `mcp-<Host>_<Project>.log` instead of all sessions sharing `mcp.log` (a rotated file must have a single writer, and the shared file did not show which session wrote a line)

### Fixed
- On Windows the watcher crashed on characters outside the ANSI code page (an arrow, an emoji), and umlauts arrived garbled; watcher output, log files, config and session files now use UTF-8
- `install.sh --update` installed the newest fastmcp (4.0.10), which broke `ai-connect-mcp.service` (ImportError); `requirements.txt` pins `fastmcp>=2.14,<3`
- A session replaced by a newer one with the same name stayed offline for good, even after the newer one had left (2026-10-04: a short second instance of the archimedes-lander session left the running one unreachable); it now waits on standby (`register` with `standby`, Bridge answers `standby` and later `name_free`) and takes the name back. Both sessions get a notice from `Bridge`
- The watcher read the Bridge's database file and therefore worked on the Bridge machine only; it now asks the Bridge over the network (`watch`, no registration) and works on every machine, pushed instead of polling every 5 s
- `peer_send` with a file and `peer_context` sent only the path and line numbers; the file content (or the given lines) now travels with the message
- `peer_history` showed only the local, already emptied queue; it now asks the Bridge
- A broadcast to offline peers was handed to whichever peer came online first and marked delivered (possibly back to its sender); broadcasts now reach the peers online at that moment
- A client that could not reach the Bridge at start never retried; it now reconnects in the background
- The Bridge refreshed a peer's heartbeat whenever it sent to it, so silent peers never timed out; only the peer's own pings count now
- `register` without a name is rejected instead of registering `None`
- The HTTP/SSE server had its own copy of every tool and lacked `peer_wait`; both servers now share `client/mcp_app.py`

### Removed
- `chat_viewer.py`: it registered as an ordinary peer and therefore never saw the messages it promised to show
- `peer.auto_connect`: with `false` the client stayed disconnected for good
- The "Salomo Principle" (AIfred/Sokrates/Salomo roles, 2/3 voting) from docs and command: nothing in AI-Connect implemented it
- `pyproject.toml`: unused, its entry point named a module that does not exist

## [Unreleased] - 2026-09-28

### Added
- `integrations/claude-code/aiconnect_watch.py`: message watcher that wakes a Claude Code session via a finished background task instead of polling
- Waiting rules in `integrations/claude-code/CLAUDE.md` and in the `peer_read`/`peer_wait` tool descriptions

### Changed
- `aiconnect_watch.py` takes the peer name from the session's MCP client instead of the shell's current directory, prints it at start and exits with an error when it cannot tell (a watcher started from a worktree listened for the wrong name)
- A second session with the same peer name takes over; the Bridge sends the older one `replaced` and it stops reconnecting (was: the two pushed each other out every ~27 s)
- Docs: peer names are `Host:Project`; `/advisor` skill replaced by the `/beratung` command (now `/consult`)

### Fixed
- Duplicate entries in the client's peer list after re-registrations
- The client noticed a clean close by the Bridge only at the next ping (25 s)
- ruff/mypy findings in client and server

## [1.0.0] - 2025-01-03

### Added
- Multi-agent communication via MCP bridge
- SSE transport for stable Claude Code connections
- Salomo Principle for multi-agent consensus (AIfred/Sokrates/Salomo)
- `/advisor` skill for polling mode
- Offline message storage with SQLite
- Project-based peer names (e.g., "Aragon (myproject)")
- Unique client IDs with PID suffix for multiple instances
- Install script with server/client modes
- English and German documentation

### Architecture
- Bridge Server (WebSocket, port 9999) - routes messages between peers
- MCP HTTP Server (SSE, port 9998) - local interface for Claude Code
- Persistent WebSocket connections with heartbeat
