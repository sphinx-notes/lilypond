"""Sphinx-independent conversion of native LilyPond events to SVG timelines."""

import posixpath
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from urllib.parse import unquote

import mido

SCHEMA_VERSION = 1
SVG = 'http://www.w3.org/2000/svg'
HREF = '{http://www.w3.org/1999/xlink}href'
ET.register_namespace('', SVG)
ET.register_namespace('xlink', 'http://www.w3.org/1999/xlink')


class PlaybackError(ValueError):
    """The input cannot be represented reliably as an interactive score."""


@dataclass(frozen=True)
class Event:
    voice: str
    kind: str
    origin: tuple[str, int, int]
    main: Fraction
    grace: Fraction
    length: Fraction
    grace_length: Fraction
    bar: tuple[int, Fraction]
    pitch: int | None


@dataclass
class NativeData:
    events: list[Event]
    bars: list[tuple[int, Fraction]]
    end: tuple[Fraction, Fraction]


@dataclass
class PlaybackData:
    svgs: list[str]
    timeline: dict


def resource_path() -> Path:
    return Path(__file__).with_name('resources') / 'playback.ily'


def prepare_source(source: str) -> str:
    filename = str(resource_path()).replace('\\', '/').replace('"', '\\"')
    return f'\\include "{filename}"\n' + source


def filename_key(filename: str) -> str:
    return posixpath.normpath(unquote(filename).replace('\\', '/'))


def read_native(filename: Path) -> NativeData:
    events = []
    bars = []
    ends = {}
    scores = set()
    try:
        for line in filename.read_text(encoding='utf-8').splitlines():
            fields = line.split('\t')
            score = int(fields[1])
            scores.add(score)
            if fields[0] == 'B' and len(fields) == 4:
                bars.append((int(fields[2]), Fraction(fields[3])))
            elif fields[0] == 'E' and len(fields) == 4:
                ends[score] = (Fraction(fields[2]), Fraction(fields[3]))
            elif fields[0] == 'N' and len(fields) == 14:
                events.append(
                    Event(
                        unquote(fields[2]),
                        fields[3],
                        (filename_key(fields[4]), int(fields[5]), int(fields[6])),
                        Fraction(fields[7]),
                        Fraction(fields[8]),
                        Fraction(fields[9]),
                        Fraction(fields[10]),
                        (int(fields[11]), Fraction(fields[13])),
                        None if fields[12] == '-' else int(fields[12]),
                    )
                )
            else:
                raise PlaybackError(f'Unexpected native record: {line}')
    except (IndexError, ValueError, ZeroDivisionError) as error:
        raise PlaybackError(
            f'Invalid native event data in {filename}: {error}'
        ) from error
    if len(scores) != 1 or len(ends) != 1 or not bars or not events:
        raise PlaybackError('Interactive playback requires exactly one layout score')
    return NativeData(events, bars, next(iter(ends.values())))


def midi_tick(main: Fraction, grace: Fraction = Fraction(0)) -> int:
    # LilyPond 2.26.0, lily/audio-item.cc: moment_to_real / moment_to_ticks.
    tick = int((main + Fraction(9, 40) * grace) * 1536)
    if tick < 0:
        raise PlaybackError('Grace notes before the start of the score are unsupported')
    return tick


def midi_timing(filename: Path) -> dict:
    midi = mido.MidiFile(filename)
    if midi.type not in (0, 1) or midi.ticks_per_beat != 384:
        raise PlaybackError('Unsupported MIDI timing format')
    tick = 0
    tempos = [(0, 500000)]
    for message in mido.merge_tracks(midi.tracks):
        tick += message.time
        if message.type == 'set_tempo':
            if tempos[-1][0] == tick:
                tempos[-1] = (tick, message.tempo)
            else:
                tempos.append((tick, message.tempo))
    return {'tempos': tempos, 'duration': midi.length}


def seconds_at(tick: int, timing: dict) -> float:
    seconds = 0.0
    for index, (start, tempo) in enumerate(timing['tempos']):
        if tick <= start:
            break
        end = (
            timing['tempos'][index + 1][0]
            if index + 1 < len(timing['tempos'])
            else tick
        )
        seconds += mido.tick2second(min(tick, end) - start, 384, tempo)
    return seconds


def svg_tree(text: str) -> ET.Element:
    try:
        root = ET.fromstring(text)
    except ET.ParseError as error:
        raise PlaybackError(f'Invalid SVG: {error}') from error
    if root.tag != f'{{{SVG}}}svg':
        raise PlaybackError('Expected an SVG document')
    for element in root.iter():
        local = element.tag.rsplit('}', 1)[-1].lower()
        if local in (
            'script',
            'foreignobject',
            'animate',
            'animatemotion',
            'animatetransform',
            'set',
            'discard',
        ):
            raise PlaybackError('Executable or animated SVG content is unsupported')
        for key, value in element.attrib.items():
            if key.rsplit('}', 1)[-1].lower().startswith('on'):
                raise PlaybackError('SVG event handlers are unsupported')
            if key.rsplit('}', 1)[-1].lower() == 'href':
                tag = local
                local = value.startswith(('textedit:', '#'))
                hyperlink = tag == 'a' and value.startswith(('https://', 'http://'))
                image = tag == 'image' and value.startswith(
                    (
                        'data:image/png;base64,',
                        'data:image/jpeg;base64,',
                    )
                )
                if not (local or hyperlink or image):
                    raise PlaybackError('External SVG resources are unsupported')
        values = list(element.attrib.values())
        if local == 'style' and element.text:
            values.append(element.text)
            if '@import' in element.text.lower():
                raise PlaybackError('External SVG styles are unsupported')
        for value in values:
            for target in re.findall(r'url\(([^)]*)\)', value, re.IGNORECASE):
                if not target.strip(' \t\r\n\'"').startswith('#'):
                    raise PlaybackError('External SVG paint resources are unsupported')
    return root


def namespace_svg(text: str, prefix: str) -> str:
    root = svg_tree(text)
    prefix = re.sub(r'[^a-zA-Z0-9_-]', '-', prefix)

    def urls(value):
        def replace(match):
            target = match[1].strip().strip('\'"').strip()
            return f'url(#{prefix}-{target[1:]})'

        return re.sub(r'url\(([^)]*)\)', replace, value, flags=re.IGNORECASE)

    for element in root.iter():
        for key, value in list(element.attrib.items()):
            if key == 'id':
                element.set(key, f'{prefix}-{value}')
            elif key.rsplit('}', 1)[-1].lower() == 'href':
                if value.startswith('textedit:'):
                    del element.attrib[key]
                elif value.startswith('#'):
                    element.set(key, f'#{prefix}-{value[1:]}')
            elif key in ('aria-labelledby', 'aria-describedby'):
                element.set(
                    key,
                    ' '.join(f'{prefix}-{identifier}' for identifier in value.split()),
                )
            elif 'url(' in value.lower():
                element.set(key, urls(value))
        if element.tag.rsplit('}', 1)[-1].lower() == 'style' and element.text:
            element.text = urls(element.text)
    return ET.tostring(root, encoding='unicode')


def extract(
    svg_files: list[Path], folded_file: Path, expanded_file: Path, midi_file: Path
) -> PlaybackData:
    folded = read_native(folded_file)
    expanded = read_native(expanded_file)
    timing = midi_timing(midi_file)
    duration = seconds_at(midi_tick(*expanded.end), timing)
    if abs(duration - timing['duration']) > 0.02:
        raise PlaybackError('Layout and MIDI describe different playback durations')
    roots = [svg_tree(p.read_text(encoding='utf-8')) for p in svg_files]
    anchors = defaultdict(list)
    for root in roots:
        for element in root.iter():
            href = element.get(HREF, element.get('href', ''))
            if href.startswith('textedit://'):
                file, line, char, _column = href[len('textedit://') :].rsplit(':', 3)
                key = filename_key(file), int(line), int(char)
                anchors[key].append(element)
                element.attrib.pop(HREF, None)
                element.attrib.pop('href', None)
    positions = defaultdict(set)
    for event in folded.events:
        if event.origin in anchors:
            positions[event.origin].add((event.voice, event.main, event.grace))
    if not positions:
        raise PlaybackError('No visible musical events have SVG source links')
    if any(len(occurrences) != 1 for occurrences in positions.values()):
        raise PlaybackError(
            'A source symbol is printed more than once; its SVG position is ambiguous'
        )
    coverage = defaultdict(set)
    for event in folded.events:
        if event.origin in anchors:
            coverage[event.voice].add(event.bar)
    reference = max(coverage, key=lambda voice: len(coverage[voice]))
    expected_bars = {
        key
        for index, key in enumerate(folded.bars)
        if (Fraction(0) if index == 0 else key[1]) < folded.end[0]
    }
    if not expected_bars.issubset(
        {event.bar for event in folded.events if event.voice == reference}
    ):
        raise PlaybackError('A written measure has no reference-voice events')
    written_bars = {key: index for index, key in enumerate(folded.bars)}
    reference_origins = {e.origin: e.bar for e in folded.events if e.voice == reference}
    played_bars = defaultdict(set)
    for event in expanded.events:
        if event.voice == reference:
            if event.origin not in reference_origins:
                raise PlaybackError(
                    'The voice structure changes when repeats are unfolded'
                )
            played_bars[event.bar].add(reference_origins[event.origin])
    measures = []
    played_ids = {}
    for index, key in enumerate(expanded.bars):
        moment = Fraction(0) if index == 0 else key[1]
        start = seconds_at(midi_tick(moment), timing)
        if start >= duration:
            continue
        if len(played_bars[key]) != 1:
            raise PlaybackError(
                'A playback measure cannot be mapped to one written measure'
            )
        written = next(iter(played_bars[key]))
        identifier = f'measure-{written_bars[written]}'
        end = (
            seconds_at(midi_tick(expanded.bars[index + 1][1]), timing)
            if index + 1 < len(expanded.bars)
            else duration
        )
        measures.append(
            {
                'id': identifier,
                'number': written[0],
                'start': start,
                'end': min(end, duration),
            }
        )
        played_ids[key] = identifier
    if (
        not measures
        or measures[0]['start'] != 0
        or measures[-1]['end'] != duration
        or any(m['end'] <= m['start'] for m in measures)
        or any(a['end'] != b['start'] for a, b in pairwise(measures))
    ):
        raise PlaybackError('Incomplete measure timeline')
    associations = defaultdict(set)
    for event in expanded.events:
        if event.origin in anchors and event.bar in played_ids:
            associations[event.origin].add(played_ids[event.bar])
    ids = {}
    labels = {}
    for event in folded.events:
        if event.origin not in anchors or event.origin in ids:
            continue
        key = event.origin
        ids[key] = f'note-{len(ids)}'
        text = [' '.join(''.join(a.itertext()).split()) for a in anchors[key]]
        labels[key] = next(
            (t for t in text if t),
            'Rest'
            if event.kind == 'rest'
            else f'MIDI {event.pitch}'
            if event.pitch is not None
            else 'Note',
        )
        for anchor in anchors[key]:
            anchor.set('data-note-id', ids[key])
            anchor.set('aria-label', labels[key])
            if len(associations[key]) == 1:
                anchor.set('data-measure-id', next(iter(associations[key])))
    represented = {
        next(iter(values)) for values in associations.values() if len(values) == 1
    }
    if any(m['id'] not in represented for m in measures):
        raise PlaybackError('A measure has no unambiguous visible symbols')
    entries = []
    for event in expanded.events:
        if event.origin not in ids:
            continue
        start = midi_tick(event.main, event.grace)
        if event.grace and not event.grace_length:
            end = midi_tick(event.main, event.grace + event.length)
        else:
            end = midi_tick(event.main + event.length, event.grace + event.grace_length)
        entries.append(
            {
                'id': ids[event.origin],
                'label': labels[event.origin],
                'start_tick': start,
                'end_tick': end,
                'voice': event.voice,
                'grace': bool(event.grace),
            }
        )
    grace_starts = defaultdict(list)
    for entry in entries:
        if entry['grace']:
            grace_starts[entry['voice']].append(entry['start_tick'])
    for entry in entries:
        if not entry['grace']:
            earlier = [
                t
                for t in grace_starts[entry['voice']]
                if entry['start_tick'] < t < entry['end_tick']
            ]
            if earlier:
                entry['end_tick'] = min(earlier)
        entry['start'] = seconds_at(entry.pop('start_tick'), timing)
        entry['end'] = seconds_at(entry.pop('end_tick'), timing)
        if entry['end'] <= entry['start']:
            raise PlaybackError('A visible event has no playback duration')
    entries.sort(key=lambda e: e['start'])
    return PlaybackData(
        [ET.tostring(root, encoding='unicode') for root in roots],
        {
            'schema': SCHEMA_VERSION,
            'duration': duration,
            'events': entries,
            'measures': measures,
        },
    )
