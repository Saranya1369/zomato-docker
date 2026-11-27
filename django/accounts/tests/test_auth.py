from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse


@override_settings(GOOGLE_CLIENT_ID="test-client", GOOGLE_ALLOWED_EMAILS=set())
class SeparateAdminSessionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser(
            username="admin", email="admin@example.com", password="admin-test-password"
        )

    def google_login(self):
        with patch("accounts.views.id_token.verify_oauth2_token", return_value={
            "sub": "123456", "email": "customer@example.com",
            "email_verified": True, "given_name": "Customer",
        }):
            response = self.client.post(
                reverse("google_login"), {"credential": "test-token"},
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 200)
        return response

    def admin_login(self):
        response = self.client.post(reverse("admin:login"), {
            "username": "admin", "password": "admin-test-password",
            "next": reverse("admin:index"),
        })
        self.assertEqual(response.status_code, 302)
        self.assertIn(settings.ADMIN_SESSION_COOKIE_NAME, response.cookies)
        self.assertNotIn(settings.SESSION_COOKIE_NAME, response.cookies)
        self.assertEqual(
            response.cookies[settings.ADMIN_SESSION_COOKIE_NAME]["path"], "/admin/"
        )

    def assert_customer_logged_in(self):
        response = self.client.get(reverse("current_user"))
        self.assertTrue(response.json()["authenticated"])
        self.assertEqual(response.json()["user"]["email"], "customer@example.com")

    def assert_admin_logged_in(self):
        response = self.client.get(reverse("admin:index"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.wsgi_request.user.pk, self.admin.pk)

    def test_google_login_does_not_authenticate_admin(self):
        self.google_login()
        response = self.client.get(reverse("admin:login"))
        self.assertFalse(response.wsgi_request.user.is_authenticated)
        self.assertNotContains(response, "You are authenticated as")
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)

    def test_admin_login_does_not_authenticate_customer(self):
        self.admin_login()
        self.assertFalse(self.client.get(reverse("current_user")).json()["authenticated"])
        self.assert_admin_logged_in()

    def test_admin_login_and_logout_preserve_customer_session(self):
        self.google_login()
        self.admin_login()
        self.assert_customer_logged_in()
        self.assert_admin_logged_in()
        response = self.client.post(reverse("admin:logout"))
        self.assertEqual(response.cookies[settings.ADMIN_SESSION_COOKIE_NAME]["max-age"], 0)
        self.assertNotIn(settings.SESSION_COOKIE_NAME, response.cookies)
        self.assert_customer_logged_in()
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)

    def test_google_login_and_logout_preserve_admin_session(self):
        self.admin_login()
        self.google_login()
        self.assert_customer_logged_in()
        self.assert_admin_logged_in()
        self.assertEqual(self.client.post(reverse("logout_user")).status_code, 200)
        self.assertFalse(self.client.get(reverse("current_user")).json()["authenticated"])
        self.assert_admin_logged_in()

    def test_admin_only_logout_deletes_admin_cookie(self):
        self.admin_login()
        response = self.client.post(reverse("admin:logout"))
        cookie = response.cookies[settings.ADMIN_SESSION_COOKIE_NAME]
        self.assertEqual(cookie["max-age"], 0)
        self.assertEqual(cookie["path"], "/admin/")
        self.assertNotIn(settings.SESSION_COOKIE_NAME, response.cookies)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)
