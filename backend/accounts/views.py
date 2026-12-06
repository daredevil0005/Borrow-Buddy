from datetime import datetime, timezone

from bson import ObjectId
from bson.errors import InvalidId
from django.shortcuts import render, redirect
from django.contrib import messages
from werkzeug.security import generate_password_hash
from pymongo.errors import DuplicateKeyError

from .forms import RegistrationForm
from config.database import users_collection, colleges_collection


def register(request):
    if request.method == "POST":
        form = RegistrationForm(request.POST)

        if form.is_valid():
            data = form.cleaned_data

            # Check whether the selected college exists
            try:
                college_id = ObjectId(data["college_id"])
            except InvalidId:
                form.add_error("college_id", "Invalid college selection.")
                return render(request, "accounts/register.html", {"form": form})

            college = colleges_collection.find_one({
                "_id": college_id,
                "is_active": True
            })

            if not college:
                form.add_error("college_id", "Please select a valid college.")
                return render(request, "accounts/register.html", {"form": form})

            # Prepare student document
            student = {
                "full_name": data["full_name"],
                "email": data["email"],
                "mobile": data["mobile"],
                "college_id": college_id,
                "password_hash": generate_password_hash(data["password"]),
                "created_at": datetime.now(timezone.utc),
                "is_active": True
            }

            try:
                result = users_collection.insert_one(student)

                # Log in the student after registration
                request.session["user_id"] = str(result.inserted_id)

                messages.success(request, "Registration successful!")
                return redirect("register")

            except DuplicateKeyError:
                form.add_error("email", "This email is already registered.")

    else:
        form = RegistrationForm()

    return render(request, "accounts/register.html", {"form": form})


def home(request):
    return render(request, "pages/home.html")


def login_view(request):
    """Presentation and URL integration point for the student's auth logic."""
    if request.method == "POST":
        messages.info(request, "Login is not connected yet. No sign-in was attempted.")
    return render(request, "accounts/login.html")


def dashboard(request):
    """Dashboard shell; populate its context from MongoDB in the app logic."""
    context = {
        "dashboard_stats": None,
        "recent_activity": [],
    }
    return render(request, "accounts/dashboard.html", context)

