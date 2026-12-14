const rankingPanel = document.querySelector(".leaderboard");
const rankStatus = document.querySelector("#rank-status");
const rankTop = document.querySelector("#rank-top");
const rankRest = document.querySelector("#rank-rest");
const rankMore = document.querySelector("#rank-more");
const periodButtons = [...document.querySelectorAll("[data-period]")];
const rankBack = document.querySelector("#rank-back");
const dispatch = document.querySelector(".dispatch");
const newsNav = document.querySelector("#news-nav");
const newsStatus = document.querySelector("#news-status");
const newsEntries = document.querySelector("#news-entries");
const archiveControls = document.querySelector(".archive-controls");
const editionPicker = document.querySelector("#edition");
const number = new Intl.NumberFormat("zh-CN");
const isoDate = /^\d{4}-\d{2}-\d{2}$/;
const daysInMs = 86_400_000;
const yesterday = new Date(Date.now() + 8 * 3_600_000 - daysInMs).toISOString().slice(0, 10);
const archiveCache = new Map();

let ranking;
let archiveDates;
let rankError = false;
let archiveError = false;
let currentEdition;
let newsRequest = 0;
let lastRankingView;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function outgoingLink(title, href) {
  const link = element("a", title);
  link.href = href;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  const arrow = element("span", " ↗");
  arrow.setAttribute("aria-hidden", "true");
  link.append(arrow);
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
  history.pushState(null, "", url);
  renderRoute();
  if ("view" in params) {
    window.scrollTo(0, 0);
    notifyHost({ type: "ai-news:navigate" });
  }
}

function dateLabel(date) {
  const [year, month, day] = date.split("-");
  return (year === yesterday.slice(0, 4) ? "" : year + " 年 ") + Number(month) + " 月 " + Number(day) + " 日";
}

function rankEntry(row, index) {
  const entry = element("li");
  const position = element("span", String(index + 1).padStart(2, "0"), "rank-position");
  position.setAttribute("aria-hidden", "true");
  const project = element("div");
  const safePath = row.name.split("/").map(encodeURIComponent).join("/");
  project.append(outgoingLink(row.name, "https://github.com/" + safePath));
  if (row.description) project.append(element("p", row.description));
  const count = element("span", null, "stars");
  const visualCount = element("span", "+" + number.format(row.stars));
  visualCount.setAttribute("aria-hidden", "true");
  count.append(visualCount, element("span", number.format(row.stars) + " 位新增 Star 用户", "sr-only"));
  entry.append(position, project, count);
  return entry;
}

function renderRanking(period, full) {
  for (const button of periodButtons) button.setAttribute("aria-pressed", String(button.dataset.period === period));
  if (!ranking) {
    rankStatus.textContent = rankError ? "榜单暂时无法载入。" : "正在加载榜单…";
    return;
  }
  const view = full ? "full" : "overview";
  rankingPanel.dataset.view = view;
  if (lastRankingView !== view) rankMore.open = full;
  lastRankingView = view;
  const current = ranking.periods[period];
  const range = current.start === current.end
    ? dateLabel(current.end) : dateLabel(current.start) + " – " + dateLabel(current.end);
  rankStatus.textContent = range + " · 按新增 Stars 排序" + (ranking.through < yesterday ? " · 待更新" : "");
  periodButtons[0].textContent = ranking.through === yesterday ? "昨日" : "单日";

  // Leave focus on the period control. The live date also announces a window change.
  const rows = current.rows.map(rankEntry);
  rankTop.replaceChildren(...rows.slice(0, 3));
  rankRest.replaceChildren(...rows.slice(3));
  rankMore.hidden = rows.length <= 3;
  rankMore.querySelector("summary").textContent = "查看其余 " + Math.max(0, rows.length - 3) + " 个项目";
  if (!rows.length) rankStatus.append(" · 这一时段暂无符合条件的项目");
}

async function getJSON(path) {
  const response = await fetch(path);
  if (!response.ok) throw new Error(path + " unavailable");
  return response.json();
}

// Dated JSON contains editorial data. Only HTTP(S) article URLs become links.
function readEdition(date) {
  if (!archiveCache.has(date)) {
    const pending = getJSON("./Archive/" + date + ".json").then((edition) => {
      if (edition.date !== date || !Array.isArray(edition.items)) throw new Error("Invalid edition");
      return edition.items.flatMap((item) => {
        let url;
        try { url = new URL(item.url); } catch { return []; }
        if (!["https:", "http:"].includes(url.protocol)) return [];
        const source = [item.source, item.platform, item.account].filter(Boolean).join(" · ");
        return [{ ...item, url: url.href, source }];
      });
    }).catch((error) => {
      archiveCache.delete(date);
      throw error;
    });
    archiveCache.set(date, pending);
  }
  return archiveCache.get(date);
}

function renderNewsGroups(stories) {
  const groups = new Map();
  const seen = new Set();
  for (const story of stories.sort((a, b) => b.date.localeCompare(a.date))) {
    if (seen.has(story.url)) continue;
    seen.add(story.url);
    if (!groups.has(story.date)) groups.set(story.date, []);
    groups.get(story.date).push(story);
  }

  newsEntries.replaceChildren(...[...groups].map(([date, items]) => {
    const section = element("section", null, "day-group");
    const heading = element("h3");
    const time = element("time", date.slice(5).replace("-", "."));
    time.dateTime = date;
    heading.append(time);
    if (date.slice(0, 4) !== yesterday.slice(0, 4)) heading.append(element("small", date.slice(0, 4)));
    const list = element("ul");
    for (const item of items) {
      const entry = element("li");
      const title = element("h4");
      title.append(outgoingLink(item.title, item.url));
      entry.append(element("p", item.source, "source-label"), title);
      if (item.summary) entry.append(element("p", item.summary, "story-description"));
      list.append(entry);
    }
    section.append(heading, list);
    return section;
  }));
}

async function renderNews(archiveMode, date) {
  archiveControls.hidden = !archiveMode || !archiveDates?.length;
  document.querySelector("#news-heading").textContent = archiveMode ? "资讯归档" : "资讯";
  newsNav.textContent = archiveMode ? "← 返回概览" : "资讯归档 →";
  newsNav.href = route({ view: archiveMode ? null : "archive", date: null });
  if (!archiveDates?.length) {
    newsStatus.textContent = archiveError ? "资讯暂时无法载入。" : "正在加载资讯…";
    return;
  }
  const chosen = archiveMode ? (archiveDates.includes(date) ? date : archiveDates[0]) : null;
  if (chosen === currentEdition) return;
  currentEdition = chosen;
  const id = ++newsRequest;
  if (archiveMode) editionPicker.value = chosen;
  const issues = chosen ? [chosen] : archiveDates.slice(0, 2);
  newsEntries.replaceChildren();
  newsStatus.textContent = "正在加载资讯…";

  // Slow archive responses must not replace a later selection.
  const results = await Promise.allSettled(issues.map(readEdition));
  if (id !== newsRequest) return;
  const items = results.flatMap((result) => result.status === "fulfilled" ? result.value : []);
  renderNewsGroups(items);
  const failed = results.some((result) => result.status === "rejected");
  if (items.length) newsStatus.textContent = failed ? "部分日报暂时无法载入。" : "";
  else newsStatus.textContent = failed ? "日报暂时无法载入。" : "该日期暂无资讯。";
  if (failed) currentEdition = undefined;
}

function renderRoute() {
  const params = new URLSearchParams(location.search);
  const view = params.get("view");
  const requested = params.get("period");
  const period = periodButtons.some((button) => button.dataset.period === requested) ? requested : "week";
  rankingPanel.hidden = view === "archive";
  dispatch.hidden = view === "rank";
  rankBack.hidden = view !== "rank";
  rankBack.href = route({ view: null, period: null });
  if (!rankingPanel.hidden) renderRanking(period, view === "rank");
  if (!dispatch.hidden) void renderNews(view === "archive", params.get("date"));
}

function bindNavigation(link, params) {
  link.addEventListener("click", (event) => {
    if (event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    navigate(params());
  });
}
for (const button of periodButtons) button.addEventListener("click", () => {
  if (button.getAttribute("aria-pressed") !== "true") navigate({ period: button.dataset.period === "week" ? null : button.dataset.period });
});
bindNavigation(newsNav, () => ({ view: rankingPanel.hidden ? null : "archive", date: null }));
bindNavigation(rankBack, () => ({ view: null, period: null }));
editionPicker.addEventListener("change", () => navigate({ date: editionPicker.value }));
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
