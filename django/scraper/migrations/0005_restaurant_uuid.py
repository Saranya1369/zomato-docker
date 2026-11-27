import uuid

from django.db import migrations, models


def assign_restaurant_uuids(apps, schema_editor):
    Restaurant = apps.get_model("scraper", "Restaurant")
    Review = apps.get_model("scraper", "Review")
    for restaurant in Restaurant.objects.all():
        restaurant.restaurant_uuid = uuid.uuid4()
        restaurant.save(update_fields=["restaurant_uuid"])
        Review.objects.filter(restaurant=restaurant).update(
            restaurant_uuid=restaurant.restaurant_uuid
        )


class Migration(migrations.Migration):
    dependencies = [
        ("scraper", "0004_restaurant_request_id"),
    ]

    operations = [
        migrations.AddField(
            model_name="restaurant",
            name="restaurant_uuid",
            field=models.UUIDField(default=uuid.uuid4, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="review",
            name="restaurant_uuid",
            field=models.UUIDField(blank=True, db_index=True, editable=False, null=True),
        ),
        migrations.RunPython(assign_restaurant_uuids, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="restaurant",
            name="restaurant_uuid",
            field=models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
        ),
    ]
