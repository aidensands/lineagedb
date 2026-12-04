#!/usr/bin/env python3
"""Read-only web viewer for the lineage database.

    python lineage_view.py [lineage_test.db] [--port 8000]

Then open http://127.0.0.1:8000 and refresh to see new entries.
"""
import argparse
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_EDGES = 2000  # more than this is unreadable as a picture

PAGE = """<!doctype html>
<meta charset="utf-8">
<title>Lineage graph</title>
<style>
  body { font: 13px system-ui, sans-serif; margin: 0; color: #e6e9f0; min-height: 100vh;
         background: #0f1220 radial-gradient(#262b42 1px, transparent 1px) 0 0 / 22px 22px; }
  header { position: sticky; top: 0; left: 0; z-index: 1; padding: 12px 20px;
           background: #171b2eee; border-bottom: 1px solid #2c3250;
           display: flex; flex-wrap: wrap; gap: 8px 20px; align-items: center; }
  h1 { font-size: 16px; margin: 0; }
  #summary { color: #9aa3c0; }
  #zoom { margin-left: auto; }
  button { background: #262c48; color: inherit; border: 1px solid #353c60; border-radius: 8px;
           padding: 5px 11px; cursor: pointer; }
  #search { background: #0f1220; color: inherit; border: 1px solid #353c60;
            border-radius: 8px; padding: 6px 10px; width: 200px; }
  #info { width: 100%; color: #c4cbe3; overflow-wrap: anywhere; }
  svg { display: block; }
  g.node { cursor: pointer; transition: opacity .2s; }
  rect.card { fill: #1d2238; stroke: #353c60; }
  g.node:hover rect.card { fill: #272e4c; stroke: #8b96c9; }
  g.node text { fill: #e6e9f0; pointer-events: none; }
  g.node text.kind { fill: #9aa3c0; font-size: 10px; }
  path.edge { fill: none; stroke: #4a527a; stroke-width: 1.6; transition: opacity .2s; }
  path.edge.lit { stroke: #ffd166; stroke-width: 2.4; }
  .dim { opacity: .14; }
  g.picked rect.card { stroke: #ffd166; stroke-width: 2; fill: #2d2a3a; }
</style>
<header><h1>Lineage graph</h1><div id="summary">Loading...</div>
<div id="zoom"><button data-z="out" title="Zoom out">&minus;</button>
<button data-z="in" title="Zoom in">+</button> <button data-z="fit">Fit</button></div>
<input id="search" type="search" placeholder="Find a file...">
<div id="info">Click a file to highlight its history. Click it again to clear.</div></header>
<svg id="graph"></svg>
<script>
const NS = "http://www.w3.org/2000/svg";
function el(tag, attrs, parent) {
  const e = document.createElementNS(NS, tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  parent.appendChild(e);
  return e;
}
function walk(start, links) {
  const seen = new Set(), todo = [start];
  while (todo.length) {
    for (const next of links.get(todo.pop()) || []) {
      if (!seen.has(next)) { seen.add(next); todo.push(next); }
    }
  }
  return seen;
}
fetch("/graph.json").then(r => r.json()).then(data => {
  const summary = document.getElementById("summary");
  if (data.error) { summary.textContent = data.error; return; }
  summary.textContent = data.nodes.length + " files, " + data.edges.length + " links" +
    (data.truncated ? " (truncated)" : "");
  const parents = new Map(), children = new Map();
  for (const n of data.nodes) { parents.set(n.id, []); children.set(n.id, []); }
  for (const e of data.edges) { parents.get(e.dst).push(e.src); children.get(e.src).push(e.dst); }

  // Column = longest path from a starting file (loop is capped in case of cycles)
  const depth = new Map(data.nodes.map(n => [n.id, 0]));
  for (let pass = 0; pass < data.nodes.length; pass++) {
    let changed = false;
    for (const e of data.edges) {
      if (depth.get(e.dst) < depth.get(e.src) + 1) {
        depth.set(e.dst, depth.get(e.src) + 1); changed = true;
      }
    }
    if (!changed) break;
  }
  const columns = [];
  function addSlot(col, id) {
    const slot = { id, col, left: [], right: [] };
    (columns[col] = columns[col] || []).push(slot);
    return slot;
  }
  const slots = new Map(data.nodes.map(n => [n.id, addSlot(depth.get(n.id), n.id)]));
  const chains = data.edges.map(e => {
    const chain = [slots.get(e.src)], last = slots.get(e.dst);
    for (let c = chain[0].col + 1; c < last.col; c++) chain.push(addSlot(c, null));
    chain.push(last);
    for (let i = 1; i < chain.length; i++) {
      chain[i - 1].right.push(chain[i]); chain[i].left.push(chain[i - 1]);
    }
    return chain;
  });
  // Reorder each column by its neighbours' average row, to reduce crossings
  const rows = col => col.forEach((slot, i) => slot.row = i);
  columns.forEach(rows);
  for (let sweep = 0; sweep < 8; sweep++) {
    const side = sweep % 2 ? "right" : "left";
    for (const col of sweep % 2 ? [...columns].reverse() : columns) {
      for (const slot of col) {
        const near = slot[side];
        slot.score = near.length ? near.reduce((t, o) => t + o.row, 0) / near.length : slot.row;
      }
      col.sort((a, b) => a.score - b.score);
      rows(col);
    }
  }
  const pos = new Map();
  let width = 0, height = 0;
  columns.forEach((col, c) => col.forEach((slot, r) => {
    slot.x = 30 + c * 320; slot.y = 30 + r * 66;
    if (slot.id !== null) pos.set(slot.id, slot);
    width = Math.max(width, slot.x + 250); height = Math.max(height, slot.y + 74);
  }));
  const svg = document.getElementById("graph");
  svg.setAttribute("width", width); svg.setAttribute("height", height);
  const marker = el("marker", { id: "tip", viewBox: "0 0 10 10", refX: 10, refY: 5,
    markerWidth: 5, markerHeight: 5, orient: "auto" }, el("defs", {}, svg));
  el("path", { d: "M0,0 L10,5 L0,10 z", fill: "#6b74a3" }, marker);

  // Separate attachment points, ordered by where each edge goes
  const outY = new Map(), inY = new Map();
  function spread(end, next, result) {
    const groups = new Map();
    chains.forEach((chain, i) => {
      const key = chain.at(end);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(i);
    });
    for (const [slot, ids] of groups) {
      ids.sort((a, b) => chains[a].at(next).y - chains[b].at(next).y);
      ids.forEach((id, k) => result.set(id, slot.y + 6 + 32 * (k + 1) / (ids.length + 1)));
    }
  }
  spread(0, 1, outY);
  spread(-1, -2, inY);
  const lines = data.edges.map((e, i) => {
    const chain = chains[i];
    let x = chain[0].x + 220, y = outY.get(i), d = `M${x},${y}`;
    for (let k = 1; k < chain.length; k++) {
      const slot = chain[k], end = k === chain.length - 1;
      const ny = end ? inY.get(i) : slot.y + 22;
      d += ` C${x + 50},${y} ${slot.x - 50},${ny} ${slot.x},${ny}`;
      x = slot.x; y = ny;
      if (!end) { x += 220; d += ` L${x},${y}`; }
    }
    const line = el("path", { class: "edge", "marker-end": "url(#tip)", d }, svg);
    el("title", {}, line).textContent = e.process || "(no process)";
    return { e, line };
  });
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  let scale = 1;
  // keep the point under (cx, cy) in place while zooming
  function zoom(next, cx = innerWidth / 2, cy = innerHeight / 2) {
    next = Math.min(3, Math.max(0.02, next));
    const before = svg.getBoundingClientRect();
    const gx = (cx - before.left) / scale, gy = (cy - before.top) / scale;
    scale = next;
    svg.setAttribute("width", width * scale); svg.setAttribute("height", height * scale);
    const after = svg.getBoundingClientRect();
    scrollBy(after.left + gx * scale - cx, after.top + gy * scale - cy);
  }
  function fit() {
    const top = document.querySelector("header").offsetHeight;
    zoom(Math.min(1, (document.documentElement.clientWidth - 4) / width, (innerHeight - top - 4) / height));
    scrollTo(0, 0);
  }
  document.getElementById("zoom").addEventListener("click", ev => {
    const z = ev.target.dataset.z;
    if (z === "fit") fit(); else if (z) zoom(scale * (z === "in" ? 1.25 : 0.8));
  });
  // trackpad pinch, or Ctrl/Cmd + scroll wheel
  addEventListener("wheel", ev => {
    if (!ev.ctrlKey && !ev.metaKey) return;
    ev.preventDefault();
    zoom(scale * Math.exp(-ev.deltaY * 0.005), ev.clientX, ev.clientY);
  }, { passive: false });
  fit();
  let picked = null;
  const boxes = data.nodes.map(n => {
    const p = pos.get(n.id), g = el("g", { class: "node" }, svg);
    const name = n.path ? n.path.split("/").pop() : String(n.id);
    const ext = name.replace(/\\.gz$/, "").split(".").pop().toLowerCase();
    const color = { fast5: "#f78c6b", pod5: "#c792ea", bam: "#5ccfe6", fa: "#9ece6a",
      fasta: "#9ece6a", fastq: "#ffcb6b" }[ext] || "#8b96c9";
    el("rect", { class: "card", x: p.x, y: p.y, width: 220, height: 44, rx: 10 }, g);
    el("rect", { x: p.x + 8, y: p.y + 9, width: 4, height: 26, rx: 2, fill: color }, g);
    el("text", { x: p.x + 20, y: p.y + 19 }, g).textContent =
      name.length > 28 ? name.slice(0, 27) + "\\u2026" : name;
    el("text", { class: "kind", x: p.x + 20, y: p.y + 34 }, g).textContent =
      name.includes(".") ? ext.toUpperCase() : "FILE";
    el("title", {}, g).textContent = name + "\\n" + (n.path || "not in files table");
    g.addEventListener("click", () => select(n));
    return { n, g };
  });
  function select(n) {
    picked = picked === n.id ? null : n.id;
    let keep = null;
    if (picked !== null) {
      const up = walk(picked, parents), down = walk(picked, children);
      up.add(picked); down.add(picked);
      keep = { up, down, all: new Set([...up, ...down]) };
    }
    for (const b of boxes) {
      b.g.classList.toggle("dim", keep !== null && !keep.all.has(b.n.id));
      b.g.classList.toggle("picked", b.n.id === picked);
    }
    for (const { e, line } of lines) {
      const on = keep === null || (keep.up.has(e.src) && keep.up.has(e.dst)) ||
                 (keep.down.has(e.src) && keep.down.has(e.dst));
      line.classList.toggle("dim", !on);
      line.classList.toggle("lit", on && keep !== null);
    }
    const made = [...new Set(data.edges.filter(e => e.dst === picked).map(e => e.process))];
    document.getElementById("info").textContent = picked === null ?
      "Click a file to highlight its history. Click it again to clear." :
      (n.path || n.id) + (made.length ? " | made by: " + made.join(", ") : " | starting file");
  }
  document.getElementById("search").addEventListener("input", ev => {
    const q = ev.target.value.trim().toLowerCase();
    picked = null;
    for (const { line } of lines) line.classList.remove("lit", "dim");
    let first = null;
    for (const b of boxes) {
      const hit = !q || String(b.n.path || b.n.id).toLowerCase().includes(q);
      b.g.classList.remove("picked");
      b.g.classList.toggle("dim", !hit);
      if (q && hit && !first) first = b.g;
    }
    if (first) first.scrollIntoView({ block: "center", inline: "center" });
  });
});
</script>
"""


def load_graph(db_path: Path) -> dict:
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        edges = conn.execute(
            "SELECT src_id, dst_id, process FROM edges LIMIT ?",
            (MAX_EDGES + 1,)).fetchall()
        files = conn.execute(
            "SELECT id, path FROM files LIMIT ?", (MAX_EDGES + 1,)).fetchall()
        truncated = len(edges) > MAX_EDGES or len(files) > MAX_EDGES
        edges = edges[:MAX_EDGES]
        nodes = {str(i): p for i, p in files[:MAX_EDGES]}
        # include files named in edges, even if missing from the files table
        for src, dst, _ in edges:
            for i in (str(src), str(dst)):
                if i not in nodes:
                    row = conn.execute(
                        "SELECT path FROM files WHERE id = ?", (i,)).fetchone()
                    nodes[i] = row[0] if row else None
    finally:
        conn.close()
    return {
        "nodes": [{"id": i, "path": p} for i, p in sorted(nodes.items())],
        "edges": [{"src": str(s), "dst": str(d), "process": p}
                  for s, d, p in edges],
        "truncated": truncated,
    }


def make_handler(db_path: Path):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/":
                self.reply(PAGE, "text/html")
            elif self.path == "/graph.json":
                try:
                    data = load_graph(db_path)
                except sqlite3.Error as err:
                    data = {"error": f"Could not read database: {err}"}
                self.reply(json.dumps(data), "application/json")
            else:
                self.send_error(404)

        def reply(self, body: str, kind: str):
            raw = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="View the lineage graph")
    parser.add_argument("db", nargs="?", type=Path, default=Path("lineage_test.db"))
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if not args.db.is_file():
        parser.error(f"no database at {args.db}")
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(args.db))
    print(f"Serving {args.db} at http://127.0.0.1:{args.port} (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()