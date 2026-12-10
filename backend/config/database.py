
import os
from pathlib import Path

from dotenv import load_dotenv
from pymongo import MongoClient

# Load environment variables from backend/.env
BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

# MongoDB configuration
MONGODB_URI = os.getenv("MONGODB_URI")
MONGODB_DATABASE = os.getenv("MONGODB_DATABASE")

if not MONGODB_URI:
    raise ValueError("MONGODB_URI is missing from .env")

if not MONGODB_DATABASE:
    raise ValueError("MONGODB_DATABASE is missing from .env")

# Create MongoDB client
client = MongoClient(
    MONGODB_URI,
    serverSelectionTimeoutMS=5000
)

# Select BorrowBuddy database
db = client[MONGODB_DATABASE]


def check_connection():
    """Check whether MongoDB Atlas is reachable."""
    client.admin.command("ping")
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



