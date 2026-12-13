"""Compare installed release files with a clean checkout. Never modify running services."""

import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ["docker", "compose", "-f", "compose.yaml", "-f", "compose.live.yaml"]


def output(*args):
    return subprocess.check_output(args, cwd=ROOT, text=True, timeout=90).strip()


def compare(expected, actual):
    return sorted(k for k in expected.keys() | actual.keys() if expected.get(k) != actual.get(k))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify():
    if output(
        "git",
        "status",
        "--porcelain",
        "--",
        "services/platform",
        "apps/dashboard",
        "deploy",
        "pyproject.toml",
        "uv.lock",
    ):
        raise SystemExit("Commit or isolate pending release inputs before verification.")
    revision = output("git", "rev-parse", "HEAD")
    source = "services/platform/src"
    paths = output(
        "git",
        "ls-files",
        source,
        "pyproject.toml",
        "uv.lock",
        "deploy/model-catalog.json",
        "deploy/pilot-profile.json",
    )
    expected = {p: digest(ROOT / p) for p in paths.splitlines()}
    ui = ROOT / "apps/dashboard"
    with tempfile.TemporaryDirectory() as dest:
        subprocess.run(
            ["node_modules/.bin/vite", "build", "--outDir", dest, "--emptyOutDir"],
            cwd=ui,
            check=True,
            timeout=90,
            stdout=subprocess.DEVNULL,
        )
        web = {str(p.relative_to(dest)): digest(p) for p in Path(dest).rglob("*") if p.is_file()}
    web["nginx.conf"] = digest(ui / "nginx.conf")
    results = {}
    for service in ("api", "worker", "live-worker", "dashboard"):
        cid = output(*COMPOSE, "ps", "-q", service)
        image, health = output(
            "docker", "inspect", "--format", "{{.Image}} {{.State.Health.Status}}", cid
        ).split()
        if service == "dashboard":
            cmd = "cd /usr/share/nginx/html && find . -type f -exec sha256sum {} + && sha256sum /etc/nginx/conf.d/default.conf"
        else:
            cmd = "find services/platform/src -type f ! -path '*/__pycache__/*' -exec sha256sum {} + && sha256sum pyproject.toml uv.lock deploy/model-catalog.json deploy/pilot-profile.json"
        actual = {}
        for line in output("docker", "exec", cid, "sh", "-ec", cmd).splitlines():
            sha, path = line.split(None, 1)
            actual["nginx.conf" if path == "/etc/nginx/conf.d/default.conf" else path.removeprefix("./")] = (
                sha
            )
        if service == "dashboard":
            actual.pop("50x.html", None)  # nginx base image's default error page
        diff = compare(web if service == "dashboard" else expected, actual)
        unchanged = cid == output(*COMPOSE, "ps", "-q", service)
        results[service] = {
            "image": image,
            "health": health,
            "different": diff,
            "verified": unchanged and health == "healthy" and not diff,
        }
    return {
        "checkout": revision,
        "services": results,
        "verified": all(x["verified"] for x in results.values()),
    }


if __name__ == "__main__":
    result = verify()
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["verified"] else 1)
