"""Sphinx adapter for the independent playback data converter."""

import errno
import html
import json
import re
import shutil
import subprocess
import tempfile
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from ly import docinfo, document
from ly.lex import scheme
from sphinx.util import logging
from sphinx.util.osutil import relative_uri

from . import lilypond, midi, playback

logger = logging.getLogger(__name__)


@lru_cache(maxsize=16)
def tool_version(arguments: tuple[str, ...]) -> str:
    result = subprocess.run(
        [*arguments, '--version'], capture_output=True, text=True, check=False
    )
    match = re.search(r'GNU LilyPond (\d+\.\d+\.\d+)\b', result.stdout)
    if result.returncode or not match:
        raise playback.PlaybackError(
            f'Cannot determine LilyPond version: {result.stderr}'
        )
    return match[1]


def dependencies(source: str, search_paths: list[Path]) -> list[Path]:
    found = set()

    def visit(text, directories):
        info = docinfo.DocInfo(document.Document(text))
        loads = (
            info.scheme_load_args()
            if next(info.find_all('load', scheme.Keyword), None) is not None
            else []
        )
        for name in info.include_args() + loads:
            candidates = (
                [Path(name)]
                if Path(name).is_absolute()
                else [p / name for p in directories]
            )
            filename = next((p.resolve() for p in candidates if p.is_file()), None)
            if filename is None or filename in found:
                continue
            found.add(filename)
            if filename.suffix in ('.ly', '.ily'):
                visit(
                    filename.read_text(encoding='utf-8'),
                    [filename.parent, *directories],
                )

    visit(source, search_paths)
    return sorted(found)


def track_dependencies(env, node):
    search = [
        Path(node['source_dir']),
        *map(Path, lilypond.Config.include_paths),
        Path.cwd(),
    ]
    try:
        for filename in dependencies(node['lilysrc'], search):
            env.note_dependency(str(filename))
    except (OSError, UnicodeError) as error:
        node['_playback_dependency_error'] = str(error)


def cache_key(source, node, includes, dependency_files, version):
    settings = {
        'schema': playback.SCHEMA_VERSION,
        'helper': sha256(playback.resource_path().read_bytes()).hexdigest(),
        'source': source,
        'crop': node.get('crop'),
        'version': version,
        'lilypond': lilypond.Config.lilypond_args,
        'timidity': lilypond.Config.timidity_args,
        'ffmpeg': lilypond.Config.ffmpeg_args,
        'audio_format': lilypond.Config.audio_format,
        'audio_volume': lilypond.Config.audio_volume,
        'includes': includes,
        'dependencies': [
            (str(p), sha256(p.read_bytes()).hexdigest()) for p in dependency_files
        ],
    }
    return sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()


def compile_score(source: str, directory: Path, includes: list[str], crop: bool):
    prepared = lilypond.Document(playback.prepare_source(source))
    output = prepared.output(
        str(directory),
        crop,
        score_format='svg',
        include_paths=includes,
        extra_args=['-dprint-pages', '-dpoint-and-click'],
        generate_audio=False,
    )
    if len(output.midis) != 1:
        raise playback.PlaybackError(
            'Interactive playback requires exactly one MIDI/audio output'
        )
    selected = (
        [output.cropped_score]
        if output.cropped_score
        else [output.score]
        if output.score
        else output.paged_scores
    )
    expanded = directory / 'events'
    expanded.mkdir()
    args = [
        *lilypond.Config.lilypond_args,
        '-dbackend=svg',
        '-dno-print-pages',
        '-o',
        str(expanded / 'music'),
    ]
    for path in includes:
        args += ['--include', path]
    args.append(output.source)
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    if result.returncode or 'programming error:' in result.stderr:
        raise playback.PlaybackError(
            f'Native event export failed:\n{result.stderr}\n{result.stdout}'
        )
    expanded_midis = sorted(expanded.glob('*.midi'))
    if len(expanded_midis) != 1:
        raise playback.PlaybackError(
            'Interactive playback requires exactly one expanded MIDI output'
        )
    shutil.copyfile(expanded_midis[0], output.midis[0])
    data = playback.extract(
        [Path(p) for p in selected],
        directory / 'music.playback',
        expanded / 'music.playback',
        Path(output.midis[0]),
    )
    midi.to_audio(
        lilypond.Config.timidity_args,
        lilypond.Config.ffmpeg_args,
        lilypond.Config.audio_format,
        lilypond.Config.audio_volume,
        output.midis[0],
    )
    for filename in directory.glob('*.svg'):
        if str(filename) not in selected:
            filename.unlink()
    for filename, svg in zip(selected, data.svgs, strict=True):
        Path(filename).write_text(svg, encoding='utf-8')
    Path(output.source).write_text(source, encoding='utf-8')
    (directory / 'music.playback').unlink()
    shutil.rmtree(expanded)
    if len(lilypond.Output(str(directory), score_format='svg').audios) != 1:
        raise playback.PlaybackError(
            'Audio synthesis did not produce the expected file'
        )
    (directory / 'playback.json').write_text(
        json.dumps(
            {
                'schema': playback.SCHEMA_VERSION,
                'svgs': data.svgs,
                'timeline': data.timeline,
            },
            ensure_ascii=False,
        ),
        encoding='utf-8',
    )


def render(translator, node) -> str | None:
    builder = translator.builder
    try:
        if node.get('_playback_dependency_error'):
            raise playback.PlaybackError(node['_playback_dependency_error'])
        version = tool_version(tuple(lilypond.Config.lilypond_args))
        if version != '2.26.0':
            raise playback.PlaybackError(
                f'Interactive playback currently requires LilyPond 2.26.0, found {version}'
            )
        doc = lilypond.Document(node['lilysrc'])
        if node.get('transpose'):
            doc.transpose(*node['transpose'].split(' ', maxsplit=1))
        source = doc.plaintext()
        source_dir = Path(node.get('source_dir', builder.srcdir))
        includes = [str(source_dir), *lilypond.Config.include_paths]
        files = dependencies(source, [Path(p) for p in includes] + [Path.cwd()])
        signature = cache_key(source, node, includes, files, version)
        cache = Path(builder.outdir) / '_lilypond' / f'interactive-{signature}'
        cached = None
        if cache.is_dir():
            try:
                cached = json.loads(
                    (cache / 'playback.json').read_text(encoding='utf-8')
                )
                if (
                    not isinstance(cached, dict)
                    or cached.get('schema') != playback.SCHEMA_VERSION
                    or not isinstance(cached.get('timeline'), dict)
                    or cached['timeline'].get('schema') != playback.SCHEMA_VERSION
                    or not isinstance(cached.get('svgs'), list)
                    or not cached['svgs']
                    or not all(isinstance(svg, str) for svg in cached['svgs'])
                    or not isinstance(cached['timeline']['events'], list)
                    or not isinstance(cached['timeline']['measures'], list)
                ):
                    raise ValueError('incompatible playback schema')
                for svg in cached['svgs']:
                    playback.svg_tree(svg)
                media = lilypond.Output(str(cache), score_format='svg')
                if len(media.midis) != 1 or len(media.audios) != 1:
                    raise ValueError('incomplete playback media')
            except (OSError, ValueError, KeyError, lilypond.Error) as error:
                logger.warning(
                    'Invalid interactive score cache; rebuilding: %s',
                    error,
                    location=node,
                )
                shutil.rmtree(cache)
                cached = None
        if cached is None:
            parent = builder.config.lilypond_builddir
            if parent:
                Path(parent).mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(
                prefix='sphinxnotes-playback-', dir=parent
            ) as temporary:
                work = Path(temporary) / 'score'
                work.mkdir()
                compile_score(source, work, includes, node.get('crop', True))
                cache.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(
                    prefix='.publish-', dir=cache.parent
                ) as staging:
                    published = Path(staging) / 'score'
                    shutil.copytree(work, published)
                    try:
                        published.rename(cache)
                    except OSError as error:
                        if error.errno not in (errno.EEXIST, errno.ENOTEMPTY):
                            raise
                        # A parallel writer completed the same content-addressed entry.
            cached = json.loads((cache / 'playback.json').read_text(encoding='utf-8'))
        output = lilypond.Output(str(cache), score_format='svg')
        relative = relative_uri(builder.get_target_uri(node['docname']), '.')
        audio = '/'.join(
            [relative.rstrip('/'), '_lilypond', cache.name, Path(output.audios[0]).name]
        ).lstrip('/')
        prefix = node['ids'][0]
        svgs = ''.join(
            playback.namespace_svg(svg, f'{prefix}-{index}')
            for index, svg in enumerate(cached['svgs'])
        )
        payload = json.dumps(cached['timeline'], ensure_ascii=False).replace(
            '<', r'\u003c'
        )
        follow = ' checked' if builder.config.lilypond_playback_follow else ''
        controls = (
            f'<div class="controls"><audio controls preload="metadata" src="{html.escape(audio, quote=True)}"'
            f'{" loop" if node.get("loop") else ""}></audio>'
            '<output class="position" aria-live="off"></output>'
            f'<label><input class="follow" type="checkbox"{follow}> Follow score</label></div>'
        )
        notation = f'<div class="notation">{svgs}</div>'
        body = (
            controls + notation
            if node.get('controls') == 'top'
            else notation + controls
        )
        node['_playback_rendered'] = True
        return (
            translator.starttag(
                node,
                'div',
                CLASS='sphinxnotes-lilypond lilypond-playback',
                **{
                    'data-lilypond-playback': '',
                    'data-color-scheme': builder.config.lilypond_score_color_scheme,
                },
            )
            + body
            + f'<script type="application/json" class="timeline">{payload}</script></div>'
        )
    except (playback.PlaybackError, lilypond.Error, midi.Error, OSError) as error:
        logger.warning(
            'Interactive playback unavailable; using a static score: %s',
            error,
            location=node,
        )
        return None
