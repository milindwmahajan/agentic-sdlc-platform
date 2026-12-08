"""Build a bounded Node runtime from the dashboard's exact base and local vetted tools.

No npm install or project scripts. Existing local TypeScript packages are copied explicitly.
"""

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from sdlc_platform.operations import require_disk

ROOT = Path(__file__).resolve().parents[1]


def main():
    require_disk()
    base = (ROOT / "apps/dashboard/Dockerfile").read_text().splitlines()[0].split()[1]
    if base != "node:22.14.0-alpine":
        raise SystemExit("Dashboard base changed; review the Node runtime before rebuilding")
    tools = ROOT / "apps/dashboard/node_modules"
    for name in ["typescript"]:
        if not (tools / name / "package.json").is_file():
            raise SystemExit(f"Missing locally vetted {name}; prepare dashboard dependencies first")
    with tempfile.TemporaryDirectory(prefix="sdlc-node-runtime-") as tmp:
        target = Path(tmp)
        for name in ["Dockerfile", "harness.cjs", "reporter.cjs"]:
            shutil.copyfile(ROOT / "deploy/node-sandbox" / name, target / name)
        shutil.copytree(tools / "typescript", target / "typescript")
        (target / "node_modules").mkdir()
        for name in ["@types/node", "undici-types"]:
            if (tools / name).is_dir():
                shutil.copytree(tools / name, target / "node_modules" / name)
        subprocess.run(
            [
                "docker",
                "build",
                "--pull=false",
                "--network=none",
                "--progress=plain",
                "-t",
                "sdlc-node-runtime:local",
                str(target),
            ],
            check=True,
        )
    info = json.loads(
        subprocess.check_output(["docker", "image", "inspect", "sdlc-node-runtime:local"], text=True)
    )[0]
    subprocess.run(
        ["docker", "image", "tag", info["Id"], "sdlc-node-runtime:v1-" + info["Id"].split(":")[1][:12]],
        check=True,
    )
    print("Node runtime:", info["Id"], "logical image MiB:", round(info["Size"] / 1024**2, 1))
    return info["Id"]


if __name__ == "__main__":
    main()
