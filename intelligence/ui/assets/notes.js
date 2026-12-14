/* ES5 only. Notes are written here and stay here; text is text, never markup. */
(function () {
  "use strict";

  var nodes = {
    state: document.getElementById("state"),
    title: document.getElementById("title"),
    body: document.getElementById("body"),
    save: document.getElementById("save"),
    fresh: document.getElementById("fresh"),
    query: document.getElementById("query"),
    error: document.getElementById("error"),
    count: document.getElementById("count"),
    notes: document.getElementById("notes")
  };

  var editing = null;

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

  function startFresh() {
    editing = null;
    if (nodes.title) { nodes.title.value = ""; }
    if (nodes.body) { nodes.body.value = ""; }
    write(nodes.error, "");
  }

  function open(note) {
    editing = note.id;
    if (nodes.title) { nodes.title.value = note.title; }
    if (nodes.body) { nodes.body.value = note.body; }
    write(nodes.error, "");
    if (nodes.title) { nodes.title.focus(); }
  }

  function removeButton(note) {
    var button = document.createElement("button");
    button.type = "button";
    button.textContent = "امسح";
    button.onclick = function () {
      send("POST", "/api/notes/remove", { id: note.id }, function (status) {
        if (status !== 200) { write(nodes.error, "مش قادر أمسح الملاحظة"); return; }
        if (editing === note.id) { startFresh(); }
        load();
      });
    };
    return button;
  }

  // The file keeps an ISO instant; a person reads a date and a minute.
  function when(value) {
    var text = String(value || "");
    if (text.length >= 16 && text.charAt(10) === "T") {
      return text.slice(0, 10) + " " + text.slice(11, 16);
    }
    return text;
  }

  function row(note) {
    var item = document.createElement("li");
    var openButton = document.createElement("button");
    openButton.type = "button";
    openButton.textContent = "افتح";
    openButton.onclick = function () { open(note); };
    var title = document.createElement("b");
    title.textContent = note.title;
    var detail = document.createElement("span");
    detail.setAttribute("dir", "ltr");
    detail.textContent = when(note.updated);
    item.appendChild(title);
    // The separator is its own text in the page's own direction: inside the
    // left-to-right span it would jump to the other side of the date.
    item.appendChild(document.createTextNode(" · "));
    item.appendChild(detail);
    item.appendChild(openButton);
    item.appendChild(removeButton(note));
    return item;
  }

  function draw(notes) {
    if (!nodes.notes) { return; }
    nodes.notes.innerHTML = "";
    var index;
    for (index = 0; index < notes.length; index += 1) {
      nodes.notes.appendChild(row(notes[index]));
    }
    write(nodes.count, notes.length ? notes.length + " ملاحظة" : "مفيش ملاحظات لسه");
  }

  function load() {
    var query = nodes.query ? nodes.query.value : "";
    var path = "/api/notes";
    if (query) { path += "?q=" + encodeURIComponent(query); }
    send("GET", path, null, function (status, payload) {
      if (status !== 200 || !payload) {
        write(nodes.state, "مش قادر أقرأ");
        write(nodes.error, "مش قادر أقرأ الملاحظات");
        return;
      }
      write(nodes.state, "جاهزة");
      draw(payload.notes || []);
    });
  }

  function save() {
    var body = {
      title: nodes.title ? nodes.title.value : "",
      body: nodes.body ? nodes.body.value : ""
    };
    if (editing !== null) { body.id = editing; }
    send("POST", "/api/notes/save", body, function (status, payload) {
      if (status !== 200) {
        write(nodes.error, (payload && payload.reason) || "مش قادر أحفظ الملاحظة");
        return;
      }
      write(nodes.error, "");
      editing = payload.id;
      load();
    });
  }

  if (nodes.save) { nodes.save.onclick = save; }
  if (nodes.fresh) { nodes.fresh.onclick = startFresh; }
  if (nodes.query) { nodes.query.oninput = load; }
  load();
}());
