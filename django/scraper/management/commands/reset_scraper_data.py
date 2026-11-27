from io import StringIO

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from scraper.models import Job, Location, Restaurant, Review, ScrapeRun


class Command(BaseCommand):
    help = "Delete all scraper data, empty the queue, and reset ID sequences."

    def add_arguments(self, parser):
        parser.add_argument("--yes", action="store_true", help="Confirm the irreversible reset.")

    def handle(self, *args, **options):
        if not options["yes"]:
            raise CommandError("Pass --yes to delete all scraper data and reset IDs.")

        with transaction.atomic():
            counts = {
                "runs": ScrapeRun.objects.count(),
                "jobs": Job.objects.count(),
                "restaurants": Restaurant.objects.count(),
                "reviews": Review.objects.count(),
                "locations": Location.objects.count(),
            }
            Job.objects.all().delete()
            Review.objects.all().delete()
            Restaurant.objects.all().delete()
            ScrapeRun.objects.all().delete()
            Location.objects.all().delete()

        reset_sql = call_command("sqlsequencereset", "scraper", stdout=StringIO())
        with connection.cursor() as cursor:
            for statement in reset_sql.split(";"):
                if statement.strip():
                    cursor.execute(statement)

        self.stdout.write(
            "Deleted {runs} runs, {jobs} jobs, {restaurants} restaurants, "
            "{reviews} reviews, {locations} locations.".format(**counts)
        )
        self.stdout.write("ID sequences reset to 1.")
