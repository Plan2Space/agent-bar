"""ollama.py — adaptador LOCAL_HTTP do Ollama (F2a): streaming, cancelamento, modelos reais e esforco so onde existe.

Tudo vem do servidor local, nada e presumido:
- modelos: `GET /api/tags` + `POST /api/show` por modelo. So entra quem anuncia `completion` (embedding nao conversa);
  ferramentas, imagens e contexto saem de `capabilities`/`model_info` do proprio Ollama;
- esforco: so para modelo que anuncia `thinking`, com os valores que o `/api/show` lista em `thinking.values`
  (booleanos viram "off"/"on"; valores de texto, como low/medium/high, passam como estao). Modelo sem thinking = [];
- conversa: `POST /api/chat` com `stream: true`; `message.thinking` vira evento "thought", `message.content` vira "text";
  o modelo confirmado e o `model` que o servidor devolve no fim do turno;
- cancelamento: fecha a resposta HTTP em curso (o Ollama para de gerar quando o cliente desconecta).

Nao ha processo filho (o servidor e do usuario): `owned_pids()` vazio e `process_env()` None. O historico da sessao
fica so na memoria do adaptador; o Ollama nao guarda sessao, entao `resume` e UNSUPPORTED. Ferramentas tambem ficam
UNSUPPORTED aqui, salvo com um executor do Studio (`tool_host`, P2S-LOCAL-EXECUTOR-SKETCHUP-POC):
- o Studio publica `tools` = so o que o `tool_host` declara; o perfil passa a listar so modelos que anunciam `tools`;
- `message.tool_calls` e juntado no stream e so validado depois do `done` (stream cortado = nada executa); texto que
  parece JSON de ferramenta nunca conta; inventada/malformada/duplicada e recusada sem chegar ao executor;
- cada chamada aceita vai ao `tool_host.run` com sessao, turno, modelo e digest; o resultado volta ao modelo como
  papel `tool` numa segunda rodada SEM `tools` (uma rodada de ferramenta por turno; nova chamada ali = TURN_LIMIT);
- `tool_calls` fica UNKNOWN ate uma chamada terminar `completed` neste adaptador; so entao SUPPORTED, com a prova.
"""
from __future__ import annotations

import base64
import concurrent.futures as cf
import hashlib
import itertools
import json
import logging
import socket
import threading
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from agent_bar.platform.adapter import (
    AdapterStatus,
    AgentEvent,
    CapabilityUnsupported,
    EffortRejected,
    ModelRejected,
    NotConnected,
    PromptFailed,
    PromptResult,
    ProviderAdapter,
    ProviderUnavailable,
    SessionNotFound,
    SessionRequest,
    load_images,
)
from agent_bar.platform.contracts import all_capabilities, capability
from agent_bar.platform.discovery import OLLAMA_DEFAULT
from agent_bar.platform.local_tools import (
    RefusedCall,
    ToolContext,
    normalize_tool_calls,
    refusal_result,
)
from agent_bar.platform.usage import from_ollama_done

Opener = Callable[..., Any]
log = logging.getLogger("agent_bar.platform.ollama")


def _text(s: str) -> list[dict]:
    return [{"type": "content", "content": {"type": "text", "text": s}}]


def effort_levels_from_show(show: dict) -> list[str]:
    """Niveis de esforco que o proprio Ollama anuncia para o modelo. Sem `thinking` nas capabilities = []."""
    if "thinking" not in (show.get("capabilities") or []):
        return []
    values = (show.get("thinking") or {}).get("values")
    if not isinstance(values, list) or not values:
        return ["off", "on"]                                                 # capability sem lista: o think booleano do /api/chat
    out = []
    for v in values:
        if isinstance(v, bool):
            out.append("on" if v else "off")
        elif isinstance(v, str) and v:
            out.append(v)
    return out


def _ollama_error(exc: urllib.error.HTTPError) -> str:
    """O campo `error` do corpo da resposta do Ollama, curto e numa linha (ex.: contexto excedido); vazio se não há."""
    try:
        msg = str(json.loads(exc.read(2048).decode("utf-8", "replace")).get("error") or "")
    except (OSError, ValueError, AttributeError):
        return ""
    msg = " ".join(msg.split())[:200]
    return f": {msg}" if msg else ""


def think_param(level: str | None) -> bool | str | None:
    if level is None:
        return None
    return {"off": False, "on": True}.get(level, level)


STREAM_TIMEOUT_S = 300                                                       # sem NADA no stream por este tempo = falha


def _silent_stream(seconds: float) -> str:
    return (f"o Ollama não mandou resposta em {seconds:.0f} s: o modelo pode estar carregando ou rodando em parte na "
            "CPU (GPU ocupada por outro programa?)")


class OllamaAdapter(ProviderAdapter):
    adapter_id = "ollama"
    supports_context_tokens = True                                            # options.num_ctx

    def __init__(self, endpoint: str = OLLAMA_DEFAULT, env: Any = None, opener: Opener = urllib.request.urlopen,
                 timeout: float = 10.0, tool_host: Any = None, preferred_model: str | None = None):
        self.tool_host = tool_host                                            # executor do Studio (None = Conversa)
        self.preferred_model = preferred_model
        self.on_permission = None                                             # canal de permissao do Chat (como o ACP)
        self._tool_proofs: dict[str, str] = {}                               # model@digest -> prova (chamada completed)
        self._in_tool: set[str] = set()                                       # sessoes com ferramenta rodando agora
        self._turns: dict[str, int] = {}
        self.endpoint = endpoint.rstrip("/")
        self.opener = opener
        self.timeout = timeout
        self.version: str | None = None
        self._connected = False
        self._models: dict[str, dict] = {}
        self._sessions: dict[str, dict] = {}
        self._history: dict[str, list[dict]] = {}
        self._num_ctx: dict[str, int] = {}                                    # sid -> options.num_ctx pedido
        # opcoes fixas de inferencia (ex.: benchmark: temperature/seed iguais para todos os modelos); vazio = padrao do
        # modelo, como antes. Vao para options do /api/chat e para ToolContext.inference (proveniencia)
        self.inference_options: dict[str, Any] = {}
        self._digests: dict[str, str] = {}                                    # model_id -> digest do /api/tags
        self._running: dict[str, dict] = {}                                   # sid -> {"resp": ..., "cancel": Event}
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self._pool = cf.ThreadPoolExecutor(max_workers=4, thread_name_prefix="ollama")
        self._verified_at: str | None = None

    # ------------------------------------------------------------------------------------------------ http
    def _get(self, path: str) -> dict:
        with self.opener(f"{self.endpoint}{path}", timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _post(self, path: str, body: dict, stream: bool = False, timeout: float | None = None):
        req = urllib.request.Request(f"{self.endpoint}{path}", json.dumps(body).encode("utf-8"),
                                     {"Content-Type": "application/json"})
        resp = self.opener(req, timeout=timeout or self.timeout)
        if stream:
            return resp
        with resp:
            return json.loads(resp.read().decode("utf-8"))

    # ------------------------------------------------------------------------------------------------ descricao
    def describe(self) -> dict:
        ev = f"ollama {self.version}" if self.version else "ollama (nao conectado)"
        v = self.version
        thinking = any(m["effort_levels"] for m in self._models.values())
        caps = all_capabilities(
            "UNKNOWN", "nao verificado",
            streaming=capability("SUPPORTED", f"{ev}: POST /api/chat stream=true", v),
            sessions=capability("SUPPORTED", "historico mantido pelo adaptador (o Ollama nao guarda sessao)", v),
            resume=capability("UNSUPPORTED", "o Ollama nao tem sessao no servidor", v),
            tool_calls=self._tool_capability(v),
            cancel=capability("SUPPORTED", f"{ev}: fechar a resposta HTTP interrompe a geracao", v),
            model_select=capability("SUPPORTED", f"{ev}: GET /api/tags + POST /api/show", v),
            effort_select=capability("SUPPORTED" if thinking else "UNSUPPORTED",
                                     f"{ev}: thinking.values do /api/show" if thinking else
                                     f"{ev}: nenhum modelo local anuncia thinking", v),
            images=capability("SUPPORTED" if any(m["images"] == "SUPPORTED" for m in self._models.values()) else "UNSUPPORTED",
                              f"{ev}: capabilities.vision do /api/show (imagem em base64 no /api/chat)", v),
        )
        if not self._connected and not self.version:
            caps = all_capabilities(method="nao verificado: desconectado")
        return {
            "schema": "p2s.provider.v1", "provider_id": "ollama", "display_name": "Ollama (local)",
            "provider_type": "LOCAL_HTTP", "adapter_id": self.adapter_id, "executable_path": None,
            "endpoint": self.endpoint, "version": self.version, "auth_status": "UNSUPPORTED",
            "connection_status": "CONNECTED" if self._connected else "DISCONNECTED",
            "capabilities": caps, "discovery_source": "endpoint configurado", "last_verified_at": self._verified_at,
            "cost_class": "local",
        }

    def _tool_capability(self, v: str | None) -> dict:
        if self.tool_host is None:
            return capability("UNSUPPORTED", "perfil Conversa: o Studio nao publica ferramentas para este adaptador", v)
        if not self._tool_proofs:
            return capability("UNKNOWN", f"executor publicado ({', '.join(sorted(self.tool_host.names()))}); "
                                         "nenhuma chamada executada com sucesso ainda", v)
        proofs = "; ".join(self._tool_proofs[k] for k in sorted(self._tool_proofs))
        return capability("SUPPORTED", f"so para {proofs}", v)

    def tool_calls_for(self, model_id: str) -> dict:
        """Capacidade `tool_calls` de UM modelo (SPEC §3.6/§11): SUPPORTED so se aquele model@digest ja executou uma
        chamada `completed` neste adaptador; a prova de um modelo nunca vale para outro."""
        v = self.version
        if self.tool_host is None:
            return capability("UNSUPPORTED", "perfil Conversa: o Studio nao publica ferramentas", v)
        key = f"{model_id}@{(self._digests.get(model_id) or '?')[:12]}"
        if key in self._tool_proofs:
            return capability("SUPPORTED", self._tool_proofs[key], v)
        return capability("UNKNOWN", f"{key}: nenhuma chamada executada com sucesso por este modelo", v)

    # ------------------------------------------------------------------------------------------------ ciclo de vida
    def connect(self, timeout: float = 30.0) -> None:
        if self._connected:
            return
        try:
            data = self._get("/api/version")
            tags = self._get("/api/tags")
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise ProviderUnavailable(f"servidor local nao respondeu em {self.endpoint}") from exc
        self.version = str(data.get("version") or "") or None
        self._models, self._digests = self._read_models(tags)
        self._verified_at = datetime.now(UTC).isoformat(timespec="seconds")
        self._connected = True

    def _read_models(self, tags: dict) -> tuple[dict[str, dict], dict[str, str]]:
        """Modelos de conversa e digests a partir do /api/tags + /api/show (nada fixo no codigo)."""
        models: dict[str, dict] = {}
        digests: dict[str, str] = {}
        for m in tags.get("models") or []:
            name = str(m.get("name") or m.get("model") or "")
            if not name:
                continue
            if m.get("digest"):
                digests[name] = str(m["digest"])                            # GET /api/tags: digest do blob instalado
            try:
                show = self._post("/api/show", {"model": name})
            except (urllib.error.URLError, OSError, ValueError):
                continue                                                     # sem /api/show nao ha evidencia: fica fora
            caps = show.get("capabilities") or []
            if "completion" not in caps:
                continue                                                     # embedding etc. nao conversa
            ctx = next((v for k, v in (show.get("model_info") or {}).items()
                        if k.endswith("context_length") and isinstance(v, int)), None)
            models[name] = {
                "schema": "p2s.model.v1", "model_id": name, "display_name": name, "provider_id": "ollama",
                "transport": "LOCAL_HTTP", "availability": "AVAILABLE",
                "tools": "SUPPORTED" if "tools" in caps else "UNSUPPORTED",
                "images": "SUPPORTED" if "vision" in caps else "UNSUPPORTED",
                "effort_levels": effort_levels_from_show(show), "limits": {"context_tokens": ctx},
                "source": "GET /api/tags + POST /api/show",
            }
        return models, {k: v for k, v in digests.items() if k in models}

    def refresh_models(self) -> dict:
        """LAB-10: rele o servidor sem desconectar. Devolve o que mudou: modelos novos, removidos e com digest novo
        (mesmo nome, outro blob: a prova de capacidade do digest antigo nao passa para o novo)."""
        self._need()
        try:
            tags = self._get("/api/tags")
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise ProviderUnavailable(f"servidor local nao respondeu em {self.endpoint}") from exc
        models, digests = self._read_models(tags)
        with self._lock:
            old_models, old_digests = self._models, self._digests
            self._models, self._digests = models, digests
            self._verified_at = datetime.now(UTC).isoformat(timespec="seconds")
        return {"added": sorted(set(models) - set(old_models)), "removed": sorted(set(old_models) - set(models)),
                "digest_changed": sorted(k for k in models if k in old_digests and digests.get(k) != old_digests[k])}

    def model_identity(self, model_id: str) -> dict:
        """LAB-10: identidade de UM modelo — provedor, adaptador, id, digest, o que o servidor ANUNCIA e o que foi
        COMPROVADO neste Studio. `model_version` fica None: o Ollama so da a tag (dentro do id) e o digest."""
        m = self._models.get(model_id)
        if m is None:
            raise ModelRejected(model_id)
        return {"schema": "p2s.model_identity.v1", "provider": "ollama", "adapter": self.adapter_id,
                "provider_version": self.version, "model_id": model_id, "model_version": None,
                "model_digest": self._digests.get(model_id),
                "announced": {"tools": m["tools"], "images": m["images"], "thinking": bool(m["effort_levels"]),
                              "context_tokens": (m.get("limits") or {}).get("context_tokens"),
                              "source": m["source"]},
                "proven": {"tool_calls": self.tool_calls_for(model_id)}, "verified_at": self._verified_at}

    def disconnect(self) -> None:
        with self._lock:
            running = list(self._running.values())
            self._connected = False
            self._sessions.clear()
            self._history.clear()
            tool_busy = bool(self._in_tool)
        for r in running:
            r["cancel"].set()
            self._close_resp(r)
        # ferramenta rodando (motor + SketchUp, minutos): nao esperar na thread da UI; o resultado ja e duravel no
        # registro do executor e o turno termina sozinho (cancelado) quando o motor acabar
        self._pool.shutdown(wait=not tool_busy, cancel_futures=True)
        self._pool = cf.ThreadPoolExecutor(max_workers=4, thread_name_prefix="ollama")

    def get_status(self) -> AdapterStatus:
        return AdapterStatus("CONNECTED" if self._connected else "DISCONNECTED", tuple(self._sessions),
                             f"{len(self._models)} modelo(s) de conversa" if self._connected else "")

    def _need(self) -> None:
        if not self._connected:
            raise NotConnected("ollama")

    # ------------------------------------------------------------------------------------------------ modelos
    def _offered(self) -> dict[str, dict]:
        """Com executor, so modelos que anunciam `tools` no /api/show (os outros ficam no perfil Conversa)."""
        if self.tool_host is None:
            return self._models
        return {k: m for k, m in self._models.items() if m["tools"] == "SUPPORTED"}

    def list_models(self) -> list[dict]:
        return [dict(m) for m in self._offered().values()]

    def list_effort_levels(self, model_id: str | None = None) -> list[str]:
        if not any(m["effort_levels"] for m in self._models.values()):
            return super().list_effort_levels(model_id)                      # CapabilityUnsupported
        model = self._models.get(model_id or self._default_model() or "")
        if model is None:
            raise ModelRejected(str(model_id))
        return list(model["effort_levels"])

    def _default_model(self) -> str | None:
        offered = self._offered()
        if self.preferred_model in offered:
            return self.preferred_model
        return next(iter(offered), None)

    def cpu_share(self, model_id: str) -> float | None:
        """Fração do modelo carregado que está na CPU, pelo /api/ps (size × size_vram). None = não carregado ou não deu
        para ler (nunca vira 0). Leitura local e barata; não carrega modelo."""
        try:
            data = self._get("/api/ps")
        except (OSError, ValueError):
            return None
        for m in data.get("models") or []:
            if model_id in (m.get("name"), m.get("model")):
                size, vram = m.get("size"), m.get("size_vram")
                if not isinstance(size, (int, float)) or not isinstance(vram, (int, float)) or size <= 0:
                    return None
                return round(max(0.0, (size - vram) / size), 2)
        return None

    def model_digest(self, model_id: str) -> str:
        self._need()
        d = self._digests.get(model_id)
        if not d:
            raise CapabilityUnsupported("model_digest", f"{model_id}: /api/tags sem digest")
        return d

    def loaded_context(self, model_id: str) -> int | None:
        """`context_length` com que o servidor carregou o modelo (/api/ps): o contexto EFETIVO, nao o pedido.
        None = nao carregado ou nao deu para ler. Leitura local e barata; nao carrega modelo."""
        try:
            data = self._get("/api/ps")
        except (OSError, ValueError):
            return None
        for m in data.get("models") or []:
            if model_id in (m.get("name"), m.get("model")):
                v = m.get("context_length")
                return v if isinstance(v, int) and v > 0 else None
        return None

    def unload(self, model_id: str) -> bool:
        """Descarrega o modelo da VRAM agora (`keep_alive: 0`). Sem isto o Ollama o mantem residente por 5 min depois
        do ultimo pedido, e o arbitro de GPU (GPU-RESOURCE-SAFETY) segura a lease seguinte ate a VRAM voltar.
        True = o servidor aceitou; nunca levanta (descarregar e higiene, nao muda o desfecho do job)."""
        try:
            self._post("/api/generate", {"model": model_id, "keep_alive": 0})
            return True
        except Exception:                                                     # noqa: BLE001 - higiene, nunca quebra o job
            return False

    # ------------------------------------------------------------------------------------------------ sessoes
    def create_session(self, request: SessionRequest) -> dict:
        self._need()
        model = request.model_id or self._default_model()
        if model is None and self.tool_host is not None:
            raise CapabilityUnsupported("tool_calls", "nenhum modelo local anuncia tools no /api/show; o Executor "
                                                      "local precisa de um (ex.: llama3.1:8b)")
        if model is None or model not in self._models:
            raise ModelRejected(str(request.model_id or "nenhum modelo de conversa no servidor"))
        if self.tool_host is not None and self._models[model]["tools"] != "SUPPORTED":
            raise CapabilityUnsupported("tool_calls", f"{model} nao anuncia tools no /api/show: use o perfil Conversa")
        levels = self._models[model]["effort_levels"]
        if request.effort is not None and request.effort not in levels:
            raise EffortRejected(f"{model} nao anuncia o esforco {request.effort!r} (anuncia {levels})")
        limit = (self._models[model].get("limits") or {}).get("context_tokens")
        ctx = request.context_tokens
        if ctx is not None and (ctx <= 0 or (limit and ctx > limit)):
            raise ModelRejected(f"{model}: contexto {ctx} fora do limite anunciado ({limit})")
        sid = f"ollama-{next(self._ids)}"
        rec = {
            "schema": "p2s.session.v1", "session_id": sid, "provider_id": "ollama",
            "model_requested": request.model_id, "model_accepted": model,          # /api/show confirmou que existe local
            "effort_requested": request.effort, "effort_accepted": request.effort,  # validado contra thinking.values
            "workspace": request.workspace,
            "links": {k: request.links.get(k) for k in ("spec", "issue", "pr", "run")},
            "state": "READY", "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        with self._lock:
            self._sessions[sid] = rec
            self._history[sid] = []
            if ctx is not None:                                               # fora do Session v1: só vira num_ctx
                self._num_ctx[sid] = ctx
        return dict(rec)

    def send_prompt(self, session_id: str, text: str, on_event, images=()) -> cf.Future:
        self._need()
        payloads = []
        if images:                                                           # antes de reservar o turno: recusa limpa
            if session_id not in self._sessions:
                raise SessionNotFound(session_id)
            model = self._sessions[session_id]["model_accepted"]
            if self._models.get(model, {}).get("images") != "SUPPORTED":
                raise CapabilityUnsupported("images", f"{model} nao anuncia vision no /api/show")
            payloads = load_images(images)
        with self._lock:
            if session_id not in self._sessions:
                raise SessionNotFound(session_id)
            if session_id in self._running:
                raise PromptFailed("ja ha um turno em curso nesta sessao")
            run = {"resp": None, "cancel": threading.Event(), "turn_id": uuid.uuid4().hex}
            self._running[session_id] = run
        rec = self._sessions[session_id]
        messages = [*self._history[session_id], {"role": "user", "content": text}]   # historico: so o texto
        sent = [*messages[:-1], {**messages[-1], "images": [base64.b64encode(p.data).decode("ascii") for p in payloads]}] \
            if payloads else messages                                        # a imagem vai so neste turno
        body: dict = {"model": rec["model_accepted"], "messages": sent, "stream": True}
        options = dict(self.inference_options)
        if self._num_ctx.get(session_id):
            options["num_ctx"] = self._num_ctx[session_id]
        if options:
            body["options"] = options
        think =think_param(rec["effort_accepted"])
        if think is not None:
            body["think"] = think
        if self.tool_host is not None:
            body["tools"] = self.tool_host.specs()
            system = getattr(self.tool_host, "system_prompt", None)
            if system is not None:                                            # descreve a ferramenta REAL; fora do historico
                body["messages"] = [{"role": "system", "content": system()}, *body["messages"]]
            with self._lock:
                self._turns[session_id] = self._turns.get(session_id, 0) + 1

        def work() -> PromptResult:
            try:
                return self._stream(session_id, run, body, messages, on_event)
            finally:
                with self._lock:
                    self._running.pop(session_id, None)
        return self._pool.submit(work)

    def _stream(self, sid: str, run: dict, body: dict, messages: list[dict], on_event) -> PromptResult:
        once = self._stream_once(run, body, on_event)
        if once is None:
            return PromptResult("cancelled")
        confirmed, text, raw_calls = once
        if self.tool_host is not None and raw_calls and confirmed != str(body.get("model") or ""):
            # o servidor diz ter respondido com OUTRO modelo: nenhuma ferramenta roda sob o nome pedido (LAB-22)
            for i, raw in enumerate(raw_calls):
                fn = raw.get("function") if isinstance(raw, dict) else None
                cid = str(raw.get("id") or f"mismatch-{i}") if isinstance(raw, dict) else f"mismatch-{i}"
                self._emit_refusal(RefusedCall(cid, str(fn.get("name") or "") if isinstance(fn, dict) else "",
                                               "MODEL_MISMATCH", f"pedido a {body.get('model')!r}, respondido por "
                                                                 f"{confirmed!r}: nada executado"), on_event)
            raw_calls = []
        turn_msgs: list[dict] = [{"role": "assistant", "content": text}]
        if self.tool_host is not None and raw_calls:
            assistant = {"role": "assistant", "content": text, "tool_calls": raw_calls}
            tool_msgs, results = self._run_tools(sid, run, body, raw_calls, on_event)
            turn_msgs = [assistant, *tool_msgs]
            final = getattr(self.tool_host, "final_text", None)
            if final is not None:                                             # o Studio escreve o desfecho (motor), nao o modelo
                text2 = final(results)
                on_event(AgentEvent("text", text2))
                turn_msgs.append({"role": "assistant", "content": text2})
                self._remember(sid, messages, turn_msgs)
                rec = self._sessions.get(sid) or {}
                return PromptResult("cancelled" if run["cancel"].is_set() else "end_turn", str(confirmed),
                                    rec.get("effort_accepted"))
            follow = {k: v for k, v in body.items() if k != "tools"}             # 1 rodada de ferramenta por turno
            follow["messages"] = [*body["messages"], assistant, *tool_msgs]
            once = None if run["cancel"].is_set() else self._stream_once(run, follow, on_event)
            if once is None:
                self._remember(sid, messages, turn_msgs)                       # a ferramenta ja rodou: fica no historico
                return PromptResult("cancelled")
            confirmed, text2, again = once
            for i, raw in enumerate(again):                                   # o modelo pediu de novo: nao executa
                fn = raw.get("function") if isinstance(raw, dict) else None
                name = str(fn.get("name") or "") if isinstance(fn, dict) else ""
                cid = str(raw.get("id") or f"limit-{i}") if isinstance(raw, dict) else f"limit-{i}"
                self._emit_refusal(RefusedCall(cid, name, "TURN_LIMIT",
                                               "uma rodada de ferramenta por turno: chamada nao executada"), on_event)
            turn_msgs.append({"role": "assistant", "content": text2})
        elif raw_calls:
            log.info("tool_calls ignorados: perfil Conversa nao publica ferramentas")
        self._remember(sid, messages, turn_msgs)
        rec = self._sessions.get(sid) or {}
        return PromptResult("end_turn", str(confirmed), rec.get("effort_accepted"))

    def _remember(self, sid: str, messages: list[dict], turn_msgs: list[dict]) -> None:
        with self._lock:
            if sid in self._history:                                         # so turno completo entra no historico
                self._history[sid] = [*messages, *turn_msgs]

    def _run_tools(self, sid: str, run: dict, body: dict, raw_calls: list, on_event) -> tuple[list[dict], list[dict]]:
        """Valida as chamadas do turno e entrega as aceitas ao executor do Studio. Devolve (mensagens `tool`,
        resultados na ordem: recusas primeiro, depois as executadas)."""
        turn = self._turns.get(sid, 0)
        calls, refused = normalize_tool_calls(raw_calls, self.tool_host.names(), turn)
        model = str(body.get("model") or "")
        ctx = ToolContext(session_id=sid, turn=turn, turn_id=str(run.get("turn_id") or uuid.uuid4().hex),
                          model_id=model, model_digest=self._digests.get(model),
                          provider_version=self.version, workspace=(self._sessions.get(sid) or {}).get("workspace"),
                          on_permission=self.on_permission, cancel=run["cancel"],
                          provider="ollama", adapter=self.adapter_id, prompt_sha256=self._prompt_hash(body),
                          inference={"think": body.get("think"), "num_ctx": (body.get("options") or {}).get("num_ctx"),
                                     "temperature": (body.get("options") or {}).get("temperature"),
                                     "seed": (body.get("options") or {}).get("seed")},
                          emit=lambda kind, data: on_event(AgentEvent(kind, str(data.get("title") or ""), dict(data))))
        out: list[dict] = []
        results: list[dict] = []
        for r in refused:
            self._emit_refusal(r, on_event)
            results.append(refusal_result(r))
            out.append({"role": "tool", "tool_name": r.name, "content": json.dumps(results[-1], ensure_ascii=False)})
        for c in calls:
            with self._lock:
                self._in_tool.add(sid)
            try:
                res = self.tool_host.run(c, ctx)
            except Exception as exc:                                          # noqa: BLE001 - vira resultado tipado
                log.exception("executor falhou em %s", c.name)
                res = {"status": "failed", "error": {"code": "EXECUTOR_ERROR", "message": type(exc).__name__}}
                on_event(AgentEvent("tool_update", "", {"toolCallId": c.call_id, "status": "failed",
                                                         "content": _text(f"EXECUTOR_ERROR: {type(exc).__name__}")}))
            finally:
                with self._lock:
                    self._in_tool.discard(sid)
            key = f"{model}@{(ctx.model_digest or '?')[:12]}"
            if res.get("status") == "completed" and key not in self._tool_proofs:
                self._tool_proofs[key] = f"{key}: tool_call executado -> {c.name} (run {res.get('run_id')})"
            results.append(res)
            view = getattr(self.tool_host, "model_view", None)                 # o modelo recebe o essencial
            shown = view(res) if view is not None else res
            content = shown if isinstance(shown, str) else json.dumps(shown, ensure_ascii=False, default=str)
            out.append({"role": "tool", "tool_name": c.name, "content": content})
        return out, results

    @staticmethod
    def _prompt_hash(body: dict) -> str | None:
        """sha256 do ultimo texto do usuario do envio (o prompt em si nao vai para a proveniencia)."""
        text = next((m.get("content") for m in reversed(body.get("messages") or []) if m.get("role") == "user"), None)
        return hashlib.sha256(str(text).encode("utf-8")).hexdigest() if text is not None else None

    @staticmethod
    def _emit_refusal(r: RefusedCall, on_event) -> None:
        on_event(AgentEvent("tool_update", "", {"toolCallId": r.call_id, "title": f"ferramenta recusada: {r.name or '?'}",
                                                 "kind": "other", "status": "failed", "rawInput": dict(r.raw),
                                                 "content": _text(f"{r.code}: {r.reason}")}))

    def _stream_once(self, run: dict, body: dict, on_event) -> tuple[str, str, list] | None:
        """Uma ida ao /api/chat. None = cancelado; (modelo confirmado, texto, tool_calls brutos do turno completo)."""
        text: list[str] = []
        calls: list = []
        confirmed = None
        try:
            resp = self._post("/api/chat", body, stream=True, timeout=STREAM_TIMEOUT_S)
        except urllib.error.HTTPError as exc:
            hint = " — o Ollama não conseguiu iniciar o modelo (GPU ou memória)" if exc.code >= 500 else ""
            raise PromptFailed(f"o Ollama devolveu erro HTTP {exc.code}{_ollama_error(exc)}{hint}") from None
        except (urllib.error.URLError, OSError) as exc:
            if run["cancel"].is_set():
                return None
            if isinstance(exc, (socket.timeout, TimeoutError)) or isinstance(getattr(exc, "reason", None),
                                                                              (socket.timeout, TimeoutError)):
                raise PromptFailed(_silent_stream(STREAM_TIMEOUT_S)) from exc
            raise PromptFailed("o Ollama local não respondeu (o serviço está no ar?)") from exc
        run["resp"] = resp
        if run["cancel"].is_set():
            self._close_resp(run)
            return None
        try:
            for raw in resp:
                if run["cancel"].is_set():
                    break
                line = raw.strip()
                if not line:
                    continue
                msg = json.loads(line.decode("utf-8"))
                if msg.get("error"):
                    raise PromptFailed("o servidor devolveu erro no stream")
                part = msg.get("message") or {}
                if part.get("thinking"):
                    on_event(AgentEvent("thought", str(part["thinking"])))
                if isinstance(part.get("tool_calls"), list):          # juntado; validado so apos o done
                    calls.extend(part["tool_calls"])
                if part.get("content"):
                    text.append(str(part["content"]))
                    on_event(AgentEvent("text", str(part["content"])))
                if msg.get("done"):
                    confirmed = msg.get("model")
                    model = str(confirmed or body.get("model") or "")
                    max_ctx = ((self._models.get(body.get("model")) or {}).get("limits") or {}).get("context_tokens")
                    snap = from_ollama_done(msg, provider_id="ollama", model_id=model, model_max_context=max_ctx,
                                            num_ctx=(body.get("options") or {}).get("num_ctx"))
                    on_event(AgentEvent("usage", "", snap.to_dict()))           # F6: contadores reais do turno
                    break
        except (socket.timeout, TimeoutError):
            if not run["cancel"].is_set():
                raise PromptFailed(_silent_stream(STREAM_TIMEOUT_S)) from None
        except (OSError, ValueError, AttributeError):
            if not run["cancel"].is_set():
                raise PromptFailed("stream interrompido") from None
        finally:
            self._close_resp(run)
        if run["cancel"].is_set():
            return None
        if confirmed is None:
            raise PromptFailed("stream terminou sem done")
        return str(confirmed), "".join(text), calls

    @staticmethod
    def _close_resp(run: dict) -> None:
        resp = run.get("resp")
        if resp is not None:
            try:
                resp.close()
            except Exception:                                                 # noqa: BLE001 - fechar e o melhor esforco
                pass

    def cancel(self, session_id: str) -> None:
        self._need()
        if session_id not in self._sessions:
            raise SessionNotFound(session_id)
        with self._lock:
            run = self._running.get(session_id)
        if run is not None:
            run["cancel"].set()
            self._close_resp(run)

    def close_session(self, session_id: str) -> None:
        """Interrompe o turno em curso (se houver) e esquece a sessao e o historico dela."""
        self._need()
        if session_id not in self._sessions:
            raise SessionNotFound(session_id)
        self.cancel(session_id)
        with self._lock:
            self._sessions.pop(session_id, None)
            self._history.pop(session_id, None)
            self._num_ctx.pop(session_id, None)
