(() => {
  const container = document.querySelector("[data-inline-phone]");
  if (!container) return;

  const form = document.getElementById("profile-edit-form");
  const csrfInput = form ? form.querySelector('input[name="csrfmiddlewaretoken"]') : null;
  const addUrl = container.dataset.phoneAddUrl;
  const verifyUrl = container.dataset.phoneVerifyUrl;

  const entryPanel = container.querySelector('[data-role="phone-entry-panel"]');
  const verifiedPanel = container.querySelector('[data-role="phone-verified-panel"]');
  const verifiedDisplay = container.querySelector('[data-role="phone-verified-display"]');
  const phoneInput = container.querySelector('[data-role="inline-phone-input"]');
  const sendButton = container.querySelector('[data-role="send-phone-code"]');
  const resendButton = container.querySelector('[data-role="resend-phone-code"]');
  const changeButton = container.querySelector('[data-role="change-phone-number"]');
  const otpPanel = container.querySelector('[data-role="phone-otp-panel"]');
  const otpTarget = container.querySelector('[data-role="phone-otp-target"]');
  const codeInput = container.querySelector('[data-role="inline-phone-code"]');
  const verifyButton = container.querySelector('[data-role="verify-phone-code"]');
  const phoneError = container.querySelector('[data-role="phone-error"]');
  const otpError = container.querySelector('[data-role="phone-otp-error"]');
  const statusEl = container.querySelector('[data-role="phone-status"]');

  const phoneShareCheckbox = document.getElementById("id_phone_share_after_accept");
  const phoneShareHelp = document.querySelector('[data-role="phone-share-help"]');
  const preferredMethodSelect = document.querySelector('select[name="preferred_contact_method"]');

  const setError = (el, message) => {
    if (!el) return;
    el.textContent = message || "";
    el.hidden = !message;
  };

  const setStatus = (message) => {
    if (!statusEl) return;
    statusEl.textContent = message || "";
  };

  const extractErrors = (data, fallback) => {
    if (data && Array.isArray(data.errors) && data.errors.length) {
      return data.errors.join(" ");
    }
    return fallback;
  };

  const postJson = async (url, payload) => {
    const body = new URLSearchParams(payload);
    const response = await fetch(url, {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
        "X-CSRFToken": csrfInput ? csrfInput.value : "",
        "X-Requested-With": "XMLHttpRequest",
      },
      body: body.toString(),
      credentials: "same-origin",
    });
    let data = null;
    try {
      data = await response.json();
    } catch {
      data = null;
    }
    return { response, data };
  };

  const markVerified = (phoneDisplay) => {
    if (verifiedDisplay && phoneDisplay) {
      verifiedDisplay.textContent = phoneDisplay;
    }
    if (entryPanel) entryPanel.hidden = true;
    if (verifiedPanel) verifiedPanel.hidden = false;
    if (phoneShareCheckbox) {
      phoneShareCheckbox.disabled = false;
    }
    if (phoneShareHelp) {
      phoneShareHelp.textContent = "Phone sharing requires a current grant in Privacy settings and only happens after you accept a contact request. In-app chat is available after acceptance regardless of phone sharing.";
    }
    if (
      preferredMethodSelect &&
      !preferredMethodSelect.querySelector('option[value="PHONE_AFTER_ACCEPT"]')
    ) {
      const option = document.createElement("option");
      option.value = "PHONE_AFTER_ACCEPT";
      option.textContent = "Phone after acceptance";
      preferredMethodSelect.appendChild(option);
    }
  };

  const sendCode = async () => {
    if (!phoneInput || !addUrl) return;
    setError(phoneError, "");
    setError(otpError, "");
    setStatus("");
    const phoneValue = phoneInput.value.trim();
    if (!phoneValue) {
      setError(phoneError, "Enter a phone number to verify.");
      phoneInput.focus();
      return;
    }

    if (sendButton) sendButton.disabled = true;
    if (resendButton) resendButton.disabled = true;
    try {
      const { response, data } = await postJson(addUrl, { phone_e164: phoneValue });
      if (response.status === 429) {
        setError(phoneError, "Too many phone verification requests. Please wait before trying again.");
        return;
      }
      if (!response.ok || !data || !data.ok) {
        setError(phoneError, extractErrors(data, "Could not send verification code. Check the number and try again."));
        return;
      }
      if (data.already_verified) {
        markVerified(data.phone_display);
        return;
      }
      if (otpTarget && data.phone_display) {
        otpTarget.textContent = data.phone_display;
      }
      if (otpPanel) otpPanel.hidden = false;
      setStatus(data.message || "A verification code was sent.");
      if (codeInput) {
        codeInput.value = "";
        codeInput.focus();
      }
    } catch {
      setError(phoneError, "We could not send a verification code. Please try again.");
    } finally {
      if (sendButton) sendButton.disabled = false;
      if (resendButton) resendButton.disabled = false;
    }
  };

  const verifyCode = async () => {
    if (!codeInput || !verifyUrl) return;
    setError(otpError, "");
    const codeValue = codeInput.value.trim();
    if (!/^[0-9]{6}$/.test(codeValue)) {
      setError(otpError, "Enter the six-digit code.");
      codeInput.focus();
      return;
    }

    if (verifyButton) verifyButton.disabled = true;
    try {
      const { response, data } = await postJson(verifyUrl, { code: codeValue });
      if (response.status === 429) {
        setError(otpError, "Too many phone verification attempts. Please wait before trying again.");
        return;
      }
      if (!response.ok || !data || !data.ok) {
        setError(otpError, extractErrors(data, "The code is invalid, expired, or already used."));
        return;
      }
      markVerified(data.phone_display);
    } catch {
      setError(otpError, "Could not verify the code. Please try again.");
    } finally {
      if (verifyButton) verifyButton.disabled = false;
    }
  };

  if (sendButton) {
    sendButton.addEventListener("click", sendCode);
  }
  if (resendButton) {
    resendButton.addEventListener("click", sendCode);
  }
  if (verifyButton) {
    verifyButton.addEventListener("click", verifyCode);
  }
  if (changeButton) {
    changeButton.addEventListener("click", () => {
      if (otpPanel) otpPanel.hidden = true;
      setError(otpError, "");
      setStatus("");
      if (phoneInput) phoneInput.focus();
    });
  }
  if (phoneInput) {
    phoneInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        sendCode();
      }
    });
  }
  if (codeInput) {
    codeInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        verifyCode();
      }
    });
  }

  const neverDonatedCheckbox = document.querySelector('[data-role="never-donated-checkbox"]');
  const lastDonationInput = document.querySelector('input[name="last_donation_date"]');
  if (neverDonatedCheckbox && lastDonationInput) {
    neverDonatedCheckbox.addEventListener("change", () => {
      if (neverDonatedCheckbox.checked) {
        lastDonationInput.value = "";
      }
    });
    lastDonationInput.addEventListener("input", () => {
      if (lastDonationInput.value) {
        neverDonatedCheckbox.checked = false;
      }
    });
  }
})();
