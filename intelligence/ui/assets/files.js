/* ES5 only. Read-only listing of the file area the runtime owns. */
(function () {
  "use strict";

  var where = document.getElementById("where");
  var list = document.getElementById("entries");
  var empty = document.getElementById("empty");
  var current = "";

  function label(kind) {
    if (kind === "dir") { return "مجلد"; }
    if (kind === "link") { return "رابط"; }
    return "ملف";
  }

  function size(value) {
    if (!value) { return ""; }
    if (value < 1024) { return value + " بايت"; }
    if (value < 1024 * 1024) { return Math.round(value / 1024) + " كيلوبايت"; }
    return Math.round(value / (1024 * 1024)) + " ميجابايت";
  }

  function render(entries) {
    list.innerHTML = "";
    if (!entries.length) {
      empty.style.display = "block";
      empty.textContent = "المجلد فاضي.";
      return;
    }
    empty.style.display = "none";
    for (var index = 0; index < entries.length; index += 1) {
      var entry = entries[index];
      var item = document.createElement("li");
      var name = document.createElement("span");
      name.className = "name";
      name.textContent = entry.name;
      var meta = document.createElement("span");
      meta.className = "meta";
      meta.textContent = label(entry.kind) + (entry.kind === "file" ? " · " + size(entry.size) : "");
      item.appendChild(name);
      item.appendChild(meta);
      if (entry.kind === "dir") {
        item.className = "row open";
        item.setAttribute("data-path", current ? current + "/" + entry.name : entry.name);
        item.onclick = openFromEvent;
      }
      list.appendChild(item);
    }
  }

  function openFromEvent() {
    load(this.getAttribute("data-path"));
  }

  function load(relative) {
    var request = new XMLHttpRequest();
    var url = "/api/files" + (relative ? "?path=" + encodeURIComponent(relative) : "");
    request.open("GET", url, true);
    request.setRequestHeader("Accept", "application/json");
    request.onreadystatechange = function () {
      if (request.readyState !== 4) { return; }
      if (request.status !== 200) {
        empty.style.display = "block";
        empty.textContent = "مش قادر أقرا المجلد ده.";
        return;
      }
      var payload = JSON.parse(request.responseText);
      current = payload.path || "";
      where.textContent = "/" + current;
      render(payload.entries || []);
    };
    request.send();
  }

  load("");
}());
