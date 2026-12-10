from django.urls import reverse
from django.utils.translation import gettext as _


def layout_context(request):
    """Provide structured breadcrumbs and active shell section metadata."""
    breadcrumbs = []
    sidebar_group = ''

    user = getattr(request, 'user', None)
    is_auth = bool(user and user.is_authenticated)
    is_staff = bool(
        is_auth and (user.is_superuser or getattr(user, 'role', '') in ('admin', 'librarian'))
    )

    if not is_auth:
        return {
            'auto_breadcrumbs': [],
            'active_sidebar_group': '',
            'is_staff_shell': False,
        }

    home_url = reverse('accounts:home')
    breadcrumbs.append({'label': _('Archive'), 'url': home_url})

    match = getattr(request, 'resolver_match', None)
    url_name = getattr(match, 'url_name', '') or ''
    app_name = getattr(match, 'app_name', '') or ''

    route_map = {
        # Insights
        'admin_dashboard': (_('Insights'), _('Admin Dashboard'), 'insights'),
        'librarian_dashboard': (_('Insights'), _('Librarian Desk'), 'insights'),
        'reports': (_('Insights'), _('Reports & Exports'), 'insights'),
        'lost_damaged_report': (_('Insights'), _('Lost & Damaged'), 'insights'),
        'inventory_health': (_('Insights'), _('Inventory Health'), 'insights'),
        'shelf_map': (_('Insights'), _('Visual Shelf Map'), 'insights'),
        'audit_logs': (_('System'), _('Audit Logs'), 'system'),
        # Circulation
        'issue_book': (_('Circulation'), _('Issue Book'), 'circulation'),
        'return_book': (_('Circulation'), _('Return Book'), 'circulation'),
        'active_issues': (_('Circulation'), _('Active Issues'), 'circulation'),
        'overdue_issues': (_('Circulation'), _('Overdue Issues'), 'circulation'),
        'issue_history': (_('Circulation'), _('Issue History'), 'circulation'),
        'report_lost_damaged': (_('Circulation'), _('Condition Report'), 'circulation'),
        'room_schedule': (_('Circulation'), _('Study Rooms'), 'circulation'),
        'room_manage': (_('Circulation'), _('Manage Rooms'), 'circulation'),
        'room_edit': (_('Circulation'), _('Edit Room'), 'circulation'),
        # Catalog
        'book_list': (_('Catalog'), _('Books'), 'catalog'),
        'book_create': (_('Catalog'), _('Add Book'), 'catalog'),
        'book_detail': (_('Catalog'), _('Book Record'), 'catalog'),
        'book_update': (_('Catalog'), _('Edit Book'), 'catalog'),
        'book_delete': (_('Catalog'), _('Delete Book'), 'catalog'),
        'category_list': (_('Catalog'), _('Categories'), 'catalog'),
        'category_create': (_('Catalog'), _('Add Category'), 'catalog'),
        'category_update': (_('Catalog'), _('Edit Category'), 'catalog'),
        'category_delete': (_('Catalog'), _('Delete Category'), 'catalog'),
        'book_request_manage': (_('Catalog'), _('Book Requests'), 'catalog'),
        'book_request_list': (_('Catalog'), _('Book Requests'), 'catalog'),
        'donation_manage': (_('Catalog'), _('Book Donations'), 'catalog'),
        'donation_list': (_('Catalog'), _('Donate a Book'), 'catalog'),
        'review_list': (_('Catalog'), _('Review Moderation'), 'catalog'),
        # People
        'manage_members': (_('People'), _('Members'), 'people'),
        'member_create': (_('People'), _('Add Member'), 'people'),
        'member_detail': (_('People'), _('Member Profile'), 'people'),
        'member_edit': (_('People'), _('Edit Member'), 'people'),
        'member_card': (_('People'), _('QR Library Card'), 'people'),
        'my_profile': (_('Account'), _('My Profile'), 'system'),
        'profile_edit': (_('Account'), _('Edit Profile'), 'system'),
        'password_change': (_('Account'), _('Change Password'), 'system'),
        'two_factor_setup': (_('System'), _('Two-Factor Security'), 'system'),
        # Member personal shelf pages
        'member_dashboard': (_('My Shelf'), _('Home'), ''),
        'my_reservations': (_('My Shelf'), _('Reservations'), ''),
        'wishlist': (_('My Shelf'), _('Wishlist'), ''),
        'my_history': (_('My Shelf'), _('Reading History'), ''),
        'blind_date': (_('My Shelf'), _('Mystery Pick'), ''),
        'my_capsules': (_('My Shelf'), _('Time Capsules'), ''),
        'reading_twin': (_('My Shelf'), _('Reading Twin'), ''),
    }

    if url_name in route_map:
        group_label, page_label, group_key = route_map[url_name]
        sidebar_group = group_key
        if url_name in ('admin_dashboard', 'librarian_dashboard', 'member_dashboard'):
            breadcrumbs.append({'label': page_label, 'url': ''})
        else:
            breadcrumbs.append({'label': group_label, 'url': ''})
            breadcrumbs.append({'label': page_label, 'url': ''})
    elif app_name:
        breadcrumbs.append({'label': app_name.title(), 'url': ''})

    stamp_slip = None
    if hasattr(request, 'session'):
        stamp_slip = request.session.pop('lms_stamp_slip', None)

    return {
        'auto_breadcrumbs': breadcrumbs,
        'active_sidebar_group': sidebar_group,
        'is_staff_shell': is_staff,
        'stamp_slip': stamp_slip,
    }
