from django.contrib import admin

from .models import AuditLog, CommunityGoal


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    """Admin configuration for audit log entries."""

    list_display = ('timestamp', 'user', 'action', 'target')
    list_filter = ('action', 'timestamp')
    search_fields = ('user__username', 'target', 'details')
    readonly_fields = ('user', 'action', 'target', 'details', 'timestamp')


@admin.register(CommunityGoal)
class CommunityGoalAdmin(admin.ModelAdmin):
    """Admin configuration for monthly library-wide community goals."""

    list_display = ('year', 'month', 'target_books', 'updated_by', 'updated_at')
    list_filter = ('year', 'month')
