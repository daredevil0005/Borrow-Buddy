from django.urls import path

from . import views

urlpatterns = [
    path("items/<str:item_id>/borrow/", views.request_item, name="request_item"),
    path("borrow-requests/", views.manage_requests, name="borrow_requests"),
    path("borrowing/history/", views.history, name="borrowing_history"),
]
