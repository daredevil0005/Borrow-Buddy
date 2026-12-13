from django.core.management.base import BaseCommand, CommandError
from pymongo.errors import PyMongoError

from config.database import LocalMongoConnectionError, check_connection, create_indexes


class Command(BaseCommand):
    help = "Create or verify BorrowBuddy's MongoDB indexes without changing documents."

    def handle(self, *args, **options):
        try:
            check_connection()
            create_indexes()
        except LocalMongoConnectionError as exc:
            raise CommandError(str(exc)) from exc
        except RuntimeError as exc:
            raise CommandError(str(exc)) from exc
        except PyMongoError as exc:
            raise CommandError(
                "Local MongoDB index configuration failed. Confirm the MongoDB Community Server is running."
            ) from exc
        self.stdout.write(self.style.SUCCESS("BorrowBuddy MongoDB indexes are configured."))
