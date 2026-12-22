"use strict";

// 親画面（PC・テレビ）。QR コードを出し、ゲームを大きく映し、進行を操作する。

let hostToken = "";
let session = null;
let S = null;
let screenKey = "";
let refs = {};
let loading = false;
let again = false;
let learning = null;

const hostHeaders = () => ({ "X-Host-Token": hostToken });

async function refresh() {
  if (!hostToken) return;
  if (loading) { again = true; return; }
  loading = true;
  try {
    const state = await api("/api/state", { headers: hostHeaders() });
    syncClock(state.server_time);
    $("#offline").hidden = true;
    S = state;
    render();
  } catch {
    $("#offline").hidden = false;
  } finally {
    loading = false;
    if (again) { again = false; refresh(); }
  }
}

async function control(action, extra = {}) {
  try {
    await api("/api/control", { body: { action, ...extra }, headers: hostHeaders() });
  } catch (error) {
    toast(error.message);
  }
  refresh();
}

async function checkClaude(refreshNow = false) {
  const badge = $("#claude");
  try {
    const status = refreshNow
      ? await api("/api/claude/check", { body: {}, headers: hostHeaders() })
      : await api("/api/claude", { headers: hostHeaders() });
    badge.className = status.logged_in ? "badge ok" : "badge bad";
    badge.textContent = status.logged_in ? `✓ ${status.message}` : `✕ ${status.message}`;
    badge.title = status.message;
  } catch (error) {
    badge.className = "badge bad";
    badge.textContent = error.message;
  }
}

async function loadLearning() {
  try {
    learning = await api("/api/learning");
  } catch {
    learning = null;
  }
  if (refs.learning) refs.learning();
}

// ------------------------------------------------------------ 画面の切り替え

function keyOf(s) {
  switch (s.phase) {
    case "lobby": return "lobby";
    case "answering": return `answering:${s.round}:${s.odai.number}`;
    case "reveal": return `reveal:${s.round}:${s.odai.number}`;
    case "voting": return `voting:${s.round}`;
    case "round_result": return `result:${s.round}`;
    default: return s.phase;
  }
}

function render() {
  const key = keyOf(S);
  if (key !== screenKey) {
    screenKey = key;
    refs = {};
    const builders = { lobby: buildLobby, preparing: buildPreparing, answering: buildAnswering, reveal: buildReveal, voting: buildVoting, result: buildResult, final: buildFinal };
    $("#screen").replaceChildren(...[].concat(builders[key.split(":")[0]]()).filter((node) => node instanceof Node));
    if (key === "lobby") loadLearning();
  }
  if (refs.update) refs.update();
  if (refs.notices) refs.notices.replaceChildren(...(S.notices || []).map((n) => el("div", { class: `notice ${n.level}`, text: n.text })));
}

function qrBox(small = false) {
  const joinUrl = serverBase ? session.pages_join_url : session.join_url;
  const qrPath = `${serverBase}/api/qr.svg?${serverBase ? "for=pages&" : ""}u=${encodeURIComponent(joinUrl)}`;
  return el("div", { class: "card center" },
    el("h2", { text: small ? "参加用 QR" : "スマホで読み取って参加" }),
    session.lan_warning ? null
      : el("div", { class: "qr" }, el("img", { src: qrPath, alt: `参加用の QR コード（${joinUrl}）` })),
    el("p", { class: "join-url", text: joinUrl }),
    session.lan_warning
      ? el("div", { class: "notice bad small" },
          el("p", { text: session.lan_warning }),
          el("button", { type: "button", text: "もう一度調べる", onclick: () => location.reload() }))
      : el("p", { class: "muted small", text: "同じ Wi-Fi につながったスマホのカメラで読み取ってください。" }));
}

function heading(label) {
  const parts = [];
  if (S.round) parts.push(`ラウンド ${S.round}/${S.rounds}`);
  if (S.odai && (S.phase === "answering" || S.phase === "reveal")) parts.push(`お題 ${S.odai.number}/${S.odai_per_round}`);
  return el("div", { class: "spread" }, el("span", { class: "phase-label", text: `${S.mode_label} ・ ${label}` }), el("span", { class: "muted", text: parts.join(" ・ ") }));
}

function gameLayout(main, controls) {
  const notices = el("div");
  refs.notices = notices;
  const side = el("aside", { class: "side" },
    el("div", { class: "card" }, el("h2", { text: "得点" }), rankingTable(S.ranking || [])),
    el("div", { class: "card" }, el("h2", { text: "進行" }), el("div", { class: "controls" }, controls,
      el("button", { type: "button", class: "btn small danger", text: "中止", onclick: () => { if (confirm("ゲームを中止してロビーに戻りますか？（ここまでの回答は記録に残ります）")) control("abort"); } }))),
  );
  return el("div", { class: "host-layout" }, el("section", {}, notices, main), side);
}

// ------------------------------------------------------------ ロビー

function buildLobby() {
  const players = el("div");
  const mode = el("p", { class: "muted" });
  const notices = el("div");
  refs.notices = notices;
  const form = settingsForm(S.settings, () => control("settings", { settings: readSettings(form) }));
  const start = el("button", { type: "button", class: "btn primary block", text: "ゲームをはじめる", onclick: () => { start.disabled = true; control("start"); } });
  const learnBox = el("div");
  refs.learning = () => {
    if (!learning) { learnBox.replaceChildren(el("p", { class: "muted small", text: "読み込み中…" })); return; }
    if (!learning.human_answers) {
      learnBox.replaceChildren(el("p", { class: "muted small", text: "まだ記録がありません。遊ぶほど、この仲間の回答の長さやノリを AI が真似するようになります。" }));
      return;
    }
    const s = learning.stats;
    const stat = (label, value) => el("div", { class: "stat" }, el("span", { class: "muted small", text: label }), el("b", { text: value }));
    const pct = (v) => `${Math.round(v * 100)}%`;
    learnBox.replaceChildren(
      el("p", { class: "small", text: `過去 ${learning.games} ゲーム・人間の回答 ${learning.human_answers} 件から学習します。見抜かれた AI の回答 ${learning.ai_caught} 件は避け、見抜かれなかった ${learning.ai_passed} 件は参考にします。` }),
      el("div", { class: "stat-grid" },
        stat("平均の長さ", `${s.avg_length} 文字`), stat("「w」「笑」", pct(s.w_ratio)), stat("絵文字", pct(s.emoji_ratio)),
        stat("「！」", pct(s.exclaim_ratio)), stat("「。」で終わる", pct(s.period_ratio))),
    );
  };
  refs.update = () => {
    players.replaceChildren(
      S.players.length
        ? el("ul", { class: "players" }, S.players.map((p) => el("li", { class: p.online ? null : "offline" }, p.leader ? "★ " : "", p.name,
          el("button", { type: "button", class: "x", "aria-label": `${p.name} さんを外す`, text: "×", onclick: () => { if (confirm(`${p.name} さんを外しますか？`)) control("kick", { player: p.id }); } }))))
        : el("p", { class: "muted", text: "まだだれも参加していません。右の QR コードを読み取ってください。" }),
    );
    mode.textContent = modeLine(S);
    syncSettingsForm(form, S.settings);
    start.disabled = S.players.length < S.limits.min_humans;
  };
  refs.learning();
  return el("div", { class: "host-layout lobby" },
    el("section", {},
      notices,
      el("div", { class: "card" }, el("h2", { text: `参加メンバー（最大 ${S.limits.max_humans} 人）` }), players, mode,
        el("p", { class: "muted small", text: "★の人はスマホからも進行できます。" })),
      el("div", { class: "card" }, el("h2", { text: "設定" }), form),
      el("div", { class: "card" }, el("div", { class: "spread" }, el("h2", { text: "AI の学習" }), el("a", { href: pageUrl("history"), target: "_blank", rel: "noopener", class: "small", text: "記録を見る" })), learnBox),
      el("div", { class: "card" }, el("div", { class: "spread" }, el("h2", { text: "Claude（ログイン）" }),
        el("button", { type: "button", class: "btn small", text: "もう一度確かめる", onclick: () => checkClaude(true) })),
        el("p", { class: "muted small", text: "お題と AI の回答は、この PC でログインしている Claude Code（API キーではなくログイン）で考えます。" })),
      start,
    ),
    el("aside", { class: "side" }, qrBox(), el("div", { class: "card" }, rulesContent(S))),
  );
}

function buildPreparing() {
  const notices = el("div");
  refs.notices = notices;
  return el("div", {}, notices, el("div", { class: "card center" },
    el("p", { class: "phase-label", text: "じゅんび中" }),
    el("p", { class: "odai", text: "Claude がお題を考えています…" }),
    el("p", { class: "muted", text: `${S.mode_label}（人間 ${S.players.length} 人 ＋ AI）` })));
}

// ------------------------------------------------------------ ゲーム中

function buildAnswering() {
  const timer = el("span", { class: "timer" });
  const count = el("span", { class: "big-count" });
  const bar = el("div");
  const waiting = el("p", { class: "muted" });
  refs.update = () => {
    const o = S.odai;
    if (o.deadline) timer.dataset.deadline = o.deadline; else timer.textContent = "時間制限なし";
    count.textContent = `${o.submitted} / ${o.total}`;
    bar.style.width = `${Math.round((o.submitted / o.total) * 100)}%`;
    waiting.textContent = o.waiting_ai ? "締め切りました。集計しています…" : "スマホで回答してください";
  };
  return gameLayout(
    el("div", {}, heading("回答タイム"),
      el("div", { class: "card" }, el("p", { class: "odai", text: S.odai.text }),
        el("div", { class: "spread" }, timer, el("span", {}, el("span", { class: "muted", text: "回答済み " }), count)),
        el("div", { class: "progress" }, bar), waiting)),
    el("button", { type: "button", class: "btn", text: "回答を締め切る", onclick: () => { if (confirm("まだ回答していない人がいても締め切りますか？")) control("close"); } }),
  );
}

function buildReveal() {
  const current = S.revealed[S.revealed.length - 1];
  const last = S.odai.number >= S.odai_per_round;
  return gameLayout(
    el("div", {}, heading("回答発表"),
      el("div", { class: "card" }, el("p", { class: "odai", text: current.odai })),
      answersList(current.answers, null)),
    el("button", { type: "button", class: "btn primary", text: last ? "投票へ進む" : "次のお題へ", onclick: () => control("next") }),
  );
}

function buildVoting() {
  const status = el("p", { class: "muted" });
  const rows = el("div", { class: "reveal-list" }, S.aliases.map((a) => el("div", { class: "reveal-item" },
    aliasChip(a),
    el("div", {}, S.revealed.map((r) => {
      const answer = r.answers.find((x) => x.key === a.key);
      return el("div", { text: answer ? (answer.timed_out ? "（時間切れ）" : answer.text) : "" });
    })),
    el("span"))));
  refs.update = () => {
    const v = S.voting;
    status.textContent = `投票済み ${v.voted} / ${v.total}` + (v.voted_names.length ? `（${v.voted_names.join("・")}）` : "");
  };
  return gameLayout(
    el("div", {}, heading("投票タイム"),
      el("div", { class: "card" }, el("p", { class: "odai", text: S.vote_question }), status), rows),
    el("button", { type: "button", class: "btn", text: "投票を締め切る", onclick: () => { if (confirm("まだ投票していない人がいても締め切りますか？")) control("close"); } }),
  );
}

function buildResult() {
  const last = S.round >= S.rounds;
  return gameLayout(
    el("div", {}, heading(`ラウンド ${S.round} の結果`), el("div", { class: "card" }, el("h2", { text: "正体はこちら" }), revealList(S.result, S)),
      reviewSection(S.review)),
    el("button", { type: "button", class: "btn primary", text: last ? "最終結果へ" : "次のラウンドへ", onclick: () => control("next") }),
  );
}

function buildFinal() {
  return el("div", { class: "host-layout" },
    el("section", {},
      el("div", { class: "card center" }, el("p", { class: "phase-label", text: "最終結果" }), el("p", { class: "winner", text: `🏆 ${S.winners.join("・")} の勝ち！` })),
      el("div", { class: "card" }, el("h2", { text: "最後のラウンドの正体" }), revealList(S.result, S)),
      reviewSection(S.review, { title: "全ラウンドの回答をふりかえる" })),
    el("aside", { class: "side" },
      el("div", { class: "card" }, el("h2", { text: "最終得点" }), rankingTable(S.ranking)),
      el("div", { class: "card" }, el("div", { class: "controls" },
        el("button", { type: "button", class: "btn primary", text: "同じメンバーでもう一度", onclick: () => control("lobby") }),
        el("a", { class: "btn", href: pageUrl("history"), target: "_blank", rel: "noopener", text: "回答の記録を見る" })))),
  );
}

// ------------------------------------------------------------ はじまり

async function init() {
  try {
    session = await api("/api/host/session");
    hostToken = session.token;
  } catch (error) {
    $("#screen").replaceChildren(el("div", { class: "card" }, el("p", { text: error.message })));
    return;
  }
  checkClaude();
  watchChanges(refresh);
  refresh();
}

boot(init);
