"""Web account routes."""

from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from apps.accounts import views
from apps.accounts.forms import RevokingSetPasswordForm

app_name = "accounts"

urlpatterns = [
    path("register/", views.register, name="register"),
    path("register/submitted/", views.registration_submitted, name="registration_submitted"),
    path("verify/request/", views.verification_start, name="verification_start"),
    path("verify/", views.verify_account, name="verify"),
    path("verify/resend/", views.verification_resend, name="verification_resend"),
    path("verify/change-email/", views.verification_change_email, name="verification_change_email"),
    path("phone/add/", views.add_secondary_phone, name="phone_add"),
    path("phone/verify/", views.verify_secondary_phone, name="phone_verify"),
    path("login/", views.ThrottledLoginView.as_view(), name="login"),
    path("google/link/", views.google_link, name="google_link"),
    path("logout/", auth_views.LogoutView.as_view(next_page=reverse_lazy("home")), name="logout"),
    path("password-reset/", views.ThrottledPasswordResetView.as_view(), name="password_reset"),
    path(
        "password-reset/done/",
        auth_views.PasswordResetDoneView.as_view(
            template_name="accounts/password_reset_done.html"
        ),
        name="password_reset_done",
    ),
    path("password-reset/phone/", views.phone_password_reset, name="phone_password_reset"),
    path(
        "password-reset/phone/verify/",
        views.phone_password_reset_verify,
        name="phone_password_reset_verify",
    ),
    path(
        "password-reset/phone/confirm/",
        views.phone_password_reset_confirm,
        name="phone_password_reset_confirm",
    ),
    path(
        "password-reset/<uidb64>/<token>/",
        views.SecurePasswordResetConfirmView.as_view(
            template_name="accounts/password_reset_confirm.html",
            form_class=RevokingSetPasswordForm,
            success_url=reverse_lazy("accounts:password_reset_complete"),
        ),
        name="password_reset_confirm",
    ),
    path(
        "password-reset/complete/",
        auth_views.PasswordResetCompleteView.as_view(
            template_name="accounts/password_reset_complete.html"
        ),
        name="password_reset_complete",
    ),
]
