"""One configurable OpenAI-compatible connection, independent of matching.

Settings contain no credential value. Model changes are explicit; failures never
select another model or retry a questionnaire with a different request format.
The code names no model provider and contains no key: each installation
configures its own endpoint in the Git-ignored ``.env`` file
(``questionnaire/local_settings.py``, ``.env.example``). The endpoint must speak
the OpenAI-compatible chat-completions API with JSON-schema replies; a provider
with another API needs its own adapter here and in ``model_request.py``.
"""

from dataclasses import dataclass
from ipaddress import ip_address, ip_network
import os
import re
from urllib.parse import urlsplit


REQUEST_STYLES = {"compatible", "mistral", "qwen", "qwen-vllm"}


@dataclass(frozen=True)
class ModelSettings:
    model: str
    base_url: str
    api_key_env: str
    request_style: str
    requires_api_key: bool = True
    # Requests that may run at the same time (proposal parts, verification
    # batches). Lower it on a busy shared server; cloud APIs can take more.
    max_parallel_requests: int = 4
    # Prompt plus reply must fit this window (tokens). Every request is
    # measured against it before sending (questionnaire/request_budget.py).
    context_tokens: int = 262144

    def request_options(self):
        """Keep endpoint-specific thinking parameters out of document logic."""
        options: dict[str, object] = {"model": self.model}
        if self.request_style == "mistral":
            options["reasoning_effort"] = "none"
        elif self.request_style == "qwen":
            options["extra_body"] = {"enable_thinking": False}
        elif self.request_style == "qwen-vllm":
            options["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}
        if not self.requires_api_key:
            options["extra_headers"] = self.request_headers()
        return options

    def request_headers(self):
        if self.requires_api_key:
            return {}
        from openai import Omit
        return {"Authorization": Omit()}


def model_settings(environment=None):
    """Read one configuration snapshot; custom hosts need an explicit key name.

    No server is built in: LIMBUA_MODEL_BASE_URL and LIMBUA_MODEL come from the
    environment or ``.env``. An endpoint with a key must name the variable that
    holds it, so a key is never sent to an endpoint by accident.
    """
    environment = os.environ if environment is None else environment
    base_url = environment.get("LIMBUA_MODEL_BASE_URL", "").strip().rstrip("/")
    if not base_url:
        raise ValueError("No model server is configured. Set LIMBUA_MODEL_BASE_URL and LIMBUA_MODEL in .env "
                         "(see .env.example).")
    model = environment.get("LIMBUA_MODEL", "").strip()
    api_key_env = environment.get("LIMBUA_MODEL_API_KEY_ENV", "MODEL_API_KEY").strip()
    style = environment.get("LIMBUA_MODEL_REQUEST_STYLE", "compatible").strip()
    authentication = environment.get("LIMBUA_MODEL_AUTH", "api-key").strip()
    if not model or len(model) > 200 or any(ord(character) < 32 for character in model):
        raise ValueError("LIMBUA_MODEL must contain the exact API model ID on one line.")
    try:
        url = urlsplit(base_url)
        private_host = url.hostname in {"localhost", "127.0.0.1", "::1"} or bool(
            url.hostname and url.hostname.endswith(".ts.net"))
        try:
            address = ip_address(url.hostname or "")
            private_host |= address in ip_network("100.64.0.0/10") or address in ip_network("fd7a:115c:a1e0::/48")
        except ValueError:
            pass
        valid_url = (url.hostname and not url.username and not url.password and not url.query and not url.fragment
                     and (url.scheme == "https" or url.scheme == "http" and private_host))
        _ = url.port
    except ValueError:
        valid_url = False
    if not valid_url:
        raise ValueError("LIMBUA_MODEL_BASE_URL must use HTTPS, or HTTP on localhost/a Tailscale address, without credentials or query parameters.")
    if not re.fullmatch(r"[A-Z][A-Z0-9_]{1,127}", api_key_env):
        raise ValueError("LIMBUA_MODEL_API_KEY_ENV must name the environment variable containing the selected endpoint's key.")
    if authentication not in {"api-key", "none"}:
        raise ValueError("LIMBUA_MODEL_AUTH must be api-key or none, according to the server's requirements.")
    if authentication == "api-key" and "LIMBUA_MODEL_API_KEY_ENV" not in environment:
        raise ValueError("Set LIMBUA_MODEL_API_KEY_ENV to the name of the variable that holds this endpoint's key "
                         "(or LIMBUA_MODEL_AUTH=none for a server without a key).")
    if style not in REQUEST_STYLES:
        raise ValueError("LIMBUA_MODEL_REQUEST_STYLE must be compatible, mistral, qwen or qwen-vllm.")
    parallel = environment.get("LIMBUA_MODEL_MAX_PARALLEL", "4").strip()
    if not parallel.isdigit() or not 1 <= int(parallel) <= 8:
        raise ValueError("LIMBUA_MODEL_MAX_PARALLEL must be a whole number from 1 to 8.")
    # 128,000 tokens unless the endpoint's window is configured (a Qwen model on vLLM: 262,144).
    # A smaller assumption only splits work earlier; a larger one could overfill a request.
    window = environment.get("LIMBUA_MODEL_CONTEXT_TOKENS", "128000").strip()
    if not window.isdigit() or not 16000 <= int(window) <= 10_000_000:
        raise ValueError("LIMBUA_MODEL_CONTEXT_TOKENS must be a whole number from 16000 to 10000000.")
    return ModelSettings(model=model, base_url=base_url, api_key_env=api_key_env, request_style=style,
                         requires_api_key=authentication == "api-key", max_parallel_requests=int(parallel),
                         context_tokens=int(window))


def model_api_key(settings=None):
    settings = settings or model_settings()
    return os.environ.get(settings.api_key_env, "").strip() if settings.requires_api_key else ""


def create_model_client(api_key, settings=None):
    settings = settings or model_settings()
    if settings.requires_api_key and (not isinstance(api_key, str) or not api_key.strip()):
        raise ValueError("An API key is required for the configured model endpoint.")
    from openai import AsyncOpenAI
    # The SDK requires a constructor value. The no-key request options above
    # explicitly omit its Authorization header; an existing key is never read.
    credential = api_key.strip() if settings.requires_api_key else "unused"
    return AsyncOpenAI(api_key=credential, base_url=settings.base_url, max_retries=0, timeout=90)
