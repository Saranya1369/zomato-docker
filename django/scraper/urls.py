from django.urls import path, re_path

from . import api, views

urlpatterns = [
    path("", views.home, name="home"),
    path("queue/", views.queue_dashboard, name="queue_dashboard"),
    path("runs/<int:pk>/", views.run_detail, name="run_detail"),
    path("runs/<int:pk>/cancel/", views.run_cancel, name="run_cancel"),
    path("runs/<int:pk>/csv/", views.run_csv, name="run_csv"),
    path("cities/<str:city>/csv/", views.city_csv, name="city_csv"),
    path("restaurants/<int:pk>/", views.restaurant_detail, name="restaurant_detail"),
    re_path(r"^api/?$", api.api_root, name="api_root"),
    re_path(r"^api/health/?$", api.health, name="api_health"),
    re_path(r"^api/summary/?$", api.summary, name="api_summary"),
    re_path(r"^api/runs/?$", api.runs, name="api_runs"),
    re_path(r"^api/runs/(?P<pk>\d+)/?$", api.run_detail, name="api_run_detail"),
    re_path(r"^api/runs/(?P<pk>\d+)/cancel/?$", api.run_cancel, name="api_run_cancel"),
    re_path(r"^api/runs/(?P<pk>\d+)/retry-restaurants/?$", api.run_retry_restaurants, name="api_retry_restaurants"),
    re_path(r"^api/runs/(?P<pk>\d+)/restaurants/(?P<restaurant_id>\d+)/retry-reviews/?$", api.restaurant_retry_reviews, name="api_retry_reviews"),
    re_path(r"^api/restaurants/(?P<pk>\d+)/failure-runs/?$", api.restaurant_failure_runs, name="api_restaurant_failure_runs"),
    re_path(r"^api/runs/(?P<pk>\d+)/csv/?$", views.run_csv, name="api_run_csv"),
    re_path(r"^api/locations/?$", api.locations_list, name="api_locations"),
    re_path(
        r"^api/locations/(?P<id>[0-9a-fA-F-]+)/restaurants/?$",
        api.location_restaurants,
        name="api_location_restaurants",
    ),
    re_path(r"^api/restaurants/?$", api.restaurants_list, name="api_restaurants"),
    re_path(
        r"^api/restaurants/(?P<pk>\d+)/?$",
        api.restaurant_detail,
        name="api_restaurant_detail",
    ),
    re_path(r"^api/queue/?$", api.queue_dashboard, name="api_queue"),
    re_path(r"^api/cities/?$", api.cities_list, name="api_cities"),
    re_path(r"^api/cities/(?P<city>.+?)/csv/?$", views.city_csv, name="api_city_csv"),
]
