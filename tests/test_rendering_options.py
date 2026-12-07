"""Keep interactive rendering overrides separate from static defaults."""

import importlib
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize(
    'format,extension', [('wav', 'wav'), ('ogg', 'ogg'), ('mp3', 'wav')]
)
def test_audio_output_path_is_explicit(tmp_path, monkeypatch, format, extension):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / 'src'))
    midi = importlib.import_module('sphinxnotes.lilypond.midi')
    filename = tmp_path / '.cache.with.dots' / 'music.midi'
    filename.parent.mkdir()
    commands = []

    def run(args, **kwargs):
        commands.append(args)
        output = (
            Path(args[args.index('-o') + 1])
            if args[0] == 'timidity'
            else Path(args[-1])
        )
        output.write_bytes(b'audio')
        return SimpleNamespace(returncode=0, stdout=b'', stderr=b'')

    monkeypatch.setattr(midi.subprocess, 'run', run)
    midi.to_audio(['timidity'], ['ffmpeg'], format, None, str(filename))
    assert commands[0][-3:] == [
        '-o',
        str(filename.with_suffix('.' + extension)),
        str(filename),
    ]
    assert filename.with_suffix('.' + format).is_file()
    if format == 'mp3':
        assert not filename.with_suffix('.wav').exists()


def test_output_format_override_does_not_mutate_defaults(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / 'src'))
    lilypond = importlib.import_module('sphinxnotes.lilypond.lilypond')
    monkeypatch.setattr(lilypond.Config, 'score_format', 'png', raising=False)
    monkeypatch.setattr(lilypond.Config, 'audio_format', 'wav', raising=False)
    (tmp_path / 'music.ly').write_text('{ c4 }')
    (tmp_path / 'music.svg').write_text('<svg/>')
    output = lilypond.Output(str(tmp_path), score_format='svg')
    assert output.score == str(tmp_path / 'music.svg')
    assert lilypond.Config.score_format == 'png'
