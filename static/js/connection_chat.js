(() => {
  const root = document.querySelector("[data-connection-chat]");
  if (!root) return;

  const apiUrl = root.dataset.apiUrl;
  const status = root.querySelector("[data-chat-status]");
  const error = root.querySelector("[data-chat-error]");
  const empty = root.querySelector("[data-chat-empty]");
  const messages = root.querySelector("[data-chat-messages]");
  const refreshButton = root.querySelector("[data-chat-refresh]");
  const olderButton = root.querySelector("[data-chat-load-older]");
  const form = root.querySelector("[data-chat-form]");
  const input = root.querySelector("[data-chat-input]");
  const sendButton = root.querySelector("[data-chat-send]");
  const pageSize = 20;
  let currentPage = 1;
  let requestInProgress = false;

  const clearMessages = () => {
    while (messages.firstChild) messages.removeChild(messages.firstChild);
  };

  const showError = (text) => {
    error.textContent = text;
    error.hidden = false;
  };

  const clearError = () => {
    error.textContent = "";
    error.hidden = true;
  };

  const formatTimestamp = (value) => {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString(undefined, {
      dateStyle: "medium",
      timeStyle: "short",
    });
  };

  const renderMessage = (message) => {
    const item = document.createElement("li");
    item.dataset.messageId = message.id;
    item.className = message.is_mine
      ? "connection-chat__message connection-chat__message--mine"
      : "connection-chat__message";

    const article = document.createElement("article");
    const author = document.createElement("p");
    author.className = "connection-chat__message-author";
    author.textContent = message.is_mine ? "You" : "Other participant";

    const body = document.createElement("p");
    body.className = "connection-chat__message-body";
    body.textContent = message.body;

    const time = document.createElement("time");
    time.dateTime = message.created_at;
    time.textContent = formatTimestamp(message.created_at);

    article.append(author, body, time);
    item.appendChild(article);
    return item;
  };

  const getPage = async (pageNumber) => {
    const url = new URL(apiUrl, window.location.origin);
    url.searchParams.set("page", String(pageNumber));
    const response = await fetch(url, {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    });
    if (!response.ok) throw new Error("history");
    return response.json();
  };

  const updateHistory = async () => {
    if (requestInProgress) return;
    requestInProgress = true;
    refreshButton.disabled = true;
    olderButton.disabled = true;
    status.textContent = "Loading conversation…";
    clearError();

    try {
      const firstPage = await getPage(1);
      const lastPage = Math.max(1, Math.ceil(firstPage.count / pageSize));
      let latestMessages = firstPage.results;
      if (lastPage > 1) {
        const previousPage = lastPage === 2
          ? firstPage
          : await getPage(lastPage - 1);
        const latestPage = await getPage(lastPage);
        latestMessages = [...previousPage.results, ...latestPage.results].slice(-pageSize);
      }
      clearMessages();
      latestMessages.forEach((message) => messages.appendChild(renderMessage(message)));
      currentPage = lastPage;
      empty.hidden = firstPage.count !== 0;
      olderButton.hidden = currentPage <= 1;
      status.textContent = firstPage.count === 0
        ? "Conversation loaded."
        : `Loaded the latest ${latestMessages.length} message${latestMessages.length === 1 ? "" : "s"}.`;
      messages.scrollTop = messages.scrollHeight;
      return true;
    } catch {
      showError("Messages could not be loaded. Please try again.");
      status.textContent = "Conversation unavailable.";
      return false;
    } finally {
      requestInProgress = false;
      refreshButton.disabled = false;
      olderButton.disabled = currentPage <= 1;
    }
  };

  const loadOlder = async () => {
    if (requestInProgress || currentPage <= 1) return;
    requestInProgress = true;
    olderButton.disabled = true;
    status.textContent = "Loading older messages…";
    clearError();
    const previousHeight = messages.scrollHeight;
    const previousTop = messages.scrollTop;

    try {
      const page = await getPage(currentPage - 1);
      const displayedMessageIds = new Set(
        Array.from(
          messages.querySelectorAll("[data-message-id]"),
          (message) => message.dataset.messageId,
        ),
      );
      const fragment = document.createDocumentFragment();
      page.results.forEach((message) => {
        if (!displayedMessageIds.has(message.id)) {
          fragment.appendChild(renderMessage(message));
        }
      });
      messages.insertBefore(fragment, messages.firstChild);
      currentPage -= 1;
      olderButton.hidden = currentPage <= 1;
      status.textContent = "Older messages loaded.";
      messages.scrollTop = previousTop + messages.scrollHeight - previousHeight;
    } catch {
      showError("Older messages could not be loaded. Please try again.");
      status.textContent = "Conversation history unchanged.";
    } finally {
      requestInProgress = false;
      olderButton.disabled = currentPage <= 1;
    }
  };

  refreshButton.addEventListener("click", updateHistory);
  olderButton.addEventListener("click", loadOlder);

  if (form) {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (requestInProgress) return;

      const body = input.value.trim();
      if (!body) {
        showError("Enter a message before sending.");
        input.focus();
        return;
      }
      if (body.length > 2000) {
        showError("Messages must be 2,000 characters or fewer.");
        input.focus();
        return;
      }

      const token = form.querySelector("[name=csrfmiddlewaretoken]");
      requestInProgress = true;
      sendButton.disabled = true;
      clearError();
      status.textContent = "Sending message…";

      try {
        const response = await fetch(apiUrl, {
          method: "POST",
          credentials: "same-origin",
          headers: {
            Accept: "application/json",
            "Content-Type": "application/json",
            "X-CSRFToken": token ? token.value : "",
          },
          body: JSON.stringify({ body }),
        });
        if (!response.ok) {
          showError("Message could not be sent. It may be read-only now; your text is preserved.");
          status.textContent = "Message not sent.";
          return;
        }

        const sentMessage = await response.json();
        input.value = "";
        messages.appendChild(renderMessage(sentMessage));
        empty.hidden = true;
        status.textContent = "Message sent.";
        requestInProgress = false;
        if (!(await updateHistory())) {
          status.textContent = "Message sent. Refresh to load the latest conversation history.";
        }
      } catch {
        showError("Message could not be sent. Check your connection and try again; your text is preserved.");
        status.textContent = "Message not sent.";
      } finally {
        requestInProgress = false;
        sendButton.disabled = false;
      }
    });
  }

  updateHistory();
})();
