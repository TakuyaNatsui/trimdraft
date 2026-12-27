"use strict";
// Web版だけで使う。app.jsの要求を、サーバーの代わりに、ブラウザの中で動くPythonに渡す。

(() => {
  // PostScript名と、Python側（files/fonts.py）が探すファイル名
  const FONTS = {
    "SegoeUI": "segoeui.ttf", "YuGothicUI-Regular": "YuGothM.ttc", "Meiryo": "meiryo.ttc",
    "SegoeUISymbol": "seguisym.ttf", "MS-PGothic": "msgothic.ttc",
  };
  const worker = new Worker("worker.js");
  const waiting = new Map();
  let last = 0;

  const cover = document.createElement("div");
  cover.className = "loading";
  cover.setAttribute("role", "status");
  cover.textContent = "準備しています。初めて開くときは、少し時間がかかります…";
  document.body.append(cover);

  function fail(reason) {
    console.error(reason);
    cover.textContent = "準備できませんでした。インターネットの接続を確かめて、ページを読み込み直してください。";
    document.body.append(cover);
    for (const {reject} of waiting.values()) reject(new Error(reason));
    waiting.clear();
  }

  worker.onmessage = ({data}) => {
    if (data.ready) return cover.remove();
    if (data.failed) return fail(data.failed);
    const {resolve, reject} = waiting.get(data.id) ?? {};
    waiting.delete(data.id);
    if (data.error) reject?.(new Error(data.error));
    else resolve?.(data);
  };
  worker.onerror = (e) => fail(e.message);

  function send(message, body) {
    return new Promise((resolve, reject) => {
      const id = ++last;
      waiting.set(id, {resolve, reject});
      worker.postMessage({id, body, ...message}, [body]);
    });
  }

  // 文字の形を書き出すために、このPCのフォントを読む。使う人の許可が要り、ChromeとEdgeだけで使える
  async function loadFonts() {
    if (!window.queryLocalFonts) return false;
    const found = await queryLocalFonts({postscriptNames: Object.keys(FONTS)});
    for (const font of found) {
      await send({font: FONTS[font.postscriptName]}, await (await font.blob()).arrayBuffer());
    }
    return found.length > 0;
  }

  async function request(path, {method = "GET", body = ""} = {}) {
    const ask = async () => send({method, path}, await new Response(body).arrayBuffer());
    let reply = await ask();
    if (reply.status === 400 && JSON.parse(new TextDecoder().decode(reply.body)).fonts) {
      if (await loadFonts().catch(() => false)) reply = await ask();
      else {
        const error = "文字の入った図をこの形式で書き出すには、ChromeかEdgeで、フォントの利用を許可してください";
        return Response.json({error}, {status: 400});
      }
    }
    return new Response(reply.body, {status: reply.status, headers: {"Content-Type": reply.type}});
  }

  window.trimdraft = {request, lost: "処理を続けられませんでした。ページを読み込み直してください。"};
  document.querySelector('[data-export="emf"]').hidden = false;
  document.querySelector("#export-panel p").textContent =
    "PowerPointやWordには、EMFで書き出したファイルを「挿入」→「画像」で入れます。";
  const duplicate = document.getElementById("duplicate");
  duplicate.title = duplicate.title.replace("。PowerPointなどにも貼り付けられます", "");
})();
