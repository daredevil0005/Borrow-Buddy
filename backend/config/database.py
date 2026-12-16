
import os
from pathlib import Path

from dotenv import load_dotenv
from pymongo import MongoClient
from pymongo.errors import PyMongoError
from pymongo.uri_parser import parse_uri

# Load environment variables from backend/.env
BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

LOCAL_MONGODB_ENV = "BORROWBUDDY_MONGODB_URI"
LOCAL_MONGODB_HOSTS = {"127.0.0.1", "localhost", "::1"}


def validate_local_mongodb_uri(uri):
    """Accept only a direct connection to the local MongoDB Community Server."""
    if not uri:
        raise ValueError(f"{LOCAL_MONGODB_ENV} is required; remote MongoDB endpoints are not used.")
    try:
        parsed = parse_uri(uri)
    except Exception:
        # Do not include the configured URI in errors; it may contain credentials.
        raise ValueError(f"{LOCAL_MONGODB_ENV} must be a valid local MongoDB URI.") from None

    nodes = parsed.get("nodelist") or []
    if (
        len(nodes) != 1
        or nodes[0][0].lower() not in LOCAL_MONGODB_HOSTS
        or nodes[0][1] != 27017
    ):
        raise ValueError(
            f"{LOCAL_MONGODB_ENV} must point to MongoDB on the local loopback interface at port 27017. "
            "Remote MongoDB endpoints are disabled."
        )
    return uri


# Use a dedicated local-only variable. The legacy MONGODB_URI is deliberately
# ignored rather than overwritten or used as a fallback.
MONGODB_URI = validate_local_mongodb_uri(os.getenv(LOCAL_MONGODB_ENV, "").strip())
MONGODB_DATABASE = os.getenv("MONGODB_DATABASE", "").strip()

if not MONGODB_DATABASE:
    raise ValueError("MONGODB_DATABASE is missing from .env")

# Create MongoDB client
client = MongoClient(
    MONGODB_URI,
    serverSelectionTimeoutMS=3000,
    connectTimeoutMS=3000,
)

# Select BorrowBuddy database
db = client[MONGODB_DATABASE]


class LocalMongoConnectionError(RuntimeError):
    """Raised when the local MongoDB Community Server cannot be reached."""


def check_connection():
    """Ping the configured local MongoDB service and provide an actionable error."""
    try:
        client.admin.command("ping")
    except PyMongoError as exc:
        raise LocalMongoConnectionError(
            "Cannot connect to local MongoDB Community Server at 127.0.0.1:27017. "
            "Start the MongoDB Windows service and retry."
        ) from exc
    return True

def seed_colleges():
    """Insert initial supported colleges if they don't exist."""

    colleges = [
        {
            "name": "D. Y. Patil Institute of Management and Entrepreneur Development",
            "location": "Talegaon, Maharashtra",
            "is_active": True
        },
        {
            "name": "Indrayani Mahavidyalaya",
            "location": "Talegaon, Maharashtra",
            "is_active": True
        },
        {
            "name": "Talegaon Dabhade College",
            "location": "Talegaon, Maharashtra",
            "is_active": True
        }
    ]

    for college in colleges:
        colleges_collection.update_one(
            {"name": college["name"]},
            {"$setOnInsert": college},
            upsert=True
        )

    print("Colleges seeded successfully!")


# MongoDB collections
users_collection = db["users"]
colleges_collection = db["colleges"]
items_collection = db["items"]
borrow_requests_collection = db["borrow_requests"]
activity_logs_collection = db["activity_logs"]
conversations_collection = db["conversations"]
messages_collection = db["messages"]


def create_indexes():
    """Create indexes for efficient queries and data integrity."""

    # Prevent duplicate student email addresses
    users_collection.create_index(
        "email",
        unique=True
    )

    # Prevent duplicate college names
    colleges_collection.create_index(
        "name",
        unique=True
    )

    # Improve item browsing by availability
    items_collection.create_index("status")
    items_collection.create_index([("owner_id", 1), ("status", 1), ("created_at", -1)])

    # Improve borrowing request lookups
    borrow_requests_collection.create_index("borrower_id")
    borrow_requests_collection.create_index("owner_id")
    borrow_requests_collection.create_index("item_id")
    borrow_requests_collection.create_index([("owner_id", 1), ("status", 1), ("created_at", -1)])
    borrow_requests_collection.create_index([("borrower_id", 1), ("created_at", -1)])

    duplicate_pending = list(borrow_requests_collection.aggregate([
        {"$match": {"status": "pending"}},
        {"$group": {"_id": {"borrower_id": "$borrower_id", "item_id": "$item_id"}, "count": {"$sum": 1}}},
        {"$match": {"count": {"$gt": 1}}},
        {"$limit": 1},
    ]))
    if duplicate_pending:
        raise RuntimeError("Cannot create the pending-request uniqueness index: duplicate pending requests exist.")
    borrow_requests_collection.create_index(
        [("borrower_id", 1), ("item_id", 1)],
        unique=True,
        partialFilterExpression={"status": "pending"},
        name="one_pending_request_per_borrower_item",
    )

    # A borrow request owns at most one private borrower/lender conversation.
    conversations_collection.create_index(
        "borrow_request_id", unique=True, name="one_conversation_per_borrow_request",
    )
    conversations_collection.create_index([("borrower_id", 1), ("updated_at", -1)])
    conversations_collection.create_index([("owner_id", 1), ("updated_at", -1)])
    messages_collection.create_index([("conversation_id", 1), ("created_at", 1), ("_id", 1)])
    messages_collection.create_index([("conversation_id", 1), ("sender_id", 1), ("read_by", 1)])
    messages_collection.create_index(
        [("conversation_id", 1), ("client_message_id", 1)],
        unique=True,
        partialFilterExpression={"client_message_id": {"$exists": True}},
        name="one_message_per_client_submission",
    )



