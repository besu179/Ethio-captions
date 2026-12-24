/**
 * Renders preflight blocker (hard deny) and warning (proceed with caution) cards.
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

  function clearPreflight(container) {
    container.innerHTML = "";
    container.classList.add("hidden");
  }

  function renderBlockers(container, blockers, callbacks) {
    callbacks = callbacks || {};
    container.classList.remove("hidden");
    var itemsHtml = blockers
      .map(function (b, idx) {
        var meta = [b.track, b.timecode].filter(Boolean).join(" • ");
        var seekBtn =
          typeof b.seek_sec === "number"
            ? '<button type="button" class="btn-link" data-seek-idx="' +
              idx +
              '">Jump to ' +
              escapeHtml(b.timecode || "clip") +
              "</button>"
            : "";
        return (
          '<div class="issue-item">' +
          '<div class="issue-head">' +
          '<span class="issue-code">' + escapeHtml(b.code) + "</span>" +
          (meta ? '<span class="issue-meta">' + escapeHtml(meta) + "</span>" : "") +
          "</div>" +
          '<p class="issue-msg">' + escapeHtml(b.message) + "</p>" +
          seekBtn +
          "</div>"
        );
      })
      .join("");

    container.innerHTML =
      '<div class="preflight-card preflight-blocker">' +
      '<div class="preflight-title">Transcription Blocked (' + blockers.length + ")</div>" +
      itemsHtml +
      '<div class="preflight-actions">' +
      '<button type="button" class="btn btn-secondary" id="preflight-external-btn">' +
      "Transcribe Exported WAV / MP3…" +
      "</button>" +
      "</div>" +
      "</div>";

    container.querySelectorAll("[data-seek-idx]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var item = blockers[Number(btn.dataset.seekIdx)];
        if (item && callbacks.onSeek) {
          callbacks.onSeek(item.seek_sec || 0);
        }
      });
    });

    var extBtn = container.querySelector("#preflight-external-btn");
    if (extBtn && callbacks.onPickExternal) {
      extBtn.addEventListener("click", callbacks.onPickExternal);
    }
  }

  function renderWarnings(container, warnings, callbacks) {
    callbacks = callbacks || {};
    container.classList.remove("hidden");
    var itemsHtml = warnings
      .map(function (w, idx) {
        var meta = [w.track, w.timecode].filter(Boolean).join(" • ");
        var seekBtn =
          typeof w.seek_sec === "number" && w.track
            ? '<button type="button" class="btn-link" data-warn-seek-idx="' +
              idx +
              '">Inspect ' +
              escapeHtml(w.timecode || "") +
              "</button>"
            : "";
        return (
          '<div class="issue-item">' +
          '<div class="issue-head">' +
          '<span class="issue-code">' + escapeHtml(w.code) + "</span>" +
          (meta ? '<span class="issue-meta">' + escapeHtml(meta) + "</span>" : "") +
          "</div>" +
          '<p class="issue-msg">' + escapeHtml(w.message) + "</p>" +
          seekBtn +
          "</div>"
        );
      })
      .join("");

    container.innerHTML =
      '<div class="preflight-card preflight-warning">' +
      '<div class="preflight-title">Preflight Warnings (' + warnings.length + ")</div>" +
      itemsHtml +
      '<div class="preflight-actions">' +
      '<button type="button" class="btn btn-ghost" id="preflight-cancel-btn">Cancel</button>' +
      '<button type="button" class="btn btn-warning" id="preflight-continue-btn">Continue Anyway</button>' +
      "</div>" +
      "</div>";

    container.querySelectorAll("[data-warn-seek-idx]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var item = warnings[Number(btn.dataset.warnSeekIdx)];
        if (item && callbacks.onSeek) {
          callbacks.onSeek(item.seek_sec || 0);
        }
      });
    });

    var cancelBtn = container.querySelector("#preflight-cancel-btn");
    if (cancelBtn) {
      cancelBtn.addEventListener("click", function () {
        clearPreflight(container);
        if (callbacks.onCancel) callbacks.onCancel();
      });
    }

    var contBtn = container.querySelector("#preflight-continue-btn");
    if (contBtn) {
      contBtn.addEventListener("click", function () {
        clearPreflight(container);
        if (callbacks.onContinue) callbacks.onContinue();
      });
    }
  }

  global.EthioPreflight = {
    clearPreflight: clearPreflight,
    renderBlockers: renderBlockers,
    renderWarnings: renderWarnings,
  };
})(window);
