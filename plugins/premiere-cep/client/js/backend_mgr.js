/**
 * Manages the local FastAPI backend lifecycle inside CEP (via Node.js child_process).
 * Classic script (no ES modules) for guaranteed loading over file:// in CEP 11/12.
 */
(function (global) {
  function getNodeModules() {
    if (typeof window !== "undefined" && typeof window.require === "function") {
      return {
        cp: window.require("child_process"),
        fs: window.require("fs"),
        path: window.require("path"),
        os: window.require("os"),
        process: window.process || window.require("process"),
      };
    }
    return null;
  }

  function normalizeExtPath(rawPath, fs) {
    var cleaned = String(rawPath || "")
      .replace(/^file:\/\/\/([a-zA-Z]:)/i, "$1")
      .replace(/^file:\/\//i, "");
    try {
      cleaned = decodeURIComponent(cleaned);
    } catch (_err) {
      // Keep raw cleaned path if not URI-encoded.
    }
    if (fs && cleaned) {
      try {
        cleaned = fs.realpathSync(cleaned);
      } catch (_err2) {
        // Keep cleaned path if realpathSync fails.
      }
    }
    return cleaned;
  }

  function BackendManager(options) {
    options = options || {};
    this.onStatus = options.onStatus || function () {};
    this.child = null;
    this.baseUrl = null;
    this.port = null;
  }

  BackendManager.prototype._resolveCommand = function () {
    var node = getNodeModules();
    if (!node) {
      throw new Error("Node.js integration is disabled. Check --enable-nodejs in manifest.xml.");
    }
    var fs = node.fs;
    var path = node.path;
    var platform = node.process.platform;
    var rawExt = global.EthioCS.getSystemPath(global.EthioCS.SystemPath.EXTENSION);
    var extPath = normalizeExtPath(rawExt, fs);
    var exeName =
      platform === "win32" ? "ethiocaptions-backend.exe" : "ethiocaptions-backend";

    // 1. Packaged binary bundled inside the extension directory (Phase 5)
    var packagedCandidates = [
      path.join(extPath, "backend", exeName),
      path.join(extPath, exeName),
    ];
    for (var i = 0; i < packagedCandidates.length; i++) {
      if (fs.existsSync(packagedCandidates[i])) {
        return { cmd: packagedCandidates[i], args: [], cwd: path.dirname(packagedCandidates[i]) };
      }
    }

    // 2. Development fallback: repo-relative backend/.venv Python (junction-safe via realpathSync)
    var repoBackendDir = path.resolve(extPath, "..", "..", "backend");
    var venvPython =
      platform === "win32"
        ? path.join(repoBackendDir, ".venv", "Scripts", "python.exe")
        : path.join(repoBackendDir, ".venv", "bin", "python");

    if (fs.existsSync(venvPython)) {
      return {
        cmd: venvPython,
        args: ["-u", "-m", "app.main"],
        cwd: repoBackendDir,
      };
    }

    throw new Error(
      "Backend executable not found in " + extPath + " and dev venv missing at " + venvPython + "."
    );
  };

  BackendManager.prototype.start = function () {
    var self = this;
    if (self.baseUrl) {
      return Promise.resolve(self.baseUrl);
    }
    var node = getNodeModules();
    if (!node) {
      return Promise.reject(
        new Error("Node.js integration is disabled. Check --enable-nodejs in manifest.xml.")
      );
    }
    var cp = node.cp;
    var parentPid = node.process ? node.process.pid : 0;
    var resolved;
    try {
      resolved = self._resolveCommand();
    } catch (err) {
      return Promise.reject(err);
    }

    self.onStatus("Starting local engine...");

    return new Promise(function (resolve, reject) {
      var fullArgs = resolved.args.concat(["--host", "127.0.0.1", "--port", "0"]);
      if (parentPid > 0) {
        fullArgs.push("--parent-pid", String(parentPid));
      }

      var child = cp.spawn(resolved.cmd, fullArgs, {
        cwd: resolved.cwd,
        windowsHide: true,
        stdio: ["ignore", "pipe", "pipe"],
      });
      self.child = child;

      var stdoutBuf = "";
      var stderrBuf = "";
      var settled = false;

      var timer = setTimeout(function () {
        if (!settled) {
          settled = true;
          reject(new Error("Backend startup timed out.\n" + stderrBuf.trim()));
        }
      }, 25000);

      child.stdout.on("data", function (chunk) {
        stdoutBuf += String(chunk);
        var match = stdoutBuf.match(/ETHIO_CAPTIONS_READY\s+port=(\d+)/);
        if (match && !settled) {
          settled = true;
          clearTimeout(timer);
          resolve(Number(match[1]));
        }
      });

      child.stderr.on("data", function (chunk) {
        stderrBuf += String(chunk);
      });

      child.on("error", function (err) {
        if (!settled) {
          settled = true;
          clearTimeout(timer);
          reject(err);
        }
      });

      child.on("exit", function (code) {
        self.child = null;
        self.baseUrl = null;
        self.port = null;
        if (!settled) {
          settled = true;
          clearTimeout(timer);
          reject(new Error("Backend exited early (code " + code + ").\n" + stderrBuf.trim()));
        }
      });
    })
      .then(function (port) {
        self.port = port;
        self.baseUrl = "http://127.0.0.1:" + port;
        return self._waitForHealth(10000);
      })
      .then(function () {
        self.onStatus("Connected");
        return self.baseUrl;
      });
  };

  BackendManager.prototype._waitForHealth = function (timeoutMs) {
    var self = this;
    var start = Date.now();
    function poll() {
      return fetch(self.baseUrl + "/health")
        .then(function (res) {
          if (res.ok) return undefined;
          throw new Error("not ready");
        })
        .catch(function () {
          if (Date.now() - start >= timeoutMs) {
            throw new Error("Backend did not respond to /health in time.");
          }
          return new Promise(function (r) {
            setTimeout(r, 200);
          }).then(poll);
        });
    }
    return poll();
  };

  BackendManager.prototype.stop = function () {
    if (this.child) {
      try {
        this.child.kill();
      } catch (_err) {
        // Ignore already-exited child.
      }
      this.child = null;
    }
    this.baseUrl = null;
    this.port = null;
  };

  function getAppDataExportsFallback() {
    var node = getNodeModules();
    if (!node) return "";
    var os = node.os;
    var path = node.path;
    if (node.process.platform === "win32") {
      var appData = node.process.env.APPDATA || path.join(os.homedir(), "AppData", "Roaming");
      return path.join(appData, "EthioCaptions", "exports");
    }
    return path.join(os.homedir(), "Library", "Application Support", "EthioCaptions", "exports");
  }

  function pickVersionedBaseName(outputDir, rawSeqName, lang) {
    var node = getNodeModules();
    var safeSeq = String(rawSeqName || "Sequence").replace(/[^a-zA-Z0-9_-]+/g, "_");
    var safeLang = String(lang || "am").replace(/[^a-zA-Z0-9_-]+/g, "_");
    if (!node) {
      return safeSeq + "_" + safeLang + "_v1";
    }
    var fs = node.fs;
    var path = node.path;
    var version = 1;
    while (fs.existsSync(path.join(outputDir, safeSeq + "_" + safeLang + "_v" + version + ".srt"))) {
      version += 1;
    }
    return safeSeq + "_" + safeLang + "_v" + version;
  }

  function resolveExportDir(projectDir) {
    var node = getNodeModules();
    if (projectDir && projectDir.trim() && node) {
      return node.path.join(projectDir, "EthioCaptions");
    }
    return getAppDataExportsFallback();
  }

  global.EthioBackend = {
    BackendManager: BackendManager,
    getAppDataExportsFallback: getAppDataExportsFallback,
    pickVersionedBaseName: pickVersionedBaseName,
    resolveExportDir: resolveExportDir,
  };
})(window);
