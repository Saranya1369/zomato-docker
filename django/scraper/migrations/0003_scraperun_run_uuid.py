import uuid

from django.db import migrations, models


def assign_unique_run_uuids(apps, schema_editor):
    ScrapeRun = apps.get_model("scraper", "ScrapeRun")
    for run in ScrapeRun.objects.all():
        run.run_uuid = uuid.uuid4()
        run.save(update_fields=["run_uuid"])


class Migration(migrations.Migration):
    dependencies = [
        ("scraper", "0002_add_location_uuid"),
    ]

    operations = [
        migrations.AddField(
            model_name="scraperun",
            name="run_uuid",
            field=models.UUIDField(default=uuid.uuid4, editable=False, null=True),
        ),
        migrations.RunPython(assign_unique_run_uuids, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="scraperun",
            name="run_uuid",
            field=models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
        ),
    ]
