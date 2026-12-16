import getpass

from django.core.management.base import BaseCommand, CommandError
from pymongo.errors import PyMongoError
from werkzeug.security import generate_password_hash

from config.database import (
    LocalMongoConnectionError,
    check_connection,
    users_collection,
)


class Command(BaseCommand):
    help = "Interactively reset a student's BorrowBuddy password."

    def add_arguments(self, parser):
        parser.add_argument("email", help="Email address of the student account.")

    def handle(self, *args, **options):
        email = options["email"].strip().lower()
        if not email:
            raise CommandError("Provide the student's email address.")

        try:
            check_connection()
            # Exclude the password hash; this command never needs to read it.
            user = users_collection.find_one(
                {"email": email},
                {"_id": 1, "role": 1},
            )
        except LocalMongoConnectionError as exc:
            raise CommandError(str(exc)) from exc
        except PyMongoError:
            raise CommandError(
                "Could not read the student account from local MongoDB. "
                "Check that the MongoDB Community Server is running."
            ) from None

        if user is None:
            raise CommandError("No account was found for that email address.")
        if user.get("role") == "admin":
            raise CommandError("Administrator passwords cannot be reset with this command.")
        if user.get("role") != "student":
            raise CommandError("The matching account does not have the student role.")

        try:
            password = getpass.getpass("New password: ")
            confirmation = getpass.getpass("Confirm new password: ")
        except (EOFError, KeyboardInterrupt):
            raise CommandError("Password reset cancelled; no account was changed.") from None

        if len(password) < 8:
            raise CommandError("The password must contain at least 8 characters.")
        if password != confirmation:
            raise CommandError("The passwords do not match; no account was changed.")

        password_hash = generate_password_hash(password)
        try:
            result = users_collection.update_one(
                {"_id": user["_id"], "role": "student"},
                {"$set": {"password_hash": password_hash}},
            )
        except PyMongoError:
            raise CommandError(
                "Could not update the student password in local MongoDB. "
                "Check the MongoDB connection and retry."
            ) from None

        if result.matched_count != 1:
            raise CommandError(
                "The student account changed during this operation; no password was reset."
            )

        self.stdout.write(self.style.SUCCESS("Student password reset successfully."))
