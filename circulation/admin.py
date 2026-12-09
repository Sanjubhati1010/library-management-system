from django.contrib import admin

from .models import Issue, Notification, Reservation, Room, RoomBooking, Wishlist


@admin.register(Issue)
class IssueAdmin(admin.ModelAdmin):
    """Admin configuration for book issues and returns."""

    list_display = (
        'book',
        'member',
        'issue_date',
        'due_date',
        'return_date',
        'fine_amount',
        'fine_paid',
        'fine_waived',
        'renewed',
    )
    list_filter = ('fine_paid', 'fine_waived', 'renewed', 'issue_date', 'due_date')
    search_fields = (
        'book__title',
        'book__isbn',
        'member__username',
        'member__member_code',
    )
    readonly_fields = ('issue_date',)


@admin.register(Reservation)
class ReservationAdmin(admin.ModelAdmin):
    """Admin configuration for book reservations."""

    list_display = ('book', 'member', 'status', 'reserved_on', 'notified_at', 'expires_at')
    list_filter = ('status', 'reserved_on')
    search_fields = ('book__title', 'member__username', 'member__member_code')
    readonly_fields = ('reserved_on',)


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    """Admin configuration for in-app notifications."""

    list_display = ('member', 'message', 'is_read', 'created_at')
    list_filter = ('is_read', 'created_at')
    search_fields = ('member__username', 'message')


@admin.register(Wishlist)
class WishlistAdmin(admin.ModelAdmin):
    """Admin configuration for member wishlists."""

    list_display = ('book', 'member', 'created_at')
    search_fields = ('book__title', 'member__username')


@admin.register(Room)
class RoomAdmin(admin.ModelAdmin):
    """Admin configuration for study rooms."""

    list_display = ('name', 'capacity', 'location', 'is_active')
    list_filter = ('is_active',)
    search_fields = ('name', 'location', 'amenities')


@admin.register(RoomBooking)
class RoomBookingAdmin(admin.ModelAdmin):
    """Admin configuration for study room bookings."""

    list_display = ('room', 'member', 'date', 'start_time', 'end_time', 'status')
    list_filter = ('status', 'date', 'room')
    search_fields = ('room__name', 'member__username', 'purpose')
