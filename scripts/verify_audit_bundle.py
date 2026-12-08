"""Verify exported JSON integrity; compare the digest with a separately trusted copy."""

import json
import sys
from pathlib import Path

from sdlc_platform.domain import digest


def verify(value):
    return (
        value.get("integrity", {}).get("algorithm") == "sha256"
        and digest(value["bundle"]) == value["integrity"]["digest"]
        and all(
            digest({"previous_digest": e["previous_digest"], "payload": e["payload"]}) == e["digest"]
            for e in value["bundle"].get("governance_events", [])
        )
    )


if __name__ == "__main__":
    try:
        valid = verify(json.loads(Path(sys.argv[1]).read_text()))
    except (ValueError, KeyError, IndexError, OSError, TypeError):
        valid = False
    print("Integrity verified; compare with your trusted digest." if valid else "INVALID audit bundle")
    sys.exit(0 if valid else 1)
