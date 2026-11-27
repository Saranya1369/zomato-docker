from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("scraper", "0008_scraperun_jobs_failed"),
    ]

    operations = [
        migrations.AddField(
            model_name="job",
            name="retry_at",
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
    ]
