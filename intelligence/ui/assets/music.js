/* ES5 only. The player plays the files this device holds, and nothing else. */
(function () {
  "use strict";

  var nodes = {
    state: document.getElementById("state"),
    now: document.getElementById("now"),
    player: document.getElementById("player"),
    previous: document.getElementById("previous"),
    next: document.getElementById("next"),
    repeat: document.getElementById("repeat"),
    error: document.getElementById("error"),
    tracks: document.getElementById("tracks")
  };

  var tracks = [];
  var index = -1;
  var repeating = false;
  var element = null;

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
    xhr.send(null);
  }

  function url(track) {
    return "/media/file?path=" + encodeURIComponent(track.path);
  }

  function play(at) {
    if (!tracks.length) { return; }
    if (at < 0) { at = 0; }
    if (at >= tracks.length) { at = 0; }
    index = at;
    var track = tracks[index];
    if (nodes.player) {
      nodes.player.innerHTML = "";
      element = document.createElement("audio");
      element.controls = true;
      element.src = url(track);
      element.onended = function () {
        if (repeating) {
          element.currentTime = 0;
          element.play();
          return;
        }
        play(index + 1);
      };
      nodes.player.appendChild(element);
      element.play();
    }
    write(nodes.now, track.name);
    write(nodes.error, "");
    mark();
  }

  function mark() {
    if (!nodes.tracks) { return; }
    var children = nodes.tracks.childNodes;
    var position;
    for (position = 0; position < children.length; position += 1) {
      if (position === index) {
        children[position].className = "row open";
      } else {
        children[position].className = "row";
      }
    }
  }

  function row(track, at) {
    var item = document.createElement("li");
    item.className = "row";
    var name = document.createElement("span");
    name.className = "name";
    name.textContent = track.name;
    var playButton = document.createElement("button");
    playButton.type = "button";
    playButton.textContent = "شغّل";
    playButton.onclick = function () { play(at); };
    item.appendChild(name);
    item.appendChild(playButton);
    return item;
  }

  function draw() {
    if (!nodes.tracks) { return; }
    nodes.tracks.innerHTML = "";
    if (!tracks.length) {
      var empty = document.createElement("li");
      empty.className = "row";
      empty.textContent = "مفيش ملفات صوت في مجلد ملفاتك.";
      nodes.tracks.appendChild(empty);
      return;
    }
    var position;
    for (position = 0; position < tracks.length; position += 1) {
      nodes.tracks.appendChild(row(tracks[position], position));
    }
  }

  function load() {
    write(nodes.state, "بتقرا");
    get("/api/media/list?kind=audio", function (status, payload) {
      if (status !== 200 || !payload) {
        write(nodes.state, "مرفوض");
        write(nodes.error, (payload && payload.reason) || "مش قادر أقرا مجلد ملفاتك");
        return;
      }
      tracks = payload.items || [];
      write(nodes.state, tracks.length ? tracks.length + " ملف" : "مفيش حاجة");
      draw();
    });
  }

  function toggleRepeat() {
    repeating = !repeating;
    write(nodes.repeat, repeating ? "كرّر: شغال" : "كرّر: مقفول");
  }

  if (nodes.next) { nodes.next.onclick = function () { play(index + 1); }; }
  if (nodes.previous) {
    nodes.previous.onclick = function () { play(index <= 0 ? tracks.length - 1 : index - 1); };
  }
  if (nodes.repeat) { nodes.repeat.onclick = toggleRepeat; }
  load();
}());
