const elements = {
  form: document.querySelector("#search-form"),
  query: document.querySelector("#query"),
  language: document.querySelector("#language"),
  license: document.querySelector("#license"),
  minStars: document.querySelector("#min-stars"),
  maxStars: document.querySelector("#max-stars"),
  topic: document.querySelector("#topic"),
  archived: document.querySelector("#include-archived"),
  sort: document.querySelector("#sort"),
  results: document.querySelector("#results"),
  resultsTitle: document.querySelector("#results-title"),
  caption: document.querySelector("#results-caption"),
  pageNote: document.querySelector("#page-note"),
  next: document.querySelector("#next-page"),
  dialog: document.querySelector("#detail-dialog"),
  detail: document.querySelector("#detail-content"),
  toast: document.querySelector("#toast"),
  serviceDot: document.querySelector("#service-dot"),
  serviceLabel: document.querySelector("#service-label"),
};

const state = { cursor: null, nextCursor: null, count: 0, total: 0, toastTimer: null };

function escapeHtml(value = "") {
  return String(value).replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[character]);
}

function number(value) {
  return new Intl.NumberFormat().format(value || 0);
}

function ownerOf(fullName) {
  return (fullName || "").split("/")[0] || "github";
}

function githubUrl(fullName) {
  return `https://github.com/${(fullName || "").split("/").map(encodeURIComponent).join("/")}`;
}

function notify(message) {
  elements.toast.textContent = message;
  elements.toast.classList.add("visible");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => elements.toast.classList.remove("visible"), 3200);
}

async function request(path) {
  const response = await fetch(path, { headers: { Accept: "application/json" } });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || `Request failed (${response.status})`);
  }
  return response.json();
}

function paramsForSearch(cursor = null) {
  const params = new URLSearchParams({ page_size: "20", sort: elements.sort.value });
  const values = [
    ["q", elements.query.value.trim()],
    ["language", elements.language.value.trim()],
    ["license", elements.license.value.trim()],
    ["min_stars", elements.minStars.value],
    ["max_stars", elements.maxStars.value],
    ["topic", elements.topic.value.trim()],
  ];
  values.forEach(([key, value]) => {
    if (value) params.set(key, value);
  });
  if (elements.archived.checked) params.set("include_archived", "true");
  if (cursor) params.set("cursor", cursor);
  return params;
}

function renderRepository(repository) {
  const owner = ownerOf(repository.full_name);
  const topics = (repository.topics || []).slice(0, 4)
    .map((topic) => `<span class="topic">${escapeHtml(topic)}</span>`).join("");
  const updated = repository.repo_pushed_at
    ? new Date(repository.repo_pushed_at).toLocaleDateString(undefined, { year: "numeric", month: "short" })
    : "Update date unavailable";
  const projectLink = repository.is_indexed
    ? `<button type="button" data-repository="${repository.id}">${escapeHtml(repository.full_name)}</button>`
    : `<a href="${escapeHtml(githubUrl(repository.full_name))}" target="_blank" rel="noopener noreferrer">${escapeHtml(repository.full_name)} ↗</a>`;
  return `<article class="repo-card">
    <img class="avatar" src="https://github.com/${encodeURIComponent(owner)}.png?size=84" alt="" loading="lazy" referrerpolicy="no-referrer" />
    <div class="repo-main">
      <h3 class="repo-title">${projectLink}</h3>
      <p class="repo-description">${escapeHtml(repository.description || "No project description provided.")}</p>
      <div class="repo-meta">
        ${repository.primary_language ? `<span><i class="language-dot"></i>${escapeHtml(repository.primary_language)}</span>` : ""}
        ${repository.license_spdx ? `<span>${escapeHtml(repository.license_spdx)} license</span>` : ""}
        <span>Updated ${escapeHtml(updated)}</span>
        ${repository.is_archived ? "<span>Archived</span>" : ""}
        ${repository.is_indexed ? "<span>Indexed here</span>" : ""}
      </div>
      ${topics ? `<div class="topics">${topics}</div>` : ""}
    </div>
    <div class="repo-stars"><span class="star">★</span> ${number(repository.stars)}</div>
  </article>`;
}

function showEmpty() {
  elements.results.innerHTML = `<div class="empty-state">
    <span class="empty-symbol" aria-hidden="true">⌕</span>
    <h3>No matching projects found</h3>
    <p>Try a different phrase or reset a filter.</p>
  </div>`;
}

function showError(error) {
  elements.results.innerHTML = `<div class="empty-state error-state"><span class="empty-symbol" aria-hidden="true">!</span><h3>GitHub search failed</h3><p>${escapeHtml(error.message)}</p><button class="search-button" type="button" id="retry-search">Try again</button></div>`;
  document.querySelector("#retry-search")?.addEventListener("click", () => loadResults(false));
}

async function loadResults(append = false) {
  elements.results.setAttribute("aria-busy", "true");
  elements.next.disabled = true;
  elements.caption.textContent = "Searching GitHub…";
  if (!append) {
    state.cursor = null;
    state.count = 0;
    state.total = 0;
    elements.results.innerHTML = '<div class="loading">Searching public GitHub repositories…</div>';
  }
  try {
    const data = await request(`/api/v1/github-search?${paramsForSearch(append ? state.cursor : null)}`);
    state.nextCursor = data.next_cursor;
    state.total = data.total_count || 0;
    state.count += data.items.length;
    elements.resultsTitle.textContent = elements.query.value.trim() ? "Matching projects" : "Popular projects";
    if (!append) elements.results.innerHTML = "";
    if (data.items.length) {
      elements.results.insertAdjacentHTML("beforeend", data.items.map(renderRepository).join(""));
    } else if (!append) {
      showEmpty();
    }
    elements.serviceDot.classList.remove("offline");
    elements.serviceLabel.textContent = "Live GitHub search";
    elements.caption.textContent = state.total
      ? `${number(state.total)} matching repositories · ${number(state.count)} shown`
      : "No repositories matched";
    elements.pageNote.textContent = state.nextCursor
      ? "GitHub limits search pagination to 1,000 results per query."
      : state.count >= 1000 && state.total > state.count
        ? "GitHub search results are capped at 1,000 per query."
        : state.count ? "End of GitHub results" : "";
    elements.next.disabled = !state.nextCursor;
  } catch (error) {
    showError(error);
    elements.caption.textContent = "Search is temporarily unavailable";
    elements.serviceDot.classList.add("offline");
    elements.serviceLabel.textContent = "GitHub unavailable";
  } finally {
    elements.results.setAttribute("aria-busy", "false");
  }
}

async function openRepository(id) {
  elements.detail.innerHTML = '<p class="loading">Opening indexed repository…</p>';
  elements.dialog.showModal();
  try {
    const [repository, files] = await Promise.all([
      request(`/api/v1/repositories/${id}`),
      request(`/api/v1/repositories/${id}/files?page_size=12`),
    ]);
    const owner = ownerOf(repository.full_name);
    const fileButtons = files.items.map((file) => `<button class="file-button" type="button" data-file="${file.id}" data-repository="${repository.id}" title="${escapeHtml(file.path)}">${escapeHtml(file.path)}</button>`).join("");
    const readme = repository.readme_content
      ? `<section class="detail-section"><h3>From the project README</h3><pre class="readme">${escapeHtml(repository.readme_content.slice(0, 5000))}</pre></section>`
      : "";
    elements.detail.innerHTML = `<div class="detail-heading"><img class="avatar" src="https://github.com/${encodeURIComponent(owner)}.png?size=100" alt="" /><div><h2 id="detail-title">${escapeHtml(repository.full_name)}</h2><span class="repo-owner">${escapeHtml(repository.primary_language || "Open source")}</span></div></div>
      <p class="detail-description">${escapeHtml(repository.description || "No project description provided.")}</p>
      <div class="detail-stats"><span><b class="star">★</b> ${number(repository.stars)} stars</span><span>${number(repository.forks)} forks</span><span>${number(repository.file_count ?? files.items.length)} indexed files</span>${repository.license_spdx ? `<span>${escapeHtml(repository.license_spdx)}</span>` : ""}</div>
      ${readme}
      <section class="detail-section"><h3>Explore the files</h3><div class="file-list">${fileButtons || "<p class='detail-description'>No files were indexed for this repository.</p>"}</div><div id="file-view"></div></section>
      <p class="detail-description"><a href="${escapeHtml(githubUrl(repository.full_name))}" target="_blank" rel="noopener noreferrer">View this project on GitHub ↗</a></p>`;
  } catch (error) {
    elements.detail.innerHTML = `<p class="error-state">${escapeHtml(error.message)}</p>`;
  }
}

elements.form.addEventListener("submit", (event) => {
  event.preventDefault();
  loadResults(false);
});

document.querySelectorAll("[data-query]").forEach((button) => button.addEventListener("click", () => {
  elements.query.value = button.dataset.query;
  loadResults(false);
}));

[elements.language, elements.license, elements.minStars, elements.maxStars, elements.topic, elements.archived, elements.sort]
  .forEach((control) => control.addEventListener("change", () => loadResults(false)));

document.querySelector("#clear-filters").addEventListener("click", () => {
  elements.language.value = "";
  elements.license.value = "";
  elements.minStars.value = "";
  elements.maxStars.value = "";
  elements.topic.value = "";
  elements.archived.checked = false;
  elements.sort.value = "relevance";
  loadResults(false);
});

elements.next.addEventListener("click", () => {
  state.cursor = state.nextCursor;
  loadResults(true);
});

document.addEventListener("click", (event) => {
  const repository = event.target.closest("[data-repository]");
  if (repository && !repository.hasAttribute("data-file")) openRepository(repository.dataset.repository);
  const file = event.target.closest("[data-file]");
  if (file) {
    request(`/api/v1/repositories/${file.dataset.repository}/files/${file.dataset.file}`)
      .then((data) => {
        document.querySelector("#file-view").innerHTML = `<h3 class="detail-section">${escapeHtml(data.path)}</h3><pre class="file-content">${escapeHtml(data.content.slice(0, 18000))}</pre>`;
      })
      .catch((error) => notify(error.message));
  }
});

document.querySelector("#close-dialog").addEventListener("click", () => elements.dialog.close());
elements.dialog.addEventListener("click", (event) => {
  if (event.target === elements.dialog) elements.dialog.close();
});

elements.serviceLabel.textContent = "Searching GitHub";
loadResults(false);
