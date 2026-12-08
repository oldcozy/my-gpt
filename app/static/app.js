// My GPT 화면. 빌드 없이 그대로 도는 자바스크립트.

import { drawBlock, escapeHtml, tableAt } from "/draw.js";

const $ = (selector, root = document) => root.querySelector(selector);
const el = (tag, props = {}, ...children) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((child) => child != null));
  return node;
};

const state = {
  user: null,
  conversations: [],
  currentId: null, // 열어 둔 대화. null이면 아직 만들지 않은 새 대화
  streaming: false,
  personal: { background: null, avatar: null }, // 내 그림이 있으면 주소 뒤에 붙일 값
  models: [], // 고를 수 있는 모델들
  choice: { model: null, effort: null }, // 지금 대화에서 쓸 모델·생각 깊이(비우면 기본값)
  status: null,
};

// ---------------------------------------------------------------- 화면 모양(기본·만화)

// 고른 모양은 이 기기에만 적어 둔다. 첫 그림 전에 맞추는 일은 index.html 머리의 짧은 글이 한다.
const THEME_KEY = "mygpt-theme";
const THEMES = {
  default: { label: "기본", bar: ["#ffffff", "#212121"] }, // 주소창 색: [밝을 때, 어두울 때]
  comic: { label: "만화", bar: ["#f8efd9", "#f8efd9"] },
};

function currentTheme() {
  return document.documentElement.dataset.theme === "comic" ? "comic" : "default";
}

function applyTheme(name, { save = true } = {}) {
  const theme = THEMES[name] ? name : "default";
  if (theme === "default") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
  $("#theme-color-light").content = THEMES[theme].bar[0];
  $("#theme-color-dark").content = THEMES[theme].bar[1];
  if (!save) return;
  try {
    localStorage.setItem(THEME_KEY, theme);
  } catch {
    /* 저장소를 못 쓰면 이번에만 바뀐다 */
  }
}

// 다른 창에서 모양을 바꾸면 여기도 따라 바꾼다.
addEventListener("storage", (event) => {
  if (event.key === THEME_KEY) applyTheme(event.newValue, { save: false });
});

function themePicker() {
  const group = el("div", { className: "themes", role: "radiogroup", ariaLabel: "화면 모양" });
  const mark = () => {
    for (const choice of group.children) choice.classList.toggle("chosen", $("input", choice).checked);
  };
  for (const [name, theme] of Object.entries(THEMES)) {
    const radio = el("input", { type: "radio", name: "theme", value: name, checked: name === currentTheme() });
    radio.onchange = () => {
      applyTheme(name);
      mark();
    };
    const swatch = el("span", { className: `swatch swatch-${name}`, ariaHidden: "true" }, el("i", { className: "sw-me" }), el("i", { className: "sw-you" }));
    const label = el("span", { className: "theme-name" }, theme.label, el("span", { className: "theme-mark", textContent: "✓ 쓰는 중" }));
    group.append(el("label", { className: "theme-choice" }, radio, swatch, label));
  }
  mark();
  return group;
}

// ---------------------------------------------------------------- 서버와 이야기하기

class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

async function api(path, { method = "GET", body } = {}) {
  const response = await fetch(path, {
    method,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: "same-origin",
  });
  if (response.status === 401 && path !== "/api/login") {
    showLogin();
    throw new ApiError("로그인이 필요해요.", 401);
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new ApiError(data.message || "문제가 생겼어요. 잠시 뒤에 다시 해 주세요.", response.status);
  return data;
}

// 답이 흘러나오는 응답(SSE)을 읽어 사건마다 handle을 부른다.
async function readEvents(response, handle) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    while ((cut = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, cut);
      buffer = buffer.slice(cut + 2);
      for (const line of block.split("\n")) {
        if (line.startsWith("data: ")) handle(JSON.parse(line.slice(6)));
      }
    }
  }
}

// ---------------------------------------------------------------- 글 꾸미기(아주 작은 마크다운)


function inline(text) {
  return escapeHtml(text)
    .replace(/`([^`\n]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
}

function renderText(text) {
  let html = "";
  const parts = text.split("```");
  parts.forEach((part, index) => {
    if (index % 2) {
      const language = (part.match(/^([^\n]*)\n/)?.[1] || (part.includes("\n") ? "" : part)).trim().toLowerCase();
      const code = part.replace(/^[^\n]*\n?/, "").replace(/\n$/, "");
      // 그래프·구조도 블록이면 그림으로, 아니면 코드 그대로
      html += drawBlock(language, code, index < parts.length - 1) ?? `<pre><code>${escapeHtml(code)}</code></pre>`;
      return;
    }
    // 줄마다 종류(제목·목록·보통 글)를 보고, 같은 종류가 이어지면 한 덩어리로 묶는다.
    let kind = null;
    let group = [];
    const flush = () => {
      if (!group.length) return;
      if (kind === "ul" || kind === "ol") html += `<${kind}>${group.map((item) => `<li>${inline(item)}</li>`).join("")}</${kind}>`;
      else html += `<p>${inline(group.join("\n"))}</p>`;
      group = [];
    };
    const lines = part.split("\n");
    for (let at = 0; at < lines.length; at++) {
      const line = lines[at];
      const table = tableAt(lines, at, inline);
      if (table) {
        flush();
        kind = null;
        html += table.html;
        at = table.next - 1;
        continue;
      }
      if (line.trim() === "") {
        flush();
        kind = null;
        continue;
      }
      const heading = line.match(/^\s*#{1,6}\s+(.*)$/);
      if (heading) {
        flush();
        kind = null;
        html += `<h4>${inline(heading[1].replace(/\s*#+\s*$/, ""))}</h4>`;
        continue;
      }
      if (/^\s*(?:-{3,}|\*{3,})\s*$/.test(line)) {
        flush();
        kind = null;
        html += "<hr>";
        continue;
      }
      const bullet = line.match(/^\s*[-*•]\s+(.*)$/);
      const number = line.match(/^\s*\d+[.)]\s+(.*)$/);
      const next = bullet ? "ul" : number ? "ol" : "p";
      if (next !== kind) flush();
      kind = next;
      group.push(bullet ? bullet[1] : number ? number[1] : line);
    }
    flush();
  });
  return html;
}

// ---------------------------------------------------------------- 화면 바꾸기

function showView(name) {
  for (const view of ["chat", "memory", "settings"]) $(`#view-${view}`).hidden = view !== name;
  closeDrawer();
  if (name === "memory") openMemory();
  if (name === "settings") openSettings();
}

function showLogin() {
  stopLoginPolling();
  $("#app").hidden = true;
  $("#view-login").hidden = false;
  $("#login-form [name=username]").focus();
}

function openDrawer() {
  $("#drawer").classList.add("open");
  $("#scrim").hidden = false;
}

function closeDrawer() {
  $("#drawer").classList.remove("open");
  $("#scrim").hidden = true;
}

// 휴대폰: 서랍을 손가락으로 밀어 열고 닫는다.
// - 닫혀 있을 때 화면 왼쪽 가장자리에서 오른쪽으로 밀면 열린다.
// - 열려 있을 때 왼쪽으로 밀면 닫힌다.
// 손가락을 따라 움직이고, 서랍 너비의 30%를 넘게 밀었거나 빠르게 밀면 그쪽으로 마저 간다.
const EDGE = 24; // 여는 손짓을 받는 왼쪽 가장자리 폭(px)

function swipeDrawer() {
  const drawer = $("#drawer");
  const scrim = $("#scrim");
  let start = null; // { x, y, time, dx, sideways, opening }

  const reset = () => {
    for (const node of [drawer, scrim]) node.style.transition = node.style.transform = node.style.opacity = node.style.visibility = "";
  };
  const onStart = (event) => {
    if (event.touches.length !== 1 || $("#app").hidden || document.querySelector("dialog[open]")) return;
    if (getComputedStyle(drawer).position !== "fixed") return; // 넓은 화면에서는 서랍이 늘 열려 있다
    const touch = event.touches[0];
    const opening = !drawer.classList.contains("open");
    if (opening && (touch.clientX > EDGE || $("#view-chat").hidden || !$("#model-menu").hidden)) return;
    start = { x: touch.clientX, y: touch.clientY, time: performance.now(), dx: 0, sideways: null, opening };
  };
  const onMove = (event) => {
    if (!start) return;
    const touch = event.touches[0];
    const dx = touch.clientX - start.x;
    const dy = touch.clientY - start.y;
    if (start.sideways === null) {
      if (Math.abs(dx) < 8 && Math.abs(dy) < 8) return;
      start.sideways = Math.abs(dx) > Math.abs(dy); // 위아래로 움직이면 목록 넘기기로 둔다
      if (!start.sideways) return (start = null);
    }
    const width = drawer.offsetWidth;
    start.dx = start.opening ? Math.max(0, Math.min(width, dx)) : Math.max(-width, Math.min(0, dx));
    const shown = start.opening ? start.dx / width : 1 + start.dx / width; // 0~1: 서랍이 보이는 만큼
    drawer.style.transition = scrim.style.transition = "none";
    drawer.style.visibility = "visible";
    drawer.style.transform = `translateX(${(shown - 1) * width}px)`;
    scrim.hidden = false;
    scrim.style.opacity = String(shown);
  };
  const onEnd = () => {
    if (!start) return;
    const { dx, time, sideways, opening } = start;
    start = null;
    if (!sideways) return;
    const speed = dx / (performance.now() - time); // px/ms
    const width = drawer.offsetWidth;
    const open = opening
      ? dx > width * 0.3 || (speed > 0.5 && dx > 30)
      : !(dx < -width * 0.3 || (speed < -0.5 && dx < -30));
    reset();
    if (open) openDrawer();
    else closeDrawer();
  };
  document.addEventListener("touchstart", onStart, { passive: true });
  document.addEventListener("touchmove", onMove, { passive: true });
  document.addEventListener("touchend", onEnd);
  document.addEventListener("touchcancel", onEnd);
}
swipeDrawer();

// ---------------------------------------------------------------- 사진 크게 보기
// 대화 속 사진(보낸 사진·답 속 그림)과 붙이려는 사진을 누르면 화면 가득 보여 준다.
// 사진을 누르면 원래 크기로 키워 밀어 볼 수 있고, 바깥이나 ✕를 누르면 닫는다.
function imageViewer() {
  const viewer = $("#viewer");
  const image = $("img", viewer);
  const close = () => viewer.open && viewer.close();
  document.addEventListener("click", (event) => {
    const target = event.target.closest?.(".photos img, .bubble img, .thumb img");
    if (!target || viewer.contains(target)) return;
    event.preventDefault();
    image.src = target.currentSrc || target.src;
    image.alt = target.alt || "사진";
    viewer.classList.remove("zoomed");
    viewer.showModal();
  });
  image.addEventListener("click", (event) => {
    event.stopPropagation();
    // 누른 곳이 가운데 오게 키운다(키우기 전 크기로 누른 자리를 잰다)
    const box = image.getBoundingClientRect();
    const fx = (event.clientX - box.left) / box.width;
    const fy = (event.clientY - box.top) / box.height;
    if (viewer.classList.toggle("zoomed")) {
      requestAnimationFrame(() => {
        viewer.scrollLeft = image.naturalWidth * fx - viewer.clientWidth / 2;
        viewer.scrollTop = image.naturalHeight * fy - viewer.clientHeight / 2;
      });
    }
  });
  viewer.addEventListener("click", (event) => {
    if (event.target !== image) close();
  });
  viewer.addEventListener("close", () => image.removeAttribute("src"));
}
imageViewer();

function pageHeader(title) {
  const back = el("button", { className: "icon", textContent: "←", ariaLabel: "대화로 돌아가기" });
  back.onclick = () => showView("chat");
  return el("header", { className: "bar" }, back, el("h1", { textContent: title }), el("span", { className: "icon" }));
}

// ---------------------------------------------------------------- 대화 목록

function dayLabel(iso) {
  const days = Math.floor((new Date().setHours(0, 0, 0, 0) - new Date(iso).setHours(0, 0, 0, 0)) / 86400000);
  if (days <= 0) return "오늘";
  if (days === 1) return "어제";
  if (days < 7) return "이번 주";
  return "그 전";
}

async function loadConversations() {
  state.conversations = (await api("/api/conversations")).conversations;
  const list = $("#conversation-list");
  list.replaceChildren();
  let label = "";
  for (const conversation of state.conversations) {
    const day = dayLabel(conversation.updated_at);
    if (day !== label) list.append(el("div", { className: "day", textContent: (label = day) }));
    const open = el("button", { className: "open", textContent: conversation.title || "새 대화" });
    open.onclick = () => openConversation(conversation.id);
    const remove = el("button", { className: "del", textContent: "✕", ariaLabel: `'${conversation.title}' 지우기` });
    remove.onclick = () => deleteConversation(conversation);
    list.append(el("div", { className: "conv" + (conversation.id === state.currentId ? " current" : "") }, open, remove));
  }
  if (!state.conversations.length) list.append(el("div", { className: "day", textContent: "아직 대화가 없어요" }));
}

async function deleteConversation(conversation) {
  if (!confirm(`'${conversation.title}' 대화를 지울까요? 되돌릴 수 없어요.`)) return;
  try {
    await api(`/api/conversations/${conversation.id}`, { method: "DELETE" });
  } catch (error) {
    alert(error.message);
    return;
  }
  if (conversation.id === state.currentId) newChat();
  await loadConversations();
}

// ---------------------------------------------------------------- 대화 창

const messagesBox = $("#messages");

function nearBottom() {
  return messagesBox.scrollHeight - messagesBox.scrollTop - messagesBox.clientHeight < 120;
}

function scrollDown(force = false) {
  if (force || nearBottom()) messagesBox.scrollTop = messagesBox.scrollHeight;
}

function showEmpty() {
  const name = state.user ? state.user.name : "";
  messagesBox.replaceChildren(
    el("div", { className: "empty" }, el("img", { src: avatarUrl() || "/icon.svg", width: 64, height: 64, alt: "" }), el("p", { textContent: `${name}, 무슨 얘기 할까?` })),
  );
}

function addMessage(message) {
  $(".empty", messagesBox)?.remove();
  const bubble = el("div", { className: "bubble" });
  const node = el("div", { className: `msg ${message.role}` }, bubble);
  if (message.role === "assistant" && avatarUrl()) {
    node.classList.add("has-avatar");
    node.prepend(el("img", { className: "avatar", src: avatarUrl(), alt: "", width: 32, height: 32 }));
  }
  node.dataset.id = message.id ?? "";
  messagesBox.append(node);
  paintMessage(node, message);
  return node;
}

function paintMessage(node, message) {
  const bubble = $(".bubble", node);
  if (message.role === "user") {
    bubble.textContent = message.content;
    bubble.hidden = !message.content;
    $(".photos", node)?.remove();
    if (message.images?.length) {
      const photos = el("div", { className: "photos" });
      for (const image of message.images) {
        const src = typeof image === "string" ? `/api/uploads/${image}` : image.url;
        photos.append(el("img", { src, alt: "보낸 사진", loading: "lazy" }));
      }
      node.prepend(photos);
    }
    return;
  }
  bubble.innerHTML = renderText(message.content || "");
  if (!message.content && message.status === "streaming" && message.searching) {
    bubble.append(el("span", { className: "searching", textContent: "웹에서 찾아보는 중" }));
  }
  bubble.classList.toggle("typing", message.status === "streaming");
  $(".note", node)?.remove();
  if (message.status === "error") {
    bubble.append(el("div", { className: "note", textContent: message.note || "답하지 못했어요." }));
  } else if (message.status === "stopped") {
    bubble.append(el("div", { className: "small", textContent: "여기서 멈췄어요." }));
  }
}

function setStreaming(on) {
  state.streaming = on;
  const send = $("#send");
  send.classList.toggle("stop", on); // 화살표·네모 그림은 CSS가 바꿔 보여 준다
  send.ariaLabel = on ? "멈추기" : "보내기";
  send.type = on ? "button" : "submit";
}

function newChat() {
  state.currentId = null;
  setChoice(savedChoice());
  $("#chat-title").textContent = "새 대화";
  showEmpty();
  showView("chat");
  loadConversations().catch(() => {});
  $("#input").focus();
}

async function openConversation(id) {
  showView("chat");
  let data;
  try {
    data = await api(`/api/conversations/${id}`);
  } catch (error) {
    if (error.status === 404) newChat();
    return;
  }
  state.currentId = id;
  $("#chat-title").textContent = data.title || "새 대화";
  setChoice({ model: data.model, effort: data.effort });
  messagesBox.replaceChildren();
  if (!data.messages.length) showEmpty();
  let last = null;
  for (const message of data.messages) last = addMessage(message);
  scrollDown(true);
  loadConversations().catch(() => {});
  if (data.live && last) followLive(id, last);
}

// 답 조각을 받아 말풍선에 그린다. 조각마다 다시 그리지 않고 화면 한 번에 한 번만.
function streamPainter(node) {
  const message = { role: "assistant", content: "", status: "streaming" };
  let waiting = false;
  const paint = () => {
    waiting = false;
    const stick = nearBottom();
    paintMessage(node, message);
    if (stick) scrollDown(true);
  };
  return {
    handle(event) {
      if (event.type === "snapshot") Object.assign(message, { content: event.text, searching: event.status === "searching" });
      else if (event.type === "delta") message.content += event.text;
      else if (event.type === "status") message.searching = event.status === "searching";

      else if (event.type === "done" || event.type === "error") Object.assign(message, event.message);
      else return;
      if (event.type === "done" || event.type === "error") paint();
      else if (!waiting) {
        waiting = true;
        requestAnimationFrame(paint);
      }
    },
    fail(note) {
      Object.assign(message, { status: "error", note });
      paint();
    },
  };
}

async function followLive(id, node) {
  setStreaming(true);
  const painter = streamPainter(node);
  try {
    const response = await fetch(`/api/conversations/${id}/stream`, { credentials: "same-origin" });
    if (response.ok) await readEvents(response, (event) => state.currentId === id && painter.handle(event));
    else if (state.currentId === id) await openConversation(id);
  } catch {
    /* 연결이 끊기면 아래에서 다시 읽는다 */
  }
  setStreaming(false);
  refreshStatus();
}

async function sendMessage(text, images = [], web = false) {
  if (state.streaming) return;
  setStreaming(true);
  let id = state.currentId;
  const userNode = addMessage({ role: "user", content: text, images });
  const node = addMessage({ role: "assistant", content: "", status: "streaming" });
  scrollDown(true);
  const painter = streamPainter(node);
  let finished = false;
  try {
    if (id == null) {
      id = (await api("/api/conversations", { method: "POST" })).id;
      state.currentId = id;
    }
    const response = await fetch(`/api/conversations/${id}/messages`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, images: images.map((image) => image.id), web, ...state.choice }),
      credentials: "same-origin",
    });
    if (response.status === 401) {
      showLogin();
      throw new ApiError("로그인이 필요해요.", 401);
    }
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new ApiError(data.message || "보내지 못했어요.", response.status);
    }
    await readEvents(response, (event) => {
      if (event.type === "start") {
        userNode.dataset.id = event.user_message.id;
        node.dataset.id = event.assistant_id;
        if (state.currentId === id) $("#chat-title").textContent = event.title;
      }
      if (event.type === "done" || event.type === "error") finished = true;
      if (state.currentId === id) painter.handle(event);
    });
    if (!finished && state.currentId === id) await openConversation(id); // 연결이 중간에 끊겼다. 저장된 것을 다시 읽는다.
  } catch (error) {
    if (!finished) {
      if (error instanceof ApiError) painter.fail(error.message);
      else if (state.currentId === id && id != null) await openConversation(id).catch(() => painter.fail("연결이 끊겼어요."));
      else painter.fail("연결이 끊겼어요. 다시 해 주세요.");
    }
  }
  setStreaming(false);
  loadConversations().catch(() => {});
  refreshStatus();
}

// ---------------------------------------------------------------- 한도·두뇌 상태

function resetText(seconds) {
  if (!seconds) return "";
  const left = seconds * 1000 - Date.now();
  if (left <= 0) return "";
  const hours = Math.floor(left / 3600000);
  if (hours >= 24) return `${Math.floor(hours / 24)}일 뒤 다시 참`;
  if (hours >= 1) return `${hours}시간 뒤 다시 참`;
  return `${Math.max(1, Math.round(left / 60000))}분 뒤 다시 참`;
}

async function refreshStatus() {
  let data;
  try {
    data = await api("/api/status");
  } catch {
    return;
  }
  state.status = data;
  const limits = $("#limits");
  limits.replaceChildren();
  if (data.limits) {
    const piece = (label, item) => {
      if (!item || item.used_percent == null) return null;
      return el("span", { className: item.used_percent >= 80 ? "warn" : "", textContent: `${label} ${Math.round(item.used_percent)}% 씀` });
    };
    const parts = [piece("5시간 한도", data.limits.five_hours), piece("주간 한도", data.limits.week)].filter(Boolean);
    parts.forEach((part, index) => limits.append(index ? " · " : "", part));
  }
  const notice = $("#notice");
  const brain = data.brain;
  if (brain.ok) {
    notice.hidden = true;
    return;
  }
  notice.hidden = false;
  notice.replaceChildren(brain.problem || (brain.logged_in ? "두뇌가 준비되지 않았어요." : "코덱스 로그인이 필요해요."));
  if (state.user.is_admin) {
    const open = el("button", { textContent: "설정 열기" });
    open.onclick = () => showView("settings");
    notice.append(" ", open);
  } else {
    notice.append(" 관리자에게 알려 주세요.");
  }
}

// ---------------------------------------------------------------- 기억

async function openMemory() {
  const view = $("#view-memory");
  const page = el("div", { className: "page" });
  view.replaceChildren(pageHeader("기억"), page);
  let data;
  try {
    data = await api("/api/memories");
  } catch (error) {
    page.append(el("p", { className: "help", textContent: error.message }));
    return;
  }
  page.append(
    el("p", { className: "help", textContent: `대화하면서 ${state.user.name}에 대해 알게 된 것을 적어 둬요. 새 대화를 시작할 때 이걸 읽고 시작해요. 다른 사람에게는 보이지 않아요.` }),
  );

  const input = el("textarea", { className: "field", rows: 2, placeholder: "직접 알려 주기 (예: 나는 매운 걸 못 먹어)", maxLength: 300 });
  const add = el("button", { className: "primary", textContent: "더하기" });
  add.onclick = async () => {
    if (!input.value.trim()) return;
    await api("/api/memories", { method: "POST", body: { content: input.value } }).catch((error) => alert(error.message));
    openMemory();
  };
  page.append(el("div", { className: "box" }, input, el("div", { className: "row" }, add)));

  page.append(el("h2", { textContent: `기억하고 있는 것 ${data.memories.length}개` }));
  const box = el("div", { className: "box" });
  if (!data.memories.length) box.append(el("p", { className: "small", textContent: "아직 없어요. 대화를 나누면 쌓여요." }));
  for (const memory of data.memories) box.append(memoryRow(memory));
  page.append(box);

  const tidy = el("button", { className: "plain", textContent: "지금 기억 정리하기" });
  const tidyNote = el("span", { className: "small" });
  tidy.onclick = async () => {
    tidy.disabled = true;
    tidyNote.textContent = "최근 대화를 읽고 있어요…";
    try {
      const result = await api("/api/memories/tidy", { method: "POST" });
      if (result.changed) return openMemory();
      tidyNote.textContent = "새로 기억할 것이 없었어요.";
    } catch (error) {
      tidyNote.textContent = error.message;
    }
    tidy.disabled = false;
  };
  page.append(el("h2", { textContent: "기억 정리" }));
  page.append(el("p", { className: "help", textContent: "보통은 대화가 잠시 멈추면 알아서 정리해요. 바로 하고 싶을 때 눌러요(한도를 조금 써요)." }));
  page.append(el("div", { className: "row" }, tidy, tidyNote));
}

function memoryRow(memory) {
  const row = el("div", { className: "memory" });
  const show = () => {
    const edit = el("button", { className: "link", textContent: "고치기" });
    const remove = el("button", { className: "link danger", textContent: "지우기" });
    edit.onclick = () => {
      const input = el("textarea", { className: "field", rows: 2, value: memory.content, maxLength: 300 });
      const save = el("button", { className: "link", textContent: "저장" });
      save.onclick = async () => {
        try {
          await api(`/api/memories/${memory.id}`, { method: "PATCH", body: { content: input.value } });
          memory.content = input.value.trim();
          show();
        } catch (error) {
          alert(error.message);
        }
      };
      row.replaceChildren(input, save);
      input.focus();
    };
    remove.onclick = async () => {
      if (!confirm("이 기억을 지울까요?")) return;
      await api(`/api/memories/${memory.id}`, { method: "DELETE" }).catch((error) => alert(error.message));
      openMemory();
    };
    row.replaceChildren(el("div", { className: "text", textContent: memory.content }), edit, remove);
  };
  show();
  return row;
}

// ---------------------------------------------------------------- 홈 화면에 추가
// 안드로이드 Chrome·삼성 인터넷은 설치 창을 바로 띄운다. 아이폰 Safari는 그런 길이 없어 방법을 보여 준다.
// 이미 홈 화면에서 연 앱이면 단추를 숨긴다.

let installPrompt = null;

function installed() {
  return window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone === true;
}

function paintInstall() {
  $("#install").hidden = installed();
}

function installSteps() {
  const ua = navigator.userAgent;
  const apple = /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
  if (apple) {
    return [
      "Safari로 이 주소를 열어요(다른 앱 안의 브라우저라면 Safari로 열기).",
      "아래쪽(아이패드는 위쪽)의 공유 단추(네모에서 화살표가 나오는 모양)를 눌러요.",
      "목록을 내려 '홈 화면에 추가'를 누르고, 오른쪽 위 '추가'를 눌러요.",
    ];
  }
  if (/Android/.test(ua)) {
    return ["브라우저 오른쪽 위(또는 아래)의 메뉴 단추(⋮ 또는 ≡)를 눌러요.", "'홈 화면에 추가' 또는 '앱 설치'를 누르고 '추가'를 눌러요."];
  }
  return ["주소창 오른쪽의 설치 아이콘을 누르거나, 브라우저 메뉴에서 '앱 설치' 또는 '홈 화면에 추가'를 골라요."];
}

window.addEventListener("beforeinstallprompt", (event) => {
  event.preventDefault(); // 브라우저가 멋대로 띄우지 않게 하고, 단추를 누를 때 띄운다
  installPrompt = event;
});
window.addEventListener("appinstalled", () => {
  installPrompt = null;
  paintInstall();
});
window.matchMedia("(display-mode: standalone)").addEventListener?.("change", paintInstall);

$("#install").addEventListener("click", async () => {
  if (installPrompt) {
    const prompt = installPrompt;
    installPrompt = null; // 한 번만 쓸 수 있다
    prompt.prompt();
    await prompt.userChoice.catch(() => null);
    paintInstall();
    return;
  }
  $("#install-steps").replaceChildren(...installSteps().map((step) => el("li", { textContent: step })));
  $("#install-help").showModal();
});
paintInstall();

// ---------------------------------------------------------------- 설정

let loginTimer = null;

function stopLoginPolling() {
  clearInterval(loginTimer);
  loginTimer = null;
}

// ---------------------------------------------------------------- 내 그림(배경·대화 상대)

const PERSONAL_SIDE = { background: 1600, avatar: 256 }; // 올리기 전에 긴 쪽을 이만큼으로 줄인다

function personalUrl(kind) {
  const version = state.personal[kind];
  return version ? `/api/personal/${kind}?v=${version}` : "";
}

function avatarUrl() {
  return personalUrl("avatar");
}

// 내 그림을 화면에 입힌다. 배경은 대화 화면 뒤에, 대화 상대 그림은 답 옆에.
function applyPersonal() {
  const chat = $("#view-chat");
  const background = personalUrl("background");
  chat.classList.toggle("has-bg", Boolean(background));
  if (background) chat.style.setProperty("--chat-image", `url("${background}")`);
  else chat.style.removeProperty("--chat-image");
  const emptyImage = $(".empty img", messagesBox);
  if (emptyImage) emptyImage.src = avatarUrl() || "/icon.svg";
  for (const node of messagesBox.querySelectorAll(".msg.assistant")) {
    $(".avatar", node)?.remove();
    node.classList.toggle("has-avatar", Boolean(avatarUrl()));
    if (avatarUrl()) node.prepend(el("img", { className: "avatar", src: avatarUrl(), alt: "", width: 32, height: 32 }));
  }
}

function personalRow(kind, title, help) {
  const row = el("div", { className: "personal" });
  const paint = (note = "") => {
    const url = personalUrl(kind);
    const preview = url ? el("img", { className: `personal-preview ${kind}`, src: url, alt: `지금 ${title}` }) : el("span", { className: `personal-preview ${kind} none`, textContent: "없음" });
    const file = el("input", { type: "file", accept: "image/*", hidden: true });
    const pick = el("label", { className: "plain", textContent: url ? "바꾸기" : "그림 고르기" }, file);
    const buttons = el("div", { className: "row" }, pick);
    file.onchange = async () => {
      const chosen = file.files[0];
      if (!chosen) return;
      paint("올리는 중…");
      try {
        const blob = await shrink(chosen, PERSONAL_SIDE[kind]);
        const response = await fetch(`/api/personal/${kind}`, { method: "PUT", headers: { "Content-Type": "image/jpeg" }, body: blob, credentials: "same-origin" });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(data.message || "그림을 올리지 못했어요.");
        state.personal = data.personal;
        applyPersonal();
        paint();
      } catch (error) {
        paint(error.message === "변환 실패" || !error.message ? "이 그림은 열 수 없어요." : error.message);
      }
    };
    if (url) {
      const remove = el("button", { className: "link danger", textContent: "빼기" });
      remove.onclick = async () => {
        try {
          state.personal = (await api(`/api/personal/${kind}`, { method: "DELETE" })).personal;
          applyPersonal();
          paint();
        } catch (error) {
          paint(error.message);
        }
      };
      buttons.append(remove);
    }
    if (note) buttons.append(el("span", { className: "small", textContent: note }));
    row.replaceChildren(preview, el("div", { className: "grow" }, el("div", { textContent: title }), el("div", { className: "small", textContent: help }), buttons));
  };
  paint();
  return row;
}

async function openSettings() {
  stopLoginPolling();
  const view = $("#view-settings");
  const page = el("div", { className: "page" });
  view.replaceChildren(pageHeader("설정"), page);
  const admin = state.user.is_admin;

  // 화면 모양
  page.append(el("h2", { textContent: "화면 모양" }));
  page.append(el("p", { className: "help", textContent: "마음에 드는 모양을 골라요. 이 기기에만 적용돼요." }));
  page.append(themePicker());

  // 내 그림
  page.append(el("h2", { textContent: "내 그림" }));
  page.append(el("p", { className: "help", textContent: "가지고 있는 그림으로 화면을 꾸며요. 나에게만 보이고, 내 기기 모두에 적용돼요." }));
  page.append(
    el("div", { className: "box" }, personalRow("background", "대화 배경", "대화 화면 뒤에 깔려요."), personalRow("avatar", "대화 상대 그림", "답 옆에 작게 보여요.")),
  );

  // 한도
  page.append(el("h2", { textContent: "사용 한도" }));
  const limitBox = el("div", { className: "box" }, el("p", { className: "small", textContent: "불러오는 중…" }));
  page.append(limitBox);
  api("/api/status")
    .then((data) => {
      state.status = data;
      limitBox.replaceChildren();
      const meter = (label, item) => {
        if (!item || item.used_percent == null) return;
        const used = Math.round(item.used_percent);
        const bar = el("div", { className: "meter" }, el("i", { style: `width:${Math.min(100, used)}%` }));
        limitBox.append(el("div", {}, el("div", { className: "row" }, el("span", { className: "grow", textContent: `${label} ${used}% 씀` }), el("span", { className: "small", textContent: resetText(item.resets_at) })), bar));
      };
      if (data.limits) {
        meter("5시간 한도", data.limits.five_hours);
        meter("주간 한도", data.limits.week);
        limitBox.append(el("p", { className: "small", textContent: "같은 계정을 쓰는 다른 앱(써봄 글쓰기)과 나눠 써요." }));
      } else {
        limitBox.append(el("p", { className: "small", textContent: "한도를 읽지 못했어요. 코덱스 로그인을 확인해 주세요." }));
      }
      if (admin) paintCodex(codexBox, data.brain);
    })
    .catch((error) => limitBox.replaceChildren(el("p", { className: "small", textContent: error.message })));

  // 성격
  let codexBox = null;
  if (admin) {
    page.append(el("h2", { textContent: "성격" }));
    page.append(el("p", { className: "help", textContent: "어떤 말투와 태도로 대화할지 적어요. 새 대화부터 바뀌어요." }));
    const text = el("textarea", { className: "field", rows: 9, maxLength: 4000 });
    const note = el("span", { className: "small" });
    const save = el("button", { className: "primary", textContent: "저장" });
    const reset = el("button", { className: "plain", textContent: "처음 글로" });
    let original = "";
    api("/api/settings").then((data) => {
      text.value = data.personality;
      original = data.default_personality;
    });
    save.onclick = async () => {
      try {
        await api("/api/settings/personality", { method: "PUT", body: { text: text.value } });
        note.textContent = "저장했어요. 새 대화부터 바뀌어요.";
      } catch (error) {
        note.textContent = error.message;
      }
    };
    reset.onclick = () => {
      text.value = original;
      note.textContent = "처음 글을 불러왔어요. [저장]을 눌러야 바뀌어요.";
    };
    page.append(el("div", { className: "box" }, text, el("div", { className: "row" }, save, reset, note)));

    page.append(el("h2", { textContent: "코덱스 계정 (두뇌)" }));
    page.append(el("p", { className: "help", textContent: "대화에 쓰는 ChatGPT 계정이에요. API 키 없이 계정 로그인으로 써요." }));
    codexBox = el("div", { className: "box" }, el("p", { className: "small", textContent: "불러오는 중…" }));
    page.append(codexBox);
  }

  // 내 계정
  page.append(el("h2", { textContent: "내 계정" }));
  const current = el("input", { type: "password", placeholder: "지금 비밀번호", autocomplete: "current-password" });
  const next = el("input", { type: "password", placeholder: "새 비밀번호", autocomplete: "new-password" });
  const passwordNote = el("span", { className: "small" });
  const change = el("button", { className: "plain", textContent: "비밀번호 바꾸기" });
  change.onclick = async () => {
    try {
      await api("/api/password", { method: "POST", body: { current: current.value, new: next.value } });
      current.value = next.value = "";
      passwordNote.textContent = "바꿨어요. 다른 기기는 로그아웃됐어요.";
    } catch (error) {
      passwordNote.textContent = error.message;
    }
  };
  const logout = el("button", { className: "plain danger", textContent: "이 기기에서 로그아웃" });
  logout.onclick = async () => {
    await api("/api/logout", { method: "POST" }).catch(() => {});
    location.reload();
  };
  page.append(
    el("div", { className: "box" }, el("div", { textContent: `${state.user.name} (${state.user.username})` }), current, next, el("div", { className: "row" }, change, passwordNote)),
    el("div", { className: "row", style: "margin-top:14px" }, logout),
  );
}

function paintCodex(box, brain) {
  if (!box) return;
  box.replaceChildren();
  if (brain.logged_in && brain.account) {
    box.append(el("div", { textContent: `로그인됨: ${brain.account.email || "계정"} (${brain.account.plan || "?"})` }));
  } else {
    box.append(el("div", { textContent: "로그인되어 있지 않아요." }));
  }
  if (brain.problem) box.append(el("div", { className: "note", textContent: brain.problem }));
  const area = el("div", {});
  const login = el("button", { className: "primary", textContent: brain.logged_in ? "다른 계정으로 로그인" : "코덱스 로그인" });
  login.onclick = async () => {
    if (brain.logged_in && !confirm("지금 계정 대신 다른 계정으로 로그인할까요? 로그인을 마치면 바뀌어요.")) return;
    login.disabled = true;
    try {
      paintLogin(area, await api("/api/codex/login", { method: "POST" }));
      loginTimer = setInterval(async () => {
        const current = await api("/api/codex/login").catch(() => null);
        if (!current) return;
        paintLogin(area, current);
        if (current.status !== "waiting") {
          stopLoginPolling();
          if (current.status === "done") {
            await refreshStatus();
            openSettings();
          }
          login.disabled = false;
        }
      }, 3000);
    } catch (error) {
      area.replaceChildren(el("div", { className: "note", textContent: error.message }));
      login.disabled = false;
    }
  };
  const row = el("div", { className: "row" }, login);
  if (brain.logged_in) {
    const out = el("button", { className: "plain danger", textContent: "코덱스 로그아웃" });
    out.onclick = async () => {
      if (!confirm("코덱스에서 로그아웃할까요? 다시 로그인하기 전까지 대화할 수 없어요.")) return;
      await api("/api/codex/logout", { method: "POST" }).catch((error) => alert(error.message));
      await refreshStatus();
      openSettings();
    };
    row.append(out);
  }
  box.append(row, area);
}

function paintLogin(area, login) {
  area.replaceChildren();
  if (login.status === "waiting") {
    const link = el("a", { href: login.url, target: "_blank", rel: "noopener", textContent: login.url });
    const cancel = el("button", { className: "link", textContent: "그만두기" });
    cancel.onclick = async () => {
      stopLoginPolling();
      await api("/api/codex/login", { method: "DELETE" }).catch(() => {});
      openSettings();
    };
    area.append(
      el("p", { className: "small", textContent: "1) 아래 주소를 열어 ChatGPT 계정으로 로그인하고  2) 이 코드를 넣어 주세요. 15분 안에 해야 해요." }),
      el("p", {}, link),
      el("div", { className: "code", textContent: login.code }),
      el("div", { className: "row" }, el("span", { className: "small grow", textContent: "기다리는 중…" }), cancel),
    );
  } else if (login.message) {
    area.append(el("p", { className: login.status === "done" ? "small" : "note", textContent: login.message }));
  }
}

// ---------------------------------------------------------------- 시작

const input = $("#input");

function fitInput() {
  input.style.height = "auto";
  input.style.height = `${input.scrollHeight}px`;
}

input.addEventListener("input", fitInput);
input.addEventListener("keydown", (event) => {
  // 한글을 조합하는 중의 Enter는 보내지 않는다. 휴대폰에서는 Enter가 줄바꿈이다.
  if (event.key !== "Enter" || event.shiftKey || event.isComposing || event.keyCode === 229) return;
  if (matchMedia("(pointer: coarse)").matches) return;
  event.preventDefault();
  $("#composer").requestSubmit();
});

$("#composer").addEventListener("submit", (event) => {
  event.preventDefault();
  const text = input.value.trim();
  if (state.streaming || attachments.some((item) => !item.id)) return; // 사진을 올리는 중이면 기다린다
  if (!text && !attachments.length) return;
  const images = attachments.splice(0);
  const web = webOn();
  setWeb(false); // 웹 검색은 그 메시지 한 번만
  paintAttachments();
  input.value = "";
  fitInput();
  sendMessage(text, images, web);
});

// ---------------------------------------------------------------- 모델·생각 깊이 고르기
// 대화마다 따로 정한다. 새 대화는 이 기기에서 마지막으로 고른 것으로 시작한다.

const EFFORT_NAMES = { low: "빠르게", medium: "보통", high: "깊게" };
const CHOICE_KEY = "mygpt-choice";

function savedChoice() {
  try {
    return JSON.parse(localStorage.getItem(CHOICE_KEY)) || {};
  } catch {
    return {};
  }
}

function modelInfo(id) {
  return state.models.find((item) => item.id === id) || state.models.find((item) => item.id === state.defaults?.model) || null;
}

function setChoice({ model = null, effort = null } = {}) {
  // 목록에 없는 모델(사라졌거나 아직 목록을 못 읽음)은 기본값으로
  if (model && state.models.length && !state.models.some((item) => item.id === model)) model = null;
  state.choice = { model: model || null, effort: effort || null };
  paintChoice();
}

function paintChoice() {
  const chip = $("#model");
  const info = modelInfo(state.choice.model);
  chip.hidden = !state.models.length;
  if (!info) return;
  const effort = state.choice.effort || state.defaults?.effort;
  chip.replaceChildren(
    el("span", { textContent: info.name.replace(/^GPT-/, "") }),
    el("span", { className: "effort", textContent: EFFORT_NAMES[effort] || "" }),
    el("span", { className: "caret", ariaHidden: "true", textContent: "▾" }),
  );
  chip.ariaLabel = `모델 ${info.name}, 생각 깊이 ${EFFORT_NAMES[effort] || "기본"}. 바꾸기`;
}

function choose(change) {
  setChoice({ ...state.choice, ...change });
  localStorage.setItem(CHOICE_KEY, JSON.stringify(state.choice));
  paintMenu();
}

function paintMenu() {
  const menu = $("#model-menu");
  const current = modelInfo(state.choice.model);
  const effort = state.choice.effort || state.defaults?.effort;
  const list = el("div", { className: "mm-list", role: "radiogroup", ariaLabel: "모델" });
  const recent = state.models.filter((item) => !item.old);
  const older = state.models.filter((item) => item.old);
  const option = (item) => {
    const picked = current?.id === item.id;
    const button = el(
      "button",
      { type: "button", className: "mm-option" + (picked ? " on" : ""), role: "radio", ariaChecked: String(picked) },
      el("span", { className: "mm-name", textContent: item.name + (item.default ? " (기본)" : "") }),
      el("span", { className: "mm-note", textContent: item.note }),
      el("span", { className: "mm-check", ariaHidden: "true", textContent: picked ? "✓" : "" }),
    );
    button.onclick = () => choose({ model: item.id });
    return button;
  };
  list.append(...recent.map(option));
  if (older.length) {
    const more = el("details", { className: "mm-older" }, el("summary", { textContent: `이전 세대 모델 ${older.length}개` }), ...older.map(option));
    if (older.some((item) => item.id === current?.id)) more.open = true;
    list.append(more);
  }
  const efforts = el("div", { className: "mm-efforts", role: "radiogroup", ariaLabel: "생각 깊이" });
  for (const level of current?.efforts || Object.keys(EFFORT_NAMES)) {
    const on = effort === level;
    const button = el("button", { type: "button", className: "mm-effort" + (on ? " on" : ""), role: "radio", ariaChecked: String(on), textContent: EFFORT_NAMES[level] || level });
    button.onclick = () => choose({ effort: level });
    efforts.append(button);
  }
  menu.replaceChildren(
    el("div", { className: "mm-head", textContent: "모델" }),
    list,
    el("div", { className: "mm-head", textContent: "생각 깊이" }),
    efforts,
    el("p", { className: "mm-help", textContent: "깊게 생각할수록, 똑똑한 모델일수록 느리고 한도를 많이 써요. 이 대화부터 적용돼요." }),
  );
}

// 단추 바로 위에 띄우되, 좁은 화면에서도 옆이나 위가 잘리지 않게 화면 안으로 당긴다.
function placeMenu() {
  const menu = $("#model-menu");
  if (menu.hidden) return;
  const chip = $("#model").getBoundingClientRect();
  const width = Math.min(330, document.documentElement.clientWidth - 24);
  const left = Math.max(12, Math.min(chip.left + chip.width / 2 - width / 2, document.documentElement.clientWidth - 12 - width));
  menu.style.width = `${width}px`;
  menu.style.left = `${left}px`;
  menu.style.bottom = `${Math.max(8, window.innerHeight - chip.top + 8)}px`;
  menu.style.maxHeight = `${Math.max(160, Math.min(520, chip.top - 16))}px`;
}

function toggleMenu(open = $("#model-menu").hidden) {
  $("#model-menu").hidden = !open;
  $("#model").ariaExpanded = String(open);
  if (open) {
    paintMenu();
    placeMenu();
    $("#model-menu .on")?.focus({ preventScroll: true });
  }
}
window.addEventListener("resize", placeMenu);
window.visualViewport?.addEventListener("resize", placeMenu);

async function loadModels() {
  try {
    const data = await api("/api/models");
    state.models = data.models || [];
    state.defaults = { model: data.default_model, effort: data.default_effort };
  } catch {
    state.models = [];
  }
  setChoice(state.currentId == null ? savedChoice() : state.choice);
}

$("#model").addEventListener("click", (event) => {
  event.stopPropagation();
  toggleMenu();
});
document.addEventListener("click", (event) => {
  if (!$("#model-menu").hidden && !event.target.closest(".picker")) toggleMenu(false);
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !$("#model-menu").hidden) {
    toggleMenu(false);
    $("#model").focus();
  }
});

// ---------------------------------------------------------------- 웹 검색 단추
// 누른 메시지 한 번만 웹을 찾아본다. 찾아보면 한도를 더 쓰고 10~20초 걸린다.

const webButton = $("#web");
const webOn = () => webButton.getAttribute("aria-pressed") === "true";
function setWeb(on) {
  webButton.setAttribute("aria-pressed", String(on));
  input.placeholder = on ? "무엇을 찾아볼까?" : "편하게 말해 줘";
}
webButton.addEventListener("click", () => {
  setWeb(!webOn());
  input.focus();
});

// ---------------------------------------------------------------- 사진 붙이기

const MAX_IMAGES = 4;
const MAX_SIDE = 1600; // 긴 쪽을 이만큼으로 줄여 올린다(빠르고, 사진에 든 위치 정보도 빠진다)
const attachments = []; // [{url, id}] id가 없으면 아직 올리는 중

function paintAttachments() {
  const box = $("#attachments");
  box.hidden = !attachments.length;
  box.replaceChildren(
    ...attachments.map((item) => {
      const remove = el("button", { type: "button", textContent: "✕", ariaLabel: "사진 빼기" });
      remove.onclick = () => {
        attachments.splice(attachments.indexOf(item), 1);
        paintAttachments();
      };
      return el("div", { className: "thumb" + (item.id ? "" : " busy") }, el("img", { src: item.url, alt: "붙인 사진" }), remove);
    }),
  );
}

async function shrink(file, side = MAX_SIDE) {
  const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
  const scale = Math.min(1, side / Math.max(bitmap.width, bitmap.height));
  const canvas = el("canvas", { width: Math.round(bitmap.width * scale), height: Math.round(bitmap.height * scale) });
  canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  return new Promise((resolve, reject) => canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error("변환 실패"))), "image/jpeg", 0.85));
}

async function addImages(files) {
  for (const file of files) {
    if (!file.type.startsWith("image/")) continue;
    if (attachments.length >= MAX_IMAGES) {
      alert(`사진은 한 번에 ${MAX_IMAGES}장까지 보낼 수 있어요.`);
      break;
    }
    const item = { url: "", id: null };
    try {
      const blob = await shrink(file);
      item.url = URL.createObjectURL(blob);
      attachments.push(item);
      paintAttachments();
      const response = await fetch("/api/uploads", { method: "POST", headers: { "Content-Type": "image/jpeg" }, body: blob, credentials: "same-origin" });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.message || "사진을 올리지 못했어요.");
      item.id = data.id;
    } catch (error) {
      const at = attachments.indexOf(item);
      if (at >= 0) attachments.splice(at, 1);
      alert(error.message === "변환 실패" || !error.message ? "이 사진은 열 수 없어요." : error.message);
    }
    paintAttachments();
  }
}

$("#file").addEventListener("change", (event) => {
  addImages([...event.target.files]);
  event.target.value = "";
});
input.addEventListener("paste", (event) => {
  const files = [...(event.clipboardData?.files || [])].filter((file) => file.type.startsWith("image/"));
  if (!files.length) return;
  event.preventDefault();
  addImages(files);
});

$("#send").addEventListener("click", () => {
  if (state.streaming && state.currentId != null) api(`/api/conversations/${state.currentId}/stop`, { method: "POST" }).catch(() => {});
});

$("#menu").onclick = openDrawer;
$("#drawer-close").onclick = closeDrawer;
$("#scrim").onclick = closeDrawer;
$("#new-chat").onclick = newChat;
$("#new-chat-2").onclick = newChat;
for (const button of document.querySelectorAll("[data-view]")) button.onclick = () => showView(button.dataset.view);

$("#login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  $("#login-error").textContent = "";
  try {
    await api("/api/login", { method: "POST", body: { username: form.username.value, password: form.password.value } });
    form.password.value = "";
    start();
  } catch (error) {
    $("#login-error").textContent = error.message;
  }
});

// 다른 앱에 다녀오면 답이 끝났을 수 있다. 다시 읽는다.
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && state.user && !state.streaming && state.currentId != null && !$("#view-chat").hidden) {
    openConversation(state.currentId);
  }
});

async function start() {
  try {
    const me = await api("/api/me");
    state.user = me.user;
    state.personal = me.personal || state.personal;
    $("#web").hidden = !me.web_search;
  } catch {
    return; // 로그인 화면이 떠 있다
  }
  $("#view-login").hidden = true;
  $("#app").hidden = false;
  $("#who").textContent = state.user.name;
  applyPersonal();
  loadModels();
  newChat();
  refreshStatus();
  showChanges();
}

// 업데이트 뒤 처음 열면 바뀐 것을 한 번 보여 준다. [확인]으로 닫으면 다시 안 뜬다(다른 기기에서도).
async function showChanges() {
  let data;
  try {
    data = await api("/api/changes");
  } catch {
    return;
  }
  if (!data.changes?.length) return;
  const list = $("#changes-list");
  list.replaceChildren();
  for (const change of data.changes) {
    list.append(el("h3", { textContent: change.title }), el("ul", {}, ...change.items.map((item) => el("li", { textContent: item }))));
  }
  const dialog = $("#changes");
  dialog.addEventListener("close", () => api("/api/changes/seen", { method: "POST" }).catch(() => {}), { once: true });
  if (!dialog.open) dialog.showModal();
}

start();
