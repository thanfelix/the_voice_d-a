const MOTIVATIONAL_QUOTES = [
  "Aqui no The Voice da Firma, nenhuma voz fica em silêncio! Não precisa ter afinação de estúdio — só coragem e ritmo no coração. Suba no palco, pegue o microfone e brilhe!",
  "Se até modelo sem tuning vai pra produção, você também pode ir pro palco! Solta a voz!",
  "Erro de pitch? A gente trata como outlier, normaliza na palma e aplaude do mesmo jeito!",
  "O único KPI de hoje é a diversão do time. Escolha sua música e brilhe no The Voice da Firma!",
  "Dados mostram que 100% de quem sobe no karaokê sai com uma história épica pra contar. Sua vez!"
];

const TIERS = [
  { key: "talent", emoji: "🌟", label: "Um talento !!", points: 5 },
  { key: "guitar", emoji: "🎸", label: "Com um violão, passa !", points: 3 },
  { key: "tomato", emoji: "🍅", label: "Jogaria um tomate", points: 1 }
];

let quoteIndex = 0;
let cachedSongs = [];
let currentJuror = null;

function syncJurorUI(name = "") {
  currentJuror = name || null;
  document.getElementById("header-juror-name").textContent = currentJuror || "Não identificado";
  document.getElementById("logout-btn").hidden = !currentJuror;
  document.getElementById("open-juror-login").hidden = Boolean(currentJuror);
  document.getElementById("juror-login-form").hidden = Boolean(currentJuror);
  document.getElementById("juror-register-form").hidden = true;
  document.getElementById("juror-logged-in").hidden = !currentJuror;
  document.getElementById("voter-auth-status").textContent = currentJuror
    ? `Conectado como ${currentJuror}. Cada conta tem 1 voto por cantor.`
    : "Entre ou crie uma conta para votar. Cada conta tem 1 voto por cantor.";
}

function showToast(message) {
  const toast = document.getElementById("toast");
  toast.textContent = message;
  toast.classList.add("show");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => toast.classList.remove("show"), 3200);
}

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text;
  return div.innerHTML;
}

function rankBadge(index, points) {
  if (points === 0) return `#${index + 1}`;
  if (index === 0) return "🥇";
  if (index === 1) return "🥈";
  if (index === 2) return "🥉";
  return `#${index + 1}`;
}

function switchView(viewName) {
  document.querySelectorAll(".nav-btn[data-view]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === viewName);
  });
  document.querySelectorAll(".view-panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === `view-${viewName}`);
  });

  if (viewName === "stage") refreshLeaderboard();
  if (viewName === "rankings") loadRankingsView();
  if (viewName === "songs") loadSongsView();
  if (viewName === "jurors") loadJurorsView();
}

async function authenticateJuror(endpoint, name, password) {
  const res = await fetch(endpoint, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, password })
  });
  const payload = await res.json();
  if (!res.ok) {
    throw new Error(payload.detail || "Não foi possível autenticar.");
  }
  syncJurorUI(payload.name);
  return payload;
}

async function loadCurrentJuror() {
  const res = await fetch("/api/auth/me");
  if (res.ok) {
    const payload = await res.json();
    syncJurorUI(payload.name);
    return;
  }
  syncJurorUI();
  if (res.status !== 401) showToast("Não foi possível verificar sua sessão.");
}

async function registerSinger(name, song, artist) {
  const res = await fetch("/api/singers", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, song, artist })
  });
  const payload = await res.json();
  if (!res.ok) {
    throw new Error(payload.detail || "Erro ao cadastrar cantor.");
  }
  return payload;
}

async function fetchSingers() {
  const res = await fetch("/api/singers");
  if (!res.ok) throw new Error("Não foi possível carregar os cantores.");
  return res.json();
}

function renderSingers(data) {
  const { singers, summary } = data;
  document.getElementById("kpi-singers").textContent = summary.total_singers;
  document.getElementById("kpi-votes").textContent = summary.total_votes;
  document.getElementById("kpi-points").textContent = summary.total_points;

  const container = document.getElementById("singers-list");
  if (!singers.length) {
    container.innerHTML = `
      <div class="empty-state card">
        <p>🎤 O palco está esperando o primeiro corajoso! Cadastre o primeiro cantor ao lado.</p>
      </div>
    `;
    return;
  }

  const maxPoints = Math.max(...singers.map((s) => s.total_points), 1);

  container.innerHTML = singers
    .map((singer, idx) => {
      const pct = Math.round((singer.total_points / maxPoints) * 100);
      const songText = singer.artist
        ? `${escapeHtml(singer.song)} — ${escapeHtml(singer.artist)}`
        : escapeHtml(singer.song);

      const myVotesPill = singer.my_vote
        ? `<span class="my-votes-pill">✓ Você já votou</span>`
        : "";

      const buttonsHtml = TIERS.map((tier) => {
        const isSelected = singer.my_vote === tier.key;
        const activeClass = isSelected ? `active-${tier.key}` : "";
        return `
          <button
            type="button"
            class="vote-btn ${activeClass}"
            data-singer-id="${singer.id}"
            data-tier="${tier.key}"
          >
            <span>${tier.emoji} ${tier.label}</span>
            <small>+${tier.points} ${tier.points === 1 ? "pt" : "pts"}${isSelected ? " • Seu voto" : ""}</small>
          </button>
        `;
      }).join("");

      return `
        <article class="card singer-card ${idx === 0 && singer.total_points > 0 ? "top-1" : ""}">
          <div class="singer-top">
            <div class="singer-title-wrap">
              <div class="rank-badge">${rankBadge(idx, singer.total_points)}</div>
              <div>
                <h3 class="singer-name">${escapeHtml(singer.name)}</h3>
                <p class="singer-song">🎵 ${songText}</p>
              </div>
            </div>
            <div class="score-box">
              <div class="score-points">${singer.total_points} pts</div>
              <div class="score-meta">${singer.total_votes} ${singer.total_votes === 1 ? "voto" : "votos"} • média ${singer.avg_points}</div>
            </div>
          </div>

          <div class="progress-track" aria-hidden="true">
            <div class="progress-fill" style="width: ${pct}%"></div>
          </div>

          <div class="breakdown-row">
            <span>🌟 Um talento !!: <strong>${singer.breakdown.talent}</strong></span>
            <span>🎸 Com um violão, passa !: <strong>${singer.breakdown.guitar}</strong></span>
            <span>🍅 Jogaria um tomate: <strong>${singer.breakdown.tomato}</strong></span>
            ${myVotesPill}
          </div>

          <div class="vote-actions">
            ${buttonsHtml}
          </div>
        </article>
      `;
    })
    .join("");
}

async function refreshLeaderboard() {
  try {
    const data = await fetchSingers();
    renderSingers(data);
  } catch (err) {
    showToast(err.message || "Erro ao atualizar placar.");
  }
}

async function loadRankingsView() {
  try {
    const res = await fetch("/api/rankings");
    if (!res.ok) throw new Error("Erro ao carregar rankings.");
    const data = await res.json();

    const podiumEl = document.getElementById("podium-grid");
    if (!data.podium.length) {
      podiumEl.innerHTML = `<div class="card empty-state"><p>Ainda não há cantores no ranking.</p></div>`;
    } else {
      podiumEl.innerHTML = data.podium
        .map((s, idx) => {
          const medals = ["🥇", "🥈", "🥉"];
          return `
            <div class="card podium-card">
              <div class="podium-medal">${medals[idx]}</div>
              <h3>${escapeHtml(s.name)}</h3>
              <p class="singer-song">🎵 ${escapeHtml(s.song)}</p>
              <div class="podium-points">${s.total_points} pts</div>
              <small class="score-meta">${s.total_votes} votos • média ${s.avg_points}</small>
            </div>
          `;
        })
        .join("");
    }

    const tbody = document.getElementById("rankings-table-body");
    tbody.innerHTML = data.rankings
      .map(
        (s) => `
        <tr>
          <td><strong>#${s.rank}</strong></td>
          <td>${escapeHtml(s.name)}</td>
          <td>${escapeHtml(s.song)}${s.artist ? ` — ${escapeHtml(s.artist)}` : ""}</td>
          <td>${s.breakdown.talent}</td>
          <td>${s.breakdown.guitar}</td>
          <td>${s.breakdown.tomato}</td>
          <td>${s.total_votes}</td>
          <td>${s.avg_points}</td>
          <td><strong class="pts">${s.total_points}</strong></td>
        </tr>
      `
      )
      .join("");
  } catch (err) {
    showToast(err.message);
  }
}

function renderSongsGrid(filterText = "") {
  const term = filterText.trim().toLowerCase();
  const filtered = cachedSongs.filter(
    (item) =>
      !term ||
      item.song.toLowerCase().includes(term) ||
      item.singer_name.toLowerCase().includes(term) ||
      (item.artist && item.artist.toLowerCase().includes(term))
  );

  const grid = document.getElementById("songs-grid");
  if (!filtered.length) {
    grid.innerHTML = `<div class="card empty-state"><p>Nenhuma música encontrada.</p></div>`;
    return;
  }

  grid.innerHTML = filtered
    .map(
      (item) => `
      <article class="card song-card">
        <h3>🎵 ${escapeHtml(item.song)}</h3>
        <div class="song-card-meta">Cantor(a): <strong>${escapeHtml(item.singer_name)}</strong></div>
        ${item.artist ? `<div class="song-card-meta">Artista: ${escapeHtml(item.artist)}</div>` : ""}
        <div class="song-card-meta">Pontuação atual: <strong class="pts">${item.total_points} pts</strong> (${item.total_votes} votos)</div>
      </article>
    `
    )
    .join("");
}

async function loadSongsView() {
  try {
    const res = await fetch("/api/songs");
    if (!res.ok) throw new Error("Erro ao carregar músicas cadastradas.");
    const data = await res.json();
    cachedSongs = data.songs || [];
    renderSongsGrid(document.getElementById("songs-search").value);
  } catch (err) {
    showToast(err.message);
  }
}

async function loadJurorsView() {
  try {
    const res = await fetch("/api/jurors");
    if (!res.ok) throw new Error("Erro ao carregar jurados.");
    const data = await res.json();
    const listEl = document.getElementById("jurors-list");
    if (!data.jurors.length) {
      listEl.innerHTML = `<div class="empty-state"><p>Nenhum jurado logado ainda. Seja o primeiro!</p></div>`;
      return;
    }
    listEl.innerHTML = data.jurors
      .map(
        (j) => `
        <div class="juror-item">
          <div>
            <strong>${escapeHtml(j.name)}</strong>
            ${j.email ? `<small>${escapeHtml(j.email)}</small>` : ""}
          </div>
          <span class="pts">${j.votes_cast} ${j.votes_cast === 1 ? "voto" : "votos"}</span>
        </div>
      `
      )
      .join("");
  } catch (err) {
    showToast(err.message);
  }
}

async function handleVote(singerId, tier) {
  if (!currentJuror) {
    switchView("jurors");
    showToast("Entre na sua conta antes de votar.");
    return;
  }

  const res = await fetch("/api/vote", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      singer_id: Number(singerId),
      tier
    })
  });

  const payload = await res.json();
  if (!res.ok) {
    showToast(payload.detail || "Não foi possível registrar seu voto.");
    return;
  }

  showToast(`Voto registrado: ${payload.label} (+${payload.points} pts)!`);
  await refreshLeaderboard();
}

document.addEventListener("DOMContentLoaded", () => {
  loadCurrentJuror();

  document.querySelectorAll(".nav-btn[data-view]").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });

  document.getElementById("next-quote-btn").addEventListener("click", () => {
    quoteIndex = (quoteIndex + 1) % MOTIVATIONAL_QUOTES.length;
    document.getElementById("motivation-text").textContent = MOTIVATIONAL_QUOTES[quoteIndex];
  });

  document.getElementById("open-juror-login").addEventListener("click", () => {
    switchView("jurors");
  });

  document.getElementById("juror-login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = document.getElementById("juror-login-name").value.trim();
    const password = document.getElementById("juror-login-password").value;
    try {
      await authenticateJuror("/api/jurors/login", name, password);
      document.getElementById("juror-login-password").value = "";
      showToast(`Login realizado para ${name}!`);
      await loadJurorsView();
    } catch (err) {
      showToast(err.message);
    }
  });

  document.getElementById("juror-register-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = document.getElementById("juror-register-name").value.trim();
    const password = document.getElementById("juror-register-password").value;
    try {
      await authenticateJuror("/api/jurors/register", name, password);
      document.getElementById("juror-register-password").value = "";
      showToast(`Conta criada. Bem-vindo(a), ${name}!`);
      await loadJurorsView();
    } catch (err) {
      showToast(err.message);
    }
  });

  document.getElementById("show-register-form").addEventListener("click", () => {
    document.getElementById("juror-login-form").hidden = true;
    document.getElementById("juror-register-form").hidden = false;
  });

  document.getElementById("show-login-form").addEventListener("click", () => {
    document.getElementById("juror-register-form").hidden = true;
    document.getElementById("juror-login-form").hidden = false;
  });

  document.getElementById("logout-btn").addEventListener("click", async () => {
    const res = await fetch("/api/auth/logout", { method: "POST" });
    if (!res.ok) {
      showToast("Não foi possível sair da conta.");
      return;
    }
    syncJurorUI();
    showToast("Você saiu da conta.");
    await refreshLeaderboard();
  });

  document.getElementById("singer-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const nameEl = document.getElementById("singer-name");
    const songEl = document.getElementById("singer-song");
    const artistEl = document.getElementById("singer-artist");
    try {
      const payload = await registerSinger(nameEl.value, songEl.value, artistEl.value);
      nameEl.value = "";
      songEl.value = "";
      artistEl.value = "";
      showToast(`🎤 ${payload.name} entrou no line-up!`);
      await refreshLeaderboard();
    } catch (err) {
      showToast(err.message);
    }
  });

  document.getElementById("singer-form-full").addEventListener("submit", async (e) => {
    e.preventDefault();
    const nameEl = document.getElementById("singer-name-full");
    const songEl = document.getElementById("singer-song-full");
    const artistEl = document.getElementById("singer-artist-full");
    try {
      const payload = await registerSinger(nameEl.value, songEl.value, artistEl.value);
      nameEl.value = "";
      songEl.value = "";
      artistEl.value = "";
      showToast(`🎤 ${payload.name} entrou no line-up!`);
      switchView("stage");
    } catch (err) {
      showToast(err.message);
    }
  });

  document.getElementById("singers-list").addEventListener("click", async (e) => {
    const btn = e.target.closest(".vote-btn");
    if (!btn) return;
    await handleVote(btn.dataset.singerId, btn.dataset.tier);
  });

  document.getElementById("songs-search").addEventListener("input", (e) => {
    renderSongsGrid(e.target.value);
  });

  document.getElementById("refresh-btn").addEventListener("click", refreshLeaderboard);
  document.getElementById("refresh-rankings-btn").addEventListener("click", loadRankingsView);
  document.getElementById("refresh-songs-btn").addEventListener("click", loadSongsView);
  document.getElementById("refresh-jurors-btn").addEventListener("click", loadJurorsView);

  refreshLeaderboard();
  setInterval(() => {
    if (document.getElementById("view-stage").classList.contains("active")) {
      refreshLeaderboard();
    }
  }, 8000);
});
