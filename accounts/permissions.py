from functools import wraps

from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.utils.http import url_has_allowed_host_and_scheme

from .models import User


def safe_redirect(request, fallback: str):
    """Redirect to POST/GET `next` only if it targets this host; otherwise `fallback`."""
    next_url = request.POST.get('next') or request.GET.get('next')
    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(next_url)
    return redirect(fallback)


def user_has_role(user, allowed_roles) -> bool:
    """Return True if the authenticated user holds one of the allowed roles."""
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser and User.Role.ADMIN in allowed_roles:
        return True
    return user.role in allowed_roles


def role_required(*allowed_roles):
    """Decorator restricting view access to authenticated users with specific roles."""

    def decorator(view_func):
        @wraps(view_func)
        def _wrapped_view(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if not user_has_role(request.user, allowed_roles):
                raise PermissionDenied
            return view_func(request, *args, **kwargs)

        return _wrapped_view

    return decorator


def staff_required(view_func):
    """Allow access only to admin and librarian roles."""
    return role_required(User.Role.ADMIN, User.Role.LIBRARIAN)(view_func)


def admin_required(view_func):
    """Allow access only to the admin role."""
    return role_required(User.Role.ADMIN)(view_func)


def member_required(view_func):
    """Allow access only to the member role."""
    return role_required(User.Role.MEMBER)(view_func)


class RoleRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    """CBV mixin enforcing that the logged-in user holds an allowed role."""

    allowed_roles: tuple[str, ...] = ()

    def test_func(self) -> bool:
        return user_has_role(self.request.user, self.allowed_roles)

    def handle_no_permission(self):
        if not self.request.user.is_authenticated:
            return super().handle_no_permission()
        raise PermissionDenied


class StaffRequiredMixin(RoleRequiredMixin):
    """Restrict CBV access to admin and librarian users."""

    allowed_roles = (User.Role.ADMIN, User.Role.LIBRARIAN)


class AdminRequiredMixin(RoleRequiredMixin):
    """Restrict CBV access to admin users."""

    allowed_roles = (User.Role.ADMIN,)


class MemberRequiredMixin(RoleRequiredMixin):
    """Restrict CBV access to member users."""

    allowed_roles = (User.Role.MEMBER,)
