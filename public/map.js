(function () {
  "use strict";

  const C = window.BotMapCommon;
  const canvas = document.getElementById("mapCanvas");
  const ctx = canvas.getContext("2d");

  const WORLD_W = 1200;
  const WORLD_H = 680;

  // Fixed, balanced hub positions for known clusters
  const FIXED_HUBS = {
    "port-product": { x: 250, y: 205 },
    "procurement":  { x: 600, y: 175 },
    "tech":         { x: 950, y: 205 },
    "exam":         { x: 250, y: 485 },
    "ras":          { x: 600, y: 495 },
    "ops-life":     { x: 950, y: 485 },
    "other":        { x: 600, y: 340 },
  };

  let feedData = null;
  let hubs = [];
  let nodes = [];
  let nodeById = {};
  let clusterById = {};

  let activeCluster = "all";
  let hoveredId = null;
  let pinnedId = null;

  // Camera state with smooth lerp
  const cam = { x: WORLD_W / 2, y: WORLD_H / 2, zoom: 1 };
  const targetCam = { x: WORLD_W / 2, y: WORLD_H / 2, zoom: 1 };
  let viewW = 1200;
  let viewH = 680;
  let dpr = 1;

  let isDragging = false;
  let dragStart = { x: 0, y: 0, cx: 0, cy: 0 };
  let dragMoved = false;

  // Deterministic ambient stars
  const stars = [];
  for (let i = 0; i < 90; i++) {
    const s1 = Math.sin(i * 12.9898) * 43758.5453;
    const s2 = Math.sin(i * 78.233) * 24634.6345;
    const s3 = Math.sin(i * 41.123) * 15731.7431;
    stars.push({
      x: (s1 - Math.floor(s1)) * WORLD_W,
      y: (s2 - Math.floor(s2)) * WORLD_H,
      r: 0.6 + (s3 - Math.floor(s3)) * 1.4,
      phase: i * 0.7,
    });
  }

  function resize() {
    const rect = canvas.parentElement.getBoundingClientRect();
    viewW = Math.max(320, rect.width);
    viewH = Math.max(240, rect.height);
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(viewW * dpr);
    canvas.height = Math.round(viewH * dpr);
    canvas.style.width = viewW + "px";
    canvas.style.height = viewH + "px";
  }

  function worldToScreen(wx, wy) {
    const baseScale = Math.min(viewW / WORLD_W, viewH / WORLD_H) * 0.96;
    const s = baseScale * cam.zoom;
    return {
      x: (wx - cam.x) * s + viewW / 2,
      y: (wy - cam.y) * s + viewH / 2,
      s: s,
    };
  }

  function screenToWorld(sx, sy) {
    const baseScale = Math.min(viewW / WORLD_W, viewH / WORLD_H) * 0.96;
    const s = baseScale * cam.zoom;
    return {
      x: (sx - viewW / 2) / s + cam.x,
      y: (sy - viewH / 2) / s + cam.y,
    };
  }

  function hexToRgba(hex, alpha) {
    const m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex || "#38bdf8");
    if (!m) return "rgba(56,189,248," + alpha + ")";
    return "rgba(" + parseInt(m[1], 16) + "," + parseInt(m[2], 16) + "," + parseInt(m[3], 16) + "," + alpha + ")";
  }

  function buildLayout(data) {
    clusterById = {};
    hubs = [];
    nodes = [];
    nodeById = {};

    const visibleClusters = (data.clusters || []).filter((c) => c.bot_count > 0);
    visibleClusters.forEach((c, idx) => {
      clusterById[c.id] = c;
      let pos = FIXED_HUBS[c.id];
      if (!pos) {
        const angle = (idx / Math.max(1, visibleClusters.length)) * Math.PI * 2 - Math.PI / 2;
        pos = { x: WORLD_W / 2 + Math.cos(angle) * 340, y: WORLD_H / 2 + Math.sin(angle) * 190 };
      }
      hubs.push({
        id: c.id,
        name: c.name,
        color: c.color,
        bot_count: c.bot_count,
        active_24h_count: c.active_24h_count,
        x: pos.x,
        y: pos.y,
        orbitR: c.bot_count <= 1 ? 74 : c.bot_count === 2 ? 84 : 96,
      });
    });

    const hubMap = {};
    hubs.forEach((h) => { hubMap[h.id] = h; });

    const botsByCluster = {};
    (data.bots || []).forEach((b) => {
      (botsByCluster[b.cluster] = botsByCluster[b.cluster] || []).push(b);
    });

    Object.keys(botsByCluster).forEach((cid) => {
      const list = botsByCluster[cid].slice().sort((a, b) => a.id.localeCompare(b.id));
      const h = hubMap[cid];
      if (!h) return;
      const count = list.length;
      list.forEach((b, idx) => {
        let bx = h.x;
        let by = h.y;
        if (count === 1) {
          bx = h.x;
          by = h.y + 42;
        } else if (count === 2) {
          const angles = [-Math.PI * 0.78, -Math.PI * 0.22];
          const a = angles[idx];
          bx = h.x + Math.cos(a) * h.orbitR;
          by = h.y + Math.sin(a) * h.orbitR * 0.85 + 24;
        } else {
          const start = -Math.PI / 2;
          const a = start + (idx / count) * Math.PI * 2;
          const r = h.orbitR + (idx % 2 === 1 && count > 4 ? 16 : 0);
          bx = h.x + Math.cos(a) * r;
          by = h.y + Math.sin(a) * r * 0.84;
        }
        const activityScore = Math.log1p((b.messages_24h || 0) * 1.5 + (b.messages_7d || 0) * 0.15);
        const radius = Math.max(10, Math.min(20, 10 + activityScore * 1.7));
        const node = {
          bot: b,
          hub: h,
          color: h.color,
          x: bx,
          y: by,
          r: radius,
          phase: (parseInt(b.id.slice(0, 4), 16) % 100) * 0.0628,
        };
        nodes.push(node);
        nodeById[b.id] = node;
      });
    });
  }

  function renderClusterPills(data) {
    const wrap = document.getElementById("clusterPills");
    if (!wrap) return;
    wrap.textContent = "";

    const allBtn = document.createElement("button");
    allBtn.type = "button";
    allBtn.className = "cluster-pill" + (activeCluster === "all" ? " active" : "");
    allBtn.textContent = "全部 (" + (data.bots ? data.bots.length : 0) + ")";
    allBtn.addEventListener("click", () => {
      activeCluster = "all";
      pinnedId = null;
      hidePopup();
      resetCamera();
      renderClusterPills(feedData);
    });
    wrap.appendChild(allBtn);

    hubs.forEach((h) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "cluster-pill" + (activeCluster === h.id ? " active" : "");
      const dot = document.createElement("span");
      dot.className = "cluster-dot";
      dot.style.background = h.color;
      btn.appendChild(dot);
      btn.appendChild(document.createTextNode(h.name + " (" + h.bot_count + ")"));
      btn.addEventListener("click", () => {
        activeCluster = h.id;
        pinnedId = null;
        hidePopup();
        focusOn(h.x, h.y, 1.55);
        renderClusterPills(feedData);
      });
      wrap.appendChild(btn);
    });
  }

  function renderTicker(data) {
    const track = document.getElementById("tickerTrack");
    if (!track) return;
    track.textContent = "";
    const items = (data && data.ticker) || [];
    if (!items.length) {
      const span = document.createElement("span");
      span.style.fontSize = "12px";
      span.style.color = "#64748b";
      span.textContent = "暂无近期活动记录";
      track.appendChild(span);
      return;
    }
    const nowMs = Date.now();
    items.slice(0, 14).forEach((t) => {
      const el = document.createElement("button");
      el.type = "button";
      el.className = "ticker-item";
      const c = clusterById[t.cluster];
      const dot = document.createElement("span");
      dot.className = "cluster-dot";
      dot.style.background = c ? c.color : "#38bdf8";
      const strong = document.createElement("strong");
      strong.textContent = t.bot_name;
      const txt = document.createTextNode(" · " + t.label + " · " + C.formatRelative(t.ts_ms, nowMs));
      el.appendChild(dot);
      el.appendChild(strong);
      el.appendChild(txt);
      el.addEventListener("click", () => selectBotById(t.bot_id));
      track.appendChild(el);
    });
  }

  function focusOn(wx, wy, zoom) {
    targetCam.x = wx;
    targetCam.y = wy;
    targetCam.zoom = zoom;
  }

  function resetCamera() {
    targetCam.x = WORLD_W / 2;
    targetCam.y = WORLD_H / 2;
    targetCam.zoom = 1;
  }

  function showPopup(node) {
    if (!node) return;
    const b = node.bot;
    const popup = document.getElementById("botCardPopup");
    document.getElementById("popupName").textContent = b.name;
    document.getElementById("popupId").textContent = "#" + b.id;
    document.getElementById("popupRole").textContent = b.role;
    document.getElementById("popupDoing").textContent = "最近动作：" + C.formatDoing(b.doing);
    document.getElementById("popupM1h").textContent = String(b.messages_1h);
    document.getElementById("popupM24h").textContent = String(b.messages_24h);
    document.getElementById("popupRoutines").textContent = String(b.routines_count);
    document.getElementById("popupTime").textContent =
      "最后活跃：" + C.formatRelative(b.last_active_ms) + " · " + C.formatTime(b.last_active_ms);

    const badges = document.getElementById("popupBadges");
    badges.textContent = "";
    const cBadge = document.createElement("span");
    cBadge.className = "badge";
    const cDot = document.createElement("span");
    cDot.className = "cluster-dot";
    cDot.style.background = node.color;
    cBadge.appendChild(cDot);
    cBadge.appendChild(document.createTextNode(node.hub.name));
    badges.appendChild(cBadge);

    const sBadge = document.createElement("span");
    sBadge.className = "badge state-" + b.state;
    sBadge.textContent = C.stateLabel(b.state);
    badges.appendChild(sBadge);

    popup.classList.add("visible");
  }

  function hidePopup() {
    const popup = document.getElementById("botCardPopup");
    if (popup) popup.classList.remove("visible");
  }

  function selectBotById(id) {
    const node = nodeById[id];
    if (!node) return;
    pinnedId = id;
    activeCluster = "all";
    renderClusterPills(feedData);
    focusOn(node.x, node.y, 1.85);
    showPopup(node);
  }

  // Search box
  const searchInput = document.getElementById("searchInput");
  const searchResults = document.getElementById("searchResults");

  function updateSearch() {
    const q = (searchInput.value || "").trim().toLowerCase();
    searchResults.textContent = "";
    if (!q || !feedData) {
      searchResults.classList.remove("open");
      return;
    }
    const matches = (feedData.bots || []).filter((b) => {
      const c = clusterById[b.cluster];
      return (
        b.name.toLowerCase().includes(q) ||
        b.role.toLowerCase().includes(q) ||
        b.id.includes(q) ||
        (c && c.name.toLowerCase().includes(q))
      );
    }).slice(0, 8);

    if (!matches.length) {
      const empty = document.createElement("div");
      empty.className = "search-item";
      empty.style.color = "#64748b";
      empty.textContent = "未找到匹配的 Bot";
      searchResults.appendChild(empty);
    } else {
      matches.forEach((b) => {
        const item = document.createElement("div");
        item.className = "search-item";
        const left = document.createElement("span");
        left.textContent = b.name;
        const right = document.createElement("span");
        right.style.fontSize = "11px";
        right.style.color = "#94a3b8";
        right.textContent = (clusterById[b.cluster] && clusterById[b.cluster].name) || b.cluster;
        item.appendChild(left);
        item.appendChild(right);
        item.addEventListener("click", () => {
          searchResults.classList.remove("open");
          searchInput.value = b.name;
          selectBotById(b.id);
        });
        searchResults.appendChild(item);
      });
    }
    searchResults.classList.add("open");
  }

  searchInput.addEventListener("input", updateSearch);
  searchInput.addEventListener("focus", updateSearch);
  document.addEventListener("click", (e) => {
    if (!searchResults.contains(e.target) && e.target !== searchInput) {
      searchResults.classList.remove("open");
    }
  });

  document.getElementById("resetViewBtn").addEventListener("click", () => {
    activeCluster = "all";
    pinnedId = null;
    searchInput.value = "";
    hidePopup();
    resetCamera();
    if (feedData) renderClusterPills(feedData);
  });

  document.getElementById("popupCloseBtn").addEventListener("click", () => {
    pinnedId = null;
    hidePopup();
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      pinnedId = null;
      hidePopup();
    }
  });

  function hitTest(sx, sy) {
    const w = screenToWorld(sx, sy);
    let best = null;
    let bestDist = Infinity;
    for (let i = 0; i < nodes.length; i++) {
      const n = nodes[i];
      const dx = w.x - n.x;
      const dy = w.y - n.y;
      const d = Math.hypot(dx, dy);
      if (d <= n.r + 14 && d < bestDist) {
        best = n;
        bestDist = d;
      }
    }
    return best;
  }

  canvas.addEventListener("mousedown", (e) => {
    isDragging = true;
    dragMoved = false;
    dragStart = { x: e.clientX, y: e.clientY, cx: targetCam.x, cy: targetCam.y };
    canvas.classList.add("dragging");
  });

  window.addEventListener("mousemove", (e) => {
    const rect = canvas.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;

    if (isDragging) {
      const dx = e.clientX - dragStart.x;
      const dy = e.clientY - dragStart.y;
      if (Math.hypot(dx, dy) > 4) dragMoved = true;
      const baseScale = Math.min(viewW / WORLD_W, viewH / WORLD_H) * 0.96;
      const s = baseScale * cam.zoom;
      targetCam.x = dragStart.cx - dx / s;
      targetCam.y = dragStart.cy - dy / s;
      return;
    }

    if (sx >= 0 && sy >= 0 && sx <= rect.width && sy <= rect.height) {
      const hit = hitTest(sx, sy);
      hoveredId = hit ? hit.bot.id : null;
      canvas.style.cursor = hit ? "pointer" : "grab";
      if (!pinnedId) {
        if (hit) showPopup(hit);
        else hidePopup();
      }
    }
  });

  window.addEventListener("mouseup", (e) => {
    if (!isDragging) return;
    isDragging = false;
    canvas.classList.remove("dragging");
    if (!dragMoved) {
      const rect = canvas.getBoundingClientRect();
      const hit = hitTest(e.clientX - rect.left, e.clientY - rect.top);
      if (hit) {
        pinnedId = hit.bot.id;
        showPopup(hit);
      } else {
        pinnedId = null;
        hidePopup();
      }
    }
  });

  canvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    const factor = e.deltaY < 0 ? 1.12 : 0.89;
    targetCam.zoom = Math.max(0.65, Math.min(3.0, targetCam.zoom * factor));
  }, { passive: false });

  function draw(now) {
    const t = now * 0.001;
    // Smooth camera lerp
    cam.x += (targetCam.x - cam.x) * 0.12;
    cam.y += (targetCam.y - cam.y) * 0.12;
    cam.zoom += (targetCam.zoom - cam.zoom) * 0.12;

    ctx.save();
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, viewW, viewH);

    // Ambient starfield
    for (let i = 0; i < stars.length; i++) {
      const st = stars[i];
      const p = worldToScreen(st.x, st.y);
      const alpha = 0.18 + 0.16 * Math.sin(t * 0.9 + st.phase);
      ctx.fillStyle = "rgba(226, 232, 240, " + alpha.toFixed(3) + ")";
      ctx.beginPath();
      ctx.arc(p.x, p.y, st.r, 0, Math.PI * 2);
      ctx.fill();
    }

    // Subtle inter-hub constellation backbone
    if (hubs.length > 1) {
      ctx.save();
      ctx.strokeStyle = "rgba(148, 163, 184, 0.08)";
      ctx.lineWidth = 1;
      for (let i = 0; i < hubs.length; i++) {
        for (let j = i + 1; j < hubs.length; j++) {
          const d = Math.hypot(hubs[i].x - hubs[j].x, hubs[i].y - hubs[j].y);
          if (d < 420) {
            const p1 = worldToScreen(hubs[i].x, hubs[i].y);
            const p2 = worldToScreen(hubs[j].x, hubs[j].y);
            ctx.beginPath();
            ctx.moveTo(p1.x, p1.y);
            ctx.lineTo(p2.x, p2.y);
            ctx.stroke();
          }
        }
      }
      ctx.restore();
    }

    // Draw cluster hubs & orbital rings
    hubs.forEach((h) => {
      const dimmed = activeCluster !== "all" && activeCluster !== h.id;
      const p = worldToScreen(h.x, h.y);
      const alphaMul = dimmed ? 0.22 : 1;

      // Soft nebula behind hub
      const grad = ctx.createRadialGradient(p.x, p.y, 4, p.x, p.y, h.orbitR * p.s * 1.35);
      grad.addColorStop(0, hexToRgba(h.color, 0.16 * alphaMul));
      grad.addColorStop(1, hexToRgba(h.color, 0));
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(p.x, p.y, h.orbitR * p.s * 1.35, 0, Math.PI * 2);
      ctx.fill();

      // Dashed orbital ring
      ctx.save();
      ctx.setLineDash([4, 6]);
      ctx.strokeStyle = hexToRgba(h.color, 0.24 * alphaMul);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.ellipse(p.x, p.y, h.orbitR * p.s, h.orbitR * 0.84 * p.s, 0, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();

      // Hub center marker
      ctx.fillStyle = hexToRgba(h.color, 0.85 * alphaMul);
      ctx.beginPath();
      ctx.arc(p.x, p.y, Math.max(3.5, 4.5 * p.s), 0, Math.PI * 2);
      ctx.fill();

      // Cluster title label above hub
      ctx.save();
      ctx.font = "600 " + Math.max(11, Math.min(14, 12.5 * p.s)) + "px PingFang SC, Noto Sans SC, sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      const label = h.name + " · " + h.bot_count;
      const ly = p.y - h.orbitR * 0.84 * p.s - 30;
      const tw = ctx.measureText(label).width + 16;
      ctx.fillStyle = "rgba(9, 14, 26, " + (0.78 * alphaMul).toFixed(2) + ")";
      ctx.strokeStyle = hexToRgba(h.color, 0.42 * alphaMul);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.roundRect(p.x - tw / 2, ly - 11, tw, 22, 11);
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = "rgba(241, 245, 249, " + (0.95 * alphaMul).toFixed(2) + ")";
      ctx.fillText(label, p.x, ly + 0.5);
      ctx.restore();
    });

    // Draw filaments and animated signal packets
    nodes.forEach((n) => {
      const dimmed = activeCluster !== "all" && activeCluster !== n.hub.id;
      const p1 = worldToScreen(n.hub.x, n.hub.y);
      const p2 = worldToScreen(n.x, n.y);
      const alpha = dimmed ? 0.1 : n.bot.state === "dim" ? 0.25 : 0.48;

      ctx.strokeStyle = hexToRgba(n.color, alpha);
      ctx.lineWidth = n.bot.state === "pulsing" ? 1.8 : 1.1;
      ctx.beginPath();
      ctx.moveTo(p1.x, p1.y);
      ctx.lineTo(p2.x, p2.y);
      ctx.stroke();

      if (!dimmed && (n.bot.state === "pulsing" || n.bot.state === "glowing")) {
        const speed = n.bot.state === "pulsing" ? 0.55 : 0.22;
        const prog = (t * speed + n.phase) % 1;
        const px = p1.x + (p2.x - p1.x) * prog;
        const py = p1.y + (p2.y - p1.y) * prog;
        ctx.fillStyle = hexToRgba(n.color, 0.9);
        ctx.beginPath();
        ctx.arc(px, py, 2.2, 0, Math.PI * 2);
        ctx.fill();
      }
    });

    // Draw bot nodes
    nodes.forEach((n) => {
      const dimmed = activeCluster !== "all" && activeCluster !== n.hub.id;
      const isSelected = pinnedId === n.bot.id || hoveredId === n.bot.id;
      const p = worldToScreen(n.x, n.y);
      const r = n.r * p.s;
      const alphaMul = dimmed ? 0.22 : 1;

      // Pulsing ring (<10 min)
      if (!dimmed && n.bot.state === "pulsing") {
        const wave = (t * 0.9 + n.phase) % 1;
        const pr = r + wave * (18 * p.s);
        ctx.strokeStyle = hexToRgba(n.color, (1 - wave) * 0.7);
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.arc(p.x, p.y, pr, 0, Math.PI * 2);
        ctx.stroke();
      }

      // Glowing halo (<24h or selected)
      if (!dimmed && (n.bot.state === "pulsing" || n.bot.state === "glowing" || isSelected)) {
        const haloR = r * (n.bot.state === "pulsing" ? 2.4 : 1.9);
        const hg = ctx.createRadialGradient(p.x, p.y, r * 0.3, p.x, p.y, haloR);
        hg.addColorStop(0, hexToRgba(n.color, n.bot.state === "pulsing" ? 0.5 : 0.3));
        hg.addColorStop(1, hexToRgba(n.color, 0));
        ctx.fillStyle = hg;
        ctx.beginPath();
        ctx.arc(p.x, p.y, haloR, 0, Math.PI * 2);
        ctx.fill();
      }

      // Node body
      ctx.fillStyle = n.bot.state === "dim"
        ? "rgba(30, 41, 59, " + (0.9 * alphaMul).toFixed(2) + ")"
        : hexToRgba(n.color, 0.92 * alphaMul);
      ctx.strokeStyle = isSelected
        ? "#ffffff"
        : hexToRgba(n.color, (n.bot.state === "dim" ? 0.55 : 1) * alphaMul);
      ctx.lineWidth = isSelected ? 2.5 : 1.5;
      ctx.beginPath();
      ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();

      // Inner bright core for pulsing bots
      if (n.bot.state === "pulsing" && !dimmed) {
        ctx.fillStyle = "rgba(255, 255, 255, 0.85)";
        ctx.beginPath();
        ctx.arc(p.x, p.y, Math.max(2.5, r * 0.34), 0, Math.PI * 2);
        ctx.fill();
      }

      // Bot name label below node
      ctx.save();
      ctx.font = (isSelected ? "600 " : "500 ") + Math.max(10.5, Math.min(13, 11.5 * p.s)) + "px PingFang SC, Noto Sans SC, sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "top";
      const ly = p.y + r + 6;
      const tw = ctx.measureText(n.bot.name).width + 10;
      ctx.fillStyle = "rgba(6, 10, 20, " + (0.76 * alphaMul).toFixed(2) + ")";
      ctx.beginPath();
      ctx.roundRect(p.x - tw / 2, ly - 2, tw, 17, 5);
      ctx.fill();
      ctx.fillStyle = isSelected
        ? "#ffffff"
        : "rgba(226, 232, 240, " + ((n.bot.state === "dim" ? 0.72 : 0.96) * alphaMul).toFixed(2) + ")";
      ctx.fillText(n.bot.name, p.x, ly);
      ctx.restore();
    });

    ctx.restore();
    requestAnimationFrame(draw);
  }

  window.addEventListener("resize", resize);
  resize();

  C.startFeedPoller(function onFeedChange(data) {
    feedData = data;
    buildLayout(data);
    renderClusterPills(data);
    renderTicker(data);
    if (pinnedId && nodeById[pinnedId]) {
      showPopup(nodeById[pinnedId]);
    }
  });

  requestAnimationFrame(draw);
})();
