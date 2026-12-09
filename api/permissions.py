from rest_framework.permissions import SAFE_METHODS, BasePermission


class IsAuthenticatedReadOnly(BasePermission):
    """Allow authenticated users read-only access to approved API views."""

    def has_permission(self, request, view) -> bool:
        return bool(
            request.user
            and request.user.is_authenticated
            and request.method in SAFE_METHODS
        )
