"""Files that hold keys or logins. Their contents never leave this PC through browsing, chat or file changes."""

from __future__ import annotations

import re
from pathlib import Path

_PRIVATE_NAME = re.compile(
    r"\.env(?!\.(example|sample|template)$)(\..*)?"  # .env, .env.local, but not .env.example
    r"|.*\.(pem|key|pfx|p12|jks|keystore|ppk)"
    r"|id_(rsa|dsa|ecdsa|ed25519)"
    r"|\.(netrc|pgpass|git-credentials|npmrc|pypirc)"
    r"|device_registry.*\.json"
    r"|.*(token|secret|credential|password)s?[^.]*(\.(txt|json|ya?ml|ini|cfg|toml|bak|old))*",
    re.IGNORECASE,
)


def is_private_file(path: Path | str) -> bool:
    return _PRIVATE_NAME.fullmatch(Path(path).name) is not None
