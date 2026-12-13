from contextlib import contextmanager
from contextvars import ContextVar

current = ContextVar("repository_profile", default=None)


@contextmanager
def scope(profile):
    token = current.set(profile)
    try:
        yield
    finally:
        current.reset(token)


def selected():
    value = current.get()
    return value["repository"] if value else None


def require_ready():
    from ..live.policy import GateError
    from .store import execution

    value = current.get()
    if value and value.get("registry_revision"):
        latest = execution(value["repository"], ready=True)
        if latest != value:
            raise GateError("Repository profile changed; refresh and run preflight before proceeding")
    return value


def for_slug(slug, ready=False):
    from .store import execution

    return scope(execution(slug, ready=ready))


def plan_approval_mode():
    from ..live.policy import profile

    return profile().get("plan_approval_mode", "manual")
