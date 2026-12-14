/* ES5 only. A notice is text: it never becomes markup on this page. */
(function () {
  "use strict";

  var nodes = {
    count: document.getElementById("count"),
    items: document.getElementById("items"),
    clear: document.getElementById("clear"),
    refresh: document.getElementById("refresh")
  };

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

  function post(path, body, done) {
    var xhr = new XMLHttpRequest();
    xhr.open("POST", path, true);
    xhr.setRequestHeader("Content-Type", "application/json");
    xhr.setRequestHeader("Accept", "application/json");
    xhr.setRequestHeader("X-MOMO-Write", "1");
    xhr.onreadystatechange = function () {
      if (xhr.readyState !== 4) { return; }
      var payload = null;
      try { payload = JSON.parse(xhr.responseText); } catch (error) { payload = null; }
      done(xhr.status, payload);
    };
    xhr.send(JSON.stringify(body));
  }

  function when(stamp) {
    if (!stamp) { return ""; }
    var moment = new Date(stamp);
    if (isNaN(moment.getTime())) { return stamp; }
    var hours = moment.getHours();
    var minutes = moment.getMinutes();
    return (hours < 10 ? "0" : "") + hours + ":" + (minutes < 10 ? "0" : "") + minutes;
  }

  function row(notice) {
    var item = document.createElement("li");
    item.className = "row";
    var name = document.createElement("span");
    name.className = "name";
    name.textContent = notice.title;
    var meta = document.createElement("span");
    meta.className = "meta";
    meta.textContent = (notice.source || "") + " — " + when(notice.at);
    item.appendChild(name);
    item.appendChild(meta);
    if (notice.body) {
      var body = document.createElement("span");
      body.className = "meta";
      body.textContent = notice.body;
      item.appendChild(body);
    }
    var button = document.createElement("button");
    button.type = "button";
    button.textContent = "شيل";
    button.onclick = function () {
      post("/api/notices/dismiss", { id: notice.id }, function () { load(); });
    };
    item.appendChild(button);
    return item;
  }

  function render(items) {
    nodes.items.innerHTML = "";
    nodes.count.textContent = String((items || []).length);
    if (!items || !items.length) {
      var empty = document.createElement("li");
      empty.className = "row";
      empty.textContent = "مفيش إشعارات.";
      nodes.items.appendChild(empty);
      return;
    }
    for (var index = 0; index < items.length; index += 1) {
      nodes.items.appendChild(row(items[index]));
    }
  }

  function load() {
    get("/api/notices?limit=50", function (status, payload) {
      if (status === 200 && payload) { render(payload.notices); }
    });
  }

  nodes.clear.onclick = function () {
    post("/api/notices/clear", {}, function () { load(); });
  };
  nodes.refresh.onclick = load;
  load();
}());
