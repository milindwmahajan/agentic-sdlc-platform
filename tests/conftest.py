"""Shared deterministic boundaries; real dispatch persistence has separate DB tests."""

import pytest


@pytest.fixture
def direct_dispatch_stub(monkeypatch):
    from sdlc_platform import dispatch

    monkeypatch.setenv("SDLC_MODE", "hybrid")
    rows = {}

    def enqueue(key, fingerprint, payload):
        rows[key] = {"payload": payload, "request_digest": fingerprint, "status": "pending"}
        return True

    async def send(client, key=None):
        await client.start_workflow("LiveWorkflow", rows[key]["payload"], id=key, task_queue="sdlc-live")
        rows[key]["status"] = "started"

    monkeypatch.setattr(dispatch, "enqueue", enqueue)
    monkeypatch.setattr(dispatch, "get", rows.get)
    monkeypatch.setattr(dispatch, "dispatch_one", send)
    return rows
