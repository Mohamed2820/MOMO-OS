/* ES5 only. The host supplies the time; the page only displays it. */
(function () {
  "use strict";

  var nodes = {
    time: document.getElementById("time"),
    day: document.getElementById("day"),
    zone: document.getElementById("zone")
  };
  var offsetSeconds = 0;

  function pad(value) {
    return value < 10 ? "0" + value : String(value);
  }

  function write(node, value) {
    if (node) { node.textContent = value; }
  }

  function show() {
    var now = new Date(new Date().getTime() + offsetSeconds * 1000);
    write(nodes.time, pad(now.getUTCHours()) + ":" + pad(now.getUTCMinutes()) + ":" + pad(now.getUTCSeconds()));
    write(nodes.day, pad(now.getUTCDate()) + "/" + pad(now.getUTCMonth() + 1) + "/" + now.getUTCFullYear());
  }

  function sync() {
    var request = new XMLHttpRequest();
    request.open("GET", "/api/clock", true);
    request.setRequestHeader("Accept", "application/json");
    request.onreadystatechange = function () {
      if (request.readyState !== 4 || request.status !== 200) { return; }
      try {
        var payload = JSON.parse(request.responseText);
        offsetSeconds = payload.offset_seconds || 0;
        write(nodes.zone, payload.zone || "UTC");
        show();
      } catch (error) {
        write(nodes.zone, "تعذّر قراءة الوقت");
      }
    };
    request.send();
  }

  show();
  window.setInterval(show, 1000);
  sync();
  window.setInterval(sync, 60000);
}());
