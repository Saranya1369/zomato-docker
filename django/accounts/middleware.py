from django.conf import settings
from django.contrib.sessions.middleware import SessionMiddleware


class SeparateAdminSessionMiddleware(SessionMiddleware):
    """Keep admin authentication independent of the customer session."""

    def process_request(self, request):
        request.uses_admin_session = (
            request.path_info == "/admin"
            or request.path_info.startswith("/admin/")
        )
        cookie_name = (
            settings.ADMIN_SESSION_COOKIE_NAME
            if request.uses_admin_session
            else settings.SESSION_COOKIE_NAME
        )
        request.session = self.SessionStore(request.COOKIES.get(cookie_name))

    def process_response(self, request, response):
        # Django handles saving, expiry, rotation and deletion as usual. Rename
        # only the outgoing admin cookie, without changing global settings.
        if not getattr(request, "uses_admin_session", False):
            return super().process_response(request, response)

        # The parent also checks the incoming cookie when deleting an empty
        # session. Give it the admin cookie for that check (including logout).
        original_cookies = request.COOKIES
        request.COOKIES = original_cookies.copy()
        request.COOKIES.pop(settings.SESSION_COOKIE_NAME, None)
        if settings.ADMIN_SESSION_COOKIE_NAME in original_cookies:
            request.COOKIES[settings.SESSION_COOKIE_NAME] = original_cookies[
                settings.ADMIN_SESSION_COOKIE_NAME
            ]
        try:
            response = super().process_response(request, response)
        finally:
            request.COOKIES = original_cookies

        if request.uses_admin_session:
            cookie = response.cookies.pop(settings.SESSION_COOKIE_NAME, None)
            if cookie is not None:
                name = settings.ADMIN_SESSION_COOKIE_NAME
                response.set_cookie(name, cookie.value)
                response.cookies[name].update(dict(cookie.items()))
                response.cookies[name]["path"] = settings.ADMIN_SESSION_COOKIE_PATH
        return response
