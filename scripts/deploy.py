"""Safe local rebuild: prune only dangling platform-owned images, never volumes."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def prune():
    commands = [
        ["docker", "image", "prune", "-f", "--filter", "label=org.sdlc.build=true"],
        (
            ["docker", "builder", "prune", "-f"]
            if shutil.disk_usage(ROOT).free < 5 * 1024**3
            else ["docker", "buildx", "prune", "-f", "--max-used-space", "512MB"]
        ),
    ]
    return max(subprocess.run(argv, cwd=ROOT, check=False).returncode for argv in commands)


def main():
    if prune():
        return 1
    free = shutil.disk_usage(ROOT).free / 1024**3
    print(f"Host free disk: {free:.2f} GiB", flush=True)
    if free < 2:
        print("Build blocked: restore at least 2 GiB free; 5 GiB is recommended.")
        return 1
    if free < 5:
        print("Warning: less than 5 GiB free. Monitor build disk use.", flush=True)
    providers_dir = ROOT / ".secrets" / "providers"
    providers_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(providers_dir, 0o700)
    try:
        result = subprocess.run(
            [
                "docker",
                "compose",
                "-f",
                "compose.yaml",
                "-f",
                "compose.live.yaml",
                "up",
                "--build",
                "-d",
                "--wait",
            ],
            cwd=ROOT,
            check=False,
        ).returncode
    finally:
        cleanup = prune()
    free = shutil.disk_usage(ROOT).free / 1024**3
    print(f"Post-deployment host free disk: {free:.2f} GiB", flush=True)
    if free < 2:
        print("Deployment completed but storage readiness is blocked; live runs remain gated.")
        return 1
    return result or cleanup


if __name__ == "__main__":
    sys.exit(main())
