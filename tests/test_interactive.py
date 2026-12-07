"""Exercise the Sphinx playback adapter without external music tools."""

import errno
import importlib
import json
import re
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import mido
import pytest
from sphinx.testing.util import SphinxTestApp

SCORE = r"\score { { c'4 d'4 } \layout {} \midi {} }"
SVG = """<svg xmlns="http://www.w3.org/2000/svg"
    xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 100 30">
  <defs><path id="glyph" d="M0 0h2v2z"/>
    <clipPath id="clip"><rect width="100" height="30"/></clipPath></defs>
  <g id="note" data-note-id="note-0" clip-path="url(#clip)">
    <use href="#glyph"/><use xlink:href="#glyph"/></g>
</svg>"""
TIMELINE = {
    'schema': 1,
    'duration': 1,
    'events': [
        {
            'id': 'note-0',
            'start': 0,
            'end': 1,
            'label': 'c',
            'voice': 'Voice',
            'grace': False,
        }
    ],
    'measures': [{'id': 'measure-0', 'number': 1, 'start': 0, 'end': 1}],
}


def directive(*options, name='lily', argument='', score=SCORE):
    header = f'.. {name}::' + (f' {argument}' if argument else '')
    lines = [header, *(f'   :{option}:' for option in options), '']
    if name == 'lily':
        lines.extend(f'   {line}' for line in score.splitlines())
    return '\n'.join(lines) + '\n\n'


def page(body):
    return 'Scores\n======\n\n' + body


def svg_roots(output):
    return [
        ET.fromstring(svg)
        for svg in re.findall(r'<svg\b.*?</svg>', output, flags=re.DOTALL)
    ]


def assert_playback_assets(output, present):
    for asset in (
        'sphinxnotes-lilypond-playback.js',
        'sphinxnotes-lilypond-playback.css',
    ):
        assert (
            bool(re.search(rf'(?:src|href)="[^"]*/{asset}(?:\?[^"]*)?"', output))
            is present
        )


@pytest.fixture
def adapter(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'src'))
    extension = importlib.import_module('sphinxnotes.lilypond')
    interactive = importlib.import_module('sphinxnotes.lilypond.interactive')
    playback = importlib.import_module('sphinxnotes.lilypond.playback')
    lilypond = extension.lilypond
    for name in (
        'lilypond_args',
        'timidity_args',
        'ffmpeg_args',
        'score_format',
        'png_resolution',
        'include_paths',
        'audio_format',
        'audio_volume',
    ):
        if hasattr(lilypond.Config, name):
            monkeypatch.setattr(lilypond.Config, name, getattr(lilypond.Config, name))
        else:
            monkeypatch.setattr(lilypond.Config, name, None, raising=False)
    state = SimpleNamespace(
        extension=extension,
        interactive=interactive,
        playback=playback,
        lilypond=lilypond,
        compiles=[],
        versions=[],
        statics=[],
        apps=[],
    )

    def version(arguments):
        state.versions.append(arguments)
        return '2.26.0'

    def compile_score(source, directory, includes, crop):
        state.compiles.append((source, directory, includes, crop))
        (directory / 'music.ly').write_text(source, encoding='utf-8')
        (directory / 'music.svg').write_text(SVG, encoding='utf-8')
        midi = mido.MidiFile(ticks_per_beat=384)
        track = mido.MidiTrack()
        track.extend(
            [
                mido.MetaMessage('track_name', name='Voice'),
                mido.Message('note_on', note=60, velocity=64),
                mido.Message('note_off', note=60, time=768),
            ]
        )
        midi.tracks.append(track)
        midi.save(directory / 'music.midi')
        (directory / f'music.{lilypond.Config.audio_format}').write_bytes(b'fake audio')
        (directory / 'playback.json').write_text(
            json.dumps({'schema': 1, 'svgs': [SVG], 'timeline': TIMELINE}),
            encoding='utf-8',
        )

    def static_output(translator, node):
        state.statics.append(dict(node.attributes))
        return SimpleNamespace(
            cropped_score='score.svg', score='score.svg', paged_scores=[], audios=[]
        )

    def forbidden_output(*args, **kwargs):
        pytest.fail('An external LilyPond renderer must not run in adapter tests')

    monkeypatch.setattr(interactive, 'tool_version', version)
    monkeypatch.setattr(interactive, 'compile_score', compile_score)
    monkeypatch.setattr(extension, 'get_lilypond_output', static_output)
    monkeypatch.setattr(lilypond.Document, 'output', forbidden_output)

    def build(body, *, config=None, files=None, pages=None):
        source = tmp_path / f'source-{len(state.apps)}'
        source.mkdir()
        (source / 'conf.py').write_text(
            "extensions = ['sphinxnotes.lilypond']\n", encoding='utf-8'
        )
        (source / 'index.rst').write_text(page(body), encoding='utf-8')
        for name, content in (files or {}).items():
            filename = source / name
            filename.parent.mkdir(parents=True, exist_ok=True)
            filename.write_text(content, encoding='utf-8')
        for name, content in (pages or {}).items():
            (source / f'{name}.rst').write_text(page(content), encoding='utf-8')
        app = SphinxTestApp(srcdir=source, confoverrides=config or {})
        state.apps.append(app)
        app.build()
        return app, (app.outdir / 'index.html').read_text(encoding='utf-8')

    state.build = build
    yield state
    for app in reversed(state.apps):
        app.cleanup()


@pytest.mark.parametrize(
    ('body', 'config', 'static_count'),
    [
        (directive() + ":lily:`{ c' }`\n", {}, 2),
        (directive('nointeractive'), {'lilypond_interactive': True}, 1),
        (directive('noaudio'), {'lilypond_interactive': True}, 1),
    ],
    ids=['default', 'global-opt-out', 'global-noaudio'],
)
def test_static_scores_never_probe_tools(adapter, body, config, static_count):
    app, output = adapter.build(body, config=config)
    assert not app.warning.getvalue()
    assert not adapter.versions
    assert not adapter.compiles
    assert len(adapter.statics) == static_count
    assert (
        len(re.findall(r'<img\b[^>]*class="sphinxnotes-lilypond"', output))
        == static_count
    )
    assert not svg_roots(output)
    assert 'data-lilypond-playback' not in output
    assert_playback_assets(output, False)


@pytest.mark.parametrize('global_enabled', [False, True], ids=['explicit', 'global'])
@pytest.mark.parametrize('audio_format', ['wav', 'ogg'])
def test_interactive_html_and_complete_cache(adapter, global_enabled, audio_format):
    options = () if global_enabled else ('interactive',)
    app, output = adapter.build(
        directive(*options),
        config={
            'lilypond_interactive': global_enabled,
            'lilypond_audio_format': audio_format,
        },
    )
    assert not app.warning.getvalue()
    assert len(adapter.compiles) == 1
    assert len(adapter.versions) == 1
    assert not adapter.statics
    assert 'data-lilypond-playback' in output
    assert len(svg_roots(output)) == 1
    assert not re.search(r'<img\b[^>]*class="sphinxnotes-lilypond"', output)
    payloads = re.findall(
        r'<script type="application/json" class="timeline">(.*?)</script>', output
    )
    assert [json.loads(payload) for payload in payloads] == [TIMELINE]
    audio = re.search(r'<audio\b[^>]*src="([^"]+)"', output)
    assert audio is not None
    assert audio[1].endswith(f'/music.{audio_format}')
    assert (app.outdir / audio[1]).read_bytes() == b'fake audio'
    caches = list((app.outdir / '_lilypond').glob('interactive-*'))
    assert len(caches) == 1
    cached = adapter.lilypond.Output(str(caches[0]), score_format='svg')
    assert Path(cached.source).read_text(encoding='utf-8') == SCORE
    assert Path(cached.score).read_text(encoding='utf-8') == SVG
    assert len(cached.midis) == len(cached.audios) == 1
    assert cached.tracks == ['Voice']
    assert mido.MidiFile(cached.midis[0]).length == 1
    assert cached.audios == [str(app.outdir / audio[1])]
    assert_playback_assets(output, True)
    assert (app.outdir / '_static' / 'sphinxnotes-lilypond-playback.js').is_file()
    assert (app.outdir / '_static' / 'sphinxnotes-lilypond-playback.css').is_file()


@pytest.mark.parametrize('conflict', ['noaudio', 'nointeractive'])
def test_explicit_interactive_conflicts_are_errors(adapter, conflict):
    app, output = adapter.build(directive('interactive', conflict))
    assert (
        'interactive cannot be combined with nointeractive or noaudio'
        in app.warning.getvalue()
    )
    assert not adapter.versions
    assert not adapter.compiles
    assert not adapter.statics
    assert 'data-lilypond-playback' not in output
    assert_playback_assets(output, False)


def test_duplicate_sources_share_cache_but_not_dom_ids(adapter):
    app, output = adapter.build(directive('interactive') * 2)
    assert not app.warning.getvalue()
    assert len(adapter.compiles) == 1
    roots = svg_roots(output)
    assert len(roots) == 2
    id_sets = []
    for root in roots:
        identifiers = {
            element.get('id') for element in root.iter() if element.get('id')
        }
        assert len(identifiers) == 3
        assert not identifiers.intersection({'glyph', 'clip', 'note'})
        id_sets.append(identifiers)
        note = root.find('.//*[@data-note-id="note-0"]')
        assert note is not None
        assert note.get('data-note-id') == 'note-0'
        for element in root.iter():
            for key, value in element.attrib.items():
                if key in ('href', '{http://www.w3.org/1999/xlink}href'):
                    assert value.startswith('#')
                    assert value[1:] in identifiers
                for target in re.findall(r'url\(#([^)]*)\)', value):
                    assert target in identifiers
    assert id_sets[0].isdisjoint(id_sets[1])
    all_ids = re.findall(r'(?<![\w:-])id="([^"]+)"', output)
    assert len(all_ids) == len(set(all_ids))
    audio_sources = re.findall(r'<audio\b[^>]*src="([^"]+)"', output)
    assert len(audio_sources) == 2
    assert audio_sources[0] == audio_sources[1]
    app.build(force_all=True)
    rebuilt = (app.outdir / 'index.html').read_text(encoding='utf-8')
    assert len(adapter.compiles) == 1
    assert len(svg_roots(rebuilt)) == 2
    assert re.findall(r'(?<![\w:-])id="([^"]+)"', rebuilt) == all_ids
    assert_playback_assets(rebuilt, True)
    assert not app.warning.getvalue()


def test_parallel_cache_publication_uses_completed_entry(adapter, monkeypatch):
    original = Path.rename
    raced = []

    def rename(source, target):
        target = Path(target)
        if target.name.startswith('interactive-') and not target.exists():
            shutil.copytree(source, target)
            raced.append(target)
            raise OSError(errno.ENOTEMPTY, 'simulated parallel publication')
        return original(source, target)

    monkeypatch.setattr(Path, 'rename', rename)
    app, output = adapter.build(directive('interactive'))
    assert len(raced) == 1
    assert len(svg_roots(output)) == 1
    assert not app.warning.getvalue()


@pytest.mark.parametrize(
    'broken',
    [
        '{bad json',
        '{}',
        json.dumps({'schema': 99, 'svgs': [SVG], 'timeline': TIMELINE}),
        json.dumps({'schema': 1, 'svgs': [], 'timeline': TIMELINE}),
        json.dumps({'schema': 1, 'svgs': [SVG], 'timeline': {'schema': 99}}),
    ],
    ids=['invalid-json', 'missing-keys', 'schema', 'empty-svg', 'timeline-schema'],
)
def test_damaged_cache_is_rebuilt(adapter, broken):
    app, _ = adapter.build(directive('interactive'))
    assert not app.warning.getvalue()
    cache = next((app.outdir / '_lilypond').glob('interactive-*'))
    (cache / 'playback.json').write_text(broken, encoding='utf-8')
    app.build(force_all=True)
    assert len(adapter.compiles) == 2
    assert 'Invalid interactive score cache; rebuilding' in app.warning.getvalue()
    assert 'using a static score' not in app.warning.getvalue()
    assert json.loads((cache / 'playback.json').read_text(encoding='utf-8')) == {
        'schema': 1,
        'svgs': [SVG],
        'timeline': TIMELINE,
    }
    output = (app.outdir / 'index.html').read_text(encoding='utf-8')
    assert len(svg_roots(output)) == 1
    assert not adapter.statics
    assert_playback_assets(output, True)


@pytest.mark.parametrize(
    'filename', ['music.ly', 'music.svg', 'music.midi', 'music.wav']
)
def test_missing_cached_media_is_rebuilt(adapter, filename):
    app, _ = adapter.build(directive('interactive'))
    cache = next((app.outdir / '_lilypond').glob('interactive-*'))
    (cache / filename).unlink()
    app.build(force_all=True)
    assert len(adapter.compiles) == 2
    assert (cache / filename).is_file()
    assert 'Invalid interactive score cache; rebuilding' in app.warning.getvalue()
    assert 'using a static score' not in app.warning.getvalue()


@pytest.mark.parametrize('failure', ['unsupported-version', 'playback-error'])
def test_failed_interactive_render_warns_and_falls_back(adapter, monkeypatch, failure):
    if failure == 'unsupported-version':
        monkeypatch.setattr(
            adapter.interactive, 'tool_version', lambda arguments: '2.24.4'
        )
        message = 'requires LilyPond 2.26.0, found 2.24.4'
    else:

        def fail(*args, **kwargs):
            raise adapter.playback.PlaybackError('test unsupported score')

        monkeypatch.setattr(adapter.interactive, 'compile_score', fail)
        message = 'test unsupported score'
    app, output = adapter.build(directive('interactive'))
    warnings = app.warning.getvalue()
    assert 'Interactive playback unavailable; using a static score' in warnings
    assert message in warnings
    assert len(adapter.statics) == 1
    assert not adapter.compiles
    assert 'Interactive playback unavailable; static score shown.' in output
    assert re.search(r'<img\b[^>]*src="score.svg"', output)
    assert not svg_roots(output)
    assert 'data-lilypond-playback' not in output
    assert_playback_assets(output, False)


def test_playback_assets_are_page_local(adapter):
    app, output = adapter.build(
        '.. toctree::\n\n   static\n\n' + directive('interactive'),
        pages={'static': directive()},
    )
    assert not app.warning.getvalue()
    assert_playback_assets(output, True)
    static = (app.outdir / 'static.html').read_text(encoding='utf-8')
    assert_playback_assets(static, False)
    assert not svg_roots(static)
    assert len(adapter.compiles) == 1
    assert len(adapter.statics) == 1


def test_included_source_and_dependencies_are_tracked(adapter):
    app, output = adapter.build(
        directive('interactive', name='lilyinclude', argument='scores/main.ly'),
        files={
            'scores/main.ly': '\\include "parts.ily"\n' + SCORE,
            'scores/parts.ily': '\\include "nested.ily"\npart = { c4 }',
            'scores/nested.ily': 'nested = { d4 }',
        },
    )
    assert not app.warning.getvalue()
    assert len(svg_roots(output)) == 1
    source, _, includes, _ = adapter.compiles[0]
    assert source == '\\include "parts.ily"\n' + SCORE
    assert includes[0] == str(app.srcdir / 'scores')
    dependencies = {
        Path(app.srcdir / name).resolve() for name in app.env.dependencies['index']
    }
    assert {
        Path(app.srcdir) / f'scores/{name}'
        for name in ('main.ly', 'parts.ily', 'nested.ily')
    } <= dependencies


@pytest.fixture
def key_context(adapter, tmp_path):
    adapter.build(directive())
    dependency = tmp_path / 'part.ily'
    dependency.write_text('part = { c4 }', encoding='utf-8')
    return SimpleNamespace(
        adapter=adapter,
        source=SCORE,
        node={'crop': True},
        includes=[str(tmp_path)],
        dependencies=[dependency],
        version='2.26.0',
    )


def key(context, **overrides):
    values = {
        'source': context.source,
        'node': context.node,
        'includes': context.includes,
        'dependency_files': context.dependencies,
        'version': context.version,
    }
    values.update(overrides)
    return context.adapter.interactive.cache_key(**values)


def test_source_and_include_content_change_cache_key(key_context):
    context = key_context
    original = key(context)
    assert original == key(context)
    assert key(context, source=SCORE.replace("c'", "e'")) != original
    assert key(context, includes=[*context.includes, '/another/include']) != original
    assert key(context, node={'crop': False}) != original
    assert key(context, version='2.26.1') != original
    dependency = context.dependencies[0]
    dependency.write_text('part = { d4 }', encoding='utf-8')
    assert key(context) != original
    dependency.write_text('part = { c4 }', encoding='utf-8')
    assert key(context) == original


@pytest.mark.parametrize(
    ('name', 'value'),
    [
        ('lilypond_args', ['different-lilypond', '--verbose']),
        ('timidity_args', ['different-timidity']),
        ('ffmpeg_args', ['different-ffmpeg']),
        ('audio_format', 'ogg'),
        ('audio_volume', 0.5),
    ],
)
def test_tool_configuration_changes_cache_key(key_context, monkeypatch, name, value):
    original = key(key_context)
    monkeypatch.setattr(key_context.adapter.lilypond.Config, name, value)
    assert key(key_context) != original


def test_render_only_options_do_not_change_cache_key(key_context):
    context = key_context
    original = key(context)
    app = context.adapter.apps[-1]
    assert app.config.values['lilypond_score_color_scheme'].rebuild == 'html'
    assert app.config.values['lilypond_playback_follow'].rebuild == 'html'
    app.config.lilypond_score_color_scheme = 'dark'
    app.config.lilypond_playback_follow = False
    assert key(context) == original
    assert (
        key(
            context,
            node={
                'crop': True,
                'ids': ['another-instance'],
                'loop': True,
                'controls': 'top',
            },
        )
        == original
    )


def test_follow_and_color_options_reuse_cache_and_update_html(adapter):
    app, output = adapter.build(directive('interactive'))
    assert 'class="follow" type="checkbox" checked' in output
    assert 'data-color-scheme="auto"' in output
    app.config.lilypond_score_color_scheme = 'dark'
    app.config.lilypond_playback_follow = False
    app.build(force_all=True)
    updated = (app.outdir / 'index.html').read_text(encoding='utf-8')
    assert len(adapter.compiles) == 1
    assert 'class="follow" type="checkbox">' in updated
    assert 'class="follow" type="checkbox" checked' not in updated
    assert 'data-color-scheme="dark"' in updated
    assert_playback_assets(updated, True)
    assert not app.warning.getvalue()
