"use strict";
// 画面を止めないように、別スレッドでPythonを動かして、web.jsからの要求に答える。

const PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.29.5/full/";
importScripts(`${PYODIDE}pyodide.js`);

const START = `
import os, sys
sys.path.insert(0, "/app")
os.environ["WINDIR"] = "/windows"  # 使う人が許可したフォントを、ここに置く
os.makedirs("/windows/Fonts")

from pyodide.ffi import to_js
from trimdraft.files.fonts import fonts
from trimdraft.service import Service

service = Service(log="ブラウザの開発者ツール")

def request(method, path, body):
    return to_js(service.request(method, path, body.to_bytes()))

def add_font(name, data):
    with open(f"/windows/Fonts/{name}", "wb") as f:
        f.write(data.to_bytes())
    fonts.cache_clear()
`;

async function start() {
  const archive = fetch("trimdraft.zip").then((res) => {
    if (!res.ok) throw new Error(`trimdraft.zip: ${res.status}`);
    return res.arrayBuffer();
  });
  const [python, source] = await Promise.all([loadPyodide({indexURL: PYODIDE}), archive]);
  python.unpackArchive(source, "zip", {extractDir: "/app"});
  python.runPython(START);
  return {request: python.globals.get("request"), addFont: python.globals.get("add_font")};
}

const ready = start();
ready.then(() => postMessage({ready: true}), (e) => postMessage({failed: String(e)}));

onmessage = async ({data: {id, method, path, body, font}}) => {
  try {
    const {request, addFont} = await ready;
    if (font) {
      addFont(font, new Uint8Array(body));
      postMessage({id});
    } else {
      const [status, type, reply] = request(method, path, new Uint8Array(body));
      postMessage({id, status, type, body: reply}, [reply.buffer]);
    }
  } catch (e) {
    postMessage({id, error: String(e)});
  }
};
