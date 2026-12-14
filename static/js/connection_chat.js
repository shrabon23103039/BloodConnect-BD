(() => {
  const sidebar = document.querySelector("[data-chat-sidebar]");
  if (sidebar) {
    const filterButtons = Array.from(sidebar.querySelectorAll("[data-chat-filter]"));
    const searchInput = sidebar.querySelector("[data-chat-search]");
    const items = Array.from(sidebar.querySelectorAll("[data-chat-item]"));
    const emptyNotice = sidebar.querySelector("[data-chat-filter-empty]");
    let activeFilter = "all";

    const applyFilters = () => {
      const query = (searchInput?.value || "").trim().toLowerCase();
      let visibleCount = 0;
      items.forEach((item) => {
        const matchesTab = activeFilter === "all"
          || (activeFilter === "unread" && Number(item.dataset.chatUnreadCount || "0") > 0)
          || item.dataset.chatState === activeFilter;
        const matchesQuery = !query || (item.dataset.chatSearchText || "").includes(query);
        const visible = matchesTab && matchesQuery;
        item.hidden = !visible;
        if (visible) visibleCount += 1;
      });
      if (emptyNotice) {
        emptyNotice.hidden = visibleCount > 0 || items.length === 0;
      }
    };

    filterButtons.forEach((button) => {
      button.addEventListener("click", () => {
        activeFilter = button.dataset.chatFilter || "all";
        filterButtons.forEach((btn) => {
          const isCurrent = btn === button;
          btn.classList.toggle("is-active", isCurrent);
          btn.setAttribute("aria-selected", String(isCurrent));
        });
        applyFilters();
      });
    });

    searchInput?.addEventListener("input", applyFilters);
  }

  const root = document.querySelector("[data-connection-chat]");
  if (!root) return;

  const connectionId = root.dataset.connectionId || "";
  const otherParticipantName = root.dataset.otherParticipantName || "Other participant";
  const apiUrl = root.dataset.apiUrl;
  const wsPath = root.dataset.wsUrl || "";
  const wsStatusBadge = root.querySelector("[data-chat-ws-status]");
  const status = root.querySelector("[data-chat-status]");
  const error = root.querySelector("[data-chat-error]");
  const empty = root.querySelector("[data-chat-empty]");
  const messages = root.querySelector("[data-chat-messages]");
  const newIndicator = root.querySelector("[data-chat-new-indicator]");
  const refreshButton = root.querySelector("[data-chat-refresh]");
  const olderButton = root.querySelector("[data-chat-load-older]");
  const form = root.querySelector("[data-chat-form]");
  const input = root.querySelector("[data-chat-input]");
  const sendButton = root.querySelector("[data-chat-send]");
  const charCountEl = root.querySelector("[data-chat-char-count]");
  const pageSize = 20;
  const basePollIntervalMs = 4000;
  const maxPollIntervalMs = 12000;
  const baseWsReconnectMs = 1000;
  const maxWsReconnectMs = 15000;
  let currentPage = 1;
  let requestInProgress = false;
  let pollTimerId = null;
  let consecutivePollErrors = 0;
  let socket = null;
  let wsReconnectTimerId = null;
  let wsReconnectAttempts = 0;
  let wsEverConnected = false;
  let wsShouldReconnect = true;
  let pendingWsSend = null;
  let currentOptimisticEl = null;

  const setWsState = (state, labelOverride = null) => {
    if (!wsStatusBadge) return;
    wsStatusBadge.classList.remove("is-connected", "is-reconnecting", "is-offline");
    if (state === "connected") {
      wsStatusBadge.classList.add("is-connected");
      wsStatusBadge.textContent = labelOverride || "Connected";
    } else if (state === "reconnecting") {
      wsStatusBadge.classList.add("is-reconnecting");
      wsStatusBadge.textContent = labelOverride || "Reconnecting";
    } else {
      wsStatusBadge.classList.add("is-offline");
      wsStatusBadge.textContent = labelOverride || "Offline";
    }
  };

  const clearMessages = () => {
    while (messages.firstChild) messages.removeChild(messages.firstChild);
  };

  const getDisplayedMessageIds = () => new Set(
    Array.from(
      messages.querySelectorAll("[data-message-id]"),
      (item) => item.dataset.messageId,
    ),
  );

  const getLatestMessageId = () => {
    const items = messages.querySelectorAll("[data-message-id]");
    return items.length > 0 ? items[items.length - 1].dataset.messageId : null;
  };

  const isNearBottom = () => (
    messages.scrollHeight - messages.scrollTop - messages.clientHeight < 72
  );

  const scrollToBottom = () => {
    messages.scrollTop = messages.scrollHeight;
    window.requestAnimationFrame(() => {
      messages.scrollTop = messages.scrollHeight;
    });
    if (newIndicator) {
      newIndicator.hidden = true;
    }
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
    return date.toLocaleTimeString(undefined, {
      timeStyle: "short",
    });
  };

  const formatSidebarTime = (value) => {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    return date.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    });
  };

  const updateSidebarConversation = (msg, clearUnread = false) => {
    if (!sidebar || !connectionId) return;
    const item = sidebar.querySelector(`[data-chat-connection-id="${connectionId}"]`);
    if (!item) return;
    const preview = item.querySelector("[data-chat-preview]");
    if (preview && msg?.body) {
      const text = msg.body.length > 64 ? `${msg.body.slice(0, 61)}...` : msg.body;
      preview.textContent = `Latest: ${text}`;
    }
    const timeEl = item.querySelector("[data-chat-time]");
    if (timeEl && msg?.created_at) {
      timeEl.dateTime = msg.created_at;
      timeEl.textContent = formatSidebarTime(msg.created_at) || timeEl.textContent;
    }
    const unreadEl = item.querySelector("[data-chat-unread]");
    if (unreadEl && clearUnread) {
      unreadEl.textContent = "0";
      unreadEl.hidden = true;
      item.dataset.chatUnreadCount = "0";
    }
  };

  const createDeliverySvg = (state) => {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 16 16");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    if (state === "pending") {
      path.setAttribute("d", "M8 4v4l2.5 1.5M14 8a6 6 0 1 1-12 0 6 6 0 0 1 12 0Z");
    } else if (state === "failed") {
      path.setAttribute("d", "M8 5v4m0 2.5h.01M14 8a6 6 0 1 1-12 0 6 6 0 0 1 12 0Z");
    } else {
      path.setAttribute("d", "M3.2 8.4 6.3 11.4 12.8 4.8");
    }
    svg.appendChild(path);
    return svg;
  };

  const setDeliveryIndicator = (deliveryEl, state) => {
    if (!deliveryEl) return;
    while (deliveryEl.firstChild) deliveryEl.removeChild(deliveryEl.firstChild);
    deliveryEl.appendChild(createDeliverySvg(state));
    if (state === "pending") {
      deliveryEl.setAttribute("aria-label", "Sending");
      deliveryEl.setAttribute("title", "Sending…");
    } else if (state === "failed") {
      deliveryEl.setAttribute("aria-label", "Failed to send");
      deliveryEl.setAttribute("title", "Failed to send");
    } else {
      deliveryEl.setAttribute("aria-label", "Sent");
      deliveryEl.setAttribute("title", "Sent");
    }
  };

  const renderMessage = (message, deliveryState = null) => {
    const item = document.createElement("li");
    if (message.id) {
      item.dataset.messageId = message.id;
    }
    if (message.optimisticKey) {
      item.dataset.optimisticKey = message.optimisticKey;
    }
    item.className = message.is_mine
      ? "connection-chat__message connection-chat__message--mine"
      : "connection-chat__message";
    if (deliveryState === "pending") item.classList.add("is-pending");
    if (deliveryState === "failed") item.classList.add("is-failed");

    const article = document.createElement("article");
    if (!message.is_mine) {
      const author = document.createElement("p");
      author.className = "connection-chat__message-author";
      author.textContent = otherParticipantName;
      article.appendChild(author);
    }

    const body = document.createElement("p");
    body.className = "connection-chat__message-body";
    body.textContent = message.body;

    const metaRow = document.createElement("div");
    metaRow.className = "connection-chat__meta-row";

    const time = document.createElement("time");
    time.dateTime = message.created_at;
    time.textContent = formatTimestamp(message.created_at);
    metaRow.appendChild(time);

    if (message.is_mine) {
      const delivery = document.createElement("span");
      delivery.className = "connection-chat__delivery";
      setDeliveryIndicator(delivery, deliveryState || "sent");
      metaRow.appendChild(delivery);
    }

    article.append(body, metaRow);
    item.appendChild(article);
    return item;
  };

  const promoteOptimisticMessage = (optimisticEl, confirmedMsg) => {
    if (!optimisticEl) return false;
    optimisticEl.dataset.messageId = confirmedMsg.id;
    delete optimisticEl.dataset.optimisticKey;
    optimisticEl.classList.remove("is-pending", "is-failed");
    const timeEl = optimisticEl.querySelector("time");
    if (timeEl) {
      timeEl.dateTime = confirmedMsg.created_at;
      timeEl.textContent = formatTimestamp(confirmedMsg.created_at);
    }
    const deliveryEl = optimisticEl.querySelector(".connection-chat__delivery");
    setDeliveryIndicator(deliveryEl, "sent");
    return true;
  };

  const formatDateLabel = (value) => {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    return date.toLocaleDateString(undefined, { dateStyle: "medium" });
  };

  const syncMessageGrouping = () => {
    const groupWindowMs = 5 * 60 * 1000;
    const msgNodes = [];
    const flushGroup = (group) => {
      if (group.length === 0) return;
      group.forEach((el, idx) => {
        el.classList.remove("is-grouped", "is-group-single", "is-group-first", "is-group-middle", "is-group-last");
        if (group.length === 1) {
          el.classList.add("is-group-single");
        } else if (idx === 0) {
          el.classList.add("is-group-first");
        } else if (idx === group.length - 1) {
          el.classList.add("is-group-last", "is-grouped");
        } else {
          el.classList.add("is-group-middle", "is-grouped");
        }
      });
    };

    let currentGroup = [];
    let prevMine = null;
    let prevTimeMs = null;
    Array.from(messages.children).forEach((el) => {
      if (el.classList.contains("connection-chat__date-separator")) {
        flushGroup(currentGroup);
        currentGroup = [];
        prevMine = null;
        prevTimeMs = null;
        return;
      }
      if (!el.classList.contains("connection-chat__message")) return;
      const isMine = el.classList.contains("connection-chat__message--mine");
      const timeEl = el.querySelector("time");
      const timeMs = timeEl ? Date.parse(timeEl.dateTime) : NaN;
      const sameSender = prevMine === isMine;
      const withinWindow = !Number.isNaN(timeMs) && prevTimeMs !== null
        ? Math.abs(timeMs - prevTimeMs) <= groupWindowMs
        : true;
      if (sameSender && withinWindow) {
        currentGroup.push(el);
      } else {
        flushGroup(currentGroup);
        currentGroup = [el];
      }
      prevMine = isMine;
      prevTimeMs = Number.isNaN(timeMs) ? prevTimeMs : timeMs;
      msgNodes.push(el);
    });
    flushGroup(currentGroup);
  };

  const syncDateSeparators = () => {
    messages.querySelectorAll(".connection-chat__date-separator").forEach((el) => el.remove());
    let lastLabel = "";
    Array.from(messages.querySelectorAll("[data-message-id], [data-optimistic-key]")).forEach((item) => {
      const timeEl = item.querySelector("time");
      const label = timeEl ? formatDateLabel(timeEl.dateTime) : "";
      if (label && label !== lastLabel) {
        lastLabel = label;
        const sep = document.createElement("div");
        sep.className = "connection-chat__date-separator";
        sep.setAttribute("aria-hidden", "true");
        const span = document.createElement("span");
        span.textContent = label;
        sep.appendChild(span);
        messages.insertBefore(sep, item);
      }
    });
    syncMessageGrouping();
  };

  const getPage = async (pageNumber, afterId = null, markRead = false) => {
    const url = new URL(apiUrl, window.location.origin);
    url.searchParams.set("page", String(pageNumber));
    if (afterId) {
      url.searchParams.set("after", afterId);
    }
    if (markRead) {
      url.searchParams.set("mark_read", "1");
    }
    const response = await fetch(url, {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    });
    if (!response.ok) throw new Error("history");
    return response.json();
  };

  const markVisibleConversationRead = () => {
    if (document.hidden || !isNearBottom()) return;
    const latestId = getLatestMessageId();
    if (!latestId) return;
    getPage(1, latestId, true).catch(() => {});
    updateSidebarConversation(null, true);
  };

  const stopPolling = () => {
    if (pollTimerId !== null) {
      window.clearTimeout(pollTimerId);
      pollTimerId = null;
    }
  };

  const appendUniqueMessage = (msg) => {
    const displayedIds = getDisplayedMessageIds();
    if (displayedIds.has(msg.id)) return false;

    if (msg.is_mine && currentOptimisticEl) {
      promoteOptimisticMessage(currentOptimisticEl, msg);
      currentOptimisticEl = null;
      syncDateSeparators();
      empty.hidden = true;
      scrollToBottom();
      updateSidebarConversation(msg, true);
      return true;
    }

    const shouldAutoScroll = isNearBottom();
    messages.appendChild(renderMessage(msg));
    syncDateSeparators();
    empty.hidden = true;
    updateSidebarConversation(msg, shouldAutoScroll && !document.hidden);
    if (shouldAutoScroll || msg.is_mine) {
      scrollToBottom();
      if (!msg.is_mine) {
        markVisibleConversationRead();
      }
    } else if (newIndicator) {
      newIndicator.hidden = false;
    }
    return true;
  };

  const stopWsReconnect = () => {
    if (wsReconnectTimerId !== null) {
      window.clearTimeout(wsReconnectTimerId);
      wsReconnectTimerId = null;
    }
  };

  const closeWebSocket = () => {
    wsShouldReconnect = false;
    stopWsReconnect();
    if (socket) {
      try {
        socket.close(1000, "Leaving conversation");
      } catch {
        // Ignore close errors during unload.
      }
      socket = null;
    }
  };

  const scheduleWsReconnect = () => {
    stopWsReconnect();
    if (!wsShouldReconnect || document.hidden || !wsPath) return;
    if (!navigator.onLine) {
      setWsState("offline");
      return;
    }
    setWsState(wsEverConnected || wsReconnectAttempts < 2 ? "reconnecting" : "offline");
    const delay = Math.min(maxWsReconnectMs, baseWsReconnectMs * (2 ** wsReconnectAttempts));
    wsReconnectAttempts = Math.min(4, wsReconnectAttempts + 1);
    wsReconnectTimerId = window.setTimeout(connectWebSocket, delay);
  };

  const connectWebSocket = () => {
    if (!wsPath || typeof window.WebSocket !== "function" || document.hidden) {
      setWsState("offline");
      return;
    }
    if (socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING)) {
      return;
    }
    stopWsReconnect();
    const wsProtocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${wsProtocol}//${window.location.host}${wsPath}`;
    setWsState("reconnecting", wsEverConnected ? "Reconnecting" : "Connecting…");

    try {
      socket = new WebSocket(wsUrl);
    } catch {
      setWsState("offline");
      scheduleWsReconnect();
      return;
    }

    socket.addEventListener("open", () => {
      const wasReconnect = wsEverConnected || wsReconnectAttempts > 0;
      wsEverConnected = true;
      wsReconnectAttempts = 0;
      setWsState("connected");
      if (wasReconnect) {
        pollNewMessages();
      }
    });

    socket.addEventListener("message", (event) => {
      let data;
      try {
        data = JSON.parse(event.data);
      } catch {
        return;
      }
      if (data.type === "chat_message" && data.message) {
        appendUniqueMessage(data.message);
        if (pendingWsSend && data.message.is_mine) {
          const resolveSend = pendingWsSend.resolve;
          pendingWsSend = null;
          resolveSend(data.message);
        }
      } else if (data.type === "error") {
        if (pendingWsSend) {
          const rejectSend = pendingWsSend.reject;
          pendingWsSend = null;
          rejectSend(new Error(data.detail || "Message rejected."));
        } else {
          showError(data.detail || "Message could not be sent.");
        }
      }
    });

    socket.addEventListener("close", (event) => {
      socket = null;
      if (pendingWsSend) {
        const rejectSend = pendingWsSend.reject;
        pendingWsSend = null;
        rejectSend(new Error("WebSocket closed before acknowledgement."));
      }
      if (event.code === 4401 || event.code === 4403) {
        wsShouldReconnect = false;
        setWsState("offline");
        return;
      }
      if (wsShouldReconnect && !document.hidden) {
        scheduleWsReconnect();
      } else {
        setWsState("offline");
      }
    });
  };

  const sendViaWebSocket = (payload) => new Promise((resolve, reject) => {
    if (!socket || socket.readyState !== WebSocket.OPEN) {
      reject(new Error("WebSocket not connected."));
      return;
    }
    const timeoutId = window.setTimeout(() => {
      if (pendingWsSend) {
        pendingWsSend = null;
        reject(new Error("WebSocket acknowledgement timed out."));
      }
    }, 4000);
    pendingWsSend = {
      resolve: (msg) => {
        window.clearTimeout(timeoutId);
        resolve(msg);
      },
      reject: (err) => {
        window.clearTimeout(timeoutId);
        reject(err);
      },
    };
    try {
      socket.send(JSON.stringify({ type: "send_message", ...payload }));
    } catch (err) {
      window.clearTimeout(timeoutId);
      pendingWsSend = null;
      reject(err);
    }
  });

  const scheduleNextPoll = () => {
    stopPolling();
    if (document.hidden) return;
    const wsConnected = socket && socket.readyState === WebSocket.OPEN;
    const delay = wsConnected
      ? 20000
      : Math.min(maxPollIntervalMs, basePollIntervalMs * (2 ** consecutivePollErrors));
    pollTimerId = window.setTimeout(pollNewMessages, delay);
  };

  const pollNewMessages = async () => {
    if (document.hidden) return;
    if (requestInProgress) {
      scheduleNextPoll();
      return;
    }

    const latestId = getLatestMessageId();
    if (!latestId) {
      await updateHistory();
      scheduleNextPoll();
      return;
    }

    requestInProgress = true;
    try {
      const shouldMarkRead = !document.hidden && isNearBottom();
      const data = await getPage(1, latestId, shouldMarkRead);
      consecutivePollErrors = 0;
      clearError();
      const displayedIds = getDisplayedMessageIds();
      const newItems = (data.results || []).filter((msg) => !displayedIds.has(msg.id));
      if (newItems.length > 0) {
        const shouldAutoScroll = isNearBottom();
        newItems.forEach((msg) => messages.appendChild(renderMessage(msg)));
        syncDateSeparators();
        empty.hidden = true;
        status.textContent = "Live updates active.";
        updateSidebarConversation(newItems[newItems.length - 1], shouldAutoScroll && !document.hidden);
        if (shouldAutoScroll) {
          scrollToBottom();
        } else if (newIndicator) {
          newIndicator.hidden = false;
        }
      }
    } catch {
      consecutivePollErrors = Math.min(3, consecutivePollErrors + 1);
      status.textContent = "Connection interrupted. Retrying…";
    } finally {
      requestInProgress = false;
      scheduleNextPoll();
    }
  };

  const updateHistory = async () => {
    if (requestInProgress) return;
    requestInProgress = true;
    refreshButton.disabled = true;
    olderButton.disabled = true;
    status.textContent = "Loading conversation…";
    clearError();

    try {
      const firstPage = await getPage(1, null, !document.hidden);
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
      syncDateSeparators();
      currentPage = lastPage;
      empty.hidden = firstPage.count !== 0;
      olderButton.hidden = currentPage <= 1;
      status.textContent = firstPage.count === 0
        ? "Conversation loaded."
        : `Loaded the latest ${latestMessages.length} message${latestMessages.length === 1 ? "" : "s"}.`;
      if (latestMessages.length > 0) {
        updateSidebarConversation(latestMessages[latestMessages.length - 1], !document.hidden);
      }
      scrollToBottom();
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
      const displayedMessageIds = getDisplayedMessageIds();
      const fragment = document.createDocumentFragment();
      page.results.forEach((message) => {
        if (!displayedMessageIds.has(message.id)) {
          fragment.appendChild(renderMessage(message));
        }
      });
      messages.insertBefore(fragment, messages.firstChild);
      syncDateSeparators();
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

  if (newIndicator) {
    newIndicator.addEventListener("click", () => {
      scrollToBottom();
      markVisibleConversationRead();
    });
  }

  messages.addEventListener("scroll", () => {
    if (isNearBottom()) {
      if (newIndicator && !newIndicator.hidden) {
        newIndicator.hidden = true;
        markVisibleConversationRead();
      }
    }
    if (messages.scrollTop <= 24 && currentPage > 1 && !requestInProgress) {
      loadOlder();
    }
  });

  refreshButton.addEventListener("click", updateHistory);
  olderButton.addEventListener("click", loadOlder);

  if (form) {
    let pendingIdempotencyKey = null;
    const generateIdempotencyKey = () => {
      if (window.crypto && typeof window.crypto.randomUUID === "function") {
        return window.crypto.randomUUID();
      }
      return `${Date.now()}-${Math.random().toString(16).slice(2)}`;
    };
    const syncComposerState = () => {
      const len = input.value.length;
      const hasText = input.value.trim().length > 0;
      if (sendButton && !requestInProgress) {
        sendButton.disabled = !hasText;
      }
      if (charCountEl) {
        charCountEl.textContent = `${len.toLocaleString()} / 2,000`;
        charCountEl.classList.toggle("is-near-limit", len >= 1800);
      }
      input.style.height = "auto";
      input.style.height = `${Math.min(112, input.scrollHeight)}px`;
    };
    syncComposerState();
    input.addEventListener("input", () => {
      pendingIdempotencyKey = null;
      syncComposerState();
    });
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        if (typeof form.requestSubmit === "function") {
          form.requestSubmit();
        } else {
          form.dispatchEvent(new Event("submit", { cancelable: true, bubbles: true }));
        }
      }
    });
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
      if (!pendingIdempotencyKey) {
        pendingIdempotencyKey = generateIdempotencyKey();
      }
      requestInProgress = true;
      sendButton.disabled = true;
      clearError();
      status.textContent = "Sending message…";

      // Remove any prior failed optimistic placeholder for retry cleanliness.
      if (currentOptimisticEl && currentOptimisticEl.classList.contains("is-failed")) {
        currentOptimisticEl.remove();
        currentOptimisticEl = null;
      }

      const optimisticMsg = {
        optimisticKey: pendingIdempotencyKey,
        body,
        created_at: new Date().toISOString(),
        is_mine: true,
      };
      currentOptimisticEl = renderMessage(optimisticMsg, "pending");
      messages.appendChild(currentOptimisticEl);
      syncDateSeparators();
      empty.hidden = true;
      scrollToBottom();

      try {
        const payload = { body, idempotency_key: pendingIdempotencyKey };
        if (socket && socket.readyState === WebSocket.OPEN) {
          try {
            const confirmed = await sendViaWebSocket(payload);
            if (currentOptimisticEl) {
              promoteOptimisticMessage(currentOptimisticEl, confirmed);
              currentOptimisticEl = null;
            }
            pendingIdempotencyKey = null;
            input.value = "";
            syncComposerState();
            empty.hidden = true;
            status.textContent = "Message sent.";
            updateSidebarConversation(confirmed, true);
            scrollToBottom();
            return;
          } catch (wsError) {
            if (wsError && wsError.message && !wsError.message.includes("WebSocket")) {
              if (currentOptimisticEl) {
                currentOptimisticEl.classList.remove("is-pending");
                currentOptimisticEl.classList.add("is-failed");
                setDeliveryIndicator(currentOptimisticEl.querySelector(".connection-chat__delivery"), "failed");
              }
              showError(wsError.message);
              status.textContent = "Message not sent.";
              return;
            }
          }
        }
        const response = await fetch(apiUrl, {
          method: "POST",
          credentials: "same-origin",
          headers: {
            Accept: "application/json",
            "Content-Type": "application/json",
            "X-CSRFToken": token ? token.value : "",
          },
          body: JSON.stringify(payload),
        });
        if (!response.ok) {
          if (currentOptimisticEl) {
            currentOptimisticEl.classList.remove("is-pending");
            currentOptimisticEl.classList.add("is-failed");
            setDeliveryIndicator(currentOptimisticEl.querySelector(".connection-chat__delivery"), "failed");
          }
          showError("Message could not be sent. It may be read-only now; your text is preserved.");
          status.textContent = "Message not sent.";
          return;
        }

        const sentMessage = await response.json();
        pendingIdempotencyKey = null;
        input.value = "";
        syncComposerState();
        if (currentOptimisticEl) {
          promoteOptimisticMessage(currentOptimisticEl, sentMessage);
          currentOptimisticEl = null;
        } else {
          appendUniqueMessage(sentMessage);
        }
        syncDateSeparators();
        empty.hidden = true;
        status.textContent = "Message sent.";
        updateSidebarConversation(sentMessage, true);
        scrollToBottom();
      } catch {
        if (currentOptimisticEl) {
          currentOptimisticEl.classList.remove("is-pending");
          currentOptimisticEl.classList.add("is-failed");
          setDeliveryIndicator(currentOptimisticEl.querySelector(".connection-chat__delivery"), "failed");
        }
        showError("Message could not be sent. Check your connection and try again; your text is preserved.");
        status.textContent = "Message not sent.";
      } finally {
        requestInProgress = false;
        syncComposerState();
      }
    });
  }

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      stopPolling();
      stopWsReconnect();
    } else {
      pollNewMessages();
      if (wsShouldReconnect && (!socket || socket.readyState !== WebSocket.OPEN)) {
        connectWebSocket();
      }
    }
  });
  window.addEventListener("online", () => {
    if (wsShouldReconnect && !document.hidden) {
      wsReconnectAttempts = 0;
      connectWebSocket();
    }
  });
  window.addEventListener("offline", () => {
    setWsState("offline");
  });
  window.addEventListener("pagehide", () => {
    stopPolling();
    closeWebSocket();
  });
  window.addEventListener("beforeunload", () => {
    stopPolling();
    closeWebSocket();
  });

  updateHistory().then(() => {
    scheduleNextPoll();
    connectWebSocket();
  });
})();
