"""Start the local UI, prompting privately for the selected endpoint's key."""

import argparse
from getpass import getpass
import os
from pathlib import Path
import sys
import webbrowser

import uvicorn
from questionnaire.local_settings import load_local_settings
from questionnaire.model_client import model_api_key, model_settings

LOCAL_URL = "http://127.0.0.1:8000"


class BrowserOpeningServer(uvicorn.Server):
    """Open the UI only after Uvicorn has successfully bound its local port."""

    async def startup(self, sockets=None) -> None:
        await super().startup(sockets=sockets)
        if self.started:
            # Browser availability is optional; the printed URL is a fallback.
            try:
                webbrowser.open_new_tab(LOCAL_URL)
            except (webbrowser.Error, OSError):
                pass


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reload", action="store_true",
                        help="Developer mode: restart after Python changes (clears active reviews).")
    arguments = parser.parse_args(argv if argv is not None else [])
    load_local_settings()          # .env: model server, model, optional data root
    try:
        configuration = model_settings()
    except ValueError as error:
        # Without a model the app still opens: Knowledge, History and saved reviews work.
        print(f"{error} Filling questionnaires needs a model; everything else works.")
        configuration = None
    if configuration is not None and configuration.requires_api_key and not model_api_key(configuration):
        if not sys.stdin.isatty():
            raise SystemExit(
                f"{configuration.api_key_env} is missing. Set it in this process's environment "
                "or run this launcher in an interactive terminal."
            )
        key = getpass(f"{configuration.api_key_env} (hidden, not saved; Enter to start without a model): ").strip()
        if key:
            os.environ[configuration.api_key_env] = key
        else:
            print("No key entered. Filling questionnaires needs a model; everything else works.")

    if arguments.reload:
        print(f"Developer reload is enabled at {LOCAL_URL}; Python changes clear active reviews.")
        uvicorn.run("web.app:app", host="127.0.0.1", port=8000,
                    reload=True, reload_dirs=[str(Path(__file__).resolve().parents[1])])
        return
    print(f"Limbua AI will open at {LOCAL_URL} once the server is ready.")
    server = BrowserOpeningServer(uvicorn.Config("web.app:app", host="127.0.0.1", port=8000))
    server.run()


if __name__ == "__main__":
    main(sys.argv[1:])
