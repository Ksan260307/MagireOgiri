"use strict";

// 名前や回答はプレイヤーが打った文字なので、必ず textContent で入れる（innerHTML は使わない）。

const $ = (selector, root = document) => root.querySelector(selector);

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "dataset") Object.assign(node.dataset, value);
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "value") node.value = value;
    else node.setAttribute(key, value === true ? "" : String(value));
  }
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

// 画面とサーバーの場所。ふだんは同じ場所。GitHub Pages に置いたときは pages.js が書きかえる。
let serverBase = "";
let pageUrl = (name, query = "") => ({ player: "/", host: "/host", history: "/history" })[name] + query;
let boot = (start) => start();

async function api(path, { body, headers = {} } = {}) {
  const options = { headers: { ...headers }, cache: "no-store" };
  if (body !== undefined) {
    options.method = "POST";
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(serverBase + path, options);
  let data = null;
  try { data = await response.json(); } catch { data = null; }
  if (!response.ok) {
    const error = new Error((data && data.error) || `通信に失敗しました（${response.status}）`);
    error.status = response.status;
    throw error;
  }
  return data;
}

// 変わったら onChange を呼ぶ（SSE が切れても、10 秒ごとと画面に戻ったときに取り直す）
function watchChanges(onChange) {
  let source = null;
  let polling = null;
  const poll = (on) => {
    clearInterval(polling);
    polling = on ? setInterval(onChange, 2000) : null;
  };
  const open = () => {
    if (source) source.close();
    source = new EventSource(serverBase + "/api/events");
    // お知らせがつながらないあいだは、こまめに取りに行く
    source.addEventListener("open", () => poll(false));
    source.addEventListener("error", () => poll(true));
    source.addEventListener("v", () => onChange());
  };
  open();
  setInterval(onChange, 10000);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      if (!source || source.readyState === EventSource.CLOSED) open();
      onChange();
    }
  });
}

// サーバーの時計とのずれ
let clockOffset = 0;
function syncClock(serverTime) {
  if (typeof serverTime === "number") clockOffset = serverTime * 1000 - Date.now();
}
function secondsLeft(deadline) {
  if (!deadline) return null;
  return Math.max(0, Math.ceil((deadline * 1000 - (Date.now() + clockOffset)) / 1000));
}
function fmtSeconds(sec) {
  if (sec === null) return "時間制限なし";
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return m ? `${m}:${String(s).padStart(2, "0")}` : `${s} 秒`;
}
// data-deadline を持つ要素の残り時間を書きかえ続ける
setInterval(() => {
  for (const node of document.querySelectorAll("[data-deadline]")) {
    const left = secondsLeft(Number(node.dataset.deadline));
    node.textContent = left === null ? "" : `残り ${fmtSeconds(left)}`;
    node.classList.toggle("low", left !== null && left <= 10);
  }
}, 250);

function fmtDate(ts) {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}/${pad(d.getMonth() + 1)}/${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

let toastTimer = null;
function toast(message) {
  let box = $("#toast");
  if (!box) {
    box = el("div", { id: "toast", role: "status" });
    document.body.append(box);
  }
  box.textContent = message;
  box.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => box.classList.remove("show"), 3200);
}

const MODEL_LABELS = { sonnet: "Sonnet（ふつう）", haiku: "Haiku（速い）", opus: "Opus（じっくり）" };

// ゲームの設定（親画面と、★のプレイヤーのスマホで同じものを使う）
function settingsForm(s, onChange) {
  const number = (name, label, min, max, value) => el(
    "label", { class: "field" }, el("span", { text: label }),
    el("input", { type: "number", name, min, max, value, inputmode: "numeric", onchange: onChange }),
  );
  const model = el("select", { name: "model", onchange: onChange },
    ["sonnet", "haiku", "opus"].map((m) => el("option", { value: m, text: MODEL_LABELS[m], selected: s.model === m })));
  return el(
    "form",
    { class: "settings", onsubmit: (e) => e.preventDefault() },
    el("div", { class: "grid2" },
      number("rounds", "ラウンド数", 1, 10, s.rounds),
      number("odai_per_round", "1 ラウンドのお題の数", 1, 5, s.odai_per_round),
      number("answer_seconds", "回答の制限時間（秒・0 で無制限）", 0, 600, s.answer_seconds),
      number("ai_count", "AI の人数（人間 2 人のとき）", 1, 5, s.ai_count),
    ),
    el("label", { class: "field" }, el("span", { text: "Claude のモデル" }), model),
    el("label", { class: "field" }, el("span", { text: "お題のテーマ（空欄なら自由）" }),
      el("input", { type: "text", name: "theme", maxlength: 40, value: s.theme, placeholder: "例: 学校、夏休み、会社", onchange: onChange })),
    el("label", { class: "check" }, el("input", { type: "checkbox", name: "learn", checked: s.learn, onchange: onChange }),
      "過去の回答ログから、この仲間の回答の傾向を AI に学ばせる"),
  );
}

function readSettings(form) {
  const data = {};
  for (const name of ["rounds", "odai_per_round", "answer_seconds", "ai_count"]) data[name] = Number(form.elements[name].value);
  data.model = form.elements.model.value;
  data.theme = form.elements.theme.value;
  data.learn = form.elements.learn.checked;
  return data;
}

function syncSettingsForm(form, s) {
  for (const [name, value] of Object.entries(s)) {
    const field = form.elements[name];
    if (!field || field === document.activeElement) continue;
    if (field.type === "checkbox") field.checked = value;
    else field.value = value;
  }
}

function settingsSummary(s) {
  return `${s.rounds} ラウンド × お題 ${s.odai_per_round} 問 ／ 制限時間 ${s.answer_seconds ? s.answer_seconds + " 秒" : "なし"} ／ ${MODEL_LABELS[s.model]}`
    + `${s.theme ? " ／ テーマ: " + s.theme : ""}${s.learn ? " ／ 過去ログから学習" : ""}`;
}

function modeLine(state) {
  const humans = state.players.length;
  if (humans < state.limits.min_humans) return `あと ${state.limits.min_humans - humans} 人で始められます`;
  return `${state.planned_mode_label}（人間 ${humans} 人 ＋ AI ${state.planned_ai_count} 人）`;
}

function aliasChip(a) {
  return el("span", { class: "alias-chip" }, el("span", { class: "emoji", "aria-hidden": "true", text: a.emoji }), a.alias);
}

function answersList(answers, myAliasKey) {
  return el(
    "ul",
    { class: "answers" },
    answers.map((a) => el(
      "li",
      { class: a.key === myAliasKey ? "mine" : null },
      el("span", { class: "who" }, aliasChip(a)),
      el("span", { class: a.timed_out ? "text empty" : "text", text: a.timed_out ? "（時間切れ）" : a.text }),
    )),
  );
}

function rankingTable(rows, highlightId) {
  return el(
    "table",
    { class: "score" },
    el("thead", {}, el("tr", {}, el("th", { text: "順位" }), el("th", { text: "名前" }), el("th", { class: "num", text: "得点" }))),
    el("tbody", {}, (rows || []).map((r) => el(
      "tr",
      { class: r.id === highlightId ? "mine" : null },
      el("td", { text: `${r.rank} 位` }),
      el("td", { text: r.name }),
      el("td", { class: "num", text: `${r.score} 点` }),
    ))),
  );
}

function revealList(result, state) {
  const question = state.mode === "find_human" ? "人間" : "AI";
  return el(
    "div",
    { class: "reveal-list" },
    result.reveal.map((r) => {
      const details = [];
      if (r.vote) details.push(`投票: ${r.vote.emoji}${r.vote.alias}${r.correct ? "（正解）" : ""}`);
      if (r.voted_by.length) details.push(`票: ${r.voted_by.join("・")}`);
      return el(
        "div",
        { class: r.is_ai ? "reveal-item is-ai" : "reveal-item" },
        el("span", {}, aliasChip(r)),
        el(
          "div",
          {},
          el("div", { class: "name" }, r.name, " ", r.is_ai ? el("span", { class: "badge ai", text: "AI" }) : null,
            !r.is_ai && question === "人間" ? el("span", { class: "badge ok", text: "人間" }) : null),
          details.length ? el("div", { class: "detail", text: details.join(" ／ ") }) : null,
        ),
        r.gained !== null && r.gained !== undefined ? el("span", { class: "gain", text: `+${r.gained}` }) : el("span"),
      );
    }),
  );
}

// 結果発表のあとに見返す回答。正体（名前・AI）つき。新しいラウンドだけ最初から開いておく。
function reviewSection(review, { title = "回答をふりかえる" } = {}) {
  if (!review || !review.length) return null;
  return el(
    "div",
    { class: "card review" },
    el("h2", { text: title }),
    review.map((r, i) => el(
      "details",
      { class: "review-round", open: i === 0 },
      el("summary", { text: `ラウンド ${r.round}` }),
      r.odai.map((o) => el(
        "div",
        { class: "review-odai" },
        el("p", { class: "review-q", text: `お題 ${o.number}: ${o.text}` }),
        el("ul", { class: "answers" }, o.answers.map((a) => el(
          "li",
          { class: [a.mine ? "mine" : "", a.is_ai ? "is-ai" : ""].join(" ").trim() || null },
          el("span", { class: "who" }, aliasChip(a),
            a.is_ai ? el("span", { class: "badge ai", text: a.name }) : el("span", { class: "real-name", text: a.mine ? `${a.name}（あなた）` : a.name })),
          el("span", { class: a.timed_out ? "text empty" : "text", text: a.timed_out ? "（時間切れ）" : a.text }),
        ))),
      )),
    )),
  );
}

function rulesContent(state) {
  const p = state.points || { correct: 3, per_vote: 1 };
  return el(
    "div",
    {},
    el("h2", { text: "ルール" }),
    el("ul", {},
      el("li", { text: "人間が 2 人のとき: AI が何人かまぎれます。「もう一人の人間はだれ？」を当てます。" }),
      el("li", { text: "人間が 3 人以上のとき: AI が 1 人まぎれます。「AI はだれ？」を当てます。" }),
      el("li", { text: "ラウンドごとに、全員（AI も）に動物の仮名がつきます。だれがどの動物かは、ラウンドの最後まで分かりません。" }),
      el("li", { text: "お題にスマホで回答 → 全員の回答を発表、をくり返し、ラウンドの最後に投票します。" }),
      el("li", { text: `当てた人に ${p.correct} 点。人間は、ほかの人から票を入れられると 1 票につき ${p.per_vote} 点。` }),
      el("li", { text: "全ラウンドの合計点がいちばん多い人の勝ちです。" }),
    ),
    el("p", { class: "muted small", text: "お題と AI の回答は Claude が考えます。回答はすべて記録され、「記録」からあとで見返せます。" }),
  );
}
