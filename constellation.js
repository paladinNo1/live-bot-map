(function () {
  "use strict";

  const C = window.BotMapCommon;
  const canvas = document.getElementById("constellationCanvas");
  const emptyEl = document.getElementById("constellationEmpty");
  const statProj = document.getElementById("statProjects");
  const statLinked = document.getElementById("statLinkedBots");

  function renderProjects(data) {
    const projects = (data && data.projects) || [];
    const linkedBots = new Set();
    projects.forEach((p) => (p.bots || []).forEach((id) => linkedBots.add(id)));

    if (statProj) statProj.textContent = String(projects.length);
    if (statLinked) statLinked.textContent = String(linkedBots.size);

    if (!projects.length || linkedBots.size === 0) {
      canvas.style.display = "none";
      emptyEl.style.display = "block";
      return;
    }

    emptyEl.style.display = "none";
    canvas.style.display = "block";

    const rect = canvas.parentElement.getBoundingClientRect();
    const w = Math.max(320, rect.width);
    const h = Math.max(360, rect.height);
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);

    const ctx = canvas.getContext("2d");
    ctx.save();
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, w, h);

    const botMap = {};
    (data.bots || []).forEach((b) => { botMap[b.id] = b; });

    const cx = w / 2;
    const cy = h / 2;
    const pRadius = Math.min(w, h) * 0.25;

    projects.forEach((p, idx) => {
      const angle = (idx / projects.length) * Math.PI * 2 - Math.PI / 2;
      const px = projects.length === 1 ? cx : cx + Math.cos(angle) * pRadius;
      const py = projects.length === 1 ? cy : cy + Math.sin(angle) * pRadius;

      const pbots = (p.bots || []).map((id) => botMap[id]).filter(Boolean);
      pbots.forEach((b, bIdx) => {
        const ba = angle + ((bIdx - (pbots.length - 1) / 2) * 0.45);
        const bx = px + Math.cos(ba) * 110;
        const by = py + Math.sin(ba) * 110;

        ctx.strokeStyle = "rgba(148, 163, 184, 0.35)";
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        ctx.moveTo(px, py);
        ctx.lineTo(bx, by);
        ctx.stroke();

        ctx.fillStyle = p.color || "#38bdf8";
        ctx.beginPath();
        ctx.arc(bx, by, 10, 0, Math.PI * 2);
        ctx.fill();

        ctx.font = "500 12px PingFang SC, Noto Sans SC, sans-serif";
        ctx.fillStyle = "#e2e8f0";
        ctx.textAlign = "center";
        ctx.fillText(b.name, bx, by + 22);
      });

      ctx.fillStyle = p.color || "#38bdf8";
      ctx.beginPath();
      ctx.arc(px, py, 16, 0, Math.PI * 2);
      ctx.fill();
      ctx.font = "600 13px PingFang SC, Noto Sans SC, sans-serif";
      ctx.fillStyle = "#ffffff";
      ctx.textAlign = "center";
      ctx.fillText(p.name, px, py - 24);
    });

    ctx.restore();
  }

  C.startFeedPoller(renderProjects);
})();
