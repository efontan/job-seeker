"""Protection from other websites open in the owner's browser (ADR 0005).

A web page the owner visits runs inside their network, and must not be able to use the app
from there.
"""

import ipaddress
from collections.abc import Iterable
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from starlette.websockets import WebSocketClose

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)


def _hostname(host: str) -> str | None:
    try:
        name = urlsplit(f"//{host}").hostname
    except ValueError:
        return None
    return name and name.rstrip(".")


def _is_ip_address(name: str) -> bool:
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


class BrowserProtection:
    """Rejects requests for unknown host names and changes asked for by other origins.

    - Host names: in a DNS rebinding attack, a page's own domain is pointed at this server so
      the browser lets it read the answers. Such a request still carries the attacker's domain
      as its Host. An IP address can't be rebound, so those are always accepted.
    - Origins: browsers let any page send simple POST requests and open WebSockets anywhere, and
      say in the Origin header who is asking. Requests without it don't come from a page.
    """

    def __init__(self, app: ASGIApp, allowed_hosts: Iterable[str]) -> None:
        self._app = app
        self._allowed = {"localhost", *(host.lower().rstrip(".") for host in allowed_hosts)}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "websocket":
            app = WebSocketClose() if self._rejection(scope) else self._app
            await app(scope, receive, send)
            return
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        async def send_protected(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.update(HEADERS)
                # The API's own documentation page loads its scripts from a CDN.
                if scope["path"] != "/docs":
                    headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
            await send(message)

        rejection = self._rejection(scope)
        await (rejection or self._app)(scope, receive, send_protected)

    def _rejection(self, scope: Scope) -> PlainTextResponse | None:
        headers = Headers(scope=scope)
        host = headers.get("host", "")
        name = _hostname(host)
        if name is None or not (name in self._allowed or _is_ip_address(name)):
            return PlainTextResponse(
                "Unknown host name. Add it to ALLOWED_HOSTS to use it.", status_code=400
            )
        origin = headers.get("origin")
        if (
            scope.get("method") not in SAFE_METHODS  # a WebSocket has none, and can do anything
            and origin is not None
            and urlsplit(origin).netloc.lower() != host.lower()
        ):
            return PlainTextResponse("Requests from other sites are not allowed.", status_code=403)
        return None
