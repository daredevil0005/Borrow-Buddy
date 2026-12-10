from django.urls import path

from . import views

urlpatterns = [
    path("items/<str:item_id>/borrow/", views.request_item, name="request_item"),
    path("borrow-requests/", views.manage_requests_page, name="borrow_requests"),
    path("borrow-requests/action/", views.manage_requests, name="borrow_request_action"),
    path("borrow-requests/<str:request_id>/return/", views.request_return, name="request_return"),
    path("borrowing/history/", views.history, name="borrowing_history"),
]
