from django.urls import path

from apps.organizations import views

app_name = "organizations"

urlpatterns = [
    path("", views.organization_dashboard, name="dashboard"),
    path("register/", views.organization_register, name="register"),
    path("invitations/<str:token>/", views.accept_invitation, name="accept_invitation"),
    path("needs/add/", views.organization_add_need, name="add_need"),
    path(
        "needs/<uuid:need_id>/<str:target_status>/",
        views.organization_transition_need,
        name="transition_need",
    ),
    path("inventory/update/", views.organization_update_inventory, name="update_inventory"),
    path("members/add/", views.organization_add_member, name="add_member"),
    path(
        "members/<uuid:member_id>/remove/",
        views.organization_remove_member,
        name="remove_member",
    ),
]
