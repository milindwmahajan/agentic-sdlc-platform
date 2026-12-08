import base64

import pytest
from sdlc_platform.live.policy import Changes, GateError, apply_changes
from sdlc_platform.live.providers import GitHub


def test_deployment_context_is_readable_but_generated_changes_cannot_edit_it():
    github = GitHub.__new__(GitHub)
    sources = {"compose.yaml": "ports: ['127.0.0.1:4182:8000']", "Dockerfile": "FROM python"}

    def call(method, path):
        if path.startswith("git/trees/"):
            return {"tree": [{"path": p, "mode": "100644", "type": "blob", "sha": p} for p in sources]}
        return {"content": base64.b64encode(sources[path.removeprefix("git/blobs/")].encode()).decode()}

    github.call = call
    assert github.files("tree") == sources
    for path in sources:
        with pytest.raises(GateError, match="protected path"):
            apply_changes(
                sources,
                Changes(summary="change config", files=[{"path": path, "content": "changed"}]),
                "implementer",
            )
