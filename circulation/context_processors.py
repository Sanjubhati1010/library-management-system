from .models import Notification


def notifications_context(request):
    """Provide unread notification count and recent notifications for navbar bell."""
    if not request.user.is_authenticated:
        return {
            'unread_notifications_count': 0,
            'recent_notifications': [],
        }

    qs = Notification.objects.filter(member=request.user)
    return {
        'unread_notifications_count': qs.filter(is_read=False).count(),
        'recent_notifications': list(qs[:8]),
    }
