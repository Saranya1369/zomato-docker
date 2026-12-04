from django.db import migrations


def remove_cancelled_restaurants(apps, schema_editor):
    Job = apps.get_model("scraper", "Job")
    Restaurant = apps.get_model("scraper", "Restaurant")
    cancelled = Job.objects.filter(kind="restaurant", status="cancelled")
    restaurant_ids = list(
        cancelled.exclude(restaurant__isnull=True)
        .values_list("restaurant_id", flat=True).distinct()
    )
    cancelled.delete()
    if restaurant_ids:
        Restaurant.objects.filter(pk__in=restaurant_ids, jobs__isnull=True).delete()


class Migration(migrations.Migration):
    dependencies = [("scraper", "0015_pending_dispatch")]

    operations = [migrations.RunPython(remove_cancelled_restaurants, migrations.RunPython.noop)]
