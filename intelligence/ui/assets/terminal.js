/* ES5 only. A command runs because the person typed it and pressed the button. */
(function () {
  "use strict";

  var nodes = {
    command: document.getElementById("command"),
    run: document.getElementById("run"),
    state: document.getElementById("state"),
    output: document.getElementById("output"),
    pending: document.getElementById("pending"),
    log: document.getElementById("log")
  };

  function write(node, value) {
    if (node) { node.textContent = value; }
  }

  function writeOutput(value) {
    if (!nodes.output) { return; }
    nodes.output.className = "reader note-text";
    nodes.output.textContent = value;
  }

  function writeCommandOutput(value) {
    if (!nodes.output) { return; }
    nodes.output.className = "reader";
    nodes.output.textContent = value;
  }

  function post(path, body, done) {
    var xhr = new XMLHttpRequest();
    xhr.open("POST", path, true);
    xhr.setRequestHeader("Content-Type", "application/json");
    xhr.setRequestHeader("Accept", "application/json");
    xhr.setRequestHeader("X-MOMO-Terminal", "1");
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
    xhr.send(JSON.stringify(body));
  }

  function get(path, done) {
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

  function row(text, meta, actionLabel, action) {
    var item = document.createElement("li");
    item.className = "row";
    var name = document.createElement("span");
    name.className = "name";
    name.textContent = text;
    var info = document.createElement("span");
    info.className = "meta";
    info.textContent = meta;
    item.appendChild(name);
    item.appendChild(info);
    if (actionLabel && action) {
      var button = document.createElement("button");
      button.type = "button";
      button.textContent = actionLabel;
      button.onclick = action;
      item.appendChild(button);
    }
    return item;
  }

  function renderPending(items) {
    nodes.pending.innerHTML = "";
    if (!items || !items.length) {
      nodes.pending.appendChild(row("مفيش حاجة مستنية موافقة.", "", "", null));
      return;
    }
    for (var index = 0; index < items.length; index += 1) {
      (function (item) {
        var line = row(item.command, item.category === "network" ? "شبكة" : "بره المجلد",
                       "اسمح", function () { answer(item.id, true); });
        var no = document.createElement("button");
        no.type = "button";
        no.textContent = "ارفض";
        no.onclick = function () { answer(item.id, false); };
        line.appendChild(no);
        nodes.pending.appendChild(line);
      }(items[index]));
    }
  }

  function renderLog(entries) {
    nodes.log.innerHTML = "";
    if (!entries || !entries.length) {
      nodes.log.appendChild(row("مفيش أوامر اتسجلت لسه.", "", "", null));
      return;
    }
    for (var index = 0; index < entries.length; index += 1) {
      var entry = entries[index];
      var meta = entry.ran ? ("تم، كود " + entry.exit_code) : label(entry.decision);
      nodes.log.appendChild(row(entry.command, meta, "", null));
    }
  }

  function label(decision) {
    if (decision === "approval") { return "مستني موافقة"; }
    if (decision === "denied") { return "اترفض"; }
    if (decision === "refuse") { return "مرفوض"; }
    return decision || "مرفوض";
  }

  function refresh() {
    get("/api/terminal/state", function (status, payload) {
      if (status !== 200 || !payload) { return; }
      write(nodes.state, !payload.isolation_available ? "العزل مش متاح"
        : (payload.limits_available ? "جاهز" : "الحدود مش متاحة"));
      renderPending(payload.pending);
    });
    get("/api/terminal/log?limit=20", function (status, payload) {
      if (status === 200 && payload) { renderLog(payload.entries); }
    });
  }

  function showResult(payload) {
    if (!payload) {
      writeOutput("مش قادر أوصل للتيرمينال.");
      return;
    }
    if (payload.status === "ran") {
      write(nodes.state, payload.timed_out ? "انتهى الوقت" : "تم");
      writeCommandOutput(payload.output || "الأمر خلص من غير خرج.");
      return;
    }
    if (payload.status === "approval") {
      write(nodes.state, "مستني موافقة");
      writeOutput("الأمر ده محتاج موافقتك قبل ما يتنفّذ: " + (payload.reason || ""));
      return;
    }
    if (payload.status === "refused") {
      write(nodes.state, "مرفوض");
      writeOutput("مرفوض: " + (payload.reason || ""));
      return;
    }
    write(nodes.state, "مش قادر");
    writeOutput(payload.reason || payload.status || "حصلت مشكلة.");
  }

  function submit() {
    var command = (nodes.command.value || "").replace(/^\s+|\s+$/g, "");
    if (!command) { return; }
    write(nodes.state, "بينفّذ");
    post("/api/terminal/exec", { command: command }, function (status, payload) {
      if (status !== 200) {
        write(nodes.state, "مرفوض");
        writeOutput((payload && payload.reason) || "الطلب اترفض.");
      } else {
        showResult(payload);
      }
      refresh();
    });
  }

  function answer(id, allow) {
    post("/api/terminal/approve", { id: id, allow: allow }, function (status, payload) {
      if (status === 200 && payload && payload.status === "ran") {
        write(nodes.state, "تم");
        writeCommandOutput(payload.output || "الأمر خلص من غير خرج.");
      } else if (status === 200 && payload) {
        write(nodes.state, "مرفوض");
        writeOutput(payload.reason || payload.status || "");
      } else {
        write(nodes.state, "مش قادر");
      }
      refresh();
    });
  }

  nodes.run.onclick = submit;
  nodes.command.onkeydown = function (event) {
    if (event.keyCode === 13) { submit(); }
  };
  refresh();
}());
