from django.urls import path

from . import views

app_name = 'analytics'

urlpatterns = [
    path(
        'api/issues-per-month/',
        views.issues_per_month_json,
        name='api_issues_per_month',
    ),
    path(
        'api/top-categories/',
        views.top_categories_json,
        name='api_top_categories',
    ),
    path(
        'api/most-borrowed/',
        views.most_borrowed_json,
        name='api_most_borrowed',
    ),
    path(
        'api/rising-categories/',
        views.rising_categories_json,
        name='api_rising_categories',
    ),
    path(
        'api/activity-feed/',
        views.activity_feed_json,
        name='api_activity_feed',
    ),
    path(
        'overdue/<int:issue_id>/remind/',
        views.send_overdue_reminder_view,
        name='send_overdue_reminder',
    ),
    path('audit-logs/', views.audit_log_list_view, name='audit_logs'),
    path('shelf-map/', views.shelf_map_view, name='shelf_map'),
    path('community-goal/', views.set_community_goal_view, name='set_community_goal'),
    path('inventory-health/', views.inventory_health_view, name='inventory_health'),
    path('lost-damaged/', views.lost_damaged_report_view, name='lost_damaged_report'),
    path('reports/', views.reports_page_view, name='reports'),
    path('reports/export/overdue/', views.export_overdue_csv, name='export_overdue_csv'),
    path(
        'reports/export/member-history/',
        views.export_member_history_csv,
        name='export_member_history_csv',
    ),
    path(
        'reports/export/inventory/',
        views.export_inventory_csv,
        name='export_inventory_csv',
    ),
]
