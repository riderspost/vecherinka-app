import pytest

from server import ai_prompts


class _Resp:
    status_code = 200
    text = ""

    def json(self):
        return {"choices": [{"message": {"content": '{"prompts": []}'}}]}


def _sent_model(monkeypatch):
    sent = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        sent["model"] = json["model"]
        return _Resp()

    monkeypatch.setattr(ai_prompts.requests, "post", fake_post)
    try:
        ai_prompts.generate_prompts(1, "", [])
    except ai_prompts.AIGenerationError:
        pass  # разбор ответа не важен, проверяем отправленную модель
    return sent["model"]


@pytest.mark.parametrize("value", [None, "", "   "])
def test_empty_model_falls_back_to_default(monkeypatch, value):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    if value is None:
        monkeypatch.delenv("OPENROUTER_MODEL", raising=False)
    else:
        monkeypatch.setenv("OPENROUTER_MODEL", value)
    assert _sent_model(monkeypatch) == ai_prompts.DEFAULT_MODEL


def test_custom_model_is_used(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv("OPENROUTER_MODEL", "some/model")
    assert _sent_model(monkeypatch) == "some/model"
