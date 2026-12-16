document.addEventListener("DOMContentLoaded", () => {
  const list = document.getElementById("chatMessages");
  if (!list) return;
  const readUrl = list.dataset.readUrl;
  const csrf = document.querySelector("[name=csrfmiddlewaretoken]")?.value
    || document.cookie.split(";").map((value) => value.trim()).find((value) => value.startsWith("csrftoken="))?.slice("csrftoken=".length)
    || "";
  let after = list.querySelector("[data-message-id]:last-of-type")?.dataset.messageId || "";

  const appendMessage = (message) => {
    if (!message?.id || list.querySelector(`[data-message-id="${CSS.escape(message.id)}"]`)) return;
    document.getElementById("chatEmpty")?.remove();
    const article = document.createElement("article");
    article.className = `chat-message ${message.mine ? "mine" : "theirs"}`;
    article.dataset.messageId = message.id;
    const sender = document.createElement("span");
    sender.className = "chat-sender";
    sender.textContent = message.sender_name;
    const body = document.createElement("p");
    body.textContent = message.text;
    const time = document.createElement("time");
    time.dateTime = message.created_at;
    const parsed = new Date(message.created_at);
    time.textContent = Number.isNaN(parsed.valueOf()) ? "" : parsed.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
    article.append(sender, body, time);
    list.append(article);
    after = message.id;
    list.scrollTop = list.scrollHeight;
  };

  const markRead = async () => {
    if (!readUrl || !csrf) return;
    try { await fetch(readUrl, { method: "POST", headers: { "X-CSRFToken": csrf, "X-Requested-With": "XMLHttpRequest" } }); }
    catch (_error) { /* The next page open will retry the unread update. */ }
  };

  const poll = async () => {
    if (document.hidden || !list.dataset.pollUrl) return;
    try {
      const url = new URL(list.dataset.pollUrl, window.location.origin);
      if (after) url.searchParams.set("after", after);
      const response = await fetch(url, { headers: { "X-Requested-With": "XMLHttpRequest" } });
      if (!response.ok) return;
      const data = await response.json();
      for (const message of data.messages || []) appendMessage(message);
      if ((data.messages || []).some((message) => !message.mine)) await markRead();
    } catch (_error) { /* Poll again on the next interval. */ }
  };

  list.scrollTop = list.scrollHeight;
  markRead();
  const timer = window.setInterval(poll, 7000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
  window.addEventListener("pagehide", () => window.clearInterval(timer), { once: true });

  const form = document.getElementById("chatForm");
  const input = document.getElementById("chatMessageInput");
  const counter = document.getElementById("chatCounter");
  const error = document.getElementById("chatError");
  if (!form || !input) return;
  let sending = false;
  input.addEventListener("input", () => { counter.textContent = `${input.value.length} / 2000`; });
  input.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
    event.preventDefault();
    if (sending) return;
    if (!input.value.trim()) {
      error.textContent = "Write a message before sending.";
      return;
    }
    error.textContent = "";
    form.requestSubmit();
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (sending) return;
    error.textContent = "";
    if (!input.value.trim()) {
      error.textContent = "Write a message before sending.";
      return;
    }
    const button = form.querySelector("button[type=submit]");
    sending = true;
    button.disabled = true;
    try {
      const response = await fetch(form.dataset.sendUrl, {
        method: "POST",
        body: new FormData(form),
        headers: { "X-CSRFToken": csrf, "X-Requested-With": "XMLHttpRequest" },
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Message could not be sent.");
      appendMessage(data.message);
      input.value = "";
      counter.textContent = "0 / 2000";
      form.elements.message_token.value = crypto.randomUUID().replaceAll("-", "");
    } catch (reason) {
      error.textContent = reason.message || "Message could not be sent. Please try again.";
    } finally { sending = false; button.disabled = false; input.focus(); }
  });
});
