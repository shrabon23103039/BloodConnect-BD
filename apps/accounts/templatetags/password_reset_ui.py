"""Template helpers for the email password-reset confirmation page."""

from django import template
from django.contrib.auth.password_validation import (
    CommonPasswordValidator,
    MinimumLengthValidator,
    NumericPasswordValidator,
    UserAttributeSimilarityValidator,
    get_default_password_validators,
)
from django.core.exceptions import ValidationError

register = template.Library()


@register.simple_tag
def password_reset_requirements(form):
    """Expose concise checklist rules and safe server-evaluation results."""
    password = form.data.get(form.add_prefix("new_password1"), "")
    confirmation = form.data.get(form.add_prefix("new_password2"), "")
    max_length = form.fields["new_password1"].max_length
    can_evaluate = bool(
        form.is_bound
        and password
        and password == confirmation
        and (max_length is None or len(password) <= max_length)
    )
    validators = get_default_password_validators()
    minimum_length = next(
        (
            validator.min_length
            for validator in validators
            if isinstance(validator, MinimumLengthValidator)
        ),
        8,
    )
    requirements = [
        {
            "rule": "minimum-length",
            "label": f"At least {minimum_length} characters",
            "minimum": minimum_length,
            "checked": False,
            "failed": False,
        },
        {
            "rule": "contains-number",
            "label": "Contains a number",
            "minimum": "",
            "checked": False,
            "failed": False,
        },
        {
            "rule": "contains-symbol",
            "label": "Contains a symbol",
            "minimum": "",
            "checked": False,
            "failed": False,
        },
        {
            "rule": "not-entirely-numeric",
            "label": "Not entirely numeric",
            "minimum": "",
            "checked": False,
            "failed": False,
        },
        {
            "rule": "not-common",
            "label": "Not a commonly used password",
            "minimum": "",
            "checked": False,
            "failed": False,
        },
        {
            "rule": "not-similar",
            "label": "Not too similar to your info",
            "minimum": "",
            "checked": False,
            "failed": False,
        },
    ]

    server_rules = {
        CommonPasswordValidator: "not-common",
        NumericPasswordValidator: "not-entirely-numeric",
        UserAttributeSimilarityValidator: "not-similar",
    }
    requirements_by_rule = {item["rule"]: item for item in requirements}
    for validator in validators:
        rule = next(
            (
                rule
                for validator_type, rule in server_rules.items()
                if isinstance(validator, validator_type)
            ),
            None,
        )
        if not can_evaluate or rule is None:
            continue

        requirement = requirements_by_rule[rule]
        requirement["checked"] = True
        try:
            validator.validate(password, form.user)
        except ValidationError:
            requirement["failed"] = True

    return requirements


@register.simple_tag
def password_reset_confirmation_mismatch(form):
    """Return whether Django reported its password-confirmation mismatch."""
    return any(
        error.code == "password_mismatch"
        for error in form.errors.as_data().get("new_password2", [])
    )


@register.filter
def password_reset_widget(bound_field):
    """Render reset fields with their associated UI descriptions."""
    attrs = {"class": "form-control"}
    if bound_field.name == "new_password1":
        attrs["aria-describedby"] = "password-reset-requirements"
    elif bound_field.name == "new_password2":
        attrs.update(
            {
                "aria-describedby": (
                    "password-reset-confirmation-help password-reset-confirmation-feedback"
                ),
                "data-password-confirmation": "",
            }
        )
        if any(
            error.code == "password_mismatch"
            for error in bound_field.errors.as_data()
        ):
            attrs["aria-invalid"] = "true"
    else:
        attrs = {}
    return bound_field.as_widget(attrs=attrs)
