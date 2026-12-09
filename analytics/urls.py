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
        'overdue/<int:issue_id>/remind/',
        views.send_overdue_reminder_view,
        name='send_overdue_reminder',
    ),
    path('audit-logs/', views.audit_log_list_view, name='audit_logs'),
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
