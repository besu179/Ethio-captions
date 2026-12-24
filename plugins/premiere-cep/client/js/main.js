/**
 * Main controller for the EthioCaptions Premiere Pro CEP panel.
 * Classic script (no ES modules) for guaranteed file:// execution inside CEP 11/12.
 */
(function () {
  var CS = window.EthioCS;
  var BE = window.EthioBackend;
  var PF = window.EthioPreflight;
  var ED = window.EthioEditor;

  var state = {
    baseUrl: null,
    hardware: null,
    settings: null,
    models: [],
    projectContext: null,
    lastTranscript: null,
  };

  var el = {};
  var editor = null;
  var backend = null;

  function $(id) {
    return document.getElementById(id);
  }

  function showToast(message, variant) {
    if (!el.toast) return;
    el.toast.textContent = message;
    el.toast.className = "toast toast-" + (variant || "info");
    el.toast.classList.remove("hidden");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(function () {
      el.toast.classList.add("hidden");
    }, 6000);
  }

  window.addEventListener("error", function (evt) {
    showToast("Panel error: " + (evt.message || "unknown error"), "error");
  });

  function setStatusBadge(text, ok) {
    el.statusDot.className = "status-dot " + (ok ? "dot-ok" : "dot-warn");
    el.statusText.textContent = text;
  }

  function setProgress(percent, message, visible) {
    el.progressWrap.classList.toggle("hidden", !visible);
    el.progressFill.style.width = Math.max(0, Math.min(100, percent)) + "%";
    el.progressLabel.textContent = message || "";
  }

  function updateEngineNudge() {
    var lang = el.langSelect.value;
    var isLocal = el.engineMode.value === "auto_local";
    el.engineNudge.classList.toggle("hidden", !(isLocal && lang !== "am"));
    var isEthiopic = lang === "am" || lang === "ti";
    el.fontHint.classList.toggle("hidden", !isEthiopic);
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
      })
      .catch(function (err) {
        showToast("Premiere host error: " + err.message, "error");
      });
  }

  function seekPremiere(seconds) {
    if (!CS.isCepEnvironment()) return;
    CS.evalScriptJson("ethio_seekPlayhead(" + (Number(seconds) || 0) + ")").catch(function (err) {
      showToast("Seek failed: " + err.message, "error");
    });
  }

  function renderModelsList() {
    if (!state.models.length) {
      el.modelsList.innerHTML = '<p class="muted">No local models available.</p>';
      return;
    }
    el.modelsList.innerHTML = state.models
      .map(function (m) {
        var actionHtml =
          m.status === "ready"
            ? '<span class="badge badge-ok">Ready</span>'
            : '<button type="button" class="mini-btn" data-dl-engine="' +
              m.engine_name +
              '">' +
              (m.status === "downloading"
                ? "Downloading…"
                : "Download (~" + m.approx_size_mb + " MB)") +
              "</button>";
        return (
          '<div class="model-row">' +
          "<div>" +
          '<div class="model-name">' + m.display_name + "</div>" +
          '<div class="model-sub">' + m.recommended_hardware + " • " + m.attribution + "</div>" +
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
    apiJson("/models/download", {
      method: "POST",
      body: JSON.stringify({ engine_name: engineName }),
    })
      .then(function (job) {
        showToast("Downloading " + engineName + "...");
        var es = new EventSource(state.baseUrl + "/models/download/" + job.job_id + "/events");
        es.onmessage = function (evt) {
          var snap = JSON.parse(evt.data);
          setProgress(snap.percent || 0, snap.message || "Downloading model...", true);
          if (snap.status === "done" || snap.status === "error") {
            es.close();
            setProgress(100, snap.message, false);
            if (snap.status === "error") {
              showToast("Download failed: " + snap.error, "error");
            } else {
              showToast(engineName + " is ready!", "ok");
            }
            apiJson("/models").then(function (models) {
              state.models = models;
              renderModelsList();
            });
          }
        };
      })
      .catch(function (err) {
        showToast("Download error: " + err.message, "error");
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

  function startTranscriptionJob(payload) {
    if (!state.baseUrl) {
      showToast("Local backend is not connected yet.", "error");
      return;
    }
    PF.clearPreflight(el.preflightBox);
    el.generateBtn.disabled = true;
    setProgress(5, "Starting transcription job...", true);

    apiJson("/transcribe", {
      method: "POST",
      body: JSON.stringify(payload),
    })
      .then(function (started) {
        return new Promise(function (resolve, reject) {
          var es = new EventSource(state.baseUrl + "/jobs/" + started.job_id + "/events");
          es.onmessage = function (evt) {
            var snap = JSON.parse(evt.data);
            setProgress(snap.percent || 0, snap.message || snap.stage, true);
            if (snap.status === "done") {
              es.close();
              state.lastTranscript = snap.result;
              editor.setSegments(snap.result.segments, snap.result.source_origin_sec);
              el.addTimelineBtn.disabled = snap.result.segments.length === 0;
              setProgress(100, snap.message, false);
              showToast(
                "Transcribed " + snap.result.segments.length + " cues (" + snap.result.engine + ").",
                "ok"
              );
              resolve();
            } else if (snap.status === "error") {
              es.close();
              setProgress(0, "", false);
              if (snap.blockers && snap.blockers.length) {
                PF.renderBlockers(el.preflightBox, snap.blockers, {
                  onSeek: seekPremiere,
                  onPickExternal: function () {
                    el.externalFileInput.click();
                  },
                });
              }
              reject(new Error(snap.error || snap.message || "Transcription failed."));
            }
          };
          es.onerror = function () {
            es.close();
            setProgress(0, "", false);
            reject(new Error("Lost connection to local backend stream."));
          };
        });
      })
      .catch(function (err) {
        showToast(err.message, "error");
      })
      .then(function () {
        el.generateBtn.disabled = false;
      });
  }

  function handleGenerateClick() {
    updateEngineNudge();
    if (el.engineMode.value === "auto_local" && el.langSelect.value !== "am") {
      showToast("Local offline mode supports Amharic only. Switch to Online Gemini.", "error");
      return;
    }
    PF.clearPreflight(el.preflightBox);
    if (!CS.isCepEnvironment()) {
      showToast("Open inside Premiere Pro or use WAV/MP3.", "error");
      return;
    }

    var opts = {
      range_mode: el.rangeSelect.value,
      track_filter: el.trackSelect.value,
    };
    CS.evalScriptJson(
      "ethio_inspectTimelineAudio(" + CS.escapeForExtendScript(JSON.stringify(opts)) + ")"
    )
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
        showToast("Preflight failed: " + err.message, "error");
      });
  }

  function handleAddToTimeline() {
    var segments = editor.getSegments();
    if (!segments.length || !state.lastTranscript) {
      showToast("Nothing to export yet.", "error");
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
          "Added " +
            baseName +
            ".srt to EthioCaptions bin & timeline — delete any older track if replacing.",
          "ok"
        );
      })
      .catch(function (err) {
        showToast("Export/import failed: " + err.message, "error");
      })
      .then(function () {
        el.addTimelineBtn.disabled = false;
      });
  }

  function handleSaveSettings() {
    var body = {
      keep_english_loanwords: el.optLoanwords.checked,
      strip_trailing_ethiopic_period: el.optStripPeriod.checked,
    };
    var keyVal = el.apiKeyInput.value.trim();
    if (keyVal) body.gemini_api_key = keyVal;

    apiJson("/settings", { method: "PUT", body: JSON.stringify(body) })
      .then(function (settings) {
        state.settings = settings;
        el.apiKeyInput.value = "";
        el.apiKeyStatus.textContent = settings.has_api_key ? "Key saved (OS keyring)" : "Not set";
        showToast("Settings saved.", "ok");
      })
      .catch(function (err) {
        showToast("Save failed: " + err.message, "error");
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
        showToast("Clear failed: " + err.message, "error");
      });
  }

  function boot() {
    el.statusDot = $("status-dot");
    el.statusText = $("status-text");
    el.gpuBadge = $("gpu-badge");
    el.langSelect = $("lang-select");
    el.engineMode = $("engine-mode");
    el.engineNudge = $("engine-nudge");
    el.switchOnlineBtn = $("switch-online-btn");
    el.rangeSelect = $("range-select");
    el.trackSelect = $("track-select");
    el.refreshBtn = $("refresh-tracks-btn");
    el.generateBtn = $("generate-btn");
    el.externalBtn = $("external-btn");
    el.externalFileInput = $("external-file-input");
    el.preflightBox = $("preflight-box");
    el.progressWrap = $("progress-wrap");
    el.progressFill = $("progress-fill");
    el.progressLabel = $("progress-label");
    el.fontHint = $("font-hint");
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
        el.addTimelineBtn.disabled = segs.length === 0 || !state.lastTranscript;
      },
    });
    editor.render();

    el.langSelect.addEventListener("change", updateEngineNudge);
    el.engineMode.addEventListener("change", updateEngineNudge);
    el.switchOnlineBtn.addEventListener("click", function () {
      el.engineMode.value = "gemini";
      updateEngineNudge();
    });
    el.refreshBtn.addEventListener("click", refreshProjectContext);
    el.generateBtn.addEventListener("click", handleGenerateClick);
    el.externalBtn.addEventListener("click", function () {
      el.externalFileInput.click();
    });
    el.externalFileInput.addEventListener("change", function (evt) {
      var file = evt.target.files && evt.target.files[0];
      if (!file || !file.path) {
        if (file) showToast("External file path unavailable outside CEP.", "error");
        return;
      }
      var req = Object.assign({}, buildTranscribeRequestBase(), {
        external_audio_path: file.path,
      });
      startTranscriptionJob(req);
      evt.target.value = "";
    });
    el.addTimelineBtn.addEventListener("click", handleAddToTimeline);
    el.settingsToggle.addEventListener("click", function () {
      el.settingsDrawer.classList.toggle("hidden");
    });
    el.saveSettingsBtn.addEventListener("click", handleSaveSettings);
    el.clearKeyBtn.addEventListener("click", handleClearKey);
    updateEngineNudge();

    backend = new BE.BackendManager({
      onStatus: function (msg) {
        setStatusBadge(msg, msg === "Connected");
      },
    });
    window.addEventListener("beforeunload", function () {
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
        showToast("Backend failed to start: " + err.message, "error");
      });
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
