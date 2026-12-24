/**
 * Minimal offline-safe CEP bridge wrapping window.__adobe_cep__.
 * Classic script (no ES modules) so Chromium file:// CORS never blocks it in CEP 11/12.
 */
(function (global) {
  var SystemPath = {
    EXTENSION: "extension",
    USER_DATA: "userData",
    MY_DOCUMENTS: "myDocuments",
  };

  function isCepEnvironment() {
    return typeof window !== "undefined" && Boolean(window.__adobe_cep__);
  }

  function evalScript(script) {
    return new Promise(function (resolve, reject) {
      if (!isCepEnvironment()) {
        reject(new Error("Not running inside Adobe Premiere Pro CEP runtime."));
        return;
      }
      window.__adobe_cep__.evalScript(script, function (result) {
        if (result === "EvalScript error.") {
          reject(new Error("Premiere Pro ExtendScript execution error."));
          return;
        }
        resolve(result);
      });
    });
  }

  function evalScriptJson(script) {
    return evalScript(script).then(function (raw) {
      if (!raw || raw === "undefined" || raw === "null") {
        return null;
      }
      return JSON.parse(raw);
    });
  }

  function getSystemPath(pathType) {
    if (!isCepEnvironment()) {
      return "";
    }
    return window.__adobe_cep__.getSystemPath(pathType) || "";
  }

  function getHostEnvironment() {
    if (!isCepEnvironment()) {
      return null;
    }
    try {
      return JSON.parse(window.__adobe_cep__.getHostEnvironment());
    } catch (_err) {
      return null;
    }
  }

  function closeExtension() {
    if (isCepEnvironment()) {
      window.__adobe_cep__.closeExtension();
    }
  }

  function escapeForExtendScript(value) {
    return JSON.stringify(String(value));
  }

  global.EthioCS = {
    SystemPath: SystemPath,
    isCepEnvironment: isCepEnvironment,
    evalScript: evalScript,
    evalScriptJson: evalScriptJson,
    getSystemPath: getSystemPath,
    getHostEnvironment: getHostEnvironment,
    closeExtension: closeExtension,
    escapeForExtendScript: escapeForExtendScript,
  };
})(window);
