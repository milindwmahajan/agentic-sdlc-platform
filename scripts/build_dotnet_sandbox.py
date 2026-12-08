"""Build an opt-in offline .NET 8/9 runtime image with SHA-256 manifest inspection."""

import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from sdlc_platform.operations import require_disk

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_SUFFIXES = (
    ".sln",
    ".csproj",
    "Directory.Build.props",
    "Directory.Build.targets",
    "Directory.Packages.props",
    "global.json",
    "packages.lock.json",
)


def collect_manifests(repo_root: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for item in sorted(repo_root.rglob("*")):
        if not item.is_file():
            continue
        rel = item.relative_to(repo_root).as_posix()
        if any(part in {".git", "bin", "obj", "node_modules"} for part in item.relative_to(repo_root).parts):
            continue
        if rel.endswith(MANIFEST_SUFFIXES):
            found[rel] = item
    if not any(rel.endswith((".csproj", ".sln")) for rel in found):
        raise SystemExit(f"No .csproj or .sln files found under {repo_root}")
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description="Build offline .NET sandbox image.")
    parser.add_argument("repo_path", help="Local path to vetted .NET repository")
    parser.add_argument(
        "--nuget-config", help="Optional local NuGet.Config path mounted only as BuildKit secret"
    )
    args = parser.parse_args()

    require_disk()
    repo_root = Path(args.repo_path).resolve()
    manifests = collect_manifests(repo_root)
    digests = {rel: hashlib.sha256(src.read_bytes()).hexdigest() for rel, src in manifests.items()}
    print("Vetted .NET manifest digests:", json.dumps(digests, indent=2))

    with tempfile.TemporaryDirectory(prefix="sdlc-dotnet-runtime-") as tmp:
        stage = Path(tmp)
        shutil.copyfile(ROOT / "deploy/dotnet-sandbox/Dockerfile", stage / "Dockerfile")
        shutil.copyfile(ROOT / "deploy/dotnet-sandbox/harness.py", stage / "harness.py")
        m_root = stage / "manifests"
        for rel, src in manifests.items():
            dst = m_root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
        cmd = ["docker", "build", "--progress=plain", "-t", "sdlc-dotnet-runtime:local"]
        if args.nuget_config:
            cmd.extend(["--secret", f"id=nuget_config,src={Path(args.nuget_config).resolve()}"])
        cmd.append(str(stage))
        subprocess.run(cmd, check=True)

    info = json.loads(
        subprocess.check_output(["docker", "image", "inspect", "sdlc-dotnet-runtime:local"], text=True)
    )[0]
    print("LIVE_DOTNET_SANDBOX_IMAGE=" + info["Id"])


if __name__ == "__main__":
    main()
