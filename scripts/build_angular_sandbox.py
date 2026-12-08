"""Build an opt-in offline Angular runtime image from a vetted project's node_modules."""

import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from sdlc_platform.operations import require_disk

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description="Build offline Angular sandbox image.")
    parser.add_argument("repo_path", help="Local path to vetted Angular repo with pre-installed node_modules")
    args = parser.parse_args()

    require_disk()
    repo_root = Path(args.repo_path).resolve()
    nm = repo_root / "node_modules"
    lock_candidates = [
        p
        for name in ("package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock")
        if (p := repo_root / name).is_file()
    ]
    if not nm.is_dir() or not lock_candidates:
        raise SystemExit(f"Expected pre-installed node_modules and lockfile under {repo_root}")

    digests = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in lock_candidates}
    print("Vetted Angular manifest digests:", json.dumps(digests, indent=2))

    with tempfile.TemporaryDirectory(prefix="sdlc-angular-runtime-") as tmp:
        stage = Path(tmp)
        shutil.copyfile(ROOT / "deploy/angular-sandbox/Dockerfile", stage / "Dockerfile")
        shutil.copyfile(ROOT / "deploy/angular-sandbox/harness.cjs", stage / "harness.cjs")
        shutil.copytree(nm, stage / "node_modules", symlinks=True)
        subprocess.run(
            [
                "docker",
                "build",
                "--pull=false",
                "--network=none",
                "--progress=plain",
                "-t",
                "sdlc-angular-runtime:local",
                str(stage),
            ],
            check=True,
        )

    info = json.loads(
        subprocess.check_output(["docker", "image", "inspect", "sdlc-angular-runtime:local"], text=True)
    )[0]
    print("LIVE_ANGULAR_SANDBOX_IMAGE=" + info["Id"])


if __name__ == "__main__":
    main()
