"""Build an opt-in offline Java 21 + Maven runtime image."""

import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from sdlc_platform.operations import require_disk

ROOT = Path(__file__).resolve().parents[1]


def collect_poms(repo_root: Path) -> dict[str, Path]:
    found = {
        item.relative_to(repo_root).as_posix(): item
        for item in sorted(repo_root.rglob("pom.xml"))
        if item.is_file() and not any(p in {".git", "target"} for p in item.relative_to(repo_root).parts)
    }
    if not found:
        raise SystemExit(f"No pom.xml found under {repo_root}")
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description="Build offline Java 21 + Maven sandbox image.")
    parser.add_argument("repo_path", help="Local path to vetted Maven repository")
    parser.add_argument("--maven-settings", help="Optional settings.xml path mounted only as BuildKit secret")
    args = parser.parse_args()

    require_disk()
    repo_root = Path(args.repo_path).resolve()
    poms = collect_poms(repo_root)
    digests = {rel: hashlib.sha256(src.read_bytes()).hexdigest() for rel, src in poms.items()}
    print("Vetted pom.xml digests:", json.dumps(digests, indent=2))

    with tempfile.TemporaryDirectory(prefix="sdlc-java-runtime-") as tmp:
        stage = Path(tmp)
        shutil.copyfile(ROOT / "deploy/java-sandbox/Dockerfile", stage / "Dockerfile")
        shutil.copyfile(ROOT / "deploy/java-sandbox/harness.py", stage / "harness.py")
        m_root = stage / "manifests"
        for rel, src in poms.items():
            dst = m_root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
        cmd = ["docker", "build", "--progress=plain", "-t", "sdlc-java-runtime:local"]
        if args.maven_settings:
            cmd.extend(["--secret", f"id=maven_settings,src={Path(args.maven_settings).resolve()}"])
        cmd.append(str(stage))
        subprocess.run(cmd, check=True)

    info = json.loads(
        subprocess.check_output(["docker", "image", "inspect", "sdlc-java-runtime:local"], text=True)
    )[0]
    print("LIVE_JAVA_SANDBOX_IMAGE=" + info["Id"])


if __name__ == "__main__":
    main()
