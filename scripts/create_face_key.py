"""Add a face encryption key to .streamlit/secrets.toml without displaying it."""

import tomllib
from pathlib import Path

from cryptography.fernet import Fernet


SECRETS = Path(__file__).resolve().parents[1] / ".streamlit" / "secrets.toml"


def add_key(path: Path) -> str:
    content = path.read_text(encoding="utf-8") if path.exists() else ""
    # Replacing a key would make every saved face unreadable, so never overwrite one.
    if "face" in tomllib.loads(content):
        return "A [face] section already exists. Nothing was changed."
    separator = "" if not content or content.endswith("\n") else "\n"
    path.parent.mkdir(exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        file.write(
            f"{separator}\n# Encrypts face data. Back this up: without it, every face "
            "must be registered again.\n"
            f'[face]\nencryption_key = "{Fernet.generate_key().decode()}"\n'
        )
    return "Face encryption key added to .streamlit/secrets.toml. Keep a private backup."


if __name__ == "__main__":
    print(add_key(SECRETS))
