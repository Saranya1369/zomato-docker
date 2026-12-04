from django.db import migrations, models
from django.utils import timezone


def park_existing_automatic_retries(apps, schema_editor):
    Job = apps.get_model("scraper", "Job")
    Run = apps.get_model("scraper", "ScrapeRun")
    FailedReview = apps.get_model("scraper", "ReviewsFailed")
    # Old Redis entries become harmless: workers only claim DB rows still queued.
    jobs = Job.objects.filter(kind="restaurant", status="queued").filter(
        models.Q(attempts__gt=0) | models.Q(failed_review_pages__status__in=("queued", "pending"))
    ).distinct()
    ids = list(jobs.values_list("id", flat=True))
    run_ids = list(jobs.values_list("run_id", flat=True).distinct())
    Job.objects.filter(pk__in=ids).update(status="failed", retry_at=None, finished_at=timezone.now(),
                                        stage="Awaiting manual retry")
    FailedReview.objects.filter(job_id__in=ids, status__in=("queued", "pending")).update(
        status="failed", updated_at=timezone.now())
    for run_id in run_ids:
        run_jobs = Job.objects.filter(run_id=run_id, kind="restaurant")
        Run.objects.filter(pk=run_id).update(jobs_failed=run_jobs.filter(status="failed").count(),
                                           jobs_done=run_jobs.filter(status="done").count())
        if not Job.objects.filter(run_id=run_id, status__in=("queued", "running")).exists():
            Run.objects.filter(pk=run_id, status="processing").update(
                status="completed", finished_at=timezone.now(), error="Failures awaiting manual retry.")


class Migration(migrations.Migration):
    dependencies = [("scraper", "0013_reviewsfailed")]
    operations = [
        migrations.RemoveConstraint(model_name="reviewsfailed", name="unique_failed_review_page"),
        migrations.RemoveConstraint(model_name="reviewsfailed", name="failed_review_max_retries"),
        migrations.AlterField(model_name="reviewsfailed", name="retry_count", field=models.PositiveIntegerField(default=0)),
        migrations.AddConstraint(
            model_name="reviewsfailed",
            constraint=models.UniqueConstraint(fields=("job", "page_number"), name="unique_failed_review_page"),
        ),
        migrations.RunSQL(
            """
            INSERT INTO scraper_failedrestaurant (job_ptr_id)
            SELECT id FROM scraper_job WHERE kind='restaurant' AND status='failed'
              AND restaurant_id IS NOT NULL ON CONFLICT DO NOTHING;
            CREATE OR REPLACE FUNCTION scraper_failedrestaurant_sync() RETURNS trigger AS $$
            BEGIN
                IF NEW.kind='restaurant' AND NEW.status='failed' AND NEW.restaurant_id IS NOT NULL THEN
                    INSERT INTO scraper_failedrestaurant (job_ptr_id) VALUES (NEW.id) ON CONFLICT DO NOTHING;
                END IF;
                RETURN NEW;
            END;
            $$ LANGUAGE plpgsql;
            DROP TRIGGER IF EXISTS scraper_failedrestaurant_sync_trigger ON scraper_job;
            CREATE TRIGGER scraper_failedrestaurant_sync_trigger
            AFTER INSERT OR UPDATE OF status ON scraper_job
            FOR EACH ROW EXECUTE FUNCTION scraper_failedrestaurant_sync();
            """,
        ),
        migrations.RunPython(park_existing_automatic_retries, migrations.RunPython.noop),
    ]
