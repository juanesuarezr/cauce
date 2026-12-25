import time

from django.contrib.auth import logout

from .context import acting, current

CSP = (
    "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
    "object-src 'none'; frame-src 'self' blob:; frame-ancestors 'self'; base-uri 'none'; form-action 'self'"
)


class RequestContextMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        with acting(origin="web"):
            response = self.get_response(request)
            response["X-Correlation-Id"] = current().correlation_id
            response.setdefault("Content-Security-Policy", CSP)
            if request.path.startswith("/api/"):
                response["Cache-Control"] = "no-store, private"
            return response


class IdleTimeoutMiddleware:
    """Ends idle sessions. Background polling sends X-Background so it does not count as activity."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            now = time.time()
            if now - request.session.get("seen", now) > request.user.idle_minutes * 60:
                logout(request)
            elif not request.headers.get("X-Background"):
                # Written at most once a minute: every session save is a database write.
                if now - request.session.get("seen", 0) > 60:
                    request.session["seen"] = now
        return self.get_response(request)
