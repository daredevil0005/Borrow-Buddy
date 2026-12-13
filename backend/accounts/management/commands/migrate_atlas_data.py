"""Copy BorrowBuddy MongoDB documents from a remote source into local MongoDB.

The source is read-only from this command. Destination writes are insert-only;
identical records make reruns safe, while conflicting records stop preflight.
"""

import hashlib
import ipaddress
import os
import shutil
import socket
from pathlib import Path, PurePosixPath

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from pymongo import MongoClient
from pymongo.errors import PyMongoError
from pymongo.uri_parser import parse_uri

from config.database import MONGODB_DATABASE, check_connection, db as local_db


COLLECTION_NAMES = ("users", "colleges", "items", "borrow_requests", "activity_logs")
SOURCE_URI_ENV_DEFAULT = "BORROWBUDDY_MIGRATION_SOURCE_URI"
SOURCE_DATABASE_ENV = "BORROWBUDDY_MIGRATION_SOURCE_DATABASE"
SOURCE_MEDIA_ENV = "BORROWBUDDY_MIGRATION_SOURCE_MEDIA"
ACTIVE_REQUEST_STATES = {"pending", "approved", "borrowed", "return_requested"}


class MigrationPreflightError(Exception):
    pass


def validate_remote_source_uri(uri):
    """Reject local endpoints so the source can never be the configured target."""
    if not uri:
        raise MigrationPreflightError("The Atlas source URI environment variable is empty or missing.")
    try:
        parsed = parse_uri(uri)
    except Exception:
        raise MigrationPreflightError("The Atlas source URI is not a valid MongoDB connection string.") from None

    nodes = parsed.get("nodelist") or []
    if not nodes:
        raise MigrationPreflightError("The Atlas source URI does not contain a remote MongoDB host.")
    for host, _port in nodes:
        normalized = host.strip("[]").lower()
        if normalized in {"localhost", "127.0.0.1", "::1"}:
            raise MigrationPreflightError("The Atlas source must be remote; local MongoDB is reserved as the destination.")
        try:
            addresses = {result[4][0] for result in socket.getaddrinfo(normalized, None)}
        except OSError:
            # MongoClient will produce a connection error. Never include the URI/host in output.
            continue
        if any(ipaddress.ip_address(address).is_loopback for address in addresses):
            raise MigrationPreflightError("The Atlas source resolves to a local loopback address; refusing ambiguous direction.")
    return parsed


def safe_media_path(root, relative_name):
    """Resolve a Django storage name beneath a media root, rejecting traversal."""
    if not isinstance(relative_name, str) or not relative_name or "\\" in relative_name or "\x00" in relative_name:
        raise MigrationPreflightError("An item has an invalid image path; no files or database records were changed.")
    relative = PurePosixPath(relative_name)
    if relative.is_absolute() or any(part in {"", ".", ".."} or ":" in part for part in relative.parts):
        raise MigrationPreflightError("An item image path escapes the media directory; migration was stopped.")
    root_path = Path(root).resolve()
    resolved = root_path.joinpath(*relative.parts).resolve()
    if not resolved.is_relative_to(root_path):
        raise MigrationPreflightError("An item image path escapes the media directory; migration was stopped.")
    return resolved


def file_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def document_id_map(documents):
    return {document["_id"]: document for document in documents}


def reference_errors(source_docs, destination_docs):
    """Check the application's typed ObjectId relationships before and after copy."""
    all_docs = {
        name: {**document_id_map(destination_docs[name]), **document_id_map(source_docs[name])}
        for name in COLLECTION_NAMES
    }
    errors = []

    def exists(collection, value, optional=False):
        if value is None:
            return optional
        try:
            return value in all_docs[collection]
        except TypeError:
            return False

    for user in source_docs["users"]:
        if user.get("role") != "admin" and not exists("colleges", user.get("college_id")):
            errors.append("users contains a student with a missing college reference")
            break
    for item in source_docs["items"]:
        if not exists("users", item.get("owner_id")) or not exists("colleges", item.get("college_id")):
            errors.append("items contains a missing owner or college reference")
            break
    for request in source_docs["borrow_requests"]:
        if not all((
            exists("users", request.get("borrower_id")),
            exists("users", request.get("owner_id")),
            exists("items", request.get("item_id")),
        )):
            errors.append("borrow_requests contains a missing borrower, owner, or item reference")
            break
    for log in source_docs["activity_logs"]:
        if not exists("users", log.get("actor_id"), optional=True):
            errors.append("activity_logs contains a missing actor reference")
            break
    return errors


def image_plan(source_items, source_media, destination_media):
    plans = []
    missing = []
    conflicts = []
    for item in source_items:
        image_name = item.get("image")
        if not image_name:
            continue
        source_path = safe_media_path(source_media, image_name)
        destination_path = safe_media_path(destination_media, image_name)
        if not source_path.is_file():
            missing.append(image_name)
            continue
        source_hash = file_sha256(source_path)
        if destination_path.exists():
            if not destination_path.is_file() or file_sha256(destination_path) != source_hash:
                conflicts.append(image_name)
                continue
            plans.append((image_name, source_path, destination_path, source_hash, False))
        else:
            plans.append((image_name, source_path, destination_path, source_hash, True))
    return plans, missing, conflicts


def perform_copy(plan):
    """Create a file without replacing any existing path; clean a failed partial copy."""
    name, source_path, destination_path, expected_hash, needs_copy = plan
    if not needs_copy:
        return False
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    created = False
    try:
        with source_path.open("rb") as source, destination_path.open("xb") as destination:
            created = True
            shutil.copyfileobj(source, destination)
            destination.flush()
            os.fsync(destination.fileno())
        if file_sha256(destination_path) != expected_hash:
            destination_path.unlink(missing_ok=True)
            raise OSError(f"Image verification failed for {name}.")
    except FileExistsError:
        if destination_path.is_file() and file_sha256(destination_path) == expected_hash:
            return False
        raise MigrationPreflightError(f"Image destination changed during migration ({name}); rerun preflight.") from None
    except Exception:
        if created:
            destination_path.unlink(missing_ok=True)
        raise
    return True


class Command(BaseCommand):
    help = "Dry-run by default; copy BorrowBuddy MongoDB records from an Atlas source to local MongoDB."

    def add_arguments(self, parser):
        parser.add_argument("--source-uri-env", default=SOURCE_URI_ENV_DEFAULT,
                            help="Environment variable containing the remote source URI (value is never printed).")
        parser.add_argument("--source-database", default=None,
                            help="Source database name; defaults to BORROWBUDDY_MIGRATION_SOURCE_DATABASE or MONGODB_DATABASE.")
        parser.add_argument("--source-media", default=None,
                            help="Source media directory; defaults to BORROWBUDDY_MIGRATION_SOURCE_MEDIA or MEDIA_ROOT.")
        parser.add_argument("--dry-run", action="store_true", help="Explicitly request a no-write preflight (the default).")
        parser.add_argument("--confirm-local-write", action="store_true",
                            help="Required to copy media and insert missing documents into local MongoDB.")

    def handle(self, *args, **options):
        if options["dry_run"] and options["confirm_local_write"]:
            raise CommandError("Choose either --dry-run or --confirm-local-write, not both.")

        source_uri = os.getenv(options["source_uri_env"], "").strip()
        source_database = (
            options["source_database"]
            or os.getenv(SOURCE_DATABASE_ENV, "").strip()
            or MONGODB_DATABASE
        )
        source_media = Path(
            options["source_media"]
            or os.getenv(SOURCE_MEDIA_ENV, "").strip()
            or settings.MEDIA_ROOT
        )
        destination_media = Path(settings.MEDIA_ROOT)
        if not source_database:
            raise CommandError("Set --source-database or MONGODB_DATABASE; no migration was started.")

        try:
            validate_remote_source_uri(source_uri)
            check_connection()
        except MigrationPreflightError as exc:
            raise CommandError(str(exc)) from exc
        except Exception as exc:
            if isinstance(exc, CommandError):
                raise
            raise CommandError("Could not verify the local MongoDB destination. No migration was started.") from exc

        source_client = None
        try:
            source_client = MongoClient(source_uri, serverSelectionTimeoutMS=5000, connectTimeoutMS=5000)
            source_client.admin.command("ping")
            source_db = source_client[source_database]
            source_docs = {name: list(source_db[name].find({})) for name in COLLECTION_NAMES}
            destination_docs = {name: list(local_db[name].find({})) for name in COLLECTION_NAMES}
        except PyMongoError as exc:
            raise CommandError(
                "Could not read the remote source or local destination. Verify connectivity and the source read permission; no migration writes were started."
            ) from exc
        finally:
            if source_client is not None:
                source_client.close()

        self.stdout.write(f"Source database: {source_database}; local destination database: {MONGODB_DATABASE}.")
        try:
            report = self._preflight(source_docs, destination_docs, source_media, destination_media)
        except (MigrationPreflightError, OSError) as exc:
            raise CommandError(f"Migration preflight failed before any writes: {exc}") from None
        self._print_report(report, dry_run=not options["confirm_local_write"])
        if report["blocking"]:
            raise CommandError("Preflight found conflicts or missing references/files. No database or media writes were made.")
        if not options["confirm_local_write"]:
            self.stdout.write(self.style.WARNING(
                "Dry run only: nothing was copied. Review this summary, then rerun with --confirm-local-write to apply."
            ))
            return

        self._apply(report, source_docs)

    def _preflight(self, source_docs, destination_docs, source_media, destination_media):
        report = {"collections": {}, "blocking": [], "image_plan": [], "images_missing": [], "image_conflicts": []}
        for name in COLLECTION_NAMES:
            src = document_id_map(source_docs[name])
            dst = document_id_map(destination_docs[name])
            identical = 0
            conflicts = []
            to_insert = []
            for identifier, document in src.items():
                existing = dst.get(identifier)
                if existing is None:
                    to_insert.append(document)
                elif existing == document:
                    identical += 1
                else:
                    conflicts.append(identifier)
            report["collections"][name] = {
                "source": len(src), "local_before": len(dst), "insert": len(to_insert),
                "identical": identical, "conflicts": len(conflicts), "conflict_ids": conflicts, "documents": to_insert,
            }
            if conflicts:
                report["blocking"].append(f"{name}: {len(conflicts)} differing document(s) share source _id values")

        for name, unique_field in (("users", "email"), ("colleges", "name")):
            local_keys = {
                doc.get(unique_field): doc.get("_id")
                for doc in destination_docs[name]
                if doc.get(unique_field) is not None
            }
            source_keys = {}
            source_duplicates = set()
            for doc in source_docs[name]:
                key = doc.get(unique_field)
                if key is None:
                    continue
                if key in source_keys and source_keys[key] != doc.get("_id"):
                    source_duplicates.add(key)
                source_keys[key] = doc.get("_id")
            collisions = sum(
                1 for doc in source_docs[name]
                if doc.get(unique_field) in local_keys and local_keys[doc.get(unique_field)] != doc.get("_id")
            )
            if collisions:
                report["blocking"].append(f"{name}: {collisions} conflicting unique {unique_field} value(s)")
            if source_duplicates:
                report["blocking"].append(f"{name}: duplicate source {unique_field} values exist under different _id values")

        ref_errors = reference_errors(source_docs, destination_docs)
        report["blocking"].extend(ref_errors)
        if not any(doc.get("role") == "admin" for doc in source_docs["users"]):
            report["blocking"].append("users: no administrator account exists in the source data")

        plans, missing, image_conflicts = image_plan(source_docs["items"], source_media, destination_media)
        report["image_plan"] = plans
        report["images_missing"] = missing
        report["image_conflicts"] = image_conflicts
        if missing:
            report["blocking"].append(f"items: {len(missing)} referenced image file(s) are missing from the source media directory")
        if image_conflicts:
            report["blocking"].append(f"items: {len(image_conflicts)} destination image file(s) differ from their source")
        report["admins"] = sum(1 for doc in source_docs["users"] if doc.get("role") == "admin")
        return report

    def _print_report(self, report, dry_run):
        mode = "DRY RUN" if dry_run else "APPLY PREFLIGHT"
        self.stdout.write(self.style.MIGRATE_HEADING(f"BorrowBuddy Atlas-to-local migration — {mode}"))
        for name in COLLECTION_NAMES:
            row = report["collections"][name]
            self.stdout.write(
                f"{name}: source={row['source']}, local_before={row['local_before']}, "
                f"to_insert={row['insert']}, identical_skip={row['identical']}, conflicts={row['conflicts']}"
            )
        copies = sum(1 for plan in report["image_plan"] if plan[4])
        identical = len(report["image_plan"]) - copies
        self.stdout.write(f"Item images: to_copy={copies}, already_identical={identical}, missing={len(report['images_missing'])}, conflicting={len(report['image_conflicts'])}")
        self.stdout.write(f"Source administrator accounts: {report['admins']}; password hashes are not displayed.")
        for issue in report["blocking"]:
            self.stderr.write(self.style.ERROR(f"BLOCKED: {issue}"))
        for name in COLLECTION_NAMES:
            identifiers = report["collections"][name]["conflict_ids"]
            if identifiers:
                sample = ", ".join(str(identifier) for identifier in identifiers[:20])
                suffix = f" (and {len(identifiers) - 20} more)" if len(identifiers) > 20 else ""
                self.stderr.write(self.style.ERROR(f"{name} conflicting _id values: {sample}{suffix}"))
        for image_name in (report["images_missing"] + report["image_conflicts"])[:20]:
            self.stderr.write(self.style.ERROR(f"Item image requires attention: {image_name}"))
        image_issue_count = len(report["images_missing"]) + len(report["image_conflicts"])
        if image_issue_count > 20:
            self.stderr.write(self.style.ERROR(f"Additional item image issues not displayed: {image_issue_count - 20}"))

    def _apply(self, report, source_docs):
        inserted = {name: 0 for name in COLLECTION_NAMES}
        copied = 0
        try:
            for plan in report["image_plan"]:
                copied += int(perform_copy(plan))
            for name in COLLECTION_NAMES:
                collection = local_db[name]
                for document in report["collections"][name]["documents"]:
                    # Insert-only: a concurrent record is never replaced or updated.
                    collection.insert_one(document)
                    inserted[name] += 1
            self._verify(source_docs, report)
        except Exception as exc:
            self.stderr.write(self.style.ERROR("MIGRATION INCOMPLETE: no Atlas records were modified."))
            self.stderr.write("Some local image files or documents may already have been copied.")
            self.stderr.write("Recovery: rerun the same command with --confirm-local-write. Identical copies are skipped; differing records block before further writes.")
            self.stderr.write("Progress before failure: " + ", ".join(f"{name} inserted={count}" for name, count in inserted.items()) + f"; images copied={copied}.")
            raise CommandError("Migration stopped; use the recovery instructions above after resolving the reported error.") from exc

        self.stdout.write(self.style.SUCCESS("Migration completed and verification passed."))
        for name in COLLECTION_NAMES:
            row = report["collections"][name]
            local_after = local_db[name].count_documents({})
            self.stdout.write(
                f"{name}: source={row['source']}, local_after={local_after}, inserted={inserted[name]}, "
                f"identical_skipped={row['identical']}, verified={row['source']}"
            )
        self.stdout.write(f"Item images copied={copied}; available and hash-verified={len(report['image_plan'])}.")
        self.stdout.write(f"Administrator accounts role/hash verified={report['admins']}; credentials were not displayed.")

    def _verify(self, source_docs, report):
        copied_docs = {name: list(local_db[name].find({})) for name in COLLECTION_NAMES}
        for name in COLLECTION_NAMES:
            dest = document_id_map(copied_docs[name])
            for source_doc in source_docs[name]:
                if dest.get(source_doc["_id"]) != source_doc:
                    raise RuntimeError(f"Document verification failed in {name}.")
        if reference_errors(source_docs, copied_docs):
            raise RuntimeError("One or more required document references could not be verified.")
        for user in source_docs["users"]:
            if user.get("role") == "admin":
                migrated = local_db["users"].find_one({"_id": user["_id"]}, {"role": 1, "password_hash": 1})
                if not migrated or migrated.get("role") != user.get("role") or migrated.get("password_hash") != user.get("password_hash"):
                    raise RuntimeError("Administrator role or password hash verification failed.")
        for _name, _source, destination, expected_hash, _copy in report["image_plan"]:
            if not destination.is_file() or file_sha256(destination) != expected_hash:
                raise RuntimeError("An item image is missing or failed hash verification.")
