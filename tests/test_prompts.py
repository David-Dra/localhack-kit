import pytest

from kit.prompts import render


@pytest.fixture
def app_dir(tmp_path):
    (tmp_path / "prompts").mkdir()
    return tmp_path


def write(app_dir, name, text):
    (app_dir / "prompts" / f"{name}.md").write_text(text, encoding="utf-8")


def test_render_substitutes_double_braces(app_dir):
    write(app_dir, "system", "Hello {{name}}, you asked: {{input}}")
    assert render(app_dir, "system", name="Ada", input="why?") == "Hello Ada, you asked: why?"


def test_render_keeps_json_braces(app_dir):
    write(app_dir, "system", '{"a": 1} {{x}}')
    assert render(app_dir, "system", x=2) == '{"a": 1} 2'


def test_render_keeps_single_brace_placeholders(app_dir):
    write(app_dir, "system", 'Return {"total": 0, "items": [{name}]} for {{input}}')
    assert render(app_dir, "system", input="r.jpg") == 'Return {"total": 0, "items": [{name}]} for r.jpg'


def test_render_missing_var_raises(app_dir):
    write(app_dir, "system", "Context: {{context}}")
    with pytest.raises(KeyError) as exc:
        render(app_dir, "system")
    assert "context" in str(exc.value)


def test_render_reads_file_fresh(app_dir):
    write(app_dir, "system", "v1 {{x}}")
    assert render(app_dir, "system", x="a") == "v1 a"
    write(app_dir, "system", "v2 {{x}}")
    assert render(app_dir, "system", x="a") == "v2 a"


def test_render_unknown_prompt_raises(app_dir):
    with pytest.raises(FileNotFoundError) as exc:
        render(app_dir, "nope")
    assert "nope" in str(exc.value)
