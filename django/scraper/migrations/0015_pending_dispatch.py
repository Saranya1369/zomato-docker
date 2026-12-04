from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("scraper", "0014_manual_retries")]

    operations = [
        migrations.AlterField(
            model_name="job",
            name="status",
            field=models.CharField(
                max_length=20, default="queued",
                choices=[("pending", "Pending dispatch"), ("queued", "Queued"),
                         ("running", "Running"), ("done", "Done"),
                         ("failed", "Failed"), ("cancelled", "Cancelled")],
            ),
        ),
    ]
