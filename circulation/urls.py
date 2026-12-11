from django.urls import path

from . import views

app_name = 'circulation'

urlpatterns = [
    path('issue/', views.issue_book_view, name='issue_book'),
    path('return/', views.return_book_view, name='return_book'),
    path('active/', views.active_issues_view, name='active_issues'),
    path('overdue/', views.overdue_issues_view, name='overdue_issues'),
    path('history/', views.issue_history_view, name='issue_history'),
    path('issues/<int:pk>/renew/', views.renew_issue_view, name='renew_issue'),
    path('issues/<int:pk>/pay-fine/', views.mark_fine_paid_view, name='mark_fine_paid'),
    path('issues/<int:pk>/pay-demo/', views.pay_fine_demo_view, name='pay_fine_demo'),
    path('issues/<int:pk>/receipt/', views.fine_receipt_pdf_view, name='fine_receipt_pdf'),
    path('issues/<int:pk>/waive-fine/', views.waive_fine_view, name='waive_fine'),
    path('issues/<int:pk>/condition/', views.report_lost_damaged_view, name='report_lost_damaged'),
    # Reservations, Wishlist & Notifications
    path('reserve/<int:book_id>/', views.reserve_book_view, name='reserve_book'),
    path(
        'reservations/<int:pk>/cancel/',
        views.cancel_reservation_view,
        name='cancel_reservation',
    ),
    path('my-reservations/', views.my_reservations_view, name='my_reservations'),
    path('wishlist/', views.wishlist_view, name='wishlist'),
    path(
        'wishlist/toggle/<int:book_id>/',
        views.toggle_wishlist_view,
        name='toggle_wishlist',
    ),
    path(
        'notifications/<int:pk>/read/',
        views.mark_notification_read_view,
        name='notification_read',
    ),
    path(
        'notifications/mark-all-read/',
        views.mark_all_notifications_read_view,
        name='notifications_mark_all_read',
    ),
    # Study Room Booking
    path('rooms/', views.room_schedule_view, name='room_schedule'),
    path(
        'rooms/bookings/<int:pk>/cancel/',
        views.cancel_room_booking_view,
        name='room_booking_cancel',
    ),
    path('rooms/manage/', views.room_manage_view, name='room_manage'),
    path('rooms/manage/<int:pk>/edit/', views.room_edit_view, name='room_edit'),
    path('rooms/manage/<int:pk>/delete/', views.room_delete_view, name='room_delete'),
    # Blind Date With a Book (Mystery Pick) & Time Capsules
    path('blind-date/', views.blind_date_view, name='blind_date'),
    path('blind-date/<int:pk>/confirm/', views.blind_date_confirm_view, name='blind_date_confirm'),
    path('blind-date/<int:pk>/cancel/', views.blind_date_cancel_view, name='blind_date_cancel'),
    path('blind-date/<int:pk>/reveal/', views.blind_date_reveal_view, name='blind_date_reveal'),
    path('blind-date/<int:pk>/rate/', views.blind_date_rate_view, name='blind_date_rate'),
    path('capsules/', views.my_capsules_view, name='my_capsules'),
]
