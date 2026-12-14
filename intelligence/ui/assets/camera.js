/* ES5 only. The camera opens when the person asks, and the still stays here. */
(function () {
  "use strict";

  var nodes = {
    state: document.getElementById("state"),
    preview: document.getElementById("preview"),
    open: document.getElementById("open"),
    shoot: document.getElementById("shoot"),
    close: document.getElementById("close"),
    error: document.getElementById("error"),
    last: document.getElementById("last"),
    count: document.getElementById("count"),
    photos: document.getElementById("photos")
  };

  var stream = null;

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

  function draw(photos) {
    if (!nodes.photos) { return; }
    nodes.photos.innerHTML = "";
    var index;
    for (index = 0; index < photos.length; index += 1) {
      var item = document.createElement("li");
      var name = document.createElement("b");
      name.textContent = photos[index].name;
      item.appendChild(name);
      nodes.photos.appendChild(item);
    }
    write(nodes.count, photos.length ? photos.length + " صورة" : "مفيش صور لسه");
  }

  function load() {
    send("GET", "/api/camera", null, function (status, payload) {
      if (status !== 200 || !payload) {
        write(nodes.error, "مش قادر أقرأ مجلد الكاميرا");
        return;
      }
      draw(payload.photos || []);
    });
  }

  function stop() {
    if (stream) {
      var tracks = stream.getTracks ? stream.getTracks() : [];
      var index;
      for (index = 0; index < tracks.length; index += 1) { tracks[index].stop(); }
      stream = null;
    }
    if (nodes.preview) { nodes.preview.srcObject = null; }
    write(nodes.state, "مقفولة");
    if (nodes.shoot) { nodes.shoot.disabled = true; }
    if (nodes.close) { nodes.close.disabled = true; }
    if (nodes.open) { nodes.open.disabled = false; }
  }

  function open() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      write(nodes.error, "المتصفح ده مش بيدعم الكاميرا");
      return;
    }
    write(nodes.error, "");
    navigator.mediaDevices.getUserMedia({ video: true, audio: false }).then(function (got) {
      stream = got;
      if (nodes.preview) {
        nodes.preview.srcObject = got;
        nodes.preview.play();
      }
      write(nodes.state, "شغالة");
      if (nodes.shoot) { nodes.shoot.disabled = false; }
      if (nodes.close) { nodes.close.disabled = false; }
      if (nodes.open) { nodes.open.disabled = true; }
    })["catch"](function () {
      write(nodes.state, "مقفولة");
      write(nodes.error, "مش قادر أفتح الكاميرا. لازم تسمح للمتصفح بالكاميرا.");
    });
  }

  function shoot() {
    if (!stream || !nodes.preview) { return; }
    var width = nodes.preview.videoWidth;
    var height = nodes.preview.videoHeight;
    if (!width || !height) {
      write(nodes.error, "الصورة لسه ما جهزتش، جرب تاني");
      return;
    }
    var canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    var context = canvas.getContext("2d");
    context.drawImage(nodes.preview, 0, 0, width, height);
    var data = canvas.toDataURL("image/jpeg", 0.9);
    send("POST", "/api/camera/capture", { data: data }, function (status, payload) {
      if (status !== 200) {
        write(nodes.error, (payload && payload.reason) || "مش قادر أحفظ الصورة");
        return;
      }
      write(nodes.error, "");
      write(nodes.last, "اتحفظت: " + payload.name);
      load();
    });
  }

  if (nodes.open) { nodes.open.onclick = open; }
  if (nodes.shoot) { nodes.shoot.onclick = shoot; }
  if (nodes.close) { nodes.close.onclick = stop; }
  if (window.addEventListener) { window.addEventListener("pagehide", stop); }
  load();
}());
