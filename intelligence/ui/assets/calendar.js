/* ES5 only. The calendar shows what this device holds, and writes only there. */
(function () {
  "use strict";

  var nodes = {
    state: document.getElementById("state"),
    title: document.getElementById("title"),
    start: document.getElementById("start"),
    minutes: document.getElementById("minutes"),
    place: document.getElementById("place"),
    add: document.getElementById("add"),
    error: document.getElementById("error"),
    count: document.getElementById("count"),
    events: document.getElementById("events")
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

  function time(event) {
    return event.start.replace("T", " ") + " · " + event.minutes + " دقيقة" +
      (event.place ? " · " + event.place : "");
  }

  function removeButton(event) {
    var button = document.createElement("button");
    button.type = "button";
    button.textContent = "امسح";
    button.onclick = function () {
      send("POST", "/api/calendar/remove", { id: event.id }, function (status) {
        if (status !== 200) { write(nodes.error, "مش قادر أمسح الموعد"); return; }
        write(nodes.error, "");
        load();
      });
    };
    return button;
  }

  function draw(events) {
    if (!nodes.events) { return; }
    nodes.events.innerHTML = "";
    var index;
    for (index = 0; index < events.length; index += 1) {
      var item = document.createElement("li");
      var title = document.createElement("b");
      var detail = document.createElement("span");
      title.textContent = events[index].title;
      detail.textContent = " " + time(events[index]);
      item.appendChild(title);
      item.appendChild(detail);
      item.appendChild(removeButton(events[index]));
      nodes.events.appendChild(item);
    }
    write(nodes.count, events.length ? events.length + " موعد" : "مفيش مواعيد لسه");
  }

  function load() {
    send("GET", "/api/calendar", null, function (status, payload) {
      if (status !== 200 || !payload) {
        write(nodes.state, "مش قادر أقرأ");
        write(nodes.error, "مش قادر أقرأ التقويم");
        return;
      }
      write(nodes.state, "جاهز");
      draw(payload.events || []);
    });
  }

  function add() {
    var body = {
      title: nodes.title ? nodes.title.value : "",
      start: nodes.start ? nodes.start.value : "",
      minutes: nodes.minutes ? nodes.minutes.value : "60",
      place: nodes.place ? nodes.place.value : ""
    };
    send("POST", "/api/calendar/add", body, function (status, payload) {
      if (status !== 200) {
        write(nodes.error, (payload && payload.reason) || "مش قادر أضيف الموعد");
        return;
      }
      write(nodes.error, "");
      if (nodes.title) { nodes.title.value = ""; }
      if (nodes.place) { nodes.place.value = ""; }
      load();
    });
  }

  if (nodes.add) { nodes.add.onclick = add; }
  load();
}());
