(function () {
  "use strict";

  const C = window.BotMapCommon;
  let feedData = null;
  let selectedCluster = "all";

  const searchEl = document.getElementById("listSearch");
  const sortEl = document.getElementById("listSort");
  const pillsEl = document.getElementById("listClusterPills");
  const containerEl = document.getElementById("listContainer");

  function renderPills() {
    if (!feedData) return;
    pillsEl.textContent = "";
    const allBtn = document.createElement("button");
    allBtn.type = "button";
    allBtn.className = "cluster-pill" + (selectedCluster === "all" ? " active" : "");
    allBtn.textContent = "全部 (" + feedData.bots.length + ")";
    allBtn.addEventListener("click", () => {
      selectedCluster = "all";
      renderPills();
      renderList();
    });
    pillsEl.appendChild(allBtn);

    feedData.clusters.filter((c) => c.bot_count > 0).forEach((c) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "cluster-pill" + (selectedCluster === c.id ? " active" : "");
      const dot = document.createElement("span");
      dot.className = "cluster-dot";
      dot.style.background = c.color;
      btn.appendChild(dot);
      btn.appendChild(document.createTextNode(c.name + " (" + c.bot_count + ")"));
      btn.addEventListener("click", () => {
        selectedCluster = c.id;
        renderPills();
        renderList();
      });
      pillsEl.appendChild(btn);
    });
  }

  function renderList() {
    if (!feedData) return;
    const q = (searchEl.value || "").trim().toLowerCase();
    const sortBy = sortEl.value;
    containerEl.textContent = "";

    const clustersToShow = feedData.clusters.filter((c) => {
      if (c.bot_count === 0) return false;
      return selectedCluster === "all" || selectedCluster === c.id;
    });

    let renderedAny = false;
    clustersToShow.forEach((c) => {
      let bots = feedData.bots.filter((b) => b.cluster === c.id);
      if (q) {
        bots = bots.filter((b) =>
          b.name.toLowerCase().includes(q) ||
          b.role.toLowerCase().includes(q) ||
          b.id.includes(q)
        );
      }
      if (!bots.length) return;
      renderedAny = true;

      bots.sort((a, b) => {
        if (sortBy === "msg24h") return (b.messages_24h - a.messages_24h) || ((b.last_active_ms || 0) - (a.last_active_ms || 0));
        if (sortBy === "name") return a.name.localeCompare(b.name, "zh-CN");
        return (b.last_active_ms || 0) - (a.last_active_ms || 0);
      });

      const sec = document.createElement("section");
      sec.className = "cluster-section";

      const head = document.createElement("div");
      head.className = "cluster-section-head";
      const dot = document.createElement("span");
      dot.className = "cluster-dot";
      dot.style.background = c.color;
      const h2 = document.createElement("h2");
      h2.textContent = c.name;
      const cnt = document.createElement("span");
      cnt.textContent = bots.length + " 个 Bot";
      head.appendChild(dot);
      head.appendChild(h2);
      head.appendChild(cnt);
      sec.appendChild(head);

      const grid = document.createElement("div");
      grid.className = "card-grid";

      bots.forEach((b) => {
        const card = document.createElement("article");
        card.className = "bot-list-card";

        const top = document.createElement("div");
        top.className = "popup-header";
        const titleWrap = document.createElement("div");
        const title = document.createElement("div");
        title.className = "popup-title";
        title.textContent = b.name;
        const idEl = document.createElement("div");
        idEl.className = "popup-id";
        idEl.textContent = "#" + b.id;
        titleWrap.appendChild(title);
        titleWrap.appendChild(idEl);

        const sBadge = document.createElement("span");
        sBadge.className = "badge state-" + b.state;
        sBadge.textContent = C.stateLabel(b.state);
        top.appendChild(titleWrap);
        top.appendChild(sBadge);

        const role = document.createElement("div");
        role.className = "popup-role";
        role.textContent = b.role;

        const doing = document.createElement("div");
        doing.className = "popup-doing";
        doing.textContent = "最近动作：" + C.formatDoing(b.doing);

        const metrics = document.createElement("div");
        metrics.className = "popup-metrics";
        [
          [b.messages_1h, "1h 消息"],
          [b.messages_24h, "24h 消息"],
          [b.routines_count, "定时任务"],
        ].forEach(([val, lbl]) => {
          const box = document.createElement("div");
          box.className = "metric-box";
          const v = document.createElement("div");
          v.className = "val";
          v.textContent = String(val);
          const l = document.createElement("div");
          l.className = "lbl";
          l.textContent = lbl;
          box.appendChild(v);
          box.appendChild(l);
          metrics.appendChild(box);
        });

        const time = document.createElement("div");
        time.className = "popup-time";
        time.textContent = "最后活跃：" + C.formatRelative(b.last_active_ms) + " · " + C.formatTime(b.last_active_ms);

        card.appendChild(top);
        card.appendChild(role);
        card.appendChild(doing);
        card.appendChild(metrics);
        card.appendChild(time);
        grid.appendChild(card);
      });

      sec.appendChild(grid);
      containerEl.appendChild(sec);
    });

    if (!renderedAny) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.style.margin = "40px auto";
      const h = document.createElement("h2");
      h.textContent = "没有匹配的 Bot";
      const p = document.createElement("p");
      p.textContent = "尝试清空搜索词或切换分组筛选。";
      empty.appendChild(h);
      empty.appendChild(p);
      containerEl.appendChild(empty);
    }
  }

  searchEl.addEventListener("input", renderList);
  sortEl.addEventListener("change", renderList);

  C.startFeedPoller(function onFeedChange(data) {
    feedData = data;
    renderPills();
    renderList();
  });
})();
