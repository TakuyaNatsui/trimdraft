"use strict";
// 画面側の役割は、描画・入力の送信・表示範囲の拡大縮小だけ。
// 図形の計算や操作の判断は、すべてPython側（trimdraft/editor）で行う。

const $ = (id) => document.getElementById(id);
const canvas = $("canvas");
const ctx = canvas.getContext("2d");

const COLOR = {
  select: "#1769d2", snap: "#d9480f", erase: "#e5484d", adjust: "#ffd43b",
  desk: "#e3e7eb", paperEdge: "#aeb8c2",
  halo: "rgb(23 105 210 / 45%)", hover: "rgb(23 105 210 / 28%)", area: "rgb(23 105 210 / 11%)",
  minor: "#eff2f5", major: "#dde3e9", axis: "#b4bec8",
};
const SNAP_NAMES = {
  port: "端子", end: "端点", int: "交点", center: "中心", mid: "中点", quad: "四半円点", on: "線の上",
};
const DEFAULT_AREA = [0, 0, 297, 210]; // 図形がないときに表示する範囲（A4横）

// 表示範囲。left/topはキャンバス左上の図面座標、scaleは1mmあたりのpx
const view = {left: 0, top: 210, scale: 3};
let state = null;
let scene = {shapes: [], dots: [], bounds: null, sheet: null};
let mouse = null; // 最後のマウス位置と修飾キー {sx, sy, shift, ctrl}

const toScreen = (x, y) => [(x - view.left) * view.scale, (view.top - y) * view.scale];

// Web版では、ブラウザの中で動くPythonに送る（webapp/web.js）
const backend = window.trimdraft ?? {
  request: (url, options) => fetch(url, options),
  lost: "サーバーに接続できません。trimdraftが起動しているか確認してください。",
};

// --- サーバーとの通信 ---------------------------------------------------
// 操作の順序を守るため1件ずつ送る。送信待ちのマウス移動は最新の1件だけ残す。

const queue = [];
let sending = false;
let busy = 0; // 送信中か送信待ちの、マウス移動以外の操作の数

function post(event) {
  const last = queue.at(-1);
  if (event.type === "move" && last?.event?.type === "move") {
    last.event = event;
    return last.promise;
  }
  return enqueue({event});
}

function enqueue(item) {
  item.promise = new Promise((resolve) => { item.resolve = resolve; });
  if (item.event?.type !== "move") busy++;
  queue.push(item);
  if (!sending) drain();
  return item.promise;
}

async function drain() {
  sending = true;
  while (queue.length) {
    const item = queue.shift();
    const ok = await send(item);
    if (item.event?.type !== "move") busy--;
    item.resolve(ok);
    if (!busy && typed) enterTyped();
  }
  sending = false;
}

// 成功したらtrueを返す。itemは {event} または {file: ファイル, dxf: DXFならtrue}
async function send(item) {
  const [url, body] = item.file
    ? [item.dxf ? "/api/import" : "/api/document", item.file]
    : ["/api/event", JSON.stringify({rev: state?.rev, event: item.event})];
  try {
    const res = await backend.request(url, {method: "POST", body});
    const data = await res.json();
    if (!res.ok) {
      toast(data.error);
      if (state) updateUi(); // 受け付けられなかった入力欄の値を戻す
      return false;
    }
    apply(data);
    return true;
  } catch (e) {
    console.error(e);
    toast(backend.lost);
    return false;
  }
}

function apply(data) {
  state = data;
  if (data.scene) scene = data.scene;
  if (data.message) toast(data.message);
  updateUi();
  requestDraw();
}

let toastTimer;
function toast(text) {
  $("toast").textContent = text;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("toast").textContent = ""; }, Math.max(5000, text.length * 150));
}

// --- 画面部品 -----------------------------------------------------------

function updateUi() {
  let found = false;
  for (const b of document.querySelectorAll(".tools [data-tool]")) {
    const pressed = b.dataset.tool === state.tool;
    b.setAttribute("aria-pressed", pressed);
    found ||= pressed;
  }
  const placing = state.tool === "symbol";
  $("symbols").setAttribute("aria-pressed", placing);
  $("shapes").setAttribute("aria-pressed", !found && !placing); // 一覧にしかないツールを使っている
  $("undo").disabled = !state.canUndo;
  $("redo").disabled = !state.canRedo;
  for (const id of ["duplicate", "delete", "split", "join", "explode"]) $(id).disabled = !state.selection.length;
  for (const b of document.querySelectorAll("[data-combine]")) b.disabled = state.selection.length < 2;
  for (const b of document.querySelectorAll("[data-turn]")) b.disabled = !state.canTurn;
  for (const b of document.querySelectorAll("[data-order]")) b.disabled = !state.selection.length;
  $("align").disabled = state.selection.length < 2;
  $("group").disabled = !state.canGroup;
  $("ungroup").disabled = !state.canUngroup;
  updateStyle();
  updateFields();
  updateWriting();
  updateSheet();
  $("grid-size").value = String(state.gridSize);
  $("grid-snap").checked = state.gridSnap;
  $("object-snap").checked = state.objectSnap;
  if (document.activeElement !== $("join-gap")) $("join-gap").value = state.joinGap;
  $("info").textContent = state.info;
  $("hint").textContent = $("hint").title = state.hint;
  updatePosition();
  updateTitle();
  updateCursor();
}

function updateStyle() {
  const {style} = state;
  showColor($("stroke"), style.stroke, state.canStroke);
  showColor($("fill"), style.fill, state.canFill);
  showOption($("line-width"), style.width, state.canStroke);
  showOption($("line-dash"), style.dash, state.canStroke);
  showOption($("line-start"), style.start, state.canArrow);
  showOption($("line-end"), style.end, state.canArrow);
  showOption($("hatch"), style.hatch, state.canHatch);
}

function showColor(button, color, enabled) {
  const swatch = button.firstElementChild;
  swatch.className = `swatch ${color === "none" ? "none" : color ? "" : "mixed"}`;
  swatch.style.background = color && color !== "none" ? color : "";
  button.disabled = !enabled;
}

// 選んだ図形で値がそろっていなければ、空欄にする
function showOption(select, value, enabled) {
  if (value !== null && ![...select.options].some((o) => o.value === String(value))) {
    select.add(new Option(`${value} mm`, value));
  }
  select.value = value === null ? "" : String(value);
  select.disabled = !enabled;
}

function updatePosition() {
  const snap = state?.overlay.snap;
  let p = snap;
  if (!p && mouse) p = [view.left + mouse.sx / view.scale, view.top - mouse.sy / view.scale];
  $("position").textContent = p ? `X ${p[0].toFixed(2)}  Y ${p[1].toFixed(2)} mm` : "";
  $("zoom").textContent = `${view.scale.toFixed(2)} px/mm`;
}

function updateTitle() {
  document.title = `${state?.dirty ? "* " : ""}${fileName} - trimdraft`;
}

function updateCursor() {
  canvas.style.cursor = pan ? "grabbing" : spaceDown ? "grab"
    : state?.tool === "text" ? "text" : state?.tool !== "select" ? "crosshair" : state.hover ? "move" : "default";
}

const selectTool = (name, item) => post({type: "tool", name, item});

// マウスで押したボタンにフォーカスを残すと、スペースキーでの表示移動ができなくなる
function onClick(id, action) {
  $(id).addEventListener("click", (e) => {
    if (e.detail) canvas.focus();
    action();
  });
}

for (const b of document.querySelectorAll("[data-tool]")) {
  b.addEventListener("click", (e) => {
    if (e.detail) canvas.focus();
    selectTool(b.dataset.tool);
  });
}
for (const b of document.querySelectorAll("[data-combine]")) {
  b.addEventListener("click", (e) => {
    if (e.detail) canvas.focus();
    post({type: "combine", operation: b.dataset.combine});
  });
}
for (const b of document.querySelectorAll("[data-turn], [data-order]")) {
  b.addEventListener("click", (e) => {
    if (e.detail) canvas.focus();
    post(b.dataset.turn ? {type: "transform", turn: b.dataset.turn} : {type: "order", to: b.dataset.order});
  });
}
onClick("undo", () => post({type: "undo"}));
onClick("redo", () => post({type: "redo"}));
onClick("duplicate", () => post({type: "duplicate"}));
onClick("delete", () => post({type: "delete"}));
onClick("split", () => post({type: "split"}));
onClick("join", () => post({type: "join"}));
onClick("explode", () => post({type: "explode"}));
onClick("group", () => post({type: "group"}));
onClick("ungroup", () => post({type: "ungroup"}));
onClick("fit", () => fit());
onClick("new", newFile);
onClick("open", openFile);
onClick("save", () => saveFile(false));
onClick("save-as", () => saveFile(true));
onClick("print", printDrawing);
$("export").addEventListener("click", () => openPopover($("export-panel"), $("export")));
$("export-panel").addEventListener("click", (e) => {
  const format = e.target.closest("button")?.dataset.export;
  if (!format) return;
  $("export-panel").hidePopover();
  canvas.focus();
  exportFile(format);
});

const settings = {
  "grid-size": (el) => ({gridSize: Number(el.value)}),
  "grid-snap": (el) => ({gridSnap: el.checked}),
  "object-snap": (el) => ({objectSnap: el.checked}),
  "join-gap": (el) => ({joinGap: el.valueAsNumber}),
};
for (const [id, read] of Object.entries(settings)) {
  $(id).addEventListener("change", (e) => {
    canvas.focus();
    post({type: "settings", ...read(e.target)});
  });
}

// --- 数値などの入力欄 -----------------------------------------------------
// 作図中は入力した値がすぐ予告表示に反映され（fieldsLive）、それ以外では確定したときに反映される。

let typed = ""; // 前の操作の結果を待っている間に押された数字。欄が出たら入れる
const shown = (value) => typeof value === "number" ? Number(value.toFixed(3)) : value ?? "";
const fieldInputs = () => [...$("fields").querySelectorAll("input")];

function updateFields() {
  const {fields} = state, panel = $("fields");
  const key = JSON.stringify([state.tool, state.item, state.selection, fields.map((f) => f.label)]);
  if (panel.dataset.key !== key) {
    if (panel.contains(document.activeElement)) canvas.focus();
    panel.dataset.key = key;
    panel.replaceChildren(...fields.map(createField));
  }
  panel.hidden = !fields.length;
  fieldInputs().forEach((input, i) => {
    const {value, locked} = fields[i];
    input.classList.toggle("locked", locked && state.fieldsLive);
    if (document.activeElement === input) return; // 入力している途中の値は変えない
    input.value = shown(value);
  });
}

function createField({label, unit, value}, index) {
  const row = document.createElement("label"), input = document.createElement("input");
  input.type = typeof value === "string" ? "text" : "number";
  input.step = "any";
  if (input.type === "text") {
    input.maxLength = 100;
    if (label === "文字") input.title = "<> は測った値に置き換わります。例: 4×<>、<>±0.1";
  }
  const read = () => input.type === "text" ? input.value : input.value === "" ? null : input.valueAsNumber;
  const submit = () => post({type: "field", index, value: read()});
  input.addEventListener("focus", () => input.select());
  input.addEventListener("input", () => {
    if (state.fieldsLive && input.validity.valid) submit();
  });
  input.addEventListener("change", () => {
    if (state.fieldsLive) return;
    submit();
    if (mouse) post(pointer("move")); // 予告表示に反映する
  });
  input.addEventListener("keydown", (e) => {
    if (e.isComposing) return; // 日本語の変換を確定するEnter
    const live = state.fieldsLive;
    if (e.key === "Tab") {
      const all = fieldInputs(), step = e.shiftKey ? all.length - 1 : 1;
      e.preventDefault();
      all[(index + step) % all.length].focus();
    } else if (e.key === "Enter") {
      canvas.focus(); // 作図中でなければ、ここでchangeが起きて値が送られる
      if (live) {
        post({type: "confirm"});
        if (mouse) post(pointer("move"));
      }
    } else if (e.key === "Escape") {
      if (live) post({type: "field", index, value: null});
      else input.value = shown(state.fields[index]?.value);
      canvas.focus();
    }
  });
  row.append(label, input, unit);
  return row;
}

// 待っている間に押された数字を、出てきた入力欄に入れる
function enterTyped() {
  const [text, confirmed] = [typed.trimEnd(), typed.endsWith("\n")];
  typed = "";
  const input = fieldInputs()[0];
  if (!input || input.type !== "number") return;
  input.focus();
  input.value = text;
  input.dispatchEvent(new Event("input"));
  if (!state.fieldsLive) input.dispatchEvent(new Event("change"));
  if (confirmed) input.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter"}));
}

// キャンバスで数字を押したら、入力欄に入れる。処理したらtrueを返す
function typeNumber(e) {
  if (typed && e.key === "Enter") {
    typed += "\n";
  } else if (!/^[0-9.]$/.test(e.key)) {
    return false;
  } else if (busy) {
    typed += e.key;
  } else {
    const input = fieldInputs()[0];
    if (input?.type !== "number") return false;
    input.focus(); // 押した数字は、そのまま入力欄に入る
    return true;
  }
  e.preventDefault();
  return true;
}

// --- 図面に書く文字の入力 ---------------------------------------------------
// 文字を書く位置に入力欄を重ねる。確定や取り消しの結果は、state.editingで届く。

const writing = $("writing");
let writingAt = ""; // 入力欄を出している文字。出していなければ空
let submitted = false; // 内容を送って、結果を待っているか

function updateWriting() {
  const {editing} = state, key = editing ? JSON.stringify([editing.id, editing.at]) : "";
  submitted = false;
  if (key === writingAt) return;
  writingAt = key;
  if (!editing) {
    const focused = document.activeElement === writing;
    writing.hidden = true;
    if (focused) canvas.focus();
    return;
  }
  writing.hidden = false;
  writing.value = editing.content;
  writing.style.color = editing.color;
  writing.style.textAlign = editing.align;
  placeWriting();
  writing.focus();
  writing.select();
}

// 図面に描いたときと同じ位置と大きさにする。小さすぎて読めない場合は、大きくする
function placeWriting() {
  if (!state?.editing) return;
  const {at, height, align} = state.editing;
  const size = Math.max(12, height * view.scale / 0.72), line = size * 0.72 * 1.8;
  const lines = writing.value.split("\n");
  ctx.font = `${size}px "Segoe UI", "Yu Gothic UI", Meiryo, sans-serif`;
  const w = Math.max(size * 2, ...lines.map((s) => ctx.measureText(s).width + size * 0.6)) + 12;
  const h = line * lines.length + 4, [x, y] = toScreen(...at);
  Object.assign(writing.style, {
    fontSize: `${size}px`, lineHeight: `${line}px`, width: `${w}px`, height: `${h}px`,
    left: `${align === "center" ? x - w / 2 : align === "right" ? x - w + 6 : x - 6}px`, top: `${y - h / 2}px`,
  });
}

function submitWriting() {
  if (!writingAt || submitted) return;
  submitted = true;
  post({type: "text", content: writing.value});
}

writing.addEventListener("input", placeWriting);
writing.addEventListener("blur", () => {
  if (document.activeElement !== writing) submitWriting(); // ウィンドウを切り替えただけなら続ける
});
writing.addEventListener("keydown", (e) => {
  if (e.isComposing) return; // 日本語の変換を確定するEnter
  if (e.key === "Escape" || e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    submitWriting();
  } else if ((e.ctrlKey || e.metaKey) && e.code === "KeyS") {
    e.preventDefault();
    submitWriting();
    saveFile(e.shiftKey);
  }
});

// --- 用紙 ---------------------------------------------------------------

const sheetInputs = [...$("sheet-panel").elements].filter((el) => el.name);

function updateSheet() {
  const {sheet} = scene;
  if (!sheet) return;
  $("sheet-name").textContent = sheet.size === "none" ? `なし ${sheet.scale}`
    : `${sheet.size}${sheet.landscape ? "横" : "縦"} ${sheet.scale}`;
  const scales = $("sheet-panel").elements.scale;
  if (!scales.length) for (const s of state.scales) scales.add(new Option(s, s));
  for (const el of sheetInputs) {
    if (document.activeElement !== el || el.matches("select")) el.value = String(sheet[el.name]);
  }
}

for (const el of sheetInputs) {
  el.addEventListener("change", async () => {
    const value = el.name === "landscape" ? el.value === "true" : el.value;
    if (await post({type: "sheet", [el.name]: value}) && el.matches("select")) fit();
  });
}
$("sheet-panel").addEventListener("submit", (e) => {
  e.preventDefault();
  $("sheet-panel").hidePopover();
});
$("center-sheet").addEventListener("click", async () => {
  if (await post({type: "sheet", center: true})) fit();
});
$("sheet").addEventListener("click", () => openPopover($("sheet-panel"), $("sheet")));

// --- 図形の一覧と書式 -----------------------------------------------------

// ボタンの下に開く。画面からはみ出す場合は内側に寄せる
function openPopover(popover, button) {
  popover.showPopover();
  const at = button.getBoundingClientRect();
  const beside = Boolean(button.closest(".tools"));
  const x = beside ? at.right + 8 : at.left, y = beside ? at.top : at.bottom + 4;
  popover.style.left = `${Math.max(8, Math.min(x, innerWidth - popover.offsetWidth - 8))}px`;
  popover.style.top = `${Math.max(8, Math.min(y, innerHeight - popover.offsetHeight - 8))}px`;
}

async function buildGalleries() {
  const {shapes, symbols} = await (await backend.request("/api/gallery")).json();
  buildGallery($("gallery"), shapes);
  buildGallery($("symbol-gallery"), symbols);
}

function buildGallery(panel, groups) {
  for (const {title, items} of groups) {
    const heading = document.createElement("h2");
    heading.textContent = title;
    const grid = document.createElement("div");
    for (const {label, tool, item, face, lines, solid = "", letter = "", letter_x = 14} of items) {
      const b = document.createElement("button");
      b.type = "button";
      b.title = label;
      b.setAttribute("aria-label", label);
      b.innerHTML = `<svg viewBox="0 0 28 28"><path class="area" fill-rule="evenodd" d="${face}"/><path d="${lines}"/><path class="solid" d="${solid}"/><text x="${letter_x}" y="17">${letter}</text></svg>`;
      b.addEventListener("click", () => {
        panel.hidePopover();
        canvas.focus();
        selectTool(tool, item);
      });
      grid.append(b);
    }
    panel.append(heading, grid);
  }
}

$("shapes").addEventListener("click", () => openPopover($("gallery"), $("shapes")));
$("symbols").addEventListener("click", () => openPopover($("symbol-gallery"), $("symbols")));
$("align").addEventListener("click", () => openPopover($("align-panel"), $("align")));
for (const b of document.querySelectorAll("#align-panel button")) {
  b.addEventListener("click", () => {
    const {align, distribute} = b.dataset;
    $("align-panel").hidePopover();
    canvas.focus();
    post(align ? {type: "align", to: align} : {type: "distribute", axis: distribute});
  });
}

for (const w of [0.13, 0.18, 0.25, 0.35, 0.5, 0.7, 1, 1.4, 2, 3, 5]) $("line-width").add(new Option(`${w} mm`, w));
const styleInputs = {
  "line-width": "width", "line-dash": "dash", "line-start": "start", "line-end": "end", "hatch": "hatch",
};
for (const [id, key] of Object.entries(styleInputs)) {
  $(id).addEventListener("change", (e) => {
    canvas.focus();
    changeStyle(key, key === "width" ? Number(e.target.value) : e.target.value);
  });
}

function changeStyle(key, value) {
  post({type: "style", [key]: value});
  if (mouse) post(pointer("move")); // 予告表示に反映する
}

// 各列の先頭が基本の色で、下へ順に薄く、最後だけ濃くする
const BASE_COLORS = [
  ["灰", "#5f6b76"], ["茶", "#8a4b1c"], ["赤", "#d92b2b"], ["橙", "#ed7d14"], ["黄", "#f5c400"],
  ["緑", "#2f9e44"], ["水色", "#1098ad"], ["青", "#1769d2"], ["紫", "#7c3aed"],
];
const SHADES = [["", 0], ["（やや薄い）", 0.4], ["（薄い）", 0.68], ["（ごく薄い）", 0.86], ["（濃い）", -0.35]];
const GRAYS = [["黒", "#000000"], ["濃い灰", "#595959"], ["灰", "#a6a6a6"], ["薄い灰", "#d9d9d9"], ["白", "#ffffff"]];
let paletteTarget = "stroke"; // 色を選ぶ対象。strokeかfill

// kが正なら白、負なら黒に近づける
function shade(color, k) {
  const mix = (v) => Math.round(k > 0 ? v + (255 - v) * k : v * (1 + k)).toString(16).padStart(2, "0");
  return `#${[1, 3, 5].map((i) => mix(parseInt(color.slice(i, i + 2), 16))).join("")}`;
}

SHADES.forEach(([suffix, k], row) => {
  const colors = [GRAYS[row], ...BASE_COLORS.map(([name, c]) => [name + suffix, shade(c, k)])];
  for (const [name, color] of colors) {
    const b = document.createElement("button");
    b.type = "button";
    b.title = name;
    b.setAttribute("aria-label", name);
    b.dataset.color = color;
    b.style.background = color;
    document.querySelector("#palette .colors").append(b);
  }
});

function chooseColor(color) {
  $("palette").hidePopover();
  canvas.focus();
  changeStyle(paletteTarget, color);
}
for (const b of document.querySelectorAll("#palette [data-color]")) {
  b.addEventListener("click", () => chooseColor(b.dataset.color));
}
$("custom-color").addEventListener("change", (e) => chooseColor(e.target.value));

for (const id of ["stroke", "fill"]) {
  $(id).addEventListener("click", () => {
    paletteTarget = id;
    const color = state.style[id];
    for (const b of document.querySelectorAll("#palette [data-color]")) {
      b.setAttribute("aria-pressed", b.dataset.color === color);
    }
    if (color && color !== "none") $("custom-color").value = color;
    openPopover($("palette"), $(id));
  });
}

// --- 表示範囲 -----------------------------------------------------------

function fit() {
  const [x0, y0, x1, y1] = scene.bounds ?? DEFAULT_AREA;
  const w = canvas.clientWidth, h = canvas.clientHeight, margin = 40;
  const scale = Math.min((w - margin * 2) / (x1 - x0 || 1), (h - margin * 2) / (y1 - y0 || 1));
  view.scale = Math.min(Math.max(scale, 0.02), 40);
  view.left = (x0 + x1) / 2 - w / 2 / view.scale;
  view.top = (y0 + y1) / 2 + h / 2 / view.scale;
  viewChanged();
}

function viewChanged() {
  requestDraw();
  updatePosition();
  if (mouse) post(pointer("move"));
}

new ResizeObserver(() => {
  canvas.width = Math.round(canvas.clientWidth * devicePixelRatio);
  canvas.height = Math.round(canvas.clientHeight * devicePixelRatio);
  draw();
}).observe(canvas);

// --- マウス -------------------------------------------------------------

let pan = null; // 表示移動中の直前の位置
let pressed = false; // 左ボタンの操作をサーバーに伝えている間
let spaceDown = false;

function pointer(type, e) {
  if (e) {
    const box = canvas.getBoundingClientRect();
    mouse = {
      sx: e.clientX - box.left, sy: e.clientY - box.top,
      shift: e.shiftKey, ctrl: e.ctrlKey || e.metaKey,
    };
  }
  return {
    type,
    x: view.left + mouse.sx / view.scale,
    y: view.top - mouse.sy / view.scale,
    px: 1 / view.scale,
    shift: mouse.shift,
    ctrl: mouse.ctrl,
  };
}

canvas.addEventListener("pointerdown", (e) => {
  canvas.setPointerCapture(e.pointerId);
  if (e.button === 0 && !spaceDown) submitWriting(); // フォーカスが移る前に、書いた文字を送る
  if (e.button === 1 || (e.button === 0 && spaceDown)) {
    pan = {x: e.clientX, y: e.clientY};
    updateCursor();
  } else if (e.button === 0) {
    pressed = true;
    post(pointer("down", e));
  } else if (e.button === 2) {
    post({type: "abort"});
  }
});

canvas.addEventListener("pointermove", (e) => {
  const event = pointer("move", e);
  if (pan) {
    view.left -= (e.clientX - pan.x) / view.scale;
    view.top += (e.clientY - pan.y) / view.scale;
    pan = {x: e.clientX, y: e.clientY};
    requestDraw();
    updatePosition();
  } else {
    post(event);
  }
});

canvas.addEventListener("pointerup", (e) => {
  if (pan) {
    pan = null;
    updateCursor();
  } else if (pressed) {
    pressed = false;
    post(pointer("up", e));
  }
});

canvas.addEventListener("dblclick", async (e) => {
  if (e.shiftKey || e.ctrlKey || e.metaKey || spaceDown) return;
  await post(pointer("double", e));
  // 文字を書けない記号や寸法では、名前などの入力欄に移る
  if (state.tool === "select" && state.selection.length === 1) fieldInputs()[0]?.focus();
});

canvas.addEventListener("pointercancel", () => {
  pan = null;
  pressed = false;
  post({type: "abort"});
});

canvas.addEventListener("pointerleave", () => {
  mouse = null;
  updatePosition();
  requestDraw(); // カーソル位置に応じた強調表示を消す
});

canvas.addEventListener("mousedown", (e) => { if (e.button === 1) e.preventDefault(); });
canvas.addEventListener("contextmenu", (e) => e.preventDefault());

canvas.addEventListener("wheel", (e) => {
  e.preventDefault();
  pointer("move", e);
  const delta = e.deltaY * (e.deltaMode === 1 ? 33 : 1);
  const scale = Math.min(Math.max(view.scale * Math.exp(-delta * 0.0015), 0.02), 400);
  // カーソルの下の点が動かないように拡大縮小する
  view.left += mouse.sx / view.scale - mouse.sx / scale;
  view.top -= mouse.sy / view.scale - mouse.sy / scale;
  view.scale = scale;
  viewChanged();
}, {passive: false});

// --- キーボード ---------------------------------------------------------

const TOOL_KEYS = {
  KeyV: "select", KeyL: "line", KeyR: "rect", KeyC: "circle", KeyA: "arc",
  KeyT: "trim", KeyE: "extend", KeyJ: "corner",
  KeyU: "fillet", KeyK: "chamfer", KeyO: "offset",
  KeyW: "arrow", KeyP: "polyline", KeyS: "curve", KeyB: "paint",
  KeyD: "dimension", KeyM: "center", KeyH: "hatch",
  KeyN: "wire", KeyX: "text",
};
const SHIFT_TOOL_KEYS = {KeyA: "center_arc", KeyS: "bezier"};

addEventListener("keydown", (e) => {
  if ($("discard").open || document.querySelector(":popover-open")) return;
  if (e.target.matches("select, input:not([type=checkbox]), textarea")) return;
  let action;
  if (e.ctrlKey || e.metaKey) {
    // 画面上のキーボードなどでは、codeが空になる
    const code = e.code || `Key${e.key.toUpperCase()}`;
    action = {
      KeyZ: () => post({type: e.shiftKey ? "redo" : "undo"}),
      KeyY: () => post({type: "redo"}),
      KeyA: () => post({type: "select_all"}),
      KeyB: () => post({type: "split"}),
      KeyJ: () => post({type: "join"}),
      KeyC: () => post({type: "copy"}),
      KeyX: () => post({type: "cut"}),
      KeyV: () => post({type: "paste"}),
      KeyD: () => post({type: "duplicate"}),
      KeyG: () => post({type: e.shiftKey ? "ungroup" : "group"}),
      KeyS: () => saveFile(e.shiftKey),
      KeyO: openFile,
      KeyP: printDrawing,
    }[code];
  } else if (!e.altKey) {
    if (e.code === "Space" && !e.target.matches("button, input")) {
      spaceDown = true;
      action = updateCursor;
    } else if (typeNumber(e)) {
      return;
    } else if (e.code in TOOL_KEYS) {
      const tool = (e.shiftKey && SHIFT_TOOL_KEYS[e.code]) || TOOL_KEYS[e.code];
      action = () => selectTool(tool);
    } else {
      action = {
        KeyF: fit,
        KeyG: () => $("shapes").click(),
        KeyI: () => $("symbols").click(),
        KeyY: () => post({type: "transform", turn: "right"}),
        KeyQ: () => $("sheet").click(),
        Enter: e.target.matches("button, input") ? undefined : () => post({type: "enter"}),
        Escape: () => post({type: "escape"}),
        Delete: () => post({type: "delete"}),
        Backspace: () => post({type: "delete"}),
      }[e.code];
    }
  }
  if (action) {
    e.preventDefault();
    action();
  }
});

addEventListener("keyup", (e) => {
  if (e.code === "Space") {
    spaceDown = false;
    updateCursor();
  }
});

// マウスを動かさなくても、Shiftの効果をすぐ表示に反映する
for (const type of ["keydown", "keyup"]) {
  addEventListener(type, (e) => {
    if (e.key !== "Shift" || e.repeat || !mouse) return;
    mouse.shift = type === "keydown";
    post(pointer("move"));
  });
}

addEventListener("blur", () => { spaceDown = false; });

// --- ファイル -----------------------------------------------------------
// 対応ブラウザでは選んだファイルに直接上書きし、非対応ならダウンロードで保存する。

const FILE_TYPES = [{description: "trimdraftの図面", accept: {"application/json": [".json"]}}];
const OPEN_TYPES = [{
  description: "trimdraftの図面とDXF",
  accept: {"application/json": [".json"], "application/dxf": [".dxf"]},
}];
const EXPORT_TYPES = {
  dxf: [{description: "DXF (AutoCAD 2004形式)", accept: {"application/dxf": [".dxf"]}}],
  svg: [{description: "SVG", accept: {"image/svg+xml": [".svg"]}}],
  eps: [{description: "EPS", accept: {"application/postscript": [".eps"]}}],
  emf: [{description: "EMF", accept: {"image/emf": [".emf"]}}],
};
const NEW_NAME = "図面.json";
let fileHandle = null;
let fileName = NEW_NAME;

function setFile(handle, name) {
  fileHandle = handle;
  fileName = name;
  updateTitle();
}

async function saveFile(saveAs) {
  try {
    let handle = saveAs ? null : fileHandle;
    if (!handle && window.showSaveFilePicker) {
      handle = await showSaveFilePicker({suggestedName: fileName, types: FILE_TYPES});
    }
    const blob = await fetchDrawing("/api/document");
    await writeFile(handle, blob, fileName);
    if (handle) setFile(handle, handle.name);
    if (await post({type: "saved"})) toast(`${fileName} を保存しました`);
  } catch (e) {
    if (e.name === "AbortError") return; // 保存先の選択で取り消した
    console.error(e);
    toast(`保存できませんでした: ${e.message}`);
  }
}

// 送信待ちの操作を済ませてから、いまの図面を受け取る
async function fetchDrawing(url) {
  await post({type: "state"});
  const res = await backend.request(url);
  if (!res.ok) throw new Error((await res.json()).error);
  return res.blob();
}

// 保存先が選ばれていなければダウンロードにする
async function writeFile(handle, blob, name) {
  if (handle) {
    const out = await handle.createWritable();
    await out.write(blob);
    await out.close();
    return;
  }
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 10000);
}

const baseName = () => fileName.replace(/\.[^.]*$/, "");

async function exportFile(format) {
  let name = `${baseName()}.${format}`;
  try {
    const blob = await fetchDrawing(`/api/export/${format}`);
    let handle = null;
    if (window.showSaveFilePicker) {
      try {
        handle = await showSaveFilePicker({suggestedName: name, types: EXPORT_TYPES[format]});
        name = handle.name;
      } catch (e) {
        // 押してから時間がたつと、保存先の選択は開けない。ダウンロードにする
        if (e.name !== "SecurityError") throw e;
      }
    }
    await writeFile(handle, blob, name);
    toast(`${name} を書き出しました`);
  } catch (e) {
    if (e.name === "AbortError") return;
    console.error(e);
    toast(`書き出せませんでした: ${e.message}`);
  }
}

// 用紙の大きさのページを画面の外に作り、ブラウザの印刷画面を開く。PDFもそこで選べる
async function printDrawing() {
  try {
    const html = await (await fetchDrawing("/api/print")).text();
    const frame = document.createElement("iframe");
    frame.className = "printing";
    frame.srcdoc = html;
    document.querySelector("iframe.printing")?.remove();
    const loaded = new Promise((resolve) => frame.addEventListener("load", resolve, {once: true}));
    document.body.append(frame);
    await loaded;
    const {note} = frame.contentDocument.documentElement.dataset;
    if (note) toast(note);
    // PDFの名前には、ページの題名が使われる
    document.title = frame.contentDocument.title = baseName();
    frame.contentWindow.focus();
    frame.contentWindow.print();
  } catch (e) {
    console.error(e);
    toast(`印刷できませんでした: ${e.message}`);
  }
  updateTitle();
  canvas.focus();
}

async function openFile() {
  if (!await confirmDiscard()) return;
  if (!window.showOpenFilePicker) {
    $("file").value = "";
    $("file").click();
    return;
  }
  try {
    const [handle] = await showOpenFilePicker({types: OPEN_TYPES});
    await loadFile(await handle.getFile(), handle);
  } catch (e) {
    if (e.name === "AbortError") return;
    console.error(e);
    toast(`開けませんでした: ${e.message}`);
  }
}

$("file").addEventListener("change", (e) => {
  if (e.target.files.length) loadFile(e.target.files[0], null);
});

async function loadFile(file, handle) {
  const dxf = /\.dxf$/i.test(file.name);
  if (await enqueue({file, dxf})) {
    // DXFには上書きせず、同じ名前の図面として保存する
    if (dxf) setFile(null, file.name.replace(/\.dxf$/i, ".json"));
    else setFile(handle, file.name);
    fit();
  }
}

async function newFile() {
  if (await confirmDiscard() && await post({type: "new"})) {
    setFile(null, NEW_NAME);
    fit();
  }
}

async function confirmDiscard() {
  await post({type: "state"});
  if (!state?.dirty) return true;
  const dialog = $("discard");
  dialog.returnValue = "cancel";
  dialog.showModal();
  await new Promise((resolve) => dialog.addEventListener("close", resolve, {once: true}));
  return dialog.returnValue === "ok";
}

addEventListener("beforeunload", (e) => { if (state?.dirty) e.preventDefault(); });

// --- 描画 ---------------------------------------------------------------

let drawRequested = false;
function requestDraw() {
  if (drawRequested) return;
  drawRequested = true;
  requestAnimationFrame(() => { drawRequested = false; draw(); });
}

function draw() {
  ctx.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
  ctx.clearRect(0, 0, canvas.clientWidth, canvas.clientHeight);
  if (!state) return;
  if (scene.sheet?.bounds) drawPaper(scene.sheet.bounds);
  drawGrid(state.gridSize);
  for (const marks of scene.sheet?.drawn ?? []) drawShape(marks, 1);
  const {overlay} = state;
  const hovers = new Set(state.hovers);
  const selected = new Set(state.selection), dimmed = new Set(overlay.dimmed);
  for (const s of scene.shapes) {
    if (s.id !== state.editing?.id) drawShape(s, dimmed.has(s.id) ? 0.25 : 1); // 直している文字は、入力欄に出ている
  }
  // 図形の色を隠さないように、選択などの印は半透明の線を上に重ねて示す
  for (const s of scene.shapes) {
    if (dimmed.has(s.id)) continue;
    if (s.id === state.base && s.closed && selected.size > 1) fill(s, COLOR.area);
    if (selected.has(s.id)) outline(s, COLOR.halo, 5);
    else if (mouse && hovers.has(s.id)) outline(s, COLOR.hover, 5);
  }
  for (const s of overlay.preview) {
    if (s.closed && !s.fill) fill(s, COLOR.area);
    drawShape(s, 1, 0.6);
    outline(s, COLOR.halo, 3);
  }
  for (const dot of overlay.dots ?? scene.dots) drawDot(...dot);
  for (const s of overlay.erase) outline(s, COLOR.erase, 3);
  for (const stem of overlay.stems) drawStem(...stem);
  for (const [x, y, kind] of overlay.grips) if (kind !== "handle") drawGrip(...toScreen(x, y), kind);
  if (overlay.marquee) drawMarquee(overlay.marquee);
  if (overlay.snap && mouse) drawSnap(...overlay.snap);
  drawLabel(overlay);
  placeWriting();
}

// 配線が枝分かれする点
function drawDot(x, y, radius, color) {
  ctx.beginPath();
  ctx.arc(...toScreen(x, y), Math.max(1.8, radius * view.scale), 0, Math.PI * 2);
  ctx.fillStyle = color;
  ctx.fill();
}

const lineWidth = (shape) => Math.max(1, shape.width * view.scale);

function drawShape(s, alpha, fillAlpha = alpha) {
  if (s.fill) {
    ctx.globalAlpha = fillAlpha;
    fill(s, s.fill);
  }
  ctx.globalAlpha = alpha;
  if (s.hatch) drawHatch(s);
  if (s.stroke) {
    const dash = (s.dash ?? []).map((v) => v * view.scale);
    // 縮小して細かくなりすぎた破線は、実線で描く
    const dashed = dash.length > 0 && dash[0] + dash[1] >= 3;
    ctx.setLineDash(dashed ? dash : []);
    ctx.lineCap = dashed ? "butt" : "round";
    outline(s, s.stroke, 0);
    ctx.setLineDash([]);
    ctx.lineCap = "butt";
    for (const {filled, loop} of s.heads ?? []) {
      trace([loop], filled);
      ctx.fillStyle = s.stroke;
      if (filled) ctx.fill();
      else ctx.stroke();
    }
    for (const text of s.texts ?? []) drawText(text, s.stroke);
  }
  ctx.globalAlpha = 1;
}

// 数字の高さは、文字の大きさの約0.72倍になる
function drawText({content, at, height, angle, align, width}, color) {
  const size = height * view.scale / 0.72;
  if (size < 2) return;
  ctx.save();
  ctx.translate(...toScreen(...at));
  ctx.rotate(-angle);
  ctx.font = `${size}px "Segoe UI", "Yu Gothic UI", Meiryo, sans-serif`;
  ctx.textAlign = align;
  ctx.textBaseline = "alphabetic";
  ctx.fillStyle = color;
  ctx.fillText(content, 0, 0, width * view.scale);
  ctx.restore();
}

// 面の内側に平行線を引く。線の位置は図面の原点を基準にし、隣り合う図形でもそろえる
function drawHatch(s) {
  const {angles, pitch, width, color} = s.hatch;
  const w = canvas.clientWidth, h = canvas.clientHeight;
  // 縮小して細かくなりすぎる場合は、間引く
  let step = pitch;
  while (step * view.scale < 4) step *= 2;
  ctx.save();
  trace(s.loops, true);
  ctx.clip("evenodd");
  ctx.beginPath();
  for (const angle of angles) {
    const ux = Math.cos(angle), uy = Math.sin(angle);
    // 画面の四隅を、線の向きと、それに垂直な向きに測る
    const corners = [[0, 0], [w, 0], [w, h], [0, h]]
      .map(([x, y]) => [view.left + x / view.scale, view.top - y / view.scale]);
    const along = corners.map(([x, y]) => x * ux + y * uy), across = corners.map(([x, y]) => y * ux - x * uy);
    const a = Math.min(...along), b = Math.max(...along);
    for (let i = Math.ceil(Math.min(...across) / step); i * step <= Math.max(...across); i++) {
      const d = i * step;
      ctx.moveTo(...toScreen(a * ux - d * uy, a * uy + d * ux));
      ctx.lineTo(...toScreen(b * ux - d * uy, b * uy + d * ux));
    }
  }
  ctx.strokeStyle = color;
  ctx.lineWidth = Math.max(0.7, width * view.scale);
  ctx.stroke();
  ctx.restore();
}

function drawPaper([x0, y0, x1, y1]) {
  const [left, top] = toScreen(x0, y1), [right, bottom] = toScreen(x1, y0);
  ctx.fillStyle = COLOR.desk;
  ctx.fillRect(0, 0, canvas.clientWidth, canvas.clientHeight);
  ctx.fillStyle = "#fff";
  ctx.fillRect(left, top, right - left, bottom - top);
  ctx.strokeStyle = COLOR.paperEdge;
  ctx.lineWidth = 1;
  ctx.strokeRect(left, top, right - left, bottom - top);
}

function trace(loops, closed) {
  ctx.beginPath();
  addLoops(loops, closed);
}

function addLoops(loops, closed) {
  for (const loop of loops) {
    // つながった線は、続けて描いて角に継ぎ目を出さない
    loop.forEach(([kind, ...v], i) => {
      if (kind === "L") {
        if (i === 0) ctx.moveTo(...toScreen(v[0], v[1]));
        ctx.lineTo(...toScreen(v[2], v[3]));
      } else {
        const [cx, cy, r, angle, sweep] = v;
        if (i === 0) ctx.moveTo(...toScreen(cx + r * Math.cos(angle), cy + r * Math.sin(angle)));
        // 画面はy軸が下向きなので、角度の符号と回転方向が逆になる
        ctx.arc(...toScreen(cx, cy), r * view.scale, -angle, -(angle + sweep), sweep > 0);
      }
    });
    if (closed) ctx.closePath();
  }
}

function fill(shape, color) {
  trace(shape.frame ? [shape.frame] : shape.loops, shape.closed);
  ctx.fillStyle = color;
  ctx.fill("evenodd");
}

// 図形のすべての線を、図形の太さよりextra[px]太く描く
function outline(shape, color, extra) {
  trace(shape.loops, shape.closed);
  addLoops(shape.lines ?? [], false);
  if (extra && shape.frame) addLoops([shape.frame], true); // 文字は、囲む四角で示す
  ctx.strokeStyle = color;
  ctx.lineWidth = lineWidth(shape) + extra;
  ctx.lineJoin = "miter";
  ctx.stroke();
}

function drawGrid(size) {
  const w = canvas.clientWidth, h = canvas.clientHeight;
  // 細かすぎる目盛りは1・2・5・10…倍に間引く
  let step = size;
  for (let i = 0; step * view.scale < 8; i++) step = size * [1, 2, 5][i % 3] * 10 ** Math.floor(i / 3);
  const lines = (from, to, place) => {
    for (let i = Math.ceil(from / step); i <= to / step; i++) {
      ctx.fillStyle = i === 0 ? COLOR.axis : i % 5 === 0 ? COLOR.major : COLOR.minor;
      place(i * step);
    }
  };
  lines(view.left, view.left + w / view.scale,
    (x) => ctx.fillRect(Math.round(toScreen(x, 0)[0]), 0, 1, h));
  lines(view.top - h / view.scale, view.top,
    (y) => ctx.fillRect(0, Math.round(toScreen(0, y)[1]), w, 1));
}

// 曲線の点から出るハンドル
function drawStem(x0, y0, x1, y1) {
  const [ax, ay] = toScreen(x0, y0), [bx, by] = toScreen(x1, y1);
  ctx.setLineDash([]);
  ctx.strokeStyle = COLOR.select;
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(ax, ay);
  ctx.lineTo(bx, by);
  ctx.stroke();
  ctx.fillStyle = "#fff";
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  ctx.arc(bx, by, 4, 0, Math.PI * 2);
  ctx.fill();
  ctx.stroke();
}

function drawGrip(x, y, kind) {
  ctx.fillStyle = kind === "adjust" ? COLOR.adjust : "#fff";
  ctx.strokeStyle = kind === "adjust" ? "#8a6d00" : COLOR.select;
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  if (kind === "size") ctx.rect(x - 3.5, y - 3.5, 7, 7);
  else if (kind === "adjust") { ctx.moveTo(x, y - 6); ctx.lineTo(x + 6, y); ctx.lineTo(x, y + 6); ctx.lineTo(x - 6, y); ctx.closePath(); }
  else ctx.arc(x, y, 7.5, 0, Math.PI * 2);
  ctx.fill();
  ctx.stroke();
  if (kind === "rotate") { // 回転を表す矢印
    ctx.beginPath();
    ctx.arc(x, y, 3.5, -0.4, Math.PI * 1.45);
    ctx.moveTo(x + 5.6, y - 3.4);
    ctx.lineTo(x + 3.4, y - 0.8);
    ctx.lineTo(x + 0.8, y - 3);
    ctx.stroke();
  }
}

function drawMarquee([ax, ay, bx, by]) {
  const [x0, y0] = toScreen(ax, ay), [x1, y1] = toScreen(bx, by);
  ctx.fillStyle = "rgb(23 105 210 / 8%)";
  ctx.strokeStyle = COLOR.select;
  ctx.lineWidth = 1;
  ctx.setLineDash(x1 < x0 ? [5, 4] : []); // 左向きの囲み（触れた図形を選択）は破線
  ctx.fillRect(x0, y0, x1 - x0, y1 - y0);
  ctx.strokeRect(x0, y0, x1 - x0, y1 - y0);
  ctx.setLineDash([]);
}

function drawSnap(wx, wy, kind) {
  if (!kind) return;
  const [x, y] = toScreen(wx, wy);
  ctx.strokeStyle = COLOR.snap;
  ctx.lineWidth = 1.8;
  ctx.beginPath();
  if (kind === "end") ctx.rect(x - 5, y - 5, 10, 10);
  else if (kind === "mid") { ctx.moveTo(x, y - 6); ctx.lineTo(x + 6, y + 5); ctx.lineTo(x - 6, y + 5); ctx.closePath(); }
  else if (kind === "center") ctx.arc(x, y, 5.5, 0, Math.PI * 2);
  else if (kind === "port") { ctx.arc(x, y, 5.5, 0, Math.PI * 2); ctx.moveTo(x + 1.5, y); ctx.arc(x, y, 1.5, 0, Math.PI * 2); }
  else if (kind === "on") { ctx.moveTo(x - 5, y - 5); ctx.lineTo(x + 5, y - 5); ctx.lineTo(x - 5, y + 5); ctx.lineTo(x + 5, y + 5); ctx.closePath(); }
  else if (kind === "quad") { ctx.moveTo(x, y - 6); ctx.lineTo(x + 6, y); ctx.lineTo(x, y + 6); ctx.lineTo(x - 6, y); ctx.closePath(); }
  else if (kind === "int") { ctx.moveTo(x - 5, y - 5); ctx.lineTo(x + 5, y + 5); ctx.moveTo(x + 5, y - 5); ctx.lineTo(x - 5, y + 5); }
  else { ctx.lineWidth = 1; ctx.moveTo(x - 5, y); ctx.lineTo(x + 5, y); ctx.moveTo(x, y - 5); ctx.lineTo(x, y + 5); }
  ctx.stroke();
}

function drawLabel({snap, label}) {
  const text = [SNAP_NAMES[snap?.[2]], label].filter(Boolean).join("  ");
  if (!text || !mouse) return;
  ctx.font = '12px "Segoe UI", "Yu Gothic UI", Meiryo, sans-serif';
  const w = ctx.measureText(text).width + 12;
  // 画面の端では反対側に出す
  const x = mouse.sx + 16 + w > canvas.clientWidth ? mouse.sx - 16 - w : mouse.sx + 16;
  const y = mouse.sy + 40 > canvas.clientHeight ? mouse.sy - 34 : mouse.sy + 16;
  ctx.fillStyle = "rgb(39 49 59 / 90%)";
  ctx.beginPath();
  ctx.roundRect(x, y, w, 21, 4);
  ctx.fill();
  ctx.fillStyle = "#fff";
  ctx.textBaseline = "middle";
  ctx.fillText(text, x + 6, y + 11);
}

buildGalleries().catch(console.error);
post({type: "state"}).then(fit);
