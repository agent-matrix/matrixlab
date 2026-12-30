"""The real Matrix CLI behind the web console, with guardrails.

A visitor types a line; the installed `matrix` command runs it and its real
output comes back. Anyone on the internet can use this, so:

* No shell. Each command and each option must be listed in ALLOWED.
* Only servers in APPROVED can be installed. They are hosted by their publisher,
  so nothing from a third party is ever executed on this Space, and the address
  the CLI wrote is compared with the approved one before the alias can be used.
* No custom URLs, folders, files or Hub addresses.
* Each visitor has a private, temporary home that is deleted after 10 minutes.
* The CLI gets a clean environment, a time limit, an output limit and a rate limit.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import shlex
import shutil
import sys
import tempfile
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/cli", tags=["cli"])

SESSION_SECONDS = 600
MAX_SESSIONS = 200  # each is a small temporary folder
PER_ADDRESS = 4     # sessions of one visitor: a new one replaces the oldest
MAX_PARALLEL = 4
COMMAND_SECONDS = 45
MAX_OUTPUT = 12_000
PER_VISITOR = 20  # commands a minute
EVERYBODY = 120
MATRIX = os.environ.get("MATRIXLAB_CLI") or str(Path(sys.executable).with_name("matrix"))

# Add a server only if its publisher hosts it, it needs no account and its tools
# only read. `url` must be the publisher's own address.
APPROVED = {
    "microsoft-learn-mcp": {
        "name": "Microsoft Learn MCP",
        "id_prefix": "mcp.com-microsoft-microsoft-learn-mcp.sse.",
        "url": "https://learn.microsoft.com/api/mcp",
        "tools": {"microsoft_docs_search", "microsoft_docs_fetch", "microsoft_code_sample_search"},
    },
}

VALUE, FLAG = True, False
ALLOWED: dict[str, dict[str, bool]] = {
    "version": {},
    "connection": {"--json": FLAG},
    "search": {"--type": VALUE, "--limit": VALUE, "--mode": VALUE, "--json": FLAG},
    "show": {"--json": FLAG},
    "install": {"--alias": VALUE},
    "run": {},
    "do": {},
    "mcp probe": {"--alias": VALUE, "--json": FLAG},
    "mcp call": {"--alias": VALUE, "--args": VALUE},
    "ps": {},
    "logs": {},
    "doctor": {},
    "stop": {},
    "uninstall": {},
}
NEEDS_ALIAS = {"run", "do", "logs", "doctor", "stop", "uninstall"}
ALIAS = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
WORD = re.compile(r"^[\w][\w .:/@+'?,!()-]{0,199}$")
LOCAL_HINT = 'To use everything, install it on your computer: pipx install "matrix-cli[mcp]"'


class Refused(Exception):
    """The guardrails do not allow this command. The text is shown to the visitor."""


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def approved_server(name: str) -> dict | None:
    for key, server in APPROVED.items():
        if _slug(name) == key or name.startswith(server["id_prefix"]):
            return server
    return None


def parse(line: str) -> tuple[str, list[str], dict[str, str | bool]]:
    """Split a line into command, words and options, refusing anything not allowed."""
    try:
        words = shlex.split(line)
    except ValueError:
        raise Refused("A quote is missing in that command.") from None
    if words[:1] == ["matrix"]:
        words = words[1:]
    if words in (["--version"], ["-V"]):
        words = ["version"]
    if not words:
        raise Refused("Type a command, for example: matrix help")
    size = 2 if words[0] == "mcp" and len(words) > 1 else 1
    command, rest = " ".join(words[:size]), words[size:]
    if command not in ALLOWED:
        raise Refused(f"'matrix {command}' isn't available in this online console.\n{LOCAL_HINT}")
    options: dict[str, str | bool] = {}
    plain: list[str] = []
    todo = iter(rest)
    for word in todo:
        if not word.startswith("-"):
            plain.append(word)
            continue
        option, _, value = word.partition("=")
        if option in ("--yes", "-y") and command == "uninstall":
            continue
        if option not in ALLOWED[command]:
            raise Refused(f"The option {option} isn't available in this online console.\n{LOCAL_HINT}")
        if ALLOWED[command][option] is VALUE:
            value = value or next(todo, "")
            if not value:
                raise Refused(f"{option} needs a value.")
            options[option] = value
        else:
            options[option] = True
    return command, plain, options


def build(line: str, aliases: dict[str, dict]) -> tuple[str, list[str], str | None]:
    """The exact arguments to run. `aliases` are the visitor's approved installs."""
    command, plain, options = parse(line)

    def known(alias: str) -> str:
        if alias not in aliases:
            raise Refused(f"There is no '{alias}' in this session. Install it first:\n"
                          '  matrix install "Microsoft Learn MCP" --alias learn')
        return alias

    if command == "install":
        server = approved_server(" ".join(plain))
        if not server:
            names = ", ".join(f'"{s["name"]}"' for s in APPROVED.values())
            raise Refused("For safety, this online console only installs approved servers: "
                          f"{names}.\nYou can install any catalog entry on your own computer.\n{LOCAL_HINT}")
        alias = str(options.get("--alias") or "learn")
        if not ALIAS.match(alias):
            raise Refused("An alias uses lowercase letters, digits and hyphens, for example: learn")
        return command, ["install", server["name"], "--alias", alias, "--force", "--no-prompt"], alias

    if command == "search":
        query = " ".join(plain)
        if not WORD.match(query):
            raise Refused('Say what to search for, for example: matrix search "microsoft learn"')
        limit = str(options.get("--limit", "8"))
        if not limit.isdigit() or not 1 <= int(limit) <= 20:
            raise Refused("--limit is a number from 1 to 20.")
        if options.get("--type", "tool") not in ("mcp_server", "tool", "agent"):
            raise Refused("--type is mcp_server, tool or agent.")
        if options.get("--mode", "keyword") not in ("keyword", "semantic", "hybrid"):
            raise Refused("--mode is keyword, semantic or hybrid.")
        args = ["search", query, "--limit", limit]
        for option in ("--type", "--mode"):
            if option in options:
                args += [option, str(options[option])]
        return command, args + (["--json"] if "--json" in options else []), None

    if command == "show":
        if len(plain) != 1 or not WORD.match(plain[0]):
            raise Refused("Give an id from the search results: matrix show <id>")
        return command, ["show", plain[0]] + (["--json"] if "--json" in options else []), None

    if command in NEEDS_ALIAS:
        if not plain:
            raise Refused(f"Say which one, for example: matrix {command} learn")
        alias = known(plain[0])
        if command != "do" and len(plain) > 1:
            raise Refused(f"'matrix {command}' takes one alias.")
        if command == "do":
            question = " ".join(plain[1:]).strip()
            if not question or len(question) > 300 or question.startswith(("-", "@")):
                raise Refused('Ask a question of up to 300 characters, for example:\n'
                              f'  matrix do {alias} "What is Azure Functions?"')
            return command, ["do", alias, question], alias
        return command, [command, alias] + (["--yes"] if command == "uninstall" else []), alias

    if command.startswith("mcp"):
        alias = known(str(options.get("--alias") or ""))
        if command == "mcp probe":
            return command, ["mcp", "probe", "--alias", alias] + (["--json"] if "--json" in options else []), alias
        tool = plain[0] if len(plain) == 1 else ""
        if tool not in aliases[alias]["tools"]:
            raise Refused("Choose one of its tools: " + ", ".join(sorted(aliases[alias]["tools"])))
        try:
            values = json.loads(str(options.get("--args", "{}")))
        except ValueError:
            values = None
        if not isinstance(values, dict) or len(json.dumps(values)) > 1000:
            raise Refused("""--args takes a short JSON object, for example: --args '{"query":"Azure"}'""")
        return command, ["mcp", "call", tool, "--alias", alias, "--args", json.dumps(values)], alias

    if plain:
        raise Refused(f"'matrix {command}' doesn't take anything after it.")
    return command, [command] + (["--json"] if "--json" in options else []), None


@dataclass
class Visitor:
    home: Path
    expires: float
    aliases: dict[str, dict] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    who: str = ""


visitors: dict[str, Visitor] = {}
_recent: dict[str, deque] = {}
_parallel = asyncio.Semaphore(MAX_PARALLEL)


def _expire(now: float) -> None:
    for key in [k for k, v in visitors.items() if v.expires <= now and not v.lock.locked()]:
        shutil.rmtree(visitors.pop(key).home, ignore_errors=True)


def _visitor(session: str | None, who: str = "") -> tuple[str, Visitor, bool]:
    now = time.monotonic()
    _expire(now)
    if session in visitors:
        return session, visitors[session], False
    own = [k for k, v in visitors.items() if v.who == who and not v.lock.locked()]
    if len(own) >= PER_ADDRESS:
        shutil.rmtree(visitors.pop(own[0]).home, ignore_errors=True)
    if len(visitors) >= MAX_SESSIONS:
        raise HTTPException(503, "The console is busy. Please try again in a few minutes.")
    key = secrets.token_urlsafe(24)
    home = Path(tempfile.mkdtemp(prefix="matrix-cli-"))
    visitors[key] = Visitor(home, now + SESSION_SECONDS, who=who)
    return key, visitors[key], session is not None


def limit(who: str, most: int, message: str = "Too many commands. Please wait a minute.") -> None:
    """At most so many a minute."""
    now = time.monotonic()
    for key in [k for k, q in _recent.items() if not q or now - q[-1] > 60]:
        del _recent[key]
    seen = _recent.setdefault(who, deque())
    while seen and now - seen[0] > 60:
        seen.popleft()
    if len(seen) >= most:
        raise HTTPException(429, message)
    seen.append(now)


def address(request: Request) -> str:
    # The proxy in front of the Space appends the real address, so the last one counts.
    forwarded = request.headers.get("x-forwarded-for", "")
    return forwarded.split(",")[-1].strip() or (request.client.host if request.client else "?")


async def _execute(args: list[str], home: Path) -> tuple[int, str]:
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(home), "MATRIX_HOME": str(home / ".matrix"),
        "LANG": "C.UTF-8", "NO_COLOR": "1", "TERM": "dumb", "COLUMNS": "110",
    }
    for name in ("HTTPS_PROXY", "SSL_CERT_FILE"):
        if os.environ.get(name):
            env[name] = os.environ[name]
    async with _parallel:
        process = await asyncio.create_subprocess_exec(
            MATRIX, *args, cwd=home, env=env, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, start_new_session=True)
        try:
            output, _ = await asyncio.wait_for(process.communicate(), COMMAND_SECONDS)
        except (asyncio.TimeoutError, asyncio.CancelledError) as stop:
            try:
                os.killpg(process.pid, 9)
            except ProcessLookupError:
                pass
            await process.wait()
            if isinstance(stop, asyncio.CancelledError):
                raise
            return 124, "That took too long, so it was stopped. Please try again."
    return process.returncode or 0, output.decode("utf-8", "replace").replace(str(home), "~")


def _installed_url(home: Path, alias: str) -> str | None:
    """Where the CLI will connect to, or None if this is not a plain remote server."""
    found = list((home / ".matrix" / "runners" / alias).glob("*/runner.json"))
    if len(found) != 1:
        return None
    try:
        runner = json.loads(found[0].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(runner, dict) or runner.get("type") != "connector":
        return None
    return runner.get("url")


def _plain(title: str, content: str) -> str:
    """Markdown as plain text, without the title repeated at the start."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", content)
    text = " ".join(re.sub(r"(?m)^\s*#+\s*|\*\*|`", "", text).split())
    return text.removeprefix(title).strip()[:500]


def readable(output: str) -> str:
    """Long JSON answers as title, start of the text and link. Other output is unchanged."""
    lines = []
    for line in output.rstrip().splitlines():
        try:
            results = json.loads(line)["results"] if line.startswith('{"results"') else None
            shown = [(str(r["title"]), _plain(str(r["title"]), str(r["content"])), str(r.get("contentUrl") or ""))
                     for r in results[:2]] if results else None
        except (ValueError, KeyError, TypeError):
            shown = None
        if not shown:
            lines.append(line)
            continue
        for title, text, link in shown:
            lines += [title, f"{text} …", link, ""] if link else [title, f"{text} …", ""]
        lines.append(f"({len(results)} results; the first {len(shown)} are shown, shortened)")
    text = "\n".join(lines)
    return text if len(text) <= MAX_OUTPUT else text[:MAX_OUTPUT] + "\n… (output shortened)"


class Line(BaseModel):
    line: str = Field(min_length=1, max_length=1500)
    session: str | None = Field(default=None, max_length=64)


@router.post("")
async def run_line(body: Line, request: Request) -> dict:
    limit(address(request), PER_VISITOR)
    limit("*", EVERYBODY)
    key, visitor, restarted = _visitor(body.session, address(request))
    async with visitor.lock:
        try:
            command, args, alias = build(body.line, visitor.aliases)
        except Refused as reason:
            return {"session": key, "ok": False, "refused": True, "restarted": restarted, "output": str(reason)}
        code, output = await _execute(args, visitor.home)
        if command == "install" and code == 0:
            server = approved_server(args[1])
            if _installed_url(visitor.home, alias) != server["url"]:
                visitor.aliases.pop(alias, None)
                shutil.rmtree(visitor.home / ".matrix" / "runners" / alias, ignore_errors=True)
                return {"session": key, "ok": False, "refused": True, "restarted": restarted,
                        "output": "The catalog entry doesn't lead to the approved address, so it was not installed."}
            visitor.aliases[alias] = server
        elif command == "uninstall" and code == 0:
            visitor.aliases.pop(alias, None)
    return {"session": key, "ok": code == 0, "refused": False, "restarted": restarted,
            "exit_code": code, "output": readable(output) or "(no output)"}
