"""Agente ACP falso por stdio, para os testes de contrato do cockpit (sem rede, sem LLM).

O comportamento do `session/prompt` e escolhido pela primeira palavra do texto:
  echo N     -> N chunks "c0 ", "c1 ", ... e stopReason end_turn
  env        -> um chunk com o JSON ordenado das CHAVES do ambiente recebido
  caps       -> um chunk com o JSON das clientCapabilities recebidas no initialize
  mcp        -> um chunk com o JSON dos mcpServers recebidos no session/new (ou session/load)
  perm       -> tool_call + session/request_permission; chunk "outcome=<selected:ID|cancelled>"; tool_call_update
  slow       -> chunks a cada 50 ms ate session/cancel -> stopReason cancelled
  garbage    -> uma linha invalida, depois um chunk "after-garbage"
  die        -> sai com codigo 3 no meio do prompt (sem responder)
  spawn      -> inicia um neto (python dormindo 120 s) e manda o PID dele num chunk
  tools      -> tool_call + 3 tool_call_update do mesmo toolCallId + plan + thought
  unknown    -> um session/update com sessionUpdate desconhecido, depois end_turn
  askfs      -> pede fs/read_text_file ao cliente e manda o erro recebido num chunk
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time

_wlock = threading.Lock()
_waiting: dict[int, dict] = {}
_events: dict[int, threading.Event] = {}
_cancelled: set[str] = set()
_caps: dict = {}
_mcp: list = []                                      # mcpServers do ultimo session/new|load (UX-12)
_next = [1000]
_sessions = [0]
_closed_sessions: set[str] = set()


def send(msg: dict) -> None:
    with _wlock:
        sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def raw(line: str) -> None:
    with _wlock:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()


# configOptions no formato do claude-agent-acp 0.109: o esforco depende do modelo (fake-mini nao tem esforco)
_config = {"model": "default", "effort": "default"}
_EFFORTS = {"default": ["default", "low", "high"], "fake-pro": ["default", "low", "high", "max"], "fake-mini": []}


def config_options() -> list[dict]:
    opts = [{"id": "model", "name": "Model", "category": "model", "type": "select", "currentValue": _config["model"],
             "options": [{"value": "default", "name": "Default (recommended)", "description": "Fake Pro"},
                         {"value": "fake-pro", "name": "Fake Pro"}, {"value": "fake-mini", "name": "Fake Mini"}]}]
    efforts = _EFFORTS[_config["model"]]
    if efforts:
        opts.append({"id": "effort", "name": "Effort", "category": "thought_level", "type": "select",
                     "currentValue": _config["effort"], "options": [{"value": e, "name": e.title()} for e in efforts]})
    return opts


def set_config(rid, params: dict) -> None:
    cid, value = params.get("configId"), params.get("value")
    if os.environ.get("AGENT_BAR_FAKE_CONFIG_SILENT"):                       # agente que nao confirma (resposta vazia)
        send({"jsonrpc": "2.0", "id": rid, "result": {}})
        return
    if cid == os.environ.get("AGENT_BAR_FAKE_CONFIG_INTERNAL"):              # A9: erro do SERVIÇO nesta config (não recusa)
        details = {"transient": "529 Overloaded",
                   "permanent": "provider offers no compatible Claude models"}[os.environ.get("AGENT_BAR_FAKE_CONFIG_INTERNAL_KIND", "transient")]
        send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32603, "message": "Internal error", "data": {"details": details}}})
        return
    allowed = {o["id"]: [x["value"] for x in o["options"]] for o in config_options()}
    if cid not in allowed or value not in allowed[cid]:
        send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": f"invalid {cid}={value}"}})
        return
    _config[cid] = value
    if cid == "model" and _config["effort"] not in (_EFFORTS[value] or ["default"]):
        _config["effort"] = "default"
    send({"jsonrpc": "2.0", "id": rid, "result": {"configOptions": config_options()}})


def update(sid: str, upd: dict) -> None:
    send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": upd}})


def chunk(sid: str, text: str, kind: str = "agent_message_chunk") -> None:
    update(sid, {"sessionUpdate": kind, "content": {"type": "text", "text": text}})


def ask(method: str, params: dict) -> dict:
    _next[0] += 1
    rid = _next[0]
    ev = threading.Event()
    _events[rid] = ev
    send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
    ev.wait(30)
    return _waiting.pop(rid, {})


_mode: dict[str, str] = {}                               # modo corrente por sessao (o bypassPermissions nao pede)


def handle_prompt(rid: int, params: dict) -> None:
    sid = params["sessionId"]
    text = " ".join(b.get("text", "") for b in params.get("prompt", []) if b.get("type") == "text").strip()
    pics = [b for b in params.get("prompt", []) if b.get("type") == "image"]
    if pics:                                                 # recebeu bloco de imagem ACP: diz o que chegou
        chunk(sid, "imagens=" + ",".join(f"{b.get('mimeType')}:{len(b.get('data', ''))}" for b in pics))
    word, _, rest = text.partition(" ")
    reason = "end_turn"
    for kw, w in (("STUB-SLEEP", "sleep"), ("STUB-SLOW", "slow"), ("STUB-PERM", "perm"), ("STUB-PERMRM", "permrm"),
                   ("STUB-FAIL", "die")):
        if kw in text:                                       # gatilhos em qualquer lugar do prompt (etapas de fluxo)
            word = w
    if "ECHO-PROMPT" in text:                                # devolve o texto EXATO recebido (teste da biblioteca)
        word = "echo-prompt"
        chunk(sid, text)
    if word == "whoami":                                     # o que o agente REALMENTE esta usando
        chunk(sid, f"model={_config['model']} effort={_config['effort'] if _EFFORTS[_config['model']] else '-'}")
    if word == "echo":
        for i in range(int(rest or "3")):
            chunk(sid, f"c{i} ")
    elif word == "env":
        chunk(sid, json.dumps(sorted(os.environ)))
    elif word == "mcp":
        chunk(sid, json.dumps(_mcp, sort_keys=True))
    elif word == "caps":
        chunk(sid, json.dumps(_caps, sort_keys=True))
    elif word in ("perm", "permrm", "permmerge") and _mode.get(sid) == "bypassPermissions":
        # como o Claude Code: no bypassPermissions do PROPRIO agente a ferramenta roda sem session/request_permission
        tc = {"toolCallId": "t1", "title": "Run rm", "kind": "execute", "status": "pending"}
        update(sid, {"sessionUpdate": "tool_call", **tc})
        chunk(sid, "outcome=ran-without-request")
        update(sid, {"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "completed"})
    elif word in ("perm", "permrm", "permmerge"):
        tc = {"toolCallId": "t1", "title": "Run rm", "kind": "execute", "status": "pending"}
        if word == "permrm":                                 # pedido irreversivel de verdade (rm -rf)
            tc["rawInput"] = {"command": "rm -rf build"}
        if word == "permmerge":                              # merge de PR pelo terminal do agente
            tc["title"] = "Run gh pr merge"
            tc["rawInput"] = {"command": "gh pr merge 7 --repo o/r --merge"}
        update(sid, {"sessionUpdate": "tool_call", **tc})
        res = ask("session/request_permission", {"sessionId": sid, "toolCall": tc, "options": [
            {"optionId": "allow", "name": "Allow", "kind": "allow_once"},
            {"optionId": "always", "name": "Always", "kind": "allow_always"},
            {"optionId": "reject", "name": "Reject", "kind": "reject_once"}]})
        out = (res.get("result") or {}).get("outcome") or {}
        label = f"selected:{out.get('optionId')}" if out.get("outcome") == "selected" else str(out.get("outcome"))
        chunk(sid, f"outcome={label}")
        update(sid, {"sessionUpdate": "tool_call_update", "toolCallId": "t1",
                     "status": "completed" if label == "selected:allow" else "failed"})
    elif word == "slow":
        for i in range(400):
            if sid in _cancelled:
                reason = "cancelled"
                break
            chunk(sid, f"s{i} ")
            time.sleep(0.05)
    elif word == "garbage":
        raw("{this is not json")
        chunk(sid, "after-garbage")
    elif word == "die":
        chunk(sid, "dying")
        os._exit(3)
    elif word == "spawn":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        chunk(sid, str(child.pid))
    elif word == "tools":
        update(sid, {"sessionUpdate": "tool_call", "toolCallId": "x", "title": "Read a.py", "kind": "read",
                     "status": "pending"})
        for st in ("in_progress", "in_progress", "completed"):
            update(sid, {"sessionUpdate": "tool_call_update", "toolCallId": "x", "status": st})
        update(sid, {"sessionUpdate": "plan", "entries": [{"content": "ler", "priority": "high", "status": "completed"}]})
        chunk(sid, "hmm", kind="agent_thought_chunk")
    elif word == "sleep":
        time.sleep(0.6)
        chunk(sid, "slept")
    elif word == "unknown":
        update(sid, {"sessionUpdate": "something_new", "x": 1})
    elif word == "usage":                                    # F6: como o claude-agent-acp informa uso
        update(sid, {"sessionUpdate": "usage_update", "used": 41200, "size": 200000,
                     "_meta": {"_claude/model": "claude-opus-5-5"}})
        chunk(sid, "ok")
        update(sid, {"sessionUpdate": "usage_update", "used": 41950, "size": 200000, "_meta": {
            "_claude/model": "claude-opus-5-5",
            "_claude/rateLimit": {"status": "allowed", "unifiedWindows": {
                "five_hour": {"utilization": 0.16, "resetsAt": 1795421400, "status": "allowed"},
                "seven_day": {"utilization": 0.42, "resetsAt": 1795716000, "status": "allowed"}}}}})
        update(sid, {"sessionUpdate": "usage_update", "used": 41950, "size": 200000,
                     "cost": {"amount": 0.0312, "currency": "USD"}, "_meta": {"_claude/model": "claude-opus-5-5"}})
    elif word == "askfs":
        res = ask("fs/read_text_file", {"sessionId": sid, "path": "C:/x.txt"})
        chunk(sid, json.dumps(res.get("error", {}).get("code")))
    elif word == "acentos":
        chunk(sid, "ação é ü ✓")
    _cancelled.discard(sid)
    result = {"stopReason": reason}
    if word == "usage":                                      # F6: usage acumulado da sessao, como o claude-agent-acp
        result["usage"] = {"inputTokens": 1200, "outputTokens": 340, "cachedReadTokens": 38000,
                           "cachedWriteTokens": 2400, "totalTokens": 41940}
        result["_meta"] = {"quota": {"model_usage": [
            {"model": "claude-haiku-5-5", "token_count": {"totalTokens": 1189, "inputTokens": 1173, "outputTokens": 16}},
            {"model": "claude-opus-5-5", "token_count": {"totalTokens": 41940, "inputTokens": 1200, "outputTokens": 340}}]}}
    send({"jsonrpc": "2.0", "id": rid, "result": result})


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")                # ACP e UTF-8 (o padrao do Windows e cp1252)
    sys.stdin.reconfigure(encoding="utf-8")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        method, rid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
        if method is None:                                       # resposta a um pedido nosso
            _waiting[rid] = msg
            ev = _events.pop(rid, None)
            if ev:
                ev.set()
        elif method == "initialize":
            _caps.update(params.get("clientCapabilities") or {})
            send({"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": 1,
                                                          "agentCapabilities": {"loadSession": True, "sessionCapabilities": {"close": {}},
                                                          "promptCapabilities": {"image": bool(os.environ.get("AGENT_BAR_FAKE_IMAGES"))}}, "authMethods": []}})
        elif method == "session/new":
            _mcp[:] = params.get("mcpServers") or []
            # AGENT_BAR_FAKE_START_MODE simula o claude-agent-acp 0.109, que abre a sessao em "auto"
            available = [{"id": "default", "name": "Ask"}, {"id": "acceptEdits", "name": "Accept edits"},
                         {"id": "plan", "name": "Plan"}, {"id": "auto", "name": "Auto"},
                         {"id": "bypassPermissions", "name": "Bypass"}]
            if os.environ.get("AGENT_BAR_FAKE_NO_SAFE_MODE"):
                available = [m for m in available if m["id"] != "default"]
            _sessions[0] += 1                                # s-1, s-2...: varias sessoes no mesmo processo
            new_sid = f"s-{_sessions[0]}"
            state = os.environ.get("AGENT_BAR_FAKE_STATE_DIR")
            if state:                                        # sessoes "em disco": sobrevivem ao processo, ids unicos
                new_sid = f"s-{os.getpid()}-{_sessions[0]}"
                open(os.path.join(state, new_sid), "w").close()
            _mode[new_sid] = os.environ.get("AGENT_BAR_FAKE_START_MODE", "default")
            send({"jsonrpc": "2.0", "id": rid, "result": {"sessionId": new_sid, "modes": {
                "currentModeId": os.environ.get("AGENT_BAR_FAKE_START_MODE", "default"), "availableModes": available},
                "configOptions": config_options()}})
        elif method == "session/set_config_option":
            set_config(rid, params)
        elif method == "session/close":
            _closed_sessions.add(params.get("sessionId", ""))
            send({"jsonrpc": "2.0", "id": rid, "result": {}})
        elif method == "session/load":
            _mcp[:] = params.get("mcpServers") or []
            state = os.environ.get("AGENT_BAR_FAKE_STATE_DIR")
            if state and not os.path.exists(os.path.join(state, str(params.get("sessionId", "")))):
                send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32002, "message": "Session not found"}})
            else:                                            # sem AGENT_BAR_FAKE_STATE_DIR: aceita qualquer id (legado)
                send({"jsonrpc": "2.0", "id": rid, "result": {"configOptions": config_options()}})
        elif method == "session/set_mode":
            _mode[params["sessionId"]] = params["modeId"]
            update(params["sessionId"], {"sessionUpdate": "current_mode_update", "currentModeId": params["modeId"]})
            send({"jsonrpc": "2.0", "id": rid, "result": {}})
        elif method == "session/prompt":
            threading.Thread(target=handle_prompt, args=(rid, params), daemon=True).start()
        elif method == "session/cancel":
            _cancelled.add(params.get("sessionId", ""))
        elif rid is not None:
            send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "no"}})


if __name__ == "__main__":
    main()
