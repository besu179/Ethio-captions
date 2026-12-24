/**
 * Inline caption editor supporting text edits, start/end timestamp edits,
 * playhead seek, split cue, merge with next cue, and delete cue.
 * Classic script (no ES modules) for CEP 11/12 file:// compatibility.
 */
(function (global) {
  function escapeHtml(text) {
    return String(text || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function pad2(n) {
    var v = Math.floor(Math.abs(n));
    return v < 10 ? "0" + v : String(v);
  }

  function fmtSec(seconds) {
    var s = Math.max(0, Number(seconds) || 0);
    var mins = Math.floor(s / 60);
    var secsVal = (s % 60).toFixed(2);
    if (secsVal.length < 5) secsVal = "0" + secsVal;
    return pad2(mins) + ":" + secsVal;
  }

  function parseTimeInput(raw, fallback) {
    var trimmed = String(raw || "").trim();
    if (!trimmed) return fallback;
    if (trimmed.indexOf(":") !== -1) {
      var parts = trimmed.split(":").map(Number);
      for (var i = 0; i < parts.length; i++) {
        if (!isFinite(parts[i])) return fallback;
      }
      if (parts.length === 2) return Math.max(0, parts[0] * 60 + parts[1]);
      if (parts.length === 3) return Math.max(0, parts[0] * 3600 + parts[1] * 60 + parts[2]);
    }
    var num = Number(trimmed);
    return isFinite(num) ? Math.max(0, num) : fallback;
  }

  function CaptionEditor(container, options) {
    options = options || {};
    this.container = container;
    this.onSeek = options.onSeek || function () {};
    this.onChange = options.onChange || function () {};
    this.segments = [];
    this.originSec = 0;
  }

  CaptionEditor.prototype.setSegments = function (segments, originSec) {
    this.segments = (segments || []).map(function (seg, i) {
      return {
        id: i + 1,
        start: Number(seg.start) || 0,
        end: Number(seg.end) || 0,
        text: seg.text || (seg.lines ? seg.lines.join(" ") : ""),
        lines: Array.isArray(seg.lines) ? seg.lines.slice() : [],
        confidence: seg.confidence !== undefined ? seg.confidence : null,
        words: Array.isArray(seg.words) ? seg.words.slice() : [],
      };
    });
    this.originSec = Number(originSec) || 0;
    this.render();
    this.onChange(this.segments);
  };

  CaptionEditor.prototype.getSegments = function () {
    return this.segments.map(function (s, i) {
      return {
        id: i + 1,
        start: s.start,
        end: s.end,
        text: s.text.trim(),
        lines: s.lines,
        confidence: s.confidence,
        words: s.words,
      };
    });
  };

  CaptionEditor.prototype._splitAt = function (index) {
    var seg = this.segments[index];
    if (!seg) return;
    var words = seg.text.trim().split(/\s+/).filter(Boolean);
    if (words.length < 2) return;
    var midWord = Math.ceil(words.length / 2);
    var midTime = Number(((seg.start + seg.end) / 2).toFixed(3));
    var left = {
      id: seg.id,
      start: seg.start,
      end: midTime,
      text: words.slice(0, midWord).join(" "),
      lines: [],
      confidence: seg.confidence,
      words: [],
    };
    var right = {
      id: seg.id + 1,
      start: Math.min(seg.end, Number((midTime + 0.04).toFixed(3))),
      end: seg.end,
      text: words.slice(midWord).join(" "),
      lines: [],
      confidence: seg.confidence,
      words: [],
    };
    this.segments.splice(index, 1, left, right);
    this._reindexAndRender();
  };

  CaptionEditor.prototype._mergeWithNext = function (index) {
    var curr = this.segments[index];
    var next = this.segments[index + 1];
    if (!curr || !next) return;
    var merged = {
      id: curr.id,
      start: curr.start,
      end: Math.max(curr.end, next.end),
      text: (curr.text.trim() + " " + next.text.trim()).trim(),
      lines: [],
      confidence: curr.confidence,
      words: (curr.words || []).concat(next.words || []),
    };
    this.segments.splice(index, 2, merged);
    this._reindexAndRender();
  };

  CaptionEditor.prototype._deleteAt = function (index) {
    this.segments.splice(index, 1);
    this._reindexAndRender();
  };

  CaptionEditor.prototype._reindexAndRender = function () {
    for (var i = 0; i < this.segments.length; i++) {
      this.segments[i].id = i + 1;
    }
    this.render();
    this.onChange(this.segments);
  };

  CaptionEditor.prototype.render = function () {
    var self = this;
    if (!self.segments.length) {
      self.container.innerHTML =
        '<div class="empty-editor">No captions yet. Generate captions or import an external audio file.</div>';
      return;
    }

    self.container.innerHTML = self.segments
      .map(function (seg, idx) {
        var canMerge = idx < self.segments.length - 1;
        return (
          '<div class="cue-row" data-cue-idx="' + idx + '">' +
          '<div class="cue-meta">' +
          '<span class="cue-num">#' + (idx + 1) + "</span>" +
          '<input class="time-input" data-field="start" value="' + fmtSec(seg.start) + '" aria-label="Start time" />' +
          '<span class="time-sep">→</span>' +
          '<input class="time-input" data-field="end" value="' + fmtSec(seg.end) + '" aria-label="End time" />' +
          '<button type="button" class="icon-btn seek-btn" data-action="seek" title="Jump playhead">▶</button>' +
          "</div>" +
          '<textarea class="cue-text" rows="2" aria-label="Caption text">' + escapeHtml(seg.text) + "</textarea>" +
          '<div class="cue-actions">' +
          '<button type="button" class="mini-btn" data-action="split">Split</button>' +
          '<button type="button" class="mini-btn" data-action="merge"' + (canMerge ? "" : " disabled") + ">Merge</button>" +
          '<button type="button" class="mini-btn danger" data-action="delete">Delete</button>' +
          '<span class="char-count">' + seg.text.length + " ch</span>" +
          "</div>" +
          "</div>"
        );
      })
      .join("");

    self.container.querySelectorAll(".cue-row").forEach(function (row) {
      var idx = Number(row.dataset.cueIdx);
      var textarea = row.querySelector(".cue-text");
      var charBadge = row.querySelector(".char-count");

      textarea.addEventListener("input", function () {
        self.segments[idx].text = textarea.value;
        self.segments[idx].lines = [];
        charBadge.textContent = textarea.value.length + " ch";
        self.onChange(self.segments);
      });

      row.querySelector('[data-field="start"]').addEventListener("change", function (e) {
        var seg = self.segments[idx];
        seg.start = parseTimeInput(e.target.value, seg.start);
        if (seg.end < seg.start) seg.end = seg.start;
        e.target.value = fmtSec(seg.start);
        self.onChange(self.segments);
      });

      row.querySelector('[data-field="end"]').addEventListener("change", function (e) {
        var seg = self.segments[idx];
        seg.end = Math.max(seg.start, parseTimeInput(e.target.value, seg.end));
        e.target.value = fmtSec(seg.end);
        self.onChange(self.segments);
      });

      row.querySelector('[data-action="seek"]').addEventListener("click", function () {
        self.onSeek(self.originSec + self.segments[idx].start);
      });
      row.querySelector('[data-action="split"]').addEventListener("click", function () {
        self._splitAt(idx);
      });
      row.querySelector('[data-action="merge"]').addEventListener("click", function () {
        self._mergeWithNext(idx);
      });
      row.querySelector('[data-action="delete"]').addEventListener("click", function () {
        self._deleteAt(idx);
      });
    });
  };

  global.EthioEditor = { CaptionEditor: CaptionEditor };
})(window);
