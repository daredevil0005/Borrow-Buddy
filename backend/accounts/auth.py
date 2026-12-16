from functools import wraps
from urllib.parse import urlencode

from bson import ObjectId
from bson.errors import InvalidId
from django.contrib import messages
from django.shortcuts import redirect
from django.conf import settings
from django.http import HttpResponseForbidden
from django.urls import reverse
from pymongo.errors import PyMongoError

from config.database import users_collection


def get_current_user(request):
    """Return the signed-in MongoDB user without its password hash."""
    if getattr(request, "_borrowbuddy_user_loaded", False):
        return request._borrowbuddy_user

    request._borrowbuddy_user_loaded = True
    request._borrowbuddy_user = None
    user_id = request.session.get("user_id")
    if not user_id:
        return None

    try:
        user = users_collection.find_one(
            {"_id": ObjectId(user_id), "is_active": True},
            {"password_hash": 0},
        )
    except (InvalidId, TypeError):
        user = None

    if user is None:
        request.session.flush()
        return None

    request._borrowbuddy_user = user
    return user


def login_required(view_func):
    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        try:
            user = get_current_user(request)
        except PyMongoError:
            messages.error(request, "BorrowBuddy could not verify your session. Please try again.")
            return redirect("login")
        if user is None:
            messages.info(request, "Please log in to continue.")
            next_url = request.get_full_path()
            return redirect(f"{reverse('login')}?{urlencode({'next': next_url})}")
        request.borrowbuddy_user = user
        return view_func(request, *args, **kwargs)
    return wrapped


def is_designated_admin(user):
    return bool(
        user
        and user.get("role") == "admin"
        and settings.BORROWBUDDY_ADMIN_ID
        and str(user.get("_id")) == settings.BORROWBUDDY_ADMIN_ID
    )


def student_required(view_func):
    """Require an ordinary student account for student-only workflows."""
    @wraps(view_func)
    @login_required
    def wrapped(request, *args, **kwargs):
        if is_designated_admin(request.borrowbuddy_user) or request.borrowbuddy_user.get("role") == "admin":
            return HttpResponseForbidden("This student feature is not available to administrator accounts.")
        return view_func(request, *args, **kwargs)
    return wrapped


def admin_required(view_func):
    """Require an active MongoDB account explicitly assigned the admin role."""
    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        try:
            user = get_current_user(request)
        except PyMongoError:
            messages.error(request, "BorrowBuddy could not verify your session. Please try again.")
            return redirect("login")
        if user is None:
            messages.info(request, "Please log in to continue.")
            next_url = request.get_full_path()
            return redirect(f"{reverse('login')}?{urlencode({'next': next_url})}")
        if (user.get("role", "student") != "admin"
                or not settings.BORROWBUDDY_ADMIN_ID
                or str(user.get("_id")) != settings.BORROWBUDDY_ADMIN_ID):
            return HttpResponseForbidden("Administrator access is required.")
        request.borrowbuddy_user = user
        return view_func(request, *args, **kwargs)
    return wrapped
