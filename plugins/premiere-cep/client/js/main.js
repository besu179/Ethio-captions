/**
 * Main controller for the EthioCaptions Premiere Pro CEP panel.
 * Classic script (no ES modules) for guaranteed file:// execution inside CEP 11/12.
 */
(function () {
  var CS = window.EthioCS;
  var BE = window.EthioBackend;
  var PF = window.EthioPreflight;
  var ED = window.EthioEditor;
  var FONT_HINT_KEY = "ethiocaptions_font_hint_dismissed";

  var state = {
    baseUrl: null,
    hardware: null,
    settings: null,
    models: [],
    projectContext: null,
    lastTranscript: null,
    activeJobId: null,
    activeEventSource: null,
    lastErrorDetail: "",
    pendingReplaceAction: null,
  };

  var el = {};
  var editor = null;
  var backend = null;

  function $(id) {
    return document.getElementById(id);
  }

  function escapeHtml(text) {
    return String(text || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function humanizeError(err) {
    var raw = String((err && err.message) || err || "Unexpected error.");
    var upper = raw.toUpperCase();
    if (upper.indexOf("API_KEY_INVALID") !== -1 || upper.indexOf("API KEY NOT VALID") !== -1) {
      return "Your Gemini API key appears invalid. Open Settings (⚙) and update it.";
    }
    if (upper.indexOf("503") !== -1 || upper.indexOf("UNAVAILABLE") !== -1) {
      return "Gemini servers are temporarily busy. Wait a moment and try again.";
    }
    if (upper.indexOf("429") !== -1 || upper.indexOf("RESOURCE_EXHAUSTED") !== -1) {
      return "Gemini rate limit reached. Wait a minute or try a shorter clip.";
    }
    if (upper.indexOf("GETADDRINFO") !== -1 || upper.indexOf("FAILED TO FETCH") !== -1) {
      return "Could not reach the service. Check your internet connection or local engine status.";
    }
    return raw;
  }

  function showToast(message, variant) {
    if (!el.toast) return;
    el.toast.textContent = message;
    el.toast.className = "toast toast-" + (variant || "info");
    el.toast.classList.remove("hidden");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(function () {
      el.toast.classList.add("hidden");
    }, 4500);
  }

  function showErrorBanner(friendlyMsg, technicalDetail) {
    state.lastErrorDetail = technicalDetail || friendlyMsg;
    el.errorBannerMsg.textContent = friendlyMsg;
    el.errorBannerActions.classList.toggle("hidden", !state.lastErrorDetail);
    el.errorBanner.classList.remove("hidden");
  }

  function hideErrorBanner() {
    el.errorBanner.classList.add("hidden");
    state.lastErrorDetail = "";
  }

  function copyErrorDetails() {
    var text = state.lastErrorDetail || el.errorBannerMsg.textContent || "";
    if (!text) return;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard
        .writeText(text)
        .then(function () {
          showToast("Error details copied.", "info");
        })
        .catch(function () {
          fallbackCopy(text);
        });
    } else {
      fallbackCopy(text);
    }
  }

  function fallbackCopy(text) {
    var ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    try {
      document.execCommand("copy");
      showToast("Error details copied.", "info");
    } catch (_err) {
      showToast("Could not copy automatically.", "info");
    }
    document.body.removeChild(ta);
  }

  window.addEventListener("error", function (evt) {
    showErrorBanner(
      "Unexpected panel error: " + (evt.message || "unknown error"),
      (evt.filename || "") + ":" + (evt.lineno || "") + " " + (evt.message || "")
    );
  });

  function setStatusBadge(text, ok) {
    el.statusDot.className = "status-dot " + (ok ? "dot-ok" : "dot-warn");
    el.statusText.textContent = text;
  }

  function setProgress(percent, message, visible, allowCancel) {
    el.progressWrap.classList.toggle("hidden", !visible);
    el.progressFill.style.width = Math.max(0, Math.min(100, percent)) + "%";
    el.progressLabel.textContent = message || "";
    el.cancelJobBtn.classList.toggle("hidden", !allowCancel);
    el.cancelJobBtn.disabled = false;
  }

  function isFontHintDismissed() {
    try {
      return window.localStorage.getItem(FONT_HINT_KEY) === "1";
    } catch (_err) {
      return false;
    }
  }

  function updateEngineNudge() {
    var lang = el.langSelect.value;
    var isLocal = el.engineMode.value === "auto_local";
    el.engineNudge.classList.toggle("hidden", !(isLocal && lang !== "am"));
    var isEthiopic = lang === "am" || lang === "ti";
    el.fontHint.classList.toggle("hidden", !isEthiopic || isFontHintDismissed());
    if (editor) {
      editor.setLanguage(lang);
    }
  }

  function updateRangeHint() {
    var ctx = state.projectContext;
    var isInOut = el.rangeSelect.value === "in_out";
    if (isInOut && ctx && ctx.has_sequence && !ctx.has_valid_in_out) {
      el.rangeHint.textContent = "not set";
      el.rangeHint.classList.add("warn-text");
    } else {
      el.rangeHint.textContent = "";
      el.rangeHint.classList.remove("warn-text");
    }
  }

  function apiJson(path, options) {
    options = options || {};
    var headers = Object.assign({ "Content-Type": "application/json" }, options.headers || {});
    return fetch(state.baseUrl + path, Object.assign({}, options, { headers: headers })).then(
      function (res) {
        if (!res.ok) {
          return res
            .json()
            .catch(function () {
              return { detail: "HTTP " + res.status };
            })
            .then(function (errBody) {
              var detail =
                typeof errBody.detail === "string"
                  ? errBody.detail
                  : JSON.stringify(errBody.detail);
              throw new Error(detail);
            });
        }
        return res.json();
      }
    );
  }

  function refreshProjectContext() {
    if (!CS.isCepEnvironment()) {
      return Promise.resolve();
    }
    return CS.evalScriptJson("ethio_getProjectContext()")
      .then(function (ctx) {
        state.projectContext = ctx;
        el.noSeqBanner.classList.toggle("hidden", Boolean(ctx && ctx.has_sequence));
        var prevVal = el.trackSelect.value;
        el.trackSelect.innerHTML = '<option value="all_unmuted">All Unmuted Tracks</option>';
        if (ctx && ctx.tracks) {
          ctx.tracks.forEach(function (tr) {
            var opt = document.createElement("option");
            opt.value = "track_" + tr.index;
            opt.textContent =
              tr.name + (tr.is_muted ? " (muted)" : "") + " — " + tr.clip_count + " clips";
            el.trackSelect.appendChild(opt);
          });
          var selOpt = document.createElement("option");
          selOpt.value = "selected_clips";
          selOpt.textContent = "Selected Clip(s) (" + (ctx.selected_clip_count || 0) + ")";
          el.trackSelect.appendChild(selOpt);
        }
        for (var i = 0; i < el.trackSelect.options.length; i++) {
          if (el.trackSelect.options[i].value === prevVal) {
            el.trackSelect.value = prevVal;
            break;
          }
        }
        updateRangeHint();
      })
      .catch(function (err) {
        showErrorBanner("Could not read Premiere sequence info.", err.message);
      });
  }

  function seekPremiere(seconds) {
    if (!CS.isCepEnvironment()) return;
    CS.evalScriptJson("ethio_seekPlayhead(" + (Number(seconds) || 0) + ")").catch(function (err) {
      showErrorBanner("Could not move Premiere playhead.", err.message);
    });
  }

  function renderModelsList() {
    if (!state.models.length) {
      el.modelsList.innerHTML = '<p class="muted">No local models available.</p>';
      return;
    }
    var recommended = state.hardware ? state.hardware.recommended_local_engine : "";
    el.modelsList.innerHTML = state.models
      .map(function (m) {
        var recBadge =
          m.engine_name === recommended
            ? ' <span class="badge badge-rec">Recommended</span>'
            : "";
        var actionHtml =
          m.status === "ready"
            ? '<span class="badge badge-ok">Ready</span>'
            : '<button type="button" class="mini-btn" data-dl-engine="' +
              escapeHtml(m.engine_name) +
              '">' +
              (m.status === "downloading"
                ? "Downloading…"
                : "Download (~" + escapeHtml(m.approx_size_mb) + " MB)") +
              "</button>";
        return (
          '<div class="model-row">' +
          "<div>" +
          '<div class="model-name">' + escapeHtml(m.display_name) + recBadge + "</div>" +
          '<div class="model-sub">' +
          escapeHtml(m.recommended_hardware) +
          " • " +
          escapeHtml(m.attribution) +
          "</div>" +
          "</div>" +
          "<div>" + actionHtml + "</div>" +
          "</div>"
        );
      })
      .join("");

    el.modelsList.querySelectorAll("[data-dl-engine]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        startModelDownload(btn.dataset.dlEngine);
      });
    });
  }

  function startModelDownload(engineName) {
    hideErrorBanner();
    apiJson("/models/download", {
      method: "POST",
      body: JSON.stringify({ engine_name: engineName }),
    })
      .then(function (job) {
        showToast("Downloading " + engineName + "…", "info");
        var es = new EventSource(state.baseUrl + "/models/download/" + job.job_id + "/events");
        es.onmessage = function (evt) {
          var snap = JSON.parse(evt.data);
          setProgress(snap.percent || 0, snap.message || "Downloading model…", true, false);
          if (snap.status === "done" || snap.status === "error") {
            es.close();
            setProgress(100, snap.message, false, false);
            if (snap.status === "error") {
              showErrorBanner("Model download failed. Check your internet connection.", snap.error);
            } else {
              showToast(engineName + " is ready for offline use!", "ok");
            }
            apiJson("/models").then(function (models) {
              state.models = models;
              renderModelsList();
            });
          }
        };
        es.onerror = function () {
          es.close();
          setProgress(0, "", false, false);
          showErrorBanner("Lost connection while downloading model.", "SSE stream interrupted.");
          apiJson("/models").then(function (models) {
            state.models = models;
            renderModelsList();
          });
        };
      })
      .catch(function (err) {
        showErrorBanner("Could not start model download.", err.message);
      });
  }

  function buildTranscribeRequestBase() {
    return {
      language: el.langSelect.value,
      engine: el.engineMode.value,
      keep_english_loanwords: el.optLoanwords.checked,
      strip_trailing_ethiopic_period: el.optStripPeriod.checked,
    };
  }

  function precheckEngineReady() {
    var mode = el.engineMode.value;
    if (mode === "gemini") {
      if (!state.settings || !state.settings.has_api_key) {
        el.settingsDrawer.classList.remove("hidden");
        el.apiKeyInput.focus();
        showErrorBanner(
          "Add your Google AI Studio API key in Settings before using Online Gemini mode.",
          "Missing GEMINI_API_KEY"
        );
        return false;
      }
      return true;
    }
    if (el.langSelect.value !== "am") {
      showErrorBanner(
        "Local offline mode only supports Amharic. Switch Engine to Online Gemini.",
        "Language requires online mode: " + el.langSelect.value
      );
      return false;
    }
    var rec = state.hardware ? state.hardware.recommended_local_engine : "local_ctc";
    var found = state.models.filter(function (m) {
      return m.engine_name === rec;
    })[0];
    if (found && found.status !== "ready") {
      el.settingsDrawer.classList.remove("hidden");
      showErrorBanner(
        "Download the recommended local Amharic model in Settings first.",
        "Model not installed: " + rec
      );
      return false;
    }
    return true;
  }

  function confirmOverwriteIfDirty(actionFn) {
    if (editor && editor.hasUserEdits()) {
      state.pendingReplaceAction = actionFn;
      el.confirmBar.classList.remove("hidden");
      return;
    }
    actionFn();
  }

  function handleCancelJob() {
    if (!state.activeJobId || !state.baseUrl) return;
    el.cancelJobBtn.disabled = true;
    el.progressLabel.textContent = "Cancelling…";
    apiJson("/jobs/" + state.activeJobId + "/cancel", { method: "POST" }).catch(function () {
      // SSE close will reset UI cleanly.
    });
  }

  function startTranscriptionJob(payload) {
    if (!state.baseUrl) {
      showErrorBanner("Local backend is not connected yet.", "Missing baseUrl");
      return;
    }
    hideErrorBanner();
    PF.clearPreflight(el.preflightBox);
    el.generateBtn.disabled = true;
    el.externalBtn.disabled = true;
    setProgress(5, "Starting transcription job…", true, true);

    apiJson("/transcribe", {
      method: "POST",
      body: JSON.stringify(payload),
    })
      .then(function (started) {
        state.activeJobId = started.job_id;
        return new Promise(function (resolve, reject) {
          var es = new EventSource(state.baseUrl + "/jobs/" + started.job_id + "/events");
          state.activeEventSource = es;
          es.onmessage = function (evt) {
            var snap = JSON.parse(evt.data);
            setProgress(snap.percent || 0, snap.message || snap.stage, true, true);
            if (snap.status === "done") {
              es.close();
              state.activeEventSource = null;
              state.activeJobId = null;
              state.lastTranscript = snap.result;
              editor.setSegments(
                snap.result.segments,
                snap.result.source_origin_sec,
                snap.result.language
              );
              el.findBar.classList.toggle("hidden", snap.result.segments.length === 0);
              el.addTimelineBtn.disabled = snap.result.segments.length === 0;
              setProgress(100, snap.message, false, false);
              showToast(
                "Transcribed " + snap.result.segments.length + " cues (" + snap.result.engine + ").",
                "ok"
              );
              resolve();
            } else if (snap.status === "cancelled") {
              es.close();
              state.activeEventSource = null;
              state.activeJobId = null;
              setProgress(0, "", false, false);
              showToast("Transcription cancelled.", "info");
              resolve();
            } else if (snap.status === "error") {
              es.close();
              state.activeEventSource = null;
              state.activeJobId = null;
              setProgress(0, "", false, false);
              if (snap.blockers && snap.blockers.length) {
                PF.renderBlockers(el.preflightBox, snap.blockers, {
                  onSeek: seekPremiere,
                  onPickExternal: function () {
                    el.externalFileInput.click();
                  },
                });
              }
              var err = new Error(snap.error || snap.message || "Transcription failed.");
              err.detail = snap.error_detail || snap.error || "";
              reject(err);
            }
          };
          es.onerror = function () {
            es.close();
            state.activeEventSource = null;
            state.activeJobId = null;
            setProgress(0, "", false, false);
            reject(new Error("Lost connection to local backend stream."));
          };
        });
      })
      .catch(function (err) {
        showErrorBanner(humanizeError(err), err.detail || err.message);
      })
      .then(function () {
        el.generateBtn.disabled = false;
        el.externalBtn.disabled = false;
      });
  }

  function runGenerateFlow() {
    hideErrorBanner();
    updateEngineNudge();
    if (!precheckEngineReady()) {
      return;
    }
    PF.clearPreflight(el.preflightBox);
    if (!CS.isCepEnvironment()) {
      showErrorBanner("Open inside Premiere Pro or click WAV/MP3 to test an external file.", "");
      return;
    }

    refreshProjectContext()
      .then(function () {
        var opts = {
          range_mode: el.rangeSelect.value,
          track_filter: el.trackSelect.value,
        };
        return CS.evalScriptJson(
          "ethio_inspectTimelineAudio(" + CS.escapeForExtendScript(JSON.stringify(opts)) + ")"
        );
      })
      .then(function (manifest) {
        if (!manifest) {
          throw new Error("Empty preflight response from Premiere Pro.");
        }
        if (manifest.status === "blocked" || (manifest.blockers && manifest.blockers.length > 0)) {
          PF.renderBlockers(el.preflightBox, manifest.blockers || [], {
            onSeek: seekPremiere,
            onPickExternal: function () {
              el.externalFileInput.click();
            },
          });
          return;
        }
        var proceed = function () {
          var req = Object.assign({}, buildTranscribeRequestBase(), {
            timeline_manifest: manifest,
          });
          startTranscriptionJob(req);
        };
        if (manifest.warnings && manifest.warnings.length > 0) {
          PF.renderWarnings(el.preflightBox, manifest.warnings, {
            onSeek: seekPremiere,
            onContinue: proceed,
          });
          return;
        }
        proceed();
      })
      .catch(function (err) {
        showErrorBanner("Could not inspect Premiere timeline.", err.message);
      });
  }

  function handleGenerateClick() {
    confirmOverwriteIfDirty(runGenerateFlow);
  }

  function handleAddToTimeline() {
    var segments = editor.getSegments();
    if (!segments.length || !state.lastTranscript) {
      showErrorBanner("Generate or import captions before adding to the timeline.", "");
      return;
    }
    el.addTimelineBtn.disabled = true;
    var baseName = "";
    refreshProjectContext()
      .then(function () {
        var projectDir = state.projectContext ? state.projectContext.project_dir : "";
        var seqName = state.projectContext ? state.projectContext.sequence_name : "Sequence";
        var outputDir = BE.resolveExportDir(projectDir);
        var lang = state.lastTranscript.language || el.langSelect.value;
        baseName = BE.pickVersionedBaseName(outputDir, seqName, lang);
        return apiJson("/export", {
          method: "POST",
          body: JSON.stringify({
            output_dir: outputDir,
            base_name: baseName,
            language: lang,
            engine: state.lastTranscript.engine,
            source_origin_sec: state.lastTranscript.source_origin_sec,
            duration_sec: state.lastTranscript.duration_sec,
            segments: segments,
            strip_trailing_ethiopic_period: el.optStripPeriod.checked,
          }),
        });
      })
      .then(function (exported) {
        if (!CS.isCepEnvironment()) {
          showToast("Exported " + exported.srt_path, "ok");
          return null;
        }
        return CS.evalScriptJson(
          "ethio_importSrtToTrack(" +
            CS.escapeForExtendScript(exported.srt_path) +
            ", " +
            (Number(state.lastTranscript.source_origin_sec) || 0) +
            ")"
        );
      })
      .then(function (res) {
        if (!res) return;
        if (!res.ok) {
          throw new Error(res.error || "Failed to create caption track.");
        }
        showToast(
          "Added " + baseName + ".srt to EthioCaptions bin & timeline — delete any older track if replacing.",
          "ok"
        );
      })
      .catch(function (err) {
        showErrorBanner("Could not add captions to timeline.", err.message);
      })
      .then(function () {
        el.addTimelineBtn.disabled = false;
      });
  }

  function savePreferencesOnly() {
    if (!state.baseUrl) return;
    apiJson("/settings", {
      method: "PUT",
      body: JSON.stringify({
        keep_english_loanwords: el.optLoanwords.checked,
        strip_trailing_ethiopic_period: el.optStripPeriod.checked,
      }),
    })
      .then(function (settings) {
        state.settings = settings;
        showToast("Preference saved.", "info");
      })
      .catch(function (err) {
        showErrorBanner("Could not save preference.", err.message);
      });
  }

  function handleSaveApiKey() {
    var keyVal = el.apiKeyInput.value.trim();
    if (!keyVal) {
      showErrorBanner("Paste a Google AI Studio API key before clicking Save Key.", "");
      return;
    }
    apiJson("/settings", {
      method: "PUT",
      body: JSON.stringify({
        gemini_api_key: keyVal,
        keep_english_loanwords: el.optLoanwords.checked,
        strip_trailing_ethiopic_period: el.optStripPeriod.checked,
      }),
    })
      .then(function (settings) {
        state.settings = settings;
        el.apiKeyInput.value = "";
        el.apiKeyStatus.textContent = settings.has_api_key ? "Key saved (OS keyring)" : "Not set";
        hideErrorBanner();
        showToast("Gemini API key saved.", "ok");
      })
      .catch(function (err) {
        showErrorBanner("Could not save API key.", err.message);
      });
  }

  function handleClearKey() {
    apiJson("/settings", { method: "PUT", body: JSON.stringify({ clear_api_key: true }) })
      .then(function (settings) {
        state.settings = settings;
        el.apiKeyStatus.textContent = "Not set";
        showToast("Gemini API key cleared.", "info");
      })
      .catch(function (err) {
        showErrorBanner("Could not clear API key.", err.message);
      });
  }

  function boot() {
    el.statusDot = $("status-dot");
    el.statusText = $("status-text");
    el.gpuBadge = $("gpu-badge");
    el.errorBanner = $("error-banner");
    el.errorBannerMsg = $("error-banner-msg");
    el.errorBannerActions = $("error-banner-actions");
    el.errorDismissBtn = $("error-dismiss-btn");
    el.errorCopyBtn = $("error-copy-btn");
    el.langSelect = $("lang-select");
    el.engineMode = $("engine-mode");
    el.engineNudge = $("engine-nudge");
    el.switchOnlineBtn = $("switch-online-btn");
    el.rangeSelect = $("range-select");
    el.rangeHint = $("range-hint");
    el.trackSelect = $("track-select");
    el.refreshBtn = $("refresh-tracks-btn");
    el.noSeqBanner = $("no-seq-banner");
    el.generateBtn = $("generate-btn");
    el.externalBtn = $("external-btn");
    el.externalFileInput = $("external-file-input");
    el.confirmBar = $("confirm-bar");
    el.confirmCancelBtn = $("confirm-cancel-btn");
    el.confirmReplaceBtn = $("confirm-replace-btn");
    el.preflightBox = $("preflight-box");
    el.progressWrap = $("progress-wrap");
    el.progressFill = $("progress-fill");
    el.progressLabel = $("progress-label");
    el.cancelJobBtn = $("cancel-job-btn");
    el.fontHint = $("font-hint");
    el.fontHintDismissBtn = $("font-hint-dismiss-btn");
    el.findBar = $("find-bar");
    el.findInput = $("find-input");
    el.replaceInput = $("replace-input");
    el.replaceAllBtn = $("replace-all-btn");
    el.editorList = $("editor-list");
    el.addTimelineBtn = $("add-timeline-btn");
    el.settingsToggle = $("settings-toggle-btn");
    el.settingsDrawer = $("settings-drawer");
    el.apiKeyInput = $("api-key-input");
    el.apiKeyStatus = $("api-key-status");
    el.saveSettingsBtn = $("save-settings-btn");
    el.clearKeyBtn = $("clear-key-btn");
    el.optLoanwords = $("opt-loanwords");
    el.optStripPeriod = $("opt-strip-period");
    el.modelsList = $("models-list");
    el.toast = $("toast");

    editor = new ED.CaptionEditor(el.editorList, {
      onSeek: seekPremiere,
      onChange: function (segs) {
        el.findBar.classList.toggle("hidden", segs.length === 0);
        el.addTimelineBtn.disabled = segs.length === 0 || !state.lastTranscript;
      },
    });
    editor.render();

    el.errorDismissBtn.addEventListener("click", hideErrorBanner);
    el.errorCopyBtn.addEventListener("click", copyErrorDetails);
    el.langSelect.addEventListener("change", updateEngineNudge);
    el.engineMode.addEventListener("change", updateEngineNudge);
    el.rangeSelect.addEventListener("change", updateRangeHint);
    el.switchOnlineBtn.addEventListener("click", function () {
      el.engineMode.value = "gemini";
      updateEngineNudge();
    });
    el.refreshBtn.addEventListener("click", refreshProjectContext);
    window.addEventListener("focus", refreshProjectContext);

    el.generateBtn.addEventListener("click", handleGenerateClick);
    el.externalBtn.addEventListener("click", function () {
      confirmOverwriteIfDirty(function () {
        if (!precheckEngineReady()) return;
        el.externalFileInput.click();
      });
    });
    el.externalFileInput.addEventListener("change", function (evt) {
      var file = evt.target.files && evt.target.files[0];
      if (!file || !file.path) {
        if (file) showErrorBanner("External file path unavailable outside Premiere CEP.", "");
        return;
      }
      var req = Object.assign({}, buildTranscribeRequestBase(), {
        external_audio_path: file.path,
      });
      startTranscriptionJob(req);
      evt.target.value = "";
    });

    el.confirmCancelBtn.addEventListener("click", function () {
      state.pendingReplaceAction = null;
      el.confirmBar.classList.add("hidden");
    });
    el.confirmReplaceBtn.addEventListener("click", function () {
      var fn = state.pendingReplaceAction;
      state.pendingReplaceAction = null;
      el.confirmBar.classList.add("hidden");
      if (fn) fn();
    });

    el.cancelJobBtn.addEventListener("click", handleCancelJob);
    el.fontHintDismissBtn.addEventListener("click", function () {
      el.fontHint.classList.add("hidden");
      try {
        window.localStorage.setItem(FONT_HINT_KEY, "1");
      } catch (_err) {
        // Ignore storage errors.
      }
    });

    el.replaceAllBtn.addEventListener("click", function () {
      var findText = el.findInput.value;
      var replaceText = el.replaceInput.value;
      if (!findText) return;
      var count = editor.replaceAll(findText, replaceText);
      showToast(
        count > 0 ? "Replaced " + count + " match(es)." : "No matches found.",
        count > 0 ? "ok" : "info"
      );
    });

    el.addTimelineBtn.addEventListener("click", handleAddToTimeline);
    el.settingsToggle.addEventListener("click", function () {
      el.settingsDrawer.classList.toggle("hidden");
    });
    el.saveSettingsBtn.addEventListener("click", handleSaveApiKey);
    el.clearKeyBtn.addEventListener("click", handleClearKey);
    el.optLoanwords.addEventListener("change", savePreferencesOnly);
    el.optStripPeriod.addEventListener("change", savePreferencesOnly);
    updateEngineNudge();

    backend = new BE.BackendManager({
      onStatus: function (msg) {
        setStatusBadge(msg, msg === "Connected");
      },
    });
    window.addEventListener("beforeunload", function () {
      if (state.activeEventSource) state.activeEventSource.close();
      backend.stop();
    });

    backend
      .start()
      .then(function (url) {
        state.baseUrl = url;
        return Promise.all([apiJson("/hardware"), apiJson("/settings"), apiJson("/models")]);
      })
      .then(function (results) {
        var hw = results[0];
        var settings = results[1];
        var models = results[2];
        state.hardware = hw;
        state.settings = settings;
        state.models = models;

        el.gpuBadge.textContent = hw.cuda_available
          ? "CUDA • " + Math.round(hw.total_vram_mb / 1024) + "GB"
          : hw.is_apple_silicon
            ? "Apple Silicon"
            : "CPU";
        el.optLoanwords.checked = Boolean(settings.keep_english_loanwords);
        el.optStripPeriod.checked = Boolean(settings.strip_trailing_ethiopic_period);
        el.apiKeyStatus.textContent = settings.has_api_key ? "Key saved (OS keyring)" : "Not set";
        renderModelsList();
        setStatusBadge("Ready", true);
        return refreshProjectContext();
      })
      .catch(function (err) {
        setStatusBadge("Offline", false);
        showErrorBanner("Local transcription engine failed to start.", err.message);
      });
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
