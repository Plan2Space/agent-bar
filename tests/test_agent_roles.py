"""Papéis dos agentes: declarados em arquivo versionado; ausente/ilegível cai nos padrões com a origem marcada."""
import json

from agent_bar import agent_roles as R


def test_missing_file_uses_defaults_marked_padrao(tmp_path):
    r = R.load_roles(tmp_path / R.FILE_NAME)
    assert r.source == "padrão" and r.roles["Claude"] == "ranking e coordenação" and set(r.roles) == set(R.DEFAULTS)


def test_valid_file_is_declared_and_replaces_defaults(tmp_path):
    f = tmp_path / R.FILE_NAME
    f.write_text(json.dumps({"schema": R.SCHEMA, "roles": {"Claude": "revisor", "Ollama": "x" * 200}}), encoding="utf-8")
    r = R.load_roles(f)
    assert r.source == "declarado" and r.roles["Claude"] == "revisor" and len(r.roles["Ollama"]) == R.MAX_ROLE
    assert "GitHub" not in r.roles                                                  # só o que o arquivo declara


def test_garbage_or_wrong_schema_falls_back_to_defaults_and_says_so(tmp_path):
    f = tmp_path / R.FILE_NAME
    f.write_text("{nope", encoding="utf-8")
    assert R.load_roles(f).source == "ilegível"
    f.write_text(json.dumps({"schema": "other", "roles": {"A": "b"}}), encoding="utf-8")
    r = R.load_roles(f)
    assert r.source == "ilegível" and "schema" in r.problem and r.roles == R.DEFAULTS
    f.write_text(json.dumps({"schema": R.SCHEMA, "roles": {"A": 3, "B": "  "}}), encoding="utf-8")
    assert R.load_roles(f).source == "ilegível"


def test_roles_file_lives_next_to_the_settings_file(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_BAR_SETTINGS", str(tmp_path / "s.json"))
    assert R.roles_path() == tmp_path / R.FILE_NAME
