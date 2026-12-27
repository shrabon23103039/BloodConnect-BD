from django.urls import path

from apps.moderation import views

app_name = "moderation"

urlpatterns = [
    path("report/<uuid:connection_id>/", views.submit_connection_report, name="submit_report"),
    path("reports/", views.report_list, name="list"),
    path("reports/<uuid:report_id>/", views.report_detail, name="detail"),
    path("reports/<uuid:report_id>/transition/", views.report_transition, name="transition"),
    path("volunteer/", views.volunteer_queue, name="volunteer_queue"),
    path("volunteer/<uuid:report_id>/", views.volunteer_report_detail, name="volunteer_detail"),
    path("volunteer/<uuid:report_id>/escalate/", views.volunteer_escalate, name="volunteer_escalate"),
]
