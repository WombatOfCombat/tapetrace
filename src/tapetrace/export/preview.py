"""Offline 3D preview: preview/viewer.html + viewer_data.js (raw WebGL2, no libraries, no network).

The mesh is the exact STL solid (two plates: both, assembled, the bottom plate turned over under
the top one), shipped indexed and base64-encoded. The shader colours it by height: copper above
the plate top, plastic below, darker where the guide is engraved. Jumper wires are drawn as arcs
on the component side, bridges as short wires straight through both plates.
"""
from __future__ import annotations

import base64
import json
import math
import os

import numpy as np

from ..geom import kicad_xy_to_print


def _b64(a: np.ndarray) -> str:
    return base64.b64encode(np.ascontiguousarray(a).tobytes()).decode()


def write_preview(out_dir: str, parts, lay, cfg, data: dict, eng_bottom: bool = False,
                  eng_top: bool = False) -> str:
    """parts: [(manifold, plate)] with plate 0 (one plate), +1 (top plate) or -1 (bottom plate, below)."""
    d = os.path.join(out_dir, "preview")
    os.makedirs(d, exist_ok=True)
    pos_l, idx_l, pl_l, base = [], [], [], 0
    for solid, plate in parts:
        m = solid.to_mesh()
        pos = np.asarray(m.vert_properties, dtype=np.float32)[:, :3]
        pos_l.append(pos)
        idx_l.append(np.asarray(m.tri_verts, dtype=np.uint32).ravel() + base)
        pl_l.append(np.full(len(pos), plate, dtype=np.float32))
        base += len(pos)
    pos = np.concatenate(pos_l) if pos_l else np.zeros((0, 3), np.float32)
    idx = np.concatenate(idx_l) if idx_l else np.zeros(0, np.uint32)
    plate = np.concatenate(pl_l) if pl_l else np.zeros(0, np.float32)
    two = lay.sides == 2
    side = "ridge" if two else cfg.process.component_side     # two plates: assembled, seen from F
    top_z = cfg.plate_h
    arcs = []
    for j in lay.jumpers:
        ax, ay = kicad_xy_to_print(*j.a, side)
        bx, by = kicad_xy_to_print(*j.b, side)
        lift = min(4.0, 0.15 * math.dist((ax, ay), (bx, by)) + 1.0)
        pts = []
        for k in range(13):
            t = k / 12
            if side == "flat":
                z = -lift * math.sin(math.pi * t)
            else:
                z = top_z + lift * math.sin(math.pi * t)
            pts += [ax + (bx - ax) * t, ay + (by - ay) * t, z]
        arcs.append([round(v, 3) for v in pts])
    wires = []
    for b in lay.bridges:
        x, y = kicad_xy_to_print(b.x, b.y, side)
        wires.append([round(v, 3) for v in (x, y, -top_z - 0.8, x, y, top_z + 0.8)])
    lo = pos.min(axis=0).tolist() if len(pos) else [0, 0, 0]
    hi = pos.max(axis=0).tolist() if len(pos) else [1, 1, 1]
    report = ""
    rp = os.path.join(out_dir, "report.md")
    if os.path.exists(rp):
        with open(rp) as f:
            report = f.read()
    drc = data.get("drc", {})
    payload = {
        "title": os.path.basename(lay.board.source or "board"),
        "mode": lay.mode,
        "component_side": side,
        "two": two,
        "base_h": cfg.base_h, "ridge_h": cfg.ridge_h,
        "engrave": cfg.text.depth if eng_bottom else 0.0,
        "engrave_top": cfg.text.depth if eng_top else 0.0,
        "lo": lo, "hi": hi,
        "pos": _b64(pos), "idx": _b64(idx), "nidx": int(idx.size), "plate": _b64(plate),
        "jumpers": arcs, "bridges": wires,
        "stats": {"size": f"{hi[0] - lo[0]:.1f} x {hi[1] - lo[1]:.1f} x {hi[2] - lo[2]:.1f} mm",
                  "jumpers": len(lay.jumpers), "bridges": len(lay.bridges),
                  "top joints": len(lay.top_joints), "holes": len(lay.holes),
                  "rules": drc.get("summary", "")},
        "ok": bool(drc.get("ok", False)),
        "report": report,
    }
    with open(os.path.join(d, "viewer_data.js"), "w") as f:
        f.write("window.TAPETRACE = " + json.dumps(payload) + ";\n")
    with open(os.path.join(d, "viewer.html"), "w") as f:
        f.write(VIEWER.replace("%CORE%", VIEWER_CORE))
    return os.path.join(d, "viewer.html")


VIEWER_CORE = r"""
"use strict";
// tapetraceViewer(canvas, data) -> {setView(name), set(key, value), draw(), destroy(), views}
// data = window.TAPETRACE from viewer_data.js. Keys for set(): jump (bool), cu (bool), op (0.2..1), ex (0..1).
function tapetraceViewer(cv, D) {
const gl = cv.getContext('webgl2', { antialias: true, alpha: false });
if (!gl) throw new Error('WebGL2 is not available in this browser.');
const S = { jump: true, cu: true, op: 1, ex: 0 };
const M4 = {
  mul(a, b) { const o = new Float32Array(16);
    for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) { let s = 0;
      for (let k = 0; k < 4; k++) s += a[k*4 + r] * b[c*4 + k]; o[c*4 + r] = s; } return o; },
  persp(fy, asp, n, f) { const t = 1 / Math.tan(fy / 2), o = new Float32Array(16);
    o[0] = t / asp; o[5] = t; o[10] = (f + n) / (n - f); o[11] = -1; o[14] = 2 * f * n / (n - f); return o; },
  look(e, t, u) { const z = norm(sub(e, t)), x = norm(cross(u, z)), y = cross(z, x);
    return new Float32Array([x[0],y[0],z[0],0, x[1],y[1],z[1],0, x[2],y[2],z[2],0, -dot(x,e), -dot(y,e), -dot(z,e), 1]); },
};
function sub(a,b){return [a[0]-b[0],a[1]-b[1],a[2]-b[2]];}
function dot(a,b){return a[0]*b[0]+a[1]*b[1]+a[2]*b[2];}
function cross(a,b){return [a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]];}
function norm(a){const l=Math.hypot(a[0],a[1],a[2])||1;return [a[0]/l,a[1]/l,a[2]/l];}
function prog(vs, fs) {
  const p = gl.createProgram();
  for (const [t, src] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) {
    const s = gl.createShader(t); gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw gl.getShaderInfoLog(s);
    gl.attachShader(p, s);
  }
  gl.linkProgram(p); return p;
}
const P = prog(`#version 300 es
in vec3 aP; in float aPl; uniform mat4 uVP; uniform float uX; out vec3 vW; out float vZ;
void main(){ vec3 p = aP; p.z += aPl * uX; vW = p; vZ = abs(aP.z); gl_Position = uVP * vec4(p, 1.0); }`,
`#version 300 es
precision highp float;
in vec3 vW; in float vZ; uniform vec3 uE; uniform float uBase, uEng, uEngT, uA, uCu; out vec4 o;
void main(){
  vec3 n = normalize(cross(dFdx(vW), dFdy(vW)));
  vec3 v = normalize(uE - vW); if (dot(n, v) < 0.0) n = -n;
  vec3 c = vec3(0.86, 0.84, 0.78);
  float a = uA;
  if (uCu > 0.5 && vZ > uBase + 0.02) { c = vec3(0.85, 0.50, 0.24); a = 1.0; }
  if (uEng > 0.0 && vZ > 0.002 && vZ < uEng + 0.005) c = vec3(0.42, 0.40, 0.37);
  if (uEngT > 0.0 && vZ > uBase - uEngT - 0.005 && vZ < uBase - 0.002) c = vec3(0.42, 0.40, 0.37);
  float d1 = max(dot(n, normalize(vec3(0.35, -0.55, 0.75))), 0.0);
  float d2 = max(dot(n, normalize(vec3(-0.6, 0.5, -0.45))), 0.0);
  float rim = pow(1.0 - max(dot(n, v), 0.0), 3.0);
  float hl = max(dot(n, v), 0.0);            // headlight, so views from below are lit too
  o = vec4(c * (0.24 + 0.45 * d1 + 0.20 * d2 + 0.30 * hl) + vec3(0.08) * rim, a);
}`);
const PL = prog(`#version 300 es
in vec3 aP; uniform mat4 uVP; void main(){ gl_Position = uVP * vec4(aP, 1.0); }`,
`#version 300 es
precision mediump float; uniform vec3 uC; out vec4 o; void main(){ o = vec4(uC, 1.0); }`);

function bytes(s) { const bin = atob(s), u = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i); return u.buffer; }
const vao = gl.createVertexArray(); gl.bindVertexArray(vao);
const pb = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, pb);
gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(bytes(D.pos)), gl.STATIC_DRAW);
const la = gl.getAttribLocation(P, 'aP'); gl.enableVertexAttribArray(la); gl.vertexAttribPointer(la, 3, gl.FLOAT, false, 0, 0);
const plb = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, plb);
gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(bytes(D.plate)), gl.STATIC_DRAW);
const pla = gl.getAttribLocation(P, 'aPl'); gl.enableVertexAttribArray(pla); gl.vertexAttribPointer(pla, 1, gl.FLOAT, false, 0, 0);
const ib = gl.createBuffer(); gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, ib);
gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint32Array(bytes(D.idx)), gl.STATIC_DRAW);
gl.bindVertexArray(null);
const lvao = gl.createVertexArray(); gl.bindVertexArray(lvao);
const lines = [];
for (const a of D.jumpers) for (let i = 0; i + 5 < a.length; i += 3) lines.push(...a.slice(i, i + 6));
for (const a of D.bridges) lines.push(...a);
const lb = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, lb); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(lines), gl.STATIC_DRAW);
const ll = gl.getAttribLocation(PL, 'aP'); gl.enableVertexAttribArray(ll); gl.vertexAttribPointer(ll, 3, gl.FLOAT, false, 0, 0);
gl.bindVertexArray(null);

const C = [(D.lo[0] + D.hi[0]) / 2, (D.lo[1] + D.hi[1]) / 2, (D.lo[2] + D.hi[2]) / 2];
const R = Math.hypot(D.hi[0] - D.lo[0], D.hi[1] - D.lo[1]);
const cam = { t: C.slice(), yaw: -Math.PI / 2, pitch: 0.9, dist: R * 1.5 };
const views = D.two ? { ridge: [-Math.PI / 2, -1.5], comp: [-Math.PI / 2, 1.5], iso: [-Math.PI / 2 + 0.5, 0.75] }
                    : { ridge: [-Math.PI / 2, 1.5], comp: [-Math.PI / 2, -1.5], iso: [-Math.PI / 2 + 0.5, 0.75] };
function setView(name) {
  const v = views[name]; if (!v) return; cam.yaw = v[0]; cam.pitch = v[1]; cam.dist = R * 1.4; cam.t = C.slice(); draw(); }
let drag = null;
cv.addEventListener('contextmenu', e => e.preventDefault());
cv.addEventListener('mousedown', e => { drag = { x: e.clientX, y: e.clientY, pan: e.button === 2 || e.shiftKey }; cv.style.cursor = 'grabbing'; });
const onUp = () => { drag = null; cv.style.cursor = 'grab'; };
const onMove = e => {
  if (!drag) return;
  const dx = e.clientX - drag.x, dy = e.clientY - drag.y; drag.x = e.clientX; drag.y = e.clientY;
  if (drag.pan) { const f = eyeDir(), r = norm(cross(f, upVec())), u = cross(r, f), k = cam.dist / 900;
    for (let i = 0; i < 3; i++) cam.t[i] += (-dx * r[i] + dy * u[i]) * k;
  } else { cam.yaw -= dx * 0.006; cam.pitch = Math.max(-1.55, Math.min(1.55, cam.pitch + dy * 0.006)); }
  draw();
};
addEventListener('mouseup', onUp); addEventListener('mousemove', onMove);
cv.addEventListener('wheel', e => { e.preventDefault(); cam.dist = Math.max(R * 0.1, Math.min(R * 6, cam.dist * Math.exp(e.deltaY * 0.001))); draw(); }, { passive: false });
function eyeDir() { return norm([-Math.cos(cam.pitch) * Math.cos(cam.yaw), -Math.cos(cam.pitch) * Math.sin(cam.yaw), -Math.sin(cam.pitch)]); }
function upVec() { return Math.abs(cam.pitch) > 1.45 ? [0, 1, 0] : [0, 0, 1]; }

let queued = false;
function draw() { if (!queued) { queued = true; requestAnimationFrame(render); } }
function render() {
  queued = false;
  const w = cv.clientWidth * devicePixelRatio, h = cv.clientHeight * devicePixelRatio;
  if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; }
  gl.viewport(0, 0, w, h);
  gl.clearColor(0.078, 0.09, 0.11, 1); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
  gl.enable(gl.DEPTH_TEST);
  const f = eyeDir(), eye = [cam.t[0] - f[0] * cam.dist, cam.t[1] - f[1] * cam.dist, cam.t[2] - f[2] * cam.dist];
  const VP = M4.mul(M4.persp(0.62, w / h, R * 0.01, R * 20), M4.look(eye, cam.t, upVec()));
  if (S.jump && lines.length) {
    gl.useProgram(PL); gl.uniformMatrix4fv(gl.getUniformLocation(PL, 'uVP'), false, VP);
    gl.uniform3fv(gl.getUniformLocation(PL, 'uC'), [0.98, 0.85, 0.25]);
    gl.bindVertexArray(lvao); gl.drawArrays(gl.LINES, 0, lines.length / 3);
  }
  const op = S.op;
  gl.useProgram(P);
  gl.uniformMatrix4fv(gl.getUniformLocation(P, 'uVP'), false, VP);
  gl.uniform3fv(gl.getUniformLocation(P, 'uE'), eye);
  gl.uniform1f(gl.getUniformLocation(P, 'uBase'), D.base_h);
  gl.uniform1f(gl.getUniformLocation(P, 'uEng'), D.engrave);
  gl.uniform1f(gl.getUniformLocation(P, 'uEngT'), D.engrave_top);
  gl.uniform1f(gl.getUniformLocation(P, 'uX'), S.ex * R * 0.25);
  gl.uniform1f(gl.getUniformLocation(P, 'uCu'), S.cu ? 1 : 0);
  gl.uniform1f(gl.getUniformLocation(P, 'uA'), op);
  if (op < 1) { gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA); gl.depthMask(false); }
  gl.bindVertexArray(vao); gl.drawElements(gl.TRIANGLES, D.nidx, gl.UNSIGNED_INT, 0);
  gl.disable(gl.BLEND); gl.depthMask(true); gl.bindVertexArray(null);
}
addEventListener('resize', draw);
draw();
return {
  views: Object.keys(views), setView, draw,
  set(k, v) { if (k in S) { S[k] = v; draw(); } },
  destroy() { removeEventListener('mouseup', onUp); removeEventListener('mousemove', onMove);
              removeEventListener('resize', draw); const x = gl.getExtension('WEBGL_lose_context'); if (x) x.loseContext(); },
};
}
"""


VIEWER = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>tapetrace preview</title>
<style>
  :root { --bg:#14171c; --panel:#1c2027; --line:#2c323c; --text:#d8dde6; --dim:#8a93a3; --accent:#d9945a; }
  * { box-sizing:border-box; }
  html, body { margin:0; height:100%; background:var(--bg); color:var(--text);
    font:13px/1.4 "JetBrains Mono", "Fira Code", ui-monospace, monospace; overflow:hidden; }
  #wrap { display:flex; height:100%; }
  #side { width:340px; min-width:340px; background:var(--panel); border-right:1px solid var(--line);
    padding:16px 16px 24px; overflow-y:auto; }
  h1 { font-size:14px; margin:0 0 2px; word-break:break-all; }
  .sub { color:var(--dim); margin-bottom:12px; }
  h2 { font-size:11px; text-transform:uppercase; letter-spacing:.12em; color:var(--dim); margin:18px 0 8px; font-weight:600; }
  button { background:#262b34; color:var(--text); border:1px solid var(--line); border-radius:4px;
    padding:5px 10px; font:inherit; cursor:pointer; }
  button:hover { border-color:var(--accent); }
  .btns { display:flex; gap:6px; flex-wrap:wrap; }
  label.chk { display:flex; align-items:center; gap:8px; margin:5px 0; cursor:pointer; }
  input[type=range] { accent-color:var(--accent); }
  .kv div { margin:2px 0; } .kv span { color:var(--dim); }
  .ok { color:#8fd19e; } .fail { color:#e08a8a; }
  details { margin-top:16px; } summary { cursor:pointer; color:var(--dim); }
  pre { white-space:pre-wrap; font-size:11px; color:#b9c1cf; background:#161a20; border:1px solid var(--line);
    padding:8px; border-radius:4px; max-height:520px; overflow:auto; }
  #view { flex:1; position:relative; min-width:0; }
  #cv { position:absolute; inset:0; width:100%; height:100%; display:block; cursor:grab; }
  #hint { position:absolute; right:14px; bottom:10px; color:var(--dim); font-size:11px; pointer-events:none; }
  #err { position:absolute; left:20px; top:20px; color:#e08a8a; }
</style>
</head>
<body>
<div id="wrap">
  <div id="side">
    <h1 id="title"></h1>
    <div class="sub" id="sub"></div>
    <div class="kv" id="kv"></div>
    <h2>View</h2>
    <div class="btns">
      <button data-view="ridge">Solder side</button>
      <button data-view="comp">Component side</button>
      <button data-view="iso">3/4</button>
    </div>
    <label class="chk"><input type="checkbox" id="jump" checked> jumper wires / bridges</label>
    <label class="chk" id="explode_row">plates apart <input type="range" id="ex" min="0" max="1" step="0.02" value="0" style="width:120px"></label>
    <label class="chk"><input type="checkbox" id="cu" checked> copper colour on ridges</label>
    <label class="chk">plastic opacity <input type="range" id="op" min="0.2" max="1" step="0.05" value="1" style="width:120px"></label>
    <div class="sub" style="margin-top:8px" id="note">Component side = the view from the side the parts go in.
      It matches KiCad's top view.</div>
    <details open><summary>report</summary><pre id="report"></pre></details>
  </div>
  <div id="view"><canvas id="cv"></canvas><div id="hint">drag = orbit · right-drag / shift-drag = pan · wheel = zoom</div><div id="err"></div></div>
</div>
<script src="viewer_data.js"></script>
<script>
%CORE%
const D = window.TAPETRACE;
document.getElementById('title').textContent = D.title;
document.getElementById('sub').textContent = D.mode + (D.two ? ' · two plates glued back to back, parts go in from the top plate'
  : ' · parts go in from the ' + (D.component_side === 'flat' ? 'flat side' : 'ridge side'));
if (!D.two) document.getElementById('explode_row').style.display = 'none';
else document.getElementById('note').textContent = 'Top plate = component side (matches KiCad\'s top view); bottom plate = solder side. "plates apart" separates them.';
const kv = document.getElementById('kv');
const rows = [['size', D.stats.size]].concat(D.two ? [['bridges', D.stats.bridges], ['top joints', D.stats['top joints']]] : [])
  .concat(D.stats.jumpers || !D.two ? [['jumpers', D.stats.jumpers]] : []).concat([['holes', D.stats.holes]]);
for (const [k, v] of rows)
  kv.insertAdjacentHTML('beforeend', `<div><span>${k}</span> ${v}</div>`);
kv.insertAdjacentHTML('beforeend', `<div class="${D.ok ? 'ok' : 'fail'}">${D.ok ? 'rules OK' : 'rules NOT OK'}</div>`);
document.getElementById('report').textContent = D.report || D.stats.rules;
let V = null;
try { V = tapetraceViewer(document.getElementById('cv'), D); }
catch (e) { document.getElementById('err').textContent = e.message; }
if (V) {
  window.tapetraceView = V;
  document.querySelectorAll('[data-view]').forEach(b => b.onclick = () => V.setView(b.dataset.view));
  for (const id of ['jump', 'cu']) document.getElementById(id).oninput = e => V.set(id, e.target.checked);
  for (const id of ['op', 'ex']) document.getElementById(id).oninput = e => V.set(id, +e.target.value);
  const hv = location.hash.slice(1).split(',');
  if (V.views.includes(hv[0])) V.setView(hv[0]);
}
if (location.hash.slice(1).split(',').includes('embed')) { document.getElementById('side').style.display = 'none'; }
</script>
</body>
</html>
"""
