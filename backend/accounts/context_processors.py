from .auth import get_current_user
from django.conf import settings
from pymongo.errors import PyMongoError


def borrowbuddy_user(request):
    try:
        current_user = get_current_user(request)
        designated_admin = bool(
            current_user
            and current_user.get("role", "student") == "admin"
            and settings.BORROWBUDDY_ADMIN_ID
            and str(current_user.get("_id")) == settings.BORROWBUDDY_ADMIN_ID
        )
        return {"current_user": current_user, "is_designated_admin": designated_admin}
    except PyMongoError:
        return {"current_user": None, "is_designated_admin": False}
