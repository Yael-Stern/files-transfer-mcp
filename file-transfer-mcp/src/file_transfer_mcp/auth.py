"""One-time interactive Google login. Run:  python -m file_transfer_mcp.auth"""

from __future__ import annotations

import os
import sys

from .config import load_settings
from .providers.drive import SCOPES


def main() -> int:
    settings = load_settings()
    if not settings.client_secrets_file.exists():
        print(
            f"OAuth client file not found: {settings.client_secrets_file}\n"
            "Download it from Google Cloud Console (OAuth client of type 'Desktop app') and set "
            "GOOGLE_OAUTH_CLIENT_FILE to its path. See README.",
            file=sys.stderr,
        )
        return 1
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError:
        print("google-auth-oauthlib is not installed. Run: pip install -e .", file=sys.stderr)
        return 1

    flow = InstalledAppFlow.from_client_secrets_file(str(settings.client_secrets_file), SCOPES)
    creds = flow.run_local_server(port=0)

    settings.token_file.parent.mkdir(parents=True, exist_ok=True)
    settings.token_file.write_text(creds.to_json(), encoding="utf-8")
    try:
        os.chmod(settings.token_file, 0o600)
    except OSError:
        pass
    print(f"Done. Login saved to {settings.token_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
