/* ES5 only. Navigation happens because the person asked for it, nothing else. */
(function () {
  "use strict";

  var nodes = {
    url: document.getElementById("url"),
    go: document.getElementById("go"),
    state: document.getElementById("state"),
    title: document.getElementById("title"),
    text: document.getElementById("text"),
    history: document.getElementById("history")
  };

  function write(node, value) {
    if (node) { node.textContent = value; }
  }

  function request(path, done) {
    var xhr = new XMLHttpRequest();
    xhr.open("GET", path, true);
    xhr.setRequestHeader("Accept", "application/json");
    xhr.onreadystatechange = function () {
      if (xhr.readyState !== 4) { return; }
      var payload = null;
      try {
        payload = JSON.parse(xhr.responseText);
      } catch (error) {
        payload = null;
      }
      done(xhr.status, payload);
    };
    xhr.send();
  }

  function renderHistory(entries) {
    nodes.history.innerHTML = "";
    if (!entries || !entries.length) {
      var empty = document.createElement("li");
      empty.className = "row";
      empty.textContent = "مفيش زيارات لسه.";
      nodes.history.appendChild(empty);
      return;
    }
    for (var index = 0; index < entries.length; index += 1) {
      var item = document.createElement("li");
      item.className = "row";
      var name = document.createElement("span");
      name.className = "name";
      name.textContent = entries[index].title || entries[index].url;
      var meta = document.createElement("span");
      meta.className = "meta";
      meta.textContent = entries[index].ok ? "تم" : "مرفوض";
      item.appendChild(name);
      item.appendChild(meta);
      nodes.history.appendChild(item);
    }
  }

  function refreshHistory() {
    request("/api/history", function (status, payload) {
      if (status === 200 && payload) { renderHistory(payload.history); }
    });
  }

  function go() {
    var address = (nodes.url.value || "").replace(/^\s+|\s+$/g, "");
    if (!address) { return; }
    write(nodes.state, "جارٍ التحميل");
    request("/api/browse?url=" + encodeURIComponent(address), function (status, payload) {
      if (status === 200 && payload) {
        write(nodes.state, "تم");
        write(nodes.title, payload.title || payload.url);
        write(nodes.text, payload.text || "الصفحة مفيهاش نص مقروء.");
      } else {
        write(nodes.state, "مرفوض");
        write(nodes.title, "الصفحة");
        write(nodes.text, (payload && payload.detail) || "مش قادر أفتح العنوان ده.");
      }
      refreshHistory();
    });
  }

  nodes.go.onclick = go;
  nodes.url.onkeydown = function (event) {
    if (event.keyCode === 13) { go(); }
  };
  refreshHistory();
}());
