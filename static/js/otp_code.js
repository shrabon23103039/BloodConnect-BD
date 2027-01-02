(() => {
  const codeInput = document.querySelector("[data-one-time-code]");
  const status = document.querySelector("[data-otp-paste-status]");
  if (!codeInput || !status) return;

  const clearPasteFeedback = () => {
    status.textContent = "";
    codeInput.removeAttribute("aria-invalid");
  };

  codeInput.addEventListener("input", clearPasteFeedback);
  codeInput.addEventListener("paste", (event) => {
    const clipboardText = event.clipboardData?.getData("text") || "";
    const candidates = Array.from(
      clipboardText.matchAll(/(^|[^0-9])([0-9]{6})(?![0-9])/g),
      (match) => match[2]
    );
    const isBareCode = /^[0-9]{6}$/.test(clipboardText.trim());

    if (candidates.length === 1 && !isBareCode) {
      event.preventDefault();
      codeInput.value = candidates[0];
      codeInput.dispatchEvent(new Event("input", {bubbles: true}));
      status.textContent = "One six-digit code was filled. Review it, then submit.";
      return;
    }

    if (candidates.length > 1 || (!isBareCode && clipboardText.trim())) {
      event.preventDefault();
      codeInput.value = "";
      codeInput.setAttribute("aria-invalid", "true");
      status.textContent = candidates.length > 1
        ? "This message contains more than one six-digit code. Copy and paste only the correct code."
        : "No single six-digit code was found. Enter or paste one six-digit code.";
    }
  });
})();


(() => {
  const codeInput = document.querySelector("[data-one-time-code]");
  if (codeInput && !codeInput.value) {
    codeInput.focus();
  }

  const resendBtn = document.querySelector("[data-resend-button]");
  const resendLabel = document.querySelector("[data-resend-label]");
  if (!resendBtn || !resendLabel) return;

  let remaining = parseInt(resendBtn.dataset.resendCountdown || "0", 10);
  if (!Number.isFinite(remaining) || remaining <= 0) return;

  const update = () => {
    if (remaining <= 0) {
      resendBtn.disabled = false;
      resendLabel.textContent = "Resend code";
      return;
    }
    resendBtn.disabled = true;
    resendLabel.textContent = `Resend code in ${remaining}s`;
    remaining -= 1;
    window.setTimeout(update, 1000);
  };
  update();

  const resendForm = document.querySelector("[data-resend-form]");
  if (resendForm) {
    resendForm.addEventListener("submit", () => {
      resendBtn.disabled = true;
      resendBtn.setAttribute("aria-busy", "true");
      resendLabel.textContent = "Sending...";
    });
  }
})();

(() => {
  const verifyForm = document.querySelector("[data-verify-form]");
  const submitBtn = document.querySelector("[data-verify-submit]");
  const submitLabel = document.querySelector("[data-verify-submit-label]");
  if (!verifyForm || !submitBtn) return;

  verifyForm.addEventListener("submit", () => {
    submitBtn.disabled = true;
    submitBtn.setAttribute("aria-busy", "true");
    if (submitLabel) {
      submitLabel.textContent = "Verifying...";
    }
  });
})();
