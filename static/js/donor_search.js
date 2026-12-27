(() => {
  const form = document.querySelector("[data-donor-search-form]");
  if (!form) return;

  const radiusButtons = Array.from(form.querySelectorAll("[data-radius]"));
  const radiusInput = form.querySelector('[data-role="radius-input"]');
  const selectedRadius = () =>
    radiusButtons.find((button) => button.getAttribute("aria-pressed") === "true");

  const setRadius = (selectedButton) => {
    radiusButtons.forEach((button) => {
      button.setAttribute("aria-pressed", String(button === selectedButton));
    });
    if (radiusInput) {
      radiusInput.value = selectedButton ? selectedButton.dataset.radius || "" : "";
    }
    document.dispatchEvent(new Event("bloodconnect:radius-changed"));
  };

  radiusButtons.forEach((button) =>
    button.addEventListener("click", () => {
      setRadius(selectedRadius() === button ? null : button);
    })
  );
})();
