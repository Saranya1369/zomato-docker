from uuid import UUID

from django.core.paginator import Paginator
from django.db import connection
from django.db.models import Count, OuterRef, Q, Subquery
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import Job, Location, Restaurant, Review, ReviewsFailed, ScrapeRun
from .serializers import (
    CreateRunSerializer,
    JobSerializer,
    LocationRestaurantSerializer,
    LocationSerializer,
    RestaurantListSerializer,
    RestaurantSerializer,
    ReviewSerializer,
    RunSerializer,
)
from .services import cancel_run, start_run, restaurant_retry_candidates, retry_failures


def json_response(data, status=200):
    return Response(data, status=status)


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


def job_queryset():
    return (
        Job.objects.exclude(status=Job.CANCELLED).select_related("run", "restaurant")
        .annotate(saved_reviews=Count("restaurant__reviews"))
    )


@api_view(["GET"])
def api_root(request):
    return json_response({"ok": True, "service": "zomato-api"})


@api_view(["GET"])
def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return json_response({"ok": True})


@api_view(["GET"])
def summary(request):
    return json_response({
        "runs": ScrapeRun.objects.count(),
        "active_runs": ScrapeRun.objects.filter(status__in=ScrapeRun.ACTIVE_STATUSES).count(),
        "locations": Location.objects.count(),
        "restaurants": Restaurant.objects.filter(details_saved=True).count(),
        "reviews": Review.objects.count(),
        "jobs": Job.objects.exclude(status=Job.CANCELLED).count(),
        "queued_jobs": Job.objects.filter(status=Job.QUEUED).count(),
        "running_jobs": Job.objects.filter(status=Job.RUNNING).count(),
        "failed_jobs": Job.objects.filter(status=Job.FAILED).count(),
    })


def runs_list(request):
    runs = ScrapeRun.objects.select_related("location").order_by("-created_at", "-pk")
    if "limit" in request.GET:
        runs = runs[:limit_param(request, 50, 500)]
    return json_response(RunSerializer(runs, many=True).data)


@api_view(["GET"])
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

    all_jobs = job_queryset().filter(run_id=pk).order_by("id")
    jobs = Paginator(all_jobs.filter(kind=Job.RESTAURANT), 50).get_page(
        request.GET.get("page", 1)
    )
    counts = {
        row["status"]: row["count"]
        for row in Job.objects.filter(run_id=pk).exclude(status=Job.CANCELLED)
        .values("status").annotate(count=Count("id"))
    }
    return json_response({
        "run": RunSerializer(run, context={"urls_stored": urls_stored}).data,
        "jobs": JobSerializer(jobs, many=True).data,
        "job_counts": counts,
        "running": JobSerializer(all_jobs.filter(status=Job.RUNNING), many=True).data,
        "failed": JobSerializer(all_jobs.filter(status=Job.FAILED), many=True).data,
        "pagination": {
            "page": jobs.number,
            "page_size": jobs.paginator.per_page,
            "total": jobs.paginator.count,
            "total_pages": jobs.paginator.num_pages,
            "has_previous": jobs.has_previous(),
            "has_next": jobs.has_next(),
            "start": jobs.start_index(),
            "end": jobs.end_index(),
        },
    })


def create_run(request):
    serializer = CreateRunSerializer(data=request.data)
    if not serializer.is_valid():
        return json_response({"error": "City is required", "errors": serializer.errors}, status=400)
    city = serializer.validated_data["city"]

    run = start_run(city, fresh=True)
    return json_response({
        "id": run.pk,
        "run_uuid": str(run.run_uuid),
        "city": city,
    }, status=201)


@api_view(["GET", "POST"])
def runs(request):
    if request.method == "POST":
        return create_run(request)
    return runs_list(request)


@api_view(["POST"])
def run_cancel(request, pk):
    run = ScrapeRun.objects.filter(pk=pk).first()
    if not run:
        return not_found("Run not found")
    cancel_run(run)
    return json_response({"ok": True, "id": run.pk})


@api_view(["GET", "POST"])
def run_retry_restaurants(request, pk):
    run = ScrapeRun.objects.filter(pk=pk).first()
    if not run:
        return not_found("Run not found")
    if request.method == "GET":
        return json_response({"failed_count": restaurant_retry_candidates(pk).count()})
    try:
        result = retry_failures(run.pk)
    except ValueError as exc:
        return json_response({"error": str(exc)}, status=409)
    return json_response(result, status=503 if result["errors"] else 200)


@api_view(["GET", "POST"])
def restaurant_retry_reviews(request, pk, restaurant_id):
    job = Job.objects.select_related("run").filter(run_id=pk, restaurant_id=restaurant_id).first()
    if not job:
        return not_found("Restaurant job not found in this run")
    if request.method == "GET":
        return json_response({
            "job_id": job.pk, "run_id": job.run_id, "run_uuid": str(job.run.run_uuid),
            "job_status": job.status,
            "pages": list(job.failed_review_pages.order_by("page_number").values(
                "id", "page_number", "status", "retry_count", "error_message")),
        })
    try:
        result = retry_failures(job.run_id, job.restaurant_id)
    except ValueError as exc:
        return json_response({"error": str(exc)}, status=409)
    return json_response(result, status=503 if result["errors"] else 200)


@api_view(["GET"])
def restaurant_failure_runs(request, pk):
    jobs = Job.objects.filter(restaurant_id=pk, failed_review_pages__isnull=False).select_related("run").distinct()
    return json_response([{"run_id": job.run_id, "run_uuid": str(job.run.run_uuid), "job_id": job.pk} for job in jobs])


@api_view(["GET"])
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
    return json_response(LocationSerializer(locations, many=True).data)


@api_view(["GET"])
def location_restaurants(request, id):
    location_id = parse_uuid(id)
    if location_id is None:
        return json_response([])
    restaurants = (
        Restaurant.objects.filter(location_id=location_id)
        .annotate(saved_reviews=Count("reviews"))
        .order_by("restaurant_name")[:limit_param(request, 2000, 10000)]
    )
    return json_response(LocationRestaurantSerializer(restaurants, many=True).data)


@api_view(["GET"])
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
    return json_response(RestaurantListSerializer(restaurants, many=True).data)


@api_view(["GET"])
def restaurant_detail(request, pk):
    restaurant = Restaurant.objects.select_related("location").filter(pk=pk).first()
    if not restaurant:
        return not_found("Restaurant not found")

    reviews = Paginator(
        Review.objects.filter(restaurant_id=pk).order_by("page", "position", "pk"),
        100,
    ).get_page(request.GET.get("page", 1))
    return json_response({
        "restaurant": RestaurantSerializer(restaurant).data,
        "reviews": ReviewSerializer(reviews, many=True).data,
        "pagination": {
            "page": reviews.number,
            "page_size": reviews.paginator.per_page,
            "total": reviews.paginator.count,
            "total_pages": reviews.paginator.num_pages,
            "has_previous": reviews.has_previous(),
            "has_next": reviews.has_next(),
            "start": reviews.start_index(),
            "end": reviews.end_index(),
        },
    })


@api_view(["GET"])
def queue_dashboard(request):
    limit = limit_param(request, 500, 5000)
    counts = {
        row["status"]: row["count"]
        for row in Job.objects.exclude(status=Job.CANCELLED)
        .values("status").annotate(count=Count("id"))
    }
    by_kind = {
        row["kind"]: row["count"]
        for row in Job.objects.exclude(status=Job.CANCELLED)
        .values("kind").annotate(count=Count("id"))
    }

    def jobs_for(status, ordering):
        jobs = job_queryset().filter(status=status).order_by(ordering)[:limit]
        return JobSerializer(jobs, many=True).data

    active_workers = list(
        Job.objects.filter(status=Job.RUNNING)
        .exclude(worker="")
        .values_list("worker", flat=True)
        .distinct()
        .order_by("worker")
    )
    active_runs = (
        ScrapeRun.objects.filter(status__in=ScrapeRun.ACTIVE_STATUSES)
        .filter(jobs__status__in=(Job.PENDING, Job.QUEUED, Job.RUNNING))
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
        "active_runs": RunSerializer(active_runs, many=True).data,
    })


@api_view(["GET"])
def cities_list(request):
    names = set(
        Restaurant.objects.exclude(city="").values_list("city", flat=True).distinct()
    )
    names.update(Location.objects.values_list("name", flat=True).distinct())
    ordered = sorted(names)[:limit_param(request, 500, 2000)]
    return json_response([{"name": name} for name in ordered])
