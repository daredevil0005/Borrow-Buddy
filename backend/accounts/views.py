from datetime import datetime, timezone

from bson import ObjectId
from bson.errors import InvalidId
from django.contrib import messages
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from pymongo.errors import DuplicateKeyError, PyMongoError
from werkzeug.security import check_password_hash, generate_password_hash

from config.database import (
    borrow_requests_collection,
    colleges_collection,
    items_collection,
    users_collection,
)
from .activity import log_activity
from .auth import get_current_user, is_designated_admin, login_required, student_required
from .forms import LoginForm, RegistrationForm


def register(request):
    if request.session.get("user_id"):
        return redirect("dashboard")
    form = RegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            college_id = ObjectId(data["college_id"])
            college = colleges_collection.find_one({"_id": college_id, "is_active": True}, {"_id": 1})
            if not college:
                form.add_error("college_id", "Please select an active college.")
                return render(request, "accounts/register.html", {"form": form})
            if users_collection.find_one({"email": data["email"]}, {"_id": 1}):
                form.add_error("email", "This email is already registered.")
                return render(request, "accounts/register.html", {"form": form})
            student = {
                "full_name": data["full_name"],
                "email": data["email"],
                "mobile": data["mobile"],
                "college_id": college_id,
                "password_hash": generate_password_hash(data["password"]),
                "created_at": datetime.now(timezone.utc),
                "is_active": True,
                "role": "student",
            }
            result = users_collection.insert_one(student)
            log_activity("student_registered", "student", result.inserted_id, result.inserted_id)
            request.session.flush()
            request.session["user_id"] = str(result.inserted_id)
            messages.success(request, "Registration successful. Welcome to BorrowBuddy!")
            return redirect("dashboard")
        except InvalidId:
            form.add_error("college_id", "Please select a valid college.")
        except DuplicateKeyError:
            form.add_error("email", "This email is already registered.")
        except PyMongoError:
            messages.error(request, "BorrowBuddy could not save your registration. Check the MongoDB connection and try again.")
    return render(request, "accounts/register.html", {"form": form})


def login_view(request):
    if request.session.get("user_id"):
        try:
            if get_current_user(request):
                return redirect("dashboard")
        except PyMongoError:
            messages.error(request, "BorrowBuddy could not reach MongoDB. Please try again shortly.")
    form = LoginForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            user = users_collection.find_one({"email": form.cleaned_data["email"]})
            valid = False
            if user and user.get("is_active") and user.get("password_hash"):
                try:
                    valid = check_password_hash(user["password_hash"], form.cleaned_data["password"])
                except (ValueError, TypeError):
                    valid = False
            if not valid:
                form.add_error(None, "Email or password is incorrect.")
            else:
                if user.get("role") == "admin" and not is_designated_admin(user):
                    form.add_error(None, "Email or password is incorrect.")
                    return render(request, "accounts/login.html", {"form": form})
                request.session.flush()
                request.session["user_id"] = str(user["_id"])
                # Administrators always enter their dedicated workspace;
                # a crafted `next` value cannot send them to student pages.
                if is_designated_admin(user):
                    messages.success(request, "You are now logged in.")
                    return redirect("admin_dashboard")
                target = request.POST.get("next", "")
                if not url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
                    target = reverse("dashboard")
                messages.success(request, "You are now logged in.")
                return redirect(target)
        except PyMongoError:
            messages.error(request, "BorrowBuddy could not reach MongoDB. Please try again shortly.")
    return render(request, "accounts/login.html", {"form": form})


def logout_view(request):
    request.session.flush()
    messages.success(request, "You have been logged out.")
    return redirect("home")


def home(request):
    return render(request, "pages/home.html")


@login_required
def dashboard(request):
    if request.borrowbuddy_user.get("role") == "admin":
        return redirect("admin_dashboard")
    user_id = request.borrowbuddy_user["_id"]
    try:
        stats = {
            "total_listed_items": items_collection.count_documents({"owner_id": user_id, "status": {"$ne": "archived"}}),
            "available_items": items_collection.count_documents({"owner_id": user_id, "status": "available"}),
            "pending_requests": borrow_requests_collection.count_documents({"owner_id": user_id, "status": "pending"}),
            "items_currently_borrowed": borrow_requests_collection.count_documents({"borrower_id": user_id, "status": "borrowed"}),
            "items_lent_out": items_collection.count_documents({"owner_id": user_id, "status": "borrowed"}),
            "requests_submitted": borrow_requests_collection.count_documents({"borrower_id": user_id}),
        }
        recent_activity = []
        cursor = borrow_requests_collection.find(
            {"$or": [{"owner_id": user_id}, {"borrower_id": user_id}]},
            {"item_id": 1, "status": 1, "created_at": 1, "updated_at": 1},
        ).sort("updated_at", -1).limit(6)
        for record in cursor:
            item = items_collection.find_one({"_id": record.get("item_id")}, {"name": 1})
            recent_activity.append({
                "description": f"{(item or {}).get('name', 'An item')} · {record.get('status', 'updated').replace('_', ' ')}",
                "created_at": record.get("updated_at") or record.get("created_at"),
            })
    except PyMongoError:
        messages.error(request, "BorrowBuddy could not load dashboard data from MongoDB.")
        stats = None
        recent_activity = []
    return render(request, "accounts/dashboard.html", {"dashboard_stats": stats, "recent_activity": recent_activity})
