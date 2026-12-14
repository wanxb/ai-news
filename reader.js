const layout = document.querySelector(".layout");
const lead = document.querySelector(".lead");
const leadDate = document.querySelector("#lead-date");
const leadStatus = document.querySelector("#lead-status");
const leadStory = document.querySelector("#lead-story");
const feed = document.querySelector("#recent-feed");
const feedStories = document.querySelector("#feed-stories");
const rankingPanel = document.querySelector(".leaderboard");
const rankStatus = document.querySelector("#rank-status");
const rankList = document.querySelector("#ranking-list");
const rankColumns = document.querySelector("#rank-columns");
const rankMethod = document.querySelector("#rank-method");
const rankNav = document.querySelector(".rank-nav");
const periodButtons = [...document.querySelectorAll("[data-period]")];
const archive = document.querySelector(".archive");
const archiveControls = document.querySelector("#archive-controls");
const archiveHeading = document.querySelector("#edition-heading");
const editionDate = document.querySelector("#edition-date");
const editionCount = document.querySelector("#edition-count");
const archiveStatus = document.querySelector("#archive-status");
const archiveStories = document.querySelector("#archive-stories");
const editionPicker = document.querySelector("#edition");
const newerButton = document.querySelector("#edition-newer");
const olderButton = document.querySelector("#edition-older");
const routeLinks = [...document.querySelectorAll("[data-route]")];

const number = new Intl.NumberFormat("zh-CN");
const isoDate = /^\d{4}-\d{2}-\d{2}$/;
const daysInMs = 86_400_000;
const yesterday = new Date(Date.now() + 8 * 3_600_000 - daysInMs).toISOString().slice(0, 10);
const archiveCache = new Map();

let ranking;
let archiveDates;
let rankError = false;
let archiveError = false;
let renderedRanking;
let requestedNews;
let newsRequest = 0;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function outgoingLink(title, href, arrow = true) {
  const link = element("a", title);
  link.href = href;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  if (arrow) {
    const mark = element("span", "↗", "out-arrow");
    mark.setAttribute("aria-hidden", "true");
    link.append(mark);
  }
  return link;
}

function route(params) {
  const url = new URL(location.href);
  for (const [key, value] of Object.entries(params)) {
    if (value) url.searchParams.set(key, value);
    else url.searchParams.delete(key);
  }
  return url;
}

function navigate(params) {
  const url = route(params);
  if (url.href === location.href) return;
  const origin = document.activeElement;
  history.pushState(null, "", url);
  renderRoute();
  if ("view" in params) {
    // A link inside the previous view can disappear as it opens a new section.
    if (origin?.closest("[hidden]")) layout.focus({ preventScroll: true });
    window.scrollTo(0, 0);
    notifyHost({ type: "ai-news:navigate" });
  }
}

function dateLabel(date, showYear = date.slice(0, 4) !== yesterday.slice(0, 4)) {
  const [year, month, day] = date.split("-");
  return (showYear ? year + " 年 " : "") + Number(month) + " 月 " + Number(day) + " 日";
}

function dateNode(date, label = dateLabel(date)) {
  const time = element("time", label);
  time.dateTime = date;
  return time;
}

function rankEntry(row, index, maxStars, full) {
  const entry = element("li", null, "rank-entry");
  const position = element("span", String(index + 1).padStart(2, "0"), "rank-position");
  position.setAttribute("aria-hidden", "true");

  const [owner, repo] = row.name.split("/");
  const path = [owner, repo].map(encodeURIComponent).join("/");
  const link = outgoingLink(null, "https://github.com/" + path, false);
  link.className = "rank-row";
  const project = element("span", null, "rank-name");
  project.append(element("span", owner + " /", "rank-owner"), element("span", repo, "rank-repo"));

  const count = element("span", null, "stars");
  const visualCount = element("span", "+" + number.format(row.stars));
  visualCount.setAttribute("aria-hidden", "true");
  count.append(visualCount, element("span", number.format(row.stars) + " 位新增 Star 用户", "sr-only"));

  // Every bar uses the same zero-to-leader scale within its selected window.
  const meter = element("span", null, "rank-meter");
  meter.setAttribute("aria-hidden", "true");
  const bar = element("span");
  const share = maxStars > 0 ? Math.max(0, Math.min(1, row.stars / maxStars)) : 0;
  bar.style.inlineSize = share * 100 + "%";
  meter.append(bar);

  link.append(position, project, count, meter);
  entry.append(link);
  if (full && row.description) entry.append(element("p", row.description, "rank-description"));
  return entry;
}

function renderRanking(period, full) {
  rankNav.hidden = full;
  rankMethod.hidden = !full;
  for (const button of periodButtons) button.setAttribute("aria-pressed", String(button.dataset.period === period));
  if (!ranking) {
    rankStatus.textContent = rankError ? "榜单暂时无法载入。" : "正在加载榜单…";
    return;
  }

  // Avoid replacing a focused project when the independently loaded archive index arrives.
  const key = period + (full ? ":full" : ":preview");
  if (key === renderedRanking) return;
  renderedRanking = key;
  const current = ranking.periods[period];
  const range = current.start === current.end
    ? dateLabel(current.end)
    : dateLabel(current.start) + " – " + dateLabel(current.end);
  rankStatus.textContent = range + (ranking.through < yesterday ? " · 待更新" : "");
  periodButtons[0].textContent = ranking.through === yesterday ? "昨日" : "单日";
  rankColumns.hidden = current.rows.length === 0;
  if (!current.rows.length) rankStatus.append(" · 这一时段暂无符合条件的项目");

  const maxStars = Math.max(0, ...current.rows.map((row) => row.stars));
  const rows = full ? current.rows : current.rows.slice(0, 5);
  rankList.replaceChildren(...rows.map((row, index) => rankEntry(row, index, maxStars, full)));
}

async function getJSON(path) {
  const response = await fetch(path);
  if (!response.ok) throw new Error(path + " unavailable");
  return response.json();
}

// Archive metadata is content, so only valid HTTP(S) article URLs become links.
function readEdition(date) {
  if (!archiveCache.has(date)) {
    const pending = getJSON("./Archive/" + date + ".json").then((edition) => {
      if (edition.date !== date || !Array.isArray(edition.items)) throw new Error("Invalid edition");
      const items = edition.items.flatMap((item) => {
        let url;
        try { url = new URL(item.url); } catch { return []; }
        if (!["https:", "http:"].includes(url.protocol)) return [];
        const source = [item.source, item.platform, item.account].filter(Boolean).join(" · ");
        return [{ ...item, date: isoDate.test(item.date) ? item.date : date, url: url.href, source }];
      });
      return { items, archiveOnly: edition.archiveOnly === true };
    }).catch((error) => {
      archiveCache.delete(date);
      throw error;
    });
    archiveCache.set(date, pending);
  }
  return archiveCache.get(date);
}

function newestUnique(items) {
  const byUrl = new Map();
  for (const item of [...items].sort((a, b) => b.date.localeCompare(a.date))) {
    if (!byUrl.has(item.url)) byUrl.set(item.url, item);
  }
  return [...byUrl.values()];
}

function storyMeta(story, showDate) {
  const meta = element("p", story.source, "story-meta");
  if (showDate) meta.append(dateNode(story.date, story.date.slice(5).replace("-", ".")));
  return meta;
}

function storyItem(story, headingTag, inArchive) {
  const entry = element("li", null, "story");
  const heading = element(headingTag, null, "story-title");
  heading.append(outgoingLink(story.title, story.url));
  entry.append(storyMeta(story, !inArchive), heading);
  if (inArchive && story.summary) entry.append(element("p", story.summary, "story-description"));
  return entry;
}

function renderLead(story) {
  leadDate.hidden = !story;
  leadStory.replaceChildren();
  if (!story) return;

  leadDate.dateTime = story.date;
  leadDate.textContent = dateLabel(story.date);
  const link = outgoingLink(null, story.url, false);
  link.className = "feature-story";
  link.setAttribute("aria-labelledby", "feature-title");
  const content = element("div");
  const title = element("h3", story.title);
  title.id = "feature-title";
  content.append(storyMeta(story, false), title);
  if (story.summary) content.append(element("p", story.summary, "story-description"));
  link.append(content, element("span", "阅读原文 ↗", "feature-link"));
  leadStory.append(link);
}

function setStatus(node, text) {
  node.textContent = text;
  node.hidden = text === "";
}

async function overviewEditions() {
  // A legacy capture can stay in the archive without leading the digest. Look back only
  // over recent editions so an outage cannot trigger requests for the entire archive.
  const editions = [];
  let failed = false;
  let offset = 0;
  while (editions.length < 2 && offset < Math.min(5, archiveDates.length)) {
    const batch = archiveDates.slice(offset, Math.min(5, offset + 2 - editions.length));
    offset += batch.length;
    const results = await Promise.allSettled(batch.map(readEdition));
    for (const result of results) {
      if (result.status === "rejected") failed = true;
      else if (!result.value.archiveOnly && result.value.items.length) editions.push(result.value);
    }
  }
  return { stories: newestUnique(editions.flatMap((edition) => edition.items)), failed };
}

function renderArchiveGroups(stories) {
  const groups = new Map();
  for (const story of stories) {
    if (!groups.has(story.date)) groups.set(story.date, []);
    groups.get(story.date).push(story);
  }
  archiveStories.replaceChildren(...[...groups].map(([date, items]) => {
    const group = element("section", null, "archive-group");
    const heading = element("h4");
    heading.append(dateNode(date, date.slice(5).replace("-", ".")));
    const list = element("ul", null, "story-list");
    list.append(...items.map((item) => storyItem(item, "h5", true)));
    group.append(heading, list);
    return group;
  }));
}

async function renderNews(view, date) {
  const status = view === "archive" ? archiveStatus : leadStatus;
  if (!archiveDates?.length) {
    setStatus(status, archiveError ? "资讯暂时无法载入。" : "正在加载资讯…");
    return;
  }

  const selected = archiveDates.includes(date) ? date : archiveDates[0];
  const key = view === "archive" ? selected : "overview";
  if (requestedNews === key) return;
  requestedNews = key;
  const request = ++newsRequest;

  // An older response may populate the cache, but it must not replace the current view.
  if (view === "overview") {
    setStatus(leadStatus, "正在加载资讯…");
    renderLead(null);
    feed.hidden = true;
    const { stories, failed } = await overviewEditions();
    if (request !== newsRequest) return;
    renderLead(stories[0]);
    feedStories.replaceChildren(...stories.slice(1, 7).map((item) => storyItem(item, "h3", false)));
    feed.hidden = stories.length < 2;
    setStatus(leadStatus, failed ? "部分资讯暂时无法载入。" : stories.length ? "" : "近期暂无资讯。");
    if (failed) requestedNews = undefined;
    return;
  }

  archiveControls.hidden = false;
  editionPicker.value = selected;
  newerButton.disabled = editionPicker.selectedIndex === 0;
  olderButton.disabled = editionPicker.selectedIndex === archiveDates.length - 1;
  archiveHeading.hidden = false;
  editionDate.dateTime = selected;
  editionDate.textContent = dateLabel(selected, true);
  editionCount.textContent = "";
  archiveStories.replaceChildren();
  setStatus(archiveStatus, "正在加载日报…");
  try {
    const edition = await readEdition(selected);
    if (request !== newsRequest) return;
    const stories = newestUnique(edition.items);
    editionCount.textContent = number.format(stories.length) + " 条";
    renderArchiveGroups(stories);
    setStatus(archiveStatus, edition.archiveOnly ? "这期包含旧版采集的站点导航链接。" : stories.length ? "" : "该日期暂无资讯。");
  } catch {
    if (request !== newsRequest) return;
    setStatus(archiveStatus, "日报暂时无法载入。");
    requestedNews = undefined;
  }
}

function renderRoute() {
  const params = new URLSearchParams(location.search);
  const requested = params.get("view");
  const view = requested === "archive" || requested === "rank" ? requested : "overview";
  const requestedPeriod = params.get("period");
  const period = periodButtons.some((button) => button.dataset.period === requestedPeriod) ? requestedPeriod : "week";
  layout.dataset.view = view;
  lead.hidden = view !== "overview";
  feed.hidden = view !== "overview" || feedStories.children.length === 0;
  rankingPanel.hidden = view === "archive";
  archive.hidden = view !== "archive";

  for (const link of routeLinks) {
    const next = link.dataset.route;
    link.href = route({ view: next === "overview" ? null : next, date: null });
    if (!link.closest(".views")) continue;
    if (view === next) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }

  if (!rankingPanel.hidden) renderRanking(period, view === "rank");
  if (view !== "rank") void renderNews(view, params.get("date"));
}

for (const link of routeLinks) {
  link.addEventListener("click", (event) => {
    if (event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    const view = link.dataset.route;
    navigate({ view: view === "overview" ? null : view, date: null });
  });
}
for (const button of periodButtons) {
  button.addEventListener("click", () => {
    if (button.getAttribute("aria-pressed") !== "true") {
      navigate({ period: button.dataset.period === "week" ? null : button.dataset.period });
    }
  });
}
editionPicker.addEventListener("change", () => navigate({ date: editionPicker.value }));
newerButton.addEventListener("click", () => navigate({ date: archiveDates[editionPicker.selectedIndex - 1] }));
olderButton.addEventListener("click", () => navigate({ date: archiveDates[editionPicker.selectedIndex + 1] }));
window.addEventListener("popstate", renderRoute);

// Embed messages carry dimensions and theme only. Match the actual parent window and origin.
const parentOrigin = document.documentElement.dataset.embedded && parent !== window && document.referrer
  ? new URL(document.referrer).origin
  : null;
function notifyHost(message) {
  if (parentOrigin) parent.postMessage(message, parentOrigin);
}
if (parentOrigin) {
  const reader = document.querySelector(".reader");
  let lastHeight = 0;
  const reportSize = () => {
    const height = Math.ceil(reader.getBoundingClientRect().height);
    if (height === lastHeight) return;
    lastHeight = height;
    notifyHost({ type: "ai-news:size", height });
  };
  new ResizeObserver(reportSize).observe(reader);
  window.addEventListener("message", (event) => {
    if (event.source !== parent || event.origin !== parentOrigin || event.data?.type !== "ai-news:theme") return;
    if (event.data.theme === "light" || event.data.theme === "dark") document.documentElement.dataset.theme = event.data.theme;
  });
  reportSize();
}

renderRoute();

void getJSON("./github-ranking.json").then((snapshot) => {
  if (snapshot.version !== 1 || !isoDate.test(snapshot.through) || !["day", "week", "month"].every((key) => Array.isArray(snapshot.periods?.[key]?.rows))) {
    throw new Error("Unsupported ranking snapshot");
  }
  ranking = snapshot;
}).catch(() => { rankError = true; }).finally(renderRoute);

void getJSON("./Archive/index.json").then((dates) => {
  archiveDates = Array.isArray(dates) ? dates.filter((date) => isoDate.test(date)) : [];
  if (!archiveDates.length) throw new Error("No archive dates");
  editionPicker.replaceChildren(...archiveDates.map((date) => new Option(date, date)));
}).catch(() => { archiveError = true; }).finally(renderRoute);
