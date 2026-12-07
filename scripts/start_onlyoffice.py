"""Start/stop the optional local Community editor, without exposing its secret.

Use Docker Desktop's current context, or --context colima-limbua on this Mac.
Settings are development configuration under ignored output/, not knowledge.
"""

import argparse
import json
from pathlib import Path
import secrets
import subprocess

from web.onlyoffice import CONFIG_PATH


IMAGE = "onlyoffice/documentserver:9.4.0.1@sha256:3ab6ebc7c605e5a32b7ae3ff19daed4925090245acc8100ce2230bd766c88212"
CONTAINER = "limbua-onlyoffice"


def configure(app_port: int, app_host: str) -> Path:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    existing = json.loads(CONFIG_PATH.read_text()) if CONFIG_PATH.is_file() else {}
    settings = {"server_url": "http://127.0.0.1:8082", "app_url": f"http://{app_host}:{app_port}",
                "secret": existing.get("secret") or secrets.token_urlsafe(48)}
    CONFIG_PATH.write_text(json.dumps(settings, indent=2) + "\n")
    CONFIG_PATH.chmod(0o600)
    environment = CONFIG_PATH.with_name("container.env")
    environment.write_text("JWT_ENABLED=true\nALLOW_PRIVATE_IP_ADDRESS=true\nJWT_SECRET=" + settings["secret"] + "\n")
    environment.chmod(0o600)
    return environment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context")
    parser.add_argument("--app-port", type=int, default=8000)
    parser.add_argument("--app-host", default="host.docker.internal")
    parser.add_argument("--stop", action="store_true")
    arguments = parser.parse_args()
    docker = ["docker"] + (["--context", arguments.context] if arguments.context else [])
    if arguments.stop:
        subprocess.run(docker + ["stop", CONTAINER], check=True)
        return
    environment = configure(arguments.app_port, arguments.app_host)
    existing = subprocess.run(docker + ["container", "inspect", "--format", "{{.State.Running}}", CONTAINER],
                              capture_output=True, text=True)
    if existing.returncode == 0:
        if existing.stdout.strip() != "true":
            subprocess.run(docker + ["start", CONTAINER], check=True)
    else:
        subprocess.run(docker + ["run", "--detach", "--name", CONTAINER,
                                "--publish", "127.0.0.1:8082:80", "--shm-size", "512m",
                                "--env-file", str(environment), IMAGE], check=True)
    print("ONLYOFFICE starts at http://127.0.0.1:8082; allow a minute for initialization.")
    print("Restart Limbua AI to enable document review. Signing credentials stay in ignored local configuration.")


if __name__ == "__main__":
    main()
