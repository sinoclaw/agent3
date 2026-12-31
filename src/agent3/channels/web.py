"""Web UI for agent³ — stdlib-only HTTP server + single-page chat over TurnEngine.

No framework: ``ThreadingHTTPServer`` + a small JSON API + an inline HTML/JS page
(dark theme, chat bubbles, live status bar, chat approval buttons, session picker).

Endpoints::

    GET  /                  the single-page UI (HTML)
    GET  /api/info          {model, security, sessions, version}
    GET  /api/sessions      [{session, turns, cost_cny, tokens}] from the ledger
    POST /api/chat          {"session": "web:local", "message": "..."} -> 202 {"ok": true}
    GET  /api/state?session=S         {running, answer, error, approval, stats}
    POST /api/approve       {"session": S, "allow": true|false} -> resolves a pending ask

The turn runs in a worker thread; the page polls ``/api/state`` every 600ms while
``running`` is true.  Security ``ask`` decisions appear as an approval card and are
answered by ``/api/approve`` (timeout = deny, fail-closed).  Bind to 127.0.0.1 by
default; set ``--token`` (or ``AGENT3_WEB_TOKEN``) to require ``X-Agent3-Token``.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from ..infra import ledger
from ..infra.config import coerce_config
from .approval import PendingApproval

log = logging.getLogger("agent3.web")

INDEX_HTML = """<!doctype html>
<html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>agent³</title>
<style>
:root{--bg:#0f1115;--panel:#171a21;--line:#262b36;--text:#e6e8ee;--muted:#8b93a7;--accent:#7aa2f7;--user:#243044;--warn:#e0af68;--err:#f7768e;--ok:#9ece6a}
*{box-sizing:border-box}html,body{height:100%;margin:0}
body{background:var(--bg);color:var(--text);font:14px/1.55 ui-monospace,SFMono-Regular,Menlo,Consolas,"PingFang SC",monospace;display:flex;flex-direction:column}
header{display:flex;align-items:center;gap:12px;padding:10px 16px;border-bottom:1px solid var(--line);background:var(--panel)}
header .brand{font-weight:700;font-size:15px}header .meta{color:var(--muted);font-size:12px}
header select{margin-left:auto;background:var(--bg);color:var(--text);border:1px solid var(--line);border-radius:6px;padding:4px 8px}
#chat{flex:1;overflow-y:auto;padding:16px;display:flex;flex-direction:column;gap:10px}
.msg{max-width:78%;padding:8px 12px;border-radius:10px;white-space:pre-wrap;word-break:break-word}
.user{align-self:flex-end;background:var(--user);border:1px solid #31405a}
.assistant{align-self:flex-start;background:var(--panel);border:1px solid var(--line)}
.system{align-self:center;color:var(--muted);font-size:12px;background:transparent}
.approval{align-self:flex-start;background:#2a2214;border:1px solid var(--warn);max-width:78%;border-radius:10px;padding:10px 12px}
.approval pre{margin:6px 0;white-space:pre-wrap;font-size:12px;color:var(--warn)}
.approval button{margin-right:8px;padding:4px 12px;border-radius:6px;border:1px solid var(--line);cursor:pointer}
.approval .ok{background:#233524;color:var(--ok)}.approval .no{background:#3a1f25;color:var(--err)}
footer{border-top:1px solid var(--line);background:var(--panel);padding:8px 16px}
#status{color:var(--muted);font-size:12px;padding-bottom:6px;height:22px}
form{display:flex;gap:8px}
#input{flex:1;background:var(--bg);color:var(--text);border:1px solid var(--line);border-radius:8px;padding:9px 12px;font:inherit}
#send{background:var(--accent);color:#0b1020;border:0;border-radius:8px;padding:0 18px;font-weight:700;cursor:pointer}
#send:disabled{opacity:.5;cursor:default}
</style></head><body>
<header>
  <span class="brand">agent³</span><span class="meta" id="meta"></span>
  <select id="sessions" title="session"></select>
</header>
<div id="chat"></div>
<footer>
  <div id="status">就绪</div>
  <form id="form"><input id="input" autocomplete="off" placeholder="输入消息，回车发送">
  <button id="send" type="submit">发送</button></form>
</footer>
<script>
const $ = s => document.querySelector(s);
let session = localStorage.getItem("a3.session") || "web:local";
let approvalKey = "";
const seen = {};
function add(role, text) {
  const d = document.createElement("div");
  d.className = "msg " + role;
  d.textContent = text;
  $("#chat").appendChild(d);
  $("#chat").scrollTop = $("#chat").scrollHeight;
}
function setStatus(t) { $("#status").textContent = t; }
async function api(path, opts) { const r = await fetch(path, opts); return r.json(); }
function fmt(s) {
  return s ? `turns=${s.turns} tokens=${s.prompt_tokens}+${s.completion_tokens} ¥${(s.cost_cny || 0).toFixed(4)} tools=${s.tool_calls}` : "turns=0 tokens=0+0 ¥0.0000 tools=0";
}
async function refreshSessions() {
  const r = await api("/api/info");
  $("#meta").textContent = `model=${r.model} security=${r.security}`;
  const sel = $("#sessions"); const cur = session; sel.innerHTML = "";
  const list = (r.sessions || []).filter(s => s.session && s.session.startsWith("web:"));
  if (!list.find(s => s.session === session)) list.unshift({ session });
  for (const s of list) {
    const o = document.createElement("option");
    o.value = s.session;
    o.textContent = s.session + (s.turns ? ` (${s.turns}轮/¥${(s.cost_cny || 0).toFixed(3)})` : "");
    sel.appendChild(o);
  }
  sel.value = cur;
}
$("#sessions").onchange = e => {
  session = e.target.value;
  localStorage.setItem("a3.session", session);
  $("#chat").innerHTML = ""; approvalKey = "";
  add("system", "session: " + session);
};
function showApproval(a) {
  if (!a) { const el = $("#appr"); if (el) el.remove(); approvalKey = ""; return; }
  const key = JSON.stringify(a);
  if (key === approvalKey) return;
  approvalKey = key;
  const el = $("#appr"); if (el) el.remove();
  const d = document.createElement("div");
  d.className = "msg approval"; d.id = "appr";
  d.innerHTML = "<b>⚠ 需要确认一个操作</b><pre></pre><button class='ok'>同意 /approve</button><button class='no'>拒绝 /deny</button>";
  d.querySelector("pre").textContent = a.summary || a.tool;
  d.querySelector(".ok").onclick = () => resolveApproval(true);
  d.querySelector(".no").onclick = () => resolveApproval(false);
  $("#chat").appendChild(d);
  $("#chat").scrollTop = $("#chat").scrollHeight;
}
async function resolveApproval(allow) {
  await api("/api/approve", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ session, allow }) });
  showApproval(null);
  add("system", allow ? "✅ 已同意" : "❌ 已拒绝");
  refreshSessions();
}
async function poll() {
  try {
    const st = await api("/api/state?session=" + encodeURIComponent(session));
    const k = session;
    if (st.running) setStatus("⏳ 思考中… " + fmt(st.stats));
    else setStatus("就绪 · " + fmt(st.stats));
    $("#send").disabled = st.running;
    if (st.answer_seq && (seen[k + ":a"] || 0) !== st.answer_seq) {
      seen[k + ":a"] = st.answer_seq;
      add("assistant", st.answer);
      add("system", fmt(st.stats));
    }
    if (st.error_seq && (seen[k + ":e"] || 0) !== st.error_seq) {
      seen[k + ":e"] = st.error_seq;
      add("system", "✗ " + st.error);
    }
    showApproval(st.approval);
    if (st.answer_seq && !(seen[k + ":a"])) seen[k + ":a"] = st.answer_seq;
    if (st.error_seq && !(seen[k + ":e"])) seen[k + ":e"] = st.error_seq;
  } catch (e) { setStatus("连接断开…"); }
  setTimeout(poll, 600);
}
$("#form").onsubmit = async e => {
  e.preventDefault();
  const inp = $("#input"); const text = inp.value.trim();
  if (!text) return;
  inp.value = "";
  add("user", text);
  setStatus("⏳ 思考中…"); $("#send").disabled = true;
  const r = await api("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ session, message: text }) });
  if (!r.ok) { add("system", "✗ " + (r.error || "error")); $("#send").disabled = false; }
  else { setStatus("⏳ 思考中…"); }
  setTimeout(poll, 200);
};
refreshSessions(); add("system", "session: " + session); poll();
</script></body></html>
"""


class WebApprover:
    """Approver callback for the web UI: the page answers via POST /api/approve."""

    def __init__(self, timeout: float = 300.0) -> None:
        self.timeout = timeout
        self.pending: PendingApproval | None = None
        self.session: str | None = None
        self.lock = threading.Lock()

    def ask(self, tool: str, args: dict[str, Any], reason: str) -> bool:
        req = PendingApproval(tool, args or {}, reason)
        with self.lock:
            self.pending = req
        try:
            answered = req.event.wait(self.timeout)
        finally:
            with self.lock:
                self.pending = None
        return bool(req.approved) if answered else False

    def snapshot(self) -> dict[str, Any] | None:
        req = self.pending
        if req is None or req.event.is_set():
            return None
        return {"tool": req.tool, "summary": req.summary(), "args": req.args, "reason": req.reason}

    def resolve(self, allow: bool) -> bool:
        with self.lock:
            req = self.pending
            if req is None or req.event.is_set():
                return False
            req.approved = bool(allow)
            req.event.set()
            return True


def _processor_cls():
    from .gateway import Agent3Processor

    class WebProcessor(Agent3Processor):
        """Agent3Processor whose security approvals come from the web approver."""

        def _make_approver(self, key: str):
            if self.auto_approve:
                return lambda tool, args, reason: True
            approver = getattr(self, "web_approver", None)
            assert isinstance(approver, WebApprover)
            return approver.ask

    return WebProcessor


def make_web_processor(
    *,
    approver: WebApprover,
    model: str | None = None,
    memory_bank: str | None = None,
    memory_autosave: bool = False,
    security: str = "standard",
    output_dir: Any = "runs/web",
    workspace: Any = None,
    harness: Any = None,
    self_dir: Any = None,
    auto_approve: bool = False,
    allow_paths: Any = None,
) -> Any:
    cls = _processor_cls()
    proc = cls(
        model=model,
        memory_bank=memory_bank,
        memory_autosave=memory_autosave,
        security=security,
        output_dir=output_dir,
        workspace=workspace,
        harness=harness,
        self_dir=self_dir,
        auto_approve=auto_approve,
        allow_paths=allow_paths,
    )
    proc.web_approver = approver  # type: ignore[attr-defined]
    return proc


class WebApp:
    """State for the web UI: one in-flight turn per session + approval snapshot."""

    def __init__(
        self,
        processor: Any,
        *,
        approver: WebApprover | None = None,
        model: str = "",
        security: str = "",
    ) -> None:
        self.processor = processor
        self.approver = approver or WebApprover()
        self.model = model or getattr(processor, "model", "")
        self.security = security or getattr(processor, "security", "")
        self.lock = threading.Lock()
        self.runs: dict[str, dict[str, Any]] = {}

    # -- state helpers -----------------------------------------------------------
    def _stats(self, session: str) -> dict[str, Any]:
        rows = [
            r
            for r in ledger.read_ledger(getattr(self.processor, "output_dir", "."))
            if r.get("session") == session
        ]
        return ledger.summarize(rows)["total"]

    def _slot(self, session: str) -> dict[str, Any]:
        return self.runs.setdefault(
            session,
            {
                "running": False,
                "answer": "",
                "answer_seq": 0,
                "error": "",
                "error_seq": 0,
                "started": 0.0,
            },
        )

    def info(self) -> dict[str, Any]:
        from .. import __version__

        sessions = []
        rows = ledger.read_ledger(getattr(self.processor, "output_dir", "."))
        for key, s in ledger.summarize(rows)["sessions"].items():
            sessions.append(
                {
                    "session": key,
                    "turns": s["turns"],
                    "cost_cny": s["cost_cny"],
                    "tokens": s["prompt_tokens"] + s["completion_tokens"],
                }
            )
        return {
            "version": __version__,
            "model": self.model,
            "security": self.security,
            "sessions": sessions,
        }

    def state(self, session: str) -> dict[str, Any]:
        slot = self._slot(session)
        return {
            "session": session,
            "running": slot["running"],
            "answer": slot["answer"],
            "answer_seq": slot["answer_seq"],
            "error": slot["error"],
            "error_seq": slot["error_seq"],
            "elapsed": round(time.time() - slot["started"], 1) if slot["running"] else 0.0,
            "approval": self.approver.snapshot(),
            "stats": self._stats(session),
        }

    # -- actions -----------------------------------------------------------------
    def start_turn(self, session: str, message: str) -> tuple[bool, str]:
        session = (session or "web:local").strip() or "web:local"
        message = str(message or "").strip()
        if not message:
            return False, "empty message"
        slot = self._slot(session)
        with self.lock:
            if slot["running"]:
                return False, "busy: a turn is already running in this session"
            slot["running"] = True
            slot["started"] = time.time()
            slot["answer"] = ""
            slot["error"] = ""
        t = threading.Thread(target=self._run, args=(session, message), daemon=True)
        t.start()
        return True, ""

    def _run(self, session: str, message: str) -> None:
        slot = self._slot(session)
        try:
            answer = self.processor._run_turn(session, message)
            with self.lock:
                slot["answer"] = answer
                slot["answer_seq"] += 1
        except Exception as exc:
            log.exception("web turn failed session=%s", session)
            with self.lock:
                slot["error"] = f"{type(exc).__name__}: {exc}"
                slot["error_seq"] = slot.get("error_seq", 0) + 1
        finally:
            with self.lock:
                slot["running"] = False

    def approve(self, session: str, allow: bool) -> dict[str, Any]:
        return {"ok": self.approver.resolve(bool(allow))}


def make_handler(app: WebApp, token: str = ""):
    class Handler(BaseHTTPRequestHandler):
        server_version = "agent3-web"

        def log_message(self, format: str, *args: Any) -> None:
            log.info("%s - %s", self.address_string(), format % args)

        # -- helpers -------------------------------------------------------------
        def _authed(self) -> bool:
            if not token:
                return True
            q = parse_qs(urlparse(self.path).query)
            if (q.get("token") or [""])[0] == token:
                return True
            return self.headers.get("X-Agent3-Token", "") == token

        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, obj: Any) -> None:
            self._send(
                status,
                json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8",
            )

        def _body(self) -> dict[str, Any]:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b"{}"
            try:
                return json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                return {}

        # -- routes ----------------------------------------------------------------
        def do_GET(self) -> None:
            if not self._authed():
                self._json(401, {"error": "unauthorized"})
                return
            path = urlparse(self.path).path
            if path in ("/", "/index.html"):
                self._send(200, INDEX_HTML.encode("utf-8"), "text/html; charset=utf-8")
                return
            if path == "/api/info":
                self._json(200, app.info())
                return
            if path == "/api/sessions":
                self._json(200, {"sessions": app.info()["sessions"]})
                return
            if path == "/api/state":
                q = parse_qs(urlparse(self.path).query)
                self._json(200, app.state((q.get("session") or ["web:local"])[0]))
                return
            self._json(404, {"error": "not found"})

        def do_POST(self) -> None:
            if not self._authed():
                self._json(401, {"error": "unauthorized"})
                return
            path = urlparse(self.path).path
            data = self._body()
            if path == "/api/chat":
                ok, err = app.start_turn(
                    str(data.get("session") or "web:local"), str(data.get("message") or "")
                )
                self._json(202 if ok else 409, {"ok": ok, "error": err})
                return
            if path == "/api/approve":
                self._json(
                    200,
                    app.approve(str(data.get("session") or "web:local"), bool(data.get("allow"))),
                )
                return
            self._json(404, {"error": "not found"})

    return Handler


@dataclass(slots=True)
class WebServeConfig:
    """Options for :func:`serve_web` (pass a config object or individual keywords)."""

    model: str | None = None
    memory_bank: str | None = None
    memory_autosave: bool = False
    security: str = "standard"
    output_dir: Any = "runs/web"
    workspace: Any = None
    harness: Any = None
    self_dir: Any = None
    auto_approve: bool = False
    allow_paths: Any = None
    host: str = "127.0.0.1"
    port: int = 8765
    token: str = ""
    ready_callback: Any = None


def serve_web(*, config: WebServeConfig | None = None, **overrides: Any) -> None:
    """Build the processor + WebApp and serve until Ctrl-C."""
    cfg = coerce_config(WebServeConfig, config, overrides, "serve_web")
    token = cfg.token
    if not token:
        import os

        token = (os.environ.get("AGENT3_WEB_TOKEN") or "").strip()
    from ..infra.config import approval_timeout

    approver = WebApprover(timeout=approval_timeout())
    proc = make_web_processor(
        approver=approver,
        model=cfg.model,
        memory_bank=cfg.memory_bank,
        memory_autosave=cfg.memory_autosave,
        security=cfg.security,
        output_dir=cfg.output_dir,
        workspace=cfg.workspace,
        harness=cfg.harness,
        self_dir=cfg.self_dir,
        auto_approve=cfg.auto_approve,
        allow_paths=cfg.allow_paths,
    )
    app = WebApp(proc, approver=approver, model=cfg.model or proc.model, security=cfg.security)
    httpd = ThreadingHTTPServer((cfg.host, int(cfg.port)), make_handler(app, token))
    url = f"http://{cfg.host}:{httpd.server_address[1]}/"
    print(f"[web] agent³ web UI: {url}" + ("  (token required)" if token else ""))
    log.info("web ui listening on %s", url)
    if cfg.ready_callback is not None:
        cfg.ready_callback(httpd)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
