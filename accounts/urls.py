from django.urls import path

from . import views

app_name = 'accounts'

urlpatterns = [
    path('login/', views.CustomLoginView.as_view(), name='login'),
    path('login/2fa/', views.two_factor_verify_view, name='two_factor_verify'),
    path('logout/', views.CustomLogoutView.as_view(), name='logout'),
    path('register/', views.register_view, name='register'),
    path('security/2fa/', views.two_factor_setup_view, name='two_factor_setup'),
    path('home/', views.home_redirect_view, name='home'),
    path(
        'dashboard/admin/',
        views.AdminDashboardView.as_view(),
        name='admin_dashboard',
    ),
    path(
        'dashboard/librarian/',
        views.LibrarianDashboardView.as_view(),
        name='librarian_dashboard',
    ),
    path(
        'dashboard/member/',
        views.MemberDashboardView.as_view(),
        name='member_dashboard',
    ),
    # Member management (admin & librarian)
    path('staff/members/', views.member_list_view, name='manage_members'),
    path('staff/members/add/', views.member_create_view, name='member_create'),
    path('members/<int:pk>/', views.member_detail_view, name='member_detail'),
    path('staff/members/<int:pk>/edit/', views.member_edit_view, name='member_edit'),
    path('staff/members/<int:pk>/plan/', views.member_plan_update_view, name='member_plan_update'),
    path(
        'staff/members/<int:pk>/toggle-active/',
        views.member_toggle_active_view,
        name='member_toggle_active',
    ),
    # QR Library ID card
    path('members/<int:pk>/card/', views.member_card_view, name='member_card'),
    path('members/<int:pk>/qr/', views.member_qr_image_view, name='member_qr'),
    # Self-service profile & password
    path('profile/', views.my_profile_view, name='my_profile'),
    path('profile/edit/', views.profile_edit_view, name='profile_edit'),
    path('year-in-review/', views.year_in_review_view, name='year_in_review'),
    path('year-in-review/download/', views.year_in_review_download_view, name='year_in_review_download'),
    path('reading-twin/', views.reading_twin_view, name='reading_twin'),
    path('help/', views.help_faq_view, name='help'),
    path('command-search/', views.command_palette_search_view, name='command_search'),
    path(
        'profile/reading-goal/',
        views.set_reading_goal_view,
        name='set_reading_goal',
    ),
    path(
        'profile/password/',
        views.CustomPasswordChangeView.as_view(),
        name='password_change',
    ),
    # Role-protected navigation endpoints
    path(
        'staff/books/',
        views.StaffWorkspacePlaceholderView.as_view(
            section_title='Manage Books',
            section_subtitle='Add, edit, categorize, and track physical/digital library holdings.',
            section_icon='bi-journal-bookmark',
        ),
        name='manage_books',
    ),
    path(
        'staff/circulation/',
        views.StaffWorkspacePlaceholderView.as_view(
            section_title='Issue & Return Books',
            section_subtitle='Check out copies, process returns, and calculate overdue fines.',
            section_icon='bi-arrow-left-right',
        ),
        name='manage_circulation',
    ),
    path(
        'catalog/',
        views.MemberCatalogPlaceholderView.as_view(),
        name='browse_books',
    ),
    path(
        'member/reservations/',
        views.MemberReservationsView.as_view(),
        name='my_reservations',
    ),
    path(
        'member/history/',
        views.MemberHistoryView.as_view(),
        name='my_history',
    ),
]
