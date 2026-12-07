(() => {
  "use strict";

  const rootSelector = "[data-lilypond-playback]";
  const initialized = new WeakSet();

  function initialize(root) {
    if (initialized.has(root)) return;
    const own = (selector) => [...root.querySelectorAll(selector)]
      .filter((element) => element.closest(rootSelector) === root);
    const audio = own("audio")[0];
    const output = own(".position")[0];
    const data = own(".timeline")[0];
    if (!audio || !output || !data) return;

    let timeline;
    try {
      timeline = JSON.parse(data.textContent);
    } catch (error) {
      console.error("Invalid LilyPond playback timeline", error, root);
      return;
    }
    initialized.add(root);
    root.classList.add("lilypond-playback");

    const events = timeline.events || [];
    const measures = timeline.measures || [];
    const notes = own(".notation svg [data-note-id]");
    const follow = own(".follow")[0];
    const eventsById = groupById(events);
    const measuresById = groupById(measures);
    const picker = document.createElement("label");
    picker.className = "occurrence-picker";
    picker.hidden = true;
    picker.append("Occurrence: ");
    const select = document.createElement("select");
    select.className = "occurrence-select";
    picker.append(select);
    output.after(picker);
    root.classList.toggle("has-measures", measures.length > 0);

    let selectedOccurrences = [];
    let measureRects = [];
    let frame = null;
    let geometryFrame = null;
    let lastFollowed = null;

    function seek(occurrences) {
      selectedOccurrences = [...occurrences].sort((a, b) => a.start - b.start);
      const nearest = selectedOccurrences.reduce((best, event, index) =>
        Math.abs(event.start - audio.currentTime) <
        Math.abs(selectedOccurrences[best].start - audio.currentTime) ? index : best, 0);
      select.replaceChildren(...selectedOccurrences.map((event, index) => {
        const option = document.createElement("option");
        option.value = index;
        option.textContent = `Pass ${index + 1} · ${event.start.toFixed(2)} s`;
        return option;
      }));
      select.selectedIndex = nearest;
      picker.hidden = selectedOccurrences.length < 2;
      audio.currentTime = selectedOccurrences[nearest].start;
      lastFollowed = null;
      render();
    }

    select.addEventListener("change", () => {
      audio.currentTime = selectedOccurrences[select.selectedIndex].start;
      lastFollowed = null;
      render();
    });

    function makeSeekable(element, occurrences, label) {
      if (!occurrences.length) return;
      element.classList.add("seek-target");
      element.setAttribute("role", "button");
      element.setAttribute("tabindex", "0");
      element.setAttribute("aria-label", `${label}; seek${occurrences.length > 1 ? `; ${occurrences.length} occurrences` : ""}`);
      element.addEventListener("click", (event) => {
        event.preventDefault();
        event.stopPropagation();
        seek(occurrences);
      });
      element.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          event.stopPropagation();
          seek(occurrences);
        }
      });
    }

    notes.forEach((note) => {
      const occurrences = eventsById.get(note.dataset.noteId) || [];
      makeSeekable(note, occurrences, occurrences[0]?.label || "Note");
    });
    own(".notation svg [data-measure-id]:not([data-note-id])").forEach((symbol) => {
      const occurrences = measuresById.get(symbol.dataset.measureId) || [];
      makeSeekable(symbol, occurrences, `Measure ${occurrences[0]?.number}`);
    });

    function rebuildMeasures() {
      geometryFrame = null;
      own(".measure-layer").forEach((layer) => layer.remove());
      measureRects = [];
      if (!measures.length) {
        render();
        return;
      }

      own(".notation svg").forEach((svg) => {
        const matrix = svg.getScreenCTM();
        if (!matrix || matrix.a * matrix.d - matrix.b * matrix.c === 0) return;
        const inverse = matrix.inverse();
        function bounds(element) {
          const rect = element.getBoundingClientRect();
          const points = [
            [rect.left, rect.top], [rect.right, rect.top],
            [rect.left, rect.bottom], [rect.right, rect.bottom],
          ].map(([x, y]) => new DOMPoint(x, y).matrixTransform(inverse));
          return {
            left: Math.min(...points.map((point) => point.x)),
            right: Math.max(...points.map((point) => point.x)),
            top: Math.min(...points.map((point) => point.y)),
            bottom: Math.max(...points.map((point) => point.y)),
          };
        }
        const boundaries = [...svg.querySelectorAll("g[data-bar-boundary]")].map((bar) => ({
          ...bounds(bar), number: Number(bar.dataset.barBoundary),
        }));
        const layer = document.createElementNS(svg.namespaceURI, "g");
        layer.classList.add("measure-layer");
        svg.insertBefore(layer, svg.firstChild);
        measuresById.forEach((occurrences, id) => {
          const number = occurrences[0].number;
          const symbols = [...svg.querySelectorAll("[data-measure-id]")]
            .filter((symbol) => symbol.dataset.measureId === id && !layer.contains(symbol))
            .map(bounds).sort((a, b) => a.top - b.top || a.left - b.left);
          const rows = [];
          symbols.forEach((symbol) => {
            const row = rows.find((candidate) =>
              symbol.top <= candidate.bottom + 1.5 && symbol.bottom >= candidate.top - 1.5);
            if (row) {
              row.left = Math.min(row.left, symbol.left);
              row.right = Math.max(row.right, symbol.right);
              row.top = Math.min(row.top, symbol.top);
              row.bottom = Math.max(row.bottom, symbol.bottom);
            } else {
              rows.push({ ...symbol });
            }
          });
          rows.forEach((row) => {
            const centerY = (row.top + row.bottom) / 2;
            const distanceY = (bar) => Math.abs((bar.top + bar.bottom) / 2 - centerY);
            const nearby = boundaries.filter((bar) =>
              distanceY(bar) <= Math.max(3, (row.bottom - row.top) / 2 + 1.5));
            const leftBars = nearby.filter((bar) => bar.right <= row.left + 0.3)
              .sort((a, b) => b.right - a.right || distanceY(a) - distanceY(b));
            const rightBars = nearby.filter((bar) => bar.left >= row.right - 0.3)
              .sort((a, b) => a.left - b.left || distanceY(a) - distanceY(b));
            const leftBar = leftBars.find((bar) => bar.number === number) || leftBars[0];
            const rightBar = rightBars.find((bar) => bar.number === number + 1) || rightBars[0];
            const left = leftBar ? (leftBar.left + leftBar.right) / 2 : row.left - 1.2;
            const right = rightBar ? (rightBar.left + rightBar.right) / 2 : row.right + 1.2;
            const rect = document.createElementNS(svg.namespaceURI, "rect");
            rect.classList.add("measure-background");
            rect.dataset.measureId = id;
            rect.setAttribute("x", left);
            rect.setAttribute("y", row.top - 0.8);
            rect.setAttribute("width", right - left);
            rect.setAttribute("height", row.bottom - row.top + 1.6);
            rect.setAttribute("rx", "0.35");
            makeSeekable(rect, occurrences, `Measure ${number}`);
            layer.append(rect);
            measureRects.push(rect);
          });
        });
      });
      render();
    }

    function render() {
      const time = audio.currentTime;
      const currentEvents = audio.ended ? [] : events.filter((event) =>
        event.start <= time && time < event.end);
      const activeIds = new Set(currentEvents.map((event) => event.id));
      const currentMeasure = audio.ended ? null : measures.find((measure) =>
        measure.start <= time && time < measure.end);
      notes.forEach((note) => {
        note.classList.toggle("is-active", activeIds.has(note.dataset.noteId));
      });
      measureRects.forEach((rect) => {
        rect.classList.toggle("is-active", rect.dataset.measureId === currentMeasure?.id);
      });

      const labels = currentEvents.map((event) => event.label).filter(Boolean).join("、") || "—";
      const duration = Number.isFinite(timeline.duration) ? timeline.duration : audio.duration;
      output.textContent = `${time.toFixed(2)} / ${Number.isFinite(duration) ? duration.toFixed(2) : "—"} s · ${labels}${currentMeasure ? ` · Measure ${currentMeasure.number}` : ""}`;

      const current = measures.length ? currentMeasure : currentEvents[0];
      const followKey = current ? `${current.id}:${current.start}` : null;
      if (follow?.checked && !audio.paused && followKey && followKey !== lastFollowed) {
        const glyph = measures.length
          ? measureRects.find((rect) => rect.dataset.measureId === current.id)
          : notes.find((note) => note.dataset.noteId === current.id);
        if (glyph) {
          const rect = glyph.getBoundingClientRect();
          const controls = own('.controls')[0]?.getBoundingClientRect();
          const top = controls && controls.top >= 0 && controls.top < window.innerHeight
            ? Math.max(24, controls.bottom + 16) : 24;
          if (rect.top < top || rect.bottom > window.innerHeight - 24 ||
              rect.left < 0 || rect.right > window.innerWidth) {
            glyph.scrollIntoView({ block: "center", inline: "nearest", behavior: "smooth" });
          }
          lastFollowed = followKey;
        }
      }
    }

    function stopFrame() {
      if (frame !== null) {
        cancelAnimationFrame(frame);
        frame = null;
      }
    }

    function tick() {
      frame = null;
      if (!root.isConnected) return;
      render();
      if (!audio.paused && !audio.ended) frame = requestAnimationFrame(tick);
    }

    function scheduleGeometry() {
      if (geometryFrame === null && root.isConnected) {
        geometryFrame = requestAnimationFrame(rebuildMeasures);
      }
    }

    audio.addEventListener("play", () => {
      stopFrame();
      tick();
    });
    ["pause", "ended"].forEach((event) => audio.addEventListener(event, () => {
      stopFrame();
      render();
    }));
    ["seeking", "seeked", "timeupdate", "loadedmetadata", "durationchange"].forEach((event) => {
      audio.addEventListener(event, render);
    });
    follow?.addEventListener("change", () => {
      lastFollowed = null;
      render();
    });
    window.addEventListener("resize", scheduleGeometry);
    if (typeof ResizeObserver !== "undefined") {
      const observer = new ResizeObserver(scheduleGeometry);
      own(".notation").forEach((notation) => observer.observe(notation));
    }
    if (document.fonts) {
      document.fonts.ready.then(scheduleGeometry);
      document.fonts.addEventListener("loadingdone", scheduleGeometry);
    }
    rebuildMeasures();
    if (!audio.paused && !audio.ended) tick();
  }

  function groupById(items) {
    const groups = new Map();
    items.forEach((item) => {
      if (!groups.has(item.id)) groups.set(item.id, []);
      groups.get(item.id).push(item);
    });
    return groups;
  }

  function initializeAll() {
    document.querySelectorAll(rootSelector).forEach(initialize);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initializeAll, { once: true });
  } else {
    initializeAll();
  }
})();
