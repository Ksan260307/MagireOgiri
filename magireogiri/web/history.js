"use strict";

// 遊び終わったゲームの記録（お題・全員の回答・だれが AI だったか・投票・得点）を見返す。

const MODE_NAMES = { find_ai: "AI はだれだ？", find_human: "人間はだれだ？" };
const STATUS_NAMES = { finished: "最後まで遊んだ", aborted: "途中で中止" };
let hostToken = "";

async function showList() {
  history.replaceState(null, "", pageUrl("history"));
  const screen = $("#screen");
  screen.replaceChildren(el("p", { class: "muted", text: "読み込み中…" }));
  let games = [];
  let learning = null;
  try {
    [games, learning] = await Promise.all([api("/api/history").then((d) => d.games), api("/api/learning").catch(() => null)]);
  } catch (error) {
    screen.replaceChildren(el("p", { class: "notice bad", text: error.message }));
    return;
  }
  const parts = [];
  if (learning && learning.human_answers) {
    const s = learning.stats;
    const pct = (v) => `${Math.round(v * 100)}%`;
    parts.push(el("div", { class: "card" },
      el("h2", { text: "AI が学んでいる、この仲間の回答の傾向" }),
      el("p", { class: "small", text: `過去 ${learning.games} ゲーム・人間の回答 ${learning.human_answers} 件。平均 ${s.avg_length} 文字（中央値 ${s.median_length}）、「w」「笑」${pct(s.w_ratio)}、絵文字 ${pct(s.emoji_ratio)}、「！」${pct(s.exclaim_ratio)}、「。」で終わる ${pct(s.period_ratio)}。` }),
      el("p", { class: "small muted", text: `AI の回答のうち、見抜かれたもの ${learning.ai_caught} 件は「避ける例」、見抜かれなかったもの ${learning.ai_passed} 件は「参考にする例」として次のゲームで使います。` })));
  }
  if (!games.length) {
    parts.push(el("div", { class: "card" }, el("p", { class: "muted", text: "まだ記録はありません。遊び終わったゲームがここに並びます（遊んでいる最中のゲームは、だれが AI か分かってしまうので出ません）。" })));
  } else {
    parts.push(el("ul", { class: "history-list" }, games.map((g) => el("li", {},
      el("button", { type: "button", class: "card", onclick: () => showGame(g.id) },
        el("div", { class: "spread" }, el("strong", { text: fmtDate(g.started_at) }),
          el("span", { class: g.status === "finished" ? "badge ok" : "badge warn", text: STATUS_NAMES[g.status] || g.status })),
        el("div", { class: "small", text: `${MODE_NAMES[g.mode] || ""} ／ ${g.players.join("・")} ＋ AI ${g.ai_count} 人 ／ ${g.rounds} ラウンド・お題 ${g.odai_count} 問` }),
        g.winners.length ? el("div", { class: "small muted", text: `🏆 ${g.winners.join("・")}` }) : null)))));
  }
  screen.replaceChildren(...parts);
}

async function showGame(id) {
  history.replaceState(null, "", pageUrl("history", `?game=${encodeURIComponent(id)}`));
  const screen = $("#screen");
  screen.replaceChildren(el("p", { class: "muted", text: "読み込み中…" }));
  let log;
  try {
    log = await api(`/api/history/${encodeURIComponent(id)}`);
  } catch (error) {
    screen.replaceChildren(el("p", { class: "notice bad", text: error.message }), el("button", { type: "button", class: "btn", text: "一覧へ", onclick: showList }));
    return;
  }
  const people = Object.fromEntries(log.participants.map((p) => [p.id, p]));
  const nameOf = (pid) => (people[pid] ? people[pid].name : "?");
  const isAi = (pid) => people[pid] && people[pid].kind === "ai";
  const ranking = Object.entries(log.scores || {}).sort((a, b) => b[1] - a[1]);

  const rounds = (log.rounds || []).map((r) => el("div", { class: "card round-block" },
    el("h3", { text: `ラウンド ${r.number}` }),
    el("p", { class: "small muted", text: "仮名: " + Object.entries(r.aliases).map(([pid, alias]) => `${alias}＝${nameOf(pid)}${isAi(pid) && !/^AI/.test(nameOf(pid)) ? "(AI)" : ""}`).join("、") }),
    r.odai.map((o, i) => el("div", {},
      el("p", { class: "odai", text: `お題 ${i + 1}: ${o.text}` }),
      o.ai_note === "fallback" ? el("p", { class: "notice warn small", text: "この回は Claude に頼めず、AI は予備の回答を使いました" }) : null,
      el("ul", { class: "log-answers" }, o.answers.map((a) => el("li", { class: isAi(a.participant) ? "is-ai" : null },
        el("span", {}, `${r.aliases[a.participant] || ""} `, el("strong", { text: nameOf(a.participant) }), isAi(a.participant) ? " " : "", isAi(a.participant) ? el("span", { class: "badge ai", text: "AI" }) : null),
        el("span", {}, a.timed_out ? el("span", { class: "muted", text: "（時間切れ）" }) : a.text, el("span", { class: "muted small", text: `  ${a.seconds} 秒` }))))),
    )),
    r.votes && r.votes.length ? el("div", {},
      el("h3", { text: "投票" }),
      el("ul", {}, r.votes.map((v) => el("li", { text: `${nameOf(v.voter)} → ${r.aliases[v.target] || ""} ${nameOf(v.target)}${isAi(v.target) ? "（AI）" : ""}` }))),
      r.points ? el("p", { class: "small", text: "このラウンドの得点: " + Object.entries(r.points).map(([pid, pt]) => `${nameOf(pid)} +${pt}`).join("、") }) : null,
    ) : el("p", { class: "muted small", text: "（投票の前に終わりました）" }),
  ));

  const ais = log.participants.filter((p) => p.kind === "ai");
  screen.replaceChildren(
    el("p", {}, el("button", { type: "button", class: "btn small", text: "← 一覧へ", onclick: showList })),
    el("div", { class: "card" },
      el("h2", { text: `${fmtDate(log.started_at)} のゲーム` }),
      el("p", { class: "small", text: `${MODE_NAMES[log.mode] || ""} ／ ${STATUS_NAMES[log.status] || log.status} ／ ${log.settings.rounds} ラウンド × お題 ${log.settings.odai_per_round} 問 ／ モデル ${log.settings.model}${log.settings.theme ? " ／ テーマ: " + log.settings.theme : ""}` }),
      el("p", { class: "small muted", text: `お題: ${log.odai_source === "claude" ? "Claude が作成" : "用意してあるお題"} ／ AI: ` + ais.map((a) => `${a.name}（${a.persona}）`).join("、") }),
      ranking.length ? rankingTable(ranking.map(([pid, score], i) => ({ id: pid, name: nameOf(pid), score, rank: ranking.findIndex((x) => x[1] === score) + 1 }))) : null,
      log.winners && log.winners.length ? el("p", { class: "winner", text: `🏆 ${log.winners.map(nameOf).join("・")}` }) : null,
    ),
    ...rounds,
    hostToken ? el("p", { class: "center" }, el("button", {
      type: "button", class: "btn small danger", text: "この記録を消す",
      onclick: async () => {
        if (!confirm("この記録を消しますか？（元に戻せません。AI の学習にも使われなくなります）")) return;
        try {
          await api(`/api/history/${encodeURIComponent(id)}/delete`, { body: {}, headers: { "X-Host-Token": hostToken } });
          toast("消しました");
          showList();
        } catch (error) { toast(error.message); }
      },
    })) : null,
  );
}

async function init() {
  try {
    const session = await api("/api/host/session");
    hostToken = session.token;
    $("#back").href = pageUrl("host");
  } catch {
    hostToken = "";
  }
  const game = new URLSearchParams(location.search).get("game");
  if (game) showGame(game); else showList();
}

boot(init);
