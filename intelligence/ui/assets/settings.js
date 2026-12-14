/* ES5 only. The key goes in once and never comes back out. */
(function () {
  "use strict";

  var nodes = {
    state: document.getElementById("state"),
    provider: document.getElementById("provider"),
    model: document.getElementById("model"),
    key: document.getElementById("key"),
    save: document.getElementById("save"),
    clear: document.getElementById("clear"),
    keyState: document.getElementById("key_state"),
    zone: document.getElementById("zone"),
    saveZone: document.getElementById("save_zone"),
    zoneState: document.getElementById("zone_state")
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

  function render(payload) {
    if (!payload) { return; }
    if (payload.provider) { nodes.provider.value = payload.provider; }
    if (payload.model) { nodes.model.value = payload.model; }
    if (payload.zone) { nodes.zone.value = payload.zone; write(nodes.zoneState, "المنطقة الحالية: " + payload.zone); }
    write(nodes.keyState, payload.key_present ? "فيه مفتاح محفوظ." : "مفيش مفتاح محفوظ.");
  }

  function refresh() {
    get("/api/settings/state", function (status, payload) {
      if (status === 200) { render(payload); }
    });
  }

  function saveKey() {
    var body = {
      provider: nodes.provider.value,
      model: nodes.model.value,
      key: nodes.key.value
    };
    if (!body.key) {
      write(nodes.state, "اكتب المفتاح الأول");
      return;
    }
    post("/api/settings/save", body, function (status, payload) {
      nodes.key.value = "";
      if (status === 200) {
        write(nodes.state, "اتحفظ");
        render(payload);
      } else {
        write(nodes.state, "مرفوض");
        write(nodes.keyState, (payload && payload.reason) || "مش قادر أحفظ.");
      }
    });
  }

  function saveZone() {
    post("/api/settings/save", { zone: nodes.zone.value }, function (status, payload) {
      if (status === 200) {
        write(nodes.state, "اتحفظ");
        render(payload);
      } else {
        write(nodes.state, "مرفوض");
        write(nodes.zoneState, (payload && payload.reason) || "مش قادر أحفظ.");
      }
    });
  }

  function clearKey() {
    post("/api/settings/clear-key", { provider: nodes.provider.value }, function (status, payload) {
      if (status === 200) {
        write(nodes.state, "اتمسح");
        render(payload);
      } else {
        write(nodes.state, "مرفوض");
      }
    });
  }

  function mib(value) {
    if (typeof value !== "number") { return "—"; }
    return value.toFixed(1) + " ميجا";
  }

  function loadDevice() {
    get("/api/device", function (status, payload) {
      if (status !== 200 || !payload) { return; }
      var storage = payload.storage || {};
      write(document.getElementById("used"), mib(storage.used_mib));
      write(document.getElementById("free"), mib(storage.free_mib));
      write(document.getElementById("files"), String(storage.files || 0));
      var interfaces = payload.interfaces || [];
      var up = 0;
      for (var index = 0; index < interfaces.length; index += 1) {
        if (interfaces[index].up && !interfaces[index].loopback) { up += 1; }
      }
      write(document.getElementById("net"), up ? (up + " واجهة شغالة") : "مفيش واجهة شغالة");
      var battery = payload.battery || {};
      write(document.getElementById("battery"),
        battery.present ? (String(battery.percent) + "% " + (battery.status || "")) : "مفيش بطارية");
    });
  }

  nodes.save.onclick = saveKey;
  nodes.clear.onclick = clearKey;
  nodes.saveZone.onclick = saveZone;
  refresh();
  loadDevice();
}());
