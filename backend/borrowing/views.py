from datetime import datetime, time, timezone

from bson import ObjectId
from bson.errors import InvalidId
from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError

from accounts.auth import login_required
from accounts.activity import log_activity
from config.database import borrow_requests_collection, client, items_collection, users_collection
from .forms import BorrowRequestForm

ACTIVE_STATES = ["pending", "approved", "borrowed", "return_requested"]

class TransitionFailed(Exception):
    pass


def _oid(value):
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        raise Http404("Request not found")


def _utc_start(date_value):
    return datetime.combine(date_value, time.min, tzinfo=timezone.utc)


def _enrich_request(record):
    item = items_collection.find_one({"_id": record["item_id"]}, {"name": 1, "image": 1})
    borrower = users_collection.find_one({"_id": record["borrower_id"]}, {"full_name": 1})
    owner = users_collection.find_one({"_id": record["owner_id"]}, {"full_name": 1})
    value = dict(record)
    value["id"] = str(value.pop("_id"))
    value["item_name"] = (item or {}).get("name", "Archived item")
    value["borrower_name"] = (borrower or {}).get("full_name", "Student")
    value["owner_name"] = (owner or {}).get("full_name", "Student")
    value["requested_start_date"] = value.get("requested_start_date")
    value["expected_return_date"] = value.get("expected_return_date")
    return value


@login_required
def request_item(request, item_id):
    try:
        item_oid = ObjectId(item_id)
    except (InvalidId, TypeError):
        raise Http404("Item not found")
    user = request.borrowbuddy_user
    try:
        item_doc = items_collection.find_one({"_id": item_oid, "status": "available"})
        if not item_doc:
            raise Http404("Item is not available")
        if item_doc.get("owner_id") == user["_id"]:
            messages.error(request, "You cannot request your own item.")
            return redirect("item_detail", item_id=item_id)
        display_item = {
            "id": str(item_doc["_id"]),
            "name": item_doc.get("name", "Item"),
            "category": item_doc.get("category", ""),
        }
    except PyMongoError:
        messages.error(request, "BorrowBuddy could not load this item from MongoDB.")
        return redirect("browse_items")

    form = BorrowRequestForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        now = datetime.now(timezone.utc)
        document = {
            "borrower_id": user["_id"],
            "item_id": item_oid,
            "owner_id": item_doc["owner_id"],
            "requested_start_date": _utc_start(form.cleaned_data["requested_start_date"]),
            "expected_return_date": _utc_start(form.cleaned_data["expected_return_date"]),
            "message": form.cleaned_data["message"].strip(),
            "status": "pending",
            "created_at": now,
            "updated_at": now,
        }
        try:
            with client.start_session() as session:
                with session.start_transaction():
                    current_item = items_collection.find_one({"_id": item_oid, "status": "available"}, session=session)
                    if not current_item or current_item.get("owner_id") == user["_id"]:
                        raise TransitionFailed("This item is no longer available to request.")
                    existing = borrow_requests_collection.find_one({
                        "borrower_id": user["_id"], "item_id": item_oid, "status": "pending",
                    }, {"_id": 1}, session=session)
                    if existing:
                        raise TransitionFailed("You already have a pending request for this item.")
                    document["owner_id"] = current_item["owner_id"]
                    inserted = borrow_requests_collection.insert_one(document, session=session)
                    document["_id"] = inserted.inserted_id
                    touched = items_collection.update_one(
                        {"_id": item_oid, "status": "available"},
                        {"$set": {"last_request_at": now}},
                        session=session,
                    )
                    if touched.matched_count != 1:
                        raise TransitionFailed("This item is no longer available to request.")
            log_activity("borrow_request_submitted", "request", document["_id"], user["_id"])
            messages.success(request, "Your borrow request was sent to the item owner.")
            return redirect("borrowing_history")
        except TransitionFailed as exc:
            form.add_error(None, str(exc))
        except DuplicateKeyError:
            form.add_error(None, "You already have a pending request for this item.")
        except PyMongoError:
            messages.error(request, "The borrow request could not be saved. Please try again.")
    return render(request, "borrowing/request_form.html", {"item": display_item, "item_id": item_id, "form": form})


@login_required
@require_POST
def manage_requests(request):
    user_id = request.borrowbuddy_user["_id"]
    action = request.POST.get("action", "")
    try:
        request_id = _oid(request.POST.get("request_id", ""))
        record = borrow_requests_collection.find_one({"_id": request_id, "owner_id": user_id})
        if not record:
            messages.error(request, "Request not found or you are not its owner.")
        elif action == "approve":
            _approve_request(request, record)
        elif action == "reject":
            _reject_request(request, record)
        elif action == "hand_over":
            _mark_handed_over(request, record)
        elif action == "confirm_return":
            _confirm_return(request, record)
        else:
            messages.error(request, "Unknown request action.")
    except PyMongoError:
        messages.error(request, "BorrowBuddy could not complete that request. Please reload and try again.")
    return redirect("borrow_requests")


def _approve_request(request, record):
    if record.get("status") != "pending":
        messages.error(request, "Only pending requests can be approved.")
        return
    now = datetime.now(timezone.utc)
    try:
        with client.start_session() as session:
            with session.start_transaction():
                item = items_collection.find_one_and_update(
                    {"_id": record["item_id"], "owner_id": record["owner_id"], "status": "available"},
                    {"$set": {"status": "reserved", "active_request_id": record["_id"], "updated_at": now}},
                    return_document=ReturnDocument.AFTER,
                    session=session,
                )
                if not item:
                    raise TransitionFailed("This item is no longer available to approve another request.")
                result = borrow_requests_collection.update_one(
                    {"_id": record["_id"], "owner_id": record["owner_id"], "status": "pending"},
                    {"$set": {"status": "approved", "approved_at": now, "updated_at": now}},
                    session=session,
                )
                if result.modified_count != 1:
                    raise TransitionFailed("That request changed before approval. The reservation was rolled back.")
                borrow_requests_collection.update_many(
                    {"item_id": record["item_id"], "_id": {"$ne": record["_id"]}, "status": "pending"},
                    {"$set": {"status": "rejected", "rejected_at": now, "updated_at": now}},
                    session=session,
                )
    except TransitionFailed as exc:
        messages.error(request, str(exc))
        return
    log_activity("borrow_request_approved", "request", record["_id"], request.borrowbuddy_user["_id"])
    messages.success(request, "Request approved. The item is reserved until handover.")


def _reject_request(request, record):
    item = items_collection.find_one({"_id": record["item_id"], "owner_id": request.borrowbuddy_user["_id"]}, {"_id": 1})
    if not item:
        messages.error(request, "You are not the current owner of this item.")
        return
    result = borrow_requests_collection.update_one(
        {"_id": record["_id"], "owner_id": request.borrowbuddy_user["_id"], "status": "pending"},
        {"$set": {"status": "rejected", "rejected_at": datetime.now(timezone.utc), "updated_at": datetime.now(timezone.utc)}},
    )
    if result.modified_count:
        log_activity("borrow_request_rejected", "request", record["_id"], request.borrowbuddy_user["_id"])
        messages.success(request, "Request rejected.")
    else:
        messages.error(request, "Only pending requests can be rejected.")


def _mark_handed_over(request, record):
    if record.get("status") != "approved":
        messages.error(request, "Only approved requests can be marked as handed over.")
        return
    now = datetime.now(timezone.utc)
    try:
        with client.start_session() as session:
            with session.start_transaction():
                result = borrow_requests_collection.update_one(
                    {"_id": record["_id"], "owner_id": request.borrowbuddy_user["_id"], "status": "approved"},
                    {"$set": {"status": "borrowed", "handed_over_at": now, "updated_at": now}},
                    session=session,
                )
                if not result.modified_count:
                    raise TransitionFailed("This request changed before handover could be recorded.")
                item_result = items_collection.update_one(
                    {"_id": record["item_id"], "owner_id": record["owner_id"], "status": "reserved", "active_request_id": record["_id"]},
                    {"$set": {"status": "borrowed", "updated_at": now}},
                    session=session,
                )
                if not item_result.modified_count:
                    raise TransitionFailed("Item state did not match; handover was rolled back.")
    except TransitionFailed as exc:
        messages.error(request, str(exc))
        return
    log_activity("borrow_request_handed_over", "request", record["_id"], request.borrowbuddy_user["_id"])
    messages.success(request, "Handover recorded. The item is now marked as borrowed.")


@login_required
@require_POST
def request_return(request, request_id):
    request_oid = _oid(request_id)
    now = datetime.now(timezone.utc)
    try:
        result = borrow_requests_collection.update_one(
            {"_id": request_oid, "borrower_id": request.borrowbuddy_user["_id"], "status": "borrowed"},
            {"$set": {"status": "return_requested", "return_requested_at": now, "updated_at": now}},
        )
    except PyMongoError:
        messages.error(request, "BorrowBuddy could not record your return request.")
        return redirect("borrowing_history")
    if result.modified_count:
        log_activity("return_requested", "request", request_oid, request.borrowbuddy_user["_id"])
        messages.success(request, "Return requested. Please hand the item back to its owner.")
    else:
        messages.error(request, "Only an item currently borrowed by you can have its return requested.")
    return redirect("borrowing_history")


def _confirm_return(request, record):
    if record.get("status") != "return_requested":
        messages.error(request, "Only a requested return can be confirmed.")
        return
    now = datetime.now(timezone.utc)
    try:
        with client.start_session() as session:
            with session.start_transaction():
                item_result = items_collection.update_one(
                    {"_id": record["item_id"], "owner_id": request.borrowbuddy_user["_id"], "status": "borrowed", "active_request_id": record["_id"]},
                    {"$set": {"status": "returning", "updated_at": now}},
                    session=session,
                )
                if not item_result.modified_count:
                    raise TransitionFailed("The item state did not match this return request.")
                req_result = borrow_requests_collection.update_one(
                    {"_id": record["_id"], "owner_id": request.borrowbuddy_user["_id"], "status": "return_requested"},
                    {"$set": {"status": "returned", "returned_at": now, "updated_at": now}},
                    session=session,
                )
                if not req_result.modified_count:
                    raise TransitionFailed("The return request changed before it could be confirmed.")
                available_result = items_collection.update_one(
                    {"_id": record["item_id"], "status": "returning", "active_request_id": record["_id"]},
                    {"$set": {"status": "available", "updated_at": now}, "$unset": {"active_request_id": ""}},
                    session=session,
                )
                if not available_result.modified_count:
                    raise TransitionFailed("Availability could not be updated; the return was rolled back.")
    except TransitionFailed as exc:
        messages.error(request, str(exc))
        return
    log_activity("item_returned", "request", record["_id"], request.borrowbuddy_user["_id"])
    messages.success(request, "Return confirmed. The item is available again.")


@login_required
def manage_requests_page(request):
    owner_id = request.borrowbuddy_user["_id"]
    try:
        records = [_enrich_request(r) for r in borrow_requests_collection.find({"owner_id": owner_id}).sort("created_at", -1).limit(100)]
    except PyMongoError:
        messages.error(request, "BorrowBuddy could not load your requests.")
        records = []
    pending = [r for r in records if r.get("status") == "pending"]
    other = [r for r in records if r.get("status") != "pending"]
    return render(request, "borrowing/requests.html", {"pending_requests": pending, "other_requests": other})


@login_required
def history(request):
    user_id = request.borrowbuddy_user["_id"]
    try:
        records = [_enrich_request(r) for r in borrow_requests_collection.find(
            {"$or": [{"borrower_id": user_id}, {"owner_id": user_id}]}
        ).sort("created_at", -1).limit(200)]
    except PyMongoError:
        messages.error(request, "BorrowBuddy could not load your borrowing history.")
        records = []
    for record in records:
        record["is_borrower"] = record.get("borrower_id") == user_id
    return render(request, "borrowing/history.html", {"borrowings": records})
