from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("scraper", "0010_failedrestaurant"),
    ]

    operations = [
        migrations.AlterField(
            model_name="location",
            name="name",
            field=models.CharField(db_index=True, max_length=200),
        ),
        migrations.AlterField(
            model_name="restaurant",
            name="restaurant_id",
            field=models.CharField(blank=True, max_length=50, verbose_name="Zomato restaurant ID"),
        ),
        migrations.AlterModelOptions(
            name="location",
            options={"ordering": ["name", "created_at"]},
        ),
    ]
