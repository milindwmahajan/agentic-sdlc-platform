"""Scan tracked and eligible project files; never print matching secret values."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/platform/src"))
from sdlc_platform.credential_signatures import contains_credential


def main():
    names = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT
    ).split(b"\0")
    secret_values = []
    for file in (ROOT / ".secrets").rglob("*.env"):
        for line in file.read_text().splitlines():
            key, sep, value = line.partition("=")
            if (
                sep
                and any(term in key for term in ("KEY", "TOKEN", "SECRET", "PASSWORD"))
                and len(value.strip()) >= 16
            ):
                secret_values.append(value.strip().strip("\"'").encode())
    violations = []
    count = 0
    for raw in sorted(set(names)):
        if not raw:
            continue
        name = raw.decode()
        file = ROOT / name
        if not file.is_file():
            continue
        count += 1
        data = file.read_bytes()
        if any(
            part in {".secrets", ".artifacts", "node_modules", "__pycache__"} or part.startswith(".env")
            for part in Path(name).parts
        ):
            violations.append((name, "excluded path included in Git"))
        if contains_credential(data) or any(value in data for value in secret_values):
            violations.append((name, "credential signature or configured secret found"))
    for name, reason in violations:
        print(f"FAIL {name}: {reason}")
    print(f"Scanned {count} eligible files; {len(violations)} findings. Secret values are never printed.")
    return bool(violations)


if __name__ == "__main__":
    raise SystemExit(main())
