/* ES5 only. This page stages a package. It does not install one, and says so. */
(function () {
  "use strict";

  var nodes = {
    state: document.getElementById("state"),
    packages: document.getElementById("packages"),
    staged: document.getElementById("staged"),
    error: document.getElementById("error")
  };

  function write(node, value) {
    if (node) { node.textContent = value; }
  }

  function send(method, path, body, done) {
    var xhr = new XMLHttpRequest();
    xhr.open(method, path, true);
    xhr.setRequestHeader("Accept", "application/json");
    if (body) {
      xhr.setRequestHeader("Content-Type", "application/json");
      xhr.setRequestHeader("X-MOMO-Write", "1");
    }
    xhr.onreadystatechange = function () {
      if (xhr.readyState !== 4) { return; }
      var payload = null;
      try { payload = JSON.parse(xhr.responseText); } catch (error) { payload = null; }
      done(xhr.status, payload);
    };
    xhr.send(body ? JSON.stringify(body) : null);
  }

  function size(bytes) {
    if (bytes >= 1024 * 1024) { return (Math.round(bytes / (1024 * 1024))) + " ميجا"; }
    if (bytes >= 1024) { return (Math.round(bytes / 1024)) + " كيلو"; }
    return bytes + " بايت";
  }

  function packageRow(item) {
    var row = document.createElement("li");
    row.className = "row";
    var name = document.createElement("span");
    name.className = "name";
    name.setAttribute("dir", "ltr");
    name.textContent = item.name;
    var meta = document.createElement("span");
    meta.className = "meta";
    meta.textContent = size(item.size);
    var button = document.createElement("button");
    button.type = "button";
    button.textContent = "جهّز";
    button.onclick = function () {
      send("POST", "/api/installer/stage", { path: item.path }, function (status, payload) {
        if (status !== 200) {
          write(nodes.error, (payload && payload.reason) || "مش قادر أجهّز الملف");
          return;
        }
        write(nodes.error, "");
        load();
      });
    };
    row.appendChild(name);
    row.appendChild(meta);
    row.appendChild(button);
    return row;
  }

  function stagedRow(item) {
    var row = document.createElement("li");
    row.className = "row";
    var name = document.createElement("span");
    name.className = "name";
    name.setAttribute("dir", "ltr");
    name.textContent = item.name;
    var meta = document.createElement("span");
    meta.className = "meta";
    meta.textContent = size(item.size) + " · مجهّز، مش مثبّت";
    row.appendChild(name);
    row.appendChild(meta);
    return row;
  }

  function drawPackages(items) {
    if (!nodes.packages) { return; }
    nodes.packages.innerHTML = "";
    if (!items.length) {
      var empty = document.createElement("li");
      empty.className = "row";
      empty.textContent = "مفيش ملفات apk في مجلد ملفاتك.";
      nodes.packages.appendChild(empty);
      return;
    }
    var index;
    for (index = 0; index < items.length; index += 1) {
      nodes.packages.appendChild(packageRow(items[index]));
    }
  }

  function drawStaged(items) {
    if (!nodes.staged) { return; }
    nodes.staged.innerHTML = "";
    if (!items.length) {
      var empty = document.createElement("li");
      empty.className = "row";
      empty.textContent = "مفيش حاجة مجهّزة.";
      nodes.staged.appendChild(empty);
      return;
    }
    var index;
    for (index = 0; index < items.length; index += 1) {
      nodes.staged.appendChild(stagedRow(items[index]));
    }
  }

  function load() {
    send("GET", "/api/installer", null, function (status, payload) {
      if (status !== 200 || !payload) {
        write(nodes.state, "مش قادر أقرأ");
        write(nodes.error, (payload && payload.reason) || "مش قادر أقرأ مجلد ملفاتك");
        return;
      }
      write(nodes.state, "جاهز");
      drawPackages(payload.packages || []);
      drawStaged(payload.staged || []);
    });
  }

  load();
}());
