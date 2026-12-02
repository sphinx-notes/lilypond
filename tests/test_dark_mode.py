"""Exercise score color scheme configuration."""

import importlib
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from sphinx.testing.util import SphinxTestApp


@pytest.mark.parametrize('theme', [None, 'auto', 'light', 'dark', 'invalid'])
def test_score_color_scheme_config_and_html(tmp_path, monkeypatch, theme):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'src'))
    extension = importlib.import_module('sphinxnotes.lilypond')
    monkeypatch.setattr(
        extension,
        'get_lilypond_output',
        lambda *args: SimpleNamespace(
            cropped_score='score.svg', score='score.svg', paged_scores=[], audios=[]
        ),
    )
    source = tmp_path / 'source'
    source.mkdir()
    (source / 'conf.py').write_text(
        "extensions = ['sphinxnotes.lilypond']\n", encoding='utf-8'
    )
    (source / 'index.rst').write_text(
        "Scores\n======\n\n:lily:`{ c' }`\n\n.. lily::\n\n   { c' }\n",
        encoding='utf-8',
    )
    overrides = {} if theme is None else {'lilypond_score_color_scheme': theme}
    app = SphinxTestApp(srcdir=source, confoverrides=overrides)
    try:
        assert app.config.values['lilypond_score_color_scheme'].rebuild == 'html'
        app.build()
        warnings = app.warning.getvalue()
        if theme == 'invalid':
            assert 'lilypond_score_color_scheme' in warnings
            assert all(f"'{value}'" in warnings for value in ('light', 'dark', 'auto'))
            assert 'invalid' in warnings
        else:
            assert not warnings
            expected = theme or 'auto'
            assert app.config.lilypond_score_color_scheme == expected
            output = (app.outdir / 'index.html').read_text(encoding='utf-8')
            images = re.findall(
                r'<img\b[^>]*class="sphinxnotes-lilypond"[^>]*>', output
            )
            assert len(images) == 2
            assert all(f'data-color-scheme="{expected}"' in image for image in images)
    finally:
        app.cleanup()
