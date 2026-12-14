/* ES5 only. The launcher: the applications, and one local search. */
(function () {
  "use strict";

  var nodes = {
    query: document.getElementById("query"),
    go: document.getElementById("go"),
    results: document.getElementById("results"),
    apps: document.getElementById("apps"),
    runtime: document.getElementById("runtime"),
    execution: document.getElementById("execution"),
    provider: document.getElementById("provider"),
    model: document.getElementById("model"),
    sandbox: document.getElementById("sandbox")
  };

  function write(node, value) {
    if (node) { node.textContent = value; }
  }

  function get(path, done) {
    var xhr = new XMLHttpRequest();
    xhr.open("GET", path, true);
    xhr.setRequestHeader("Accept", "application/json");
    xhr.onreadystatechange = function () {
      if (xhr.readyState !== 4) { return; }
      var payload = null;
      try { payload = JSON.parse(xhr.responseText); } catch (error) { payload = null; }
      done(xhr.status, payload);
    };
    xhr.send();
  }

  function row(name, detail, href) {
    var item = document.createElement("li");
    item.className = "row";
    var label = document.createElement("span");
    label.className = "name";
    if (href) {
      var link = document.createElement("a");
      link.href = href;
      link.textContent = name;
      label.appendChild(link);
    } else {
      label.textContent = name;
    }
    var meta = document.createElement("span");
    meta.className = "meta";
    meta.textContent = detail || "";
    item.appendChild(label);
    item.appendChild(meta);
    return item;
  }

  function renderApps(items) {
    nodes.apps.innerHTML = "";
    for (var index = 0; index < (items || []).length; index += 1) {
      nodes.apps.appendChild(row(items[index].name, items[index].description, items[index].href));
    }
  }

  function renderResults(items) {
    nodes.results.innerHTML = "";
    if (!items || !items.length) {
      nodes.results.appendChild(row("مفيش نتايج.", "", "", null));
      return;
    }
    for (var index = 0; index < items.length; index += 1) {
      var hit = items[index];
      nodes.results.appendChild(row(hit.name, hit.kind === "app" ? "تطبيق" : hit.detail, hit.href));
    }
  }

  function search() {
    var query = (nodes.query.value || "").replace(/^\s+|\s+$/g, "");
    if (!query) { return; }
    get("/api/home/search?q=" + encodeURIComponent(query), function (status, payload) {
      if (status === 200 && payload) { renderResults(payload.results); }
    });
  }

  get("/api/home/apps", function (status, payload) {
    if (status === 200 && payload) { renderApps(payload.apps); }
  });

  get("/api/status", function (status, payload) {
    if (status !== 200 || !payload) { return; }
    write(nodes.runtime, payload.runtime === "idle" ? "جاهز" : (payload.runtime || "جاهز"));
    write(nodes.execution, payload.tool_execution === "disabled" ? "مقفول"
      : (payload.tool_execution === "enabled" ? "مفعّل" : (payload.tool_execution || "—")));
    write(nodes.provider, payload.provider || "—");
    write(nodes.model, payload.model || "—");
    var sandbox = payload.sandbox || {};
    write(nodes.sandbox, sandbox.cgroup_backend || "—");
  });

  nodes.go.onclick = search;
  nodes.query.onkeydown = function (event) {
    if (event.keyCode === 13) { search(); }
  };
}());
