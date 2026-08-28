const API = "http://127.0.0.1:8000";

async function refresh() {
  const badge   = document.getElementById("statusBadge");
  const dot     = document.getElementById("statusDot");
  const text    = document.getElementById("statusText");
  const counter = document.getElementById("stepCount");
  const stepNum = document.getElementById("stepNum");
  const openBtn = document.getElementById("openBtn");

  try {
    const res  = await fetch(`${API}/api/train/status`, { signal: AbortSignal.timeout(3000) });
    if (!res.ok) throw new Error(`status ${res.status}`);
    const data = await res.json();

    if (data.recording) {
      badge.className = "status-badge recording";
      dot.style.background = "#dc2626";
      dot.style.animation = "pulse 1.5s infinite";
      text.textContent = "● Recording…";
      counter.style.display = "block";
      stepNum.textContent = data.stepCount ?? 0;
    } else {
      badge.className = "status-badge idle";
      dot.style.background = "#4b5563";
      dot.style.animation = "none";
      text.textContent = "Not recording";
      counter.style.display = "none";
    }

    openBtn.href = "http://localhost:3000/train";
    openBtn.textContent = "Open Train Page →";
    openBtn.target = "_blank";
  } catch {
    badge.className = "status-badge idle";
    dot.style.background = "#6b7280";
    dot.style.animation = "none";
    text.textContent = "⚠ Web Control isn't running";
    counter.style.display = "none";

    openBtn.href = "webcontrol://open";
    openBtn.textContent = "Open Web Control →";
    openBtn.removeAttribute("target");
  }
}

refresh();
setInterval(refresh, 2000);
