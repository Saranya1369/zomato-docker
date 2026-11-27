from django.db import migrations, models


def backfill_review_request_ids(apps, schema_editor):
    Review = apps.get_model("scraper", "Review")
    for review in Review.objects.select_related("restaurant").all():
        if review.restaurant_id and review.restaurant.request_id:
            Review.objects.filter(pk=review.pk).update(
                request_id=review.restaurant.request_id
            )


class Migration(migrations.Migration):
    dependencies = [
        ("scraper", "0005_restaurant_uuid"),
    ]

    operations = [
        migrations.AddField(
            model_name="review",
            name="request_id",
            field=models.UUIDField(blank=True, db_index=True, editable=False, null=True),
        ),
        migrations.RunPython(backfill_review_request_ids, migrations.RunPython.noop),
    ]
