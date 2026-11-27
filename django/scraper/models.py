import uuid

from django.db import models


class Location(models.Model):
    """A scraped city/location identified by a unique UUID.

    The same city can be collected more than once, so `name` is not unique.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name", "created_at"]

    def __str__(self):
        return self.name


class ScrapeRun(models.Model):
    """One city collection triggered from the dashboard."""

    run_uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)

    QUEUED = "queued"
    DISCOVERING = "discovering"
    PROCESSING = "processing"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"
    NO_RESTAURANTS = "no_restaurants_found"
    STATUS_CHOICES = [
        (QUEUED, "Queued"),
        (DISCOVERING, "Discovering"),
        (PROCESSING, "Processing"),
        (COMPLETED, "Completed"),
        (CANCELLED, "Cancelled"),
        (FAILED, "Failed"),
        (NO_RESTAURANTS, "No restaurants found"),
    ]
    ACTIVE_STATUSES = (QUEUED, DISCOVERING, PROCESSING)

    city_requested = models.CharField(max_length=200)
    location = models.ForeignKey(
        Location, on_delete=models.SET_NULL, null=True, blank=True, related_name="runs"
    )
    city = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default=QUEUED)
    cancel_requested = models.BooleanField(default=False)
    error = models.TextField(blank=True)

    # Sample runs cap discovery pages, restaurants and review pages.
    # 0 means no limit.
    is_sample = models.BooleanField(default=False)
    max_discovery_pages = models.PositiveIntegerField(default=0)
    max_restaurants = models.PositiveIntegerField(default=0)
    max_review_pages = models.PositiveIntegerField(default=0)

    discovered = models.PositiveIntegerField(default=0)
    api_reported_total = models.PositiveIntegerField(default=0)
    discovery_page = models.PositiveIntegerField(default=0)
    processing_target = models.PositiveIntegerField(default=0)
    details_passed = models.PositiveIntegerField(default=0)
    details_failed = models.PositiveIntegerField(default=0)
    jobs_done = models.PositiveIntegerField(default=0)
    jobs_failed = models.PositiveIntegerField(default=0)
    reviews_saved = models.PositiveIntegerField(default=0)
    reviews_completed = models.PositiveIntegerField(default=0)
    reviews_no_reviews = models.PositiveIntegerField(default=0)
    reviews_partial = models.PositiveIntegerField(default=0)
    reviews_failed = models.PositiveIntegerField(default=0)
    reviews_cancelled = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"#{self.pk} {self.city or self.city_requested} ({self.status})"

    @property
    def is_active(self):
        return self.status in self.ACTIVE_STATUSES

    @property
    def processed_jobs(self):
        return self.jobs_done + self.jobs_failed

    @property
    def percent(self):
        if not self.processing_target:
            return 0
        return min(100, round(100 * self.processed_jobs / self.processing_target))


class Restaurant(models.Model):
    """Restaurant details. Discovery creates the row; a worker fills in details."""

    location = models.ForeignKey(
        Location, on_delete=models.SET_NULL, null=True, blank=True, related_name="restaurants"
    )
    request_id = models.UUIDField(null=True, blank=True, editable=False, db_index=True)
    restaurant_uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    city = models.CharField(max_length=200, db_index=True)
    restaurant_url = models.URLField(max_length=1000, unique=True)
    restaurant_id = models.CharField("Zomato restaurant ID", max_length=50, blank=True)
    restaurant_name = models.TextField(blank=True)
    address = models.TextField(blank=True)
    postal_code = models.TextField(blank=True)
    mobile_number = models.TextField(blank=True)
    opening_hours = models.TextField(blank=True)
    cuisine = models.TextField(blank=True)
    rating = models.TextField(blank=True)
    reviews_count = models.TextField(blank=True)
    details_saved = models.BooleanField(default=False)

    # Review checkpoint, so an interrupted job resumes instead of starting over.
    review_status = models.CharField(max_length=40, default="pending")
    next_review_page = models.PositiveIntegerField(default=2)
    total_reviews = models.PositiveIntegerField(default=0)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["restaurant_name"]

    def __str__(self):
        return self.restaurant_name or self.restaurant_url

    @property
    def has_saved_data(self):
        return bool(
            self.details_saved
            and (
                self.reviews.exists()
                or (self.review_status == "complete" and not self.total_reviews)
            )
        )

    @property
    def display_review_status(self):
        return "completed" if self.review_status == "complete" else "in_progress"


class Review(models.Model):
    restaurant = models.ForeignKey(Restaurant, on_delete=models.CASCADE, related_name="reviews")
    restaurant_uuid = models.UUIDField(null=True, blank=True, editable=False, db_index=True)
    request_id = models.UUIDField(null=True, blank=True, editable=False, db_index=True)
    review_id = models.CharField(max_length=100)
    review_text = models.TextField(blank=True)
    page = models.PositiveIntegerField()
    position = models.PositiveIntegerField()

    class Meta:
        ordering = ["page", "position"]
        constraints = [
            models.UniqueConstraint(fields=["restaurant", "review_id"], name="unique_restaurant_review"),
        ]

    def __str__(self):
        return f"{self.restaurant} / {self.review_id}"


class Job(models.Model):
    """A Postgres-backed work queue. Workers claim rows with SKIP LOCKED."""

    DISCOVER = "discover"
    RESTAURANT = "restaurant"
    KIND_CHOICES = [(DISCOVER, "Discover URLs"), (RESTAURANT, "Restaurant")]

    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"
    STATUS_CHOICES = [
        (QUEUED, "Queued"),
        (RUNNING, "Running"),
        (DONE, "Done"),
        (FAILED, "Failed"),
        (CANCELLED, "Cancelled"),
    ]

    run = models.ForeignKey(ScrapeRun, on_delete=models.CASCADE, related_name="jobs")
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    restaurant = models.ForeignKey(
        Restaurant, on_delete=models.CASCADE, null=True, blank=True, related_name="jobs"
    )
    payload = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=QUEUED)
    attempts = models.PositiveSmallIntegerField(default=0)
    retry_at = models.DateTimeField(null=True, blank=True, db_index=True)
    stage = models.CharField(max_length=200, blank=True)
    worker = models.CharField(max_length=100, blank=True)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["id"]
        indexes = [models.Index(fields=["status", "id"])]
        constraints = [
            models.UniqueConstraint(
                fields=["run", "restaurant"],
                condition=models.Q(restaurant__isnull=False),
                name="unique_restaurant_job_per_run",
            ),
        ]

    def __str__(self):
        return f"{self.kind} job #{self.pk} ({self.status})"


class FailedRestaurant(Job):
    """Persisted admin view of restaurant jobs that needed a retry."""

    class Meta:
        verbose_name = "Failed restaurant"
        verbose_name_plural = "Failed restaurants"


class ReviewsFailed(models.Model):
    PENDING = "pending"
    QUEUED = "queued"
    COMPLETED = "completed"
    FAILED = "failed"
    STATUS_CHOICES = [
        (PENDING, "Pending"),
        (QUEUED, "Queued"),
        (COMPLETED, "Completed"),
        (FAILED, "Failed"),
    ]

    job = models.ForeignKey(Job, on_delete=models.CASCADE, related_name="failed_review_pages")
    restaurant_uuid = models.UUIDField(db_index=True)
    page_number = models.PositiveIntegerField()
    retry_count = models.PositiveSmallIntegerField(default=0)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=PENDING)
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Failed review"
        verbose_name_plural = "Failed reviews"
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["status", "page_number"])]
        constraints = [
            models.UniqueConstraint(
                fields=["restaurant_uuid", "page_number"],
                name="unique_failed_review_page",
            ),
            models.CheckConstraint(condition=models.Q(retry_count__lte=3), name="failed_review_max_retries"),
        ]

    def __str__(self):
        return f"Reviews failed: {self.restaurant_uuid} page {self.page_number} ({self.status})"
