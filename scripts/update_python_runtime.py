"""Upgrade the trusted offline harness on an existing immutable dependency image.

No repository Dockerfile or install hooks run. This is a platform upgrade, not an onboarding step.
"""

import re
import subprocess
import tempfile
from pathlib import Path

from sdlc_platform.operations import require_disk

require_disk()

root = Path(__file__).resolve().parents[1]
secret = root / ".secrets/live.env"
content = secret.read_text()
match = re.search(r"^LIVE_SANDBOX_IMAGE=(sha256:[0-9a-f]{64})$", content, re.MULTILINE)
if not match:
    raise SystemExit("Existing immutable sandbox image configuration required")
subprocess.run(["docker", "tag", match[1], "sdlc-runtime-base:local"], check=True)
with tempfile.TemporaryDirectory(prefix="sdlc-runtime-") as temp:
    build = Path(temp)
    # Keep the harness capability metadata shared with fresh Python builds.
    labels = [
        line
        for line in (root / "deploy/sandbox/Dockerfile").read_text().splitlines()
        if line.startswith("LABEL sdlc.")
    ]
    (build / "Dockerfile").write_text(
        "\n".join(
            (
                "FROM sdlc-runtime-base:local",
                "COPY harness.py normalize.py /opt/",
                *labels,
                "USER 10001:10001",
                "",
            )
        )
    )
    for name in ("harness.py", "normalize.py"):
        (build / name).write_bytes((root / "deploy/sandbox" / name).read_bytes())
    subprocess.run(["docker", "build", "--pull=false", "-t", "sdlc-python-runtime:local", temp], check=True)
result = subprocess.run(
    ["docker", "image", "inspect", "sdlc-python-runtime:local", "--format", "{{.Id}}"],
    capture_output=True,
    text=True,
    check=True,
).stdout.strip()
if not re.fullmatch(r"sha256:[0-9a-f]{64}", result):
    raise SystemExit("Invalid image identity")
secret.write_text(content[: match.start(1)] + result + content[match.end(1) :])
secret.chmod(0o600)
print(
    "Trusted Python harness upgraded; immutable image identity saved locally. No provider secrets displayed."
)
