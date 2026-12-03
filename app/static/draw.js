// 답 속의 표·구조도·그래프를 그린다. 바깥 라이브러리 없이 HTML과 SVG로 직접 그린다.
// 두뇌가 준 글자는 전부 escapeHtml을 거치고, 숫자는 Number로 바꿔 쓴다(그대로 HTML에 넣지 않는다).

export const escapeHtml = (text) => String(text ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

const MAX_DEPTH = 5; // 구조도 상자를 이보다 깊게 겹치지 않는다
const MAX_SERIES = 8; // 그래프 색은 여덟 가지까지(그 뒤는 그리지 않는다)
const number = (value) => new Intl.NumberFormat("ko-KR", { maximumFractionDigits: 2 }).format(value);
const clip = (text, length) => (text.length > length ? `${text.slice(0, length - 1)}…` : text);

// ---------------------------------------------------------------- 표

const isRow = (line) => /^\s*\|.*\|\s*$/.test(line || "");
const isRule = (line) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(line || "");
const cells = (line) => line.trim().replace(/^\||\|$/g, "").split("|").map((cell) => cell.trim());

// lines[at]부터 표가 시작하면 {html, next}를, 아니면 null을 돌려준다. inline은 굵은 글씨·링크를 입히는 함수.
export function tableAt(lines, at, inline) {
  if (!isRow(lines[at]) || !isRule(lines[at + 1])) return null;
  const head = cells(lines[at]);
  let next = at + 2;
  const rows = [];
  while (next < lines.length && isRow(lines[next])) rows.push(cells(lines[next++]));
  const th = head.map((cell) => `<th>${inline(cell)}</th>`).join("");
  const body = rows.map((row) => `<tr>${head.map((_, i) => `<td>${inline(row[i] ?? "")}</td>`).join("")}</tr>`).join("");
  return { html: `<div class="table-wrap"><table><thead><tr>${th}</tr></thead><tbody>${body}</tbody></table></div>`, next };
}

// ---------------------------------------------------------------- 구조도(상자와 화살표)

function node(item, depth) {
  if (typeof item === "string") item = { title: item };
  if (!item || typeof item !== "object" || depth > MAX_DEPTH) return "";
  const title = item.title ? `<div class="d-title">${escapeHtml(item.title)}</div>` : "";
  const text = item.text ? `<div class="d-text">${escapeHtml(item.text)}</div>` : "";
  if (item.type === "arrow") {
    const mark = item.both === false ? "↓" : "↕";
    return `<div class="d-arrow"><span class="d-mark" aria-hidden="true">${mark}</span>${title}${text}</div>`;
  }
  const children = Array.isArray(item.children) ? item.children : [];
  if (item.type === "row") return `<div class="d-row">${children.map((child) => node(child, depth + 1)).join("")}</div>`;
  if (item.type === "box" || children.length) {
    return `<div class="d-box">${title}${text}${children.map((child) => node(child, depth + 1)).join("")}</div>`;
  }
  // 상자 안의 낱개. plain이면 테두리 없이 글만.
  return `<div class="d-item${item.plain ? " plain" : ""}">${title}${text}</div>`;
}

export function diagram(spec) {
  const items = Array.isArray(spec) ? spec : Array.isArray(spec?.children) ? spec.children : null;
  if (!items) throw new Error("구조도 모양이 아니에요");
  const title = !Array.isArray(spec) && spec.title ? `<div class="d-caption">${escapeHtml(spec.title)}</div>` : "";
  return `<figure class="diagram">${title}${items.map((item) => node(item, 1)).join("")}</figure>`;
}

// ---------------------------------------------------------------- 그래프(막대·선)

function niceTicks(low, high, count = 4) {
  if (low === high) high = low + 1;
  const rough = (high - low) / count;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= rough);
  const first = Math.floor(low / step) * step;
  const ticks = [];
  for (let value = first; value < high + step * 0.999; value += step) ticks.push(Number(value.toFixed(10)));
  return ticks;
}

export function chart(spec) {
  const labels = (Array.isArray(spec?.labels) ? spec.labels : []).map((label) => String(label));
  const series = (Array.isArray(spec?.series) ? spec.series : [])
    .slice(0, MAX_SERIES)
    .map((one, index) => ({
      name: String(one?.name ?? `값 ${index + 1}`),
      data: labels.map((_, i) => {
        const value = Number(Array.isArray(one?.data) ? one.data[i] : NaN);
        return Number.isFinite(value) ? value : null;
      }),
    }));
  if (!labels.length || !series.length || !series.some((one) => one.data.some((value) => value !== null))) throw new Error("그릴 값이 없어요");
  const line = spec.type === "line";
  const unit = spec.unit ? String(spec.unit) : "";
  const values = series.flatMap((one) => one.data.filter((value) => value !== null));
  const ticks = niceTicks(Math.min(0, ...values), Math.max(0, ...values));
  const [low, high] = [ticks[0], ticks[ticks.length - 1]];

  const W = 640, H = 320, left = 52, right = 14, top = 14, bottom = 38;
  const plotW = W - left - right, plotH = H - top - bottom;
  const y = (value) => top + plotH - ((value - low) / (high - low)) * plotH;
  const band = plotW / labels.length;
  const x = (i) => left + band * (i + 0.5);
  const tip = (i, s, value) => `<title>${escapeHtml(`${labels[i]} · ${series[s].name}: ${number(value)}${unit}`)}</title>`;

  let marks = "";
  for (const tick of ticks) {
    marks += `<line class="c-grid${tick === 0 ? " zero" : ""}" x1="${left}" x2="${W - right}" y1="${y(tick)}" y2="${y(tick)}"/>`;
    marks += `<text class="c-tick" x="${left - 8}" y="${y(tick) + 4}" text-anchor="end">${escapeHtml(number(tick))}</text>`;
  }
  const every = Math.ceil(labels.length / 8); // 가로 이름이 많으면 띄엄띄엄 적는다
  labels.forEach((label, i) => {
    if (i % every === 0) marks += `<text class="c-tick" x="${x(i)}" y="${H - bottom + 18}" text-anchor="middle">${escapeHtml(clip(label, 9))}</text>`;
  });

  if (line) {
    series.forEach((one, s) => {
      const points = one.data.map((value, i) => (value === null ? null : [x(i), y(value)]));
      let path = "", pen = false;
      for (const point of points) {
        if (!point) { pen = false; continue; }
        path += `${pen ? "L" : "M"}${point[0].toFixed(1)} ${point[1].toFixed(1)}`;
        pen = true;
      }
      marks += `<path class="c-line s${s + 1}" d="${path}"/>`;
      points.forEach((point, i) => {
        if (!point) return;
        const dot = labels.length <= 16 ? `<circle class="c-dot s${s + 1}" cx="${point[0]}" cy="${point[1]}" r="4"/>` : "";
        marks += `<g>${dot}<circle class="c-hit" cx="${point[0]}" cy="${point[1]}" r="12"/>${tip(i, s, one.data[i])}</g>`;
      });
    });
  } else {
    const gap = 2;
    const width = Math.max(3, Math.min(34, (band * 0.72 - gap * (series.length - 1)) / series.length));
    const group = width * series.length + gap * (series.length - 1);
    series.forEach((one, s) => {
      one.data.forEach((value, i) => {
        if (value === null) return;
        const x0 = x(i) - group / 2 + s * (width + gap);
        const y0 = y(Math.max(0, value)), y1 = y(Math.min(0, value));
        const height = Math.max(1, y1 - y0), r = Math.min(4, width / 2, height);
        // 값 쪽 끝만 둥글게, 바닥선 쪽은 곧게
        const d = value >= 0
          ? `M${x0} ${y1}V${y0 + r}Q${x0} ${y0} ${x0 + r} ${y0}H${x0 + width - r}Q${x0 + width} ${y0} ${x0 + width} ${y0 + r}V${y1}Z`
          : `M${x0} ${y0}V${y1 - r}Q${x0} ${y1} ${x0 + r} ${y1}H${x0 + width - r}Q${x0 + width} ${y1} ${x0 + width} ${y1 - r}V${y0}Z`;
        marks += `<path class="c-bar s${s + 1}" d="${d}">${tip(i, s, value)}</path>`;
        if (series.length === 1 && labels.length <= 8) {
          marks += `<text class="c-value" x="${x0 + width / 2}" y="${value >= 0 ? y0 - 6 : y1 + 14}" text-anchor="middle">${escapeHtml(number(value))}</text>`;
        }
      });
    });
  }

  const title = spec.title ? `<div class="c-title">${escapeHtml(spec.title)}${unit ? ` <span class="c-unit">(${escapeHtml(unit)})</span>` : ""}</div>` : "";
  const legend = series.length > 1
    ? `<div class="c-legend">${series.map((one, s) => `<span><i class="s${s + 1}"></i>${escapeHtml(one.name)}</span>`).join("")}</div>`
    : "";
  const head = `<tr><th></th>${series.map((one) => `<th>${escapeHtml(one.name)}</th>`).join("")}</tr>`;
  const rows = labels.map((label, i) => `<tr><th>${escapeHtml(label)}</th>${series.map((one) => `<td>${one.data[i] === null ? "–" : escapeHtml(number(one.data[i]) + unit)}</td>`).join("")}</tr>`).join("");
  const summary = escapeHtml(`${spec.title || "그래프"}: ${series.map((one) => one.name).join(", ")}`);
  return `<figure class="chart">${title}${legend}<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${summary}">${marks}</svg>`
    + `<details><summary>표로 보기</summary><div class="table-wrap"><table><thead>${head}</thead><tbody>${rows}</tbody></table></div></details></figure>`;
}

// ---------------------------------------------------------------- 코드 블록 가운데 그림인 것

// ```chart / ```diagram 블록을 그림으로 바꾼다. 그림이 아니면 null. closed는 블록이 닫혔는지(답이 흘러나오는 중엔 안 닫혀 있다).
export function drawBlock(language, code, closed) {
  const draw = { chart, diagram }[language];
  if (!draw) return null;
  if (!closed) return `<div class="drawing">${language === "chart" ? "그래프" : "그림"} 그리는 중…</div>`;
  try {
    return draw(JSON.parse(code));
  } catch {
    return null; // 모양이 틀리면 글자 그대로 보여 준다
  }
}
