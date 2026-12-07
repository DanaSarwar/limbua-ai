"""Small ONLYOFFICE transport boundary; credentials stay on the local server."""

import base64
from dataclasses import dataclass, field
import hashlib
import hmac
import json
import os
from pathlib import Path
from time import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from questionnaire.document_review import MAX_EDITOR_FILE_BYTES


CONFIG_PATH = Path(__file__).resolve().parents[1] / "output" / "onlyoffice" / "settings.json"


@dataclass(frozen=True)
class EditorSettings:
    server_url: str
    app_url: str
    secret: str = field(repr=False)


def load_editor_settings() -> EditorSettings | None:
    path = Path(os.environ.get("LIMBUA_ONLYOFFICE_CONFIG", CONFIG_PATH))
    if not path.is_file():
        return None
    data = json.loads(path.read_text())
    settings = EditorSettings(data["server_url"].rstrip("/"), data["app_url"].rstrip("/"), data["secret"])
    for url in (settings.server_url, settings.app_url):
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Invalid local document-editor address.")
    if len(settings.secret) < 32:
        raise ValueError("The document editor needs its generated signing secret.")
    return settings


def editor_configured() -> bool:
    try:
        return load_editor_settings() is not None
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _encoded(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def sign_token(payload: dict, secret: str) -> str:
    # ONLYOFFICE's HS256 protocol; no new JWT framework/dependency.
    header = _encoded(b'{"alg":"HS256","typ":"JWT"}')
    body = _encoded(json.dumps(payload, separators=(",", ":")).encode())
    message = f"{header}.{body}"
    signature = hmac.new(secret.encode(), message.encode(), hashlib.sha256).digest()
    return f"{message}.{_encoded(signature)}"


def verify_token(token: str, secret: str) -> dict:
    try:
        header, body, signature = token.split(".")
        expected = _encoded(hmac.new(secret.encode(), f"{header}.{body}".encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(signature, expected):
            raise ValueError
        decode = lambda value: json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
        if decode(header).get("alg") != "HS256":
            raise ValueError
        payload = decode(body)
        if not isinstance(payload, dict) or ("exp" in payload and payload["exp"] < time()):
            raise ValueError
        return payload
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ValueError("Invalid document-editor signature.") from None


def check_editor_ready(settings: EditorSettings) -> None:
    try:
        with urlopen(settings.server_url + "/healthcheck", timeout=3) as response:
            if response.read(16).strip() != b"true":
                raise ValueError
    except (OSError, ValueError):
        raise ValueError("The document editor is not running. Start ONLYOFFICE and retry.") from None


def force_save(settings: EditorSettings, key: str, revision: str) -> int:
    payload = {"c": "forcesave", "key": key, "userdata": revision}
    request = Request(settings.server_url + "/coauthoring/CommandService.ashx",
                      data=json.dumps({**payload, "token": sign_token(payload, settings.secret)}).encode(),
                      headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urlopen(request, timeout=10) as response:
            result = json.loads(response.read(16384))
        return int(result["error"])
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError("The editor could not save. Keep this page open and retry.") from None


def download_saved_file(settings: EditorSettings, url: str, destination: Path) -> None:
    """Accept signed editor output from this configured service only."""
    supplied, allowed = urlsplit(url), urlsplit(settings.server_url)
    if (supplied.scheme != allowed.scheme or supplied.netloc != allowed.netloc
            or not supplied.path.startswith("/cache/files/") or supplied.fragment):
        raise ValueError("The editor returned an unexpected saved-file address.")
    try:
        with urlopen(url, timeout=20) as response, destination.open("xb") as output:
            if response.geturl() != url:
                raise ValueError("The saved-file address redirected unexpectedly.")
            size = 0
            while chunk := response.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_EDITOR_FILE_BYTES:
                    raise ValueError("The saved file exceeds the 50 MB limit.")
                output.write(chunk)
    except OSError:
        raise ValueError("The saved document could not be received. Retry saving.") from None
