import importlib.util
from pathlib import Path


def test_worker_drift_is_visible_even_when_health_passes(monkeypatch):
    spec = importlib.util.spec_from_file_location("verify_release", Path("scripts/verify_release.py"))
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)
    monkeypatch.setattr(check.subprocess, "run", lambda *a, **kw: None)

    def output(*args):
        if args[0] == "git":
            return {"status": "", "rev-parse": "sha", "ls-files": "uv.lock"}[args[1]]
        if "ps" in args:
            return args[-1]
        if args[1] == "inspect":
            return "image healthy"
        if args[2] == "dashboard":
            return check.digest(check.ROOT / "apps/dashboard/nginx.conf") + "  /etc/nginx/conf.d/default.conf"
        return ("old" if args[2] == "worker" else check.digest(check.ROOT / "uv.lock")) + "  uv.lock"

    monkeypatch.setattr(check, "output", output)
    report = check.verify()
    assert not report["verified"]
    assert [k for k, v in report["services"].items() if not v["verified"]] == ["worker"]
    assert check.compare({"added": "a"}, {"removed": "b"}) == ["added", "removed"]
