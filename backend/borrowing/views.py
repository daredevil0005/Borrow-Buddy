from datetime import datetime, time, timezone
import logging

from bson import ObjectId
from bson.errors import InvalidId
from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST
from pymongo.errors import DuplicateKeyError, PyMongoError

from accounts.auth import student_required
from accounts.activity import log_activity
from config.database import borrow_requests_collection, conversations_collection, items_collection, users_collection
from .forms import BorrowRequestForm
from .chat_views import ensure_conversation

ACTIVE_STATES = ["pending", "approved", "borrowed", "return_requested"]
logger = logging.getLogger(__name__)

class TransitionFailed(Exception):
    pass


def _oid(value):
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        raise Http404("Request not found")


def _utc_start(date_value):
    return datetime.combine(date_value, time.min, tzinfo=timezone.utc)


def _log_mongo_failure(operation, exc):
    """Log only exception metadata; never serialize request or account documents."""
    logger.error(
        "Borrowing operation failed (operation=%s, exception_type=%s, mongo_code=%s).",
        operation, type(exc).__name__, getattr(exc, "code", None),
    )


def _restore_item_state(item_id, owner_id, request_id, expected_status, restore_status, now):
    """Best-effort CAS compensation for standalone MongoDB's non-transactional writes."""
    try:
        update = {"$set": {"status": restore_status, "updated_at": now}}
        if restore_status == "available":
            update["$unset"] = {"active_request_id": ""}
        result = items_collection.update_one(
            {
                "_id": item_id, "owner_id": owner_id,
                "status": expected_status, "active_request_id": request_id,
            },
            update,
        )
        if result.modified_count != 1:
            logger.error("Borrowing state compensation matched no item (operation=state_compensation).")
            return False
        return True
    except PyMongoError as exc:
        _log_mongo_failure("state_compensation", exc)
        return False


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
    conversation = conversations_collection.find_one({"borrow_request_id": value.get("_id")}, {"_id": 1})
    value["conversation_id"] = str(conversation["_id"]) if conversation else ""
    return value


@student_required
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
        owner_id = item_doc.get("owner_id")
        if not isinstance(owner_id, ObjectId):
            messages.error(request, "This listing has invalid owner data and cannot receive borrow requests.")
            return redirect("browse_items")
        if owner_id == user["_id"]:
            messages.error(request, "You cannot request your own item.")
            return redirect("item_detail", item_id=item_id)
        if not users_collection.find_one({"_id": owner_id}, {"_id": 1}):
            messages.error(request, "This listing's owner account could not be found.")
            return redirect("browse_items")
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
        try:
            # A pending request is one-document state. Do not wrap it in a
            # transaction: local Community Server commonly runs standalone.
            current_item = items_collection.find_one({"_id": item_oid, "status": "available"})
            if not current_item or current_item.get("owner_id") != owner_id:
                raise TransitionFailed("This item is no longer available to request.")
            existing = borrow_requests_collection.find_one({
                "borrower_id": user["_id"], "item_id": item_oid, "status": "pending",
            }, {"_id": 1})
            if existing:
                raise TransitionFailed("You already have a pending request for this item.")
            document = {
                "borrower_id": user["_id"],
                "item_id": item_oid,
                "owner_id": current_item["owner_id"],
                "requested_start_date": _utc_start(form.cleaned_data["requested_start_date"]),
                "expected_return_date": _utc_start(form.cleaned_data["expected_return_date"]),
                "message": form.cleaned_data["message"].strip(),
                "status": "pending",
                "created_at": now,
                "updated_at": now,
            }
            inserted = borrow_requests_collection.insert_one(document)
            document["_id"] = inserted.inserted_id
            latest_item = items_collection.find_one(
                {"_id": item_oid}, {"status": 1, "owner_id": 1},
            )
            if not latest_item or latest_item.get("status") != "available":
                removed = borrow_requests_collection.delete_one({
                    "_id": inserted.inserted_id,
                    "borrower_id": user["_id"],
                    "status": "pending",
                })
                if removed.deleted_count:
                    form.add_error(None, "This item is no longer available to request.")
                    return render(request, "borrowing/request_form.html", {"item": display_item, "item_id": item_id, "form": form})
                latest_request = borrow_requests_collection.find_one(
                    {"_id": inserted.inserted_id}, {"status": 1},
                )
                if not latest_request or latest_request.get("status") == "rejected":
                    form.add_error(None, "This item was no longer available when the request was processed.")
                    return render(request, "borrowing/request_form.html", {"item": display_item, "item_id": item_id, "form": form})
            try:
                ensure_conversation(document)
            except (PyMongoError, ValueError) as exc:
                # The request is already safely stored. The conversation list
                # can idempotently backfill it when MongoDB is available.
                logger.error(
                    "Conversation initialization failed (exception_type=%s, mongo_code=%s).",
                    type(exc).__name__, getattr(exc, "code", None),
                )
            log_activity("borrow_request_submitted", "request", document["_id"], user["_id"])
            messages.success(request, "Your borrow request was sent to the item owner.")
            return redirect("borrowing_history")
        except TransitionFailed as exc:
            form.add_error(None, str(exc))
        except DuplicateKeyError:
            form.add_error(None, "You already have a pending request for this item.")
        except PyMongoError as exc:
            # Log only driver metadata: never serialize the request document,
            # message, account data, credentials, or the exception payload.
            logger.error(
                "Borrow request persistence failed (exception_type=%s, mongo_code=%s).",
                type(exc).__name__, getattr(exc, "code", None),
            )
            messages.error(request, "The borrow request could not be saved. Please try again.")
    return render(request, "borrowing/request_form.html", {"item": display_item, "item_id": item_id, "form": form})


@student_required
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
    except PyMongoError as exc:
        _log_mongo_failure("manage_request_action", exc)
        messages.error(request, "BorrowBuddy could not complete that request. Please reload and try again.")
    return redirect("borrow_requests")


def _approve_request(request, record):
    if record.get("status") != "pending":
        messages.error(request, "Only pending requests can be approved.")
        return
    now = datetime.now(timezone.utc)
    owner_id = request.borrowbuddy_user["_id"]
    if record.get("owner_id") != owner_id:
        messages.error(request, "Request not found or you are not its owner.")
        return

    item = items_collection.find_one(
        {"_id": record["item_id"], "owner_id": owner_id},
        {"status": 1, "active_request_id": 1},
    )
    if not item:
        messages.error(request, "This request no longer belongs to an item you own.")
        return

    reservation_matches = item.get("status") == "reserved" and item.get("active_request_id") == record["_id"]
    reserved_here = False
    if not reservation_matches:
        if item.get("status") != "available":
            messages.error(request, "This item is no longer available to approve another request.")
            return
        reserved_here = items_collection.update_one(
            {"_id": record["item_id"], "owner_id": owner_id, "status": "available"},
            {"$set": {"status": "reserved", "active_request_id": record["_id"], "updated_at": now}},
        ).modified_count == 1
        if not reserved_here:
            messages.error(request, "This item was reserved by another request. Reload and review its status.")
            return

    try:
        result = borrow_requests_collection.update_one(
            {"_id": record["_id"], "owner_id": owner_id, "item_id": record["item_id"], "status": "pending"},
            {"$set": {"status": "approved", "approved_at": now, "updated_at": now}},
        )
    except PyMongoError:
        latest = borrow_requests_collection.find_one({"_id": record["_id"], "owner_id": owner_id}, {"status": 1})
        if latest and latest.get("status") == "approved":
            result = None  # Write committed but its response was lost.
        else:
            if reserved_here:
                _restore_item_state(record["item_id"], owner_id, record["_id"], "reserved", "available", now)
            raise
    if result is not None and result.modified_count != 1:
        latest = borrow_requests_collection.find_one({"_id": record["_id"], "owner_id": owner_id}, {"status": 1})
        if latest and latest.get("status") == "approved" and reservation_matches:
            messages.error(request, "This request has already been approved.")
            return
        if reserved_here:
            _restore_item_state(record["item_id"], owner_id, record["_id"], "reserved", "available", now)
        messages.error(request, "That request changed before approval. Reload and try again.")
        return

    cleanup_warning = None
    try:
        borrow_requests_collection.update_many(
            {"item_id": record["item_id"], "_id": {"$ne": record["_id"]}, "status": "pending"},
            {"$set": {"status": "rejected", "rejected_at": now, "updated_at": now}},
        )
    except PyMongoError as exc:
        _log_mongo_failure("reject_competing_requests", exc)
        cleanup_warning = "Other pending requests could not all be updated; review this item's requests."
    log_activity("borrow_request_approved", "request", record["_id"], request.borrowbuddy_user["_id"])
    messages.success(request, "Request approved. The item is reserved until handover.")
    if cleanup_warning:
        messages.warning(request, cleanup_warning)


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
    owner_id = request.borrowbuddy_user["_id"]
    if record.get("owner_id") != owner_id:
        messages.error(request, "Request not found or you are not its owner.")
        return
    item_filter = {
        "_id": record["item_id"], "owner_id": owner_id,
        "status": "reserved", "active_request_id": record["_id"],
    }
    item = items_collection.find_one(
        {"_id": record["item_id"], "owner_id": owner_id, "active_request_id": record["_id"]},
        {"status": 1},
    )
    if not item or item.get("status") not in {"reserved", "borrowed"}:
        messages.error(request, "Item state did not match this approved request.")
        return
    moved_item = False
    if item.get("status") == "reserved":
        moved_item = items_collection.update_one(
            item_filter,
            {"$set": {"status": "borrowed", "updated_at": now}},
        ).modified_count == 1
        if not moved_item:
            messages.error(request, "The item changed before handover could be recorded.")
            return
    try:
        result = borrow_requests_collection.update_one(
            {"_id": record["_id"], "owner_id": owner_id, "item_id": record["item_id"], "status": "approved"},
            {"$set": {"status": "borrowed", "handed_over_at": now, "updated_at": now}},
        )
    except PyMongoError:
        latest = borrow_requests_collection.find_one({"_id": record["_id"], "owner_id": owner_id}, {"status": 1})
        if latest and latest.get("status") == "borrowed":
            result = None  # Write committed but its response was lost.
        else:
            if moved_item:
                _restore_item_state(record["item_id"], owner_id, record["_id"], "borrowed", "reserved", now)
            raise
    if result is not None and result.modified_count != 1:
        latest = borrow_requests_collection.find_one({"_id": record["_id"], "owner_id": owner_id}, {"status": 1})
        if latest and latest.get("status") == "borrowed":
            messages.error(request, "This request has already been marked as handed over.")
            return
        if moved_item:
            _restore_item_state(record["item_id"], owner_id, record["_id"], "borrowed", "reserved", now)
        messages.error(request, "This request changed before handover could be recorded.")
        return
    log_activity("borrow_request_handed_over", "request", record["_id"], request.borrowbuddy_user["_id"])
    messages.success(request, "Handover recorded. The item is now marked as borrowed.")


@student_required
@require_POST
def request_return(request, request_id):
    request_oid = _oid(request_id)
    now = datetime.now(timezone.utc)
    try:
        result = borrow_requests_collection.update_one(
            {"_id": request_oid, "borrower_id": request.borrowbuddy_user["_id"], "status": "borrowed"},
            {"$set": {"status": "return_requested", "return_requested_at": now, "updated_at": now}},
        )
    except PyMongoError as exc:
        _log_mongo_failure("request_return", exc)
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
    owner_id = request.borrowbuddy_user["_id"]
    if record.get("owner_id") != owner_id:
        messages.error(request, "Request not found or you are not its owner.")
        return
    item = items_collection.find_one(
        {"_id": record["item_id"], "owner_id": owner_id},
        {"status": 1, "active_request_id": 1},
    )
    if not item:
        messages.error(request, "The item state did not match this return request.")
        return
    moved_to_returning = False
    item_released = False
    active_for_this_request = item.get("active_request_id") == record["_id"]
    if item.get("status") == "borrowed" and active_for_this_request:
        moved_to_returning = items_collection.update_one(
            {"_id": record["item_id"], "owner_id": owner_id, "status": "borrowed", "active_request_id": record["_id"]},
            {"$set": {"status": "returning", "updated_at": now}},
        ).modified_count == 1
        if not moved_to_returning:
            messages.error(request, "The item changed before this return could be confirmed.")
            return
    elif item.get("status") == "returning" and active_for_this_request:
        pass  # Resume an interrupted confirmation after its first item update.
    else:
        # A previous attempt may have released the item but failed before
        # updating the request. Only resume when this request is no longer the
        # item's active request; never release an item borrowed by someone else.
        if item.get("status") not in {"available", "reserved", "borrowed"} or active_for_this_request:
            messages.error(request, "The item state did not match this return request.")
            return
        item_released = True

    if not item_released:
        try:
            available_result = items_collection.update_one(
                {"_id": record["item_id"], "owner_id": owner_id, "status": "returning", "active_request_id": record["_id"]},
                {"$set": {"status": "available", "updated_at": now}, "$unset": {"active_request_id": ""}},
            )
        except PyMongoError:
            if moved_to_returning:
                _restore_item_state(record["item_id"], owner_id, record["_id"], "returning", "borrowed", now)
            raise
        if available_result.modified_count != 1:
            current_item = items_collection.find_one(
                {"_id": record["item_id"], "owner_id": owner_id}, {"status": 1, "active_request_id": 1},
            )
            if not current_item or current_item.get("active_request_id") == record["_id"]:
                if moved_to_returning:
                    _restore_item_state(record["item_id"], owner_id, record["_id"], "returning", "borrowed", now)
                messages.error(request, "Availability could not be updated. Reload and try again.")
                return

    try:
        result = borrow_requests_collection.update_one(
            {"_id": record["_id"], "owner_id": owner_id, "item_id": record["item_id"], "status": "return_requested"},
            {"$set": {"status": "returned", "returned_at": now, "updated_at": now}},
        )
    except PyMongoError:
        # The item is already available. Keep the request return_requested so
        # the owner can retry; never roll back a newer item's reservation.
        raise
    if result.modified_count != 1:
        latest = borrow_requests_collection.find_one({"_id": record["_id"], "owner_id": owner_id}, {"status": 1})
        if not latest or latest.get("status") != "returned":
            messages.error(request, "The item is available, but the return status could not be finalized. Reload and retry.")
            return
    log_activity("item_returned", "request", record["_id"], request.borrowbuddy_user["_id"])
    messages.success(request, "Return confirmed. The item is available again.")


@student_required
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


@student_required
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
