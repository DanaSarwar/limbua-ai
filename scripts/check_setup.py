"""Check that every part of a running Limbua AI setup answers, in one command.

    .venv/bin/python -m scripts.check_setup

It only reads. It asks the running server, the AI model server and the optional
document editor whether they respond. It sends no questionnaire and no
Knowledge to the model: the model check only reads the server's model list.
The command ends with exit code 1 when a required part does not work.
"""

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import sys
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from web import APP_VERSION
from web.onlyoffice import load_editor_settings


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SERVER = "http://127.0.0.1:8000"

OK, WARN, FAIL, OFF = "ok", "warn", "fail", "off"
MARKS = {OK: "✓", WARN: "!", FAIL: "✗", OFF: "–"}


@dataclass(frozen=True)
class Result:
    """The outcome of one check, with a hint on what to do when it is not OK."""
    part: str
    status: str
    detail: str
    hint: str = ""


class Unreachable(Exception):
    """A part did not answer, or answered with an error."""


# A reader takes an address and a timeout in seconds and returns the response text.
# Tests pass a fake reader, so they never need a running server.
Reader = Callable[[str, float], str]


def read_url(url: str, timeout: float) -> str:
    try:
        with urlopen(url, timeout=timeout) as response:
            return response.read().decode("utf-8")
    except HTTPError as error:
        # The server's error replies carry a readable "detail" message.
        try:
            detail = json.loads(error.read().decode("utf-8")).get("detail")
        except (ValueError, AttributeError):
            detail = None
        raise Unreachable(detail or f"error {error.code}") from None
    except (URLError, TimeoutError, OSError) as error:
        raise Unreachable(str(getattr(error, "reason", error))) from None


def check_server(read: Reader, server: str) -> tuple[Result, dict | None]:
    """The health reply also tells the later checks how the server is configured."""
    try:
        health = json.loads(read(f"{server}/api/health", 5))
    except (Unreachable, ValueError) as error:
        return Result("Server", FAIL, f"no answer at {server} ({error})",
                      "Start it with .venv/bin/python run_web.py"), None
    version = health.get("version")
    if health.get("status") != "ready":
        return Result("Server", FAIL, f"answers but reports {health.get('status')!r}"), health
    if version != APP_VERSION:
        # The server still runs older code than the folder holds.
        return Result("Server", WARN, f"ready, but runs version {version}; the folder has {APP_VERSION}",
                      "Restart the server to load the current code."), health
    return Result("Server", OK, f"ready, version {version}"), health


def check_knowledge(read: Reader, server: str) -> Result:
    try:
        snapshot = json.loads(read(f"{server}/api/knowledge", 15))
    except (Unreachable, ValueError) as error:
        return Result("Knowledge", FAIL, f"could not be loaded ({error})",
                      "Check data/knowledge.json, or restore it from History.")
    return Result("Knowledge", OK, f"{len(snapshot.get('entries', []))} entries, "
                  f"{snapshot.get('fact_count', 0)} facts, updated {snapshot.get('updated_on', '?')}")


def check_model(read: Reader, server: str, health: dict) -> Result:
    model = health.get("model_name") or "the configured model"
    if health.get("model_configuration_error"):
        return Result("AI model", FAIL, health["model_configuration_error"])
    if health.get("model_key_required") and not health.get("model_key_configured"):
        return Result("AI model", FAIL, f"{model} needs an API key, and none is set",
                      "Set the key in the terminal (see .env.example) and start the app again.")
    try:
        catalogue = json.loads(read(f"{server}/api/models", 25))
    except (Unreachable, ValueError) as error:
        return Result("AI model", FAIL, f"server not reachable ({error})",
                      "Check the network or VPN connection to the model server named in .env.")
    if model not in catalogue.get("models", []):
        return Result("AI model", WARN, f"the server answers, but does not list {model}",
                      "The model server may be loading another model. Ask before switching models.")
    return Result("AI model", OK, f"{model} is available")


def check_editor(read: Reader, health: dict) -> Result:
    if not health.get("document_editor"):
        return Result("Document editor", OFF, "not set up (optional)")
    try:
        settings = load_editor_settings()
    except (OSError, ValueError, KeyError, TypeError):
        settings = None
    if settings is None:
        return Result("Document editor", FAIL, "the server uses it, but its settings file cannot be read here",
                      "Run the check from the project folder the server runs from.")
    try:
        answer = read(f"{settings.server_url}/healthcheck", 5).strip()
    except Unreachable as error:
        return Result("Document editor", FAIL, f"ONLYOFFICE does not answer ({error})",
                      "Start Colima and the editor: see README, 'Document review'.")
    if answer != "true":
        return Result("Document editor", WARN, "ONLYOFFICE answers but is still starting")
    return Result("Document editor", OK, "ONLYOFFICE answers")


def check_interface(root: Path = ROOT) -> Result:
    """The server shows the built interface, so a change after the last build is not visible yet."""
    built = root / "frontend" / "dist" / "index.html"
    if not built.is_file():
        return Result("Interface", FAIL, "not built", "Run npm run build in frontend/.")
    sources = [path for path in (root / "frontend" / "src").rglob("*") if path.is_file()]
    newest = max(sources, key=lambda path: path.stat().st_mtime, default=None)
    if newest and newest.stat().st_mtime > built.stat().st_mtime:
        return Result("Interface", WARN, f"{newest.relative_to(root)} changed after the last build",
                      "Run npm run build in frontend/, then reload the page.")
    return Result("Interface", OK, "built from the current frontend code")


def run_checks(read: Reader = read_url, server: str = DEFAULT_SERVER, root: Path = ROOT) -> list[Result]:
    server_result, health = check_server(read, server)
    results = [server_result]
    if health is None:
        # Without the server the other checks cannot ask anything; say so instead of hiding them.
        results += [Result(part, OFF, "skipped, the server is not running")
                    for part in ("Knowledge", "AI model", "Document editor")]
    else:
        results += [check_knowledge(read, server), check_model(read, server, health), check_editor(read, health)]
    results.append(check_interface(root))
    return results


def report(results: list[Result]) -> str:
    width = max(len(result.part) for result in results)
    lines = []
    for result in results:
        lines.append(f"  {MARKS[result.status]} {result.part.ljust(width)}  {result.detail}")
        if result.hint and result.status != OK:
            lines.append(f"    {' ' * width}  → {result.hint}")
    failed = sum(result.status == FAIL for result in results)
    lines.append("All required parts work." if not failed else f"{failed} part(s) need attention.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--server", default=DEFAULT_SERVER, help=f"server address (default {DEFAULT_SERVER})")
    arguments = parser.parse_args(argv)
    server = arguments.server.rstrip("/")
    print(f"Limbua AI setup check ({server})")
    results = run_checks(server=server)
    print(report(results))
    return 1 if any(result.status == FAIL for result in results) else 0


if __name__ == "__main__":
    sys.exit(main())
