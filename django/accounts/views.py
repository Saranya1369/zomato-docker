from django.conf import settings
from django.contrib.auth import get_user_model, login, logout
from django.db import transaction
from django.middleware.csrf import get_token
from django.views.decorators.csrf import csrf_protect
from rest_framework.decorators import api_view
from rest_framework.response import Response

from google.auth import exceptions as google_exceptions
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token

from .models import GoogleAccount


def user_data(user):
    return {
        "id": user.pk,
        "email": user.email,
        "name": user.get_full_name() or user.email,
    }


@api_view(["POST"])
@csrf_protect
def google_login(request):
    try:
        data = request.data
        credential = data.get("credential")
    except (ValueError, AttributeError):
        return Response(
            {"error": "Invalid request"},
            status=400,
        )

    if not isinstance(credential, str) or not credential:
        return Response(
            {"error": "Google credential is required"},
            status=400,
        )

    if not settings.GOOGLE_CLIENT_ID:
        return Response(
            {"error": "Google authentication is not configured"},
            status=503,
        )

    try:
        info = id_token.verify_oauth2_token(
            credential,
            google_requests.Request(),
            settings.GOOGLE_CLIENT_ID,
        )
    except (ValueError, google_exceptions.GoogleAuthError):
        return Response(
            {"error": "Google authentication failed"},
            status=401,
        )

    email = info.get("email", "").strip().lower()
    google_sub = info.get("sub")

    if not google_sub or not email or not info.get("email_verified"):
        return Response(
            {"error": "Invalid Google identity"},
            status=403,
        )

    if settings.GOOGLE_ALLOWED_EMAILS and email not in settings.GOOGLE_ALLOWED_EMAILS:
        return Response(
            {"error": "This Google account is not authorized"},
            status=403,
        )
    User = get_user_model()

    with transaction.atomic():
        user, created = User.objects.get_or_create(
            username=f"google_{google_sub}",
            defaults={
                "email": email,
                "first_name": info.get("given_name", "")[:150],
                "last_name": info.get("family_name", "")[:150],
            },
        )

        if created:
            user.set_unusable_password()
            user.save(update_fields=["password"])

        account, _ = GoogleAccount.objects.get_or_create(
            google_sub=google_sub,
            defaults={
                "user": user,
                "email": email,
                "picture": info.get("picture", "")[:1000],
            },
        )

        user = account.user

        if not user.is_active:
            return Response(
                {"error": "Account is disabled"},
                status=403,
            )

        user.email = email
        user.first_name = info.get("given_name", "")[:150]
        user.last_name = info.get("family_name", "")[:150]
        user.save(update_fields=["email", "first_name", "last_name"])

        account.email = email
        account.picture = info.get("picture", "")[:1000]
        account.save(update_fields=["email", "picture"])

    login(
        request,
        user,
        backend="django.contrib.auth.backends.ModelBackend",
    )

    return Response({
        "authenticated": True,
        "user": user_data(user),
        "csrfToken": get_token(request),
    })


@api_view(["GET"])
def current_user(request):
    return Response({
        "authenticated": request.user.is_authenticated,
        "user": (
            user_data(request.user)
            if request.user.is_authenticated
            else None
        ),
        "csrfToken": get_token(request),
    })


@api_view(["POST"])
@csrf_protect
def logout_user(request):
    logout(request)

    return Response({
        "authenticated": False,
        "csrfToken": get_token(request),
    })
