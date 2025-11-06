from django.urls import path
from . import views

urlpatterns = [
    path('', views.home, name='home'),
    path('history/', views.history, name='history'),
    path('health/', views.health, name='health'),
    path('export/csv/', views.export_csv, name='export_csv'), 
]