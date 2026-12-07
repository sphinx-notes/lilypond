"""Optional tests against the supported native LilyPond engine."""

import importlib
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.fixture
def native(tmp_path, monkeypatch):
    executable = shutil.which('lilypond')
    if executable is None:
        pytest.skip('LilyPond is not installed')
    version = subprocess.run(
        [executable, '--version'], capture_output=True, text=True, check=True
    ).stdout
    if 'GNU LilyPond 2.26.0' not in version:
        pytest.skip('Native timing currently targets LilyPond 2.26.0')
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / 'src'))
    playback = importlib.import_module('sphinxnotes.lilypond.playback')

    def compile_source(source):
        filename = tmp_path / 'input.ly'
        filename.write_text(playback.prepare_source(source), encoding='utf-8')
        results = []
        for name, print_pages in [
            ('folded', '-dprint-pages'),
            ('expanded', '-dno-print-pages'),
        ]:
            folder = tmp_path / name
            folder.mkdir()
            result = subprocess.run(
                [
                    executable,
                    '-dbackend=svg',
                    print_pages,
                    '-o',
                    str(folder / 'music'),
                    str(filename),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            assert result.returncode == 0, result.stderr
            assert 'programming error:' not in result.stderr, result.stderr
            results.append(folder)
        return playback, *results

    return compile_source


@pytest.mark.parametrize(
    'music',
    [
        r"\time 2/4 \repeat volta 2 { c'4 d'4 }",
        r"\time 2/4 \tuplet 3/2 { c'8 d'8 e'8 } f'4",
        r"\time 2/4 c'4 \grace { d'16 e'16 } f'4",
        r"\time 3/4 \partial 4 c'4 d'2.",
    ],
)
def test_native_music_and_svg_timeline(native, music):
    source = (
        r'\version "2.26.0"'
        + '\n'
        + (
            r'\book { \bookpart { \score { \new Staff { \tempo 4=120 '
            + music
            + r' } \layout {} \midi {} } } }'
        )
    )
    playback, folded, expanded = native(source)
    data = playback.extract(
        sorted(folded.glob('*.svg')),
        folded / 'music.playback',
        expanded / 'music.playback',
        expanded / 'music.midi',
    )
    assert data.timeline['events']
    assert data.timeline['measures']
    assert data.timeline['duration'] > 0
    assert all('textedit:' not in svg for svg in data.svgs)
    if 'volta' in music:
        assert len(data.timeline['events']) == 4
        assert data.timeline['events'][0]['id'] == data.timeline['events'][2]['id']
    if 'grace' in music:
        assert sum(e['grace'] for e in data.timeline['events']) == 2


def test_native_bare_music_is_unfolded(native):
    playback, folded, expanded = native(r"\relative { \repeat volta 2 { c'4 d4 } }")
    assert len(playback.read_native(folded / 'music.playback').events) == 2
    assert len(playback.read_native(expanded / 'music.playback').events) == 4


def test_native_jianpu_disables_source_links_only_outside_instrumentation(native):
    from sphinxnotes.lilypond import jianpu

    playback, folded, expanded = native(jianpu.to_lilypond('1=C 2/4 4=120 R{ 1 2 }'))
    data = playback.extract(
        sorted(folded.glob('*.svg')),
        folded / 'music.playback',
        expanded / 'music.playback',
        expanded / 'music.midi',
    )
    assert [e['label'] for e in data.timeline['events']] == ['1', '2', '1', '2']


def test_anonymous_staves_have_independent_grace_timing(native):
    playback, folded, expanded = native(
        r"""\score { <<
          \new Staff { \time 2/4 \tempo 4=120 c'4 \grace d'16 e'4 }
          \new Staff { g'2 }
        >> \layout {} \midi {} }"""
    )
    data = playback.extract(
        sorted(folded.glob('*.svg')),
        folded / 'music.playback',
        expanded / 'music.playback',
        expanded / 'music.midi',
    )
    sustained = [
        event for event in data.timeline['events'] if event['label'] == 'MIDI 67'
    ]
    assert len(sustained) == 1
    assert sustained[0]['start'] == 0
    assert sustained[0]['end'] == data.timeline['duration']
    assert len({event['voice'] for event in data.timeline['events']}) == 2


def test_multiple_layouts_are_rejected(native):
    playback, folded, expanded = native(
        r"\score { { c'1 } \layout {} \midi {} }"
        r"\score { { d'1 } \layout {} }"
    )
    with pytest.raises(playback.PlaybackError, match='exactly one layout score'):
        playback.extract(
            sorted(folded.glob('*.svg')),
            folded / 'music.playback',
            expanded / 'music.playback',
            expanded / 'music.midi',
        )
