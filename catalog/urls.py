from django.urls import path

from . import views

app_name = 'catalog'

urlpatterns = [
    path('', views.book_list_view, name='book_list'),
    path('import/', views.bulk_import_books_view, name='bulk_import'),
    path('import/sample/', views.bulk_import_sample_view, name='bulk_import_sample'),
    path('labels/', views.barcode_labels_view, name='barcode_labels'),
    path('books/add/', views.book_create_view, name='book_create'),
    path('books/<int:pk>/', views.book_detail_view, name='book_detail'),
    path('books/<int:pk>/review/', views.book_review_submit_view, name='book_review'),
    path('books/<int:pk>/notes/add/', views.add_book_note_view, name='add_book_note'),
    path('books/<int:pk>/ai/insights/', views.generate_book_insight_view, name='generate_book_insight'),
    path('books/<int:pk>/ai/ask/', views.ask_book_ai_view, name='ask_book_ai'),
    path('notes/<int:pk>/toggle-hide/', views.toggle_book_note_hide_view, name='toggle_book_note_hide'),
    path('books/<int:pk>/edit/', views.book_update_view, name='book_update'),
    path('books/<int:pk>/delete/', views.book_delete_view, name='book_delete'),
    path('reviews/', views.review_list_view, name='review_list'),
    path('reviews/<int:pk>/delete/', views.review_delete_view, name='review_delete'),
    path('categories/', views.category_list_view, name='category_list'),
    path('categories/add/', views.category_create_view, name='category_create'),
    path('categories/<int:pk>/edit/', views.category_update_view, name='category_update'),
    path('categories/<int:pk>/delete/', views.category_delete_view, name='category_delete'),
    path('requests/', views.book_request_list_create_view, name='book_request_list'),
    path('requests/manage/', views.book_request_manage_view, name='book_request_manage'),
    path('requests/<int:pk>/review/', views.book_request_review_view, name='book_request_review'),
    path('donations/', views.donation_list_create_view, name='donation_list'),
    path('donations/manage/', views.donation_manage_view, name='donation_manage'),
    path('donations/<int:pk>/review/', views.donation_review_view, name='donation_review'),
    path('api/isbn-lookup/', views.isbn_lookup_view, name='isbn_lookup'),
]
