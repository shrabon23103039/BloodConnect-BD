(() => {
  const form = document.querySelector("[data-password-reset-form]");
  if (!form) return;

  const passwordInput = form.querySelector("[name='new_password1']");
  const confirmationInput = form.querySelector("[name='new_password2']");
  const feedback = form.querySelector("[data-confirmation-feedback]");
  const serverMismatchError = form.querySelector("[data-server-mismatch-error]");
  const requirements = Array.from(
    form.querySelectorAll("[data-password-requirement]")
  );
  let submitted = form.dataset.submitted === "true";
  let confirmationInteracted = false;
  let userEdited = false;
  let serverStateCurrent = submitted;

  const setRequirementState = (item, state, satisfied) => {
    item.dataset.state = state;
    const status = item.querySelector("[data-requirement-status]");
    if (status) {
      const label = item.querySelector(".password-reset-requirement__label").textContent;
      status.textContent = `${label}: ${satisfied ? "satisfied" : "not yet satisfied"}`;
    }
  };

  const updateRequirements = () => {
    if (!passwordInput) return;
    const value = passwordInput.value;

    requirements.forEach((item) => {
      const rule = item.dataset.passwordRule;
      const serverChecked = serverStateCurrent && item.dataset.serverChecked === "true";
      const serverFailed = serverChecked && item.dataset.serverFailed === "true";
      if (rule === "not-common" || rule === "not-similar") {
        setRequirementState(
          item,
          serverChecked && !serverFailed ? "met" : "neutral",
          serverChecked && !serverFailed
        );
        return;
      }

      let met = false;
      let hasValue = value.length > 0;
      if (rule === "minimum-length") {
        met = hasValue && Array.from(value).length >= Number(item.dataset.minimum);
      } else if (rule === "contains-number") {
        met = hasValue && /\p{N}/u.test(value);
      } else if (rule === "contains-symbol") {
        met = hasValue && /[\p{P}\p{S}]/u.test(value);
      } else if (rule === "not-entirely-numeric") {
        met = hasValue && !/^\p{N}+$/u.test(value);
      }

      if (met) {
        setRequirementState(item, "met", true);
      } else {
        setRequirementState(item, "neutral", false);
      }
    });
  };

  const updateConfirmation = () => {
    if (!passwordInput || !confirmationInput || !feedback) return;
    const showFeedback = confirmationInteracted || submitted;
    const hasValue = passwordInput.value.length > 0 || confirmationInput.value.length > 0;
    const mismatch = passwordInput.value !== confirmationInput.value;
    const shouldShowMismatch = showFeedback && hasValue && mismatch;

    if (serverMismatchError && userEdited) {
      serverMismatchError.hidden = true;
    }

    if (shouldShowMismatch) {
      feedback.textContent = "Passwords do not match.";
      feedback.hidden = false;
      confirmationInput.setAttribute("aria-invalid", "true");
    } else {
      feedback.textContent = "";
      feedback.hidden = true;
      if (!serverMismatchError || serverMismatchError.hidden || !showFeedback) {
        confirmationInput.removeAttribute("aria-invalid");
      }
    }
  };

  passwordInput?.addEventListener("input", () => {
    userEdited = true;
    submitted = false;
    serverStateCurrent = false;
    updateRequirements();
    updateConfirmation();
  });
  confirmationInput?.addEventListener("input", () => {
    userEdited = true;
    confirmationInteracted = true;
    submitted = false;
    updateConfirmation();
  });
  confirmationInput?.addEventListener("blur", () => {
    confirmationInteracted = true;
    updateConfirmation();
  });

  form.addEventListener("submit", () => {
    submitted = true;
    updateRequirements();
    updateConfirmation();
  });

  updateRequirements();
  updateConfirmation();
})();
