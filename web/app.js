(() => {
  const emptyState = document.getElementById("empty-state");
  const transcript = document.getElementById("transcript");
  const examples = document.getElementById("examples");
  const form = document.getElementById("chat-form");
  const input = document.getElementById("chat-input");
  const sendBtn = document.getElementById("send-btn");
  const resetBtn = document.getElementById("reset-btn");
  const confirmBar = document.getElementById("confirm-bar");
  const approveBtn = document.getElementById("approve-btn");
  const declineBtn = document.getElementById("decline-btn");
  const progressList = document.getElementById("progress-list");
  const progressEmpty = document.getElementById("progress-empty");
  const resultsList = document.getElementById("results-list");
  const resultsEmpty = document.getElementById("results-empty");
  const cleanupEmpty = document.getElementById("cleanup-empty");
  const cleanupBox = document.getElementById("cleanup-box");
  const cleanupPrefix = document.getElementById("cleanup-prefix");
  const cleanupCommand = document.getElementById("cleanup-command");
  const copyCleanup = document.getElementById("copy-cleanup");
  const diagramEmpty = document.getElementById("diagram-empty");
  const diagramFrame = document.getElementById("diagram-frame");
  const diagramMermaid = document.getElementById("diagram-mermaid");

  const FALLBACK_EXAMPLES = [
    "Dorm lost-and-found: photos, item records, notifications, and a status page.",
    "Create a Cloud Storage bucket for app photos in us-central1.",
    "Plan a Pub/Sub topic and subscription for order events. Wait for my yes.",
  ];

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function statusClass(status, kind) {
    const value = String(status || "").toLowerCase();
    if (kind === "step_start" || value === "running") return "running";
    if (["created", "exists_owned", "updated", "deleted", "ok"].includes(value)) return "ok";
    if (value === "needs_approval") return "warn";
    if (["failed", "not_supported", "error"].includes(value) || kind === "error") return "bad";
    return "";
  }

  function renderExamples(list) {
    examples.innerHTML = "";
    (list && list.length ? list : FALLBACK_EXAMPLES).forEach((prompt) => {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = prompt;
      button.addEventListener("click", () => {
        input.value = prompt;
        input.focus();
      });
      examples.appendChild(button);
    });
  }

  function renderMessages(messages) {
    const rows = messages || [];
    if (!rows.length) {
      emptyState.hidden = false;
      transcript.hidden = true;
      transcript.innerHTML = "";
      return;
    }
    emptyState.hidden = true;
    transcript.hidden = false;
    transcript.innerHTML = rows
      .map((item) => `<div class="bubble ${escapeHtml(item.role)}">${escapeHtml(item.text)}</div>`)
      .join("");
    transcript.scrollTop = transcript.scrollHeight;
  }

  function renderProgress(items) {
    const rows = items || [];
    progressEmpty.hidden = rows.length > 0;
    progressList.innerHTML = rows
      .map((item) => {
        const when = item.ts ? new Date(item.ts * 1000).toLocaleTimeString() : "";
        const bits = [item.kind, item.step_id, item.action, item.status].filter(Boolean).join(" · ");
        return `<li class="${statusClass(item.status, item.kind)}">
          <div>${escapeHtml(item.message || "")}</div>
          <div class="meta">${escapeHtml(when)} ${escapeHtml(bits)}</div>
        </li>`;
      })
      .join("");
  }

  function renderResults(cards) {
    const rows = cards || [];
    resultsEmpty.hidden = rows.length > 0;
    resultsList.innerHTML = rows
      .map((card, index) => {
        const cost = card.cost || "unknown";
        const resource = card.resource || "(no name)";
        const link = card.console_url
          ? `<a href="${escapeHtml(card.console_url)}" target="_blank" rel="noopener">Open in console</a>`
          : "";
        return `<article class="card">
          <h3>${escapeHtml(resource)}</h3>
          <div class="meta">${escapeHtml(card.action || "")} · ${escapeHtml(card.status || "")}</div>
          <p>${escapeHtml(card.purpose || card.message || "")}</p>
          <div class="badges">
            <span class="badge ${escapeHtml(cost)}">${escapeHtml(cost)}</span>
            ${card.maturity ? `<span class="badge">${escapeHtml(card.maturity)}</span>` : ""}
          </div>
          <div class="row">
            ${link}
            <button type="button" class="ghost copy-resource" data-copy="${escapeHtml(resource)}">Copy name</button>
            ${
              card.console_url
                ? `<button type="button" class="ghost copy-resource" data-copy="${escapeHtml(card.console_url)}">Copy link</button>`
                : ""
            }
          </div>
        </article>`;
      })
      .join("");
  }

  function renderCleanup(cleanup) {
    const command = cleanup && cleanup.command;
    if (!command) {
      cleanupEmpty.hidden = false;
      cleanupBox.hidden = true;
      return;
    }
    cleanupEmpty.hidden = true;
    cleanupBox.hidden = false;
    cleanupPrefix.textContent = cleanup.prefix || "";
    cleanupCommand.textContent = command;
  }

  function renderDiagram(diagram) {
    const info = diagram || {};
    diagramFrame.hidden = true;
    diagramMermaid.hidden = true;
    diagramEmpty.hidden = true;
    if (info.ui_available && info.ui_url) {
      diagramFrame.hidden = false;
      if (diagramFrame.getAttribute("src") !== info.ui_url) {
        diagramFrame.setAttribute("src", info.ui_url);
      }
      return;
    }
    if (info.mermaid) {
      diagramMermaid.hidden = false;
      diagramMermaid.textContent = info.mermaid;
      return;
    }
    diagramEmpty.hidden = false;
    diagramEmpty.textContent =
      info.reason || "No diagram yet. After a plan is ready, it appears here.";
  }

  function applySnapshot(snap) {
    if (!snap) return;
    renderExamples(snap.examples);
    renderMessages(snap.messages);
    renderProgress(snap.progress);
    renderResults(snap.results);
    renderCleanup(snap.cleanup);
    renderDiagram(snap.diagram);
    if (confirmBar) confirmBar.hidden = !snap.awaiting_confirmation;
  }

  async function refresh() {
    const response = await fetch("/api/snapshot");
    if (!response.ok) return;
    applySnapshot(await response.json());
  }

  async function sendMessage(text) {
    sendBtn.disabled = true;
    try {
      const response = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text }),
      });
      const snap = await response.json();
      if (!response.ok) {
        throw new Error(snap.detail || "chat failed");
      }
      applySnapshot(snap);
    } catch (err) {
      const bubble = document.createElement("div");
      bubble.className = "bubble assistant";
      bubble.textContent = String(err.message || err);
      emptyState.hidden = true;
      transcript.hidden = false;
      transcript.appendChild(bubble);
    } finally {
      sendBtn.disabled = false;
      input.focus();
    }
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    input.value = "";
    sendMessage(text);
  });

  resetBtn.addEventListener("click", async () => {
    await fetch("/api/session/reset", { method: "POST" });
    await refresh();
  });

  if (approveBtn) {
    approveBtn.addEventListener("click", () => {
      sendMessage("yes");
    });
  }
  if (declineBtn) {
    declineBtn.addEventListener("click", () => {
      sendMessage("no");
    });
  }

  copyCleanup.addEventListener("click", async () => {
    const command = cleanupCommand.textContent || "";
    if (command) await navigator.clipboard.writeText(command);
  });

  resultsList.addEventListener("click", async (event) => {
    const button = event.target.closest(".copy-resource");
    if (!button) return;
    const value = button.getAttribute("data-copy") || "";
    if (value) await navigator.clipboard.writeText(value);
  });

  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((other) => {
        other.classList.toggle("active", other === tab);
        other.setAttribute("aria-selected", other === tab ? "true" : "false");
      });
      document.querySelectorAll(".tab-panel").forEach((panel) => {
        panel.hidden = panel.id !== `tab-${tab.dataset.tab}`;
      });
    });
  });

  renderExamples(FALLBACK_EXAMPLES);

  const source = new EventSource("/events");
  source.onmessage = () => {
    refresh();
  };
  source.addEventListener("ready", () => {
    refresh();
  });

  refresh();
})();
