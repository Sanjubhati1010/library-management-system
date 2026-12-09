from django.urls import path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.authtoken.views import obtain_auth_token

from . import views

app_name = 'api'

urlpatterns = [
    path('books/', views.BookListAPIView.as_view(), name='book-list'),
    path('books/<int:pk>/', views.BookDetailAPIView.as_view(), name='book-detail'),
    path('my-issues/', views.MyIssuesListAPIView.as_view(), name='my-issues'),
    path('my-reservations/', views.MyReservationsListAPIView.as_view(), name='my-reservations'),
    path('my-fines/', views.MyFinesListAPIView.as_view(), name='my-fines'),
    path('token/', obtain_auth_token, name='token-obtain'),
    path('schema/', SpectacularAPIView.as_view(), name='schema'),
    path('docs/', SpectacularSwaggerView.as_view(url_name='api:schema'), name='docs'),
]
