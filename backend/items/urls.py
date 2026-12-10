from django.urls import path

from . import views

urlpatterns = [
    path("items/", views.browse_items, name="browse_items"),
    path("items/add/", views.add_item, name="add_item"),
    path("items/mine/", views.my_items, name="my_items"),
    path("items/<str:item_id>/delete/", views.delete_item, name="delete_item"),
    path("items/<str:item_id>/edit/", views.edit_item, name="edit_item"),
    path("items/<str:item_id>/", views.item_detail, name="item_detail"),
]
