from django.contrib import admin

from .models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    """Admin configuration for audit log entries."""

    list_display = ('timestamp', 'user', 'action', 'target')
    list_filter = ('action', 'timestamp')
    search_fields = ('user__username', 'target', 'details')
    readonly_fields = ('user', 'action', 'target', 'details', 'timestamp')
