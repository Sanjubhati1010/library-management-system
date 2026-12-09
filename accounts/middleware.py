from django.conf import settings
from django.contrib import messages
from django.shortcuts import redirect
from django.urls import reverse

from accounts.models import User


class EnforceAdmin2FAMiddleware:
    """Redirect admins to 2FA setup when REQUIRE_ADMIN_2FA is enabled and 2FA is not active."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if getattr(settings, 'REQUIRE_ADMIN_2FA', False):
            user = getattr(request, 'user', None)
            if (
                user is not None
                and user.is_authenticated
                and (user.is_superuser or user.role == User.Role.ADMIN)
                and not user.requires_two_factor()
            ):
                setup_url = reverse('accounts:two_factor_setup')
                allowed_prefixes = (
                    setup_url,
                    reverse('accounts:logout'),
                    '/i18n/',
                    '/static/',
                    '/media/',
                )
                if not any(request.path.startswith(prefix) for prefix in allowed_prefixes):
                    messages.warning(
                        request,
                        'Two-factor authentication is mandatory for administrators. Please complete setup first.',
                    )
                    return redirect(setup_url)

        return self.get_response(request)
