from django.urls import path

from . import chat_views, views

urlpatterns = [
    path("items/<str:item_id>/borrow/", views.request_item, name="request_item"),
    path("borrow-requests/", views.manage_requests_page, name="borrow_requests"),
    path("borrow-requests/action/", views.manage_requests, name="borrow_request_action"),
    path("borrow-requests/<str:request_id>/return/", views.request_return, name="request_return"),
    path("borrowing/history/", views.history, name="borrowing_history"),
    path("messages/", chat_views.conversation_list, name="conversations"),
    path("messages/<str:conversation_id>/", chat_views.conversation_detail, name="conversation_detail"),
    path("messages/<str:conversation_id>/send/", chat_views.send_message, name="send_message"),
    path("messages/<str:conversation_id>/poll/", chat_views.poll_messages, name="poll_messages"),
    path("messages/<str:conversation_id>/read/", chat_views.mark_read, name="mark_messages_read"),
]
