"""Scan tracked and eligible project files; never print matching secret values."""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATTERNS = [
    re.compile(rb"(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})"),
    re.compile(rb"sk-(?:proj-|ant-)?[A-Za-z0-9_-]{40,}"),
    re.compile(rb"lsv2_(?:pt|sk)_[A-Za-z0-9_]{12,}"),
    re.compile(rb"AKIA[0-9A-Z]{16}"),
    re.compile(rb"AIza[0-9A-Za-z_-]{35}"),
    re.compile(rb"xox[baprs]-[A-Za-z0-9-]{20,}"),
    re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
]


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
        if any(pattern.search(data) for pattern in PATTERNS) or any(value in data for value in secret_values):
            violations.append((name, "credential signature or configured secret found"))
    for name, reason in violations:
        print(f"FAIL {name}: {reason}")
    print(f"Scanned {count} eligible files; {len(violations)} findings. Secret values are never printed.")
    return bool(violations)


if __name__ == "__main__":
    raise SystemExit(main())
