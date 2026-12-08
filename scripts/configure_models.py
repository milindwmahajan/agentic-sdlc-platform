"""Zero-restart local provider key vault helper (.secrets/providers/providers.env, chmod 600).

Keys never pass through the browser or api container; live-worker reads this file dynamically.
"""

import argparse
import getpass
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROVIDERS_DIR = ROOT / ".secrets" / "providers"
PROVIDERS_FILE = PROVIDERS_DIR / "providers.env"
STANDARD_KEYS = {
    "openai": "LIVE_OPENAI_API_KEY",
    "anthropic": "LIVE_ANTHROPIC_API_KEY",
    "gemini": "LIVE_GEMINI_API_KEY",
    "openai_compatible": "LIVE_OPENAI_COMPATIBLE_API_KEY",
}


def read_env_map(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip()
        v = v.strip().strip("\"'")
        if k and v:
            values[k] = v
    return values


def write_env_map(path: Path, values: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    tmp = path.with_suffix(".tmp")
    body = "".join(f"{k}={v}\n" for k, v in sorted(values.items()) if v)
    tmp.write_text(body)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def env_key_for(provider: str, slot: str | None = None) -> str:
    if provider == "openai_compatible" and slot:
        safe = re.sub(r"[^A-Z0-9]+", "_", slot.upper()).strip("_")
        if not safe:
            raise ValueError("Invalid endpoint slot identifier")
        return f"LIVE_COMPAT_{safe}_API_KEY"
    if provider not in STANDARD_KEYS:
        raise ValueError(f"Unsupported provider: {provider}")
    return STANDARD_KEYS[provider]


def main() -> int:
    parser = argparse.ArgumentParser(description="Configure local model provider keys (zero Docker restart).")
    parser.add_argument("--provider", choices=list(STANDARD_KEYS), help="Provider to configure")
    parser.add_argument("--slot", help="Optional endpoint ID when provider is openai_compatible")
    parser.add_argument("--list", action="store_true", help="Show configured key slots without values")
    parser.add_argument("--remove", action="store_true", help="Remove the selected key slot")
    parser.add_argument("--check", action="store_true", help="Run read-only /models probe after saving")
    parser.add_argument("--base-url", help="Base URL for --check with openai_compatible")
    args = parser.parse_args()

    existing = read_env_map(PROVIDERS_FILE)
    if args.list:
        for provider, key_name in STANDARD_KEYS.items():
            status = (
                "configured" if (existing.get(key_name) or os.environ.get(key_name)) else "not configured"
            )
            print(f"{provider}: {status} ({key_name})")
        for key_name in sorted(k for k in existing if k.startswith("LIVE_COMPAT_")):
            print(f"openai_compatible slot: configured ({key_name})")
        return 0

    provider = args.provider
    if not provider:
        print("Select provider: openai | anthropic (Claude) | gemini | openai_compatible")
        provider = input("Provider: ").strip().lower()
    slot = args.slot
    if provider == "openai_compatible" and slot is None and sys.stdin.isatty() and not args.provider:
        slot = input("Endpoint ID (leave blank for default OpenAI-compatible key): ").strip() or None

    key_name = env_key_for(provider, slot)
    if args.remove:
        existing.pop(key_name, None)
        write_env_map(PROVIDERS_FILE, existing)
        print(f"Removed {key_name} from {PROVIDERS_FILE.relative_to(ROOT)}")
        return 0

    secret = getpass.getpass(f"Enter API key for {key_name} (hidden): ").strip()
    if not secret:
        print("No key entered; file unchanged.")
        return 1
    if any(ch in secret for ch in ("\n", "\r")):
        print("Invalid key format.")
        return 1

    existing[key_name] = secret
    write_env_map(PROVIDERS_FILE, existing)
    print(f"Saved {key_name} to {PROVIDERS_FILE.relative_to(ROOT)} (chmod 600). No container restart needed.")

    if args.check:
        os.environ["SDLC_PROVIDERS_ENV_FILE"] = str(PROVIDERS_FILE)
        from sdlc_platform.live.models import PROVIDERS

        try:
            models_list = PROVIDERS[provider].list_models(secret, base_url=args.base_url)
            print(f"Access verified: {len(models_list)} model(s) listed.")
        except Exception as exc:  # noqa: BLE001 -- concise operator error
            print(f"Access check failed: {exc}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
