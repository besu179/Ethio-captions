/*
 * EthioCaptions — Premiere Pro ExtendScript Host Bridge (ES3-compatible).
 * Zero dependency on Adobe Media Encoder: inspects timeline tracks/clips for FFmpeg
 * extraction and imports versioned UTF-8 BOM .srt files onto a caption track.
 */

var ETHIO_TICKS_PER_SECOND = 254016000000;
var ETHIO_BIN_NAME = "EthioCaptions";

function _escJson(str) {
    var s = String(str);
    var out = "";
    for (var i = 0; i < s.length; i++) {
        var ch = s.charAt(i);
        var code = s.charCodeAt(i);
        if (ch === "\\") {
            out += "\\\\";
        } else if (ch === "\"") {
            out += "\\\"";
        } else if (ch === "\b") {
            out += "\\b";
        } else if (ch === "\f") {
            out += "\\f";
        } else if (ch === "\n") {
            out += "\\n";
        } else if (ch === "\r") {
            out += "\\r";
        } else if (ch === "\t") {
            out += "\\t";
        } else if (code < 32) {
            var hex = code.toString(16);
            while (hex.length < 4) {
                hex = "0" + hex;
            }
            out += "\\u" + hex;
        } else {
            out += ch;
        }
    }
    return out;
}

function _toJson(val) {
    if (val === null || val === undefined) {
        return "null";
    }
    var t = typeof val;
    if (t === "number") {
        return isFinite(val) ? String(val) : "null";
    }
    if (t === "boolean") {
        return val ? "true" : "false";
    }
    if (t === "string") {
        return "\"" + _escJson(val) + "\"";
    }
    if (val instanceof Array) {
        var arrParts = [];
        for (var i = 0; i < val.length; i++) {
            arrParts.push(_toJson(val[i]));
        }
        return "[" + arrParts.join(",") + "]";
    }
    var objParts = [];
    for (var k in val) {
        if (val.hasOwnProperty(k)) {
            objParts.push("\"" + _escJson(k) + "\":" + _toJson(val[k]));
        }
    }
    return "{" + objParts.join(",") + "}";
}

function _parseJson(text) {
    // ExtendScript runs locally inside Premiere on trusted panel strings.
    return eval("(" + text + ")");
}

function _pad2(n) {
    var v = Math.floor(Math.abs(n));
    return v < 10 ? "0" + v : String(v);
}

function _formatTimecode(seconds) {
    var s = seconds < 0 ? 0 : seconds;
    var hours = Math.floor(s / 3600);
    var mins = Math.floor((s % 3600) / 60);
    var secs = Math.floor(s % 60);
    var centis = Math.floor((s - Math.floor(s)) * 100);
    return _pad2(hours) + ":" + _pad2(mins) + ":" + _pad2(secs) + "." + _pad2(centis);
}

function _safeSeconds(timeObj) {
    if (!timeObj) {
        return 0;
    }
    if (typeof timeObj.seconds === "number" && isFinite(timeObj.seconds)) {
        return timeObj.seconds;
    }
    if (timeObj.ticks !== undefined) {
        var num = Number(timeObj.ticks);
        if (isFinite(num)) {
            return num / ETHIO_TICKS_PER_SECOND;
        }
    }
    return 0;
}

function _getProjectDir() {
    if (!app.project || !app.project.path) {
        return "";
    }
    var f = new File(app.project.path);
    if (f && f.parent) {
        return f.parent.fsName;
    }
    return "";
}

function _clipHasNonDefaultEffects(clip) {
    try {
        if (!clip.components) {
            return false;
        }
        var count = clip.components.numItems;
        for (var i = 0; i < count; i++) {
            var comp = clip.components[i];
            var name = String(comp.displayName || "").toLowerCase();
            if (
                name === "volume" ||
                name === "channel volume" ||
                name === "panner" ||
                name === "balance" ||
                name === ""
            ) {
                if (comp.properties) {
                    for (var p = 0; p < comp.properties.numItems; p++) {
                        try {
                            if (comp.properties[p].isTimeVarying()) {
                                return true;
                            }
                        } catch (_e1) {
                            // Ignore property checks unsupported by this Premiere build.
                        }
                    }
                }
                continue;
            }
            return true;
        }
    } catch (_e2) {
        return false;
    }
    return false;
}

function _normalizeFsPath(rawPath) {
    if (!rawPath) {
        return "";
    }
    var f = new File(rawPath);
    return f.fsName || String(rawPath);
}

function _isFileExisting(rawPath) {
    if (!rawPath) {
        return false;
    }
    try {
        var f = new File(rawPath);
        return f.exists === true;
    } catch (_e) {
        return false;
    }
}

function ethio_getProjectContext() {
    var seq = app.project ? app.project.activeSequence : null;
    if (!seq) {
        return _toJson({
            has_sequence: false,
            project_dir: _getProjectDir(),
            sequence_name: "",
            has_valid_in_out: false,
            in_sec: 0,
            out_sec: 0,
            tracks: [],
            selected_clip_count: 0
        });
    }

    var inSec = 0;
    var outSec = 0;
    try {
        inSec = _safeSeconds(seq.getInPointAsTime());
        outSec = _safeSeconds(seq.getOutPointAsTime());
    } catch (_e) {
        inSec = 0;
        outSec = 0;
    }
    var hasValidInOut = outSec > inSec && inSec >= 0 && outSec < 864000;

    var tracks = [];
    var selectedCount = 0;
    var numAudioTracks = seq.audioTracks.numTracks !== undefined
        ? seq.audioTracks.numTracks
        : (seq.audioTracks.length || 0);
    for (var t = 0; t < numAudioTracks; t++) {
        var tr = seq.audioTracks[t];
        var clipCount = tr.clips ? tr.clips.numItems : 0;
        for (var c = 0; c < clipCount; c++) {
            try {
                if (tr.clips[c].isSelected()) {
                    selectedCount++;
                }
            } catch (_e2) {
                // Ignore if build lacks isSelected on audio TrackItem.
            }
        }
        tracks.push({
            index: t,
            name: "A" + (t + 1),
            is_muted: tr.isMuted ? tr.isMuted() : false,
            clip_count: clipCount
        });
    }

    return _toJson({
        has_sequence: true,
        project_dir: _getProjectDir(),
        sequence_name: seq.name || "Sequence",
        has_valid_in_out: hasValidInOut,
        in_sec: Math.round(inSec * 1000) / 1000,
        out_sec: Math.round(outSec * 1000) / 1000,
        tracks: tracks,
        selected_clip_count: selectedCount
    });
}

function _hasOverlap(clips) {
    if (clips.length < 2) {
        return false;
    }
    var sorted = clips.slice(0);
    sorted.sort(function (a, b) {
        return a.timeline_start_sec - b.timeline_start_sec;
    });
    for (var i = 1; i < sorted.length; i++) {
        if (sorted[i].timeline_start_sec < sorted[i - 1].timeline_end_sec - 0.01) {
            return true;
        }
    }
    return false;
}

function ethio_inspectTimelineAudio(optionsJson) {
    var opts = optionsJson ? _parseJson(optionsJson) : {};
    var rangeMode = opts.range_mode === "in_out" ? "in_out" : "entire";
    var trackFilter = opts.track_filter || "all_unmuted";

    var seq = app.project ? app.project.activeSequence : null;
    if (!seq) {
        return _toJson({
            sequence_name: "",
            range_mode: rangeMode,
            track_filter: trackFilter,
            range_start_sec: 0,
            range_end_sec: 1,
            status: "blocked",
            blockers: [{
                code: "NO_ACTIVE_SEQUENCE",
                track: "",
                clip_name: "",
                timecode: "00:00:00.00",
                seek_sec: 0,
                message: "Open a sequence in Premiere Pro before generating captions."
            }],
            warnings: [],
            clips: []
        });
    }

    var blockers = [];
    var warnings = [];
    var clips = [];

    var rangeStart = 0;
    var rangeEnd = 0;
    if (rangeMode === "in_out") {
        try {
            rangeStart = _safeSeconds(seq.getInPointAsTime());
            rangeEnd = _safeSeconds(seq.getOutPointAsTime());
        } catch (_eIo) {
            rangeStart = 0;
            rangeEnd = 0;
        }
        if (rangeEnd <= rangeStart || rangeEnd >= 864000) {
            return _toJson({
                sequence_name: seq.name || "Sequence",
                range_mode: rangeMode,
                track_filter: trackFilter,
                range_start_sec: 0,
                range_end_sec: 1,
                status: "blocked",
                blockers: [{
                    code: "INVALID_IN_OUT",
                    track: "",
                    clip_name: "",
                    timecode: "00:00:00.00",
                    seek_sec: 0,
                    message: "Set valid sequence In and Out points, or switch Range to Entire Sequence."
                }],
                warnings: [],
                clips: []
            });
        }
    }

    var targetTrackIdx = -1;
    if (trackFilter.indexOf("track_") === 0) {
        targetTrackIdx = parseInt(trackFilter.substring(6), 10);
    }

    var maxClipEnd = 0;
    var anyFxWarned = false;
    var numAudioTracks = seq.audioTracks.numTracks !== undefined
        ? seq.audioTracks.numTracks
        : (seq.audioTracks.length || 0);
    var diagTracks = numAudioTracks;
    var diagClipsSeen = 0;
    var diagMutedTracks = 0;
    var diagDisabledClips = 0;
    var diagBadBounds = 0;
    var diagFirstClip = "";

    for (var t = 0; t < numAudioTracks; t++) {
        if (targetTrackIdx >= 0 && t !== targetTrackIdx) {
            continue;
        }
        var track = seq.audioTracks[t];
        var trackName = "A" + (t + 1);
        var isMuted = false;
        try {
            isMuted = track.isMuted ? (track.isMuted() === true || track.isMuted() === 1) : false;
        } catch (_eMute) {
            isMuted = false;
        }

        if (trackFilter === "all_unmuted" && isMuted) {
            diagMutedTracks++;
            continue;
        }

        for (var c = 0; c < track.clips.numItems; c++) {
            diagClipsSeen++;
            var clip = track.clips[c];
            if (!diagFirstClip) {
                diagFirstClip = clip.name || "";
            }
            if (trackFilter === "selected_clips") {
                var selected = false;
                try {
                    selected = clip.isSelected();
                } catch (_eSel) {
                    selected = false;
                }
                if (!selected) {
                    continue;
                }
            }

            if (clip.disabled === true) {
                diagDisabledClips++;
                continue;
            }

            var tlStart = _safeSeconds(clip.start);
            var tlEnd = _safeSeconds(clip.end);
            var srcIn = _safeSeconds(clip.inPoint);
            var srcOut = _safeSeconds(clip.outPoint);
            // Guard against Premiere builds where clip.outPoint returns 0 on audio TrackItems
            if (tlEnd > tlStart && srcOut <= srcIn) {
                srcOut = srcIn + (tlEnd - tlStart);
            }

            if (tlEnd > maxClipEnd) {
                maxClipEnd = tlEnd;
            }

            if (rangeMode === "in_out") {
                if (tlEnd <= rangeStart || tlStart >= rangeEnd) {
                    continue;
                }
            }

            var projItem = clip.projectItem;
            var clipName = clip.name || (projItem ? projItem.name : "Clip");
            var tc = _formatTimecode(tlStart);

            // Hard Blocker: nested sequence
            var isNested = false;
            try {
                isNested = projItem && projItem.isSequence && projItem.isSequence();
            } catch (_eSeq) {
                isNested = false;
            }
            if (isNested) {
                blockers.push({
                    code: "NESTED_SEQUENCE",
                    track: trackName,
                    clip_name: clipName,
                    timecode: tc,
                    seek_sec: Math.round(tlStart * 1000) / 1000,
                    message: "Nested sequence '" + clipName + "' on " + trackName + " at " + tc +
                        ". Open it directly, unnest it, or transcribe an exported WAV."
                });
                continue;
            }

            // Hard Blocker: multicam clip
            var isMulti = false;
            try {
                isMulti = projItem && projItem.isMulticamClip && projItem.isMulticamClip();
            } catch (_eMc) {
                isMulti = false;
            }
            if (isMulti) {
                blockers.push({
                    code: "MULTICAM_CLIP",
                    track: trackName,
                    clip_name: clipName,
                    timecode: tc,
                    seek_sec: Math.round(tlStart * 1000) / 1000,
                    message: "Multicam clip '" + clipName + "' on " + trackName + " at " + tc +
                        ". Flatten it or transcribe an exported WAV."
                });
                continue;
            }

            // Hard Blocker: reversed audio
            var reversed = 0;
            try {
                reversed = clip.isSpeedReversed ? clip.isSpeedReversed() : 0;
            } catch (_eRev) {
                reversed = 0;
            }
            if (reversed === 1) {
                blockers.push({
                    code: "REVERSED_CLIP",
                    track: trackName,
                    clip_name: clipName,
                    timecode: tc,
                    seek_sec: Math.round(tlStart * 1000) / 1000,
                    message: "Reversed clip '" + clipName + "' on " + trackName + " at " + tc +
                        " would desync captions. Reset speed or export a WAV."
                });
                continue;
            }

            // Hard Blocker: speed != 1.0x
            var speed = 1.0;
            try {
                speed = clip.getSpeed ? clip.getSpeed() : 1.0;
            } catch (_eSpd) {
                speed = 1.0;
            }
            if (Math.abs(speed - 1.0) > 0.01) {
                blockers.push({
                    code: "SPEED_MODIFIED",
                    track: trackName,
                    clip_name: clipName,
                    timecode: tc,
                    seek_sec: Math.round(tlStart * 1000) / 1000,
                    message: "Speed-modified clip '" + clipName + "' (" + speed.toFixed(2) +
                        "x) on " + trackName + " at " + tc + " would desync captions."
                });
                continue;
            }

            // Hard Blocker: missing/offline/synthetic media path
            var mediaPath = "";
            try {
                mediaPath = projItem && projItem.getMediaPath ? projItem.getMediaPath() : "";
            } catch (_ePath) {
                mediaPath = "";
            }
            if (!mediaPath || !_isFileExisting(mediaPath)) {
                blockers.push({
                    code: "OFFLINE_MEDIA",
                    track: trackName,
                    clip_name: clipName,
                    timecode: tc,
                    seek_sec: Math.round(tlStart * 1000) / 1000,
                    message: "Media for '" + clipName + "' on " + trackName + " at " + tc +
                        " is offline or synthetic (no local file path)."
                });
                continue;
            }

            // Clamp slice to In/Out range
            var effStart = tlStart;
            var effEnd = tlEnd;
            var effSrcIn = srcIn;
            var effSrcOut = srcOut;
            if (rangeMode === "in_out") {
                if (effStart < rangeStart) {
                    var trimLeft = rangeStart - effStart;
                    effStart = rangeStart;
                    effSrcIn += trimLeft;
                }
                if (effEnd > rangeEnd) {
                    var trimRight = effEnd - rangeEnd;
                    effEnd = rangeEnd;
                    effSrcOut -= trimRight;
                }
            }
            if (effEnd <= effStart || effSrcOut <= effSrcIn) {
                diagBadBounds++;
                continue;
            }

            var hasFx = _clipHasNonDefaultEffects(clip);
            if (hasFx && !anyFxWarned) {
                anyFxWarned = true;
                warnings.push({
                    code: "AUDIO_EFFECTS_IGNORED",
                    track: trackName,
                    clip_name: clipName,
                    timecode: tc,
                    seek_sec: Math.round(tlStart * 1000) / 1000,
                    message: "FFmpeg reads raw source audio; Premiere audio effects/keyframes won't be applied."
                });
            }

            clips.push({
                media_path: _normalizeFsPath(mediaPath),
                track_index: t,
                track_name: trackName,
                clip_name: clipName,
                timeline_start_sec: Math.round(effStart * 1000) / 1000,
                timeline_end_sec: Math.round(effEnd * 1000) / 1000,
                source_in_sec: Math.round(effSrcIn * 1000) / 1000,
                source_out_sec: Math.round(effSrcOut * 1000) / 1000,
                has_effects: hasFx
            });
        }
    }

    if (rangeMode === "entire") {
        rangeStart = 0;
        rangeEnd = maxClipEnd > 0 ? maxClipEnd : 1;
    }

    if (blockers.length === 0 && clips.length === 0) {
        blockers.push({
            code: "EMPTY_TIMELINE",
            track: "",
            clip_name: "",
            timecode: _formatTimecode(rangeStart),
            seek_sec: Math.round(rangeStart * 1000) / 1000,
            message: "No active audio clips found in the selected range. Unmute a track, select a clip, or switch Range to Entire Sequence.",
            detail: "tracks=" + diagTracks + ", clips_seen=" + diagClipsSeen +
                ", muted_tracks=" + diagMutedTracks + ", disabled=" + diagDisabledClips +
                ", bad_bounds=" + diagBadBounds +
                (diagFirstClip ? ", first='" + diagFirstClip + "'" : "")
        });
    }

    if (_hasOverlap(clips)) {
        warnings.push({
            code: "OVERLAPPING_TRACKS",
            track: "",
            clip_name: "",
            timecode: _formatTimecode(rangeStart),
            seek_sec: Math.round(rangeStart * 1000) / 1000,
            message: "Overlapping clips detected. Selecting only your Dialogue track improves accuracy."
        });
    }

    var status = blockers.length > 0 ? "blocked" : (warnings.length > 0 ? "warn" : "ok");
    return _toJson({
        sequence_name: seq.name || "Sequence",
        range_mode: rangeMode,
        track_filter: trackFilter,
        range_start_sec: Math.round(rangeStart * 1000) / 1000,
        range_end_sec: Math.round(rangeEnd * 1000) / 1000,
        status: status,
        blockers: blockers,
        warnings: warnings,
        clips: clips
    });
}

function ethio_seekPlayhead(seconds) {
    var seq = app.project ? app.project.activeSequence : null;
    if (!seq) {
        return _toJson({ ok: false, error: "No active sequence" });
    }
    var sec = Number(seconds);
    if (!isFinite(sec) || sec < 0) {
        sec = 0;
    }
    var ticks = String(Math.round(sec * ETHIO_TICKS_PER_SECOND));
    seq.setPlayerPosition(ticks);
    return _toJson({ ok: true, seconds: sec });
}

function _findOrCreateBin(parentItem, binName) {
    var children = parentItem.children;
    for (var i = 0; i < children.numItems; i++) {
        var child = children[i];
        if (child.type === ProjectItemType.BIN && child.name === binName) {
            return child;
        }
    }
    return parentItem.createBin(binName);
}

function _findItemByMediaPath(binItem, targetFsPath) {
    var targetLower = String(targetFsPath).toLowerCase();
    var children = binItem.children;
    for (var i = children.numItems - 1; i >= 0; i--) {
        var child = children[i];
        try {
            if (child.getMediaPath) {
                var p = String(child.getMediaPath() || "").toLowerCase();
                if (p === targetLower) {
                    return child;
                }
            }
        } catch (_e) {
            // Skip items without media path.
        }
    }
    return null;
}

function ethio_importSrtToTrack(srtPath, startTimeSeconds) {
    var seq = app.project ? app.project.activeSequence : null;
    if (!seq) {
        return _toJson({ ok: false, error: "No active sequence found." });
    }
    var fileObj = new File(srtPath);
    if (!fileObj.exists) {
        return _toJson({ ok: false, error: "SRT file not found: " + srtPath });
    }
    var fsPath = fileObj.fsName;
    var ethioBin = _findOrCreateBin(app.project.rootItem, ETHIO_BIN_NAME);
    var imported = app.project.importFiles([fsPath], true, ethioBin, false);
    if (!imported) {
        return _toJson({ ok: false, error: "Premiere failed to import SRT file." });
    }

    var srtItem = _findItemByMediaPath(ethioBin, fsPath);
    if (!srtItem) {
        srtItem = _findItemByMediaPath(app.project.rootItem, fsPath);
    }
    if (!srtItem) {
        return _toJson({ ok: false, error: "Imported SRT item could not be located in project bin." });
    }

    var startTime = new Time();
    startTime.seconds = Math.max(0, Number(startTimeSeconds) || 0);
    try {
        seq.createCaptionTrack(srtItem, startTime);
    } catch (err) {
        return _toJson({ ok: false, error: "createCaptionTrack failed: " + String(err) });
    }

    return _toJson({
        ok: true,
        bin_name: ETHIO_BIN_NAME,
        item_name: srtItem.name,
        start_sec: startTime.seconds
    });
}
