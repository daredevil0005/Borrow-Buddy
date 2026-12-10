from datetime import datetime, timezone

from pymongo.errors import PyMongoError

from config.database import activity_logs_collection


def log_activity(action, reference_type, reference_id, actor_id=None, description=""):
    """Best-effort, credential-free event record; never block a student workflow."""
    document = {
        "action": action,
        "reference_type": reference_type,
        "reference_id": reference_id,
        "actor_id": actor_id,
        "description": description[:240],
        "created_at": datetime.now(timezone.utc),
    }
    try:
        activity_logs_collection.insert_one(document)
    except PyMongoError:
        return False
    return True
