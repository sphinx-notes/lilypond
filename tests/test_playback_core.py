"""Exercise playback conversion without running external music tools."""

import importlib
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

import mido
import pytest


@pytest.fixture
def core(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'src'))
    return importlib.import_module('sphinxnotes.lilypond.playback')


def note(
    main='0',
    length='1/4',
    *,
    char=0,
    kind='note',
    pitch=60,
    grace='0',
    grace_length='0',
    bar=1,
    bar_start='0',
    voice='melody',
    source='/scores/score.ly',
    score=0,
):
    return '\t'.join(
        map(
            str,
            (
                'N',
                score,
                voice,
                kind,
                source,
                3,
                char,
                main,
                grace,
                length,
                grace_length,
                bar,
                '-' if pitch is None else pitch,
                bar_start,
            ),
        )
    )


def native(tmp_path, name, events, bars, end, *, score=0):
    path = tmp_path / name
    records = [f'B\t{score}\t{number}\t{start}' for number, start in bars]
    records.extend(events)
    records.append(f'E\t{score}\t{end}\t0')
    path.write_text('\n'.join(records) + '\n', encoding='utf-8')
    return path


def midi(tmp_path, end_tick, tempos=(), *, ticks_per_beat=384, midi_type=1):
    path = tmp_path / 'score.mid'
    result = mido.MidiFile(type=midi_type, ticks_per_beat=ticks_per_beat)
    track = mido.MidiTrack()
    result.tracks.append(track)
    previous = 0
    for tick, tempo in tempos:
        track.append(mido.MetaMessage('set_tempo', tempo=tempo, time=tick - previous))
        previous = tick
    track.append(mido.MetaMessage('end_of_track', time=end_tick - previous))
    result.save(path)
    return path


def svg(content):
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" '
        'xmlns:xlink="http://www.w3.org/1999/xlink">'
        f'{content}</svg>'
    )


@pytest.fixture
def extract_case(core, tmp_path):
    def run(
        folded,
        bars,
        end,
        *,
        expanded=None,
        expanded_bars=None,
        expanded_end=None,
        tempos=(),
        pages=1,
    ):
        expanded_end = end if expanded_end is None else expanded_end
        folded_file = native(tmp_path, 'folded.tsv', folded, bars, end)
        expanded_file = native(
            tmp_path,
            'expanded.tsv',
            folded if expanded is None else expanded,
            bars if expanded_bars is None else expanded_bars,
            expanded_end,
        )
        origins = {tuple(record.split('\t')[4:7]) for record in folded}
        anchors = ''.join(
            f'<a xlink:href="textedit://{source}:{line}:{char}:0">'
            '<path d="M0 0h1v1z"/></a>'
            for source, line, char in sorted(origins)
        )
        svg_paths = []
        for index in range(pages):
            path = tmp_path / f'score-{index}.svg'
            path.write_text(svg(anchors), encoding='utf-8')
            svg_paths.append(path)
        return core.extract(
            svg_paths,
            folded_file,
            expanded_file,
            midi(tmp_path, int(Fraction(expanded_end) * 1536), tempos),
        )

    return run


def test_read_native_all_fields_and_normalized_origins(core, tmp_path):
    path = native(
        tmp_path,
        'native.tsv',
        [
            note(
                '1/4',
                '1/8',
                char=7,
                grace='-1/32',
                grace_length='1/32',
                bar=9,
                bar_start='1/8',
                voice='melody%20voice',
                source='/scores/a%20b/../my%20score.ly',
                pitch=67,
            ),
            note('3/8', '1/8', char=9, kind='rest', pitch=None, bar=9, bar_start='1/8'),
        ],
        [(9, '1/8')],
        '1/2',
    )
    parsed = core.read_native(path)
    assert isinstance(parsed, core.NativeData)
    assert parsed.bars == [(9, Fraction(1, 8))]
    assert parsed.end == (Fraction(1, 2), Fraction(0))
    event, rest = parsed.events
    assert event.voice == 'melody voice'
    assert event.kind == 'note'
    assert event.origin == ('/scores/my score.ly', 3, 7)
    assert (event.main, event.grace) == (Fraction(1, 4), Fraction(-1, 32))
    assert (event.length, event.grace_length) == (Fraction(1, 8), Fraction(1, 32))
    assert event.bar == (9, Fraction(1, 8))
    assert event.pitch == 67
    assert rest.kind == 'rest'
    assert rest.pitch is None


@pytest.mark.parametrize(
    'record',
    [
        'N\t0\tmelody\tnote\t/score.ly\t3\t0\t0\t0\t1/4\t0\t1\t60',
        'B\t0\t1\t1/0',
        'E\t0\tinvalid\t0',
        'unknown\t0',
    ],
)
def test_read_native_rejects_malformed_records(core, tmp_path, record):
    path = tmp_path / 'invalid.tsv'
    path.write_text(record + '\n', encoding='utf-8')
    with pytest.raises(core.PlaybackError, match='Invalid native event data'):
        core.read_native(path)


@pytest.mark.parametrize('missing', ['events', 'bars', 'end'])
def test_read_native_requires_complete_score(core, tmp_path, missing):
    records = {'events': note(), 'bars': 'B\t0\t1\t0', 'end': 'E\t0\t1/4\t0'}
    path = tmp_path / 'incomplete.tsv'
    path.write_text(
        '\n'.join(value for key, value in records.items() if key != missing),
        encoding='utf-8',
    )
    with pytest.raises(core.PlaybackError, match='exactly one layout score'):
        core.read_native(path)


def test_read_native_rejects_multiple_layout_scores(core, tmp_path):
    path = native(tmp_path, 'multiple.tsv', [note()], [(1, '0')], '1/4')
    with path.open('a', encoding='utf-8') as stream:
        stream.write('B\t1\t1\t0\n' + note(score=1) + '\nE\t1\t1/4\t0\n')
    with pytest.raises(core.PlaybackError, match='exactly one layout score'):
        core.read_native(path)


@pytest.mark.parametrize(
    ('main', 'grace', 'expected'),
    [('0', '0', 0), ('1/4', '0', 384), ('1/4', '-1/16', 362), ('1/4', '1/16', 405)],
)
def test_midi_tick_uses_native_integer_grace_scaling(core, main, grace, expected):
    assert core.midi_tick(Fraction(main), Fraction(grace)) == expected


def test_midi_tick_rejects_grace_before_start(core):
    with pytest.raises(core.PlaybackError, match='before the start'):
        core.midi_tick(Fraction(0), Fraction(-1, 16))


def test_midi_timing_and_seconds_follow_tempo_changes(core, tmp_path):
    timing = core.midi_timing(midi(tmp_path, 1536, [(384, 1000000), (768, 250000)]))
    assert timing['tempos'] == [(0, 500000), (384, 1000000), (768, 250000)]
    assert timing['duration'] == pytest.approx(2.0)
    assert [
        core.seconds_at(tick, timing) for tick in (0, 192, 384, 576, 768, 1536)
    ] == pytest.approx([0, 0.25, 0.5, 1, 1.5, 2])


@pytest.mark.parametrize('midi_type', [0, 1])
def test_midi_timing_replaces_default_tempo_at_zero(core, tmp_path, midi_type):
    timing = core.midi_timing(midi(tmp_path, 384, [(0, 750000)], midi_type=midi_type))
    assert timing['tempos'] == [(0, 750000)]
    assert timing['duration'] == pytest.approx(0.75)
    assert core.seconds_at(384, timing) == pytest.approx(0.75)


@pytest.mark.parametrize(('ticks_per_beat', 'midi_type'), [(480, 1), (384, 2)])
def test_midi_timing_rejects_unsupported_formats(
    core, tmp_path, ticks_per_beat, midi_type
):
    path = midi(tmp_path, 384, ticks_per_beat=ticks_per_beat, midi_type=midi_type)
    with pytest.raises(core.PlaybackError, match='Unsupported MIDI timing format'):
        core.midi_timing(path)


@pytest.mark.parametrize(
    ('kind', 'pitch', 'label'), [('note', 60, 'MIDI 60'), ('rest', None, 'Rest')]
)
def test_extract_single_event(extract_case, kind, pitch, label):
    data = extract_case([note(kind=kind, pitch=pitch)], [(1, '0'), (2, '1/4')], '1/4')
    assert data.timeline['duration'] == pytest.approx(0.5)
    assert data.timeline['events'] == [
        {
            'id': 'note-0',
            'label': label,
            'voice': 'melody',
            'grace': False,
            'start': 0,
            'end': 0.5,
        }
    ]
    assert data.timeline['measures'] == [
        {'id': 'measure-0', 'number': 1, 'start': 0, 'end': 0.5}
    ]


@pytest.mark.parametrize('attribute', ['href', 'xlink:href'])
def test_extract_removes_all_local_source_links(core, tmp_path, attribute):
    events = native(tmp_path, 'events.tsv', [note()], [(1, '0'), (2, '1/4')], '1/4')
    path = tmp_path / 'score.svg'
    path.write_text(
        svg(
            f'<a {attribute}="textedit:///scores/score.ly:3:0:0"><text>Do</text></a>'
            f'<a {attribute}="textedit:///scores/score.ly:10:12:0"><text>Title</text></a>'
        ),
        encoding='utf-8',
    )
    data = core.extract([path], events, events, midi(tmp_path, 384))
    assert data.timeline['events'][0]['label'] == 'Do'
    assert 'textedit:' not in data.svgs[0]
    anchors = list(ET.fromstring(data.svgs[0]).iter(f'{{{core.SVG}}}a'))
    assert all(
        'href' not in anchor.attrib and core.HREF not in anchor.attrib
        for anchor in anchors
    )
    assert anchors[0].get('data-note-id') == 'note-0'
    assert anchors[1].get('data-note-id') is None


def test_extract_note_rest_and_repeat_share_source_symbols(core, extract_case):
    folded = [note(), note('1/4', char=4, kind='rest', pitch=None)]
    expanded = folded + [
        note('1/2', bar_start='1/2'),
        note('3/4', char=4, kind='rest', pitch=None, bar_start='1/2'),
    ]
    data = extract_case(
        folded,
        [(1, '0'), (2, '1/2')],
        '1/2',
        expanded=expanded,
        expanded_bars=[(1, '0'), (1, '1/2'), (2, '1')],
        expanded_end='1',
        pages=2,
    )
    assert isinstance(data, core.PlaybackData)
    assert data.timeline['schema'] == core.SCHEMA_VERSION
    assert data.timeline['duration'] == pytest.approx(2)
    events = data.timeline['events']
    assert [entry['id'] for entry in events] == ['note-0', 'note-1', 'note-0', 'note-1']
    assert [entry['label'] for entry in events] == ['MIDI 60', 'Rest'] * 2
    assert [entry['start'] for entry in events] == pytest.approx([0, 0.5, 1, 1.5])
    assert [entry['end'] for entry in events] == pytest.approx([0.5, 1, 1.5, 2])
    assert all(not entry['grace'] and entry['voice'] == 'melody' for entry in events)
    assert data.timeline['measures'] == [
        {'id': 'measure-0', 'number': 1, 'start': 0, 'end': 1},
        {'id': 'measure-0', 'number': 1, 'start': 1, 'end': 2},
    ]
    assert len(data.svgs) == 2
    for text in data.svgs:
        anchors = list(ET.fromstring(text).iter(f'{{{core.SVG}}}a'))
        assert [anchor.get('data-note-id') for anchor in anchors] == [
            'note-0',
            'note-1',
        ]
        assert all(anchor.get('data-measure-id') == 'measure-0' for anchor in anchors)
        assert all(
            'href' not in anchor.attrib and core.HREF not in anchor.attrib
            for anchor in anchors
        )
        assert 'textedit:' not in text


def test_extract_tempo_changes_apply_to_notes_and_measures(core, extract_case):
    data = extract_case(
        [
            note(),
            note('1/4', char=4),
            note('1/2', '1/2', char=8, kind='rest', pitch=None, bar=2, bar_start='1/2'),
        ],
        [(1, '0'), (2, '1/2'), (3, '1')],
        '1',
        tempos=[(384, 1000000)],
    )
    assert data.timeline['duration'] == pytest.approx(3.5)
    assert [event['start'] for event in data.timeline['events']] == pytest.approx(
        [0, 0.5, 1.5]
    )
    assert [event['end'] for event in data.timeline['events']] == pytest.approx(
        [0.5, 1.5, 3.5]
    )
    assert data.timeline['measures'] == [
        {'id': 'measure-0', 'number': 1, 'start': 0, 'end': 1.5},
        {'id': 'measure-1', 'number': 2, 'start': 1.5, 'end': 3.5},
    ]


@pytest.mark.parametrize(('length', 'grace_length'), [('1/16', '0'), ('0', '1/16')])
def test_extract_grace_clips_previous_note_at_integer_tick(
    extract_case, length, grace_length
):
    data = extract_case(
        [
            note(),
            note('1/4', length, char=4, grace='-1/16', grace_length=grace_length),
            note('1/4', char=8),
        ],
        [(1, '0'), (2, '1/2')],
        '1/2',
    )
    previous, grace, following = data.timeline['events']
    assert previous['end'] == pytest.approx(362 / 768)
    assert grace['start'] == previous['end']
    assert grace['end'] == following['start'] == pytest.approx(0.5)
    assert grace['grace'] is True
    assert previous['grace'] is following['grace'] is False
    assert following['end'] == pytest.approx(1)


def test_extract_pickup_native_first_bar_starts_at_zero(extract_case):
    data = extract_case(
        [note(bar=0, bar_start='-3/4'), note('1/4', char=4, bar=1, bar_start='1/4')],
        [(0, '-3/4'), (1, '1/4'), (2, '1/2')],
        '1/2',
    )
    assert data.timeline['measures'] == [
        {'id': 'measure-0', 'number': 0, 'start': 0, 'end': 0.5},
        {'id': 'measure-1', 'number': 1, 'start': 0.5, 'end': 1},
    ]


@pytest.mark.parametrize('other_voice', ['melody', 'another-voice'])
def test_extract_rejects_ambiguous_printed_source_reuse(
    core, extract_case, other_voice
):
    with pytest.raises(core.PlaybackError, match='source symbol.*ambiguous'):
        extract_case(
            [note(), note('1/4', voice=other_voice)],
            [(1, '0'), (2, '1/2')],
            '1/2',
        )


def test_extract_rejects_reset_to_identical_bar_key(core, extract_case):
    with pytest.raises(core.PlaybackError, match='measure|bar|ambiguous'):
        extract_case(
            [note(), note('1/4', char=4)],
            [(1, '0'), (1, '0'), (2, '1/2')],
            '1/2',
        )


def test_extract_rejects_one_played_bar_mapping_to_two_written_bars(core, extract_case):
    with pytest.raises(
        core.PlaybackError, match='cannot be mapped to one written measure'
    ):
        extract_case(
            [note(), note('1/4', char=4, bar=2, bar_start='1/4')],
            [(1, '0'), (2, '1/4'), (3, '1/2')],
            '1/2',
            expanded=[note(), note('1/4', char=4)],
            expanded_bars=[(1, '0'), (2, '1/2')],
        )


def test_namespace_svg_rewrites_ids_references_paint_and_aria(core):
    source = svg(
        '<title id="title">Score</title><desc id="description">Music</desc>'
        '<defs><path id="glyph"/><clipPath id="clip"/><linearGradient id="paint"/></defs>'
        '<style>.note { fill: url("#paint"); clip-path: url(#clip); }</style>'
        '<g id="group" aria-labelledby="title description" aria-describedby="description" '
        'clip-path="url(#clip)" style="fill: url(\'#paint\')">'
        '<use href="#glyph"/><use xlink:href="#glyph"/></g>'
    )
    root = ET.fromstring(core.namespace_svg(source, 'score:1'))
    assert {element.get('id') for element in root.iter() if element.get('id')} == {
        f'score-1-{name}'
        for name in ('title', 'description', 'glyph', 'clip', 'paint', 'group')
    }
    group = root.find(f'{{{core.SVG}}}g')
    assert group.get('aria-labelledby') == 'score-1-title score-1-description'
    assert group.get('aria-describedby') == 'score-1-description'
    assert group.get('clip-path') == 'url(#score-1-clip)'
    assert group.get('style') == 'fill: url(#score-1-paint)'
    uses = group.findall(f'{{{core.SVG}}}use')
    assert uses[0].get('href') == uses[1].get(core.HREF) == '#score-1-glyph'
    style = root.find(f'{{{core.SVG}}}style').text
    assert 'url(#score-1-paint)' in style
    assert 'url(#score-1-clip)' in style
    assert 'Score' in ''.join(root.itertext())


def test_namespace_svg_local_urls_allow_whitespace(core):
    source = svg(
        '<defs><clipPath id="clip"/></defs><g style="clip-path: URL( \'#clip\' )"/>'
    )
    root = ET.fromstring(core.namespace_svg(source, 'one'))
    assert root.find(f'{{{core.SVG}}}g').get('style') == 'clip-path: url(#one-clip)'


@pytest.mark.parametrize(
    'content',
    [
        '<script>alert(1)</script>',
        '<SCRIPT>alert(1)</SCRIPT>',
        '<animate attributeName="href" values="javascript:alert(1)"/>',
        '<foreignObject><div>HTML</div></foreignObject>',
        '<path onload="alert(1)"/>',
        '<g onclick="alert(1)"/>',
        '<path ONMOUSEOVER="alert(1)"/>',
        '<image href="file:///tmp/secret.svg"/>',
        '<use xlink:href="other.svg#glyph"/>',
        '<image href="https://example.com/image.svg"/>',
        '<image HREF="https://example.com/image.svg"/>',
        '<image xlink:href="http://example.com/image.png"/>',
        '<use href="https://example.com/score.svg#glyph"/>',
        '<image href="data:image/svg+xml;base64,PHN2Zz4="/>',
        '<path fill="url(https://example.com/paint.svg#gradient)"/>',
        '<style>.note { fill: url("//example.com/paint.svg#x"); }</style>',
        '<style>@import "https://example.com/style.css";</style>',
    ],
)
def test_namespace_svg_rejects_executable_or_external_resources(core, content):
    with pytest.raises(core.PlaybackError):
        core.namespace_svg(svg(content), 'safe')


@pytest.mark.parametrize('source', ['<html/>', '<svg', '<svg/>'])
def test_namespace_svg_rejects_invalid_svg(core, source):
    with pytest.raises(core.PlaybackError):
        core.namespace_svg(source, 'safe')


def test_prepare_source_preserves_original_point_and_click_text(core):
    source = (
        '% Keep pointAndClickOff literally in comments.\n'
        '\\version "2.26.0"\n'
        '\\pointAndClickOff\n'
        '\\markup "pointAndClickOff"\n'
        "{ c'4 }\n"
    )
    prepared = core.prepare_source(source)
    include, original = prepared.split('\n', 1)
    assert include.startswith('\\include "')
    assert include.endswith('/resources/playback.ily"')
    assert original == source
