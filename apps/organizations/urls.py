from django.urls import path

from apps.organizations import views

app_name = "organizations"

urlpatterns = [
    path("", views.organization_dashboard, name="dashboard"),
    path("register/", views.organization_register, name="register"),
    path("needs/add/", views.organization_add_need, name="add_need"),
    path("inventory/update/", views.organization_update_inventory, name="update_inventory"),
    path("members/add/", views.organization_add_member, name="add_member"),
]
