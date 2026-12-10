"""Strict URL validation and DNS-rebinding SSRF guard for custom OpenAI-compatible endpoints."""

import ipaddress
import socket
from urllib.parse import urlparse

from .policy import GateError

LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "host.docker.internal", "::1"})
INTERNAL_SERVICE_HOSTS = frozenset({"api", "postgres", "temporal", "worker", "live-worker", "dashboard"})


def validate_endpoint_url(raw_url: str) -> str:
    """Validate and normalize an operator-registered OpenAI-compatible base URL."""
    if not isinstance(raw_url, str):
        raise GateError("Endpoint URL must be a string")
    url = raw_url.strip()
    if not url or url != raw_url or any(ch.isspace() for ch in url) or len(url) > 256:
        raise GateError("Invalid endpoint URL format")
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    if scheme not in {"https", "http"} or not parsed.netloc or not parsed.hostname:
        raise GateError("Endpoint URL must include a valid scheme and host")
    if parsed.username or parsed.password:
        raise GateError("Endpoint URL must not contain embedded credentials")
    if parsed.query or parsed.fragment:
        raise GateError("Endpoint URL must not contain query parameters or fragments")
    if ".." in parsed.path.split("/"):
        raise GateError("Endpoint URL must not contain path traversal")
    host = parsed.hostname.lower()
    if host in INTERNAL_SERVICE_HOSTS:
        raise GateError("Endpoint URL cannot target internal platform services")
    if scheme == "http" and host not in LOCAL_HOSTS:
        raise GateError(
            "Remote endpoints must use https://; http:// is only allowed for local loopback hosts"
        )
    return url.rstrip("/")


def resolve_endpoint(raw_url: str) -> tuple[str, str]:
    """Resolve DNS before outbound HTTP to block private, link-local, metadata, and internal IPs."""
    url = validate_endpoint_url(raw_url)
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    is_local_host = host in LOCAL_HOSTS
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        raise GateError("Endpoint host could not be resolved safely") from None
    if not infos:
        raise GateError("Endpoint host resolved to no network addresses")
    for info in infos:
        ip_str = info[4][0].split("%", 1)[0]
        try:
            addr = ipaddress.ip_address(ip_str)
        except ValueError:
            raise GateError("Endpoint resolved to an invalid IP address") from None
        if addr.is_link_local or addr.is_multicast or addr.is_unspecified:
            raise GateError("Endpoint resolved to a disallowed link-local or multicast address")
        if is_local_host:
            if not (addr.is_loopback or host == "host.docker.internal"):
                raise GateError("Local endpoint host must resolve to a loopback or Docker host address")
        elif addr.is_private or addr.is_loopback or addr.is_reserved:
            raise GateError("Remote endpoint resolved to a disallowed private or internal address")
    return url, infos[0][4][0].split("%", 1)[0]


def assert_safe_resolved_host(raw_url: str) -> str:
    return resolve_endpoint(raw_url)[0]


# Only custom provider requests opt in. Context-local state avoids global DNS hooks.
from contextvars import ContextVar
from functools import wraps

import httpx

_pinned = ContextVar("pinned_endpoint", default=False)


def pin_endpoint_requests(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        token = _pinned.set(True)
        try:
            return fn(*args, **kwargs)
        finally:
            _pinned.reset(token)

    return wrapped


class PinnedEndpointTransport(httpx.BaseTransport):
    """Connect to the validated IP; retain the original HTTP Host and TLS SNI.

    Proxy environment variables are deliberately ignored. Redirects remain disabled
    by the caller. Every request is checked, including reuse after a DNS change.
    """

    def __init__(self):
        self.inner = httpx.HTTPTransport(trust_env=False, retries=0)

    def handle_request(self, request):
        _, address = resolve_endpoint(str(request.url))
        original_host = request.url.host
        forwarded = httpx.Request(
            request.method,
            request.url.copy_with(host=address),
            headers=request.headers,
            stream=request.stream,
            extensions={**request.extensions, "sni_hostname": original_host},
        )
        return self.inner.handle_request(forwarded)

    def close(self):
        self.inner.close()


def endpoint_transport_options():
    return {"transport": PinnedEndpointTransport(), "trust_env": False} if _pinned.get() else {}
