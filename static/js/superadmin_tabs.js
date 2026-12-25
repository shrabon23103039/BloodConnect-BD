(() => {
  const root = document.querySelector("[data-sa-tabs-root]");
  if (!root) return;

  const tabs = Array.from(root.querySelectorAll('[role="tab"]'));
  const panels = Array.from(root.querySelectorAll('[role="tabpanel"]'));
  if (!tabs.length || !panels.length) return;

  const STORAGE_KEY = "bcbd.saActiveTab";

  function activate(tabId, { focus = false, updateHash = true } = {}) {
    const targetTab = tabs.find((t) => t.dataset.saTab === tabId) || tabs[0];
    const resolvedId = targetTab.dataset.saTab;

    tabs.forEach((tab) => {
      const selected = tab.dataset.saTab === resolvedId;
      tab.classList.toggle("is-active", selected);
      tab.setAttribute("aria-selected", selected ? "true" : "false");
      tab.setAttribute("tabindex", selected ? "0" : "-1");
    });

    panels.forEach((panel) => {
      const match = panel.dataset.saPanel === resolvedId;
      panel.hidden = !match;
    });

    try {
      sessionStorage.setItem(STORAGE_KEY, resolvedId);
    } catch (_) {}

    if (updateHash && window.history && window.history.replaceState) {
      window.history.replaceState(null, "", `#${resolvedId}`);
    }

    if (focus) targetTab.focus();
  }

  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => {
      activate(tab.dataset.saTab);
    });

    tab.addEventListener("keydown", (event) => {
      let nextIndex = null;
      if (event.key === "ArrowRight") nextIndex = (index + 1) % tabs.length;
      else if (event.key === "ArrowLeft") nextIndex = (index - 1 + tabs.length) % tabs.length;
      else if (event.key === "Home") nextIndex = 0;
      else if (event.key === "End") nextIndex = tabs.length - 1;
      if (nextIndex !== null) {
        event.preventDefault();
        activate(tabs[nextIndex].dataset.saTab, { focus: true });
      }
    });
  });

  const hashId = (window.location.hash || "").replace(/^#/, "");
  let savedId = "";
  try {
    savedId = sessionStorage.getItem(STORAGE_KEY) || "";
  } catch (_) {}

  const initialId =
    tabs.some((t) => t.dataset.saTab === hashId)
      ? hashId
      : tabs.some((t) => t.dataset.saTab === savedId)
      ? savedId
      : tabs[0].dataset.saTab;

  activate(initialId, { updateHash: Boolean(hashId) });
})();
