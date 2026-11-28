(() => {
  document.querySelectorAll("[data-password-toggle]").forEach((button) => {
    button.addEventListener("click", () => {
      const input = document.getElementById(button.dataset.passwordToggle);
      if (!input) return;

      const show = input.type === "password";
      input.type = show ? "text" : "password";
      button.setAttribute("aria-pressed", String(show));
      const subject = input.name === "password2" || input.name === "new_password2"
        ? "confirm password"
        : "password";
      button.setAttribute("aria-label", `${show ? "Hide" : "Show"} ${subject}`);

      const label = button.querySelector("span");
      if (label) label.textContent = show ? "Hide" : "Show";
    });
  });
})();
