from django.urls import path
from django.views.decorators.http import require_GET, require_POST

from . import admin_views

urlpatterns = [
    path("", admin_views.dashboard, name="admin_dashboard"),
    path("students/", admin_views.students, name="admin_students"),
    path("students/<str:user_id>/", admin_views.student_detail, name="admin_student_detail"),
    path("students/<str:user_id>/status/", require_POST(admin_views.set_student_status), name="admin_student_status"),
    path("items/", admin_views.items, name="admin_items"),
    path("items/<str:item_id>/", admin_views.item_detail, name="admin_item_detail"),
    path("items/<str:item_id>/archive/", require_POST(admin_views.archive_item), name="admin_archive_item"),
    path("items/<str:item_id>/restore/", require_POST(admin_views.restore_item), name="admin_restore_item"),
    path("items/<str:item_id>/delete/", require_POST(admin_views.delete_item), name="admin_delete_item"),
    path("requests/", require_GET(admin_views.borrow_requests), name="admin_borrow_requests"),
    path("requests/<str:request_id>/", require_GET(admin_views.borrow_request_detail), name="admin_borrow_request_detail"),
    path("colleges/", require_GET(admin_views.colleges), name="admin_colleges"),
    path("colleges/new/", admin_views.college_form, name="admin_college_new"),
    path("colleges/<str:college_id>/edit/", admin_views.college_form, name="admin_college_edit"),
    path("colleges/<str:college_id>/status/", require_POST(admin_views.college_status), name="admin_college_status"),
    path("reports/", require_GET(admin_views.reports), name="admin_reports"),
    path("reports/export/<str:kind>.csv", require_GET(admin_views.report_export), name="admin_report_export"),
    path("activity/", require_GET(admin_views.activity_logs), name="admin_activity"),
]
