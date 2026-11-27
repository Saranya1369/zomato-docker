import json
from uuid import UUID

from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection
from django.db.models import Count, OuterRef, Q, Subquery
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .models import Job, Location, Restaurant, Review, ScrapeRun
from .services import cancel_run, start_run


def json_response(data, status=200):
    return JsonResponse(data, encoder=DjangoJSONEncoder, safe=False, status=status)


def limit_param(request, default, maximum):
    try:
        value = int(request.GET.get("limit", default))
    except (TypeError, ValueError):
        return default
    if value < 1:
        return default
    return min(value, maximum)


def not_found(message):
    return json_response({"error": message}, status=404)


def parse_uuid(value):
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def run_percent(run):
    denominator = max(run.processing_target, run.discovered, run.jobs_done + run.jobs_failed)
    if not denominator:
        return 0
    return min(100, int(100.0 * (run.jobs_done + run.jobs_failed) / denominator + 0.5))


def run_dict(run, urls_stored=None):
    return {
        "id": run.pk,
        "run_uuid": str(run.run_uuid),
        "city_requested": run.city_requested,
        "city": run.city,
        "status": run.status,
        "cancel_requested": run.cancel_requested,
        "error": run.error,
        "discovered": run.discovered,
        "api_reported_total": run.api_reported_total,
        "discovery_page": run.discovery_page,
        "processing_target": run.processing_target,
        "details_passed": run.details_passed,
        "details_failed": run.details_failed,
        "jobs_done": run.jobs_done,
        "jobs_failed": run.jobs_failed,
        "reviews_saved": run.reviews_saved,
        "reviews_completed": run.reviews_completed,
        "reviews_no_reviews": run.reviews_no_reviews,
        "reviews_partial": run.reviews_partial,
        "reviews_failed": run.reviews_failed,
        "reviews_cancelled": run.reviews_cancelled,
        "created_at": run.created_at,
        "finished_at": run.finished_at,
        "location_id": str(run.location_id) if run.location_id else None,
        "location_name": run.location.name if run.location_id else None,
        "urls_stored": urls_stored,
        "percent": run_percent(run),
    }


def location_restaurant_dict(restaurant):
    return {
        "id": restaurant.pk,
        "restaurant_name": restaurant.restaurant_name,
        "restaurant_url": restaurant.restaurant_url,
        "zomato_restaurant_id": restaurant.restaurant_id,
        "city": restaurant.city,
        "rating": restaurant.rating,
        "cuisine": restaurant.cuisine,
        "mobile_number": restaurant.mobile_number,
        "address": restaurant.address,
        "postal_code": restaurant.postal_code,
        "opening_hours": restaurant.opening_hours,
        "request_id": str(restaurant.request_id) if restaurant.request_id else None,
        "restaurant_uuid": str(restaurant.restaurant_uuid),
        "reviews_count": restaurant.reviews_count,
        "details_saved": restaurant.details_saved,
        "review_status": restaurant.review_status,
        "updated_at": restaurant.updated_at,
        "saved_reviews": getattr(restaurant, "saved_reviews", 0) or 0,
    }


def restaurant_list_dict(restaurant):
    return {
        "id": restaurant.pk,
        "restaurant_name": restaurant.restaurant_name,
        "restaurant_url": restaurant.restaurant_url,
        "zomato_restaurant_id": restaurant.restaurant_id,
        "city": restaurant.city,
        "rating": restaurant.rating,
        "cuisine": restaurant.cuisine,
        "reviews_count": restaurant.reviews_count,
        "details_saved": restaurant.details_saved,
        "review_status": restaurant.review_status,
        "updated_at": restaurant.updated_at,
        "saved_reviews": getattr(restaurant, "saved_reviews", 0) or 0,
        "location_name": restaurant.location.name if restaurant.location_id else None,
    }


def job_queryset():
    return (
        Job.objects.select_related("run", "restaurant")
        .annotate(saved_reviews=Count("restaurant__reviews"))
    )


def job_dict(job):
    restaurant = job.restaurant
    return {
        "id": job.pk,
        "kind": job.kind,
        "status": job.status,
        "stage": job.stage,
        "worker": job.worker,
        "attempts": job.attempts,
        "error": job.error,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
        "run_id": job.run_id,
        "run_city": job.run.city_requested,
        "restaurant_id": restaurant.pk if restaurant else None,
        "zomato_restaurant_id": restaurant.restaurant_id if restaurant else "",
        "restaurant_name": restaurant.restaurant_name if restaurant else "",
        "restaurant_url": restaurant.restaurant_url if restaurant else "",
        "request_id": str(restaurant.request_id) if restaurant and restaurant.request_id else None,
        "restaurant_uuid": str(restaurant.restaurant_uuid) if restaurant else None,
        "restaurant_city": restaurant.city if restaurant else "",
        "rating": restaurant.rating if restaurant else "",
        "cuisine": restaurant.cuisine if restaurant else "",
        "mobile_number": restaurant.mobile_number if restaurant else "",
        "address": restaurant.address if restaurant else "",
        "postal_code": restaurant.postal_code if restaurant else "",
        "opening_hours": restaurant.opening_hours if restaurant else "",
        "review_status": restaurant.review_status if restaurant else "",
        "total_reviews": restaurant.total_reviews if restaurant else 0,
        "saved_reviews": getattr(job, "saved_reviews", 0) or 0,
    }


@require_GET
def api_root(request):
    return json_response({"ok": True, "service": "zomato-api"})


@require_GET
def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return json_response({"ok": True})


@require_GET
def summary(request):
    return json_response({
        "runs": ScrapeRun.objects.count(),
        "active_runs": ScrapeRun.objects.filter(status__in=ScrapeRun.ACTIVE_STATUSES).count(),
        "locations": Location.objects.count(),
        "restaurants": Restaurant.objects.filter(details_saved=True).count(),
        "reviews": Review.objects.count(),
        "jobs": Job.objects.count(),
        "queued_jobs": Job.objects.filter(status=Job.QUEUED).count(),
        "running_jobs": Job.objects.filter(status=Job.RUNNING).count(),
        "failed_jobs": Job.objects.filter(status=Job.FAILED).count(),
    })


@require_GET
def runs_list(request):
    runs = ScrapeRun.objects.select_related("location").order_by("-created_at")[
        :limit_param(request, 50, 500)
    ]
    return json_response([run_dict(run) for run in runs])


@require_GET
def run_detail(request, pk):
    run = ScrapeRun.objects.select_related("location").filter(pk=pk).first()
    if not run:
        return not_found("Run not found")

    if run.location_id:
        urls_stored = Restaurant.objects.filter(location_id=run.location_id).count()
    elif run.city:
        urls_stored = Restaurant.objects.filter(city=run.city).count()
    else:
        urls_stored = 0

    jobs = job_queryset().filter(run_id=pk).order_by("id")[
        :limit_param(request, 2000, 10000)
    ]
    counts = {
        row["status"]: row["count"]
        for row in Job.objects.filter(run_id=pk).values("status").annotate(count=Count("id"))
    }
    return json_response({
        "run": run_dict(run, urls_stored=urls_stored),
        "jobs": [job_dict(job) for job in jobs],
        "job_counts": counts,
    })


@csrf_exempt
@require_POST
def create_run(request):
    data = {}
    if "application/json" in (request.content_type or ""):
        try:
            data = json.loads(request.body.decode("utf-8") or "{}")
        except (UnicodeDecodeError, ValueError):
            return json_response({"error": "Invalid JSON"}, status=400)
    else:
        data = request.POST
    city = str(data.get("city", "") or "").strip()
    if not city:
        return json_response({"error": "City is required"}, status=400)

    run = start_run(city, fresh=True)
    return json_response({
        "id": run.pk,
        "run_uuid": str(run.run_uuid),
        "city": city,
    }, status=201)


@csrf_exempt
@require_http_methods(["GET", "POST"])
def runs(request):
    if request.method == "POST":
        return create_run(request)
    return runs_list(request)


@csrf_exempt
@require_POST
def run_cancel(request, pk):
    run = ScrapeRun.objects.filter(pk=pk).first()
    if not run:
        return not_found("Run not found")
    cancel_run(run)
    return json_response({"ok": True, "id": run.pk})


@require_GET
def locations_list(request):
    latest_uuid = (
        ScrapeRun.objects.filter(location_id=OuterRef("pk"))
        .order_by("-created_at")
        .values("run_uuid")[:1]
    )
    locations = (
        Location.objects.annotate(
            restaurant_count=Count("restaurants", filter=Q(restaurants__details_saved=True)),
            latest_run_uuid=Subquery(latest_uuid),
        )
        .order_by("name")[:limit_param(request, 2000, 10000)]
    )
    return json_response([
        {
            "id": str(location.pk),
            "name": location.name,
            "created_at": location.created_at,
            "restaurants": location.restaurant_count,
            "latest_run_uuid": str(location.latest_run_uuid) if location.latest_run_uuid else None,
        }
        for location in locations
    ])


@require_GET
def location_restaurants(request, id):
    location_id = parse_uuid(id)
    if location_id is None:
        return json_response([])
    restaurants = (
        Restaurant.objects.filter(location_id=location_id)
        .annotate(saved_reviews=Count("reviews"))
        .order_by("restaurant_name")[:limit_param(request, 2000, 10000)]
    )
    return json_response([location_restaurant_dict(restaurant) for restaurant in restaurants])


@require_GET
def restaurants_list(request):
    restaurants = (
        Restaurant.objects.annotate(saved_reviews=Count("reviews"))
        .select_related("location")
        .order_by("restaurant_name")
    )

    location = request.GET.get("location", "").strip()
    if location:
        location_id = parse_uuid(location)
        if location_id is None:
            return json_response([])
        restaurants = restaurants.filter(location_id=location_id)

    city = request.GET.get("city", "").strip()
    if city:
        restaurants = restaurants.filter(city__icontains=city)

    query = request.GET.get("q", "").strip()
    if query:
        restaurants = restaurants.filter(
            Q(restaurant_name__icontains=query) | Q(restaurant_url__icontains=query)
        )

    status = request.GET.get("status", "").strip()
    if status == "saved":
        restaurants = restaurants.filter(details_saved=True)
    elif status == "pending":
        restaurants = restaurants.filter(details_saved=False)

    restaurants = restaurants[:limit_param(request, 2000, 10000)]
    return json_response([restaurant_list_dict(restaurant) for restaurant in restaurants])


@require_GET
def restaurant_detail(request, pk):
    restaurant = Restaurant.objects.select_related("location").filter(pk=pk).first()
    if not restaurant:
        return not_found("Restaurant not found")

    data = {
        field.name: getattr(restaurant, field.name)
        for field in Restaurant._meta.fields
        if field.name != "location"
    }
    data["location_id"] = str(restaurant.location_id) if restaurant.location_id else None
    data["location_name"] = restaurant.location.name if restaurant.location_id else None
    reviews = list(
        Review.objects.filter(restaurant_id=pk)
        .order_by("page", "position")
        .values(
            "id", "review_id", "review_text", "page", "position",
            "request_id", "restaurant_uuid",
        )[:500]
    )
    return json_response({"restaurant": data, "reviews": reviews})


@require_GET
def queue_dashboard(request):
    limit = limit_param(request, 500, 5000)
    counts = {
        row["status"]: row["count"]
        for row in Job.objects.values("status").annotate(count=Count("id"))
    }
    by_kind = {
        row["kind"]: row["count"]
        for row in Job.objects.values("kind").annotate(count=Count("id"))
    }

    def jobs_for(status, ordering):
        jobs = job_queryset().filter(status=status).order_by(ordering)[:limit]
        return [job_dict(job) for job in jobs]

    active_workers = list(
        Job.objects.filter(status=Job.RUNNING)
        .exclude(worker="")
        .values_list("worker", flat=True)
        .distinct()
        .order_by("worker")
    )
    active_runs = (
        ScrapeRun.objects.filter(status__in=ScrapeRun.ACTIVE_STATUSES)
        .filter(jobs__status__in=(Job.QUEUED, Job.RUNNING))
        .distinct()
        .select_related("location")
        .order_by("-created_at")[:limit]
    )
    return json_response({
        "counts": counts,
        "by_kind": by_kind,
        "running": jobs_for(Job.RUNNING, "started_at"),
        "queued": jobs_for(Job.QUEUED, "id"),
        "failed": jobs_for(Job.FAILED, "-finished_at"),
        "recent_done": jobs_for(Job.DONE, "-finished_at"),
        "active_workers": active_workers,
        "active_runs": [run_dict(run) for run in active_runs],
    })


@require_GET
def cities_list(request):
    names = set(
        Restaurant.objects.exclude(city="").values_list("city", flat=True).distinct()
    )
    names.update(Location.objects.values_list("name", flat=True).distinct())
    ordered = sorted(names)[:limit_param(request, 500, 2000)]
    return json_response([{"name": name} for name in ordered])
