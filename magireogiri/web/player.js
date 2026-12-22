"use strict";

// スマホの画面。参加・回答・投票・結果を見る。
// 同じ画面のあいだは作り直さず、数字などだけを書きかえる（入力中の文字や変換を消さないため）。

const params = new URLSearchParams(location.search);
const slot = (params.get("p") || "").replace(/[^a-z0-9]/gi, "").slice(0, 8); // 1 台で何人分も試すとき用
const TOKEN_KEY = "magireogiri.token" + (slot ? "." + slot : "");
const NAME_KEY = "magireogiri.name";

let token = localStorage.getItem(TOKEN_KEY) || "";
let S = null;
let screenKey = "";
let refs = {};
let draft = "";
let selectedVote = null;
let loading = false;
let again = false;
let sheetMode = null;

const authHeaders = () => (token ? { "X-Player-Token": token } : {});

async function refresh() {
  if (loading) { again = true; return; }
  loading = true;
  try {
    const used = token;
    const state = await api("/api/state", { headers: used ? { "X-Player-Token": used } : {} });
    syncClock(state.server_time);
    $("#offline").hidden = true;
    if (used !== token) {
      again = true; // 取りに行くあいだに参加・退出した。古い答えは使わない
    } else {
      if (used && !state.me) {
        token = "";
        localStorage.removeItem(TOKEN_KEY);
      }
      S = state;
      render();
    }
  } catch {
    $("#offline").hidden = false;
  } finally {
    loading = false;
    if (again) { again = false; refresh(); }
  }
}

async function send(path, body) {
  try {
    await api(path, { body, headers: authHeaders() });
    await refresh();
    return true;
  } catch (error) {
    if (error.status === 401) { token = ""; localStorage.removeItem(TOKEN_KEY); }
    toast(error.message);
    await refresh();
    return false;
  }
}

const control = (action, extra = {}) => send("/api/control", { action, ...extra });

// ------------------------------------------------------------ 画面の切り替え

function keyOf(s) {
  const me = s.me;
  if (!me) return s.phase === "lobby" ? "join" : `spectate:${s.phase}:${s.round}:${s.odai ? s.odai.number : ""}`;
  const c = s.can_control ? "c" : "";
  switch (s.phase) {
    case "lobby": return `lobby:${c}`;
    case "preparing": return "preparing";
    case "answering": return `answering:${s.round}:${s.odai.number}`;
    case "reveal": return `reveal:${s.round}:${s.odai.number}:${c}`;
    case "voting": return `voting:${s.round}:${c}`;
    case "round_result": return `result:${s.round}:${c}`;
    case "final": return `final:${c}`;
    default: return s.phase;
  }
}

function render() {
  const me = S.me;
  $("#me").replaceChildren(
    me ? el("span", {}, el("strong", { text: me.name }), me.alias ? ` ／ ${me.alias.emoji}${me.alias.alias}` : "") : "",
  );
  const key = keyOf(S);
  if (key !== screenKey) {
    screenKey = key;
    refs = {};
    const builders = {
      join: buildJoin, spectate: buildSpectate, lobby: buildLobby, preparing: buildPreparing,
      answering: buildAnswering, reveal: buildReveal, voting: buildVoting, result: buildResult, final: buildFinal,
    };
    const builder = builders[key.split(":")[0]];
    $("#screen").replaceChildren(...[].concat(builder()).filter((node) => node instanceof Node));
    window.scrollTo(0, 0);
  }
  if (refs.update) refs.update();
  if (sheetMode) openSheet(sheetMode);
}

function header(label) {
  const parts = [];
  if (S.round) parts.push(`ラウンド ${S.round}/${S.rounds}`);
  if (S.odai && (S.phase === "answering" || S.phase === "reveal")) parts.push(`お題 ${S.odai.number}/${S.odai_per_round}`);
  return el("div", { class: "spread" }, el("span", { class: "phase-label", text: label }), el("span", { class: "muted small", text: parts.join(" ・ ") }));
}

function waitLeader(text = "★の人が進めるのを待っています") {
  return el("p", { class: "muted center", text });
}

// ------------------------------------------------------------ 参加

function buildJoin() {
  const input = el("input", {
    type: "text", maxlength: 12, autocomplete: "nickname", enterkeyhint: "go",
    placeholder: "例: たろう", value: localStorage.getItem(NAME_KEY) || "",
  });
  const button = el("button", { type: "submit", class: "btn primary block", text: "参加する" });
  const form = el(
    "form",
    {
      onsubmit: async (event) => {
        event.preventDefault();
        const name = input.value.trim();
        if (!name) { toast("名前を入れてください"); return; }
        button.disabled = true;
        try {
          const result = await api("/api/join", { body: { name } });
          token = result.token;
          localStorage.setItem(TOKEN_KEY, token);
          localStorage.setItem(NAME_KEY, name);
          await refresh();
        } catch (error) {
          toast(error.message);
        } finally {
          button.disabled = false;
        }
      },
    },
    el("label", { class: "field" }, el("span", { text: "あなたの名前（12 文字まで）" }), input),
    button,
  );
  return [
    el("div", { class: "card" },
      el("h2", { text: "大喜利に参加" }),
      el("p", { class: "muted", text: "この中に AI がまぎれこんでいます。回答だけを手がかりに、だれが AI（または人間）か当ててください。" }),
      form),
  ];
}

function buildSpectate() {
  const card = el("div", { class: "card" });
  refs.update = () => {
    card.replaceChildren(
      el("h2", { text: "いまゲーム中です" }),
      el("p", { class: "muted", text: "このゲームが終わったら参加できます。" }),
      S.odai ? el("p", { class: "odai", text: S.odai.text }) : null,
    );
  };
  return card;
}

// ------------------------------------------------------------ ロビー

function playersList(kick) {
  return el("ul", { class: "players" }, S.players.map((p) => el(
    "li",
    { class: p.online ? null : "offline" },
    p.leader ? "★ " : "", p.name, S.me && p.id === S.me.id ? "（あなた）" : "",
    kick && S.me && p.id !== S.me.id
      ? el("button", { type: "button", class: "x", "aria-label": `${p.name} さんを外す`, text: "×", onclick: () => { if (confirm(`${p.name} さんを外しますか？`)) control("kick", { player: p.id }); } })
      : null,
  )));
}

function buildLobby() {
  const players = el("div");
  const mode = el("p", { class: "muted" });
  const parts = [
    el("div", { class: "card" }, el("h2", { text: "参加メンバー" }), players, mode),
  ];
  let form = null;
  let start = null;
  if (S.can_control) {
    form = settingsForm(S.settings, () => control("settings", { settings: readSettings(form) }));
    start = el("button", { type: "button", class: "btn primary block", text: "ゲームをはじめる", onclick: () => { start.disabled = true; control("start"); } });
    parts.push(el("div", { class: "card" }, el("h2", { text: "設定（★のあなたが決められます）" }), form), start);
  } else {
    const summary = el("p", { class: "muted small" });
    parts.push(el("div", { class: "card" }, el("h2", { text: "設定" }), summary), waitLeader("★の人がはじめるのを待っています"));
    refs.summary = summary;
  }
  parts.push(el("p", { class: "center" }, el("button", {
    type: "button", class: "btn small danger", text: "参加をやめる",
    onclick: async () => {
      if (!confirm("参加をやめますか？")) return;
      await send("/api/leave", {});
      token = ""; localStorage.removeItem(TOKEN_KEY);
      refresh();
    },
  })));
  refs.update = () => {
    players.replaceChildren(playersList(S.can_control));
    mode.textContent = modeLine(S);
    if (form) syncSettingsForm(form, S.settings);
    if (start) start.disabled = S.players.length < S.limits.min_humans;
    if (refs.summary) refs.summary.textContent = settingsSummary(S.settings);
  };
  return parts;
}

function buildPreparing() {
  return el("div", { class: "card center" },
    el("p", { class: "phase-label", text: "じゅんび中" }),
    el("p", { class: "odai", text: "Claude がお題を考えています…" }),
    el("p", { class: "muted", text: "数秒〜数十秒かかります。" }));
}

// ------------------------------------------------------------ 回答

function pastAnswers() {
  const past = (S.revealed || []);
  if (!past.length) return null;
  const myKey = S.me && S.me.alias ? S.me.alias.key : null;
  return el("details", { class: "past" }, el("summary", { text: "このラウンドの、これまでの回答" }),
    past.map((r) => el("div", {}, el("p", { class: "small muted", text: `お題 ${r.number}: ${r.odai}` }), answersList(r.answers, myKey))));
}

function buildAnswering() {
  draft = "";
  const textarea = el("textarea", {
    maxlength: S.limits.answer_max, placeholder: "ここに回答を入力", enterkeyhint: "send",
    oninput: () => { draft = textarea.value; counter.textContent = `${textarea.value.length}/${S.limits.answer_max}`; },
  });
  const counter = el("span", { class: "muted small", text: `0/${S.limits.answer_max}` });
  const button = el("button", { type: "submit", class: "btn primary block", text: "回答する" });
  const status = el("p", { class: "small" });
  const count = el("p", { class: "muted small" });
  const timer = el("span", { class: "timer" });
  const form = el("form", {
    onsubmit: async (event) => {
      event.preventDefault();
      const text = textarea.value.trim();
      if (!text) { toast("回答を入れてください"); return; }
      button.disabled = true;
      if (await send("/api/answer", { text })) toast("回答しました");
      button.disabled = false;
    },
  }, textarea, el("div", { class: "spread" }, counter, el("span")), button);
  refs.update = () => {
    const o = S.odai;
    if (o.deadline) timer.dataset.deadline = o.deadline; else { delete timer.dataset.deadline; timer.textContent = "時間制限なし"; }
    if (o.my_answer) {
      status.replaceChildren(el("span", { class: "badge ok", text: "回答済み" }), ` ${o.my_answer}`, el("br"), el("span", { class: "muted", text: "締め切りまでは書き直せます" }));
      button.textContent = "書き直す";
    } else {
      status.replaceChildren();
      button.textContent = "回答する";
    }
    count.textContent = o.waiting_ai ? "締め切りました。集計しています…" : `回答済み ${o.submitted} / ${o.total}`;
  };
  return [
    header("回答タイム"),
    el("div", { class: "card" },
      S.me.alias ? el("p", { class: "small" }, "このラウンドのあなた: ", aliasChip(S.me.alias)) : null,
      el("p", { class: "odai", text: S.odai.text }),
      el("div", { class: "spread" }, timer, count),
    ),
    el("div", { class: "card" }, form, status),
    pastAnswers(),
  ];
}

function buildReveal() {
  const current = S.revealed[S.revealed.length - 1];
  const last = S.odai.number >= S.odai_per_round;
  const myKey = S.me.alias ? S.me.alias.key : null;
  return [
    header("回答発表"),
    el("div", { class: "card" }, el("p", { class: "odai", text: current.odai }), answersList(current.answers, myKey)),
    S.can_control
      ? el("button", { type: "button", class: "btn primary block", text: last ? "投票へ進む" : "次のお題へ", onclick: () => control("next") })
      : waitLeader(),
    S.revealed.length > 1 ? el("details", { class: "past" }, el("summary", { text: "このラウンドの前のお題" }),
      S.revealed.slice(0, -1).map((r) => el("div", {}, el("p", { class: "small muted", text: `お題 ${r.number}: ${r.odai}` }), answersList(r.answers, myKey)))) : null,
  ];
}

// ------------------------------------------------------------ 投票

function buildVoting() {
  selectedVote = (S.voting && S.voting.my_vote) || null;
  const myKey = S.me.alias ? S.me.alias.key : null;
  const options = S.aliases.filter((a) => a.key !== myKey).map((a) => {
    const lines = S.revealed.map((r) => {
      const answer = r.answers.find((x) => x.key === a.key);
      return el("li", { text: answer ? (answer.timed_out ? "（時間切れ）" : answer.text) : "" });
    });
    const button = el("button", { type: "button", class: "vote-option", dataset: { key: a.key } },
      aliasChip(a), el("ul", { class: "lines" }, lines));
    button.addEventListener("click", () => { selectedVote = a.key; refs.update(); });
    return button;
  });
  const submit = el("button", {
    type: "button", class: "btn primary block", text: "投票する",
    onclick: async () => {
      if (!selectedVote) { toast("投票先を選んでください"); return; }
      submit.disabled = true;
      if (await send("/api/vote", { alias: selectedVote })) toast("投票しました");
      submit.disabled = false;
    },
  });
  const status = el("p", { class: "muted small center" });
  const close = S.can_control ? el("button", { type: "button", class: "btn small", text: "投票を締め切る", onclick: () => { if (confirm("まだ投票していない人がいても締め切りますか？")) control("close"); } }) : null;
  refs.update = () => {
    for (const option of options) option.classList.toggle("selected", option.dataset.key === selectedVote);
    const v = S.voting;
    status.textContent = `投票済み ${v.voted} / ${v.total}` + (v.my_vote ? "（変更もできます）" : "");
    submit.textContent = v.my_vote ? "投票を変える" : "投票する";
  };
  return [
    header("投票タイム"),
    el("div", { class: "card" }, el("p", { class: "odai", text: S.vote_question }),
      el("p", { class: "muted small", text: `このラウンドのあなたは ${S.me.alias.emoji}${S.me.alias.alias}。回答を読み返して選んでください。` })),
    el("div", { class: "vote-list" }, options),
    el("div", { class: "card" }, submit, status, close ? el("p", { class: "center" }, close) : null),
  ];
}

// ------------------------------------------------------------ 結果

function buildResult() {
  const last = S.round >= S.rounds;
  return [
    header(`ラウンド ${S.round} の結果`),
    el("div", { class: "card" }, el("h2", { text: "正体はこちら" }), revealList(S.result, S)),
    reviewSection(S.review),
    el("div", { class: "card" }, el("h2", { text: "得点" }), rankingTable(S.ranking, S.me.id)),
    S.can_control
      ? el("button", { type: "button", class: "btn primary block", text: last ? "最終結果へ" : "次のラウンドへ", onclick: () => control("next") })
      : waitLeader(),
  ];
}

function buildFinal() {
  const mine = S.ranking.find((r) => r.id === S.me.id);
  return [
    el("div", { class: "card center" },
      el("p", { class: "phase-label", text: "最終結果" }),
      el("p", { class: "winner", text: `🏆 ${S.winners.join("・")}` }),
      mine ? el("p", { text: `あなたは ${mine.rank} 位（${mine.score} 点）` }) : null),
    el("div", { class: "card" }, el("h2", { text: "得点" }), rankingTable(S.ranking, S.me.id)),
    el("div", { class: "card" }, el("h2", { text: "最後のラウンドの正体" }), revealList(S.result, S)),
    reviewSection(S.review, { title: "全ラウンドの回答をふりかえる" }),
    el("p", { class: "center" }, el("a", { class: "btn", href: pageUrl("history"), text: "これまでの記録を見る" })),
    S.can_control ? el("button", { type: "button", class: "btn primary block", text: "同じメンバーでもう一度", onclick: () => control("lobby") }) : waitLeader("★の人が次のゲームを始めるのを待っています"),
  ];
}

// ------------------------------------------------------------ 得点・ルールのシート

function openSheet(mode) {
  sheetMode = mode;
  const inner = $("#sheetInner");
  const close = el("button", { type: "button", class: "btn small", text: "閉じる", onclick: closeSheet });
  if (mode === "score") {
    const rows = S.ranking || S.players.map((p) => ({ id: p.id, name: p.name, score: 0, rank: 1 }));
    inner.replaceChildren(
      el("div", { class: "spread" }, el("h2", { text: "得点" }), close),
      S.mode_label ? el("p", { class: "muted", text: `${S.mode_label} ／ ラウンド ${S.round || 0}/${S.game_settings.rounds}` }) : null,
      rankingTable(rows, S.me && S.me.id),
      S.can_control && S.phase !== "lobby"
        ? el("p", { class: "center" }, el("button", { type: "button", class: "btn small danger", text: "ゲームを中止する", onclick: () => { if (confirm("ゲームを中止してロビーに戻りますか？（ここまでの回答は記録に残ります）")) { closeSheet(); control("abort"); } } }))
        : null,
    );
  } else {
    inner.replaceChildren(el("div", { class: "spread" }, el("span"), close), rulesContent(S));
  }
  $("#sheet").hidden = false;
  $("#tabGame").classList.remove("active");
  $("#tabScore").classList.toggle("active", mode === "score");
  $("#tabRules").classList.toggle("active", mode === "rules");
}

function closeSheet() {
  sheetMode = null;
  $("#sheet").hidden = true;
  $("#tabGame").classList.add("active");
  $("#tabScore").classList.remove("active");
  $("#tabRules").classList.remove("active");
}

$("#tabGame").addEventListener("click", closeSheet);
$("#tabScore").addEventListener("click", () => S && openSheet("score"));
$("#tabRules").addEventListener("click", () => S && openSheet("rules"));
$("#sheet").addEventListener("click", (event) => { if (event.target.id === "sheet") closeSheet(); });

boot(() => {
  watchChanges(refresh);
  refresh();
});
