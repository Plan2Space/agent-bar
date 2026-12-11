"""Fase 1, Frente B: B-06 (texto de voz/ajudante nunca é enviado sozinho) e B-01 (rascunho salvo por conversa).

Offscreen; skip sem PySide6. O agente é um cliente falso que registra cada `prompt()`: qualquer envio aparece na lista.
"""
from __future__ import annotations

import concurrent.futures as cf
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
QtCore = pytest.importorskip("PySide6.QtCore")
QtGui = pytest.importorskip("PySide6.QtGui")

from agent_bar.cockpit.profiles import AgentProfile  # noqa: E402
from agent_bar.cockpit.store import ChatStore  # noqa: E402
from agent_bar.cockpit.ui.chat import ChatView  # noqa: E402

_APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _done(value=None) -> cf.Future:
    f: cf.Future = cf.Future()
    f.set_result(value)
    return f


class RecordingClient:
    """Superfície mínima do AcpClient que o ChatView usa; `prompts` guarda cada envio."""

    instances: list[RecordingClient] = []

    def __init__(self, *_a, **_kw) -> None:
        self.prompts: list[str] = []
        self.session_id = "s1"
        self.modes: dict = {}
        self.config_options: list = []
        self.pid = None
        self.alive = True
        RecordingClient.instances.append(self)

    def connect(self, resume_session=None):
        return _done({"session_id": "s1", "modes": {}, "loaded": False, "mode_forced_from": None, "safe_mode": True,
                      "config_options": []})

    def prompt(self, text: str):
        self.prompts.append(text)
        return cf.Future()                                                   # turno nunca termina: o teste só observa

    def cancel(self):
        return _done()

    def close(self):
        return _done()

    def set_mode(self, _m):
        return _done()

    def set_config_option(self, _i, _v):
        return _done([])


def _all_prompts() -> list[str]:
    return [p for c in RecordingClient.instances for p in c.prompts]


@pytest.fixture
def view(tmp_path):
    os.environ["AGENT_BAR_COCKPIT_DATA"] = str(tmp_path / "data")
    ws = tmp_path / "ws"
    ws.mkdir()
    RecordingClient.instances = []
    v = ChatView(ChatStore(tmp_path / "data"), client_factory=RecordingClient,
                 profiles_fn=lambda: [AgentProfile("stub", "Stub", ("stub",))], workspaces_fn=lambda: [ws],
                 confirm_mode=lambda *_: True)
    yield v
    v.shutdown()
    v.deleteLater()
    QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)


def _spin(n: int = 20) -> None:
    for _ in range(n):
        _APP.processEvents()


# ---------------------------------------------------------------------------------------- B-06: nunca envia sozinho
@pytest.mark.parametrize("source", ["voz", "ajudante de prompts"])
def test_proposed_text_fills_the_box_and_never_sends(view, source):
    view.input.set_enter_sends(True)
    view.propose_text("criar a suíte 01 com cama queen\n", source)
    _spin()
    assert view.input.toPlainText() == "criar a suíte 01 com cama queen"
    assert _all_prompts() == []
    assert not view.busy
    assert source in view.status.text()


def test_proposed_text_keeps_what_the_user_already_typed(view):
    view.input.setPlainText("meu texto")
    view.propose_text("sugestão", "ajudante de prompts")
    assert view.input.toPlainText() == "meu texto\n\nsugestão"
    assert _all_prompts() == []


def test_proposed_text_during_a_turn_is_not_sent_when_the_turn_ends(view):
    view.send("primeiro pedido")
    _spin()
    assert view.busy
    view.propose_text("texto ditado", "voz")
    view._set_busy(False)                                                    # fim do turno
    _spin()
    assert _all_prompts() == ["primeiro pedido"]
    assert view.input.toPlainText() == "texto ditado"


def test_only_a_user_gesture_sends_the_proposed_text(view):
    view.propose_text("texto ditado", "voz")
    _spin()
    assert _all_prompts() == []
    ev = QtGui.QKeyEvent(QtCore.QEvent.Type.KeyPress, QtCore.Qt.Key.Key_Return, QtCore.Qt.KeyboardModifier.NoModifier)
    view.input.keyPressEvent(ev)                                             # o gesto do usuário
    _spin()
    assert _all_prompts() == ["texto ditado"]


# ------------------------------------------------------------------------------------- B-01: rascunho por conversa
def test_draft_survives_switching_conversations(view):
    view.send("pedido salvo")
    _spin()
    first = view.chat.id
    view._set_busy(False)
    view.input.setPlainText("rascunho da primeira")
    view.new_chat()
    assert view.input.toPlainText() == ""                                    # conversa nova começa vazia
    view.input.setPlainText("rascunho da segunda")
    second = view.chat.id
    view.open_chat(first)
    assert view.input.toPlainText() == "rascunho da primeira"
    view.open_chat(second)
    assert view.input.toPlainText() == "rascunho da segunda"


def test_draft_is_persisted_and_survives_a_restart(view, tmp_path):
    view.input.setPlainText("ainda não enviei")
    cid = view.chat.id
    view.shutdown()
    view.shutdown = lambda: None                                             # a fixture nao fecha de novo
    reloaded = ChatStore(tmp_path / "data").load(cid)
    assert reloaded.draft == "ainda não enviei"


def test_sending_clears_the_saved_draft(view, tmp_path):
    view.input.setPlainText("vai sair agora")
    view._stash_draft()
    view.send(view.input.toPlainText())
    _spin()
    assert ChatStore(tmp_path / "data").load(view.chat.id).draft == ""


def test_empty_new_conversation_is_not_written_to_disk(view):
    first = view.chat.id
    view.new_chat()                                                          # salva o rascunho (vazio) da primeira
    view.new_chat()                                                          # e o da segunda
    view.shutdown()
    view.shutdown = lambda: None                                             # a fixture nao fecha de novo
    root = view.store.root
    assert first != view.chat.id
    assert sorted(root.glob("*.json")) == []                                 # nenhum arquivo, nem a pasta com lixo


def test_a_draft_only_conversation_is_not_listed_in_history(view):
    view.input.setPlainText("só rascunho")
    draft_only = view.chat.id
    view.new_chat()
    assert view.store.load(draft_only).draft == "só rascunho"               # o rascunho está salvo...
    ids = [view.history_box.itemData(i) for i in range(view.history_box.count())]
    assert draft_only not in ids                                             # ...mas não vira conversa no histórico
    view.send("pedido de verdade")
    _spin()
    real = view.chat.id
    view.new_chat()
    ids = [view.history_box.itemData(i) for i in range(view.history_box.count())]
    assert real in ids


@pytest.mark.parametrize("how", ["open_chat", "new_chat"])
def test_restoring_a_draft_never_sends_it(view, how):
    view.input.setPlainText("rascunho guardado")
    saved = view.chat.id
    view.new_chat()
    if how == "open_chat":
        view.open_chat(saved)
        assert view.input.toPlainText() == "rascunho guardado"
    _spin()
    assert _all_prompts() == []
    assert not view.busy


def test_proposed_text_does_not_take_the_focus(view, monkeypatch):
    called: list[bool] = []
    monkeypatch.setattr(view.input, "setFocus", lambda *a: called.append(True))
    view.propose_text("texto ditado", "voz")
    assert called == []


def test_a_conversation_file_with_wrong_types_still_loads(tmp_path):
    import json
    store = ChatStore(tmp_path / "data")
    store.root.mkdir(parents=True)
    (store.root / "abc.json").write_text(json.dumps({"id": "abc", "title": 7, "draft": None, "messages": "x"}),
                                         encoding="utf-8")
    c = store.load("abc")
    assert (c.title, c.draft, c.messages) == ("7", "", [])
    (store.root / "def.json").write_text(json.dumps({"id": "def", "updated_at": "ontem"}), encoding="utf-8")
    assert {x.id for x in store.list()} == {"abc", "def"}                    # data ilegível não quebra a lista


# ------------------------------------------------------------------------------------------------- B-02: fila
def _enter(view) -> None:
    ev = QtGui.QKeyEvent(QtCore.QEvent.Type.KeyPress, QtCore.Qt.Key.Key_Return, QtCore.Qt.KeyboardModifier.NoModifier)
    view.input.keyPressEvent(ev)


def test_enter_during_a_turn_queues_and_the_queue_leaves_after_a_good_turn(view):
    view.send("primeiro")
    _spin()
    view.input.setPlainText("segundo")
    _enter(view)
    assert view.queue == ["segundo"] and view.input.toPlainText() == ""
    assert _all_prompts() == ["primeiro"]
    view._finish_turn("end_turn", None)
    _spin()
    assert _all_prompts()[-1].endswith("segundo")


def test_a_stopped_or_failed_turn_pauses_the_queue(view):
    view.send("primeiro")
    _spin()
    view.input.setPlainText("segundo")
    _enter(view)
    view._finish_turn("cancelled", None)
    _spin()
    assert _all_prompts() == ["primeiro"] and view.queue_paused and view.queue == ["segundo"]
    view.send_next_queued()                                                  # o clique em "Enviar próximo"
    _spin()
    assert _all_prompts()[-1].endswith("segundo")


def test_removed_item_never_leaves(view):
    view.send("primeiro")
    _spin()
    for t in ("a", "b"):
        view.input.setPlainText(t)
        _enter(view)
    view.remove_queued(0)
    assert view.queue == ["b"]


def test_proposed_text_never_joins_the_queue(view):
    view.send("primeiro")
    _spin()
    view.input.setPlainText("enfileirado")
    _enter(view)
    view.propose_text("ditado", "voz")
    view._finish_turn("end_turn", None)
    _spin()
    assert not any(p.endswith("ditado") for p in _all_prompts())
    assert view.input.toPlainText() == "ditado"


def test_switching_conversation_puts_the_queue_back_in_the_box(view):
    view.send("primeiro")
    _spin()
    view.input.setPlainText("na fila")
    _enter(view)
    first = view.chat.id
    view.new_chat()
    assert view.queue == []
    view.open_chat(first)
    assert view.input.toPlainText() == "na fila"
    assert not any(p.endswith("na fila") for p in _all_prompts())


def test_any_turn_end_other_than_a_clean_one_pauses_the_queue_for_good(view):
    view.send("primeiro")
    _spin()
    view.input.setPlainText("segundo")
    _enter(view)
    view._set_busy(False)                                                    # ex.: Parar durante "conectando…"
    assert view.queue_paused
    view.send("manual")                                                      # o usuário manda outra coisa à mão
    _spin()
    view._finish_turn("end_turn", None)
    _spin()
    assert not any(p.endswith("segundo") for p in _all_prompts())           # a fila pausada não sai sozinha
    assert view.queue == ["segundo"]


def test_a_queued_item_is_kept_when_the_agent_cannot_receive_it(view):
    view.send("primeiro")
    _spin()
    view.input.setPlainText("segundo")
    _enter(view)
    view.no_safe_mode = True
    view._finish_turn("end_turn", None)
    _spin()
    assert view.queue == ["segundo"] and view.queue_paused


def test_a_failed_queued_send_goes_back_to_the_queue_when_the_box_is_busy(view):
    view.queue = ["da fila"]
    view.send_next_queued()
    _spin()
    view.input.setPlainText("rascunho do usuário")
    view._finish_turn(None, RuntimeError("falhou"))
    assert view.input.toPlainText() == "rascunho do usuário"
    assert view.queue[0] == "da fila" and view.queue_paused


# ------------------------------------------------------------------------------------------- B-03: busca no histórico
def test_store_search_finds_text_only_in_the_body_ignoring_case_and_accents(tmp_path):
    store = ChatStore(tmp_path / "data")
    a = store.new()
    a.add("user", "oi")
    a.add("agent", "A Suíte 01 ficou com a cama queen")
    store.save(a)
    b = store.new()
    b.add("user", "cozinha")
    store.save(b)
    assert [c.id for c in store.search("SUITE")] == [a.id]
    assert [c.id for c in store.search("cozinha")] == [b.id]
    assert store.search("inexistente") == []


def test_typing_in_the_search_filters_the_history(view, tmp_path):
    store = view.store
    for text in ("render da sala", "cama da suíte"):
        c = store.new()
        c.add("user", text)
        store.save(c)
    view.history_search.setText("suite")
    titles = [view.history_box.itemText(i) for i in range(1, view.history_box.count())]
    assert titles == ["cama da suíte"]
    view.history_search.setText("")
    assert view.history_box.count() == 3


# ------------------------------------------------------------------------------------ B-06: ajudante de prompts real
def test_every_helper_template_only_fills_the_box(view):
    view.input.set_enter_sends(True)
    actions = view.helper_menu.actions()
    assert actions, "o ajudante precisa oferecer ao menos um modelo"
    ids = [a.data() for a in actions]
    assert len(ids) == len(set(ids))                                         # ids estáveis e únicos
    for act in actions:
        view.input.clear()
        act.trigger()
        _spin()
        assert view.input.toPlainText().strip()
        assert "ajudante" in view.status.text()
    assert _all_prompts() == []
    assert not view.busy


def test_helper_templates_cite_only_published_fixtures():
    from agent_bar.cockpit import prompt_helper as PH
    from agent_bar.platform.sketchup_sample import ALLOWED_FIXTURES
    build = next(t for t in PH.templates() if t.id == "build-sample")
    for ref in ALLOWED_FIXTURES:
        assert ref in build.text
