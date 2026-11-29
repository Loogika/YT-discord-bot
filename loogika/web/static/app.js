const state = {
  me: null,
  player: null,
  effects: [],
  ws: null,
  wsRetryMs: 1000,
  dragQueueId: null,
  progressTimer: null,
  localElapsed: 0,
};

const els = {
  authScreen: document.getElementById("auth-screen"),
  authMessage: document.getElementById("auth-message"),
  loginBtn: document.getElementById("login-btn"),
  authLogoutBtn: document.getElementById("auth-logout-btn"),
  appScreen: document.getElementById("app-screen"),
  wsStatus: document.getElementById("ws-status"),
  voiceStatus: document.getElementById("voice-status"),
  userAvatar: document.getElementById("user-avatar"),
  userName: document.getElementById("user-name"),
  logoutBtn: document.getElementById("logout-btn"),
  playerStatusBadge: document.getElementById("player-status-badge"),
  nowPlayingEmpty: document.getElementById("now-playing-empty"),
  nowPlayingBody: document.getElementById("now-playing-body"),
  npThumb: document.getElementById("np-thumb"),
  npTitle: document.getElementById("np-title"),
  npUploaderBtn: document.getElementById("np-uploader-btn"),
  npUploaderText: document.getElementById("np-uploader-text"),
  npRequester: document.getElementById("np-requester"),
  npProgressFill: document.getElementById("np-progress-fill"),
  npElapsed: document.getElementById("np-elapsed"),
  npDuration: document.getElementById("np-duration"),
  btnPauseResume: document.getElementById("btn-pause-resume"),
  btnSkip: document.getElementById("btn-skip"),
  btnStop: document.getElementById("btn-stop"),
  btnLeave: document.getElementById("btn-leave"),
  effectSelect: document.getElementById("effect-select"),
  searchForm: document.getElementById("search-form"),
  searchInput: document.getElementById("search-input"),
  searchSubmit: document.getElementById("search-submit"),
  searchLoading: document.getElementById("search-loading"),
  searchResults: document.getElementById("search-results"),
  queueCount: document.getElementById("queue-count"),
  queueEmpty: document.getElementById("queue-empty"),
  queueList: document.getElementById("queue-list"),
  btnClearQueue: document.getElementById("btn-clear-queue"),
  channelCard: document.getElementById("channel-card"),
  channelTitle: document.getElementById("channel-title"),
  channelLoading: document.getElementById("channel-loading"),
  channelResults: document.getElementById("channel-results"),
  btnChannelAddAll: document.getElementById("btn-channel-add-all"),
  btnChannelClose: document.getElementById("btn-channel-close"),
  toastContainer: document.getElementById("toast-container"),
};

let currentChannelTracks = [];

function showToast(message, isError = false) {
  const toast = document.createElement("div");
  toast.className = isError ? "toast toast-error" : "toast";
  toast.textContent = message;
  els.toastContainer.appendChild(toast);
  setTimeout(() => toast.remove(), 4000);
}

function formatDuration(seconds) {
  if (seconds == null || Number.isNaN(seconds)) {
    return "0:00";
  }
  const total = Math.max(0, Math.floor(seconds));
  const hrs = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hrs > 0) {
    return `${hrs}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }
  return `${mins}:${String(secs).padStart(2, "0")}`;
}

function isSafeHttpUrl(url) {
  if (!url) return false;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

async function apiRequest(url, options = {}) {
  const response = await fetch(url, {
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
    ...options,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.message || `Ошибка ${response.status}`);
  }
  return data;
}

function renderMe() {
  const me = state.me;
  if (!me) return;

  els.userName.textContent = me.user.display_name || me.user.username;
  if (isSafeHttpUrl(me.user.avatar_url)) {
    els.userAvatar.src = me.user.avatar_url;
    els.userAvatar.classList.remove("hidden");
  } else {
    els.userAvatar.classList.add("hidden");
  }

  if (me.bot_voice_channel) {
    els.voiceStatus.textContent = me.can_control
      ? `Войс: ${me.bot_voice_channel.name}`
      : `Бот в «${me.bot_voice_channel.name}» — зайдите туда для управления`;
  } else if (me.user_voice_channel) {
    els.voiceStatus.textContent = `Ваш войс: ${me.user_voice_channel.name}`;
  } else {
    els.voiceStatus.textContent = "Зайдите в голосовой канал для управления";
  }
}

function updateProgressUI() {
  const track = state.player?.current_track;
  if (!track) {
    els.npProgressFill.style.width = "0%";
    els.npElapsed.textContent = "0:00";
    els.npDuration.textContent = "0:00";
    return;
  }
  els.npElapsed.textContent = formatDuration(state.localElapsed);
  if (track.duration && track.duration > 0) {
    els.npDuration.textContent = formatDuration(track.duration);
    const pct = Math.min(100, (state.localElapsed / track.duration) * 100);
    els.npProgressFill.style.width = `${pct.toFixed(1)}%`;
  } else {
    els.npDuration.textContent = "live";
    els.npProgressFill.style.width = "100%";
  }
}

function renderEffects() {
  if (!els.effectSelect.options.length && state.effects.length) {
    for (const eff of state.effects) {
      const opt = document.createElement("option");
      opt.value = eff.name;
      opt.textContent = eff.name;
      els.effectSelect.appendChild(opt);
    }
  }
  if (state.player?.effect) {
    els.effectSelect.value = state.player.effect;
  }
}

function renderPlayer() {
  const player = state.player;
  if (!player) return;

  els.playerStatusBadge.textContent = player.status;
  const track = player.current_track;

  if (!track) {
    els.nowPlayingEmpty.classList.remove("hidden");
    els.nowPlayingBody.classList.add("hidden");
    state.localElapsed = 0;
  } else {
    els.nowPlayingEmpty.classList.add("hidden");
    els.nowPlayingBody.classList.remove("hidden");
    els.npTitle.textContent = track.title;
    if (isSafeHttpUrl(track.webpage_url)) {
      els.npTitle.href = track.webpage_url;
    } else {
      els.npTitle.removeAttribute("href");
    }
    if (track.uploader && track.channel_url && isSafeHttpUrl(track.channel_url)) {
      els.npUploaderBtn.textContent = `Автор: ${track.uploader}`;
      els.npUploaderBtn.classList.remove("hidden");
      els.npUploaderBtn.onclick = () => openChannelPage(track.channel_url, track.uploader);
      els.npUploaderText.textContent = "";
    } else {
      els.npUploaderBtn.classList.add("hidden");
      els.npUploaderBtn.onclick = null;
      els.npUploaderText.textContent = track.uploader ? `Автор: ${track.uploader}` : "";
    }
    els.npRequester.textContent = `Включил: ${track.requested_by}`;
    if (isSafeHttpUrl(track.thumbnail_url)) {
      els.npThumb.src = track.thumbnail_url;
      els.npThumb.classList.remove("hidden");
    } else {
      els.npThumb.classList.add("hidden");
    }
    state.localElapsed = Number(track.elapsed_seconds || 0);
  }

  updateProgressUI();
  els.btnPauseResume.textContent = player.status === "paused" ? "Продолжить" : "Пауза";
  renderEffects();
  renderQueue();
}

function renderQueue() {
  const queue = state.player?.queue || [];
  els.queueCount.textContent = `(${queue.length})`;
  els.queueList.replaceChildren();

  if (!queue.length) {
    els.queueEmpty.classList.remove("hidden");
    return;
  }
  els.queueEmpty.classList.add("hidden");

  queue.forEach((track, index) => {
    const li = document.createElement("li");
    li.className = "track-item";
    li.draggable = true;
    li.dataset.queueId = track.queue_id;

    li.addEventListener("dragstart", () => {
      state.dragQueueId = track.queue_id;
      li.classList.add("dragging");
    });
    li.addEventListener("dragend", () => {
      state.dragQueueId = null;
      li.classList.remove("dragging");
    });
    li.addEventListener("dragover", (event) => {
      event.preventDefault();
    });
    li.addEventListener("drop", async (event) => {
      event.preventDefault();
      const draggedId = state.dragQueueId;
      if (!draggedId || draggedId === track.queue_id) return;
      const ids = queue.map((item) => item.queue_id);
      const fromIdx = ids.indexOf(draggedId);
      const toIdx = ids.indexOf(track.queue_id);
      if (fromIdx === -1 || toIdx === -1) return;
      ids.splice(fromIdx, 1);
      ids.splice(toIdx, 0, draggedId);
      await reorderByIds(ids);
    });

    if (isSafeHttpUrl(track.thumbnail_url)) {
      const img = document.createElement("img");
      img.className = "track-thumb";
      img.src = track.thumbnail_url;
      img.alt = "";
      li.appendChild(img);
    }

    const info = document.createElement("div");
    info.className = "track-info";

    const titleLink = document.createElement("a");
    titleLink.className = "track-title";
    titleLink.textContent = `${index + 1}. ${track.title}`;
    if (isSafeHttpUrl(track.webpage_url)) {
      titleLink.href = track.webpage_url;
      titleLink.target = "_blank";
      titleLink.rel = "noopener noreferrer";
    }
    info.appendChild(titleLink);

    const sub = document.createElement("div");
    sub.className = "track-sub";
    if (track.uploader && track.channel_url && isSafeHttpUrl(track.channel_url)) {
      const authorBtn = document.createElement("button");
      authorBtn.type = "button";
      authorBtn.className = "link-btn";
      authorBtn.textContent = track.uploader;
      authorBtn.addEventListener("click", () => openChannelPage(track.channel_url, track.uploader));
      sub.append(authorBtn, ` · ${formatDuration(track.duration)} · Включил: ${track.requested_by}`);
    } else {
      sub.textContent = `${formatDuration(track.duration)} · Включил: ${track.requested_by}`;
    }
    info.appendChild(sub);
    li.appendChild(info);

    const actions = document.createElement("div");
    actions.className = "track-actions";

    const upBtn = document.createElement("button");
    upBtn.type = "button";
    upBtn.className = "btn btn-secondary btn-sm";
    upBtn.textContent = "↑";
    upBtn.disabled = index === 0;
    upBtn.addEventListener("click", () => moveTrack(track.queue_id, index - 1));

    const downBtn = document.createElement("button");
    downBtn.type = "button";
    downBtn.className = "btn btn-secondary btn-sm";
    downBtn.textContent = "↓";
    downBtn.disabled = index === queue.length - 1;
    downBtn.addEventListener("click", () => moveTrack(track.queue_id, index + 1));

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-danger btn-sm";
    delBtn.textContent = "✕";
    delBtn.addEventListener("click", () => removeTrack(track.queue_id));

    actions.append(upBtn, downBtn, delBtn);
    li.appendChild(actions);
    els.queueList.appendChild(li);
  });
}

function renderSearchResults(tracks) {
  els.searchResults.replaceChildren();
  for (const track of tracks) {
    const li = document.createElement("li");
    li.className = "track-item";

    if (isSafeHttpUrl(track.thumbnail_url)) {
      const img = document.createElement("img");
      img.className = "track-thumb";
      img.src = track.thumbnail_url;
      img.alt = "";
      li.appendChild(img);
    }

    const info = document.createElement("div");
    info.className = "track-info";

    const title = document.createElement("a");
    title.className = "track-title";
    title.textContent = track.title;
    if (isSafeHttpUrl(track.webpage_url)) {
      title.href = track.webpage_url;
      title.target = "_blank";
      title.rel = "noopener noreferrer";
    }
    info.appendChild(title);

    const sub = document.createElement("div");
    sub.className = "track-sub";
    if (track.uploader && track.channel_url && isSafeHttpUrl(track.channel_url)) {
      const authorBtn = document.createElement("button");
      authorBtn.type = "button";
      authorBtn.className = "link-btn";
      authorBtn.textContent = track.uploader;
      authorBtn.addEventListener("click", () => openChannelPage(track.channel_url, track.uploader));
      sub.append(authorBtn, ` · ${formatDuration(track.duration)}`);
    } else {
      const parts = [track.uploader, formatDuration(track.duration)].filter(Boolean);
      sub.textContent = parts.join(" · ");
    }
    info.appendChild(sub);
    li.appendChild(info);

    const addBtn = document.createElement("button");
    addBtn.type = "button";
    addBtn.className = "btn btn-primary btn-sm";
    addBtn.textContent = "В очередь";
    addBtn.addEventListener("click", async () => {
      addBtn.disabled = true;
      try {
        await apiRequest("/api/queue/add", {
          method: "POST",
          body: JSON.stringify({ track }),
        });
        showToast(`Добавлено: ${track.title}`);
        await refreshMe();
      } catch (err) {
        showToast(err.message, true);
      } finally {
        addBtn.disabled = false;
      }
    });
    li.appendChild(addBtn);
    els.searchResults.appendChild(li);
  }
}

async function openChannelPage(channelUrl, label = "Автор") {
  els.channelCard.classList.remove("hidden");
  els.channelTitle.textContent = label;
  els.channelLoading.classList.remove("hidden");
  els.channelResults.replaceChildren();
  els.btnChannelAddAll.disabled = true;
  currentChannelTracks = [];
  els.channelCard.scrollIntoView({ behavior: "smooth", block: "nearest" });

  try {
    const data = await apiRequest(`/api/channel?url=${encodeURIComponent(channelUrl)}`);
    els.channelTitle.textContent = data.channel_title || label;
    currentChannelTracks = data.results || [];
    els.btnChannelAddAll.disabled = currentChannelTracks.length === 0;
    for (const track of currentChannelTracks) {
      const li = document.createElement("li");
      li.className = "track-item";

      if (isSafeHttpUrl(track.thumbnail_url)) {
        const img = document.createElement("img");
        img.className = "track-thumb";
        img.src = track.thumbnail_url;
        img.alt = "";
        li.appendChild(img);
      }

      const info = document.createElement("div");
      info.className = "track-info";
      const title = document.createElement("a");
      title.className = "track-title";
      title.textContent = track.title;
      if (isSafeHttpUrl(track.webpage_url)) {
        title.href = track.webpage_url;
        title.target = "_blank";
        title.rel = "noopener noreferrer";
      }
      const sub = document.createElement("div");
      sub.className = "track-sub";
      sub.textContent = formatDuration(track.duration);
      info.append(title, sub);
      li.appendChild(info);

      const addBtn = document.createElement("button");
      addBtn.type = "button";
      addBtn.className = "btn btn-primary btn-sm";
      addBtn.textContent = "В очередь";
      addBtn.addEventListener("click", async () => {
        addBtn.disabled = true;
        try {
          await apiRequest("/api/queue/add", {
            method: "POST",
            body: JSON.stringify({ track }),
          });
          showToast(`Добавлено: ${track.title}`);
          await refreshMe();
        } catch (err) {
          showToast(err.message, true);
        } finally {
          addBtn.disabled = false;
        }
      });
      li.appendChild(addBtn);
      els.channelResults.appendChild(li);
    }
  } catch (err) {
    showToast(err.message, true);
  } finally {
    els.channelLoading.classList.add("hidden");
  }
}

async function moveTrack(queueId, toIndex) {
  try {
    const data = await apiRequest("/api/queue/reorder", {
      method: "PATCH",
      body: JSON.stringify({ queue_id: queueId, to_index: toIndex }),
    });
    state.player = data.state;
    renderPlayer();
  } catch (err) {
    showToast(err.message, true);
  }
}

async function reorderByIds(orderedIds) {
  try {
    const data = await apiRequest("/api/queue/reorder", {
      method: "PATCH",
      body: JSON.stringify({ ordered_ids: orderedIds }),
    });
    state.player = data.state;
    renderPlayer();
  } catch (err) {
    showToast(err.message, true);
  }
}

async function removeTrack(queueId) {
  try {
    const data = await apiRequest(`/api/queue/${encodeURIComponent(queueId)}`, {
      method: "DELETE",
    });
    state.player = data.state;
    renderPlayer();
  } catch (err) {
    showToast(err.message, true);
  }
}

async function refreshMe() {
  try {
    state.me = await apiRequest("/api/me");
    renderMe();
  } catch {
    // Ignore transient refresh errors
  }
}

function connectWebSocket() {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${protocol}//${window.location.host}/ws`);
  state.ws = ws;

  ws.addEventListener("open", () => {
    state.wsRetryMs = 1000;
    els.wsStatus.textContent = "Подключено";
    els.wsStatus.className = "status-pill status-online";
  });

  ws.addEventListener("message", (event) => {
    try {
      const msg = JSON.parse(event.data);
      if (msg.type === "state_snapshot") {
        state.effects = msg.effects || state.effects;
        state.player = msg.state;
        renderPlayer();
      } else if (msg.type === "state_update") {
        const prevVc = state.player?.voice_channel?.id;
        state.player = msg.state;
        renderPlayer();
        if (prevVc !== msg.state?.voice_channel?.id) {
          refreshMe();
        }
      }
    } catch {
      // Ignore malformed messages
    }
  });

  ws.addEventListener("close", () => {
    els.wsStatus.textContent = "Переподключение...";
    els.wsStatus.className = "status-pill status-offline";
    const delay = state.wsRetryMs;
    state.wsRetryMs = Math.min(15000, state.wsRetryMs * 2);
    setTimeout(connectWebSocket, delay);
  });
}

function bindEvents() {
  els.searchInput.addEventListener("input", () => {
    const val = els.searchInput.value.trim();
    els.searchSubmit.textContent = /^https?:\/\//i.test(val) ? "Добавить" : "Найти";
  });

  els.searchForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const query = els.searchInput.value.trim();
    if (!query) return;

    els.searchSubmit.disabled = true;
    els.searchLoading.classList.remove("hidden");
    try {
      if (/^https?:\/\//i.test(query)) {
        const data = await apiRequest("/api/queue/add", {
          method: "POST",
          body: JSON.stringify({ url: query }),
        });
        state.player = data.state;
        renderPlayer();
        els.searchInput.value = "";
        els.searchSubmit.textContent = "Найти";
        showToast(`Добавлено: ${data.track.title}`);
        await refreshMe();
      } else {
        const data = await apiRequest("/api/search", {
          method: "POST",
          body: JSON.stringify({ query }),
        });
        renderSearchResults(data.results || []);
      }
    } catch (err) {
      showToast(err.message, true);
    } finally {
      els.searchSubmit.disabled = false;
      els.searchLoading.classList.add("hidden");
    }
  });

  els.btnPauseResume.addEventListener("click", async () => {
    const action = state.player?.status === "paused" ? "resume" : "pause";
    try {
      const data = await apiRequest(`/api/player/${action}`, { method: "POST" });
      state.player = data.state;
      renderPlayer();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  for (const [btn, action] of [
    [els.btnSkip, "skip"],
    [els.btnStop, "stop"],
    [els.btnLeave, "leave"],
  ]) {
    btn.addEventListener("click", async () => {
      try {
        const data = await apiRequest(`/api/player/${action}`, { method: "POST" });
        state.player = data.state;
        renderPlayer();
        await refreshMe();
      } catch (err) {
        showToast(err.message, true);
      }
    });
  }

  els.effectSelect.addEventListener("change", async () => {
    try {
      const data = await apiRequest("/api/player/effect", {
        method: "POST",
        body: JSON.stringify({ effect: els.effectSelect.value }),
      });
      state.player = data.state;
      renderPlayer();
      showToast(`Эффект: ${els.effectSelect.value}`);
    } catch (err) {
      showToast(err.message, true);
      renderPlayer();
    }
  });

  els.btnClearQueue.addEventListener("click", async () => {
    if (!confirm("Очистить всю очередь?")) return;
    try {
      const data = await apiRequest("/api/queue", { method: "DELETE" });
      state.player = data.state;
      renderPlayer();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  els.btnChannelClose.addEventListener("click", () => {
    els.channelCard.classList.add("hidden");
    currentChannelTracks = [];
  });

  els.btnChannelAddAll.addEventListener("click", async () => {
    if (!currentChannelTracks.length) return;
    els.btnChannelAddAll.disabled = true;
    let added = 0;
    try {
      for (const track of currentChannelTracks) {
        await apiRequest("/api/queue/add", {
          method: "POST",
          body: JSON.stringify({ track }),
        });
        added += 1;
      }
      showToast(`Добавлено треков: ${added}`);
      await refreshMe();
    } catch (err) {
      showToast(err.message, true);
    } finally {
      els.btnChannelAddAll.disabled = false;
    }
  });

  const handleLogout = async () => {
    await apiRequest("/auth/logout", { method: "POST" }).catch(() => {});
    window.location.reload();
  };
  els.logoutBtn.addEventListener("click", handleLogout);
  els.authLogoutBtn.addEventListener("click", handleLogout);

  state.progressTimer = setInterval(() => {
    if (state.player?.status === "playing" && state.player.current_track) {
      state.localElapsed += 1;
      updateProgressUI();
    }
  }, 1000);
}

async function init() {
  bindEvents();
  try {
    const me = await apiRequest("/api/me");
    state.me = me;
    if (!me.is_member) {
      els.authScreen.classList.remove("hidden");
      els.loginBtn.classList.add("hidden");
      els.authLogoutBtn.classList.remove("hidden");
      els.authMessage.textContent = "Вы не состоите на этом Discord-сервере.";
      return;
    }
    els.appScreen.classList.remove("hidden");
    renderMe();
    const initial = await apiRequest("/api/state");
    state.effects = initial.effects || [];
    state.player = initial.state;
    renderPlayer();
    connectWebSocket();
  } catch {
    els.authScreen.classList.remove("hidden");
  }
}

init();
