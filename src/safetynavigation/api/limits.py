"""Bound JSON writes and prevent caching user-entered route or search inputs."""

from safetynavigation.api.errors import error_response


def area_action(path: str, actions: set[str]) -> bool:
    parts = path.split("/")
    return len(parts) == 6 and parts[:4] == ["", "api", "v1", "areas"] and parts[-1] in actions


class CompareBodyLimit:
    def __init__(self, app, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope["path"].rstrip("/")
        method = scope["method"]
        private_write = method == "POST" and (
            path == "/api/v1/routes/compare" or area_action(path, {"place-search"})
        )
        private_read = method == "GET" and area_action(path, {"place-access", "viewport"})
        if not private_write and not private_read:
            await self.app(scope, receive, send)
            return

        async def forward(message):
            if message["type"] == "http.response.start":
                headers = [(k, v) for k, v in message["headers"] if k.lower() != b"cache-control"]
                message = {**message, "headers": [*headers, (b"cache-control", b"no-store")]}
            await send(message)

        if private_read:
            await self.app(scope, receive, forward)
            return

        headers = dict(scope["headers"])
        content_type = headers.get(b"content-type", b"").split(b";", 1)[0].strip().lower()
        if content_type != b"application/json":
            response = error_response(415, "unsupported_media_type", "Send application/json.")
            await response(scope, receive, send)
            return
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > self.max_bytes:
                response = error_response(
                    413, "request_too_large", "Request body exceeds its limit."
                )
                await response(scope, receive, send)
                return
            body.extend(chunk)
            if not message.get("more_body", False):
                break

        first = True

        async def replay():
            nonlocal first
            if first:
                first = False
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        await self.app(scope, replay, forward)
