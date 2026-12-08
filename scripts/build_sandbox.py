"""Build the trusted pilot dependency image from an explicitly inspected local starter."""

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from sdlc_platform.operations import require_disk

require_disk()

root = Path(__file__).resolve().parents[1]
source = Path(sys.argv[1]).resolve()
profile = json.loads((root / "deploy/pilot-profile.json").read_text())
with tempfile.TemporaryDirectory(prefix="sdlc-image-") as tmp:
    context = Path(tmp)
    for name, expected in profile["manifest_hashes"].items():
        data = (source / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise SystemExit("Manifest changed; review and re-onboard the profile before building")
        (context / name).write_bytes(data)
    for name in ["Dockerfile", "harness.py", "normalize.py"]:
        (context / name).write_bytes((root / "deploy/sandbox" / name).read_bytes())
    subprocess.run(["docker", "build", "--tag", "sdlc-pilot-sandbox:local", str(context)], check=True)
    subprocess.run(
        ["docker", "image", "inspect", "sdlc-pilot-sandbox:local", "--format", "{{.Id}}"], check=True
    )
