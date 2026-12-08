"""Real Docker checks using in-memory fixtures; no model/GitHub calls or pilot edits."""

import json
import os
import subprocess
from pathlib import Path

from sdlc_platform.live.sandbox import verify

source = Path(__file__).resolve().parents[2] / "task-tracker-pilot"
base = {
    str(f.relative_to(source)): f.read_text()
    for pattern in ["src/**/*.py", "tests/*.py", "pyproject.toml", "uv.lock", "README.md"]
    for f in source.glob(pattern)
}
os.environ["LIVE_SANDBOX_IMAGE"] = subprocess.check_output(
    ["docker", "image", "inspect", "sdlc-pilot-sandbox:local", "--format", "{{.Id}}"], text=True
).strip()
files = {
    **base,
    "tests/test_sandbox_boundary.py": """import os
from pathlib import Path
import socket

import pytest


def test_sandbox_boundaries():
    assert os.getuid() == 10001
    assert not any('API_KEY' in key or 'TOKEN' in key or key == 'DATABASE_URL' for key in os.environ)
    assert not Path('/var/run/docker.sock').exists()
    with pytest.raises(OSError):
        Path('/forbidden-write').write_text('blocked')
    with pytest.raises(OSError):
        socket.create_connection(('1.1.1.1', 443), timeout=0.2)
""",
}
normalized = verify(files, base, "before-commit", normalize=True)
result = verify(normalized, base, "isolation-fixture")
assert all(e["status"] == "passed" for e in result), result
print("PASS real Docker sandbox: non-root, no credentials/socket, read-only root, blocked network")
bad = {
    **base,
    "tests/test_failure.py": 'import pytest\n\ndef test_failure():\n    pytest.fail("intentional test failure")\n',
}
bad = verify(bad, base, "before-failure-check", normalize=True)
failed = {e["kind"]: e for e in verify(bad, base, "failing-fixture")}
assert failed["unit_tests"]["status"] == "failed"
assert failed["lint"]["status"] == "passed"
assert failed["regression_tests"]["status"] == "passed"
print("PASS real Docker sandbox: failed test blocks verification")

# Exercise the same broker code from its deployed Compose container.
code = (
    "import json,sys; from sdlc_platform.live.sandbox import verify; "
    "f=json.load(sys.stdin); r=verify(f,f,'compose-broker-baseline'); "
    "assert all(e['status']=='passed' for e in r),r; "
    "print([(e['kind'],e['status'],e.get('tests')) for e in r])"
)
subprocess.run(
    [
        "docker",
        "compose",
        "-f",
        "compose.yaml",
        "-f",
        "compose.live.yaml",
        "exec",
        "-T",
        "-e",
        "LIVE_SANDBOX_IMAGE=" + os.environ["LIVE_SANDBOX_IMAGE"],
        "live-worker",
        "python",
        "-c",
        code,
    ],
    input=json.dumps(base),
    text=True,
    check=True,
)
print("PASS real Compose broker: baseline tests executed in disposable sandbox")
