import re
from datetime import datetime, timezone

from bson import ObjectId
from bson.decimal128 import Decimal128
from bson.errors import InvalidId
from django.contrib import messages
from django.core.files.storage import default_storage
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST
from pymongo.errors import PyMongoError

from accounts.auth import get_current_user, is_designated_admin, student_required
from accounts.activity import log_activity
from config.database import (
    borrow_requests_collection,
    client,
    colleges_collection,
    items_collection,
    users_collection,
)
from .forms import ItemForm
from .services import store_item_image

ACTIVE_REQUEST_STATES = ["pending", "approved", "borrowed", "return_requested"]


class ItemArchiveBlocked(Exception):
    pass


def _object_id(value):
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        raise Http404("Item not found")


def _display_item(document):
    item = dict(document)
    item["id"] = str(item.pop("_id"))
    image = item.get("image")
    item["image_url"] = default_storage.url(image) if image else ""
    owner = users_collection.find_one({"_id": item.get("owner_id")}, {"full_name": 1})
    college = colleges_collection.find_one({"_id": item.get("college_id")}, {"name": 1})
    item["owner_name"] = owner.get("full_name", "Student") if owner else "Student"
    item["college_name"] = college.get("name", "") if college else ""
    item["availability"] = item.get("status", "unavailable").replace("_", " ").title()
    price = item.get("lending_price")
    if isinstance(price, Decimal128):
        price = price.to_decimal()
    item["lending_price"] = format(price, "f") if price is not None else ""
    return item


def browse_items(request):
    filters = {
        "name": request.GET.get("name", "").strip()[:80],
        "category": request.GET.get("category", "").strip()[:60],
        "college": request.GET.get("college", "").strip()[:100],
        "availability": request.GET.get("availability", "available"),
    }
    query = {"status": {"$ne": "archived"}}
    if filters["availability"] in {"available", "unavailable", "reserved", "borrowed"}:
        query["status"] = filters["availability"]
    elif filters["availability"] != "all":
        filters["availability"] = "available"
        query["status"] = "available"
    try:
        current_user = get_current_user(request)
        if current_user:
            query["owner_id"] = {"$ne": current_user["_id"]}
        if filters["name"]:
            query["name"] = {"$regex": re.escape(filters["name"]), "$options": "i"}
        if filters["category"]:
            query["category"] = {"$regex": f"^{re.escape(filters['category'])}$", "$options": "i"}
        if filters["college"]:
            colleges = list(colleges_collection.find(
                {"name": {"$regex": re.escape(filters["college"]), "$options": "i"}, "is_active": True},
                {"_id": 1},
            ))
            query["college_id"] = {"$in": [c["_id"] for c in colleges]}
        items = [_display_item(doc) for doc in items_collection.find(query).sort("created_at", -1).limit(100)]
    except PyMongoError:
        messages.error(request, "BorrowBuddy could not reach MongoDB. Please try again shortly.")
        items = []
    return render(request, "items/browse.html", {"items": items, "filters": filters})


def item_detail(request, item_id):
    try:
        current_user = get_current_user(request)
        query = {"_id": _object_id(item_id), "status": {"$ne": "archived"}}
        document = items_collection.find_one(query)
        if not document:
            raise Http404("Item not found")
        item = _display_item(document)
    except PyMongoError:
        messages.error(request, "BorrowBuddy could not load this item right now.")
        return redirect("browse_items")
    item["can_request"] = bool(
        item["status"] == "available"
        and (
            current_user is None
            or (current_user.get("role") != "admin" and not is_designated_admin(current_user)
                and item["owner_id"] != current_user["_id"])
        )
    )
    item["is_owner"] = bool(current_user and item["owner_id"] == current_user["_id"])
    return render(request, "items/detail.html", {"item": item, "item_id": item_id})


@student_required
def add_item(request):
    form = ItemForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        user = request.borrowbuddy_user
        if not user.get("college_id"):
            form.add_error(None, "Your account has no college attached. Contact a project administrator.")
            return render(request, "items/item_form.html", {"page_title": "List an item", "editing": False, "form": form})
        stored_image = None
        try:
            if form.cleaned_data.get("image"):
                stored_image = store_item_image(form.cleaned_data["image"])
            now = datetime.now(timezone.utc)
            document = {
                "name": form.cleaned_data["name"].strip(),
                "description": form.cleaned_data["description"].strip(),
                "category": form.cleaned_data["category"].strip(),
                "condition": form.cleaned_data["condition"],
                "image": stored_image,
                "owner_id": user["_id"],
                "college_id": user["college_id"],
                "lending_price": Decimal128(str(form.cleaned_data["lending_price"])) if form.cleaned_data["lending_price"] is not None else None,
                "status": "available" if form.cleaned_data["available"] else "unavailable",
                "created_at": now,
                "updated_at": now,
            }
            result = items_collection.insert_one(document)
            log_activity("item_listed", "item", result.inserted_id, user["_id"])
        except PyMongoError:
            if stored_image:
                default_storage.delete(stored_image)
            messages.error(request, "The item could not be saved. Check the database connection and try again.")
            return render(request, "items/item_form.html", {"page_title": "List an item", "editing": False, "form": form})
        except OSError:
            form.add_error("image", "The image could not be stored. Please try another image.")
            return render(request, "items/item_form.html", {"page_title": "List an item", "editing": False, "form": form})
        messages.success(request, "Your item is now listed.")
        return redirect("item_detail", item_id=str(result.inserted_id))
    return render(request, "items/item_form.html", {"page_title": "List an item", "editing": False, "form": form})


@student_required
def edit_item(request, item_id):
    item_oid = _object_id(item_id)
    user = request.borrowbuddy_user
    try:
        item = items_collection.find_one({"_id": item_oid, "owner_id": user["_id"], "status": {"$ne": "archived"}})
    except PyMongoError:
        messages.error(request, "BorrowBuddy could not load this item right now.")
        return redirect("my_items")
    if not item:
        raise Http404("Item not found")
    initial = {**item, "available": item.get("status") == "available"}
    if isinstance(initial.get("lending_price"), Decimal128):
        initial["lending_price"] = initial["lending_price"].to_decimal()
    form = ItemForm(request.POST or None, request.FILES or None, initial=initial)
    if item.get("status") not in {"available", "unavailable"}:
        form.fields.pop("available", None)
    if request.method == "POST" and form.is_valid():
        old_image = item.get("image")
        new_image = None
        try:
            if form.cleaned_data.get("image"):
                new_image = store_item_image(form.cleaned_data["image"])
            updates = {
                "name": form.cleaned_data["name"].strip(),
                "description": form.cleaned_data["description"].strip(),
                "category": form.cleaned_data["category"].strip(),
                "condition": form.cleaned_data["condition"],
                "lending_price": Decimal128(str(form.cleaned_data["lending_price"])) if form.cleaned_data["lending_price"] is not None else None,
                "updated_at": datetime.now(timezone.utc),
            }
            if item.get("status") in {"available", "unavailable"}:
                updates["status"] = "available" if form.cleaned_data["available"] else "unavailable"
            if new_image:
                updates["image"] = new_image
            result = items_collection.update_one(
                {"_id": item_oid, "owner_id": user["_id"], "status": item["status"]},
                {"$set": updates},
            )
            if result.matched_count != 1:
                if new_image:
                    default_storage.delete(new_image)
                messages.error(request, "This item changed while you were editing. Reload and try again.")
                return redirect("edit_item", item_id=item_id)
        except PyMongoError:
            if new_image:
                default_storage.delete(new_image)
            messages.error(request, "The item could not be updated. Please try again.")
            return redirect("edit_item", item_id=item_id)
        if new_image and old_image:
            default_storage.delete(old_image)
        messages.success(request, "Your listing was updated.")
        return redirect("item_detail", item_id=item_id)
    context_item = _display_item(item)
    return render(request, "items/item_form.html", {"page_title": "Edit item", "editing": True, "item": context_item, "item_id": item_id, "form": form})


@student_required
@require_POST
def delete_item(request, item_id):
    item_oid = _object_id(item_id)
    user = request.borrowbuddy_user
    try:
        with client.start_session() as session:
            with session.start_transaction():
                active_request = borrow_requests_collection.find_one(
                    {"item_id": item_oid, "status": {"$in": ACTIVE_REQUEST_STATES}}, {"_id": 1}, session=session,
                )
                if active_request:
                    raise ItemArchiveBlocked("This item has an unresolved or active borrow request and cannot be archived yet.")
                result = items_collection.update_one(
                    {"_id": item_oid, "owner_id": user["_id"], "status": {"$in": ["available", "unavailable"]}},
                    {"$set": {"status": "archived", "updated_at": datetime.now(timezone.utc)}},
                    session=session,
                )
                if result.modified_count != 1:
                    raise ItemArchiveBlocked("This listing cannot be archived or is not yours.")
    except ItemArchiveBlocked as exc:
        messages.error(request, str(exc))
        return redirect("my_items")
    except PyMongoError:
        messages.error(request, "The listing could not be archived. Please try again.")
        return redirect("my_items")
    messages.success(request, "The listing was archived.")
    return redirect("my_items")


@student_required
def my_items(request):
    try:
        items = [_display_item(doc) for doc in items_collection.find(
            {"owner_id": request.borrowbuddy_user["_id"], "status": {"$ne": "archived"}}
        ).sort("created_at", -1)]
    except PyMongoError:
        messages.error(request, "BorrowBuddy could not load your listings.")
        items = []
    return render(request, "items/my_items.html", {"items": items})
