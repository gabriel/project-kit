"""Select a repeatable Apple Development identity without touching Keychain settings."""

import os
from pathlib import Path
import re
import sys

from project import output, require


def debug_identity(prefix):
    variable = f"{prefix}_CODE_SIGN_IDENTITY"
    selected = os.getenv(variable, "")
    if selected == "-" or (not selected and os.getenv("CI") == "true"):
        return "-"
    config = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
    for directory in (prefix.lower(), "project-kit", "macos-release"):
        path = config / directory / "debug-signing-identity"
        if not selected and path.is_file():
            selected = path.read_text().strip()
            require(selected and "\n" not in selected, f"Expected one signing identity in {path}.")
    if selected == "-":
        return "-"
    identities = output("/usr/bin/security", "find-identity", "-v", "-p", "codesigning")
    matches = {digest.upper() for digest, name in re.findall(r'\b([a-fA-F0-9]{40}) "([^"]+)"', identities)
               if name.startswith("Apple Development: ") and
               (not selected or selected == name or selected.upper() == digest.upper())}
    if not matches and not selected:
        print("No Apple Development identity found. Using ad hoc signing. macOS may ask for "
              "permissions again after each rebuild.", file=sys.stderr)
        return "-"
    require(len(matches) == 1, f"Set {variable} to one valid Apple Development certificate name "
            "or SHA-1 fingerprint, or '-' for ad hoc signing.")
    return matches.pop()
