(() => {
  "use strict";

  const STORAGE_KEY = "bcbd.sidebarCollapsed";
  const shell = document.querySelector("#app-shell");
  const sidebarToggle = document.querySelector("#app-sidebar-toggle");

  if (shell && sidebarToggle) {
    const syncToggleState = () => {
      const collapsed = shell.classList.contains("is-sidebar-collapsed");
      sidebarToggle.setAttribute("aria-expanded", String(!collapsed));
    };

    syncToggleState();
    sidebarToggle.addEventListener("click", () => {
      const nextCollapsed = !shell.classList.contains("is-sidebar-collapsed");
      shell.classList.toggle("is-sidebar-collapsed", nextCollapsed);
      syncToggleState();
      try {
        localStorage.setItem(STORAGE_KEY, String(nextCollapsed));
      } catch (e) {
        // Ignore storage errors in restricted browsing contexts.
      }
    });
  }

  const profileMenu = document.querySelector("#app-profile-menu");
  const profileTrigger = document.querySelector("#app-profile-trigger");
  const profileDropdown = document.querySelector("#app-profile-dropdown");

  if (profileMenu && profileTrigger && profileDropdown) {
    const setOpen = (open, restoreFocus = false) => {
      profileDropdown.hidden = !open;
      profileTrigger.setAttribute("aria-expanded", String(open));
      profileMenu.classList.toggle("is-open", open);
      if (!open && restoreFocus) {
        profileTrigger.focus();
      }
    };

    profileTrigger.addEventListener("click", (event) => {
      event.stopPropagation();
      setOpen(profileDropdown.hidden);
    });

    profileDropdown.querySelectorAll("a[role='menuitem']").forEach((item) => {
      item.addEventListener("click", () => setOpen(false));
    });

    document.addEventListener("click", (event) => {
      if (!profileDropdown.hidden && !profileMenu.contains(event.target)) {
        setOpen(false);
      }
    });

    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !profileDropdown.hidden) {
        event.preventDefault();
        setOpen(false, true);
      }
    });
  }

  const drawer = document.querySelector("#mobile-app-navigation");
  if (!drawer) {
    return;
  }

  drawer.querySelectorAll("a.app-nav-link[data-bs-dismiss='offcanvas']").forEach((link) => {
    link.addEventListener("click", (event) => {
      event.preventDefault();
      const destination = link.href;
      const offcanvas = window.bootstrap?.Offcanvas.getInstance(drawer);
      offcanvas?.hide();
      window.location.assign(destination);
    });
  });

  drawer.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      const offcanvas = window.bootstrap?.Offcanvas.getInstance(drawer);
      if (offcanvas) {
        event.preventDefault();
        offcanvas.hide();
        document.querySelector(".app-menu-toggle")?.focus();
      }
    }
  });
})();
