/* ES5 only. The calculator reads one expression through the server, never here. */
(function () {
  "use strict";

  var nodes = {
    state: document.getElementById("state"),
    expression: document.getElementById("expression"),
    result: document.getElementById("result"),
    error: document.getElementById("error"),
    keys: document.getElementById("keys"),
    history: document.getElementById("history")
  };

  function write(node, value) {
    if (node) { node.textContent = value; }
  }

  function press(key) {
    if (!nodes.expression) { return; }
    if (key === "clear") {
      nodes.expression.value = "";
      write(nodes.result, "");
      write(nodes.error, "");
      return;
    }
    if (key === "=") {
      calculate();
      return;
    }
    nodes.expression.value = nodes.expression.value + key;
  }

  function remember(expression, result) {
    if (!nodes.history) { return; }
    var item = document.createElement("li");
    var sum = document.createElement("b");
    sum.setAttribute("dir", "ltr");
    sum.textContent = expression + " = " + result;
    item.appendChild(sum);
    nodes.history.insertBefore(item, nodes.history.firstChild);
    while (nodes.history.childNodes.length > 20) {
      nodes.history.removeChild(nodes.history.lastChild);
    }
  }

  function calculate() {
    var expression = nodes.expression ? nodes.expression.value : "";
    var xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/calculator", true);
    xhr.setRequestHeader("Content-Type", "application/json");
    xhr.setRequestHeader("X-MOMO-Write", "1");
    xhr.onreadystatechange = function () {
      if (xhr.readyState !== 4) { return; }
      var payload = null;
      try { payload = JSON.parse(xhr.responseText); } catch (error) { payload = null; }
      if (xhr.status !== 200 || !payload) {
        write(nodes.state, "مش قادر");
        write(nodes.result, "");
        write(nodes.error, (payload && payload.reason) || "مش قادر أحسب العملية");
        return;
      }
      write(nodes.state, "جاهزة");
      write(nodes.error, "");
      write(nodes.result, "= " + payload.result);
      remember(payload.expression, payload.result);
    };
    xhr.send(JSON.stringify({ expression: expression }));
  }

  if (nodes.keys) {
    nodes.keys.onclick = function (event) {
      var target = event.target || event.srcElement;
      if (!target || !target.getAttribute) { return; }
      var key = target.getAttribute("data-key");
      if (key) { press(key); }
    };
  }
  if (nodes.expression) {
    nodes.expression.onkeydown = function (event) {
      if (event.key === "Enter" || event.keyCode === 13) { calculate(); }
    };
  }
}());
