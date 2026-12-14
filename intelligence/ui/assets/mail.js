/* ES5 only. A mail connection happens because the person pressed جلب. */
(function () {
  "use strict";

  var nodes = {
    state: document.getElementById("state"),
    address: document.getElementById("address"),
    host: document.getElementById("host"),
    port: document.getElementById("port"),
    username: document.getElementById("username"),
    password: document.getElementById("password"),
    add: document.getElementById("add"),
    accounts: document.getElementById("accounts"),
    messages: document.getElementById("messages")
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

  function row(text, meta, buttonLabel, action) {
    var item = document.createElement("li");
    item.className = "row";
    var name = document.createElement("span");
    name.className = "name";
    name.textContent = text;
    var info = document.createElement("span");
    info.className = "meta";
    info.textContent = meta || "";
    item.appendChild(name);
    item.appendChild(info);
    if (buttonLabel && action) {
      var button = document.createElement("button");
      button.type = "button";
      button.textContent = buttonLabel;
      button.onclick = action;
      item.appendChild(button);
    }
    return item;
  }

  function renderAccounts(items) {
    nodes.accounts.innerHTML = "";
    if (!items || !items.length) {
      nodes.accounts.appendChild(row("مفيش حسابات لسه.", "", "", null));
      return;
    }
    for (var index = 0; index < items.length; index += 1) {
      (function (account) {
        nodes.accounts.appendChild(row(account.address, account.host + ":" + account.port,
          "جلب", function () { fetchInbox(account.id); }));
      }(items[index]));
    }
  }

  function renderMessages(payload) {
    nodes.messages.innerHTML = "";
    if (!payload || !payload.messages || !payload.messages.length) {
      nodes.messages.appendChild(row("مفيش رسايل في الصندوق.", "", "", null));
      return;
    }
    for (var index = 0; index < payload.messages.length; index += 1) {
      var message = payload.messages[index];
      nodes.messages.appendChild(row(message.subject || "(بدون موضوع)",
        (message.from || "") + " — " + (message.date || ""), "", null));
    }
  }

  function refresh() {
    get("/api/mail/accounts", function (status, payload) {
      if (status === 200 && payload) { renderAccounts(payload.accounts); }
    });
  }

  function addAccount() {
    var body = {
      address: nodes.address.value,
      host: nodes.host.value,
      port: parseInt(nodes.port.value, 10) || 0,
      username: nodes.username.value,
      password: nodes.password.value
    };
    post("/api/mail/add", body, function (status, payload) {
      nodes.password.value = "";
      if (status === 200) {
        write(nodes.state, "اتضاف");
        refresh();
      } else {
        write(nodes.state, "مرفوض");
        write(nodes.messages, "");
        nodes.messages.appendChild(row((payload && payload.reason) || "مش قادر أضيف الحساب.", "", "", null));
      }
    });
  }

  function fetchInbox(accountId) {
    write(nodes.state, "بيجلب");
    post("/api/mail/fetch", { id: accountId, limit: 20 }, function (status, payload) {
      if (status === 200 && payload) {
        write(nodes.state, "تم");
        renderMessages(payload);
      } else {
        write(nodes.state, "مرفوض");
        nodes.messages.innerHTML = "";
        nodes.messages.appendChild(row((payload && payload.reason) || "مش قادر أقرأ الصندوق.", "", "", null));
      }
    });
  }

  nodes.add.onclick = addAccount;
  refresh();
}());
