"use strict";

// GitHub Pages に置いたときだけ読み込む（tools/build_pages.py が差し込む）。
// 画面は Pages から、ゲームの中身は家の中のサーバーから取る。サーバーの場所は URL の #server=192.168.1.5:8780。
// # の後ろはブラウザの中だけで使われ、GitHub には送られない。

(() => {
  const REPO = "https://github.com/Ksan260307/MagireOgiri";
  const page = document.body.className;
  const FILES = { player: "./", host: "host.html", history: "history.html" };

  // 家の中のアドレスだけ許す（にせの QR で、知らないサーバーへ名前や回答を送らせない）
  function parseServer(text) {
    const match = /^(localhost|(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3}))(?::(\d{1,5}))?$/.exec(text.trim().replace(/^.*#server=/, "").replace(/^http:\/\//, "").replace(/\/.*$/, ""));
    if (!match) return null;
    const port = Number(match[6] || 8780);
    if (port < 1 || port > 65535) return null;
    if (match[1] !== "localhost") {
      const [a, b, c, d] = match.slice(2, 6).map(Number);
      if ([a, b, c, d].some((n) => n > 255)) return null;
      if (!(a === 10 || a === 127 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168))) return null;
    }
    return `${match[1]}:${port}`;
  }

  const given = new URLSearchParams(location.hash.slice(1)).get("server");
  const server = given ? parseServer(given) : page === "player" ? null : "localhost:8780";

  if (server) serverBase = `http://${server}`;
  pageUrl = (name, query = "") => FILES[name] + query + (server ? `#server=${server}` : "");
  for (const link of document.querySelectorAll("a[data-page]")) link.href = pageUrl(link.dataset.page);
  addEventListener("hashchange", () => location.reload());

  const show = (...cards) => $("#screen").replaceChildren(...cards);
  const isLocal = () => /^(localhost|127\.)/.test(server);

  function startGuide() {
    return el("div", { class: "card" },
      el("h2", { text: "サーバーの起動" }),
      el("p", { text: "お題と AI の回答は、PC で動かすサーバーが Claude Code で作ります。遊ぶ前に PC で起動してください。" }),
      el("ol", {},
        el("li", {}, el("a", { href: REPO, target: "_blank", rel: "noopener", text: "GitHub" }), " からダウンロードする（Python 3.10 以上と、ログイン済みの Claude Code が必要）"),
        el("li", { text: "start.bat をダブルクリックする（または python run.py）" }),
        el("li", { text: "親画面の QR コードを、同じ Wi-Fi のスマホで読み取る" })));
  }

  function entrance() {
    const tabs = $("nav.tabs");
    if (tabs) tabs.hidden = true;
    const input = el("input", { type: "text", name: "server", placeholder: "例: 192.168.1.5:8780", autocomplete: "off", autocapitalize: "off", spellcheck: "false" });
    show(
      el("div", { class: "card" },
        el("h2", { text: "AI がまぎれこむ大喜利" }),
        el("p", { text: "みんなの回答に、こっそり AI の回答がまざります。だれが AI かを当てるパーティーゲームです。" }),
        given ? el("p", { class: "notice bad small", text: "URL のサーバーの場所が正しくありません。家の中のアドレス（192.168.… など）だけ使えます。" }) : null),
      el("form", { class: "card", onsubmit: (event) => {
        event.preventDefault();
        const next = parseServer(input.value);
        if (next) location.hash = `server=${next}`; else toast("192.168.1.5:8780 のような、家の中のアドレスを入れてください");
      } },
        el("h2", { text: "スマホで参加する" }),
        el("p", { class: "small", text: "親画面の QR コードを読み取ってください。読み取れないときは、親画面に出ているアドレスを入れます。" }),
        el("label", { class: "field" }, el("span", { text: "サーバーの場所" }), input),
        el("button", { type: "submit", class: "btn primary block", text: "参加する" })),
      el("div", { class: "card" },
        el("h2", { text: "この PC で親画面を開く" }),
        el("p", { class: "small", text: "この PC でサーバーを起動したあとに押してください。" }),
        el("a", { class: "btn block", href: "host.html", text: "親画面を開く" })),
      startGuide());
  }

  function help(start) {
    const path = { player: "/", host: "/host", history: "/history" }[page];
    show(...[
      el("div", { class: "card" },
        el("h2", { text: "サーバーにつながりません" }),
        el("p", { text: isLocal() ? "この PC でサーバーが起動しているか確かめてください。" : "サーバーが起動していて、同じ Wi-Fi につながっているか確かめてください。" }),
        el("p", { class: "small muted", text: "iPhone の Safari など、このページから家の中のサーバーにつなげないブラウザもあります。また、「ローカル ネットワークへのアクセス」を許可しなかったときもつながりません。そのときは下のボタンで、サーバーの画面を直接開いてください（同じように遊べます）。" }),
        el("a", { class: "btn primary block", href: serverBase + path, text: "サーバーの画面を直接開く" }),
        el("p", { class: "center" }, el("button", { type: "button", class: "btn small", text: "もう一度つなぐ", onclick: () => connect(start) }))),
      isLocal() ? startGuide() : null,
    ].filter(Boolean));
  }

  async function connect(start) {
    show(el("div", { class: "card center" },
      el("p", { text: `サーバー（${server}）につないでいます…` }),
      el("p", { class: "muted small", text: "ローカル ネットワークへのアクセスを聞かれたら、「許可」を押してください。" })));
    let info = null;
    try { info = await api("/api/info"); } catch { info = null; }
    if (!info || info.app !== "まぎれ大喜利") { help(start); return; }
    $("#screen").replaceChildren();
    start();
  }

  boot = (start) => {
    if (window.top !== window.self) return; // ほかのサイトに埋めこまれたら動かさない
    if (server) connect(start); else entrance();
  };
})();
