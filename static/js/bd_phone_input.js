(() => {
  const BENGALI_DIGITS = "০১২৩৪৫৬৭৮৯";

  const transliterate = (raw) =>
    Array.from(raw.trim())
      .map((ch) => {
        const idx = BENGALI_DIGITS.indexOf(ch);
        return idx >= 0 ? String(idx) : ch;
      })
      .join("");

  const cleanInput = (raw) => transliterate(raw).replace(/[\s().-]+/g, "");

  const normalizeForDisplay = (raw) => {
    let cleaned = cleanInput(raw);
    if (!cleaned) return { display: "", e164: "", state: "empty", message: "" };
    if (/[a-zA-Z]/.test(cleaned)) {
      return {
        display: raw.trim(),
        e164: "",
        state: "error",
        message: "Phone number must contain only digits (example: 01712345678).",
      };
    }
    if (cleaned.startsWith("00")) {
      cleaned = "+" + cleaned.slice(2);
    }
    if (cleaned.startsWith("+88001") && cleaned.length === 15) {
      cleaned = "0" + cleaned.slice(5);
    } else if (cleaned.startsWith("+8801") && cleaned.length === 14) {
      cleaned = "0" + cleaned.slice(4);
    } else if (cleaned.startsWith("8801") && cleaned.length === 13) {
      cleaned = "0" + cleaned.slice(3);
    }

    if (
      cleaned.startsWith("+880880")
      || cleaned.startsWith("880880")
      || cleaned.startsWith("+88000880")
      || (cleaned.match(/\+/g) || []).length > 1
    ) {
      return {
        display: cleaned,
        e164: "",
        state: "error",
        message: "Enter a single Bangladesh mobile number without repeating +880.",
      };
    }

    if (cleaned.startsWith("+") && !cleaned.startsWith("+880")) {
      if (/^\+[1-9][0-9]{6,14}$/.test(cleaned)) {
        return {
          display: cleaned,
          e164: cleaned,
          state: "valid",
          message: `International format: ${cleaned}`,
        };
      }
      return {
        display: cleaned,
        e164: "",
        state: "error",
        message: "Enter a valid international E.164 number or a Bangladesh 01XXXXXXXXX number.",
      };
    }

    if (cleaned.startsWith("01")) {
      if (cleaned.length < 11) {
        return {
          display: cleaned,
          e164: "",
          state: "info",
          message: "Enter 11 digits in national format (example: 01712345678).",
        };
      }
      if (cleaned.length > 11) {
        return {
          display: cleaned,
          e164: "",
          state: "error",
          message: "Bangladesh mobile numbers must be 11 digits (example: 01712345678).",
        };
      }
      if (!/^01[3-9][0-9]{8}$/.test(cleaned)) {
        return {
          display: cleaned,
          e164: "",
          state: "error",
          message: "Enter a valid Bangladesh mobile prefix (013–019, example: 01712345678).",
        };
      }
      const e164 = "+880" + cleaned.slice(1);
      return {
        display: cleaned,
        e164,
        state: "valid",
        message: `Bangladesh E.164: ${e164}`,
      };
    }

    return {
      display: cleaned,
      e164: "",
      state: "error",
      message: "Start with 01XXXXXXXXX or +8801XXXXXXXXX.",
    };
  };

  document.querySelectorAll("[data-bd-phone]").forEach((wrapper) => {
    const input = wrapper.querySelector('input[type="tel"], input[name="phone_e164"]');
    if (!input) return;
    const feedback = wrapper.parentElement?.querySelector("[data-bd-phone-feedback]");

    const update = (rewriteInput) => {
      const result = normalizeForDisplay(input.value);
      if (rewriteInput && result.display && result.display !== input.value && result.state === "valid") {
        input.value = result.display;
      }
      wrapper.dataset.phoneState = result.state;
      if (feedback) {
        feedback.textContent = result.message;
        feedback.dataset.state = result.state;
        feedback.hidden = !result.message;
      }
    };

    input.addEventListener("input", () => update(false));
    input.addEventListener("blur", () => update(true));
    input.addEventListener("paste", () => window.setTimeout(() => update(true), 0));
    if (input.value) update(true);
  });
})();
