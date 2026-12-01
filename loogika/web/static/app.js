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
  npPlatform: document.getElementById("np-platform"),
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
  searchArtists: document.getElementById("search-artists"),
  searchResults: document.getElementById("search-results"),
  srcYtmusic: document.getElementById("src-ytmusic"),
  srcYoutube: document.getElementById("src-youtube"),
  srcSoundcloud: document.getElementById("src-soundcloud"),
  queueCount: document.getElementById("queue-count"),
  queueEmpty: document.getElementById("queue-empty"),
  queueList: document.getElementById("queue-list"),
  btnClearQueue: document.getElementById("btn-clear-queue"),
  channelCard: document.getElementById("channel-card"),
  channelAvatar: document.getElementById("channel-avatar"),
  channelTitle: document.getElementById("channel-title"),
  channelSourceBadge: document.getElementById("channel-source-badge"),
  channelTabs: document.getElementById("channel-tabs"),
  tabTopSongs: document.getElementById("tab-top-songs"),
  tabReleases: document.getElementById("tab-releases"),
  albumHeader: document.getElementById("album-header"),
  albumCover: document.getElementById("album-cover"),
  albumTitle: document.getElementById("album-title"),
  albumSubtitle: document.getElementById("album-subtitle"),
  channelLoading: document.getElementById("channel-loading"),
  channelResults: document.getElementById("channel-results"),
  channelReleases: document.getElementById("channel-releases"),
  btnChannelBack: document.getElementById("btn-channel-back"),
  btnChannelAddAll: document.getElementById("btn-channel-add-all"),
  btnChannelClose: document.getElementById("btn-channel-close"),
  toastContainer: document.getElementById("toast-container"),
};

const savedSource = localStorage.getItem("loogika_search_source");
let searchSource = ["ytmusic", "youtube", "soundcloud"].includes(savedSource) ? savedSource : "ytmusic";
let currentArtistData = null;
let currentArtistTab = "top_songs";
let currentBatchTracks = [];
let inAlbumView = false;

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

const PLATFORM_ICONS = {
  ytmusic: {
    label: "YouTube Music",
    svg: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="11" fill="#FF0000"/><circle cx="12" cy="12" r="6.5" fill="none" stroke="#FFFFFF" stroke-width="1.5"/><polygon points="10,8.7 16,12 10,15.3" fill="#FFFFFF"/></svg>',
  },
  youtube: {
    label: "YouTube",
    svg: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="1.5" y="4.5" width="21" height="15" rx="4.2" fill="#FF0000"/><polygon points="10,8.5 16.2,12 10,15.5" fill="#FFFFFF"/></svg>',
  },
  soundcloud: {
    label: "SoundCloud",
    svg: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M10.2 17.5h7.6a3.2 3.2 0 0 0 .4-6.38 4.9 4.9 0 0 0-9.36-1.4A3.8 3.8 0 0 0 10.2 17.5Zm-3.1 0h1.4v-6.9a4.4 4.4 0 0 0-1.4.48v6.42Zm-2.4 0h1.3v-5.7a3.2 3.2 0 0 0-1.3.95v4.75Zm-2.3 0h1.2v-3.8a3 3 0 0 0-1.2 1.7v2.1Z" fill="#FF5500"/></svg>',
  },
};

function inferTrackSource(track) {
  const raw = String(track?.source || "").trim().toLowerCase();
  if (raw && PLATFORM_ICONS[raw]) return raw;
  const url = String(track?.webpage_url || "");
  if (!url) return null;
  try {
    const host = new URL(url).hostname.toLowerCase();
    if (host === "soundcloud.com" || host.endsWith(".soundcloud.com") || host === "snd.sc") {
      return "soundcloud";
    }
    if (host === "music.youtube.com") {
      return "ytmusic";
    }
    if (host === "youtube.com" || host.endsWith(".youtube.com") || host === "youtu.be") {
      return "youtube";
    }
  } catch {
    return null;
  }
  return null;
}

function applyPlatformIcon(el, source) {
  const meta = source ? PLATFORM_ICONS[source] : null;
  if (!meta) {
    el.classList.add("hidden");
    el.removeAttribute("title");
    el.removeAttribute("aria-label");
    el.replaceChildren();
    return false;
  }
  el.classList.remove("hidden");
  el.title = meta.label;
  el.setAttribute("aria-label", meta.label);
  el.innerHTML = meta.svg;
  return true;
}

function createPlatformIcon(source) {
  const meta = source ? PLATFORM_ICONS[source] : null;
  if (!meta) return null;
  const span = document.createElement("span");
  span.className = "platform-icon";
  applyPlatformIcon(span, source);
  return span;
}

function renderPlayer() {
  const player = state.player;
  if (!player) return;

  els.playerStatusBadge.textContent = player.status;
  const track = player.current_track;

  if (!track) {
    els.nowPlayingEmpty.classList.remove("hidden");
    els.nowPlayingBody.classList.add("hidden");
    applyPlatformIcon(els.npPlatform, null);
    state.localElapsed = 0;
  } else {
    els.nowPlayingEmpty.classList.add("hidden");
    els.nowPlayingBody.classList.remove("hidden");
    applyPlatformIcon(els.npPlatform, inferTrackSource(track));
    els.npTitle.textContent = track.title;
    if (isSafeHttpUrl(track.webpage_url)) {
      els.npTitle.href = track.webpage_url;
    } else {
      els.npTitle.removeAttribute("href");
    }
    const authorLabel = track.artist || track.uploader;
    if (authorLabel) {
      els.npUploaderBtn.textContent = `Автор: ${authorLabel}`;
      els.npUploaderBtn.classList.remove("hidden");
      els.npUploaderBtn.onclick = () => openArtistFromTrack(track);
      els.npUploaderText.textContent = "";
    } else {
      els.npUploaderBtn.classList.add("hidden");
      els.npUploaderBtn.onclick = null;
      els.npUploaderText.textContent = "";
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

    const titleRow = document.createElement("div");
    titleRow.className = "track-title-row";
    const platformIcon = createPlatformIcon(inferTrackSource(track));
    if (platformIcon) {
      titleRow.appendChild(platformIcon);
    }

    const titleLink = document.createElement("a");
    titleLink.className = "track-title";
    titleLink.textContent = `${index + 1}. ${track.title}`;
    if (isSafeHttpUrl(track.webpage_url)) {
      titleLink.href = track.webpage_url;
      titleLink.target = "_blank";
      titleLink.rel = "noopener noreferrer";
    }
    titleRow.appendChild(titleLink);
    info.appendChild(titleRow);

    const sub = document.createElement("div");
    sub.className = "track-sub";
    const authorLabel = track.artist || track.uploader;
    if (authorLabel) {
      const authorBtn = document.createElement("button");
      authorBtn.type = "button";
      authorBtn.className = "link-btn";
      authorBtn.textContent = authorLabel;
      authorBtn.addEventListener("click", () => openArtistFromTrack(track));
      sub.append(authorBtn, ` · ${formatDuration(track.duration)} · Включил: ${track.requested_by}`);
    } else {
      sub.textContent = `${formatDuration(track.duration)} · Включил: ${track.requested_by}`;
    }
    if (track.is_preview) {
      const previewBadge = document.createElement("span");
      previewBadge.className = "badge badge-preview";
      previewBadge.textContent = "Preview (30s)";
      sub.appendChild(previewBadge);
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

function renderSearchArtists(artists) {
  els.searchArtists.replaceChildren();
  if (!artists || !artists.length) {
    els.searchArtists.classList.add("hidden");
    return;
  }
  els.searchArtists.classList.remove("hidden");
  for (const artist of artists) {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "artist-chip";
    if (isSafeHttpUrl(artist.thumbnail_url)) {
      const img = document.createElement("img");
      img.src = artist.thumbnail_url;
      img.alt = "";
      chip.appendChild(img);
    }
    const label = document.createElement("span");
    label.textContent = artist.subscribers ? `${artist.name} (${artist.subscribers})` : artist.name;
    chip.appendChild(label);
    chip.addEventListener("click", () => openArtistByParams({ artist_id: artist.id }, artist.name));
    els.searchArtists.appendChild(chip);
  }
}

function renderSearchResults(tracks, artists = []) {
  renderSearchArtists(artists);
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
    const authorLabel = track.artist || track.uploader;
    if (authorLabel) {
      const authorBtn = document.createElement("button");
      authorBtn.type = "button";
      authorBtn.className = "link-btn";
      authorBtn.textContent = authorLabel;
      authorBtn.addEventListener("click", () => openArtistFromTrack(track));
      sub.append(authorBtn, ` · ${formatDuration(track.duration)}`);
    } else {
      sub.textContent = formatDuration(track.duration);
    }
    if (track.is_preview) {
      const previewBadge = document.createElement("span");
      previewBadge.className = "badge badge-preview";
      previewBadge.textContent = "Preview (30s)";
      sub.appendChild(previewBadge);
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

function buildTrackRow(track) {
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
  const subParts = [track.artist || track.uploader, formatDuration(track.duration)].filter(Boolean);
  sub.textContent = subParts.join(" · ");
  if (track.is_preview) {
    const previewBadge = document.createElement("span");
    previewBadge.className = "badge badge-preview";
    previewBadge.textContent = "Preview (30s)";
    sub.appendChild(previewBadge);
  }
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
  return li;
}

function renderArtistView() {
  const data = currentArtistData;
  if (!data) return;

  inAlbumView = false;
  els.btnChannelBack.classList.add("hidden");
  els.albumHeader.classList.add("hidden");
  els.channelTitle.textContent = data.artist?.name || "Автор";
  const sourceLabels = {
    ytmusic: "YouTube Music",
    soundcloud: "SoundCloud",
    youtube_channel: "Канал YouTube",
  };
  els.channelSourceBadge.textContent = sourceLabels[data.source] || "Канал YouTube";

  if (isSafeHttpUrl(data.artist?.thumbnail_url)) {
    els.channelAvatar.src = data.artist.thumbnail_url;
    els.channelAvatar.classList.remove("hidden");
  } else {
    els.channelAvatar.classList.add("hidden");
  }

  const hasReleases = (data.albums?.length || 0) > 0 || (data.singles?.length || 0) > 0;
  if (hasReleases) {
    els.channelTabs.classList.remove("hidden");
  } else {
    els.channelTabs.classList.add("hidden");
    currentArtistTab = "top_songs";
  }

  els.tabTopSongs.classList.toggle("active", currentArtistTab === "top_songs");
  els.tabReleases.classList.toggle("active", currentArtistTab === "releases");

  els.channelResults.replaceChildren();
  els.channelReleases.replaceChildren();

  if (currentArtistTab === "top_songs") {
    els.channelResults.classList.remove("hidden");
    els.channelReleases.classList.add("hidden");
    currentBatchTracks = data.top_songs || [];
    els.btnChannelAddAll.textContent = "Добавить все";
    els.btnChannelAddAll.classList.remove("hidden");
    els.btnChannelAddAll.disabled = currentBatchTracks.length === 0;
    for (const track of currentBatchTracks) {
      els.channelResults.appendChild(buildTrackRow(track));
    }
  } else {
    els.channelResults.classList.add("hidden");
    els.channelReleases.classList.remove("hidden");
    els.btnChannelAddAll.classList.add("hidden");
    currentBatchTracks = [];
    const releases = [...(data.albums || []), ...(data.singles || [])].sort((a, b) => {
      const ya = parseInt(a.year, 10);
      const yb = parseInt(b.year, 10);
      const validA = !Number.isNaN(ya);
      const validB = !Number.isNaN(yb);
      if (validA && validB) return yb - ya;
      if (validA) return -1;
      if (validB) return 1;
      return 0;
    });
    for (const rel of releases) {
      const card = document.createElement("button");
      card.type = "button";
      card.className = "release-card";
      if (isSafeHttpUrl(rel.thumbnail_url)) {
        const img = document.createElement("img");
        img.className = "release-cover";
        img.src = rel.thumbnail_url;
        img.alt = "";
        card.appendChild(img);
      }
      const title = document.createElement("div");
      title.className = "release-title";
      title.textContent = rel.title;
      const meta = document.createElement("div");
      meta.className = "release-meta";
      const kind = rel.type === "album" ? "Альбом" : "Сингл";
      meta.textContent = rel.year ? `${kind} · ${rel.year}` : kind;
      card.append(title, meta);
      card.addEventListener("click", () => openAlbumPage(rel.browse_id, rel.title));
      els.channelReleases.appendChild(card);
    }
  }
}

async function openAlbumPage(browseId, fallbackTitle = "Альбом") {
  inAlbumView = true;
  els.channelTabs.classList.add("hidden");
  els.channelReleases.classList.add("hidden");
  els.channelResults.classList.remove("hidden");
  els.channelResults.replaceChildren();
  els.btnChannelBack.classList.remove("hidden");
  els.btnChannelAddAll.classList.remove("hidden");
  els.btnChannelAddAll.textContent = "Добавить весь альбом";
  els.btnChannelAddAll.disabled = true;
  els.channelLoading.classList.remove("hidden");
  els.albumHeader.classList.add("hidden");

  try {
    const album = await apiRequest(`/api/album/${encodeURIComponent(browseId)}`);
    els.albumHeader.classList.remove("hidden");
    els.albumTitle.textContent = album.title || fallbackTitle;
    const subParts = [album.artist, album.year].filter(Boolean);
    els.albumSubtitle.textContent = subParts.join(" · ");
    if (isSafeHttpUrl(album.thumbnail_url)) {
      els.albumCover.src = album.thumbnail_url;
      els.albumCover.classList.remove("hidden");
    } else {
      els.albumCover.classList.add("hidden");
    }
    currentBatchTracks = album.tracks || [];
    els.btnChannelAddAll.disabled = currentBatchTracks.length === 0;
    for (const track of currentBatchTracks) {
      els.channelResults.appendChild(buildTrackRow(track));
    }
  } catch (err) {
    showToast(err.message, true);
  } finally {
    els.channelLoading.classList.add("hidden");
  }
}

function openArtistFromTrack(track) {
  const params = {};
  if (track.artist_id) params.artist_id = track.artist_id;
  if (track.video_id) params.video_id = track.video_id;
  if (track.channel_id) params.channel_id = track.channel_id;
  if (track.artist) params.artist = track.artist;
  if (track.uploader) params.uploader = track.uploader;
  if (track.title) params.title = track.title;
  if (track.channel_url) params.channel_url = track.channel_url;
  openArtistByParams(params, track.artist || track.uploader || "Автор");
}

async function openArtistByParams(params, label = "Автор") {
  els.channelCard.classList.remove("hidden");
  els.channelTitle.textContent = label;
  els.channelAvatar.classList.add("hidden");
  els.channelTabs.classList.add("hidden");
  els.btnChannelBack.classList.add("hidden");
  els.albumHeader.classList.add("hidden");
  els.channelReleases.classList.add("hidden");
  els.channelResults.classList.remove("hidden");
  els.channelLoading.classList.remove("hidden");
  els.channelResults.replaceChildren();
  els.btnChannelAddAll.disabled = true;
  currentBatchTracks = [];
  currentArtistData = null;
  currentArtistTab = "top_songs";
  els.channelCard.scrollIntoView({ behavior: "smooth", block: "nearest" });

  try {
    const qs = new URLSearchParams(params);
    const data = await apiRequest(`/api/artist?${qs.toString()}`);
    currentArtistData = data;
    renderArtistView();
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

function updateSearchSourceUI() {
  for (const btn of [els.srcYtmusic, els.srcYoutube, els.srcSoundcloud]) {
    btn.classList.toggle("active", btn.dataset.source === searchSource);
  }
}

function bindEvents() {
  updateSearchSourceUI();
  for (const btn of [els.srcYtmusic, els.srcYoutube, els.srcSoundcloud]) {
    btn.addEventListener("click", () => {
      searchSource = btn.dataset.source;
      localStorage.setItem("loogika_search_source", searchSource);
      updateSearchSourceUI();
    });
  }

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
          body: JSON.stringify({ query, source: searchSource }),
        });
        renderSearchResults(data.results || [], data.artists || []);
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
    currentBatchTracks = [];
    currentArtistData = null;
  });

  els.btnChannelBack.addEventListener("click", () => {
    if (currentArtistData) {
      renderArtistView();
    }
  });

  els.tabTopSongs.addEventListener("click", () => {
    currentArtistTab = "top_songs";
    renderArtistView();
  });

  els.tabReleases.addEventListener("click", () => {
    currentArtistTab = "releases";
    renderArtistView();
  });

  els.btnChannelAddAll.addEventListener("click", async () => {
    if (!currentBatchTracks.length) return;
    els.btnChannelAddAll.disabled = true;
    try {
      const data = await apiRequest("/api/queue/add-batch", {
        method: "POST",
        body: JSON.stringify({ tracks: currentBatchTracks.slice(0, 50) }),
      });
      state.player = data.state;
      renderPlayer();
      showToast(`Добавлено треков: ${data.added}`);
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
