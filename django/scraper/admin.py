from django import forms
from django.contrib import admin, messages
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse

from .models import FailedRestaurant, Job, Location, Restaurant, Review, ReviewsFailed, ScrapeRun
from .services import cancel_run, start_run


class StartCollectionForm(forms.Form):
    city = forms.CharField(max_length=200, help_text="Any city name, e.g. Munnar or Vijayawada.")


def failed_restaurant_status(job):
    attempts = int(job.attempts or 0)
    if job.status == Job.FAILED:
        return "failed"
    if job.status == Job.CANCELLED:
        return "cancelled"
    if job.status == Job.DONE and attempts:
        return "resolved"
    return job.status


def failed_restaurant_rows():
    jobs = (
        FailedRestaurant.objects.filter(kind=Job.RESTAURANT, status=Job.FAILED)
        .select_related("restaurant", "run")
        .order_by("restaurant_id", "-created_at")
    )
    rows = []
    for job in jobs:
        status = failed_restaurant_status(job)
        rows.append({
            "job": job,
            "restaurant": job.restaurant,
            "run": job.run,
            "status": status,
            "status_class": status.split()[0],
        })
    return rows


class ReviewInline(admin.TabularInline):
    model = Review
    extra = 0
    fields = ["review_id", "restaurant_uuid", "request_id", "page", "position", "review_text"]
    readonly_fields = ["restaurant_uuid", "request_id"]
    list_per_page = 50


class JobInline(admin.TabularInline):
    model = Job
    extra = 0
    can_delete = False
    fields = ["id", "run", "restaurant", "kind", "payload", "status", "attempts", "retry_at",
              "stage", "worker", "error", "created_at", "started_at", "finished_at"]
    readonly_fields = fields
    list_per_page = 100


class FailedJobStatusFilter(admin.SimpleListFilter):
    title = "status"
    parameter_name = "failure_status"

    def lookups(self, request, model_admin):
        return [("all", "All (including resolved)"), *[
            choice for choice in Job.STATUS_CHOICES if choice[0] != Job.CANCELLED
        ]]

    def queryset(self, request, queryset):
        status = self.value() or Job.FAILED
        return queryset if status == "all" else queryset.filter(status=status)

    def choices(self, changelist):
        for index, choice in enumerate(super().choices(changelist)):
            if index == 0:
                choice["display"] = "Failed (default)"
            yield choice


@admin.register(FailedRestaurant)
class FailedRestaurantAdmin(admin.ModelAdmin):
    list_display = ["job_pointer_id", "restaurant_name", "restaurant_uuid", "request_id", "zomato_id", "city", "review_status", "job_status",
                    "attempts", "retry_at", "stage", "worker", "error_preview", "created_at"]
    list_filter = [FailedJobStatusFilter, "attempts", "created_at"]
    search_fields = ["restaurant__restaurant_name", "restaurant__restaurant_url",
                     "restaurant__restaurant_id", "restaurant__restaurant_uuid",
                     "run__run_uuid", "error"]
    readonly_fields = ["id", "job_pointer_id", "run", "restaurant", "restaurant_uuid", "request_id", "kind", "payload", "status", "attempts",
                       "retry_at", "stage", "worker", "error", "created_at", "started_at",
                       "finished_at"]
    list_per_page = 100
    ordering = ["restaurant_id", "-created_at"]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return (
            qs.filter(kind=Job.RESTAURANT)
            .exclude(restaurant__isnull=True)
            .exclude(status=Job.CANCELLED)
            .order_by("restaurant_id", "-created_at")
        )

    def get_ordering(self, request):
        return ("restaurant_id", "-created_at")

    @admin.display(description="job_ptr_id", ordering="job_ptr_id")
    def job_pointer_id(self, obj):
        return obj.job_ptr_id

    @admin.display(description="Restaurant")
    def restaurant_name(self, obj):
        return obj.restaurant.restaurant_name or obj.restaurant.restaurant_url

    @admin.display(description="Restaurant UUID")
    def restaurant_uuid(self, obj):
        return obj.restaurant.restaurant_uuid

    @admin.display(description="Request ID")
    def request_id(self, obj):
        return obj.run.run_uuid

    @admin.display(description="Zomato ID")
    def zomato_id(self, obj):
        return obj.restaurant.restaurant_id or "–"

    @admin.display(description="City")
    def city(self, obj):
        return obj.restaurant.city

    @admin.display(description="Reviews")
    def review_status(self, obj):
        return obj.restaurant.review_status

    @admin.display(description="Status")
    def job_status(self, obj):
        return failed_restaurant_status(obj)

    @admin.display(description="Error")
    def error_preview(self, obj):
        return obj.error[:120]


@admin.register(ReviewsFailed)
class ReviewsFailedAdmin(admin.ModelAdmin):
    list_display = ["job", "restaurant_uuid", "page_number", "retry_count", "status",
                    "error_preview", "created_at", "updated_at"]
    list_filter = ["status", "page_number", "created_at"]
    search_fields = ["restaurant_uuid", "error_message"]
    readonly_fields = ["job", "restaurant_uuid", "page_number", "retry_count", "status",
                       "error_message", "created_at", "updated_at"]
    list_per_page = 100
    ordering = ["-created_at"]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description="Error")
    def error_preview(self, obj):
        return obj.error_message[:120]


_default_each_context = admin.site.each_context


def scraper_admin_context(request):
    context = _default_each_context(request)
    context["scraper_summary"] = {
        "restaurants": Restaurant.objects.count(),
        "details_saved": Restaurant.objects.filter(details_saved=True).count(),
        "reviews": Review.objects.count(),
        "locations": Location.objects.count(),
        "runs": ScrapeRun.objects.count(),
        "queued_jobs": Job.objects.filter(status=Job.QUEUED).count(),
        "failed_restaurants": (
            FailedRestaurant.objects.filter(kind=Job.RESTAURANT, status=Job.FAILED).count()
        ),
        "failed_reviews": ReviewsFailed.objects.filter(status=ReviewsFailed.FAILED).count(),
    }
    return context


admin.site.each_context = scraper_admin_context
admin.site.index_template = "admin/scraper_index.html"


@admin.register(Location)
class LocationAdmin(admin.ModelAdmin):
    list_display = ["id", "name", "restaurant_count", "created_at"]
    search_fields = ["id", "name"]
    list_per_page = 200

    def restaurant_count(self, obj):
        return obj.restaurants.count()


@admin.register(ScrapeRun)
class ScrapeRunAdmin(admin.ModelAdmin):
    change_list_template = "admin/scraper/scraperun/change_list.html"
    actions = ["run_again", "stop_runs"]
    list_display = ["id", "city_requested", "city", "location", "status", "discovered",
                    "api_reported_total", "discovery_page", "processing_target", "jobs_done",
                    "details_passed", "details_failed", "reviews_saved", "reviews_completed",
                    "reviews_failed", "created_at"]
    list_filter = ["status", "location", "created_at"]
    search_fields = ["city_requested", "city", "location__name"]
    list_per_page = 100

    # Runs are created only through "Start city collection", which also queues
    # the discovery job and cancels any active run.
    def has_add_permission(self, request):
        return False

    def get_urls(self):
        start = path("start/", self.admin_site.admin_view(self.start_view), name="scraper_scraperun_start")
        failed = path(
            "failed-restaurants/",
            self.admin_site.admin_view(self.failed_restaurants_view),
            name="scraper_scraperun_failedrestaurants",
        )
        return [start, failed] + super().get_urls()

    def failed_restaurants_view(self, request):
        return TemplateResponse(request, "admin/scraper/failed_restaurants.html", {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": "failed_restaurants",
            "failed_restaurants": failed_restaurant_rows(),
        })

    def start_view(self, request):
        form = StartCollectionForm(request.POST or None)
        if request.method == "POST" and form.is_valid():
            run = start_run(form.cleaned_data["city"], fresh=True)
            self.message_user(request, f"Started run #{run.pk} for {run.city_requested}.", messages.SUCCESS)
            return redirect(reverse("run_detail", args=[run.pk]))
        return TemplateResponse(request, "admin/scraper/scraperun/start.html", {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": "Start city collection",
            "form": form,
        })

    @admin.action(description="Run selected city again")
    def run_again(self, request, queryset):
        cities = list(dict.fromkeys(run.city or run.city_requested for run in queryset))
        for city in cities:
            run = start_run(city, fresh=True)
        self.message_user(request, f"Started run #{run.pk} for {cities[-1]}.", messages.SUCCESS)
        if len(cities) > 1:
            self.message_user(
                request, "Only one city runs at a time, so only the last one is running.", messages.WARNING,
            )

    @admin.action(description="Stop selected runs")
    def stop_runs(self, request, queryset):
        active = [run for run in queryset if run.is_active]
        for run in active:
            cancel_run(run)
        self.message_user(request, f"Stopped {len(active)} run(s).", messages.SUCCESS)


@admin.register(Restaurant)
class RestaurantAdmin(admin.ModelAdmin):
    inlines = [ReviewInline, JobInline]
    list_display = ["id", "request_id", "restaurant_uuid", "restaurant_name", "restaurant_id", "city", "location",
                    "rating", "cuisine", "mobile_number", "details_saved", "review_status", "reviews_count",
                    "total_reviews", "updated_at"]
    list_filter = ["city", "location", "details_saved", "review_status"]
    search_fields = ["request_id", "restaurant_uuid", "restaurant_name", "restaurant_url", "restaurant_id", "address",
                     "postal_code", "mobile_number"]
    readonly_fields = ["request_id", "restaurant_uuid", "updated_at"]
    list_per_page = 200
    fieldsets = (
        ("Identity", {
            "fields": ("request_id", "restaurant_uuid", "restaurant_name", "restaurant_url", "restaurant_id", "city",
                       "location"),
        }),
        ("Scraped details", {
            "fields": ("address", "postal_code", "mobile_number", "opening_hours", "cuisine",
                       "rating", "reviews_count"),
        }),
        ("Review progress", {
            "fields": ("details_saved", "review_status", "next_review_page", "total_reviews", "updated_at"),
        }),
    )

@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = ["id", "restaurant", "restaurant_uuid", "request_id", "restaurant_city", "review_id", "page",
                    "position", "text_preview"]
    list_filter = ["restaurant__city", "restaurant__location", "page"]
    search_fields = ["request_id", "restaurant_uuid", "review_text", "review_id", "restaurant__restaurant_name",
                     "restaurant__restaurant_url"]
    readonly_fields = ["restaurant_uuid", "request_id"]
    raw_id_fields = ["restaurant"]
    list_per_page = 200

    def restaurant_city(self, obj):
        return obj.restaurant.city

    def text_preview(self, obj):
        return obj.review_text[:200] or "no text"
