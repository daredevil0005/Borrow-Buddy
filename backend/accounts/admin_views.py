import csv
import re
from datetime import datetime, timezone
from urllib.parse import urlencode

from bson import ObjectId
from bson.errors import InvalidId
from django.contrib import messages
from django.core.files.storage import default_storage
from django.http import Http404, StreamingHttpResponse
from django.shortcuts import redirect, render
from pymongo.errors import PyMongoError

from .auth import admin_required
from .activity import log_activity
from config.database import (
    borrow_requests_collection,
    activity_logs_collection,
    client,
    colleges_collection,
    items_collection,
    users_collection,
)

ACTIVE_REQUEST_STATES = ["pending", "approved", "borrowed", "return_requested"]
ITEM_STATUSES = ["available", "unavailable", "reserved", "borrowed", "returning", "archived"]
REQUEST_STATUSES = ["pending", "approved", "rejected", "borrowed", "return_requested", "returned"]
PAGE_SIZE = 25


def _pagination(request, collection, query, sort, projection=None):
    page = request.GET.get("page", "1")
    page = int(page) if page.isdigit() and len(page) <= 8 else 1
    total = collection.count_documents(query)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(1, page), pages)
    # PyMongo 4 treats a bare (field, direction) tuple as two key specs,
    # causing _index_document to unpack the integer direction. A list of
    # key/direction pairs is the supported form for compound sort inputs.
    sort_spec = [sort] if isinstance(sort, tuple) and len(sort) == 2 else sort
    cursor = collection.find(query, projection).sort(sort_spec).skip((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)
    params = dict(request.GET.items())
    def page_url(number):
        values = dict(params)
        values["page"] = number
        return "?" + urlencode(values)
    return list(cursor), {"number": page, "pages": pages, "total": total,
                          "previous": page_url(page - 1) if page > 1 else None,
                          "next": page_url(page + 1) if page < pages else None}


def _safe_csv(value):
    value = "" if value is None else str(value)
    return "'" + value if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


def _oid(value, label):
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        raise Http404(f"{label} not found")


def _regex(value):
    return {"$regex": re.escape(value), "$options": "i"}


def _college_name(college_id):
    college = colleges_collection.find_one({"_id": college_id}, {"name": 1}) if college_id else None
    return (college or {}).get("name", "")


def _student(document):
    result = dict(document)
    result["id"] = str(result.pop("_id", ""))
    result["college_name"] = _college_name(result.get("college_id"))
    result.pop("password_hash", None)
    return result


def _item(document):
    result = dict(document)
    result["id"] = str(result.pop("_id"))
    owner = users_collection.find_one({"_id": result.get("owner_id")}, {"_id": 1, "full_name": 1, "email": 1, "mobile": 1, "college_id": 1, "is_active": 1})
    result["owner"] = _student(owner) if owner else None
    status = result.get("status")
    if not isinstance(status, str) or not status:
        status = "unknown"
    result["status"] = status
    result["availability"] = status.replace("_", " ").title()
    image = result.get("image")
    result["image_url"] = default_storage.url(image) if isinstance(image, str) and image else ""
    result["college_name"] = _college_name(result.get("college_id"))
    return result


def _request_record(record):
    value = dict(record)
    value["id"] = str(value.pop("_id", ""))
    borrower = users_collection.find_one({"_id": value.get("borrower_id")}, {"_id": 1, "full_name": 1, "email": 1, "college_id": 1})
    owner = users_collection.find_one({"_id": value.get("owner_id")}, {"_id": 1, "full_name": 1, "email": 1, "college_id": 1})
    item = items_collection.find_one({"_id": value.get("item_id")}, {"_id": 1, "name": 1, "category": 1, "college_id": 1})
    value["borrower"] = borrower or {}
    value["owner"] = owner or {}
    value["item"] = item or {}
    value["borrower_id_text"] = str((borrower or {}).get("_id", ""))
    value["owner_id_text"] = str((owner or {}).get("_id", ""))
    value["item_id_text"] = str((item or {}).get("_id", ""))
    if borrower:
        borrower["id"] = value["borrower_id_text"]
    if owner:
        owner["id"] = value["owner_id_text"]
    if item:
        item["id"] = value["item_id_text"]
    history_fields = [
        ("Submitted", "created_at"), ("Approved", "approved_at"), ("Rejected", "rejected_at"),
        ("Handed over", "handed_over_at"), ("Return requested", "return_requested_at"), ("Returned", "returned_at"),
    ]
    value["status_history"] = [(label, value[field]) for label, field in history_fields if value.get(field)]
    return value


@admin_required
def dashboard(request):
    try:
        stats = {
            "students": users_collection.count_documents({"role": {"$ne": "admin"}}),
            "active_students": users_collection.count_documents({"role": {"$ne": "admin"}, "is_active": True}),
            "suspended_students": users_collection.count_documents({"role": {"$ne": "admin"}, "is_active": False}),
            "total_items": items_collection.count_documents({}),
            "available_items": items_collection.count_documents({"status": "available"}),
            "borrowed_items": items_collection.count_documents({"status": "borrowed"}),
            "archived_items": items_collection.count_documents({"status": "archived"}),
            "requests": borrow_requests_collection.count_documents({}),
            "pending_requests": borrow_requests_collection.count_documents({"status": "pending"}),
            "approved_requests": borrow_requests_collection.count_documents({"status": "approved"}),
            "rejected_requests": borrow_requests_collection.count_documents({"status": "rejected"}),
            "return_requests": borrow_requests_collection.count_documents({"status": "return_requested"}),
            "returned_requests": borrow_requests_collection.count_documents({"status": "returned"}),
        }
        month_rows = list(users_collection.aggregate([
            {"$match": {"role": {"$ne": "admin"}, "created_at": {"$type": "date"}}},
            {"$group": {"_id": {"$dateToString": {"format": "%Y-%m", "date": "$created_at"}}, "count": {"$sum": 1}}},
            {"$sort": {"_id": 1}}, {"$limit": 12},
        ]))
        category_rows = list(items_collection.aggregate([
            {"$match": {"status": {"$ne": "archived"}}},
            {"$group": {"_id": "$category", "count": {"$sum": 1}}}, {"$sort": {"count": -1}}, {"$limit": 8},
        ]))
        lender_rows = list(borrow_requests_collection.aggregate([
            {"$group": {"_id": "$owner_id", "count": {"$sum": 1}}}, {"$sort": {"count": -1}}, {"$limit": 5},
        ]))
        for row in lender_rows:
            row["student"] = users_collection.find_one({"_id": row["_id"]}, {"full_name": 1}) or {}
            row["student_name"] = row["student"].get("full_name", "Student")
        popular_rows = list(borrow_requests_collection.aggregate([
            {"$match": {"status": {"$in": ["borrowed", "return_requested", "returned"]}}},
            {"$group": {"_id": "$item_id", "count": {"$sum": 1}}}, {"$sort": {"count": -1}}, {"$limit": 5},
        ]))
        for row in popular_rows:
            row["item"] = items_collection.find_one({"_id": row["_id"]}, {"name": 1}) or {}
            row["item_name"] = row["item"].get("name", "Removed item")
        for row in month_rows:
            row["label"] = str(row.get("_id", ""))
        for row in category_rows:
            row["label"] = str(row.get("_id") or "Other")
        recent_students = list(users_collection.find({"role": {"$ne": "admin"}}, {"password_hash": 0}).sort([("created_at", -1)]).limit(5))
        recent_items = list(items_collection.find({}).sort([("created_at", -1)]).limit(5))
        recent_requests = list(borrow_requests_collection.find({}).sort([("created_at", -1)]).limit(5))
        recent_returns = list(borrow_requests_collection.find({"status": "returned"}).sort([("returned_at", -1)]).limit(5))
        recent_logs = list(activity_logs_collection.find({}).sort([("created_at", -1)]).limit(8))
        for log in recent_logs:
            log["reference_url"] = _activity_url(log)
            action = log.get("action")
            log["action_label"] = action.replace("_", " ").title() if isinstance(action, str) else "Activity"
        for student in recent_students:
            student["id"] = str(student.pop("_id"))
        for item in recent_items:
            item["id"] = str(item.pop("_id"))
        for records in (recent_requests, recent_returns):
            for record in records:
                record["id"] = str(record.pop("_id"))
                record["item"] = items_collection.find_one({"_id": record.get("item_id")}, {"name": 1}) or {}
                record["borrower"] = users_collection.find_one({"_id": record.get("borrower_id")}, {"full_name": 1}) or {}
        analytics = {"registrations": month_rows, "categories": category_rows, "lenders": lender_rows, "popular_items": popular_rows}
        analytics["registration_max"] = max((row.get("count", 0) for row in month_rows), default=0) or 1
        analytics["category_max"] = max((row.get("count", 0) for row in category_rows), default=0) or 1
    except PyMongoError:
        stats = None
        analytics = {"registrations": [], "categories": [], "lenders": [], "popular_items": []}
        recent_students, recent_items, recent_requests, recent_returns, recent_logs = [], [], [], [], []
        messages.error(request, "BorrowBuddy could not load administrator statistics from MongoDB.")
    return render(request, "accounts/admin/dashboard.html", {
        "stats": stats, "analytics": analytics, "recent_students": recent_students,
        "recent_items": recent_items, "recent_requests": recent_requests,
        "recent_returns": recent_returns, "recent_logs": recent_logs,
    })


def _activity_url(log):
    kind, reference = log.get("reference_type"), log.get("reference_id")
    try:
        if kind == "student":
            return f"/admin/students/{ObjectId(str(reference))}/"
        if kind == "item":
            return f"/admin/items/{ObjectId(str(reference))}/"
        if kind == "request":
            return f"/admin/requests/{ObjectId(str(reference))}/"
        if kind == "college":
            return f"/admin/colleges/{ObjectId(str(reference))}/edit/"
    except (InvalidId, TypeError):
        return ""
    return ""


@admin_required
def students(request):
    search = request.GET.get("q", "").strip()[:100]
    query = {"role": {"$ne": "admin"}}
    status_filter = request.GET.get("status", "all")
    college_filter = request.GET.get("college", "")
    if status_filter == "active":
        query["is_active"] = True
    elif status_filter == "suspended":
        query["is_active"] = False
    if college_filter:
        try:
            query["college_id"] = ObjectId(college_filter)
        except (InvalidId, TypeError):
            college_filter = ""
    if search:
        colleges = list(colleges_collection.find({"name": _regex(search)}, {"_id": 1}).limit(100))
        query["$or"] = [
            {"full_name": _regex(search)}, {"email": _regex(search)}, {"mobile": _regex(search)},
            {"college_id": {"$in": [college["_id"] for college in colleges]}},
        ]
    try:
        records, pagination = _pagination(request, users_collection, query, ("full_name", 1), {"password_hash": 0})
        records = [_student(user) for user in records]
        colleges_list = list(colleges_collection.find({}).sort([("name", 1)]).limit(200))
        for college in colleges_list:
            college["id"] = str(college.pop("_id"))
    except PyMongoError:
        records, colleges_list, pagination = [], [], {"total": 0, "number": 1, "pages": 1}
        messages.error(request, "BorrowBuddy could not load student accounts.")
    return render(request, "accounts/admin/students.html", {
        "students": records, "search": search, "status_filter": status_filter,
        "college_filter": college_filter, "colleges": colleges_list, "pagination": pagination,
    })


@admin_required
def student_detail(request, user_id):
    oid = _oid(user_id, "Student")
    try:
        user = users_collection.find_one({"_id": oid, "role": {"$ne": "admin"}}, {"password_hash": 0})
    except PyMongoError:
        messages.error(request, "BorrowBuddy could not load this student account.")
        return redirect("admin_students")
    if not user:
        raise Http404("Student not found")
    try:
        listed_items = list(items_collection.find({"owner_id": oid}).sort([("created_at", -1)]).limit(20))
        history_records = list(borrow_requests_collection.find({"$or": [{"borrower_id": oid}, {"owner_id": oid}]}).sort([("created_at", -1)]).limit(50))
        for item in listed_items:
            item["id"] = str(item.pop("_id"))
        history_records = [_request_record(record) for record in history_records]
    except PyMongoError:
        listed_items, history_records = [], []
        messages.error(request, "Some related student activity could not be loaded.")
    return render(request, "accounts/admin/student_detail.html", {
        "student": _student(user), "listed_items": listed_items, "borrowing_history": history_records,
    })


@admin_required
def set_student_status(request, user_id):
    oid = _oid(user_id, "Student")
    active_value = request.POST.get("active")
    if active_value not in {"true", "false"}:
        messages.error(request, "Choose a valid account status.")
        return redirect("admin_student_detail", user_id=str(oid))
    active = active_value == "true"
    try:
        result = users_collection.update_one(
            {"_id": oid, "role": {"$ne": "admin"}},
            {"$set": {"is_active": active, "updated_at": datetime.now(timezone.utc)}},
        )
        if result.matched_count:
            messages.success(request, "Student account reactivated." if active else "Student account suspended.")
            log_activity("student_reactivated" if active else "student_suspended", "student", oid, request.borrowbuddy_user["_id"])
        else:
            messages.error(request, "Student account not found or cannot be changed.")
    except PyMongoError:
        messages.error(request, "BorrowBuddy could not update this student account.")
    return redirect("admin_student_detail", user_id=str(oid))


@admin_required
def items(request):
    filters = {
        "q": request.GET.get("q", "").strip()[:100],
        "category": request.GET.get("category", "").strip()[:60],
        "owner": request.GET.get("owner", "").strip()[:100],
        "status": request.GET.get("status", "all").strip(),
        "college": request.GET.get("college", "").strip(),
    }
    query = {}
    if filters["q"]:
        query["name"] = _regex(filters["q"])
    if filters["category"]:
        query["category"] = _regex(filters["category"])
    if filters["status"] in ITEM_STATUSES:
        query["status"] = filters["status"]
    elif filters["status"] != "all":
        filters["status"] = "all"
    try:
        if filters["college"]:
            try:
                query["college_id"] = ObjectId(filters["college"])
            except (InvalidId, TypeError):
                filters["college"] = ""
        if filters["owner"]:
            owners = list(users_collection.find({"$or": [{"full_name": _regex(filters["owner"])}, {"email": _regex(filters["owner"])}]}, {"_id": 1}).limit(200))
            query["owner_id"] = {"$in": [owner["_id"] for owner in owners]}
        records, pagination = _pagination(request, items_collection, query, ("created_at", -1))
        records = [_item(item) for item in records]
        college_options = list(colleges_collection.find({}).sort([("name", 1)]).limit(200))
        for college in college_options:
            college["id"] = str(college.pop("_id"))
    except PyMongoError:
        records, pagination, college_options = [], {"total": 0, "number": 1, "pages": 1}, []
        messages.error(request, "BorrowBuddy could not load item listings.")
    return render(request, "accounts/admin/items.html", {
        "items": records, "filters": filters, "statuses": ["all", *ITEM_STATUSES],
        "colleges": college_options, "pagination": pagination,
    })


@admin_required
def item_detail(request, item_id):
    oid = _oid(item_id, "Item")
    try:
        document = items_collection.find_one({"_id": oid})
        if not document:
            raise Http404("Item not found")
        enriched = _item(document)
        requests = list(borrow_requests_collection.find({"item_id": oid}).sort([("created_at", -1)]).limit(100))
        for record in requests:
            borrower = users_collection.find_one({"_id": record.get("borrower_id")}, {"_id": 1, "full_name": 1, "email": 1})
            record["borrower"] = _student(borrower) if borrower else None
            record["id"] = str(record.pop("_id"))
    except PyMongoError:
        messages.error(request, "BorrowBuddy could not load this item.")
        return redirect("admin_items")
    return render(request, "accounts/admin/item_detail.html", {"item": enriched, "requests": requests})


@admin_required
def archive_item(request, item_id):
    oid = _oid(item_id, "Item")
    archived = False
    try:
        with client.start_session() as session:
            with session.start_transaction():
                active = borrow_requests_collection.find_one({"item_id": oid, "status": {"$in": ACTIVE_REQUEST_STATES}}, {"_id": 1}, session=session)
                if active:
                    messages.error(request, "This listing has a pending or active borrowing request and cannot be archived yet.")
                    return redirect("admin_item_detail", item_id=str(oid))
                current = items_collection.find_one({"_id": oid, "status": {"$in": ["available", "unavailable"]}}, {"status": 1}, session=session)
                if not current:
                    messages.error(request, "Only available or unavailable listings can be archived.")
                    return redirect("admin_item_detail", item_id=str(oid))
                result = items_collection.update_one(
                    {"_id": oid, "status": current["status"]},
                    {"$set": {"status": "archived", "archived_from_status": current["status"], "updated_at": datetime.now(timezone.utc)}},
                    session=session,
                )
                if result.modified_count:
                    archived = True
                else:
                    messages.error(request, "Listing changed while being moderated. Reload and try again.")
    except PyMongoError:
        messages.error(request, "BorrowBuddy could not archive this listing.")
    else:
        if archived:
            messages.success(request, "Listing archived.")
            log_activity("item_archived", "item", oid, request.borrowbuddy_user["_id"])
    return redirect("admin_item_detail", item_id=str(oid))


@admin_required
def restore_item(request, item_id):
    oid = _oid(item_id, "Item")
    try:
        item = items_collection.find_one({"_id": oid, "status": "archived"}, {"archived_from_status": 1})
        if not item:
            messages.error(request, "Archived listing not found.")
        else:
            restore_status = item.get("archived_from_status")
            if restore_status not in {"available", "unavailable"}:
                restore_status = "unavailable"
            result = items_collection.update_one(
                {"_id": oid, "status": "archived"},
                {"$set": {"status": restore_status, "updated_at": datetime.now(timezone.utc)}, "$unset": {"archived_from_status": ""}},
            )
            if result.modified_count:
                messages.success(request, "Listing restored as " + restore_status + ".")
                log_activity("item_restored", "item", oid, request.borrowbuddy_user["_id"])
            else:
                messages.error(request, "Listing changed while being restored. Reload and try again.")
    except PyMongoError:
        messages.error(request, "BorrowBuddy could not restore this listing.")
    return redirect("admin_item_detail", item_id=str(oid))


@admin_required
def delete_item(request, item_id):
    oid = _oid(item_id, "Item")
    deleted_image = None
    delete_ready = False
    deleted = False
    try:
        with client.start_session() as session:
            with session.start_transaction():
                related = borrow_requests_collection.find_one({"item_id": oid}, {"_id": 1}, session=session)
                if related:
                    messages.error(request, "This listing has borrowing history. Archive it to preserve its relationships.")
                    return redirect("admin_item_detail", item_id=str(oid))
                item = items_collection.find_one({"_id": oid, "status": {"$in": ["available", "unavailable", "archived"]}}, {"image": 1}, session=session)
                if not item:
                    raise Http404("Item not found")
                result = items_collection.delete_one({"_id": oid}, session=session)
                if result.deleted_count:
                    delete_ready = True
                    deleted_image = item.get("image")
                else:
                    messages.error(request, "Listing could not be deleted. Reload and try again.")
    except PyMongoError:
        messages.error(request, "BorrowBuddy could not delete this listing.")
    else:
        deleted = delete_ready
    if deleted:
        if deleted_image:
            default_storage.delete(deleted_image)
        messages.success(request, "Listing deleted.")
        log_activity("item_deleted", "deleted_item", oid, request.borrowbuddy_user["_id"])
    return redirect("admin_items")


@admin_required
def borrow_requests(request):
    status = request.GET.get("status", "all").strip()
    if status not in REQUEST_STATUSES:
        status = "all"
    query = {"status": status} if status != "all" else {}
    search = request.GET.get("q", "").strip()[:100]
    try:
        if search:
            matching_users = list(users_collection.find({"$or": [
                {"full_name": _regex(search)}, {"email": _regex(search)}, {"mobile": _regex(search)},
            ]}, {"_id": 1}).limit(200))
            matching_items = list(items_collection.find({"name": _regex(search)}, {"_id": 1}).limit(200))
            references = {
                "borrower_id": {"$in": [user["_id"] for user in matching_users]},
                "owner_id": {"$in": [user["_id"] for user in matching_users]},
                "item_id": {"$in": [item["_id"] for item in matching_items]},
            }
            search_or = [{field: condition} for field, condition in references.items()]
            try:
                search_or.append({"_id": ObjectId(search)})
            except (InvalidId, TypeError):
                pass
            query["$or"] = search_or
        records, pagination = _pagination(request, borrow_requests_collection, query, ("created_at", -1))
        enriched = [_request_record(record) for record in records]
    except PyMongoError:
        enriched, pagination = [], {"total": 0, "number": 1, "pages": 1}
        messages.error(request, "BorrowBuddy could not load borrowing requests.")
    return render(request, "accounts/admin/requests.html", {
        "requests": enriched, "status": status, "search": search,
        "statuses": ["all", *REQUEST_STATUSES], "pagination": pagination,
    })


@admin_required
def borrow_request_detail(request, request_id):
    oid = _oid(request_id, "Borrow request")
    try:
        record = borrow_requests_collection.find_one({"_id": oid})
        if not record:
            raise Http404("Borrow request not found")
        record = _request_record(record)
        record["owner_college"] = _college_name((record.get("owner") or {}).get("college_id"))
        record["borrower_college"] = _college_name((record.get("borrower") or {}).get("college_id"))
    except PyMongoError:
        messages.error(request, "BorrowBuddy could not load this borrowing request.")
        return redirect("admin_borrow_requests")
    return render(request, "accounts/admin/request_detail.html", {"record": record})


@admin_required
def colleges(request):
    search = request.GET.get("q", "").strip()[:100]
    query = {"name": _regex(search)} if search else {}
    try:
        records, pagination = _pagination(request, colleges_collection, query, ("name", 1))
        for college in records:
            college["id"] = str(college.pop("_id"))
            college["student_count"] = users_collection.count_documents({"college_id": ObjectId(college["id"]), "role": {"$ne": "admin"}})
    except PyMongoError:
        records, pagination = [], {"total": 0, "number": 1, "pages": 1}
        messages.error(request, "BorrowBuddy could not load colleges.")
    return render(request, "accounts/admin/colleges.html", {"colleges": records, "search": search, "pagination": pagination})


@admin_required
def college_form(request, college_id=None):
    document = None
    if college_id:
        oid = _oid(college_id, "College")
        try:
            document = colleges_collection.find_one({"_id": oid})
        except PyMongoError:
            messages.error(request, "BorrowBuddy could not load this college.")
            return redirect("admin_colleges")
        if not document:
            raise Http404("College not found")
    if request.method == "POST":
        name = request.POST.get("name", "").strip()
        location = request.POST.get("location", "").strip()
        errors = []
        if len(name) < 3 or len(name) > 120:
            errors.append("Enter a college name with at least 3 characters.")
        if len(location) > 160:
            errors.append("Location is too long.")
        try:
            duplicate_query = {"name": {"$regex": f"^{re.escape(name)}$", "$options": "i"}}
            if document:
                duplicate_query["_id"] = {"$ne": document["_id"]}
            if name and colleges_collection.find_one(duplicate_query, {"_id": 1}):
                errors.append("A college with that name already exists.")
            if errors:
                for error in errors:
                    messages.error(request, error)
            else:
                now = datetime.now(timezone.utc)
                if document:
                    colleges_collection.update_one({"_id": document["_id"]}, {"$set": {"name": name, "location": location, "updated_at": now}})
                    college_oid = document["_id"]
                    log_activity("college_updated", "college", college_oid, request.borrowbuddy_user["_id"])
                else:
                    result = colleges_collection.insert_one({"name": name, "location": location, "is_active": True, "created_at": now})
                    college_oid = result.inserted_id
                    log_activity("college_added", "college", college_oid, request.borrowbuddy_user["_id"])
                messages.success(request, "College saved.")
                return redirect("admin_colleges")
        except PyMongoError:
            messages.error(request, "Could not save this college. Check for a duplicate name and try again.")
        document = {"name": name, "location": location}
    return render(request, "accounts/admin/college_form.html", {"college": document, "editing": bool(college_id)})


@admin_required
def college_status(request, college_id):
    oid = _oid(college_id, "College")
    active_value = request.POST.get("active")
    if active_value not in {"true", "false"}:
        messages.error(request, "Choose a valid college status.")
        return redirect("admin_colleges")
    active = active_value == "true"
    try:
        result = colleges_collection.update_one({"_id": oid}, {"$set": {"is_active": active, "updated_at": datetime.now(timezone.utc)}})
        if result.matched_count:
            messages.success(request, "College activated." if active else "College deactivated. Existing student and item references remain intact.")
            log_activity("college_activated" if active else "college_deactivated", "college", oid, request.borrowbuddy_user["_id"])
        else:
            messages.error(request, "College not found.")
    except PyMongoError:
        messages.error(request, "Could not update college status.")
    return redirect("admin_colleges")


@admin_required
def reports(request):
    try:
        report_data = {
            "summary": {
                "students": users_collection.count_documents({"role": {"$ne": "admin"}}),
                "active_students": users_collection.count_documents({"role": {"$ne": "admin"}, "is_active": True}),
                "items": items_collection.count_documents({}),
                "available_items": items_collection.count_documents({"status": "available"}),
                "borrowed_items": items_collection.count_documents({"status": "borrowed"}),
                "archived_items": items_collection.count_documents({"status": "archived"}),
                "unavailable_items": items_collection.count_documents({"status": "unavailable"}),
                "requests": borrow_requests_collection.count_documents({}),
                "returned": borrow_requests_collection.count_documents({"status": "returned"}),
            },
            "students_by_college": list(users_collection.aggregate([
                {"$match": {"role": {"$ne": "admin"}}}, {"$group": {"_id": "$college_id", "count": {"$sum": 1}}},
                {"$sort": {"count": -1}}, {"$limit": 100},
            ])),
            "items_by_category": list(items_collection.aggregate([
                {"$group": {"_id": "$category", "count": {"$sum": 1}}}, {"$sort": {"count": -1}}, {"$limit": 100},
            ])),
            "requests_by_status": [{"_id": status, "count": borrow_requests_collection.count_documents({"status": status})} for status in REQUEST_STATUSES],
            "registrations_by_month": list(users_collection.aggregate([
                {"$match": {"role": {"$ne": "admin"}, "created_at": {"$type": "date"}}},
                {"$group": {"_id": {"$dateToString": {"format": "%Y-%m", "date": "$created_at"}}, "count": {"$sum": 1}}},
                {"$sort": {"_id": 1}}, {"$limit": 36},
            ])),
            "requests_by_month": list(borrow_requests_collection.aggregate([
                {"$match": {"created_at": {"$type": "date"}}},
                {"$group": {"_id": {"$dateToString": {"format": "%Y-%m", "date": "$created_at"}}, "count": {"$sum": 1}}},
                {"$sort": {"_id": 1}}, {"$limit": 36},
            ])),
            "colleges": {str(c["_id"]): c for c in colleges_collection.find({}, {"name": 1}).limit(500)},
        }
        report_data["registration_max"] = max((row.get("count", 0) for row in report_data["registrations_by_month"]), default=0) or 1
        report_data["category_max"] = max((row.get("count", 0) for row in report_data["items_by_category"]), default=0) or 1
        report_data["summary_cards"] = [
            ("Registered students", report_data["summary"]["students"]),
            ("Active students", report_data["summary"]["active_students"]),
            ("Total listings", report_data["summary"]["items"]),
            ("Available listings", report_data["summary"]["available_items"]),
            ("Borrowed listings", report_data["summary"]["borrowed_items"]),
            ("Archived listings", report_data["summary"]["archived_items"]),
            ("Total requests", report_data["summary"]["requests"]),
            ("Completed returns", report_data["summary"]["returned"]),
        ]
        for row in report_data["students_by_college"]:
            row["college"] = report_data["colleges"].get(str(row.get("_id")), {}).get("name", "Unassigned")
        for row in report_data["registrations_by_month"]:
            row["label"] = str(row.get("_id", ""))
        for row in report_data["requests_by_month"]:
            row["label"] = str(row.get("_id", ""))
        report_data["request_month_max"] = max((row.get("count", 0) for row in report_data["requests_by_month"]), default=0) or 1
        for row in report_data["items_by_category"]:
            row["label"] = str(row.get("_id") or "Other")
        for row in report_data["requests_by_status"]:
            row["status"] = row.pop("_id")
    except PyMongoError:
        report_data = None
        messages.error(request, "BorrowBuddy could not load report data.")
    return render(request, "accounts/admin/reports.html", {"report_data": report_data})


@admin_required
def report_export(request, kind):
    if kind not in {"students", "items", "requests"}:
        raise Http404("Report not found")
    def rows():
        class Echo:
            def write(self, value):
                return value
        writer = csv.writer(Echo())
        headers = {
            "students": ["Name", "Email", "Mobile", "College", "Status", "Registered"],
            "items": ["Title", "Category", "Owner", "College", "Condition", "Status", "Created"],
            "requests": ["Request ID", "Item ID", "Borrower ID", "Owner ID", "Start", "Expected return", "Status", "Created"],
        }
        yield writer.writerow(headers[kind])
        if kind == "students":
            for user in users_collection.find({"role": {"$ne": "admin"}}, {"password_hash": 0}).batch_size(500):
                yield writer.writerow([_safe_csv(user.get("full_name")), _safe_csv(user.get("email")), _safe_csv(user.get("mobile")), _safe_csv(_college_name(user.get("college_id"))), _safe_csv("active" if user.get("is_active") else "suspended"), _safe_csv(user.get("created_at"))])
        elif kind == "items":
            for item in items_collection.find({}).batch_size(500):
                owner = users_collection.find_one({"_id": item.get("owner_id")}, {"full_name": 1}) or {}
                yield writer.writerow([_safe_csv(item.get("name")), _safe_csv(item.get("category")), _safe_csv(owner.get("full_name")), _safe_csv(_college_name(item.get("college_id"))), _safe_csv(item.get("condition")), _safe_csv(item.get("status")), _safe_csv(item.get("created_at"))])
        else:
            for record in borrow_requests_collection.find({}).batch_size(500):
                yield writer.writerow([_safe_csv(record.get("_id")), _safe_csv(record.get("item_id")), _safe_csv(record.get("borrower_id")), _safe_csv(record.get("owner_id")), _safe_csv(record.get("requested_start_date")), _safe_csv(record.get("expected_return_date")), _safe_csv(record.get("status")), _safe_csv(record.get("created_at"))])
    response = StreamingHttpResponse(rows(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="borrowbuddy-{kind}.csv"'
    return response


@admin_required
def activity_logs(request):
    action = request.GET.get("action", "").strip()[:80]
    query = {"action": action} if action else {}
    try:
        logs, pagination = _pagination(request, activity_logs_collection, query, ("created_at", -1))
        for log in logs:
            log["id"] = str(log.pop("_id", ""))
            log["reference_url"] = _activity_url(log)
            action = log.get("action")
            log["action_label"] = action.replace("_", " ").title() if isinstance(action, str) else "Activity"
            log["actor"] = users_collection.find_one({"_id": log.get("actor_id")}, {"full_name": 1}) or {}
    except PyMongoError:
        logs, pagination = [], {"total": 0, "number": 1, "pages": 1}
        messages.error(request, "Could not load activity logs.")
    return render(request, "accounts/admin/activity.html", {"logs": logs, "action_filter": action, "pagination": pagination})
