(function (global) {
  "use strict";

  const POLL_INTERVAL_MS = 60000;
  const STALE_THRESHOLD_MS = 45 * 60 * 1000;

  const DOING_ZH = {
    "Posted a reply": "刚刚回复了消息",
    "Ran a command": "执行了命令",
    "Running python": "正在运行 Python",
    "Running node": "正在运行 Node",
    "Running git": "正在执行 Git 操作",
    "Running tests": "正在运行测试",
    "Running a build": "正在执行构建",
    "Browsing github.com": "正在浏览 github.com",
    "Browsing the web": "正在浏览网页",
    "Ran a routine": "执行了定时任务",
    "Last chatted with the owner": "最近与主人对话",
    "Working": "正在工作中",
    "Idle": "待机中",
  };

  function getTz() {
    return global.DISPLAY_TZ || "Asia/Shanghai";
  }

  function getTzAbbr() {
    return global.DISPLAY_TZ_ABBR || "UTC+8";
  }

  function formatTime(tsMs) {
    if (!tsMs) return "暂无记录";
    try {
      const fmt = new Intl.DateTimeFormat("zh-CN", {
        timeZone: getTz(),
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      });
      return fmt.format(new Date(tsMs)) + " (" + getTzAbbr() + ")";
    } catch (_) {
      return new Date(tsMs).toISOString();
    }
  }

  function formatShortTime(tsMs) {
    if (!tsMs) return "-";
    try {
      const fmt = new Intl.DateTimeFormat("zh-CN", {
        timeZone: getTz(),
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      });
      return fmt.format(new Date(tsMs));
    } catch (_) {
      return "";
    }
  }

  function formatRelative(tsMs, nowMs) {
    if (!tsMs) return "暂无活动";
    const diff = Math.max(0, (nowMs || Date.now()) - tsMs);
    const sec = Math.floor(diff / 1000);
    if (sec < 60) return "刚刚";
    const min = Math.floor(sec / 60);
    if (min < 60) return min + " 分钟前";
    const hr = Math.floor(min / 60);
    if (hr < 24) return hr + " 小时前";
    const day = Math.floor(hr / 24);
    if (day === 1) return "昨天";
    return day + " 天前";
  }

  function formatDoing(label) {
    const zh = DOING_ZH[label];
    return zh ? zh + " · " + label : label;
  }

  function stateLabel(state) {
    if (state === "pulsing") return "实时活跃";
    if (state === "glowing") return "24h 活跃";
    return "待机";
  }

  function computeSignature(data) {
    if (!data) return "";
    const slim = {
      clusters: (data.clusters || []).map((c) => [c.id, c.name, c.color, c.bot_count, c.active_24h_count]),
      bots: (data.bots || []).map((b) => [
        b.id, b.name, b.role, b.cluster, b.state, b.doing,
        b.last_active_ms, b.messages_1h, b.messages_24h, b.routines_count,
      ]),
      projects: (data.projects || []).map((p) => [p.id, p.name, p.color, p.bots]),
      ticker: (data.ticker || []).map((t) => [t.bot_id, t.label, t.ts_ms]),
    };
    return JSON.stringify(slim);
  }

  function updateLiveBadge(data) {
    const badge = document.getElementById("liveBadge");
    const textEl = document.getElementById("liveBadgeText");
    if (!badge || !textEl) return;
    if (!data || !data.generated_at_ms) {
      badge.classList.add("stale");
      textEl.textContent = "等待数据";
      return;
    }
    const ageMs = Math.max(0, Date.now() - data.generated_at_ms);
    const ageMin = Math.floor(ageMs / 60000);
    const isStale = ageMs > STALE_THRESHOLD_MS;
    badge.classList.toggle("stale", isStale);
    if (ageMin < 1) {
      textEl.textContent = "LIVE · 刚刚更新";
    } else if (ageMin < 60) {
      textEl.textContent = (isStale ? "STALE · " : "LIVE · ") + ageMin + " 分钟前";
    } else {
      const hr = Math.floor(ageMin / 60);
      textEl.textContent = "STALE · " + hr + " 小时前";
    }
  }

  function updateHeaderStats(data) {
    const s = (data && data.summary) || {};
    const set = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.textContent = val !== undefined ? String(val) : "-";
    };
    set("statTotal", s.total_bots);
    set("statPulsing", s.pulsing_bots);
    set("statActive24h", s.active_24h_bots);
    set("statMsg24h", s.messages_24h);
  }

  async function fetchFeed() {
    const base = global.FEED_URL || "status.json";
    const sep = base.indexOf("?") === -1 ? "?" : "&";
    const url = base + sep + "_=" + Math.floor(Date.now() / 1000);
    const resp = await fetch(url, { cache: "no-store" });
    if (!resp.ok) {
      throw new Error("HTTP " + resp.status);
    }
    return resp.json();
  }

  function startFeedPoller(onChange, onTick) {
    let lastSig = "";
    let latestData = null;

    async function poll() {
      try {
        const data = await fetchFeed();
        latestData = data;
        updateLiveBadge(data);
        updateHeaderStats(data);
        const sig = computeSignature(data);
        if (sig !== lastSig) {
          lastSig = sig;
          onChange(data);
        }
        if (onTick) onTick(data);
      } catch (err) {
        console.error("Feed poll failed:", err);
        updateLiveBadge(latestData);
      }
    }

    poll();
    setInterval(poll, POLL_INTERVAL_MS);
    setInterval(() => {
      if (latestData) updateLiveBadge(latestData);
    }, 15000);
  }

  global.BotMapCommon = {
    formatTime,
    formatShortTime,
    formatRelative,
    formatDoing,
    stateLabel,
    computeSignature,
    updateLiveBadge,
    updateHeaderStats,
    startFeedPoller,
  };
})(window);
