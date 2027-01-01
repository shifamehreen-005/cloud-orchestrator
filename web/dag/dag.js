/* Interactive plan DAG. U2 can iframe this page or call CloudDag.mount().
   Expects Cytoscape and, when available, dagre + cytoscape-dagre on window. */
(function (global) {
  "use strict";

  var COLORS = {
    grey: "#9ca3af",
    blue: "#3b82f6",
    green: "#22c55e",
    amber: "#f59e0b",
    red: "#ef4444",
  };

  var STATUS_COLOR = {
    pending: "grey",
    running: "blue",
    created: "green",
    exists: "green",
    exists_owned: "green",
    updated: "green",
    deleted: "green",
    ok: "green",
    needs_approval: "amber",
    failed: "red",
    not_supported: "red",
  };

  var state = {
    cy: null,
    graph: null,
    detailsEl: null,
  };

  function $(id) {
    return typeof id === "string" ? document.getElementById(id) : id;
  }

  function colorFor(status, color) {
    if (color && COLORS[color]) return COLORS[color];
    return COLORS[STATUS_COLOR[status] || "grey"];
  }

  function normalizeStatus(raw) {
    var status = String(raw || "").trim().toLowerCase();
    if (status === "exists" || status === "exist") return "exists_owned";
    if (status === "approval" || status === "needs-approval") return "needs_approval";
    if (status === "error") return "failed";
    if (status === "success") return "ok";
    return status || "pending";
  }

  function unwrapGraph(graph) {
    if (!graph) return { nodes: [], edges: [], groups: [] };
    if (graph.graph && (graph.graph.nodes || graph.graph.elements || graph.graph.cytoscape)) {
      return unwrapGraph(graph.graph);
    }
    if (graph.cytoscape && graph.cytoscape.elements) return graph.cytoscape;
    return graph;
  }

  function elementsFromGraph(graph) {
    graph = unwrapGraph(graph);
    if (!graph) return [];
    if (graph.elements) return graph.elements;
    if (graph.cytoscape && graph.cytoscape.elements) return graph.cytoscape.elements;
    var nodes = graph.nodes || [];
    var edges = graph.edges || [];
    var groups = graph.groups || [];
    var elements = [];
    groups.forEach(function (service) {
      elements.push({
        data: { id: "group_" + String(service).replace(/[^A-Za-z0-9]/g, "_"), label: service, kind: "group" },
      });
    });
    nodes.forEach(function (node) {
      var parent = "group_" + String(node.service || "other").replace(/[^A-Za-z0-9]/g, "_");
      elements.push({
        data: {
          id: node.id,
          parent: parent,
          label: node.label || node.short_label || node.id,
          kind: "step",
          service: node.service,
          icon: node.icon,
          action: node.action,
          cost: node.cost,
          cost_badge: node.cost_badge,
          status: node.status || "pending",
          color: node.color || STATUS_COLOR[node.status] || "grey",
          short_label: node.short_label,
          details: node.details || {},
        },
      });
    });
    edges.forEach(function (edge) {
      elements.push({
        data: {
          id: edge.source + "->" + edge.target,
          source: edge.source,
          target: edge.target,
        },
      });
    });
    return elements;
  }

  function layoutOptions() {
    if (global.cytoscapeDagre || (global.cytoscape && global.dagre)) {
      return { name: "dagre", rankDir: "LR", nodeSep: 36, rankSep: 70, padding: 16 };
    }
    return {
      name: "breadthfirst",
      directed: true,
      spacingFactor: 1.15,
      padding: 16,
      transform: function (_node, pos) {
        return { x: pos.y, y: pos.x };
      },
    };
  }

  function stylesheet() {
    return [
      {
        selector: "node[kind = 'group']",
        style: {
          "background-color": "#1e293b",
          "background-opacity": 0.9,
          "border-width": 1,
          "border-color": "#334155",
          label: "data(label)",
          color: "#cbd5e1",
          "text-valign": "top",
          "text-halign": "center",
          "font-size": 12,
          padding: 12,
          shape: "roundrectangle",
        },
      },
      {
        selector: "node[kind = 'step']",
        style: {
          label: "data(label)",
          "background-color": function (ele) {
            return colorFor(ele.data("status"), ele.data("color"));
          },
          color: "#0f172a",
          "text-wrap": "wrap",
          "text-max-width": 140,
          "font-size": 11,
          "text-valign": "center",
          "text-halign": "center",
          width: 150,
          height: 48,
          shape: "roundrectangle",
          "border-width": 1,
          "border-color": "#0f172a",
        },
      },
      {
        selector: "edge",
        style: {
          width: 2,
          "line-color": "#64748b",
          "target-arrow-color": "#64748b",
          "target-arrow-shape": "triangle",
          "curve-style": "bezier",
        },
      },
    ];
  }

  function showDetails(node) {
    var el = state.detailsEl;
    if (!el) return;
    if (!node) {
      el.innerHTML = '<p class="dag-empty">Tap a node to see details.</p>';
      return;
    }
    var data = node.data();
    var details = data.details || {};
    var params = details.params || {};
    var rows = Object.keys(params)
      .map(function (key) {
        return "<li><strong>" + escapeHtml(key) + ":</strong> " + escapeHtml(String(params[key])) + "</li>";
      })
      .join("");
    el.innerHTML =
      "<h2>" +
      escapeHtml(data.label || data.id) +
      "</h2>" +
      "<p>Step <code>" +
      escapeHtml(data.id) +
      "</code></p>" +
      "<p>Action: " +
      escapeHtml(data.action || "") +
      "</p>" +
      "<p>Service: " +
      escapeHtml(data.service || "") +
      "</p>" +
      "<p>Cost: " +
      escapeHtml(data.cost_badge ?? data.cost ?? "") +
      "</p>" +
      "<p>Status: " +
      escapeHtml(data.status || "pending") +
      " (" +
      escapeHtml(data.color || STATUS_COLOR[data.status] || "grey") +
      ")</p>" +
      (rows ? "<ul>" + rows + "</ul>" : "<p>No public params.</p>");
  }

  function escapeHtml(value) {
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function download(filename, href) {
    var a = document.createElement("a");
    a.href = href;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
  }

  function exportPng() {
    if (!state.cy) return;
    download("plan-dag.png", state.cy.png({ full: true, scale: 2, bg: "#0f172a" }));
  }

  function exportSvg() {
    if (!state.cy) return;
    var cy = state.cy;
    var bb = cy.elements().boundingBox();
    var pad = 24;
    var width = Math.max(1, Math.ceil(bb.w + pad * 2));
    var height = Math.max(1, Math.ceil(bb.h + pad * 2));
    var parts = [
      '<svg xmlns="http://www.w3.org/2000/svg" width="' +
        width +
        '" height="' +
        height +
        '" viewBox="0 0 ' +
        width +
        " " +
        height +
        '">',
      '<rect width="100%" height="100%" fill="#0f172a"/>',
    ];
    cy.edges().forEach(function (edge) {
      var s = edge.source().position();
      var t = edge.target().position();
      parts.push(
        '<line x1="' +
          (s.x - bb.x1 + pad) +
          '" y1="' +
          (s.y - bb.y1 + pad) +
          '" x2="' +
          (t.x - bb.x1 + pad) +
          '" y2="' +
          (t.y - bb.y1 + pad) +
          '" stroke="#64748b" stroke-width="2"/>'
      );
    });
    cy.nodes().forEach(function (node) {
      var p = node.position();
      var w = node.width();
      var h = node.height();
      var x = p.x - bb.x1 + pad - w / 2;
      var y = p.y - bb.y1 + pad - h / 2;
      var fill = node.data("kind") === "group" ? "#1e293b" : colorFor(node.data("status"), node.data("color"));
      parts.push(
        '<rect x="' +
          x +
          '" y="' +
          y +
          '" width="' +
          w +
          '" height="' +
          h +
          '" rx="8" fill="' +
          fill +
          '" stroke="#334155"/>'
      );
      parts.push(
        '<text x="' +
          (p.x - bb.x1 + pad) +
          '" y="' +
          (p.y - bb.y1 + pad + 4) +
          '" text-anchor="middle" font-size="11" fill="#e5e7eb">' +
          escapeHtml(node.data("label") || node.id()) +
          "</text>"
      );
    });
    parts.push("</svg>");
    var blob = new Blob([parts.join("")], { type: "image/svg+xml" });
    download("plan-dag.svg", URL.createObjectURL(blob));
  }

  function applyEvent(event) {
    if (!state.cy || !event) return;
    var kind = event.kind || "";
    var stepId = event.step_id || "";
    var status = event.status || (event.data && event.data.status) || "";
    if (!stepId) return;
    var node = state.cy.getElementById(stepId);
    if (!node || node.empty() || node.data("kind") === "group") return;
    if (kind === "step_start") {
      node.data("status", "running");
      node.data("color", "blue");
    } else if (kind === "step_end") {
      var next = normalizeStatus(status) || "failed";
      node.data("status", next);
      node.data("color", STATUS_COLOR[next] || "grey");
    }
    node.style("background-color", colorFor(node.data("status"), node.data("color")));
    if (state.detailsEl && state.cy.$(":selected").nonempty()) {
      showDetails(state.cy.$(":selected")[0]);
    }
  }

  function mount(container, graph, options) {
    options = options || {};
    var el = $(container);
    if (!el) throw new Error("DAG container not found");
    if (!global.cytoscape) throw new Error("Cytoscape is required");
    if (global.cytoscapeDagre) {
      try {
        global.cytoscape.use(global.cytoscapeDagre);
      } catch (err) {
        /* already registered */
      }
    }
    if (state.cy) {
      state.cy.destroy();
      state.cy = null;
    }
    state.graph = graph || { nodes: [], edges: [], groups: [] };
    state.detailsEl = $(options.details || "dag-details");
    state.cy = global.cytoscape({
      container: el,
      elements: elementsFromGraph(state.graph.graph || state.graph),
      style: stylesheet(),
      layout: layoutOptions(),
      wheelSensitivity: 0.2,
    });
    state.cy.on("tap", "node[kind = 'step']", function (evt) {
      showDetails(evt.target);
    });
    state.cy.on("tap", function (evt) {
      if (evt.target === state.cy) showDetails(null);
    });
    showDetails(null);
    return state.cy;
  }

  function bindToolbar() {
    var png = document.getElementById("dag-export-png");
    var svg = document.getElementById("dag-export-svg");
    if (png) png.addEventListener("click", exportPng);
    if (svg) svg.addEventListener("click", exportSvg);
  }

  function applyStatuses(statuses) {
    if (!statuses) return;
    Object.keys(statuses).forEach(function (stepId) {
      applyEvent({ kind: "step_end", step_id: stepId, status: statuses[stepId] });
    });
  }

  function loadFromServer(canvas) {
    if (!global.fetch) return;
    global.fetch("/dag")
      .then(function (response) {
        return response.ok ? response.json() : null;
      })
      .then(function (payload) {
        if (!payload) return;
        var graph = payload.graph || payload;
        if (global.cytoscape) mount(canvas, graph);
        applyStatuses(payload.statuses);
      })
      .catch(function () {
        /* Standalone file open has no /dag endpoint. */
      });
  }

  function listenForEvents(canvas) {
    if (!global.EventSource) return;
    try {
      var source = new EventSource("/events");
      source.onmessage = function (msg) {
        try {
          var event = JSON.parse(msg.data);
        } catch (err) {
          return;
        }
        if (event.kind === "plan" || event.kind === "summary") {
          loadFromServer(canvas);
          return;
        }
        applyEvent(event);
      };
    } catch (err) {
      /* SSE is optional when the page is opened as a file. */
    }
  }

  function bootFromPage() {
    bindToolbar();
    var canvas = document.getElementById("dag-canvas");
    if (!canvas) return;
    var initial = global.DAG_GRAPH || { nodes: [], edges: [], groups: [] };
    if (global.cytoscape) mount(canvas, initial);
    loadFromServer(canvas);
    listenForEvents(canvas);
    global.setInterval(function () {
      loadFromServer(canvas);
    }, 4000);
    global.addEventListener("message", function (msg) {
      var data = msg.data || {};
      if (data.type === "dag-graph") mount(canvas, data.graph || data.payload || {});
      if (data.type === "dag-event") applyEvent(data.event || data);
    });
  }

  global.CloudDag = {
    mount: mount,
    applyEvent: applyEvent,
    exportPng: exportPng,
    exportSvg: exportSvg,
    getCy: function () {
      return state.cy;
    },
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bootFromPage);
  } else {
    bootFromPage();
  }
})(window);
