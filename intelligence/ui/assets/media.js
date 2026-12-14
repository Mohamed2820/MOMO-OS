/* ES5 only. The gallery shows what is on the device, and nothing else. */
(function () {
  "use strict";

  var nodes = {
    state: document.getElementById("state"),
    images: document.getElementById("images"),
    audio: document.getElementById("audio"),
    grid: document.getElementById("grid"),
    player: document.getElementById("player")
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

  function clear(node) {
    while (node.firstChild) { node.removeChild(node.firstChild); }
  }

  function render(kind, items) {
    clear(nodes.grid);
    clear(nodes.player);
    if (!items || !items.length) {
      write(nodes.state, "مفيش حاجة");
      var empty = document.createElement("p");
      empty.className = "value";
      empty.textContent = kind === "image" ? "مفيش صور في مجلد ملفاتك." : "مفيش ملفات صوت.";
      nodes.grid.appendChild(empty);
      return;
    }
    write(nodes.state, String(items.length) + " عنصر");
    for (var index = 0; index < items.length; index += 1) {
      (function (item) {
        var card = document.createElement("div");
        card.className = "tile";
        var url = "/media/file?path=" + encodeURIComponent(item.path);
        if (kind === "image") {
          var image = document.createElement("img");
          image.src = url;
          image.alt = item.name;
          image.loading = "lazy";
          card.appendChild(image);
        } else {
          var play = document.createElement("button");
          play.type = "button";
          play.textContent = "شغّل";
          play.onclick = function () { playAudio(url, item.name); };
          card.appendChild(play);
        }
        var label = document.createElement("span");
        label.className = "meta";
        label.textContent = item.name;
        card.appendChild(label);
        nodes.grid.appendChild(card);
      }(items[index]));
    }
  }

  function playAudio(url, name) {
    clear(nodes.player);
    var element = document.createElement("audio");
    element.controls = true;
    element.src = url;
    var label = document.createElement("p");
    label.className = "value";
    label.textContent = name;
    nodes.player.appendChild(element);
    nodes.player.appendChild(label);
  }

  function load(kind) {
    write(nodes.state, "بيقرا");
    get("/api/media/list?kind=" + kind, function (status, payload) {
      if (status === 200 && payload) {
        render(kind, payload.items);
      } else {
        write(nodes.state, "مرفوض");
        clear(nodes.grid);
        var problem = document.createElement("p");
        problem.className = "value";
        problem.textContent = (payload && payload.reason) || "مش قادر أقرا المجلد.";
        nodes.grid.appendChild(problem);
      }
    });
  }

  nodes.images.onclick = function () { load("image"); };
  nodes.audio.onclick = function () { load("audio"); };
  load("image");
}());
