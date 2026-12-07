====================
Interactive playback
====================

Interactive playback is an **opt-in HTML feature**. It connects LilyPond's
native music events to the generated SVG and audio; it does not recognize notes
from an audio recording. All engraving and synthesis happen during the Sphinx
build. The browser only needs the generated files.

Enabling the player
===================

Add ``:interactive:`` to a block directive:

.. code-block:: rst

   .. lily::
      :interactive:

      \version "2.26.0"
      \score {
        \new Staff {
          \time 2/4
          \tempo 4 = 120
          \repeat volta 2 { c'4 d'4 }
        }
        \layout {}
        \midi {}
      }

The same option works with ``lilyinclude``, ``jianpu`` and ``jianpuinclude``.
The score must generate both notation and one MIDI output. For example:

.. code-block:: rst

   .. jianpu::
      :interactive:

      1=C
      2/4
      4=120
      R{ 1 2 }

Alternatively, set :std:confval:`lilypond_interactive` to enable interaction for all
block scores. Use ``:nointeractive:`` to keep an individual score static.
``:noaudio:`` also keeps a score static when the global setting is enabled.
Explicit ``:interactive:`` cannot be combined with ``:nointeractive:`` or
``:noaudio:``. Inline roles remain static.

The default is unchanged: scores without an opt-in use the existing static
images and audio controls. Non-HTML builders use the existing rendering path.

Player behavior
===============

The current notes have a colored highlight and the current measure has a pale
background. The optional follow checkbox scrolls by measure; its initial state
is controlled by :std:confval:`lilypond_playback_follow`.

Click a note or measure background to seek, without changing whether audio is
playing or paused. Tab, Enter and Space provide keyboard access. If a printed
symbol occurs more than once during playback, the closest occurrence is chosen;
a tie chooses the earlier occurrence. A menu lets you choose another pass.

Interactive scores put controls above the notation by default. The existing
``:controls: top`` / ``:controls: bottom`` and ``:loop:`` options still apply.
The ``lilypond_score_color_scheme`` setting also applies to the inline SVG.

Repeats stay folded on paper. The playback pass unfolds them natively and its
MIDI is used for audio synthesis. This includes repeats in a score that combines
``\layout`` and ``\midi``; you do not need to rewrite that score into separate
layout and MIDI blocks.

Supported scope and fallback
============================

This first implementation requires **LilyPond 2.26.0**. Its grace-note timing is
matched to that version's MIDI engine, rather than extrapolated to other
versions. Existing LilyPond, TiMidity++ and optional FFmpeg dependencies still
apply; no browser-side engraving library or remote service is required.

Currently one layout score and one MIDI/audio output are supported per
directive. Multiple voices are supported when their printed symbols have
unambiguous source locations. A reference voice with the most complete measure
coverage supplies the measure map. Symbols on other voices are included when
they can be mapped unambiguously.

Unsupported cases include a source expression printed at several positions
(such as reusing the same music variable on two staves), unresolvable measures,
and grace notes before the beginning of the score. A warning explains why
interaction could not be generated, and the extension renders a static score
instead. The layout and MIDI expressions must describe the same performance.

Literal local LilyPond includes are tracked as Sphinx dependencies, including
nested includes. Arbitrary Scheme file I/O, dynamically computed includes and
external environment changes are not dependency-tracked; explicitly declare
such dependencies in the documentation project or perform a clean rebuild.

Implementation and cache
========================

The Sphinx-independent ``sphinxnotes.lilypond.playback`` module converts native
events, the actual MIDI tempo map and SVG source links into a timeline. A packaged
LilyPond helper uses the native music preprocessing hook, before length caching;
it does not rewrite ``\score`` expressions with regular expressions or use
``python-ly`` to calculate musical time. The project still uses ``python-ly`` for
its existing source wrapper and transposition.

Compiled results are cached separately from static scores. The key includes
source, engraving/audio arguments, include contents, crop mode, LilyPond version,
event helper and timeline schema. Rendering-only choices such as the color
scheme do not require another LilyPond run. Cache publication uses a local
staging directory so partial results are not shared between parallel writers.

Local source links are removed from SVG output, and SVG IDs and local references
are namespaced independently for each placement on a page. The browser code and
styles are loaded only on pages that successfully rendered an interactive score.

Developer checks
----------------

``make test`` includes pure conversion tests and Sphinx/cache tests. Native
engraving tests additionally run when LilyPond 2.26.0 is available; otherwise
those tests are skipped. They do not require audio synthesis.

With the runtime tools and an existing Node Playwright/Chromium environment,
the browser fixture can be built and checked independently:

.. code-block:: sh

   output="${XDG_CACHE_HOME:-$HOME/.cache}/sphinxnotes-lilypond-tests"
   PYTHONPATH=src python3 -m sphinx -b html -W tests/roots/test-playback "$output"
   node tests/check_playback_browser.cjs "$output"

Set ``CHROMIUM_EXECUTABLE`` if Chromium is not at ``/usr/bin/chromium`` and
configure Node's module search path for the existing Playwright installation.
The browser check covers independent players, seeking, repeat selection, legacy
track menus, theme overrides and print styles.
