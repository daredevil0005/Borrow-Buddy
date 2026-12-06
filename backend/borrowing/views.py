from django.contrib import messages
from django.shortcuts import render


def request_item(request, item_id):
    if request.method == "POST":
        messages.info(request, "Borrow requests are not connected yet. No request was submitted.")
    return render(request, "borrowing/request_form.html", {"item": None, "item_id": item_id})


def manage_requests(request):
    if request.method == "POST":
        messages.info(request, "Request decisions are not connected yet. No status was changed.")
    # Pass pending_requests and other_requests from MongoDB after authorization.
    return render(request, "borrowing/requests.html", {
        "pending_requests": [], "other_requests": [],
    })


def history(request):
    # Pass the signed-in student's MongoDB borrowing history as `borrowings`.
    return render(request, "borrowing/history.html", {"borrowings": []})
