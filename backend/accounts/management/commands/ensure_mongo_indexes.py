from django.core.management.base import BaseCommand, CommandError
from pymongo.errors import PyMongoError

from config.database import create_indexes


class Command(BaseCommand):
    help = "Create or verify BorrowBuddy's MongoDB indexes without changing documents."

    def handle(self, *args, **options):
        try:
            create_indexes()
        except RuntimeError as exc:
            raise CommandError(str(exc)) from exc
        except PyMongoError as exc:
            raise CommandError(f"MongoDB index configuration failed ({type(exc).__name__}).") from exc
        self.stdout.write(self.style.SUCCESS("BorrowBuddy MongoDB indexes are configured."))
