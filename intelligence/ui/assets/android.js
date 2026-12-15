/* ES5 only. This page reports the layer's state. It does not download or start. */
(function () {
  "use strict";

  var nodes = {
    state: document.getElementById("state"),
    problem: document.getElementById("problem"),
    caps: document.getElementById("caps"),
    url: document.getElementById("url"),
    sha256: document.getElementById("sha256"),
    name: document.getElementById("name"),
    source: document.getElementById("source"),
    image: document.getElementById("image"),
    confirm: document.getElementById("confirm"),
    download: document.getElementById("download"),
    yes: document.getElementById("yes"),
    no: document.getElementById("no"),
    error: document.getElementById("error"),
    enable: document.getElementById("enable"),
    disable: document.getElementById("disable"),
    approve: document.getElementById("approve"),
    forget: document.getElementById("forget")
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

  var LABELS = {
    binderfs: "binderfs (binder للأندرويد)",
    ashmem: "ashmem (ذاكرة مشتركة)",
    loop: "loop devices (الصورة كملف)",
    cgroups: "cgroups (حدود الذاكرة والـCPU)",
    lxc: "lxc (الحاوية)",
    wayland: "Wayland (نافذة الحاوية)"
  };

  function capRow(name, ok) {
    var row = document.createElement("li");
    row.className = "row";
    var label = document.createElement("span");
    label.className = "name";
    label.textContent = LABELS[name] || name;
    var mark = document.createElement("span");
    mark.className = "meta";
    mark.textContent = ok ? "موجود" : "ناقص";
    row.appendChild(label);
    row.appendChild(mark);
    return row;
  }

  function draw(payload) {
    write(nodes.state, payload.enabled ? "مفعّل" : "مقفول");
    write(nodes.problem, payload.start_problem || "");
    if (nodes.caps) {
      nodes.caps.innerHTML = "";
      var caps = payload.capabilities || {};
      var order = ["binderfs", "ashmem", "loop", "cgroups", "lxc", "wayland"];
      var index;
      for (index = 0; index < order.length; index += 1) {
        nodes.caps.appendChild(capRow(order[index], caps[order[index]] === true));
      }
    }
    if (payload.image) {
      write(nodes.image, "الصورة على الجهاز: " + payload.image);
    } else {
      write(nodes.image, "مفيش صورة على الجهاز.");
    }
    if (payload.source) {
      write(nodes.source, "المصدر المسجّل: " + payload.source.name + " · " + payload.source.sha256);
    } else {
      write(nodes.source, "مفيش مصدر مسجّل.");
    }
  }

  function load() {
    send("GET", "/api/android", null, function (status, payload) {
      if (status !== 200 || !payload) {
        write(nodes.error, "مش قادر أقرأ حالة أندرويد");
        return;
      }
      draw(payload);
    });
  }

  function act(path, body) {
    send("POST", path, body, function (status, payload) {
      if (status !== 200) {
        write(nodes.error, (payload && payload.reason) || "العملية مرفوضة");
        return;
      }
      write(nodes.error, "");
      draw(payload);
    });
  }

  if (nodes.enable) { nodes.enable.onclick = function () { act("/api/android/enable", { enabled: true }); }; }
  if (nodes.disable) { nodes.disable.onclick = function () { act("/api/android/enable", { enabled: false }); }; }
  if (nodes.approve) {
    nodes.approve.onclick = function () {
      act("/api/android/source", {
        url: nodes.url ? nodes.url.value : "",
        sha256: nodes.sha256 ? nodes.sha256.value : "",
        name: nodes.name ? nodes.name.value : "android.img"
      });
    };
  }
  if (nodes.forget) { nodes.forget.onclick = function () { act("/api/android/forget", {}); }; }
  if (nodes.download) {
    // Two steps on purpose: the source being recorded is not a yes to downloading.
    nodes.download.onclick = function () {
      if (nodes.confirm) { nodes.confirm.hidden = false; }
    };
  }
  if (nodes.no) {
    nodes.no.onclick = function () { if (nodes.confirm) { nodes.confirm.hidden = true; } };
  }
  if (nodes.yes) {
    nodes.yes.onclick = function () {
      if (nodes.confirm) { nodes.confirm.hidden = true; }
      act("/api/android/download", { confirm: true });
    };
  }
  load();
}());
