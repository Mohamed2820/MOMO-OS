/* ES5 only, XMLHttpRequest only: no fetch, no arrow functions, no async, no
   template literals. An Android 4.4 WebView has to run this. */
(function () {
  "use strict";

  var RUNTIME_LABELS = {
    idle: "جاهز",
    running: "شغال",
    blocked: "موقوف"
  };

  var fields = {
    runtime: document.getElementById("runtime"),
    execution: document.getElementById("execution"),
    provider: document.getElementById("provider"),
    model: document.getElementById("model"),
    sandbox: document.getElementById("sandbox")
  };

  function text(node, value) {
    if (node) {
      node.textContent = value;
    }
  }

  function describeSandbox(sandbox) {
    if (!sandbox || !sandbox.cgroup_backend) {
      return "غير متاح";
    }
    return String(sandbox.cgroup_backend);
  }

  function describeRuntime(value) {
    if (!value) {
      return "غير معروف";
    }
    return RUNTIME_LABELS[value] || String(value);
  }

  function apply(status) {
    text(fields.runtime, describeRuntime(status.runtime));
    text(fields.execution, status.tool_execution === "disabled" ? "مقفول" : String(status.tool_execution || "—"));
    text(fields.provider, status.provider || "غير مُهيّأ");
    text(fields.model, status.model || "غير مُهيّأ");
    text(fields.sandbox, describeSandbox(status.sandbox));
  }

  function refresh() {
    var request = new XMLHttpRequest();
    request.open("GET", "/api/status", true);
    request.setRequestHeader("Accept", "application/json");
    request.onreadystatechange = function () {
      if (request.readyState !== 4) {
        return;
      }
      if (request.status !== 200) {
        text(fields.runtime, "تعذّر قراءة الحالة");
        return;
      }
      try {
        apply(JSON.parse(request.responseText));
      } catch (error) {
        text(fields.runtime, "تعذّر قراءة الحالة");
      }
    };
    request.send();
  }

  refresh();
  window.setInterval(refresh, 5000);
}());
