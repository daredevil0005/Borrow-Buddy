from datetime import datetime, timedelta, timezone
from decimal import Decimal

from bson import ObjectId
from bson.decimal128 import Decimal128
from django.core.management.base import BaseCommand, CommandError
from pymongo.errors import DuplicateKeyError, PyMongoError
from werkzeug.security import generate_password_hash

from config.database import (
    MONGODB_DATABASE,
    borrow_requests_collection,
    client,
    colleges_collection,
    items_collection,
    users_collection,
)


DEMO_PASSWORD = "BorrowBuddy@Demo123"

COLLEGES = {
    "college_1": "D. Y. Patil Institute of Management and Entrepreneur Development",
    "college_2": "Indrayani Mahavidyalaya",
    "college_3": "Talegaon Dabhade College",
}

STUDENTS = [
    {"key": "student_a", "name": "Demo Student A", "email": "demo.student.a@borrowbuddy.test", "mobile": "+919876500101", "college": "college_1"},
    {"key": "student_b", "name": "Demo Student B", "email": "demo.student.b@borrowbuddy.test", "mobile": "+919876500102", "college": "college_2"},
    {"key": "student_c", "name": "Demo Student C", "email": "demo.student.c@borrowbuddy.test", "mobile": "+919876500103", "college": "college_3"},
    {"key": "student_d", "name": "Demo Student D", "email": "demo.student.d@borrowbuddy.test", "mobile": "+919876500104", "college": "college_1"},
    {"key": "student_e", "name": "Demo Student E", "email": "demo.student.e@borrowbuddy.test", "mobile": "+919876500105", "college": "college_2"},
    {"key": "student_f", "name": "Demo Student F", "email": "demo.student.f@borrowbuddy.test", "mobile": "+919876500106", "college": "college_3"},
]

ITEMS = [
    {"key": "item_01", "name": "Engineering Mathematics I", "category": "Textbooks", "condition": "good", "price": "0.00", "owner": "student_a", "status": "available", "description": "Clear, highlighted copy of the first-year engineering mathematics text."},
    {"key": "item_02", "name": "Scientific Calculator", "category": "Electronics", "condition": "like_new", "price": "20.00", "owner": "student_b", "status": "reserved", "description": "Non-programmable scientific calculator with a protective case."},
    {"key": "item_03", "name": "Arduino Starter Kit", "category": "Electronics", "condition": "good", "price": "0.00", "owner": "student_c", "status": "available", "description": "Starter board with USB cable, breadboard and jumper wires."},
    {"key": "item_04", "name": "Digital Multimeter", "category": "Lab equipment", "condition": "good", "price": "30.00", "owner": "student_d", "status": "borrowed", "description": "Handheld multimeter with leads, suitable for basic lab work."},
    {"key": "item_05", "name": "Engineering Drawing Set", "category": "Drawing instruments", "condition": "like_new", "price": "0.00", "owner": "student_e", "status": "borrowed", "description": "Compass, divider, scale and set squares in a fitted case."},
    {"key": "item_06", "name": "Computer Networks Reference", "category": "Academic books", "condition": "fair", "price": "0.00", "owner": "student_f", "status": "available", "description": "Paperback networking reference with intact pages and notes in pencil."},
    {"key": "item_07", "name": "Introduction to Programming with Python", "category": "Programming books", "condition": "good", "price": "0.00", "owner": "student_a", "status": "available", "description": "Beginner-friendly programming reference for coursework and practice."},
    {"key": "item_08", "name": "Laptop for Coursework", "category": "Computers", "condition": "good", "price": "150.00", "owner": "student_b", "status": "available", "description": "Windows laptop with charger, suitable for coding and document work."},
    {"key": "item_09", "name": "Electronics Components Box", "category": "Electronics", "condition": "good", "price": "0.00", "owner": "student_c", "status": "available", "description": "Assorted resistors, LEDs, transistors and a small solderless board."},
    {"key": "item_10", "name": "Vernier Caliper", "category": "Lab equipment", "condition": "fair", "price": "0.00", "owner": "student_d", "status": "available", "description": "Mechanical vernier caliper in a storage sleeve for measurement practice."},
    {"key": "item_11", "name": "Computer Networking Crimp Tool", "category": "Networking tools", "condition": "good", "price": "0.00", "owner": "student_e", "status": "available", "description": "RJ45 crimping tool with cable stripper for networking labs."},
    {"key": "item_12", "name": "Engineering Physics Reference", "category": "Academic books", "condition": "new", "price": "0.00", "owner": "student_f", "status": "available", "description": "Clean reference copy covering first-year engineering physics topics."},
]

REQUEST_SPECS = [
    {"key": "request_pending", "item": "item_01", "borrower": "student_b", "status": "pending", "start_offset": 3, "return_offset": 6, "created_offset": -1},
    {"key": "request_approved", "item": "item_02", "borrower": "student_c", "status": "approved", "start_offset": 2, "return_offset": 5, "created_offset": -3, "approved_offset": -2},
    {"key": "request_rejected", "item": "item_03", "borrower": "student_d", "status": "rejected", "start_offset": -18, "return_offset": -15, "created_offset": -20, "rejected_offset": -19},
    {"key": "request_borrowed", "item": "item_04", "borrower": "student_e", "status": "borrowed", "start_offset": -2, "return_offset": 3, "created_offset": -5, "approved_offset": -4, "handed_over_offset": -2},
    {"key": "request_return_requested", "item": "item_05", "borrower": "student_f", "status": "return_requested", "start_offset": -6, "return_offset": 1, "created_offset": -10, "approved_offset": -9, "handed_over_offset": -6, "return_requested_offset": 0},
    {"key": "request_returned", "item": "item_06", "borrower": "student_a", "status": "returned", "start_offset": -12, "return_offset": -8, "created_offset": -15, "approved_offset": -14, "handed_over_offset": -12, "returned_offset": -8},
]

REQUEST_ITEM_BY_KEY = {request["item"]: request for request in REQUEST_SPECS}


def _upsert_demo(collection, key, document, preferred_id=None, unset_fields=(), session=None):
    """Update one marked demo record or insert a new one; never match real data."""
    existing = collection.find_one({"is_demo": True, "demo_key": key}, session=session)
    if existing:
        fields = dict(document)
        fields.pop("_id", None)
        fields["created_at"] = existing.get("created_at", fields.get("created_at"))
        update = {"$set": fields}
        if unset_fields:
            update["$unset"] = {field: "" for field in unset_fields}
        result = collection.update_one(
            {"_id": existing["_id"], "is_demo": True, "demo_key": key},
            update,
            session=session,
        )
        if result.matched_count != 1:
            raise CommandError(f"Demo record {key} changed while seeding; transaction was stopped safely.")
        return existing["_id"], "reused"

    doc = dict(document)
    doc["_id"] = preferred_id or ObjectId()
    collection.insert_one(doc, session=session)
    return doc["_id"], "created"


class Command(BaseCommand):
    help = "Create or safely refresh BorrowBuddy demo users, items and borrowing requests."

    def handle(self, *args, **options):
        try:
            client.admin.command("ping")
        except PyMongoError as exc:
            raise CommandError(f"MongoDB is unavailable ({type(exc).__name__}); no demo records were written.") from exc

        college_docs = {}
        try:
            for college_key, college_name in COLLEGES.items():
                college = colleges_collection.find_one({"name": college_name, "is_active": True}, {"_id": 1})
                if not college:
                    raise CommandError(f"Required active college is missing: {college_name}. No demo records were written.")
                college_docs[college_key] = college

            existing_users = {}
            conflicts = []
            for student in STUDENTS:
                existing = users_collection.find_one({"email": student["email"]})
                existing_users[student["key"]] = existing
                if existing and existing.get("is_demo") is not True:
                    conflicts.append(student["email"])
            if conflicts:
                raise CommandError(
                    "A non-demo account already uses a demo email; no demo records were written: "
                    + ", ".join(conflicts)
                )

            now = datetime.now(timezone.utc)
            user_ids = {}
            counts = {"users": {"created": 0, "reused": 0}, "items": {"created": 0, "reused": 0}, "requests": {"created": 0, "reused": 0}}

            with client.start_session() as session:
                with session.start_transaction():
                    for student in STUDENTS:
                        existing = existing_users[student["key"]]
                        college_id = college_docs[student["college"]]["_id"]
                        fields = {
                            "demo_key": student["key"],
                            "is_demo": True,
                            "full_name": student["name"],
                            "email": student["email"],
                            "mobile": student["mobile"],
                            "college_id": college_id,
                            "password_hash": generate_password_hash(DEMO_PASSWORD),
                            "is_active": True,
                            "role": "student",
                            "updated_at": now,
                        }
                        if existing:
                            fields["created_at"] = existing.get("created_at", now)
                            result = users_collection.update_one(
                                {"_id": existing["_id"], "email": student["email"], "is_demo": True},
                                {"$set": fields},
                                session=session,
                            )
                            if result.matched_count != 1:
                                raise CommandError(f"Demo account {student['email']} changed while seeding; transaction was stopped safely.")
                            user_ids[student["key"]] = existing["_id"]
                            counts["users"]["reused"] += 1
                        else:
                            fields["created_at"] = now
                            try:
                                result = users_collection.insert_one(fields, session=session)
                            except DuplicateKeyError as exc:
                                raise CommandError(
                                    f"A demo email became unavailable during seeding ({student['email']}); no real account was modified."
                                ) from exc
                            user_ids[student["key"]] = result.inserted_id
                            counts["users"]["created"] += 1

                    request_ids = {}
                    for spec in REQUEST_SPECS:
                        existing = borrow_requests_collection.find_one({"is_demo": True, "demo_key": spec["key"]}, {"_id": 1}, session=session)
                        request_ids[spec["key"]] = existing["_id"] if existing else ObjectId()

                    item_ids = {}
                    for index, item in enumerate(ITEMS):
                        linked_request = REQUEST_ITEM_BY_KEY.get(item["key"])
                        fields = {
                            "demo_key": item["key"],
                            "is_demo": True,
                            "name": item["name"],
                            "description": item["description"],
                            "category": item["category"],
                            "condition": item["condition"],
                            "image": "",
                            "owner_id": user_ids[item["owner"]],
                            "college_id": college_docs[next(s["college"] for s in STUDENTS if s["key"] == item["owner"])]["_id"],
                            "lending_price": Decimal128(Decimal(item["price"])),
                            "status": item["status"],
                            "updated_at": now,
                            "created_at": now - timedelta(days=30 - index),
                        }
                        if linked_request and linked_request["status"] in {"approved", "borrowed", "return_requested"}:
                            fields["active_request_id"] = request_ids[linked_request["key"]]
                        unset_fields = () if "active_request_id" in fields else ("active_request_id",)
                        key, result = _upsert_demo(items_collection, item["key"], fields, unset_fields=unset_fields, session=session)
                        item_ids[item["key"]] = key
                        counts["items"][result] += 1

                    for spec in REQUEST_SPECS:
                        item_spec = next(item for item in ITEMS if item["key"] == spec["item"])
                        owner_key = item_spec["owner"]
                        start = now + timedelta(days=spec["start_offset"])
                        expected_return = now + timedelta(days=spec["return_offset"])
                        fields = {
                            "demo_key": spec["key"],
                            "is_demo": True,
                            "borrower_id": user_ids[spec["borrower"]],
                            "item_id": item_ids[spec["item"]],
                            "owner_id": user_ids[owner_key],
                            "requested_start_date": start,
                            "expected_return_date": expected_return,
                            "message": f"Demo request showing the {spec['status'].replace('_', ' ')} workflow state.",
                            "status": spec["status"],
                            "created_at": now + timedelta(days=spec["created_offset"]),
                            "updated_at": now,
                        }
                        for suffix, field_name in (
                            ("approved_offset", "approved_at"),
                            ("rejected_offset", "rejected_at"),
                            ("handed_over_offset", "handed_over_at"),
                            ("return_requested_offset", "return_requested_at"),
                            ("returned_offset", "returned_at"),
                        ):
                            if suffix in spec:
                                fields[field_name] = now + timedelta(days=spec[suffix])
                        key, result = _upsert_demo(
                            borrow_requests_collection,
                            spec["key"],
                            fields,
                            preferred_id=request_ids[spec["key"]],
                            session=session,
                        )
                        if key != request_ids[spec["key"]]:
                            raise CommandError(f"Demo request ID changed unexpectedly for {spec['key']}.")
                        counts["requests"][result] += 1

        except CommandError:
            raise
        except PyMongoError as exc:
            raise CommandError(f"MongoDB seeding stopped ({type(exc).__name__}). Rerun the command to safely complete demo records.") from exc

        self.stdout.write(self.style.SUCCESS("BorrowBuddy demo data seeding completed successfully."))
        self.stdout.write(f"Database: {MONGODB_DATABASE}")
        for label, key in (("Demo users", "users"), ("Demo items", "items"), ("Borrow requests", "requests")):
            self.stdout.write(f"{label}: created={counts[key]['created']}, reused={counts[key]['reused']}")
