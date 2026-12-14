/* ES5 only. The address book shows what this device holds, and writes only there. */
(function () {
  "use strict";

  var nodes = {
    state: document.getElementById("state"),
    name: document.getElementById("name"),
    phone: document.getElementById("phone"),
    email: document.getElementById("email"),
    note: document.getElementById("note"),
    query: document.getElementById("query"),
    add: document.getElementById("add"),
    error: document.getElementById("error"),
    count: document.getElementById("count"),
    contacts: document.getElementById("contacts")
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

  function removeButton(contact) {
    var button = document.createElement("button");
    button.type = "button";
    button.textContent = "امسح";
    button.onclick = function () {
      send("POST", "/api/contacts/remove", { id: contact.id }, function (status) {
        if (status !== 200) { write(nodes.error, "مش قادر أمسح جهة الاتصال"); return; }
        write(nodes.error, "");
        load();
      });
    };
    return button;
  }

  function part(value, direction) {
    var span = document.createElement("span");
    span.textContent = value;
    if (direction) { span.setAttribute("dir", direction); }
    return span;
  }

  function separator() {
    // In the page's own direction, so it sits between the two parts instead of
    // jumping to the far side of a left-to-right number.
    return document.createTextNode(" · ");
  }

  function draw(contacts) {
    if (!nodes.contacts) { return; }
    nodes.contacts.innerHTML = "";
    var index;
    for (index = 0; index < contacts.length; index += 1) {
      var item = document.createElement("li");
      var name = document.createElement("b");
      var detail = document.createElement("span");
      name.textContent = contacts[index].name;
      item.appendChild(name);
      // A number and an address read left to right even on this page: without
      // their own direction the "+" jumps to the end of the number.
      if (contacts[index].phone) {
        item.appendChild(separator());
        item.appendChild(part(contacts[index].phone, "ltr"));
      }
      if (contacts[index].email) {
        item.appendChild(separator());
        item.appendChild(part(contacts[index].email, "ltr"));
      }
      if (contacts[index].note) {
        item.appendChild(separator());
        item.appendChild(part(contacts[index].note, ""));
      }
      item.appendChild(removeButton(contacts[index]));
      nodes.contacts.appendChild(item);
    }
    write(nodes.count, contacts.length ? contacts.length + " جهة" : "مفيش جهات لسه");
  }

  function load() {
    var query = nodes.query ? nodes.query.value : "";
    var path = "/api/contacts";
    if (query) { path += "?q=" + encodeURIComponent(query); }
    send("GET", path, null, function (status, payload) {
      if (status !== 200 || !payload) {
        write(nodes.state, "مش قادر أقرأ");
        write(nodes.error, "مش قادر أقرأ دفتر الأسماء");
        return;
      }
      write(nodes.state, "جاهز");
      draw(payload.contacts || []);
    });
  }

  function add() {
    var body = {
      name: nodes.name ? nodes.name.value : "",
      phone: nodes.phone ? nodes.phone.value : "",
      email: nodes.email ? nodes.email.value : "",
      note: nodes.note ? nodes.note.value : ""
    };
    send("POST", "/api/contacts/add", body, function (status, payload) {
      if (status !== 200) {
        write(nodes.error, (payload && payload.reason) || "مش قادر أضيف جهة الاتصال");
        return;
      }
      write(nodes.error, "");
      if (nodes.name) { nodes.name.value = ""; }
      if (nodes.phone) { nodes.phone.value = ""; }
      if (nodes.email) { nodes.email.value = ""; }
      if (nodes.note) { nodes.note.value = ""; }
      load();
    });
  }

  if (nodes.add) { nodes.add.onclick = add; }
  if (nodes.query) { nodes.query.oninput = load; }
  load();
}());
