"""Server-rendered account registration and session authentication views."""

import logging

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth import login as auth_login
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, IntegrityError, transaction
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme, urlencode
from django.views.decorators.http import require_http_methods, require_POST

from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.providers.google.views import oauth2_callback, oauth2_login
from allauth.socialaccount.models import SocialAccount

from apps.accounts.authentication import IdentifierBackend
from apps.accounts.forms import (
    AccountPasswordResetForm,
    IdentifierAuthenticationForm,
    PhoneResetCodeForm,
    PhoneResetIdentifierForm,
    PhoneResetSetPasswordForm,
    RegistrationForm,
    SecondaryPhoneCodeForm,
    SecondaryPhoneForm,
    VerificationCodeForm,
    VerificationIdentifierForm,
)
from apps.accounts.models import (
    AccountStatus,
    VerificationChallenge,
    VerificationChannel,
    VerificationPurpose,
)
from apps.accounts.phone_contacts import PhoneContactUnavailable, prepare_secondary_phone
from apps.accounts.privacy import mask_email_address, mask_phone_number
from apps.accounts.throttling import limited_by_ip
from apps.accounts.verification import (
    MAX_FAILED_ATTEMPTS,
    SEND_COOLDOWN_SECONDS,
    VerificationRateLimited,
    VerificationDeliveryError,
    VerificationUnavailable,
    consume_challenge,
    get_verification_provider,
    issue_challenge,
)

from apps.governance.models import ConsentSource, ConsentType, record_consent

oauth_logger = logging.getLogger("bloodconnect.oauth")
_POST_AUTH_NEXT_SESSION_KEY = "post_auth_next"
_AUTH_BACKEND_PATH = "apps.accounts.authentication.IdentifierBackend"


def _get_safe_next_url(request, raw_next: str | None) -> str:
    """Return raw_next only when it is a safe internal path for this host."""
    if not isinstance(raw_next, str):
        return ""
    candidate = raw_next.strip()
    if not candidate or not candidate.startswith("/") or candidate.startswith("//"):
        return ""
    if not url_has_allowed_host_and_scheme(
        candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return ""
    return candidate


def _extract_safe_next_url(request) -> str:
    """Extract and validate a safe internal next URL from request params or session."""
    explicit_next = request.POST.get("next") or request.GET.get("next")
    safe_explicit = _get_safe_next_url(request, explicit_next)
    if safe_explicit:
        return safe_explicit
    return _get_safe_next_url(request, request.session.get(_POST_AUTH_NEXT_SESSION_KEY, ""))


@limited_by_ip(
    scope="register", limit=5, window_seconds=3600,
    limit_setting="REGISTRATION_THROTTLE_LIMIT",
)
@require_http_methods(["GET", "POST"])
def register(request):
    next_url = _extract_safe_next_url(request)
    if request.user.is_authenticated:
        return redirect(next_url or reverse("home"))
    if next_url:
        request.session[_POST_AUTH_NEXT_SESSION_KEY] = next_url
    form = RegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        values = form.cleaned_data
        email = values.get("email")
        phone = values.get("phone_e164")
        identifier = email or phone
        verification_channel = (
            VerificationChannel.EMAIL if email else VerificationChannel.PHONE
        )
        try:
            get_verification_provider(verification_channel)
        except VerificationUnavailable:
            return render(
                request,
                "accounts/registration_unavailable.html",
                status=503,
            )

        User = get_user_model()
        existing_user = (
            User.objects.filter(email=email).first()
            if email
            else User.objects.filter(phone_e164=phone).first()
        )
        if existing_user is not None:
            if existing_user.account_status == AccountStatus.ACTIVE:
                messages.info(
                    request,
                    "An account with those details is already verified. Please sign in.",
                )
                login_url = reverse("accounts:login")
                if next_url:
                    return redirect(f"{login_url}?{urlencode({'next': next_url})}")
                return redirect(login_url)
            if existing_user.account_status != AccountStatus.PENDING:
                messages.error(
                    request,
                    "This account cannot be registered right now. Contact support if needed.",
                )
                return render(request, "accounts/register.html", {"form": form, "next": next_url})
            target_user = existing_user
            created_new = False
        else:
            target_user = None
            created_new = True

        cooldown_seconds = int(
            getattr(
                settings,
                "DEVELOPMENT_VERIFICATION_SEND_COOLDOWN_SECONDS",
                SEND_COOLDOWN_SECONDS,
            )
        )
        try:
            with transaction.atomic():
                if created_new:
                    target_user = User.objects.create_user(
                        email=email,
                        phone_e164=phone,
                        display_name=values["display_name"],
                        password=values["password1"],
                    )
                    record_consent(
                        user=target_user,
                        consent_type=ConsentType.TERMS_ACCEPTED,
                        policy_version=settings.TERMS_POLICY_VERSION,
                        granted=True,
                        source=ConsentSource.WEB,
                    )
                    record_consent(
                        user=target_user,
                        consent_type=ConsentType.PRIVACY_ACKNOWLEDGED,
                        policy_version=settings.PRIVACY_POLICY_VERSION,
                        granted=True,
                        source=ConsentSource.WEB,
                    )
                issue_challenge(target_user, VerificationPurpose.ACCOUNT)
        except VerificationDeliveryError as error:
            logging.getLogger("bloodconnect.verification").warning(
                "Registration OTP delivery failed",
                extra={
                    "event": "registration_otp_delivery_failed",
                    "request_id": getattr(request, "request_id", ""),
                    "error_type": type(error.__cause__).__name__
                    if error.__cause__
                    else type(error).__name__,
                },
            )
            form.add_error(
                None,
                "We could not send the verification code right now. Please try again.",
            )
            return render(request, "accounts/register.html", {"form": form, "next": next_url})
        except VerificationRateLimited as exc:
            request.session["verification_identifier"] = identifier
            request.session["verification_code_only"] = True
            request.session["verification_request_submitted"] = False
            request.session["verification_cooldown_until"] = (
                int(timezone.now().timestamp()) + exc.retry_after
            )
            messages.warning(
                request,
                f"A verification code was recently sent. Wait {exc.retry_after} seconds before requesting another.",
            )
            return redirect("accounts:verify")
        except (IntegrityError, ValidationError):
            form.add_error(
                None,
                "We could not complete registration with those details. Please check and try again.",
            )
            return render(request, "accounts/register.html", {"form": form, "next": next_url})

        request.session["verification_identifier"] = identifier
        request.session["verification_code_only"] = True
        request.session["verification_request_submitted"] = True
        request.session["verification_cooldown_until"] = (
            int(timezone.now().timestamp()) + cooldown_seconds
        )
        return redirect("accounts:verify")
    return render(request, "accounts/register.html", {"form": form, "next": next_url})


def registration_submitted(request):
    account_created = request.session.get("registration_created", False)
    identifier_type = request.session.get("registration_identifier_type", "")
    return render(
        request,
        "accounts/registration_submitted.html",
        {
            "account_created": account_created,
            "identifier_type": identifier_type,
        },
    )


def _find_account(identifier):
    User = get_user_model()
    if "@" in identifier:
        return User.objects.filter(email=identifier).first()
    return User.objects.filter(phone_e164=identifier).first()


@limited_by_ip(scope="verification-send", limit=5, window_seconds=3600)
@require_http_methods(["GET", "POST"])
def verification_start(request):
    initial = {}
    if request.method == "GET" and request.session.get("verification_identifier"):
        initial["identifier"] = request.session["verification_identifier"]
    form = VerificationIdentifierForm(request.POST or None, initial=initial)
    sent = request.session.pop("verification_request_submitted", False)
    if request.method == "POST" and form.is_valid():
        identifier = form.cleaned_data["identifier"]
        request.session.pop("verification_code_only", None)
        request.session["verification_identifier"] = identifier
        user = _find_account(identifier)
        if user and user.account_status == AccountStatus.PENDING:
            try:
                issue_challenge(user, VerificationPurpose.ACCOUNT)
            except VerificationDeliveryError as error:
                logging.getLogger("bloodconnect.verification").warning(
                    "Verification delivery failed",
                    extra={
                        "event": "verification_delivery_failed",
                        "request_id": getattr(request, "request_id", ""),
                        "error_type": type(error.__cause__).__name__
                        if error.__cause__
                        else type(error).__name__,
                    },
                )
            except (VerificationRateLimited, VerificationUnavailable):
                pass
        # Same response for unknown, active, rate-limited and pending accounts.
        request.session["verification_request_submitted"] = True
        return redirect("accounts:verify")
    return render(request, "accounts/verification_start.html", {"form": form, "sent": sent})


@limited_by_ip(scope="verification-attempt", limit=10, window_seconds=3600)
@require_http_methods(["GET", "POST"])
def verify_account(request):
    session_identifier = request.session.get("verification_identifier", "")
    initial = {}
    if request.method == "GET" and session_identifier:
        initial["identifier"] = session_identifier
    verification_code_only = bool(
        request.session.get("verification_code_only") and session_identifier
    )
    submitted_data = request.POST or None
    if request.method == "POST" and verification_code_only:
        submitted_data = request.POST.copy()
        submitted_data["identifier"] = session_identifier
    form = VerificationCodeForm(submitted_data, initial=initial)
    request_submitted = request.session.get("verification_request_submitted", False)
    if request.method == "POST" and form.is_valid():
        user = _find_account(form.cleaned_data["identifier"])
        if (
            user
            and user.account_status == AccountStatus.PENDING
            and consume_challenge(
                user,
                VerificationPurpose.ACCOUNT,
                form.cleaned_data["code"],
            )
        ):
            user.refresh_from_db()
            request.session.pop("verification_identifier", None)
            request.session.pop("verification_code_only", None)
            request.session.pop("verification_request_submitted", None)
            request.session.pop("verification_cooldown_until", None)
            pending_invitation = _get_safe_next_url(
                request,
                request.session.pop("pending_invitation_next", ""),
            )
            post_auth_next = _get_safe_next_url(
                request,
                request.session.pop(_POST_AUTH_NEXT_SESSION_KEY, ""),
            )
            destination = (
                pending_invitation
                if pending_invitation.startswith("/app/organization/invitations/")
                else (post_auth_next or reverse("home"))
            )
            identifier_type = "email" if user.email else "phone"
            if (
                user.account_status == AccountStatus.ACTIVE
                and user.is_active
                and IdentifierBackend().user_can_authenticate(user)
            ):
                auth_login(request, user, backend=_AUTH_BACKEND_PATH)
                messages.success(
                    request,
                    f"Your {identifier_type} has been verified and you are now signed in.",
                )
                return redirect(destination)

            messages.success(
                request,
                f"Your {identifier_type} has been verified. You can now sign in.",
            )
            if destination != reverse("home"):
                return redirect(f"{reverse('accounts:login')}?{urlencode({'next': destination})}")
            return redirect("accounts:login")

        error_msg = "The code is invalid, expired, or already used."
        if user and user.account_status == AccountStatus.PENDING:
            latest = (
                VerificationChallenge.objects.filter(
                    user=user,
                    purpose=VerificationPurpose.ACCOUNT,
                    consumed_at__isnull=True,
                )
                .order_by("-created_at")
                .first()
            )
            if latest is None or latest.expires_at <= timezone.now():
                error_msg = "This verification code has expired. Request a new code below."
            elif latest.failed_attempts >= MAX_FAILED_ATTEMPTS:
                error_msg = "Too many failed attempts. Request a new code below."
            else:
                error_msg = "The verification code is incorrect. Please check and try again."
        form.add_error(None, error_msg)

    masked_identifier = ""
    is_email_verification = True
    if session_identifier:
        if "@" in session_identifier:
            masked_identifier = mask_email_address(session_identifier)
            is_email_verification = True
        else:
            masked_identifier = mask_phone_number(session_identifier)
            is_email_verification = False

    cooldown_until = int(request.session.get("verification_cooldown_until") or 0)
    now_ts = int(timezone.now().timestamp())
    cooldown_remaining = max(0, cooldown_until - now_ts)

    return render(
        request,
        "accounts/verify.html",
        {
            "form": form,
            "request_submitted": request_submitted,
            "verification_code_only": verification_code_only,
            "masked_identifier": masked_identifier,
            "is_email_verification": is_email_verification,
            "cooldown_remaining": cooldown_remaining,
            "allow_change_email": bool(
                verification_code_only and not request.session.get("pending_invitation_next")
            ),
        },
    )


@limited_by_ip(scope="verification-send", limit=5, window_seconds=3600)
@require_POST
def verification_resend(request):
    identifier = request.session.get("verification_identifier", "")
    if not identifier:
        return redirect("accounts:verification_start")

    user = _find_account(identifier)
    cooldown_seconds = int(
        getattr(
            settings,
            "DEVELOPMENT_VERIFICATION_SEND_COOLDOWN_SECONDS",
            SEND_COOLDOWN_SECONDS,
        )
    )
    if user and user.account_status == AccountStatus.PENDING:
        try:
            issue_challenge(user, VerificationPurpose.ACCOUNT)
        except VerificationRateLimited as exc:
            request.session["verification_cooldown_until"] = (
                int(timezone.now().timestamp()) + exc.retry_after
            )
            messages.warning(
                request,
                f"Please wait {exc.retry_after} seconds before requesting another code.",
            )
            return redirect("accounts:verify")
        except VerificationDeliveryError:
            messages.error(
                request,
                "We could not resend the verification code right now. Please try again.",
            )
            return redirect("accounts:verify")
        except VerificationUnavailable:
            messages.error(
                request,
                "Verification delivery is temporarily unavailable.",
            )
            return redirect("accounts:verify")

    request.session["verification_request_submitted"] = True
    request.session["verification_cooldown_until"] = (
        int(timezone.now().timestamp()) + cooldown_seconds
    )
    messages.success(request, "A new verification code has been sent.")
    return redirect("accounts:verify")


@require_POST
def verification_change_email(request):
    if request.session.get("pending_invitation_next"):
        messages.error(request, "Invitation email addresses cannot be changed.")
        return redirect("accounts:verify")
    identifier = request.session.get("verification_identifier", "")
    if identifier:
        user = _find_account(identifier)
        if user and user.account_status == AccountStatus.PENDING:
            VerificationChallenge.objects.filter(
                user=user,
                purpose=VerificationPurpose.ACCOUNT,
                consumed_at__isnull=True,
            ).update(consumed_at=timezone.now())
    for key in (
        "verification_identifier",
        "verification_code_only",
        "verification_request_submitted",
        "verification_cooldown_until",
    ):
        request.session.pop(key, None)
    return redirect("accounts:register")


def _wants_json(request) -> bool:
    accept = request.headers.get("Accept", "")
    return (
        "application/json" in accept
        or request.headers.get("X-Requested-With") == "XMLHttpRequest"
    )


def _json_form_errors(form) -> list[str]:
    errors = []
    for field_errors in form.errors.values():
        errors.extend(str(err) for err in field_errors)
    return errors


@login_required
@limited_by_ip(
    scope="phone-contact-send",
    limit=5,
    window_seconds=3600,
    methods={"POST"},
    message="Too many phone verification requests. Please wait before trying again.",
    accessible_response=True,
    include_retry_after=False,
)
@require_http_methods(["GET", "POST"])
def add_secondary_phone(request):
    """Set an unverified secondary phone on an active email account."""
    if (
        request.user.account_status != AccountStatus.ACTIVE
        or not request.user.email
        or not request.user.email_verified_at
    ):
        raise PermissionDenied("An active verified email account is required.")

    wants_json = _wants_json(request)
    if request.user.phone_verified_at:
        if wants_json:
            return JsonResponse(
                {
                    "ok": True,
                    "already_verified": True,
                    "phone_display": mask_phone_number(request.user.phone_e164),
                }
            )
        return render(
            request,
            "accounts/secondary_phone_add.html",
            {
                "already_verified": True,
                "phone_display": mask_phone_number(request.user.phone_e164),
            },
        )

    form = SecondaryPhoneForm(
        request.POST or None,
        initial={"phone_e164": request.user.phone_e164},
    )
    if request.method == "POST":
        if form.is_valid():
            try:
                user = prepare_secondary_phone(
                    user=request.user,
                    phone_e164=form.cleaned_data["phone_e164"],
                )
                issue_challenge(user, VerificationPurpose.PHONE_CONTACT)
            except PhoneContactUnavailable:
                form.add_error(
                    "phone_e164",
                    "This number could not be used. Check the number and try again.",
                )
            except VerificationRateLimited:
                form.add_error(None, "Please wait before requesting another verification code.")
                if wants_json:
                    return JsonResponse(
                        {"ok": False, "errors": _json_form_errors(form)},
                        status=429,
                    )
            except VerificationDeliveryError as error:
                logging.getLogger("bloodconnect.verification").warning(
                    "Secondary phone verification delivery failed",
                    extra={
                        "event": "secondary_phone_verification_delivery_failed",
                        "request_id": getattr(request, "request_id", ""),
                        "error_type": type(error.__cause__).__name__
                        if error.__cause__
                        else type(error).__name__,
                    },
                )
                form.add_error(None, "We could not send a verification code. Please try again later.")
            except VerificationUnavailable:
                form.add_error(None, "We could not start phone verification. Please try again later.")
            else:
                if wants_json:
                    return JsonResponse(
                        {
                            "ok": True,
                            "phone_display": mask_phone_number(user.phone_e164),
                            "message": "A verification code was sent to the phone number you entered.",
                        }
                    )
                messages.success(
                    request,
                    "A verification code was sent to the phone number you entered.",
                )
                return redirect("accounts:phone_verify")
        if wants_json:
            return JsonResponse({"ok": False, "errors": _json_form_errors(form)}, status=400)

    return render(request, "accounts/secondary_phone_add.html", {"form": form})


@login_required
@limited_by_ip(
    scope="phone-contact-verify",
    limit=10,
    window_seconds=3600,
    methods={"POST"},
    message="Too many phone verification attempts. Please wait before trying again.",
    accessible_response=True,
    include_retry_after=False,
)
@require_http_methods(["GET", "POST"])
def verify_secondary_phone(request):
    """Verify the active account's unverified secondary phone."""
    user = request.user
    if (
        user.account_status != AccountStatus.ACTIVE
        or not user.email
        or not user.email_verified_at
    ):
        raise PermissionDenied("An active verified email account is required.")
    wants_json = _wants_json(request)
    if not user.phone_e164 or user.phone_verified_at:
        if wants_json:
            if user.phone_verified_at:
                return JsonResponse(
                    {
                        "ok": True,
                        "already_verified": True,
                        "phone_display": mask_phone_number(user.phone_e164),
                    }
                )
            return JsonResponse(
                {"ok": False, "errors": ["Request a verification code first."]},
                status=400,
            )
        return redirect("accounts:phone_add")

    challenge_exists = VerificationChallenge.objects.filter(
        user=user,
        purpose=VerificationPurpose.PHONE_CONTACT,
        channel=VerificationChannel.PHONE,
        consumed_at__isnull=True,
        expires_at__gt=timezone.now(),
        failed_attempts__lt=5,
    ).exists()
    if not challenge_exists:
        if wants_json:
            return JsonResponse(
                {"ok": False, "errors": ["Request a new verification code to continue."]},
                status=400,
            )
        messages.info(request, "Request a new verification code to continue.")
        return redirect("accounts:phone_add")

    form = SecondaryPhoneCodeForm(request.POST or None)
    if request.method == "POST":
        if form.is_valid():
            if consume_challenge(
                user,
                VerificationPurpose.PHONE_CONTACT,
                form.cleaned_data["code"],
            ):
                if wants_json:
                    return JsonResponse(
                        {
                            "ok": True,
                            "phone_verified": True,
                            "phone_display": mask_phone_number(user.phone_e164),
                            "message": "Your phone is verified. It will not be shared until you enable phone-sharing consent.",
                        }
                    )
                messages.success(
                    request,
                    "Your phone is verified. It will not be shared until you enable phone-sharing consent.",
                )
                return redirect("donors:profile")
            form.add_error(None, "The code is invalid, expired, or already used.")
        if wants_json:
            return JsonResponse({"ok": False, "errors": _json_form_errors(form)}, status=400)

    return render(
        request,
        "accounts/secondary_phone_verify.html",
        {
            "form": form,
            "phone_display": mask_phone_number(user.phone_e164),
        },
    )


@limited_by_ip(scope="phone-reset-send", limit=5, window_seconds=3600)
@require_http_methods(["GET", "POST"])
def phone_password_reset(request):
    form = PhoneResetIdentifierForm(request.POST or None)
    sent = False
    if request.method == "POST" and form.is_valid():
        user = get_user_model().objects.filter(
            phone_e164=form.cleaned_data["phone_e164"],
            email__isnull=True,
            account_status=AccountStatus.ACTIVE,
            phone_verified_at__isnull=False,
        ).first()
        if user:
            try:
                issue_challenge(user, VerificationPurpose.PASSWORD_RESET)
            except VerificationDeliveryError as error:
                logging.getLogger("bloodconnect.verification").warning(
                    "Verification delivery failed",
                    extra={
                        "event": "verification_delivery_failed",
                        "request_id": getattr(request, "request_id", ""),
                        "error_type": type(error.__cause__).__name__
                        if error.__cause__
                        else type(error).__name__,
                    },
                )
            except (VerificationRateLimited, VerificationUnavailable):
                pass
        sent = True
    return render(request, "accounts/phone_password_reset.html", {"form": form, "sent": sent})


@limited_by_ip(scope="phone-reset-attempt", limit=10, window_seconds=3600)
@require_http_methods(["GET", "POST"])
def phone_password_reset_verify(request):
    form = PhoneResetCodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = get_user_model().objects.filter(
            phone_e164=form.cleaned_data["phone_e164"],
            email__isnull=True,
            account_status=AccountStatus.ACTIVE,
            phone_verified_at__isnull=False,
        ).first()
        if (
            user
            and consume_challenge(
                user,
                VerificationPurpose.PASSWORD_RESET,
                form.cleaned_data["code"],
            )
        ):
            request.session.cycle_key()
            request.session["phone_password_reset_user_id"] = str(user.pk)
            request.session.set_expiry(300)
            return redirect("accounts:phone_password_reset_confirm")
        form.add_error(None, "The code is invalid, expired, or already used.")
    return render(request, "accounts/phone_password_reset_verify.html", {"form": form})


@require_http_methods(["GET", "POST"])
def phone_password_reset_confirm(request):
    User = get_user_model()
    user = User.objects.filter(
        pk=request.session.get("phone_password_reset_user_id"),
        account_status=AccountStatus.ACTIVE,
        phone_e164__isnull=False,
    ).first()
    if user is None:
        return redirect("accounts:phone_password_reset")

    form = PhoneResetSetPasswordForm(user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        request.session.pop("phone_password_reset_user_id", None)
        return redirect("accounts:password_reset_complete")
    return render(request, "accounts/phone_password_reset_confirm.html", {"form": form})


class ThrottledLoginView(auth_views.LoginView):
    template_name = "accounts/login.html"
    authentication_form = IdentifierAuthenticationForm
    next_page = reverse_lazy("home")

    @limited_by_ip(scope="login", limit=10, window_seconds=60, methods={"POST"})
    def dispatch(self, request, *args, **kwargs):
        if request.method == "GET":
            safe_next = _get_safe_next_url(request, request.GET.get("next"))
            if safe_next:
                request.session[_POST_AUTH_NEXT_SESSION_KEY] = safe_next
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        self.request.session.pop(_POST_AUTH_NEXT_SESSION_KEY, None)
        return super().form_valid(form)


class ThrottledPasswordResetView(auth_views.PasswordResetView):
    template_name = "accounts/password_reset_form.html"
    form_class = AccountPasswordResetForm
    email_template_name = "accounts/password_reset_email.txt"
    subject_template_name = "accounts/password_reset_subject.txt"
    success_url = reverse_lazy("accounts:password_reset_done")

    @limited_by_ip(
        scope="password-reset",
        limit=10,
        window_seconds=3600,
        limit_setting="PASSWORD_RESET_REQUEST_THROTTLE_LIMIT",
        window_setting="PASSWORD_RESET_REQUEST_THROTTLE_WINDOW_SECONDS",
        message="Too many password reset requests. Please try again later.",
        accessible_response=True,
        include_retry_after=False,
    )
    def dispatch(self, request, *args, **kwargs):
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        if settings.EMAIL_BACKEND == "django.core.mail.backends.dummy.EmailBackend":
            form.add_error(
                None,
                "Email delivery is not configured in this environment. Password reset emails cannot be sent right now.",
            )
            return self.render_to_response(self.get_context_data(form=form), status=503)
        return super().form_valid(form)


class SecurePasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    """Rotate the anonymous session before granting reset-token authority."""

    @limited_by_ip(scope="password-reset-confirm", limit=10, window_seconds=3600)
    def dispatch(self, request, *args, **kwargs):
        user = self.get_user(kwargs.get("uidb64", ""))
        token = kwargs.get("token", "")
        if (
            user is not None
            and token != self.reset_url_token
            and self.token_generator.check_token(user, token)
        ):
            request.session.cycle_key()
        return super().dispatch(request, *args, **kwargs)


@login_required
@require_http_methods(["GET"])
def google_link(request):
    """Show the explicit, authenticated Google-link action."""
    if request.user.account_status != AccountStatus.ACTIVE:
        return render(request, "accounts/google_link.html", status=403)
    linked = SocialAccount.objects.filter(
        user=request.user,
        provider="google",
    ).exists()
    return render(
        request,
        "accounts/google_link.html",
        {
            "google_account_linked": linked,
            "phone_display": mask_phone_number(request.user.phone_e164),
            "phone_verified": bool(request.user.phone_e164 and request.user.phone_verified_at),
            "can_add_phone": bool(
                request.user.email
                and request.user.email_verified_at
                and not request.user.phone_verified_at
            ),
        },
    )


@limited_by_ip(
    scope="google-oauth-start", limit=10, window_seconds=60, methods={"POST"},
    limit_setting="GOOGLE_OAUTH_START_THROTTLE_LIMIT",
)
@require_http_methods(["POST"])
def google_oauth_start(request):
    """Apply the account IP throttle before django-allauth starts OAuth."""
    if not settings.GOOGLE_OAUTH_ENABLED:
        return redirect("accounts:login")
    safe_next = _get_safe_next_url(
        request,
        request.POST.get("next") or request.GET.get("next"),
    )
    if safe_next:
        request.session[_POST_AUTH_NEXT_SESSION_KEY] = safe_next
    try:
        return oauth2_login(request)
    except (ImmediateHttpResponse, Http404, PermissionDenied):
        raise
    except Exception as error:
        oauth_logger.error(
            "Google OAuth start failed",
            extra={
                "event": "oauth_start_failed",
                "request_id": getattr(request, "request_id", ""),
                "error_type": type(error).__name__,
            },
        )
        response_status = 503 if isinstance(error, (DatabaseError, OSError)) else 400
        return render(
            request,
            "accounts/google_oauth_error.html",
            status=response_status,
        )


@limited_by_ip(scope="google-oauth-callback", limit=20, window_seconds=60)
@require_http_methods(["GET"])
def google_oauth_callback(request):
    """Bound callback traffic and delegate protocol processing to allauth."""
    try:
        return oauth2_callback(request)
    except Exception as error:
        # Keep DEBUG's technical 500 page from exposing callback/database details.
        oauth_logger.error(
            "Google OAuth callback failed",
            extra={
                "event": "oauth_callback_failed",
                "request_id": getattr(request, "request_id", ""),
                "error_type": type(error).__name__,
            },
        )
        response_status = 503 if isinstance(error, DatabaseError) else 400
        return render(
            request,
            "accounts/google_oauth_error.html",
            status=response_status,
        )
