"""The platform-independent steps of the AI-Connect installation.

install.sh (Linux) and install.ps1 (Windows) create the venv, install the
dependencies and set up the services. Everything else happens here, run
with the venv's Python, so it is written once for both:

    installer.py config --server   # Bridge machine: write the config, generate the token
    installer.py config --client   # every other machine: write the config, ask for the token
    installer.py observer-token    # Bridge machine: (re)generate the observer token
    installer.py user-token        # Bridge machine: (re)generate the user token
    installer.py claude            # register the MCP server and the plugin with Claude Code
    installer.py desktop           # register the MCP server with Claude Desktop's chat
    installer.py unregister        # remove them from Claude Code and Claude Desktop again
"""

import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

from config_loader import CONFIG_PATH, OBSERVER_TOKEN_PATH, USER_TOKEN_PATH, version
from peer_name import host_name
from server.roles import token_sha256

REPO = Path(__file__).resolve().parent
CONFIG_EXAMPLE = REPO / "config.yaml.example"
MCP_SERVER = "ai-connect"
MARKETPLACE = "ai-connect"
PLUGIN = "ai-connect@ai-connect"
# What `claude mcp remove` says when there is nothing to remove
NOT_REGISTERED = "No MCP server named"
# Claude Desktop's file of MCP servers, and the project part of its chat's peer
# name: all its chats share one client, so one name per machine
DESKTOP_CONFIG = "claude_desktop_config.json"
DESKTOP_PROJECT = "Desktop"
# Not MCP_SERVER: Claude Desktop passes its servers on to the Code tab's sessions, where the same
# server name would cover the session's own client (named by its project) with the chat's.
DESKTOP_MCP_SERVER = "ai-connect-desktop"
CLAUDE_SETTINGS = Path.home() / ".claude" / "settings.json"
# Reading all traffic and writing as a user are the user's tools: agents run
# as the same user and could read the token files or run the observer
# program; these keep Claude Code from doing it by accident (not against an
# agent set on it).
# In Claude Code rules "/path" is relative to the settings file, "~/path" to home
TOKEN_DENY_RULES = [
    rule
    for path in (OBSERVER_TOKEN_PATH, USER_TOKEN_PATH)
    for rule in (f"Read(~/{path.relative_to(Path.home()).as_posix()})", f"Bash(*{path.name}*)")
] + ["Bash(*observer_client*)"]


def _dotted_keys(tree: dict, prefix: str = "") -> set[str]:
    keys = set()
    for key, value in tree.items():
        path = f"{prefix}{key}"
        keys |= _dotted_keys(value, f"{path}.") if isinstance(value, dict) else {path}
    return keys


def _example() -> dict:
    with open(CONFIG_EXAMPLE, encoding="utf-8") as f:
        return yaml.safe_load(f)


def check_config() -> None:
    """Stop with a list of the keys config.yaml lacks compared to the template."""
    with open(CONFIG_PATH, encoding="utf-8") as f:
        missing = _dotted_keys(_example()) - _dotted_keys(yaml.safe_load(f))
    if missing:
        sys.exit(
            f"{CONFIG_PATH} lacks: {', '.join(sorted(missing))}\n"
            f"Add them as in {CONFIG_EXAMPLE} and run the installer again."
        )


def _ask(question: str, default: str | None = None) -> str:
    answer = input(f"  {question}" + (f" [{default}]" if default else "") + ": ").strip()
    if answer:
        return answer
    if default is None:
        sys.exit(f"No answer to '{question}'. Aborted.")
    return default


def write_config(server: bool) -> None:
    """Write config.yaml from the template; an existing one is only checked."""
    if CONFIG_PATH.exists():
        check_config()
        print(f"  Config kept: {CONFIG_PATH}")
        return

    config = _example()
    # Name of this machine's HTTP/SSE server; Claude Code sessions name
    # themselves Host:Project
    config["peer"]["name"] = _ask("Peer name of this machine's HTTP/SSE server", host_name())
    if server:
        # On the Bridge machine bridge.host is both the listen address and,
        # mapped by config_loader.bridge_target, the local clients' target;
        # 127.0.0.1 would lock out every other machine
        config["bridge"]["host"] = _ask("Bridge listen address", "0.0.0.0")
        config["bridge"]["token"] = secrets.token_hex(32)
        print(f"  Bridge token, enter it on every client machine: {config['bridge']['token']}")
    else:
        config["bridge"]["host"] = _ask("IP or hostname of the Bridge machine")
        config["bridge"]["token"] = _ask("Bridge token (bridge.token in the Bridge machine's config)")

    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    _save_config(config)
    print(f"  Config written: {CONFIG_PATH}")
    if server:
        for role in TOKEN_PATHS:
            create_token(role)


def _save_config(config: dict) -> None:
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        yaml.safe_dump(config, f, sort_keys=False)
    # The token is a secret; on Windows this only clears the read-only flag
    CONFIG_PATH.chmod(0o600)


# Role -> token file; the config key of its hash is bridge.<role>_token_sha256
TOKEN_PATHS = {"observer": OBSERVER_TOKEN_PATH, "user": USER_TOKEN_PATH}


def create_token(role: str) -> None:
    """Write a new token of the role to its file, its hash into the config, and deny agents reading it.

    The Bridge only learns the hash; the token stays in its own file for the
    person's tools (reading all traffic, writing as a user). A new token
    locks out the old one once the Bridge restarts.
    """
    path = TOKEN_PATHS[role]
    token = secrets.token_hex(32)
    path.write_text(token + "\n", encoding="utf-8")
    path.chmod(0o600)
    with open(CONFIG_PATH, encoding="utf-8") as f:
        config = yaml.safe_load(f)
    config["bridge"][f"{role}_token_sha256"] = token_sha256(token)
    _save_config(config)
    print(f"  {role.capitalize()} token written: {path} (restart the Bridge to use it)")
    _deny_tokens_to_claude()


def _deny_tokens_to_claude() -> None:
    if not CLAUDE_SETTINGS.exists():
        print(f"  {CLAUDE_SETTINGS} not found; add these deny rules once Claude Code is installed:")
        print("    " + ", ".join(TOKEN_DENY_RULES))
        return
    with open(CLAUDE_SETTINGS, encoding="utf-8") as f:
        settings = json.load(f)
    deny = settings.setdefault("permissions", {}).setdefault("deny", [])
    added = [rule for rule in TOKEN_DENY_RULES if rule not in deny]
    if not added:
        return
    deny.extend(added)
    with open(CLAUDE_SETTINGS, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"  Claude Code may not read the token files or run observer_client: {', '.join(added)} in {CLAUDE_SETTINGS}")


def _find_claude() -> str | None:
    """Claude Code's CLI: from PATH, else where its native installer puts it.

    On Windows the native installer does not add ~/.local/bin to PATH.
    """
    found = shutil.which("claude")
    if found:
        return found
    native = Path.home() / ".local" / "bin" / ("claude.exe" if sys.platform == "win32" else "claude")
    if native.exists():
        print(f"  {native} is not in PATH; using it directly. Add {native.parent} to PATH for the terminal.")
        return str(native)
    return None


def _claude(claude: str, *args: str) -> subprocess.CompletedProcess:
    # check=False: the callers judge the return code themselves (see _check)
    return subprocess.run([claude, *args], capture_output=True, text=True, check=False)


def _check(result: subprocess.CompletedProcess, what: str) -> None:
    if result.returncode != 0:
        sys.exit(f"{what} failed:\n{result.stdout}{result.stderr}")


def _client_command() -> tuple[str, str]:
    """This venv's Python and the STDIO client, as Claude Code and Claude Desktop start it."""
    # abspath, not resolve(): resolving follows the venv's symlink to the system Python
    return os.path.abspath(sys.executable), str(REPO / "client" / "server.py")


def register_claude() -> None:
    """Register the MCP server (with this venv's Python) and the plugin with Claude Code."""
    claude = _find_claude()
    if claude is None:
        print(
            "  Claude Code not found in PATH. Once it is installed, run:\n"
            f'    "{os.path.abspath(sys.executable)}" "{REPO / "installer.py"}" claude'
        )
        return

    # Replace an existing registration, so a moved repository or a new venv
    # takes effect
    removed = _claude(claude, "mcp", "remove", "-s", "user", MCP_SERVER)
    if removed.returncode != 0 and NOT_REGISTERED not in removed.stdout + removed.stderr:
        _check(removed, "claude mcp remove")
    python, server = _client_command()
    _check(_claude(claude, "mcp", "add", "-s", "user", MCP_SERVER, "--", python, server), "claude mcp add")
    print(f"  MCP server '{MCP_SERVER}' registered: {python}")

    marketplaces = {m["name"] for m in json.loads(_claude(claude, "plugin", "marketplace", "list", "--json").stdout)}
    if MARKETPLACE in marketplaces:
        _check(_claude(claude, "plugin", "marketplace", "update", MARKETPLACE), "claude plugin marketplace update")
    else:
        _check(_claude(claude, "plugin", "marketplace", "add", str(REPO)), "claude plugin marketplace add")

    plugins = {p["id"] for p in json.loads(_claude(claude, "plugin", "list", "--json").stdout)}
    if PLUGIN in plugins:
        _check(_claude(claude, "plugin", "update", PLUGIN), "claude plugin update")
    else:
        _check(_claude(claude, "plugin", "install", PLUGIN), "claude plugin install")
    print(f"  Plugin {PLUGIN} installed (state hooks); new sessions pick it up")


def unregister_claude() -> None:
    """Remove the MCP server, the plugin and the marketplace from Claude Code."""
    claude = _find_claude()
    if claude is None:
        print("  Claude Code not found in PATH, nothing to remove there")
        return
    removed = _claude(claude, "mcp", "remove", "-s", "user", MCP_SERVER)
    if removed.returncode != 0 and NOT_REGISTERED not in removed.stdout + removed.stderr:
        _check(removed, "claude mcp remove")
    if PLUGIN in {p["id"] for p in json.loads(_claude(claude, "plugin", "list", "--json").stdout)}:
        _check(_claude(claude, "plugin", "uninstall", PLUGIN), "claude plugin uninstall")
    if MARKETPLACE in {m["name"] for m in json.loads(_claude(claude, "plugin", "marketplace", "list", "--json").stdout)}:
        _check(_claude(claude, "plugin", "marketplace", "remove", MARKETPLACE), "claude plugin marketplace remove")
    print("  AI-Connect removed from Claude Code")


def _desktop_config_dirs() -> list[Path]:
    """The folders where an installed Claude Desktop keeps its config.

    The Store app (MSIX) redirects its Roaming folder into its package, where
    it alone sees it; the other Windows installer uses Roaming itself. There
    is no Claude Desktop for Linux.
    """
    candidates: list[Path]
    if sys.platform == "win32":
        packages = Path(os.environ["LOCALAPPDATA"]) / "Packages"
        candidates = [*packages.glob("Claude_*/LocalCache/Roaming/Claude"), Path(os.environ["APPDATA"]) / "Claude"]
    elif sys.platform == "darwin":
        candidates = [Path.home() / "Library" / "Application Support" / "Claude"]
    else:
        candidates = []
    return [folder for folder in candidates if folder.is_dir()]


def _write_desktop_config(path: Path, config: dict) -> None:
    # The file holds the app's own settings too: keep the previous one
    if path.exists():
        shutil.copy2(path, path.with_name(f"{path.name}.bak"))
    path.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def register_desktop() -> None:
    """Add the STDIO client to Claude Desktop, so its chat joins as Host:Desktop.

    Claude Desktop has no hooks: its chat is not woken by a message and
    reports no state, it reads its messages when asked to. The app writes its
    settings into the same file, so it must not run meanwhile: it would write
    its own copy back without the entry.
    """
    folders = _desktop_config_dirs()
    if not folders:
        print("  Claude Desktop not found, nothing to register there")
        return
    if len(folders) > 1:
        listed = "\n".join(f"    {folder}" for folder in folders)
        sys.exit(f"Claude Desktop keeps a config in several folders; which one it uses is unclear:\n{listed}")
    path = folders[0] / DESKTOP_CONFIG
    config = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    python, server = _client_command()
    name = f"{host_name()}:{DESKTOP_PROJECT}"
    config.setdefault("mcpServers", {})[DESKTOP_MCP_SERVER] = {
        "command": python,
        "args": [server],
        "env": {"AI_CONNECT_PEER_NAME": name},
    }
    _write_desktop_config(path, config)
    print(f"  MCP server '{DESKTOP_MCP_SERVER}' registered with Claude Desktop as {name}: {path}")
    print("  Start Claude Desktop to load it. Was it running? Quit it completely (also in the tray) and run this again")


def unregister_desktop() -> None:
    """Remove the STDIO client from Claude Desktop."""
    for folder in _desktop_config_dirs():
        path = folder / DESKTOP_CONFIG
        if not path.exists():
            continue
        config = json.loads(path.read_text(encoding="utf-8"))
        if DESKTOP_MCP_SERVER in config.get("mcpServers", {}):
            del config["mcpServers"][DESKTOP_MCP_SERVER]
            _write_desktop_config(path, config)
            print(f"  AI-Connect removed from Claude Desktop: {path}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"AI-Connect {version()}")
    steps = parser.add_subparsers(dest="step", required=True)
    config = steps.add_parser("config", help="write or check ~/.config/ai-connect/config.yaml")
    mode = config.add_mutually_exclusive_group(required=True)
    mode.add_argument("--server", action="store_true", help="Bridge machine: generate the token")
    mode.add_argument("--client", action="store_true", help="other machines: ask for the token")
    steps.add_parser("observer-token", help="Bridge machine: generate the token for reading all traffic")
    steps.add_parser("user-token", help="Bridge machine: generate the token for writing to agents as a user")
    steps.add_parser("claude", help="register the MCP server and the plugin with Claude Code")
    steps.add_parser("desktop", help="register the MCP server with Claude Desktop's chat")
    steps.add_parser("unregister", help="remove the MCP server and the plugin from Claude Code and Claude Desktop")
    args = parser.parse_args()

    if args.step == "config":
        write_config(server=args.server)
    elif args.step in ("observer-token", "user-token"):
        create_token(args.step.removesuffix("-token"))
    elif args.step == "claude":
        register_claude()
    elif args.step == "desktop":
        register_desktop()
    else:
        unregister_claude()
        unregister_desktop()


if __name__ == "__main__":
    main()
