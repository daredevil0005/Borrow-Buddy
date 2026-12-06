from django.contrib import messages
from django.shortcuts import render


def browse_items(request):
    # Connect this view to items_collection.find(...) and pass MongoDB documents
    # as `items`. No database results are fabricated here.
    return render(request, "items/browse.html", {"items": []})


def item_detail(request, item_id):
    # Resolve and authorize item_id in the MongoDB integration before rendering.
    return render(request, "items/detail.html", {"item": None, "item_id": item_id})


def add_item(request):
    if request.method == "POST":
        messages.info(request, "Item saving is not connected yet. No item was created.")
    return render(request, "items/item_form.html", {"page_title": "List an item", "editing": False})


def edit_item(request, item_id):
    if request.method == "POST":
        messages.info(request, "Item editing is not connected yet. No changes were saved.")
    return render(request, "items/item_form.html", {
        "page_title": "Edit item", "editing": True, "item": None, "item_id": item_id,
    })


def my_items(request):
    # Filter by the authenticated MongoDB session user before passing `items`.
    return render(request, "items/my_items.html", {"items": []})
