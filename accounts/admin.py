from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import ReadingGoal, User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    """Admin configuration for the custom User model."""

    list_display = (
        'username',
        'email',
        'role',
        'member_code',
        'is_active_member',
        'is_2fa_enabled',
        'reward_points',
        'is_staff',
    )
    list_filter = BaseUserAdmin.list_filter + ('role', 'is_active_member')
    fieldsets = BaseUserAdmin.fieldsets + (
        (
            'Library Profile',
            {
                'fields': (
                    'role',
                    'phone',
                    'member_code',
                    'is_active_member',
                    'is_2fa_enabled',
                    'reward_points',
                    'reading_twin_opt_in',
                    'reading_twin_nickname',
                ),
            },
        ),
    )
    add_fieldsets = BaseUserAdmin.add_fieldsets + (
        (
            'Library Profile',
            {
                'fields': (
                    'role',
                    'phone',
                    'member_code',
                    'is_active_member',
                    'is_2fa_enabled',
                    'reward_points',
                    'reading_twin_opt_in',
                    'reading_twin_nickname',
                ),
            },
        ),
    )


@admin.register(ReadingGoal)
class ReadingGoalAdmin(admin.ModelAdmin):
    """Admin configuration for yearly member reading goals."""

    list_display = ('member', 'year', 'target_books', 'updated_at')
    list_filter = ('year',)
    search_fields = ('member__username', 'member__member_code')
