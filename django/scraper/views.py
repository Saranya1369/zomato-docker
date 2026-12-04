import csv

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, OuterRef, Q, Subquery
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .models import Job, Location, Restaurant, ScrapeRun
from .services import cancel_run, reconcile_stale_runs, start_run

CSV_FIELDS = [
    "request_id", "restaurant_uuid", "restaurant_id", "restaurant_name", "restaurant_url", "address",
    "postal_code", "city", "mobile_number", "opening_hours", "cuisine", "rating", "reviews_count", "reviews",
]


def home(request):
    if request.method == "POST":
        city = request.POST.get("city", "").strip()
        if not city:
            messages.error(request, "Enter a city name.")
            return redirect("home")
        run = start_run(city, fresh=True)
        return redirect("run_detail", pk=run.pk)

    reconcile_stale_runs()
    latest_request_id = (
        ScrapeRun.objects.filter(location=OuterRef("pk"))
        .order_by("-created_at")
        .values("run_uuid")[:1]
    )
    locations = (
        Location.objects.annotate(
            total=Count("restaurants", filter=Q(restaurants__details_saved=True)),
            request_id=Subquery(latest_request_id),
        ).order_by("name")
    )
    selected = None
    selected_restaurants = None
    active_run = None
    loc_id = request.GET.get("location", "").strip()
    if loc_id:
        selected = get_object_or_404(Location, pk=loc_id)
    else:
        active = (
            ScrapeRun.objects.filter(status__in=ScrapeRun.ACTIVE_STATUSES)
            .exclude(location=None)
            .filter(jobs__status__in=(Job.PENDING, Job.QUEUED, Job.RUNNING))
            .distinct()
            .select_related("location")
            .order_by("-created_at")
            .first()
        )
        if active:
            selected = active.location
            active_run = active
    if selected:
        selected_restaurants = selected.restaurants.filter(details_saved=True).prefetch_related("reviews")
    return render(request, "scraper/home.html", {
        "runs": ScrapeRun.objects.select_related("location").order_by("-created_at", "-pk"),
        "locations": locations,
        "selected_location": selected,
        "selected_restaurants": selected_restaurants,
        "active_run": active_run,
    })


def run_detail(request, pk):
    run = get_object_or_404(ScrapeRun.objects.select_related("location"), pk=pk)
    jobs = (
        run.jobs.filter(kind=Job.RESTAURANT)
        .select_related("restaurant__location")
        .annotate(saved_reviews=Count("restaurant__reviews"))
        .order_by("id")
    )
    if run.location_id:
        urls_stored = run.location.restaurants.count()
    elif run.city:
        urls_stored = Restaurant.objects.filter(city=run.city).count()
    else:
        urls_stored = 0
    return render(request, "scraper/run_detail.html", {
        "run": run,
        "jobs": Paginator(jobs, 50).get_page(request.GET.get("page", 1)),
        "running": run.jobs.filter(status=Job.RUNNING),
        "failed_jobs": run.jobs.filter(status=Job.FAILED),
        "urls_stored": urls_stored,
    })


@require_POST
def run_cancel(request, pk):
    run = get_object_or_404(ScrapeRun, pk=pk)
    cancel_run(run)
    messages.info(request, "Collection cancelled. Running jobs stop at their next checkpoint.")
    return redirect("run_detail", pk=pk)


def run_csv(request, pk):
    run = get_object_or_404(ScrapeRun, pk=pk)
    restaurants = Restaurant.objects.filter(jobs__run=run, details_saved=True).distinct()
    return restaurants_csv(restaurants, f"zomato_{run.city or run.city_requested}_run{run.pk}.csv")


def city_csv(request, city):
    restaurants = Restaurant.objects.filter(city=city, details_saved=True)
    return restaurants_csv(restaurants, f"zomato_{city}.csv")


def restaurants_csv(restaurants, filename):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename.replace(" ", "_")}"'
    response.write("﻿")  # BOM so Excel reads UTF-8 correctly
    writer = csv.writer(response)
    writer.writerow(CSV_FIELDS)
    for restaurant in restaurants.select_related("location"):
        texts = [text or "no text" for text in restaurant.reviews.values_list("review_text", flat=True)]
        row = []
        for field in CSV_FIELDS[:-1]:
            if field in ("request_id", "restaurant_uuid"):
                value = getattr(restaurant, field)
                row.append(str(value) if value else "")
            else:
                row.append(getattr(restaurant, field))
        writer.writerow(row + [" | ".join(texts)])
    return response


def restaurant_detail(request, pk):
    restaurant = get_object_or_404(Restaurant.objects.select_related("location"), pk=pk)
    return render(request, "scraper/restaurant_detail.html", {
        "restaurant": restaurant,
        "reviews": Paginator(
            restaurant.reviews.order_by("page", "position", "pk"), 100,
        ).get_page(request.GET.get("page", 1)),
    })


def queue_dashboard(request):
    reconcile_stale_runs()
    counts = {
        status: Job.objects.filter(status=status).count()
        for status, _ in Job.STATUS_CHOICES if status != Job.CANCELLED
    }
    by_kind = {
        kind: Job.objects.exclude(status=Job.CANCELLED).filter(kind=kind).count()
        for kind, _ in Job.KIND_CHOICES
    }
    running = (
        Job.objects.filter(status=Job.RUNNING)
        .select_related("run", "restaurant")
        .order_by("started_at")
    )
    queued = (
        Job.objects.filter(status=Job.QUEUED)
        .select_related("run", "restaurant")
        .order_by("id")[:50]
    )
    failed = (
        Job.objects.filter(status=Job.FAILED)
        .select_related("run", "restaurant")
        .order_by("-finished_at")[:50]
    )
    recent_done = (
        Job.objects.filter(status=Job.DONE)
        .select_related("run", "restaurant")
        .order_by("-finished_at")[:30]
    )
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
        .order_by("-created_at")
    )
    return render(request, "scraper/queue_dashboard.html", {
        "counts": counts,
        "by_kind": by_kind,
        "running": running,
        "queued": queued,
        "queued_total": counts.get(Job.QUEUED, 0),
        "failed": failed,
        "recent_done": recent_done,
        "active_workers": active_workers,
        "active_runs": active_runs,
    })
