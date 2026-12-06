"""本机柜面网页（可选入口）：仅绑定 127.0.0.1，纯标准库，无外部资源。

与 CLI 共用 workshop.ledger 的全部业务规则：网页只是柜员入口之一，
核验签发簿、一次性 MARKER 去重、绑站拒绝、幂等来单、欠料/同步/对账都在账层完成。
"""
from __future__ import annotations

import json
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import ledger as L
from .chain import Chain
from .util import STATION_NAMES, Home, WorkshopError, gen_id, now_iso

INDEX_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>学徒工坊 · 练习链领料柜（本机）</title>
<style>
  :root { --bg:#101418; --panel:#181e24; --line:#2a3540; --ink:#e6edf3; --dim:#8b98a5;
          --accent:#e8b34b; --ok:#4cc38a; --bad:#e5685b; --info:#5aa9e6; }
  * { box-sizing:border-box; }
  body { margin:0; font-family:"PingFang SC","Microsoft YaHei",system-ui,sans-serif;
         background:var(--bg); color:var(--ink); }
  header { padding:18px 24px; border-bottom:1px solid var(--line); display:flex;
           flex-wrap:wrap; gap:12px; align-items:center; background:#141a20; }
  header h1 { font-size:19px; margin:0; letter-spacing:1px; }
  header .sub { color:var(--dim); font-size:12px; width:100%; }
  .badge { font-size:12px; padding:3px 10px; border-radius:999px; border:1px solid var(--line); }
  .badge.ok { color:var(--ok); border-color:var(--ok); }
  .badge.bad { color:var(--bad); border-color:var(--bad); }
  .badge.warn { color:var(--accent); border-color:var(--accent); }
  main { max-width:1180px; margin:0 auto; padding:20px; display:grid;
         grid-template-columns:repeat(auto-fit,minmax(360px,1fr)); gap:16px; }
  .card { background:var(--panel); border:1px solid var(--line); border-radius:12px; padding:16px 18px; }
  .card h2 { font-size:15px; margin:0 0 12px; color:var(--accent); }
  label { display:block; font-size:12px; color:var(--dim); margin:10px 0 4px; }
  input,select,textarea { width:100%; background:#0e1318; color:var(--ink); border:1px solid var(--line);
          border-radius:8px; padding:9px 10px; font-size:13px; font-family:inherit; }
  textarea { min-height:64px; resize:vertical; font-family:ui-monospace,Menlo,monospace; font-size:11px; }
  .row { display:flex; gap:8px; flex-wrap:wrap; }
  .row > * { flex:1; }
  button { cursor:pointer; border:none; border-radius:8px; padding:10px 14px; font-size:13px;
           font-weight:600; background:var(--accent); color:#1a1407; margin-top:12px; }
  button.secondary { background:#28323d; color:var(--ink); border:1px solid var(--line); }
  button.danger { background:#3a2320; color:var(--bad); border:1px solid #5a302b; }
  button.small { padding:5px 10px; font-size:12px; margin:0; }
  button:disabled { opacity:.5; cursor:not-allowed; }
  pre#out { background:#0b0f13; border:1px solid var(--line); border-radius:8px; padding:12px;
            font-size:12px; overflow:auto; max-height:420px; white-space:pre-wrap; word-break:break-all;
            margin:12px 0 0; font-family:ui-monospace,Menlo,monospace; }
  .ok-text { color:var(--ok); } .bad-text { color:var(--bad); } .dim { color:var(--dim); }
  table { width:100%; border-collapse:collapse; font-size:12px; margin-top:8px; }
  th,td { border-bottom:1px solid var(--line); padding:6px 8px; text-align:left; }
  th { color:var(--dim); font-weight:500; }
  .cab { font-size:12px; }
  .cab .slot { margin:8px 0; padding:8px 10px; background:#0e1318; border-radius:8px; border:1px solid var(--line); }
  .tag { display:inline-block; font-size:11px; padding:1px 8px; border-radius:999px; margin-left:6px; }
  .tag.READY { color:var(--ok); border:1px solid var(--ok); }
  .tag.TAKEN { color:var(--info); border:1px solid var(--info); }
  .tag.WITHDRAWN { color:var(--dim); border:1px solid var(--dim); }
  .full { grid-column:1/-1; }
  .hint { font-size:11px; color:var(--dim); margin-top:6px; line-height:1.6; }
</style>
</head>
<body>
<header>
  <h1>🧰 学徒工坊 · 练习链领料柜</h1>
  <span class="badge" id="chainBadge">链簿读取中…</span>
  <span class="badge" id="linkABadge">甲站 A</span>
  <span class="badge" id="linkBBadge">乙站 B</span>
  <div class="sub">只在本机运行的练习账：匿名 MARKER 去重 · 本地签认合成券 · 断网离线核兑 · 恢复联账对账。页面不含任何姓名输入。</div>
</header>
<main>
  <section class="card">
    <h2>① 柜员领料入口（核验签发簿 → 登记一次交料 → 划盒 → 回条）</h2>
    <div class="row">
      <div><label>领料站点（站点自己的入口）</label>
        <select id="station"><option value="B">乙站 B</option><option value="A">甲站 A</option></select></div>
      <div><label>来单号 REQ（同号重输幂等）</label><input id="req" placeholder="可留空，自动生成"></div>
    </div>
    <label>合规凭据（签发簿实际生成；下拉来自本机 tickets/*.cred.json）</label>
    <select id="credSelect"></select>
    <label>或直接粘贴打印票/凭据 JSON（粘贴后优先于下拉）</label>
    <textarea id="credText" placeholder='粘贴含 @@CRED@@ 的票面或凭据信封 JSON'></textarea>
    <div class="row">
      <div><label>料盒编号（留空=自动取该类第一个 READY 盒）</label><input id="boxId" list="boxList" placeholder="BOX-..."></div>
    </div>
    <datalist id="boxList"></datalist>
    <div class="row">
      <button onclick="doRedeem()">🔓 核验并登记交料</button>
      <button class="secondary" onclick="doBackorder()">📝 登记欠料</button>
      <button class="secondary" onclick="doDefer()">⏳ 断网待联账受理</button>
    </div>
    <div class="hint">硬规则：签名/签发簿核验不过、标记已兑、已撤销、绑站不符、柜位未开或无 READY 盒，一律不交料。</div>
  </section>

  <section class="card">
    <h2>② 柜位与料盒实况 / 链路</h2>
    <div id="cabinet" class="cab"><span class="dim">加载中…</span></div>
    <div class="row" style="margin-top:10px">
      <button class="small secondary" onclick="setLink('A','offline')">甲站置断线</button>
      <button class="small" onclick="setLink('A','online')">甲站恢复联账</button>
      <button class="small secondary" onclick="setLink('B','offline')">乙站置断线</button>
      <button class="small" onclick="setLink('B','online')">乙站恢复联账</button>
    </div>
    <div class="row">
      <button class="secondary" onclick="doSync('A')">同步甲站离线账</button>
      <button class="secondary" onclick="doSync('B')">同步乙站离线账</button>
      <button class="secondary" onclick="refreshState()">刷新状态</button>
    </div>
  </section>

  <section class="card">
    <h2>③ 凭柜面回条 / 欠料单号查询</h2>
    <label>柜面领料号 SLIP（或欠料单 BO）</label>
    <div class="row"><input id="slip" placeholder="SLIP-B-20261204-0001">
      <button onclick="doReceipt()" style="margin-top:0">查询</button></div>
    <h2 style="margin-top:18px">④ 链簿复核</h2>
    <div class="row"><input id="marker" placeholder="MK-202612-XXXXXXXX">
      <button class="secondary" onclick="doMarker()" style="margin-top:0">查 MARKER 时间线</button></div>
    <button class="secondary" onclick="doChainVerify()">校验哈希链与签认</button>
  </section>

  <section class="card full">
    <h2>⑤ 本期对账：每个 MARKER 到底兑了几回</h2>
    <button onclick="doReconcile()">生成对账报告</button>
    <div id="recon"></div>
    <pre id="out">操作结果将显示在这里。</pre>
  </section>
</main>
<script>
const $ = id => document.getElementById(id);
async function api(path, opts) {
  const r = await fetch(path, {headers:{'Content-Type':'application/json'}, ...opts});
  let data = null; try { data = await r.json(); } catch(e) {}
  if (!r.ok || (data && data.ok === false)) {
    const msg = data ? `[${data.code||r.status}] ${data.message||''}` : ('HTTP '+r.status);
    showOut(msg, true); throw new Error(msg);
  }
  return data;
}
function showOut(obj, bad) {
  const el = $('out');
  el.textContent = typeof obj === 'string' ? obj : JSON.stringify(obj, null, 2);
  el.className = bad ? 'bad-text' : '';
}
async function refreshState() {
  try {
    const s = await api('/api/state');
    const cv = s.chain_verify;
    const cb = $('chainBadge');
    cb.textContent = cv.ok ? `链簿完整 · 高度 #${cv.height}` : '链簿校验失败';
    cb.className = 'badge ' + (cv.ok ? 'ok' : 'bad');
    for (const st of ['A','B']) {
      const b = $('link'+st+'Badge');
      const link = s.network[st];
      b.textContent = `${st==='A'?'甲站':'乙站'} ${link==='online'?'联账中':'已断线（离线）'}`;
      b.className = 'badge ' + (link==='online' ? 'ok' : 'warn');
    }
    const sel = $('credSelect');
    sel.innerHTML = s.credentials.map(c =>
      `<option value="${c.cred_file}">${c.marker} · ${c.material_name} · ${c.bind_station?('绑'+c.bind_station+(c.offline?'/离线':'')):'通用'}</option>`).join('')
      || '<option value="">（tickets 下还没有凭据，请先 CLI issue）</option>';
    const boxes = [];
    for (const slot of s.cabinet) for (const b of slot.boxes)
      if (b.status==='READY') boxes.push(`${b.box_id}（${slot.station} ${slot.material}）`);
    $('boxList').innerHTML = boxes.map(b=>`<option value="${b.split('（')[0]}">`).join('');
    $('cabinet').innerHTML = s.cabinet.length ? s.cabinet.map(slot =>
      `<div class="slot"><b>${slot.station}站</b> ${slot.slot_id} · ${slot.material} · ${slot.date} ·
       <span class="tag ${slot.open?'READY':'WITHDRAWN'}">${slot.open?'柜位开放':'柜位关闭'}</span>` +
      slot.boxes.map(b=>` <span class="tag ${b.status}">${b.box_id} ${b.status}${b.taken_receipt?(' '+b.taken_receipt):''}</span>`).join('')
      + `</div>`).join('') : '<span class="dim">尚无柜位（CLI slot ensure / box add）</span>';
  } catch(e) { /* 错误已显示 */ }
}
function credPayload() {
  const text = $('credText').value.trim();
  if (text) return {cred_text: text};
  return {cred: $('credSelect').value};
}
async function doRedeem() {
  try {
    const r = await api('/api/redeem', {method:'POST', body: JSON.stringify({
      station:$('station').value, box_id:$('boxId').value.trim()||null,
      request_id:$('req').value.trim()||null, ...credPayload()})});
    showOut(r); await refreshState();
  } catch(e) {}
}
async function doBackorder() {
  try { const r = await api('/api/backorder',{method:'POST',body:JSON.stringify({station:$('station').value,...credPayload()})}); showOut(r); await refreshState(); } catch(e){}
}
async function doDefer() {
  try { const r = await api('/api/defer',{method:'POST',body:JSON.stringify({station:$('station').value,request_id:$('req').value.trim()||null,...credPayload()})}); showOut(r); } catch(e){}
}
async function doSync(st) {
  try { const r = await api('/api/sync',{method:'POST',body:JSON.stringify({station:st})}); showOut(r); await refreshState(); } catch(e){}
}
async function setLink(st, state) {
  try { const r = await api('/api/link',{method:'POST',body:JSON.stringify({station:st,state})}); showOut(r); await refreshState(); } catch(e){}
}
async function doReceipt() {
  const slip = $('slip').value.trim(); if (!slip) return;
  try { showOut(await api('/api/receipt?slip='+encodeURIComponent(slip))); } catch(e){}
}
async function doChainVerify() {
  try { showOut(await api('/api/chain-verify')); } catch(e){}
}
async function doMarker() {
  const m = $('marker').value.trim(); if (!m) return;
  try { showOut(await api('/api/marker?marker='+encodeURIComponent(m))); } catch(e){}
}
async function doReconcile() {
  try {
    const r = await api('/api/reconcile');
    const rep = r.report, s = rep.summary;
    let html = `<p class="dim">期次 ${s.period} · 链高度 #${s.chain_height} · 签发 ${s.markers_issued} · 交料 ${s.boxes_handed} 盒 · 欠料 ${s.backorders_open_or_recorded} · 双花 ${s.double_spend_markers.length}</p>`;
    html += '<table><tr><th>MARKER</th><th>料类</th><th>绑站</th><th>阶段</th><th>链兑</th><th>物理</th><th>欠料</th><th>回条</th></tr>';
    for (const row of rep.rows) {
      const slips = row.chain_redemptions.map(x=>x.receipt_no).concat(
        row.pending_offline_handover.map(x=>x.receipt+'(待传)'),
        row.conflict_events.map(x=>x.receipt+'(冲突)')).join(', ');
      html += `<tr><td>${row.marker}</td><td>${row.material}</td><td>${row.bind_station||'通用'}</td>
        <td>${row.phase}${row.double_spend?' ⚠️':''}</td><td>${row.chain_redemption_count}</td>
        <td><b>${row.physical_handover_count}</b></td><td>${row.backorder_count}</td><td>${slips}</td></tr>`;
    }
    html += '</table>';
    $('recon').innerHTML = html;
    showOut(r.summary);
  } catch(e){}
}
refreshState();
</script>
</body>
</html>
"""


class WebHandler(BaseHTTPRequestHandler):
    home: Home = None  # type: ignore[assignment]

    def log_message(self, fmt: str, *args: Any) -> None:  # 安静一点
        return

    # ---- 工具 -------------------------------------------------------
    def _json(self, obj: Any, status: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _html(self, text: str, status: int = 200) -> None:
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise WorkshopError("E_BAD_REQUEST", f"请求体不是 JSON：{exc}")
        if not isinstance(data, dict):
            raise WorkshopError("E_BAD_REQUEST", "请求体必须是 JSON 对象")
        return data

    def _cred_path(self, data: dict[str, Any]) -> str:
        """网页可传 cred 路径或 cred_text（票/JSON 文本）；文本落临时文件后复用账层。"""
        text = data.get("cred_text")
        if text:
            tmp = self.home.root / f".web_cred_{gen_id('TMP', 4)}.txt"
            tmp.write_text(str(text), encoding="utf-8")
            return str(tmp)
        cred = data.get("cred") or ""
        p = Path(cred)
        if not p.exists():
            for candidate in (self.home.root / cred, self.home.tickets_dir / cred,
                              self.home.tickets_dir / Path(cred).name):
                if candidate.exists():
                    return str(candidate)
        if not p.exists():
            raise WorkshopError("E_BAD_REQUEST", f"凭据文件不存在：{cred}")
        return str(p)

    # ---- 路由 -------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        try:
            if path == "/" or path == "/index.html":
                return self._html(INDEX_HTML)
            if path == "/api/state":
                chain = Chain(self.home)
                creds = []
                for f in sorted(self.home.tickets_dir.glob("*.cred.json")):
                    try:
                        c = json.loads(f.read_text(encoding="utf-8"))
                        creds.append({
                            "cred_file": str(f), "marker": c.get("marker"),
                            "material": c.get("material"), "material_name": c.get("material_name"),
                            "bind_station": c.get("bind_station"), "offline": c.get("offline"),
                            "deadline": c.get("deadline"),
                        })
                    except Exception:
                        continue
                return self._json({
                    "home": str(self.home.root),
                    "now": now_iso(),
                    "network": L.load_network(self.home),
                    "chain_verify": chain.verify().to_dict(),
                    "cabinet": L.inv.cabinet_status(self.home),
                    "credentials": creds,
                })
            if path == "/api/receipt":
                slip = (qs.get("slip") or [""])[0]
                return self._json(L.receipt_query(self.home, slip))
            if path == "/api/marker":
                marker = (qs.get("marker") or [""])[0]
                return self._json(L.chain_marker_timeline(self.home, marker))
            if path == "/api/chain-verify":
                return self._json(Chain(self.home).verify().to_dict())
            if path == "/api/reconcile":
                return self._json(L.reconcile(self.home))
            if path == "/favicon.ico":
                self.send_response(204); self.end_headers(); return
            return self._json({"ok": False, "code": "E_NOT_FOUND", "message": path}, 404)
        except WorkshopError as exc:
            return self._json({"ok": False, "code": exc.code, "message": exc.message, "details": exc.details}, 422)
        except Exception as exc:  # noqa: BLE001
            return self._json({"ok": False, "code": "E_WEB_INTERNAL", "message": f"{type(exc).__name__}: {exc}"}, 500)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        try:
            data = self._body()
            if parsed.path == "/api/redeem":
                cred_path = self._cred_path(data)
                res = L.redeem(
                    self.home, station=data.get("station", "B"), cred_path=cred_path,
                    box_id=data.get("box_id") or None, request_id=data.get("request_id") or None,
                )
                return self._json(res)
            if parsed.path == "/api/backorder":
                return self._json(L.register_backorder(
                    self.home, station=data.get("station", "B"), cred_path=self._cred_path(data)))
            if parsed.path == "/api/defer":
                return self._json(L.defer_intake(
                    self.home, station=data.get("station", "B"), cred_path=self._cred_path(data),
                    request_id=data.get("request_id") or None))
            if parsed.path == "/api/link":
                return self._json(L.set_link(self.home, data["station"], data["state"]))
            if parsed.path == "/api/sync":
                return self._json(L.sync_station(self.home, data["station"]))
            return self._json({"ok": False, "code": "E_NOT_FOUND", "message": parsed.path}, 404)
        except WorkshopError as exc:
            return self._json({"ok": False, "code": exc.code, "message": exc.message, "details": exc.details}, 422)
        except Exception as exc:  # noqa: BLE001
            return self._json({"ok": False, "code": "E_WEB_INTERNAL", "message": f"{type(exc).__name__}: {exc}"}, 500)


def serve(home: Home, host: str = "127.0.0.1", port: int = 8765) -> None:
    WebHandler.home = home  # type: ignore[attr-defined]
    httpd = ThreadingHTTPServer((host, port), WebHandler)
    print(f"柜面网页已启动：http://{host}:{port}  （账套 {home.root}，Ctrl+C 停止）")
    print("提示：网页与 CLI 共用同一领料账；本服务只监听本机回环地址。")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止柜面网页。")
    finally:
        httpd.server_close()
