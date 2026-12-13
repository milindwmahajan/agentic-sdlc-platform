"""Offline signatures shared by repository audits and live execution."""

import re

PATTERNS = (
    re.compile(rb"(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})"),
    re.compile(rb"sk-(?:proj-|ant-)?[A-Za-z0-9_-]{40,}"),
    re.compile(rb"lsv2_(?:pt|sk)_[A-Za-z0-9_]{12,}"),
    re.compile(rb"AKIA[0-9A-Z]{16}"),
    re.compile(rb"AIza[0-9A-Za-z_-]{35}"),
    re.compile(rb"xox[baprs]-[A-Za-z0-9-]{20,}"),
    re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
)


def contains_credential(data: bytes) -> bool:
    return any(pattern.search(data) for pattern in PATTERNS)
