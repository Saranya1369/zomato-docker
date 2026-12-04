from rest_framework import serializers

from .models import Job, Location, Restaurant, Review, ScrapeRun


class CreateRunSerializer(serializers.Serializer):
    city = serializers.CharField(trim_whitespace=True)


class RunSerializer(serializers.ModelSerializer):
    """Run progress shared by history, run detail and the queue dashboard."""

    created_at = serializers.DateTimeField(format=None, read_only=True)
    finished_at = serializers.DateTimeField(format=None, read_only=True, allow_null=True)
    location_id = serializers.UUIDField(read_only=True, allow_null=True)
    location_name = serializers.CharField(source="location.name", read_only=True, allow_null=True)
    urls_stored = serializers.SerializerMethodField()
    percent = serializers.SerializerMethodField()

    class Meta:
        model = ScrapeRun
        fields = (
            "id", "run_uuid", "city_requested", "city", "status", "cancel_requested",
            "error", "discovered", "api_reported_total", "discovery_page",
            "processing_target", "details_passed", "details_failed", "jobs_done",
            "jobs_failed", "reviews_saved", "reviews_completed", "reviews_no_reviews",
            "reviews_partial", "reviews_failed", "reviews_cancelled", "created_at",
            "finished_at", "location_id", "location_name", "urls_stored", "percent",
        )
        read_only_fields = fields

    def get_urls_stored(self, run):
        # Only the detail view supplies this count; listings historically return null.
        return self.context.get("urls_stored")

    def get_percent(self, run):
        # Preserve the API's discovery-aware denominator and half-up rounding.
        # ScrapeRun.percent uses a different formula for the HTML interface.
        denominator = max(run.processing_target, run.discovered, run.jobs_done + run.jobs_failed)
        if not denominator:
            return 0
        return min(100, int(100.0 * (run.jobs_done + run.jobs_failed) / denominator + 0.5))


class JobSerializer(serializers.ModelSerializer):
    """Flatten related run/restaurant data without querying inside the serializer."""

    created_at = serializers.DateTimeField(format=None, read_only=True)
    started_at = serializers.DateTimeField(format=None, read_only=True, allow_null=True)
    finished_at = serializers.DateTimeField(format=None, read_only=True, allow_null=True)
    run_id = serializers.IntegerField(read_only=True)
    run_city = serializers.CharField(source="run.city_requested", read_only=True)
    restaurant_id = serializers.IntegerField(read_only=True, allow_null=True)
    zomato_restaurant_id = serializers.CharField(source="restaurant.restaurant_id", read_only=True, default="")
    restaurant_name = serializers.CharField(source="restaurant.restaurant_name", read_only=True, default="")
    restaurant_url = serializers.CharField(source="restaurant.restaurant_url", read_only=True, default="")
    request_id = serializers.UUIDField(source="restaurant.request_id", read_only=True, allow_null=True)
    restaurant_uuid = serializers.UUIDField(source="restaurant.restaurant_uuid", read_only=True, allow_null=True)
    restaurant_city = serializers.CharField(source="restaurant.city", read_only=True, default="")
    rating = serializers.CharField(source="restaurant.rating", read_only=True, default="")
    cuisine = serializers.CharField(source="restaurant.cuisine", read_only=True, default="")
    mobile_number = serializers.CharField(source="restaurant.mobile_number", read_only=True, default="")
    address = serializers.CharField(source="restaurant.address", read_only=True, default="")
    postal_code = serializers.CharField(source="restaurant.postal_code", read_only=True, default="")
    opening_hours = serializers.CharField(source="restaurant.opening_hours", read_only=True, default="")
    review_status = serializers.CharField(source="restaurant.review_status", read_only=True, default="")
    total_reviews = serializers.IntegerField(source="restaurant.total_reviews", read_only=True, default=0)
    saved_reviews = serializers.SerializerMethodField()

    class Meta:
        model = Job
        fields = (
            "id", "kind", "status", "stage", "worker", "attempts", "error",
            "created_at", "started_at", "finished_at", "run_id", "run_city",
            "restaurant_id", "zomato_restaurant_id", "restaurant_name", "restaurant_url",
            "request_id", "restaurant_uuid", "restaurant_city", "rating", "cuisine",
            "mobile_number", "address", "postal_code", "opening_hours", "review_status",
            "total_reviews", "saved_reviews",
        )
        read_only_fields = fields

    def get_saved_reviews(self, job):
        return getattr(job, "saved_reviews", 0) or 0


class LocationSerializer(serializers.ModelSerializer):
    """Location summary using the annotations supplied by the list API."""

    created_at = serializers.DateTimeField(format=None, read_only=True)
    restaurants = serializers.IntegerField(source="restaurant_count", read_only=True)
    latest_run_uuid = serializers.UUIDField(read_only=True, allow_null=True)

    class Meta:
        model = Location
        fields = ("id", "name", "created_at", "restaurants", "latest_run_uuid")
        read_only_fields = fields


class ReviewSerializer(serializers.ModelSerializer):
    """Review fields returned alongside restaurant details."""

    class Meta:
        model = Review
        fields = (
            "id", "review_id", "review_text", "page", "position",
            "request_id", "restaurant_uuid",
        )
        read_only_fields = fields


class RestaurantSerializer(serializers.ModelSerializer):
    """Full restaurant detail, retaining the existing detail response keys."""

    location_id = serializers.UUIDField(read_only=True, allow_null=True)
    location_name = serializers.CharField(source="location.name", read_only=True, allow_null=True)
    # Let the response renderer handle datetimes, as it did before serializers.
    updated_at = serializers.DateTimeField(format=None, read_only=True)

    class Meta:
        model = Restaurant
        fields = (
            "id", "request_id", "restaurant_uuid", "city", "restaurant_url",
            "restaurant_id", "restaurant_name", "address", "postal_code",
            "mobile_number", "opening_hours", "cuisine", "rating", "reviews_count",
            "details_saved", "review_status", "next_review_page", "total_reviews",
            "updated_at", "location_id", "location_name",
        )
        read_only_fields = fields


class RestaurantListSerializer(RestaurantSerializer):
    """Compact list response; its public Zomato ID key differs from detail."""

    zomato_restaurant_id = serializers.CharField(source="restaurant_id", read_only=True)
    saved_reviews = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Restaurant
        fields = (
            "id", "restaurant_name", "restaurant_url", "zomato_restaurant_id",
            "city", "rating", "cuisine", "reviews_count", "details_saved",
            "review_status", "updated_at", "saved_reviews", "location_name",
        )
        read_only_fields = fields


class LocationRestaurantSerializer(RestaurantListSerializer):
    """Location dashboard response, including contact and request identifiers."""

    class Meta:
        model = Restaurant
        fields = (
            "id", "restaurant_name", "restaurant_url", "zomato_restaurant_id",
            "city", "rating", "cuisine", "mobile_number", "address", "postal_code",
            "opening_hours", "request_id", "restaurant_uuid", "reviews_count",
            "details_saved", "review_status", "updated_at", "saved_reviews",
        )
        read_only_fields = fields
