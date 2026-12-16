"""Private, request-scoped student conversations backed by PyMongo."""
import re
import secrets
from datetime import datetime, timezone

from bson import ObjectId
from bson.errors import InvalidId
from django.contrib import messages
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_POST
from pymongo.errors import DuplicateKeyError, PyMongoError

from accounts.auth import student_required
from config.database import (
    borrow_requests_collection,
    conversations_collection,
    items_collection,
    messages_collection,
    users_collection,
)

MAX_MESSAGE_LENGTH = 2000
ACTIVE_CHAT_STATUSES = {"pending", "approved", "borrowed", "return_requested"}


def ensure_conversation(request_record):
    """Idempotently create a conversation for a BSON borrow-request record."""
    request_id = request_record.get("_id")
    borrower_id = request_record.get("borrower_id")
    owner_id = request_record.get("owner_id")
    item_id = request_record.get("item_id")
    if not all(isinstance(value, ObjectId) for value in (request_id, borrower_id, owner_id, item_id)):
        raise ValueError("Borrow request references are invalid.")
    now = datetime.now(timezone.utc)
    try:
        conversations_collection.update_one(
            {"borrow_request_id": request_id},
            {"$setOnInsert": {
                "borrow_request_id": request_id,
                "borrower_id": borrower_id,
                "owner_id": owner_id,
                "item_id": item_id,
                "created_at": now,
                "updated_at": now,
                "status": "open",
            }},
            upsert=True,
        )
    except DuplicateKeyError:
        # A simultaneous request retry may win the unique borrow_request_id
        # index race; use the one conversation that already exists.
        pass
    conversation = conversations_collection.find_one({"borrow_request_id": request_id})
    if (
        not conversation
        or conversation.get("borrower_id") != borrower_id
        or conversation.get("owner_id") != owner_id
        or conversation.get("item_id") != item_id
    ):
        raise ValueError("Conversation participants do not match the borrow request.")
    return conversation


def _oid(value):
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        raise Http404("Conversation not found") from None


def _participant_conversation(request, conversation_id):
    user_id = request.borrowbuddy_user["_id"]
    conversation = conversations_collection.find_one({
        "_id": _oid(conversation_id),
        "$or": [{"borrower_id": user_id}, {"owner_id": user_id}],
    })
    if not conversation:
        raise Http404("Conversation not found")
    request_record = borrow_requests_collection.find_one({
        "_id": conversation.get("borrow_request_id"),
        "borrower_id": conversation.get("borrower_id"),
        "owner_id": conversation.get("owner_id"),
        "item_id": conversation.get("item_id"),
    })
    if not request_record:
        raise Http404("Conversation not found")
    return conversation, request_record


def _enrich_conversation(conversation, request_record, user_id):
    borrower = users_collection.find_one({"_id": conversation["borrower_id"]}, {"full_name": 1}) or {}
    owner = users_collection.find_one({"_id": conversation["owner_id"]}, {"full_name": 1}) or {}
    item = items_collection.find_one({"_id": conversation["item_id"]}, {"name": 1}) or {}
    other = owner if user_id == conversation["borrower_id"] else borrower
    value = dict(conversation)
    value["id"] = str(value.pop("_id"))
    value["other_name"] = other.get("full_name", "Student")
    value["item_name"] = item.get("name", "Borrowed item")
    value["request_status"] = request_record.get("status", "unknown")
    value["read_only"] = value["request_status"] not in ACTIVE_CHAT_STATUSES
    value["unread_count"] = messages_collection.count_documents({
        "conversation_id": conversation["_id"],
        "sender_id": {"$ne": user_id},
        "read_by": {"$ne": user_id},
    })
    return value


def _message_json(message, current_user_id):
    sender = users_collection.find_one({"_id": message["sender_id"]}, {"full_name": 1}) or {}
    created = message.get("created_at")
    return {
        "id": str(message["_id"]),
        "sender_id": str(message["sender_id"]),
        "sender_name": sender.get("full_name", "Student"),
        "text": message.get("message", ""),
        "created_at": created.isoformat() if created else "",
        "mine": message.get("sender_id") == current_user_id,
    }


@student_required
@require_GET
def conversation_list(request):
    user_id = request.borrowbuddy_user["_id"]
    try:
        # Backfill conversations lazily for historical requests, without
        # changing those requests or inventing participants.
        records = list(borrow_requests_collection.find({
            "$or": [{"borrower_id": user_id}, {"owner_id": user_id}],
        }).sort("updated_at", -1).limit(100))
        for record in records:
            ensure_conversation(record)
        conversations = list(conversations_collection.find({
            "$or": [{"borrower_id": user_id}, {"owner_id": user_id}],
        }).sort("updated_at", -1).limit(100))
        enriched = []
        for conversation in conversations:
            request_record = borrow_requests_collection.find_one({"_id": conversation["borrow_request_id"]})
            if request_record:
                enriched.append(_enrich_conversation(conversation, request_record, user_id))
    except PyMongoError:
        messages.error(request, "BorrowBuddy could not load your conversations.")
        enriched = []
    return render(request, "borrowing/conversations.html", {"conversations": enriched})


@student_required
@require_GET
def conversation_detail(request, conversation_id):
    try:
        conversation, request_record = _participant_conversation(request, conversation_id)
        card = _enrich_conversation(conversation, request_record, request.borrowbuddy_user["_id"])
        records = list(messages_collection.find({"conversation_id": conversation["_id"]})
                       .sort([("created_at", 1), ("_id", 1)]).limit(200))
        chat_messages = [_message_json(record, request.borrowbuddy_user["_id"]) for record in records]
    except PyMongoError:
        messages.error(request, "BorrowBuddy could not load this conversation.")
        return redirect("conversations")
    return render(request, "borrowing/conversation.html", {
        "conversation": card,
        "chat_messages": chat_messages,
        "message_token": secrets.token_hex(16),
        "poll_url": f"/messages/{card['id']}/poll/",
        "read_url": f"/messages/{card['id']}/read/",
        "send_url": f"/messages/{card['id']}/send/",
    })


@student_required
@require_POST
def send_message(request, conversation_id):
    try:
        conversation, request_record = _participant_conversation(request, conversation_id)
        if request_record.get("status") not in ACTIVE_CHAT_STATUSES:
            return JsonResponse({"error": "This conversation is read-only because its borrow request is closed."}, status=409)
        text = request.POST.get("message", "").strip()
        token = request.POST.get("message_token", "")
        if not text:
            return JsonResponse({"error": "Write a message before sending."}, status=400)
        if len(text) > MAX_MESSAGE_LENGTH:
            return JsonResponse({"error": f"Messages can contain at most {MAX_MESSAGE_LENGTH} characters."}, status=400)
        if not re.fullmatch(r"[a-f0-9]{32}", token):
            return JsonResponse({"error": "Refresh the conversation and try again."}, status=400)
        sender_id = request.borrowbuddy_user["_id"]
        created_at = datetime.now(timezone.utc)
        result = messages_collection.update_one(
            {"conversation_id": conversation["_id"], "client_message_id": token},
            {"$setOnInsert": {
                "conversation_id": conversation["_id"],
                "borrow_request_id": conversation["borrow_request_id"],
                "sender_id": sender_id,
                "message": text,
                "created_at": created_at,
                "read_by": [sender_id],
                "client_message_id": token,
            }},
            upsert=True,
        )
        saved = messages_collection.find_one({"conversation_id": conversation["_id"], "client_message_id": token})
        if not saved or saved.get("sender_id") != sender_id:
            return JsonResponse({"error": "That message could not be verified. Refresh and try again."}, status=409)
        if result.upserted_id is not None:
            conversations_collection.update_one(
                {"_id": conversation["_id"]},
                {"$set": {"updated_at": created_at, "last_message": text[:160], "last_message_at": created_at}},
            )
        return JsonResponse({"message": _message_json(saved, sender_id), "duplicate": result.upserted_id is None}, status=201)
    except Http404:
        raise
    except PyMongoError:
        return JsonResponse({"error": "BorrowBuddy could not save your message. Please retry."}, status=503)


@student_required
@require_GET
def poll_messages(request, conversation_id):
    try:
        conversation, _request_record = _participant_conversation(request, conversation_id)
        query = {"conversation_id": conversation["_id"]}
        after = request.GET.get("after", "").strip()
        if after:
            after_id = _oid(after)
            cursor_record = messages_collection.find_one({"_id": after_id, "conversation_id": conversation["_id"]}, {"created_at": 1})
            if not cursor_record:
                return JsonResponse({"error": "Invalid message cursor."}, status=400)
            cursor_time = cursor_record.get("created_at")
            query["$or"] = [
                {"created_at": {"$gt": cursor_time}},
                {"created_at": cursor_time, "_id": {"$gt": after_id}},
            ]
        records = list(messages_collection.find(query).sort([("created_at", 1), ("_id", 1)]).limit(50))
        current_user_id = request.borrowbuddy_user["_id"]
        return JsonResponse({"messages": [_message_json(record, current_user_id) for record in records]})
    except Http404:
        raise
    except PyMongoError:
        return JsonResponse({"error": "Messages are temporarily unavailable."}, status=503)


@student_required
@require_POST
def mark_read(request, conversation_id):
    try:
        conversation, _request_record = _participant_conversation(request, conversation_id)
        user_id = request.borrowbuddy_user["_id"]
        messages_collection.update_many(
            {"conversation_id": conversation["_id"], "sender_id": {"$ne": user_id}, "read_by": {"$ne": user_id}},
            {"$addToSet": {"read_by": user_id}},
        )
        return JsonResponse({"ok": True})
    except Http404:
        raise
    except PyMongoError:
        return JsonResponse({"error": "Read status could not be updated."}, status=503)
