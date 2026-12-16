"""Safely review and remove only confirmed BorrowBuddy demo records."""

import hashlib
import json
import struct
from datetime import datetime, timezone
from pathlib import Path

from bson import BSON, ObjectId, json_util
from django.core.management.base import BaseCommand, CommandError
from pymongo.errors import PyMongoError

from accounts.management.commands.seed_demo_data import ITEMS, REQUEST_SPECS, STUDENTS
from config.database import (
    MONGODB_DATABASE,
    activity_logs_collection,
    borrow_requests_collection,
    check_connection,
    colleges_collection,
    db,
    items_collection,
    users_collection,
)


COLLECTIONS = ("users", "colleges", "items", "borrow_requests", "activity_logs")
REFERENCE_COLLECTIONS = {
    "student": "users",
    "item": "items",
    "request": "borrow_requests",
    "college": "colleges",
}
DEFAULT_BACKUP_ROOT = Path(r"D:\BorrowBuddyBackups\BorrowBuddy")


def _known_seed_records():
    return (
        {student["key"]: student for student in STUDENTS},
        {item["key"]: item for item in ITEMS},
        {request["key"]: request for request in REQUEST_SPECS},
    )


def classify_users(documents):
    seed_students, _seed_items, _seed_requests = _known_seed_records()
    exact_seed_identities = {
        (student["email"].lower(), student["name"], student["mobile"]): key
        for key, student in seed_students.items()
    }
    result = {"administrator": [], "confirmed_demo": [], "genuine_student": [], "manual_review": []}
    reasons = {}
    for document in documents:
        identifier = document.get("_id")
        role = document.get("role")
        email = (document.get("email") or "").strip().lower()
        name = (document.get("full_name") or "").strip()
        mobile = document.get("mobile")
        known_key = document.get("demo_key")
        exact_key = exact_seed_identities.get((email, name, mobile))
        if role == "admin":
            category, reason = "administrator", "Administrator account; always protected."
        elif document.get("is_demo") is True:
            # The local Atlas export has six seed accounts with an explicit
            # boolean marker and exact seed identities, but no role field.
            # The administrator branch above always wins, so an admin marker
            # can never turn an administrator into a cleanup candidate.
            category, reason = "confirmed_demo", "Explicit is_demo marker; administrator role is protected."
        elif role == "student" and known_key in seed_students and exact_key == known_key and document.get("is_demo") is not False:
            category, reason = "confirmed_demo", "Known seed key and exact seeded account identity."
        elif role == "student" and exact_key and document.get("is_demo") not in (False,):
            category, reason = "confirmed_demo", "Exact known seeded account identity."
        else:
            suspicious_name = any(token in name.lower().split() for token in ("demo", "test", "dummy"))
            suspicious_email = any(token in email for token in ("demo", "test", "dummy", ".test"))
            has_unrecognized_demo_metadata = (
                "demo_key" in document
                or ("is_demo" in document and document.get("is_demo") not in (False, None))
            )
            if has_unrecognized_demo_metadata:
                category, reason = "manual_review", "Demo metadata does not match a confirmed seed record."
            elif suspicious_name or suspicious_email:
                category, reason = "manual_review", "Name or email looks test-related but lacks confirming seed evidence."
            elif role == "student" and email and name:
                category, reason = "genuine_student", "Student account has no demo marker or suspicious seed evidence."
            else:
                category, reason = "manual_review", "Role or required identity fields are incomplete or unrecognized."
        result[category].append(document)
        reasons[str(identifier)] = reason
    return result, reasons


def _classify_items(documents, demo_user_ids):
    _seed_students, seed_items, _seed_requests = _known_seed_records()
    categories = {"confirmed_demo": [], "genuine": [], "manual_review": []}
    reasons = {}
    for document in documents:
        identifier = document.get("_id")
        key = document.get("demo_key")
        expected = seed_items.get(key)
        exact_seed = bool(
            expected
            and document.get("owner_id") in demo_user_ids
            and all(document.get(field) == expected.get(field) for field in ("name", "category", "description", "condition"))
        )
        if document.get("is_demo") is True:
            category, reason = "confirmed_demo", "Explicit is_demo marker."
        elif expected and exact_seed and document.get("is_demo") is not False:
            category, reason = "confirmed_demo", "Known seed key, item content, and demo owner match."
        elif key or document.get("is_demo") not in (None, False) or document.get("owner_id") in demo_user_ids:
            category, reason = "manual_review", "Possible demo relationship lacks enough confirming evidence."
        else:
            category, reason = "genuine", "No demo marker or unresolved demo-owner reference."
        categories[category].append(document)
        reasons[str(identifier)] = reason
    return categories, reasons


def _classify_requests(documents, demo_user_ids, demo_item_ids, users_by_key, items_by_key):
    _seed_students, _seed_items, seed_requests = _known_seed_records()
    categories = {"confirmed_demo": [], "genuine": [], "manual_review": []}
    reasons = {}
    for document in documents:
        identifier = document.get("_id")
        key = document.get("demo_key")
        spec = seed_requests.get(key)
        expected_item = items_by_key.get(spec["item"]) if spec else None
        expected_borrower = users_by_key.get(spec["borrower"]) if spec else None
        exact_seed = bool(
            spec and expected_item and expected_borrower
            and document.get("item_id") == expected_item.get("_id")
            and document.get("borrower_id") == expected_borrower.get("_id")
            and document.get("owner_id") == expected_item.get("owner_id")
            and document.get("status") == spec.get("status")
        )
        if document.get("is_demo") is True:
            category, reason = "confirmed_demo", "Explicit is_demo marker."
        elif spec and exact_seed and document.get("is_demo") is not False:
            category, reason = "confirmed_demo", "Known seed key and expected user/item/status references match."
        elif key or document.get("is_demo") not in (None, False):
            category, reason = "manual_review", "Request demo metadata does not match a confirmed seed request."
        elif (
            document.get("borrower_id") in demo_user_ids
            or document.get("owner_id") in demo_user_ids
            or document.get("item_id") in demo_item_ids
        ):
            category, reason = "manual_review", "Request references a demo account or item but is not marked as demo."
        else:
            category, reason = "genuine", "No demo marker or demo reference."
        categories[category].append(document)
        reasons[str(identifier)] = reason
    return categories, reasons


def _classify_activity(documents, demo_user_ids, demo_item_ids, demo_request_ids, demo_college_ids):
    demo_targets = {
        "student": demo_user_ids,
        "item": demo_item_ids,
        "request": demo_request_ids,
        "college": demo_college_ids,
    }
    categories = {"confirmed_demo": [], "genuine": [], "manual_review": []}
    reasons = {}
    for document in documents:
        identifier = document.get("_id")
        reference_ids = demo_targets.get(document.get("reference_type"), set())
        if document.get("is_demo") is True:
            category, reason = "confirmed_demo", "Explicit is_demo marker."
        elif "demo_key" in document or ("is_demo" in document and document.get("is_demo") not in (False, None)):
            category, reason = "manual_review", "Activity log contains unrecognized demo metadata."
        elif document.get("actor_id") in demo_user_ids:
            category, reason = "confirmed_demo", "Log actor is a confirmed demo account."
        elif document.get("reference_id") in reference_ids:
            category, reason = "manual_review", "Log references a demo record but its actor is not a confirmed demo account."
        else:
            category, reason = "genuine", "No demo marker, actor, or reference."
        categories[category].append(document)
        reasons[str(identifier)] = reason
    return categories, reasons


def build_plan(snapshot):
    users = snapshot["users"]
    colleges = snapshot["colleges"]
    items = snapshot["items"]
    requests = snapshot["borrow_requests"]
    activity = snapshot["activity_logs"]
    user_classes, user_reasons = classify_users(users)
    demo_users = {doc["_id"] for doc in user_classes["confirmed_demo"]}
    demo_items_by_class, item_reasons = _classify_items(items, demo_users)
    demo_items = {doc["_id"] for doc in demo_items_by_class["confirmed_demo"]}
    seed_user_by_key = {doc.get("demo_key"): doc for doc in user_classes["confirmed_demo"] if doc.get("demo_key")}
    seed_item_by_key = {doc.get("demo_key"): doc for doc in demo_items_by_class["confirmed_demo"] if doc.get("demo_key")}
    request_classes, request_reasons = _classify_requests(
        requests, demo_users, demo_items, seed_user_by_key, seed_item_by_key,
    )
    demo_requests = {doc["_id"] for doc in request_classes["confirmed_demo"]}
    demo_colleges = set()
    college_review = [
        doc for doc in colleges
        if not isinstance(doc.get("_id"), ObjectId)
        or not isinstance(doc.get("name"), str)
        or not doc.get("name", "").strip()
        or ("is_demo" in doc and doc.get("is_demo") is True)
    ]
    activity_classes, activity_reasons = _classify_activity(
        activity, demo_users, demo_items, demo_requests, demo_colleges,
    )

    ids = {
        "users": {doc.get("_id") for doc in users if isinstance(doc.get("_id"), ObjectId)},
        "colleges": {doc.get("_id") for doc in colleges if isinstance(doc.get("_id"), ObjectId)},
        "items": {doc.get("_id") for doc in items if isinstance(doc.get("_id"), ObjectId)},
        "borrow_requests": {doc.get("_id") for doc in requests if isinstance(doc.get("_id"), ObjectId)},
    }
    deleting = {
        "users": demo_users,
        "colleges": set(),
        "items": demo_items,
        "borrow_requests": demo_requests,
        "activity_logs": {doc["_id"] for doc in activity_classes["confirmed_demo"]},
    }
    blockers = []
    unresolved = {"user_college": 0, "item_owner": 0, "item_college": 0, "request_borrower": 0,
                  "request_owner": 0, "request_item": 0, "log_actor": 0, "log_target": 0}
    for doc in users:
        college_id = doc.get("college_id")
        if college_id is not None and college_id not in ids["colleges"]:
            unresolved["user_college"] += 1
    for doc in items:
        if doc.get("owner_id") not in ids["users"]:
            unresolved["item_owner"] += 1
        if doc.get("college_id") not in ids["colleges"]:
            unresolved["item_college"] += 1
        if doc.get("_id") not in deleting["items"] and doc.get("owner_id") in deleting["users"]:
            blockers.append("An unclassified item references a confirmed demo account.")
    for doc in requests:
        if doc.get("borrower_id") not in ids["users"]:
            unresolved["request_borrower"] += 1
        if doc.get("owner_id") not in ids["users"]:
            unresolved["request_owner"] += 1
        if doc.get("item_id") not in ids["items"]:
            unresolved["request_item"] += 1
        if doc.get("_id") not in deleting["borrow_requests"] and (
            doc.get("borrower_id") in deleting["users"]
            or doc.get("owner_id") in deleting["users"]
            or doc.get("item_id") in deleting["items"]
        ):
            blockers.append("An unclassified borrowing request references a confirmed demo account or item.")
    for doc in activity:
        actor_id = doc.get("actor_id")
        if actor_id is not None and actor_id not in ids["users"]:
            unresolved["log_actor"] += 1
        target_collection = REFERENCE_COLLECTIONS.get(doc.get("reference_type"))
        if target_collection and doc.get("reference_id") not in ids[target_collection]:
            unresolved["log_target"] += 1
        if doc.get("_id") not in deleting["activity_logs"]:
            if actor_id in deleting["users"]:
                blockers.append("A retained activity log references a confirmed demo account as its actor.")
            elif target_collection and doc.get("reference_id") in deleting[target_collection]:
                blockers.append("A retained activity log references a record proposed for deletion.")
    for kind, count in unresolved.items():
        if count:
            blockers.append(f"Unresolved references found: {kind}={count}.")
    if college_review:
        blockers.append("One or more college records need manual verification; colleges will not be deleted.")

    all_classes = {
        "users": user_classes,
        "items": demo_items_by_class,
        "borrow_requests": request_classes,
        "activity_logs": activity_classes,
    }
    reasons = {"users": user_reasons, "items": item_reasons,
               "borrow_requests": request_reasons, "activity_logs": activity_reasons}
    admin_snapshot = [
        {
            "_id": doc.get("_id"),
            "role": doc.get("role"),
            "is_active": doc.get("is_active"),
            "password_hash_digest": hashlib.sha256(str(doc.get("password_hash", "")).encode()).hexdigest(),
            "document_digest": hashlib.sha256(BSON.encode(doc)).hexdigest(),
        }
        for doc in user_classes["administrator"]
    ]
    document_digests = {}
    for collection_name, documents in snapshot.items():
        digest = hashlib.sha256()
        for doc in sorted(documents, key=lambda value: str(value.get("_id"))):
            digest.update(BSON.encode(doc))
        document_digests[collection_name] = digest.hexdigest()
    plan_material = {
        "counts": {name: len(snapshot[name]) for name in COLLECTIONS},
        "document_digests": document_digests,
        "deleting": {name: sorted(str(value) for value in values) for name, values in deleting.items()},
        "admin_snapshot": [
            {**entry, "_id": str(entry["_id"])} for entry in admin_snapshot
        ],
        "blockers": sorted(set(blockers)),
    }
    plan_id = hashlib.sha256(json.dumps(plan_material, sort_keys=True).encode()).hexdigest()[:16]
    return {
        "counts": {name: len(snapshot[name]) for name in COLLECTIONS},
        "classes": all_classes,
        "reasons": reasons,
        "deleting": deleting,
        "admin_snapshot": admin_snapshot,
        "college_review": college_review,
        "unresolved": unresolved,
        "blockers": sorted(set(blockers)),
        "plan_id": plan_id,
        "document_digests": document_digests,
    }


def snapshot_database():
    return {name: list(db[name].find({})) for name in COLLECTIONS}


def _sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _iter_bson_file(path):
    with Path(path).open("rb") as stream:
        while True:
            prefix = stream.read(4)
            if not prefix:
                return
            if len(prefix) != 4:
                raise ValueError("Truncated BSON length header.")
            length = struct.unpack("<i", prefix)[0]
            if length < 5:
                raise ValueError("Invalid BSON document length.")
            remainder = stream.read(length - 4)
            if len(remainder) != length - 4:
                raise ValueError("Truncated BSON document.")
            yield BSON(prefix + remainder).decode()


def create_verified_backup(backup_root):
    root = Path(backup_root)
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = root / f"{MONGODB_DATABASE}-{stamp}"
    target.mkdir(exist_ok=False)
    collection_names = sorted(db.list_collection_names())
    metadata = {
        "database": MONGODB_DATABASE,
        "created_at": datetime.now(timezone.utc),
        "collections": [],
    }
    manifest = {"database": MONGODB_DATABASE, "collections": {}, "metadata_sha256": None}
    try:
        collection_info = {
            row["name"]: row
            for row in db.list_collections()
            if row["name"] in collection_names
        }
        for index, name in enumerate(collection_names):
            collection = db[name]
            expected_count = collection.count_documents({})
            file_name = f"collection-{index:03d}.bson"
            file_path = target / file_name
            count = 0
            file_digest = hashlib.sha256()
            with file_path.open("xb") as stream:
                for document in collection.find({}).batch_size(500):
                    encoded = BSON.encode(document)
                    stream.write(encoded)
                    file_digest.update(encoded)
                    count += 1
                stream.flush()
                import os
                os.fsync(stream.fileno())
            final_count = collection.count_documents({})
            if count != expected_count or count != final_count:
                raise RuntimeError(f"Collection {name} changed during backup; retry after writes stop.")
            indexes = list(collection.list_indexes())
            metadata["collections"].append({
                "name": name,
                "file": file_name,
                "document_count": count,
                "options": collection_info.get(name, {}).get("options", {}),
                "indexes": indexes,
            })
            manifest["collections"][name] = {
                "file": file_name,
                "document_count": count,
                "sha256": file_digest.hexdigest(),
                "index_count": len(indexes),
            }
        metadata_path = target / "metadata.json"
        metadata_bytes = json_util.dumps(metadata, indent=2).encode("utf-8")
        with metadata_path.open("xb") as stream:
            stream.write(metadata_bytes)
            stream.flush()
            import os
            os.fsync(stream.fileno())
        manifest["metadata_sha256"] = hashlib.sha256(metadata_bytes).hexdigest()
        manifest["verified_at"] = datetime.now(timezone.utc)
        manifest_path = target / "manifest.json"
        manifest_bytes = json_util.dumps(manifest, indent=2).encode("utf-8")
        with manifest_path.open("xb") as stream:
            stream.write(manifest_bytes)
            stream.flush()
            import os
            os.fsync(stream.fileno())
        verify_backup(target)
        return target, manifest
    except Exception:
        # Keep the incomplete archive for diagnosis; caller blocks cleanup.
        raise


def verify_backup(path):
    target = Path(path)
    manifest = json_util.loads((target / "manifest.json").read_text(encoding="utf-8"))
    metadata_bytes = (target / "metadata.json").read_bytes()
    if hashlib.sha256(metadata_bytes).hexdigest() != manifest.get("metadata_sha256"):
        raise ValueError("Backup metadata checksum failed.")
    metadata = json_util.loads(metadata_bytes.decode("utf-8"))
    metadata_by_name = {entry["name"]: entry for entry in metadata.get("collections", [])}
    if set(metadata_by_name) != set(manifest.get("collections", {})):
        raise ValueError("Backup collection manifest does not match metadata.")
    verified_counts = {}
    for name, entry in manifest["collections"].items():
        file_path = target / entry["file"]
        if _sha256_file(file_path) != entry["sha256"]:
            raise ValueError(f"Backup checksum failed for collection {name}.")
        count = sum(1 for _document in _iter_bson_file(file_path))
        if count != entry["document_count"] or count != metadata_by_name[name]["document_count"]:
            raise ValueError(f"Backup document count verification failed for collection {name}.")
        if len(metadata_by_name[name].get("indexes", [])) != entry["index_count"]:
            raise ValueError(f"Backup index metadata verification failed for collection {name}.")
        verified_counts[name] = count
    return verified_counts


def _deletion_filter(collection_name, document):
    query = {"_id": document["_id"]}
    if document.get("is_demo") is True:
        query["is_demo"] = True
    elif document.get("demo_key"):
        query["demo_key"] = document["demo_key"]
    elif collection_name == "users":
        query.update({"role": "student", "email": document.get("email"),
                      "full_name": document.get("full_name"), "mobile": document.get("mobile")})
    elif collection_name == "activity_logs":
        query.update({"actor_id": document.get("actor_id"), "reference_type": document.get("reference_type"),
                      "reference_id": document.get("reference_id")})
    else:
        raise CommandError(f"No safe deletion guard exists for a confirmed {collection_name} record.")
    if collection_name == "users":
        query["role"] = {"$ne": "admin"}
    return query


class Command(BaseCommand):
    help = "Review and safely remove confirmed demo records; dry-run is the default."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Show the cleanup plan and create a verified backup; this is the default.")
        parser.add_argument("--confirm", action="store_true", help="Delete confirmed demo records after backup and verification.")
        parser.add_argument("--plan-id", default=None, help="Plan ID printed by the reviewed dry run; required with --confirm.")
        parser.add_argument("--backup-root", default=str(DEFAULT_BACKUP_ROOT), help="Directory for the BSON backup outside the project.")

    def handle(self, *args, **options):
        if options["dry_run"] and options["confirm"]:
            raise CommandError("Choose --dry-run or --confirm, not both.")
        if options["confirm"] and not options["plan_id"]:
            raise CommandError("--confirm requires --plan-id copied from the reviewed dry-run report.")
        try:
            check_connection()
            snapshot = snapshot_database()
        except PyMongoError as exc:
            raise CommandError(f"Local MongoDB inspection failed ({type(exc).__name__}); no cleanup was performed.") from None

        plan = build_plan(snapshot)
        if not options["confirm"]:
            backup_path, manifest = create_verified_backup(options["backup_root"])
            counts = verify_backup(backup_path)
            expected = {name: plan["counts"][name] for name in COLLECTIONS}
            if any(counts.get(name, 0) != count for name, count in expected.items()):
                raise CommandError("Verified backup counts do not match the cleanup snapshot; no records were deleted.")
            self._print_report(plan, options["backup_root"], backup_path=backup_path, backup_verified=True)
            self.stdout.write("Backup collections: " + ", ".join(f"{name}={count}" for name, count in sorted(counts.items())))
            if plan["blockers"]:
                raise CommandError("The plan has unresolved references or college records requiring review; no records were deleted.")
            self.stdout.write(f'After reviewing this report, run: python manage.py cleanup_demo_data --confirm --plan-id {plan["plan_id"]} --backup-root "{options["backup_root"]}"')
            self.stdout.write("Dry run complete. No database records were changed.")
            return

        self._print_report(plan, options["backup_root"])
        if plan["blockers"]:
            raise CommandError("The plan has unresolved references or college records requiring review; no records were deleted.")
        if options["plan_id"] != plan["plan_id"]:
            raise CommandError(f"Plan changed since review (current plan ID: {plan['plan_id']}); no records were deleted. Run a new dry run.")

        backup_path, _manifest = create_verified_backup(options["backup_root"])
        backup_counts = verify_backup(backup_path)
        for name in COLLECTIONS:
            if backup_counts.get(name, 0) != plan["counts"][name]:
                raise CommandError(f"Backup verification count changed for {name}; no records were deleted.")
        deleted = {name: 0 for name in COLLECTIONS}
        try:
            for name in ("activity_logs", "borrow_requests", "items", "users"):
                collection = db[name]
                for document in plan["deleting"][name]:
                    result = collection.delete_one(_deletion_filter(name, document))
                    if result.deleted_count != 1:
                        raise RuntimeError(f"A planned {name} record changed before deletion.")
                    deleted[name] += 1
        except Exception as exc:
            self.stderr.write(self.style.ERROR("Cleanup stopped after a partial deletion."))
            self.stderr.write(f"Verified pre-cleanup backup: {backup_path}")
            self.stderr.write("Resume by running a new dry run and reviewing the new plan before confirming again.")
            raise CommandError(f"Cleanup stopped ({type(exc).__name__}); restore from the verified BSON backup if needed.") from None

        self._verify_admins(plan["admin_snapshot"])
        after_counts = {name: db[name].count_documents({}) for name in COLLECTIONS}
        self.stdout.write(self.style.SUCCESS("Demo cleanup completed."))
        for name in COLLECTIONS:
            self.stdout.write(f"{name}: deleted={deleted[name]}, remaining={after_counts[name]}")
        self.stdout.write(f"Administrator records verified unchanged: {len(plan['admin_snapshot'])}")
        self.stdout.write(f"Verified pre-cleanup backup: {backup_path}")

    def _print_report(self, plan, backup_root, backup_path=None, backup_verified=False):
        self.stdout.write(self.style.MIGRATE_HEADING(f"Local demo-data cleanup plan — {MONGODB_DATABASE}"))
        for name in COLLECTIONS:
            delete_count = len(plan["deleting"].get(name, ()))
            self.stdout.write(f"{name}: total={plan['counts'][name]}, proposed_delete={delete_count}, retained={plan['counts'][name] - delete_count}")
        admins = plan["classes"]["users"]["administrator"]
        demos = plan["classes"]["users"]["confirmed_demo"]
        genuine = plan["classes"]["users"]["genuine_student"]
        review = plan["classes"]["users"]["manual_review"]
        self.stdout.write(f"Administrator accounts: {len(admins)}")
        if len(admins) > 1:
            self.stdout.write("  Multiple administrators found; all require manual review and all will be preserved.")
        for admin in admins:
            self.stdout.write(f"  protected admin _id={admin.get('_id')}")
        self.stdout.write(f"Confirmed demo students: {len(demos)}; genuine students: {len(genuine)}; manual review: {len(review)}")
        for account in review:
            reason = plan["reasons"]["users"].get(str(account.get("_id")), "Review required.")
            self.stdout.write(f"  account requiring review _id={account.get('_id')}: {reason}")
        item_classes = plan["classes"]["items"]
        request_classes = plan["classes"]["borrow_requests"]
        log_classes = plan["classes"]["activity_logs"]
        self.stdout.write(f"Demo items identified: {len(item_classes['confirmed_demo'])}; item records for review: {len(item_classes['manual_review'])}")
        self.stdout.write(f"Demo requests identified: {len(request_classes['confirmed_demo'])}; request records for review: {len(request_classes['manual_review'])}")
        self.stdout.write(f"Demo activity logs identified: {len(log_classes['confirmed_demo'])}; log records for review: {len(log_classes['manual_review'])}")
        self.stdout.write(f"Colleges preserved: {plan['counts']['colleges']}; colleges requiring verification: {len(plan['college_review'])}")
        for college in plan["college_review"]:
            self.stdout.write(f"  college requiring review _id={college.get('_id')}")
        self.stdout.write("Unresolved reference counts: " + ", ".join(f"{key}={value}" for key, value in plan["unresolved"].items()))
        self.stdout.write(f"Backup location: {backup_path or backup_root}")
        self.stdout.write(f"Backup verification: {'verified' if backup_verified else 'not yet created'}")
        self.stdout.write(f"Plan ID: {plan['plan_id']}")
        for blocker in plan["blockers"]:
            self.stderr.write(self.style.ERROR(f"BLOCKED: {blocker}"))

    def _verify_admins(self, expected):
        actual_docs = list(users_collection.find({"role": "admin"}))
        actual = {
            doc["_id"]: {
                "_id": doc.get("_id"), "role": doc.get("role"), "is_active": doc.get("is_active"),
                "password_hash_digest": hashlib.sha256(str(doc.get("password_hash", "")).encode()).hexdigest(),
                "document_digest": hashlib.sha256(BSON.encode(doc)).hexdigest(),
            }
            for doc in actual_docs
        }
        expected_by_id = {doc["_id"]: doc for doc in expected}
        if actual != expected_by_id:
            raise CommandError("Administrator verification failed. Stop using the cleaned database and restore the verified backup.")

